#!/usr/bin/env python3
"""Check the Home Assistant blueprints in this directory. Standard library only; opens no network connection.

    python3 examples/home-assistant-automations/validate_automations.py [DIRECTORY]

Exit 0: all checks passed. Exit 1: at least one problem, listed on stdout.

The files are read with a small parser for the part of YAML that they use. Anything outside that part is an error, not
a guess. When PyYAML is installed, it must read the same data. This is not Home Assistant's own configuration check.
"""
import pathlib
import re
import sys

FILES = ('01-garage-door-scene-switch.yaml', '02-shop-tool-auto-duck.yaml', '03-quiet-hours-neighbor-mode.yaml',
         '04-idle-and-playcap-guard.yaml')
CUT_DB, LIMITER_DBFS, MAX_MINUTES = (-12.0, 0.0), (-12.0, -0.1), 240
# Every action that the blueprints may call. None starts playback; volume_set is checked separately.
ACTIONS = {'persistent_notification.create', *('rest_command.garage_audio_' + name for name in (
    'scene_apply', 'stop', 'playback_pause', 'volume_get', 'volume_set', 'config_get'))}
FORBIDDEN = [(re.compile(pattern, re.I), text) for pattern, text in (
    (r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])', 'IP address'),
    (r'(?<![\d.])(?:100|10|192\.168)\.(?:\d{1,3}|x)\.', 'private LAN or tailnet address'),
    (r'\bhttps?://', 'URL; addresses belong in the rest_command file'),
    (r'\.ts\.net\b', 'tailnet name'),
    (r'\bbearer\s+\S|\beyJ[\w-]{10,}|\b(?:sk|ghp|gho|xox[bap])[-_]\w{10,}', 'token'),
    (r'(?<![\w/+-])(?=[\w+-]*\d)[\w+-]{32,}', 'long random string'),
    (r'''^\s*["']?[\w-]*(?:password|passwd|token|secret|cookie|csrf|api_?key)[\w-]*["']?\s*:''', 'credential field'),
    (r'!secret\b', '!secret; it belongs in the rest_command file'),
    (r'playback[._]play\b|playback_(?:next|previous|source_switch|group_set)\b|dsp\.unmute|\bmedia_player\.',
     'operation that can start sound'),
)]
KEY = re.compile(r'''("[^"]*"|'[^']*'|[A-Za-z_][\w .-]*):(?:\s+(.*))?$''')
NUMBER = re.compile(r'-?\d+(?:\.\d+)?')


class YamlError(ValueError):
    pass


class Input(str):
    """The value of an !input tag."""


def scalar(text, number):
    if text.startswith('!input '):
        return Input(text[7:].strip())
    if text[0] == '"':
        if not re.fullmatch(r'"[^"\\]*"', text):
            raise YamlError(f'line {number}: unsupported double-quoted text')
        return text[1:-1]
    if text[0] == "'":
        if not re.fullmatch(r"'(?:[^']|'')*'", text):
            raise YamlError(f'line {number}: unsupported single-quoted text')
        return text[1:-1].replace("''", "'")
    if text[0] == '[':
        if text[-1] != ']':
            raise YamlError(f'line {number}: a flow list must end on its line')
        inner = text[1:-1].strip()
        return [scalar(part.strip() or '!', number) for part in inner.split(',')] if inner else []
    if text[0] in '{}&*!|>%@`],?#' or ': ' in text or text.endswith(':'):
        raise YamlError(f'line {number}: unsupported or ambiguous value: {text[:40]}')
    if NUMBER.fullmatch(text):
        return float(text) if '.' in text else int(text)
    if text.lower() in ('true', 'false'):
        return text.lower() == 'true'
    if text.lower() in ('yes', 'no', 'on', 'off'):
        raise YamlError(f'line {number}: quote {text}')
    return None if text in ('null', '~') else text


class Parser:
    def __init__(self, text):
        self.lines, self.at = [], 0
        for number, raw in enumerate(text.split('\n'), 1):
            if '\t' in raw:
                raise YamlError(f'line {number}: tab')
            self.lines.append([len(raw) - len(raw.lstrip(' ')), raw.strip(), number])

    def peek(self):
        while self.at < len(self.lines) and (not self.lines[self.at][1] or self.lines[self.at][1][0] == '#'):
            self.at += 1
        return self.lines[self.at] if self.at < len(self.lines) else (-1, '', 0)

    def document(self):
        value = self.block(self.peek()[0])
        if self.peek()[0] != -1:
            raise YamlError(f'line {self.peek()[2]}: wrong indentation')
        return value

    def block(self, indent):
        is_list = self.peek()[1].startswith('- ')
        result = [] if is_list else {}
        while self.peek()[0] == indent and self.peek()[1].startswith('- ') == is_list:
            line = self.peek()
            if is_list:
                rest = line[1][2:].lstrip()
                inner = indent + len(line[1]) - len(rest)
                if rest[0] not in '"\'' and KEY.match(rest):
                    line[0], line[1] = inner, rest  # the item is a mapping that starts on this line
                    result.append(self.block(inner))
                else:
                    self.at += 1
                    result.append(scalar(re.sub(r'\s+#.*$', '', rest), line[2]))
                continue
            match = KEY.match(line[1])
            if not match:
                raise YamlError(f'line {line[2]}: expected "key: value"')
            key = match[1].strip('"\'')
            if key in result:
                raise YamlError(f'line {line[2]}: duplicate key {key}')
            self.at += 1
            result[key] = self.value(match[2] or '', indent, line[2])
        return result

    def value(self, text, indent, number):
        if text == '>-':
            return self.folded(indent, number)
        if text and text[0] not in '"\'':
            text = re.sub(r'(?:^|\s+)#.*$', '', text)
        if text:
            return scalar(text, number)
        following = self.peek()
        if following[0] > indent or (following[0] == indent and following[1].startswith('- ')):
            return self.block(following[0])
        return None

    def folded(self, indent, number):
        first, parts = None, []
        while self.at < len(self.lines) and self.lines[self.at][1] and self.lines[self.at][0] > indent:
            found, text, _ = self.lines[self.at]
            first = found if first is None else first
            if found < first:
                raise YamlError(f'line {number}: uneven folded text')
            # YAML keeps the line break and the spaces around a line that is indented further.
            parts.append((' ' * (found - first)) + text)
            self.at += 1
        if not parts:
            raise YamlError(f'line {number}: empty folded text')
        result = parts[0]
        for before, part in zip(parts, parts[1:]):
            result += ('\n' if part[0] == ' ' or before[0] == ' ' else ' ') + part
        return result


def with_pyyaml(text):
    """The same text read by PyYAML, or None when it is not installed."""
    try:
        import yaml
    except ImportError:
        return None

    class Loader(yaml.SafeLoader):
        pass
    Loader.add_constructor('!input', lambda loader, node: Input(loader.construct_scalar(node)))
    try:
        return yaml.load(text, Loader)
    except yaml.YAMLError as error:
        raise YamlError(f'PyYAML: {error}') from None


def walk(value, path=()):
    yield path, value
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, item in items:
        yield from walk(item, (*path, key))


def structure(data):
    if not isinstance(data, dict):
        yield 'the file is not a mapping'
        return
    if not isinstance(data.get('alias'), str) or not data['alias']:
        yield 'alias is missing'
    for names in (('triggers', 'trigger'), ('actions', 'action')):
        found = [data[name] for name in names if name in data]
        if len(found) != 1 or not isinstance(found[0], list) or not found[0]:
            yield f'needs exactly one non-empty list: {" or ".join(names)}'
        elif not all(isinstance(item, dict) for item in found[0]):
            yield f'{names[0]}: every entry must be a mapping'
    blueprint = data.get('blueprint')
    if not isinstance(blueprint, dict) or not blueprint.get('name') or blueprint.get('domain') != 'automation':
        yield 'blueprint needs a name and domain: automation'
        return
    declared = blueprint.get('input')
    if not isinstance(declared, dict) or not all(isinstance(v, dict) and 'selector' in v for v in declared.values()):
        yield 'blueprint: every input needs a selector'
        return
    used = {str(value) for _, value in walk(data) if isinstance(value, Input)}
    for name in sorted(used ^ set(declared)):
        yield f'input {name} is ' + ('declared but not used' if name in declared else 'used but not declared')


def secrets(text):
    for number, line in enumerate(text.split('\n'), 1):
        for pattern, name in FORBIDDEN:
            if pattern.search(line):
                yield f'line {number}: {name}'


def limits(name):
    """The allowed range for a field with this name, or None."""
    if 'limiter' in name:
        return LIMITER_DBFS
    if name == 'gain' or name.endswith(('_db', '_dbfs', '_gain')):
        return CUT_DB
    if name.endswith(('_minutes', '_min')) or name == 'minutes':
        return 0, MAX_MINUTES
    return (0, 100) if name.endswith('_pct') else None


def safety(data):
    for path, value in walk(data):
        key = path[-1] if path else None
        if key == 'action' and isinstance(value, str) and value not in ACTIONS:
            yield f'action {value} is not on the list of allowed actions'
        if key in ('service', 'service_template') or (key == 'action' and isinstance(value, Input)):
            yield f'{".".join(map(str, path))}: write actions as "action: name"'
        if isinstance(value, dict) and value.get('action') == 'rest_command.garage_audio_volume_set':
            level = (value.get('data') or {}).get('level')
            if not re.fullmatch(r'\{\{ \[level, \w+\] \| min \| int \}\}', str(level)):
                yield 'volume_set must send the lower of the present level and the ceiling'
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        # The default, min and max of an input count as values of that input.
        names = [part for part in path if isinstance(part, str) and limits(part)]
        # "min" and "max" of a selector are not fields of their own.
        if not names or key == 'step':
            continue
        low, high = limits(names[-1])
        if not low <= value <= high:
            yield f'{".".join(map(str, path))}: {value} is outside {low:g} to {high:g}'


def check(path):
    try:
        text = path.read_text(encoding='utf-8')
        data = Parser(text).document()
        second = with_pyyaml(text)
        if second is not None and second != data:
            raise YamlError('PyYAML reads the file differently')
    except (OSError, UnicodeError, ValueError) as error:
        return {'YAML': [str(error)]}
    problems = {'YAML': [], 'structure': list(structure(data)), 'secrets': list(secrets(text)), 'limits': []}
    if not problems['structure']:
        problems['limits'] = list(safety(data))
    return problems


def main(arguments):
    if len(arguments) > 1 or (arguments and arguments[0].startswith('-')):
        print(__doc__.strip())
        return 0 if arguments in (['-h'], ['--help']) else 2
    folder = pathlib.Path(arguments[0]) if arguments else pathlib.Path(__file__).resolve().parent
    found = {path.name for pattern in ('*.yaml', '*.yml') for path in folder.glob(pattern)}
    failed = 0
    for name in sorted(found | set(FILES)):
        problems = check(folder / name)
        bad = [f'{group}: {text}' for group, texts in problems.items() for text in texts]
        failed += bool(bad)
        print(f'{"FAIL" if bad else "ok  "} {name}' + ('' if bad else ': ' + ', '.join(problems)))
        for text in bad:
            print(f'       {text}')
    print(f'{failed} file(s) with problems.' if failed else
          f'All {len(found)} blueprints passed: cuts {CUT_DB[0]:g} to {CUT_DB[1]:g} dB, limiter {LIMITER_DBFS[0]:g} to '
          f'{LIMITER_DBFS[1]:g} dBFS, times up to {MAX_MINUTES} min.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
