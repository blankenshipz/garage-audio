#!/usr/bin/env python3
"""Gain Chain Audit: does the DAC fit the amplifier, and does the configured limiter protect the speaker?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. The numbers are
those of garage_audio.gain_staging and garage_audio.limiter_advisor, each checked by the audit function of its module.

  python3 examples/gain-staging/audit_gain_chain.py
  python3 examples/gain-staging/audit_gain_chain.py --preset balanced-pro-2.1 --limiter-dbfs -6 --json

Presets, which are examples and not your system; replace their values with your own by the options:

* consumer-rca-bookshelf (default): PASS. A 2 Vrms RCA output into a 50 W amplifier with passive bookshelf speakers.
* balanced-pro-2.1: PASS. A 4 Vrms balanced output with a 10 dB pad, a PA amplifier, PA speakers and a sealed subwoofer.
* active-studio-monitors: WARN. A +16 dBu interface into monitors with their input trim at -10 dB, which is still
  0.86 dB too much. The limiter holds it below clipping.
* overdriven-clip-risk: FAIL. What not to do: +16 dBu into a sensitive 0.775 Vrms input, with the limiter at -0.1 dBFS.

The model. The DAC level at the amplifier is that of 0 dBFS minus the analog pad; the limiter is designed for that
level. The amplifier clips at its input sensitivity times its gain. The digital trim comes before the limiter and is
not protection: it lowers the overdrive, but not the limiter ceiling that is needed. All channels share the DAC, the
pad, the amplifier values and the limiter, so the driver with the lowest ceiling decides. The hiss is that of the main
speaker.

FAIL if
* the DAC overdrives the amplifier input by more than 6 dB;
* the configured limiter is outside -12 to -0.1 dBFS, which is what the audio worker accepts (both ends are allowed);
* the configured limiter is above the ceiling that was designed for a driver;
* a designed ceiling is below -12 dBFS, so that no accepted limiter setting protects the driver;
* an advisor fails its own audit. Overdrive of at most 6 dB is not counted here, although the audit refuses it.
WARN if the DAC overdrives the input by up to 6 dB, stays more than 6 dB below it, the hiss is moderate or audible, or
an advisor has a warning. Otherwise PASS. The worst status decides.

A limiter above 0 dBFS would be a boost and not a limiter: that is an invalid option, not a FAIL.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid or unfitting option, with one line on stderr.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import gain_staging as gain  # noqa: E402
from garage_audio import limiter_advisor as limiter  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
SEVERE_OVERDRIVE_DB = 6.0
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = limiter.WORKER_MIN_LIMITER_DB, limiter.NEAR_FULL_SCALE_DB
ADVISOR_ERRORS = (gain.GainStagingError, limiter.LimiterAdvisorError)
DEFAULT_PRESET = 'consumer-rca-bookshelf'

# Preset: what it is, and its values by the name of the option. The driver presets are those of the limiter advisor.
PRESETS = {
    'balanced-pro-2.1': ('Balanced 4 Vrms output, 10 dB pad, PA amplifier, 10 inch PA speakers, sealed subwoofer', {
        'dac_preset': 'balanced_pro_4dbu', 'analog_pad_db': -10.0, 'digital_trim_db': 0.0, 'limiter_dbfs': -4.0,
        'amp_sensitivity_vrms': 1.4, 'amp_gain_db': 29.0, 'driver_preset': 'garage_pa_10', 'subsonic_hpf_hz': 45.0,
        'distance_m': 4.0, 'sub_driver_preset': 'sealed_sub_12'}),
    'consumer-rca-bookshelf': ('Consumer 2 Vrms RCA output, 50 W stereo amplifier, passive bookshelf speakers', {
        'dac_preset': 'consumer_2vrms', 'analog_pad_db': 0.0, 'digital_trim_db': 0.0, 'limiter_dbfs': -3.0,
        'amp_sensitivity_vrms': 2.0, 'amp_gain_db': 20.0, 'driver_preset': 'bookshelf_6in', 'subsonic_hpf_hz': 40.0,
        'distance_m': 2.5}),
    'active-studio-monitors': ('Studio interface, +16 dBu, into active 8 inch monitors, input trim at -10 dB', {
        'dac_preset': 'studio_interface_16dbu', 'analog_pad_db': -10.0, 'digital_trim_db': 0.0, 'limiter_dbfs': -4.0,
        'amp_sensitivity_vrms': 1.4, 'amp_gain_db': 26.0, 'driver_preset': 'studio_monitor_8in',
        'subsonic_hpf_hz': 35.0, 'distance_m': 1.2}),
    'overdriven-clip-risk': ('UNSAFE example: +16 dBu into a sensitive amplifier input, without a pad', {
        'dac_preset': 'studio_interface_16dbu', 'analog_pad_db': 0.0, 'digital_trim_db': 0.0, 'limiter_dbfs': -0.1,
        'amp_sensitivity_vrms': 0.775, 'amp_gain_db': 32.0, 'driver_preset': 'bookshelf_6in', 'subsonic_hpf_hz': 40.0,
        'distance_m': 2.5})}

# Which argument of an advisor function an option is.
GAIN_FIELDS = {
    'dac_preset': 'dac_preset', 'dac_vrms': 'dac_max_vrms', 'dac_dynamic_range_db': 'dac_dynamic_range_db',
    'digital_trim_db': 'digital_trim_db', 'limiter_dbfs': 'limiter_ceiling_db', 'analog_pad_db': 'analog_pad_db',
    'amp_sensitivity_vrms': 'amp_input_sensitivity_vrms', 'amp_gain_db': 'amp_gain_db',
    'speaker_sensitivity_db': 'speaker_sensitivity_db_1w1m', 'speaker_impedance_ohm': 'speaker_impedance_ohm',
    'distance_m': 'distance_m'}
SHARED_FIELDS = {'amp_gain_db': 'amp_gain_db', 'safety_margin_db': 'safety_margin_db'}
SPEAKER_FIELDS = {
    **SHARED_FIELDS, 'driver_preset': 'driver_preset', 'driver_type': 'driver_type', 'speaker_rms_w': 'rms_power_w',
    'speaker_impedance_ohm': 'impedance_ohms', 'speaker_sensitivity_db': 'sensitivity_db', 'enclosure': 'enclosure',
    'port_tuning_hz': 'ported_tuning_hz', 'subsonic_hpf_hz': 'subsonic_hpf_hz', 'tweeter_hpf_hz': 'tweeter_hpf_hz',
    'crest_factor_db': 'crest_factor_db'}
SUB_FIELDS = {**SHARED_FIELDS, 'sub_driver_preset': 'driver_preset', 'sub_rms_w': 'rms_power_w',
              'sub_impedance_ohm': 'impedance_ohms'}
DRIVER_FIELDS = {'speaker': SPEAKER_FIELDS, 'subwoofer': SUB_FIELDS}
# Both advisors take these, but the limiter advisor in a narrower range: that one is named from the start.
NARROW_RANGES = {'amp_gain_db': limiter.AMP_GAIN_DB, 'speaker_impedance_ohm': limiter.IMPEDANCE_OHMS,
                 'speaker_sensitivity_db': limiter.SENSITIVITY_DB}


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisors check the range."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text!r}')
    return value


NUMBER = {'type': finite, 'metavar': 'N'}
OPTIONS = {
    'DAC and limiter': {
        'dac_preset': ({'choices': tuple(gain.DAC_PRESETS)}, 'class of the DAC'),
        'dac_vrms': (NUMBER, 'full-scale (0 dBFS) output of the DAC in Vrms; wins over the DAC class'),
        'dac_dynamic_range_db': (NUMBER, 'dynamic range of the DAC, for the hiss'),
        'digital_trim_db': (NUMBER, 'digital trim before the limiter, at most 0'),
        'limiter_dbfs': (NUMBER, 'configured CamillaDSP limiter ceiling; -12 to -0.1 can pass'),
        'analog_pad_db': (NUMBER, 'attenuation between the DAC and the amplifier, at most 0')},
    'amplifier': {
        'amp_sensitivity_vrms': (NUMBER, 'input for the rated output of the amplifier'),
        'amp_gain_db': (NUMBER, 'voltage gain of the amplifier, 0 to 60')},
    'speaker': {
        'driver_preset': ({'choices': tuple(limiter.DRIVER_PRESETS)}, 'class of the driver'),
        'driver_type': ({'choices': limiter.DRIVER_TYPES}, 'a tweeter also needs --tweeter-hpf-hz'),
        'speaker_rms_w': (NUMBER, 'continuous RMS rating'),
        'speaker_impedance_ohm': (NUMBER, 'nominal impedance, 2 to 32'),
        'speaker_sensitivity_db': (NUMBER, 'dB SPL at 1 W and 1 m'),
        'enclosure': ({'choices': limiter.ENCLOSURES}, 'ported also needs --port-tuning-hz, unless the driver has it'),
        'port_tuning_hz': (NUMBER, 'tuning of a ported enclosure'),
        'subsonic_hpf_hz': (NUMBER, 'subsonic high-pass that is in use'),
        'tweeter_hpf_hz': (NUMBER, 'high-pass of a tweeter, at least 800'),
        'crest_factor_db': (NUMBER, 'peak rating over the RMS rating, by default typical for the type'),
        'safety_margin_db': (NUMBER, 'below every limit, also of the subwoofer (default: 2)'),
        'distance_m': (NUMBER, 'from the speaker to the listener')},
    'subwoofer, for a preset that has one': {
        'sub_rms_w': (NUMBER, 'continuous RMS rating'),
        'sub_impedance_ohm': (NUMBER, 'nominal impedance, 2 to 32')}}


class InputError(ValueError):
    """An option that cannot be used here."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def flag(name):
    return '--' + name.replace('_', '-')


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset PRESET] [options]    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Exit status: 0 PASS or WARN, 1 FAIL, '
                           '2 invalid or unfitting option.')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the system to start from (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--json', action='store_true', help='print JSON instead of text')
    for title, options in OPTIONS.items():
        group = parser.add_argument_group(title)
        for name, (arguments, text) in options.items():
            # Without a default, only the options that were given are in the result.
            group.add_argument(flag(name), default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def merge(preset, overrides):
    """The values of a preset with the options that were given."""
    values = dict(PRESETS[preset][1])
    for name, (low, high) in NARROW_RANGES.items():
        if name in overrides and not low <= overrides[name] <= high:
            raise InputError(f'{flag(name)}: must be a number from {low:g} to {high:g}')
    if 'sub_driver_preset' not in values:
        for name in ('sub_rms_w', 'sub_impedance_ohm'):
            if name in overrides:
                raise InputError(f'{flag(name)}: the preset {preset} has no subwoofer')
    # The subsonic high-pass of a preset belongs to its box. For another one, the advisor works out its own.
    box = limiter.DRIVER_PRESETS[values['driver_preset']]
    before = {'driver_preset': values['driver_preset'], 'enclosure': box['enclosure'],
              'port_tuning_hz': box['ported_tuning_hz']}
    if overrides.get('driver_type') == 'tweeter' \
            or any(overrides.get(name, value) != value for name, value in before.items()):
        del values['subsonic_hpf_hz']
    # A stated level replaces the class of the preset, whose dynamic range still stands.
    values.update(overrides)
    driver = limiter.DRIVER_PRESETS[values['driver_preset']]
    values.setdefault('speaker_impedance_ohm', driver['impedance_ohms'])
    values.setdefault('speaker_sensitivity_db', driver['sensitivity_db'])
    return values


def arguments_of(fields, values):
    return {field: values[name] for name, field in fields.items() if name in values}


def call(function, fields, arguments):
    """Call an advisor. Its refusal names the option instead of the argument."""
    try:
        return function(**arguments)
    except ADVISOR_ERRORS as error:
        names = {field: flag(name) for name, field in fields.items()}
        raise InputError(re.sub(r'\A\w+(?=:)', lambda found: names.get(found[0], found[0]), str(error))) from None


# ---- judgement -----------------------------------------------------------------------------------
def worst(statuses):
    """The worst status. Nothing to judge is a FAIL."""
    return max(statuses, key=STATUSES.index, default='FAIL')


def design(values, analysis):
    """{driver: limiter plan}, for the level that arrives at the amplifier."""
    padded = analysis['inputs']['dac_max_vrms'] * 10 ** (values['analog_pad_db'] / 20)
    if padded < gain.VOLTAGE_VRMS[0]:
        raise InputError(f'--analog-pad-db: leaves less than {gain.VOLTAGE_VRMS[0]:g} Vrms of the DAC')
    rated = values['amp_sensitivity_vrms'] * 10 ** (values['amp_gain_db'] / 20)
    low, high = limiter.AMP_VRMS
    if not low <= rated <= high:
        raise InputError(f'--amp-sensitivity-vrms and --amp-gain-db: together they give an amplifier output of '
                         f'{rated:.4g} Vrms; it must be from {low:g} to {high:g}')
    drivers = ['speaker', *(['subwoofer'] if 'sub_driver_preset' in values else [])]
    return {name: call(limiter.design_limiter_plan, DRIVER_FIELDS[name], {
        **arguments_of(DRIVER_FIELDS[name], values), 'dac_max_vrms': padded, 'amp_max_vrms': rated})
        for name in drivers}


def judge_gain(analysis, audit):
    """Findings (status, check, message) of the gain staging."""
    amp, noise = analysis['amp_interface'], analysis['noise_floor']
    over = amp['overdrive_db']
    if amp['clips_amp_before_0dbfs']:
        severe = over > SEVERE_OVERDRIVE_DB
        yield ('FAIL' if severe else 'WARN', 'overdrive',
               f"The DAC overdrives the amplifier input by {over:.2f} dB, "
               f"{'more than' if severe else 'within'} the {SEVERE_OVERDRIVE_DB:g} dB that count as mild.")
    elif amp['under_drives_amp']:
        yield ('WARN', 'overdrive',
               f'The DAC stays {-over:.2f} dB below full power, more than {-gain.UNDER_DRIVE_DB:g} dB.')
    else:
        yield 'PASS', 'overdrive', f'The DAC stays {abs(over):.2f} dB below clipping of the amplifier input.'
    yield ('WARN' if noise['hiss_risk'] in ('moderate', 'audible') else 'PASS', 'hiss',
           f"The DAC noise is {noise['idle_spl_listening_db']:.1f} dB SPL at the listener: {noise['hiss_risk']}.")
    # Overdrive is judged above, by its size; the audit refuses any.
    failed = [check['name'] for check in audit['checks'] if not check['ok'] and check['name'] != 'amp_clipping']
    if failed:
        yield 'FAIL', 'gain_staging_audit', f"The audit fails: {', '.join(failed)}."
    elif not audit['ok']:
        yield 'WARN', 'gain_staging_audit', 'The audit refuses the overdrive of the amplifier input, and nothing else.'
    else:
        yield 'PASS', 'gain_staging_audit', 'The audit passes.'


def judge_limiter(configured, plans, audits):
    """Findings (status, check, message) of the configured limiter and the designs."""
    inside = LIMITER_MIN_DBFS <= configured <= LIMITER_MAX_DBFS
    yield ('PASS' if inside else 'FAIL', 'limiter_bounds',
           f"The configured limiter of {configured:g} dBFS is {'within' if inside else 'outside'} "
           f'{LIMITER_MIN_DBFS:g} to {LIMITER_MAX_DBFS:g} dBFS.')
    for name, plan in plans.items():
        ceiling, reason = plan['limiter']['clip_limit'], plan['limiter']['binding_limit']
        safe = configured <= ceiling
        yield ('PASS' if safe else 'FAIL', f'{name}_limiter',
               f"The configured limiter of {configured:g} dBFS is {'not ' if safe else ''}above the designed "
               f'ceiling of {ceiling:.2f} dBFS ({reason}).')
        if ceiling < LIMITER_MIN_DBFS:
            yield ('FAIL', f'{name}_design', f'The designed ceiling of {ceiling:.2f} dBFS is below the '
                                             f'{LIMITER_MIN_DBFS:g} dBFS that the audio worker accepts.')
        audit = audits[name]
        yield ('PASS' if audit['ok'] else 'FAIL', f'{name}_audit',
               'The audit of the design passes.' if audit['ok'] else
               f"The audit of the design fails: {' '.join(audit['violations'])}")


def advice(configured, analysis, plans):
    """What to do, the limiter first."""
    lowest = min(plan['limiter']['clip_limit'] for plan in plans.values())
    highest, steps = min(lowest, LIMITER_MAX_DBFS), []
    if lowest < LIMITER_MIN_DBFS:
        steps.append(f'Lower the level after the limiter by at least {LIMITER_MIN_DBFS - lowest:.2f} dB, with an '
                     'analog pad or less amplifier gain, and audit again: no accepted limiter setting is low '
                     'enough now.')
    elif configured > highest:
        steps.append(f'Set the CamillaDSP limiter to {highest:.2f} dBFS or less. Where another step names a higher '
                     'ceiling, this one counts.')
    elif configured < LIMITER_MIN_DBFS:
        steps.append(f'Set the CamillaDSP limiter from {LIMITER_MIN_DBFS:g} to {highest:.2f} dBFS.')
    if analysis['recommendations']['recommended_limiter_ceiling_db'] < LIMITER_MIN_DBFS \
            and analysis['amp_interface']['clips_amp_before_0dbfs']:
        steps.append(f'Use the analog pad and not the digital trim: the limiter that goes with that trim is below '
                     f'{LIMITER_MIN_DBFS:g} dBFS, which the audio worker does not accept.')
    given = [*analysis['recommendations']['remediation_steps'],
             *(step for plan in plans.values() for step in plan['recommendations'])]
    return list(dict.fromkeys([*steps, *(step for step in given if step != 'No change is needed.')]))


def audit_chain(preset, overrides):
    """The whole report, ready for JSON."""
    values = merge(preset, overrides)
    analysis = call(gain.analyze_gain_staging, GAIN_FIELDS, arguments_of(GAIN_FIELDS, values))
    plans = design(values, analysis)
    gain_audit = gain.audit_gain_staging_plan(analysis)
    audits = {name: limiter.audit_limiter_plan(plan) for name, plan in plans.items()}
    warnings = [('gain_staging', text) for text in analysis['warnings']]
    warnings += [(name, text) for name, plan in plans.items() for text in plan['warnings']]
    findings = [*judge_gain(analysis, gain_audit), *judge_limiter(values['limiter_dbfs'], plans, audits),
                *(('WARN', f'{source}_advisor', text) for source, text in warnings)]
    verdict = worst([status for status, _, _ in findings])
    # The values that the drivers have after their preset was filled in.
    values['speaker_rms_w'] = plans['speaker']['parameters']['rms_power_w']
    values['driver_type'], values['enclosure'] = (plans['speaker'][key] for key in ('driver_type', 'enclosure'))
    values['dac_vrms'] = analysis['inputs']['dac_max_vrms']
    if 'subwoofer' in plans:
        values['sub_rms_w'] = plans['subwoofer']['parameters']['rms_power_w']
        values['sub_impedance_ohm'] = plans['subwoofer']['parameters']['impedance_ohms']
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'description': PRESETS[preset][0], 'applied': False,
            'verdict': verdict, 'exit_code': 1 if verdict == 'FAIL' else 0, 'overrides': overrides, 'inputs': values,
            'gain_staging': analysis, 'limiter': plans, 'audits': {'gain_staging': gain_audit, **audits},
            'findings': [dict(zip(('status', 'check', 'message'), finding)) for finding in findings],
            'recommendations': advice(values['limiter_dbfs'], analysis, plans)}


# ---- text ----------------------------------------------------------------------------------------
def level(volts):
    return f'{volts:.3f} Vrms ({gain.vrms_to_dbu(volts):+.2f} dBu)'


def rows(report):
    """[(label, text)] of the key figures."""
    values, analysis = report['inputs'], report['gain_staging']
    amp, noise = analysis['amp_interface'], analysis['noise_floor']
    over = amp['overdrive_db']
    if amp['clips_amp_before_0dbfs']:
        drive = f"{over:+.2f} dB, clips from {amp['digital_clip_point_dbfs']:.2f} dBFS up"
    else:
        drive = f"{over:+.2f} dB, no clipping" + (', under-driven' if amp['under_drives_amp'] else '')
    yield 'DAC at 0 dBFS', level(analysis['dac_output']['peak_0dbfs_vrms'])
    yield 'At the amplifier', (f"{level(analysis['dac_output']['post_trim_vrms'])}, digital trim "
                               f"{values['digital_trim_db']:g} dB, analog pad {values['analog_pad_db']:g} dB")
    yield 'Amplifier input', (f"{level(amp['amp_input_sensitivity_vrms'])} for full power, gain "
                              f"{values['amp_gain_db']:g} dB")
    yield 'Overdrive', drive
    yield 'Hiss', f"{noise['idle_spl_listening_db']:.1f} dB SPL at {values['distance_m']:g} m, {noise['hiss_risk']}"
    for name, plan in report['limiter'].items():
        given, ceilings = plan['parameters'], plan['limiter']
        yield name.capitalize(), (f"{plan['driver_type']}, {plan['enclosure']}, {given['rms_power_w']:g} W RMS into "
                                  f"{given['impedance_ohms']:g} ohm")
        yield '  designed ceiling', (f"{ceilings['clip_limit']:.2f} dBFS ({ceilings['binding_limit']}); thermal "
                                     f"{ceilings['rms_ceiling_dbfs']:.2f}, peak {ceilings['peak_ceiling_dbfs']:.2f}, "
                                     f"amplifier {ceilings['amp_ceiling_dbfs']:.2f}")
        if plan['filters']:
            yield '  high-pass', ', '.join(f"{entry['name']} {entry['freq_hz']:g} Hz" for entry in plan['filters'])
    yield 'Configured limiter', f"{values['limiter_dbfs']:g} dBFS"


def as_text(report):
    checks = [item for item in report['findings'] if not item['check'].endswith('_advisor')]
    warnings = [item['message'] for item in report['findings'] if item['check'].endswith('_advisor')]
    lines = [f"Gain Chain Audit: {report['preset']}", report['description'], '',
             *(f'  {label:<20}{text}' for label, text in rows(report)), '', 'Checks:',
             *(f"  [{item['status']}] {item['check']}: {item['message']}" for item in checks)]
    for title, texts in ('Warnings', warnings), ('Recommendations', report['recommendations']):
        if texts:
            lines += ['', f'{title}:', *(f'  - {text}' for text in dict.fromkeys(texts))]
    return '\n'.join([*lines, '', f"Verdict: {report['verdict']}", 'Nothing was played, written or applied.'])


def preset_list(as_json):
    if as_json:
        return json.dumps({'default': DEFAULT_PRESET, 'presets': {name: item[0] for name, item in PRESETS.items()}},
                          indent=2)
    return '\n'.join(f"{name:<24}{text}{' (default)' if name == DEFAULT_PRESET else ''}"
                     for name, (text, _) in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, as_json, listing = (overrides.pop(name) for name in ('preset', 'json', 'list_presets'))
    if listing:
        print(preset_list(as_json))
        return 0
    try:
        report = audit_chain(preset, overrides)
    except InputError as error:
        parser.error(str(error))            # exits with 2
    print(json.dumps(report, indent=2, allow_nan=False) if as_json else as_text(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
