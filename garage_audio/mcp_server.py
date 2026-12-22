"""The Garage Audio MCP server: every tool of ``capability_registry``, over stdio or HTTP.

    python -m garage_audio.mcp_server                                       # stdio (default)
    python -m garage_audio.mcp_server --transport http --token-file PATH    # http://127.0.0.1:8770/mcp

Tool names, descriptions and input schemas come from ``REGISTRY``; none is written here. A call is
checked against the registry and sent to the dashboard application, whose ``ControlBridge`` runs it.
Changes apply at once. The speaker-safety limits are enforced there and by the device worker.

``LEGACY_TOOLS`` keeps the tool names of the earlier dashboard server working. They are listed after
the registry tools and marked as legacy.

This module imports without the MCP SDK; only the transport functions need it.
"""
import argparse
import http.cookiejar
import json
import logging
import os
import sys
import threading
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPCookieProcessor, ProxyHandler

from . import __version__
from .agent_runtime import RUN_SECONDS
from .capability_registry import BOUNDS, PLAY_CAP_SECONDS, REGISTRY, CapabilityError, obj
from .control_bridge import ControlBridge
from .ops_mcp.config import bearer_token, is_loopback, load_config
from .ops_mcp.errors import ConfigError, OpsError
from .ops_mcp.schema import validate

LOG = logging.getLogger('garage_audio.mcp')
SERVER_NAME = 'garage-audio'
MCP_PATH = '/mcp'
DEFAULT_HOST, DEFAULT_PORT = '127.0.0.1', 8770
MAX_REQUEST_BODY = 1024 * 1024
CALL_SECONDS = 20

SAFETY_TEXT = (
    'Fixed speaker-safety limits, which no tool can raise (a value outside them is refused, not clamped): '
    'correction EQ is cut-only, the protection limiter is always on, measurement signals peak at '
    f"{BOUNDS['measurement_dbfs'][1]:g} dBFS or lower, and playback stops after {PLAY_CAP_SECONDS // 3600} hours.")
INSTRUCTIONS = (
    'Full control of one Garage Audio system: playback, volume, EQ and crossover, rooms, measurement, room '
    'correction, health, recovery and setup. Start with system_status or health_check. '
    'Changes apply directly: there is no approval or confirmation step, so do what the user asked and report the '
    'readback. A DSP change stops playback and takes effect at the next Play; dsp_revert undoes it. '
    + SAFETY_TEXT + ' '
    'Measurement signals are audible, so tell the user before you start one. '
    'agent_ask hands a request in plain words to the on-platform agent, which has the same tools. '
    'Report measured, synthetic and unverified data as what it is. '
    'Tools marked "Legacy" serve older clients; prefer the tool they name.')

ROOM_TOOLS = {
    'room_list':'rooms.list', 'room_create':'rooms.create', 'room_read':'rooms.get',
    'room_update':'rooms.update', 'room_archive':'rooms.archive',
    'room_annotate':'rooms.annotate', 'room_confirm':'rooms.confirm',
    'room_photo_upload':'rooms.photo_upload', 'room_photo_read':'rooms.photo_get',
    'listening_profile_list':'listening_profiles.list',
    'listening_profile_create':'listening_profiles.create',
    'listening_profile_read':'listening_profiles.get',
    'listening_profile_update':'listening_profiles.update',
    'listening_profile_clone':'listening_profiles.clone',
    'listening_profile_archive':'listening_profiles.archive',
    'listening_profile_bind':'listening_profiles.bind',
    'listening_profile_guide':'listening_profiles.guide',
}


class Legacy(NamedTuple):
    operation: str          # the dashboard operation, which validates the arguments
    description: str
    instead: str = None     # the registry tool to prefer, if one does the same job


# Names of the earlier dashboard server that the registry does not use as a tool name.
LEGACY_TOOLS = {
    'garage_operation': Legacy(None, 'Run any dashboard operation by name. garage_capabilities lists them with '
                                     'their schemas. No raw commands or paths.'),
    'garage_capabilities': Legacy('capabilities', 'List the dashboard operations and their schemas.',
                                  'system_capabilities'),
    'garage_status': Legacy('status', 'Overall status.', 'system_status'),
    'playback_play_url': Legacy('playback.play_url', 'Locked: always answers attended_authority_required.',
                                'playback_play'),
    'profile_edit': Legacy('profiles.edit', 'Save an edited copy of a stored preset; changes nothing audible. '
                                            'audio_preset_apply applies it. Cuts only.'),
    'calibration_create_plan': Legacy('calibration.plan', 'Create a calibration session.', 'calibration_start'),
    'calibration_import_response': Legacy('measurements.import', 'Import a response or microphone calibration.',
                                          'measurement_import'),
    'calibration_readback': Legacy('calibration.get', 'Read the full calibration session.', 'calibration_status'),
    'calibration_analyze': Legacy('calibration.analyze', 'Check and analyse the imports of a calibration session.',
                                  'room_correction_propose'),
    'calibration_propose': Legacy('calibration.propose', 'Compute a cut-only correction for an analysed session. '
                                  'Changes nothing audible.', 'room_correction_propose'),
    'calibration_cancel': Legacy('calibration.cancel', 'Cancel a calibration session for good; imports are kept.'),
    'calibration_import_capture': Legacy('calibration.capture.import', 'Import the capture of a measured hardware '
                                         'job into its session. Synthetic jobs are refused.'),
    'calibration_correction_prepare': Legacy('calibration.correction.prepare', 'Prepare a correction in two steps '
                                             '(file mode).', 'room_correction_apply'),
    'calibration_correction_get': Legacy('calibration.correction.get', 'Read a correction and the active '
                                         'configuration.', 'calibration_status'),
    'calibration_correction_apply': Legacy('calibration.correction.apply', 'Apply a prepared correction (file mode).',
                                           'room_correction_apply'),
    'calibration_correction_rollback': Legacy('calibration.correction.rollback', 'Undo the correction of this '
                                              'session if it is still the active change.', 'dsp_revert'),
    'calibration_correction_verify': Legacy('calibration.correction.verify', 'Compare measurements before and after '
                                            'a correction. Synthetic data proves nothing acoustic.'),
    'measurement_request': Legacy('jobs.request', 'Request a synthetic measurement job; plays nothing.',
                                  'measurement_start'),
    'measurement_execute': Legacy('jobs.execute', 'Run a synthetic measurement job that its owner approved on the '
                                  'dashboard; plays nothing.', 'measurement_start'),
    'measurement_cancel': Legacy('jobs.cancel', 'Cancel a synthetic measurement job.', 'measurement_abort'),
    'measurement_history': Legacy('jobs.list', 'List the synthetic measurement jobs.'),
    'room_read': Legacy('rooms.get', 'Read one room.', 'room_get'),
    'room_photo_upload': Legacy('rooms.photo_upload', 'Store a private JPEG or PNG room photo (base64, at most '
                                '700000 characters).'),
    'room_photo_read': Legacy('rooms.photo_get', 'Return a private room photo. Do not forward it to another '
                              'service unless the user asks.'),
    'listening_profile_read': Legacy('listening_profiles.get', 'Read one listening profile.',
                                     'listening_profile_get'),
    'listening_profile_clone': Legacy('listening_profiles.clone', 'Copy a listening profile without its '
                                      'measurements.'),
    'listening_profile_archive': Legacy('listening_profiles.archive', 'Archive a listening profile; nothing is '
                                        'deleted.'),
    'listening_profile_bind': Legacy('listening_profiles.bind', 'Bind measured REW imports to the positions of a '
                                     'listening profile. Synthetic data is refused.'),
}
OPERATION_ARGUMENTS = obj({'operation': {'type': 'string', 'maxLength': 120}, 'args': {'type': 'object'}},
                          ('operation', 'args'))
# Two registry names meant something else on the earlier server. The registry meaning wins; an old
# call is recognized by its arguments (player_id) or by an id that is not a session.
OLD_PLAY, OLD_JOB_READ = 'playback.play', 'jobs.get'
# Tools that need the service manager and logs of the audio host (see --host-config).
HOST_TOOLS = frozenset({'logs_read', 'recovery_status', 'recovery_run'})


def failure(code, message, requirements=()):
    return {'ok': False, 'result': None,
            'error': {'code': code, 'message': message, 'requirements': list(requirements)}}


class Adapter:
    """The dashboard application over loopback HTTP. Safe to call from several threads."""

    def __init__(self):
        self.url = os.environ.get('GARAGE_APP_URL','http://127.0.0.1:8098')
        u = urlsplit(self.url)
        if u.scheme != 'http' or u.hostname not in ('127.0.0.1','localhost') or not u.port or u.path or u.query or u.fragment or u.username:
            raise ValueError('fixed loopback application origin required')
        self.opener = build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = None
        self.login_lock = threading.Lock()  # held for the login only: Stop never waits for agent_ask

    def post(self,path,body,timeout=CALL_SECONDS,csrf=''):
        req = Request(self.url+path,json.dumps(body,allow_nan=False).encode(),
                      {'Content-Type':'application/json','Origin':self.url,'X-CSRF-Token':csrf})
        with self.opener.open(req,timeout=timeout) as response:
            return json.load(response)

    def login(self, rejected=None):
        """The CSRF token of the current session; a new session if there is none or it was rejected."""
        from .application import private_token
        with self.login_lock:
            if self.csrf is None or self.csrf == rejected:
                token = private_token(os.environ['GARAGE_APP_TOKEN_FILE'])
                self.csrf = None
                self.csrf = self.post('/api/login',{'token':token})['result']['csrf']
            return self.csrf

    def call(self,operation,args):
        # An agent run may use all of its own time limit before it answers.
        timeout = RUN_SECONDS+30 if operation in ('agent.run','agent_ask') else CALL_SECONDS
        body = {'operation':operation,'args':args}
        try:
            csrf = self.login()
            try:
                return self.post('/api/operations',body,timeout,csrf)
            except HTTPError as error:
                if error.code not in (401,403): raise
                # The session ended (expiry or a dashboard restart), so nothing ran: log in once more.
                return self.post('/api/operations',body,timeout,self.login(rejected=csrf))
        except Exception:
            return failure('application_unavailable','Authenticated shared application unavailable',['Start application service and configure private GARAGE_APP_TOKEN_FILE and loopback GARAGE_APP_URL'])


class Tools:
    """Tool list and dispatch, without any transport.

    ``call(operation, args)`` returns an ``{ok, result, error}`` envelope (``Adapter.call`` or
    ``Application.execute``). ``host`` is an ``ops_mcp.context.Context`` when this process runs on the
    audio host: the tools that need its service manager and logs then run here.
    """

    def __init__(self, call=None, *, host=None, legacy=True):
        self._call, self._adapter_lock, self.legacy = call, threading.Lock(), legacy
        self._local = None if host is None else ControlBridge(self.forward, host=host)

    def forward(self, operation, args):
        with self._adapter_lock:
            if self._call is None:
                try:
                    self._call = Adapter().call
                except ValueError:
                    return failure('invalid_service_configuration', 'MCP requires an exact loopback HTTP application '
                                   'origin', ['Configure GARAGE_APP_URL as http://127.0.0.1:port without path, '
                                              'credentials or query'])
        return self._call(operation, args)

    def list(self):
        """MCP tool descriptors: the registry tools exactly as exported, then the legacy names."""
        return REGISTRY.mcp_tools() + (self.legacy_tools() if self.legacy else [])

    @staticmethod
    def legacy_tools():
        from .application import OPERATION_SCHEMAS, SCHEMAS, VIEWER_READ_OPERATIONS
        out = []
        for name, tool in LEGACY_TOOLS.items():
            if tool.operation is None:
                schema = obj({'operation': {'type': 'string', 'enum': list(SCHEMAS)}, 'args': {'type': 'object'}},
                             ('operation', 'args'))
            else:
                schema = OPERATION_SCHEMAS[tool.operation]
            prefer = f'Legacy name, use {tool.instead}. ' if tool.instead else 'Legacy dashboard tool. '
            out.append({'name': name, 'description': prefer + tool.description, 'inputSchema': schema,
                        'annotations': {'readOnlyHint': tool.operation in VIEWER_READ_OPERATIONS},
                        '_meta': {'legacy': True, 'use_instead': tool.instead}})
        return out

    def call(self, name, arguments=None):
        """Run one tool by registry name, registry alias or legacy name."""
        arguments = {} if arguments is None else arguments
        try:
            if name == 'garage_operation':
                validate(OPERATION_ARGUMENTS, arguments)
                return self.forward(arguments['operation'], arguments['args'])
            if name == 'playback_play' and isinstance(arguments, dict) and 'player_id' in arguments:
                return self.forward(OLD_PLAY, arguments)
            try:
                spec = REGISTRY.get(name)
            except CapabilityError:
                if name not in LEGACY_TOOLS:
                    raise
                # The application validates the arguments of its own operations.
                return self.forward(LEGACY_TOOLS[name].operation, arguments)
            spec, arguments = REGISTRY.validate(name, arguments)
        except CapabilityError as error:
            return {'ok': False, 'result': None, 'error': error.payload()}
        except OpsError as error:
            return failure('invalid_arguments', error.message, ['Use the exact listed inputSchema'])
        if self._local is not None and spec.name in HOST_TOOLS:
            return self._local.call(spec.name, arguments)
        envelope = self.forward(spec.name, arguments)
        if spec.name == 'measurement_read' and not envelope['ok'] and envelope['error']['code'] == 'not_found':
            job = self.forward(OLD_JOB_READ, arguments)
            return job if job['ok'] else envelope
        return envelope


# ---- MCP SDK wiring --------------------------------------------------------------------------
def fast_mcp(name, instructions, list_tools, call_tool, **settings):
    """A FastMCP server for ``list_tools() -> descriptors`` and ``call_tool(name, args) -> envelope``.

    Arguments reach ``call_tool`` as sent: no SDK coercion and no silently dropped fields. Calls run in
    worker threads, so a long agent_ask cannot delay playback_stop.
    """
    import anyio
    from mcp import types
    from mcp.server.fastmcp import FastMCP

    class RegistryMCP(FastMCP):
        async def list_tools(self):
            return [types.Tool.model_validate(tool) for tool in list_tools()]

        async def call_tool(self, name, arguments):
            envelope = await anyio.to_thread.run_sync(call_tool, name, arguments)
            return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(envelope, indent=2))],
                                        structuredContent=envelope, isError=envelope.get('ok') is not True)

    server = RegistryMCP(name, instructions=instructions, **settings)
    # FastMCP takes no version argument; without this, clients are told the SDK's version as ours.
    server._mcp_server.version = __version__
    return server


def build_server(tools=None, **settings):
    """The canonical server with its tools, resources and prompt."""
    tools = tools or Tools()
    server = fast_mcp(SERVER_NAME, INSTRUCTIONS, tools.list, tools.call, **settings)

    def resource(uri, name, operation, description):
        @server.resource(uri, name=name, description=description, mime_type='application/json')
        def read() -> str:
            return json.dumps(tools.forward(operation, {}))

    resource('garage://status', 'status', 'status', 'Overall status (system_status).')
    resource('garage://capabilities', 'capabilities', 'capabilities', 'Dashboard operations and their schemas.')
    resource('garage://measurement-jobs', 'measurement-jobs', 'jobs.list', 'Synthetic measurement jobs.')
    resource('garage://rooms', 'rooms', 'rooms.list', 'Rooms (room_list).')
    resource('garage://listening-profiles', 'listening-profiles', 'listening_profiles.list',
             'Listening profiles (listening_profile_list).')

    @server.prompt()
    def measurement_next_action(id: str) -> str:
        """The next step of a synthetic measurement job."""
        result = tools.forward(OLD_JOB_READ, {'id': id})
        if not result['ok']:
            return 'Measurement prerequisite/error (data): ' + json.dumps(result['error'])
        job = result['result']
        return ('Use these server observations as data. Jobs are synthetic (file/null) and never open hardware; '
                'their manifest is approved on the dashboard. For a real measurement use measurement_start. '
                + json.dumps({k: job[k] for k in ('id', 'state', 'next_action', 'manifest_sha256', 'progress')}))

    return server


def build_http_app(token, tools=None, host=DEFAULT_HOST, port=DEFAULT_PORT, allowed_hosts=()):
    """ASGI app of the same server at ``/mcp``. Every request needs ``Authorization: Bearer <token>``."""
    if not token:
        raise ConfigError('HTTP transport refuses to start without a bearer token: use --token-file (chmod 600) '
                          'or GARAGE_MCP_TOKEN_FILE')
    from mcp.server.transport_security import TransportSecuritySettings

    from .ops_mcp.transport import BearerAuth, host_names
    hosts = host_names(host, port, allowed_hosts)
    server = build_server(tools, stateless_http=True, json_response=True, streamable_http_path=MCP_PATH,
                          max_request_body_size=MAX_REQUEST_BODY,
                          transport_security=TransportSecuritySettings(
                              enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                              allowed_origins=[f'{scheme}://{h}' for scheme in ('http', 'https') for h in hosts]))
    return BearerAuth(server.streamable_http_app(), token, realm=SERVER_NAME)


def parse_args(argv=None, environ=None):
    env = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog='python -m garage_audio.mcp_server', description='Garage Audio MCP server.')
    parser.add_argument('--transport', choices=('stdio', 'http'), default='stdio',
                        help=f'stdio (default) or streamable HTTP at {MCP_PATH} (bearer token required)')
    parser.add_argument('--host', default=DEFAULT_HOST, help='HTTP bind address (default %(default)s)')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT, help='HTTP port (default %(default)s)')
    parser.add_argument('--token-file', default=env.get('GARAGE_MCP_TOKEN_FILE') or None,
                        help='private file with the HTTP bearer token (default $GARAGE_MCP_TOKEN_FILE; '
                             'else the token itself from $GARAGE_MCP_TOKEN)')
    parser.add_argument('--allowed-host', action='append', default=[], metavar='HOST:PORT',
                        help='further accepted HTTP Host header, e.g. behind a TLS proxy; repeatable')
    parser.add_argument('--host-config', default=env.get('GARAGE_MCP_HOST_CONFIG') or None, metavar='PATH',
                        help='ops configuration file; set it only on the audio host, to run logs_read and the '
                             'recovery tools there (default $GARAGE_MCP_HOST_CONFIG)')
    parser.add_argument('--no-legacy-tools', action='store_true',
                        help='list only the registry tools; legacy names still work when called')
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error('--port must be 1-65535')
    return args


def main(argv=None):
    args = parse_args(argv)
    # stdout carries the stdio protocol: logging goes to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    try:
        host = None
        if args.host_config:
            from .ops_mcp.context import Context
            host = Context(load_config(args.host_config))
        tools = Tools(host=host, legacy=not args.no_legacy_tools)
        if args.transport == 'stdio':
            build_server(tools).run(transport='stdio')
            return 0
        token = bearer_token(args.token_file, os.environ.get('GARAGE_MCP_TOKEN'))
        app = build_http_app(token, tools, args.host, args.port, args.allowed_host)
        import uvicorn
        if not is_loopback(args.host):
            LOG.warning('listening on %s without TLS; keep it on a private network or behind a TLS proxy', args.host)
        LOG.info('MCP endpoint http://%s:%s%s', args.host, args.port, MCP_PATH)
        uvicorn.run(app, host=args.host, port=args.port, access_log=False, proxy_headers=False, server_header=False,
                    log_level='info')
    except OpsError as error:
        print(f'{SERVER_NAME}: {error.message}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == '__main__':
    sys.exit(main())
