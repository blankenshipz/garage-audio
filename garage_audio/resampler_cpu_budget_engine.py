"""CPU, resampling and buffer headroom of a CamillaDSP pipeline, with an auto-tuned safe configuration (stdlib only).

``analyze`` estimates the load of one core per stage, works out the latency, classifies the xrun margin and, if that is
not safe, looks for a configuration that is. ``build_camilladsp_config`` and ``emit_camilladsp_yaml`` write a cut-only
configuration with a limiter last on every output, which ``dsp_linter`` passes without a warning.

Latency is arithmetic. CPU figures are ESTIMATES of a simple model: nothing was measured or benchmarked. Read the
processing load that CamillaDSP reports on the real host before relying on them.

Read-only and offline: nothing here plays sound, opens a device or applies a setting. The same input always gives the
same result.
"""
import dataclasses
import json
import sys

from .dsp_linter import lint_dsp_config
from .dsp_pipeline_budget_engine import (BIQUAD_FLOPS, CONVERSION_FLOPS, LIMITER_FLOPS, RESAMPLERS, BudgetError, _emit,
                                         _Parser, buffer_latency_ms, fir_flops_per_sample, fir_group_delay_ms)
from .multisub_optimizer_engine import to_yaml
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 262_144


@dataclasses.dataclass(frozen=True)
class Host:
    """``single_core_mflops`` is an assumed sustained figure, ``wakeup_us`` the assumed fixed cost of each chunk."""
    single_core_mflops: float
    wakeup_us: float
    is_sbc: bool


HOSTS = {
    'raspberry_pi_4': Host(1000.0, 60.0, True),
    'raspberry_pi_5': Host(2500.0, 40.0, True),
    'intel_n100_minipc': Host(4000.0, 25.0, False),
    'x86_quad_core_desktop': Host(10000.0, 15.0, False),
}
HOST_NAMES = (*HOSTS, 'custom')
CUSTOM_WAKEUP_US = 60.0                     # an unknown host gets the slowest wake-up of the table

# ---- hard safety bounds. Both ends are allowed; anything outside is refused, never clamped.
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
CHUNKSIZE, QUEUELIMIT, CHANNELS = (64, 16384), (1, 16), (1, 32)
BIQUADS_PER_CH, FIR_TAPS_PER_CH = (0, 128), (0, 131072)
MFLOPS = (0.001, 1_000_000.0)
MAX_CEILING_PCT, DEFAULT_CEILING_PCT = 90.0, 60.0
LIMITER_DBFS, DEFAULT_LIMITER_DBFS = (-12.0, -0.1), -1.0
EQ_TYPES, MAX_EQ = ('Peaking', 'Lowshelf', 'Highshelf'), 16
EQ_FREQ_HZ, EQ_Q, EQ_GAIN_DB, SHELF_MAX_Q = (10.0, 20000.0), (0.1, 10.0), (-24.0, 0.0), 0.7071

# ---- classification
SAFE, TIGHT, OVERLOAD = 'SAFE_HEADROOM', 'TIGHT_MARGIN_WARN', 'XRUN_RISK_OVERLOAD'
OVERLOAD_CPU_PCT = 80.0                     # above this
SBC_MIN_BUFFER_MS = 5.0                     # below this on a single-board computer the margin is tight
STARVED_CHUNK_MS, STARVED_BUFFER_MS = 1.0, 2.0      # below either, any host is starved
LIP_SYNC_MS = 45.0

# ---- auto-tuning
TARGET_RATE_HZ = 48000
TUNED_CHUNKSIZES = (1024, 2048, 4096)

ESTIMATE_NOTE = 'CPU figures are model estimates, not measurements on the hardware.'
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.'


class ResamplerBudgetError(BudgetError):
    """A refusal with a stable ``code``."""


# ---- validation ----------------------------------------------------------------------------------
def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise ResamplerBudgetError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')


def _number(value, field, limits, note=''):
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:      # NaN fails every comparison
        raise ResamplerBudgetError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{note}')
    return float(value) + 0.0


def _choice(value, field, allowed):
    if type(value) not in (str, int) or value not in allowed:
        raise ResamplerBudgetError(f"{field}: must be one of {', '.join(map(str, allowed))}")


def _known(values, name, allowed):
    unknown = set(values) - set(allowed)
    if unknown:
        raise ResamplerBudgetError(f"{name}: unknown field {', '.join(sorted(repr(key)[:60] for key in unknown))}")


def _check_eq(entry, index):
    field, keys = f'eq[{index}]', ('type', 'freq_hz', 'q', 'gain_db')
    if not isinstance(entry, dict) or set(entry) != set(keys):
        raise ResamplerBudgetError(f"{field}: must have exactly {', '.join(keys)}")
    _choice(entry['type'], f'{field}.type', EQ_TYPES)
    top = EQ_Q[1] if entry['type'] == 'Peaking' else SHELF_MAX_Q
    return {'type': entry['type'], 'freq_hz': _number(entry['freq_hz'], f'{field}.freq_hz', EQ_FREQ_HZ, ' Hz'),
            'q': _number(entry['q'], f'{field}.q', (EQ_Q[0], top)),
            'gain_db': _number(entry['gain_db'], f'{field}.gain_db', EQ_GAIN_DB, ' dB (EQ only cuts)')}


@dataclasses.dataclass(frozen=True)
class PipelineConfig:
    """A checked request; an unsafe one cannot be made.

    ``channel_count`` channels are captured, filtered and played one to one. ``biquad_count_per_ch`` is what the CPU is
    budgeted for, ``eq`` the cut-only filters that go into the YAML (all of them on every channel); without a count, it
    is their number. ``single_core_mflops`` and ``is_sbc`` are only for the host ``custom``."""
    host: str = 'raspberry_pi_4'
    samplerate_hz: int = 48000
    capture_rate_hz: int = 48000
    chunksize: int = 1024
    queuelimit: int = 4
    channel_count: int = 2
    resampler: str = 'Balanced'
    biquad_count_per_ch: int = None
    fir_taps_per_ch: int = 0
    safe_cpu_ceiling_pct: float = DEFAULT_CEILING_PCT
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    eq: tuple = ()
    single_core_mflops: float = None
    is_sbc: bool = None

    def __post_init__(self):
        def put(field, value):
            object.__setattr__(self, field, value)

        _choice(self.host, 'host', HOST_NAMES)
        for field in ('samplerate_hz', 'capture_rate_hz'):
            if type(getattr(self, field)) is not int:
                raise ResamplerBudgetError(f"{field}: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
            _choice(getattr(self, field), field, SAMPLE_RATES_HZ)
        _whole(self.chunksize, 'chunksize', CHUNKSIZE)
        if self.chunksize & (self.chunksize - 1):
            raise ResamplerBudgetError('chunksize: must be a power of two')
        _whole(self.queuelimit, 'queuelimit', QUEUELIMIT)
        _whole(self.channel_count, 'channel_count', CHANNELS)
        _choice(self.resampler, 'resampler', tuple(RESAMPLERS))
        if self.resampler == 'None' and self.capture_rate_hz != self.samplerate_hz:
            raise ResamplerBudgetError('resampler: None cannot convert capture_rate_hz to a different samplerate_hz; '
                                       'choose Fast, Balanced or Accurate')
        if not isinstance(self.eq, (list, tuple)) or len(self.eq) > MAX_EQ:
            raise ResamplerBudgetError(f'eq: must be a list of at most {MAX_EQ} entries')
        put('eq', tuple(_check_eq(entry, index) for index, entry in enumerate(self.eq)))
        if self.biquad_count_per_ch is None:
            put('biquad_count_per_ch', len(self.eq))
        _whole(self.biquad_count_per_ch, 'biquad_count_per_ch', BIQUADS_PER_CH)
        if self.biquad_count_per_ch < len(self.eq):
            raise ResamplerBudgetError('biquad_count_per_ch: must not be less than the number of eq entries')
        _whole(self.fir_taps_per_ch, 'fir_taps_per_ch', FIR_TAPS_PER_CH)
        ceiling = self.safe_cpu_ceiling_pct
        if type(ceiling) not in (int, float) or not 0 < ceiling <= MAX_CEILING_PCT:
            raise ResamplerBudgetError('safe_cpu_ceiling_pct: must be a number above 0 and at most '
                                       f'{MAX_CEILING_PCT:g}')
        put('safe_cpu_ceiling_pct', float(ceiling))
        put('limiter_dbfs', _number(self.limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, ' dBFS'))
        if self.host == 'custom':
            if self.single_core_mflops is None:
                raise ResamplerBudgetError('single_core_mflops: the host custom needs it, above 0')
            put('single_core_mflops', _number(self.single_core_mflops, 'single_core_mflops', MFLOPS))
            if self.is_sbc is None:
                put('is_sbc', True)         # the stricter buffer rule, unless told otherwise
            if type(self.is_sbc) is not bool:
                raise ResamplerBudgetError('is_sbc: must be true or false')
        elif self.single_core_mflops is not None or self.is_sbc is not None:
            raise ResamplerBudgetError('single_core_mflops, is_sbc: only for the host custom')

    @property
    def resampler_active(self):
        return self.capture_rate_hz != self.samplerate_hz

    @property
    def host_profile(self):
        if self.host == 'custom':
            return Host(self.single_core_mflops, CUSTOM_WAKEUP_US, self.is_sbc)
        return HOSTS[self.host]


def parse_config(value=None):
    """A ``PipelineConfig`` from a dict of its fields (or one as it is). An unknown field is refused."""
    if isinstance(value, PipelineConfig):
        return value
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ResamplerBudgetError('config: must be an object')
    _known(value, 'config', [field.name for field in dataclasses.fields(PipelineConfig)])
    return PipelineConfig(**value)


# ---- model ---------------------------------------------------------------------------------------
def resampler_flops_per_frame(profile):
    """Of one channel, for each output frame: a sinc product at every interpolation point."""
    _choice(profile, 'resampler', tuple(RESAMPLERS))
    spec = RESAMPLERS[profile]
    return 2 * spec[0] * spec[1] if spec else 0


def stage_loads(config):
    """ESTIMATE of the load of one core for each stage, in percent. The sum can be above 100."""
    config = parse_config(config)
    host, rate = config.host_profile, config.samplerate_hz

    def percent(flops_per_frame):
        return 100 * flops_per_frame * config.channel_count * rate / (host.single_core_mflops * 1e6)

    return {
        'resampler': percent(resampler_flops_per_frame(config.resampler)) if config.resampler_active else 0.0,
        'biquad_iir': percent(BIQUAD_FLOPS * config.biquad_count_per_ch),
        'fir_convolution': percent(fir_flops_per_sample(config.fir_taps_per_ch, config.chunksize, 'partitioned')),
        'limiter_and_conversion': percent(LIMITER_FLOPS + 2 * CONVERSION_FLOPS),
        'alsa_os_overhead': 100 * host.wakeup_us * 1e-6 * rate / config.chunksize,
    }


def total_cpu_pct(config):
    return sum(stage_loads(config).values())


def latency_breakdown(config):
    """In ms. ``queue_depth_ms`` is the part of ``alsa_buffer_ms`` that waits behind the chunk in work, so it is not
    added again in the total. The sinc filter runs over captured samples, so its delay is counted at that rate."""
    config = parse_config(config)
    rate, buffer = config.samplerate_hz, buffer_latency_ms(config.chunksize, config.queuelimit, config.samplerate_hz)
    delay = RESAMPLERS[config.resampler][0] * 500 / config.capture_rate_hz if config.resampler_active else 0.0
    fir = fir_group_delay_ms(config.fir_taps_per_ch, rate)
    return {'chunk_period_ms': config.chunksize * 1000 / rate, 'alsa_buffer_ms': buffer,
            'queue_depth_ms': buffer_latency_ms(config.chunksize, config.queuelimit - 1, rate),
            'resampler_group_delay_ms': delay, 'fir_ms': fir, 'total_round_trip_ms': buffer + delay + fir}


def classify(cpu_pct, chunk_period_ms, buffer_ms, *, is_sbc, ceiling_pct=DEFAULT_CEILING_PCT):
    """(classification, reasons). Every limit is strict: a value on it does not trip."""
    reasons = []
    if cpu_pct > OVERLOAD_CPU_PCT:
        reasons.append(f'Estimated CPU is above {OVERLOAD_CPU_PCT:g} %: xruns are likely.')
    if chunk_period_ms < STARVED_CHUNK_MS or buffer_ms < STARVED_BUFFER_MS:
        reasons.append(f'Chunk starvation: a chunk below {STARVED_CHUNK_MS:g} ms or a buffer below '
                       f'{STARVED_BUFFER_MS:g} ms leaves no time for a late wake-up.')
    if reasons:
        return OVERLOAD, reasons
    if cpu_pct > ceiling_pct:
        reasons.append(f'Estimated CPU is above the safe ceiling of {ceiling_pct:g} %.')
    if is_sbc and buffer_ms < SBC_MIN_BUFFER_MS:
        reasons.append(f'The buffer is below {SBC_MIN_BUFFER_MS:g} ms on a single-board computer.')
    return (TIGHT if reasons else SAFE), reasons


def _classify(config):
    latency = latency_breakdown(config)
    return classify(total_cpu_pct(config), latency['chunk_period_ms'], latency['alsa_buffer_ms'],
                    is_sbc=config.host_profile.is_sbc, ceiling_pct=config.safe_cpu_ceiling_pct)


# ---- auto-tuning ---------------------------------------------------------------------------------
def _lock_rate(config):
    """The candidates at 48 kHz. A FIR filter keeps its length in time; a conversion that is new needs a resampler."""
    if config.samplerate_hz <= TARGET_RATE_HZ:
        return []
    taps = -(-config.fir_taps_per_ch * TARGET_RATE_HZ // config.samplerate_hz)
    profiles = (config.resampler,)
    if config.resampler == 'None' and config.capture_rate_hz != TARGET_RATE_HZ:
        profiles = ('Balanced', 'Fast')
    return [dataclasses.replace(config, samplerate_hz=TARGET_RATE_HZ, fir_taps_per_ch=taps, resampler=profile)
            for profile in profiles]


def auto_tune(config):
    """(configuration, steps). Unchanged if it is safe. If nothing gets it there, the last one is returned: classify it.

    First the chunks are doubled until the buffer is healthy. Then, until the CPU fits: chunksize 1024, Accurate to
    Balanced, 48 kHz inside, Balanced to Fast, chunksize 2048, 4096. A step that does not lower the CPU is left out."""
    config, steps = parse_config(config), []

    def record(new):
        nonlocal config
        changes = [f'{field} {getattr(config, field)} -> {getattr(new, field)}'
                   for field in ('samplerate_hz', 'chunksize', 'resampler', 'fir_taps_per_ch')
                   if getattr(config, field) != getattr(new, field)]
        steps.append({'change': ', '.join(changes), 'cpu_pct': round(total_cpu_pct(new), 4),
                      'classification': _classify(new)[0]})
        config = new

    def buffer_healthy():
        latency = latency_breakdown(config)
        return classify(0.0, latency['chunk_period_ms'], latency['alsa_buffer_ms'],
                        is_sbc=config.host_profile.is_sbc)[0] == SAFE

    while not buffer_healthy():             # ends: 1024 frames are over 5 ms at every allowed rate
        record(dataclasses.replace(config, chunksize=config.chunksize * 2))

    def chunks(size):
        return lambda: [dataclasses.replace(config, chunksize=size)] if config.chunksize < size else []

    def profile(old, new):
        return lambda: ([dataclasses.replace(config, resampler=new)]
                        if config.resampler_active and config.resampler == old else [])

    for candidates in (chunks(TUNED_CHUNKSIZES[0]), profile('Accurate', 'Balanced'), lambda: _lock_rate(config),
                       profile('Balanced', 'Fast'), *map(chunks, TUNED_CHUNKSIZES[1:])):
        if _classify(config)[0] == SAFE:
            break
        better = next((item for item in candidates() if total_cpu_pct(item) < total_cpu_pct(config)), None)
        if better is not None:
            record(better)
    return config, steps


# ---- CamillaDSP configuration --------------------------------------------------------------------
def build_camilladsp_config(config=None):
    """The CamillaDSP configuration as a dict, checked by ``dsp_linter``. It checks safety, NOT the CPU budget.

    It routes the channels one to one and holds the ``eq`` and the limiter. See ``yaml_omissions`` for what it lacks."""
    config = parse_config(config)

    def device(name):
        return {'type': 'Alsa', 'channels': config.channel_count, 'device': name, 'format': 'S32_LE'}

    devices = {'samplerate': config.samplerate_hz, 'chunksize': config.chunksize, 'queuelimit': config.queuelimit}
    if config.resampler_active:
        devices.update(capture_samplerate=config.capture_rate_hz,
                       resampler={'type': 'AsyncSinc', 'profile': config.resampler})
    devices.update(volume_limit=0.0, capture=device('hw:CAPTURE_PLACEHOLDER'),
                   playback=device('hw:PLAYBACK_PLACEHOLDER'))
    filters = {f'eq_{index}': {'type': 'Biquad', 'parameters': {
        'type': entry['type'], 'freq': entry['freq_hz'], 'q': entry['q'], 'gain': entry['gain_db']}}
        for index, entry in enumerate(config.eq, 1)}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': config.limiter_dbfs, 'soft_clip': False}}
    built = {'devices': devices, 'filters': filters,
             'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(filters)}
                          for index in range(config.channel_count)]}
    lint = lint_summary(built)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise ResamplerBudgetError('dsp_linter does not pass the configuration: '
                                   + ' '.join([*lint['violations'], *lint['warnings']]), 'lint_refused')
    return built


def lint_summary(built):
    report = lint_dsp_config(built)
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def yaml_omissions(config):
    """What the CPU is budgeted for and the YAML does not hold."""
    config, parts = parse_config(config), []
    missing = config.biquad_count_per_ch - len(config.eq)
    if missing:
        parts.append(f'{missing} of {config.biquad_count_per_ch} budgeted biquads per channel, such as crossovers')
    if config.fir_taps_per_ch:
        parts.append(f'the FIR filter of {config.fir_taps_per_ch} taps per channel')
    return parts


def emit_camilladsp_yaml(config=None):
    """The YAML text of ``build_camilladsp_config``, read back and linted once more."""
    config = parse_config(config)
    built, omitted = build_camilladsp_config(config), yaml_omissions(config)
    notes = [f'CamillaDSP for {config.host} at {config.samplerate_hz} Hz. {ESTIMATE_NOTE}',
             'Replace both device names, and set the format and channel counts of your interface.',
             *([f"NOT in this file: {'; '.join(omitted)}.",
                'Do not connect a tweeter or a ported sub before its high-pass is in.'] if omitted else []),
             'Never boost, and never remove the limiter.']
    text = '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(built), ''])
    if parse_emitted_yaml(text) != built:
        raise ResamplerBudgetError('the YAML does not read back as the configuration', 'yaml_mismatch')
    return text


def _scalar(word):
    if word.startswith('['):
        return [_scalar(item) for item in word[1:-1].split(', ') if item]
    if word.startswith('"'):
        return json.loads(word)
    if word in ('true', 'false'):
        return word == 'true'
    for kind in (int, float):
        try:
            return kind(word)
        except ValueError:
            pass
    return word


def parse_emitted_yaml(text):
    """The dict of a text from ``emit_camilladsp_yaml``. Only the subset of YAML written there, not YAML in general."""
    lines = [(len(line) - len(line.lstrip()), line.lstrip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#') and line != '---']

    def block(at, indent):
        if lines[at][1].startswith('- '):
            items = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                item, at = block(at, indent + 2)
                items.append(item)
            return items, at
        result = {}
        while at < len(lines) and lines[at][0] == indent:
            key, colon, rest = lines[at][1].partition(':')
            at += 1
            if not colon or key in result or not rest and (at == len(lines) or lines[at][0] <= indent):
                raise ResamplerBudgetError('YAML: not in the form this engine writes', 'invalid_yaml')
            result[key], at = (_scalar(rest.strip()), at) if rest else block(at, lines[at][0])
        return result, at

    value, end = block(0, 0) if lines else ({}, 0)
    if end != len(lines):
        raise ResamplerBudgetError('YAML: not in the form this engine writes', 'invalid_yaml')
    return value


# ---- report --------------------------------------------------------------------------------------
def _judge(config):
    classification, reasons = _classify(config)
    stages, latency = stage_loads(config), latency_breakdown(config)
    total = sum(stages.values())
    return {'config': json.loads(json.dumps(dataclasses.asdict(config))),
            'resampler_active': config.resampler_active,
            'cpu': {'stages_pct': {key: round(value, 4) for key, value in stages.items()},
                    'total_pct': round(total, 4), 'headroom_to_ceiling_pct':
                        round(config.safe_cpu_ceiling_pct - total, 4)},
            'latency': {key: round(value, 4) for key, value in latency.items()},
            'classification': classification, 'reasons': reasons}


def analyze(config=None):
    """The JSON-ready report. ``recommended_config`` has the same parts as the request, the steps that lead there, and
    ``converged``. The YAML is that of the recommended configuration, and None if that is not safe."""
    config = parse_config(config)
    tuned, steps = auto_tune(config)
    asked, recommended = _judge(config), _judge(tuned)
    converged, notes = recommended['classification'] == SAFE, []
    if tuned.samplerate_hz != config.samplerate_hz:
        notes.append(f'The playback device must accept {tuned.samplerate_hz} Hz.')
        if config.fir_taps_per_ch or config.biquad_count_per_ch:
            notes.append('FIR and raw biquad coefficients are made for one sample rate: make them again for '
                         f'{tuned.samplerate_hz} Hz before any sound.')
    if not converged:
        notes.append('No safe configuration was found: use fewer FIR taps, biquads or channels, or a faster host.')
    if recommended['latency']['total_round_trip_ms'] > LIP_SYNC_MS:
        notes.append(f'The recommended latency is above {LIP_SYNC_MS:g} ms: fine for music, visible as bad lip sync '
                     'with a picture.')
    text = emit_camilladsp_yaml(tuned) if converged else None
    host = config.host_profile
    return {'schema_version': SCHEMA_VERSION, 'report': 'resampler_cpu_budget', 'applied': False,
            'live_sound_changed': False, 'ok': asked['classification'] == SAFE,
            'host': {'name': config.host, **dataclasses.asdict(host)}, **asked,
            'recommended_config': {**recommended, 'changed': bool(steps), 'steps': steps, 'converged': converged},
            'yaml': text, 'yaml_omits': yaml_omissions(tuned),
            'lint': lint_summary(parse_emitted_yaml(text)) if converged else None,
            'notes': notes, 'estimate_note': ESTIMATE_NOTE, 'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
_CUTS = [{'type': 'Peaking', 'freq_hz': 63.0, 'q': 2.0, 'gain_db': -4.0},
         {'type': 'Highshelf', 'freq_hz': 8000.0, 'q': 0.7, 'gain_db': -2.0}]

PRESETS = {
    'rpi4_spotify_44k_to_48k_safe': ('Stereo streaming at 44.1 kHz into a 48 kHz DAC on a Pi 4', {
        'host': 'raspberry_pi_4', 'capture_rate_hz': 44100, 'samplerate_hz': 48000, 'chunksize': 1024,
        'queuelimit': 4, 'channel_count': 2, 'resampler': 'Balanced', 'biquad_count_per_ch': 10, 'eq': _CUTS}),
    'rpi4_192k_accurate_fir_overload': ('Upsampling to 192 kHz with Accurate and a long FIR on a Pi 4', {
        'host': 'raspberry_pi_4', 'capture_rate_hz': 44100, 'samplerate_hz': 192000, 'chunksize': 512,
        'queuelimit': 4, 'channel_count': 2, 'resampler': 'Accurate', 'biquad_count_per_ch': 10,
        'fir_taps_per_ch': 65536, 'eq': _CUTS}),
    'n100_8ch_active_crossover_balanced': ('CPU budget of an 8-channel active crossover on an N100', {
        'host': 'intel_n100_minipc', 'capture_rate_hz': 44100, 'samplerate_hz': 48000, 'chunksize': 1024,
        'queuelimit': 4, 'channel_count': 8, 'resampler': 'Balanced', 'biquad_count_per_ch': 12, 'eq': _CUTS}),
    'rpi5_low_latency_tv_lipsync': ('Short buffers for TV sound at 48 kHz on a Pi 5', {
        'host': 'raspberry_pi_5', 'capture_rate_hz': 48000, 'samplerate_hz': 48000, 'chunksize': 256,
        'queuelimit': 2, 'channel_count': 2, 'resampler': 'None', 'biquad_count_per_ch': 8, 'eq': _CUTS}),
    'unsafe_chunksize_16': ('Refused: a chunksize of 16', {'chunksize': 16}),
    'unsafe_samplerate_99999': ('Refused: a sample rate that no profile supports', {'samplerate_hz': 99999}),
}


def preset_values(name):
    """A fresh dict with the fields of a preset, not checked yet."""
    if not isinstance(name, str) or name not in PRESETS:
        raise ResamplerBudgetError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return json.loads(json.dumps(PRESETS[name][1]))


def analyze_preset(name, /, **overrides):
    return analyze({**preset_values(name), **overrides})


def list_presets():
    rows = []
    for name, (description, _) in PRESETS.items():
        try:
            classification = _classify(parse_config(preset_values(name)))[0]
        except ResamplerBudgetError:
            classification = 'REFUSED'
        rows.append({'name': name, 'classification': classification, 'description': description})
    return rows


# ---- command line --------------------------------------------------------------------------------
_OVERRIDES = {'host': str, 'samplerate_hz': int, 'capture_rate_hz': int, 'chunksize': int, 'queuelimit': int,
              'channel_count': int, 'resampler': str, 'biquad_count_per_ch': int, 'fir_taps_per_ch': int,
              'safe_cpu_ceiling_pct': float, 'limiter_dbfs': float, 'single_core_mflops': float}


def _settings_text(part):
    config = part['config']
    resampler = f"{config['resampler']} from {config['capture_rate_hz']} Hz" if part['resampler_active'] else 'off'
    return (f"{config['samplerate_hz']} Hz, chunksize {config['chunksize']} x {config['queuelimit']}, "
            f"{config['channel_count']} channels, resampler {resampler}, {config['biquad_count_per_ch']} biquads and "
            f"{config['fir_taps_per_ch']} FIR taps per channel")


def _latency_text(part):
    latency = part['latency']
    return (f"buffer {latency['alsa_buffer_ms']:.2f} ms (queued {latency['queue_depth_ms']:.2f} ms) + resampler "
            f"{latency['resampler_group_delay_ms']:.2f} ms + FIR {latency['fir_ms']:.2f} ms = "
            f"{latency['total_round_trip_ms']:.2f} ms")


def format_report(report):
    """A report for people."""
    cpu, tuned = report['cpu'], report['recommended_config']
    lines = [f"{report['host']['name']}: {report['classification']}", f'  {_settings_text(report)}',
             f"  CPU (estimate): {cpu['total_pct']:.2f} % of one core, safe ceiling "
             f"{report['config']['safe_cpu_ceiling_pct']:g} %",
             *(f'    {name:<23}{value:>8.2f} %' for name, value in cpu['stages_pct'].items()),
             f'  latency: {_latency_text(report)}', *(f'  ! {text}' for text in report['reasons'])]
    if not tuned['changed'] and tuned['converged']:
        lines.append('recommended: keep this configuration')
    else:
        lines += [f"recommended: {tuned['classification']}" + ('' if tuned['converged'] else ' (NOT converged)'),
                  f'  {_settings_text(tuned)}', f"  CPU (estimate): {tuned['cpu']['total_pct']:.2f} % of one core",
                  f'  latency: {_latency_text(tuned)}',
                  *(f"  step: {step['change']} (CPU {step['cpu_pct']:.2f} %)" for step in tuned['steps'])]
    if report['lint']:
        lint = report['lint']
        lines.append(f"dsp_linter: {lint['verdict']}, {len(lint['violations'])} violations, "
                     f"{len(lint['warnings'])} warnings")
    lines += [f"not in the YAML: {'; '.join(report['yaml_omits'])}"] if report['yaml_omits'] else []
    return '\n'.join([*lines, *(f'note: {text}' for text in report['notes']), ESTIMATE_NOTE])


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.resampler_cpu_budget_engine', allow_abbrev=False,
        description='CPU, resampling and buffer headroom of a CamillaDSP pipeline. Read-only.',
        epilog='Exit status: 0 analyzed, whatever the classification; 2 refused. CPU figures are estimates.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--input', metavar='PATH', help='JSON file with the fields of a configuration')
    source.add_argument('--list-presets', action='store_true')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the recommended configuration as YAML')
    for field, kind in _OVERRIDES.items():
        parser.add_argument('--' + field.replace('_', '-'), type=kind, metavar=kind.__name__.upper(),
                            help='replaces the value of the preset or file')
    return parser


def _values(options):
    if options.preset is not None:
        values = preset_values(options.preset)
    else:
        try:
            values = read_json_file(options.input, '--input', MAX_INPUT_BYTES)
        except TargetCurveError as error:
            raise ResamplerBudgetError(str(error), error.code) from None
        if not isinstance(values, dict):
            raise ResamplerBudgetError('--input: must hold a JSON object')
    given = {field: getattr(options, field) for field in _OVERRIDES if getattr(options, field) is not None}
    if given.get('host', 'custom') != 'custom':         # another host does not keep the figures of a custom one
        values = {key: value for key, value in values.items() if key not in ('single_core_mflops', 'is_sbc')}
    return {**values, **given}


def _run(options):
    if options.list_presets:
        if options.emit_yaml or any(getattr(options, field) is not None for field in _OVERRIDES):
            raise ResamplerBudgetError('--list-presets: only goes with --json')
        rows = list_presets()
        return (json.dumps({'schema_version': SCHEMA_VERSION, 'presets': rows}, indent=2) if options.json else
                '\n'.join(f"{row['name']:<35} {row['classification']:<19} {row['description']}" for row in rows))
    report = analyze(_values(options))
    if options.emit_yaml:
        if report['yaml'] is None:
            raise ResamplerBudgetError('no YAML: no safe configuration was found', 'not_converged')
        return report['yaml'].rstrip('\n')
    return json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report)


def main(argv=None):
    """0 after an analysis, whatever its classification; 2 for anything refused."""
    options = _parser().parse_args(argv)
    try:
        _emit(_run(options))
    except BudgetError as error:
        if options.json and error.code != 'output_failed':
            _emit(json.dumps({'schema_version': SCHEMA_VERSION, 'ok': False, 'refused': True,
                              'error': {'code': error.code, 'message': error.message}}, indent=2))
        _emit(f'refused: {error.message}', error=True)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
