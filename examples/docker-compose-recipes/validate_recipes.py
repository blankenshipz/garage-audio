#!/usr/bin/env python3
"""Check every Compose recipe (*.yml, *.yaml) in this directory. Starts nothing and contacts nothing.

    python3 examples/docker-compose-recipes/validate_recipes.py [DIRECTORY]

Standard library only. The recipes are read with a small, strict parser for the YAML subset that they use; anything
outside it (tabs, anchors, tags, repeated keys, multi-line plain text) is an error, not a guess. If PyYAML is installed,
it must read each file too and find the same services.

Checked: services, images, ports, mounts, restart policies and references between them; no privileged mode, Docker socket
or host namespaces; no credentials, addresses, home directories, accounts or MAC addresses in a recipe or in a
Markdown file next to it. Inside the repository, the container environment names and literal images must also exist there.
It does not replace "docker compose config", and does not prove that a recipe runs. Exit status: 0, or 1 with the problems.
"""
import ipaddress
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
DOCUMENTATION = [ipaddress.ip_network(net) for net in ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24')]
IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w]|\.\d)')
IPV6 = re.compile(r'(?<![\w:])(?:f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):[0-9a-f:]+', re.I)
HOST_VALUES = {
    'home directory': re.compile(r'/(?:home|Users)/[\w.-]+', re.I),
    'MAC address': re.compile(r'(?<![\w:-])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![\w:-])', re.I),
    'account name': re.compile(r'(?<![\w./@$}>-])[a-z_][\w.-]*@(?!sha256:)[a-z0-9][\w.-]*', re.I),
    'tailnet name': re.compile(r'[\w-]+\.ts\.net\b', re.I),
}
SECRETS = {
    'private key': re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY'),
    'provider credential': re.compile(r'\b(?:sk-[\w-]{16,}|gh[opsu]_\w{20,}|github_pat_\w{20,}|tskey-[\w-]{8,}|AKIA[0-9A-Z]{16}'
                                      r'|xox[abprs]-[\w-]{10,}|AIza[\w-]{30,}|eyJ[\w-]{10,}\.[\w-]{10,})'),
    'bearer token': re.compile(r'\bBearer\s+(?![<$])[\w.~+/=-]{16,}', re.I),
    'password in a URL': re.compile(r'://[^\s/:@$<]+:[^\s/@$<]+@'),
}
# 32 or more characters with upper case, lower case and a digit look like a generated token.
RANDOM = re.compile(r'(?<![\w/.-])(?=[\w-]*[a-z])(?=[\w-]*[A-Z])(?=[\w-]*\d)[A-Za-z0-9_-]{32,}(?![\w/.-])')
SECRET_NAME = re.compile(r'(?:^|_)(?:TOKEN|PASSWORD|PASSWD|SECRET|KEY|COOKIE|CREDENTIALS?)$', re.I)
# A default inside ${NAME:-default} is a literal too; a bare variable, or one with an empty default or a message, is not.
VARIABLE = re.compile(r'\$\{[A-Za-z_]\w*(?::?-|:?\?[^{}]*)?\}')
IMAGE_VARIABLE = re.compile(r'\$\{[A-Za-z_]\w*:\?[^{}]+\}')
PINNED = re.compile(r'[^\s@$]+@sha256:[0-9a-f]{64}')
PORT = re.compile(r'(127\.0\.0\.1|\$\{[A-Za-z_]\w*:\?[^{}]+\}):\d{1,5}:\d{1,5}(?:/(?:tcp|udp))?')
NUMERIC_USER = re.compile(r'\d+(?::\d+)?')
TOP_LEVEL = {'name', 'services', 'networks', 'volumes', 'configs'}
SERVICE_KEYS = {
    'cap_add', 'cap_drop', 'command', 'configs', 'depends_on', 'devices', 'entrypoint', 'environment', 'extra_hosts',
    'group_add', 'image', 'init', 'network_mode', 'networks', 'pids_limit', 'ports', 'profiles', 'read_only', 'restart',
    'security_opt', 'stop_grace_period', 'tmpfs', 'user', 'volumes'}
INIT_CAPABILITIES = {'CHOWN', 'FOWNER', 'DAC_OVERRIDE'}  # audio-volume-init in compose.audio.yaml


class RecipeError(ValueError):
    pass


# ---- A strict parser for a small part of YAML --------------------------------------------------
def split_outside(text, separator):
    """Split at ``separator`` outside quotes, brackets and ${...}."""
    parts, start, depth, quote, index = [], 0, 0, None, 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == '\\' and quote == '"':
                index += 1
            elif char == quote:
                quote = None
        elif char in '"\'' and not text[start:index].strip(' [{,:'):
            quote = char
        elif char in '[{':
            depth += 1
        elif char in ']}':
            depth -= 1
        elif depth == 0 and text.startswith(separator, index):
            parts.append(text[start:index])
            index += len(separator)
            start = index
            continue
        index += 1
    if quote or depth:
        raise RecipeError('unclosed quote or bracket')
    return parts + [text[start:]]


def split_key(text):
    """(key, rest) of a mapping entry, or None."""
    if text[0] in '[{':
        return None
    if text.endswith(':') and len(split_outside(text, ': ')) == 1:
        return scalar(text[:-1]), ''
    parts = split_outside(text, ': ')
    return (scalar(parts[0]), text[len(parts[0]) + 2:].strip()) if len(parts) > 1 else None


def scalar(text):
    text = text.strip()
    if text[:1] == '"':
        match = re.fullmatch(r'"((?:[^"\\]|\\["\\])*)"', text)
        if not match:
            raise RecipeError(f'unsupported quoted text: {text[:40]}')
        return re.sub(r'\\(.)', r'\1', match[1])
    if text[:1] == "'":
        if not re.fullmatch(r"'(?:[^']|'')*'", text):
            raise RecipeError(f'unsupported quoted text: {text[:40]}')
        return text[1:-1].replace("''", "'")
    if text[:1] in tuple('&*!|>%@`') or text in ('-', '?') or text.startswith('? '):
        raise RecipeError(f'unsupported YAML: {text[:40]}')
    if text.lower() in ('', '~', 'null'):
        return None
    if text.lower() in ('true', 'yes', 'on', 'false', 'no', 'off'):
        return text.lower() in ('true', 'yes', 'on')
    return int(text) if re.fullmatch(r'-?(?:0|[1-9]\d*)', text) else text


def inline(text):
    """A flow sequence, a flow mapping or a scalar."""
    text = text.strip()
    for opening, closing in ('[]', '{}'):
        if text.startswith(opening):
            if not text.endswith(closing):
                raise RecipeError(f'unclosed {opening}')
            items = [item.strip() for item in split_outside(text[1:-1], ',')]
            if items == ['']:
                items = []
            if '' in items:
                raise RecipeError('empty entry')
            if opening == '[':
                return [inline(item) for item in items]
            pairs = [split_key(item) for item in items]
            if None in pairs or len({key for key, _ in pairs}) != len(pairs):
                raise RecipeError('invalid or repeated key')
            return {key: inline(value) for key, value in pairs}
    return scalar(text)


def without_comment(line):
    quote = None
    for index, char in enumerate(line):
        if quote:
            quote = None if char == quote else quote
        elif char in '"\'' and (index == 0 or line[index - 1] in ' [{,'):
            quote = char
        elif char == '#' and (index == 0 or line[index - 1] == ' '):
            return line[:index].rstrip()
    return line.rstrip()


class Parser:
    def __init__(self, text):
        self.lines, self.index = text.split('\n'), 0

    def peek(self):
        """(indent, text) of the next line with content, or None."""
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if '\t' in line:
                raise RecipeError('tab')
            text = without_comment(line)
            if text.strip():
                return len(text) - len(text.lstrip()), text.strip()
            self.index += 1
        return None

    def parse(self):
        try:
            if self.peek() is None:
                raise RecipeError('empty file')
            value = self.block(0)
            if self.peek() is not None:
                raise RecipeError('wrong indentation')
            return value
        except RecipeError as error:
            raise RecipeError(f'line {min(self.index + 1, len(self.lines))}: {error}') from None

    def literal(self, parent):
        self.index += 1
        kept = []
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if line.strip() and len(line) - len(line.lstrip()) <= parent:
                break
            kept.append(line)
            self.index += 1
        indents = [len(line) - len(line.lstrip()) for line in kept if line.strip()]
        if not indents:
            raise RecipeError('empty text block')
        return '\n'.join(line[indents[0]:] for line in kept).rstrip('\n') + '\n'

    def value(self, rest, indent):
        """The value after "key:" at ``indent``; the current line is still the key's."""
        if rest == '|':
            return self.literal(indent)
        self.index += 1
        following = self.peek()
        if rest:
            if following and following[0] > indent:
                raise RecipeError('wrong indentation or text over several lines')
            return inline(rest)
        if following and (following[0] > indent or following[0] == indent and following[1].startswith('- ')):
            return self.block(following[0])
        return None

    def block(self, indent):
        if self.peek()[0] != indent:
            raise RecipeError('wrong indentation')
        sequence = self.peek()[1].startswith('- ')
        items, mapping = [], {}
        while (current := self.peek()) and current[0] == indent and current[1].startswith('- ') is sequence:
            text = current[1]
            if sequence:
                body = text[2:].strip()
                inner = indent + len(text) - len(body)
                if split_key(body):
                    self.lines[self.index] = ' ' * inner + body  # a mapping that begins on the line of the dash
                    items.append(self.block(inner))
                else:
                    items.append(self.value(body, indent))
                continue
            pair = split_key(text)
            if pair is None:
                raise RecipeError(f'"key: value" expected: {text[:40]}')
            if pair[0] in mapping:
                raise RecipeError(f'repeated key: {pair[0]}')
            mapping[pair[0]] = self.value(pair[1], indent)
        if (following := self.peek()) and following[0] > indent:
            raise RecipeError('wrong indentation')
        return items if sequence else mapping


# ---- Checks ------------------------------------------------------------------------------------
def host_problems(text):
    """Host values and credentials anywhere in a file, comments included. Never prints a credential."""
    for number, line in enumerate(text.splitlines(), 1):
        for match in IPV4.finditer(line):
            try:
                address = ipaddress.ip_address(match[0])
            except ValueError:
                continue
            if not (address.is_loopback or address.is_unspecified or any(address in net for net in DOCUMENTATION)):
                yield f'line {number}: IP address: {address}'
        if IPV6.search(line):
            yield f'line {number}: private IPv6 address'
        for what, pattern in HOST_VALUES.items():
            if match := pattern.search(line):
                yield f'line {number}: {what}: {match[0]}'
        for what, pattern in {**SECRETS, 'random text like a token': RANDOM}.items():
            if pattern.search(line):
                yield f'line {number}: {what}'


def environment(service):
    env = service.get('environment') or {}
    if isinstance(env, list):
        env = dict(str(item).partition('=')[::2] for item in env)
    return env


def names(value):
    return [str(item) for item in value or ()]


def references(service):
    """(kind, name) of the top-level entries and services that a service needs."""
    yield from (('networks', name) for name in names(service.get('networks')))
    yield from (('services', name) for name in names(service.get('depends_on')))
    for config in service.get('configs') or ():
        yield 'configs', config.get('source') if isinstance(config, dict) else config
    for mount in names(service.get('volumes')):
        source = VARIABLE.sub('/variable', mount).split(':')[0]
        if not source.startswith('/'):
            yield 'volumes', source
    if str(service.get('network_mode', '')).startswith('service:'):
        yield 'services', service['network_mode'].partition(':')[2]


def service_problems(service):
    for key in sorted(set(service) - SERVICE_KEYS):  # privileged, pid, ipc, build, env_file, cgroup rules and so on
        yield f'"{key}" is not allowed in a recipe'
    image = str(service.get('image') or '')
    if not (IMAGE_VARIABLE.fullmatch(image) or PINNED.fullmatch(image)):
        yield 'image must be a required variable, ${NAME:?message}, or pinned by sha256 digest'
    if service.get('restart') not in ('no', 'unless-stopped'):
        yield 'restart must be "no" (in quotes) or unless-stopped'
    if service.get('devices') and service.get('restart') != 'no':
        yield 'a service with a device needs restart: "no"'
    if service.get('devices') and not service.get('profiles'):
        yield 'a service with a device needs a profile, so that a plain "up" does not start it'
    for device in names(service.get('devices')):
        if not device.startswith('${'):
            yield f'device must be a variable: {device}'
    if 'user' in service and not NUMERIC_USER.fullmatch(str(service['user'])):
        yield 'user must be numeric'
    if 'no-new-privileges:true' not in names(service.get('security_opt')) and service.get('network_mode') != 'none':
        yield 'security_opt must have no-new-privileges:true'
    if any(option != 'no-new-privileges:true' for option in names(service.get('security_opt'))):
        yield 'security_opt may only have no-new-privileges:true'
    if set(names(service.get('cap_add'))) - INIT_CAPABILITIES:
        yield 'cap_add has more than the volume initializer needs'
    mode = str(service.get('network_mode', 'none'))
    if mode != 'none' and not mode.startswith('service:'):
        yield f'network_mode {mode} is not allowed'
    for port in names(service.get('ports')):
        if not PORT.fullmatch(port):
            yield f'port must be on 127.0.0.1 or a required variable: {port}'
    for mount in names(service.get('volumes')):
        if re.search(r'docker\.sock|containerd', mount):
            yield 'the Docker socket must not be mounted'
        if re.match(r'/(?:dev|proc|sys|etc|var|run)?(?:/|:)', mount) and not mount.endswith(':ro'):
            yield f'host path must be read-only: {mount}'
    for name, value in environment(service).items():
        if SECRET_NAME.search(str(name)) and VARIABLE.sub('', str(value or '')):
            yield f'environment {name} has a literal value; use a private file'


def structure_problems(recipe):
    if not isinstance(recipe, dict) or not isinstance(recipe.get('services'), dict) or not recipe['services']:
        yield 'no services'
        return
    for key in sorted(set(map(str, recipe)) - TOP_LEVEL):
        yield f'unknown top-level key "{key}"'
    for name, service in recipe['services'].items():
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', str(name)) or not isinstance(service, dict):
            yield f'service {name}: invalid name or definition'
            continue
        try:
            for problem in service_problems(service):
                yield f'service {name}: {problem}'
            for kind, target in references(service):
                if target not in (recipe.get(kind) or {}):
                    yield f'service {name}: {target} is not in "{kind}"'
        except (AttributeError, TypeError, ValueError) as error:
            yield f'service {name}: malformed definition ({error})'


def repository_problems(recipe, root):
    """Names that the repository's own Compose files and application do not have."""
    compose = '\n'.join(path.read_text(encoding='utf-8') for path in sorted(root.glob('compose*.yaml')))
    code = '\n'.join(path.read_text(encoding='utf-8') for path in sorted((root / 'garage_audio').rglob('*.py')))
    for name, service in recipe['services'].items():
        image = str(service.get('image'))
        if not image.startswith('${') and image not in compose:
            yield f'service {name}: image is not in a compose*.yaml file of the repository'
        for variable in environment(service):
            if not re.search(rf'\b{re.escape(str(variable))}\b', compose + code):
                yield f'service {name}: nothing in the repository uses the environment name {variable}'


def check(path, root=None):
    text = path.read_text(encoding='utf-8')
    problems = list(host_problems(text))
    if path.suffix == '.md':
        return problems
    try:
        recipe = Parser(text).parse()
    except RecipeError as error:
        return problems + [str(error)]
    structure = list(structure_problems(recipe))
    if root and not structure:
        structure = list(repository_problems(recipe, root))
    problems += structure
    try:
        import yaml
    except ImportError:
        return problems
    try:
        if list(yaml.safe_load(text)['services']) != list(recipe['services']):
            problems.append('PyYAML finds other services than the built-in parser')
    except (yaml.YAMLError, KeyError, TypeError) as error:
        problems.append(f'PyYAML cannot read it: {error}')
    return problems


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    directory = Path(arguments[0]).resolve() if arguments else HERE
    recipes = sorted([*directory.glob('*.yml'), *directory.glob('*.yaml')])
    if not recipes:
        print(f'FAIL: no recipes in {directory}')
        return 1
    root = HERE.parents[1]
    if not (root / 'compose.yaml').is_file() or not (root / 'garage_audio').is_dir():
        root = None
        print('note: outside the repository, so names are not compared with it')
    failed = False
    for path in [*recipes, *sorted(directory.glob('*.md'))]:
        problems = check(path, root)
        failed |= bool(problems)
        print(f'{"FAIL" if problems else "ok"}: {path.name}')
        for problem in problems:
            print(f'  {problem}')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
