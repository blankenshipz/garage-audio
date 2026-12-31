#!/usr/bin/env python3
"""Sweep Readiness Checker: the sweep level, the microphone calibration and the noise, before a measurement sweep.

Read-only and standard library only: no sound is played or recorded, no network, no file writes. The judges are the
advisors garage_audio.sweep_advisor, measurement_qa and noise_floor_advisor. The worst verdict counts.

  python3 examples/measurement-qa/check_sweep_readiness.py
  python3 examples/measurement-qa/check_sweep_readiness.py --preset noisy-hvac-sweep --averages 4
  python3 examples/measurement-qa/check_sweep_readiness.py --calibration-file mic-90deg.txt --cal-orientation 90deg
  python3 examples/measurement-qa/check_sweep_readiness.py --peak-input-dbfs -14 --recorded-noise-floor-dbfs -58 --json

A sweep above -12 dBFS (mode measurement) or -20 dBFS (mode identify) is always a FAIL. No option raises the ceiling.

A value that is not given comes from the preset. If only the sweep level is given, the expected level at the microphone
moves by the same number of dB. A captured sweep is judged only if there are values for it.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid option or value.
Guide: docs/guides/measurement-mic-and-sweep-qa.md
Advisors: docs/sweep-advisor.md, docs/measurement-qa.md and docs/noise-floor-advisor.md
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import measurement_qa as qa, noise_floor_advisor as noise, sweep_advisor as sweep  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}    # any other verdict is a FAIL
SKIPPED = 'SKIPPED'

DEFAULT_PRESET = 'quiet-garage-umik1'
COMMON = {'mode': 'measurement', 'sample_rate': 48000, 'sweep_length_samples': 262144, 'averages': 1,
          'start_hz': 20.0, 'stop_hz': 20000.0}
# One of ambient_dba and noise_preset is the noise. Only the last preset has a recording.
PRESETS = {
    'quiet-garage-umik1': {
        **COMMON, 'about': 'USB microphone of the UMIK-1 kind, pointed at the ceiling with its 90deg file, doors closed',
        'mic': 'usb', 'cal_orientation': '90deg', 'measurement_type': 'room_omni', 'noise_preset': 'idle_garage',
        'sweep_level_dbfs': -18.0, 'expected_spl_at_mic_dba': 78.0},
    'xlr-interface-workshop': {
        **COMMON, 'about': 'XLR microphone of the ECM8000 kind on an audio interface; its generic 0deg file does not suit '
                           'the measurement of a whole room',
        'mic': 'xlr', 'cal_orientation': '0deg', 'measurement_type': 'room_omni', 'ambient_dba': 50.0,
        'sweep_level_dbfs': -15.0, 'expected_spl_at_mic_dba': 80.0, 'averages': 2},
    'noisy-hvac-sweep': {
        **COMMON, 'about': 'a short, quiet sweep while the mini-split air conditioner is running',
        'mic': 'usb', 'cal_orientation': '90deg', 'measurement_type': 'room_omni', 'noise_preset': 'mini_split_hvac',
        'sweep_level_dbfs': -20.0, 'expected_spl_at_mic_dba': 68.0, 'sweep_length_samples': 131072},
    'clipped-unsafe-sweep': {
        **COMMON, 'about': 'a sweep above the ceiling whose recording clipped: a deliberate FAIL',
        'mic': 'xlr', 'cal_orientation': '0deg', 'measurement_type': 'on_axis_speaker', 'ambient_dba': 48.0,
        'sweep_level_dbfs': -6.0, 'expected_spl_at_mic_dba': 92.0, 'peak_input_dbfs': 0.0,
        'recorded_noise_floor_dbfs': -52.0},
}

# Limits: those of the advisors. The expected level is also the listening level of the noise advisor, which is stricter.
SPL_DBA = (max(sweep.SPL_DBA[0], noise.TARGET_DBA[0]), min(sweep.SPL_DBA[1], noise.TARGET_DBA[1]))
AMBIENT_DBA = (max(sweep.SPL_DBA[0], noise.LEVEL_DB[0]), min(sweep.SPL_DBA[1], noise.LEVEL_DB[1]))
MS = (-qa.MAX_MAGNITUDE, qa.MAX_MAGNITUDE)
MAX_FREQUENCY_HZ = max(sweep.SAMPLE_RATES_HZ) / 2

# What a recording can have: option without dashes -> field of audit_sweep_quality.
CAPTURED = {'peak_input_dbfs': 'peak_input_dbfs', 'recorded_noise_floor_dbfs': 'noise_floor_dbfs',
            'loopback_drift_ms': 'loopback_drift_ms', 'timing_jitter_ms': 'timing_jitter_ms', 'thd_pct': 'thd_pct'}
SECTIONS = {'sweep_plan': 'Sweep level and signal-to-noise ratio (sweep_advisor)',
            'calibration': 'Microphone calibration',
            'noise_floor': 'Background noise (noise_floor_advisor)',
            'captured_sweep': 'Captured sweep (measurement_qa)',
            'advisor_audit': 'Audit of the advisor results'}

SYNTHETIC_NOTE = ('The calibration is made up, to show the check. It is not the one of your microphone: give that with '
                  '--calibration-file.')
SAFETY_NOTE = 'Ceilings are not targets. Start quietly, and stop at once if a driver sounds distressed.'
NO_CAPTURE = 'There is no captured sweep. After a test sweep, give --peak-input-dbfs and --recorded-noise-floor-dbfs.'


# ---- status --------------------------------------------------------------------------------------
def to_status(word):
    """PASS, WARN or FAIL for a verdict. An unknown one is a FAIL."""
    return STATUS_OF.get(word, 'FAIL') if isinstance(word, str) else 'FAIL'


def worst(statuses):
    """The worst status. A skipped part does not count. Nothing to judge, or an unknown status, is a FAIL."""
    statuses = [status for status in statuses if status != SKIPPED]
    if not statuses or any(status not in STATUSES for status in statuses):
        return 'FAIL'
    return max(statuses, key=STATUSES.index)


def exit_code(status):
    return 0 if status in ('PASS', 'WARN') else 1


# ---- calibration ---------------------------------------------------------------------------------
_NUMBER = r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?'
_THREE_COLUMNS = re.compile(rf'(\s*{_NUMBER}(?:[ \t]*,[ \t]*|[ \t]+){_NUMBER})(?:[ \t]*,[ \t]*|[ \t]+){_NUMBER}\s*',
                            re.ASCII)


def example_calibration(mic, orientation):
    """The text of a made-up, plausible calibration file with 31 points from 20 Hz to 20 kHz."""
    treble = 2.5 if orientation == '90deg' else 1.0
    lines = [f'"Sens Factor =-1.4dB, {orientation}"' if mic == 'usb' else f'* Example microphone, {orientation}']
    for index in range(31):
        freq = 20 * 10 ** (index / 10)
        lines.append(f'{freq:.3f}\t{treble * (freq / 20000) ** 2 - 0.8 * (20 / freq):.2f}')
    return '\n'.join(lines) + '\n'


def read_calibration(path):
    """The text of a calibration file. ValueError if it cannot be one."""
    option = '--calibration-file'
    try:
        if not Path(path).is_file():        # also keeps a pipe or a device from blocking
            raise ValueError(f'{option}: there is no such regular file')
        with open(path, 'rb') as stream:
            data = stream.read(qa.MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise ValueError(f'{option}: {error.strerror or "cannot be read"}') from None
    if len(data) > qa.MAX_INPUT_BYTES:
        raise ValueError(f'{option}: larger than {qa.MAX_INPUT_BYTES} bytes')
    if b'\0' in data:
        raise ValueError(f'{option}: not a plain text file')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:              # older tools write a degree sign in Latin-1
        return data.decode('latin-1')


def without_phase(text):
    """The text without a third column. measurement_qa allows a phase there, and the sweep advisor does not."""
    return '\n'.join(match[1] if (match := _THREE_COLUMNS.fullmatch(line)) else line for line in text.splitlines())


def judge_calibration(plan, text):
    """(reports, payload of validate_mic_calibration). The file must be what it is said to be, and suit the measurement."""
    use = plan['measurement_type']
    stated = plan['cal_orientation'] or qa.audit_calibration_file(text)['summary']['detected_orientation']
    payload = {'text': without_phase(text), 'measurement_type': use}
    if stated is not None:
        payload['orientation'] = stated
    # Nothing stated anywhere: the audit then warns that the file does not say what it is for.
    expected = stated or sweep.EXPECTED_ORIENTATION[use]
    return {'calibration_file': qa.audit_calibration_file(text, expected_orientation=expected),
            'mic_calibration': sweep.validate_mic_calibration(payload)}, payload


def missing_calibration(mic):
    """The check for no calibration. No advisor judges that, so it is a rule of this script."""
    if mic == 'usb':
        return {'name': 'calibration_present', 'status': 'fail',
                'message': 'There is no calibration file. measure_sweep refuses a usb_calibrated microphone without one.'}
    return {'name': 'calibration_present', 'status': 'warn',
            'message': 'There is no calibration file: the response of the microphone stays in the measurement.'}


# ---- plan ----------------------------------------------------------------------------------------
def flag(name):
    return '--' + name.replace('_', '-')


def build_plan(preset, overrides):
    """(every value of the plan, notes). ValueError if options do not fit together."""
    given = {name: value for name, value in overrides.items() if value is not None and value is not False}
    chosen, notes = PRESETS[preset], []
    plan = dict.fromkeys(('ambient_dba', 'noise_preset', 'calibration_file', *CAPTURED))
    plan.update({name: value for name, value in chosen.items() if name != 'about'}, no_calibration=False)
    if 'ambient_dba' in given or 'noise_preset' in given:
        plan.update(ambient_dba=None, noise_preset=None)
    if 'calibration_file' in given:
        plan['cal_orientation'] = None      # that of the preset is for the calibration of the preset
    plan.update({name: value for name, value in given.items() if name != 'sweep_seconds'})
    if plan['no_calibration']:
        if 'cal_orientation' in given:
            raise ValueError('--no-calibration: not together with --cal-orientation')
        plan['cal_orientation'] = None

    if 'sweep_seconds' in given:
        low, high = sweep.SWEEP_SAMPLES
        samples = round(given['sweep_seconds'] * plan['sample_rate'])
        if not low <= samples <= high:
            raise ValueError(f"--sweep-seconds: must be from {low / plan['sample_rate']:.4g} to "
                             f"{high / plan['sample_rate']:.4g} s at {plan['sample_rate']} Hz")
        plan['sweep_length_samples'] = samples
    if not plan['start_hz'] < plan['stop_hz'] < plan['sample_rate'] / 2:
        raise ValueError('--start-hz must be below --stop-hz, and --stop-hz below half the sample rate, '
                         f"{plan['sample_rate'] / 2:g} Hz")
    minutes = plan['sweep_length_samples'] / plan['sample_rate'] * plan['averages'] / 60
    if minutes > noise.MAX_SESSION_MINUTES:
        raise ValueError(f'--averages: all sweeps together take {minutes:.0f} minutes; at most '
                         f'{noise.MAX_SESSION_MINUTES} are allowed')

    moved = plan['sweep_level_dbfs'] - chosen['sweep_level_dbfs']
    if moved and 'expected_spl_at_mic_dba' not in given:
        low, high = sweep.SPL_DBA
        expected = min(max(round(chosen['expected_spl_at_mic_dba'] + moved, 6), low), high)
        plan['expected_spl_at_mic_dba'] = expected
        notes.append(f'The expected level at the microphone was moved with the sweep level, to {expected:g} dBA. Give '
                     '--expected-spl-at-mic-dba if you know it.')
    if plan['peak_input_dbfs'] is None:
        for name in CAPTURED:
            if plan[name] is not None:
                raise ValueError(f'{flag(name)}: needs --peak-input-dbfs')
    return plan, notes


# ---- evaluation ----------------------------------------------------------------------------------
def ambient_level(plan):
    if plan['noise_preset'] is None:
        return plan['ambient_dba']
    return next(item['ambient_dba'] for item in noise.noise_presets() if item['preset'] == plan['noise_preset'])


def sweep_payload(plan):
    return {'mode': plan['mode'], 'sweep_level_dbfs': plan['sweep_level_dbfs'], 'sample_rate_hz': plan['sample_rate'],
            'sweep_length_samples': plan['sweep_length_samples'], 'averages': plan['averages'],
            'ambient_noise_dba': ambient_level(plan), 'expected_spl_at_mic_dba': plan['expected_spl_at_mic_dba'],
            'sub_low_hz': plan['start_hz'], 'high_hz': plan['stop_hz']}


def noise_payload(plan):
    """The sweep as listening: its level at the microphone, for as long as all the averages take."""
    seconds = plan['sweep_length_samples'] / plan['sample_rate'] * plan['averages']
    low, high = SPL_DBA                     # only a level that was moved with the sweep can be outside
    source = 'ambient_dba' if plan['noise_preset'] is None else 'preset'
    return {source: plan['ambient_dba'] if plan['noise_preset'] is None else plan['noise_preset'],
            'target_listening_dba': min(max(plan['expected_spl_at_mic_dba'], low), high),
            'session_minutes': max(seconds / 60, noise.MIN_MINUTES)}


def captured_payload(plan):
    """The values of the recording, or None without one."""
    if plan['peak_input_dbfs'] is None:
        return None
    return {'playback_level_dbfs': plan['sweep_level_dbfs'],
            **{field: plan[name] for name, field in CAPTURED.items() if plan[name] is not None}}


def get_figures(reports):
    planned, background, captured = reports['sweep_plan'], reports['noise_floor'], reports['captured_sweep']
    return {
        'ceiling_dbfs': planned['max_allowed_level_dbfs'], 'margin_to_ceiling_db': planned['margin_to_ceiling_db'],
        'duration_s': planned['duration_s'], 'total_sweep_time_s': planned['total_sweep_time_s'],
        'ambient_dba': background['ambient_dba'], 'noise_criterion': background['nc']['label'],
        'base_snr_db': planned['base_snr_db'], 'processing_gain_db': planned['processing_gain_db'],
        'effective_snr_db': planned['effective_snr_db'],
        'effective_snr_at_allowed_level_db': planned['effective_snr_at_allowed_level_db'],
        'minimum_snr_db': planned['minimum_snr_db'], 'target_snr_db': planned['target_snr_db'],
        'options_for_target_snr': planned['options_for_target_snr'],
        'recorded_snr_db': captured and captured['metrics']['broadband_snr_db']}


def evaluate(preset, **overrides):
    """The whole report. A value that an advisor refuses raises its error, so that it is no FAIL of the sweep."""
    plan, notes = build_plan(preset, overrides)
    payload, captured = sweep_payload(plan), captured_payload(plan)
    reports = {'sweep_plan': sweep.plan_measurement_sweep(payload), 'calibration_file': None, 'mic_calibration': None,
               'noise_floor': noise.evaluate_noise_floor(noise_payload(plan)),
               'captured_sweep': captured and qa.audit_sweep_quality(captured)}
    audits = {'sweep_plan': sweep.audit_sweep_plan({'function': 'plan_measurement_sweep', 'payload': payload},
                                                   reports['sweep_plan']),
              'noise_floor': noise.audit_noise_plan(reports['noise_floor'])}

    own_checks = {name: [] for name in SECTIONS}
    if plan['no_calibration']:
        own_checks['calibration'] = [missing_calibration(plan['mic'])]
        advice = ['Get the calibration file for the serial number of this microphone, or a generic one for its model.']
    else:
        example = plan['calibration_file'] is None
        text = (example_calibration(plan['mic'], plan['cal_orientation']) if example else
                read_calibration(plan['calibration_file']))
        found, calibration = judge_calibration(plan, text)
        reports.update(found)
        audits['mic_calibration'] = sweep.audit_sweep_plan(
            {'function': 'validate_mic_calibration', 'payload': calibration}, reports['mic_calibration'])
        notes += [SYNTHETIC_NOTE] if example else []
        advice = []
    # The status of an audit repeats the stated risks; ``ok`` is whether the result can be relied on.
    for name, audit in audits.items():
        good = audit['ok'] is True
        own_checks['advisor_audit'].append({
            'name': name, 'status': 'pass' if good else 'fail',
            'message': 'The result agrees with its inputs.' if good else ' '.join(audit['violations'])})
    if captured is None:
        own_checks['captured_sweep'] = [{'name': 'captured_sweep', 'status': 'skipped', 'message': NO_CAPTURE}]

    members = {'sweep_plan': ['sweep_plan'], 'calibration': ['calibration_file', 'mic_calibration'],
               'noise_floor': ['noise_floor'], 'captured_sweep': ['captured_sweep'], 'advisor_audit': []}
    checks, sections = [], {}
    for section, names in members.items():
        parts = [(name, reports[name]) for name in names if reports[name] is not None]
        found = [{'section': section, 'advisor': name, **check} for name, report in parts for check in report['checks']]
        found += [{'section': section, 'advisor': None, **check} for check in own_checks[section]]
        checks += found
        verdicts = [to_status(report.get('verdict', report.get('status'))) for _, report in parts]
        verdicts += [SKIPPED if check['status'] == 'skipped' else to_status(check['status'])
                     for check in own_checks[section]]
        sections[section] = SKIPPED if set(verdicts) == {SKIPPED} else worst(verdicts)
    status = worst(sections.values())

    given = [report for report in reports.values() if report is not None]

    def texts(field, word):
        own = [check['message'] for part in own_checks.values() for check in part if check['status'] == word]
        return list(dict.fromkeys([*(text for report in given for text in report[field]), *own]))

    shown_plan = dict(plan)
    if plan['calibration_file'] is not None:
        shown_plan['calibration_file'] = Path(plan['calibration_file']).name    # no folders of this computer
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
        'preset': preset, 'about': PRESETS[preset]['about'], 'status': status, 'exit_code': exit_code(status),
        'section_status': sections,
        'overrides': sorted(name for name, value in overrides.items() if value is not None and value is not False),
        'inputs': shown_plan, 'figures': get_figures(reports), 'checks': checks,
        'violations': texts('violations', 'fail'), 'warnings': texts('warnings', 'warn'),
        'recommendations': list(dict.fromkeys([*(text for report in given for text in report['recommendations']),
                                               *advice])),
        'notes': [*notes, SAFETY_NOTE], 'advisors': reports, 'audits': audits}


# ---- output --------------------------------------------------------------------------------------
def figure_rows(result):
    plan, figures = result['inputs'], result['figures']
    source = f"preset {plan['noise_preset']}" if plan['noise_preset'] else 'as given'
    criterion = f", {figures['noise_criterion']}" if figures['noise_criterion'] else ''
    if plan['no_calibration']:
        calibration = 'none'
    else:
        calibration = f"{plan['calibration_file'] or 'made-up example'}, {plan['cal_orientation'] or 'orientation not given'}"
    rows = [
        ('Sweep level', f"{plan['sweep_level_dbfs']!r} dBFS; ceiling {figures['ceiling_dbfs']:g} dBFS for the mode "
                        f"{plan['mode']}; margin {figures['margin_to_ceiling_db']:g} dB"),
        ('Sweep', f"{plan['start_hz']:g} to {plan['stop_hz']:g} Hz, {plan['sweep_length_samples']} samples at "
                  f"{plan['sample_rate']} Hz ({figures['duration_s']:.2f} s), averages: {plan['averages']}"),
        ('Microphone', f"{plan['mic']}, for {plan['measurement_type']}; calibration: {calibration}"),
        ('Ambient noise', f"{figures['ambient_dba']:.1f} dBA ({source}{criterion})"),
        ('Expected level', f"{plan['expected_spl_at_mic_dba']:g} dBA at the microphone"),
        ('Base SNR', f"{figures['base_snr_db']:.2f} dB"),
        ('Effective SNR', f"{figures['effective_snr_db']:.2f} dB with a processing gain of "
                          f"{figures['processing_gain_db']:+.1f} dB (warning below {figures['minimum_snr_db']:g}, target "
                          f"{figures['target_snr_db']:g})")]
    if figures['effective_snr_at_allowed_level_db'] != figures['effective_snr_db']:
        rows.append(('At the ceiling', f"{figures['effective_snr_at_allowed_level_db']:.2f} dB effective SNR"))
    if figures['recorded_snr_db'] is not None:
        rows.append(('Recorded SNR', f"{figures['recorded_snr_db']:g} dB"))
    return rows


def as_table(result):
    lines = ['Sweep readiness check', f"Preset: {result['preset']} ({result['about']})"]
    if result['overrides']:
        lines.append(f"Changed: {', '.join(map(flag, result['overrides']))}")
    lines += ['', f"Overall: {result['status']}", '', 'Key figures:']
    lines += [f'  {label:<15} {text}' for label, text in figure_rows(result)]
    for section, title in SECTIONS.items():
        lines += ['', f"[{result['section_status'][section]}] {title}"]
        lines += [f"  {check['status'].upper():<7} {check['name']}: {check['message']}"
                  for check in result['checks'] if check['section'] == section]
    options = [f"{item['change'].replace('_', ' ')}: {item['sweep_length_samples']} samples, averages: {item['averages']}, "
               f"{item['total_sweep_time_s']:.1f} s in total, effective SNR {item['effective_snr_db']:.2f} dB"
               for item in result['figures']['options_for_target_snr']]
    reached = result['figures']['effective_snr_at_allowed_level_db'] >= result['figures']['target_snr_db']
    lines += ['', f"Options for the target SNR of {result['figures']['target_snr_db']:g} dB:"]
    lines += [f'  - {text}' for text in options or ['not needed' if reached else 'none at this level and noise']]
    for title, field in (('Violations', 'violations'), ('Warnings', 'warnings'),
                         ('Recommendations', 'recommendations'), ('Notes', 'notes')):
        lines += ['', f'{title}:', *(f'  - {text}' for text in result[field] or ['none'])]
    return '\n'.join([*lines, '', f"Result: {result['status']}"])


def list_presets(as_json):
    if as_json:
        return json.dumps({'default': DEFAULT_PRESET, 'presets': PRESETS}, indent=2, allow_nan=False)
    return '\n'.join(f"{name}{' (default)' if name == DEFAULT_PRESET else ''}\n    {preset['about']}"
                     for name, preset in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
class Parser(argparse.ArgumentParser):
    """One line per error, without the usage."""

    def error(self, message):
        text = ' '.join(''.join(char if char.isprintable() else ' ' for char in str(message)).split())
        self.exit(2, f'error: {text}\n')


def number(limits, unit, above=False):
    """An argparse type for a finite number within the limits of the advisor; ``above`` excludes the lower one."""
    low, high = limits

    def parse(text):
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
        if not low <= value <= high or above and value == low:
            raise argparse.ArgumentTypeError(f"must be {'above' if above else 'from'} {low:.10g} "
                                             f"{'and at most' if above else 'to'} {high:.10g} {unit}")
        return value + 0.0                  # no -0.0
    return parse


def whole(limits):
    low, high = limits

    def parse(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f'must be a whole number, not {text[:40]!r}') from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low} to {high}')
        return value
    return parse


def build_parser():
    listed = '\n'.join(f'  {line}' for line in list_presets(False).splitlines())
    parser = Parser(
        description=__doc__.split('\n\n')[0], allow_abbrev=False, usage='%(prog)s [options]',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f'presets:\n{listed}\n\nA value that is not given comes from the preset. If only the sweep level is given, '
               'the\nexpected level at the microphone moves by the same number of dB.\n\n'
               'Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid option or value.')

    def add(group, *flags, limits, unit, text, above=False):
        group.add_argument(*flags, type=number(limits, unit, above), metavar='N',
                           help=f"{text} ({'above ' if above else ''}{limits[0]:.10g} to {limits[1]:.10g} "
                                f"{unit.replace('%', '%%')})")

    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET, metavar='NAME',
                        help='one of the presets below')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--format', choices=('table', 'json'), default='table', help='table unless given')
    parser.add_argument('--json', action='store_const', const='json', dest='format', help='short for --format json')

    planned = parser.add_argument_group('sweep')
    planned.add_argument('--mode', choices=tuple(sweep.CEILINGS_DBFS),
                         help='the ceiling is -12 dBFS for measurement and -20 dBFS for identify')
    add(planned, '--sweep-level-dbfs', limits=sweep.LEVEL_DBFS, unit='dBFS',
        text='playback level; above the ceiling is a FAIL')
    add(planned, '--expected-spl-at-mic-dba', limits=SPL_DBA, unit='dBA',
        text='what the sweep gives at the microphone at that level')
    planned.add_argument('--sample-rate', type=whole((1, 10 ** 6)), choices=sweep.SAMPLE_RATES_HZ, metavar='HZ',
                         help=f"one of {', '.join(map(str, sweep.SAMPLE_RATES_HZ))}")
    length = planned.add_mutually_exclusive_group()
    length.add_argument('--sweep-length-samples', type=whole(sweep.SWEEP_SAMPLES), metavar='N',
                        help=f'length of one sweep ({sweep.SWEEP_SAMPLES[0]} to {sweep.SWEEP_SAMPLES[1]})')
    length.add_argument('--sweep-seconds', metavar='N', help='the same in seconds',
                        type=number((0.0, sweep.SWEEP_SAMPLES[1] / min(sweep.SAMPLE_RATES_HZ)), 's', above=True))
    planned.add_argument('--averages', type=whole(sweep.AVERAGES), metavar='N',
                         help=f'number of sweeps ({sweep.AVERAGES[0]} to {sweep.AVERAGES[1]})')
    for name, text in (('--start-hz', 'lowest frequency'), ('--stop-hz', 'highest frequency')):
        add(planned, name, limits=(0.0, MAX_FREQUENCY_HZ), unit='Hz', text=text, above=True)

    ambient = parser.add_argument_group('background noise').add_mutually_exclusive_group()
    add(ambient, '--ambient-dba', '--ambient-noise-dba', limits=AMBIENT_DBA, unit='dBA', text='measured noise')
    ambient.add_argument('--noise-preset', choices=tuple(noise.NOISE_PRESETS), metavar='NAME',
                         help=f"a typical estimate: {', '.join(noise.NOISE_PRESETS)}")

    mic = parser.add_argument_group('microphone')
    mic.add_argument('--mic', choices=('usb', 'xlr'),
                     help='usb: its own calibration files, needed for a sweep; xlr: on an audio interface')
    mic.add_argument('--measurement-type', choices=tuple(sweep.EXPECTED_ORIENTATION),
                     help='on_axis_speaker suits a 0deg file, room_omni a 90deg one')
    mic.add_argument('--cal-orientation', choices=sweep.ORIENTATIONS,
                     help='which calibration file it is; a file that says otherwise is a FAIL')
    files = mic.add_mutually_exclusive_group()
    files.add_argument('--calibration-file', metavar='PATH', help='.txt or .cal file; only read. Without it, a made-up '
                                                                 'example is checked')
    files.add_argument('--no-calibration', action='store_true', help='there is none: FAIL for usb, WARN for xlr')

    captured = parser.add_argument_group('captured sweep', 'All of these need the peak.')
    add(captured, '--peak-input-dbfs', limits=sweep.LEVEL_DBFS, unit='dBFS',
        text=f'highest level at the input; from {qa.INPUT_HIGH_DBFS[1]:g} dBFS on it counts as clipped')
    add(captured, '--recorded-noise-floor-dbfs', limits=sweep.LEVEL_DBFS, unit='dBFS', text='noise at the input')
    add(captured, '--loopback-drift-ms', limits=MS, unit='ms', text='drift against a loopback; a dropout can show here')
    add(captured, '--timing-jitter-ms', limits=MS, unit='ms', text='timing jitter')
    add(captured, '--thd-pct', limits=(0.0, qa.MAX_MAGNITUDE), unit='%', text='distortion')
    return parser


def main(argv=None):
    parser = build_parser()
    options = vars(parser.parse_args(argv))
    preset, output, listing = (options.pop(name) for name in ('preset', 'format', 'list_presets'))
    code = 0
    try:
        if listing:
            text = list_presets(output == 'json')
        else:
            result = evaluate(preset, **options)
            code = result['exit_code']
            text = json.dumps(result, indent=2, allow_nan=False) if output == 'json' else as_table(result)
    except ValueError as error:             # also the errors of the advisors
        parser.error(str(error))            # exits with 2
    except Exception as error:              # fail closed, without a traceback
        parser.error(f'the sweep could not be evaluated ({type(error).__name__})')
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # the reader, like head, has stopped; the verdict still counts
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return code


if __name__ == '__main__':
    sys.exit(main())
