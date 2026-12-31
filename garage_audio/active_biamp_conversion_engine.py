"""Convert a passive 2-way speaker to active bi-amping: level pad, delay, protection capacitor, CamillaDSP (stdlib only).

``analyze(values)`` judges one conversion and ``dsp_config(values)`` gives its CamillaDSP configuration. ``values`` is a dict
with the fields in FIELDS; ``preset_values`` returns those of a preset. An invalid or unsafe value raises
``BiampConversionError``.

* Level. effective level = sensitivity at 2.83 V + voltage gain of the amplifier; delta = tweeter - woofer. The louder
  driver is cut by abs(delta), the other one stays at 0 dB. Neither is ever boosted. Impedance does not enter, because
  the sensitivity is for a voltage.
* Time. ``acoustic_offset_cm`` is how far the acoustic center of the tweeter is BEHIND that of the woofer. The driver in
  front waits abs(offset) / c: the woofer for a positive offset (a horn), the tweeter for a negative one.
* Protection capacitor, in series with the tweeter: f = max(350 Hz, 0.4 crossover), C = 1e6 / (2 pi Z f) in uF. Its loss
  and phase lead at the crossover are those with a resistor of the nominal impedance; a real tweeter differs.
* Polarity. The filters of LR2 are 180 degrees apart at the crossover, so the tweeter is inverted for LR2 only.

Flags: TWEETER_CUT_PAD_APPLIED, WOOFER_CUT_PAD_APPLIED, HORN_TIME_ALIGNMENT_APPLIED (only for a tweeter behind the woofer),
PROTECTION_CAP_RECOMMENDED (always) and BIAMP_CONVERSION_SAFE (nothing refused, and the linter passes the configuration).
Flags that are also warnings: TWEETER_RESONANCE_PROXIMITY_WARN for a crossover below twice the resonance, and
HIGH_TWEETER_TRIM_HISS_BENEFIT for a tweeter cut of 10 dB or more.

Refused, never adjusted: a crossover outside 800 to 10000 Hz, any request for a boost, a sensitivity outside 60 to 125 dB, an
amplifier gain outside 0 to 60 dB, an impedance, resonance or speed of sound of 0 or less, a delay above 20 ms, a limiter
outside -12.0 to -0.1 dBFS, an unknown slope or sample rate, and what is not a finite number.

Read-only: nothing here opens a device, plays sound, writes a file or applies a setting. Exit status of the command: 0 for
a conversion that is not refused, also with warnings, 2 refused or invalid.
"""
import argparse
import json
import math
import os
import sys

from .active_speaker_biamp_alignment_engine import SAMPLE_RATES, recommended_polarity, render_yaml
from .crossover_advisor import SLOPES
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
TOPOLOGIES = ('LR2', 'LR4', 'BW4')
TOLERANCE = 1e-9                            # so that float noise does not decide right on a limit

# Safety bounds, all inclusive.
CROSSOVER_HZ = (800.0, 10000.0)
SENSITIVITY_DB = (60.0, 125.0)
AMP_GAIN_DB = (0.0, 60.0)
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)

RESONANCE_FACTOR = 2.0
HISS_TRIM_DB = -10.0
CAP_FLOOR_HZ, CAP_CROSSOVER_SHARE = 350.0, 0.4
E12 = (1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2)
OUTPUTS = {'woofer': [0, 1], 'tweeter': [2, 3]}         # left, right

# Lowest and highest value, both allowed, and the unit.
LIMITS = {
    'woofer_sens_db_283v': (*SENSITIVITY_DB, 'dB'), 'tweeter_sens_db_283v': (*SENSITIVITY_DB, 'dB'),
    'woofer_amp_gain_db': (*AMP_GAIN_DB, 'dB'), 'tweeter_amp_gain_db': (*AMP_GAIN_DB, 'dB'),
    'crossover_hz': (*CROSSOVER_HZ, 'Hz'), 'limiter_db': (*LIMITER_DBFS, 'dBFS')}
POSITIVE = {'woofer_z_ohm': 'ohm', 'tweeter_z_ohm': 'ohm', 'tweeter_fs_hz': 'Hz', 'speed_of_sound_m_s': 'm/s'}
DEFAULTS = {'speed_of_sound_m_s': 343.0, 'limiter_db': -1.0, 'sample_rate_hz': 48000, 'allow_positive_driver_boost': False}
FIELDS = ('woofer_sens_db_283v', 'tweeter_sens_db_283v', 'woofer_amp_gain_db', 'tweeter_amp_gain_db', 'woofer_z_ohm',
          'tweeter_z_ohm', 'tweeter_fs_hz', 'crossover_hz', 'crossover_slope', 'acoustic_offset_cm', *DEFAULTS)
SAFETY_NOTE = 'Calculated from entered values: measure before playing loud. Nothing was played or changed.'


def _preset(description, *numbers, **more):
    return {'description': description, 'values': dict(zip(FIELDS, numbers, strict=False)) | more}


# The numbers: sensitivities, amplifier gains, impedances (woofer, tweeter each), resonance, crossover, slope, offset.
PRESETS = {
    'econowave_horn_18cm_offset_1600hz_lr4': _preset(
        'Efficient woofer and a compression driver whose horn puts it 18 cm farther back',
        96.0, 108.0, 26.0, 26.0, 8.0, 8.0, 600.0, 1600.0, 'LR4', 18.0),
    'bookshelf_dome_matched_amps_2200hz_lr4': _preset(
        'Bookshelf speaker on a flat baffle with equal amplifiers; the woofer is 2.5 cm behind the dome',
        87.0, 90.0, 26.0, 26.0, 8.0, 6.0, 900.0, 2200.0, 'LR4', -2.5),
    'mismatched_pa_woofer_desktop_tweeter_amp': _preset(
        'Woofer on a 32 dB PA amplifier, tweeter on a 20 dB desktop amplifier: the woofer is cut',
        97.0, 91.0, 32.0, 20.0, 8.0, 8.0, 750.0, 2500.0, 'BW4', 0.0),
    'low_xo_high_fs_dome_resonance_warn': _preset(
        'Dome with a resonance of 1100 Hz crossed over at 1800 Hz: allowed, with a warning',
        88.0, 91.0, 26.0, 26.0, 8.0, 4.0, 1100.0, 1800.0, 'LR4', -2.0),
    'unsafe_crossover_550hz_below_floor': _preset(
        'REFUSED: a tweeter crossed over at 550 Hz, below the floor of 800 Hz',
        96.0, 108.0, 26.0, 26.0, 8.0, 8.0, 600.0, 550.0, 'LR4', 18.0),
    'unsafe_positive_driver_boost': _preset(
        'REFUSED: asks to boost the quieter driver instead of cutting the louder one',
        87.0, 90.0, 26.0, 26.0, 8.0, 6.0, 900.0, 2200.0, 'LR4', -2.5, allow_positive_driver_boost=True)}
DEFAULT_PRESET = 'econowave_horn_18cm_offset_1600hz_lr4'


class BiampConversionError(ValueError):
    """A refusal with a stable ``code``. Its message is one line."""

    def __init__(self, message, code='invalid_argument'):
        message = ' '.join(message.split())
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'refused': True,
            'error': {'code': error.code, 'message': error.message}}


# ---- validation ----------------------------------------------------------------------------------
def _number(name, value):
    """The value as a finite float inside its limits. Bools, texts, NaN and infinities are refused, not converted."""
    try:
        number = float(value) if type(value) in (int, float) else math.nan
    except OverflowError:                   # an int too large for a float
        number = math.inf
    if not math.isfinite(number):
        raise BiampConversionError(f'{name}: must be a finite number', 'invalid_number')
    if name in LIMITS:
        low, high, unit = LIMITS[name]
        if not low <= number <= high:
            rule = ' (tweeter protection)' if name == 'crossover_hz' else ''
            raise BiampConversionError(f'{name}: must be from {low:g} to {high:g} {unit}, not {number:g}{rule}',
                                       'out_of_range')
    elif name in POSITIVE and number <= 0:
        raise BiampConversionError(f'{name}: must be above 0 {POSITIVE[name]}, not {number:g}', 'out_of_range')
    return number + 0.0                     # no -0.0


def validate(values):
    """All fields, checked and with defaults."""
    if type(values) is not dict:
        raise BiampConversionError('input: must be a dict of fields', 'invalid_input')
    for key in values:
        if key not in FIELDS:
            raise BiampConversionError(f'input: unknown field {ascii(key)[:60]}', 'unknown_field')
    given, result = DEFAULTS | values, {}
    for name in FIELDS:
        if name not in given:
            raise BiampConversionError(f'{name}: is required', 'missing_field')
        value = given[name]
        if name == 'crossover_slope':
            if type(value) is not str or value not in TOPOLOGIES:
                raise BiampConversionError(f"{name}: must be one of {', '.join(TOPOLOGIES)}", 'unknown_slope')
        elif name == 'allow_positive_driver_boost':
            if value is not False:
                raise BiampConversionError(f'{name}: must be false; the louder driver is cut, no driver is ever boosted',
                                           'boost_refused')
        elif name == 'sample_rate_hz':
            value = _number(name, value)
            if value not in SAMPLE_RATES:
                raise BiampConversionError(f"{name}: must be one of {', '.join(map(str, SAMPLE_RATES))}", 'out_of_range')
            value = int(value)
        else:
            value = _number(name, value)
        result[name] = value
    return result


def preset_values(name):
    """A copy of the values of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise BiampConversionError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name]['values'])


# ---- model ---------------------------------------------------------------------------------------
def level_trims(woofer_eff_db, tweeter_eff_db):
    """(woofer, tweeter) trim in dB. Both are 0 or less and at least one is 0."""
    delta = tweeter_eff_db - woofer_eff_db
    if abs(delta) <= TOLERANCE:
        return 0.0, 0.0
    return (0.0, -delta) if delta > 0 else (delta, 0.0)


def alignment_delays(acoustic_offset_cm, speed_of_sound_m_s=343.0):
    """(woofer, tweeter) delay in ms. The driver in front waits; more than 20 ms is refused."""
    offset, speed = _number('acoustic_offset_cm', acoustic_offset_cm), _number('speed_of_sound_m_s', speed_of_sound_m_s)
    delay = abs(offset / 100.0) / speed * 1000.0
    if delay > DELAY_MS[1] + TOLERANCE:
        raise BiampConversionError(f'acoustic_offset_cm: needs a delay of {delay:.3f} ms, above {DELAY_MS[1]:g} ms',
                                   'delay_out_of_range')
    delay = min(delay, DELAY_MS[1])
    return (delay, 0.0) if offset > 0 else (0.0, delay)


def protection_capacitor(tweeter_z_ohm, crossover_hz):
    """The series capacitor of the tweeter, the nearest E12 value and what it does at the crossover."""
    impedance, crossover = _number('tweeter_z_ohm', tweeter_z_ohm), _number('crossover_hz', crossover_hz)
    corner = max(CAP_FLOOR_HZ, CAP_CROSSOVER_SHARE * crossover)

    def other(value):                       # uF from Hz, and Hz from uF
        return 1e6 / (2 * math.pi * impedance * value)

    try:
        exact = other(corner)
        decade = math.floor(math.log10(exact))
        standard = min((float(f'{digit}e{power}') for power in (decade, decade + 1) for digit in E12),
                       key=lambda value: abs(math.log(value / exact)))
        standard_corner = other(standard)
    except (ArithmeticError, ValueError):
        raise BiampConversionError('tweeter_z_ohm: gives no usable capacitor', 'out_of_range') from None
    ratio = corner / crossover
    return {'type': 'non-polarized polypropylene, in series with the tweeter', 'corner_hz': corner, 'capacitance_uf': exact,
            'nearest_e12_uf': standard, 'nearest_e12_corner_hz': standard_corner,
            'loss_at_crossover_db': 10 * math.log10(1 + ratio ** 2),
            'phase_lead_at_crossover_deg': math.degrees(math.atan(ratio))}


def _judge(inputs, trims, delays):
    """(flags, warnings)"""
    flags, warnings = [], []
    if trims['tweeter'] < 0:
        flags.append('TWEETER_CUT_PAD_APPLIED')
    if trims['woofer'] < 0:
        flags.append('WOOFER_CUT_PAD_APPLIED')
    if inputs['acoustic_offset_cm'] > 0 and delays['woofer'] > 0:
        flags.append('HORN_TIME_ALIGNMENT_APPLIED')
    if trims['tweeter'] <= HISS_TRIM_DB + TOLERANCE:
        warnings.append({'flag': 'HIGH_TWEETER_TRIM_HISS_BENEFIT', 'message':
                         f"the tweeter is cut by {-trims['tweeter']:.1f} dB in the DSP, which does not lower the hiss of its "
                         'amplifier; an amplifier with less gain needs a smaller cut and is quieter'})
    if inputs['crossover_hz'] < RESONANCE_FACTOR * inputs['tweeter_fs_hz']:
        warnings.append({'flag': 'TWEETER_RESONANCE_PROXIMITY_WARN', 'message':
                         f"the crossover at {inputs['crossover_hz']:g} Hz is below twice the tweeter resonance of "
                         f"{inputs['tweeter_fs_hz']:g} Hz; cross over at {RESONANCE_FACTOR * inputs['tweeter_fs_hz']:g} Hz "
                         'or higher if the woofer allows it'})
    flags += [item['flag'] for item in warnings]
    return [*flags, 'PROTECTION_CAP_RECOMMENDED', 'BIAMP_CONVERSION_SAFE'], warnings


def _build(inputs, drivers):
    """The 4-channel configuration for checked inputs, rounded as it is printed."""
    family, order = SLOPES[inputs['crossover_slope']]
    filters, steps = {}, []
    for name, kind in (('woofer', 'Lowpass'), ('tweeter', 'Highpass')):
        row = drivers[name]
        chain = [f'{name}_{kind.lower()}', f'{name}_trim', f'{name}_delay']
        filters |= zip(chain, (
            {'type': 'BiquadCombo', 'parameters': {
                'type': family + kind, 'freq': round(inputs['crossover_hz'], 6), 'order': order}},
            {'type': 'Gain', 'parameters': {
                'gain': round(row['trim_db'], 6) + 0.0, 'inverted': row['polarity'] == 'inverted', 'mute': False}},
            {'type': 'Delay', 'parameters': {'delay': round(row['delay_ms'], 6), 'unit': 'ms', 'subsample': True}}),
            strict=True)
        steps.append({'type': 'Filter', 'channels': list(OUTPUTS[name]), 'names': [*chain, 'limiter']})
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': round(inputs['limiter_db'], 6)}}
    mapping = [{'dest': dest, 'sources': [{'channel': source, 'gain': 0.0}]}
               for channels in OUTPUTS.values() for source, dest in enumerate(channels)]
    return {'devices': {'samplerate': inputs['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                        'playback': {'type': 'Stdout', 'channels': 4, 'format': 'F32_LE'}},
            'mixers': {'drivers': {'channels': {'in': 2, 'out': 4}, 'mapping': mapping}},
            'filters': filters, 'pipeline': [{'type': 'Mixer', 'name': 'drivers'}, *steps]}


def check_config(config):
    """The summary of the DSP linter. Raises unless there is no violation and no warning."""
    report = lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=OUTPUTS['tweeter'],
                             tweeter_hpf_floor_hz=CROSSOVER_HZ[0])
    found = [*report['violations'], *report['warnings']]
    if report['verdict'] != 'pass' or found:
        raise BiampConversionError(f"config: the DSP linter refuses it: {' '.join(map(str, found))}", 'unsafe_config')
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def _yaml_text(config, warnings):
    return '\n'.join([
        '# Cut-only active bi-amp crossover for CamillaDSP 4.1. Set the devices before use. Not applied.',
        '# Outputs: 0 woofer left, 1 woofer right, 2 tweeter left, 3 tweeter right',
        *(f"# WARNING {item['flag']}: {item['message']}" for item in warnings)]) + '\n' + render_yaml(config)


def analyze(values, *, include_yaml=False):
    """The conversion of one speaker. The configuration is always linted; ``include_yaml`` adds it and its text."""
    inputs = validate(values)
    levels = {name: inputs[f'{name}_sens_db_283v'] + inputs[f'{name}_amp_gain_db'] for name in OUTPUTS}
    trims = dict(zip(OUTPUTS, level_trims(levels['woofer'], levels['tweeter']), strict=True))
    delays = dict(zip(OUTPUTS, alignment_delays(inputs['acoustic_offset_cm'], inputs['speed_of_sound_m_s']), strict=True))
    polarity = {'woofer': 'normal', 'tweeter': recommended_polarity(inputs['crossover_slope'])}
    drivers = {name: {'outputs': list(channels), 'effective_level_db': levels[name], 'trim_db': trims[name],
                      'delay_ms': delays[name], 'polarity': polarity[name],
                      'nominal_impedance_ohm': inputs[f'{name}_z_ohm']} for name, channels in OUTPUTS.items()}
    capacitor = protection_capacitor(inputs['tweeter_z_ohm'], inputs['crossover_hz'])
    ratio = inputs['crossover_hz'] / inputs['tweeter_fs_hz']
    if not math.isfinite(ratio):
        raise BiampConversionError('tweeter_fs_hz: is too low to calculate with', 'out_of_range')
    flags, warnings = _judge(inputs, trims, delays)
    config = _build(inputs, drivers)
    report = {'schema_version': SCHEMA_VERSION, 'ok': True, 'refused': False, 'applied': False, 'live_sound_changed': False,
              'flags': flags, 'warnings': warnings, 'delta_db': levels['tweeter'] - levels['woofer'],
              'woofer_trim_db': trims['woofer'], 'tweeter_trim_db': trims['tweeter'],
              'woofer_delay_ms': delays['woofer'], 'tweeter_delay_ms': delays['tweeter'], 'drivers': drivers,
              'protection_capacitor': capacitor,
              'crossover_to_resonance_ratio': ratio, 'lint': check_config(config), 'inputs': inputs, 'safety_note': SAFETY_NOTE}
    if include_yaml:
        report |= {'config': config, 'yaml': _yaml_text(config, warnings)}
    return report


def dsp_config(values):
    """The linted CamillaDSP configuration as a dict."""
    return analyze(values, include_yaml=True)['config']


def list_presets():
    """Every preset with its description and whether it is refused."""
    rows = []
    for name, entry in PRESETS.items():
        try:
            analyze(entry['values'])
            refused = False
        except BiampConversionError:
            refused = True
        rows.append({'name': name, 'refused': refused, 'description': entry['description']})
    return rows


# ---- command line --------------------------------------------------------------------------------
def _rounded(value):
    if type(value) is float:
        return round(value, 6) + 0.0
    if type(value) is dict:
        return {key: _rounded(item) for key, item in value.items()}
    return [_rounded(item) for item in value] if type(value) is list else value


def format_report(name, report):
    """A report for people."""
    inputs, capacitor = report['inputs'], report['protection_capacitor']
    lines = [f'SAFE: {name}',
             f"  Crossover {inputs['crossover_slope']} at {inputs['crossover_hz']:g} Hz, "
             f"{report['crossover_to_resonance_ratio']:.2f} times the tweeter resonance",
             '  Driver   Outputs  Level dB  Trim dB  Delay ms  Polarity']
    lines += [f"  {driver:<7}  {', '.join(map(str, row['outputs'])):<7} {row['effective_level_db']:>9.2f} "
              f"{row['trim_db']:>8.2f} {row['delay_ms']:>9.4f}  {row['polarity']}"
              for driver, row in report['drivers'].items()]
    lines += [f"  Protection capacitor {capacitor['capacitance_uf']:.2f} uF for {capacitor['corner_hz']:g} Hz, nearest E12 "
              f"value {capacitor['nearest_e12_uf']:g} uF ({capacitor['nearest_e12_corner_hz']:.0f} Hz)",
              f"    At the crossover it costs {capacitor['loss_at_crossover_db']:.2f} dB and leads by "
              f"{capacitor['phase_lead_at_crossover_deg']:.1f} degrees",
              f"  Limiter {inputs['limiter_db']:g} dBFS",
              f"  DSP linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              'Flags: ' + ', '.join(report['flags']),
              *(f"WARN {item['flag']}: {item['message']}" for item in report['warnings']), report['safety_note']]
    return '\n'.join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise BiampConversionError(f'arguments: {message}', 'usage')


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.active_biamp_conversion_engine', allow_abbrev=False,
                     description='Passive to active bi-amp conversion of a 2-way speaker. Read-only.',
                     epilog='Exit status: 0 not refused, 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', help=f'a preset (default: {DEFAULT_PRESET})')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print only the CamillaDSP configuration; with --json, add it to the report')
    fields = parser.add_argument_group('fields', 'Each replaces the value of the preset.')
    for name in FIELDS:
        option = '--' + name.replace('_', '-')
        if name == 'allow_positive_driver_boost':
            fields.add_argument(option, action='store_true', default=None, help='always refused')
        elif name == 'crossover_slope':
            fields.add_argument(option, metavar='NAME', help=', '.join(TOPOLOGIES))
        else:
            help_text = ('{:g} to {:g} {}'.format(*LIMITS[name]) if name in LIMITS else
                         f'above 0 {POSITIVE[name]}' if name in POSITIVE else
                         ', '.join(map(str, SAMPLE_RATES)) if name == 'sample_rate_hz' else
                         'cm the tweeter is behind the woofer; negative: in front of it')
            fields.add_argument(option, type=float, metavar='VALUE', help=help_text)
    return parser


def _run(argv):
    """The text to print."""
    args = _parser().parse_args(argv)
    if args.list_presets:
        rows = list_presets()
        return (json.dumps({'schema_version': SCHEMA_VERSION, 'presets': rows}, indent=2) if args.json else
                '\n'.join(f"{row['name']:<41} {row['description']}" for row in rows))
    name = DEFAULT_PRESET if args.preset is None else args.preset
    given = {field: getattr(args, field) for field in FIELDS if getattr(args, field) is not None}
    report = analyze(preset_values(name) | given, include_yaml=args.emit_yaml)
    name += ' (changed)' if given else ''
    if args.json:
        return json.dumps(_rounded({'name': name, **report}), indent=2, allow_nan=False)
    return report['yaml'].rstrip('\n') if args.emit_yaml else format_report(name, report)


def main(argv=None):
    """0 is a conversion that is not refused, 2 refused or invalid."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        try:
            print(_run(argv))
            code = 0
        except BiampConversionError as error:
            if '--json' in argv:
                print(json.dumps(error_payload(error), indent=2))
            print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
            code = 2
        sys.stdout.flush()
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    return code


if __name__ == '__main__':
    sys.exit(main())
