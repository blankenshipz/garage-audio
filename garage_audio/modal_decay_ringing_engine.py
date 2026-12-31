"""Low-frequency modal decay (waterfall ringing), modal Q and cut-only modal damping (stdlib only).

``evaluate_modal_decay(modes, ...)`` judges 1 to 6 measured room modes and returns a plain JSON dict.
``build_camilladsp_config`` makes the matching CamillaDSP configuration and ``render_yaml`` its text.
Everything unusable or unsafe raises ``ModalDecaySafetyError``, a ``ValueError``; the command line then exits with 2.
Read-only: nothing here plays sound, writes a file or applies a setting.

Per mode, with T60 in seconds:

* q_mode = pi * f * T60 / (6 * ln 10), about 0.2274 * f * T60
* decay rate = 60 / T60 dB/s, modal bandwidth = f / q_mode Hz

This is the Q convention of this engine. It is half the Q of the -3 dB bandwidth of a single resonance, which is
pi * f * T60 / (3 * ln 10), about f * T60 / 2.2. A notch made with it is therefore wider than the resonance itself.

Class: TIGHT_BASS up to the target T60, MODERATE_RINGING up to 500 ms, ONE_NOTE_BOOM_WARN above. The target is checked
first, so with a target above 500 ms a mode can be TIGHT_BASS while the ONE_NOTE_BOOM_WARN flag is still raised.

Action, the first rule that fits:

1. Peak below 0 dB (a null): never a boost and no filter. Move the subwoofer or use several.
2. Not minimum phase: no filter. Above the target T60 a trap is recommended:
   quarter wave = 343 / (4 f) * 100 cm. A porous absorber works best that far from the wall, which is rarely practical,
   so there is also a tuned membrane trap with a cavity of a tenth of the quarter wave. The panel mass that tunes it
   comes from f = 600 / sqrt(mass in kg/m2 * depth in cm). A tenth keeps the mass between about 1 and 28 kg/m2.
3. Minimum phase and a peak of 2 dB or more: a Peaking cut, gain = max(max_cut_db, -peak), Q = q_mode within 2 to 12.
   Estimate after the cut: T60 * 10 ** (-abs(gain) / 60). A rule of thumb and not a measurement: measure again.
4. A peak from 0 to 2 dB: no filter, it is smaller than the seat-to-seat variation.
"""
import argparse
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SPEED_OF_SOUND_MPS = 343.0
BOOM_T60_MS = 500.0
MIN_PEAK_DB = 2.0
FILTER_Q = (2.0, 12.0)
MAX_MODES = 6
MEMBRANE_DEPTH_SHARE = 0.1                  # of the quarter wave
MEMBRANE_CONSTANT = 600.0                   # f = 600 / sqrt(kg/m2 * cm)
SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE = 18.0, 0.75
DEFAULT_SUBSONIC_HZ = 20.0                  # not ported
BUTTERWORTH_Q = 0.7071

# Accepted, inclusive: (low, high, unit).
MODE_LIMITS = {'freq_hz': (15.0, 300.0, 'Hz'), 'peak_above_target_db': (-24.0, 24.0, 'dB'),
               't60_ms': (0.0, 5000.0, 'ms')}               # t60_ms: 0 itself is refused
# Outside these a mode is accepted with a note.
DOCUMENTED_RANGES = {'freq_hz': (20.0, 250.0, 'Hz'), 't60_ms': (80.0, 3000.0, 'ms')}
LIMITS = {'target_t60_ms': (150.0, 600.0, 'ms'), 'max_cut_db': (-18.0, -1.0, 'dB'),
          'limiter_db': (-12.0, -0.1, 'dBFS'), 'fb_hz': (10.0, 80.0, 'Hz'), 'subsonic_hpf_hz': (18.0, 80.0, 'Hz')}
ENCLOSURES = ('sealed', 'ported')
REFUSED_OPTIONS = {
    'allow_boost_modal_null': 'a null is a cancellation; a boost feeds both waves and only costs headroom and excursion',
    'allow_positive_eq_boost': 'this engine only cuts',
    'allow_eq_non_minimum_phase': 'an equalizer cannot undo excess phase and makes the ringing worse elsewhere'}
SAFETY_NOTE = ('Estimates from typed-in measurements. Cut-only, never applied automatically; start at a low volume and '
               'measure the waterfall again.')


class ModalDecaySafetyError(ValueError):
    """An unusable or unsafe input. The message starts with its name."""


def _mode(label, freq_hz, peak, t60_ms, minimum_phase=True):
    return {'label': label, 'freq_hz': freq_hz, 'peak_above_target_db': peak, 't60_ms': t60_ms,
            'is_minimum_phase': minimum_phase}


_BOOM = _mode('length axial', 55.0, 10.0, 900.0)
_NULL = _mode('width null', 82.0, -14.0, 420.0)
_TRAP = _mode('corner mode', 45.0, 7.0, 750.0, False)
PRESETS = {
    'bare_concrete_one_note_55hz_boom': {
        'description': 'Bare concrete, one 55 Hz mode that rings for 900 ms', 'modes': [_BOOM]},
    'mixed_peaks_and_82hz_null_safe': {
        'description': 'A 41 Hz peak that is cut and an 82 Hz null that is left alone',
        'modes': [_mode('length axial', 41.0, 6.5, 480.0), _NULL]},
    'non_minimum_phase_corner_trap_needed': {
        'description': 'A 45 Hz mode that is not minimum phase and needs a trap', 'modes': [_TRAP]},
    'treated_garage_tight_bass_ported_safe': {
        'description': 'Treated garage with a ported subwoofer tuned to 28 Hz',
        'modes': [_mode('length axial', 38.0, 1.5, 280.0), _mode('width axial', 62.0, 1.0, 220.0)],
        'enclosure_type': 'ported', 'fb_hz': 28.0, 'subsonic_hpf_hz': 22.0},
    'unsafe_boost_modal_null': {
        'description': 'REFUSED: boosts a null', 'modes': [_NULL], 'allow_boost_modal_null': True},
    'unsafe_eq_non_minimum_phase': {
        'description': 'REFUSED: equalizes a mode that is not minimum phase', 'modes': [_TRAP],
        'allow_eq_non_minimum_phase': True},
    'unsafe_ported_subsonic_too_low': {
        'description': 'REFUSED: subsonic high-pass far below the port tuning', 'modes': [_BOOM],
        'enclosure_type': 'ported', 'fb_hz': 32.0, 'subsonic_hpf_hz': 19.0},
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits):
    low, high, unit = limits
    if type(value) not in (int, float) or not abs(value) <= sys.float_info.max:     # also refuses NaN, huge integers
        raise ModalDecaySafetyError(f'{name}: must be a finite number')
    if not low <= value <= high:
        raise ModalDecaySafetyError(f'{name}: {value:.10g} {unit} is refused; it must be from {low:g} to {high:g} {unit}')
    return float(value)


def _positive(value, name):
    value = _number(value, name, (0.0, math.inf, ''))
    if value == 0:
        raise ModalDecaySafetyError(f'{name}: must be above 0')
    return value


def _valid_mode(mode, name):
    if type(mode) is not dict:
        raise ModalDecaySafetyError(f'{name}: must be an object')
    for field in (*MODE_LIMITS, 'is_minimum_phase'):
        if field not in mode:
            raise ModalDecaySafetyError(f'{name}.{field}: is required')
    if set(mode) - {*MODE_LIMITS, 'is_minimum_phase', 'label'}:
        raise ModalDecaySafetyError(f'{name}: has an unknown field')
    valid = {field: _number(mode[field], f'{name}.{field}', limits) for field, limits in MODE_LIMITS.items()}
    _positive(valid['t60_ms'], f'{name}.t60_ms')
    if type(mode['is_minimum_phase']) is not bool:
        raise ModalDecaySafetyError(f'{name}.is_minimum_phase: must be true or false')
    label = mode.get('label')
    if label is not None and (type(label) is not str or not 1 <= len(label) <= 64 or not label.isprintable()):
        raise ModalDecaySafetyError(f'{name}.label: must be a printable text of 1 to 64 characters')
    return {'label': label, **valid, 'is_minimum_phase': mode['is_minimum_phase']}


def subsonic_floor_hz(fb_hz):
    """The lowest high-pass that protects a ported box with this tuning."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE * _number(fb_hz, 'fb_hz', LIMITS['fb_hz']))


def _inputs(modes, target_t60_ms, max_cut_db, limiter_db, enclosure_type, fb_hz, subsonic_hpf_hz, options):
    for name, value in options.items():
        if type(value) is not bool:
            raise ModalDecaySafetyError(f'{name}: must be true or false')
        if value:
            raise ModalDecaySafetyError(f'{name}: is refused, as {REFUSED_OPTIONS[name]}')
    if type(modes) is not list or not 1 <= len(modes) <= MAX_MODES:
        raise ModalDecaySafetyError(f'modes: must be a list of 1 to {MAX_MODES} modes')
    modes = [_valid_mode(mode, f'modes[{index}]') for index, mode in enumerate(modes)]
    if len({mode['freq_hz'] for mode in modes}) < len(modes):
        raise ModalDecaySafetyError('modes: two have the same freq_hz, and their cuts would add up beyond max_cut_db')
    if enclosure_type is not None and (type(enclosure_type) is not str or enclosure_type not in ENCLOSURES):
        raise ModalDecaySafetyError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    if enclosure_type == 'ported':
        if fb_hz is None:
            raise ModalDecaySafetyError('fb_hz: is required for a ported enclosure')
        floor = subsonic_floor_hz(fb_hz)
        fb_hz = float(fb_hz)
    else:
        if fb_hz is not None:
            raise ModalDecaySafetyError('fb_hz: is only for a ported enclosure')
        floor = SUBSONIC_FLOOR_HZ
    if subsonic_hpf_hz is None:
        subsonic_hpf_hz = floor if enclosure_type == 'ported' else DEFAULT_SUBSONIC_HZ
    subsonic_hpf_hz = _number(subsonic_hpf_hz, 'subsonic_hpf_hz', LIMITS['subsonic_hpf_hz'])
    if subsonic_hpf_hz < floor:
        raise ModalDecaySafetyError(f'subsonic_hpf_hz: {subsonic_hpf_hz:g} Hz is refused; a port tuned to {fb_hz:g} Hz '
                                    f'needs {floor:g} Hz or more, max(18, 0.75 * fb_hz)')
    return {'modes': modes,
            'target_t60_ms': _number(target_t60_ms, 'target_t60_ms', LIMITS['target_t60_ms']),
            'max_cut_db': _number(max_cut_db, 'max_cut_db', LIMITS['max_cut_db']),
            'limiter_db': _number(limiter_db, 'limiter_db', LIMITS['limiter_db']),
            'enclosure_type': enclosure_type, 'fb_hz': fb_hz, 'subsonic_hpf_hz': subsonic_hpf_hz, **options}


# ---- physics -------------------------------------------------------------------------------------
def modal_q(freq_hz, t60_ms):
    """pi * f * T60 / (6 * ln 10), the Q convention of this engine."""
    return math.pi * _positive(freq_hz, 'freq_hz') * (_positive(t60_ms, 't60_ms') / 1000.0) / (6.0 * math.log(10.0))


def decay_rate_db_per_s(t60_ms):
    return 60.0 / (_positive(t60_ms, 't60_ms') / 1000.0)


def modal_bandwidth_hz(freq_hz, t60_ms):
    return freq_hz / modal_q(freq_hz, t60_ms)


def quarter_wave_cm(freq_hz):
    return SPEED_OF_SOUND_MPS / (4.0 * _positive(freq_hz, 'freq_hz')) * 100.0


def classify_ringing(t60_ms, target_t60_ms):
    if t60_ms <= target_t60_ms:
        return 'TIGHT_BASS'
    return 'MODERATE_RINGING' if t60_ms <= BOOM_T60_MS else 'ONE_NOTE_BOOM_WARN'


def t60_after_cut_ms(t60_ms, gain_db):
    """The rule of thumb T60 * 10 ** (-abs(gain) / 60)."""
    return t60_ms * 10.0 ** (-abs(gain_db) / 60.0)


def trap_recommendation(freq_hz):
    quarter = quarter_wave_cm(freq_hz)
    depth = MEMBRANE_DEPTH_SHARE * quarter
    mass = (MEMBRANE_CONSTANT / freq_hz) ** 2 / depth
    return {'freq_hz': freq_hz, 'quarter_wave_cm': quarter, 'membrane_trap_tuned_hz': freq_hz,
            'membrane_trap_depth_cm': depth, 'membrane_panel_mass_kg_m2': mass,
            'recommendation': f'Tuned membrane trap at {freq_hz:g} Hz in a corner: a {depth:.1f} cm deep sealed cavity '
                              f'behind a panel of {mass:.1f} kg/m2. A porous corner trap would have to reach '
                              f'{quarter:.0f} cm from the wall, a quarter wavelength.'}


def _judge(mode, inputs):
    freq, peak, t60 = mode['freq_hz'], mode['peak_above_target_db'], mode['t60_ms']
    target, q = inputs['target_t60_ms'], modal_q(freq, t60)
    result = {**mode, 'q_mode': q, 'decay_rate_db_per_s': decay_rate_db_per_s(t60),
              'modal_bandwidth_hz': modal_bandwidth_hz(freq, t60), 'classification': classify_ringing(t60, target),
              'filter': None, 'trap': None, 'peak_after_db': peak, 't60_after_ms': t60,
              'notes': [f'{name} is outside the documented range from {low:g} to {high:g} {unit}, so check the measurement'
                        for name, (low, high, unit) in DOCUMENTED_RANGES.items() if not low <= mode[name] <= high]}
    if peak < 0:
        action, text = 'MODAL_NULL_SKIPPED_NO_BOOST', ('A null is never boosted. Move the subwoofer or the seat, or use '
                                                       'several subwoofers that cancel the mode.')
    elif not mode['is_minimum_phase']:
        if t60 > target:
            result['trap'] = trap_recommendation(freq)
            action, text = 'NON_MINIMUM_PHASE_TRAP_REQUIRED', result['trap']['recommendation']
        else:
            action, text = 'NO_EQ_NON_MINIMUM_PHASE_WITHIN_TARGET', 'Not minimum phase, but it decays fast enough.'
    elif peak >= MIN_PEAK_DB:
        gain = max(inputs['max_cut_db'], -peak)
        result['filter'] = {'type': 'Peaking', 'freq_hz': freq, 'q': min(max(q, FILTER_Q[0]), FILTER_Q[1]),
                            'gain_db': gain}
        result.update(peak_after_db=peak + gain, t60_after_ms=t60_after_cut_ms(t60, gain))
        action, text = 'MIN_PHASE_CUT_DAMPING_APPLIED', 'Cut-only notch. Measure the waterfall again with it.'
        if result['t60_after_ms'] > target:
            text += ' The estimate is still above the target, so add bass traps.'
    else:
        action, text = 'NO_FILTER_SMALL_PEAK', f'A peak below {MIN_PEAK_DB:g} dB needs no filter.'
        if t60 > target:
            text += ' It rings longer than the target, so add bass traps.'
    result.update(action=action, recommendation=text)
    return result


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _config(inputs, filters):
    named = {'subsonic_highpass': {'type': 'Biquad', 'parameters': {
        'type': 'Highpass', 'freq': inputs['subsonic_hpf_hz'], 'q': BUTTERWORTH_Q}}}
    for index, item in enumerate(filters, 1):
        named[f'modal_cut_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': round(item['q'], 4), 'gain': item['gain_db']}}
    named['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_db'], 'soft_clip': False}}
    return {
        'title': 'Modal decay damping, cut-only',
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': named,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(named)}]}


def _lint(config, inputs):
    ported = {'ported_sub_channels': [0, 1], 'port_tuning_hz': inputs['fb_hz']} if inputs['fb_hz'] is not None else {}
    lint = lint_dsp_config(config, **ported)
    if lint['violations'] or lint['warnings']:
        raise ModalDecaySafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return {'verdict': lint['verdict'], 'violations': 0, 'warnings': 0}


def build_camilladsp_config(modes, **options):
    """The configuration as a dict: high-pass, modal cuts, limiter. It has passed ``dsp_linter`` without a finding."""
    return evaluate_modal_decay(modes, **options)['camilladsp_config']


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def render_yaml(config):
    """The YAML text of a configuration of ``build_camilladsp_config``."""
    return '\n'.join(_yaml_lines(config, 0)) + '\n'


# ---- report --------------------------------------------------------------------------------------
def evaluate_modal_decay(modes, *, target_t60_ms=300.0, max_cut_db=-12.0, limiter_db=-1.0, enclosure_type=None,
                         fb_hz=None, subsonic_hpf_hz=None, allow_boost_modal_null=False, allow_positive_eq_boost=False,
                         allow_eq_non_minimum_phase=False):
    """Judge measured modes. The ``allow_`` options exist only to be refused."""
    inputs = _inputs(modes, target_t60_ms, max_cut_db, limiter_db, enclosure_type, fb_hz, subsonic_hpf_hz,
                     {'allow_boost_modal_null': allow_boost_modal_null,
                      'allow_positive_eq_boost': allow_positive_eq_boost,
                      'allow_eq_non_minimum_phase': allow_eq_non_minimum_phase})
    results = [_judge(mode, inputs) for mode in inputs['modes']]
    filters = [item['filter'] for item in results if item['filter']]
    config = _config(inputs, filters)
    lint = _lint(config, inputs)
    actions, ported = {item['action'] for item in results}, enclosure_type == 'ported'
    flags = [flag for flag, on in (
        ('MODAL_DECAY_TIGHT', all(item['t60_ms'] <= inputs['target_t60_ms'] for item in results)),
        ('ONE_NOTE_BOOM_WARN', any(item['t60_ms'] > BOOM_T60_MS for item in results)),
        ('MIN_PHASE_CUT_DAMPING_APPLIED', bool(filters)),
        ('MODAL_NULL_SKIPPED_NO_BOOST', 'MODAL_NULL_SKIPPED_NO_BOOST' in actions),
        ('NON_MINIMUM_PHASE_TRAP_REQUIRED', 'NON_MINIMUM_PHASE_TRAP_REQUIRED' in actions),
        ('CUT_ONLY_ZERO_BOOST_VERIFIED', all(item['gain_db'] <= 0 for item in filters)),
        ('PORTED_SUBSONIC_HPF_VERIFIED', ported)) if on]
    return {'inputs': inputs, 'modes': results, 'filters': filters,
            'trap_recommendations': [item['trap'] for item in results if item['trap']], 'flags': flags,
            'safety': {'max_filter_gain_db': max((item['gain_db'] for item in filters), default=0.0),
                       'limiter_db': inputs['limiter_db'], 'subsonic_hpf_hz': inputs['subsonic_hpf_hz'],
                       'subsonic_floor_hz': subsonic_floor_hz(fb_hz) if ported else SUBSONIC_FLOOR_HZ,
                       'note': SAFETY_NOTE},
            'lint': lint, 'camilladsp_config': config}


def evaluate_preset(name, **overrides):
    """Evaluate a preset. Overrides of None are ignored; a box changed to sealed loses the port of the preset."""
    if type(name) is not str or name not in PRESETS:
        raise ModalDecaySafetyError(f"preset: must be one of {', '.join(PRESETS)}")
    values = {key: value for key, value in PRESETS[name].items() if key != 'description'}
    overrides = {key: value for key, value in overrides.items() if value is not None}
    if overrides.get('enclosure_type') == 'sealed':
        values.pop('fb_hz', None)
    return evaluate_modal_decay(**{**values, **overrides})


# ---- command line --------------------------------------------------------------------------------
def format_report(result, title='custom'):
    inputs, safety = result['inputs'], result['safety']
    lines = [f"{title}: target T60 {inputs['target_t60_ms']:g} ms, deepest cut {inputs['max_cut_db']:g} dB"]
    for mode in result['modes']:
        label = f" ({mode['label']})" if mode['label'] else ''
        lines += [f"  {mode['freq_hz']:g} Hz{label}: {mode['classification']}, T60 {mode['t60_ms']:g} ms, "
                  f"peak {mode['peak_above_target_db']:+g} dB",
                  f"    Q {mode['q_mode']:.2f}, decay {mode['decay_rate_db_per_s']:.1f} dB/s, "
                  f"bandwidth {mode['modal_bandwidth_hz']:.2f} Hz",
                  f"    {mode['action']}: {mode['recommendation']}"]
        if mode['filter']:
            lines.append(f"    Peaking {mode['filter']['gain_db']:g} dB, Q {mode['filter']['q']:.2f}; estimated T60 "
                         f"after the cut {mode['t60_after_ms']:.0f} ms")
        lines += [f'    Note: {note}.' for note in mode['notes']]
    lines += [f"  High-pass {safety['subsonic_hpf_hz']:g} Hz (floor {safety['subsonic_floor_hz']:g} Hz), "
              f"limiter {safety['limiter_db']:g} dBFS, linter {result['lint']['verdict']}",
              '  Flags: ' + ', '.join(result['flags']), '  ' + safety['note']]
    return '\n'.join(lines)


def _mode_argument(text):
    """FREQ:PEAK:T60:min or FREQ:PEAK:T60:nonmin; the ranges are checked with the other inputs."""
    try:
        freq, peak, t60, phase = text.split(':')
        return _mode(None, float(freq), float(peak), float(t60), {'min': True, 'nonmin': False}[phase])
    except (ValueError, KeyError):
        raise argparse.ArgumentTypeError('must be FREQ_HZ:PEAK_DB:T60_MS:min or FREQ_HZ:PEAK_DB:T60_MS:nonmin') from None


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.modal_decay_ringing_engine', allow_abbrev=False,
                                     description='Modal decay and cut-only modal damping. Read-only.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help='one preset (default: every safe preset)')
    source.add_argument('--mode', dest='modes', action='append', type=_mode_argument, metavar='HZ:DB:MS:PHASE',
                        help='your own mode, up to 6 times; PHASE is min or nonmin, for example 55:10:900:min')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the result as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    output.add_argument('--list-presets', action='store_true')
    for flag, name in (('--target-t60', 'target_t60_ms'), ('--max-cut', 'max_cut_db'), ('--limiter', 'limiter_db'),
                       ('--fb', 'fb_hz'), ('--subsonic-hpf', 'subsonic_hpf_hz')):
        low, high, unit = LIMITS[name]
        parser.add_argument(flag, dest=name, type=float, metavar=unit.upper(), help=f'{low:g} to {high:g}')
    parser.add_argument('--enclosure', dest='enclosure_type', help=' or '.join(ENCLOSURES))
    for name, reason in REFUSED_OPTIONS.items():
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None,
                            help='always refused: ' + reason)
    return parser


def main(argv=None):
    arguments = vars(_parser().parse_args(argv))
    preset, modes, as_json, as_yaml, listing = (arguments.pop(name) for name in (
        'preset', 'modes', 'json', 'emit_yaml', 'list_presets'))
    if listing:
        print('\n'.join(f"{name}: {item['description']}" for name, item in PRESETS.items()))
        return 0
    try:
        if modes is not None:
            given = {key: value for key, value in arguments.items() if value is not None}
            results = {'custom': evaluate_modal_decay(modes, **given)}
        else:
            names = SAFE_PRESETS if preset is None else (preset,)
            results = {name: evaluate_preset(name, **arguments) for name in names}
    except ModalDecaySafetyError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    if as_json:
        single = preset is not None or modes is not None
        print(json.dumps(next(iter(results.values())) if single else {'presets': results}, indent=2, allow_nan=False))
    elif as_yaml:
        print('---\n'.join(f"# {name}\n{render_yaml(item['camilladsp_config'])}" for name, item in results.items()), end='')
    else:
        print('\n\n'.join(format_report(item, name) for name, item in results.items()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
