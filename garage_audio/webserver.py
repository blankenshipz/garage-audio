"""Authenticated loopback/private-LAN dashboard; no raw control endpoints."""
import argparse
import hmac
import ipaddress
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
import os
import re
from pathlib import Path
import secrets
import signal
import threading
import time
from urllib.parse import urlsplit, unquote
from .application import Application, VIEWER_OPERATIONS, private_token
from .measurement_jobs import JobFailure
from .speaker_controller import request as speaker_request
from . import audio_public

def credential_equal(candidate, expected):
    # compare_digest(str,str) raises on non-ASCII. Reject rather than crash a
    # request thread; Unicode/escaped Unicode is never a valid generated token.
    return isinstance(candidate,str) and candidate.isascii() and len(candidate)<=4096 and hmac.compare_digest(candidate,expected)

PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))

TAILSCALE_NETWORK = ipaddress.IPv4Network('100.64.0.0/10')
DNS_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
SESSION_SECONDS = 3600
MAX_HTTP_SESSIONS = 128

def validate_authority(authority, *, https=False):
    """One exact host:port: localhost, private/Tailscale IPv4, or lowercase DNS name.

    Configuration is operator-owned, not supplied by a request. This does not
    publish any interface or grant wildcard access; deployment must bind only
    its verified private address. Forwarded headers never select an authority.
    Browsers omit the default port, so only an HTTPS authority may omit it.
    """
    if not isinstance(authority,str): raise ValueError('invalid configured authority')
    match=re.fullmatch(r'([a-z0-9.-]+)(?::([1-9][0-9]{0,4}))?',authority)
    if not match or (match[2] is None and not https) or int(match[2] or 443) > 65535:
        raise ValueError('exact canonical host:port required')
    host=match[1]
    if host in ('localhost','127.0.0.1'): return
    # URL parsers treat a numeric or 0x final label as an IPv4 address, never a name.
    if re.fullmatch(r'[0-9]+|0x[0-9a-f]*',host.rsplit('.',1)[-1]):
        try: address=ipaddress.IPv4Address(host)
        except ipaddress.AddressValueError:
            raise ValueError('invalid private IPv4 authority') from None
        if address not in TAILSCALE_NETWORK and not any(address in network for network in PRIVATE_NETWORKS):
            raise ValueError('only RFC1918 or 100.64.0.0/10 IPv4 authorities are supported')
    elif len(host) > 253 or not re.fullmatch(DNS_LABEL+r'(?:\.'+DNS_LABEL+')*',host):
        raise ValueError('conservative lowercase DNS hostname required')

def validate_trusted_lan(authority):
    """No-token access is only for one literal RFC1918 address, never CGNAT or a name."""
    validate_authority(authority)
    try: address=ipaddress.IPv4Address(authority.split(':')[0])
    except ipaddress.AddressValueError: address=None
    if address is None or not any(address in network for network in PRIVATE_NETWORKS):
        raise ValueError('trusted LAN mode requires one explicit accepted private LAN authority')

class LoginThrottle:
    """Failed-login backoff per client address plus a global cap, in bounded memory."""
    FREE_FAILURES = 4       # typing mistakes before any delay
    MAX_DELAY = 60
    SOURCE_TTL = 900
    MAX_SOURCES = 256
    GLOBAL_WINDOW = 60
    GLOBAL_FAILURES = 60    # above what one backed-off source can cause by itself

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.sources = {}   # address -> (failures, last failure, blocked until)
        self.recent = []    # failure times inside GLOBAL_WINDOW, at most GLOBAL_FAILURES

    def attempt(self, source, check):
        """Return (accepted, retry_after). A throttled attempt never evaluates check."""
        with self.lock:     # check and count are one step, so parallel guesses cannot race
            now = self.clock()
            self.recent = [t for t in self.recent if t > now-self.GLOBAL_WINDOW]
            self.sources = {k:v for k,v in self.sources.items() if v[1] > now-self.SOURCE_TTL}
            failures,_,blocked = self.sources.get(source,(0,0,0))
            wait = blocked-now
            if len(self.recent) >= self.GLOBAL_FAILURES:
                wait = max(wait,self.recent[0]+self.GLOBAL_WINDOW-now)
            if wait > 0: return False,max(1,math.ceil(wait))
            if check():
                self.sources.pop(source,None)
                return True,0
            failures += 1
            delay = min(self.MAX_DELAY,2**min(failures-self.FREE_FAILURES,10)) if failures > self.FREE_FAILURES else 0
            if source not in self.sources and len(self.sources) >= self.MAX_SOURCES:
                del self.sources[min(self.sources,key=lambda k:self.sources[k][1])]
            self.sources[source] = (failures,now,now+delay)
            self.recent.append(now)
            return False,0

class Server(ThreadingHTTPServer):
    # Drain bounded request handlers before releasing pinned stores. Daemon
    # threads would allow SIGTERM to discard a pending durable mutation.
    daemon_threads = False
    block_on_close = True

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address

    def __init__(self, address, app, token, web, allowed_authorities=None, *, trusted_lan_authority=None, https_authorities=None):
        super().__init__(address, Handler)
        self.app, self.token, self.web = app, token, Path(web).resolve()
        self.app.human_approval_available = self.server_address[0] == '127.0.0.1'
        port = self.server_address[1]
        self.authorities = set(allowed_authorities or [f'127.0.0.1:{port}',f'localhost:{port}'])
        self.https_authorities = frozenset(https_authorities or ())
        self.trusted_lan_authority=trusted_lan_authority
        try:
            for authority in self.authorities: validate_authority(authority,https=authority in self.https_authorities)
            if not self.https_authorities <= self.authorities:
                raise ValueError('HTTPS authorities must also be accepted authorities')
            if trusted_lan_authority:
                validate_trusted_lan(trusted_lan_authority)
                # Behind a proxy the socket address no longer shows where the client is.
                if trusted_lan_authority not in self.authorities or trusted_lan_authority in self.https_authorities:
                    raise ValueError('trusted LAN mode requires one explicit accepted private LAN authority')
        except ValueError:
            self.server_close()
            raise
        self.sessions = {}
        self.login_throttle = LoginThrottle()
        self.lan_admissions=[]
        self.human_sessions = {}
        self.session_lock = threading.Lock()

    def add_session(self, role, access_mode):
        """Create a session; caller holds session_lock. At capacity only the oldest go."""
        now = time.time()
        self.sessions = {k:v for k,v in self.sessions.items() if v['expires']>now}
        while len(self.sessions) >= MAX_HTTP_SESSIONS:
            del self.sessions[min(self.sessions,key=lambda k:self.sessions[k]['expires'])]
        sid = secrets.token_urlsafe(32)
        session = self.sessions[sid] = {'csrf':secrets.token_urlsafe(32),'expires':now+SESSION_SECONDS,
                                        'role':role,'access_mode':access_mode}
        return session,f'garage_session={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}'

    def server_close(self):
        harness = getattr(getattr(self,'app',None),'agent_harness',None)
        # Agent runs end first: closing waits for every request handler, and a run may take minutes.
        if hasattr(harness,'cancel_all'): harness.cancel_all()
        super().server_close()
        # The agent store pins a private directory descriptor; release it after the last handler.
        try:
            jobs = getattr(getattr(self,'app',None),'jobs',None)
            if jobs is not None: jobs.invalidate_all('application_shutdown')
        finally:
            if harness is not None: harness.close()

def serve_until_signal(server):
    """SIGTERM/SIGINT stop admission, drain handlers, then close owned state.

    HTTPServer.shutdown must run outside its serve_forever thread. No model or
    public audio command is started by lifecycle teardown; ordinary playback
    remains independent. Existing measurement grants are invalidated.
    """
    stopping = threading.Event()
    def stop(signum, frame):
        if not stopping.is_set():
            stopping.set()
            threading.Thread(target=server.shutdown,daemon=True).start()
    previous = {sig:signal.signal(sig,stop) for sig in (signal.SIGTERM,signal.SIGINT)}
    try:
        server.serve_forever(poll_interval=.1)
    finally:
        try: server.server_close()
        finally:
            for sig,handler in previous.items(): signal.signal(sig,handler)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # URLs, tokens and bodies must not enter request logs.

    def send(self, status, value, cookie=None, retry_after=None):
        body = json.dumps(value,allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.security_headers()
        if retry_after is not None: self.send_header('Retry-After',str(retry_after))
        if cookie:
            secure = '; Secure' if self.https() else ''
            for value in ([cookie] if isinstance(cookie,str) else cookie):self.send_header('Set-Cookie',value+secure)
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(body)

    def security_headers(self):
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def error(self,status,code,message,retry_after=None):
        self.send(status,{'ok':False,'result':None,'error':{'code':code,'message':message,'requirements':[]}},retry_after=retry_after)

    def https(self):
        # Exact operator configuration only; X-Forwarded-* is never consulted.
        return self.headers.get('Host','') in self.server.https_authorities

    def boundary(self, post=False):
        host = self.headers.get('Host','')
        if len(self.headers.get_all('Host',[]))!=1 or host not in self.server.authorities or self.path != urlsplit(self.path).path:
            self.error(403,'host_rejected','Exact configured authority required'); return False
        origin = self.headers.get('Origin')
        expected = ('https://' if self.https() else 'http://')+host
        if len(self.headers.get_all('Origin',[]))>1 or (post and origin != expected) or (origin and origin != expected):
            self.error(403,'origin_rejected','Same origin required'); return False
        if self.headers.get('Sec-Fetch-Site')=='cross-site':
            self.error(403,'origin_rejected','Cross-site requests rejected');return False
        return True

    def trusted_lan(self):
        # Host is client-supplied, so it is necessary but not sufficient: where the
        # listener can see the real destination, that must match as well.
        trusted = self.server.trusted_lan_authority
        if not trusted or self.headers.get('Host') != trusted: return False
        local = self.connection.getsockname()[0]
        if local == trusted.split(':')[0]: return True
        bound = self.server.server_address[0]
        # A loopback-only listener (tests, development) has only the Host to go by.
        if ipaddress.ip_address(bound).is_loopback: return True
        # Otherwise loopback is a local process claiming the LAN Host.
        if ipaddress.ip_address(local).is_loopback: return False
        # Docker publishes the loopback and LAN ports to a wildcard bind in the
        # container. NAT hides the original destination: both arrive on the bridge
        # address and cannot be told apart here, so a process on the Docker host can
        # still claim the LAN Host. The viewer role is what limits such a session:
        # reads, silence and the MA enrollment route, never operator changes.
        return bound == '0.0.0.0'

    @staticmethod
    def session_view(session):
        return {'csrf':session['csrf'],'role':session['role'],'access_mode':session['access_mode'],
                'can_mutate':session['role']!='viewer'}

    def operator_required(self):
        self.error(403,'operator_session_required','Sign in with the dashboard token to make changes')

    def session(self):
        cookies = SimpleCookie()
        try: cookies.load(self.headers.get('Cookie',''))
        except Exception: return None
        sid = cookies.get('garage_session')
        with self.server.session_lock:
            now = time.time()
            self.server.sessions = {k:v for k,v in self.server.sessions.items() if v['expires']>now}
            session=self.server.sessions.get(sid.value) if sid else None
        if session and session['access_mode']=='trusted-lan' and not self.trusted_lan():return None
        return session

    def do_HEAD(self):
        if not self.boundary(): return
        if self.path == '/healthz': self.send(200,{'ok':True})
        else: self.error(404,'not_found','Unknown endpoint')

    def do_GET(self):
        if not self.boundary(): return
        if self.path == '/healthz':  # Liveness only: no session, version, state or configuration.
            self.send(200,{'ok':True}); return
        if self.path == '/api/human/session':
            session = self.human_session()
            if not session: self.error(401,'human_authentication_required','Separate human authentication required'); return
            identity = session['identity']
            self.send(200,{'ok':True,'result':{'user':identity.user,'realm':identity.realm,'role':'human',
                'csrf':session['csrf'],'expires_at':identity.expires_at,'fresh_until':identity.authenticated_at+60},'error':None}); return
        if self.path.startswith('/api/'):
            session = self.session()
            cookie=None
            if not session and self.path=='/api/session' and self.trusted_lan():
                with self.server.session_lock:
                    now=time.time();self.server.sessions={k:v for k,v in self.server.sessions.items() if v['expires']>now}
                    self.server.lan_admissions=[t for t in self.server.lan_admissions if t>now-60]
                    # Anonymous admission is refused at capacity; it never evicts a session.
                    if len(self.server.sessions)>=MAX_HTTP_SESSIONS or len(self.server.lan_admissions)>=60:
                        self.error(429,'session_limit','Please wait before opening another session');return
                    session,cookie=self.server.add_session('viewer','trusted-lan')
                    self.server.lan_admissions.append(now)
            if not session: self.error(401,'authentication_required','Enter the private bootstrap token'); return
            if self.path == '/api/session': self.send(200,{'ok':True,'result':self.session_view(session),'error':None},cookie)
            elif self.path == '/api/speakers/status':
                if audio_public.deployment_mode() == 'docker':
                    result = self.server.app.execute('audio.status',{})
                    self.send(200 if result['ok'] else 409,result);return
                try:self.send(200,{'ok':True,'result':speaker_request({'cmd':'status','cookie':self.speaker_cookie()}),'error':None})
                except (OSError,RuntimeError,ValueError,PermissionError):self.error(409,'speakers_unavailable','Speaker controller or browser session unavailable')
            elif self.path == '/api/setup/ma/status':
                from . import ma_enrollment
                self.send(200,{'ok':True,'result':ma_enrollment.status(),'error':None})
            elif self.path == '/api/status': self.send(200,self.server.app.execute('status',{}))
            else: self.error(404,'not_found','Unknown endpoint')
            return
        relative = 'index.html' if self.path == '/' else unquote(self.path.removeprefix('/assets/'))
        if self.path != '/' and not self.path.startswith('/assets/'):
            self.error(404,'not_found','Unknown asset'); return
        p = (self.server.web/relative).resolve()
        if not p.is_relative_to(self.server.web) or not p.is_file() or p.suffix not in ('.html','.css','.js','.svg','.png','.ico'):
            self.error(404,'not_found','Unknown asset'); return
        body = p.read_bytes()
        if self.path=='/' and self.trusted_lan():
            body=body.replace(b'<body>',b'<body data-trusted-lan="true">').replace(b'<section id="login-panel"',b'<section hidden id="login-panel"')
        self.send_response(200);self.security_headers()
        self.send_header('Content-Type',mimetypes.guess_type(p.name)[0] or 'application/octet-stream')
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)

    def do_POST(self):
        if not self.boundary(True): return
        if self.path == '/api/setup/ma/enroll':
            self.ma_enroll_post();return
        if self.path.startswith('/api/human/') and not self.human_local():
            self.error(403,'confidential_origin_required','Human authority disabled on shared/wildcard/container listener; do not send human credentials'); return
        try:
            length = int(self.headers.get('Content-Length','0'))
            if not 0 < length <= 1048576 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0] != 'application/json': raise ValueError()
            body = json.loads(self.rfile.read(length),parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            if not isinstance(body,dict): raise ValueError()
        except (ValueError,UnicodeError):
            self.error(400,'invalid_request','Bounded JSON object required');return
        if self.path.startswith('/api/human/'):
            self.human_post(body); return
        if self.path == '/api/login':
            accepted,retry_after = self.server.login_throttle.attempt(self.client_address[0],
                lambda:set(body) == {'token'} and credential_equal(body['token'],self.server.token))
            if retry_after:
                self.error(429,'login_throttled','Too many failed sign-ins; wait before trying again',retry_after);return
            if not accepted:
                self.error(401,'authentication_required','Invalid bootstrap credential');return
            with self.server.session_lock: session,cookie = self.server.add_session('automation','token')
            self.send(200,{'ok':True,'result':self.session_view(session),'error':None},cookie);return
        session = self.session()
        if not session:
            self.error(401,'authentication_required','Session required');return
        if not credential_equal(self.headers.get('X-CSRF-Token',''),session['csrf']):
            self.error(403,'csrf_rejected','CSRF token required');return
        if self.path == '/api/logout':
            # Narrow speaker cookie is not sent to /api/logout. The automation
            # session remembers only its own associated possession for revoke.
            if session.get('speaker_cookie'):
                try:
                    if audio_public.deployment_mode() == 'docker':
                        audio_public.request('audio.stop')
                    else:
                        speaker_request({'cmd':'revoke','cookie':session['speaker_cookie']})
                except (OSError,RuntimeError,PermissionError,ValueError,audio_public.AudioFailure):
                    self.error(409,'speaker_revocation_unverified','Logout not completed: keep dashboard open and press Stop.');return
            # A viewer leaving must not cancel the operator's measurement jobs.
            if session['role'] != 'viewer': self.server.app.jobs.invalidate_all('automation_logout')
            with self.server.session_lock:
                self.server.sessions = {k:v for k,v in self.server.sessions.items() if v is not session}
            self.send(200,{'ok':True,'result':{'logged_out':True},'error':None},['garage_session=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict','garage_speakers_v1=; Max-Age=0; Path=/api/speakers; HttpOnly; SameSite=Strict']);return
        if self.path.startswith('/api/speakers/'):
            self.speaker_post(body,session);return
        if self.path == '/api/chat/stream':
            if session['role']=='viewer': self.operator_required();return
            self.chat_stream(body);return
        if self.path != '/api/operations':
            self.error(404,'not_found','Unknown endpoint');return
        if set(body) != {'operation','args'}:
            self.error(400,'invalid_request','Expected operation and args');return
        if session['role']=='viewer' and not (isinstance(body['operation'],str) and body['operation'] in VIEWER_OPERATIONS):
            self.operator_required();return
        self.send(200,self.server.app.execute(body['operation'],body['args']))

    def chat_stream(self, args):
        """agent.run as server-sent events: run_start, delta, tool_call, tool_result, then done or
        error. A request refused before it starts gets the ordinary JSON envelope. A browser that
        goes away does not stop the run; agent.cancel does.
        """
        streaming = connected = ended = False

        def write(event):
            nonlocal connected, ended
            ended = ended or event['type'] in ('done','error')
            if not connected: return
            data = {k:v for k,v in event.items() if k != 'type'}
            frame = ': ping\n\n' if event['type'] == 'ping' else f"event: {event['type']}\ndata: {json.dumps(data,allow_nan=False)}\n\n"
            try: self.wfile.write(frame.encode());self.wfile.flush()
            except (OSError,ValueError): connected = False

        def on_event(event):
            nonlocal streaming, connected
            if not streaming:
                streaming = connected = True
                try:
                    self.send_response(200);self.send_header('Content-Type','text/event-stream; charset=utf-8')
                    self.send_header('X-Accel-Buffering','no');self.security_headers();self.end_headers()
                except (OSError,ValueError): connected = False
            write(event)

        result = self.server.app.execute('agent.run',args,on_event)
        if not streaming: self.send(200,result)
        elif not ended: write({'type':'error','error':result['error'] or {'code':'service_unavailable','message':'The agent run could not complete','requirements':[]}})

    def ma_enroll_post(self):
        """Human browser-only credential boundary, checked BEFORE body processing.

        The configured trusted LAN HTTP origin is explicitly authorized for MA
        enrollment, NOT for measurement-human authentication or sound approval.
        Token bootstrap/MCP sessions cannot use this route.
        """
        from . import ma_enrollment
        if not self.trusted_lan():
            self.error(403,'ma_enrollment_origin_required','Use the configured garage LAN dashboard');return
        session=self.session()
        if not session or session.get('access_mode')!='trusted-lan':
            self.error(401,'ma_enrollment_session_required','Open the garage dashboard first');return
        if len(self.headers.get_all('X-CSRF-Token',[]))!=1 or not credential_equal(self.headers.get('X-CSRF-Token',''),session['csrf']):
            self.error(403,'csrf_rejected','CSRF token required');return
        def unique(pairs):
            value={}
            for key,item in pairs:
                if key in value:raise ValueError()
                value[key]=item
            return value
        body={}
        try:
            if len(self.headers.get_all('Content-Length',[]))!=1 or self.headers.get('Transfer-Encoding'):
                raise ValueError()
            length=int(self.headers['Content-Length'])
            if not 0<length<=16384 or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError()
            body=json.loads(self.rfile.read(length),object_pairs_hook=unique,
                            parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
            if not isinstance(body,dict):raise ValueError()
            result=ma_enrollment.enroll(self.server.app.root,body)
        except ma_enrollment.EnrollmentFailure as error:
            self.error(error.status,error.code,'Music Assistant enrollment did not complete; no playback authority granted');return
        except (ValueError,UnicodeError):
            self.error(400,'invalid_enrollment_request','Bounded enrollment object required');return
        except Exception:
            self.error(503,'ma_installer_unavailable','Music Assistant enrollment is unavailable');return
        finally:
            if isinstance(body,dict):body.clear()
        self.send(200,{'ok':True,'result':result,'error':None})

    def speaker_cookie(self):
        raw=self.headers.get('Cookie','')
        # Cookie scope ignores ports on the same IP. Never choose between
        # duplicate narrow/broad-path cookies; reject ambiguous possession.
        if len(self.headers.get_all('Cookie',[]))!=1 or len(re.findall(r'(?:^|;)\s*garage_speakers_v1=',raw))!=1:
            raise PermissionError('exact separate speaker cookie required')
        cookies=SimpleCookie();cookies.load(raw)
        return cookies['garage_speakers_v1'].value

    def speaker_post(self,body,session):
        command=self.path.removeprefix('/api/speakers/')
        if command not in ('session','setup','stop','action','enable') or set(body)!=({'action'} if command=='enable' else set()):
            self.error(400,'invalid_request','Exact speaker operation required');return
        # 'session' only issues the possession cookie that status readback requires.
        if session['role']=='viewer' and command not in ('session','stop'):
            self.operator_required();return
        if audio_public.deployment_mode() == 'docker':
            if command != 'stop':
                self.error(409,'legacy_speaker_operation_unavailable','Docker playback is Spotify-owned; manual legacy enable/session is unavailable');return
            result = self.server.app.execute('audio.stop',{})
            self.send(200 if result['ok'] else 409,result);return
        try:
            cookie=None
            if command=='session':
                try:result=speaker_request({'cmd':'resume','cookie':self.speaker_cookie()})
                except (PermissionError,RuntimeError):
                    result=speaker_request({'cmd':'session'});cookie=result.pop('cookie')
                ordinary=self.session()
                if ordinary is None:raise PermissionError('automation session expired')
                with self.server.session_lock:ordinary['speaker_cookie']=cookie or self.speaker_cookie()
            else:
                payload={'cmd':command} if command=='stop' else {'cmd':command,'cookie':self.speaker_cookie(),'csrf':self.headers.get('X-Speaker-CSRF','')}
                if command=='enable':payload['action']=body['action']
                result=speaker_request(payload)
            header=('garage_speakers_v1='+cookie+'; HttpOnly; SameSite=Strict; Path=/api/speakers; Max-Age=600') if cookie else None
            self.send(200,{'ok':True,'result':result,'error':None},header)
        except (OSError,RuntimeError,PermissionError,ValueError):
            self.error(409,'speaker_operation_rejected','Speaker operation rejected; refresh readiness. Phone pairing and a fresh prepared action are required to enable.')

    def human_session(self):
        if not self.human_local(): return None
        cookies = SimpleCookie()
        try: cookies.load(self.headers.get('Cookie',''))
        except Exception: return None
        sid = cookies.get('garage_human')
        with self.server.session_lock:
            session = self.server.human_sessions.get(sid.value) if sid else None
        if session and self.server.app.humans.current(session['identity']): return session
        if session: self.server.app.jobs.revoke_identity(session['identity'].session)
        return None

    def human_post(self, body):
        if not self.human_local():
            self.error(403,'confidential_origin_required','Use loopback through a confidential SSH tunnel; LAN plaintext is not human authority'); return
        path = self.path; session = self.human_session()
        if path != '/api/human/login':
            if not session: self.error(401,'human_authentication_required','Bootstrap automation cannot elevate to human authority'); return
            if not credential_equal(self.headers.get('X-CSRF-Token',''),session['csrf']):
                self.error(403,'csrf_rejected','Separate human CSRF required'); return
        if path in ('/api/human/login','/api/human/reauth'):
            if set(body) != {'user','password'} or not isinstance(body['user'],str) or credential_equal(body.get('password'),self.server.token):
                self.error(401,'human_authentication_required','Independent human credentials required; bootstrap is always automation'); return
            try:
                sid = secrets.token_urlsafe(32)
                identity = self.server.app.humans.authenticate(body['user'],body['password'],sid)
            except (OSError,ValueError,TypeError):
                self.error(401,'human_authentication_required','Independent operator-provisioned human verifier and correct credentials required'); return
            if session: self.server.app.jobs.revoke_identity(session['identity'].session)
            csrf = secrets.token_urlsafe(32)
            with self.server.session_lock:
                # Never silently clear authorized sessions at capacity.
                self.server.human_sessions = {k:v for k,v in self.server.human_sessions.items() if v['identity'].expires_at > time.time()}
                if len(self.server.human_sessions) >= 32:
                    self.server.app.humans.revoke(sid)
                    self.error(429,'human_session_limit','Human session limit reached'); return
                self.server.human_sessions[sid] = {'identity':identity,'csrf':csrf}
                if session: self.server.human_sessions.pop(session['identity'].session,None)
            self.send(200,{'ok':True,'result':{'user':identity.user,'realm':identity.realm,'role':'human','csrf':csrf,
                'expires_at':identity.expires_at,'fresh_until':identity.authenticated_at+60},'error':None},
                'garage_human='+sid+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=300'); return
        if path == '/api/human/logout':
            if body: self.error(400,'invalid_request','Empty object required'); return
            self.server.app.jobs.revoke_identity(session['identity'].session)
            with self.server.session_lock: self.server.human_sessions.pop(session['identity'].session,None)
            self.send(200,{'ok':True,'result':{'logged_out':True},'error':None},'garage_human=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'); return
        if path in ('/api/human/approve','/api/human/revoke'):
            expected = {'id','manifest_sha256'} if path.endswith('approve') else {'id'}
            if set(body) != expected or not isinstance(body.get('id'),str) or not re.fullmatch('[a-f0-9]{32}',body['id']):
                self.error(400,'invalid_request','Exact bounded approval/revoke schema required'); return
            try:
                if path.endswith('approve'):
                    if not isinstance(body['manifest_sha256'],str) or not re.fullmatch('[a-f0-9]{64}',body['manifest_sha256']): raise ValueError()
                    result = self.server.app.jobs.approve(body['id'],body['manifest_sha256'],session['identity'])
                else: result = self.server.app.jobs.cancel(body['id'],'human_revoked')
                self.send(200,{'ok':True,'result':result,'error':None})
            except JobFailure as e:
                self.send(409,{'ok':False,'result':None,'error':{'code':e.code,'message':e.message,'requirements':e.requirements}})
            except (OSError,ValueError,TypeError): self.error(400,'invalid_request','Approval failed bounded validation')
            return
        self.error(404,'not_found','No human enrollment or elevation endpoint exists')

    def human_local(self):
        # Host/Origin alone can be forged by a non-browser LAN client. Do not
        # trust forwarded headers or Docker NAT to prove a confidential origin.
        return (self.server.server_address[0] == '127.0.0.1' and self.server.app.human_approval_available and
                self.connection.getsockname()[0] == '127.0.0.1' and self.client_address[0] == '127.0.0.1' and
                self.headers.get('Host','').split(':')[0] in ('127.0.0.1','localhost'))

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--port',type=int,default=8098)
    p.add_argument('--bind',choices=('127.0.0.1','0.0.0.0'),default=os.environ.get('GARAGE_APP_BIND','127.0.0.1'))
    p.add_argument('--state',default=os.environ.get('GARAGE_APP_STATE','/var/lib/garage-dashboard'))
    p.add_argument('--web',default=str(Path(__file__).resolve().parents[1]/'web'))
    a = p.parse_args()
    token = private_token(os.environ['GARAGE_APP_TOKEN_FILE'])
    authorities = os.environ.get('GARAGE_APP_AUTHORITIES')
    https_authorities = os.environ.get('GARAGE_APP_HTTPS_AUTHORITIES')
    serve_until_signal(Server((a.bind,a.port),Application(a.state),token,a.web,authorities.split(',') if authorities else None,
           trusted_lan_authority=os.environ.get('GARAGE_TRUSTED_LAN_AUTHORITY'),
           https_authorities=https_authorities.split(',') if https_authorities else None))

if __name__ == '__main__': main()
