"""Cone excursion of a sealed or ported woofer, and its Xmax, Xmech and subsonic high-pass protection.

``analyze(values)`` gives the report, ``dsp_config(values)`` a checked cut-only CamillaDSP configuration and
``render_yaml(config)`` its text. ``values`` is a dict with the fields in FIELDS; ``preset_values`` returns those of a
preset. An invalid or unsafe value raises ``ExcursionProtectionError``; nothing is ever clamped into range.

The model is lumped, linear and voltage-driven, with x a peak displacement (s = j w = j 2 pi f):

* Cms = Vas / (rho c^2 Sd^2), Cmb = Vb / (rho c^2 Sd^2), Cab = Vb / (rho c^2), Mms = 1 / ((2 pi Fs)^2 Cms).
* Qms = 1 / (1/Qts - 1/Qes), Rms = sqrt(Mms / Cms) / Qms, Bl = sqrt(2 pi Fs Mms Re / Qes), Vpeak = sqrt(2 P Re).
* Sealed: (Mms s^2 + (Rms + Bl^2/Re) s + 1/Cms + 1/Cmb) X = Bl Vpeak / Re.
* Ported: the box pressure p = (Sd X - Up) / Cab drives the port, (Map s^2 + Rap s) Up = p, and holds the cone,
  (Mms s^2 + (Rms + Bl^2/Re) s + 1/Cms) X + Sd p = Bl Vpeak / Re. Up is the volume displaced by the port,
  Map = 1 / ((2 pi Fb)^2 Cab) and Rap = 2 pi Fb Map / Qb.
* A Butterworth high-pass of order n multiplies x by (f/fc)^n / sqrt(1 + (f/fc)^2n).

Standard library and this package only. Read-only: nothing is played, written or applied.
"""
import argparse
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
AIR_DENSITY_KG_M3 = 1.204
SPEED_OF_SOUND_MPS = 343.0
PORT_LOSS_Q = 7.0
SWEEP_HZ = range(15, 121)                   # 1 Hz steps, both ends included
SAMPLE_RATE_HZ = 48000
CHANNELS = (0, 1)

ENCLOSURES = ('sealed', 'ported')
HPF_ORDERS = (2, 4)
MIN_SUBSONIC_HPF_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
SEALED_MAX_HPF_HZ = 60.0
QES_PER_QTS = 1.1                           # the assumption if Qes is not given; it makes Qms 11 x Qts
BUTTERWORTH_Q = {2: (0.7071,), 4: (0.54119610, 1.30656296)}     # 0.7071 is rounded down, so it never peaks

LIMITS = {
    'fs_hz': (15.0, 90.0, 'Hz'),
    'qts': (0.18, 1.0, ''),
    'vas_liters': (5.0, 800.0, 'L'),
    'sd_cm2': (80.0, 2500.0, 'cm2'),
    'xmax_mm': (2.0, 45.0, 'mm'),
    'xmech_mm': (2.0, 200.0, 'mm'),
    're_ohm': (2.0, 16.0, 'ohm'),
    'qes': (0.20, 1.5, ''),
    'net_volume_liters': (5.0, 600.0, 'L'),
    'fb_hz': (18.0, 75.0, 'Hz'),
    'amp_rms_power_w': (10.0, 3000.0, 'W'),
    'subsonic_hpf_hz': (10.0, 75.0, 'Hz'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
}
# Each of these asks for something that can destroy a driver. True is always refused.
UNSAFE_FLAGS = {
    'allow_exceed_xmax': 'the cone is always kept within Xmax: past it the coil leaves the gap and hits the stop',
    'allow_unprotected_ported_unloading': 'a ported woofer always gets a subsonic high-pass: nothing holds the cone '
                                          'back below Fb',
    'allow_positive_bass_boost': 'the output is cut-only: a bass boost multiplies the excursion',
}
# None is "not given". Everything without a usable default here is required: no driver is assumed.
OPTIONAL = {'qes': None, 'fb_hz': None, 'subsonic_hpf_hz': None, 'hpf_order': 4, 'limiter_db': -1.0,
            **dict.fromkeys(UNSAFE_FLAGS, False)}
FIELDS = ('enclosure_type', *LIMITS, 'hpf_order', *UNSAFE_FLAGS)


def _speaker(enclosure, fs, qts, qes, vas, sd, xmax, xmech, re, volume, power, **more):
    return {'enclosure_type': enclosure, 'fs_hz': fs, 'qts': qts, 'qes': qes, 'vas_liters': vas, 'sd_cm2': sd,
            'xmax_mm': xmax, 'xmech_mm': xmech, 're_ohm': re, 'net_volume_liters': volume, 'amp_rms_power_w': power,
            **more}


_SUB_15 = _speaker('ported', 24.0, 0.38, 0.42, 220.0, 855.0, 14.0, 26.0, 3.6, 140.0, 500.0, fb_hz=28.0,
                   subsonic_hpf_hz=24.0)
_PA_12 = _speaker('ported', 48.0, 0.32, 0.34, 75.0, 530.0, 8.0, 18.0, 5.4, 70.0, 300.0, fb_hz=45.0,
                  subsonic_hpf_hz=38.0)
_SUB_12 = _speaker('sealed', 28.0, 0.45, 0.50, 50.0, 480.0, 18.0, 28.0, 3.6, 28.0, 500.0, subsonic_hpf_hz=18.0)
_BOOKSHELF_6 = _speaker('sealed', 45.0, 0.40, 0.45, 18.0, 133.0, 5.0, 9.0, 5.8, 10.0, 150.0, subsonic_hpf_hz=30.0,
                        hpf_order=2)
PRESETS = {
    'ported_15in_28hz_sub_hpf_protected': ('Ported 15 inch subwoofer tuned to 28 Hz, 500 W', _SUB_15),
    'pa_12in_ported_45hz_unloading_saved': ('Ported 12 inch PA woofer tuned to 45 Hz, 300 W', _PA_12),
    'sealed_12in_sub_500w_xmax_safe': ('Sealed 12 inch subwoofer that stays within Xmax at 500 W', _SUB_12),
    'bookshelf_6in_overpowered_cut_trimmed': ('Sealed 6 inch bookshelf woofer on a 150 W amplifier', _BOOKSHELF_6),
    'unsafe_exceed_xmax_override': ('Refused: asks to exceed Xmax', {**_SUB_12, 'allow_exceed_xmax': True}),
    'unsafe_ported_unprotected_unloading': ('Refused: ported woofer without a subsonic high-pass', {
        **_PA_12, 'allow_unprotected_ported_unloading': True}),
    'unsafe_subsonic_below_floor': ('Refused: 20 Hz high-pass on a port tuned to 45 Hz', {
        **_PA_12, 'subsonic_hpf_hz': 20.0}),
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))
SAFETY_NOTE = ('Calculated from entered values: measure at low level before playing loud. '
               'Nothing was played or changed.')


class ExcursionProtectionError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'refused', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def subsonic_floor_hz(fb_hz):
    return max(MIN_SUBSONIC_HPF_HZ, SUBSONIC_FB_RATIO * fb_hz)


def _number(name, value):
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise ExcursionProtectionError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip())
    return float(value)


def validate(values):
    """All inputs, with the defaults filled in and every safety bound checked."""
    if not isinstance(values, dict):
        raise ExcursionProtectionError('values: must be a dict')
    unknown = [name for name in values if name not in FIELDS]
    if unknown:
        raise ExcursionProtectionError(f'unknown input: {unknown[0]!r}')
    result = {name: values.get(name, OPTIONAL.get(name)) for name in FIELDS}
    for name, reason in UNSAFE_FLAGS.items():
        if type(result[name]) is not bool:
            raise ExcursionProtectionError(f'{name}: must be true or false')
        if result[name]:
            raise ExcursionProtectionError(f'{name}: {reason}', 'unsafe_override')
    if not isinstance(result['enclosure_type'], str) or result['enclosure_type'] not in ENCLOSURES:
        raise ExcursionProtectionError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    if type(result['hpf_order']) is not int or result['hpf_order'] not in HPF_ORDERS:
        raise ExcursionProtectionError('hpf_order: must be 2 or 4')
    for name in LIMITS:
        if result[name] is not None or name not in OPTIONAL or OPTIONAL[name] is not None:
            result[name] = _number(name, result[name])
    if result['xmech_mm'] < result['xmax_mm']:
        raise ExcursionProtectionError(f"xmech_mm: {result['xmech_mm']:g} mm is less than xmax_mm, "
                                       f"{result['xmax_mm']:g} mm", 'unsafe_xmech')
    if result['qes'] is None:
        result['qes'] = QES_PER_QTS * result['qts']
    elif result['qes'] <= result['qts']:
        raise ExcursionProtectionError(f"qes: {result['qes']:g} must be more than qts, {result['qts']:g}, "
                                       'or Qms is not positive')
    _check_enclosure(result)
    return result


def _check_enclosure(result):
    corner = result['subsonic_hpf_hz']
    if result['enclosure_type'] == 'ported':
        if result['fb_hz'] is None:
            raise ExcursionProtectionError('fb_hz: is needed for a ported box')
        floor = subsonic_floor_hz(result['fb_hz'])
        if corner is None:
            result['subsonic_hpf_hz'] = floor
        elif corner < floor:
            raise ExcursionProtectionError(f'subsonic_hpf_hz: {corner:g} Hz is below {floor:g} Hz, '
                                           'max(18, 0.75 x Fb) for this port', 'unsafe_subsonic_hpf')
        return
    if result['fb_hz'] is not None:
        raise ExcursionProtectionError('fb_hz: only a ported box has a port tuning')
    if corner is None:
        result['subsonic_hpf_hz'] = MIN_SUBSONIC_HPF_HZ
    elif corner > SEALED_MAX_HPF_HZ:
        raise ExcursionProtectionError(f'subsonic_hpf_hz: must be from {LIMITS["subsonic_hpf_hz"][0]:g} to '
                                       f'{SEALED_MAX_HPF_HZ:g} Hz for a sealed box')


def preset_values(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise ExcursionProtectionError(f"preset: must be one of {', '.join(PRESETS)}")
    return dict(PRESETS[name][1])


# ---- physics -------------------------------------------------------------------------------------
def derived_parameters(inputs):
    """The electromechanical parameters in SI units, from validated inputs."""
    stiffness = AIR_DENSITY_KG_M3 * SPEED_OF_SOUND_MPS ** 2
    area, volume = inputs['sd_cm2'] * 1e-4, inputs['net_volume_liters'] * 1e-3
    resonance, coil = 2 * math.pi * inputs['fs_hz'], inputs['re_ohm']
    cms = inputs['vas_liters'] * 1e-3 / (stiffness * area ** 2)
    mms = 1 / (resonance ** 2 * cms)
    qms = 1 / (1 / inputs['qts'] - 1 / inputs['qes'])
    cab = volume / stiffness
    result = {'sd_m2': area, 'cms_m_per_n': cms, 'cmb_m_per_n': cab / area ** 2, 'cab_m3_per_pa': cab, 'mms_kg': mms,
              'qms': qms, 'rms_kg_per_s': math.sqrt(mms / cms) / qms,
              'bl_tm': math.sqrt(resonance * mms * coil / inputs['qes']),
              'v_peak': math.sqrt(2 * inputs['amp_rms_power_w'] * coil)}
    if inputs['enclosure_type'] == 'ported':
        tuning = 2 * math.pi * inputs['fb_hz']
        result['map_kg_per_m4'] = 1 / (tuning ** 2 * cab)
        result['rap_pa_s_per_m3'] = tuning * result['map_kg_per_m4'] / PORT_LOSS_Q
    return result


def excursion_mm(inputs, freq_hz, derived=None):
    """The peak displacement at one frequency at full amplifier power, without a high-pass."""
    part = derived or derived_parameters(inputs)
    s, area, cab = 2j * math.pi * freq_hz, part['sd_m2'], part['cab_m3_per_pa']
    force = part['bl_tm'] * part['v_peak'] / inputs['re_ohm']
    cone = (part['mms_kg'] * s * s + (part['rms_kg_per_s'] + part['bl_tm'] ** 2 / inputs['re_ohm']) * s
            + 1 / part['cms_m_per_n'])
    if inputs['enclosure_type'] == 'sealed':
        return abs(force / (cone + 1 / part['cmb_m_per_n'])) * 1000
    # Two equations for X and Up, solved with Cramer's rule:
    #   (cone + Sd^2/Cab) X - Sd/Cab Up = force   and   -Sd/Cab X + (port + 1/Cab) Up = 0
    port = part['map_kg_per_m4'] * s * s + part['rap_pa_s_per_m3'] * s
    a, b, d = cone + area ** 2 / cab, -area / cab, port + 1 / cab
    return abs(force * d / (a * d - b * b)) * 1000


def butterworth_highpass(freq_hz, corner_hz, order):
    ratio = (freq_hz / corner_hz) ** order
    return ratio / math.sqrt(1 + ratio ** 2)


def ceiling_cut_db(peak_mm, xmax_mm):
    """The trim that brings a peak down to Xmax: 0 dB or less."""
    return min(0.0, 20 * math.log10(xmax_mm / peak_mm)) if peak_mm > xmax_mm else 0.0


def _tidy(value):
    """Nine significant digits, because the values go from 1e-7 to 1e4."""
    if type(value) is float:
        return float(f'{value:.9g}') + 0.0
    if type(value) is dict:
        return {key: _tidy(item) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item) for item in value]
    return value


# ---- configuration -------------------------------------------------------------------------------
def _build(inputs, cut_db):
    # Rounded to the safe side: the high-pass never below its floor, the trim never above the calculated one.
    corner = math.ceil(round(inputs['subsonic_hpf_hz'] * 1e6, 3)) / 1e6
    filters = {}
    for number, quality in enumerate(BUTTERWORTH_Q[inputs['hpf_order']], 1):
        filters[f'subsonic_highpass_{number}'] = {
            'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': corner, 'q': quality}}
    if cut_db < 0:
        filters['excursion_ceiling_cut'] = {'type': 'Gain', 'parameters': {
            'gain': math.floor(cut_db * 1e4) / 1e4, 'inverted': False, 'mute': False}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_db']}}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 2, 'format': 'F32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(CHANNELS), 'names': list(filters)}]}


def lint_config(config, inputs):
    """The report of the DSP linter, with the port of this speaker."""
    ported = inputs['enclosure_type'] == 'ported'
    return lint_dsp_config(config, ported_sub_channels=list(CHANNELS) if ported else None,
                           port_tuning_hz=inputs['fb_hz'] if ported else None)


def _evaluate(values):
    inputs = validate(values)
    ported, xmax = inputs['enclosure_type'] == 'ported', inputs['xmax_mm']
    derived = derived_parameters(inputs)
    free = [(excursion_mm(inputs, freq, derived), freq) for freq in SWEEP_HZ]
    held = [(x * butterworth_highpass(freq, inputs['subsonic_hpf_hz'], inputs['hpf_order']), freq) for x, freq in free]
    (free_peak, free_freq), (held_peak, held_freq) = max(free), max(held)
    cut = ceiling_cut_db(held_peak, xmax)
    trim = 10 ** (cut / 20)
    controlled = [min(xmax, x * trim) for x, _ in held]     # min() only removes the rounding error of the trim
    config = _build(inputs, cut)
    lint = lint_config(config, inputs)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise ExcursionProtectionError('configuration: refused by the DSP linter: '
                                       + '; '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    unloads = ported and any(x > xmax for x, freq in free if freq < inputs['fb_hz'])
    floor = subsonic_floor_hz(inputs['fb_hz']) if ported else None
    flags = [name for name, found in (
        ('EXCURSION_WITHIN_XMAX_SAFE', held_peak <= xmax),
        ('PORTED_UNLOADING_BELOW_FB_WARN', unloads),
        ('EXCURSION_CEILING_CUT_APPLIED', cut < 0),
        ('MECHANICAL_BOTTOMING_RISK_PREVENTED', free_peak >= inputs['xmech_mm']),
        ('PORTED_SUBSONIC_HPF_VERIFIED', ported),           # validate() and the linter refused everything else
        ('CUT_ONLY_NO_BOOST_VERIFIED', True),
    ) if found]
    report = {
        'schema_version': SCHEMA_VERSION, 'verdict': 'warn' if unloads or cut < 0 else 'pass',
        'refused': False, 'applied': False, 'live_sound_changed': False,
        'inputs': {name: value for name, value in inputs.items() if name not in UNSAFE_FLAGS},
        'derived': derived,
        'unprotected_peak_x_mm': free_peak, 'unprotected_peak_freq_hz': free_freq,
        'protected_peak_x_mm': held_peak, 'protected_peak_freq_hz': held_freq,
        'controlled_peak_x_mm': max(controlled),
        'xmax_utilization_pct': held_peak / xmax * 100,
        'max_excursion_safe_rms_w': inputs['amp_rms_power_w'] * (xmax / max(1e-6, held_peak)) ** 2,
        'excursion_ceiling_cut_db': cut,
        'flags': flags,
        'safety': {'cut_only': True, 'max_gain_db': 0.0, 'limiter_db': inputs['limiter_db'],
                   'subsonic_hpf_hz': inputs['subsonic_hpf_hz'], 'subsonic_hpf_floor_hz': floor,
                   'hpf_order': inputs['hpf_order'], 'note': SAFETY_NOTE},
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'curve': [{'freq_hz': freq, 'unprotected_x_mm': x, 'protected_x_mm': y, 'controlled_x_mm': z}
                  for (x, freq), (y, _), z in zip(free, held, controlled)]}
    return _tidy(report), config


def analyze(values):
    """The report for one speaker. The verdict is warn if the port unloads past Xmax or a trim was needed."""
    return _evaluate(values)[0]


def dsp_config(values):
    """The CamillaDSP configuration as a dict: the same woofer on outputs 0 and 1."""
    return _evaluate(values)[1]


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is int:
        return str(value)
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{value:.8f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is str and value and all(c.isascii() and (c.isalnum() or c == '_') for c in value):
        return value
    raise ExcursionProtectionError('yaml: unsupported value', 'internal')


def _yaml(value, indent):
    pad, lines = ' ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) is dict or type(item) is list and item and type(item[0]) is dict:
                lines += [f'{pad}{key}:', *_yaml(item, indent + 2)]
            elif type(item) is list:
                lines.append(f"{pad}{key}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            block = _yaml(item, indent + 2)
            lines += [f'{pad}- {block[0].lstrip()}', *block[1:]]
    return lines


def render_yaml(config):
    """A configuration of ``dsp_config`` as YAML text."""
    return '\n'.join(_yaml(config, 0)) + '\n'


# ---- command line --------------------------------------------------------------------------------
def format_report(report, title='custom'):
    inputs, safety = report['inputs'], report['safety']
    box = f"{inputs['enclosure_type']} {inputs['net_volume_liters']:g} L"
    if inputs['fb_hz'] is not None:
        box += f", Fb {inputs['fb_hz']:g} Hz"
    floor = safety['subsonic_hpf_floor_hz']
    return '\n'.join([
        f"{title}: {report['verdict']}, {box}, {inputs['amp_rms_power_w']:g} W",
        f"  Limits      Xmax {inputs['xmax_mm']:g} mm, Xmech {inputs['xmech_mm']:g} mm",
        f"  Unprotected {report['unprotected_peak_x_mm']:.2f} mm at {report['unprotected_peak_freq_hz']} Hz",
        f"  Protected   {report['protected_peak_x_mm']:.2f} mm at {report['protected_peak_freq_hz']} Hz, "
        f"{report['xmax_utilization_pct']:.1f} % of Xmax",
        f"  Controlled  {report['controlled_peak_x_mm']:.2f} mm after a trim of "
        f"{report['excursion_ceiling_cut_db']:.2f} dB",
        f"  Safe power  {report['max_excursion_safe_rms_w']:.0f} W for the excursion alone",
        f"  Protection  high-pass {safety['subsonic_hpf_hz']:g} Hz, order {safety['hpf_order']}"
        + ('' if floor is None else f' (floor {floor:g} Hz)') + f", limiter {safety['limiter_db']:g} dBFS",
        f"  DSP linter  {report['lint']['verdict']}",
        '  Flags       ' + ', '.join(report['flags'])])


# Option: (field, type). The ranges are in LIMITS.
OPTIONS = {
    '--enclosure': ('enclosure_type', str), '--fs': ('fs_hz', float), '--qts': ('qts', float),
    '--vas': ('vas_liters', float), '--sd': ('sd_cm2', float), '--xmax': ('xmax_mm', float),
    '--xmech': ('xmech_mm', float), '--re': ('re_ohm', float), '--qes': ('qes', float),
    '--volume': ('net_volume_liters', float), '--fb': ('fb_hz', float), '--power': ('amp_rms_power_w', float),
    '--subsonic-hpf': ('subsonic_hpf_hz', float), '--hpf-order': ('hpf_order', int),
    '--limiter': ('limiter_db', float),
}


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.excursion_xmax_protection_engine', allow_abbrev=False,
        description='Woofer excursion and its protection. Read-only. Without a preset or an input, all safe presets '
                    'are evaluated.')
    parser.add_argument('--preset', help='start from this preset')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true')
    texts = {'enclosure_type': ' or '.join(ENCLOSURES), 'hpf_order': '2 or 4 (default 4)'}
    for option, (field, kind) in OPTIONS.items():
        text = texts.get(field) or '{:g} to {:g} {}'.format(*LIMITS[field]).rstrip()
        parser.add_argument(option, dest=field, type=kind, metavar='VALUE', help=text)
    for name, reason in UNSAFE_FLAGS.items():
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None,
                            help='always refused: ' + reason)
    return parser


def _run(args):
    if args.list_presets:
        if args.json:
            return json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2) + '\n'
        return ''.join(f'{name:<40}{item[0]}\n' for name, item in PRESETS.items())
    given = {name: getattr(args, name) for name in FIELDS if getattr(args, name) is not None}
    if args.preset is None and not given:
        if args.emit_yaml:
            raise ExcursionProtectionError('--emit-yaml: needs a --preset or the inputs of one speaker')
        reports = {name: analyze(preset_values(name)) for name in SAFE_PRESETS}
        if args.json:
            return json.dumps({'schema_version': SCHEMA_VERSION, 'presets': reports}, indent=2, allow_nan=False) + '\n'
        return '\n\n'.join([*(format_report(report, name) for name, report in reports.items()), SAFETY_NOTE]) + '\n'
    values = {} if args.preset is None else preset_values(args.preset)
    if given.get('enclosure_type') == 'sealed':     # the port of the preset is gone, and its high-pass with it
        if 'fb_hz' in values:
            values.update(fb_hz=None, subsonic_hpf_hz=None)
    elif 'fb_hz' in given:                          # the high-pass of the preset was for the other tuning
        values['subsonic_hpf_hz'] = None
    report, config = _evaluate({**values, **given})
    if args.emit_yaml:
        return render_yaml(config)
    if args.json:
        return json.dumps({'preset': args.preset, 'overrides': given, **report}, indent=2, allow_nan=False) + '\n'
    title = 'custom' if args.preset is None else args.preset + (' (changed)' if given else '')
    return format_report(report, title) + '\n' + SAFETY_NOTE + '\n'


def main(argv=None):
    """0 is safe (pass or warn), 2 refused or invalid."""
    args = _parser().parse_args(argv)
    try:
        sys.stdout.write(_run(args))
    except ExcursionProtectionError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
