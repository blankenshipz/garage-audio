#!/usr/bin/env python3
"""Phase Alignment Verifier: subwoofer to mains, polarity, group delay and crossover summation.

Read-only and standard library only: no network, no audio, no file writes, and nothing is applied. Every phase, delay
and summation figure and every verdict comes from garage_audio.phase_advisor, and each of its reports is checked by
audit_phase_plan. The stated values are judged; nothing is measured.

  python3 examples/phase-alignment/verify_phase_alignment.py
  python3 examples/phase-alignment/verify_phase_alignment.py --list-presets
  python3 examples/phase-alignment/verify_phase_alignment.py --preset inverted-sub-null --polarity-a normal --json
  python3 examples/phase-alignment/verify_phase_alignment.py --sub-distance-m 2 --main-distance-m 3 --temperature-c 10
  python3 examples/phase-alignment/verify_phase_alignment.py --measured-phase-difference 60:10,80:-20,100:-35
  python3 examples/phase-alignment/verify_phase_alignment.py --sections '[{"type": "ported", "fb_hz": 30, "ql": 7}]'
  python3 examples/phase-alignment/verify_phase_alignment.py --all --format json

A preset has a summation payload, a group-delay payload or both. The options replace single values of the preset, and
the others stay. Good to know:

* Channel a is the sub, the woofer or the left speaker; b is the main, the tweeter or the right speaker. --delay-ms is
  how much LATER b arrives than a, and is never negative. If the sub is the late one, which is common, give
  --measured-phase-difference instead.
* --measured-phase-difference is the phase of b minus the phase of a in degrees, on ascending frequencies: either
  "60:10,80:-20" (Hz:degrees) or JSON, '[{"freq_hz": 60, "phase_deg": 10}, ...]'. It is measured with the filters, delay
  and polarity in place and replaces the modelled phase. So a preset with such a measurement refuses another filter,
  delay or polarity, unless a new measurement, or "none" for the model alone, is given with it.
* --sub-distance-m with --main-distance-m is a DERIVED helper for the pair sub_main. garage_audio.crossover_advisor
  turns the difference in distance into milliseconds, at the speed of sound for --temperature-c, and the result only
  becomes the input delay_ms. A sub that is farther away than the mains is refused, because delay_ms cannot say that.
* --sections and --measured are JSON lists as in docs/phase-advisor.md. They, and --pair, also add their part to a
  preset without it. Another --crossover-hz does not change the group-delay sections.
* "none" removes the value of --crossover-hz, --tweeter-hpf-hz, --measured-phase-difference, --sections or --measured.

Status, where the worst part decides:

  summation     aligned: PASS    partial_loss: WARN    cancellation: FAIL
  group delay   below_threshold: PASS    not_evaluated: PASS, for information
                bass_overhang, transient_smear or both: WARN, because the thresholds are rules of thumb
  measured dip  non_minimum_phase: WARN, because EQ cannot repair it; minimum_phase and inconclusive: no change
  audit         failed: FAIL    an unknown verdict: FAIL

The status is that of the setup as stated. The audit judges the recommended setup, so a FAIL can have a good audit.

Exit status: 0 for PASS or WARN, and for --help and --list-presets; 1 for FAIL; 2 for an invalid or refused value, with
one line "error: ..." on stderr. --all has the status of the worst preset, so it exits with 1.
Advisors: docs/phase-advisor.md and docs/crossover-advisor.md
"""
import argparse
import copy
import json
import math
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import crossover_advisor  # noqa: E402
from garage_audio import phase_advisor as advisor  # noqa: E402
from garage_audio import sbir_reflection_advisor as air  # noqa: E402

SCHEMA_VERSION = 1
TOOL = 'verify_phase_alignment'
STATUSES = ('PASS', 'WARN', 'FAIL')
# Anything that is not listed for a verdict is a FAIL.
STATUS_MAPPING = {
    'summation': {'aligned': 'PASS', 'partial_loss': 'WARN', 'cancellation': 'FAIL'},
    'group_delay': {'below_threshold': 'PASS', 'not_evaluated': 'PASS', 'bass_overhang': 'WARN',
                    'transient_smear': 'WARN', 'bass_overhang_and_transient_smear': 'WARN'},
    'measured_dips': {'minimum_phase': 'PASS', 'inconclusive': 'PASS', 'non_minimum_phase': 'WARN'},
    'audit': {'ok': 'PASS', 'failed': 'FAIL'}}

DEFAULT_PRESET = 'aligned-lr4-80'
SUB_LR4 = {'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80.0, 'delay_ms': 0.0,
           'polarity_a': 'normal', 'polarity_b': 'normal', 'level_a_db': 0.0, 'level_b_db': 0.0}
BIAMP_LR2 = {'pair': 'biamp', 'crossover_topology': 'LR2', 'crossover_hz': 2000.0, 'delay_ms': 0.0,
             'polarity_a': 'normal', 'polarity_b': 'normal', 'level_a_db': 0.0, 'level_b_db': 0.0}


def phase_points(*pairs):
    return [{'freq_hz': freq, 'phase_deg': phase} for freq, phase in pairs]


# Preset: what it is, the expected status, and the payloads. All values are illustrative, not measurements.
PRESETS = {
    'aligned-lr4-80': {
        'about': '2.1 system with an LR4 crossover at 80 Hz, equal arrival times and normal polarity',
        'expected': 'PASS',
        'summation': SUB_LR4,
        'group_delay': {'sections': [{'type': 'sealed', 'fc_hz': 40.0, 'qtc': 0.707},
                                     {'type': 'lowpass', 'topology': 'LR4', 'freq_hz': 80.0}]}},
    'biamp-lr2-tweeter-inverted': {
        'about': 'active bi-amp with an LR2 crossover at 2 kHz and the tweeter inverted, as LR2 needs it',
        'expected': 'PASS',
        'summation': {**BIAMP_LR2, 'polarity_b': 'inverted'},
        'group_delay': {'sections': [{'type': 'allpass', 'order': 1, 'freq_hz': 2000.0}]}},
    'near-sub-late-mains': {
        'about': 'sub next to the workbench, mains about 1 m farther away, so they arrive 2.9 ms later',
        'expected': 'WARN',
        'summation': {**SUB_LR4, 'delay_ms': 2.9}},
    'mixed-slope-lr4-bw2': {
        'about': 'LR4 low-pass on the sub, but only a BW2 high-pass on the mains: 90 degrees apart at 80 Hz',
        'expected': 'WARN',
        'summation': {**SUB_LR4, 'measured_phase_difference': phase_points(
            (20, -159.3), (25, -153.9), (31.5, -146.6), (40, -136.7), (50, -124.6), (63, -108.8), (80, -90),
            (100, -72.3), (125, -56.9), (160, -43.3), (200, -34), (250, -26.8), (320, -20.7))}},
    'steep-ported-cascade': {
        'about': 'ported sub with a steep subsonic filter and an LR4 low-pass: long group delay at the port tuning',
        'expected': 'WARN',
        'group_delay': {'sections': [{'type': 'ported', 'fb_hz': 30.0, 'ql': 7.0},
                                     {'type': 'highpass', 'topology': 'BW4', 'freq_hz': 25.0},
                                     {'type': 'lowpass', 'topology': 'LR4', 'freq_hz': 80.0}]}},
    'wall-bounce-null': {
        'about': 'measured 98 Hz dip from a strong wall reflection: a cancellation that EQ cannot repair',
        'expected': 'WARN',
        'group_delay': {'measured': [
            {'freq_hz': freq, 'magnitude_db': level, 'phase_deg': phase} for freq, level, phase in (
                (50, 4.1, -51.3), (58, 2.9, -60.4), (66, 1.3, -70.0), (74, -0.7, -81.0), (82, -3.5, -94.7),
                (90, -7.3, -116.1), (98, -11.7, -162.4), (106, -9.7, 134.2), (114, -5.2, 103.8), (122, -2.0, 87.4),
                (130, 0.4, 75.3), (138, 2.2, 65.1), (146, 3.5, 55.8), (154, 4.6, 47.0))]}},
    'inverted-sub-null': {
        'about': 'BROKEN example: LR4 crossover at 80 Hz with the sub polarity inverted, a null at the crossover',
        'expected': 'FAIL',
        'summation': {**SUB_LR4, 'polarity_a': 'inverted'}},
    'late-corner-sub': {
        'about': 'BROKEN example: sub in a corner about 2.5 m behind the mains, about 7.3 ms late and not aligned',
        'expected': 'FAIL',
        'summation': {**SUB_LR4, 'measured_phase_difference': phase_points(
            (20, 52.5), (25, 65.6), (31.5, 82.7), (40, 105), (50, 131.2), (63, 165.3), (80, 210), (100, 262.4),
            (125, 328.1), (160, 419.9), (200, 524.9), (250, 656.1), (320, 839.8))}},
    'lr2-sub-not-inverted': {
        'about': 'BROKEN example: LR2 crossover at 80 Hz without the inversion that a second-order one needs',
        'expected': 'FAIL',
        'summation': {**SUB_LR4, 'crossover_topology': 'LR2'}},
    'biamp-lr2-tweeter-normal': {
        'about': 'BROKEN example: active bi-amp with LR2 at 2 kHz and the tweeter in normal polarity',
        'expected': 'FAIL',
        'summation': BIAMP_LR2}}

PARTS = {'summation': ('Summation', 'evaluate_polarity_and_summation'),
         'group_delay': ('Group delay', 'analyze_group_delay')}

VALUES_NOTE = 'The presets are illustrative example values, not measurements. Replace them with your own.'
MODEL_NOTE = 'The drivers are ideal and the sum holds for one position. Measure again before keeping a change.'
MEASURED_NOTE = ('The measured phase difference already contains the filters, delay and polarity, so within its range '
                 'it decides the phase and those inputs do not.')
MIXED_NOTE = 'The advisor models both filters with one slope: the levels are modelled, the phase is the stated one.'
SECTIONS_NOTE = ('--crossover-hz and --crossover-topology did not change the group-delay sections. '
                 'Use --sections for them.')


# ---- option values -------------------------------------------------------------------------------
MAX_NESTING = 12        # the advisor needs 2 levels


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


def or_none(convert):
    """The same type, but the word "none" is None, which the advisor takes as not given."""
    return lambda text: None if text == 'none' else convert(text)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate key')
    return result


def _no_constant(name):
    raise ValueError(f'{name} is not JSON')


def _too_deep(value):
    """True if lists and objects are nested in more than MAX_NESTING levels. No recursion, so any depth is safe."""
    level = [value]
    for _ in range(MAX_NESTING):
        level = [child for item in level for child in (item.values() if isinstance(item, dict) else item)
                 if isinstance(child, (list, dict))]
    return bool(level)


def json_list(text):
    """A JSON list. The advisor checks what is in it."""
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError) as error:
        reason = 'nested too deeply' if isinstance(error, RecursionError) else str(error)[:80]
        raise argparse.ArgumentTypeError(f'must be a JSON list ({reason})') from None
    if not isinstance(value, list):
        raise argparse.ArgumentTypeError('must be a JSON list')
    if _too_deep(value):        # json.loads takes thousands of levels, but copying them does not work
        raise argparse.ArgumentTypeError('must be a JSON list (nested too deeply)')
    return value


def phase_list(text):
    """Measured phase: a JSON list, or Hz:degrees pairs with commas."""
    if text.lstrip()[:1] in ('[', '{'):
        return json_list(text)
    points = []
    for item in text.split(','):
        freq, colon, phase = item.partition(':')
        if not colon:
            raise argparse.ArgumentTypeError(f'must be Hz:degrees pairs or a JSON list, not {item[:40]!r}')
        points.append({'freq_hz': finite(freq), 'phase_deg': finite(phase)})
    return points


NUMBER = {'type': finite, 'metavar': 'N'}
NUMBER_OR_NONE = {'type': or_none(finite), 'metavar': 'N'}
JSON_LIST = {'type': or_none(json_list), 'metavar': 'JSON'}


def span(limits):
    return f'{limits[0]:g} to {limits[1]:g}'


# Part: {option: (field of the payload, arguments for argparse, help)}.
OPTIONS = {
    'summation': {
        '--pair': ('pair', {'choices': tuple(advisor.PAIRS)}, 'which two channels a and b are'),
        '--crossover-topology': ('crossover_topology', {'choices': advisor.TOPOLOGIES},
                                 'a gets the low-pass, b the high-pass'),
        '--crossover-hz': ('crossover_hz', NUMBER_OR_NONE,
                           f'crossover frequency, {span(advisor.CROSSOVER_LIMITS)} Hz, or "none"'),
        '--delay-ms': ('delay_ms', NUMBER, f'how much later b arrives than a, {span(advisor.DELAY_LIMITS)} ms'),
        '--polarity-a': ('polarity_a', {'choices': advisor.POLARITIES}, 'polarity of the sub, woofer or left'),
        '--polarity-b': ('polarity_b', {'choices': advisor.POLARITIES}, 'polarity of the main, tweeter or right'),
        '--level-a-db': ('level_a_db', NUMBER, f'trim of a, {span(advisor.LEVEL_LIMITS)} dB'),
        '--level-b-db': ('level_b_db', NUMBER, f'trim of b, {span(advisor.LEVEL_LIMITS)} dB'),
        '--tweeter-hpf-hz': ('tweeter_hpf_hz', NUMBER_OR_NONE,
                             f'biamp only: corner of the tweeter high-pass, {advisor.TWEETER_HPF_FLOOR_HZ:g} Hz or '
                             'more, or "none" for the crossover frequency'),
        '--measured-phase-difference': (
            'measured_phase_difference', {'type': or_none(phase_list), 'metavar': 'LIST'},
            'phase of b minus phase of a: "60:10,80:-20" in Hz:degrees, a JSON list of {freq_hz, phase_deg}, or '
            '"none"')},
    'group_delay': {
        '--sections': ('sections', JSON_LIST, 'JSON list of filter sections, or "none"'),
        '--freq-min-hz': ('freq_min_hz', NUMBER, 'lowest frequency of the grid (default: 20)'),
        '--freq-max-hz': ('freq_max_hz', NUMBER, 'highest frequency of the grid (default: 20000)'),
        '--points': ('points', {'type': whole, 'metavar': 'N'},
                     f'points of the grid, {span(advisor.POINT_LIMITS)} (default: 121)'),
        '--measured': ('measured', JSON_LIST,
                       'JSON list of {freq_hz, magnitude_db, phase_deg or excess_phase_deg}, or "none"')}}
DISTANCE_OPTIONS = {
    '--sub-distance-m': (NUMBER, 'sub to the listener; needs --main-distance-m'),
    '--main-distance-m': (NUMBER, 'mains to the listener; needs --sub-distance-m'),
    '--temperature-c': (NUMBER, f"air temperature, {span(air.LIMITS['temperature_c'])} C "
                                f'(default: {air.DEFAULT_TEMPERATURE_C:g})')}
FIELD_OF = {option: (part, field) for part, options in OPTIONS.items() for option, (field, _, _) in options.items()}
# These start a part that the preset does not have.
STARTERS = {'summation': ('--pair',), 'group_delay': ('--sections', '--measured')}
# A phase measurement was taken with these in place.
IN_MEASUREMENT = ('--pair', '--crossover-topology', '--crossover-hz', '--delay-ms', '--polarity-a', '--polarity-b',
                  '--tweeter-hpf-hz')


class InputError(ValueError):
    """An option that is invalid, missing or does not fit the preset."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def build_parser():
    listed = '\n'.join(f"  {name} ({preset['expected']}{', default' if name == DEFAULT_PRESET else ''})\n"
                       f"      {preset['about']}" for name, preset in PRESETS.items())
    details = __doc__.split('\n\n', 3)[3]
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME] [options] | --all | --list-presets',
                    formatter_class=argparse.RawDescriptionHelpFormatter, epilog=f'{details}\npresets:\n{listed}')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME', help='one of the presets below')
    start.add_argument('--all', action='store_true', help='verify every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their expected status')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='output format (default: text)')

    # The option itself is the key, and without a default only the given options are in the result.
    for part, options in OPTIONS.items():
        group = parser.add_argument_group(PARTS[part][0].lower())
        for option, (_, arguments, text) in options.items():
            group.add_argument(option, dest=option, default=argparse.SUPPRESS, help=text, **arguments)
    group = parser.add_argument_group('derived helper for the pair sub_main, instead of --delay-ms')
    for option, (arguments, text) in DISTANCE_OPTIONS.items():
        group.add_argument(option, dest=option, default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def in_options(message):
    """The message of an advisor with the options instead of its field names."""
    options = {field: option for option, (_, field) in FIELD_OF.items()}
    options.update({option[2:].replace('-', '_'): option for option in DISTANCE_OPTIONS})
    # Plain words such as "points" are only names at the start of a message.
    return re.sub(r'^[a-z]+\b|(?<![-.\w])[a-z]+(?:_[a-z]+)+\b', lambda found: options.get(found[0], found[0]), message)


# ---- judgement -----------------------------------------------------------------------------------
def derive_delay(overrides, summation):
    """The result of crossover_advisor for the two distances, or None without them."""
    given = [option for option in DISTANCE_OPTIONS if option in overrides]
    if not given:
        return None
    for option in ('--sub-distance-m', '--main-distance-m'):
        if option not in overrides:
            raise InputError(f'{given[0]}: needs {option} too')
    if '--delay-ms' in overrides:
        raise InputError(f'{given[0]}: not allowed with --delay-ms')
    if summation['pair'] != 'sub_main':
        raise InputError(f'{given[0]}: only for the pair sub_main')
    low, high, _ = air.LIMITS['temperature_c']
    temperature = overrides.get('--temperature-c', air.DEFAULT_TEMPERATURE_C)
    if not low <= temperature <= high:
        raise InputError(f'--temperature-c must be from {low:g} to {high:g}')
    crossover = summation.get('crossover_hz') or advisor.REFERENCE_HZ['sub_main']
    try:
        result = crossover_advisor.advise_subwoofer_alignment(
            overrides['--main-distance-m'], overrides['--sub-distance-m'], crossover,
            speed_of_sound_mps=air.speed_of_sound(temperature))
    except ValueError as error:
        raise InputError(in_options(str(error))) from None
    if result['delay_source'] == 'main':        # the mains are closer, so the sub is the late one
        raise InputError(f"--sub-distance-m: the sub is farther away and arrives {result['delay_ms']:g} ms after the "
                         'mains, but --delay-ms cannot be negative; delay the mains by that much, or give '
                         '--measured-phase-difference')
    return {'source': 'garage_audio.crossover_advisor.advise_subwoofer_alignment',
            'used_for': 'the input delay_ms of the summation, and nothing else', 'temperature_c': temperature,
            **{key: result[key] for key in ('main_distance_m', 'sub_distance_m', 'speed_of_sound_mps',
                                            'main_time_of_flight_ms', 'sub_time_of_flight_ms', 'delay_ms')}}


def merge(preset, overrides):
    """(payloads, derived delay) of the preset with the overrides, {option: value}. The preset is not changed."""
    payloads = {part: copy.deepcopy(PRESETS[preset][part]) for part in PARTS if part in PRESETS[preset]}
    for part, starters in STARTERS.items():
        if part not in payloads and any(overrides.get(option) is not None for option in starters):
            payloads[part] = {}
    for option in overrides:
        part = FIELD_OF[option][0] if option in FIELD_OF else 'summation'
        if part not in payloads:
            raise InputError(f'{option}: the preset {preset} has no {part} part; '
                             f"add one with {' or '.join(STARTERS[part])}")
    if payloads.get('summation', {}).get('measured_phase_difference') \
            and '--measured-phase-difference' not in overrides:
        for option in overrides:
            if option in IN_MEASUREMENT or option in DISTANCE_OPTIONS:
                raise InputError(f'{option}: the measured phase of the preset {preset} was taken without this change; '
                                 'give a new --measured-phase-difference, or "none" for the model alone')
    for option, value in overrides.items():
        if option in FIELD_OF:
            part, field = FIELD_OF[option]
            payloads[part][field] = copy.deepcopy(value)
    derived = derive_delay(overrides, payloads.get('summation'))
    if derived:
        payloads['summation']['delay_ms'] = derived['delay_ms']
    return payloads, derived


def worst(statuses):
    return max(statuses, key=STATUSES.index)


def judge(part, report, audit):
    """The status of one advisor report. Whatever the mapping does not know is a FAIL."""
    statuses = [STATUS_MAPPING[part].get(report['verdict'], 'FAIL'),
                STATUS_MAPPING['audit']['ok' if audit['ok'] else 'failed']]
    if part == 'group_delay':
        statuses += [STATUS_MAPPING['measured_dips'].get(dip['classification'], 'FAIL')
                     for dip in report['measured_dips'] or ()]
    return worst(statuses)


def notes_for(preset, overrides, payloads):
    notes = [VALUES_NOTE, MODEL_NOTE]
    if payloads.get('summation', {}).get('measured_phase_difference'):
        notes.append(MEASURED_NOTE)
        if preset == 'mixed-slope-lr4-bw2' and '--measured-phase-difference' not in overrides:
            notes.append(MIXED_NOTE)
    if payloads.get('group_delay', {}).get('sections') and '--sections' not in overrides \
            and {'--crossover-hz', '--crossover-topology'} & set(overrides):
        notes.append(SECTIONS_NOTE)
    return notes


def verify(preset, overrides=None):
    """The whole result, ready for JSON. ``overrides`` is {option: value}; a refused value raises an InputError."""
    overrides = overrides or {}
    payloads, derived = merge(preset, overrides)
    reports, audits, statuses = {}, {}, {}
    for part, payload in payloads.items():
        report = getattr(advisor, PARTS[part][1])(payload)
        if not report['ok']:
            raise InputError(in_options('; '.join(report['errors'])))
        reports[part], audits[part] = report, advisor.audit_phase_plan(report)
        statuses[part] = judge(part, report, audits[part])
    status = worst(statuses.values())
    return {'schema_version': SCHEMA_VERSION, 'tool': TOOL, 'applied': False, 'live_sound_changed': False,
            'preset': preset, 'about': PRESETS[preset]['about'], 'status': status, 'exit_code': int(status == 'FAIL'),
            'part_statuses': statuses, 'status_mapping': STATUS_MAPPING, 'overrides': overrides, 'derived': derived,
            'payloads': payloads, 'reports': reports, 'audits': audits,
            'notes': notes_for(preset, overrides, payloads)}


def verify_all():
    """The results of all presets, with the worst status."""
    results = [verify(name) for name in PRESETS]
    status = worst(result['status'] for result in results)
    return {'schema_version': SCHEMA_VERSION, 'tool': TOOL, 'applied': False, 'live_sound_changed': False,
            'status': status, 'exit_code': int(status == 'FAIL'), 'status_mapping': STATUS_MAPPING,
            'summary': [{'preset': result['preset'], 'status': result['status'],
                         'expected_status': PRESETS[result['preset']]['expected']} for result in results],
            'results': results}


# ---- text ----------------------------------------------------------------------------------------
def summation_rows(report):
    """[(label, text)] of the figures of the advisor."""
    best, names = report['recommended'], report['channels']

    def channel(key):
        return 'none' if best[key] is None else f'{best[key]} ({names[best[key]]})'

    return [('channels', f"a = {names['a']}, b = {names['b']}"),
            ('verdict', report['verdict']),
            ('reference_hz', f"{report['reference_hz']:g}"),
            ('sum_at_crossover_db', f"{report['sum_at_crossover_db']:g}"),
            ('null_depth_db', f"{report['null_depth_db']:g}"),
            ('summed_ripple_db', f"{report['summed_ripple_db']:g}"),
            ('phase_difference_deg', f"{report['phase_difference_deg']:g}"),
            ('polarity_inversion_present', 'yes' if report['polarity_inversion_present'] else 'no'),
            ('recommended', 'change needed' if best['change_needed'] else 'no change needed'),
            ('  delay_channel', channel('delay_channel')),
            ('  delay_adjust_ms', f"{best['delay_adjust_ms']:g}"),
            ('  flip_channel', channel('flip_channel')),
            ('  polarity_a, polarity_b', f"{best['polarity_a']}, {best['polarity_b']}"),
            ('  sum_at_crossover_db', f"{best['sum_at_crossover_db']:g}"),
            ('  null_depth_db', f"{best['null_depth_db']:g}"),
            ('  summed_ripple_db', f"{best['summed_ripple_db']:g}")]


def group_delay_rows(report):
    rows, result = [('verdict', report['verdict'])], report['group_delay']
    if result:
        for name in ('peak', 'worst'):
            row = result[name]
            rows.append((name, f"{row['group_delay_ms']:.2f} ms ({row['cycles']:.2f} cycles) at {row['freq_hz']:g} Hz, "
                               f"threshold {row['threshold_ms']:.2f} ms"))
        rows += [('audible range', f"{item['from_hz']:g} to {item['to_hz']:g} Hz")
                 for item in result['audible_ranges']]
    rows += [('measured dip', f"{dip['freq_hz']:g} Hz, {dip['depth_db']:g} dB deep: {dip['classification']}")
             for dip in report['measured_dips'] or ()]
    return rows


ROWS = {'summation': summation_rows, 'group_delay': group_delay_rows}


def _bullets(title, texts):
    return [f'  {title}:', *(f'    - {text}' for text in texts or ['none'])]


def as_text(result):
    lines = [f"Phase Alignment Verifier: {result['preset']}", result['about'], f"Status: {result['status']}"]
    if result['overrides']:
        lines.append(f"Given by options: {', '.join(result['overrides'])}")
    if result['derived']:
        derived = result['derived']
        lines.append(f"Derived input: delay_ms {derived['delay_ms']:g} from {derived['main_distance_m']:g} m to the "
                     f"mains and {derived['sub_distance_m']:g} m to the sub, at {derived['temperature_c']:g} C")
    for part, report in result['reports'].items():
        audit = result['audits'][part]
        lines += ['', f"{PARTS[part][0]}: {result['part_statuses'][part]}"]
        lines += [f"  {label + ':':<28}{text}" for label, text in ROWS[part](report)]
        lines += _bullets('Warnings', report['warnings'])
        lines += _bullets('Recommendations', report['recommendations'])
        lines.append('  Audit: ok' if audit['ok'] else f"  Audit: FAILED: {'; '.join(audit['violations'])}")
    return '\n'.join([*lines, '', 'Notes:', *(f'  - {text}' for text in result['notes']), '',
                      f"Result: {result['status']}"])


def all_as_text(everything):
    lines = []
    for result in everything['results']:
        lines += [as_text(result), '', '-----', '']
    lines.append('All presets:')
    lines += [f"  {item['status']:<6}{item['preset']} (expected {item['expected_status']})"
              for item in everything['summary']]
    return '\n'.join([*lines, '', f"Worst result: {everything['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'tool': TOOL, 'status_mapping': STATUS_MAPPING, 'presets': [
                {'preset': name, 'about': preset['about'], 'expected_status': preset['expected'],
                 'default': name == DEFAULT_PRESET,
                 'payloads': {part: preset[part] for part in PARTS if part in preset}}
                for name, preset in PRESETS.items()]})
    return '\n'.join(f"{name:<28}{preset['expected']:<6}{preset['about']}"
                     f"{' (default)' if name == DEFAULT_PRESET else ''}" for name, preset in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
def emit(text):
    try:
        print(text, flush=True)
    except BrokenPipeError:     # such as "| head": keep the exit status, and no traceback when Python exits
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, every, listing, json_flag, form = (
        overrides.pop(name) for name in ('preset', 'all', 'list_presets', 'json', 'format'))
    if json_flag and form == 'text':
        parser.error('--json: not allowed with --format text')
    as_json = json_flag or form == 'json'
    if (every or listing) and overrides:
        parser.error(f"{next(iter(overrides))}: does not apply to {'--all' if every else '--list-presets'}")
    if listing:
        emit(list_presets(as_json))
        return 0
    if every:
        result, render = verify_all(), all_as_text
    else:
        render = as_text
        try:
            result = verify(preset or DEFAULT_PRESET, overrides)
        except InputError as error:
            parser.error(str(error))        # exits with 2
    emit((as_json_text if as_json else render)(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
