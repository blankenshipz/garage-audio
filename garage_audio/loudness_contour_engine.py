"""Cut-only loudness compensation after ISO 226:2003, as a checked CamillaDSP configuration with a limiter.

``analyze(values)`` gives the report, ``dsp_config(values)`` the CamillaDSP configuration and ``render_yaml(config)`` its
text. ``values`` is a dict with the fields in DEFAULTS; ``preset_values`` returns those of a preset. An invalid or unsafe
value raises ``LoudnessContourError``, a ``ValueError``.

* Contour, ISO 226:2003 for 20 to 90 phon:
  A_f = 4.47e-3 (10^(0.025 L_N) - 1.15) + (0.4 * 10^((T_f + L_U) / 10 - 9))^alpha_f
  L_p = 10 / alpha_f * log10(A_f) - L_U + 94
* Differential = (L_p(f, listening) - listening) - (L_p(f, reference) - reference).
* Target = differential - its highest value. The peak is exactly 0 dB and everything else is a cut.
* A target deeper than ``max_compensation_cut_db`` is scaled down as a whole, not clamped, so it keeps its shape.
* Filters: a high shelf and a wide presence cut, fitted by a deterministic pattern search; a subsonic high-pass for a
  ported speaker; and always a limiter as the last filter.
* Headroom preserved = highest - lowest value of the applied target: the boost a receiver needs for the same tonal
  balance if it leaves the most sensitive band at 0 dB and raises the bass instead.

Standard library and this package only. Read-only: nothing is played, written or applied.
"""
import argparse
import cmath
import json
import math
import sys

from .biamp_crossover_alignment_engine import render_yaml
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000
CHANNELS = (0, 1)

# f_hz, alpha_f, L_U, T_f of ISO 226:2003, table 1.
ISO226_2003_TABLE = (
    (20.0, 0.532, -31.6, 78.5), (25.0, 0.506, -27.2, 68.7), (31.5, 0.480, -23.0, 59.5), (40.0, 0.455, -19.1, 51.1),
    (50.0, 0.432, -15.9, 44.0), (63.0, 0.409, -13.0, 37.5), (80.0, 0.387, -10.3, 31.5), (100.0, 0.367, -8.1, 26.5),
    (125.0, 0.349, -6.2, 22.1), (160.0, 0.330, -4.5, 17.9), (200.0, 0.315, -3.1, 14.4), (250.0, 0.301, -2.0, 11.4),
    (315.0, 0.288, -1.1, 8.6), (400.0, 0.276, -0.4, 6.2), (500.0, 0.267, 0.0, 4.4), (630.0, 0.259, 0.3, 3.0),
    (800.0, 0.253, 0.5, 2.2), (1000.0, 0.250, 0.0, 2.4), (1250.0, 0.246, -2.7, 3.5), (1600.0, 0.244, -4.1, 1.7),
    (2000.0, 0.243, -1.0, -1.3), (2500.0, 0.243, 1.7, -4.2), (3150.0, 0.243, 2.5, -6.0), (4000.0, 0.242, 1.2, -5.4),
    (5000.0, 0.242, -2.1, -1.5), (6300.0, 0.245, -7.1, 6.0), (8000.0, 0.254, -11.2, 12.6), (10000.0, 0.271, -10.7, 13.9),
    (12500.0, 0.301, -3.1, 12.3))
CONTOUR_HZ = tuple(row[0] for row in ISO226_2003_TABLE)
PHON_MIN, PHON_MAX = 20.0, 90.0

BUTTERWORTH_Q = 0.7071                      # sqrt(0.5) rounded down: neither a shelf nor a high-pass overshoots
MIN_SUBSONIC_HPF_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
MAX_PLAY_MINUTES = 240.0

# name: (lowest, highest, unit, code of the refusal)
LIMITS = {
    'reference_spl_db': (PHON_MIN, PHON_MAX, 'dB', 'phon_out_of_range'),
    'listening_spl_db': (PHON_MIN, PHON_MAX, 'dB', 'phon_out_of_range'),
    'max_compensation_cut_db': (0.5, 24.0, 'dB', 'invalid_input'),
    'shelf_q': (0.3, BUTTERWORTH_Q, '', 'unsafe_shelf_q'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS', 'unsafe_limiter'),
    'max_play_minutes': (1.0, MAX_PLAY_MINUTES, 'minutes', 'unsafe_play_time'),
    'fb_hz': (15.0, 150.0, 'Hz', 'invalid_input'),
    'subsonic_hpf_hz': (MIN_SUBSONIC_HPF_HZ, 150.0, 'Hz', 'unsafe_subsonic_hpf'),
}
OPTIONAL = ('fb_hz', 'subsonic_hpf_hz')
# True is always refused.
UNSAFE_FLAGS = {
    'allow_positive_boost': 'loudness compensation is cut-only: a bass or treble boost clips the amplifier and '
                            'over-drives the woofer',
    'allow_exceed_play_cap': 'the play time cap of 240 minutes cannot be lifted',
    'bypass_limiter': 'the limiter is mandatory and stays the last filter',
}
DEFAULTS = {
    'reference_spl_db': 82.0, 'listening_spl_db': 65.0, 'max_compensation_cut_db': 18.0, 'shelf_q': 0.5,
    'limiter_dbfs': -1.0, 'max_play_minutes': 240.0, 'fb_hz': None, 'subsonic_hpf_hz': None,
    'require_compensation': False, **dict.fromkeys(UNSAFE_FLAGS, False),
}
DEFAULT_PRESET = 'evening_workbench_65db_cut_only'
PRESETS = {
    'reference_82db_flat_bypass': ('Listening at the reference level: no compensation, limiter only', {
        'listening_spl_db': 82.0}),
    'evening_workbench_65db_cut_only': ('Evening level at the workbench, smooth mid and high cut', {}),
    'late_night_quiet_55db_deep_contour': ('Very quiet, ported speaker with a subsonic high-pass, 2 hours', {
        'listening_spl_db': 55.0, 'max_play_minutes': 120.0, 'fb_hz': 28.0, 'subsonic_hpf_hz': 21.0}),
    'background_podcast_68db_mild_warmth': ('Speech in the background: at most 5 dB of cut keeps voices clear', {
        'reference_spl_db': 80.0, 'listening_spl_db': 68.0, 'max_compensation_cut_db': 5.0}),
    'unsafe_positive_bass_loudness_boost': ('Refused: bass boosted like a receiver loudness button', {
        'allow_positive_boost': True}),
    'unsafe_shelf_q_overshoot': ('Refused: shelf with a Q of 1.2, which overshoots above 0 dB', {'shelf_q': 1.2}),
    'unsafe_play_cap_over_240min': ('Refused: 8 hours without a break', {'max_play_minutes': 480.0}),
}
SAFETY_NOTE = 'Calculated from entered levels, not measured. Nothing was played or changed.'

# Pattern search: start, lowest, highest and first step. Frequencies are searched in octaves above 1 Hz. The gains are
# shares of the deepest cut, and are never above zero.
SEARCH = ((math.log2(200), math.log2(60), math.log2(1000), 0.5),        # shelf frequency
          (-0.7, -1.0, 0.0, 0.1),                                       # shelf gain
          (math.log2(2500), math.log2(800), math.log2(6000), 0.5),      # presence frequency
          (-0.3, -1.0, 0.0, 0.1),                                       # presence gain
          (0.5, 0.3, 1.0, 0.1))                                         # presence Q
SEARCH_HALVINGS = 8


class LoudnessContourError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'refused', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def _bounded(name, value, low, high, unit='', code='invalid_input'):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int beyond the range of a float
        usable = False
    if not usable:
        raise LoudnessContourError(f'{name}: must be a finite number')
    if not low <= value <= high:
        raise LoudnessContourError(f'{name}: {value:g} is outside {low:g} to {high:g} {unit}'.rstrip(), code)
    return float(value)


def subsonic_floor_hz(fb_hz):
    """The lowest subsonic high-pass for a port tuned to ``fb_hz``."""
    return max(MIN_SUBSONIC_HPF_HZ, SUBSONIC_FB_RATIO * _bounded('fb_hz', fb_hz, *LIMITS['fb_hz']))


def validate(values=None):
    """All inputs, with the defaults filled in and every safety bound checked."""
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise LoudnessContourError('values: must be a dict')
    unknown = [name for name in values if name not in DEFAULTS]
    if unknown:
        raise LoudnessContourError(f'unknown input: {unknown[0]!r}')
    result = {**DEFAULTS, **values}
    for name in (*UNSAFE_FLAGS, 'require_compensation'):
        if type(result[name]) is not bool:
            raise LoudnessContourError(f'{name}: must be true or false')
    for name, reason in UNSAFE_FLAGS.items():
        if result[name]:
            raise LoudnessContourError(f'{name}: {reason}', 'unsafe_override')
    for name, limits in LIMITS.items():
        if result[name] is not None or name not in OPTIONAL:
            result[name] = _bounded(name, result[name], *limits)
    if result['fb_hz'] is not None:
        floor = subsonic_floor_hz(result['fb_hz'])
        if result['subsonic_hpf_hz'] is None:
            result['subsonic_hpf_hz'] = floor
        elif result['subsonic_hpf_hz'] < floor:
            raise LoudnessContourError(
                f"subsonic_hpf_hz: {result['subsonic_hpf_hz']:g} Hz is below {floor:g} Hz, max(18, 0.75 x Fb) for this "
                'port', 'unsafe_subsonic_hpf')
    elif result['subsonic_hpf_hz'] is not None:
        raise LoudnessContourError('subsonic_hpf_hz: needs fb_hz, the tuning of the port')
    if result['require_compensation'] and result['listening_spl_db'] > result['reference_spl_db']:
        raise LoudnessContourError('listening_spl_db: is above the reference level, where compensation would have to '
                                   'boost the midrange', 'listening_above_reference')
    return result


def preset_values(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise LoudnessContourError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {**DEFAULTS, **PRESETS[name][1]}


# ---- contours ------------------------------------------------------------------------------------
def _anchor_spl_db(row, phon):
    _, alpha, transfer, threshold = row
    loudness = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (0.4 * 10 ** ((threshold + transfer) / 10 - 9)) ** alpha
    return 10 / alpha * math.log10(loudness) - transfer + 94


def iso226_spl_db(freq_hz, phon):
    """The level in dB SPL at which a tone is as loud as ``phon``. Between table rows it is interpolated over log f."""
    freq = _bounded('freq_hz', freq_hz, CONTOUR_HZ[0], CONTOUR_HZ[-1], 'Hz')
    level = _bounded('phon', phon, PHON_MIN, PHON_MAX, 'phon', 'phon_out_of_range')
    for low, high in zip(ISO226_2003_TABLE, ISO226_2003_TABLE[1:]):
        if freq <= high[0]:
            break
    if freq in (low[0], high[0]):
        return _anchor_spl_db(low if freq == low[0] else high, level)
    part = math.log(freq / low[0]) / math.log(high[0] / low[0])
    return (1 - part) * _anchor_spl_db(low, level) + part * _anchor_spl_db(high, level)


def differential_curve_db(reference_spl_db, listening_spl_db):
    """What each frequency of CONTOUR_HZ needs more than 1000 Hz to sound as at the reference level."""
    return tuple((iso226_spl_db(freq, listening_spl_db) - listening_spl_db)
                 - (iso226_spl_db(freq, reference_spl_db) - reference_spl_db) for freq in CONTOUR_HZ)


def normalized_curve_db(reference_spl_db, listening_spl_db, max_cut_db=None):
    """The differential below its own peak: the highest value is 0.0. Flat if listening is not below the reference."""
    delta = differential_curve_db(reference_spl_db, listening_spl_db)
    if listening_spl_db >= reference_spl_db:
        return (0.0,) * len(delta)
    peak = max(delta)
    curve = tuple(value - peak for value in delta)
    deepest = -min(curve)
    if max_cut_db is not None:
        limit = _bounded('max_compensation_cut_db', max_cut_db, *LIMITS['max_compensation_cut_db'])
        if deepest > limit:
            curve = tuple(value * limit / deepest + 0.0 for value in curve)
    return curve


# ---- filters -------------------------------------------------------------------------------------
def biquad_db(kind, freq_hz, corner_hz, gain_db, q):
    """The level of a CamillaDSP Highshelf or Peaking biquad at one frequency."""
    a, omega = 10 ** (gain_db / 40), 2 * math.pi * corner_hz / SAMPLE_RATE_HZ
    cosine, alpha = math.cos(omega), math.sin(omega) / (2 * q)
    if kind == 'Highshelf':
        slope = 2 * math.sqrt(a) * alpha
        b = (a * (a + 1 + (a - 1) * cosine + slope), -2 * a * (a - 1 + (a + 1) * cosine),
             a * (a + 1 + (a - 1) * cosine - slope))
        c = (a + 1 - (a - 1) * cosine + slope, 2 * (a - 1 - (a + 1) * cosine), a + 1 - (a - 1) * cosine - slope)
    else:
        b = (1 + alpha * a, -2 * cosine, 1 - alpha * a)
        c = (1 + alpha / a, -2 * cosine, 1 - alpha / a)
    z = cmath.exp(-2j * math.pi * freq_hz / SAMPLE_RATE_HZ)
    return 20 * math.log10(abs((b[0] + b[1] * z + b[2] * z * z) / (c[0] + c[1] * z + c[2] * z * z)))


def fitted_level_db(fit, freq_hz):
    """Shelf and presence cut together, without the subsonic high-pass."""
    return (biquad_db('Highshelf', freq_hz, fit['shelf_hz'], fit['shelf_gain_db'], fit['shelf_q'])
            + biquad_db('Peaking', freq_hz, fit['presence_hz'], fit['presence_gain_db'], fit['presence_q']))


def fit_filters(curve, shelf_q):
    """The shelf and the presence cut closest to ``curve``, with the error in dB. None for a flat curve."""
    deepest = -min(curve)
    if deepest <= 0:
        return None

    def filters(point):
        # Rounded here, so that the reported error is that of the emitted filters.
        return {'shelf_hz': round(2 ** point[0], 1), 'shelf_gain_db': round(point[1] * deepest, 2) + 0.0,
                'shelf_q': shelf_q, 'presence_hz': round(2 ** point[2], 1),
                'presence_gain_db': round(point[3] * deepest, 2) + 0.0, 'presence_q': round(point[4], 3)}

    def errors(fit):
        return [fitted_level_db(fit, freq) - value for freq, value in zip(CONTOUR_HZ, curve)]

    def cost(point):
        found = errors(filters(point))
        # Heavily discourage a cut below the deepest one asked for.
        excess = max(0.0, max(-deepest - value - error for value, error in zip(curve, found)))
        return sum(error * error for error in found) + 1e4 * excess
    point = [item[0] for item in SEARCH]
    best, scale = cost(point), 1.0
    for _ in range(SEARCH_HALVINGS):
        improved = True
        while improved:
            improved = False
            for index, (_, low, high, step) in enumerate(SEARCH):
                for sign in (-1, 1):
                    trial = list(point)
                    trial[index] = max(low, min(high, point[index] + sign * step * scale))
                    result = cost(trial)
                    if result < best - 1e-9:
                        point, best, improved = trial, result, True
        scale /= 2
    fit = filters(point)
    found = errors(fit)
    return {**fit, 'rms_error_db': math.sqrt(sum(error * error for error in found) / len(found)),
            'max_error_db': max(map(abs, found))}


def _tidy(value, digits=6):
    if type(value) is float:
        return round(value, digits) + 0.0
    if type(value) is dict:
        return {key: _tidy(item, digits) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item, digits) for item in value]
    return value


def _build(inputs, fit):
    filters = {}

    def add(name, kind, **parameters):
        filters[name] = {'type': kind, 'parameters': parameters}
    if inputs['subsonic_hpf_hz'] is not None:
        add('subsonic_highpass', 'Biquad', type='Highpass', freq=inputs['subsonic_hpf_hz'], q=BUTTERWORTH_Q)
    if fit:
        for name, kind, label in (('loudness_shelf', 'Highshelf', 'shelf'), ('loudness_presence', 'Peaking', 'presence')):
            if fit[label + '_gain_db'] < 0:
                add(name, 'Biquad', type=kind, freq=fit[label + '_hz'], gain=fit[label + '_gain_db'],
                    q=fit[label + '_q'])
    add('limiter', 'Limiter', clip_limit=inputs['limiter_dbfs'])
    return _tidy({
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 2, 'format': 'F32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(CHANNELS), 'names': list(filters)}]})


def lint_config(config, inputs):
    """The report of the DSP linter, with the port of this speaker."""
    ported = inputs['fb_hz'] is not None
    return lint_dsp_config(config, ported_sub_channels=list(CHANNELS) if ported else None,
                           port_tuning_hz=inputs['fb_hz'])


def _evaluate(values):
    inputs = validate(values)
    levels = inputs['reference_spl_db'], inputs['listening_spl_db']
    wanted = -min(normalized_curve_db(*levels))
    curve = normalized_curve_db(*levels, inputs['max_compensation_cut_db'])
    applied = max(curve) - min(curve)
    fit = fit_filters(curve, inputs['shelf_q'])
    config = _build(inputs, fit)
    lint = lint_config(config, inputs)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise LoudnessContourError('configuration: refused by the DSP linter: '
                                   + '; '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    return _tidy({
        'schema_version': SCHEMA_VERSION, 'verdict': 'pass', 'refused': False, 'applied': False,
        'live_sound_changed': False,
        'inputs': {name: value for name, value in inputs.items() if name not in UNSAFE_FLAGS},
        'mode': 'cut_only' if fit else 'flat_bypass', 'peak_gain_db': max(curve),
        'contour_cut_db': wanted, 'applied_cut_db': applied, 'cut_scale': applied / wanted if wanted else 1.0,
        'cut_at_1khz_db': curve[CONTOUR_HZ.index(1000.0)], 'headroom_preserved_db': applied,
        'target_curve': [{'freq_hz': freq, 'gain_db': value} for freq, value in zip(CONTOUR_HZ, curve)],
        'fit': fit, 'subsonic_hpf_hz': inputs['subsonic_hpf_hz'], 'limiter_dbfs': inputs['limiter_dbfs'],
        'max_play_minutes': inputs['max_play_minutes'],
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'safety_note': SAFETY_NOTE}), config


def analyze(values=None):
    """The report for one listening level."""
    return _evaluate(values)[0]


def dsp_config(values=None):
    """The CamillaDSP configuration as a dict."""
    return _evaluate(values)[1]


def evaluate_all_presets():
    """Every preset with its report, or with the refusal of an unsafe one."""
    results = {}
    for name in PRESETS:
        try:
            results[name] = analyze(preset_values(name))
        except LoudnessContourError as error:
            results[name] = error_payload(error)
    return results


# ---- command line --------------------------------------------------------------------------------
def format_report(report, title='custom'):
    inputs, fit, subsonic = report['inputs'], report['fit'], report['subsonic_hpf_hz']
    lines = [f"{title}: {report['verdict']}, {report['mode']}, {inputs['listening_spl_db']:g} dB against a reference of "
             f"{inputs['reference_spl_db']:g} dB"]
    if fit:
        scaled = f", scaled to {report['cut_scale']:.0%} of the contour" if report['cut_scale'] < 1 else ''
        lines += [f"  Target     peak {report['peak_gain_db']:.1f} dB, deepest cut -{report['applied_cut_db']:.2f} dB, "
                  f"{report['cut_at_1khz_db']:.2f} dB at 1 kHz{scaled}",
                  f"  Shelf      {fit['shelf_gain_db']:.2f} dB at {fit['shelf_hz']:g} Hz, Q {fit['shelf_q']:g}",
                  f"  Presence   {fit['presence_gain_db']:.2f} dB at {fit['presence_hz']:g} Hz, Q {fit['presence_q']:g}",
                  f"  Fit error  {fit['rms_error_db']:.2f} dB rms, {fit['max_error_db']:.2f} dB at most"]
    return '\n'.join([
        *lines,
        f"  Headroom   {report['headroom_preserved_db']:.2f} dB preserved against a loudness boost",
        f"  Protection subsonic {'none' if subsonic is None else f'{subsonic:g} Hz'}, "
        f"limiter {report['limiter_dbfs']:g} dBFS, at most {report['max_play_minutes']:g} minutes",
        f"  DSP linter {report['lint']['verdict']}", report['safety_note']])


def _format_all(results):
    lines = []
    for name, item in results.items():
        detail = item['error']['message'] if item['refused'] else (
            f"{item['mode']}, deepest cut {-item['applied_cut_db'] + 0.0:.2f} dB, "
            f"limiter {item['limiter_dbfs']:g} dBFS")
        lines.append(f"{item['verdict']:<8} {name:<36} {detail}")
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.loudness_contour_engine',
                                     description='Cut-only ISO 226:2003 loudness compensation. Read-only.',
                                     allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--preset', help=f'start from this preset (default {DEFAULT_PRESET})')
    action.add_argument('--list-presets', action='store_true')
    action.add_argument('--all-presets', action='store_true', help='evaluate every preset; the unsafe ones are refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    for name, (low, high, unit, _) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar=(unit or 'Q').upper(),
                            help=f'{low:g} to {high:g}')
    parser.add_argument('--require-compensation', action='store_true', default=None,
                        help='refuse, instead of a flat bypass, if listening is louder than the reference')
    for name, reason in UNSAFE_FLAGS.items():
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None,
                            help='always refused: ' + reason)
    return parser


def _run(args):
    given = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    if args.list_presets or args.all_presets:
        validate({name: value for name, value in given.items() if name in UNSAFE_FLAGS})
        if given or args.emit_yaml:
            raise LoudnessContourError('--list-presets and --all-presets: only --json can be added')
        if args.list_presets:
            if args.json:
                return json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2)
            return '\n'.join(f'{name:<38}{item[0]}' for name, item in PRESETS.items())
        results = evaluate_all_presets()
        return json.dumps(results, indent=2, allow_nan=False) if args.json else _format_all(results)
    name = DEFAULT_PRESET if args.preset is None else args.preset
    values = preset_values(name)
    if 'fb_hz' in given:                    # the high-pass of the preset was for another tuning
        values['subsonic_hpf_hz'] = None
    report, config = _evaluate({**values, **given})
    if args.emit_yaml:
        return render_yaml(config).rstrip('\n')
    if args.json:
        return json.dumps({'preset': name, 'overrides': given, **report}, indent=2, allow_nan=False)
    return format_report(report, name + (' (changed)' if given else ''))


def main(argv=None):
    """0 is safe, 2 refused or invalid."""
    args = _parser().parse_args(argv)
    try:
        print(_run(args))
    except LoudnessContourError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
