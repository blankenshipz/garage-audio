#!/usr/bin/env python3
"""Explain why a CamillaDSP configuration is unsafe, and how to fix it. Standard library only, no hardware needed.

    python3 examples/diagnostics-kit/doctor.py --verify
    python3 examples/diagnostics-kit/doctor.py --scenario 01-boosted-eq-broken
    python3 examples/diagnostics-kit/doctor.py --config <config.yml> --tweeter-channel 2 --tweeter-channel 3 --json

``garage_audio.dsp_linter`` does the audit. The findings marked [bounds] are the limits of Garage Audio that the linter
leaves out or sets wider. Read-only: nothing is played, written or sent. The report has no path, host or user name in
it, but it does quote the filter names of the configuration.

Exit status: 0 for PASS or WARN, 1 for FAIL, 2 for a wrong argument or a file that cannot be read.
"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from garage_audio.dsp_linter import MAX_INPUT_BYTES, DspLinterError, lint_dsp_config  # noqa: E402

SCHEMA = 'garage-audio/diagnostics-kit-report'
LIMITER_DBFS = (-12.0, -0.1)        # LIMITER_DB in garage_audio/audio_device.py
SHELF_Q_MAX = 0.7071                # SHELF_LIMITS in garage_audio/audio_config.py
DELAY_MS_MAX = 20.0                 # ALIGNMENT_LIMITS in garage_audio/audio_config.py
SUBSONIC_HZ, SUBSONIC_SHARE = 18.0, 0.7     # garage_audio/multisub_optimizer_engine.py
TOLERANCE = 1e-6

SUB = {'ported_sub_channels': [2], 'port_tuning_hz': 32.0}
BIAMP = {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]}
# scenario: (what feeds what, the exact violations that --verify expects)
SCENARIOS = {
    '01-boosted-eq-broken': ({}, (
        '[linter] Output 0: the chain reaches +6.00 dB at 45 Hz; the limit is 0 dB.',
        '[linter] Output 1: the chain reaches +6.00 dB at 45 Hz; the limit is 0 dB.',
        '[bounds] Filter bass_eq has a gain of +6 dB; the limit is 0 dB.',
    )),
    '01-boosted-eq-fixed': ({}, ()),
    '02-unsafe-limiter-broken': (SUB, (
        '[linter] Output 0: the limiter allows +3 dBFS.',
        '[linter] Output 1: the limiter allows +3 dBFS.',
        '[linter] Output 2 has no limiter.',
    )),
    '02-unsafe-limiter-fixed': (SUB, ()),
    '03-biamp-tweeter-broken': (BIAMP, (
        '[linter] Output 0: the chain reaches +0.91 dB at 204.5 Hz; the limit is 0 dB.',
        '[linter] Output 1: the chain reaches +0.91 dB at 204.5 Hz; the limit is 0 dB.',
        '[linter] Output 2 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.',
        '[linter] Output 3 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.',
        '[bounds] Filter bass_shelf is a shelf with a Q of 1.2; the limit is 0.7071.',
    )),
    '03-biamp-tweeter-fixed': (BIAMP, ()),
}

# check: (root cause, remedy)
GUIDANCE = {
    'structure': ('The configuration is incomplete or malformed, so nothing in it can be trusted.',
                  'Correct the named field, then run the doctor again.'),
    'filters': ('A filter is invalid, unstable or of a kind that cannot be evaluated.',
                'Replace it by a standard Biquad, BiquadCombo, Gain, Delay or Limiter filter.'),
    'delays': ('A delay is negative or not valid. No filter can play a sound before it arrives.',
               'Delay the other outputs instead. The live range is 0 to 20 ms.'),
    'cut_only': ('Gain, EQ, a mixer sum or a resonant filter lifts this output above 0 dB, or its level is unknown.',
                 'Cut the peaks instead of boosting the dips, keep a shelf Q at 0.7071 or lower, and lower mixer sums.'),
    'limiter': ('Peaks can reach the amplifier without a safe ceiling.',
                'End every routed output with a Limiter; set clip_limit from -12 to -0.1 dBFS (default -1).'),
    'tweeter_highpass': ('Bass can reach a tweeter that hangs directly on an amplifier, and destroy it in seconds.',
                         'Add a high-pass of 800 Hz or more after the mixer. Use the data sheet: many need 2000 Hz.'),
    'subsonic_highpass': ('Below its port tuning the cone is not held back by the air, and bottoms out.',
                          'Add a high-pass at max(18 Hz, 0.7 x port tuning) or higher, of order 2 or more.'),
    'boost': ('A filter has a positive gain. Garage Audio only cuts.',
              'Set its gain to 0 dB or lower. Do not fill a dip with EQ: move the speaker or the seat.'),
    'shelf_q': ('Above a Q of 0.7071 a shelf overshoots: even a cut gets a small boost beside its corner.',
                'Set the q of the shelf to 0.7071 or lower.'),
}


class ConfigError(ValueError):
    """The file cannot be read as a configuration. The message never quotes the file or its path."""


# ---- a strict subset of YAML ---------------------------------------------------------------------
NUMBER = re.compile(r'[-+]?(?:0|[1-9]\d*|(?=\.\d))(\.\d*)?([eE][-+]?\d+)?\Z')
KEY = re.compile(r'''("[^"\\]*"|'[^']*'|[^\s"'\[\]{},#&*!|>%@`:-][^:#"'\[\]{},]*?)\s*:(?:\s+(.*))?\Z''')
WORDS = {'true': True, 'false': False, 'null': None, '~': None, '': None}


def _uncomment(line):
    quote = None
    for index, char in enumerate(line):
        if quote:
            quote = None if char == quote else quote
        elif char in '"\'' and (index == 0 or line[index - 1] in ' [{,:'):
            quote = char
        elif char == '#' and (index == 0 or line[index - 1] in ' \t'):
            return line[:index].rstrip()
    return line.rstrip()


def _split(text):
    """The entries of a list or object on one line."""
    parts, depth, quote, start = [], 0, None, 0
    for index, char in enumerate(text):
        if quote:
            quote = None if char == quote else quote
        elif char in '"\'':
            quote = char
        elif char in '[{':
            depth += 1
        elif char in ']}':
            depth -= 1
        elif char == ',' and not depth:
            parts.append(text[start:index].strip())
            start = index + 1
    last = text[start:].strip()
    return parts + [last] if last else parts


def _put(result, key, value, number):
    if key in result:
        raise ConfigError(f'line {number}: this key is there twice')
    result[key] = value


def _key(text, number):
    match = KEY.match(text)
    if not match:
        raise ConfigError(f'line {number}: expected "key: value"')
    return match[1].strip('"\''), match[2] or ''


def _value(text, number):
    text = text.strip()
    if text[:1] in ('[', '{'):
        if text[-1] != {'[': ']', '{': '}'}[text[0]]:
            raise ConfigError(f'line {number}: a list or object in brackets must end on the same line')
        parts = _split(text[1:-1])
        if '' in parts:
            raise ConfigError(f'line {number}: an entry is empty')
        if text[0] == '[':
            return [_value(part, number) for part in parts]
        result = {}
        for part in parts:
            key, value = _key(part, number)
            _put(result, key, _value(value, number), number)
        return result
    if text[:1] in ('"', "'"):
        if len(text) < 2 or text[-1] != text[0] or text[0] in text[1:-1] or text[0] == '"' and '\\' in text:
            raise ConfigError(f'line {number}: this quoted text is not supported')
        return text[1:-1]
    if text[:1] in tuple('&*!|>%@`') or re.search(r':(\s|$)', text):
        raise ConfigError(f'line {number}: anchors, tags, text blocks and nested values on one line are not supported')
    if text.lower() in WORDS and text in (text.lower(), text.title(), text.upper()):
        return WORDS[text.lower()]
    match = NUMBER.match(text)
    if match:
        return float(text) if match[1] or match[2] else int(text)
    return text


def _block(lines, indent):
    """Take the block at ``indent`` off the front of ``lines``, a list of [indent, text, line number]."""
    is_list = lines[0][1].startswith('- ') or lines[0][1] == '-'
    result = [] if is_list else {}
    while lines and lines[0][0] >= indent:
        depth, text, number = lines[0]
        dash = text.startswith('- ') or text == '-'
        if depth == indent and dash and not is_list:
            break
        if depth != indent or dash != is_list:
            raise ConfigError(f'line {number}: the indentation does not fit')
        if is_list:
            rest = text[1:].lstrip()
            if rest and rest[0] not in '[{' and KEY.match(rest):    # an object that starts beside the dash
                inner = indent + len(text) - len(rest)
                lines[0] = [inner, rest, number]
                result.append(_block(lines, inner))
                continue
            lines.pop(0)
            nested = not rest and lines and lines[0][0] > indent
            result.append(_block(lines, lines[0][0]) if nested else _value(rest, number))
            continue
        lines.pop(0)
        key, rest = _key(text, number)
        nested = not rest and lines and (lines[0][0] > indent
                                         or lines[0][0] == indent and re.match(r'-( |\Z)', lines[0][1]))
        _put(result, key, _block(lines, lines[0][0]) if nested else _value(rest, number), number)
    return result


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError('the JSON has the same key twice in one object')
        result[key] = value
    return result


def parse_config(text):
    """JSON, or the plain YAML that CamillaDSP configurations are written in. Refuses what it does not understand."""
    try:
        if text.lstrip().startswith('{'):
            return json.loads(text, object_pairs_hook=_pairs)
        lines = []
        for number, raw in enumerate(text.splitlines(), 1):
            line = _uncomment(raw)
            if not line.strip() or line == '---' and not lines:
                continue
            body = line.lstrip(' ')
            if body[0] == '\t':
                raise ConfigError(f'line {number}: indent with spaces, not with a tab')
            lines.append([len(line) - len(body), body, number])
        if not lines:
            raise ConfigError('the file is empty')
        result = _block(lines, lines[0][0])
        if lines:
            raise ConfigError(f'line {lines[0][2]}: the indentation does not fit')
        return result
    except json.JSONDecodeError as error:
        raise ConfigError(f'line {error.lineno}: this is not valid JSON') from None
    except RecursionError:
        raise ConfigError('the file is nested too deeply') from None


def read_config(path):
    try:
        with open(path, 'rb') as handle:
            data = handle.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise ConfigError('the file is larger than 1 MiB')
        return parse_config(data.decode('utf-8-sig'))
    except OSError:
        raise ConfigError('the file cannot be opened') from None
    except UnicodeDecodeError:
        raise ConfigError('the file is not UTF-8 text') from None


# ---- audit ---------------------------------------------------------------------------------------
def check_bounds(config, lint, roles):
    """[(guidance key, message)]: the limits of the live system that the linter leaves out or sets wider."""
    found = []
    used = {name for channel in lint['channels'] for name in channel['filters']}
    filters = config.get('filters') if isinstance(config, dict) else None
    for name, item in (filters if isinstance(filters, dict) else {}).items():
        parameters = item.get('parameters') if isinstance(item, dict) else None
        if name not in used or not isinstance(parameters, dict):
            continue
        gain, q = parameters.get('gain'), parameters.get('q')
        linear = item.get('type') == 'Gain' and parameters.get('scale') == 'linear'
        if type(gain) in (int, float) and (abs(gain) > 1 if linear else gain > 0):
            unit = '(linear)' if linear else 'dB'
            found.append(('boost', f'Filter {name} has a gain of {gain:+g} {unit}; the limit is {1 if linear else 0} '
                                   f'{unit}.'))
        if 'shelf' in str(parameters.get('type')) and type(q) in (int, float) and q > SHELF_Q_MAX:
            found.append(('shelf_q', f'Filter {name} is a shelf with a Q of {q:g}; the limit is {SHELF_Q_MAX:g}.'))
    tuning = roles.get('port_tuning_hz')
    for channel in lint['channels']:
        index, ceiling, corner = channel['channel'], channel['limiter_ceiling_db'], channel['highpass_hz']
        # The linter has already failed a ceiling above 0 dBFS and a high-pass below 0.65 x the port tuning.
        if ceiling is not None and ceiling <= 0 and not LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1]:
            found.append(('limiter', f'Output {index}: the limiter is at {ceiling:g} dBFS; the live range is '
                                     f'{LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.'))
        if channel['delay_ms'] > DELAY_MS_MAX + TOLERANCE:
            found.append(('delays', f'Output {index}: the delay is {channel["delay_ms"]:g} ms; the live range is 0 to '
                                    f'{DELAY_MS_MAX:g} ms.'))
        if channel['role'] == 'ported_sub' and tuning is not None and corner is not None:
            floor = max(SUBSONIC_HZ, SUBSONIC_SHARE * tuning)
            if 0.65 * tuning <= corner < floor - TOLERANCE:
                found.append(('subsonic_highpass', f'Output {index}: the subsonic high-pass is at {corner:g} Hz; '
                                                   f'at least {floor:.4g} Hz is needed.'))
    return found


def audit(config, roles, name):
    lint = lint_dsp_config(config, **roles)

    def explain(source, check, message):
        cause, remedy = GUIDANCE[check]
        return {'source': source, 'check': check, 'message': message, 'root_cause': cause, 'fix': remedy}

    def check_of(text):
        return next(check['name'] for check in lint['checks'] if text in check['message'])
    violations = [explain('linter', check_of(text), text) for text in lint['violations']]
    violations += [explain('bounds', check, text) for check, text in check_bounds(config, lint, roles)]
    return {'schema': SCHEMA, 'schema_version': 1, 'config': name,
            'verdict': 'fail' if violations else lint['verdict'], 'linter_verdict': lint['verdict'],
            'applied': False, 'live_sound_changed': False, 'roles': roles,
            'violations': violations, 'warnings': lint['warnings'],
            'not_checked': [{'check': check['name'], 'message': check['message']}
                            for check in lint['checks'] if check['status'] == 'skipped'],
            'outputs': [{key: channel[key] for key in ('channel', 'role', 'peak_gain_db', 'limiter_ceiling_db',
                                                       'highpass_hz', 'lowpass_hz', 'delay_ms')}
                        for channel in lint['channels']]}


def scenario_report(name):
    return audit(read_config(HERE / 'fixtures' / f'{name}.yml'), SCENARIOS[name][0], name)


def verify():
    rows = []
    for name, (_, expected) in SCENARIOS.items():
        report = scenario_report(name)
        found = [f'[{item["source"]}] {item["message"]}' for item in report['violations']]
        broken = name.endswith('-broken')
        ok = (found == list(expected) and bool(found) == broken and (broken or not report['warnings'])
              and report['linter_verdict'] == ('fail' if broken else 'pass'))
        rows.append({'scenario': name, 'ok': ok, 'verdict': report['verdict'], 'violations': found,
                     'warnings': report['warnings']})
    return {'schema': SCHEMA, 'schema_version': 1, 'ok': all(row['ok'] for row in rows), 'scenarios': rows}


# ---- text ----------------------------------------------------------------------------------------
def count(number, word):
    return f'{number} {word}' + ('' if number == 1 else 's')


def format_report(report):
    lines = [f'Garage Audio diagnostics kit: {report["config"]}',
             f'Verdict: {report["verdict"].upper()} ({count(len(report["violations"]), "violation")}, '
             f'{count(len(report["warnings"]), "warning")})']
    groups = {}
    for item in report['violations']:
        groups.setdefault((item['root_cause'], item['fix']), []).append(item)
    for number, ((cause, remedy), items) in enumerate(groups.items(), 1):
        lines += ['', *(f'{f"{number}." if item is items[0] else "  "} [{item["source"]}] {item["message"]}'
                        for item in items), f'   Why: {cause}', f'   Fix: {remedy}']
    if report['warnings']:
        lines += ['', 'Warnings:', *(f'  - {text}' for text in report['warnings'])]
    if report['not_checked']:
        lines += ['', 'Not checked:', *(f'  - {item["check"]}: {item["message"]}' for item in report['not_checked'])]
    if report['outputs']:
        lines += ['', 'Outputs:']
    for row in report['outputs']:
        shown = [f'peak {row["peak_gain_db"]:+.2f} dB',
                 'no limiter' if row['limiter_ceiling_db'] is None else f'limiter {row["limiter_ceiling_db"]:g} dBFS',
                 'no high-pass' if row['highpass_hz'] is None else f'high-pass {row["highpass_hz"]:g} Hz']
        lines.append(f'  {row["channel"]}{" (" + row["role"] + ")" if row["role"] else ""}: {", ".join(shown)}')
    return '\n'.join([*lines, '', 'Read-only: nothing was changed and no sound was played.'])


def format_verify(result):
    lines = ['Garage Audio diagnostics kit: verify']
    for row in result['scenarios']:
        lines.append(f'  [{"OK" if row["ok"] else "MISMATCH"}] {row["scenario"]}: {row["verdict"].upper()}, '
                     f'{count(len(row["violations"]), "violation")}, {count(len(row["warnings"]), "warning")}')
        if not row['ok']:
            lines += [f'      found: {text}' for text in row['violations'] + row['warnings']]
    lines.append('All 3 broken fixtures were caught, and all 3 fixed fixtures passed.' if result['ok']
                 else 'FAILED: the linter, a fixture or the expected violations changed.')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Audit a CamillaDSP configuration and explain every violation. '
                                                 'Read-only; needs no audio hardware.', allow_abbrev=False)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument('--config', metavar='PATH', help='a CamillaDSP configuration of your own, YAML or JSON')
    what.add_argument('--scenario', choices=SCENARIOS, metavar='NAME', help='a bundled one: ' + ', '.join(SCENARIOS))
    what.add_argument('--verify', action='store_true', help='check that every bundled fixture gives the known result')
    parser.add_argument('--json', action='store_true', help='print a report for a GitHub issue, without paths')
    roles = parser.add_argument_group('what your outputs feed, for --config (outputs count from 0)')
    roles.add_argument('--tweeter-channel', type=int, action='append', metavar='N',
                       help='an output that feeds a tweeter alone; repeat it for each one')
    roles.add_argument('--ported-sub-channel', type=int, action='append', metavar='N',
                       help='an output that feeds a ported subwoofer; repeat it for each one')
    roles.add_argument('--port-tuning-hz', type=float, metavar='HZ', help='the tuning of its port')
    args = parser.parse_args(argv)
    given = {'tweeter_channels': args.tweeter_channel, 'ported_sub_channels': args.ported_sub_channel,
             'port_tuning_hz': args.port_tuning_hz}
    given = {key: value for key, value in given.items() if value is not None}
    if given and args.config is None:
        parser.error('the options for outputs go with --config')
    if 'port_tuning_hz' in given and 'ported_sub_channels' not in given:
        parser.error('--port-tuning-hz needs --ported-sub-channel')
    try:
        if args.verify:
            result, text = verify(), format_verify
        elif args.scenario:
            result, text = scenario_report(args.scenario), format_report
        else:
            result, text = audit(read_config(args.config), given, 'custom config'), format_report
    except (ConfigError, DspLinterError) as error:
        print(f'doctor.py: {error}', file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, allow_nan=False) if args.json else text(result))
    return 0 if (result['ok'] if args.verify else result['verdict'] != 'fail') else 1


if __name__ == '__main__':
    sys.exit(main())
