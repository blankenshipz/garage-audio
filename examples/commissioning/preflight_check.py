#!/usr/bin/env python3
"""Offline pre-flight of a device policy, a boot configuration and a CamillaDSP profile, before the first sound.

Read-only and standard library only: no network, no Docker, no audio device. It plays, writes and applies nothing.
The rules are those of the project: garage_audio.audio_device.validate_policy, garage_audio.audio_boot.validate_config
and garage_audio.dsp_linter.lint_dsp_config. This script adds the placeholder handling, a stricter limiter and EQ rule
(those of the device worker) and the comparison of the profile with the policy.

  python3 examples/commissioning/preflight_check.py --device-policy FILE --boot-config FILE --dsp-profile FILE

Values that still hold a template placeholder such as <VID> are warnings. scripts/check-host-config refuses them, and
the files that you install must pass that one too.

Exit status: 0 for PASS, also with warnings; 1 if a check fails; 2 on a usage error.
Guide: docs/guides/commissioning-runbook.md
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio.audio_boot import validate_config  # noqa: E402
from garage_audio.audio_container import MAX_PLAY  # noqa: E402
from garage_audio.audio_device import LIMITER_DB, validate_policy  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402
from garage_audio.hardware_profile import POLICY_OUTPUTS, alsa_to_camilla_format, policy_layout  # noqa: E402
from garage_audio.host_config import SHA256, strict_json, validate_absolute_path  # noqa: E402

SCHEMA_VERSION = 1
MAX_BYTES = 1024 * 1024
SPEAKER_MODES = {'2.0': 'stereo', '2.1': '2.1', '2.2': '2.2', 'bi-amp': 'biamp'}  # policy layout -> linter mode
SAFETY_RULE = 'Read-only: nothing was changed and no sound was played.'


# ---- YAML subset ---------------------------------------------------------------------------------
class YamlError(ValueError):
    """YAML outside the supported subset, or whose meaning depends on the YAML version."""


class _Incomplete(Exception):
    """A flow collection that is not closed on this line."""


_INT = re.compile(r'[-+]?(?:0|[1-9][0-9]*)')
_FLOAT = re.compile(r'(?:[-+]?[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+][0-9]+)?')
# YAML 1.1 and 1.2 parsers read these differently (or as something no profile needs), so none is guessed.
_AMBIGUOUS = re.compile(
    r'(?:yes|no|on|off)|[-+]?0[xob][0-9a-f_]+|[-+]?\.(?:inf|nan)'
    r'|[-+]?(?:[0-9][0-9_]*\.?[0-9_]*|\.[0-9][0-9_]*)(?:e[-+]?[0-9]+)?'
    r'|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+(?:\.[0-9_]*)?|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt \t].*)?|=|<<',
    re.IGNORECASE)
_WORDS = {'': None, '~': None, 'null': None, 'Null': None, 'NULL': None,
          'true': True, 'True': True, 'TRUE': True, 'false': False, 'False': False, 'FALSE': False}
_ESCAPES = {'\\': '\\', '"': '"', '/': '/', 'n': '\n', 't': '\t', 'r': '\r', '0': '\0', ' ': ' '}
_FORBIDDEN = re.compile('[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029\ufeff]')
_MAX_DEPTH = 40


def _scalar(text):
    """The value of a plain scalar."""
    if text in _WORDS:
        return _WORDS[text]
    if _INT.fullmatch(text):
        return int(text)
    if _FLOAT.fullmatch(text):
        value = float(text)
        if not math.isfinite(value):
            raise YamlError('a number is too large')
        return value
    if _AMBIGUOUS.fullmatch(text):
        raise YamlError(f'{text[:40]!r} means different things in different YAML versions; '
                        'write true, false or a plain decimal number, or quote it')
    if text[0] in ',[]{}#&*!|>\'"%@`?:' or text == '-' or text.startswith('- '):
        raise YamlError(f'a value that starts with {text[0]!r} is not supported here; quote it if it is text')
    return text


def _quoted(text, at):
    """(string, index behind it) of the quoted scalar that starts at ``at``."""
    quote, result, index = text[at], [], at + 1
    while index < len(text) and text[index] != '\n':
        char = text[index]
        if char == quote:
            if quote == "'" and text[index + 1:index + 2] == "'":
                result.append("'")
                index += 2
                continue
            return ''.join(result), index + 1
        if char == '\\' and quote == '"':
            escape = text[index + 1:index + 2]
            size = {'x': 2, 'u': 4}.get(escape)
            digits = text[index + 2:index + 2 + size] if size else ''
            if size and re.fullmatch('[0-9a-fA-F]{%d}' % size, digits) and not 0xd800 <= int(digits, 16) < 0xe000:
                result.append(chr(int(digits, 16)))
                index += 2 + size
                continue
            if escape not in _ESCAPES:
                raise YamlError('unsupported escape in a double-quoted string')
            result.append(_ESCAPES[escape])
            index += 2
            continue
        result.append(char)
        index += 1
    raise YamlError('a quoted string is not closed on its line')


def _flow_space(text, at):
    """The index of the next token, after blanks, line breaks and comments."""
    while at < len(text):
        if text[at] in ' \n':
            at += 1
        elif text[at] == '#' and text[at - 1] in ' \n':
            while at < len(text) and text[at] != '\n':
                at += 1
        else:
            return at
    raise _Incomplete


def _flow_value(text, at, depth):
    if depth > _MAX_DEPTH:
        raise YamlError('nested too deeply')
    if text[at] in '[{':
        return _flow(text, at, depth + 1)
    if text[at] in '"\'':
        return _quoted(text, at)
    end = at
    while end < len(text) and text[end] not in ',[]{}\n' and not (text[end] == '#' and text[end - 1] == ' '):
        if text[end] == ':' and (end + 1 == len(text) or text[end + 1] in ' \n,[]{}'):
            break
        end += 1
    if '?' in text[at:end]:
        raise YamlError('a ? in a flow collection is not supported; quote the text')
    return _scalar(text[at:end].rstrip()), end


def _flow(text, at, depth=0):
    """(list or dict, index behind it) of the flow collection that starts at ``at``."""
    mapping, close = text[at] == '{', '}' if text[at] == '{' else ']'
    result = {} if mapping else []
    at = _flow_space(text, at + 1)
    while text[at] != close:
        if text[at] in ',:]}':
            raise YamlError(f'unexpected {text[at]!r} in a flow collection')
        value, end = _flow_value(text, at, depth)
        at = _flow_space(text, end)
        if mapping:
            if text[at] != ':' or '\n' in text[end:at]:
                raise YamlError('expected ": " after a key in a flow mapping')
            key = _key(value, result)
            at = _flow_space(text, at + 1)
            value = None
            if text[at] not in ',}':
                value, at = _flow_value(text, at, depth)
                at = _flow_space(text, at)
            result[key] = value
        else:
            result.append(value)
        if text[at] == ',':
            at = _flow_space(text, at + 1)
        elif text[at] != close:
            raise YamlError(f'expected a comma or {close!r} in a flow collection')
    return result, at + 1


def _key(value, mapping):
    if not isinstance(value, str):
        raise YamlError(f'a key must be text, not {str(value)[:40]!r}; quote it')
    if value in mapping:
        raise YamlError(f'duplicate key {value[:40]!r}')
    return value


def _only_comment(text):
    """Whether nothing but a comment follows a value."""
    return not text.strip(' ') or re.match(r' +#', text) is not None


class _Yaml:
    """The block structure: ``lines`` holds [indent, text, line number] of every line with content."""

    def __init__(self, text):
        self.text, self.lines, self.at, self.number = text, [], 0, 0

    def split(self):
        started = False
        for number, line in enumerate(self.text.removeprefix('\ufeff').replace('\r\n', '\n').split('\n'), 1):
            self.number = number
            content = line.lstrip(' ')
            # A whole comment line is checked too, except for tabs: a lone CR, NEL, LS or PS in it ends the
            # comment for other YAML readers, and what follows would be YAML that this parser never sees.
            bad = _FORBIDDEN.search(content.replace('\t', '') if content.startswith('#') else content)
            if bad:
                raise YamlError('a tab is not supported; use spaces' if bad.group() == '\t'
                                else 'a control character is not allowed')
            if not content or content.startswith('#'):
                continue
            if line.startswith(('---', '...', '%')):
                if started or line[:3] != '---' or not _only_comment(line[3:]):
                    raise YamlError('only one document, started by a line with --- alone, is supported')
                started = True
                continue
            started = True
            self.lines.append([len(line) - len(content), content.rstrip(' '), number])

    def peek(self):
        if self.at >= len(self.lines):
            return None
        self.number = self.lines[self.at][2]
        return self.lines[self.at]

    def document(self):
        self.split()
        if self.peek() is None:
            raise YamlError('the file is empty')
        value = self.node(self.lines[0][0], 0)
        if self.peek() is not None:
            raise YamlError('unexpected indentation or text')
        return value

    def node(self, indent, depth):
        if depth > _MAX_DEPTH:
            raise YamlError('nested too deeply')
        text = self.peek()[1]
        if text == '-' or text.startswith('- '):
            return self.sequence(indent, depth)
        if text[0] not in '[{' and self.split_key(text) is not None:
            return self.mapping(indent, depth)
        self.at += 1
        return self.inline(text, indent)

    def child(self, indent, depth, sequence_here=False):
        """The node below a key or dash without a value; None if there is none."""
        line = self.peek()
        if line is not None and (line[0] > indent or sequence_here and line[0] == indent
                                 and (line[1] == '-' or line[1].startswith('- '))):
            return self.node(line[0], depth + 1)
        return None

    def sequence(self, indent, depth):
        result = []
        while (line := self.peek()) is not None and line[0] == indent and (line[1] == '-' or line[1].startswith('- ')):
            rest = line[1][1:].lstrip(' ')
            if not rest or rest.startswith('#'):
                self.at += 1
                result.append(self.child(indent, depth))
            else:                           # what follows the dash is a node of its own, indented by its column
                line[0], line[1] = indent + len(line[1]) - len(rest), rest
                result.append(self.node(line[0], depth + 1))
        self.no_deeper(indent)
        return result

    def mapping(self, indent, depth):
        result = {}
        while (line := self.peek()) is not None and line[0] == indent:
            found = None if line[1] == '-' or line[1].startswith('- ') or line[1][0] in '[{' \
                else self.split_key(line[1])
            if found is None:
                raise YamlError('expected "key: value"')
            key, rest = _key(found[0], result), found[1]
            self.at += 1
            if _only_comment(rest):
                result[key] = self.child(indent, depth, sequence_here=True)
            else:
                result[key] = self.inline(rest.lstrip(' '), indent)
        self.no_deeper(indent)
        return result

    def no_deeper(self, indent):
        line = self.peek()
        if line is not None and line[0] > indent:
            raise YamlError('unexpected indentation; a value cannot continue on the next line')

    @staticmethod
    def split_key(text):
        """(key, the rest with its leading blank) of ``key: rest``, or None."""
        if text[0] in '"\'':
            key, end = _quoted(text, 0)
            tail = text[end:].lstrip(' ')
            return (key, tail[1:]) if tail == ':' or tail.startswith(': ') else None
        for match in re.finditer(r':(?= |$)| #', text):
            return (_scalar(text[:match.start()].rstrip(' ')), text[match.end():]) if match.group() == ':' else None
        return None

    def inline(self, text, indent):
        """The value on one line; only a flow collection can go on over the next ones, if they are indented more."""
        if text[0] in '[{':
            while True:
                try:
                    value, end = _flow(text, 0)
                    break
                except _Incomplete:
                    line = self.peek()
                    if line is None or line[0] <= indent:
                        raise YamlError('a [ or { is not closed') from None
                    text += '\n' + line[1]
                    self.at += 1
        elif text[0] in '"\'':
            value, end = _quoted(text, 0)
        else:
            comment = text.find(' #')
            plain = (text if comment < 0 else text[:comment]).rstrip(' ')
            if re.search(r':(?: |$)', plain):
                raise YamlError('a second ": " on one line; quote the value')
            return _scalar(plain)
        if not _only_comment(text[end:]):
            raise YamlError('unexpected text after a value')
        return value


def load_yaml(text):
    """The value of one YAML document in the subset that CamillaDSP profiles use, or YamlError with the line.

    Supported: comments, block and flow mappings and sequences, plain and quoted scalars on one line. Everything else
    (anchors, tags, block scalars, merge keys, tabs, several documents, words such as ``yes``) is refused, not guessed.
    """
    parser = _Yaml(text)
    try:
        return parser.document()
    except YamlError as error:
        raise YamlError(f'line {parser.number}: {error}') from None


# ---- files and placeholders ----------------------------------------------------------------------
TOKEN = re.compile(r'<[^<>\n]{1,64}>')
_HEX = 'a1' * 32


def read_text(path):
    """The text of a regular file of limited size."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('not a regular file')
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f'larger than {MAX_BYTES} bytes')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('not UTF-8 text') from None


def describe(error):
    """One line for a refusal. The validators name keys, never values."""
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    if isinstance(error, json.JSONDecodeError):
        return f'not valid JSON: {error}'
    if isinstance(error, RecursionError):
        return 'nested too deeply'
    if isinstance(error, (ValueError, PermissionError)):
        return str(error)
    return f'unusable structure ({type(error).__name__})'


def walk(value, path=()):
    """(path, item) of every value that is neither a dict nor a list."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from walk(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from walk(item, (*path, index))
    else:
        yield path, value


def placeholders(value):
    return [path for path, item in walk(value) if isinstance(item, str) and TOKEN.search(item)]


def dotted(path):
    return ''.join(f'[{part}]' if isinstance(part, int) else f'.{part if part.isprintable() else ascii(part)}'
                   for part in path).lstrip('.')


def replaced(value, sample, path=()):
    """A copy in which ``sample(path, text)`` has replaced every string with a placeholder."""
    if isinstance(value, dict):
        return {key: replaced(item, sample, (*path, key)) for key, item in value.items()}
    if isinstance(value, list):
        return [replaced(item, sample, (*path, index)) for index, item in enumerate(value)]
    return sample(path, value) if isinstance(value, str) and TOKEN.search(value) else value


# Only what identifies the DAC. Channels, format, outputs and layout have to be real: the comparison needs them.
POLICY_SAMPLES = {('identity', 'vendor'): '1a2b', ('identity', 'product'): '3c4d',
                  ('identity', 'serial'): 'SAMPLE-0001', ('identity', 'alsa_card'): 'SampleCard',
                  ('identity', 'pcm'): 0, ('identity', 'binding', 'value'): 'SAMPLE-0001',
                  ('identity', 'binding', 'path'): '1-2', ('device_uid',): 1002, ('device_gid',): 1003}


def policy_sample(path, text):
    sample = POLICY_SAMPLES.get(path)
    if sample is None:
        return text
    if isinstance(sample, int):
        return sample if TOKEN.fullmatch(text) else text
    return TOKEN.sub(sample, text)          # what surrounds the placeholder stays, and has to be valid


def boot_sample(root):
    """The replacement for audio-boot.json; ``root`` is the install root to use for ma_settings."""
    simple = {'parent_interface': 'eth0', 'carrier_mac': '02:00:00:00:00:01', 'receiver_binary_sha256': _HEX,
              'hostname': 'sample', 'address': '192.168.1.10/24'}

    def sample(path, text):
        key = path[-1]
        if key == 'sha256':
            return TOKEN.sub(_HEX, text)
        if key == 'carrier_image' or path[0] == 'images':
            if TOKEN.fullmatch(text):
                return 'sha256:' + _HEX
            return TOKEN.sub('sample', re.sub(r'(?<=sha256:)' + TOKEN.pattern, _HEX, text))
        if key in ('install_root', 'ma_settings', 'path'):
            whole = root if key == 'ma_settings' and isinstance(root, str) else '/srv/sample'
            return TOKEN.sub('sample', re.sub('^' + TOKEN.pattern, whole, text))
        return TOKEN.sub(simple[key], text) if key in simple else text
    return sample


# ---- report --------------------------------------------------------------------------------------
class Report:
    def __init__(self):
        self.checks = []

    def add(self, name, status, message):
        self.checks.append({'name': name, 'status': status, 'message': message})

    def verdict(self):
        return 'FAIL' if any(check['status'] == 'fail' for check in self.checks) else 'PASS'

    def as_dict(self, files):
        counts = {status: sum(check['status'] == status for check in self.checks)
                  for status in ('pass', 'warn', 'fail', 'skip')}
        return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
                'verdict': self.verdict(), 'ok': self.verdict() == 'PASS', 'counts': counts, 'files': files,
                'checks': self.checks}

    def text(self):
        lines = [f"[{check['status'].upper()}] {check['name']}: {check['message']}" for check in self.checks]
        return '\n'.join([*lines, '', f'Pre-flight: {self.verdict()}', SAFETY_RULE])


def load_strict(report, name, path):
    """(whether it was read, value) of a strict JSON file; a failure is already reported."""
    try:
        value = strict_json(read_text(path))
        for _ in walk(value):               # nested too deeply for the checks is a refusal too
            pass
        return True, value
    except Exception as error:  # noqa: BLE001 - whatever is in the file, it is a FAIL and not a crash
        report.add(name, 'fail', describe(error))
        return False, None


def validated(report, name, value, sample, check):
    """The value with samples in place of its placeholders if ``check`` accepts it, else None; both are reported."""
    try:
        found = placeholders(value)
        filled = replaced(value, sample)
        left = placeholders(filled)
        check(filled)
    except Exception as error:  # noqa: BLE001 - as above
        report.add(name, 'fail', describe(error))
        return None
    if left:
        report.add(name, 'fail', f"a placeholder is not possible here: {', '.join(map(dotted, left))}")
    if len(found) > len(left):
        report.add(name, 'warn', 'template placeholder, replace before install: '
                   + ', '.join(dotted(path) for path in found if path not in left))
    return None if left else filled


# ---- the four checks -----------------------------------------------------------------------------
def check_policy(report, path):
    """The validated device policy, or None."""
    name = 'device policy'
    read, value = load_strict(report, name, path)
    policy = validated(report, name, value, policy_sample, validate_policy) if read else None
    if policy is None:
        return None
    report.add(name, 'pass', f"valid version {policy['version']} structure")
    report.add('policy outputs', 'pass', f"{len(policy['outputs'])} outputs, sockets "
               f"{', '.join(map(str, policy['outputs']))} (from 1) of {policy['capabilities']['channels']} channels, "
               f'layout {policy_layout(policy)}')
    return policy


def check_pinned_files(config):
    """compose, environment and hook as audio_boot.load_config reads them; validate_config does not look inside."""
    if not isinstance(config['compose'], list) or not config['compose']:
        raise ValueError('compose: non-empty list of pinned files required')
    items = {'environment': config['environment'], 'hook': config['hook'],
             **{f'compose[{index}]': item for index, item in enumerate(config['compose'])}}
    for key, item in items.items():
        if not isinstance(item, dict) or not {'path', 'sha256'} <= set(item):
            raise ValueError(f'{key}: path and sha256 required')
        validate_absolute_path(item['path'], f'{key}.path')
        if type(item['sha256']) is not str or not SHA256.fullmatch(item['sha256']):
            raise ValueError(f'{key}.sha256: 64 lowercase hex characters required')


CAP_KEY = re.compile(r'(?:max_?)?play(?:back|ing)?_?(?:cap|limit|max|time|duration|timeout|deadline|seconds|minutes|hours)'
                     r'|max_?play')


def check_play_cap(report, config):
    """No boot key sets the play cap. If a file has one all the same, it must not promise more than the worker allows."""
    minutes, found = MAX_PLAY // 60, False
    for path, value in walk(config):
        key = str(path[-1]).lower() if path else ''
        if not CAP_KEY.match(key):
            continue
        found = True
        factor = 60 if 'hour' in key else 1 / 60 if 'second' in key or key.endswith('_s') else 1
        good = type(value) in (int, float) and 0 < value * factor <= minutes
        report.add('play cap', 'pass' if good else 'fail', f'{dotted(path)}: '
                   + ('within' if good else 'must be a number above 0 and within') + f' {minutes} minutes')
    if not found:
        report.add('play cap', 'pass', f'the {minutes // 60}-hour play cap ({minutes} minutes) is enforced by the '
                   'audio worker; it is not a boot-config key, so there is nothing to set here')


def check_boot(report, path):
    name = 'boot config'
    read, value = load_strict(report, name, path)
    if not read:
        return

    def check(config):
        validate_config(config)
        check_pinned_files(config)
    root = value.get('install_root') if isinstance(value, dict) else None
    if isinstance(root, str) and TOKEN.search(root):
        root = boot_sample(None)(('install_root',), root)
    if validated(report, name, value, boot_sample(root), check) is not None:
        report.add(name, 'pass', 'valid structure, bounds and pins')
    check_play_cap(report, value)


def load_profile(path):
    """The CamillaDSP configuration in a YAML or JSON file."""
    text = read_text(path)
    if Path(path).suffix.lower() == '.json' or text.lstrip().startswith('{'):
        value = strict_json(text)
    else:
        value = load_yaml(text)
    if not isinstance(value, dict):
        raise ValueError('a CamillaDSP configuration must be a mapping')
    if isinstance(value.get('config'), dict) and not {'devices', 'filters', 'mixers', 'pipeline'} & set(value):
        value = value['config']             # the wrapped form that lint_dsp_config takes too
    return value


def used_filters(config):
    """{name: definition} of the filters that a step which is not bypassed uses. Only for a config that was linted."""
    names = [name for step in config['pipeline'] if step['type'] == 'Filter' and not step.get('bypassed')
             for name in step['names']]
    return {name: config['filters'][name] for name in names}


def check_limiter(report, config, channels):
    """The range of the device worker. The linter itself only asks for 0 dBFS or below."""
    low, high = LIMITER_DB
    problems = []
    for name, item in used_filters(config).items():
        if item['type'] == 'Limiter':
            level = (item.get('parameters') or {}).get('clip_limit')
            if level is None or not low <= level <= high:
                problems.append(f'{name} has clip_limit ' + ('missing' if level is None else f'{level:g} dBFS'))
    problems += [f"output {channel['channel']} can reach {channel['limiter_ceiling_db']:g} dBFS behind its limiter"
                 for channel in channels
                 if channel['limiter_ceiling_db'] is not None and channel['limiter_ceiling_db'] > high]
    rule = f'{low:g} to {high:g} dBFS (rule of the audio worker, stricter than the linter)'
    if problems:
        report.add('dsp limiter range', 'fail', f"{'; '.join(problems)}; required: {rule}")
    else:
        report.add('dsp limiter range', 'pass', f'every limiter in use is within {rule}')


def check_eq(report, config):
    """No EQ band above 0 dB, as in the worker. The linter lets headroom cover a boost, with a warning."""
    problems = []
    for name, item in used_filters(config).items():
        parameters = item.get('parameters') or {}
        if item['type'] not in ('Biquad', 'BiquadCombo'):
            continue
        gains = [parameters.get(key) for key in ('gain', 'gls', 'gp1', 'gp2', 'gp3', 'ghs')]
        gains += parameters.get('gains') or []
        gains = [gain for gain in gains if type(gain) in (int, float)]
        if parameters.get('type') == 'Tilt':  # one end goes up by half of what the other goes down
            gains = [abs(gain) / 2 for gain in gains]
        if gains and max(gains) > 0:
            problems.append(f'{name} boosts by {max(gains):g} dB')
    if problems:
        report.add('dsp cut-only EQ', 'fail', '; '.join(problems) + '; EQ may only cut (0 dB or below)')
    else:
        report.add('dsp cut-only EQ', 'pass', 'no EQ filter in use has a gain above 0 dB')


def tweeter_outputs(config, policy, routed):
    """Indexes from 0 of the tweeters: the first two outputs of a bi-amp policy, and every output labelled as one."""
    found = {output - 1 for output in policy['outputs'][:2]} if policy and policy_layout(policy) == 'bi-amp' else set()
    labelled = {channel['channel'] for channel in routed if 'tweeter' in (channel['label'] or '').lower()}
    return sorted(found | labelled), sorted(labelled)


def check_profile(report, path, policy, biamp):
    """(configuration, routed output indexes) of a profile that can be evaluated, else (None, None)."""
    name = 'dsp profile'
    try:
        config = load_profile(path)
    except YamlError as error:
        report.add(name, 'fail', f'not valid or not supported YAML: {error}')
        return None, None
    except Exception as error:  # noqa: BLE001 - as above
        report.add(name, 'fail', describe(error))
        return None, None
    layout = policy_layout(policy)
    mode = 'biamp' if biamp else SPEAKER_MODES.get(layout)
    lint = lint_dsp_config(config, speaker_mode=mode)
    tweeters, labelled = tweeter_outputs(config, policy, lint['channels'])
    if mode == 'biamp' and tweeters:        # named outputs are checked better than guessed ones
        lint = lint_dsp_config(config, speaker_mode=mode, tweeter_channels=tweeters)
    report.add(name, 'fail' if lint['verdict'] == 'fail' else 'pass', f"linter verdict {lint['verdict'].upper()} "
               f"(speaker mode {mode or 'not known'})")
    for text in lint['violations']:
        report.add(name, 'fail', text)
    for text in lint['warnings']:
        report.add(name, 'warn', text)
    for check in lint['checks']:
        label = 'dsp ' + check['name'].replace('_', ' ')
        if check['status'] == 'pass':
            report.add(label, 'pass', check['message'])
        elif check['status'] == 'skipped':
            sub = check['name'] == 'subsonic_highpass' and (
                mode in ('2.1', '2.2') or any('sub' in (item['label'] or '').lower() for item in lint['channels']))
            report.add(label, 'warn' if sub else 'skip', check['message'] + (
                ' If the sub is ported, check it with garage-audio lint-dsp check --ported-sub-channel and '
                '--port-tuning-hz.' if sub else ''))
    if labelled and mode != 'biamp':
        report.add('dsp tweeter highpass', 'fail', f"output {', '.join(map(str, labelled))} is labelled as a tweeter, "
                   'but this is not checked as a bi-amp system: use --biamp and a policy with the layout bi-amp')
    if not lint['channels']:                # the linter could not evaluate it, and has said why
        return None, None
    if next(check for check in lint['checks'] if check['name'] == 'filters')['status'] != 'fail':
        check_limiter(report, config, lint['channels'])
        check_eq(report, config)
    devices = config.get('devices') if isinstance(config.get('devices'), dict) else {}
    for side in ('capture', 'playback'):
        device = (devices.get(side) or {}).get('device') if isinstance(devices.get(side), dict) else None
        if isinstance(device, str) and ('PLACEHOLDER' in device.upper() or TOKEN.search(device)):
            report.add(name, 'warn', f'devices.{side}.device: template placeholder, replace before use')
    return config, [channel['channel'] for channel in lint['channels']]


def check_channels(report, config, routed, policy, biamp):
    """The routing rule of audio_device.hardware_graph: socket N of the policy is channel N - 1 of the DSP."""
    name = 'channel map'
    if policy is None or config is None:
        report.add(name, 'skip', 'needs a valid device policy and a DSP profile that can be evaluated')
        return
    before = len(report.checks)
    outputs, layout, wanted = policy['outputs'], policy_layout(policy), policy['capabilities']
    if biamp and layout != 'bi-amp':
        report.add(name, 'fail', f'--biamp needs a policy with four outputs and the layout bi-amp; this one is {layout}')
    playback = (config.get('devices') or {}).get('playback')
    playback = playback if isinstance(playback, dict) else {}
    channels = playback.get('channels')
    if type(channels) is not int or channels < 1:
        report.add(name, 'fail', 'devices.playback.channels: a whole number is required')
        return
    if channels < max(outputs):
        report.add(name, 'fail', f'the profile plays {channels} channels, but the policy uses output socket '
                   f'{max(outputs)}; at least {max(outputs)} channels are needed')
    if channels > wanted['channels']:
        report.add(name, 'fail', f"the profile plays {channels} channels, but the DAC of the policy has "
                   f"{wanted['channels']}")
    silent = [output for output in outputs if output <= channels and output - 1 not in routed]
    if silent:
        report.add(name, 'fail', f"the profile sends nothing to output socket {', '.join(map(str, silent))} of the policy")
    extra = [index + 1 for index in routed if index + 1 not in outputs]
    if extra:
        text = f"the profile also feeds output socket {', '.join(map(str, extra))}, which the policy does not declare"
        if len(outputs) < max(POLICY_OUTPUTS):
            report.add(name, 'fail', text)
        else:                               # no policy can declare more than four
            report.add(name, 'warn', f'{text}. A policy holds at most {max(POLICY_OUTPUTS)} outputs and the audio '
                       'worker refuses such a map: this fits only a CamillaDSP that you run yourself, and nothing '
                       'here checks the wiring of the extra sockets')
    if not any(check['status'] == 'fail' for check in report.checks[before:]):
        report.add(name, 'pass', f"{channels} playback channels cover the policy's output sockets "
                   f"{', '.join(map(str, outputs))} (DSP channels {', '.join(str(item - 1) for item in outputs)})")
    if channels < wanted['channels']:
        report.add(name, 'warn', f"the profile opens {channels} channels and the DAC mode of the policy has "
                   f"{wanted['channels']}: set devices.playback.channels, and the outputs of the last mixer, to "
                   f"{wanted['channels']} for this DAC")
    rate = config['devices'].get('samplerate')
    if rate is not None and rate != wanted['samplerate']:
        report.add(name, 'warn', f"the profile runs at {rate} Hz and the policy at {wanted['samplerate']} Hz")
    expected = alsa_to_camilla_format(wanted['format'])
    if playback.get('format') not in (None, expected):
        report.add(name, 'warn', f'the profile and the policy have different sample formats; the policy needs {expected}')


def preflight(device_policy, boot_config, dsp_profile, biamp=False):
    """The Report of all checks. Never raises for what is in the files."""
    report = Report()
    policy = check_policy(report, device_policy)
    check_boot(report, boot_config)
    config, routed = check_profile(report, dsp_profile, policy, biamp)
    check_channels(report, config, routed, policy, biamp)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__.split('\n\n')[0], epilog='Exit status: 0 PASS (warnings allowed), 1 FAIL, 2 usage error.')
    parser.add_argument('--device-policy', required=True, metavar='PATH', help='candidate docker-device.json')
    parser.add_argument('--boot-config', required=True, metavar='PATH', help='candidate audio-boot.json')
    parser.add_argument('--dsp-profile', required=True, metavar='PATH', help='CamillaDSP profile, YAML or JSON')
    parser.add_argument('--biamp', action='store_true',
                        help='check as an active bi-amp system; without it, the layout of the policy decides')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    args = parser.parse_args(argv)
    report = preflight(args.device_policy, args.boot_config, args.dsp_profile, args.biamp)
    if args.json:
        print(json.dumps(report.as_dict({'device_policy': args.device_policy, 'boot_config': args.boot_config,
                                         'dsp_profile': args.dsp_profile}), indent=2))
    else:
        print(report.text())
    return 0 if report.verdict() == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
