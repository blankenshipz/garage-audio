"""Safety linter, transfer functions and comparison of CamillaDSP configurations (stdlib only).

``lint_dsp_config`` checks a configuration and never raises for what is in it, ``analyze_chain_response`` gives the
magnitude and phase of every output, and ``diff_dsp_configs`` says what a change does to the level and the protection.

The coefficients are those of CamillaDSP 4.1 (the RBJ cookbook, and its own first-order, notch and Linkwitz filters).
Every way from a capture channel to an output is followed through the pipeline: ways from the same capture channel are
added with their phase, and different capture channels, which can carry any signal, with their magnitudes. That is the
highest gain a steady tone can get. The linter also adds ways with a different delay by magnitude, so that no comb peak
is missed. Static gains count: a boost that the headroom covers is a warning, one above the limit a violation.

Not covered: the volume faders, which are not in the configuration, peaks of a waveform above its steady level (the
limiter catches those), and coefficients in files. What cannot be evaluated is never passed.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import bisect
import cmath
import json
import math
import sys

from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
DEFAULT_SAMPLE_RATE_HZ = 48000
DEFAULT_TWEETER_HPF_FLOOR_HZ = 800.0
SPEED_OF_SOUND_MPS = 343.0                  # the one CamillaDSP uses for a delay in mm
SPEAKER_MODES = ('stereo', '2.1', '2.2', 'biamp')

# Limits of the options.
SAMPLE_RATE_HZ, FREQUENCY_HZ = (8000, 768_000), (0.1, 384_000.0)
TWEETER_FLOOR_HZ, PORT_TUNING_HZ, MAX_GAIN_DB = (800.0, 20_000.0), (5.0, 200.0), (-60.0, 12.0)
MAX_FREQUENCIES, MAX_CHANNELS, MAX_LABEL = 512, 64, 128
# Limits of a configuration, which keep the work small.
MAX_FILTERS, MAX_STEPS, MAX_STEP_NAMES, MAX_SECTIONS, MAX_TAPS, MAX_ORDER = 256, 256, 64, 512, 256, 16
MAX_PATHS, MAX_PATH_NAMES, MAX_TRACE = 64, 4096, 50_000
MAX_INPUT_BYTES = 1024 * 1024

SWEEP_LOW_HZ, SWEEP_HIGH_SHARE = 1.0, 0.49  # the share is of the sample rate
POINTS_PER_OCTAVE = 48
THIRD_OCTAVES_HZ = tuple(step * 10 ** decade for decade in range(6)
                         for step in (1.0, 1.25, 1.6, 2.0, 2.5, 3.15, 4.0, 5.0, 6.3, 8.0))
OCTAVE_BANDS_HZ = (16.0, 31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
FLOOR_DB, CEILING_DB = -300.0, 3000.0       # for a gain of zero, and for one too large to calculate
DIFF_FLOOR_DB = -120.0                      # below this a change of the level is not counted
GAIN_TOLERANCE_DB = 0.01
SUBSONIC_SHARE = 0.65                       # of the port tuning
# A protected output has to fall below its floor at least like a first-order high-pass there, the weakest one that is
# accepted, within this tolerance: a low-pass or a cut just above the floor also lowers what the fall is measured from.
PROTECTION_TOLERANCE_DB = 4.0
CROSSOVER_OVERLAP = math.sqrt(2)            # how far above the high-pass of a tweeter the low-pass of its woofer can be
TOLERANCE = 1e-9
BUTTERWORTH_Q = math.sqrt(0.5)

CHECKS = ('structure', 'filters', 'delays', 'cut_only', 'limiter', 'tweeter_highpass', 'subsonic_highpass')
SAFETY_RULE = 'Read-only: nothing was changed and no sound was played.'
# Trouble with a file or what is in it rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file', 'invalid_config'})


class DspLinterError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class _Bad(ValueError):
    """Something in a configuration that CamillaDSP would refuse or that cannot be evaluated."""


def error_payload(error):
    """{'code', 'message'} of a DspLinterError."""
    return {'code': error.code, 'message': error.message}


# ---- options -------------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise DspLinterError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _sample_rate(value):
    if type(value) is not int or not SAMPLE_RATE_HZ[0] <= value <= SAMPLE_RATE_HZ[1]:
        raise DspLinterError('sample_rate_hz: must be a whole number from {} to {}'.format(*SAMPLE_RATE_HZ))
    return value


def _channel_option(value, field):
    """A list of outputs, each its index from 0 or its label; None if it is not given."""
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_CHANNELS:
        raise DspLinterError(f'{field}: must be a list of 1 to {MAX_CHANNELS} output channels')
    for item in value:
        if not (type(item) is int and 0 <= item < MAX_CHANNELS or isinstance(item, str) and _printable(item)):
            raise DspLinterError(f'{field}: a channel is its index, 0 to {MAX_CHANNELS - 1}, or its label')
    return list(dict.fromkeys(value))


def _options(sample_rate_hz, speaker_mode, tweeter_channels, tweeter_hpf_floor_hz, ported_sub_channels,
             port_tuning_hz, max_gain_db):
    if speaker_mode is not None and (not isinstance(speaker_mode, str) or speaker_mode not in SPEAKER_MODES):
        raise DspLinterError(f"speaker_mode: must be one of {', '.join(SPEAKER_MODES)}")
    options = {
        'sample_rate_hz': _sample_rate(sample_rate_hz), 'speaker_mode': speaker_mode,
        'tweeter_channels': _channel_option(tweeter_channels, 'tweeter_channels'),
        'tweeter_hpf_floor_hz': _number(tweeter_hpf_floor_hz, 'tweeter_hpf_floor_hz', TWEETER_FLOOR_HZ, ' Hz'),
        'ported_sub_channels': _channel_option(ported_sub_channels, 'ported_sub_channels'),
        'port_tuning_hz': (None if port_tuning_hz is None
                           else _number(port_tuning_hz, 'port_tuning_hz', PORT_TUNING_HZ, ' Hz')),
        'max_gain_db': _number(max_gain_db, 'max_gain_db', MAX_GAIN_DB, ' dB')}
    if set(options['tweeter_channels'] or ()) & set(options['ported_sub_channels'] or ()):
        raise DspLinterError('ported_sub_channels: a channel cannot be a tweeter and a subwoofer')
    return options


# ---- findings ------------------------------------------------------------------------------------
class _Findings:
    """The checks of one report. A skipped check does not change the verdict."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []
        self.keys = {}                      # (check, subject) of every violation: the same one can have other numbers

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, subject, message, advice); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[2] for item in found) or message})
        for level, subject, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            if level == 'fail':
                self.keys.setdefault((name, subject), text)
            self.advise(advice)

    def advise(self, advice):
        if advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def verdict(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'

    def lists(self):
        return {'checks': self.checks, 'violations': self.violations, 'warnings': self.warnings,
                'recommendations': self.recommendations}


def _report(verdict, **parts):
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': verdict != 'fail',
            'verdict': verdict, **parts}


def _db(value):
    """20 log10 of a magnitude, inside FLOOR_DB to CEILING_DB; one that is not a number counts as the highest."""
    if value <= 1e-15:
        return FLOOR_DB
    return min(20 * math.log10(value), CEILING_DB) if value < 1e150 else CEILING_DB


def _tidy(value, digits=4):
    return None if value is None else round(value, digits) + 0.0  # no -0.0


def _printable(value):
    return 0 < len(value) <= MAX_LABEL and value.isprintable()


# ---- filters -------------------------------------------------------------------------------------
_REQUIRED = object()


class _Fields:
    """Checked access to one JSON object; what was never asked for is ``unknown``. None counts as not given."""

    def __init__(self, value, label):
        if not isinstance(value, dict):
            raise _Bad(f'{label} must be an object')
        self.value, self.label, self.seen = value, label, set()

    def get(self, key, default=None):
        self.seen.add(key)
        value = self.value.get(key)
        return default if value is None else value

    def number(self, key, low, high, default=_REQUIRED, inside=False):
        """A finite number from ``low`` to ``high``; with ``inside``, both are excluded."""
        value = self.get(key)
        if value is None and default is not _REQUIRED:
            return default
        if type(value) not in (int, float) or not (low < value < high if inside else low <= value <= high):
            words = f'above {low:g} and below {high:g}' if inside else f'from {low:g} to {high:g}'
            state = 'is missing' if value is None else f'must be a finite number {words}'
            raise _Bad(f'{self.label}: {key} {state}')
        return float(value)

    def whole(self, key, low, high):
        value = self.get(key)
        if type(value) is not int or not low <= value <= high:
            raise _Bad(f'{self.label}: {key} must be a whole number from {low} to {high}')
        return value

    def flag(self, key):
        value = self.get(key, False)
        if type(value) is not bool:
            raise _Bad(f'{self.label}: {key} must be true or false')
        return value

    def choice(self, key, allowed, default):
        value = self.get(key, default)
        if not isinstance(value, str) or value not in allowed:
            raise _Bad(f"{self.label}: {key} must be one of {', '.join(allowed)}")
        return value

    def items(self, key, limit):
        value = self.get(key)
        if not isinstance(value, (list, tuple)) or len(value) > limit:
            raise _Bad(f'{self.label}: {key} must be a list of at most {limit} entries')
        return value

    def unknown(self):
        return [key for key in self.value if key not in self.seen]


class _Filter:
    """One parsed filter: ``scale``, a whole number of ``samples`` of delay, and biquads or FIR taps."""

    def __init__(self, name, kind):
        self.name, self.kind, self.subtype = name, kind, None
        self.scale, self.samples, self.delay_s = 1.0, 0, 0.0
        self.sections, self.taps, self.marks = [], None, []
        self.highpass_hz = self.lowpass_hz = self.clip_db = None
        self.trouble = None                 # why it cannot be evaluated

    @property
    def shaped(self):
        return bool(self.sections) or self.taps is not None

    @property
    def is_pass(self):
        return self.highpass_hz is not None or self.lowpass_hz is not None


def _normal(b0, b1, b2, a0, a1, a2):
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def _rbj(kind, freq, rate, q=None, gain=0.0, bandwidth=None, slope=None):
    """(b0, b1, b2, a1, a2) of a second-order CamillaDSP filter, normalized to a0 = 1."""
    omega = 2 * math.pi * freq / rate
    sine, cosine, size = math.sin(omega), math.cos(omega), 10 ** (gain / 40)
    if slope is not None:
        alpha = sine / 2 * math.sqrt((size + 1 / size) * (1 / (slope / 12) - 1) + 2)
    elif bandwidth is not None:
        alpha = sine * math.sinh(math.log(2) / 2 * bandwidth * omega / sine)
    else:
        alpha = sine / (2 * q)
    if kind in ('Highshelf', 'Lowshelf'):   # the low shelf is the high shelf with the cosine mirrored
        side = 1 if kind == 'Highshelf' else -1
        up, down, root = size + 1, (size - 1) * side, 2 * math.sqrt(size) * alpha
        return _normal(size * (up + down * cosine + root), -2 * size * (down + up * cosine),
                       size * (up + down * cosine - root),
                       up - down * cosine + root, 2 * (down - up * cosine), up - down * cosine - root)
    if kind == 'Peaking':
        return _normal(1 + alpha * size, -2 * cosine, 1 - alpha * size,
                       1 + alpha / size, -2 * cosine, 1 - alpha / size)
    b = {'Highpass': ((1 + cosine) / 2, -(1 + cosine), (1 + cosine) / 2),
         'Lowpass': ((1 - cosine) / 2, 1 - cosine, (1 - cosine) / 2),
         'Notch': (1.0, -2 * cosine, 1.0), 'Bandpass': (alpha, 0.0, -alpha),
         'Allpass': (1 - alpha, -2 * cosine, 1 + alpha)}[kind]
    return _normal(*b, 1 + alpha, -2 * cosine, 1 - alpha)


def _first_order(kind, freq, rate, gain=0.0):
    tangent, size = math.tan(math.pi * freq / rate), 10 ** (gain / 40)
    if kind == 'HighpassFO':
        return _normal(1.0, -1.0, 0.0, 1 + tangent, tangent - 1, 0.0)
    if kind == 'LowpassFO':
        return _normal(tangent, tangent, 0.0, 1 + tangent, tangent - 1, 0.0)
    if kind == 'HighshelfFO':
        return _normal(size * tangent + size ** 2, size * tangent - size ** 2, 0.0,
                       size * tangent + 1, size * tangent - 1, 0.0)
    if kind == 'LowshelfFO':
        return _normal(size ** 2 * tangent + size, size ** 2 * tangent - size, 0.0, tangent + size, tangent - size, 0.0)
    return _normal(tangent - 1, tangent + 1, 0.0, tangent + 1, tangent - 1, 0.0)  # AllpassFO


def _general_notch(zero, pole, q, at_dc, rate):
    zero, pole = math.tan(math.pi * zero / rate) ** 2, math.tan(math.pi * pole / rate)
    alpha, pole = pole / q, pole ** 2
    gain = pole / zero if at_dc else 1.0
    return _normal(gain * (1 + zero), -2 * gain * (1 - zero), gain * (1 + zero),
                   1 + alpha + pole, 2 * pole - 2, 1 - alpha + pole)


def _linkwitz(actual, actual_q, target, target_q, rate):
    d0, d1 = (2 * math.pi * actual) ** 2, 2 * math.pi * actual / actual_q
    c0, c1 = (2 * math.pi * target) ** 2, 2 * math.pi * target / target_q
    centre = (actual + target) / 2
    warp = 2 * math.pi * centre / math.tan(math.pi * centre / rate)
    return _normal(d0 + warp * d1 + warp ** 2, 2 * (d0 - warp ** 2), d0 - warp * d1 + warp ** 2,
                   c0 + warp * c1 + warp ** 2, 2 * (c0 - warp ** 2), c0 - warp * c1 + warp ** 2)


_WIDTHS = {'Peaking': ('q', 'bandwidth'), 'Notch': ('q', 'bandwidth'), 'Bandpass': ('q', 'bandwidth'),
           'Allpass': ('q', 'bandwidth'), 'Highshelf': ('q', 'slope'), 'Lowshelf': ('q', 'slope'),
           'Highpass': ('q',), 'Lowpass': ('q',)}
_FIRST_ORDER = ('HighpassFO', 'LowpassFO', 'HighshelfFO', 'LowshelfFO', 'AllpassFO')
# Names that CamillaDSP does not have; the meaning is clear.
_ALIASES = {'Highpass12dB': 'Highpass', 'Lowpass12dB': 'Lowpass'}
_GAIN_DB, _Q, _COEFFICIENT = (-150.0, 150.0), (0.0, 1e6), (-1e12, 1e12)
_WIDTH_LIMITS = {'q': (*_Q, True), 'bandwidth': (0.0, 100.0, True), 'slope': (1e-6, 12.0, False)}


def _parse_biquad(item, fields, rate):
    kind = item.subtype
    name = _ALIASES.get(kind, kind)

    def corner(key='freq'):
        item.marks.append(fields.number(key, 0.0, rate / 2, inside=True))
        return item.marks[-1]

    if name in _WIDTHS:
        widths = _WIDTHS[name]
        width = next((key for key in widths if fields.get(key) is not None), 'q')
        low, high, inside = _WIDTH_LIMITS[width]
        default = BUTTERWORTH_Q if kind in _ALIASES else _REQUIRED
        options = {width: fields.number(width, low, high, default, inside)}
        if name in ('Peaking', 'Highshelf', 'Lowshelf'):
            options['gain'] = fields.number('gain', *_GAIN_DB)
        item.sections = [_rbj(name, corner(), rate, **options)]
    elif name in _FIRST_ORDER:
        gain = fields.number('gain', *_GAIN_DB) if 'shelf' in name else 0.0
        item.sections = [_first_order(name, corner(), rate, gain)]
    elif name == 'Free':
        item.sections = [tuple(fields.number(key, *_COEFFICIENT) for key in ('b0', 'b1', 'b2', 'a1', 'a2'))]
    elif name == 'GeneralNotch':
        item.sections = [_general_notch(corner('freq_z'), corner('freq_p'), fields.number('q_p', *_Q, inside=True),
                                        fields.flag('normalize_at_dc'), rate)]
    elif name == 'LinkwitzTransform':
        item.sections = [_linkwitz(corner('freq_act'), fields.number('q_act', *_Q, inside=True),
                                   corner('freq_target'), fields.number('q_target', *_Q, inside=True), rate)]
    else:
        item.trouble = 'has a biquad type that is not known here'
    if name in ('Highpass', 'HighpassFO'):
        item.highpass_hz = item.marks[0]
    elif name in ('Lowpass', 'LowpassFO'):
        item.lowpass_hz = item.marks[0]


def _butterworth(order):
    """The Q of every second-order section, and None for the first-order one of an odd order."""
    return [1 / (2 * math.sin(math.pi / order * (index + 0.5))) for index in range(order // 2)] \
        + [None] * (order % 2)


def _parse_combo(item, fields, rate):
    kind = item.subtype
    if kind in ('ButterworthHighpass', 'ButterworthLowpass', 'LinkwitzRileyHighpass', 'LinkwitzRileyLowpass'):
        freq, order = fields.number('freq', 0.0, rate / 2, inside=True), fields.whole('order', 1, MAX_ORDER)
        item.marks.append(freq)
        values = _butterworth(order)
        if kind.startswith('Linkwitz'):
            if order % 2:
                raise _Bad(f'{fields.label}: order must be even')
            values = _butterworth(order // 2) * 2
            if None in values:              # two first-order sections are one with a Q of 0.5
                values = [q for q in values if q is not None] + [0.5]
        name = 'Highpass' if kind.endswith('Highpass') else 'Lowpass'
        item.sections = [_first_order(name + 'FO', freq, rate) if q is None else _rbj(name, freq, rate, q)
                         for q in values]
        if name == 'Highpass':
            item.highpass_hz = freq
        else:
            item.lowpass_hz = freq
    elif kind == 'Tilt':
        gain = fields.number('gain', -100.0, 100.0, inside=True)
        item.sections = [_rbj('Lowshelf', 110.0, rate, 0.35, -gain / 2),
                         _rbj('Highshelf', 3500.0, rate, 0.35, gain / 2)]
    elif kind == 'FivePointPeq':
        for name, shape in (('ls', 'Lowshelf'), ('p1', 'Peaking'), ('p2', 'Peaking'), ('p3', 'Peaking'),
                            ('hs', 'Highshelf')):
            freq = fields.number('f' + name, 0.0, rate / 2, inside=True)
            q, gain = fields.number('q' + name, *_Q, inside=True), fields.number('g' + name, *_GAIN_DB)
            if q > 0.001:                   # CamillaDSP leaves out the others
                item.marks.append(freq)
                item.sections.append(_rbj(shape, freq, rate, q, gain))
    elif kind == 'GraphicEqualizer':
        low = fields.number('freq_min', 0.0, rate / 2, 20.0, True)
        high = fields.number('freq_max', 0.0, rate / 2, 20_000.0, True)
        gains = fields.items('gains', MAX_STEP_NAMES)
        if low >= high or not gains:
            raise _Bad(f'{fields.label}: freq_min must be below freq_max, and gains must not be empty')
        width = math.log2(high / low) / len(gains)
        for index, gain in enumerate(gains):
            if type(gain) not in (int, float) or not -40 <= gain <= 40:
                raise _Bad(f'{fields.label}: every gain must be a finite number from -40 to 40')
            if abs(gain) > 0.001:           # CamillaDSP leaves out the others
                freq = low * 2 ** ((index + 0.5) * width)
                item.marks.append(freq)
                item.sections.append(_rbj('Peaking', freq, rate, gain=gain, bandwidth=width))
    else:
        item.trouble = 'has a combination type that is not known here'


def _parse_delay(item, fields, rate):
    value = fields.number('delay', *_COEFFICIENT)
    unit = fields.choice('unit', ('us', 'ms', 'mm', 'samples'), 'ms')
    seconds = value * {'us': 1e-6, 'ms': 1e-3, 'mm': 1e-3 / SPEED_OF_SOUND_MPS, 'samples': 1 / rate}[unit]
    subsample = fields.flag('subsample')
    if value < 0:
        raise _NegativeDelay(f'{fields.label}: the delay is negative ({value:g} {unit})')
    if seconds > 60:
        raise _Bad(f'{fields.label}: the delay is longer than a minute')
    item.delay_s, delay = seconds, seconds * rate
    if not subsample:
        item.samples = math.floor(delay + 0.5)
    elif 0.1 <= delay < 1.1:                # Thiran allpass filters, as CamillaDSP builds them
        value = (1 - delay) / (1 + delay)
        item.sections = [(value, 1.0, 0.0, value, 0.0)]
    elif delay >= 1.1:
        whole = math.floor(delay) - 1
        part = delay - whole
        if part < 1.1:
            whole, part = whole - 1, part + 1
        one = 2 * (2 - part) / (1 + part)
        two = (2 - part) / (2 + part) * (1 - part) / (1 + part)
        item.samples, item.sections = whole, [(two, one, 1.0, one, two)]


class _NegativeDelay(_Bad):
    pass


def _gain_factor(fields, default=_REQUIRED):
    """The factor of a Gain filter or a mixer source, also as CamillaDSP limits it."""
    linear = fields.choice('scale', ('dB', 'linear'), 'dB') == 'linear'
    value = fields.number('gain', *((-10.0, 10.0) if linear else _GAIN_DB), default)
    factor = value if linear else 10 ** (value / 20)
    inverted, muted = fields.flag('inverted'), fields.flag('mute')
    return 0.0 if muted else -factor if inverted else factor


def _parse_other(item, fields, rate):
    """Every filter that is neither a biquad nor a combination of them."""
    if item.kind == 'Gain':
        item.scale = _gain_factor(fields)
    elif item.kind == 'Delay':
        _parse_delay(item, fields, rate)
    elif item.kind == 'Limiter':
        item.clip_db = fields.number('clip_limit', -1000.0, 1000.0, 0.0)
        fields.flag('soft_clip')
    elif item.kind == 'Conv' and item.subtype == 'Values':
        item.taps = [_Fields({'tap': tap}, fields.label).number('tap', *_COEFFICIENT)
                     for tap in fields.items('values', MAX_TAPS)]
        if not item.taps:
            raise _Bad(f'{fields.label}: values must not be empty')
    elif item.kind == 'Dither' or item.kind == 'Conv' and item.subtype == 'Dummy':
        fields.seen.update(fields.value)    # neither changes the level
    else:
        fields.seen.update(fields.value)
        item.trouble = {
            'Conv': 'has its coefficients in a file, which is not read',
            'Volume': 'follows a volume fader, which can boost',
            'Loudness': 'boosts by an amount that follows a volume fader',
            'DiffEq': 'is a free difference equation, which is not evaluated',
        }.get(item.kind, 'has a type that is not known here')


def _pole_radius(section):
    *_, a1, a2 = section
    root = cmath.sqrt(a1 * a1 - 4 * a2)
    return max(abs(-a1 + root), abs(-a1 - root)) / 2


def _parse_filter(name, spec, rate, found):
    """The filter. What is wrong with it goes to ``found[check]``; it then has ``trouble`` and is not evaluated."""
    label = f'Filter {name}'
    item = _Filter(name, None)

    def broken(check, message, advice):
        item.trouble = 'is not valid'
        item.sections, item.taps, item.highpass_hz, item.lowpass_hz, item.clip_db = [], None, None, None, None
        found[check].append(('fail', name, message + '.', advice))

    try:
        outer = _Fields(spec, label)
        kind = outer.get('type')
        if not isinstance(kind, str) or not _printable(kind):
            raise _Bad(f'{label}: type is missing')
        item.kind = kind
        fields = _Fields(outer.get('parameters', {}), label)
        outer.get('description')
        if kind not in ('Gain', 'Delay', 'Limiter'):
            item.subtype = fields.get('type')
            if kind in ('Biquad', 'BiquadCombo') and (not isinstance(item.subtype, str)
                                                      or not _printable(item.subtype)):
                raise _Bad(f'{label}: the type in its parameters is missing')
        (_parse_biquad if kind == 'Biquad' else _parse_combo if kind == 'BiquadCombo' else _parse_other)(
            item, fields, rate)
        if any(not math.isfinite(value) for section in item.sections for value in section):
            raise _Bad(f'{label}: a coefficient is not finite')
        unstable = [section for section in item.sections
                    if not (abs(section[4]) < 1 and abs(section[3]) < 1 + section[4])]
        if unstable:
            raise _Bad(f'{label} is unstable: it has a pole with a radius of {_pole_radius(unstable[0]):.6g}, '
                       'and it must be below 1')
    except _NegativeDelay as error:
        broken('delays', str(error), 'Delay the other channels instead: a delay cannot be negative.')
        return item
    except _Bad as error:
        broken('filters', str(error), 'Correct the filter; CamillaDSP refuses it too, or it is dangerous.')
        return item
    except (ArithmeticError, ValueError):
        broken('filters', f'{label}: its coefficients cannot be calculated', 'Use usual values for the filter.')
        return item
    if item.trouble is None:
        unknown = sorted(str(key)[:MAX_LABEL] for key in (*outer.unknown(), *fields.unknown()))
        if unknown:
            found['filters'].append(('warn', name, f'{label} has unknown fields, which were not used: '
                                     + ', '.join(ascii(key) for key in unknown[:8]) + '.',
                                     'Correct or remove the unknown fields; CamillaDSP can refuse them.'))
        if item.subtype in _ALIASES and kind == 'Biquad':
            found['filters'].append(('warn', name, f'{label}: {item.subtype} is not a type of CamillaDSP and was read '
                                     f'as {_ALIASES[item.subtype]}.', 'Use the type names of CamillaDSP.'))
    return item


# ---- pipeline ------------------------------------------------------------------------------------
class _Channel:
    """What reaches one channel at one place in the pipeline. Without ``paths`` it is silent."""

    def __init__(self, paths=None):
        self.paths = paths or {}            # {(capture channel, samples of delay, filter names): factor}
        self.highpass_hz = self.lowpass_hz = None   # what every path has passed
        self.ceiling_db = self.clip_db = None       # highest level after the last limiter, and its setting
        self.delay_s = 0.0
        self.filters, self.troubles, self.boosts, self.late = [], {}, {}, []
        self.passes = ()                    # high and low-pass filters since the last mixer


def _keep(target, value):
    for key, item in value.items():
        target.setdefault(key, item)


class _Model:
    """A parsed configuration: the channels at the end of its pipeline and the level of each."""

    def __init__(self, config, sample_rate_hz, found):
        self.found = found
        if not isinstance(config, dict):
            raise _Bad('The configuration must be an object')
        if isinstance(config.get('config'), dict) and not any(
                key in config for key in ('devices', 'filters', 'mixers', 'pipeline')):
            config = config['config']
        self.config = _Fields(config, 'The configuration')
        devices = _Fields(self.config.get('devices', {}), 'devices')
        self.rate_source = 'config' if devices.get('samplerate') is not None else 'option'
        self.rate = sample_rate_hz if self.rate_source == 'option' else devices.whole('samplerate', *SAMPLE_RATE_HZ)
        specs = self._table('filters')
        self.filters = {name: _parse_filter(name, spec, self.rate, found) for name, spec in specs.items()}
        if sum(len(item.sections) + len(item.taps or ()) // 4 for item in self.filters.values()) > MAX_SECTIONS:
            raise _Bad(f'The filters have more than {MAX_SECTIONS} sections in all')
        self.grid = self._grid()
        self.caches, self.own_gains, self.products, self.peaks = {}, {}, {}, {}
        self.labels, self.work = [], 0
        self.used, self.bypassed = set(), 0
        self.steps = self._steps()
        self.channels = [_Channel({(index, 0, ()): 1.0}) for index in range(self._capture_channels(devices))]
        for step in self.steps:
            self._apply(*step)
        self.outputs = {index: channel for index, channel in enumerate(self.channels) if channel.paths}
        if sum(len(key[2]) for channel in self.outputs.values() for key in channel.paths) > MAX_PATH_NAMES:
            raise _Bad('The pipeline has too many filters on its ways through the mixers')
        playback = devices.get('playback')
        if isinstance(playback, dict) and type(playback.get('channels')) is int \
                and playback['channels'] != len(self.channels):
            found['structure'].append((
                'warn', 'playback', f"The pipeline ends with {len(self.channels)} channels and the playback device has "
                f"{playback['channels']}.", 'Give the last mixer as many outputs as the playback device has.'))

    def _table(self, key):
        table = self.config.get(key, {})
        if not isinstance(table, dict) or len(table) > MAX_FILTERS:
            raise _Bad(f'{key} must be an object with at most {MAX_FILTERS} entries')
        if any(not isinstance(name, str) or not _printable(name) for name in table):
            raise _Bad(f'{key}: a name must be printable text of 1 to {MAX_LABEL} characters')
        return table

    # The pipeline as (kind, what, channels).
    def _steps(self):
        pipeline = self.config.get('pipeline', [])
        if not isinstance(pipeline, (list, tuple)) or len(pipeline) > MAX_STEPS:
            raise _Bad(f'pipeline must be a list of at most {MAX_STEPS} steps')
        mixers, steps = self._table('mixers'), []
        for index, value in enumerate(pipeline):
            step = _Fields(value, f'pipeline[{index}]')
            kind = step.get('type')
            step.get('description')
            bypassed = step.flag('bypassed')
            if kind == 'Filter':
                names, channels = step.items('names', MAX_STEP_NAMES), step.get('channels')
                if any(not isinstance(name, str) or name not in self.filters for name in names):
                    raise _Bad(f'pipeline[{index}]: names a filter that does not exist')
                if channels is not None:
                    channels = step.items('channels', MAX_CHANNELS)
                    if any(type(channel) is not int or not 0 <= channel < MAX_CHANNELS for channel in channels) \
                            or len(set(channels)) != len(channels):
                        raise _Bad(f'pipeline[{index}]: channels must be different whole numbers from 0 to '
                                   f'{MAX_CHANNELS - 1}')
                what = list(names)
            elif kind == 'Mixer':
                name, channels = step.get('name'), None
                if not isinstance(name, str) or name not in mixers:
                    raise _Bad(f'pipeline[{index}]: names a mixer that does not exist')
                what = _parse_mixer(name, mixers[name])
            elif kind == 'Processor':
                name, channels = step.get('name'), None
                processor = self._table('processors').get(name) if isinstance(name, str) else None
                if not isinstance(processor, dict):
                    raise _Bad(f'pipeline[{index}]: names a processor that does not exist')
                what = name
            else:
                raise _Bad(f'pipeline[{index}]: type must be Filter, Mixer or Processor')
            if step.unknown():
                raise _Bad(f'pipeline[{index}]: has an unknown field, so its meaning is not certain')
            if bypassed:
                self.bypassed += 1
            else:
                steps.append((kind, what, channels, index))
        return steps

    def _capture_channels(self, devices):
        """As the capture device says, otherwise as few as the pipeline needs."""
        capture = devices.get('capture')
        if isinstance(capture, dict) and capture.get('channels') is not None:
            return _Fields(capture, 'devices.capture').whole('channels', 1, MAX_CHANNELS)
        needed = 0
        for kind, what, channels, _ in self.steps:
            if kind == 'Mixer':
                return what['in']
            needed = max(needed, *(channel + 1 for channel in channels or ()), 0)
        if needed:
            return needed
        raise _Bad('The number of channels is not known: devices.capture.channels is missing')

    def _apply(self, kind, what, channels, index):
        if kind == 'Mixer':
            if what['in'] != len(self.channels):
                raise _Bad(f"pipeline[{index}]: the mixer {what['name']} takes {what['in']} channels and gets "
                           f'{len(self.channels)}')
            self.channels, self.labels = [self._mix(sources) for sources in what['outputs']], what['labels']
            return
        if kind == 'Processor':
            for channel in self.channels:
                channel.troubles.setdefault(what, f'The processor {what} is not evaluated here.')
                channel.ceiling_db = None
            return
        if channels is None:
            channels = range(len(self.channels))
        if any(channel >= len(self.channels) for channel in channels):
            raise _Bad(f'pipeline[{index}]: uses a channel that does not exist; there are {len(self.channels)}')
        for number in channels:
            for name in what:
                self.used.add(name)
                if self.channels[number].paths:
                    self._filter(self.channels[number], self.filters[name])

    def _count(self, work):
        self.work += work
        if self.work > MAX_TRACE:
            raise _Bad('The pipeline has too many steps, channels and ways through the mixers')

    def _filter(self, channel, item):
        self._count(len(channel.paths))
        channel.filters.append(item.name)
        if item.trouble:
            channel.troubles.setdefault(item.name, f'Filter {item.name} {item.trouble}.')
            channel.ceiling_db = None
            return
        if item.clip_db is not None:
            channel.clip_db, channel.late = item.clip_db, []
            channel.ceiling_db = item.clip_db if channel.ceiling_db is None else min(item.clip_db, channel.ceiling_db)
            return
        # Before the names are copied: a filter that is repeated thousands of times would take seconds.
        if item.shaped and any(len(names) >= MAX_PATH_NAMES for _, _, names in channel.paths):
            raise _Bad('The pipeline has too many filters on one way to an output')
        paths = {}
        for (source, samples, names), factor in channel.paths.items():
            if item.shaped:                 # the names stay sorted
                at = bisect.bisect_right(names, item.name)
                names = (*names[:at], item.name, *names[at:])
            key = source, samples + item.samples, names
            paths[key] = paths.get(key, 0.0) + _bounded(factor * item.scale)
        channel.paths = paths
        channel.delay_s += item.delay_s
        gain = self._own_gain(item)
        if channel.ceiling_db is not None:
            channel.ceiling_db += gain if item.kind == 'Gain' else max(gain, 0.0)
            if item.kind not in ('Delay', 'Dither') and (item.kind != 'Gain' or gain > 0):
                channel.late.append(item.name)
        if item.highpass_hz is not None:
            channel.highpass_hz = max(item.highpass_hz, channel.highpass_hz or 0.0)
        if item.lowpass_hz is not None:
            channel.lowpass_hz = min(item.lowpass_hz, channel.lowpass_hz or math.inf)
        if item.is_pass:                    # judged together: one section of a Butterworth filter can peak alone
            channel.passes += (item.name,)
        elif gain > 0:
            channel.boosts[f'Filter {item.name}'] = gain

    def _own_gain(self, item):
        """The highest gain of one filter alone, in dB."""
        if not item.shaped:
            return _db(abs(item.scale))
        if item.kind == 'Delay':
            return 0.0
        if item.name not in self.own_gains:
            self.own_gains[item.name] = _db(max(map(abs, self._response((item.name,), self.grid))))
        return self.own_gains[item.name]

    def _mix(self, sources):
        """The new channel of (channel, factor, label) sources."""
        result, inputs = _Channel(), []
        for number, factor, label in sources:
            source = self.channels[number]
            if not source.paths:
                continue
            inputs.append((source, factor))
            self._count(len(source.paths))
            for key, value in source.paths.items():
                result.paths[key] = _bounded(result.paths.get(key, 0.0) + value * factor)
            gain = _db(abs(factor))
            if gain > 0:
                result.boosts[label] = gain
            _keep(result.boosts, source.boosts)
            _keep(result.troubles, source.troubles)
            result.filters += [name for name in source.filters if name not in result.filters]
            result.late += [name for name in source.late if name not in result.late]
        if len(result.paths) > MAX_PATHS:
            raise _Bad(f'More than {MAX_PATHS} different ways lead to one channel')
        if not inputs:
            return result
        sources = [source for source, _ in inputs]
        result.delay_s = max(source.delay_s for source in sources)
        if all(source.highpass_hz is not None for source in sources):
            result.highpass_hz = min(source.highpass_hz for source in sources)
        if all(source.lowpass_hz is not None for source in sources):
            result.lowpass_hz = max(source.lowpass_hz for source in sources)
        if all(source.ceiling_db is not None for source in sources):
            result.ceiling_db = _db(math.fsum(10 ** (source.ceiling_db / 20) * abs(factor)
                                              for source, factor in inputs))
            result.clip_db = max(source.clip_db for source in sources)
        if len(sources) == 1:
            result.passes = sources[0].passes
        return result

    # ---- levels
    def _grid(self):
        """Frequencies from 1 Hz to 0.49 of the sample rate, 0 Hz and half the sample rate, denser at narrow filters."""
        top = SWEEP_HIGH_SHARE * self.rate
        count = math.ceil(math.log2(top / SWEEP_LOW_HZ) * POINTS_PER_OCTAVE)
        points = {SWEEP_LOW_HZ * (top / SWEEP_LOW_HZ) ** (index / count) for index in range(1, count)}
        points.update(THIRD_OCTAVES_HZ, OCTAVE_BANDS_HZ)
        for item in self.filters.values():
            points.update(item.marks)
            for *_, a1, a2 in item.sections:
                if a1 * a1 < 4 * a2:        # a pair of poles, with a resonance
                    radius = math.sqrt(a2)
                    centre = math.acos(min(max(-a1 / (2 * radius), -1.0), 1.0)) * self.rate / (2 * math.pi)
                    width = -math.log(radius) * self.rate / math.pi
                    points.add(centre)
                    if centre > 4 * width:
                        points.update(centre + width * step for step in (-2, -.5, .5, 2))
        points = {point for point in points if 0 < point < self.rate / 2}   # also a resonance outside the sweep
        return (0.0, *sorted(points | {SWEEP_LOW_HZ, top}), self.rate / 2)

    def _response(self, names, points):
        """The complex response of some filters in series, without their gain and delay."""
        key = names, points
        if key in self.products:
            return self.products[key]
        cache = self.caches.setdefault(points, {})
        result = [1.0] * len(points)
        for name in names:
            if name not in cache:
                cache[name] = self._single(self.filters[name], points)
            result = [a * b for a, b in zip(result, cache[name])]
        if len(self.products) >= 8:         # enough for left and right; more would take much memory
            self.products.pop(next(iter(self.products)))
        self.products[key] = result
        return result

    def _single(self, item, points):
        turns = [cmath.exp(-2j * math.pi * point / self.rate) for point in points]
        result = [1.0] * len(points)
        for b0, b1, b2, a1, a2 in item.sections:
            result = [value * _divide(b0 + z * (b1 + z * b2), 1 + z * (a1 + z * a2))
                      for value, z in zip(result, turns)]
        if item.taps is not None:
            result = [0.0] * len(points)
            for tap in reversed(item.taps):
                result = [value * z + tap for value, z in zip(result, turns)]
        return result

    def levels(self, channel, points):
        """(level, bound, sum) at every frequency: the highest magnitude for any signals on the capture channels, the
        same with ways of a different delay added by magnitude, and the complex sum for one signal on all of them."""
        groups = {}
        for (source, samples, names), factor in channel.paths.items():
            vector = self._response(names, points)
            total = groups.setdefault(source, {}).get(samples)
            groups[source][samples] = ([factor * value for value in vector] if total is None
                                       else [old + factor * value for old, value in zip(total, vector)])
        level, bound, whole = ([0.0] * len(points) for _ in range(3))
        for delays in groups.values():
            magnitudes = [list(map(abs, vector)) for vector in delays.values()]
            for vector in magnitudes:
                bound = [old + value for old, value in zip(bound, vector)]
            total = [0.0] * len(points)
            for samples, vector in delays.items():
                if samples:
                    vector = [value * cmath.exp(-2j * math.pi * (point * samples / self.rate % 1))
                              for value, point in zip(vector, points)]
                total = [old + value for old, value in zip(total, vector)]
            level = [old + value for old, value in zip(level, magnitudes[0] if len(magnitudes) == 1
                                                       else map(abs, total))]
            whole = [old + value for old, value in zip(whole, total)]
        return level, bound, whole

    def peak(self, channel, kind=1):
        """(dB, Hz) of the highest point of a channel; ``kind`` is 0 for the level and 1 for the bound."""
        order = list(dict.fromkeys(sorted(key[0] for key in channel.paths)))
        same = kind, tuple(sorted((order.index(source), samples, names, factor)
                                  for (source, samples, names), factor in channel.paths.items()))
        if same not in self.peaks:
            self.peaks[same] = self._peak(channel, kind)
        return self.peaks[same]

    def _peak(self, channel, kind):
        points = self.grid
        values = [_db(value) for value in self.levels(channel, points)[kind]]
        best = max(values)
        near = [index for index in range(1, len(points) - 1)
                if values[index] >= best - 1 and values[index] >= max(values[index - 1], values[index + 1])
                and values[index] > min(values[index - 1], values[index + 1]) + 1e-7]
        near = sorted(near, key=lambda index: -values[index])[:3]
        found = [(value, point) for value, point in zip(values, points)]
        for index in near:                  # look closer between the neighbours of the highest points
            low, high = points[index - 1], points[index + 1]
            for _ in range(2):
                step = (high - low) / 16
                fine = tuple(low + step * number for number in range(17))
                levels = [_db(value) for value in self.levels(channel, fine)[kind]]
                self.caches.pop(fine, None)
                found += zip(levels, fine)
                centre = fine[levels.index(max(levels))]
                low, high = max(centre - step, low), min(centre + step, high)
        best = max(value for value, _ in found)
        return best, min((point for value, point in found if value >= best - 1e-9),
                         key=lambda point: (not SWEEP_LOW_HZ <= point <= SWEEP_HIGH_SHARE * self.rate, point))

    def label(self, index):
        return self.labels[index] if index < len(self.labels) else None


def _bounded(factor):
    return min(max(factor, -1e60), 1e60)


def _divide(numerator, denominator):
    return numerator / denominator if denominator else 1e15


def _parse_mixer(name, spec):
    label = f'Mixer {name}'
    fields = _Fields(spec, label)
    size = _Fields(fields.get('channels'), f'{label}: channels')
    inputs, count = size.whole('in', 1, MAX_CHANNELS), size.whole('out', 1, MAX_CHANNELS)
    outputs = [None] * count
    for index, value in enumerate(fields.items('mapping', MAX_CHANNELS)):
        row = _Fields(value, f'{label}: mapping[{index}]')
        dest = row.whole('dest', 0, count - 1)
        if outputs[dest] is not None:
            raise _Bad(f'{label}: has more than one mapping for output {dest}')
        muted, sources = row.flag('mute'), []
        for source in row.items('sources', MAX_CHANNELS):
            source = _Fields(source, f'{label}: a source of output {dest}')
            channel, factor = source.whole('channel', 0, inputs - 1), _gain_factor(source, 0.0)
            if source.unknown():
                raise _Bad(f'{source.label} has an unknown field')
            if not source.flag('mute'):
                sources.append((channel, factor, f'{label}, input {channel} to output {dest},'))
        if row.unknown():
            raise _Bad(f'{row.label} has an unknown field')
        outputs[dest] = [] if muted else sources
    labels = fields.get('labels', [])
    if not isinstance(labels, (list, tuple)) or any(
            item is not None and (not isinstance(item, str) or not _printable(item)) for item in labels):
        raise _Bad(f'{label}: labels must be a list of printable text')
    return {'name': name, 'in': inputs, 'outputs': [sources or [] for sources in outputs], 'labels': labels}


def _found():
    return {name: [] for name in ('structure', 'filters', 'delays')}


# ---- lint ----------------------------------------------------------------------------------------
def _select(model, wanted):
    """(indexes of the outputs, those that are not routed or not known)."""
    indexes, missing = [], []
    for item in wanted:
        matches = [index for index in model.outputs if (index if type(item) is int else model.label(index)) == item]
        if matches:
            indexes += [index for index in matches if index not in indexes]
        else:
            missing.append(item)
    return indexes, missing


def _missing(found, missing):
    for item in missing:
        found.append(('fail', item, f'Output {item} is not routed, so its protection cannot be checked.',
                      'Name outputs that the pipeline feeds: an index from 0, or a label of the last mixer.'))


def _check_cut_only(model, limit, findings):
    found, peaks = [], {}
    quiet = max(limit, 0.0) + GAIN_TOLERANCE_DB
    for index, channel in model.outputs.items():
        peaks[index] = gain, freq = model.peak(channel)
        for name, text in channel.troubles.items():
            found.append(('fail', (index, name), f'Output {index}: the level cannot be verified. {text}',
                          'Replace what cannot be evaluated by biquad, gain and delay filters.'))
        if gain > limit + GAIN_TOLERANCE_DB:
            found.append(('fail', index, f'Output {index}: the chain reaches {gain:+.2f} dB at {freq:.4g} Hz; the '
                          f'limit is {limit:g} dB.', 'Remove the boost, lower the Q of a resonant high-pass or low-pass to '
                          '0.7071, or lower the gain before it.'))
    for index, channel in model.outputs.items():
        boosts = dict(channel.boosts)
        if channel.passes:
            gain = _db(max(map(abs, model._response(tuple(sorted(channel.passes)), model.grid))))
            boosts['The resonance of the high-pass and low-pass filters'] = gain
        for name, gain in boosts.items():
            if gain > quiet:
                found.append(('warn', (index, name), f'Output {index}: {name} boosts by {gain:.2f} dB on its own.',
                              'Prefer cuts: headroom that covers a boost can be changed later.'))
    findings.add('cut_only', found, f'No output is above {limit:g} dB at any frequency.')
    return peaks


def _check_limiter(model, findings):
    found = []
    for index, channel in model.outputs.items():
        if channel.clip_db is None:
            found.append(('fail', index, f'Output {index} has no limiter.',
                          'End the pipeline with a Limiter on every routed output.'))
        elif channel.clip_db > TOLERANCE:
            found.append(('fail', index, f'Output {index}: the limiter allows {channel.clip_db:+g} dBFS.',
                          'Set clip_limit to 0 or below.'))
        elif channel.ceiling_db is None:
            found.append(('fail', index, f'Output {index}: something after the limiter cannot be evaluated.',
                          'Make the limiter the last step.'))
        elif channel.ceiling_db > TOLERANCE:
            found.append(('fail', index, f'Output {index}: what follows the limiter raises its ceiling to '
                          f'{channel.ceiling_db:+.2f} dBFS.', 'Make the limiter the last step.'))
        elif channel.late:
            found.append(('warn', index, f"Output {index}: filters follow the limiter: {', '.join(channel.late[:8])}.",
                          'Make the limiter the last step.'))
    findings.add('limiter', found, 'Every routed output has a limiter at 0 dBFS or below.')


def _undone(model, channel, floor):
    """(Hz, dB relative to the highest level above the floor) where an output is too loud below the floor of its
    high-pass, or None. The corner of a filter says nothing about a boost elsewhere in the chain that takes it back."""
    levels = [(point, _db(value)) for point, value in zip(model.grid, model.levels(channel, model.grid)[1])]
    top = max((level for point, level in levels if point >= floor), default=FLOOR_DB)
    found = []
    for point, level in levels:
        if point < floor:
            fall = 10 * math.log10(1 + (floor / max(point, SWEEP_LOW_HZ)) ** 2)
            if level > max(top - fall + PROTECTION_TOLERANCE_DB, DIFF_FLOOR_DB):
                found.append((point, level - top))
    return max(found, key=lambda item: item[1], default=None)


def _undone_text(found, floor):
    return (f'its high-pass is undone by the rest of the chain: at {found[0]:.4g} Hz the level is {found[1]:+.2f} dB '
            f'relative to the highest one above {floor:.4g} Hz')


_UNDONE_ADVICE = 'Remove the low shelf, Linkwitz transform or other boost below the high-pass.'


def _check_tweeters(model, options, findings):
    """The indexes of the tweeter outputs."""
    floor, wanted = options['tweeter_hpf_floor_hz'], options['tweeter_channels']
    if wanted is None and options['speaker_mode'] != 'biamp':
        findings.skip('tweeter_highpass', 'No output was said to feed a tweeter alone.')
        return []
    found = []
    if wanted is not None:
        tweeters, missing = _select(model, wanted)
        _missing(found, missing)
    else:
        declared = _select(model, options['ported_sub_channels'] or ())[0]
        # Every output that is not low-passed could be a tweeter.
        tweeters = [index for index, channel in model.outputs.items() if channel.lowpass_hz is None
                    or channel.highpass_hz is not None and channel.highpass_hz >= floor - TOLERANCE]
        # Only a low-pass at the crossover to a tweeter, or below the floor, shows a woofer: a tweeter can have one too.
        crossover = max((model.outputs[index].highpass_hz or 0.0 for index in tweeters), default=0.0)
        highest = max(floor, crossover * CROSSOVER_OVERLAP) + TOLERANCE
        for index, channel in model.outputs.items():
            if index not in tweeters and index not in declared and channel.lowpass_hz > highest:
                state = ('no high-pass' if channel.highpass_hz is None
                         else f'a high-pass at only {channel.highpass_hz:g} Hz')
                found.append(('fail', index, f'Output {index} has {state} and a low-pass at {channel.lowpass_hz:g} Hz, '
                              'which is no crossover to a tweeter, so it could feed one without protection.',
                              'State which outputs feed a tweeter.'))
        if tweeters:
            found.append(('warn', 'guess', 'Outputs {} were taken for the tweeters, because of their filters.'.format(
                ', '.join(map(str, tweeters))), 'State which outputs feed a tweeter.'))
        else:
            found.append(('fail', 'none', 'No output has a high-pass for a tweeter.',
                          'State which outputs feed a tweeter and give them a high-pass.'))
    for index in tweeters:
        corner = model.outputs[index].highpass_hz
        if corner is None or corner < floor - TOLERANCE:
            state = 'no high-pass on every way to it' if corner is None else f'a high-pass at only {corner:g} Hz'
            found.append(('fail', index, f'Output {index} feeds a tweeter and has {state}; at least {floor:g} Hz '
                          'is needed.',
                          'Give every tweeter a high-pass at or above the floor, after the last mixer.'))
        elif undone := _undone(model, model.outputs[index], floor):
            found.append(('fail', index, f'Output {index} feeds a tweeter, and {_undone_text(undone, floor)}.',
                          _UNDONE_ADVICE))
    findings.add('tweeter_highpass', found, f'Every tweeter has a high-pass at {floor:g} Hz or above.')
    return tweeters


def _check_subs(model, options, findings):
    """The indexes of the outputs with a ported subwoofer."""
    wanted, tuning = options['ported_sub_channels'], options['port_tuning_hz']
    if wanted is None:
        findings.skip('subsonic_highpass', 'No output was said to feed a ported subwoofer.')
        return []
    found = []
    subs, missing = _select(model, wanted)
    _missing(found, missing)
    if tuning is None:
        found.append(('fail', 'tuning', 'The port tuning is not given, so the subsonic high-pass cannot be verified.',
                      'Give the tuning frequency of the port.'))
    else:
        floor = SUBSONIC_SHARE * tuning
        for index in subs:
            corner = model.outputs[index].highpass_hz
            if corner is None or corner < floor - TOLERANCE:
                state = ('no subsonic high-pass on every way to it' if corner is None
                         else f'a high-pass at only {corner:g} Hz')
                found.append(('fail', index, f'Output {index} feeds a ported subwoofer and has {state}; at least '
                              f'{floor:.4g} Hz is needed for a port tuned to {tuning:g} Hz.',
                              'Give it a subsonic high-pass: below its tuning a ported driver is not held back.'))
            elif undone := _undone(model, model.outputs[index], floor):
                found.append(('fail', index, f'Output {index} feeds a ported subwoofer, and '
                              f'{_undone_text(undone, floor)}.', _UNDONE_ADVICE))
    findings.add('subsonic_highpass', found, 'Every ported subwoofer has a subsonic high-pass.')
    return subs


def _lint(config, options):
    """(findings, model or None, channels of the report) of a configuration. Never raises for its content."""
    findings, found, model, trouble = _Findings(), _found(), None, None
    try:
        model = _Model(config, options['sample_rate_hz'], found)
        if not model.outputs:
            trouble, model = 'No output is routed, so there is nothing to verify.', None
    except _Bad as error:
        trouble = f'{error}.'
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        trouble = f'The configuration could not be read completely ({type(error).__name__}).'
    if trouble:
        found['structure'].append(('fail', 'structure', trouble, 'Correct the configuration and check it again.'))
    findings.add('structure', found['structure'], 'The configuration can be evaluated.')
    if model:
        for name, item in model.filters.items():
            if name not in model.used and item.trouble and item.trouble != 'is not valid':
                found['filters'].append(('warn', name, f'Filter {name} {item.trouble}. It is not in use.',
                                         'Remove filters that are not used.'))
    messages = {'filters': 'Every filter is finite and stable.', 'delays': 'No delay is negative.'}
    for name in ('filters', 'delays'):
        if model or found[name]:
            findings.add(name, found[name], messages[name])
        else:
            findings.skip(name, 'The configuration could not be evaluated.')
    if not model:
        for name in CHECKS[3:]:
            findings.skip(name, 'The configuration could not be evaluated.')
        return findings, None, []
    before = len(findings.checks)
    try:
        peaks = _check_cut_only(model, options['max_gain_db'], findings)
        _check_limiter(model, findings)
        tweeters, subs = _check_tweeters(model, options, findings), _check_subs(model, options, findings)
    except Exception as error:  # as above
        del findings.checks[before:]
        findings.add('cut_only', [('fail', 'level', f'The levels cannot be calculated ({type(error).__name__}).',
                                   'Correct the configuration and check it again.')], '')
        for name in CHECKS[4:]:
            findings.skip(name, 'The configuration could not be evaluated.')
        return findings, None, []
    if options['max_gain_db'] > 0:
        findings.advise('max_gain_db is above 0: this chain was not checked to be cut-only.')
    if model.bypassed:
        findings.advise(f'Steps that are bypassed and were not counted: {model.bypassed}. Check again before one is '
                        'switched on.')
    channels = [{
        'channel': index, 'label': model.label(index),
        'role': 'tweeter' if index in tweeters else 'ported_sub' if index in subs else None,
        'capture_channels': sorted({key[0] for key in channel.paths}), 'filters': channel.filters,
        'peak_gain_db': _tidy(peaks[index][0]), 'peak_freq_hz': _tidy(peaks[index][1]),
        'limiter_ceiling_db': _tidy(channel.ceiling_db), 'highpass_hz': _tidy(channel.highpass_hz),
        'lowpass_hz': _tidy(channel.lowpass_hz), 'delay_ms': _tidy(channel.delay_s * 1000, 6),
    } for index, channel in model.outputs.items()]
    return findings, model, channels


def lint_dsp_config(config, *, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ, speaker_mode=None, tweeter_channels=None,
                    tweeter_hpf_floor_hz=DEFAULT_TWEETER_HPF_FLOOR_HZ, ported_sub_channels=None, port_tuning_hz=None,
                    max_gain_db=0.0):
    """Check a CamillaDSP configuration, given as a dict or as ``{'config': dict}``.

    ``safe`` and ``ok`` are false only for the verdict ``fail``. An unusable configuration is a result with that
    verdict; only an unusable option raises DspLinterError. ``devices.samplerate`` wins over ``sample_rate_hz``, which is for a
    configuration without it: ``sample_rate_source`` says which was used.

    Channels are the indexes of CamillaDSP, from 0, or labels of the last mixer. With ``speaker_mode`` biamp and without
    ``tweeter_channels``, every output without a low-pass is taken for a tweeter, with a warning. One with only a
    low-pass fails, unless that is below the floor or near the high-pass of a tweeter. A high-pass counts only if
    everything that reaches the output passed one, and if the level below the floor really falls.
    ``limiter_ceiling_db`` includes what follows the limiter.
    """
    options = _options(sample_rate_hz, speaker_mode, tweeter_channels, tweeter_hpf_floor_hz, ported_sub_channels,
                       port_tuning_hz, max_gain_db)
    findings, model, channels = _lint(config, options)
    verdict = findings.verdict()
    return _report(verdict, safe=verdict != 'fail', inputs=options,
                   sample_rate_hz=model.rate if model else options['sample_rate_hz'],
                   sample_rate_source=model.rate_source if model else 'option', channels=channels, **findings.lists())


# ---- response ------------------------------------------------------------------------------------
def _frequencies(values, rate):
    if values is None:
        return tuple(value for value in THIRD_OCTAVES_HZ if value <= SWEEP_HIGH_SHARE * rate)
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_FREQUENCIES:
        raise DspLinterError(f'frequencies_hz: must be a list of 1 to {MAX_FREQUENCIES} numbers')
    high = min(FREQUENCY_HZ[1], rate / 2)
    return tuple(_number(value, f'frequencies_hz[{index}]', (FREQUENCY_HZ[0], high), ' Hz')
                 for index, value in enumerate(values))


def _channel_response(model, index, channel, points):
    level, _, whole = model.levels(channel, points)
    sweep = [_db(value) for value in model.levels(channel, model.grid)[0]]
    peak, freq = model.peak(channel, 0)
    inside = [(point, value) for point, value in zip(model.grid, sweep)
              if SWEEP_LOW_HZ <= point <= SWEEP_HIGH_SHARE * model.rate]
    low = min(inside, key=lambda item: item[1])
    bands = {}
    for band in OCTAVE_BANDS_HZ:
        if band <= SWEEP_HIGH_SHARE * model.rate:
            bands[f'{band:g}'] = _tidy(max(value for point, value in inside
                                           if band / math.sqrt(2) <= point <= band * math.sqrt(2)))
    return {'channel': index, 'label': model.label(index),
            'capture_channels': sorted({key[0] for key in channel.paths}),
            'magnitude_db': [_tidy(_db(value)) for value in level],
            'phase_deg': [_tidy(math.degrees(cmath.phase(value))) if abs(value) > 1e-15 else None for value in whole],
            'peak_gain_db': _tidy(peak), 'peak_freq_hz': _tidy(freq), 'min_gain_db': _tidy(low[1]),
            'min_freq_hz': _tidy(low[0]), 'band_summary_db': bands, 'dc_gain_db': _tidy(sweep[0]),
            'nyquist_gain_db': _tidy(sweep[-1]), 'delay_ms': _tidy(channel.delay_s * 1000, 6),
            'unevaluated': list(channel.troubles.values())}


def analyze_chain_response(config, *, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ, frequencies_hz=None):
    """The magnitude and phase of every routed output of a CamillaDSP configuration.

    ``magnitude_db`` is the highest gain for any signals on the capture channels, -300 for silence. ``phase_deg`` is
    that for the same signal on all of them, from -180 to 180 with the delays, and None where that is silent. The peak and
    the minimum come from a dense sweep from 1 Hz to 0.49 of the sample rate; the peak also counts what is outside it.
    ``band_summary_db`` has the highest gain in each octave. Limiters are left out.

    What cannot be evaluated counts as a gain of 1 and is listed: ``complete`` and ``ok`` are then false. A
    configuration that is not valid raises DspLinterError with the code ``invalid_config``.
    """
    rate, found = _sample_rate(sample_rate_hz), _found()
    try:
        model = _Model(config, rate, found)
        broken = [item[2] for items in found.values() for item in items if item[0] == 'fail']
        if broken or not model.outputs:
            raise _Bad(broken[0].rstrip('.') if broken else 'No output is routed')
        points = _frequencies(frequencies_hz, model.rate)
        channels = [_channel_response(model, *item, points) for item in model.outputs.items()]
    except DspLinterError:
        raise
    except _Bad as error:
        raise DspLinterError(f'{error}.', 'invalid_config') from None
    except Exception as error:
        raise DspLinterError(f'The configuration could not be evaluated ({type(error).__name__}).',
                             'invalid_config') from None
    complete = not any(channel['unevaluated'] for channel in channels)
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': complete,
            'complete': complete, 'sample_rate_hz': model.rate, 'sample_rate_source': model.rate_source,
            'frequencies_hz': list(points), 'channels': channels,
            'warnings': [item[2] for items in found.values() for item in items]}


# ---- diff ----------------------------------------------------------------------------------------
def _filter_changes(before, after):
    old, new = before.config.get('filters', {}), after.config.get('filters', {})
    return {'added': sorted(set(new) - set(old)), 'removed': sorted(set(old) - set(new)),
            'changed': sorted(name for name in set(old) & set(new) if old[name] != new[name]),
            'pipeline_changed': before.config.get('pipeline') != after.config.get('pipeline')
            or before.config.get('mixers') != after.config.get('mixers')}


def _compare(before, after):
    """(rows per channel, warnings) for two models."""
    top = SWEEP_HIGH_SHARE * min(before.rate, after.rate)
    points = tuple(sorted({point for point in (*before.grid, *after.grid) if SWEEP_LOW_HZ <= point <= top}))
    rows, found = [], []
    for index in sorted({*before.outputs, *after.outputs}):
        channels = [model.outputs.get(index) for model in (before, after)]
        old, new = ([max(_db(value), DIFF_FLOOR_DB) for value in model.levels(channel, points)[0]] if channel
                    else [DIFF_FLOOR_DB] * len(points) for model, channel in zip((before, after), channels))
        deltas = [b - a for a, b in zip(old, new)]
        boost, cut = max(deltas), min(deltas)
        ceilings = [channel and channel.ceiling_db for channel in channels]
        peaks = [_tidy(model.peak(channel, 0)[0]) if channel else None
                 for model, channel in zip((before, after), channels)]
        rows.append({'channel': index, 'label': after.label(index) or before.label(index),
                     'routed_before': channels[0] is not None, 'routed_after': channels[1] is not None,
                     'max_boost_delta_db': _tidy(max(boost, 0.0)),
                     'max_boost_freq_hz': _tidy(points[deltas.index(boost)]) if boost > 0 else None,
                     'max_cut_delta_db': _tidy(min(cut, 0.0)),
                     'max_cut_freq_hz': _tidy(points[deltas.index(cut)]) if cut < 0 else None,
                     'peak_gain_before_db': peaks[0], 'peak_gain_after_db': peaks[1],
                     'limiter_ceiling_before_db': _tidy(ceilings[0]), 'limiter_ceiling_after_db': _tidy(ceilings[1])})
        if all(channels) and ceilings[0] is not None and (
                ceilings[1] is None or ceilings[1] > ceilings[0] + TOLERANCE):
            found.append(('warn', index, f'Output {index}: the limiter allows a higher level than before.',
                          'Keep the ceiling of the limiter unless the speaker is known to take more.'))
    return rows, found


def diff_dsp_configs(before_config, after_config, *, sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ, speaker_mode=None,
                     tweeter_channels=None, tweeter_hpf_floor_hz=DEFAULT_TWEETER_HPF_FLOOR_HZ,
                     ported_sub_channels=None, port_tuning_hz=None, max_gain_db=0.0):
    """What changes between two configurations; both are checked like in ``lint_dsp_config``.

    A delta is after minus before in dB. ``max_boost_delta_db`` is the largest rise at any frequency (0 or more) and
    ``max_cut_delta_db`` the largest fall (0 or less); levels below -120 dB, and outputs that are not routed, count as
    -120 dB. ``safer_or_equal`` needs no new violation, no worse verdict, no rise above 0.01 dB and no higher limiter
    ceiling. The verdict is ``fail`` if the new configuration fails, and ``warn`` if it is not ``safer_or_equal``. If
    one of the two cannot be evaluated, the deltas are None.
    """
    options = _options(sample_rate_hz, speaker_mode, tweeter_channels, tweeter_hpf_floor_hz, ported_sub_channels,
                       port_tuning_hz, max_gain_db)
    (old, before, _), (new, after, _) = _lint(before_config, options), _lint(after_config, options)
    findings, rows, changes, boost, cut, raised = _Findings(), [], None, None, None, []
    verdicts = old.verdict(), new.verdict()
    fresh = [text for key, text in new.keys.items() if key not in old.keys]
    solved = [text for key, text in old.keys.items() if key not in new.keys]
    findings.add('after_config', [('fail', key, text, 'Do not use the new configuration.')
                                  for key, text in new.keys.items()]
                 or [('warn', text, text, 'Look at the warnings of the new configuration.') for text in new.warnings],
                 'The new configuration passes every check.')
    if before and after:
        try:
            rows, raised = _compare(before, after)
            changes = _filter_changes(before, after)
            boost = max(row['max_boost_delta_db'] for row in rows)
            cut = min(row['max_cut_delta_db'] for row in rows)
        except (ArithmeticError, ValueError, RecursionError):
            rows, raised, changes, boost, cut = [], [], None, None, None
    if boost is None:
        findings.add('level', [('warn', 'level', 'The two configurations cannot be compared, because one of them '
                                'cannot be evaluated.', 'Check each configuration on its own.')], '')
    else:
        found = [('warn', row['channel'], f"Output {row['channel']}: up to {row['max_boost_delta_db']:.2f} dB louder, "
                  f"at {row['max_boost_freq_hz']:.4g} Hz.", 'Start at a low volume after a change that makes an output '
                  'louder.') for row in rows if row['max_boost_delta_db'] > GAIN_TOLERANCE_DB]
        if before.rate != after.rate:
            found.append(('warn', 'rate', f'The sample rate changes from {before.rate} to {after.rate} Hz.',
                          'Check that the device takes the new sample rate.'))
        findings.add('level', found, 'No output gets louder at any frequency.')
        findings.add('limiter', raised, 'No limiter allows a higher level than before.')
    order = ('pass', 'warn', 'fail')
    safer = (boost is not None and boost <= GAIN_TOLERANCE_DB and not fresh and not raised
             and order.index(verdicts[1]) <= order.index(verdicts[0]))
    if not safer and findings.verdict() == 'pass':
        findings.add('comparison', [('warn', 'comparison', 'The new configuration is not at least as safe as the old '
                                     'one.', 'Compare both reports.')], '')
    return _report(findings.verdict(), inputs=options, safer_or_equal=safer, before_verdict=verdicts[0],
                   after_verdict=verdicts[1], max_boost_delta_db=boost, max_cut_delta_db=cut, channels=rows,
                   changes=changes, new_violations=fresh, resolved_violations=solved, **findings.lists())


# ---- command line --------------------------------------------------------------------------------
_OPTIONS = {'sample_rate_hz': 'sample_rate', 'speaker_mode': 'speaker_mode', 'tweeter_channels': 'tweeter_channel',
            'tweeter_hpf_floor_hz': 'tweeter_hpf_floor', 'ported_sub_channels': 'ported_sub_channel',
            'port_tuning_hz': 'port_tuning_hz', 'max_gain_db': 'max_gain_db', 'frequencies_hz': 'frequencies_hz'}


def _read(path, name):
    """The JSON value in a regular file of limited size, or on the standard input for ``-``."""
    if path != '-':
        try:
            return read_json_file(path, name, MAX_INPUT_BYTES)
        except TargetCurveError as error:
            raise DspLinterError(str(error), error.code) from None
    try:
        data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise DspLinterError(f'{name}: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    if len(data) > MAX_INPUT_BYTES:
        raise DspLinterError(f'{name}: larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise DspLinterError(f'{name}: not valid JSON', 'invalid_file') from None


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio lint-dsp`` action, or DspLinterError."""
    options = {field: getattr(args, name) for field, name in _OPTIONS.items() if getattr(args, name, None) is not None}
    rate = options.get('sample_rate_hz')
    if isinstance(rate, float) and rate.is_integer():
        options['sample_rate_hz'] = int(rate)
    for field in ('tweeter_channels', 'ported_sub_channels'):
        if field in options:                # digits are an index, everything else is a label
            options[field] = [int(text) if text.isascii() and text.isdigit() and len(text) < 9 else text
                              for text in options[field]]
    if action == 'diff':
        if args.before == '-' and args.after == '-':
            raise DspLinterError('BEFORE and AFTER: only one can be the standard input')
        return diff_dsp_configs(_read(args.before, 'BEFORE'), _read(args.after, 'AFTER'), **options)
    if (args.config_file is None) == (args.config is None):
        raise DspLinterError('CONFIG: give one file, either as CONFIG or with --config', 'missing_parameter')
    config = _read(args.config if args.config_file is None else args.config_file, 'CONFIG')
    return (lint_dsp_config if action == 'check' else analyze_chain_response)(config, **options)


def _title(channel):
    return f"Output {channel['channel']}" + (f" ({channel['label']})" if channel['label'] else '')


def _format_check(report):
    yield f"CamillaDSP configuration at {report['sample_rate_hz']} Hz"
    for channel in report['channels']:
        ceiling, corner = channel['limiter_ceiling_db'], channel['highpass_hz']
        yield (f"  {_title(channel)}: peak {channel['peak_gain_db']:+.2f} dB at {channel['peak_freq_hz']:.4g} Hz, "
               'limiter ' + ('missing' if ceiling is None else f'{ceiling:g} dBFS')
               + ('' if corner is None else f', high-pass {corner:g} Hz'))


def _format_response(report):
    yield f"Response at {report['sample_rate_hz']} Hz"
    for channel in report['channels']:
        yield (f"{_title(channel)}: peak {channel['peak_gain_db']:+.2f} dB at {channel['peak_freq_hz']:.4g} Hz, lowest "
               f"{channel['min_gain_db']:+.2f} dB at {channel['min_freq_hz']:.4g} Hz")
        yield '       Hz        dB  degrees'
        yield from (f"  {freq:>7g}  {level:>8.2f}  " + (f'{phase:>7.1f}' if phase is not None else '      -')
                    for freq, level, phase in zip(report['frequencies_hz'], channel['magnitude_db'],
                                                  channel['phase_deg']))
        yield from (f'Not evaluated: {text}' for text in channel['unevaluated'])


def _format_diff(report):
    yield f"Before: {report['before_verdict'].upper()}, after: {report['after_verdict'].upper()}"
    for channel in report['channels']:
        yield (f"  {_title(channel)}: at most {channel['max_boost_delta_db']:+.2f} dB louder and "
               f"{channel['max_cut_delta_db']:+.2f} dB quieter")
    yield from (f'New violation: {text}' for text in report['new_violations'])
    yield from (f'Solved: {text}' for text in report['resolved_violations'])
    yield 'Safer or equal: ' + ('yes' if report['safer_or_equal'] else 'no')


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    lines = [*{'check': _format_check, 'response': _format_response, 'diff': _format_diff}[action](report)]
    if 'verdict' in report:
        lines.append(f"Verdict: {report['verdict'].upper()}")
        lines += [f"  {check['status']:<8} {check['name']}" + (
            f": {check['message']}" if check['status'] in ('pass', 'skipped') else '') for check in report['checks']]
        lines += [f'Violation: {text}' for text in report['violations']]
    lines += [f'Warning: {text}' for text in report['warnings']]
    if report.get('recommendations'):
        lines += ['Recommended:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, SAFETY_RULE])
