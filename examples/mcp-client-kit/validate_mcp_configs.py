#!/usr/bin/env python3
"""Validate MCP client templates for Garage Audio before you share or commit them.

Standard library only; reads files, starts no server and contacts nothing. Without FILE arguments it
checks every JSON template next to this script, and the tool names in the README of the kit.

* Each template must be strict JSON with the shape its client expects, and use placeholders only.
* No file may hold a real-looking token, a private or public address, or a home directory. The value
  itself is never printed. Loopback and the RFC 5737 documentation addresses are fine.
* Every Garage Audio tool that is named must exist in the live registry: in the tool lists of a
  template (such as alwaysAllow), and in Markdown given with --guide.

Exit status: 0 pass, 1 validation problems, 2 a leaked secret or host value (also when there are
other problems) or wrong command-line usage.
"""
import argparse
import ast
import ipaddress
import json
from pathlib import Path
import re
import sys

KIT = Path(__file__).resolve().parent
ROOT = KIT.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

BEARER = 'Bearer <YOUR_MCP_TOKEN>'
PLACEHOLDERS = {'<GARAGE_HOST>', '<YOUR_MCP_TOKEN>'}
EXPECTED = ('claude_desktop_config.json', 'cursor_mcp.json', 'opencode_mcp.json')
HOST = r'(?:<GARAGE_HOST>|127\.0\.0\.1|localhost|garage-audio\.example\.local|(?:192\.0\.2|198\.51\.100|203\.0\.113)\.\d{1,3})'
URL = re.compile(rf'http://{HOST}:(?:8766|8770)/mcp')
SERVER_MODULES = ('garage_audio.ops_mcp', 'garage_audio.mcp_server')
TOOL_LISTS = {'alwaysAllow', 'autoApprove', 'allowedTools', 'disabledTools', 'tools'}

DOCUMENTATION = [ipaddress.ip_network(net) for net in ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24')]
TAILNET = ipaddress.ip_network('100.64.0.0/10')
IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\w|\.\d)')
LEAKS = (
    ('API key or token', re.compile(r'(?<![A-Za-z0-9])(?:sk-|gh[pousr]_|github_pat_|glpat-|xox[baprs]-|eyJ|AKIA|tskey-)'
                                    r'[A-Za-z0-9_-]{8,}')),
    ('long random-looking string', re.compile(r'(?<![0-9A-Za-z])[0-9a-fA-F]{32,}(?![0-9A-Za-z])')),
    ('long random-looking string', re.compile(
        r'(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])'
        r'[A-Za-z0-9_-]{24,}(?![A-Za-z0-9_-])')),
    # "Bearer" in prose is followed by a placeholder, a variable or a short word.
    ('bearer value that is not a placeholder', re.compile(r'Bearer\s+(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{6,}')),
    ('home directory path', re.compile(r'/(?:home|Users)/[A-Za-z0-9_.-]+|[A-Za-z]:\\+Users\\+[A-Za-z0-9_.-]+')),
    ('tailnet host name', re.compile(r'\b[a-z0-9-]+\.[a-z0-9-]+\.ts\.net\b', re.I)),
)


def display(path):
    path = Path(path).resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name


def strict_json(text):
    """json.loads that also refuses duplicate keys, NaN and Infinity."""
    def pairs(items):
        if len({key for key, _ in items}) != len(items):
            raise ValueError('duplicate key')
        return dict(items)

    def constant(name):
        raise ValueError(f'{name} is not JSON')

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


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


def leaks(text):
    """What kinds of secret or host value one string holds. Never the value itself."""
    found = [what for what, pattern in LEAKS if pattern.search(text)]
    for match in IPV4.finditer(text):
        try:
            address = ipaddress.ip_address(match.group())
        except ValueError:
            continue
        if address.is_loopback or any(address in net for net in DOCUMENTATION):
            continue
        found.append('tailnet address' if address in TAILNET else
                     'private network address' if address.is_private else 'real IP address')
    return sorted(set(found))


def credential_leaks(value):
    """Authorization values that are neither the placeholder nor a variable, however short they are."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower() in ('authorization', 'auth_header') and isinstance(item, str) \
                    and not re.fullmatch(r'(?:Bearer\s+)?(?:<[^<>\s]*>|\$?\{[^{}]+\})?', item.strip()):
                yield f'{key} holds a value that is not a placeholder'
            yield from credential_leaks(item)
    elif isinstance(value, list):
        for item in value:
            yield from credential_leaks(item)


# ---- the live registry

def live_tools():
    """Every tool name of the three servers."""
    from garage_audio.capability_registry import REGISTRY
    from garage_audio.mcp_server import LEGACY_TOOLS
    from garage_audio.ops_mcp.tools import TOOL_NAMES
    # Importing remote_mcp needs the MCP SDK, so its tuple is read from the source.
    tree = ast.parse((ROOT / 'garage_audio/remote_mcp.py').read_text(encoding='utf-8'))
    remote = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == 'TOOLS' for target in node.targets))
    return set(TOOL_NAMES) | set(REGISTRY.names()) | set(LEGACY_TOOLS) | set(remote)


def markdown_tools(text, tools):
    """Names in Markdown that claim to be tools: tool-shaped code spans, every code span in a table column
    headed Tool or Tools, and the names passed to call_tool(), also in fenced code."""
    names = set(re.findall(r'''call_tool\(\s*['"]([^'"]+)['"]''', text))
    prose = re.sub(r'^(`{3,}|~{3,}).*?^\1[ \t]*$', '', text, flags=re.M | re.S)
    prefixes = tuple({name.split('_', 1)[0] + '_' for name in tools})
    span = re.compile(r'`([a-z][a-z0-9_]*)(?:\([^`]*\))?`')
    names |= {name for name in span.findall(prose) if name in tools or name.startswith(prefixes)}
    header = None
    for line in prose.splitlines():
        if not line.strip().startswith('|'):
            header = None
            continue
        cells = [cell.strip() for cell in re.split(r'(?<!\\)\|', line.strip())[1:]]
        if header is None:
            header = cells
            continue
        for heading, cell in zip(header, cells):
            if heading in ('Tool', 'Tools'):
                names |= set(span.findall(cell))
    return names


# ---- the shape of a template

def entry_problems(name, entry, client):
    """Problems of one server entry. ``client`` is opencode or generic (Claude Desktop, Cursor)."""
    if not isinstance(entry, dict):
        return [f'server {name}: must be an object']
    problems, allowed = [], set(TOOL_LISTS)
    if 'url' in entry:
        allowed |= {'url', 'headers', 'type'}
        if not isinstance(entry['url'], str) or not URL.fullmatch(entry['url']):
            problems.append('url must be http://<GARAGE_HOST>:8766/mcp (or port 8770 for the Garage Audio server)')
        if entry.get('headers') != {'Authorization': BEARER}:
            problems.append(f'headers must be exactly Authorization: {BEARER}')
        if client == 'opencode':
            allowed |= {'oauth', 'enabled'}
            if entry.get('type') != 'remote':
                problems.append('type must be "remote"')
            if entry.get('oauth') is not False:
                problems.append('oauth must be false: the server uses a fixed bearer token')
        elif entry.get('type', 'http') != 'http':
            problems.append('type must be "http" or left out')
    elif 'command' in entry and client == 'opencode':
        allowed |= {'type', 'command', 'environment', 'enabled'}
        if entry.get('type') != 'local':
            problems.append('type must be "local"')
        command = entry['command']
        if not isinstance(command, list) or not command or not all(isinstance(item, str) for item in command):
            problems.append('command must be a list of strings')
        else:
            problems += stdio_problems(command[1:])
    elif 'command' in entry:
        allowed |= {'type', 'command', 'args', 'env', 'cwd'}
        args = entry.get('args')
        if not isinstance(entry['command'], str) or not entry['command']:
            problems.append('command must be a string')
        if entry.get('type', 'stdio') != 'stdio':
            problems.append('type must be "stdio" or left out')
        if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
            problems.append('args must be a list of strings')
        elif 'mcp-remote' in args:
            if not any(URL.fullmatch(item) for item in args):
                problems.append('mcp-remote needs the URL http://<GARAGE_HOST>:8766/mcp')
            if not any(pair == ('--header', 'Authorization:${AUTH_HEADER}') for pair in zip(args, args[1:])):
                problems.append('mcp-remote needs --header Authorization:${AUTH_HEADER}')
            if entry.get('env') != {'AUTH_HEADER': BEARER}:
                problems.append(f'env must be exactly AUTH_HEADER: {BEARER}')
        else:
            problems += stdio_problems(args)
    else:
        problems.append('needs a url (HTTP) or a command (stdio)')
    problems += [f'unknown key {key}' for key in sorted(set(entry) - allowed)]
    return [f'server {name}: {problem}' for problem in problems]


def stdio_problems(args):
    if any(module in arg.split() for arg in args for module in SERVER_MODULES) \
            or any(arg.endswith('scripts/dashboard-mcp') for arg in args):
        return []
    return ['the command does not start a Garage Audio server (' + ' or '.join(SERVER_MODULES) + ')']


def tool_references(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in TOOL_LISTS:
                yield from strings(item)
            else:
                yield from tool_references(item)
    elif isinstance(value, list):
        for item in value:
            yield from tool_references(item)


def template_problems(name, data, tools):
    if not isinstance(data, dict):
        return ['the top level must be an object']
    opencode = 'mcp' in data or name == 'opencode_mcp.json'
    if opencode:
        extra = set(data) - {'$schema', 'mcp'}
        mcp = data.get('mcp')
        servers = mcp.get('servers') if isinstance(mcp, dict) else None
        where = 'mcp.servers'
        if isinstance(mcp, dict):
            extra |= {f'mcp.{key}' for key in set(mcp) - {'servers'}}
    else:
        extra, servers, where = set(data) - {'mcpServers'}, data.get('mcpServers'), 'mcpServers'
    problems = [f'unknown key {key}' for key in sorted(extra)]
    if not isinstance(servers, dict) or not servers:
        return problems + [f'{where} must be an object with at least one server']
    for server, entry in servers.items():
        problems += entry_problems(server, entry, 'opencode' if opencode else 'generic')
    used = {found for text in strings(data) for found in re.findall(r'<[^<>\s]*>', text)}
    problems += [f'unknown placeholder {found}' for found in sorted(used - PLACEHOLDERS)]
    problems += [f'unknown tool {tool}' for tool in sorted(set(tool_references(data)) - tools)]
    return problems


# ---- files

def check_file(path, tools, markdown=False):
    result = {'file': display(path), 'kind': 'markdown' if markdown else 'template', 'problems': [], 'leaks': []}
    try:
        text = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        result['problems'].append(f'cannot be read: {type(error).__name__}')
        return result
    for number, line in enumerate(text.splitlines(), 1):
        result['leaks'] += [f'line {number}: {what}' for what in leaks(line)]
    if markdown:
        named = markdown_tools(text, tools)
        result['tools_checked'] = len(named)
        result['problems'] += [f'unknown tool {name}' for name in sorted(named - tools)]
        return result
    try:
        data = strict_json(text)
        # Decoded strings too: a JSON escape can hide a value from the scan of the lines.
        hidden = {what for item in strings(data) for what in leaks(item)} | set(credential_leaks(data))
        seen = {leak.split(': ', 1)[1] for leak in result['leaks']}
        result['leaks'] += sorted(hidden - seen)
        result['problems'] += template_problems(Path(path).name, data, tools)
    except (ValueError, RecursionError) as error:
        # str(JSONDecodeError) holds a position, never the text of the file.
        result['problems'].append(f'not valid JSON: {error or type(error).__name__}')
    return result


def validate(files=(), guide=None, directory=KIT):
    tools = live_tools()
    results = []
    if files:
        results += [check_file(path, tools) for path in files]
    else:
        paths = sorted(Path(directory).glob('*.json'))
        results += [check_file(path, tools) for path in paths]
        for name in sorted(set(EXPECTED) - {path.name for path in paths}):
            results.append({'file': name, 'kind': 'template', 'problems': ['template is missing'], 'leaks': []})
        readme = Path(directory) / 'README.md'
        if readme.exists():
            results.append(check_file(readme, tools, markdown=True))
    if guide:
        results.append(check_file(guide, tools, markdown=True))
    status = 2 if any(item['leaks'] for item in results) else 1 if any(item['problems'] for item in results) else 0
    return {'ok': status == 0, 'exit_status': status, 'live_tools': len(tools), 'files': results}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Validate Garage Audio MCP client templates.',
                                     epilog='Exit status: 0 pass, 1 problems, 2 leaked secret or host value.')
    parser.add_argument('files', nargs='*', metavar='FILE', help='JSON templates (default: all in the kit)')
    parser.add_argument('--guide', metavar='PATH', help='also check tool names and leaks in this Markdown file')
    parser.add_argument('--json', action='store_true', help='print a JSON report')
    args = parser.parse_args(argv)
    report = validate(args.files, args.guide)
    if args.json:
        print(json.dumps(report, indent=2))
        return report['exit_status']
    for item in report['files']:
        print(f"{'LEAK' if item['leaks'] else 'FAIL' if item['problems'] else 'ok  '} {item['file']}")
        for what in item['leaks']:
            print(f'       leaked value: {what}')
        for what in item['problems']:
            print(f'       {what}')
    print(f"{('pass', 'validation problems', 'leaked secret or host value')[report['exit_status']]}: "
          f"{len(report['files'])} files, {report['live_tools']} live tool names")
    return report['exit_status']


if __name__ == '__main__':
    sys.exit(main())
