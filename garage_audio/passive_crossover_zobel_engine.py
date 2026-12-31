"""Woofer Zobel network, tweeter L-pad, bi-amp protection capacitor and cut-only shout damping (stdlib only).

``analyze(preset=None, **values)`` judges one two-way speaker and returns a plain JSON dict.
``build_camilladsp_config`` makes the CamillaDSP configuration of the same values and ``render_yaml`` its text.
Fields that are not given come from the preset, or from ``DEFAULTS`` without one.

* Voice coil: X_L = 2 pi f Le, |Z| = sqrt(Re^2 + X_L^2) at the crossover, and the rise ratio is |Z| / Re.
* Zobel: Rz = 1.25 Re and Cz = Le / Rz^2, in series with each other and in parallel with the woofer.
* Shout peak: only for a passive crossover without a Zobel and a rise ratio above 1.35. It is
  20 log10(min(2, sqrt(ratio))) dB, at most 6 dB. This is a rule of thumb, not a simulation of a network.
* L-pad for A dB: K = 10^(A / 20), Rs = Rt (K - 1) / K and Rp = Rt / (K - 1), so that Rs + (Rp || Rt) = Rt.
* Protection capacitor in series with a bi-amped tweeter: a corner of max(800, crossover / 2) Hz into Rt.

The DSP side only cuts. A request for a boost, a crossover below 800 Hz and every other value outside ``LIMITS``
raise ``PassiveCrossoverZobelError``, a ``ValueError`` whose message starts with the name of the field.

Read-only: nothing here plays sound, opens a device, writes a file or applies a setting.
"""
import argparse
import json
import math
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
TWEETER_FLOOR_HZ = 800.0
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE, SEALED_HPF_HZ = 18.0, 0.75, 20.0
RISE_THRESHOLD = 1.35
TRIM_THRESHOLD_DB, MAX_SHOUT_DB = 1.2, 6.0
TRIM_Q = 1.0                                # about 1.4 octaves: a broad cut around the crossover
MIN_PAD_DB = 1e-9                           # anything smaller is no L-pad at all
IDENTITY_TOLERANCE_OHM = 1e-9
SAMPLE_RATE_HZ = 48000
ENCLOSURES = ('sealed', 'ported')

# Hard limits, inclusive: (lowest, highest, unit).
LIMITS = {
    'woofer_re_ohm': (1.5, 32.0, 'ohm'),
    'woofer_le_mh': (0.01, 10.0, 'mH'),
    'crossover_hz': (TWEETER_FLOOR_HZ, 8000.0, 'Hz'),
    'tweeter_re_ohm': (1.5, 32.0, 'ohm'),
    'tweeter_attenuation_db': (0.0, 20.0, 'dB'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
    'fb_hz': (10.0, 200.0, 'Hz'),
    'sub_hpf_hz': (10.0, 200.0, 'Hz'),
}
FLAG_FIELDS = ('has_zobel_installed', 'active_biamp_mode', 'boost_crossover_dip')
OPTIONAL_FIELDS = ('fb_hz', 'sub_hpf_hz')
DEFAULTS = {
    'woofer_re_ohm': 6.0,
    'woofer_le_mh': 1.2,
    'crossover_hz': 2500.0,
    'has_zobel_installed': False,
    'tweeter_re_ohm': 6.0,
    'tweeter_attenuation_db': 0.0,
    'active_biamp_mode': False,
    'limiter_db': -1.0,
    'enclosure_type': 'sealed',
    'fb_hz': None,
    'sub_hpf_hz': None,
    'boost_crossover_dip': False,
}
DEFAULT_PRESET = 'passive_8in_high_inductance_no_zobel_trimmed'
PRESETS = {
    'passive_8in_high_inductance_no_zobel_trimmed': {
        'description': '8 in woofer with 1.2 mH and no Zobel: the shout is trimmed', 'safe': True, 'values': {}},
    'passive_6in_with_zobel_clean': {
        'description': '6 in ported woofer with its Zobel fitted: nothing to trim', 'safe': True,
        'values': {'woofer_re_ohm': 5.6, 'woofer_le_mh': 0.6, 'crossover_hz': 2800.0, 'has_zobel_installed': True,
                   'enclosure_type': 'ported', 'fb_hz': 45.0}},
    'active_biamp_2way_tweeter_protected': {
        'description': 'Active two-way with a series capacitor on the tweeter', 'safe': True,
        'values': {'woofer_re_ohm': 5.8, 'woofer_le_mh': 0.9, 'crossover_hz': 2000.0, 'active_biamp_mode': True}},
    'hot_horn_tweeter_6db_lpad_matched': {
        'description': 'Horn tweeter 6 dB too loud, matched with an L-pad', 'safe': True,
        'values': {'woofer_re_ohm': 6.2, 'woofer_le_mh': 0.8, 'crossover_hz': 1800.0, 'has_zobel_installed': True,
                   'tweeter_attenuation_db': 6.0}},
    'unsafe_boost_crossover_dip': {
        'description': 'Refused: asks to boost the crossover dip', 'safe': False,
        'values': {'boost_crossover_dip': True}},
    'unsafe_500hz_tweeter_crossover': {
        'description': 'Refused: a 500 Hz crossover overloads the tweeter', 'safe': False,
        'values': {'crossover_hz': 500.0}},
}


class PassiveCrossoverZobelError(ValueError):
    """A value that is unusable or unsafe. The message starts with the field."""


# ---- validation ----------------------------------------------------------------------------------
def _number(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PassiveCrossoverZobelError(f'{name}: must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise PassiveCrossoverZobelError(f'{name}: must be a finite number')
    low, high, unit = LIMITS[name]
    if not low <= value <= high:
        reason = '; the tweeter needs a crossover of at least 800 Hz' if name == 'crossover_hz' and value < low else ''
        raise PassiveCrossoverZobelError(f'{name}: {value:g} {unit} is outside {low:g} to {high:g} {unit}{reason}')
    return value


def subsonic_floor_hz(fb_hz):
    """The lowest subsonic high-pass for a ported box: 0.75 of the tuning, and never below 18 Hz."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * _number('fb_hz', fb_hz))


def validate(preset=None, **values):
    """All fields as checked values, with the default of ``sub_hpf_hz`` filled in."""
    if preset is not None and (not isinstance(preset, str) or preset not in PRESETS):
        raise PassiveCrossoverZobelError(f"preset: unknown; use one of {', '.join(PRESETS)}")
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise PassiveCrossoverZobelError(f'{unknown[0]}: unknown field')
    setup = {**DEFAULTS, **(PRESETS[preset]['values'] if preset else {}), **values}
    for name in FLAG_FIELDS:
        if not isinstance(setup[name], bool):
            raise PassiveCrossoverZobelError(f'{name}: must be true or false')
    if setup['boost_crossover_dip']:
        raise PassiveCrossoverZobelError(
            'boost_crossover_dip: refused; a boost at the crossover overloads the drivers and cannot fill a dip '
            'caused by phase or impedance. Only cuts are made')
    for name in LIMITS:
        if setup[name] is not None or name not in OPTIONAL_FIELDS:
            setup[name] = _number(name, setup[name])
    enclosure = setup['enclosure_type']
    if not isinstance(enclosure, str) or enclosure not in ENCLOSURES:
        raise PassiveCrossoverZobelError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    if enclosure == 'ported':
        if setup['fb_hz'] is None:
            raise PassiveCrossoverZobelError('fb_hz: the port tuning is required for a ported enclosure')
        floor = subsonic_floor_hz(setup['fb_hz'])
        if setup['sub_hpf_hz'] is None:
            setup['sub_hpf_hz'] = floor
        elif setup['sub_hpf_hz'] < floor:
            raise PassiveCrossoverZobelError(
                f"sub_hpf_hz: {setup['sub_hpf_hz']:g} Hz is below the floor of {floor:g} Hz for a port tuned to "
                f"{setup['fb_hz']:g} Hz")
    elif setup['sub_hpf_hz'] is None:
        setup['sub_hpf_hz'] = SEALED_HPF_HZ
    return setup


# ---- calculations --------------------------------------------------------------------------------
def woofer_impedance(woofer_re_ohm, woofer_le_mh, crossover_hz):
    """(X_L in ohm, |Z| in ohm, |Z| / Re) of the voice coil at the crossover."""
    re_ohm = _number('woofer_re_ohm', woofer_re_ohm)
    reactance = 2.0 * math.pi * _number('crossover_hz', crossover_hz) * (_number('woofer_le_mh', woofer_le_mh) / 1000.0)
    impedance = math.sqrt(re_ohm ** 2 + reactance ** 2)
    return reactance, impedance, impedance / re_ohm


def zobel_network(woofer_re_ohm, woofer_le_mh):
    """(Rz in ohm, Cz in uF)."""
    resistor = 1.25 * _number('woofer_re_ohm', woofer_re_ohm)
    return resistor, (_number('woofer_le_mh', woofer_le_mh) / 1000.0) / resistor ** 2 * 1e6


def _needs_zobel(ratio, has_zobel_installed, active_biamp_mode):
    return not has_zobel_installed and not active_biamp_mode and ratio > RISE_THRESHOLD


def shout_peak(z_rise_ratio, has_zobel_installed=False, active_biamp_mode=False):
    """The estimated shout peak in dB, from 0 to 6."""
    if not _needs_zobel(z_rise_ratio, has_zobel_installed, active_biamp_mode):
        return 0.0
    return min(MAX_SHOUT_DB, 20.0 * math.log10(min(2.0, math.sqrt(z_rise_ratio))))


def lpad_network(tweeter_re_ohm, tweeter_attenuation_db):
    """(Rs, Rp) in ohm, or None without attenuation."""
    load = _number('tweeter_re_ohm', tweeter_re_ohm)
    attenuation = _number('tweeter_attenuation_db', tweeter_attenuation_db)
    if attenuation < MIN_PAD_DB:
        return None
    excess = math.expm1(attenuation * math.log(10.0) / 20.0)        # K - 1, exact for a small attenuation too
    return load * excess / (1.0 + excess), load / excess


def lpad_input_ohm(series_ohm, parallel_ohm, tweeter_re_ohm):
    """What the crossover sees: Rs + (Rp || Rt)."""
    return series_ohm + parallel_ohm * tweeter_re_ohm / (parallel_ohm + tweeter_re_ohm)


def protection_capacitor(tweeter_re_ohm, crossover_hz):
    """(corner in Hz, capacitor in uF) of the series capacitor of a bi-amped tweeter."""
    corner = max(TWEETER_FLOOR_HZ, 0.5 * _number('crossover_hz', crossover_hz))
    return corner, 1e6 / (2.0 * math.pi * _number('tweeter_re_ohm', tweeter_re_ohm) * corner)


def _trim(setup, shout_db):
    if shout_db < TRIM_THRESHOLD_DB:
        return None
    return {'type': 'Peaking', 'freq_hz': setup['crossover_hz'], 'gain_db': -shout_db, 'q': TRIM_Q}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _config(setup, trim):
    biamped = setup['active_biamp_mode']
    filters = {'subsonic_highpass': _combo('ButterworthHighpass', setup['sub_hpf_hz'], 2)}
    woofer = ['subsonic_highpass']
    if trim:
        filters['shout_trim'] = {'type': 'Biquad', 'parameters': {
            'type': trim['type'], 'freq': trim['freq_hz'], 'q': trim['q'], 'gain': trim['gain_db']}}
        woofer.append('shout_trim')
    if biamped:
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', setup['crossover_hz'], 4)
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', setup['crossover_hz'], 4)
        woofer.append('woofer_lowpass')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_db'],
                                                                   'soft_clip': False}}
    config = {
        'title': 'Two-way speaker protection, cut-only',
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 4 if biamped else 2, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters}
    steps = []
    if biamped:
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': 4},
            'mapping': [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0, 'inverted': False}]}
                        for dest in range(4)]}}
        steps.append({'type': 'Mixer', 'name': 'outputs'})
    steps.append({'type': 'Filter', 'channels': [0, 1], 'names': [*woofer, 'output_limiter']})
    if biamped:
        steps.append({'type': 'Filter', 'channels': [2, 3], 'names': ['tweeter_highpass', 'output_limiter']})
    config['pipeline'] = steps
    return config


def _lint_options(setup):
    options = {}
    if setup['active_biamp_mode']:
        options.update(speaker_mode='biamp', tweeter_channels=[2, 3])
    if setup['enclosure_type'] == 'ported':
        options.update(ported_sub_channels=[0, 1], port_tuning_hz=setup['fb_hz'])
    return options


def _gains(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'gain':
                yield item
            else:
                yield from _gains(item)
    elif isinstance(value, list):
        for item in value:
            yield from _gains(item)


def _assert_config_safe(config, options):
    """The linter report of a configuration. Any boost, violation or warning is refused."""
    if any(gain > 0 for gain in _gains(config)):
        raise PassiveCrossoverZobelError('config: a positive gain is refused')
    try:
        lint = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise PassiveCrossoverZobelError(f'config: {error}') from None
    if lint['verdict'] != 'pass':
        raise PassiveCrossoverZobelError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def _checked_config(setup, trim):
    config = _config(setup, trim)
    return config, _assert_config_safe(config, _lint_options(setup))


def lint_options(preset=None, **values):
    """The options with which ``lint_dsp_config`` checks the configuration of the same values."""
    return _lint_options(validate(preset, **values))


def build_camilladsp_config(preset=None, **values):
    """A CamillaDSP configuration as a dict that ``dsp_linter`` passes without a violation or a warning.

    Outputs 0 and 1 are the speakers, or the woofers if bi-amped; 2 and 3 are then the tweeters.
    """
    setup = validate(preset, **values)
    ratio = woofer_impedance(setup['woofer_re_ohm'], setup['woofer_le_mh'], setup['crossover_hz'])[2]
    shout = shout_peak(ratio, setup['has_zobel_installed'], setup['active_biamp_mode'])
    return _checked_config(setup, _trim(setup, shout))[0]


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent=0):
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


def render_yaml(preset=None, **values):
    """The YAML text of ``build_camilladsp_config``, which is linted before it is written out."""
    return '\n'.join(_yaml_lines(build_camilladsp_config(preset, **values))) + '\n'


# ---- report --------------------------------------------------------------------------------------
def analyze(preset=None, **values):
    """The report of one speaker as a JSON dict. Values that are not safe raise PassiveCrossoverZobelError."""
    setup = validate(preset, **values)
    reactance, impedance, ratio = woofer_impedance(setup['woofer_re_ohm'], setup['woofer_le_mh'], setup['crossover_hz'])
    resistor, capacitor = zobel_network(setup['woofer_re_ohm'], setup['woofer_le_mh'])
    needs_zobel = _needs_zobel(ratio, setup['has_zobel_installed'], setup['active_biamp_mode'])
    shout = shout_peak(ratio, setup['has_zobel_installed'], setup['active_biamp_mode'])
    trim = _trim(setup, shout)
    pad = lpad_network(setup['tweeter_re_ohm'], setup['tweeter_attenuation_db'])
    lpad = None
    if pad:
        seen = lpad_input_ohm(*pad, setup['tweeter_re_ohm'])
        lpad = {'r_series_ohm': pad[0], 'r_parallel_ohm': pad[1], 'input_impedance_ohm': seen,
                'constant_impedance_verified': abs(seen - setup['tweeter_re_ohm']) <= IDENTITY_TOLERANCE_OHM}
    corner, series_uf = protection_capacitor(setup['tweeter_re_ohm'], setup['crossover_hz'])
    config, lint = _checked_config(setup, trim)
    flags = [name for name, active in (
        ('IMPEDANCE_WELL_CONTROLLED', trim is None),
        ('UNCOMPENSATED_INDUCTANCE_SHOUT_TRIMMED', trim is not None),
        ('ZOBEL_NETWORK_RECOMMENDED', needs_zobel),
        ('ACTIVE_BIAMP_TWEETER_GUARD_ACTIVE', setup['active_biamp_mode']),
        ('LPAD_SIZED_FOR_TWEETER_MATCH', lpad is not None),
        ('NO_POSITIVE_CROSSOVER_BOOST_VERIFIED', True)) if active]
    return {
        'schema_version': SCHEMA_VERSION, 'safe': True, 'preset': preset, 'inputs': setup,
        'x_l_ohm': reactance, 'z_woofer_at_xo_ohm': impedance, 'z_rise_ratio': ratio,
        'zobel': {'r_z_ohm': resistor, 'c_z_uf': capacitor, 'installed': setup['has_zobel_installed'],
                  'recommended': needs_zobel},
        'shout_peak_db': shout, 'shout_trim': trim, 'lpad': lpad,
        'tweeter_protection': {'f_prot_hz': corner, 'c_prot_uf': series_uf, 'required': setup['active_biamp_mode']},
        'subsonic_highpass_hz': setup['sub_hpf_hz'], 'flags': flags,
        'linter': {key: lint[key] for key in ('verdict', 'safe', 'violations', 'warnings')},
        'camilladsp_config': config,
    }


def list_presets():
    return [{'name': name, 'safe': item['safe'], 'description': item['description']} for name, item in PRESETS.items()]


def _report_text(report):
    inputs, zobel, trim, lpad = report['inputs'], report['zobel'], report['shout_trim'], report['lpad']
    guard = report['tweeter_protection']
    state = 'installed' if zobel['installed'] else 'recommended' if zobel['recommended'] else 'not needed'
    rows = [
        ('Woofer', f"Re {inputs['woofer_re_ohm']:g} ohm, Le {inputs['woofer_le_mh']:g} mH"),
        ('Crossover', f"{inputs['crossover_hz']:g} Hz, {'active bi-amp' if inputs['active_biamp_mode'] else 'passive'}"),
        ('Impedance there', f"{report['z_woofer_at_xo_ohm']:.2f} ohm, {report['z_rise_ratio']:.2f} times Re"),
        ('Zobel', f"{zobel['r_z_ohm']:.2f} ohm + {zobel['c_z_uf']:.2f} uF ({state})"),
        ('Shout peak', f"{report['shout_peak_db']:.2f} dB (estimate)"),
        ('DSP trim', f"{trim['gain_db']:.2f} dB at {trim['freq_hz']:g} Hz, Q {trim['q']:g}" if trim else 'none'),
        ('L-pad', f"series {lpad['r_series_ohm']:.2f} ohm, parallel {lpad['r_parallel_ohm']:.2f} ohm, "
                  f"input {lpad['input_impedance_ohm']:.2f} ohm" if lpad else 'none'),
        ('Tweeter capacitor', f"{guard['c_prot_uf']:.2f} uF, corner {guard['f_prot_hz']:g} Hz "
                              f"({'required' if guard['required'] else 'for bi-amp use only'})"),
        ('Subsonic filter', f"{report['subsonic_highpass_hz']:g} Hz, {inputs['enclosure_type']}"),
        ('Limiter', f"{inputs['limiter_db']:g} dBFS, last on every output"),
        ('DSP linter', f"{report['linter']['verdict']}, {len(report['linter']['violations'])} violations, "
                       f"{len(report['linter']['warnings'])} warnings"),
    ]
    changed = report['inputs'] != validate(report['preset'])
    return '\n'.join([f"Preset: {report['preset']}{' with changed values' if changed else ''}", *(f'  {label:<18} {text}' for label, text in rows),
                      'Flags:', *(f'  {flag}' for flag in report['flags'])])


# ---- command line --------------------------------------------------------------------------------
def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.passive_crossover_zobel_engine', allow_abbrev=False,
        description='Zobel, L-pad, tweeter capacitor and cut-only shout damping of a two-way speaker. Read-only.',
        epilog='Fields that are not given come from the preset. Exit status: 0 safe, 2 refused or wrong arguments.')
    parser.add_argument('--preset', default=DEFAULT_PRESET, metavar='NAME', help='default: %(default)s')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='the full report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='the CamillaDSP configuration as YAML')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    for name, (low, high, unit) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar=unit.upper(), help=f'{low:g} to {high:g}')
    parser.add_argument('--enclosure-type', metavar='TYPE', help=' or '.join(ENCLOSURES))
    for name in FLAG_FIELDS:
        parser.add_argument('--' + name.replace('_', '-'), action=argparse.BooleanOptionalAction,
                            help='always refused' if name == 'boost_crossover_dip' else None)
    return parser


def main(argv=None):
    """Run the command line and return the exit status: 0 safe, 2 refused. argparse exits with 2 itself."""
    options = _parser().parse_args(argv)
    values = {name: getattr(options, name) for name in DEFAULTS if getattr(options, name) is not None}
    try:
        if options.list_presets:
            presets = list_presets()
            text = (json.dumps(presets, indent=2) if options.json else '\n'.join(
                f"{item['name']:<46} {'safe  ' if item['safe'] else 'unsafe'}  {item['description']}" for item in presets))
        elif options.emit_yaml:
            text = render_yaml(options.preset, **values).rstrip('\n')
        else:
            report = analyze(options.preset, **values)
            text = json.dumps(report, indent=2, allow_nan=False) if options.json else _report_text(report)
    except PassiveCrossoverZobelError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
