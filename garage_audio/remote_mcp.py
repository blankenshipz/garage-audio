"""Opt-in Streamable HTTP MCP for a hosted client. No deployment or credential provisioning.

The tools are the registry tools of the canonical server (``mcp_server``), plus three sanitized
status tools that older connectors use. What a token may do follows from its scopes:

* ``garage:read``: the status tools and every registry tool with access level ``read``;
* ``garage:read`` and ``garage:control``: every registry tool, applied directly.

``create_app(..., read_only=True)`` offers the read tools only, whatever the token says. A token
issued as ``garage:read`` before full control existed therefore stays read-only.
"""
import hashlib
import json
import logging
import os
import re
import stat
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from urllib.parse import urlsplit

from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import AccessToken
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.authentication import AuthenticationMiddleware

from .capability_registry import READ, REGISTRY
from .mcp_server import INSTRUCTIONS, MAX_REQUEST_BODY, SAFETY_TEXT, Adapter, Tools, failure, fast_mcp

SCOPE = 'garage:read'
CONTROL_SCOPE = 'garage:control'
READ_REQUEST_BODY = 16384
TOOLS = ('garage_status', 'garage_capabilities', 'garage_diagnostics')
READINESS = ('standby', 'network_unavailable', 'observation_unavailable',
             'receiver_unavailable', 'awaiting_source', 'waiting_for_play', 'playing', 'paused', 'measuring')
audit = logging.getLogger('garage.remote.audit')
request_audit = ContextVar('remote_request_audit', default=None)


def accepted_scopes(scopes):
    """The scopes of a token this server knows, or None. ``garage:control`` alone is not enough."""
    known = [s for s in (SCOPE, CONTROL_SCOPE) if s in scopes]
    return known if SCOPE in known else None


def audit_operation(operation, result):
    context = request_audit.get()
    if context is not None:
        context['operation'] = operation
        context['result'] = result


class GrantVerifier:
    """Opaque bearer digest grants, reloaded per request for immediate revocation.

    This is NOT an OAuth issuer or a compatibility claim for OAuth-only clients.
    The registry holds SHA256 digests only; callers never choose paths or scope.
    """
    def __init__(self, path, audience):
        self.path, self.audience = path, audience

    async def verify_token(self, token):
        try:
            if not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', token):
                return None
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'r') as source:
                info = os.fstat(source.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536):
                    return None
                registry = json.loads(source.read(65537))
            if set(registry) != {'version', 'grants'} or registry['version'] != 1:
                return None
            grants = registry['grants']
            if not isinstance(grants, list) or len(grants) > 128:
                return None
            digest = hashlib.sha256(token.encode()).hexdigest()
            matches = [g for g in grants if isinstance(g, dict) and g.get('sha256') == digest]
            if len(matches) != 1:
                return None
            grant = matches[0]
            now = time.time()
            if (set(grant) != {'sha256', 'client_id', 'audience', 'scopes', 'not_before', 'expires_at', 'revoked'}
                    or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', grant['client_id'])
                    or grant['audience'] != self.audience or not isinstance(grant['scopes'], list)
                    or accepted_scopes(grant['scopes']) != grant['scopes']
                    or grant['revoked'] is not False
                    or type(grant['not_before']) is not int or type(grant['expires_at']) is not int
                    or not grant['not_before'] <= now < grant['expires_at']):
                return None
            return AccessToken(token=token, client_id=grant['client_id'], scopes=grant['scopes'],
                               expires_at=grant['expires_at'], resource=self.audience)
        except Exception:
            return None  # No credential/path/parser details in responses or logs.


def projection(response):
    """Construct fields, never redact a raw object or forward upstream error text."""
    if not isinstance(response, dict) or response.get('ok') is not True:
        return {'ok': False, 'error': {'code': 'upstream_unavailable'}}
    result = response.get('result')
    if not isinstance(result, dict):
        return {'ok': False, 'error': {'code': 'upstream_invalid'}}
    audio = result.get('audio')
    audio = audio if isinstance(audio, dict) else {}
    readback = audio.get('readback')
    readback = readback if isinstance(readback, dict) else {}
    output = {'deployment_mode': result.get('deployment_mode') if result.get('deployment_mode') in ('docker', 'legacy-native') else 'unknown',
              'audio_available': audio.get('available') is True,
              'physical_audio_verified': False}
    for key, allowed in [('state', ('off', 'playing', 'paused', 'measuring')),
                         ('device_mode', ('file', 'hardware', 'standby')),
                         ('readiness', READINESS)]:
        output[key] = readback.get(key) if readback.get(key) in allowed else 'unknown'
    return {'ok': True, 'result': output, 'error': None}


class Audit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        context = {'correlation': uuid.uuid4().hex, 'operation': 'protocol', 'result': 'transport'}
        reset = request_audit.set(context)
        async def observed(message):
            if message['type'] == 'http.response.start':
                user = scope.get('user')
                client = getattr(user, 'display_name', 'anonymous')
                # Only validated registry client IDs, never headers or wire IDs.
                if not isinstance(client, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', client):
                    client = 'anonymous'
                audit.info('remote_mcp correlation=%s client=%s operation=%s result=%s status=%d',
                           context['correlation'], client, context['operation'], context['result'], message['status'])
            await send(message)
        try:
            await self.app(scope, receive, observed)
        finally:
            request_audit.reset(reset)


class HTTPRequireAuth(RequireAuthMiddleware):
    async def __call__(self, scope, receive, send):
        # SDK RequireAuthMiddleware is a route wrapper, not lifespan middleware.
        if scope['type'] == 'lifespan':
            return await self.app(scope, receive, send)
        if (scope['type'] == 'http' and scope['method'] == 'GET'
                and scope['path'] == '/.well-known/oauth-protected-resource'):
            return await self.app(scope, receive, send)
        context = request_audit.get()
        if context is not None and 'auth' in scope:
            context['control'] = CONTROL_SCOPE in scope['auth'].scopes
        return await super().__call__(scope, receive, send)


def may_control():
    """Does the token of this request carry the control scope? No request, no control."""
    return (request_audit.get() or {}).get('control') is True


def create_app(*, audience, grant_file=None, source_revision, upstream=None,
               issuer=None, jwks_file=None, policy_file=None, read_only=False):
    url = urlsplit(audience)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password
            or url.path != '/mcp' or url.query or url.fragment):
        raise ValueError('Exact HTTPS resource URL ending /mcp required')
    if not re.fullmatch(r'[0-9a-f]{40}', source_revision):
        raise ValueError('Exact committed source revision required')
    upstream = upstream or Adapter()
    if issuer is not None:
        from .remote_oauth import OAuthVerifier
        verifier = OAuthVerifier(issuer, audience, jwks_file, policy_file)
    elif grant_file is not None:
        verifier = GrantVerifier(grant_file, audience)  # legacy isolated/client API, not ChatGPT
    else:
        raise ValueError('OAuth verifier configuration required')

    def envelope(value):
        return {**value, 'source': {'connector_revision': source_revision,
                                  'upstream_revision': None, 'upstream_identity': 'unverified'},
                'observed_at': datetime.now(timezone.utc).isoformat()}

    def status():
        try:
            value = projection(upstream.call('status', {}))
        except Exception:
            value = {'ok': False, 'error': {'code': 'upstream_unavailable'}}
        context = request_audit.get()
        if context is not None:
            context['result'] = 'ok' if value['ok'] else 'upstream_unavailable'
        return envelope(value)

    registry = Tools(upstream.call, legacy=False)

    def control():
        return not read_only and may_control()

    def garage_capabilities():
        audit_operation('garage_capabilities', 'ok')
        names = [*TOOLS, *(t['name'] for t in list_tools() if t['name'] not in TOOLS)]
        return envelope({'ok': True, 'result': {'tools': names, 'scope': SCOPE, 'read_only': not control(),
                                               'sound_authority': control()}})

    # name -> (description, handler); these answers never contain raw upstream data.
    fixed = {
        'garage_status': ('Sanitized software status; never proof of audible playback or silence.', status),
        'garage_capabilities': ('The tools this connection may use.', garage_capabilities),
        'garage_diagnostics': ('Bounded sanitized availability/readiness only, no logs or private state.', status)}

    def list_tools():
        return [{'name': name, 'description': text, 'annotations': {'readOnlyHint': True},
                 'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}}
                for name, (text, _) in fixed.items()] + [
                    t for t in registry.list() if control() or REGISTRY.get(t['name']).access_level == READ]

    def call_tool(name, arguments):
        allowed = {t['name'] for t in list_tools()}
        if name not in allowed or (name in fixed and arguments != {}):
            audit_operation('denied', 'denied')
            return failure('read_only_operation_denied' if not control() else
                           'invalid_arguments' if name in fixed else 'unknown_tool',
                           'This connection does not offer that call',
                           ['Use a listed tool with its exact inputSchema',
                            *([] if control() else [f'Changes need a token with the {CONTROL_SCOPE} scope and a server '
                                                    'that is not in read-only mode'])])
        audit_operation(name, 'started')
        if name in fixed:
            return fixed[name][1]()
        try:
            value = registry.call(name, arguments)
        except Exception:
            value = failure('upstream_unavailable', 'Garage Audio is not available; no change is claimed')
        audit_operation(name, 'ok' if value['ok'] else 'failed')
        return value

    server = fast_mcp('garage-audio-read-only' if read_only else 'garage-audio',
                      'Read-only view of one Garage Audio system. ' + SAFETY_TEXT if read_only else INSTRUCTIONS,
                      list_tools, call_tool, stateless_http=True, json_response=True, streamable_http_path='/mcp',
                      max_request_body_size=READ_REQUEST_BODY if read_only else MAX_REQUEST_BODY,
                      transport_security=TransportSecuritySettings(
                          allowed_hosts=[url.netloc], allowed_origins=[f'https://{url.netloc}']))
    metadata_url = f'https://{url.netloc}/.well-known/oauth-protected-resource'
    if issuer is not None:
        from starlette.responses import JSONResponse
        @server.custom_route('/.well-known/oauth-protected-resource', methods=['GET'])
        async def protected_resource_metadata(request):
            return JSONResponse({'resource':audience, 'authorization_servers':[issuer],
                                 'scopes_supported':[SCOPE] if read_only else [SCOPE,CONTROL_SCOPE],
                                 'bearer_methods_supported':['header']})

    @server.resource('garage://remote/status')
    def status_resource() -> str:
        audit_operation('resource_status', 'started')
        return json.dumps(status(), allow_nan=False)

    app = server.streamable_http_app()
    # SDK transport lifespan remains on this Starlette app. Authentication covers
    # every route (including unknown routes), and is checked on every HTTP request.
    app.add_middleware(HTTPRequireAuth, required_scopes=[SCOPE],
                       resource_metadata_url=metadata_url if issuer is not None else None)
    app.add_middleware(AuthenticationMiddleware,
                       backend=BearerAuthBackend(verifier))
    app.add_middleware(Audit)
    return app


def read_only_setting(value):
    if value.strip().lower() not in ('', '0', 'false', 'no', '1', 'true', 'yes'):
        raise ValueError('GARAGE_REMOTE_READ_ONLY must be true or false')
    return value.strip().lower() in ('1', 'true', 'yes')


def main():
    import uvicorn
    audit.setLevel(logging.INFO)
    audit.addHandler(logging.StreamHandler())
    audit.propagate = False
    app = create_app(audience=os.environ['GARAGE_REMOTE_RESOURCE'],
                     issuer=os.environ['GARAGE_REMOTE_ISSUER'],
                     jwks_file=os.environ['GARAGE_REMOTE_JWKS_FILE'],
                     policy_file=os.environ['GARAGE_REMOTE_POLICY_FILE'],
                     source_revision=os.environ['GARAGE_REMOTE_SOURCE_REVISION'],
                     read_only=read_only_setting(os.environ.get('GARAGE_REMOTE_READ_ONLY', '')))
    # Private reverse-proxy upstream only. Never bind a public/LAN socket here.
    uvicorn.run(app, host='127.0.0.1', port=8101, access_log=False, proxy_headers=False)


if __name__ == '__main__':
    main()
