"""FIR convolution, pre-ringing audibility and lip-sync latency budget of a CamillaDSP chain (stdlib only).

``analyze`` judges a planned FIR or IIR correction: frequency resolution, group delay, pre-ringing, CPU load of one core
and the end-to-end latency for music, TV or live use. ``build_camilladsp_config`` and ``emit_camilladsp_yaml`` make a
cut-only IIR configuration with the requested chunksize that ``dsp_linter`` passes without a warning.

Resolution and latency are arithmetic on the given values. The CPU load is an ESTIMATE from the constants below; it was
not measured on any hardware. The configuration holds no FIR filter, because this engine has no coefficients: it is the
IIR alternative to the FIR filter that was judged.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import copy
import dataclasses
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .dsp_pipeline_budget_engine import (BIQUAD_FLOPS, CONVERSION_FLOPS, EQ_FREQ_HZ, EQ_GAIN_DB, EQ_Q, EQ_TYPES,
                                         LIMITER_FLOPS, MAX_EQ, SHELF_MAX_Q, TIERS, fir_flops_per_sample)
from .multisub_optimizer_engine import DELAY_MS, LIMITER_DBFS, to_yaml
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 65536

# ---- choices and limits. Both ends are allowed; anything outside is refused, never clamped.
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 192000)
CHUNKSIZE, NUM_TAPS, CHANNELS = (16, 65536), (64, 262144), (1, 32)
FREQUENCY_HZ, LATENCY_PART_MS = (10.0, 20000.0), (0.0, 5000.0)
PHASE_MODES = ('linear_phase', 'minimum_phase', 'hybrid_min_bass_lin_mid', 'iir_biquad_only')
DELAYED_MODES = ('linear_phase', 'hybrid_min_bass_lin_mid')     # the ones with the delay of half the filter
QUEUELIMIT = 2                              # of the emitted configuration

# ---- thresholds. All "above" and "below" rules are strict: a value on the threshold does not trip.
MODAL_RESOLUTION_HZ = 3.0
PRE_MASKING_MS = 4.0
PRERINGING_BELOW_HZ = 200.0
CPU_WARN_PERCENT, CPU_CRITICAL_PERCENT = 70.0, 90.0
LATENCY_TARGETS_MS = {'music_streaming': 500.0, 'garage_tv_video': 45.0, 'live_mic_or_gaming': 20.0}

# name: (effective single-core MFLOPS, wake-up cost per chunk in us). The first two are those of
# dsp_pipeline_budget_engine; the third is an assumption for a slow in-order ARM core.
PLATFORMS = {
    'raspberry_pi_4': TIERS['raspberry-pi-4'][:2],
    'mini_pc_x86': TIERS['intel-n100-mini-pc'][:2],
    'low_power_sbc': (400.0, 100.0),
}

VERDICTS = ('PASS', 'WARN', 'FAIL')
ESTIMATE_NOTE = 'The CPU load is a model estimate, not a measurement on the hardware.'
CONFIG_NOTE = ('The configuration is the IIR alternative. It holds no FIR filter: this engine judges a FIR filter, but '
               'has no coefficients for it.')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.'


class FirLatencyError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise FirLatencyError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise FirLatencyError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0


def _choice(value, field, allowed, kind=str):
    if type(value) is not kind or value not in allowed:
        raise FirLatencyError(f"{field}: must be one of {', '.join(map(str, allowed))}")
    return value


def _known(value, field, names):
    if not isinstance(value, dict):
        raise FirLatencyError(f'{field}: must be an object')
    unknown = sorted(repr(key)[:60] for key in set(value) - set(names))
    if unknown:
        raise FirLatencyError(f"{field}: unknown field {', '.join(unknown)}", 'unknown_field')


def _check_eq(entry, index):
    field, names = f'eq[{index}]', ('type', 'freq_hz', 'q', 'gain_db')
    _known(entry, field, names)
    if len(entry) != len(names):
        raise FirLatencyError(f"{field}: must have exactly {', '.join(names)}")
    kind = _choice(entry['type'], f'{field}.type', EQ_TYPES)
    high = EQ_Q[1] if kind == 'Peaking' else SHELF_MAX_Q
    return {'type': kind, 'freq_hz': _number(entry['freq_hz'], f'{field}.freq_hz', EQ_FREQ_HZ, ' Hz'),
            'q': _number(entry['q'], f'{field}.q', (EQ_Q[0], high)),
            'gain_db': _number(entry['gain_db'], f'{field}.gain_db', EQ_GAIN_DB, ' dB (EQ only cuts)')}


@dataclasses.dataclass(frozen=True)
class Plan:
    """What is meant to run. ``num_taps`` is needed for the FIR modes and unused with iir_biquad_only.
    ``fir_gain_db`` is the overall gain of the correction, ``delays_ms`` has one alignment delay per channel."""
    sample_rate_hz: int = 48000
    num_taps: int = None
    chunksize: int = 1024
    channels: int = 2
    phase_mode: str = 'iir_biquad_only'
    target_modal_hz: float = 40.0
    lowest_corrected_hz: float = 30.0
    cpu_platform: str = 'raspberry_pi_4'
    use_case: str = 'music_streaming'
    source_codec_ms: float = 0.0
    pipewire_buffer_ms: float = 0.0
    dac_ms: float = 0.0
    fir_gain_db: float = 0.0
    eq: tuple = ()
    limiter_dbfs: float = -1.0
    delays_ms: tuple = ()

    def __post_init__(self):
        def put(field, value):
            object.__setattr__(self, field, value)

        _choice(self.sample_rate_hz, 'sample_rate_hz', SAMPLE_RATES_HZ, int)
        _choice(self.phase_mode, 'phase_mode', PHASE_MODES)
        _choice(self.cpu_platform, 'cpu_platform', tuple(PLATFORMS))
        _choice(self.use_case, 'use_case', tuple(LATENCY_TARGETS_MS))
        _whole(self.chunksize, 'chunksize', CHUNKSIZE)
        if self.chunksize & (self.chunksize - 1):
            raise FirLatencyError('chunksize: must be a power of two')
        _whole(self.channels, 'channels', CHANNELS)
        if self.phase_mode != 'iir_biquad_only':
            _whole(self.num_taps, 'num_taps', NUM_TAPS)
        elif self.num_taps is not None:
            _whole(self.num_taps, 'num_taps', (0, NUM_TAPS[1]))
        for field in ('target_modal_hz', 'lowest_corrected_hz'):
            put(field, _number(getattr(self, field), field, FREQUENCY_HZ, ' Hz'))
        for field in ('source_codec_ms', 'pipewire_buffer_ms', 'dac_ms'):
            put(field, _number(getattr(self, field), field, LATENCY_PART_MS, ' ms'))
        put('fir_gain_db', _number(self.fir_gain_db, 'fir_gain_db', EQ_GAIN_DB, ' dB (a correction only cuts)'))
        put('limiter_dbfs', _number(self.limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, ' dBFS'))
        if not isinstance(self.eq, (list, tuple)) or len(self.eq) > MAX_EQ:
            raise FirLatencyError(f'eq: must be a list of at most {MAX_EQ} entries')
        put('eq', tuple(_check_eq(entry, index) for index, entry in enumerate(self.eq)))
        if not isinstance(self.delays_ms, (list, tuple)) or len(self.delays_ms) not in (0, self.channels):
            raise FirLatencyError('delays_ms: must be a list with one delay per channel, or empty')
        put('delays_ms', tuple(_number(value, f'delays_ms[{index}]', DELAY_MS, ' ms')
                               for index, value in enumerate(self.delays_ms)))


def parse_plan(value):
    """A checked ``Plan`` from a dict (or ``Plan``). Unknown fields are refused by name."""
    if isinstance(value, Plan):
        return value
    _known(value, 'plan', [field.name for field in dataclasses.fields(Plan)])
    return Plan(**value)


# ---- model ---------------------------------------------------------------------------------------
def frequency_resolution_hz(num_taps, sample_rate_hz):
    return sample_rate_hz / num_taps


def max_resolvable_q(freq_hz, num_taps, sample_rate_hz):
    """A peak of quality Q is freq / Q wide, and is resolved if that is at least one step of the FIR grid."""
    return freq_hz / frequency_resolution_hz(num_taps, sample_rate_hz)


def min_taps_for_resolution(sample_rate_hz, resolution_hz=MODAL_RESOLUTION_HZ):
    return math.ceil(sample_rate_hz / resolution_hz)


def fir_group_delay_ms(phase_mode, num_taps, sample_rate_hz):
    """The constant delay a FIR filter adds to the whole signal.

    Hybrid has that of linear phase: its low band has minimum phase, but must wait for the linear-phase mid band."""
    return 1000.0 * (num_taps - 1) / (2 * sample_rate_hz) if phase_mode in DELAYED_MODES else 0.0


def chunk_latency_ms(chunksize, sample_rate_hz):
    return 1000.0 * chunksize / sample_rate_hz


def prering_ms(lowest_corrected_hz):
    """Half a period of the lowest corrected frequency."""
    return 1000.0 / (2.0 * lowest_corrected_hz)


def estimate_cpu_percent(plan):
    """ESTIMATE of the load of one core in percent; it can be above 100. Every channel has its own filters."""
    mflops, wake_us = PLATFORMS[plan.cpu_platform]
    taps = 0 if plan.phase_mode == 'iir_biquad_only' else plan.num_taps
    per_sample = plan.channels * (fir_flops_per_sample(taps, plan.chunksize, 'partitioned')
                                  + len(plan.eq) * BIQUAD_FLOPS + LIMITER_FLOPS + 2 * CONVERSION_FLOPS)
    return 100 * (per_sample * plan.sample_rate_hz / (mflops * 1e6)
                  + wake_us * 1e-6 * plan.sample_rate_hz / plan.chunksize)


def cpu_status(percent):
    return 'CRITICAL' if percent > CPU_CRITICAL_PERCENT else 'WARN' if percent > CPU_WARN_PERCENT else 'OK'


def _latency(plan):
    parts = {'source_codec_ms': plan.source_codec_ms, 'pipewire_buffer_ms': plan.pipewire_buffer_ms,
             'camilladsp_chunk_ms': chunk_latency_ms(plan.chunksize, plan.sample_rate_hz),
             'fir_group_delay_ms': fir_group_delay_ms(plan.phase_mode, plan.num_taps, plan.sample_rate_hz),
             'dac_ms': plan.dac_ms}
    return parts, round(math.fsum(parts.values()), 9)


def analyze(value):
    """The report on a plan, with its configuration. Unsafe or invalid values raise FirLatencyError."""
    plan = parse_plan(value)
    rate, taps, fir = plan.sample_rate_hz, plan.num_taps, plan.phase_mode != 'iir_biquad_only'
    df = frequency_resolution_hz(taps, rate) if fir else None
    parts, total = _latency(plan)
    target, ring = LATENCY_TARGETS_MS[plan.use_case], prering_ms(plan.lowest_corrected_hz)
    risk = plan.phase_mode == 'linear_phase' and plan.lowest_corrected_hz < PRERINGING_BELOW_HZ
    cpu = estimate_cpu_percent(plan)
    without_fir = round(total - parts['fir_group_delay_ms'], 9)
    delay = max(plan.delays_ms, default=0.0)
    flags, advice = [], []

    def flag(level, code, message, recommendation):
        flags.append({'level': level, 'code': code, 'message': message})
        advice.append(recommendation)

    if total > target:
        flag('FAIL', 'LATENCY_BUDGET_EXCEEDED',
             f'{total:.2f} ms is above the {target:g} ms of {plan.use_case}.',
             f'Without the FIR group delay the total is {without_fir:.2f} ms: use minimum_phase or iir_biquad_only.'
             if parts['fir_group_delay_ms'] and without_fir <= target else
             'Shorten the largest parts of the latency: the codec, the buffers or the FIR filter.')
    elif total + delay > target:
        flag('WARN', 'CHANNEL_DELAY_OVER_BUDGET',
             f'With the largest channel delay of {delay:g} ms the total is above the {target:g} ms of {plan.use_case}.',
             'Use only the difference between the channels as delay, so that one channel has 0 ms.')
    if risk:
        flag('WARN', 'AUDIBLE_PRERINGING_RISK',
             f'Linear phase down to {plan.lowest_corrected_hz:g} Hz rings {ring:.2f} ms or more before a transient; '
             f'pre-masking hides about {PRE_MASKING_MS:g} ms.',
             'Use minimum_phase or iir_biquad_only below the Schroeder frequency (about 200 Hz in a garage).')
    status = cpu_status(cpu)
    if status != 'OK':
        critical = status == 'CRITICAL'
        flag('FAIL' if critical else 'WARN', f'CPU_{status}',
             f'The estimated load of {cpu:.1f} % of one core is above '
             f'{CPU_CRITICAL_PERCENT if critical else CPU_WARN_PERCENT:g} %'
             + (': dropouts are likely.' if critical else ': little headroom is left.'),
             'Use a larger chunksize, fewer taps, a lower sample rate or IIR filters, and measure the real load.')
    if fir and df > MODAL_RESOLUTION_HZ and plan.lowest_corrected_hz < PRERINGING_BELOW_HZ:
        flag('WARN', 'COARSE_BASS_RESOLUTION',
             f'A step of {df:.2f} Hz is too coarse for room modes; {MODAL_RESOLUTION_HZ:g} Hz or less is needed.',
             f'Use at least {min_taps_for_resolution(rate)} taps, or IIR filters for the bass.')

    config = build_camilladsp_config(plan)
    lint = lint_dsp_config(config)
    verdict = max((item['level'] for item in flags), key=VERDICTS.index, default='PASS')
    return {
        'schema_version': SCHEMA_VERSION, 'report': 'fir_convolution_latency', 'applied': False,
        'live_sound_changed': False, 'verdict': verdict, 'ok': verdict != 'FAIL',
        'inputs': json.loads(json.dumps(dataclasses.asdict(plan))),
        'resolution': {
            'applicable': fir, 'df_hz': df,
            'max_resolvable_q_at_target': max_resolvable_q(plan.target_modal_hz, taps, rate) if fir else None,
            'min_taps_needed': min_taps_for_resolution(rate), 'min_taps_resolution_hz': MODAL_RESOLUTION_HZ,
            'meets_modal_resolution': df <= MODAL_RESOLUTION_HZ if fir else None},
        'prering': {
            't_prering_ms': ring, 'pre_masking_ms': PRE_MASKING_MS, 'applicable': plan.phase_mode == 'linear_phase',
            'exceeds_pre_masking': plan.phase_mode == 'linear_phase' and ring > PRE_MASKING_MS,
            'audible_prering_risk': risk},
        'cpu': {'platform': plan.cpu_platform, 'load_percent': round(cpu, 4), 'status': status},
        'latency': {
            **parts, 'total_ms': total, 'use_case': plan.use_case, 'target_ms': target, 'pass': total <= target,
            'margin_ms': round(target - total, 9), 'total_without_fir_delay_ms': without_fir,
            'max_channel_delay_ms': delay,
            'all_use_cases': {name: {'target_ms': limit, 'pass': total <= limit}
                              for name, limit in LATENCY_TARGETS_MS.items()}},
        'flags': flags, 'recommendations': advice,
        'lint': {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']},
        'config': config, 'yaml': emit_camilladsp_yaml(plan, config),
        'config_note': CONFIG_NOTE, 'estimate_note': ESTIMATE_NOTE, 'safety_note': SAFETY_NOTE}


# ---- configuration -------------------------------------------------------------------------------
def build_camilladsp_config(value):
    """The IIR configuration as a dict: channel n to output n, each with trim, EQ, delay and, last, a limiter.

    The device names are placeholders. A result that dsp_linter does not pass without a warning is refused."""
    plan = parse_plan(value)
    filters, shared = {}, []
    if plan.fir_gain_db:
        filters['trim'] = {'type': 'Gain', 'parameters': {'gain': plan.fir_gain_db, 'inverted': False, 'mute': False}}
        shared.append('trim')
    for index, entry in enumerate(plan.eq, 1):
        shared.append(f'eq_{index}')
        filters[shared[-1]] = {'type': 'Biquad', 'parameters': {
            'type': entry['type'], 'freq': entry['freq_hz'], 'q': entry['q'], 'gain': entry['gain_db']}}
    chains = [list(shared) for _ in range(plan.channels)]
    for index, delay in enumerate(plan.delays_ms):
        if delay:
            filters[f'delay_{index}'] = {'type': 'Delay', 'parameters': {
                'delay': delay, 'unit': 'ms', 'subsample': True}}
            chains[index].append(f'delay_{index}')
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': plan.limiter_dbfs, 'soft_clip': False}}

    def device(name):
        return {'type': 'Alsa', 'channels': plan.channels, 'device': name, 'format': 'S32_LE'}

    config = {
        'devices': {'samplerate': plan.sample_rate_hz, 'chunksize': plan.chunksize, 'queuelimit': QUEUELIMIT,
                    'volume_limit': 0.0, 'capture': device('hw:CAPTURE_PLACEHOLDER'),
                    'playback': device('hw:PLAYBACK_PLACEHOLDER')},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [index], 'names': [*names, 'limiter']}
                     for index, names in enumerate(chains)]}
    lint = lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise FirLatencyError('dsp_linter does not pass the configuration: '
                              + ' '.join([*lint['violations'], *lint['warnings']]), 'lint_refused')
    return config


def emit_camilladsp_yaml(value, config=None):
    """The configuration as YAML text, with notes for the reader."""
    plan = parse_plan(value)
    notes = [f'IIR chain, {plan.channels} channels at {plan.sample_rate_hz} Hz, chunksize {plan.chunksize}.',
             *([] if plan.phase_mode == 'iir_biquad_only' else
               [f'The {plan.phase_mode} FIR filter of {plan.num_taps} taps that was judged is NOT in here.']),
             'Replace both device names, and set the format and channel counts of your interface.',
             'Every channel is full range: add your crossover and protective high-passes for active speakers.',
             'Never boost, and never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config or build_camilladsp_config(plan)), ''])


# ---- presets -------------------------------------------------------------------------------------
_MODE_CUT = {'type': 'Peaking', 'freq_hz': 42.0, 'q': 4.0, 'gain_db': -6.0}
_BASS_SHELF = {'type': 'Lowshelf', 'freq_hz': 90.0, 'q': 0.7, 'gain_db': -2.0}

# The codec, PipeWire and DAC times are typical assumptions; replace them with your own.
PRESETS = {
    'spotify_iir_low_latency_48k': {
        'description': 'Spotify with biquads only on a Pi 4',
        'plan': {'chunksize': 256, 'target_modal_hz': 42.0, 'source_codec_ms': 150.0, 'pipewire_buffer_ms': 21.333,
                 'dac_ms': 1.0, 'eq': [_MODE_CUT, _BASS_SHELF]}},
    'garage_tv_lipsync_check_min_phase': {
        'description': 'TV sound with a minimum-phase FIR on a mini PC',
        'plan': {'num_taps': 16384, 'chunksize': 256, 'phase_mode': 'minimum_phase', 'target_modal_hz': 42.0,
                 'cpu_platform': 'mini_pc_x86', 'use_case': 'garage_tv_video', 'source_codec_ms': 10.0,
                 'pipewire_buffer_ms': 10.667, 'dac_ms': 1.0, 'eq': [_MODE_CUT]}},
    'heavy_16k_linear_fir_prering_warning': {
        'description': 'TV sound with a 16384-tap linear-phase FIR: pre-ringing and late sound',
        'plan': {'num_taps': 16384, 'chunksize': 1024, 'phase_mode': 'linear_phase', 'target_modal_hz': 42.0,
                 'use_case': 'garage_tv_video', 'source_codec_ms': 10.0, 'pipewire_buffer_ms': 10.667,
                 'dac_ms': 1.0, 'eq': [_MODE_CUT]}},
    'raspberry_pi_96k_cpu_budget_check': {
        'description': 'Four long minimum-phase FIR filters at 96 kHz on a Pi 4',
        'plan': {'sample_rate_hz': 96000, 'num_taps': 131072, 'chunksize': 512, 'channels': 4,
                 'phase_mode': 'minimum_phase', 'source_codec_ms': 150.0, 'pipewire_buffer_ms': 21.333,
                 'dac_ms': 1.0, 'eq': [_MODE_CUT]}},
    'unsafe_non_pow2_chunksize': {
        'description': 'A chunksize of 1000, which is refused',
        'plan': {'chunksize': 1000}},
    'unsafe_positive_fir_gain': {
        'description': 'A FIR filter with 3 dB of gain, which is refused',
        'plan': {'num_taps': 16384, 'phase_mode': 'minimum_phase', 'fir_gain_db': 3.0}},
}


def preset_plan(name):
    """A copy of the plan of a preset, not checked yet."""
    if not isinstance(name, str) or name not in PRESETS:
        raise FirLatencyError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name]['plan'])


def list_presets():
    rows = []
    for name, preset in PRESETS.items():
        try:
            verdict = analyze(preset_plan(name))['verdict']
        except FirLatencyError:
            verdict = 'REFUSED'
        rows.append({'name': name, 'verdict': verdict, 'description': preset['description']})
    return rows


# ---- command line --------------------------------------------------------------------------------
def _presets_text(rows):
    return '\n'.join(f"{row['name']:<38}{row['verdict']:<9}{row['description']}" for row in rows)


def _report_text(report):
    plan, latency, cpu = report['inputs'], report['latency'], report['cpu']
    resolution, ring = report['resolution'], report['prering']
    fir = f"{plan['num_taps']} taps, " if resolution['applicable'] else ''
    lines = [f"{report['verdict']}: {plan['phase_mode']}, {fir}{plan['sample_rate_hz']} Hz, "
             f"chunksize {plan['chunksize']}, {plan['channels']} channels"]
    if resolution['applicable']:
        lines.append(f"Resolution: {resolution['df_hz']:.3f} Hz; at {plan['target_modal_hz']:g} Hz peaks up to "
                     f"Q {resolution['max_resolvable_q_at_target']:.1f}; {resolution['min_taps_resolution_hz']:g} Hz "
                     f"needs {resolution['min_taps_needed']} taps")
    else:
        lines.append('Resolution: not limited by taps (biquads)')
    lines.append(f"Pre-ringing: {ring['t_prering_ms']:.2f} ms at {plan['lowest_corrected_hz']:g} Hz, "
                 f"{'AUDIBLE RISK' if ring['audible_prering_risk'] else 'no risk'}" if ring['applicable'] else
                 'Pre-ringing: none in the bass with this phase mode')
    lines += [f"CPU (estimate): {cpu['load_percent']:.1f} % of one core of {cpu['platform']}, {cpu['status']}",
              'Latency:']
    lines += [f'  {name:<22}{latency[name]:>9.3f} ms' for name in (
        'source_codec_ms', 'pipewire_buffer_ms', 'camilladsp_chunk_ms', 'fir_group_delay_ms', 'dac_ms', 'total_ms')]
    lines += [f"  {'pass' if item['pass'] else 'FAIL'}  {name} (at most {item['target_ms']:g} ms)"
              + (' <- selected' if name == latency['use_case'] else '')
              for name, item in latency['all_use_cases'].items()]
    lines += [f"[{item['level']}] {item['code']}: {item['message']}" for item in report['flags']]
    lines += [f'Advice: {text}' for text in report['recommendations']]
    return '\n'.join([*lines, report['estimate_note'], report['safety_note']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.fir_convolution_latency_engine', allow_abbrev=False,
                     description='FIR resolution, pre-ringing, CPU load and lip-sync latency. Read-only.',
                     epilog='Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid or unsafe input.')
    base = parser.add_mutually_exclusive_group(required=True)
    base.add_argument('--preset', metavar='NAME', help='a built-in plan; see --list-presets')
    base.add_argument('--input', metavar='FILE', help='a plan as a JSON object')
    base.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--yaml', action='store_true',
                        help='print only the CamillaDSP configuration; the exit status stays that of the report')
    return parser


def main(argv=None):
    """Print the report on a plan. 0 is PASS or WARN, 1 FAIL, 2 invalid or unsafe input."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        if options.yaml:
            parser.error('--yaml needs --preset or --input')
        rows = list_presets()
        print(json.dumps(rows, indent=2) if options.json else _presets_text(rows))
        return 0
    try:
        if options.preset is not None:
            plan = preset_plan(options.preset)
        else:
            try:
                plan = read_json_file(options.input, 'input', MAX_INPUT_BYTES)
            except TargetCurveError as error:
                raise FirLatencyError(str(error), error.code) from None
        report = analyze(plan)
    except FirLatencyError as error:
        if options.json:
            print(json.dumps({'error': error_payload(error)}, indent=2, allow_nan=False))
        else:
            print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
