#!/usr/bin/env python3
"""Verify a measurement microphone, its calibration file and the sweep levels before commissioning a garage room.

    python3 examples/mic-calibration/verify_mic_calibration.py --list-presets
    python3 examples/mic-calibration/verify_mic_calibration.py --preset ecm8000-xlr-phantom
    python3 examples/mic-calibration/verify_mic_calibration.py --cal-file my-mic-90deg.txt --orientation 90deg
    python3 examples/mic-calibration/verify_mic_calibration.py --sweep-dbfs -15 --ambient-db-spl 55 --json
    python3 examples/mic-calibration/verify_mic_calibration.py --mic-type xlr --phantom-48v --mic-rate-hz 44100
    python3 examples/mic-calibration/verify_mic_calibration.py --all

Standard library only. Read-only: no network, no file writes, no audio device; nothing is played, recorded or applied.
The presets and their calibration files are made-up, illustrative examples. Replace them with your own numbers.

Hard ceilings: a measurement sweep is at most -12 dBFS and a direct channel-identify signal at most -20 dBFS. Exactly
on the ceiling is a PASS, anything above it is a FAIL. No option and no preset raises a ceiling.

The checks (the worst one is the overall status):

    measurement_ceiling, identify_ceiling   FAIL above the ceiling
    ambient_noise         FAIL if the sweep is not above the ambient noise at the microphone
    effective_snr         WARN below 25 dB: sweep minus noise plus the gain of sweep length and averages
    supported_rates       FAIL if the sweep advisor does not support a rate (it has 44100, 48000 and 96000 Hz)
    rate_match            WARN if the microphone and the DAC run at different rates
    phantom_power         FAIL for an XLR microphone without +48 V; WARN for a USB microphone with it
    orientation_use       WARN if the microphone does not point as the measurement type needs
    orientation_file      WARN if the file is for another direction, or does not say for which
    cal_import            FAIL if the strict importer of garage_audio refuses the file
    cal_format            FAIL for an unreadable file, or a row that is not frequency, dB and optional phase
    cal_row_count         WARN below 20 points, FAIL below 10
    cal_monotonic         FAIL if a frequency is not above the one before it, or is out of range
    cal_coverage_low      WARN if the first point is above 20 Hz, FAIL above 25 Hz
    cal_coverage_high     WARN if the last point is below 20 kHz, FAIL below 18 kHz
    cal_correction_size   WARN if a correction is beyond 15 dB either way, FAIL beyond 20 dB
    cal_correction_steps  WARN for more than 3 dB between neighbouring points, FAIL for more than 6 dB
    cal_sens_factor       WARN if the Sens Factor is beyond 15 dB either way, FAIL if its value cannot be read
    spl_offset            WARN if --sens-offset is beyond 20 dB either way
    advisor_audit         FAIL if an advisor does not confirm its own result

These limits are those of garage_audio.sweep_advisor and garage_audio.measurement_qa; where both judge the same thing,
the stricter one counts. The checks for phantom power, orientation and rates are made here. A file without readable
points has no coverage, monotonic and correction checks; it is a FAIL anyway.

Calibration file: text, two or three columns (frequency in Hz, dB, optional phase in degrees), separated by white space
or a comma, with a decimal point. Lines that start with * # ; // " or ! are comments, and the orientation and the Sens
Factor are read from them: "Sens Factor =-1.35dB, 90deg". If they do not name the orientation, the name of the file is
looked at. This covers the usual files of UMIK-1, UMIK-2, ECM8000, EMM-6 and iMM-6 microphones.

Orientation: 0deg points at the speaker, for on_axis_speaker. 90deg points at the ceiling, for room_omni. --orientation
is how the microphone POINTS; the file has to match it.

Which value counts: a value that is not given comes from the preset. If only --sweep-dbfs is given, the level at the
microphone moves by the same number of dB. With --all, the options change every preset.

JSON (schema_version 1): preset, description, status, exit_code, overrides, inputs, ceilings, figures, calibration,
checks (name, group, status, message, fix), notes and safety_note, plus applied and live_sound_changed, which are
always false. With --all: status, exit_code and results.

Exit status: 0 for PASS or WARN, 1 for FAIL, 2 for invalid input, with one line "error: ..." on stderr. A --cal-file
that does not exist or is no regular file is invalid input; one that cannot be read or is damaged is a FAIL.
--list-presets exits with 0.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import calibration, measurement_qa as qa, noise_floor_advisor as noise, sweep_advisor as sweep  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 110
STATUSES = ('PASS', 'WARN', 'FAIL')
RATE_HZ = (8000, 768000)                    # beyond this it is no sample rate at all
PLANNING_RATE_HZ = 48000                    # for the noise figures if the advisor does not support the DAC rate
SWEEP_RANGE_HZ = (20.0, 20000.0)
COMMENTS = ('*', '#', ';', '//', '"', '!')  # those of garage_audio.calibration
SAFETY_NOTE = sweep.SAFETY_NOTE
VALUES_NOTE = 'The presets are illustrative, made-up example values, not measurements. Replace them with your own.'
SYNTHETIC_NOTE = 'The calibration is a made-up example. Check the file of your own microphone with --cal-file.'

GROUPS = {'safety': 'Hard safety ceilings', 'noise': 'Noise at the microphone', 'hardware': 'Rates and phantom power',
          'orientation': 'Orientation', 'calibration': 'Calibration file', 'audit': 'Audit of the advisor results'}
_NEW_FILE = 'Download the calibration file for the serial number of this microphone again. Do not repair it by hand.'
_QUIETER = ('Switch off compressors, fans and HVAC, move the microphone closer, or use a longer sweep or more averages. '
            'Never go above the ceiling to beat noise.')
# Check: (group, what to do if it is not a PASS). The order is that of the output.
CHECKS = {
    'measurement_ceiling': ('safety', f'Lower the sweep to {sweep.MEASUREMENT_CEILING_DBFS:g} dBFS or less.'),
    'identify_ceiling': ('safety', f'Lower the identify signal to {sweep.IDENTIFY_CEILING_DBFS:g} dBFS or less.'),
    'ambient_noise': ('noise', _QUIETER),
    'effective_snr': ('noise', _QUIETER),
    'supported_rates': ('hardware', f"Use one of {', '.join(map(str, sweep.SAMPLE_RATES_HZ))} Hz."),
    'rate_match': ('hardware', 'Set the microphone and the DAC to the same rate.'),
    'phantom_power': ('hardware', 'Phantom power is for the input of an XLR measurement microphone only: +48 V on for '
                                  'XLR, off for USB. Turn the gain and the amplifier down before switching it.'),
    'orientation_use': ('orientation', 'Point the microphone at the speaker (0deg) for on_axis_speaker, and at the '
                                       'ceiling (90deg) for room_omni.'),
    'orientation_file': ('orientation', 'Use the calibration file for the direction in which the microphone points.'),
    'cal_import': ('calibration', _NEW_FILE),
    'cal_format': ('calibration', _NEW_FILE),
    'cal_row_count': ('calibration', _NEW_FILE),
    'cal_monotonic': ('calibration', _NEW_FILE),
    'cal_coverage_low': ('calibration', 'Use a file that starts at 20 Hz or below; do not correct bass below its start.'),
    'cal_coverage_high': ('calibration', 'Use a file that goes up to 20 kHz; do not correct treble above its end.'),
    'cal_correction_size': ('calibration', _NEW_FILE),
    'cal_correction_steps': ('calibration', _NEW_FILE),
    'cal_sens_factor': ('calibration', 'Check that the Sens Factor belongs to this microphone.'),
    'spl_offset': ('calibration', 'Check the calibrator level (94 or 114 dB), its fit on the capsule and the input gain.'),
    'advisor_audit': ('audit', 'Do not rely on this result.')}


# ---- presets -------------------------------------------------------------------------------------
def example_calibration(*header, treble=2.5, phase=False):
    """A made-up, plausible calibration file: 31 points from 20 Hz to 20 kHz."""
    lines = [*header, '* SYNTHETIC EXAMPLE: calculated, belongs to no real microphone']
    for index in range(31):
        frequency = 20 * 10 ** (index / 10)
        row = [f'{frequency:.3f}', f'{treble * (frequency / 20000) ** 2 - 0.8 * 20 / frequency:.2f}']
        lines.append('\t'.join([*row, f'{-20 * frequency / 20000:.1f}'] if phase else row))
    return '\n'.join(lines) + '\n'


def truncated_calibration():
    """An interrupted download: it ends in the middle of the row at 1 kHz."""
    text = UMIK_90
    return text[:text.index('1002.374') + 4]


def ambient(preset):
    """The typical level of a noise preset of the noise floor advisor, in dBA with one decimal."""
    return round(next(item['ambient_dba'] for item in noise.noise_presets() if item['preset'] == preset), 1)


UMIK_90 = example_calibration('"Sens Factor =-1.35dB, 90deg"')
UMIK_0 = example_calibration('"Sens Factor =-1.35dB, 0deg"', treble=1.0)
ECM_0 = example_calibration('* ECM8000 kind, 0deg, on axis', '* Freq(Hz) dB phase(deg)', treble=1.5, phase=True)
EMM_0 = example_calibration('*1000Hz\t-37.6', '* EMM-6 kind, 0deg', treble=1.2)

USB = {'mic_type': 'usb', 'phantom_48v': False, 'orientation': '90deg', 'measurement_type': 'room_omni',
       'sweep_dbfs': -18.0, 'identify_dbfs': -26.0, 'ambient_db_spl': ambient('idle_garage'), 'target_sweep_spl': 78.0,
       'dac_rate_hz': 48000, 'mic_rate_hz': 48000, 'sweep_samples': 262144, 'averages': 1, 'cal_text': UMIK_90}
XLR = {**USB, 'mic_type': 'xlr', 'phantom_48v': True, 'orientation': '0deg', 'measurement_type': 'on_axis_speaker',
       'cal_text': ECM_0}
DEFAULT_PRESET = 'umik1-room-sweep'
PRESETS = {
    'umik1-room-sweep': {
        **USB, 'description': 'USB microphone of the UMIK-1 kind points at the ceiling with its 90deg file; quiet garage'},
    'ecm8000-xlr-phantom': {
        **XLR, 'description': 'XLR microphone of the ECM8000 kind with +48 V points at one speaker; the file has a phase '
                              'column'},
    'box-fan-short-sweep': {
        **USB, 'ambient_db_spl': ambient('box_fan'), 'sweep_samples': 131072,
        'description': 'a box fan stays on during a short sweep: the signal-to-noise ratio is thin'},
    'rate-mismatch-44k1-48k': {
        **USB, 'mic_rate_hz': 44100,
        'description': 'the USB microphone records at 44.1 kHz while the DAC plays at 48 kHz'},
    'zero-degree-file-room-sweep': {
        **USB, 'cal_text': UMIK_0,
        'description': 'the microphone points at the ceiling, but the 0deg file is loaded'},
    'sweep-above-ceiling': {
        **USB, 'sweep_dbfs': -6.0, 'target_sweep_spl': 90.0,
        'description': 'a sweep at -6 dBFS, above the hard ceiling: a deliberate FAIL'},
    'identify-above-ceiling': {
        **USB, 'identify_dbfs': -15.0,
        'description': 'the channel-identify signal is safe for a sweep but above its own, lower ceiling'},
    'emm6-missing-phantom': {
        **XLR, 'phantom_48v': False, 'cal_text': EMM_0,
        'description': 'XLR microphone of the EMM-6 kind on an interface with +48 V switched off'},
    'air-compressor-running': {
        **USB, 'ambient_db_spl': ambient('air_compressor'),
        'description': 'the air compressor starts during the sweep and buries it'},
    'truncated-cal-file': {
        **USB, 'cal_text': truncated_calibration(),
        'description': 'an interrupted download: the calibration file ends in the middle of a row'},
}


# ---- calibration file ----------------------------------------------------------------------------
def read_calibration(path):
    """(text, None), or (None, why it is a FAIL). ValueError if there is no such regular file."""
    try:
        regular = stat.S_ISREG(os.stat(path).st_mode)       # opening a pipe or a device could block
    except PermissionError:
        return None, 'The file cannot be read: permission denied.'
    except (OSError, ValueError):
        regular = False
    if not regular:
        raise ValueError('--cal-file: there is no such regular file')
    try:
        with open(path, 'rb') as stream:
            data = stream.read(calibration.MAX_TEXT + 1)
    except OSError as error:
        return None, f"The file cannot be read: {(error.strerror or 'unknown reason').lower()}."
    if len(data) > calibration.MAX_TEXT:
        return None, f'The file is larger than {calibration.MAX_TEXT} bytes, so it is no calibration file.'
    if b'\0' in data:
        return None, 'The file is not plain text.'
    try:
        return data.decode('utf-8-sig'), None
    except UnicodeDecodeError:              # older tools write a degree sign in Latin-1
        return data.decode('latin-1'), None


def for_advisors(text):
    """(text, text without phase), line by line the same rows.

    Each advisor knows only some of the comment signs, so all comments get the one that both know. The sweep advisor
    does not know the phase column.
    """
    full, short = [], []
    for line in map(str.strip, text.splitlines()):
        if line.startswith(COMMENTS):
            line = '* ' + line
        full.append(line)
        columns = re.split(r'\s*,\s*|\s+', line)
        if len(columns) == 3 and all(map(calibration.NUMBER.fullmatch, columns)):
            line = '\t'.join(columns[:2])
        short.append(line)
    return '\n'.join(full), '\n'.join(short)


def named_orientation(name):
    """The orientation in the name of a file, found the same way as in a header."""
    return qa.audit_calibration_file(f'* {name}')['summary']['detected_orientation']


def judge_calibration(add, plan, text, trouble, name):
    """Adds the checks of the file. Returns (facts for the output, audit input or None, report or None)."""
    facts = dict.fromkeys(('row_count', 'freq_min_hz', 'freq_max_hz', 'max_abs_offset_db', 'max_step_db',
                           'sens_factor_db'))
    facts.update(source=name or 'made-up example', orientation=None, orientation_source=None, phase_column=None)
    if trouble:
        add('cal_format', ('fail', trouble))
        judge_file_orientation(add, plan, facts, 'not known')
        judge_offset(add, plan, None)
        return facts, None, None
    try:
        points = calibration.parse(text, 'mic-calibration')['points']
        facts['phase_column'] = any('phase_deg' in point for point in points)
        add('cal_import', ('pass', f'The strict importer accepts {len(points)} points.'))
    except ValueError as error:
        add('cal_import', ('fail', f'The strict importer refuses the file: {error}.'))

    full, short = for_advisors(text)
    report = qa.audit_calibration_file(full)
    checks = {check['name']: check for check in report['checks']}
    payload = {'text': short, 'measurement_type': plan['measurement_type']}
    if plan['sens_offset'] is not None:
        payload['spl_calibrator_offset_db'] = plan['sens_offset']
    try:
        second = sweep.validate_mic_calibration(payload)
        others = {check['name']: check for check in second['checks']}
    except sweep.SweepAdvisorError as error:                # too many points
        second, others = None, {'format': {'status': 'fail', 'message': f'{error}.'}}

    for own, names, other in (('cal_format', 'row_format', 'format'), ('cal_row_count', 'row_count', None),
                              ('cal_monotonic', 'monotonic', 'frequencies'),
                              ('cal_coverage_low', 'coverage_low', None), ('cal_coverage_high', 'coverage_high', None),
                              ('cal_correction_size', 'offset_bounds', 'corrections'),
                              ('cal_correction_steps', 'offset_steps', None)):
        if names in checks:
            found = [(check['status'], check['message']) for check in (checks[names], others.get(other)) if check]
            add(own, *found)

    facts.update({key: report['summary'][key] for key in facts if key in report['summary']})
    level, message = checks['sens_factor']['status'], checks['sens_factor']['message']
    if facts['sens_factor_db'] is None:
        add('cal_sens_factor', (level, message) if level == 'fail' else
            ('pass', 'There is no Sens Factor header, so there is nothing to judge.'))
    else:                                   # a readable value is never more than a warning here
        add('cal_sens_factor', ('pass' if level == 'pass' else 'warn', message + (
            '.' if level == 'pass' else f'; up to {qa.SENS_FACTOR_DB[0]:g} dB either way is plausible.')))

    state = checks['orientation']['message']
    if report['summary']['detected_orientation']:
        facts.update(orientation=report['summary']['detected_orientation'], orientation_source='header')
    elif 'ambiguous' not in state and name and named_orientation(name):
        facts.update(orientation=named_orientation(name), orientation_source='file name')
    judge_file_orientation(add, plan, facts, 'ambiguous' if 'ambiguous' in state else 'not stated')
    judge_offset(add, plan, others.get('spl_offset'))
    return facts, payload, second


def judge_file_orientation(add, plan, facts, unknown):
    points = plan['orientation']
    if facts['orientation'] is None:
        add('orientation_file', ('warn', f'The orientation of the calibration is {unknown}; the microphone points '
                                         f'{points}.'))
        return
    good = facts['orientation'] == points
    add('orientation_file', ('pass' if good else 'warn',
                             f"The calibration is for {facts['orientation']} (from the {facts['orientation_source']}) "
                             f"and the microphone {'points that way' if good else f'points {points}'}."))


def judge_offset(add, plan, check):
    if plan['sens_offset'] is None:
        add('spl_offset', ('pass', 'No offset of an SPL calibrator is given, so there is nothing to judge.'))
        return
    if check is None:                       # no usable file; the advisor judges the offset with any two points
        points = [[SWEEP_RANGE_HZ[0], 0], [SWEEP_RANGE_HZ[1], 0]]
        report = sweep.validate_mic_calibration({'points': points, 'spl_calibrator_offset_db': plan['sens_offset']})
        check = next(item for item in report['checks'] if item['name'] == 'spl_offset')
    add('spl_offset', (check['status'], check['message']))


# ---- sweep and hardware --------------------------------------------------------------------------
def judge_sweep(add, plan, notes):
    """Adds the ceilings and the noise. Returns the audit inputs and reports, the measurement first."""
    rate = plan['dac_rate_hz']
    if rate not in sweep.SAMPLE_RATES_HZ:
        rate = PLANNING_RATE_HZ
        notes.append(f'The noise figures are for a sweep at {rate} Hz, as the DAC rate is not supported.')
    planned = []
    for mode, level in (('measurement', plan['sweep_dbfs']), ('identify', plan['identify_dbfs'])):
        payload = {'mode': mode, 'sweep_level_dbfs': level, 'sample_rate_hz': rate,
                   'sweep_length_samples': plan['sweep_samples'], 'averages': plan['averages'],
                   'ambient_noise_dba': plan['ambient_db_spl'], 'expected_spl_at_mic_dba': plan['target_sweep_spl'],
                   'sub_low_hz': SWEEP_RANGE_HZ[0], 'high_hz': SWEEP_RANGE_HZ[1]}
        report = sweep.plan_measurement_sweep(payload)
        planned.append((payload, report))
        checks = {check['name']: (check['status'], check['message']) for check in report['checks']}
        level_status, message = checks['level_ceiling']
        add(f'{mode}_ceiling', (level_status, message.replace('The sweep level', f'The {mode} level', 1)))
        if mode == 'measurement':           # the identify signal is listened to, so only its level counts
            add('ambient_noise', checks['ambient_noise'])
            add('effective_snr', checks['effective_snr'])
    return planned


def judge_hardware(add, plan):
    mic, dac, usb = plan['mic_rate_hz'], plan['dac_rate_hz'], plan['mic_type'] == 'usb'
    refused = [f'{name} rate of {rate} Hz' for name, rate in (('microphone', mic), ('DAC', dac))
               if rate not in sweep.SAMPLE_RATES_HZ]
    add('supported_rates', ('fail', f"The sweep advisor does not support the {' and the '.join(refused)}.") if refused
        else ('pass', 'The sweep advisor supports both rates.'))
    if mic != dac:
        add('rate_match', ('warn', f'The microphone runs at {mic} Hz and the DAC at {dac} Hz: the recording has to be '
                                   'resampled, or every frequency and time is wrong by that ratio'
                                   + ('. The two clocks also drift.' if usb else '.')))
    else:
        add('rate_match', ('pass', f'The microphone and the DAC both run at {dac} Hz.' + (
            ' A USB microphone still has its own clock: good for levels, not for exact timing.' if usb else '')))
    if usb:
        add('phantom_power', ('warn', 'Phantom power is on, but a USB microphone does not use it.')
            if plan['phantom_48v'] else ('pass', 'Not applicable: a USB microphone is powered over USB.'))
    else:
        add('phantom_power', ('pass', 'Phantom power of +48 V is on for the XLR microphone.') if plan['phantom_48v']
            else ('fail', 'Phantom power is off: an XLR measurement microphone needs +48 V and gives no usable signal '
                          'without it.'))
    points, use = plan['orientation'], plan['measurement_type']
    wanted = sweep.EXPECTED_ORIENTATION[use]
    add('orientation_use', ('pass' if points == wanted else 'warn',
                            f'The microphone points {points}; the measurement type {use} needs {wanted}.'))


# ---- evaluation ----------------------------------------------------------------------------------
def worst(statuses):
    """The worst status. Nothing to judge, or an unknown status, is a FAIL."""
    statuses = list(statuses)
    if not statuses or any(status not in STATUSES for status in statuses):
        return 'FAIL'
    return max(statuses, key=STATUSES.index)


def exit_code(status):
    return 0 if status in ('PASS', 'WARN') else 1


def shown_name(path):
    """The name of the file without its folder, in plain ASCII so that every terminal can print it."""
    name = ''.join(char if char.isprintable() else '?' for char in Path(path).name)
    return name.encode('ascii', 'backslashreplace').decode('ascii')


def build_plan(preset, overrides):
    """(every value of the plan, notes)."""
    given = {name: value for name, value in overrides.items() if value is not None}
    plan, notes = {'sens_offset': None, 'cal_file': None, **PRESETS[preset], **given}, []
    moved = plan['sweep_dbfs'] - PRESETS[preset]['sweep_dbfs']
    if moved and 'target_sweep_spl' not in given:
        low, high = sweep.SPL_DBA
        plan['target_sweep_spl'] = min(max(round(plan['target_sweep_spl'] + moved, 6), low), high)
        notes.append(f"The level at the microphone was moved with the sweep level, to {plan['target_sweep_spl']:g} dB "
                     'SPL. Give --target-sweep-spl if you know it.')
    return plan, notes


def evaluate(preset, **overrides):
    """The whole report for a preset with the given values instead of its own."""
    plan, notes = build_plan(preset, overrides)
    found = {}

    def add(name, *results):
        """One check from one or more (status, message); the worst status, with the messages that belong to it."""
        results = [(level.upper(), message) for level, message in results]
        status = worst(level for level, _ in results)
        texts = [message for level, message in results if level != 'PASS'] or [results[0][1]]
        text = ' '.join(item if item.endswith('.') else f'{item}.' for item in dict.fromkeys(texts))
        group, fix = CHECKS[name]
        found[name] = {'name': name, 'group': group, 'status': status, 'message': text,
                       'fix': None if status == 'PASS' else fix}

    text, trouble, name = plan.pop('cal_text'), None, None
    description = plan.pop('description')
    if plan['cal_file'] is not None:
        name = shown_name(plan['cal_file'])
        text, trouble = read_calibration(plan['cal_file'])
        plan['cal_file'] = name             # no folders of this computer in the output
    else:
        notes.append(SYNTHETIC_NOTE)
    planned = judge_sweep(add, plan, notes)
    judge_hardware(add, plan)
    facts, payload, second = judge_calibration(add, plan, text, trouble, name)

    claims = [('plan_measurement_sweep', *item) for item in planned]
    if second is not None:
        claims.append(('validate_mic_calibration', payload, second))
    # The status of an audit repeats the stated risks; ``ok`` is whether the result can be relied on.
    audits = [sweep.audit_sweep_plan({'function': function, 'payload': given}, report)
              for function, given, report in claims]
    wrong = [text for audit in audits if audit['ok'] is not True for text in audit['violations']]
    good = all(audit['ok'] is True for audit in audits)
    add('advisor_audit', ('pass', 'Every result of the sweep advisor agrees with its inputs.') if good
        else ('fail', ' '.join(wrong) or 'A result does not agree with its inputs.'))

    checks = [found[name] for name in CHECKS if name in found]
    status = worst(check['status'] for check in checks)
    report = planned[0][1]
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'preset': preset,
        'description': description, 'status': status, 'exit_code': exit_code(status),
        'overrides': sorted(name for name, value in overrides.items() if value is not None), 'inputs': plan,
        'ceilings': {f'{mode}_dbfs': ceiling for mode, ceiling in sweep.CEILINGS_DBFS.items()},
        'figures': {'sweep_margin_db': report['margin_to_ceiling_db'],
                    'identify_margin_db': planned[1][1]['margin_to_ceiling_db'],
                    'sweep_duration_s': report['duration_s'], 'base_snr_db': report['base_snr_db'],
                    'processing_gain_db': report['processing_gain_db'], 'effective_snr_db': report['effective_snr_db'],
                    'minimum_snr_db': report['minimum_snr_db'], 'target_snr_db': report['target_snr_db']},
        'calibration': facts, 'checks': checks, 'notes': [*notes, VALUES_NOTE], 'safety_note': SAFETY_NOTE}


# ---- output --------------------------------------------------------------------------------------
def flag(name):
    return '--' + name.replace('_', '-')


def wrapped(first, text, indent):
    return textwrap.fill(text, WIDTH, initial_indent=first, subsequent_indent=' ' * indent, break_long_words=False,
                         break_on_hyphens=False)


def input_rows(result):
    plan, figures, facts = result['inputs'], result['figures'], result['calibration']
    ceilings = result['ceilings']
    span = ('no readable points' if not facts['row_count'] else
            f"{facts['row_count']} points, {facts['freq_min_hz']:g} to {facts['freq_max_hz']:g} Hz")
    return [
        ('Sweep level', f"{plan['sweep_dbfs']!r} dBFS (ceiling {ceilings['measurement_dbfs']:.1f} dBFS)"),
        ('Identify level', f"{plan['identify_dbfs']!r} dBFS (ceiling {ceilings['identify_dbfs']:.1f} dBFS)"),
        ('Sweep', f"{plan['sweep_samples']} samples ({figures['sweep_duration_s']:.2f} s), averages: {plan['averages']}"),
        ('Noise and sweep', f"{plan['ambient_db_spl']:g} dB SPL ambient, {plan['target_sweep_spl']:g} dB SPL sweep at the "
                            'microphone (both A-weighted)'),
        ('SNR', f"{figures['base_snr_db']:.1f} dB, effective {figures['effective_snr_db']:.1f} dB (warning below "
                f"{figures['minimum_snr_db']:g}, target {figures['target_snr_db']:g})"),
        ('Microphone', f"{plan['mic_type']}, +48 V {'on' if plan['phantom_48v'] else 'off'}, points "
                       f"{plan['orientation']}, for {plan['measurement_type']}"),
        ('Sample rates', f"microphone {plan['mic_rate_hz']} Hz, DAC {plan['dac_rate_hz']} Hz"),
        ('Calibration', f"{facts['source']}: {span}")]


def as_table(result):
    lines = ['Measurement microphone check', wrapped(f"Preset: {result['preset']} ", f"({result['description']})", 8)]
    if result['overrides']:
        lines.append(wrapped('Changed: ', ', '.join(map(flag, result['overrides'])), 9))
    lines += ['', *(wrapped(f'  {label:<16} ', text, 19) for label, text in input_rows(result))]
    for group, title in GROUPS.items():
        lines += ['', f'{title}:']
        for check in result['checks']:
            if check['group'] == group:
                lines.append(wrapped(f"  {check['status']}  {check['name']}: ", check['message'], 8))
                if check['fix']:
                    lines.append(wrapped('        Fix: ', check['fix'], 8))
    lines += ['', 'Notes:', *(wrapped('  - ', text, 4) for text in result['notes'])]
    return '\n'.join([*lines, '', wrapped('Safety: ', result['safety_note'], 8), '', f"Overall: {result['status']}"])


def list_presets(as_json):
    results = [evaluate(name) for name in PRESETS]
    if as_json:
        return as_text({'schema_version': SCHEMA_VERSION, 'default': DEFAULT_PRESET, 'presets': [
            {'name': item['preset'], 'status': item['status'], 'exit_code': item['exit_code'],
             'description': item['description']} for item in results]})
    width = max(map(len, PRESETS))
    lines = [wrapped(f"{item['status']}  {item['preset']:<{width}}  ",
                     item['description'] + (' (default)' if item['preset'] == DEFAULT_PRESET else ''), width + 8)
             for item in results]
    return '\n'.join([*lines, '', VALUES_NOTE])


def as_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


# ---- command line --------------------------------------------------------------------------------
def emit(text):
    """Prints the text. A reader that has stopped, like head, changes nothing: the verdict still counts."""
    try:
        print(text, flush=True)
    except OSError as error:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())      # so that the exit does not fail again
        if not isinstance(error, BrokenPipeError):
            raise ValueError('the output cannot be written') from None


class Parser(argparse.ArgumentParser):
    """One line per error, without the usage."""

    def error(self, message):
        text = ' '.join(''.join(char if char.isprintable() else ' ' for char in str(message)).split())
        self.exit(2, f'error: {text}\n')

    def print_help(self, file=None):
        emit(self.format_help().rstrip())


def number(limits, unit):
    """An argparse type for a plain finite number within the limits."""
    low, high = limits

    def parse(text):
        if not calibration.NUMBER.fullmatch(text.strip()):
            raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
        value = float(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low:.10g} to {high:.10g} {unit}')
        return value + 0.0                  # no -0.0
    return parse


def whole(limits, unit=''):
    low, high = limits

    def parse(text):
        if not re.fullmatch(r'[0-9]{1,12}', text):
            raise argparse.ArgumentTypeError(f'must be a whole number, not {text[:40]!r}')
        if not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(f'must be from {low} to {high}{unit}')
        return int(text)
    return parse


def build_parser():
    summary, rest = __doc__.split('\n\n', 1)
    listed = '\n'.join(f"  {name}: {preset['description']}" for name, preset in PRESETS.items())
    parser = Parser(description=summary, epilog=f'presets:\n{listed}\n\n{rest}', allow_abbrev=False, usage='%(prog)s [options]',
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group()
    what.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                      help=f'one of the presets below; {DEFAULT_PRESET} unless given')
    what.add_argument('--all', action='store_true', help='check every preset')
    what.add_argument('--list-presets', action='store_true', help='list the presets with their status, and stop')
    parser.add_argument('--format', choices=('table', 'json'), default='table', help='table unless given')
    parser.add_argument('--json', action='store_const', const='json', dest='format', help='short for --format json')

    levels = parser.add_argument_group('levels')
    dbfs, spl = number(sweep.LEVEL_DBFS, 'dBFS'), number(sweep.SPL_DBA, 'dB SPL')
    levels.add_argument('--sweep-dbfs', type=dbfs, metavar='DBFS',
                        help=f'measurement sweep; above {sweep.MEASUREMENT_CEILING_DBFS:g} is a FAIL')
    levels.add_argument('--identify-dbfs', type=dbfs, metavar='DBFS',
                        help=f'channel-identify signal; above {sweep.IDENTIFY_CEILING_DBFS:g} is a FAIL')
    levels.add_argument('--ambient-db-spl', type=spl, metavar='DB', help='noise at the microphone, A-weighted')
    levels.add_argument('--target-sweep-spl', type=spl, metavar='DB', help='sweep at the microphone, A-weighted')
    levels.add_argument('--sweep-samples', type=whole(sweep.SWEEP_SAMPLES), metavar='N', help='length of one sweep')
    levels.add_argument('--averages', type=whole(sweep.AVERAGES), metavar='N', help='number of sweeps')

    mic = parser.add_argument_group('microphone')
    mic.add_argument('--cal-file', metavar='PATH', help='.cal or .txt file; only read')
    mic.add_argument('--mic-type', choices=('usb', 'xlr'), help='usb, or xlr on an audio interface')
    mic.add_argument('--phantom-48v', action=argparse.BooleanOptionalAction, help='whether phantom power is on')
    mic.add_argument('--orientation', choices=sweep.ORIENTATIONS,
                     help='how it points: 0deg at the speaker, 90deg at the ceiling')
    mic.add_argument('--measurement-type', choices=tuple(sweep.EXPECTED_ORIENTATION), help='what is measured')
    mic.add_argument('--sens-offset', type=number(sweep.OFFSET_DB, 'dB'), metavar='DB',
                     help='offset found with an SPL calibrator')
    for name, text in (('--mic-rate-hz', 'microphone'), ('--dac-rate-hz', 'DAC')):
        mic.add_argument(name, type=whole(RATE_HZ, ' Hz'), metavar='HZ', help=f'sample rate of the {text}')
    return parser


def main(argv=None):
    parser = build_parser()
    try:
        options = vars(parser.parse_args(argv))
        preset, every, listing, output = (options.pop(name) for name in ('preset', 'all', 'list_presets', 'format'))
        as_json, code = output == 'json', 0
        if listing:
            given = [flag(name) for name, value in options.items() if value is not None]
            if given:
                raise ValueError(f'{given[0]}: not allowed with --list-presets')
            text = list_presets(as_json)
        elif every:
            results = [evaluate(name, **options) for name in PRESETS]
            status = worst(result['status'] for result in results)
            code = exit_code(status)
            text = (as_text({'schema_version': SCHEMA_VERSION, 'status': status, 'exit_code': code, 'results': results})
                    if as_json else f"\n\n{'=' * WIDTH}\n\n".join(map(as_table, results)) + f'\n\nAll presets: {status}')
        else:
            result = evaluate(preset or DEFAULT_PRESET, **options)
            code = result['exit_code']
            text = as_text(result) if as_json else as_table(result)
        emit(text)
    except ValueError as error:             # also the errors of the advisors
        parser.error(str(error))            # exits with 2
    except Exception as error:              # fail closed, without a traceback
        parser.error(f'the check could not be made ({type(error).__name__})')
    return code


if __name__ == '__main__':
    sys.exit(main())
