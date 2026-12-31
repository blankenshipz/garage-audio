"""Audit of calibration and speaker-identify stimuli before they reach an amplifier (standard library only).

``audit_stimulus`` measures a waveform and says whether it may be played. ``to_camilladsp_config`` and ``to_yaml`` give a
CamillaDSP configuration that holds the output under the ceiling of the mode, but only for a stimulus that passed.

Samples are floats from -1.0 to +1.0; anything outside is refused, not clamped. With ``pcm_bits`` (16, 24 or 32) they are
signed integers and are divided by 2 ** (pcm_bits - 1).

* Levels are 20 * log10 of the linear value, never below -200 dBFS, which is also what digital silence reports.
  The RMS level is that of the whole waveform with its gaps, so a full-scale sine is at -3.01 dBFS.
* Clipped means |x| >= 0.9999. DC offset is the mean.
* ``est_true_peak_dbfs`` is the highest of the samples and of three points between each two of them (4x oversampling) at
  1/4, 1/2 and 3/4. Each point is a sum over the 12 nearest samples, weighted with sinc(d) * cos(pi * d / 12) ** 2 for the
  distance d in samples and scaled to a sum of 1. There is silence before and after the waveform. It is never below the
  sample peak. It is an estimate: at 48 kHz it is within about 0.2 dB for steady tones up to
  18 kHz and can read up to about 0.5 dB low above that, so keep a margin of 0.5 dB to the ceiling.

Ceilings: -12 dBFS for ``measurement`` and -20 dBFS for ``identify``. A caller can lower but not raise them.
``required_trim_db`` = min(0, ceiling - max(peak, true peak)), rounded down to 1e-6 dB so that rounding never leaves it hot.

Result or refusal:

* A waveform that can be judged gives a report, also if it is bad: ``status`` is ``pass``, ``warning`` or ``blocked``, and
  ``playback_allowed`` is false when blocked. The command then ends with 0, so read ``playback_allowed``.
* A request that is invalid or asks for less safety raises StimulusAuditError. The command then ends with 2.
* No configuration is given for a blocked stimulus. That too is a refusal, with the code ``stimulus_blocked``.

Read-only: nothing here plays sound, opens a device, uses the network, writes a file or applies a setting.
"""
import argparse
import itertools
import json
import math
import os
import sys

from .crossover_designer_engine import dump_yaml
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'stimulus_clipping_audit'
CEILINGS_DBFS = {'measurement': -12.0, 'identify': -20.0}
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
PCM_BITS = (16, 24, 32)
MIN_SAMPLES, MAX_DURATION_SEC = 16, 120.0
LIMITER_DBFS, DEFAULT_LIMITER_DBFS = (-12.0, -0.1), -12.0
LOWEST_CEILING_DBFS, LOWEST_GAIN_DB = -60.0, -60.0

FLOOR_DBFS = -200.0
CLIP_LEVEL, DC_HAZARD, EDGE_LEVEL = 0.9999, 0.005, 0.05
LOW_CREST_DB, THERMAL_RMS_DBFS, THERMAL_SEC, LONG_SEC = 4.0, -18.0, 10.0, 60.0
TOLERANCE_DB = 1e-9                         # for a level that went through a logarithm
OVERSAMPLING, TAPS = 4, 12

BLOCKING = {
    'CEILING_EXCEEDED_BLOCK_PLAYBACK': 'The peak is above the ceiling of this mode. Render it lower by required_trim_db.',
    'CLIPPING_DETECTED': 'Samples are at full scale. Turning it down keeps the distortion: render it again.',
    'DC_OFFSET_SPEAKER_HAZARD': 'The mean is not zero. DC heats and displaces a voice coil: remove it at the source.',
    'LOW_CREST_THERMAL_HAZARD': 'A dense, loud and long signal heats voice coils. Shorten it, lower it or use a sweep.'}
WARNING = {
    'EXCESSIVE_STIMULUS_DURATION': 'It lasts more than 60 s. Split it and let the drivers cool.',
    'HARD_START_STOP_CLICK_RISK': 'It starts or stops with a jump, which is a click. Fade it in and out.'}
FLAGS = {**BLOCKING, **WARNING}
SAFETY_NOTE = ('Read-only: nothing was played or changed. This judges the digital waveform only, not the gain of the '
               'amplifier or the limits of the speaker.')


class StimulusAuditError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StimulusAuditError(f'{field}: must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise StimulusAuditError(f'{field}: must be finite')
    return value


def _forbidden(value, field):
    if not isinstance(value, bool):
        raise StimulusAuditError(f'{field}: must be true or false')
    if value:
        raise StimulusAuditError(f'{field}: this protection cannot be switched off', f'{field}_refused')


def _options(sample_rate_hz, mode, target_ceiling_dbfs, gain_db, limiter_dbfs, allow_clipping, allow_above_ceiling):
    """(ceiling, gain, limiter) after every check that needs no samples."""
    _forbidden(allow_clipping, 'allow_clipping')
    _forbidden(allow_above_ceiling, 'allow_above_ceiling')
    if not isinstance(mode, str) or mode not in CEILINGS_DBFS:
        raise StimulusAuditError(f"mode: must be one of {', '.join(CEILINGS_DBFS)}", 'invalid_mode')
    if type(sample_rate_hz) is not int or sample_rate_hz not in SAMPLE_RATES_HZ:
        raise StimulusAuditError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}",
                                 'invalid_sample_rate')
    ceiling = limit = CEILINGS_DBFS[mode]
    if target_ceiling_dbfs is not None:
        ceiling = _number(target_ceiling_dbfs, 'target_ceiling_dbfs')
        if ceiling > limit:
            raise StimulusAuditError(f'target_ceiling_dbfs: {ceiling:g} dBFS is above the hard ceiling of {limit:g} dBFS '
                                     f'for {mode}', 'ceiling_too_high')
        if ceiling < LOWEST_CEILING_DBFS:
            raise StimulusAuditError(f'target_ceiling_dbfs: must be at least {LOWEST_CEILING_DBFS:g} dBFS')
    gain = _number(gain_db, 'gain_db')
    if gain > 0:
        raise StimulusAuditError('gain_db: a boost is refused, only cuts are allowed', 'positive_gain_refused')
    if gain < LOWEST_GAIN_DB:
        raise StimulusAuditError(f'gain_db: must be at least {LOWEST_GAIN_DB:g} dB')
    limiter, (low, high) = _number(limiter_dbfs, 'limiter_dbfs'), LIMITER_DBFS
    if not low <= limiter <= high:
        raise StimulusAuditError(f'limiter_dbfs: must be from {low:g} to {high:g} dBFS', 'limiter_out_of_range')
    return ceiling, gain, limiter


def _duration(count, rate, stated):
    """The length in seconds. A stated one covers repeats, so it can be longer than the samples but not shorter."""
    actual = count / rate
    seconds = actual if stated is None else _number(stated, 'duration_sec')
    if not 0 < seconds <= MAX_DURATION_SEC or actual > MAX_DURATION_SEC:
        raise StimulusAuditError(f'duration_sec: must be above 0 and at most {MAX_DURATION_SEC:g} s', 'invalid_duration')
    if seconds < actual - 1 / rate:
        raise StimulusAuditError('duration_sec: is shorter than the samples', 'duration_mismatch')
    return seconds


def _count(samples):
    if isinstance(samples, (str, bytes, bytearray, dict, set, frozenset)) or not (
            hasattr(samples, '__len__') and hasattr(samples, '__iter__')):
        raise StimulusAuditError('samples: must be a list of numbers', 'invalid_samples')
    if len(samples) < MIN_SAMPLES:
        raise StimulusAuditError(f'samples: at least {MIN_SAMPLES} are needed', 'waveform_too_short')
    return len(samples)


def _normalized(samples, pcm_bits):
    """The samples as floats from -1 to 1."""
    if pcm_bits is not None and (type(pcm_bits) is not int or pcm_bits not in PCM_BITS):
        raise StimulusAuditError(f"pcm_bits: must be one of {', '.join(map(str, PCM_BITS))}")
    samples = list(samples)
    kinds, wanted = set(map(type, samples)), (int, float) if pcm_bits is None else int
    if any(kind is bool or not issubclass(kind, wanted) for kind in kinds):
        raise StimulusAuditError('samples: must all be ' + ('numbers' if pcm_bits is None else 'integers with pcm_bits'),
                                 'invalid_samples')
    if pcm_bits is None:
        if not all(value - value == 0 for value in samples):  # NaN and infinity give NaN
            raise StimulusAuditError('samples: NaN or infinity found', 'non_finite_samples')
        full = 1
    else:
        full = 2 ** (pcm_bits - 1)
    if max(samples) > (1 if pcm_bits is None else full - 1) or min(samples) < -full:
        raise StimulusAuditError('samples: outside of full scale', 'sample_out_of_range')
    return [value / full for value in samples]


# ---- measurement ---------------------------------------------------------------------------------
def to_dbfs(value):
    """20 * log10(|value|), at least -200."""
    return max(FLOOR_DBFS, 20 * math.log10(abs(value))) if value else FLOOR_DBFS


def _kernel(fraction):
    """The weights of the 12 samples around a point ``fraction`` after the sixth of them."""
    weights = []
    for index in range(TAPS):
        distance = index - (TAPS // 2 - 1) - fraction
        phase = math.pi * distance
        weights.append(math.sin(phase) / phase * math.cos(phase / TAPS) ** 2)
    total = math.fsum(weights)
    return tuple(weight / total for weight in weights)


KERNELS = tuple(_kernel(step / OVERSAMPLING) for step in range(1, OVERSAMPLING))


def estimate_true_peak(samples):
    """The linear peak of the waveform with three points between each two samples; never below the sample peak."""
    silence = [0.0] * (TAPS - 1)
    padded, best = [*silence, *samples, *silence], max(map(abs, samples))
    for k0, k1, k2, k3, k4, k5, k6, k7, k8, k9, k10, k11 in KERNELS:
        windows = zip(*(itertools.islice(padded, start, None) for start in range(TAPS)))
        points = [k0 * a + k1 * b + k2 * c + k3 * d + k4 * e + k5 * f + k6 * g + k7 * h + k8 * i + k9 * j + k10 * k + k11 * m
                  for a, b, c, d, e, f, g, h, i, j, k, m in windows]   # unrolled: this is the slow part
        best = max(best, max(points), -min(points))
    return best


def measure_waveform(samples):
    """The unrounded figures of a list of floats."""
    peak = max(max(samples), -min(samples))
    rms = math.sqrt(math.fsum(value * value for value in samples) / len(samples))
    offset = math.fsum(samples) / len(samples)
    runs = [sum(1 for _ in run) for hot, run in itertools.groupby(samples, lambda value: abs(value) >= CLIP_LEVEL) if hot]
    peak_dbfs, rms_dbfs = to_dbfs(peak), to_dbfs(rms)
    return {'peak_dbfs': peak_dbfs, 'rms_dbfs': rms_dbfs, 'crest_factor_db': peak_dbfs - rms_dbfs, 'dc_offset': offset,
            'dc_offset_dbfs': to_dbfs(offset), 'clipped_samples': sum(runs), 'max_consecutive_clipped': max(runs, default=0),
            'est_true_peak_dbfs': to_dbfs(estimate_true_peak(samples)),
            'first_sample': samples[0], 'last_sample': samples[-1]}


def required_trim_db(peak_dbfs, est_true_peak_dbfs, ceiling_dbfs):
    """The cut, 0 or negative, that brings both peaks to the ceiling."""
    trim = ceiling_dbfs - max(peak_dbfs, est_true_peak_dbfs)
    return 0.0 if trim >= -TOLERANCE_DB else math.floor(trim * 1e6) / 1e6


def _judge(figures, ceiling, seconds):
    """The flags, in the order of FLAGS."""
    found = {
        'CEILING_EXCEEDED_BLOCK_PLAYBACK':
            max(figures['peak_dbfs'], figures['est_true_peak_dbfs']) > ceiling + TOLERANCE_DB,
        'CLIPPING_DETECTED': figures['clipped_samples'] > 0,
        'DC_OFFSET_SPEAKER_HAZARD': abs(figures['dc_offset']) >= DC_HAZARD,
        'LOW_CREST_THERMAL_HAZARD': (figures['crest_factor_db'] < LOW_CREST_DB
                                     and figures['rms_dbfs'] > THERMAL_RMS_DBFS and seconds > THERMAL_SEC),
        'EXCESSIVE_STIMULUS_DURATION': seconds > LONG_SEC,
        'HARD_START_STOP_CLICK_RISK': max(abs(figures['first_sample']), abs(figures['last_sample'])) >= EDGE_LEVEL}
    return [flag for flag in FLAGS if found[flag]]


def audit_stimulus(samples, sample_rate_hz=48000, mode='measurement', *, duration_sec=None, target_ceiling_dbfs=None,
                   gain_db=0.0, limiter_dbfs=DEFAULT_LIMITER_DBFS, pcm_bits=None, allow_clipping=False,
                   allow_above_ceiling=False, preset=None):
    """The report on a waveform. Raises StimulusAuditError for what is refused.

    The figures are those of the samples as given. ``gain_db`` and ``limiter_dbfs`` are only for the configuration: an
    extra cut there does not unblock a hot file, which could also be played without that configuration.
    """
    ceiling, gain, limiter = _options(sample_rate_hz, mode, target_ceiling_dbfs, gain_db, limiter_dbfs, allow_clipping,
                                      allow_above_ceiling)
    count = _count(samples)
    seconds = _duration(count, sample_rate_hz, duration_sec)
    figures = measure_waveform(_normalized(samples, pcm_bits))
    flags = _judge(figures, ceiling, seconds)
    blocked = any(flag in BLOCKING for flag in flags)
    trim = required_trim_db(figures['peak_dbfs'], figures['est_true_peak_dbfs'], ceiling)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'mode': mode, 'sample_rate_hz': sample_rate_hz,
        'sample_count': count, 'duration_sec': round(seconds, 6),
        **{key: round(value, 6) + 0.0 if isinstance(value, float) else value for key, value in figures.items()},
        'ceiling_dbfs': ceiling, 'required_trim_db': trim, 'gain_db': gain + 0.0, 'limiter_dbfs': limiter,
        'flags': flags, 'findings': [{'flag': flag, 'severity': 'block' if flag in BLOCKING else 'warning',
                                      'message': FLAGS[flag]} for flag in flags],
        'status': 'blocked' if blocked else 'warning' if flags else 'pass', 'playback_allowed': not blocked,
        'applied': False, 'live_sound_changed': False, 'safety_note': SAFETY_NOTE}


SPEC_FIELDS = ('samples', 'sample_rate_hz', 'mode', 'duration_sec', 'target_ceiling_dbfs', 'gain_db', 'limiter_dbfs',
               'pcm_bits', 'allow_clipping', 'allow_above_ceiling')


def audit_spec(spec, preset=None):
    """``audit_stimulus`` for a dict of its arguments. Unknown fields are refused."""
    if not isinstance(spec, dict):
        raise StimulusAuditError('spec: must be an object')
    unknown = sorted(repr(field)[:40] for field in spec if field not in SPEC_FIELDS)
    if unknown:
        raise StimulusAuditError(f"spec: unknown field {', '.join(unknown[:5])}", 'unknown_field')
    if 'samples' not in spec:
        raise StimulusAuditError('samples: is missing', 'waveform_too_short')
    return audit_stimulus(**spec, preset=preset)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _config_of(report):
    if not report['playback_allowed']:
        raise StimulusAuditError(f"no configuration for a blocked stimulus: {', '.join(report['flags'])}",
                                 'stimulus_blocked')
    mode, rate = report['mode'], report['sample_rate_hz']
    config = {
        'title': f'Stimulus safety path ({mode})',
        'devices': {
            'samplerate': rate, 'chunksize': 2048 if rate > 48000 else 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': {
            # The gain equals the ceiling, so that even a signal at full scale comes out at the ceiling.
            'stimulus_ceiling': {'type': 'Gain', 'parameters': {
                'gain': report['ceiling_dbfs'] + report['gain_db'], 'scale': 'dB', 'inverted': False, 'mute': False}},
            'safety_limiter': {'type': 'Limiter', 'parameters': {
                'clip_limit': report['limiter_dbfs'], 'soft_clip': False}}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['stimulus_ceiling', 'safety_limiter']}]}
    lint = lint_dsp_config(config, sample_rate_hz=rate, speaker_mode='stereo')
    if lint['violations'] or lint['warnings']:
        raise StimulusAuditError('the configuration did not pass the DSP linter', 'linter_rejected')
    return config


def to_camilladsp_config(spec):
    """The configuration for a stimulus, which is audited here again. Refused if it is blocked."""
    return _config_of(audit_spec(spec))


def _yaml_of(report):
    config = _config_of(report)
    gain = config['filters']['stimulus_ceiling']['parameters']['gain']
    notes = [f"CamillaDSP stimulus safety path, {report['mode']}, ceiling {report['ceiling_dbfs']:g} dBFS. Not applied.",
             f'The gain of {gain:g} dB holds even a full-scale signal at or below the ceiling.',
             f"The audited stimulus peaks at {report['peak_dbfs']:.2f} dBFS and leaves at "
             f"{report['peak_dbfs'] + gain:.2f} dBFS.",
             'Replace both device placeholders before use.']
    return ''.join(f'# {note}\n' for note in notes) + dump_yaml(config)


def to_yaml(spec):
    """The same as YAML, with what has to be known before it is used."""
    return _yaml_of(audit_spec(spec))


# ---- presets -------------------------------------------------------------------------------------
def _amplitude(dbfs):
    return 10 ** (dbfs / 20)


def _faded(samples, rate, fade_in=0.05, fade_out=0.01):
    """Raised-cosine fades from and to zero, in place."""
    for seconds, order in ((fade_in, 1), (fade_out, -1)):
        count = int(seconds * rate)
        for index in range(count):
            samples[index if order == 1 else -1 - index] *= 0.5 - 0.5 * math.cos(math.pi * index / count)
    return samples


def _tone(freq, seconds, rate, dbfs):
    step, level = 2 * math.pi * freq / rate, _amplitude(dbfs)
    return [level * math.sin(step * index) for index in range(int(seconds * rate))]


def _sweep(low, high, seconds, rate, level):
    """A logarithmic sweep."""
    growth = math.log(high / low)
    scale = 2 * math.pi * low * seconds / growth
    return [level * math.sin(scale * math.expm1(growth * index / rate / seconds)) for index in range(int(seconds * rate))]


def _safe_sweep():
    return {'samples': _faded(_sweep(20.0, 20000.0, 1.0, 48000, _amplitude(-15.0)), 48000), 'sample_rate_hz': 48000,
            'mode': 'measurement'}


def _identify_burst(**options):
    burst = _faded(_tone(1000.0, 0.3, 48000, -22.0), 48000, 0.02, 0.02)
    gap = [0.0] * 9600
    return {'samples': burst + gap + burst + gap + burst, 'sample_rate_hz': 48000, 'mode': 'identify', **options}


def _clipped_sweep():
    hot = _faded(_sweep(20.0, 20000.0, 1.0, 48000, 1.5), 48000)
    return {'samples': [max(-1.0, min(1.0, value)) for value in hot], 'sample_rate_hz': 48000, 'mode': 'measurement'}


def _dc_fault():
    tone = _faded(_tone(1000.0, 1.0, 48000, -20.0), 48000)
    return {'samples': [value + 0.02 for value in tone], 'sample_rate_hz': 48000, 'mode': 'measurement'}


def _square():
    level = _amplitude(-14.5)
    return {'samples': _faded(([level] * 240 + [-level] * 240) * 1100, 48000), 'sample_rate_hz': 48000,
            'mode': 'measurement'}


_PRESETS = {
    'safe_measurement_sine_sweep_minus15dbfs': _safe_sweep,
    'safe_identify_burst_minus22dbfs': _identify_burst,
    'hot_clipped_sweep_blocked': _clipped_sweep,
    'dc_offset_fault_hazard': _dc_fault,
    'low_crest_square_thermal_hazard': _square,
    'unsafe_allow_above_ceiling': lambda: {**_safe_sweep(), 'allow_above_ceiling': True},
    'unsafe_identify_minus10dbfs': lambda: _identify_burst(target_ceiling_dbfs=-10.0)}
PRESETS = tuple(_PRESETS)


def preset_spec(name):
    """A new spec, with its samples, for a preset."""
    if not isinstance(name, str) or name not in _PRESETS:
        raise StimulusAuditError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return _PRESETS[name]()


def audit_preset(name):
    return audit_spec(preset_spec(name), preset=name)


# ---- command line --------------------------------------------------------------------------------
def _emit(text):
    """Print to stdout. A closed pipe, such as "| head", keeps the exit status and gives no traceback."""
    try:
        print(text.rstrip('\n'), flush=True)
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())
        finally:
            os.close(devnull)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.stimulus_clipping_audit_engine', allow_abbrev=False,
                     description='Audit a calibration or identify stimulus before playback. Read-only.',
                     epilog='Exit status: 0 audited, also when blocked (read playback_allowed); 2 refused or invalid.')
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    what.add_argument('--list-presets', action='store_true', help='print the names of the presets')
    how = parser.add_mutually_exclusive_group()
    how.add_argument('--json', action='store_true', help='print JSON')
    how.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP YAML; refused for a blocked stimulus')
    return parser


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def format_report(report):
    lines = [f"{report['preset'] or 'stimulus'}: {report['status'].upper()}, playback "
             f"{'allowed' if report['playback_allowed'] else 'NOT allowed'}",
             f"  {report['mode']}, {report['sample_rate_hz']} Hz, {report['duration_sec']:g} s",
             f"  peak {report['peak_dbfs']:.2f} dBFS, true peak about {report['est_true_peak_dbfs']:.2f} dBFS, "
             f"ceiling {report['ceiling_dbfs']:g} dBFS, trim {report['required_trim_db']:.2f} dB",
             f"  RMS {report['rms_dbfs']:.2f} dBFS, crest factor {report['crest_factor_db']:.2f} dB, "
             f"DC offset {report['dc_offset']:.6f}",
             f"  clipped samples {report['clipped_samples']}, longest run {report['max_consecutive_clipped']}"]
    lines += [f"  [{item['severity']}] {item['flag']}: {item['message']}" for item in report['findings']]
    return '\n'.join([*lines, report['safety_note']])


def main(argv=None):
    """Run the command. 0 is audited, also when blocked; 2 is refused or invalid."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        if options.emit_yaml:
            parser.error('--emit-yaml needs --preset')
        _emit(_json({'presets': list(PRESETS)}) if options.json else '\n'.join(PRESETS))
        return 0
    try:
        report = audit_preset(options.preset)
        _emit(_yaml_of(report) if options.emit_yaml else _json(report) if options.json else format_report(report))
        return 0
    except StimulusAuditError as error:
        if options.json:
            _emit(_json({'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': options.preset, 'status': 'refused',
                         'playback_allowed': False, 'applied': False, 'live_sound_changed': False,
                         'error': {'code': error.code, 'message': error.message}}))
        print(f'error: {error.code}: {error.message}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
