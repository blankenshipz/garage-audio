#!/usr/bin/env python3
"""Check the MCP client config kit and the quickstart against the live ops MCP tool registry.

Standard library only; reads the source tree, starts no server and contacts nothing. It checks
that every JSON file of the kit parses, that the client templates have the expected shape and use
only the documented placeholders, that no kit file holds a host-specific value, that the sample
prompts name real ops tools with the right access class and valid example arguments, and that the
tool names in the quickstart and the README exist.

Exit status: 0 if everything is consistent, 1 with one line per problem otherwise.
"""
import ipaddress
import json
from pathlib import Path
import re
import runpy
import sys

KIT = Path(__file__).resolve().parent
ROOT = KIT.parents[1]
GUIDE = ROOT / 'docs' / 'AI_AGENT_AND_MCP_QUICKSTART.md'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

URL = 'http://<GARAGE_HOST>:8766/mcp'
BEARER = 'Bearer <TOKEN>'
PLACEHOLDERS = {'<GARAGE_HOST>', '<TOKEN>', '<CHECKOUT_PATH>', '<CONFIG_PATH>'}
HTTP_ENTRY = {'url': URL, 'headers': {'Authorization': BEARER}}
SSH_ENTRY = {'command': 'ssh', 'args': [
    '-T', '-o', 'BatchMode=yes', '<GARAGE_HOST>',
    'exec <CHECKOUT_PATH>/.venv/bin/python -m garage_audio.ops_mcp --config <CONFIG_PATH>']}
# The whole expected content of each template, so that no unknown key can slip in.
TEMPLATES = {
    'claude-desktop.json': {'mcpServers': {'garage-audio-ops': {
        'command': 'npx',
        'args': ['-y', 'mcp-remote', URL, '--header', 'Authorization:${AUTH_HEADER}'],
        'env': {'AUTH_HEADER': BEARER}}}},
    'cursor-mcp.json': {'mcpServers': {'garage-audio-ops': HTTP_ENTRY}},
    'opencode-mcp.json': {'$schema': 'https://opencode.ai/config.json', 'mcp': {'servers': {
        'garage-audio-ops': {'type': 'remote', 'url': URL, 'oauth': False,
                             'headers': {'Authorization': BEARER}}}}},
    'generic-mcp-client.json': {'mcpServers': {'garage-audio-ops-http': HTTP_ENTRY,
                                               'garage-audio-ops-ssh': SSH_ENTRY}},
}
PROMPTS = 'sample-agent-prompts.json'
REQUIRED_PROMPT_KEYS = {'id', 'prompt', 'tools', 'access', 'expect'}

IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w]|\.\d)')
HOME_PATH = re.compile(r'(?:/(?:home|Users)/|[A-Za-z]:\\+Users\\+)[A-Za-z0-9_.-]+')
MAC = re.compile(r'(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])')
# Known key prefixes, long hex, long mixed-case strings with digits, and a literal bearer value.
TOKENS = (
    re.compile(r'\b(?:sk-|ghp_|gho_|github_pat_|xox[baprs]-|eyJ)[A-Za-z0-9_-]{16,}'),
    re.compile(r'\b[0-9a-fA-F]{32,}\b'),
    re.compile(r'(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])'
               r'[A-Za-z0-9_-]{24,}(?![A-Za-z0-9_-])'),
    re.compile(r'Bearer\s+[A-Za-z0-9._~+/=-]{16,}'),
)


def display(path):
    return path.relative_to(ROOT).as_posix()


def strict_json(text):
    """json.loads that also refuses duplicate keys, NaN and Infinity."""
    def pairs(items):
        keys = [key for key, _ in items]
        if len(keys) != len(set(keys)):
            raise ValueError('duplicate key')
        return dict(items)

    def constant(name):
        raise ValueError(f'{name} is not JSON')

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


def same(left, right):
    """Equality that also tells False from 0."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def check_template(name, data, problems):
    where = f'{display(KIT)}/{name}'
    unknown = sorted({found for text in strings(data) for found in re.findall(r'<[^<>\s]*>', text)} - PLACEHOLDERS)
    for found in unknown:
        problems.append(f'{where}: unknown placeholder {found}')
    if not same(data, TEMPLATES[name]):
        problems.append(f'{where}: does not match the expected structure for this client')


def check_host_values(path, text, host_pattern, problems):
    for number, line in enumerate(text.splitlines(), 1):
        found = []
        for match in IPV4.finditer(line):
            try:
                if not ipaddress.ip_address(match.group()).is_loopback:
                    found.append('non-loopback IPv4 address')
            except ValueError:
                pass
        if HOME_PATH.search(line):
            found.append('home directory path')
        if MAC.search(line):
            found.append('MAC address')
        if any(pattern.search(line) for pattern in TOKENS):
            found.append('token-like string')
        if host_pattern.search(line):
            found.append('value refused by scripts/check-no-host-values.py')
        # The value itself is not repeated: it may be a secret.
        problems.extend(f'{display(path)}:{number}: {kind}' for kind in dict.fromkeys(found))


def check_prompts(data, tools, validate, problems):
    """Return the number of prompts and the set of tool names they use."""
    where = f'{display(KIT)}/{PROMPTS}'
    used, seen = set(), set()
    prompts = data.get('prompts') if isinstance(data, dict) else None
    if not isinstance(prompts, list) or not 8 <= len(prompts) <= 12 or data.get('server') != 'garage-audio-ops':
        problems.append(f'{where}: needs server "garage-audio-ops" and a list of 8 to 12 prompts')
        return 0, used
    for index, entry in enumerate(prompts, 1):
        if (not isinstance(entry, dict) or set(entry) - {'arguments'} != REQUIRED_PROMPT_KEYS
                or not all(isinstance(entry[key], str) and entry[key] for key in ('id', 'prompt', 'expect'))
                or not isinstance(entry['tools'], list) or not entry['tools']
                or not all(isinstance(name, str) for name in entry['tools'])
                or not isinstance(entry.get('arguments', {}), dict)):
            problems.append(f'{where}: prompt {index}: wrong or missing fields')
            continue
        label = f'{where}: {entry["id"]}'
        if entry['id'] in seen:
            problems.append(f'{label}: duplicate id')
        seen.add(entry['id'])
        unknown = [name for name in entry['tools'] if name not in tools]
        problems.extend(f'{label}: unknown tool {name}' for name in unknown)
        used.update(entry['tools'])
        if not unknown:
            actual = sorted({tools[name].access for name in entry['tools']})
            if entry['access'] != actual:
                problems.append(f'{label}: access must be {json.dumps(actual)}')
        for name, arguments in entry.get('arguments', {}).items():
            if name not in entry['tools']:
                problems.append(f'{label}: arguments for {name}, which is not in its tools')
            elif name in tools:
                try:
                    validate(tools[name].schema, arguments)
                except Exception as error:  # the registry's own error type
                    problems.append(f'{label}: invalid arguments for {name}: {error}'.replace('\n', ' '))
    return len(prompts), used


def check_page(path, text, tools, problems):
    """Every backticked name that looks like a tool must be one."""
    prefixes = {name.split('_', 1)[0] + '_' for name in tools}
    # Result fields and settings that start like a tool name.
    not_tools = {'allow_write', 'allow_playback', 'allow_measure'}
    for number, line in enumerate(text.splitlines(), 1):
        for name in re.findall(r'`([a-z][a-z0-9_]*)`', line):
            if name not in tools and name not in not_tools and any(name.startswith(p) for p in prefixes):
                problems.append(f'{display(path)}:{number}: unknown tool {name}')
    # In a table with a "Tools" column, every name in that column must be a tool.
    column = None
    for number, line in enumerate(text.splitlines(), 1):
        if not line.startswith('|'):
            column = None
            continue
        cells = [cell.strip() for cell in line.strip('|').split('|')]
        if column is None:
            column = cells.index('Tools') if 'Tools' in cells else -1
        elif 0 <= column < len(cells):
            for name in re.findall(r'`([^`]+)`', cells[column]):
                message = f'{display(path)}:{number}: unknown tool {name}'
                if name not in tools and message not in problems:
                    problems.append(message)


def main():
    try:
        from garage_audio.ops_mcp.schema import validate
        from garage_audio.ops_mcp.tools import BY_NAME
        host_pattern = runpy.run_path(str(ROOT / 'scripts' / 'check-no-host-values.py'))['PATTERN']
    except Exception as error:
        print(f'FAIL cannot load the project code: {type(error).__name__}: {error}')
        return 1

    problems, parsed = [], {}
    expected = set(TEMPLATES) | {PROMPTS}
    present = {path.name for path in KIT.glob('*.json')}
    problems.extend(f'{display(KIT)}/{name}: missing' for name in sorted(expected - present))
    problems.extend(f'{display(KIT)}/{name}: unexpected JSON file' for name in sorted(present - expected))

    files = sorted(path for path in KIT.rglob('*') if path.is_file() and '__pycache__' not in path.parts)
    for path in files + [GUIDE]:
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError) as error:
            problems.append(f'{display(path)}: cannot be read ({type(error).__name__})')
            continue
        check_host_values(path, text, host_pattern, problems)
        if path.suffix == '.json':
            try:
                parsed[path.name] = strict_json(text)
            except ValueError as error:
                problems.append(f'{display(path)}: invalid JSON: {error}')

    for name in sorted(TEMPLATES):
        if name in parsed:
            check_template(name, parsed[name], problems)
    count, used = 0, set()
    if PROMPTS in parsed:
        count, used = check_prompts(parsed[PROMPTS], BY_NAME, validate, problems)
    for path in (GUIDE, KIT / 'README.md'):
        if path.is_file():
            check_page(path, path.read_text(encoding='utf-8', errors='replace'), BY_NAME, problems)
        elif path != GUIDE:  # a missing guide was already reported above
            problems.append(f'{display(path)}: missing')

    if problems:
        for problem in problems:
            print(f'FAIL {problem}')
        return 1
    print(f'ok: {len(parsed)} JSON files parse')
    print(f'ok: {len(TEMPLATES)} client templates have the expected structure and placeholders')
    print('ok: no host-specific values in the kit or the quickstart')
    print(f'ok: {count} sample prompts use {len(used)} real ops tools, with matching access and arguments')
    print('ok: tool names in the quickstart and the README exist')
    return 0


if __name__ == '__main__':
    sys.exit(main())
