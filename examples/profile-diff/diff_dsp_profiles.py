#!/usr/bin/env python3
"""Compare two DSP profiles before you deploy the new one: what changes, and does it protect the speakers less.

Read-only and standard library only: nothing uses the network, plays sound, writes a file or applies a setting. The
only files that are read are the ones you name.

  python3 examples/profile-diff/diff_dsp_profiles.py
  python3 examples/profile-diff/diff_dsp_profiles.py --list-presets
  python3 examples/profile-diff/diff_dsp_profiles.py --preset limiter-relaxation-warn --after-limiter-ceiling-dbfs -4
  python3 examples/profile-diff/diff_dsp_profiles.py --before current.json --after proposed.json
  python3 examples/profile-diff/diff_dsp_profiles.py --input change.json --json
  python3 examples/profile-diff/diff_dsp_profiles.py --all

Every delta, check, verdict and migration step comes from garage_audio.profile_diff_advisor, whose docstring has the
rules. This script only picks the inputs and lays out the result. The JSON output has the payload that the advisor got
and its unchanged reports, so that you can repeat the call and compare.

Input files are JSON. YAML is not read. --before and --after each name a file with one profile:

  {"topology": "2.1", "limiter_ceiling_dbfs": -3, "sub_ported": true, "port_tuning_hz": 28,
   "subsonic_highpass_hz": 22, "peq_bands": [{"freq_hz": 48, "gain_db": -4, "q": 5}],
   "delays_ms": {"left": 0, "right": 0.4, "sub": 3.2}, "playback_cap_minutes": 240, "measurement_ceiling_dbfs": -12}

More fields: name, tweeter_highpass_hz, tweeter_highpass_slope_db_per_oct, target_curve_tilt_db_per_oct, driver_notes
and room_notes. Each is optional, but only what is stated can be checked. --input names one file with the whole payload:
{"before": {...}, "after": {...}, "max_safe_ceiling_dbfs": -1, "notes": "..."}. The last two are optional.
An unknown field, a duplicate field, NaN, an infinity and a file of more than 1 MiB are refused.

How the inputs are put together:
  * without --preset, --input or --before and --after, the preset is cut-only-room-mode-peq-refinement-pass;
  * an --after-... option replaces that one value of the profile "after"; "before" always stays. --after-sub-delay-ms
    sets the channel "sub" of delays_ms, and adds it if there is none;
  * --all compares every preset. The worst status decides, and value options are refused.

What this script adds to the advisor:
  * the highest limiter ceiling allowed is that of --max-safe-ceiling-dbfs, else of the input file or preset, else
    -0.1 dBFS. The advisor alone allows 0 dBFS, but the live limiter of Garage Audio ends at -0.1 dBFS
    (docs/guides/safety-invariants.md). The value is given to the advisor, which judges it. The report says where the
    value came from. With a limit, the advisor also warns if no limiter ceiling is stated at all;
  * each report goes through audit_profile_diff. This self-check is shown, but it never changes the status. It can
    complain about a note of yours that sounds like advice to weaken a protection.

The presets are ILLUSTRATIVE EXAMPLE VALUES and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
Advisor: docs/profile-diff-advisor.md
"""
import argparse
import json
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import profile_diff_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
MAX_FILE_BYTES = 1_048_576
SEVERITY = ('PASS', 'WARN', 'FAIL')
LIVE_LIMITER_MAX_DBFS = -0.1                # the live limiter: docs/guides/safety-invariants.md
CEILING_SOURCES = {
    'option': 'from --max-safe-ceiling-dbfs',
    'input': 'from the input file',
    'preset': 'from the preset',
    'garage_audio_default': 'default, the highest of the live limiter'}
VALUES_NOTE = 'The presets are illustrative example values, not measurements. Replace them with your own.'
NOT_JUDGED = (
    'Whether a profile is what is really loaded. Only the stated values are compared.',
    'What neither profile states.',
    'Several small steps down over time. Compare with the original profile as well.',
    'The narrower ranges of the live worker, which refuses for example a limiter below -12 dBFS, a cut deeper than '
    '12 dB or a delay above 20 ms.')

# ---- presets -------------------------------------------------------------------------------------
# Illustrative example values, not measurements.
_COMMON = {'limiter_ceiling_dbfs': -3.0, 'playback_cap_minutes': 240.0, 'measurement_ceiling_dbfs': -12.0}
BIAMP = {**_COMMON, 'name': 'bi-amp mains', 'topology': 'biamp', 'tweeter_highpass_hz': 2200.0,
         'tweeter_highpass_slope_db_per_oct': 24.0, 'delays_ms': {'woofer': 0.0, 'tweeter': 0.1},
         'peq_bands': [{'freq_hz': 120.0, 'gain_db': -3.0, 'q': 2.0}]}
SEALED = {**_COMMON, 'name': 'mains with sealed sub', 'topology': '2.1', 'sub_ported': False,
          'delays_ms': {'left': 0.0, 'right': 0.4, 'sub': 3.2},
          'peq_bands': [{'freq_hz': 48.0, 'gain_db': -4.0, 'q': 5.0}]}
PORTED = {**SEALED, 'name': 'mains with ported sub', 'sub_ported': True, 'port_tuning_hz': 28.0,
          'subsonic_highpass_hz': 22.0}


def _without(profile, field):
    return {name: value for name, value in profile.items() if name != field}


PRESETS = {
    'cut-only-room-mode-peq-refinement-pass': {
        'description': 'the cut at a 48 Hz room mode gets deeper, and a second cut is added at 96 Hz',
        'before': SEALED,
        'after': {**SEALED, 'peq_bands': [{'freq_hz': 48.0, 'gain_db': -6.0, 'q': 5.0},
                                          {'freq_hz': 96.0, 'gain_db': -2.5, 'q': 4.0}]}},
    'sub-delay-trim-pass': {
        'description': 'the alignment delay of the sub goes from 3.2 to 3.6 ms',
        'before': SEALED,
        'after': {**SEALED, 'delays_ms': {'left': 0.0, 'right': 0.4, 'sub': 3.6}}},
    'limiter-relaxation-warn': {
        'description': 'the limiter ceiling goes up from -3 to -1.5 dBFS, within the -1 dBFS that the owner allows',
        'before': SEALED,
        'after': {**SEALED, 'limiter_ceiling_dbfs': -1.5},
        'max_safe_ceiling_dbfs': -1.0,
        'notes': 'Example of a limit of the owner that is stricter than that of the live limiter.'},
    'tweeter-slope-lowered-warn': {
        'description': 'the high-pass of a bi-amped tweeter gets shallower, from 24 to 18 dB/oct',
        'before': BIAMP,
        'after': {**BIAMP, 'tweeter_highpass_slope_db_per_oct': 18.0}},
    'positive-peq-boost-fail': {
        'description': 'a cut of 4 dB at 48 Hz is turned into a boost of 2 dB',
        'before': SEALED,
        'after': {**SEALED, 'peq_bands': [{'freq_hz': 48.0, 'gain_db': 2.0, 'q': 5.0}]}},
    'biamp-tweeter-hpf-below-800-fail': {
        'description': 'the high-pass of a bi-amped tweeter drops from 2200 to 700 Hz',
        'before': BIAMP,
        'after': {**BIAMP, 'tweeter_highpass_hz': 700.0}},
    'limiter-ceiling-above-minus-0.1-fail': {
        'description': 'the limiter ceiling goes up from -1 to -0.05 dBFS, above what the live limiter allows',
        'before': {**SEALED, 'limiter_ceiling_dbfs': -1.0},
        'after': {**SEALED, 'limiter_ceiling_dbfs': -0.05}},
    'negative-sub-delay-fail': {
        'description': 'somebody tries to move the sub earlier with a delay of -1.5 ms',
        'before': SEALED,
        'after': {**SEALED, 'delays_ms': {'left': 0.0, 'right': 0.4, 'sub': -1.5}}},
    'ported-sub-subsonic-removed-fail': {
        'description': 'a ported sub tuned to 28 Hz loses its subsonic high-pass',
        'before': PORTED,
        'after': _without(PORTED, 'subsonic_highpass_hz')},
    'measurement-ceiling-raised-fail': {
        'description': 'the ceiling for measurement signals goes up from -12 to -6 dBFS',
        'before': SEALED,
        'after': {**SEALED, 'measurement_ceiling_dbfs': -6.0}},
}
DEFAULT_PRESET = 'cut-only-room-mode-peq-refinement-pass'

# Option: (field of the profile "after", limits of the advisor, unit, help).
AFTER_OPTIONS = {
    'after_limiter_ceiling_dbfs': ('limiter_ceiling_dbfs', advisor.LEVEL_DBFS, 'dBFS', 'limiter ceiling'),
    'after_tweeter_highpass_hz': ('tweeter_highpass_hz', advisor.FREQUENCY_HZ, 'Hz',
                                  'tweeter high-pass, 0 or less for off'),
    'after_tweeter_highpass_slope_db_per_oct': ('tweeter_highpass_slope_db_per_oct', advisor.SLOPE_DB, 'dB/oct',
                                                'slope of the tweeter high-pass'),
    'after_subsonic_highpass_hz': ('subsonic_highpass_hz', advisor.FREQUENCY_HZ, 'Hz',
                                   'subsonic high-pass, 0 or less for off'),
    'after_port_tuning_hz': ('port_tuning_hz', advisor.PORT_TUNING_HZ, 'Hz', 'port tuning of the sub'),
    'after_playback_cap_minutes': ('playback_cap_minutes', advisor.MINUTES, 'min', 'playback cap'),
    'after_measurement_ceiling_dbfs': ('measurement_ceiling_dbfs', advisor.LEVEL_DBFS, 'dBFS',
                                       'ceiling for measurement signals'),
    'after_target_curve_tilt_db_per_oct': ('target_curve_tilt_db_per_oct', advisor.TILT_DB, 'dB/oct',
                                           'tilt of the target curve'),
    'after_sub_delay_ms': ('delays_ms', advisor.DELAY_MS, 'ms', 'delay of the channel "sub"')}
CEILING = 'max_safe_ceiling_dbfs'


class CheckInputError(ValueError):
    """A file that cannot be used, or options that do not go together."""


# ---- input ---------------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def printable(text):
    """One line without control characters, which a file name or an argument can have."""
    return ''.join(char if char.isprintable() else '?' for char in ' '.join(text.split()))


def _refuse_constant(name):
    raise CheckInputError(f'{name} is not a number in JSON')


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CheckInputError(f'the field {key[:40]!r} is there twice')
        result[key] = value
    return result


def load_object(path):
    """The JSON object in a file. Strict: no NaN, no infinity and no duplicate field."""
    try:
        with open(path, 'rb') as file:
            raw = file.read(MAX_FILE_BYTES + 1)
    except (OSError, ValueError) as error:
        raise CheckInputError(f"{path}: cannot be read: {getattr(error, 'strerror', None) or error}") from error
    if len(raw) > MAX_FILE_BYTES:
        raise CheckInputError(f'{path}: is larger than {MAX_FILE_BYTES} bytes')
    try:
        value = json.loads(raw.decode('utf-8-sig'), parse_constant=_refuse_constant, object_pairs_hook=_unique)
    except CheckInputError as error:
        raise CheckInputError(f'{path}: {error}') from error
    except (ValueError, RecursionError) as error:
        raise CheckInputError(f'{path}: is not valid JSON: {error}') from error
    if type(value) is not dict:
        raise CheckInputError(f'{path}: must hold a JSON object')
    return value


def from_preset(name):
    """(source for the report, payload for the advisor)."""
    preset = PRESETS[name]
    return ({'type': 'preset', 'preset': name, 'description': preset['description'], 'files': None},
            _without(preset, 'description'))


def from_files(before, after):
    return ({'type': 'files', 'preset': None, 'description': None,
             'files': {'before': printable(Path(before).name), 'after': printable(Path(after).name)}},
            {'before': load_object(before), 'after': load_object(after)})


def from_input(path):
    return ({'type': 'input', 'preset': None, 'description': None, 'files': {'input': printable(Path(path).name)}},
            load_object(path))


def override(payload, overrides):
    """A copy of the payload with the options. What is not an object stays, so that the advisor refuses it."""
    payload = dict(payload)
    for name, value in overrides.items():
        if name == CEILING:
            payload[CEILING] = value
        elif type(payload.get('after')) is dict:
            field, after = AFTER_OPTIONS[name][0], payload['after']
            if field == 'delays_ms':
                delays = {} if after.get(field) is None else after[field]
                value = {**delays, 'sub': value} if type(delays) is dict else delays
            payload['after'] = {**after, field: value}
    return payload


# ---- check ---------------------------------------------------------------------------------------
def check(source, payload, overrides=None):
    """The whole result as plain JSON data. The status, the verdict and the reports are the advisor's."""
    overrides = dict(overrides or {})
    payload = override(payload, overrides)
    if CEILING in overrides:
        origin = 'option'
    elif payload.get(CEILING) is not None:
        origin = 'preset' if source['type'] == 'preset' else 'input'
    else:
        origin, payload[CEILING] = 'garage_audio_default', LIVE_LIMITER_MAX_DBFS
    diff, plan = advisor.diff_audio_profiles(payload), advisor.plan_safe_migration(payload)
    audits = {name: advisor.audit_profile_diff({'inputs': payload, 'result': report})
              for name, report in (('diff', diff), ('plan', plan))}
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'dsp_profile_check', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'status': diff['status'].upper(), 'exit_code': 0 if diff['ok'] else 1,
        'migration_verdict': diff['migration_verdict'], 'source': source, 'overrides': overrides,
        CEILING: {'value': diff['inputs'][CEILING], 'source': origin}, 'payload': payload, 'diff': diff, 'plan': plan,
        'self_check': audits, 'not_judged': list(NOT_JUDGED),
        'values_note': VALUES_NOTE if source['type'] == 'preset' else None}


def check_preset(name, overrides=None):
    return check(*from_preset(name), overrides)


def check_all():
    """The results of all presets, with the worst status."""
    results = [check_preset(name) for name in PRESETS]
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'dsp_profile_checks', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'status': max((item['status'] for item in results), key=SEVERITY.index),
        'exit_code': max(item['exit_code'] for item in results), 'results': results, 'values_note': VALUES_NOTE}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='  - ', rest='    '):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _bullets(title, texts):
    lines = ['', f'{title}:']
    for text in texts or ['none']:
        lines += _wrap(text)
    return lines


def _shown(value):
    if value is None:
        return 'not stated'
    if type(value) is bool:
        return 'true' if value else 'false'
    return f'{value:.10g}' if type(value) in (int, float) else value


def _change(name, delta):
    more = [] if delta['delta'] is None else [f"{delta['delta']:+.10g}"]
    if delta.get('delta_octaves') is not None:
        more.append(f"{delta['delta_octaves']:+.2f} octaves")
    return (f"{name}: {_shown(delta['before'])} -> {_shown(delta['after'])}"
            + (f" ({', '.join(more)})" if more else ''))


def _band(band):
    return 'none' if band is None else f"{band['freq_hz']:.10g} Hz {band['gain_db']:+.10g} dB Q {band['q']:.10g}"


def _change_lines(diff):
    texts = []
    for field in diff['changed_fields']:
        delta = diff['deltas'][field]
        if field == 'peq_bands':
            texts += [f"peq_bands, {row['change']}: {_band(row['before'])} -> {_band(row['after'])}"
                      for row in delta['bands'] if row['change'] != 'unchanged']
            if delta['net_worst_case_at_hz'] is not None:
                texts.append(f"peq_bands, whole curve: at most {delta['net_worst_case_gain_delta_db']:+.2f} dB against "
                             f"before, at {delta['net_worst_case_at_hz']:.0f} Hz")
        elif field == 'delays_ms':
            texts += [_change(f'delays_ms, {channel}', item) for channel, item in delta.items()
                      if item['change'] != 'unchanged']
        else:
            texts.append(_change(field, delta))
    return _bullets('Changes', texts)


def _plan_lines(plan):
    lines = ['', f"Migration plan: {plan['verdict'].upper()}"]
    if plan['blocked']:
        return lines + _wrap('Refused, there are no steps. Fix the blocking regressions first.')
    for step in plan['steps']:
        needed = '' if step['required'] else ' (not required for this change)'
        lines += _wrap(f"{step['step']}. {step['action']}{needed}. {step['why']}", '  ', '     ')
        for item in step['changes']:
            lines += _wrap(f"{item['order']}) {item['field']}: {item['instruction']}", '     ', '        ')
    return lines


def _self_check_texts(audits):
    texts = []
    for name, audit in audits.items():
        texts.append(f"{name}: {'confirmed' if audit['ok'] else 'NOT CONFIRMED'} by the audit of the advisor")
        texts += [f'{name}: {text}' for text in audit['violations']]
    return texts


def render_text(data):
    source, diff, ceiling = data['source'], data['diff'], data[CEILING]
    lines = ['DSP profile diff', '']
    if source['type'] == 'preset':
        lines += [f"Preset: {source['preset']}", *_wrap(source['description'], '  ', '  '),
                  '  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.']
    else:
        for role, name in source['files'].items():
            lines += _wrap(f'File ({role}): {name}', '', '  ')
    if diff['inputs']['notes'] is not None:
        lines += _wrap(f"Notes: {diff['inputs']['notes']}", '', '  ')
    if data['overrides']:
        lines.append('Overrides:')
        lines += [f'  {option(name)} {_shown(value)}' for name, value in data['overrides'].items()]
    lines += ['', f"OVERALL STATUS: {data['status']}", f"Migration verdict: {data['migration_verdict']}",
              *_wrap(f"Highest limiter ceiling allowed: {_shown(ceiling['value'])} dBFS "
                     f"({CEILING_SOURCES[ceiling['source']]})", '', '  ')]
    lines += _change_lines(diff)
    lines += ['', 'Checks:']
    for item in diff['checks']:
        lines += _wrap(f"[{item['status'].upper()}] {item['name']}: {item['message']}", '  ', '    ')
    lines += _bullets('Blocking regressions', [f"{item['check']}: {item['message']} Fix: {item['fix']}"
                                               for item in diff['blocking_regressions']])
    lines += _bullets('Recommendations', diff['recommendations'])
    lines += _plan_lines(data['plan'])
    lines += _bullets('Self-check (no effect on the status)', _self_check_texts(data['self_check']))
    lines += _bullets('Not judged', data['not_judged'])
    lines += _bullets('Safety note', [diff['safety_note']])
    return '\n'.join(lines)


def render_all(data):
    lines = []
    for item in data['results']:
        lines += [render_text(item), '', '-----', '']
    lines.append('All presets:')
    lines += [f"  [{item['status']}] {item['source']['preset']}" for item in data['results']]
    return '\n'.join([*lines, '', f"WORST STATUS: {data['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    results = [check_preset(name) for name in PRESETS]
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'dsp_profile_presets', 'illustrative_values': True,
            'default': DEFAULT_PRESET,
            'presets': [{'preset': item['source']['preset'], 'description': item['source']['description'],
                         'status': item['status'], 'exit_code': item['exit_code'], CEILING: item[CEILING],
                         'payload': item['payload']} for item in results]})
    lines = ['Presets (illustrative example values, not measurements):']
    for item in results:
        name, ceiling = item['source']['preset'], item[CEILING]
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f"{name} [{item['status']}]: {item['source']['description']}{default}", '  ', '      ')
        lines += _wrap(f"highest limiter ceiling allowed: {_shown(ceiling['value'])} dBFS, "
                       f"{CEILING_SOURCES[ceiling['source']]}", '      ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit):
    """An argparse type: a finite decimal number within the limits of the advisor. Refuses NaN and infinities."""
    low, high = limits

    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not low <= value <= high:                # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {low:.10g} to {high:.10g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, f'error: {printable(message)}\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME | --before FILE --after FILE | --input FILE] [value options] [--json]\n'
              '       %(prog)s --all | --list-presets [--json]',
        description='Compare two DSP profiles before you deploy the new one: what changes, and does it protect the\n'
                    'speakers less. Read-only: plays no sound, writes no file, applies nothing.',
        epilog='input files (JSON only, no YAML):\n'
               '  --before and --after: one profile each, such as\n'
               '    {"topology": "2.1", "limiter_ceiling_dbfs": -3, "delays_ms": {"left": 0, "sub": 3.2},\n'
               '     "peq_bands": [{"freq_hz": 48, "gain_db": -4, "q": 5}]}\n'
               '  --input: {"before": {...}, "after": {...}, "max_safe_ceiling_dbfs": -1, "notes": "..."}\n'
               '  All fields: docs/profile-diff-advisor.md\n\n'
               f'presets (illustrative example values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'compare the profiles of a preset (default: {DEFAULT_PRESET})')
    start.add_argument('--input', metavar='FILE', help='JSON file with both profiles')
    start.add_argument('--all', action='store_true', help='compare every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--before', metavar='FILE', help='JSON file with the profile in use; needs --after')
    parser.add_argument('--after', metavar='FILE', help='JSON file with the new profile; needs --before')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='default: text')

    # Without a default, only the options that were given are in the result.
    group = parser.add_argument_group('value options', 'Each --after-... option replaces one value of the new profile.')
    for name, (_, limits, unit, text) in AFTER_OPTIONS.items():
        group.add_argument(option(name), type=number(limits, unit), metavar=unit.upper(), default=argparse.SUPPRESS,
                           help=f'{text}; {limits[0]:.10g} to {limits[1]:.10g} {unit}')
    low, high = advisor.SAFE_CEILING_DBFS
    group.add_argument(option(CEILING), type=number((low, high), 'dBFS'), metavar='DBFS', default=argparse.SUPPRESS,
                       help='highest limiter ceiling allowed (default: that of the input, else '
                            f'{LIVE_LIMITER_MAX_DBFS:g}); {low:.10g} to {high:.10g} dBFS')
    return parser


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    overrides = {name: args[name] for name in (*AFTER_OPTIONS, CEILING) if name in args}
    files = [name for name in ('before', 'after') if args[name] is not None]
    if args['json'] and args['format'] == 'text':
        parser.error('--json: cannot be combined with --format text')
    as_json = args['json'] or args['format'] == 'json'
    mode = next((name for name in ('preset', 'input', 'all', 'list_presets') if args[name] not in (None, False)), None)
    if mode and files:
        parser.error(f'{option(files[0])}: cannot be combined with {option(mode)}')
    if len(files) == 1:
        parser.error(f"{option(files[0])}: needs {'--after' if files == ['before'] else '--before'} as well")
    if mode in ('all', 'list_presets') and overrides:
        parser.error(f'{option(next(iter(overrides)))}: cannot be combined with {option(mode)}')

    if mode == 'list_presets':
        print(list_presets(as_json))
        return 0
    if mode == 'all':
        data = check_all()
        print(as_json_text(data) if as_json else render_all(data))
        return data['exit_code']
    try:
        if files:
            source, payload = from_files(args['before'], args['after'])
        elif mode == 'input':
            source, payload = from_input(args['input'])
        else:
            source, payload = from_preset(args['preset'] or DEFAULT_PRESET)
        data = check(source, payload, overrides)
    except (CheckInputError, advisor.ProfileDiffAdvisorError) as error:
        parser.error(str(error))            # exits with 2
    print(as_json_text(data) if as_json else render_text(data))
    return data['exit_code']


if __name__ == '__main__':
    sys.exit(main())
