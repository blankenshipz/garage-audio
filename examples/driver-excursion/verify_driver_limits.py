#!/usr/bin/env python3
"""Driver Limits Verifier: cone excursion, port noise and voice-coil heat of one woofer or subwoofer at one level.

Read-only and standard library only: no network, no audio device, no file writes, and nothing is applied. The verdict
is that of garage_audio.driver_excursion_advisor.audit_driver_stress. It judges stated values and measures nothing.

  python3 examples/driver-excursion/verify_driver_limits.py
  python3 examples/driver-excursion/verify_driver_limits.py --preset ported-unloaded-no-hpf-fail --frequency 25
  python3 examples/driver-excursion/verify_driver_limits.py --preset undersized-port-chuff-fail --port-count 4 --json
  python3 examples/driver-excursion/verify_driver_limits.py --nominal-diameter 10 --xmax 9 --xmech 15 --spl 95

Presets, which are made-up examples and not products; replace their values with your own by the options:

* sealed-12in-garage-sub (default): PASS. A sealed 12 inch subwoofer at 98 dB down to 30 Hz.
* ported-15in-protected: PASS. A ported 15 inch subwoofer tuned to 28 Hz at 102 dB. A high-pass keeps everything below
  25 Hz away from it, and its 125 mm port is large enough.
* ported-unloaded-no-hpf-fail: FAIL. The same cabinet without the high-pass, with 15 Hz at the same level. That is far
  below 0.8 times the tuning: the cone goes beyond Xmax and Xmech, and the port is overloaded too.
* undersized-port-chuff-fail: FAIL. The protected cabinet with a 70 mm port. Only the port velocity fails.
* long-session-thermal-warn: WARN. The sealed subwoofer for hours at 90 % of its rated power in a garage of 35 C.

Options that replace a value of the preset:

  --enclosure {sealed,ported}        --sd-cm2 N            --fb N             --power N
  --loading {half_space,free_field}  --nominal-diameter N  --port-area N      --rated-power N
  --spl N                            --xmax N              --port-diameter N  --ambient N
  --frequency N                      --xmech N             --port-count N     --coil-rise N
  --coil {copper,aluminum}

--sd-cm2 and --nominal-diameter replace each other, and so do --port-area and --port-diameter with --port-count. With
--enclosure sealed the tuning and the port of the preset are dropped. --frequency is the lowest frequency that is
played at the level of --spl; with a high-pass, that is about the frequency of the filter.

Other options: --preset NAME, --advisor-preset NAME (start from a preset of the advisor), --list-presets, --json,
--help.

The status is the verdict of the audit. It becomes a FAIL if a cross-check disagrees. The cross-checks call the other
functions of the advisor directly and compare their figures with those of the audit. They show that this script passes
the values on correctly, not that the model fits a real driver.

Exit status: 0 for PASS or WARN, and for --help and --list-presets; 1 for FAIL; 2 for an invalid option or value, with
one line on stderr.
Advisor: docs/driver-excursion-advisor.md
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import driver_excursion_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}    # any other verdict is a FAIL
DEFAULT_PRESET = 'sealed-12in-garage-sub'

SEALED_12IN = {'enclosure': 'sealed', 'sd_cm2': 480.0, 'xmax_mm': 14.0, 'xmech_mm': 22.0, 'target_spl_db': 98.0,
               'frequency_hz': 30.0, 'continuous_power_w': 60.0, 'rated_power_w': 300.0}
PORTED_15IN = {'enclosure': 'ported', 'sd_cm2': 830.0, 'xmax_mm': 14.0, 'xmech_mm': 22.0, 'target_spl_db': 102.0,
               'frequency_hz': 25.0, 'fb_hz': 28.0, 'port_diameter_mm': 125.0, 'port_count': 1,
               'continuous_power_w': 120.0, 'rated_power_w': 400.0}
# Preset: what it is, the expected status, and its values for audit_driver_stress.
PRESETS = {
    'sealed-12in-garage-sub': {
        'about': 'sealed 12 inch subwoofer at 98 dB down to 30 Hz',
        'expected': 'PASS', 'values': SEALED_12IN},
    'ported-15in-protected': {
        'about': 'ported 15 inch subwoofer tuned to 28 Hz, with a high-pass that keeps it above 25 Hz',
        'expected': 'PASS', 'values': PORTED_15IN},
    'ported-unloaded-no-hpf-fail': {
        'about': 'BROKEN example: the same ported cabinet without a high-pass, at 15 Hz, far below its tuning',
        'expected': 'FAIL', 'values': {**PORTED_15IN, 'frequency_hz': 15.0}},
    'undersized-port-chuff-fail': {
        'about': 'BROKEN example: the protected ported cabinet with a port of only 70 mm',
        'expected': 'FAIL', 'values': {**PORTED_15IN, 'port_diameter_mm': 70.0}},
    'long-session-thermal-warn': {
        'about': 'the sealed subwoofer for hours at 90 % of its rated power in a garage of 35 C',
        'expected': 'WARN', 'values': {**SEALED_12IN, 'target_spl_db': 104.0, 'frequency_hz': 40.0,
                                       'continuous_power_w': 270.0, 'ambient_c': 35.0}},
}

THRESHOLDS = {
    'xmax_warn_pct': advisor.XMAX_WARN_PCT, 'excursion_fail_pct': advisor.EXCURSION_FAIL_PCT,
    'port_warn_mps': advisor.PORT_WARN_MPS, 'port_fail_mps': advisor.PORT_FAIL_MPS,
    'port_warn_mach': advisor.PORT_WARN_MACH, 'port_fail_mach': advisor.PORT_FAIL_MACH,
    'subsonic_factor': advisor.SUBSONIC_FACTOR, 'compression_warn_db': advisor.COMPRESSION_WARN_DB,
    'power_warn_pct': advisor.POWER_WARN_PCT, 'power_fail_pct': advisor.POWER_FAIL_PCT,
    'coil_fail_c': advisor.COIL_FAIL_C, 'limiter_range_dbfs': list(advisor.LIMITER_DBFS)}

VALUES_NOTE = ('The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax '
               'and Xmech are one-way.')
HIGHPASS_NOTE = ('The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the '
                 'lowest one at the target level.')
UNLOADED_NOTE = ('Far below the tuning the port no longer holds the cone, and the excursion is that of a closed box. '
                 'The real one is higher than stated.')
POWER_AFFECTING_OVERRIDES = frozenset({
    'target_spl_db', 'frequency_hz', 'sd_cm2', 'nominal_diameter_in', 'enclosure', 'loading',
})
STALE_POWER_NOTE = ('The level, frequency, enclosure or driver was overridden without --power, so the thermal checks '
                    'still use the continuous power of the preset rather than the power needed for the new settings.')
CROSS_CHECK_NOTE = ('The cross-checks compare the advisor with itself. They show that the values were passed on '
                    'correctly, not that the model fits a real driver.')

# The audit rounds its figures to 6 digits and its levels to 0.1 dB.
REL_TOLERANCE, ABS_TOLERANCE, LIMITER_TOLERANCE_DB = 1e-9, 1e-6, 0.051


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisor checks the range."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
    return value


def whole(text):
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be a whole number, not {text[:40]!r}') from None


NUMBER = {'type': finite, 'metavar': 'N'}

# Parameter of the advisor: (option, arguments for argparse, help).
OPTIONS = {
    'enclosure': ('--enclosure', {'choices': advisor.ENCLOSURES}, 'kind of cabinet'),
    'sd_cm2': ('--sd-cm2', NUMBER, 'cone area Sd in cm^2'),
    'nominal_diameter_in': ('--nominal-diameter', NUMBER, 'nominal driver diameter in inch, instead of --sd-cm2'),
    'xmax_mm': ('--xmax', NUMBER, 'one-way linear excursion in mm'),
    'xmech_mm': ('--xmech', NUMBER, 'one-way mechanical limit in mm'),
    'target_spl_db': ('--spl', NUMBER, 'target level in dB at 1 m'),
    'frequency_hz': ('--frequency', NUMBER, 'lowest frequency at that level in Hz'),
    'loading': ('--loading', {'choices': advisor.LOADINGS}, f'(default: {advisor.DEFAULT_LOADING})'),
    'fb_hz': ('--fb', NUMBER, 'port tuning in Hz; ported only'),
    'port_area_cm2': ('--port-area', NUMBER, 'total port area in cm^2; ported only'),
    'port_diameter_mm': ('--port-diameter', NUMBER, 'port diameter in mm, instead of --port-area'),
    'port_count': ('--port-count', {'type': whole, 'metavar': 'N'},
                   f'number of equal ports, 1 to {advisor.MAX_PORTS}'),
    'continuous_power_w': ('--power', NUMBER, 'continuous power in W that the level needs'),
    'rated_power_w': ('--rated-power', NUMBER, 'thermal (RMS or AES) rating of the driver in W'),
    'ambient_c': ('--ambient', NUMBER, f'garage temperature in C (default: {advisor.DEFAULT_AMBIENT_C:g})'),
    'rated_coil_rise_c': ('--coil-rise', NUMBER, 'coil temperature rise in C at the rated power (default: '
                                                 f'{advisor.DEFAULT_COIL_RISE_C:g})'),
    'coil_material': ('--coil', {'choices': tuple(advisor.COIL_ALPHAS)}, f'(default: {advisor.DEFAULT_COIL})')}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def build_parser():
    listed = '\n'.join(f"  {name} ({preset['expected']}{', default' if name == DEFAULT_PRESET else ''})\n"
                       f"      {preset['about']}" for name, preset in PRESETS.items())
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME | --advisor-preset NAME] [options] | --list-presets    (see --help)',
                    formatter_class=argparse.RawDescriptionHelpFormatter,
                    epilog=f'presets:\n{listed}\n\nRead-only: nothing is played, written or applied.\n'
                           'Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid option or value.')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME', help='one of the presets below')
    start.add_argument('--advisor-preset', choices=tuple(advisor.PRESETS), metavar='NAME',
                       help=f"or one of the advisor: {', '.join(advisor.PRESETS)}")
    start.add_argument('--list-presets', action='store_true', help='list the presets with their expected status')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text')
    group = parser.add_argument_group('values that replace those of the preset')
    for field, (option, arguments, text) in OPTIONS.items():
        # Without a default, only the options that were given are in the result.
        group.add_argument(option, dest=field, default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def in_options(message):
    """The message of the advisor with the options instead of its parameter names."""
    fields = '|'.join(field for field in OPTIONS if '_' in field)       # "enclosure" is also a plain word
    return re.sub(rf'\b({fields})\b', lambda found: OPTIONS[found[1]][0], message)


# ---- judgement -----------------------------------------------------------------------------------
def merge(values, overrides):
    """The preset with the overrides. An override also drops its alternatives in the preset, but not other overrides."""
    dropped = set()
    if 'nominal_diameter_in' in overrides:
        dropped.add('sd_cm2')
    if 'sd_cm2' in overrides:
        dropped.add('nominal_diameter_in')
    if 'port_area_cm2' in overrides:
        dropped |= {'port_diameter_mm', 'port_count'}
    if 'port_diameter_mm' in overrides:
        dropped.add('port_area_cm2')
    if overrides.get('enclosure') == 'sealed':
        dropped |= {'fb_hz', 'port_area_cm2', 'port_diameter_mm', 'port_count'}
    return {**{name: value for name, value in values.items() if name not in dropped}, **overrides}


def is_safe_limiter(limiter_dbfs):
    try:
        advisor.assert_limiter(limiter_dbfs)
    except advisor.DriverExcursionAdvisorError:
        return False
    return True


def close(audited, direct):
    return audited is not None and math.isclose(audited, direct, rel_tol=REL_TOLERANCE, abs_tol=ABS_TOLERANCE)


def cross_check(inputs, audit):
    """[{'name', 'agrees', 'audit', 'direct'}]: the audit against direct calls of the functions of the advisor."""
    checks = []

    def compare(name, audited, direct, agrees=None):
        checks.append({'name': name, 'agrees': close(audited, direct) if agrees is None else agrees,
                       'audit': audited, 'direct': direct})

    excursion, thermal, protection = audit['excursion'], audit['thermal'], audit['protection']
    target, frequency, xmax = (inputs[name] for name in ('target_spl_db', 'frequency_hz', 'xmax_mm'))
    loading = inputs.get('loading', advisor.DEFAULT_LOADING)
    ambient = inputs.get('ambient_c', advisor.DEFAULT_AMBIENT_C)
    material = inputs.get('coil_material', advisor.DEFAULT_COIL)

    sd = inputs['sd_cm2'] if 'sd_cm2' in inputs else advisor.piston_area(inputs['nominal_diameter_in'])
    compare('cone_area_cm2', excursion['sd_cm2'], sd)
    x_peak = advisor.excursion_for_spl(target, frequency, sd, loading)
    compare('excursion_mm', excursion['x_peak_mm'], x_peak)
    compare('xmax_limited_spl_db', excursion['xmax_limited_spl_db'],
            advisor.spl_for_excursion(xmax, frequency, sd, loading))
    # The audit rounds its safe levels down to 0.1 dB.
    audited = audit['spl_limits_db']['excursion']
    direct = advisor.spl_for_excursion(advisor.XMAX_WARN_PCT / 100 * xmax, frequency, sd, loading)
    compare('excursion_safe_spl_db', audited, direct, 0 <= direct - audited <= 0.101)

    port = audit['port_velocity']
    compare('port_judged', port is not None, inputs['enclosure'] == 'ported',
            (port is not None) == (inputs['enclosure'] == 'ported'))
    if port is not None:
        fb, diameter = inputs['fb_hz'], inputs.get('port_diameter_mm')
        area = (inputs['port_area_cm2'] if diameter is None else
                advisor.port_area(diameter, inputs.get('port_count', 1)))
        compare('port_area_cm2', port['port_area_cm2'], area)
        # As the audit documents it: below the tuning the port moves Fb / frequency times the air. The velocity is
        # asked for 1 cm^2, because many large ports together can be above the range of the function.
        x_port = x_peak * max(1.0, fb / frequency)
        velocity, sound = advisor.port_air_velocity(x_port, sd, fb, 1.0) / area, advisor.speed_of_sound(ambient)
        compare('port_velocity_mps', port['peak_velocity_mps'], velocity)
        compare('speed_of_sound_mps', port['speed_of_sound_mps'], sound)
        compare('port_mach', port['mach'], velocity / sound)
        wanted = advisor.recommend_port(x_port, sd, fb, ambient, diameter)
        compare('recommended_port', port['recommended_port'], wanted, port['recommended_port'] == wanted)

    coil = advisor.coil_temperature(inputs['continuous_power_w'], inputs['rated_power_w'], ambient,
                                    inputs.get('rated_coil_rise_c', advisor.DEFAULT_COIL_RISE_C))
    compare('coil_temperature_c', thermal['coil_c'], coil)
    compare('resistance_ratio', thermal['resistance_ratio'], advisor.resistance_ratio(coil, material))
    compare('power_compression_db', thermal['compression_db'], advisor.power_compression(coil, material))

    compare('highpass_hz', protection['highpass_hz'],
            advisor.recommend_highpass(x_peak, xmax, frequency, inputs['enclosure'], inputs.get('fb_hz')))
    audited = protection['limiter_dbfs']
    direct = advisor.clamp_limiter(advisor.DEFAULT_LIMITER_DBFS - max(0.0, target - audit['safe_max_spl_db']))
    compare('limiter_dbfs', audited, direct,
            is_safe_limiter(audited) and abs(audited - direct) <= LIMITER_TOLERANCE_DB)

    # Of an empty or unknown list nothing agrees, so that it is a FAIL.
    worst = max((check['status'] for check in audit['checks']), default=None,
                key=lambda status: tuple(STATUS_OF).index(status) if status in STATUS_OF else len(STATUS_OF))
    compare('verdict', audit['status'], worst, audit['status'] == worst and audit['ok'] is (worst != 'fail'))
    return checks


def verify(name, values, about, overrides=None):
    """The whole report, ready for JSON. An invalid value raises a DriverExcursionAdvisorError."""
    overrides = overrides or {}
    inputs = merge(values, overrides)
    audit = advisor.audit_driver_stress(**inputs)
    checks = cross_check(inputs, audit)
    confirmed = all(check['agrees'] for check in checks)
    status = STATUS_OF.get(audit['status'], 'FAIL') if confirmed else 'FAIL'
    ported = inputs['enclosure'] == 'ported'
    unloaded = ported and any(check['name'] == 'tuning' and check['status'] != 'pass' for check in audit['checks'])
    stale_power = bool(POWER_AFFECTING_OVERRIDES & set(overrides)) and 'continuous_power_w' not in overrides
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'preset': name, 'about': about, 'status': status, 'exit_code': 1 if status == 'FAIL' else 0,
            'overrides': overrides, 'inputs': inputs, 'advisor': audit,
            'cross_checks': checks, 'cross_checks_agree': confirmed, 'thresholds': THRESHOLDS,
            'notes': [VALUES_NOTE, HIGHPASS_NOTE, *([UNLOADED_NOTE] if unloaded else []),
                      *([STALE_POWER_NOTE] if stale_power else []), CROSS_CHECK_NOTE],
            'limits': audit['assumptions'], 'safety_note': audit['safety_note']}


# ---- text ----------------------------------------------------------------------------------------
def key_rows(audit):
    excursion, port, thermal, protection = (
        audit[name] for name in ('excursion', 'port_velocity', 'thermal', 'protection'))
    travel = (f"{excursion['x_peak_mm']:.2f} mm one-way, {excursion['xmax_utilization_pct']:.1f} % of Xmax "
              f"({excursion['xmax_mm']:g} mm)")
    if excursion['xmech_mm'] is not None:
        travel += f", {excursion['xmech_utilization_pct']:.1f} % of Xmech ({excursion['xmech_mm']:g} mm)"
    air = 'not applicable (sealed)'
    if port is not None:
        air = (f"{port['peak_velocity_mps']:.1f} m/s, Mach {port['mach']:.3f}, through "
               f"{port['port_area_cm2']:.1f} cm^2 "
               f"(warns from {advisor.PORT_WARN_MPS:g} m/s or Mach {advisor.PORT_WARN_MACH:g}, "
               f"fails from {advisor.PORT_FAIL_MPS:g} m/s or Mach {advisor.PORT_FAIL_MACH:g})")
    return [('Cone excursion', travel), ('Port air velocity', air),
            ('Voice coil', f"{thermal['coil_c']:.0f} C, {thermal['compression_db']:.2f} dB power compression, "
                           f"{thermal['power_utilization_pct']:.1f} % of the rated power"),
            ('Safe maximum SPL', f"{audit['safe_max_spl_db']:.1f} dB at 1 m, limited by {audit['limited_by']}"),
            ('High-pass', f"{protection['highpass_hz']:g} Hz, order {protection['highpass_order']} (recommended)"),
            ('Limiter', f"{protection['limiter_dbfs']:g} dBFS (recommended)"
                        + ('' if protection['limiter_sufficient'] else ', NOT enough alone'))]


def shown(value):
    return f'{value:.4g}' if type(value) is float else str(value)


def cross_check_lines(result):
    checks = result['cross_checks']
    differing = [check for check in checks if not check['agrees']]
    return [f'Cross-checks with direct calls: {len(checks) - len(differing)} of {len(checks)} agree',
            *(f"  [DIFFERS] {check['name']}: audit {shown(check['audit'])}, direct {shown(check['direct'])}"
              for check in differing)]


def as_text(result):
    audit = result['advisor']
    lines = [f"Driver Limits Verifier: {result['preset']}", result['about'], f"Status: {result['status']}", '',
             'Inputs:']
    lines += [f"  {field + ':':<21}{value:g}" if type(value) is float else f"  {field + ':':<21}{value}"
              for field, value in result['inputs'].items()]
    if result['overrides']:
        lines.append(f"  Given by options: {', '.join(result['overrides'])}")
    lines += ['', 'Estimates:', *(f"  {label + ':':<21}{text}" for label, text in key_rows(audit))]
    lines += ['', 'Checks:', *(f"  [{check['status']}] {check['name']}: {check['message']}"
                               for check in audit['checks'])]
    lines += ['', 'Recommendations:', *(f'  - {text}' for text in audit['recommendations'])]
    lines += ['', *cross_check_lines(result)]
    for title, field in (('Assumptions', 'limits'), ('Notes', 'notes')):
        lines += ['', f'{title}:', *(f'  - {text}' for text in result[field])]
    return '\n'.join([*lines, '', f"Safety note: {result['safety_note']}", f"Result: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text({'schema_version': SCHEMA_VERSION, 'presets': [
            {'preset': name, 'about': preset['about'], 'expected_status': preset['expected'],
             'default': name == DEFAULT_PRESET, 'values': preset['values']} for name, preset in PRESETS.items()],
            'advisor_presets': list(advisor.list_presets())})
    lines = [f"{name:<29}{preset['expected']:<6}{preset['about']}{' (default)' if name == DEFAULT_PRESET else ''}"
             for name, preset in PRESETS.items()]
    return '\n'.join([*lines, f"For --advisor-preset: {', '.join(advisor.list_presets())}"])


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, advisor_preset, listing, as_json = (
        overrides.pop(name) for name in ('preset', 'advisor_preset', 'list_presets', 'json'))
    if listing:
        if overrides:
            parser.error(f'{OPTIONS[next(iter(overrides))][0]}: does not apply to --list-presets')
        print(list_presets(as_json))
        return 0
    if advisor_preset:
        name, values = advisor_preset, advisor.list_presets()[advisor_preset]
        about = values.pop('description')
    else:
        name = preset or DEFAULT_PRESET
        values, about = PRESETS[name]['values'], PRESETS[name]['about']
    try:
        result = verify(name, values, about, overrides)
    except advisor.DriverExcursionAdvisorError as error:
        parser.error(in_options(error.message))         # exits with 2
    print(as_json_text(result) if as_json else as_text(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
