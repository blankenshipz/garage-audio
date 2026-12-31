"""CPU, latency, memory and xrun budget of a CamillaDSP pipeline, and safe configurations for it (stdlib only).

``analyze_pipeline`` judges a pipeline on one hardware tier, ``pipeline_latency`` looks at the latency alone,
``compare_tiers`` runs all tiers, and ``build_camilladsp_config`` and ``emit_camilladsp_yaml`` make a cut-only
configuration for stereo, 2.1 or bi-amp that ``dsp_linter`` passes without a warning.

Latency is arithmetic: chunksize * queuelimit / fs for the buffers, (taps - 1) / (2 fs) for a linear-phase FIR and
half the sinc length for the resampler. It does not include converters, drivers or the device buffers of ALSA.

CPU, memory and resampler figures are ESTIMATES from the constants below. They were not measured or benchmarked on
any hardware. Measure the real load on the target (CamillaDSP reports its processing load) before relying on them.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import dataclasses
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multisub_optimizer_engine import (DELAY_MS, LIMITER_DBFS, MAX_PLAY_MIN, MONO_LEG_DB, SUBSONIC_FACTOR,
                                        SUBSONIC_MIN_HZ, to_yaml)

SCHEMA_VERSION = 1

# ---- choices and limits of a pipeline. Both ends are allowed; anything outside is refused, never clamped.
SAMPLE_RATES_HZ = (44100, 48000, 96000, 192000)
CHUNKSIZE, QUEUELIMIT, CHANNELS = (16, 65536), (1, 64), (1, 32)
BIQUADS, FIR_TAPS, FIR_CHANNELS, MIXER_PORTS, STAGES = (0, 4096), (0, 1_048_576), (0, 32), (0, 32), (0, 64)
FIR_METHODS = ('partitioned', 'direct')
MODES = ('music', 'video')                  # video is also TV: lip sync matters

# ---- thresholds. All "above" rules are strict: a value on the threshold does not trip.
CPU_WARN_PERCENT, CPU_FAIL_PERCENT = 50.0, 80.0
VIDEO_LATENCY_WARN_MS = 45.0
MIN_CHUNKSIZE = {44100: 128, 48000: 128, 96000: 512, 192000: 1024}

# ---- the estimate model
BIQUAD_FLOPS = 9                            # per sample: 5 multiplications, 4 additions
DIRECT_FIR_FLOPS_PER_TAP = 2                # per sample: one multiplication, one addition
FFT_FLOPS = 2.5                             # real FFT of n points: 2.5 n log2(n)
PARTITION_FLOPS_PER_BIN = 8                 # complex multiplication and addition
MIXER_FLOPS_PER_CELL = 2                    # per sample and cell of the matrix
LIMITER_FLOPS, COMPRESSOR_FLOPS = 8, 20     # per sample and stage
CONVERSION_FLOPS = 10                       # per sample and device channel, for the sample formats
# profile: (sinc length, interpolation points, oversampling). Assumed by this model under CamillaDSP's profile names;
# not checked against CamillaDSP.
RESAMPLERS = {'None': None, 'Fast': (128, 2, 1024), 'Balanced': (192, 3, 512), 'Accurate': (256, 4, 256)}
SAMPLE_BYTES = 8                            # 64-bit float
BIQUAD_BYTES = 128

# name: (effective single-core MFLOPS, wake-up cost per chunk in us, base memory in MB, chunksize at 48 kHz, queuelimit)
TIERS = {
    'raspberry-pi-4': (1000.0, 60.0, 16.0, 1024, 2),
    'raspberry-pi-5': (2500.0, 40.0, 16.0, 1024, 2),
    'intel-n100-mini-pc': (4000.0, 25.0, 20.0, 512, 2),
    'x86-64-desktop': (10000.0, 15.0, 24.0, 256, 2),
}
RATE_SCALE = {44100: 1, 48000: 1, 96000: 2, 192000: 4}     # keeps the chunk period of a tier at high rates
DEFAULT_TIER = 'raspberry-pi-4'

# ---- hard safety limits (DELAY_MS, LIMITER_DBFS, MAX_PLAY_MIN and the subsonic rule are shared with multisub)
EQ_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
EQ_FREQ_HZ, EQ_Q, EQ_GAIN_DB, MAX_EQ = (10.0, 20000.0), (0.1, 10.0), (-24.0, 0.0), 16
SHELF_MAX_Q = 0.7071
SWEEP_DBFS, IDENTIFY_DBFS = (-120.0, -12.0), (-120.0, -20.0)
TWEETER_HPF_HZ = (800.0, 20000.0)
CROSSOVER_HZ, PORT_TUNING_HZ, SUBSONIC_MAX_HZ = (40.0, 200.0), (10.0, 80.0), 100.0
LAYOUTS = ('stereo', '2.1', 'biamp')
DEFAULT_LIMITER_DBFS, DEFAULT_CROSSOVER_HZ = -1.0, 80.0

ESTIMATE_NOTE = 'CPU, memory and resampler latency are model estimates, not measurements on the hardware.'
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.'
VERDICTS = ('pass', 'warn', 'fail')


class BudgetError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise BudgetError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise BudgetError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0


def _choice(value, field, allowed):
    if type(value) not in (str, int) or value not in allowed:
        raise BudgetError(f"{field}: must be one of {', '.join(map(str, allowed))}")
    return value


@dataclasses.dataclass(frozen=True)
class Pipeline:
    """What runs. ``biquads``, ``limiters`` and ``compressors`` count stages over all channels, ``fir_taps`` is the
    length of the FIR filter on each of ``fir_channels``. A mixer of 0 by 0 is none."""
    sample_rate_hz: int = 48000
    chunksize: int = 1024
    queuelimit: int = 2
    capture_channels: int = 2
    playback_channels: int = 2
    biquads: int = 0
    fir_taps: int = 0
    fir_channels: int = 2
    fir_method: str = 'partitioned'
    resampler: str = 'None'
    mixer_inputs: int = 0
    mixer_outputs: int = 0
    limiters: int = 0
    compressors: int = 0
    mode: str = 'music'

    def __post_init__(self):
        if type(self.sample_rate_hz) is not int:
            raise BudgetError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
        _choice(self.sample_rate_hz, 'sample_rate_hz', SAMPLE_RATES_HZ)
        for field, limits in (('chunksize', CHUNKSIZE), ('queuelimit', QUEUELIMIT), ('capture_channels', CHANNELS),
                              ('playback_channels', CHANNELS), ('biquads', BIQUADS), ('fir_taps', FIR_TAPS),
                              ('fir_channels', FIR_CHANNELS), ('mixer_inputs', MIXER_PORTS),
                              ('mixer_outputs', MIXER_PORTS), ('limiters', STAGES), ('compressors', STAGES)):
            _whole(getattr(self, field), field, limits)
        _choice(self.fir_method, 'fir_method', FIR_METHODS)
        _choice(self.resampler, 'resampler', tuple(RESAMPLERS))
        _choice(self.mode, 'mode', MODES)
        if bool(self.mixer_inputs) != bool(self.mixer_outputs):
            raise BudgetError('mixer: inputs and outputs must both be 0, or both at least 1')
        if self.fir_taps and not self.fir_channels:
            raise BudgetError('fir_channels: must be at least 1 when fir_taps is not 0')


@dataclasses.dataclass(frozen=True)
class Settings:
    """What a configuration is made of, and the levels of a measuring session. There is no field that adds gain."""
    layout: str = 'stereo'
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    eq: tuple = ()
    crossover_hz: float = None
    sub_delay_ms: float = None
    port_tuning_hz: float = None
    subsonic_hpf_hz: float = None
    tweeter_hpf_hz: float = None
    sweep_ceiling_dbfs: float = SWEEP_DBFS[1]
    identify_ceiling_dbfs: float = IDENTIFY_DBFS[1]
    play_minutes: float = MAX_PLAY_MIN


def required_subsonic_hz(port_tuning_hz):
    return max(SUBSONIC_MIN_HZ, round(SUBSONIC_FACTOR * port_tuning_hz, 9))


def _check_eq(entry, index):
    field = f'eq[{index}]'
    if not isinstance(entry, dict) or set(entry) != {'type', 'freq_hz', 'q', 'gain_db'}:
        raise BudgetError(f'{field}: must have exactly type, freq_hz, q and gain_db')
    kind = _choice(entry['type'], f'{field}.type', EQ_TYPES)
    q = _number(entry['q'], f'{field}.q', (EQ_Q[0], EQ_Q[1] if kind == 'Peaking' else SHELF_MAX_Q))
    return {'type': kind, 'freq_hz': _number(entry['freq_hz'], f'{field}.freq_hz', EQ_FREQ_HZ, ' Hz'), 'q': q,
            'gain_db': _number(entry['gain_db'], f'{field}.gain_db', EQ_GAIN_DB, ' dB (EQ only cuts)')}


def parse_settings(value=None):
    """Checked ``Settings`` from a dict (or ``Settings``). Unknown keys are refused: none of them is applied."""
    if value is None:
        value = {}
    if isinstance(value, Settings):
        value = dataclasses.asdict(value)
    if not isinstance(value, dict):
        raise BudgetError('settings: must be an object')
    known = {field.name for field in dataclasses.fields(Settings)}
    if set(value) - known:
        raise BudgetError(f"settings: unknown field; the fields are {', '.join(sorted(known))}")
    values = {**dataclasses.asdict(Settings()), **value}
    layout = _choice(values['layout'], 'layout', LAYOUTS)
    values['limiter_dbfs'] = _number(values['limiter_dbfs'], 'limiter_dbfs', LIMITER_DBFS, ' dBFS')
    values['sweep_ceiling_dbfs'] = _number(values['sweep_ceiling_dbfs'], 'sweep_ceiling_dbfs', SWEEP_DBFS, ' dBFS')
    values['identify_ceiling_dbfs'] = _number(values['identify_ceiling_dbfs'], 'identify_ceiling_dbfs',
                                              IDENTIFY_DBFS, ' dBFS')
    values['play_minutes'] = _number(values['play_minutes'], 'play_minutes', (1.0, MAX_PLAY_MIN), ' min')
    if not isinstance(values['eq'], (list, tuple)) or len(values['eq']) > MAX_EQ:
        raise BudgetError(f'eq: must be a list of at most {MAX_EQ} entries')
    values['eq'] = tuple(_check_eq(entry, index) for index, entry in enumerate(values['eq']))

    sub_fields = ('crossover_hz', 'sub_delay_ms', 'port_tuning_hz', 'subsonic_hpf_hz')
    if layout != '2.1' and any(values[field] is not None for field in sub_fields):
        raise BudgetError(f"{', '.join(sub_fields)}: only for the layout 2.1")
    if layout != 'biamp' and values['tweeter_hpf_hz'] is not None:
        raise BudgetError('tweeter_hpf_hz: only for the layout biamp')
    if layout == 'biamp':
        if values['tweeter_hpf_hz'] is None:
            raise BudgetError(f'tweeter_hpf_hz: a bi-amp tweeter needs a high-pass at {TWEETER_HPF_HZ[0]:g} Hz or above')
        values['tweeter_hpf_hz'] = _number(values['tweeter_hpf_hz'], 'tweeter_hpf_hz', TWEETER_HPF_HZ, ' Hz')
    if layout == '2.1':
        given = values['crossover_hz']
        values['crossover_hz'] = _number(DEFAULT_CROSSOVER_HZ if given is None else given, 'crossover_hz',
                                         CROSSOVER_HZ, ' Hz')
        delay = values['sub_delay_ms']
        values['sub_delay_ms'] = _number(0.0 if delay is None else delay, 'sub_delay_ms', DELAY_MS, ' ms')
        tuning, subsonic = values['port_tuning_hz'], values['subsonic_hpf_hz']
        floor = SUBSONIC_MIN_HZ
        if tuning is not None:
            values['port_tuning_hz'] = tuning = _number(tuning, 'port_tuning_hz', PORT_TUNING_HZ, ' Hz')
            floor = required_subsonic_hz(tuning)
            if subsonic is None:
                raise BudgetError(f'subsonic_hpf_hz: a ported sub needs a subsonic high-pass at {floor:g} Hz or above')
        if subsonic is not None:
            values['subsonic_hpf_hz'] = _number(subsonic, 'subsonic_hpf_hz', (floor, SUBSONIC_MAX_HZ), ' Hz')
            if values['subsonic_hpf_hz'] >= values['crossover_hz']:
                raise BudgetError('subsonic_hpf_hz: must be below crossover_hz')
    return Settings(**values)


# ---- model ---------------------------------------------------------------------------------------
def buffer_latency_ms(chunksize, queuelimit, sample_rate_hz):
    return chunksize * queuelimit * 1000 / sample_rate_hz


def fir_group_delay_ms(taps, sample_rate_hz):
    """Of a linear-phase FIR filter; 0 without one."""
    return (taps - 1) * 1000 / (2 * sample_rate_hz) if taps else 0.0


def resampler_latency_ms(profile, sample_rate_hz):
    spec = RESAMPLERS[profile]
    return spec[0] * 1000 / (2 * sample_rate_hz) if spec else 0.0


def latency_breakdown(pipeline):
    """In ms. The total is summed in samples first, so that a value on a threshold is exact."""
    rate, spec, taps = pipeline.sample_rate_hz, RESAMPLERS[pipeline.resampler], pipeline.fir_taps
    samples = (pipeline.chunksize * pipeline.queuelimit + ((taps - 1) / 2 if taps else 0)
               + (spec[0] / 2 if spec else 0))
    return {'buffer_ms': buffer_latency_ms(pipeline.chunksize, pipeline.queuelimit, rate),
            'fir_group_delay_ms': fir_group_delay_ms(taps, rate),
            'resampler_ms': resampler_latency_ms(pipeline.resampler, rate),
            'total_ms': samples * 1000 / rate}


def fir_flops_per_sample(taps, chunksize, method):
    """One channel. Partitioned: uniform partitions of one chunk, FFTs of twice the chunk."""
    if not taps:
        return 0.0
    if method == 'direct':
        return float(DIRECT_FIR_FLOPS_PER_TAP * taps)
    size = 2 * chunksize
    transforms = 2 * FFT_FLOPS * size * math.log2(size)
    partitions = math.ceil(taps / chunksize)
    return (transforms + PARTITION_FLOPS_PER_BIN * partitions * (chunksize + 1)) / chunksize


def estimate_cpu_percent(pipeline, tier):
    """ESTIMATE of the load of one core, in percent; it can be above 100."""
    mflops, wake_us, *_ = TIERS[tier]
    p, spec = pipeline, RESAMPLERS[pipeline.resampler]
    per_sample = (p.biquads * BIQUAD_FLOPS
                  + p.fir_channels * fir_flops_per_sample(p.fir_taps, p.chunksize, p.fir_method)
                  + p.mixer_inputs * p.mixer_outputs * MIXER_FLOPS_PER_CELL
                  + p.limiters * LIMITER_FLOPS + p.compressors * COMPRESSOR_FLOPS
                  + (p.capture_channels + p.playback_channels) * CONVERSION_FLOPS
                  + (p.capture_channels * 2 * spec[0] * spec[1] if spec else 0))
    load = per_sample * p.sample_rate_hz / (mflops * 1e6)
    return 100 * (load + wake_us * 1e-6 * p.sample_rate_hz / p.chunksize)


def estimate_memory_mb(pipeline, tier):
    """ESTIMATE of the resident memory in MB (10^6 bytes)."""
    p, spec = pipeline, RESAMPLERS[pipeline.resampler]
    buffers = (p.capture_channels + p.playback_channels) * p.chunksize * (p.queuelimit + 2) * SAMPLE_BYTES
    fir = 0
    if p.fir_taps:
        if p.fir_method == 'direct':        # coefficients and history
            fir = p.fir_channels * p.fir_taps * 2 * SAMPLE_BYTES
        else:                               # complex spectra of the coefficients and of the input
            fir = p.fir_channels * math.ceil(p.fir_taps / p.chunksize) * (p.chunksize + 1) * 4 * SAMPLE_BYTES
    table = spec[0] * spec[2] * SAMPLE_BYTES if spec else 0
    return TIERS[tier][2] + (buffers + fir + table + p.biquads * BIQUAD_BYTES) / 1e6


def budget_flags(*, cpu_percent=None, latency_ms, mode, chunksize, sample_rate_hz):
    """The thresholds, as a list of {'level', 'code', 'message'}. Without ``cpu_percent``, CPU is not judged."""
    flags = []

    def flag(level, code, message):
        flags.append({'level': level, 'code': code, 'message': message})

    if cpu_percent is not None and cpu_percent > CPU_FAIL_PERCENT:
        flag('fail', 'xrun_risk', f'Estimated CPU is above {CPU_FAIL_PERCENT:g} %: xruns are likely.')
    elif cpu_percent is not None and cpu_percent > CPU_WARN_PERCENT:
        flag('warn', 'cpu_high', f'Estimated CPU is above {CPU_WARN_PERCENT:g} %: little headroom is left.')
    if mode == 'video' and latency_ms > VIDEO_LATENCY_WARN_MS:
        flag('warn', 'lip_sync', f'Latency is above {VIDEO_LATENCY_WARN_MS:g} ms in video mode: lip sync will suffer.')
    if chunksize < MIN_CHUNKSIZE[sample_rate_hz]:
        flag('warn', 'chunksize_small', f'chunksize is below {MIN_CHUNKSIZE[sample_rate_hz]} at {sample_rate_hz} Hz.')
    return flags


def _verdict(flags):
    return max((item['level'] for item in flags), key=VERDICTS.index, default='pass')


def _report(kind, verdict, **parts):
    return {'schema_version': SCHEMA_VERSION, 'report': kind, 'applied': False, 'live_sound_changed': False,
            'verdict': verdict, 'ok': verdict != 'fail', **parts, 'estimate_note': ESTIMATE_NOTE,
            'safety_note': SAFETY_NOTE}


def _tier(tier):
    return _choice(tier, 'tier', tuple(TIERS))


def analyze_pipeline(pipeline, tier=DEFAULT_TIER):
    _tier(tier)
    latency = latency_breakdown(pipeline)
    cpu = estimate_cpu_percent(pipeline, tier)
    period = pipeline.chunksize * 1000 / pipeline.sample_rate_hz
    flags = budget_flags(cpu_percent=cpu, latency_ms=latency['total_ms'], mode=pipeline.mode,
                         chunksize=pipeline.chunksize, sample_rate_hz=pipeline.sample_rate_hz)
    return _report('analyze', _verdict(flags), tier=tier, pipeline=dataclasses.asdict(pipeline),
                   latency={key: round(value, 4) for key, value in latency.items()},
                   estimate={'cpu_percent': round(cpu, 4),
                             'memory_mb': round(estimate_memory_mb(pipeline, tier), 4),
                             'chunk_period_ms': round(period, 4),
                             'processing_ms_per_chunk': round(period * cpu / 100, 4),
                             'xrun_headroom_percent': round(100 - cpu, 4)},
                   flags=flags)


def pipeline_latency(pipeline):
    latency = latency_breakdown(pipeline)
    flags = budget_flags(latency_ms=latency['total_ms'], mode=pipeline.mode, chunksize=pipeline.chunksize,
                         sample_rate_hz=pipeline.sample_rate_hz)
    return _report('latency', _verdict(flags), pipeline=dataclasses.asdict(pipeline),
                   latency={key: round(value, 4) for key, value in latency.items()}, flags=flags)


def compare_tiers(pipeline):
    """The same pipeline on every tier. The verdict is the worst one."""
    reports = [analyze_pipeline(pipeline, tier) for tier in TIERS]
    verdict = max((item['verdict'] for item in reports), key=VERDICTS.index)
    return _report('compare', verdict, pipeline=dataclasses.asdict(pipeline),
                   tiers=[{key: item[key] for key in ('tier', 'verdict', 'estimate', 'flags')} for item in reports])


# ---- configuration -------------------------------------------------------------------------------
def tier_buffers(tier, sample_rate_hz):
    """(chunksize, queuelimit) of a tier at a sample rate."""
    _tier(tier)
    _choice(sample_rate_hz, 'sample_rate_hz', SAMPLE_RATES_HZ)
    return TIERS[tier][3] * RATE_SCALE[sample_rate_hz], TIERS[tier][4]


def _biquad(kind, **parameters):
    return {'type': 'Biquad', 'parameters': {'type': kind, **parameters}}


def _combo(kind, freq, order=4):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _layout(settings):
    """(filters, mixer or None, output labels, filter names for each output)."""
    filters, shared = {}, []
    for index, entry in enumerate(settings.eq):
        shared.append(f'eq_{index + 1}')
        filters[shared[-1]] = _biquad(entry['type'], freq=entry['freq_hz'], q=entry['q'], gain=entry['gain_db'])

    def route(channel, gain=0.0):
        return {'channel': channel, 'gain': gain, 'inverted': False}

    if settings.layout == 'stereo':
        labels, chains, routes = ['left', 'right'], [shared, shared], None
    elif settings.layout == '2.1':
        filters['main_highpass'] = _combo('LinkwitzRileyHighpass', settings.crossover_hz)
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', settings.crossover_hz)
        sub = ['sub_lowpass', *shared]
        if settings.subsonic_hpf_hz is not None:
            filters['sub_subsonic'] = _combo('ButterworthHighpass', settings.subsonic_hpf_hz)
            sub.insert(0, 'sub_subsonic')
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {
            'delay': settings.sub_delay_ms, 'unit': 'ms', 'subsample': True}}
        labels, main = ['left', 'right', 'sub'], ['main_highpass', *shared]
        chains = [main, main, [*sub, 'sub_delay']]
        # The two legs of the mono sum are at -6.02 dB, so that they never add up to more than 0 dB.
        routes = [[route(0)], [route(1)], [route(0, MONO_LEG_DB), route(1, MONO_LEG_DB)]]
    else:
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', settings.tweeter_hpf_hz)
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', settings.tweeter_hpf_hz)
        labels = ['woofer_left', 'woofer_right', 'tweeter_left', 'tweeter_right']
        woofer, tweeter = ['woofer_lowpass', *shared], ['tweeter_highpass', *shared]
        chains = [woofer, woofer, tweeter, tweeter]
        routes = [[route(0)], [route(1)], [route(0)], [route(1)]]
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': settings.limiter_dbfs, 'soft_clip': False}}
    mixer = None if routes is None else {
        'channels': {'in': 2, 'out': len(labels)}, 'labels': labels,
        'mapping': [{'dest': index, 'sources': sources} for index, sources in enumerate(routes)]}
    return filters, mixer, labels, [[*chain, 'limiter'] for chain in chains]


def lint_config(settings, config):
    """The report of dsp_linter with the protection this layout needs."""
    settings = parse_settings(settings)
    options = {'speaker_mode': settings.layout}
    if settings.layout == 'biamp':
        options['tweeter_channels'] = [2, 3]
    if settings.port_tuning_hz is not None:
        options.update(ported_sub_channels=[2], port_tuning_hz=settings.port_tuning_hz)
    return lint_dsp_config(config, **options)


def build_camilladsp_config(settings=None, tier=DEFAULT_TIER, sample_rate_hz=48000):
    """A CamillaDSP configuration as a dict. Unsafe settings, and a result that dsp_linter does not pass without a
    warning, raise BudgetError. The two device names are placeholders.

    This checks safety and lint, NOT the CPU or latency budget: use ``dsp_config_report`` for that."""
    settings = parse_settings(settings)
    chunksize, queuelimit = tier_buffers(tier, sample_rate_hz)
    filters, mixer, labels, chains = _layout(settings)

    def device(name, channels):
        return {'type': 'Alsa', 'channels': channels, 'device': name, 'format': 'S32_LE'}

    config = {
        'devices': {'samplerate': sample_rate_hz, 'chunksize': chunksize, 'queuelimit': queuelimit,
                    'volume_limit': 0.0, 'capture': device('hw:CAPTURE_PLACEHOLDER', 2),
                    'playback': device('hw:PLAYBACK_PLACEHOLDER', len(labels))},
        'filters': filters,
        **({} if mixer is None else {'mixers': {'layout': mixer}}),
        'pipeline': [*([] if mixer is None else [{'type': 'Mixer', 'name': 'layout'}]),
                     *({'type': 'Filter', 'channels': [index], 'names': names}
                       for index, names in enumerate(chains))]}
    lint = lint_config(settings, config)
    if lint['verdict'] != 'pass' or lint['warnings']:
        raise BudgetError('dsp_linter does not pass the configuration: '
                          + ' '.join([*lint['violations'], *lint['warnings']]), 'lint_refused')
    return config


def config_pipeline(config, mode='music'):
    """The ``Pipeline`` of a configuration from ``build_camilladsp_config``."""
    def sections(item):
        return {'Biquad': 1, 'BiquadCombo': item['parameters'].get('order', 0) // 2}.get(item['type'], 0)

    steps, devices = config['pipeline'], config['devices']
    used = [config['filters'][name] for step in steps if step['type'] == 'Filter' for name in step['names']]
    mixers = [config['mixers'][step['name']]['channels'] for step in steps if step['type'] == 'Mixer']
    return Pipeline(
        sample_rate_hz=devices['samplerate'], chunksize=devices['chunksize'], queuelimit=devices['queuelimit'],
        capture_channels=devices['capture']['channels'], playback_channels=devices['playback']['channels'],
        biquads=sum(map(sections, used)), limiters=sum(item['type'] == 'Limiter' for item in used),
        compressors=sum(config['processors'][step['name']]['type'] == 'Compressor'
                        for step in steps if step['type'] == 'Processor'),
        mixer_inputs=sum(item['in'] for item in mixers), mixer_outputs=sum(item['out'] for item in mixers), mode=mode)


def emit_camilladsp_yaml(settings=None, tier=DEFAULT_TIER, sample_rate_hz=48000):
    """The configuration of ``build_camilladsp_config`` as YAML text, with the same refusals.

    This checks safety and lint, NOT the CPU or latency budget: use ``dsp_config_report`` for that."""
    settings = parse_settings(settings)
    config = build_camilladsp_config(settings, tier, sample_rate_hz)
    notes = [f'Layout {settings.layout} for {tier} at {sample_rate_hz} Hz. CPU figures are estimates.',
             'Replace both device names, and set the format and channel counts of your interface.',
             f'Session limits, which CamillaDSP does not enforce: sweep {settings.sweep_ceiling_dbfs:g} dBFS, '
             f'identify {settings.identify_ceiling_dbfs:g} dBFS, play {settings.play_minutes:g} min.',
             'Never boost, and never remove a limiter or a high-pass.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def _omitted(workload, config):
    """What a workload budgets that the generated configuration does not hold, with counts."""
    built, parts = config_pipeline(config), []
    counts = [(noun, getattr(workload, field), getattr(built, field)) for field, noun in (
        ('biquads', 'biquads'), ('compressors', 'compressors'), ('limiters', 'limiters'),
        ('capture_channels', 'capture channels'), ('playback_channels', 'playback channels'))]
    counts.append(('mixer cells', workload.mixer_inputs * workload.mixer_outputs,
                   built.mixer_inputs * built.mixer_outputs))
    parts += [f'{meant - held} of {meant} budgeted {noun}' for noun, meant, held in counts if meant > held]
    if workload.fir_taps and not any(item['type'] == 'Conv' for item in config['filters'].values()):
        parts.append(f'FIR filters ({workload.fir_taps} taps on each of {workload.fir_channels} channels, '
                     f'{workload.fir_method})')
    if workload.resampler != 'None' and 'resampler' not in config['devices']:
        parts.append(f'the {workload.resampler} resampler')
    if (workload.chunksize, workload.queuelimit) != (built.chunksize, built.queuelimit):
        parts.append(f'buffers of chunksize {workload.chunksize} x queuelimit {workload.queuelimit} '
                     f'(the YAML has {built.chunksize} x {built.queuelimit} of the tier)')
    return parts


def _pipeline(values):
    """A ``Pipeline`` from a dict of its fields. An unknown field is refused by name."""
    if not isinstance(values, dict):
        raise BudgetError('pipeline: must be an object')
    unknown = set(values) - {field.name for field in dataclasses.fields(Pipeline)}
    if unknown:
        raise BudgetError(f"pipeline: unknown field {', '.join(sorted(repr(key)[:60] for key in unknown))}")
    return Pipeline(**values)


def dsp_config_report(settings=None, tier=DEFAULT_TIER, sample_rate_hz=48000, mode='music', workload=None):
    """The configuration with its budget. A budget that fails gets no configuration.

    ``workload`` is a dict of ``Pipeline`` fields for what is meant to run, such as that of a preset. It is judged too,
    at this tier, sample rate and mode, with no fewer stages and channels than the configuration has. The verdict is
    the worse of the two."""
    settings = parse_settings(settings)
    config = build_camilladsp_config(settings, tier, sample_rate_hz)
    built = config_pipeline(config, mode)
    budget = analyze_pipeline(built, tier)
    judged, omitted, extra = [budget], [], {}
    if workload is not None:
        if isinstance(workload, dict):              # anything else is refused by _pipeline
            workload = {**workload, 'sample_rate_hz': sample_rate_hz, 'mode': mode}
        meant = _pipeline(workload)
        meant = dataclasses.replace(meant, **{
            field: max(getattr(meant, field), getattr(built, field))
            for field in ('capture_channels', 'playback_channels', 'biquads', 'mixer_inputs', 'mixer_outputs',
                          'limiters', 'compressors')})
        extra['workload_budget'] = analyze_pipeline(meant, tier)
        judged.insert(0, extra['workload_budget'])
        omitted = _omitted(meant, config)
    verdict = max((item['verdict'] for item in judged), key=VERDICTS.index)
    flags = list({item['code']: item for report in judged for item in report['flags']}.values())
    if verdict == 'fail':
        reasons = ' '.join(item['message'] for item in flags if item['level'] == 'fail')
        extra.update(refused=True, error={'code': 'budget_fail',
                                          'message': f'no YAML, the budget of this pipeline fails. {reasons}'})
    else:
        extra.update(config=config, yaml=emit_camilladsp_yaml(settings, tier, sample_rate_hz))
    return _report('dsp-config', verdict, tier=tier, layout=settings.layout,
                   settings=json.loads(json.dumps(dataclasses.asdict(settings))), budget=budget, flags=flags,
                   omitted=omitted, **extra)


# ---- presets -------------------------------------------------------------------------------------
def _preset(description, tier, settings=None, **pipeline):
    return {'description': description, 'tier': tier, 'settings': settings or {}, 'pipeline': pipeline}


_PEQ = {'type': 'Peaking', 'freq_hz': 63.0, 'q': 2.0, 'gain_db': -4.0}

PRESETS = {
    'n100-2p1-iir-48k': _preset(
        '2.1 with IIR crossover on an N100', 'intel-n100-mini-pc', {'layout': '2.1', 'eq': [_PEQ]},
        chunksize=512, playback_channels=3, biquads=15, mixer_inputs=2, mixer_outputs=3, limiters=3),
    'n100-biamp-fir-48k': _preset(
        'Bi-amp with 4096-tap FIR on an N100, for music', 'intel-n100-mini-pc',
        {'layout': 'biamp', 'tweeter_hpf_hz': 2200.0},
        chunksize=1024, playback_channels=4, biquads=8, fir_taps=4096, fir_channels=4, mixer_inputs=2,
        mixer_outputs=4, limiters=4),
    'pi5-stereo-iir-48k': _preset(
        'Stereo with a few biquads on a Pi 5', 'raspberry-pi-5', {'eq': [_PEQ]},
        biquads=20, limiters=2),
    'pi4-heavy-fir-96k-warn': _preset(
        'Six long FIR filters at 96 kHz on a Pi 4', 'raspberry-pi-4',
        chunksize=1024, queuelimit=4, sample_rate_hz=96000, playback_channels=6, fir_taps=131072, fir_channels=6,
        mixer_inputs=2, mixer_outputs=6, limiters=6),
    'low-latency-tv-garage': _preset(
        'Short buffers for TV sound on an N100', 'intel-n100-mini-pc',
        chunksize=256, biquads=12, limiters=2, mode='video'),
    'oversized-chunk-lipsync-warn': _preset(
        'Very long buffers in video mode', 'raspberry-pi-5',
        chunksize=4096, queuelimit=4, biquads=12, limiters=2, mode='video'),
    'xrun-overload-192k-fail': _preset(
        'Direct FIR on 8 channels at 192 kHz on a Pi 4', 'raspberry-pi-4',
        sample_rate_hz=192000, playback_channels=8, fir_taps=8192, fir_channels=8, fir_method='direct',
        resampler='Accurate', limiters=8),
    'unsafe-positive-eq-fail': _preset(
        'An EQ that boosts, which is refused', 'raspberry-pi-5',
        {'eq': [{'type': 'Peaking', 'freq_hz': 63.0, 'q': 2.0, 'gain_db': 3.0}]}, biquads=2, limiters=2),
}


def _preset_values(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise BudgetError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return PRESETS[name]


def preset_pipeline(name, /, **overrides):
    """The ``Pipeline`` of a preset. Its settings are checked first: an unsafe preset has none."""
    values = _preset_values(name)
    parse_settings(values['settings'])
    return _pipeline({**values['pipeline'], **overrides})


def evaluate_preset(name):
    values = _preset_values(name)
    try:
        return analyze_pipeline(preset_pipeline(name), values['tier'])
    except BudgetError as error:
        return _report('analyze', 'fail', refused=True, violations=[error.message])


def list_presets():
    return [{'name': name, 'tier': values['tier'], 'verdict': evaluate_preset(name)['verdict'],
             'description': values['description']} for name, values in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def tiers_report():
    return {'schema_version': SCHEMA_VERSION, 'estimate_note': ESTIMATE_NOTE, 'tiers': [
        {'name': name, 'mflops': mflops, 'wake_us_per_chunk': wake, 'base_memory_mb': memory,
         'chunksize_48k': chunk, 'queuelimit': queue}
        for name, (mflops, wake, memory, chunk, queue) in TIERS.items()]}


def thresholds_report():
    return {'schema_version': SCHEMA_VERSION,
            'budget': {'cpu_warn_above_percent': CPU_WARN_PERCENT, 'cpu_fail_above_percent': CPU_FAIL_PERCENT,
                       'video_latency_warn_above_ms': VIDEO_LATENCY_WARN_MS,
                       'min_chunksize': {str(key): value for key, value in MIN_CHUNKSIZE.items()}},
            'safety': {'limiter_dbfs': list(LIMITER_DBFS), 'eq_gain_db': list(EQ_GAIN_DB),
                       'shelf_max_q': SHELF_MAX_Q, 'sweep_ceiling_max_dbfs': SWEEP_DBFS[1],
                       'identify_ceiling_max_dbfs': IDENTIFY_DBFS[1], 'tweeter_hpf_min_hz': TWEETER_HPF_HZ[0],
                       'sub_delay_ms': list(DELAY_MS),
                       'subsonic_hpf_rule': f'>= max({SUBSONIC_MIN_HZ:g} Hz, {SUBSONIC_FACTOR:g} * Fb)',
                       'play_max_minutes': MAX_PLAY_MIN}}


def _flags_text(flags):
    return [f"  [{item['level']}] {item['code']}: {item['message']}" for item in flags] or ['  no flags']


def _latency_text(latency):
    return (f"  latency: buffer {latency['buffer_ms']:.3f} ms + FIR {latency['fir_group_delay_ms']:.3f} ms + "
            f"resampler {latency['resampler_ms']:.3f} ms = {latency['total_ms']:.3f} ms")


def format_report(report):
    """A report for people."""
    kind, verdict = report['report'], report['verdict'].upper()
    if kind == 'dsp-config':
        return report['yaml'].rstrip('\n')
    if kind == 'latency':
        lines = [f'latency: {verdict}', _latency_text(report['latency']), *_flags_text(report['flags'])]
    elif kind == 'compare':
        lines = [f'compare: {verdict}', f"  {'tier':<20} {'CPU %':>8} {'headroom %':>11} {'memory MB':>10}  verdict",
                 *(f"  {item['tier']:<20} {item['estimate']['cpu_percent']:>8.2f} "
                   f"{item['estimate']['xrun_headroom_percent']:>11.2f} {item['estimate']['memory_mb']:>10.2f}  "
                   f"{item['verdict']}" for item in report['tiers'])]
    else:
        estimate = report['estimate']
        lines = [f"{report['tier']}: {verdict}", _latency_text(report['latency']),
                 f"  CPU (estimate): {estimate['cpu_percent']:.2f} % of one core, xrun headroom "
                 f"{estimate['xrun_headroom_percent']:.2f} %",
                 f"  memory (estimate): {estimate['memory_mb']:.2f} MB", *_flags_text(report['flags'])]
    return '\n'.join([*lines, ESTIMATE_NOTE])


def _emit(text, error=False):
    """Print a text. A reader that has stopped, like head, is no error; the verdict still counts."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:
        return True
    try:
        print(text, file=stream, flush=True)
    except OSError as failure:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not error and not isinstance(failure, BrokenPipeError):
            raise BudgetError(f"output: {failure.strerror or 'cannot be written'}", 'output_failed') from None
        return False
    return True


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())[:400]}", error=True)
        sys.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_PIPELINE_INTS = ('chunksize', 'queuelimit', 'capture_channels', 'playback_channels', 'biquads', 'fir_taps',
                  'fir_channels', 'mixer_inputs', 'mixer_outputs', 'limiters', 'compressors')
_SETTING_NUMBERS = ('limiter_dbfs', 'crossover_hz', 'sub_delay_ms', 'port_tuning_hz', 'subsonic_hpf_hz',
                    'tweeter_hpf_hz', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs', 'play_minutes')


def _flag(name):
    return '--' + name.replace('_', '-')


def _eq_argument(text):
    parts = text.split(':')
    try:
        kind, freq, q, gain = parts
        return {'type': kind, 'freq_hz': float(freq), 'q': float(q), 'gain_db': float(gain)}
    except ValueError:
        raise argparse.ArgumentTypeError('must be TYPE:FREQ_HZ:Q:GAIN_DB') from None


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.dsp_pipeline_budget_engine', allow_abbrev=False,
        description='CPU, latency and memory budget of a CamillaDSP pipeline, and safe configurations. Read-only.',
        epilog='Exit status: 0 pass, 1 warn, 2 fail or refused. CPU, memory and resampler latency are estimates.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)

    def command(name, text):
        item = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        item.add_argument('--json', action='store_true', help='print JSON')
        return item

    for name, text in (('analyze', 'budget of a pipeline on one tier'), ('latency', 'latency of a pipeline'),
                       ('compare', 'one pipeline on every tier'),
                       ('dsp-config', 'print a safe CamillaDSP configuration')):
        item = command(name, text)
        item.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        item.add_argument('--sample-rate', dest='sample_rate_hz', type=int, metavar='HZ')
        item.add_argument('--mode', choices=MODES)
        if name in ('analyze', 'dsp-config'):
            item.add_argument('--tier', choices=tuple(TIERS))
        if name != 'dsp-config':
            for field in _PIPELINE_INTS:
                item.add_argument(_flag(field), type=int, metavar='N')
            item.add_argument('--fir-method', choices=FIR_METHODS)
            item.add_argument('--resampler', choices=tuple(RESAMPLERS))
        else:
            item.add_argument('--layout', choices=LAYOUTS)
            item.add_argument('--eq', action='append', type=_eq_argument, metavar='TYPE:FREQ:Q:GAIN',
                              help='cut-only EQ, can be repeated')
            for field in _SETTING_NUMBERS:
                item.add_argument(_flag(field), type=float, metavar='X')
    command('tiers', 'the hardware tiers of the model')
    command('presets', 'list the presets')
    command('thresholds', 'the thresholds and safety limits')
    return parser


def _given(options, names):
    return {name: getattr(options, name) for name in names if getattr(options, name, None) is not None}


def _execute(options):
    """The report of one command that judges something."""
    preset = None if options.preset is None else _preset_values(options.preset)
    pipeline_values = dict(preset['pipeline']) if preset else {}
    tier = getattr(options, 'tier', None) or (preset['tier'] if preset else DEFAULT_TIER)
    if options.command == 'dsp-config':
        values = dict(preset['settings']) if preset else {}
        values.update(_given(options, ('layout', 'eq', *_SETTING_NUMBERS)))
        rate = options.sample_rate_hz
        return dsp_config_report(values, tier, pipeline_values.get('sample_rate_hz', 48000) if rate is None else rate,
                                 options.mode or pipeline_values.get('mode', 'music'),
                                 pipeline_values if preset else None)
    if preset:
        parse_settings(preset['settings'])
    pipeline_values.update(_given(options, ('sample_rate_hz', 'mode', 'fir_method', 'resampler', *_PIPELINE_INTS)))
    pipeline = Pipeline(**pipeline_values)
    if options.command == 'analyze':
        return analyze_pipeline(pipeline, tier)
    return (pipeline_latency if options.command == 'latency' else compare_tiers)(pipeline)


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _listing(options):
    if options.command == 'tiers':
        report = tiers_report()
        lines = [f"{item['name']:<20} {item['mflops']:>7.0f} MFLOPS  {item['wake_us_per_chunk']:>3.0f} us/chunk  "
                 f"{item['base_memory_mb']:>3.0f} MB  chunksize {item['chunksize_48k']} x {item['queuelimit']}"
                 for item in report['tiers']] + [ESTIMATE_NOTE]
    elif options.command == 'presets':
        report = {'schema_version': SCHEMA_VERSION, 'presets': list_presets()}
        lines = [f"{item['name']:<30} {item['verdict']:<5} {item['tier']:<19} {item['description']}"
                 for item in report['presets']]
    else:
        report = thresholds_report()
        lines = [f'{group}.{name}: {json.dumps(value)}' for group in ('budget', 'safety')
                 for name, value in report[group].items()]
    _emit(_json(report) if options.json else '\n'.join(lines))
    return 0


def _run(argv):
    options = _parser().parse_args(argv)
    if options.command in ('tiers', 'presets', 'thresholds'):
        return _listing(options)
    try:
        report = _execute(options)
    except BudgetError as error:
        # As JSON on stdout too. A reader that is gone wants no message either.
        if not options.json or _emit(_json({'schema_version': SCHEMA_VERSION, 'verdict': 'fail', 'ok': False,
                                            'refused': True,
                                            'error': {'code': error.code, 'message': error.message}})):
            _emit(f'refused: {error.message}', error=True)
        return 2
    notes = []
    if report['report'] == 'dsp-config':
        if report.get('refused'):
            notes = [f"refused: {report['error']['message']}", *_flags_text(report['flags'])]
        elif report['flags']:
            notes = _flags_text(report['flags'])
        if report['omitted'] and not report.get('refused'):
            notes.append(f"not in the YAML: {'; '.join(report['omitted'])}.")
    if options.json:
        heard = _emit(_json(report))
    else:
        heard = report.get('refused') or _emit(format_report(report))
    if notes and heard:                             # a reader that is gone wants no message either
        _emit('\n'.join(notes), error=True)
    return VERDICTS.index(report['verdict'])


def main(argv=None):
    """Run one command. 0 is pass, 1 warn, 2 fail, refused or an output that cannot be written."""
    try:
        return _run(argv)
    except BudgetError as error:                    # only from the output: _run reports the others itself
        _emit(f'error: {error.message}', error=True)
        return 2


if __name__ == '__main__':
    sys.exit(main())
