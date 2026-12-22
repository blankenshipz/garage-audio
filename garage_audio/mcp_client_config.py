"""MCP client entries for `garage-audio mcp-config`. Standard library only; reads and writes no file.

Entries never hold a credential: over stdio SSH authenticates the caller. Over HTTP, Claude Code's entry
refers to an environment variable, because a project's .mcp.json is normally committed; the per-user files
of the other clients get a placeholder that the operator replaces.
"""
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

DEFAULT_NAME = 'garage-audio'
DEFAULT_CONTAINER = 'garage-audio-dashboard'
SSH_HOST = '<user>@<audio-host>'
URL = 'https://<garage-audio-host>:<port>/mcp'      # the path is mcp_server.MCP_PATH
SCRIPT = '/absolute/path/to/garage-audio/scripts/dashboard-mcp'
AUTHORIZATION = 'Bearer <YOUR_BEARER_TOKEN>'
TOKEN_VARIABLE = 'GARAGE_AUDIO_MCP_TOKEN'           # Claude Code expands ${NAME} in headers
WRAPPER = Path(__file__).resolve().parents[1] / 'scripts' / 'dashboard-mcp'
NAME_PATTERN = re.compile(r'[A-Za-z0-9_-]{1,64}')
# ASCII only, <placeholders> allowed; neither the target nor its host part may look like an ssh option.
SSH_HOST_PATTERN = re.compile(r'(?!-)(?!.*@-)(?:[A-Za-z0-9_.@:\[\]-]|<[A-Za-z0-9_-]+>)+')
CONTAINER_PATTERN = re.compile(r'[A-Za-z0-9_.-]+')  # what scripts/dashboard-mcp accepts
CLIENTS = {
    'claude-desktop': 'claude_desktop_config.json (Claude Desktop: Settings, Developer, Edit Config)',
    'claude-code': '.mcp.json in your project (Claude Code)',
    'cursor': '~/.cursor/mcp.json (Cursor)',
}
BRIDGE_LOOPBACK = ('localhost', '127.0.0.1', '::1')  # the only hosts mcp-remote lets use http without a flag
TRANSPORT_OPTIONS = {'stdio': ('ssh_host', 'container', 'script'), 'http': ('url',)}


def default_script():
    """The wrapper of the checkout this runs from, else a placeholder (an installed wheel has none)."""
    return str(WRAPPER) if WRAPPER.is_file() else SCRIPT


def check_url(url):
    # The messages never repeat the value: a rejected URL may hold a credential.
    if any(ord(c) < 33 or ord(c) > 126 for c in url):
        raise ValueError('--url must not contain whitespace, control or non-ASCII characters')
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise ValueError('--url has an invalid host or port') from None
    if parts.scheme not in ('http', 'https') or not host:
        raise ValueError('--url must look like http(s)://HOST[:PORT]/mcp')
    if '@' in parts.netloc or '?' in url or '#' in url:
        raise ValueError('--url must not contain credentials, a query or a fragment')
    return url


def stdio_server(client, ssh_host, container, script):
    if ssh_host is None:
        ssh_host = SSH_HOST
    if container is None:
        container = DEFAULT_CONTAINER
    if not SSH_HOST_PATTERN.fullmatch(ssh_host):
        raise ValueError('--ssh-host must be an SSH target such as USER@HOST')
    if not CONTAINER_PATTERN.fullmatch(container):
        raise ValueError('--container may only contain letters, digits, "_", "." and "-"')
    if script == '':
        raise ValueError('--script must not be empty')
    # The client starts the wrapper from a directory of its own, so a relative path would not be found.
    entry = {'command': 'sh', 'args': [os.path.abspath(script) if script else default_script()],
             'env': {'GARAGE_HOST': ssh_host, 'GARAGE_MCP_CONTAINER': container}}
    return {'type': 'stdio', **entry} if client == 'claude-code' else entry


def http_server(client, url):
    plain = url is not None and urlsplit(check_url(url)).scheme == 'http' \
        and urlsplit(url).hostname not in BRIDGE_LOOPBACK
    url = URL if url is None else url
    if client == 'claude-desktop':
        # Its file only starts local programs, so mcp-remote bridges to HTTP. The header value travels in
        # env because some clients break arguments that contain a space.
        return {'command': 'npx', 'args': ['-y', 'mcp-remote', url, '--header', 'Authorization:${AUTH_HEADER}',
                                           *(['--allow-http'] if plain else [])],
                'env': {'AUTH_HEADER': AUTHORIZATION}}
    if client == 'claude-code':
        return {'type': 'http', 'url': url, 'headers': {'Authorization': f'Bearer ${{{TOKEN_VARIABLE}}}'}}
    return {'url': url, 'headers': {'Authorization': AUTHORIZATION}}


def client_config(client, transport, name=DEFAULT_NAME, ssh_host=None, container=None, script=None, url=None):
    """The JSON object to merge into the client's file. Raises ValueError for unusable options."""
    given = {'ssh_host': ssh_host, 'container': container, 'script': script, 'url': url}
    for owner, options in TRANSPORT_OPTIONS.items():
        for option in options:
            if owner != transport and given[option] is not None:
                raise ValueError(f'--{option.replace("_", "-")} only applies to --transport {owner}')
    if not NAME_PATTERN.fullmatch(name):
        raise ValueError('--name must be 1 to 64 letters, digits, "_" or "-"')
    server = stdio_server(client, ssh_host, container, script) if transport == 'stdio' else http_server(client, url)
    return {'mcpServers': {name: server}}


def hint(client, transport):
    text = f'Merge this into {CLIENTS[client]} and replace every placeholder value.'
    if transport == 'http' and client == 'claude-code':
        text += f' Do not write the bearer token into it: export {TOKEN_VARIABLE} in the environment that ' \
                'starts Claude Code, which fills it in.'
    elif transport == 'http':
        text += ' Put the real bearer token only in that file: keep it private and out of version control.'
    return text
