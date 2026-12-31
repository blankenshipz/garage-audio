"""Speaker mount load safety, elastomer pad isolation and a cut-only structural-buzz notch (stdlib only).

``analyze_mount(...)`` judges one speaker on its floor pad, rack, wall bracket or ceiling mount. It takes the fields of
``DEFAULTS`` and an optional ``preset`` and returns a plain JSON dict with a linted CamillaDSP configuration.

The speaker on its pad is a spring, a mass and a damper with one degree of freedom:

* f_n = sqrt(g / d) / (2 pi), about 15.76 / sqrt(d in mm) Hz, for the static deflection d under the speaker. The mass is
  already in d, so it does not appear again.
* Isolation begins at sqrt(2) f_n. Below that the mount passes on *more* force than a rigid one.
* T(r) = sqrt((1 + (2 z r)^2) / ((1 - r^2)^2 + (2 z r)^2)) with r = f / f_n and the damping ratio z.

An overloaded bracket, an overhead speaker without a safety cable, a boost, or a value outside its limits raises
``MountSafetyError``. A value that is not usable at all (a bool, NaN, a text) raises its parent ``MountIsolationError``.
Nothing is given out for either, and the command line exits with status 2.

Read-only: nothing here plays sound, writes a file or applies a setting. The load check is advisory: it compares two
numbers and knows nothing about the wall, the joist or the fasteners.
"""
import argparse
import json
import math
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
GRAVITY_MPS2 = 9.80665
TARGET_RATIO = 2.5                          # woofer_f_low_hz / f_n that the recommended deflection aims at
EFFECTIVE_DB = -6.0
RATIO_TOLERANCE = 1e-9                      # float noise only, so that 3 x the mass is a factor of 3

MOUNT_TYPES = ('concrete_floor_pad', 'metal_storage_rack', 'wood_stud_wall_bracket', 'ceiling_joist_overhead')
ENCLOSURE_TYPES = ('sealed', 'ported')
OVERHEAD = 'ceiling_joist_overhead'
MIN_SAFETY_FACTOR = {'wood_stud_wall_bracket': 3.0, OVERHEAD: 5.0}

LIMITS = {
    'speaker_mass_kg': (1.0, 150.0, 'kg'),
    'bracket_rated_load_kg': (0.1, 10000.0, 'kg'),
    'pad_static_deflection_mm': (0.05, 25.0, 'mm'),
    'pad_damping_ratio': (0.02, 0.50, '(ratio)'),
    'woofer_f_low_hz': (20.0, 150.0, 'Hz'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
    'fb_hz': (10.0, 150.0, 'Hz'),
    'subsonic_hpf_hz': (18.0, 120.0, 'Hz'),
}
SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE = 18.0, 0.75
NOTCH_RANGE_HZ = (25.0, 200.0)
NOTCH_GAIN_DB, NOTCH_Q = -6.0, 4.0

DEFAULTS = {
    'speaker_mass_kg': None, 'mount_type': None, 'bracket_rated_load_kg': None, 'has_secondary_safety_cable': False,
    'pad_static_deflection_mm': None, 'pad_damping_ratio': 0.15, 'woofer_f_low_hz': None, 'limiter_db': -3.0,
    'enclosure_type': 'sealed', 'fb_hz': None, 'subsonic_hpf_hz': None,
    'allow_overloaded_mount': False, 'allow_missing_safety_cable': False, 'allow_positive_eq_boost': False,
}
REQUIRED = ('speaker_mass_kg', 'mount_type', 'pad_static_deflection_mm', 'woofer_f_low_hz')
REFUSED_OPTIONS = {
    'allow_overloaded_mount': 'a bracket above its safe working load can drop the speaker on somebody',
    'allow_missing_safety_cable': 'an overhead speaker needs a second, independent support',
    'allow_positive_eq_boost': 'only cuts are allowed; a boost feeds the resonance and the woofer excursion',
}

VIBRATION_ISOLATION_EFFECTIVE = 'VIBRATION_ISOLATION_EFFECTIVE'
MOUNT_RESONANCE_AMPLIFICATION_WARN = 'MOUNT_RESONANCE_AMPLIFICATION_WARN'
STRUCTURAL_BUZZ_NOTCH_APPLIED = 'STRUCTURAL_BUZZ_NOTCH_APPLIED'
STRUCTURAL_LOAD_SAFETY_VERIFIED = 'STRUCTURAL_LOAD_SAFETY_VERIFIED'
OVERHEAD_SAFETY_CABLE_VERIFIED = 'OVERHEAD_SAFETY_CABLE_VERIFIED'
CUT_ONLY_NO_BOOST_VERIFIED = 'CUT_ONLY_NO_BOOST_VERIFIED'

PRESETS = {
    'concrete_sub_sorbothane_isolated': {
        'description': 'Ported subwoofer on a concrete floor, thick Sorbothane pads',
        'speaker_mass_kg': 35.0, 'mount_type': 'concrete_floor_pad', 'pad_static_deflection_mm': 6.0,
        'pad_damping_ratio': 0.15, 'woofer_f_low_hz': 25.0, 'limiter_db': -3.0, 'enclosure_type': 'ported',
        'fb_hz': 25.0},
    'metal_rack_bookshelf_buzz_notched': {
        'description': 'Bookshelf speaker on a metal rack with thin, almost rigid pads',
        'speaker_mass_kg': 8.0, 'mount_type': 'metal_storage_rack', 'pad_static_deflection_mm': 0.2,
        'pad_damping_ratio': 0.05, 'woofer_f_low_hz': 45.0, 'limiter_db': -3.0},
    'wood_stud_wall_12in_pa_safe': {
        'description': '12 inch PA speaker on a wall bracket rated for more than 3 times its mass',
        'speaker_mass_kg': 18.0, 'mount_type': 'wood_stud_wall_bracket', 'bracket_rated_load_kg': 60.0,
        'pad_static_deflection_mm': 3.5, 'pad_damping_ratio': 0.15, 'woofer_f_low_hz': 50.0, 'limiter_db': -3.0,
        'enclosure_type': 'ported', 'fb_hz': 50.0},
    'ceiling_joist_overhead_cabled_safe': {
        'description': 'Overhead speaker with a rating of 6 times its mass and a secondary safety cable',
        'speaker_mass_kg': 10.0, 'mount_type': OVERHEAD, 'bracket_rated_load_kg': 60.0,
        'has_secondary_safety_cable': True, 'pad_static_deflection_mm': 3.5, 'pad_damping_ratio': 0.15,
        'woofer_f_low_hz': 60.0, 'limiter_db': -3.0},
    'unsafe_overloaded_wall_bracket': {
        'description': 'REFUSED: wall bracket rated for only 1.67 times the mass',
        'speaker_mass_kg': 18.0, 'mount_type': 'wood_stud_wall_bracket', 'bracket_rated_load_kg': 30.0,
        'pad_static_deflection_mm': 3.5, 'woofer_f_low_hz': 50.0},
    'unsafe_overhead_no_safety_cable': {
        'description': 'REFUSED: overhead speaker without a secondary safety cable',
        'speaker_mass_kg': 10.0, 'mount_type': OVERHEAD, 'bracket_rated_load_kg': 60.0,
        'has_secondary_safety_cable': False, 'pad_static_deflection_mm': 3.5, 'woofer_f_low_hz': 60.0},
    'unsafe_ported_subsonic_too_low': {
        'description': 'REFUSED: high-pass at 20 Hz for a port tuned to 40 Hz, which needs 30 Hz',
        'speaker_mass_kg': 20.0, 'mount_type': 'concrete_floor_pad', 'pad_static_deflection_mm': 3.5,
        'woofer_f_low_hz': 40.0, 'enclosure_type': 'ported', 'fb_hz': 40.0, 'subsonic_hpf_hz': 20.0},
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Rigging guidance is advisory: follow the '
               'ratings of the manufacturer and the local codes.')
PROPOSAL_NOTE = '# Offline proposal: replace both device placeholders before you use it.\n'


class MountIsolationError(ValueError):
    """A refusal with a stable ``code``. The message starts with the name of the parameter."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


class MountSafetyError(MountIsolationError):
    """A value that breaks a safety limit: nothing is given out for it."""

    def __init__(self, message):
        super().__init__(message, 'unsafe')


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    low, high, unit = LIMITS[name]
    text = f'{name}: must be a finite number from {low:g} to {high:g} {unit}'
    if type(value) not in (int, float) or value != value or value in (math.inf, -math.inf):
        raise MountIsolationError(text)
    if not low <= value <= high:
        raise MountSafetyError(text)
    return float(value)


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise MountIsolationError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def subsonic_floor_hz(fb_hz):
    """The lowest high-pass that protects a box with this port tuning."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE * _number(fb_hz, 'fb_hz'))


def _setup(preset, values):
    """All fields of ``DEFAULTS``, validated. None in ``values`` stands for a value that is not given."""
    for name in values:
        if name not in DEFAULTS:
            raise MountIsolationError(f'{ascii(name)[1:41]}: is not a known field', 'unknown_field')
    base = {} if preset is None else dict(PRESETS[_choice(preset, 'preset', tuple(PRESETS))])
    base.pop('description', None)
    setup = {**DEFAULTS, **base, **{name: value for name, value in values.items() if value is not None}}
    for name in ('has_secondary_safety_cable', *REFUSED_OPTIONS):
        if type(setup[name]) is not bool:
            raise MountIsolationError(f'{name}: must be true or false')
    for name, reason in REFUSED_OPTIONS.items():
        if setup.pop(name):
            raise MountSafetyError(f'{name}: is refused; {reason}')
    for name in REQUIRED:
        if setup[name] is None:
            raise MountIsolationError(f'{name}: is required', 'missing_field')
    _choice(setup['mount_type'], 'mount_type', MOUNT_TYPES)
    _choice(setup['enclosure_type'], 'enclosure_type', ENCLOSURE_TYPES)
    for name in LIMITS:
        if setup[name] is not None:
            setup[name] = _number(setup[name], name)
    floor = SUBSONIC_FLOOR_HZ
    if setup['enclosure_type'] == 'ported':
        if setup['fb_hz'] is None:
            raise MountIsolationError('fb_hz: is required for a ported enclosure', 'missing_field')
        floor = subsonic_floor_hz(setup['fb_hz'])
    if setup['subsonic_hpf_hz'] is None:
        setup['subsonic_hpf_hz'] = floor
    elif setup['subsonic_hpf_hz'] < floor:
        raise MountSafetyError(f"subsonic_hpf_hz: {setup['subsonic_hpf_hz']:g} Hz is refused; a port tuned to "
                               f"{setup['fb_hz']:g} Hz needs {floor:g} Hz or more")
    return setup


# ---- load safety ---------------------------------------------------------------------------------
def check_load(speaker_mass_kg, mount_type, bracket_rated_load_kg=None, has_secondary_safety_cable=False):
    """The safety factor, or None without a rating. Raises MountSafetyError for an unsafe wall or ceiling mount."""
    mass = _number(speaker_mass_kg, 'speaker_mass_kg')
    needed = MIN_SAFETY_FACTOR.get(_choice(mount_type, 'mount_type', MOUNT_TYPES))
    if type(has_secondary_safety_cable) is not bool:
        raise MountIsolationError('has_secondary_safety_cable: must be true or false')
    if mount_type == OVERHEAD and not has_secondary_safety_cable:
        raise MountSafetyError('has_secondary_safety_cable: an overhead speaker needs a secondary safety cable')
    if bracket_rated_load_kg is None:
        if needed:
            raise MountSafetyError(f'bracket_rated_load_kg: is required for {mount_type}')
        return None
    factor = _number(bracket_rated_load_kg, 'bracket_rated_load_kg') / mass
    if needed and factor < needed - RATIO_TOLERANCE:
        raise MountSafetyError(f'bracket_rated_load_kg: the safety factor {factor:.6g} is below {needed:g} for '
                               f'{mount_type}; {mass:g} kg needs a rating of {needed * mass:g} kg or more')
    return factor


# ---- isolation -----------------------------------------------------------------------------------
def natural_frequency_hz(pad_static_deflection_mm):
    """The resonance of the speaker on its pad."""
    deflection = _number(pad_static_deflection_mm, 'pad_static_deflection_mm') / 1000
    return math.sqrt(GRAVITY_MPS2 / deflection) / (2 * math.pi)


def isolation_onset_hz(pad_static_deflection_mm):
    """Above this frequency the mount transmits less than a rigid one, below it more."""
    return math.sqrt(2) * natural_frequency_hz(pad_static_deflection_mm)


def transmissibility_db(freq_hz, f_n_hz, damping_ratio):
    """20 log10 of the transmitted force over the applied one."""
    damping = _number(damping_ratio, 'pad_damping_ratio')
    for name, value in (('freq_hz', freq_hz), ('f_n_hz', f_n_hz)):
        if type(value) not in (int, float) or not 0 < value < 1e6:
            raise MountIsolationError(f'{name}: must be a finite number above 0 Hz and below 1 MHz')
    ratio = freq_hz / f_n_hz
    damped = (2 * damping * ratio) ** 2
    return 10 * math.log10((1 + damped) / ((1 - ratio ** 2) ** 2 + damped))


def peak_resonance_db(damping_ratio):
    """The transmissibility at f_n itself."""
    damping = _number(damping_ratio, 'pad_damping_ratio')
    return 20 * math.log10(math.sqrt(1 + 4 * damping ** 2) / (2 * damping))


def recommended_deflection_mm(woofer_f_low_hz):
    """The static deflection that puts f_n at the lowest woofer frequency / 2.5."""
    target = _number(woofer_f_low_hz, 'woofer_f_low_hz') / TARGET_RATIO
    return GRAVITY_MPS2 / (2 * math.pi * target) ** 2 * 1000


def buzz_notch(f_n_hz, level_db):
    """The cut at the mount resonance, or None if nothing is amplified or f_n is outside the range of the notch."""
    if level_db <= 0 or not NOTCH_RANGE_HZ[0] <= f_n_hz <= NOTCH_RANGE_HZ[1]:
        return None
    return {'type': 'Peaking', 'freq': round(f_n_hz, 3), 'q': NOTCH_Q, 'gain': NOTCH_GAIN_DB}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _assert_config_safe(config, port_tuning_hz=None):
    """Refuse any boost, a limiter that is not last or out of its limits, and every finding of the linter."""
    filters = config['filters']
    for name, item in filters.items():
        gain = item['parameters'].get('gain', 0.0)
        if type(gain) not in (int, float) or not gain <= 0:
            raise MountSafetyError(f'filters.{name}.gain: a boost is refused')
    for step in config['pipeline']:
        last = filters[step['names'][-1]]
        if last['type'] != 'Limiter':
            raise MountSafetyError('pipeline: the limiter must be the last filter')
        _number(last['parameters']['clip_limit'], 'limiter_db')
    options = {} if port_tuning_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': port_tuning_hz}
    try:
        lint = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise MountSafetyError(f'config: {error}') from None
    if lint['violations'] or lint['warnings']:
        raise MountSafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def _config(setup, notch):
    ported = setup['enclosure_type'] == 'ported'        # 24 dB per octave, as the cone unloads below the tuning
    filters = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': setup['subsonic_hpf_hz'], 'order': 4 if ported else 2}}}
    if notch:
        filters['structural_buzz_notch'] = {'type': 'Biquad', 'parameters': dict(notch)}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_db'],
                                                                   'soft_clip': False}}
    return {
        'title': 'Speaker mount isolation, cut-only',
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def build_camilladsp_config(preset=None, **values):
    """The CamillaDSP 4.1 configuration of ``analyze_mount`` as a dict. The devices are placeholders."""
    return analyze_mount(preset, **values)['config']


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


def render_yaml(config, port_tuning_hz=None):
    """The YAML text of a configuration of ``build_camilladsp_config``. One that was made unsafe is refused."""
    try:
        _assert_config_safe(config, port_tuning_hz)
        return '\n'.join(_yaml_lines(config, 0)) + '\n'
    except (KeyError, TypeError, AttributeError, IndexError):
        raise MountIsolationError('config: is not a configuration of build_camilladsp_config') from None


# ---- report --------------------------------------------------------------------------------------
def analyze_mount(preset=None, **values):
    """Load safety, isolation and the cut-only configuration of one speaker mount.

    The arguments are the fields of ``DEFAULTS`` and replace those of the ``preset``. Unsafe values raise
    MountSafetyError, so no report is ever returned for a refused mount.
    """
    setup = _setup(preset, values)
    mount = setup['mount_type']
    factor = check_load(setup['speaker_mass_kg'], mount, setup['bracket_rated_load_kg'],
                        setup['has_secondary_safety_cable'])
    f_n = natural_frequency_hz(setup['pad_static_deflection_mm'])
    level = transmissibility_db(setup['woofer_f_low_hz'], f_n, setup['pad_damping_ratio'])
    wanted = recommended_deflection_mm(setup['woofer_f_low_hz'])
    notch = buzz_notch(f_n, level)
    flags, notes = [], []
    if level <= EFFECTIVE_DB:
        flags.append(VIBRATION_ISOLATION_EFFECTIVE)
    elif level > 0:
        flags.append(MOUNT_RESONANCE_AMPLIFICATION_WARN)
        notes.append(f'The mount amplifies vibration at {setup["woofer_f_low_hz"]:g} Hz. Fix it with softer pads: '
                     f'{wanted:.3g} mm of static deflection under this speaker.')
        if notch:
            flags.append(STRUCTURAL_BUZZ_NOTCH_APPLIED)
            notes.append('The notch lowers the drive at the resonance. It does not improve the isolation.')
        else:
            notes.append(f'No notch: f_n is outside {NOTCH_RANGE_HZ[0]:g} to {NOTCH_RANGE_HZ[1]:g} Hz.')
    else:
        notes.append(f'The isolation is weak, less than 6 dB. Aim for {wanted:.3g} mm of static deflection.')
    overloaded = factor is not None and factor < 1 - RATIO_TOLERANCE        # only possible on a floor or a rack
    if overloaded:
        notes.append('OVERLOADED: the speaker is heavier than the rated load. Do not use this support.')
    elif factor is None:
        notes.append('The load safety was not verified: no rated load was given.')
    else:
        flags.append(STRUCTURAL_LOAD_SAFETY_VERIFIED)
    if mount == OVERHEAD:
        flags.append(OVERHEAD_SAFETY_CABLE_VERIFIED)
    if setup['enclosure_type'] == 'sealed' and setup['fb_hz'] is not None:
        notes.append('fb_hz is not used: a sealed enclosure has no port.')
    tuning = setup['fb_hz'] if setup['enclosure_type'] == 'ported' else None
    config = _config(setup, notch)
    lint = _assert_config_safe(config, tuning)
    flags.append(CUT_ONLY_NO_BOOST_VERIFIED)
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
        'status': 'WARN' if overloaded or level > 0 else 'PASS', 'preset': preset, 'inputs': setup,
        'safety_factor': factor, 'required_safety_factor': MIN_SAFETY_FACTOR.get(mount),
        'f_n_hz': f_n, 'f_iso_onset_hz': math.sqrt(2) * f_n, 'frequency_ratio': setup['woofer_f_low_hz'] / f_n,
        'transmissibility_db': level, 'peak_resonance_db': peak_resonance_db(setup['pad_damping_ratio']),
        'target_fn_hz': setup['woofer_f_low_hz'] / TARGET_RATIO, 'recommended_static_deflection_mm': wanted,
        'notch': notch, 'flags': flags, 'notes': notes,
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'config': config, 'yaml': render_yaml(config, tuning), 'safety_note': SAFETY_NOTE}


def list_presets():
    """The presets by name, each with ``safe``: false means that it is refused."""
    return {name: {'safe': name in SAFE_PRESETS, **values} for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    given, factor, needed = report['inputs'], report['safety_factor'], report['required_safety_factor']
    load = 'no rated load given' if factor is None else f'{factor:.2f}'
    notch = report['notch']
    rows = (
        ('mount', f"{given['mount_type']}, {given['speaker_mass_kg']:g} kg"),
        ('safety factor', load + (f' (at least {needed:g} needed)' if needed else '')),
        ('mount resonance', f"{report['f_n_hz']:.2f} Hz, {report['peak_resonance_db']:+.1f} dB at resonance"),
        ('isolates above', f"{report['f_iso_onset_hz']:.2f} Hz"),
        ('transmissibility', f"{report['transmissibility_db']:+.1f} dB at {given['woofer_f_low_hz']:g} Hz"),
        ('pad deflection', f"{given['pad_static_deflection_mm']:g} mm, recommended "
                           f"{report['recommended_static_deflection_mm']:.2f} mm"),
        ('subsonic filter', f"{given['subsonic_hpf_hz']:g} Hz"),
        ('buzz notch', f"{notch['gain']:g} dB at {notch['freq']:g} Hz, Q {notch['q']:g}" if notch else 'none'),
        ('limiter', f"{given['limiter_db']:g} dBFS"))
    return '\n'.join([f"{report['status']}  {report['preset'] or 'custom'}",
                      *(f'  {label:<17} {text}' for label, text in rows),
                      *(f'  [{flag}]' for flag in report['flags']), *(f'  - {note}' for note in report['notes'])])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.speaker_mount_isolation_engine', allow_abbrev=False,
        description='Speaker mount load safety, vibration isolation and a cut-only buzz notch. Read-only.',
        epilog='Without a preset or an input, all safe presets are evaluated. Exit status: 0 safe, 2 refused.')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset; the options below replace its values')
    for name, (low, high, unit) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='X', help=f'{low:g} to {high:g} {unit}')
    parser.add_argument('--mount-type', metavar='TYPE', help=', '.join(MOUNT_TYPES))
    parser.add_argument('--enclosure-type', metavar='TYPE', help=', '.join(ENCLOSURE_TYPES))
    parser.add_argument('--has-secondary-safety-cable', action=argparse.BooleanOptionalAction,
                        help='a second, independent steel cable is fitted')
    for name in REFUSED_OPTIONS:
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None, help='always refused')
    return parser


def _run(options):
    values = {name: getattr(options, name) for name in DEFAULTS if getattr(options, name) is not None}
    if options.list_presets:
        if options.emit_yaml or options.preset is not None or values:
            raise MountIsolationError('--list-presets: takes no other option than --json')
        presets = list_presets()
        if options.json:
            return json.dumps(presets, indent=2)
        return '\n'.join(f"{name:<36} {item['description']}" for name, item in presets.items())
    if options.preset is None and not values:
        if options.emit_yaml:
            raise MountIsolationError('--emit-yaml: needs --preset or the values of a mount')
        reports = [analyze_mount(name) for name in SAFE_PRESETS]
        if options.json:
            return json.dumps({'schema_version': SCHEMA_VERSION, 'reports': reports}, indent=2, allow_nan=False)
        return '\n\n'.join(map(_report_text, reports)) + f'\n\n{SAFETY_NOTE}'
    report = analyze_mount(options.preset, **values)
    if options.json:
        return json.dumps(report, indent=2, allow_nan=False)
    if options.emit_yaml:
        return PROPOSAL_NOTE + report['yaml'].rstrip('\n')
    return f'{_report_text(report)}\n\n{SAFETY_NOTE}'


def main(argv=None):
    """Run the command line and return the exit status: 0 safe, 2 refused, invalid values or wrong arguments."""
    options = _parser().parse_args(argv)
    try:
        text = _run(options)
    except MountIsolationError as error:
        if options.json:
            print(json.dumps({'ok': False, 'code': error.code, 'message': error.message}))
        print(f'refused: {error.message}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
