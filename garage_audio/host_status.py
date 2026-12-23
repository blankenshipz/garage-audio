"""Read-only status page that works while the dashboard is down.

Standard library only. The page shows the recovery state and what to do about it, as
audio_recovery.collect_status reports it. Nothing here takes a lock, writes a file, starts a
subprocess or opens a sound device, and no request can change anything.

The network sees only VIEW_KEYS. The state root path, generation and invocation ids, receipt
names, failure details and the heartbeat tolerance stay on the host.
"""
import datetime
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import socketserver
import sys
from urllib.parse import urlsplit

from .audio_recovery import DEFAULT_ROOT, SERVICE, STATE_HELP, collect_status

DEFAULT_BIND, DEFAULT_PORT = '127.0.0.1', 8099
REFRESH_SECONDS = 10
VIEW_KEYS = ('state', 'explanation', 'restart_guidance', 'retries', 'retries_remaining',
             'dhcp_outage_attempts', 'device_outage_attempts', 'state_age_seconds',
             'heartbeat_age_seconds', 'notes')
# Loopback and RFC 1918. ipaddress.is_private also covers 0.0.0.0 and other special ranges.
BIND_NETWORKS = tuple(ipaddress.IPv4Network(text) for text in
                      ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
HEADERS = (('Cache-Control', 'no-store'),
           ('X-Content-Type-Options', 'nosniff'),
           ('Referrer-Policy', 'no-referrer'),
           ('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'"))
UNREADABLE = {
    'state': 'unknown',
    'explanation': 'The recovery state could not be read: the state directory is missing, or this '
                   'page is not allowed to read it.',
    'restart_guidance': 'Run this page as the account that owns the state directory, and check the '
                        f'service manager (systemctl status {SERVICE}) before starting anything.'}
ROWS = (('Retries used', 'retries'), ('Retries remaining', 'retries_remaining'),
        ('DHCP outage attempts', 'dhcp_outage_attempts'),
        ('Device outage attempts', 'device_outage_attempts'),
        ('Time in this state', 'state_age_seconds'),
        ('Time since the last guard heartbeat', 'heartbeat_age_seconds'))
STYLE = ('body{font:1.1rem/1.5 system-ui,sans-serif;max-width:42rem;margin:2rem auto;padding:0 1rem;'
         'color:#1c1c1c;background:#fff}th{text-align:left;font-weight:normal;padding-right:1.5rem}'
         '.next{border-left:.3rem solid #666;padding-left:1rem}.notes{font-size:.9rem;color:#555}')


def view(report):
    """The part of a collect_status report that may leave the host; always every VIEW_KEYS key."""
    result = {key: report.get(key) for key in VIEW_KEYS}
    if not isinstance(result['state'], str) or result['state'] not in STATE_HELP:
        result['state'] = 'unknown'
    result['notes'] = list(result['notes'] or ())
    return result


def collect(root=DEFAULT_ROOT):
    """Current view of root. Never raises for a missing, unreadable or malformed root."""
    try:
        root = Path(root)
        record = root / 'recovery-state.json'
        # collect_status reports an unreadable record as an absent one, so check access first.
        if (root.is_dir() and os.access(root, os.R_OK | os.X_OK)
                and (not record.exists() or os.access(record, os.R_OK))):
            return view(collect_status(root))
    except Exception:  # the page must stay up; the exception text could name the root
        pass
    return view(UNREADABLE)


def _duration(seconds):
    try:
        return str(datetime.timedelta(seconds=round(seconds)))
    except OverflowError:
        return f'{seconds} seconds'


def render(view, dashboard_url=None):
    """One self-contained HTML page. dashboard_url must have passed validate_url."""
    def text(value):
        return html.escape(str(value), quote=True)

    rows = ''.join(
        f'<tr><th scope="row">{text(label)}</th>'
        f'<td>{text(_duration(view[key]) if key.endswith("_seconds") else view[key])}</td></tr>\n'
        for label, key in ROWS if view.get(key) is not None)
    notes = ''.join(f'<li>{text(note)}</li>\n' for note in view['notes'])
    link = (f'<p><a href="{text(dashboard_url)}">Open the dashboard</a></p>\n'
            if dashboard_url and view['state'] == 'ready' else '')
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<meta http-equiv="refresh" content="{REFRESH_SECONDS}">\n'
            f'<title>Garage Audio: {text(view["state"])}</title>\n<style>{STYLE}</style>\n</head>\n<body>\n'
            f'<h1>Garage Audio: {text(view["state"])}</h1>\n<p>{text(view["explanation"])}</p>\n'
            f'<h2>What to do</h2>\n<p class="next">{text(view["restart_guidance"])}</p>\n{link}'
            + (f'<table>\n{rows}</table>\n' if rows else '')
            + (f'<ul class="notes">\n{notes}</ul>\n' if notes else '')
            + '</body>\n</html>\n')


def validate_bind(text):
    """A literal loopback or RFC 1918 IPv4 address, or ValueError. Names are never resolved."""
    try:
        address = ipaddress.IPv4Address(str(text))
    except ValueError:
        raise ValueError('bind must be a literal IPv4 address, not a host name') from None
    if not any(address in network for network in BIND_NETWORKS):
        raise ValueError('bind must be a loopback or private (RFC 1918) IPv4 address')
    return str(address)


def validate_port(value):
    text = str(value)
    if not (text.isascii() and text.isdigit() and len(text) <= 5 and 1024 <= int(text) <= 65535):
        raise ValueError('port must be a whole number from 1024 to 65535')
    return int(text)


def validate_url(text):
    """An http(s) URL with a host. Embedded credentials are refused: the page would show them."""
    text = str(text)
    try:
        parts = urlsplit(text)
        valid = parts.scheme in ('http', 'https') and parts.hostname and '@' not in parts.netloc
        parts.port  # raises ValueError when malformed
    except ValueError:
        valid = False
    if not valid or not text.isprintable() or ' ' in text:
        raise ValueError('dashboard URL must be http:// or https:// with a host and no credentials')
    return text


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # an idle client must not hold a thread

    def version_string(self):
        return 'garage-audio-status'

    def log_message(self, *args):
        pass

    def reply(self, code, content_type, body, *extra):
        body = body.encode()
        # The base class omits every header for HTTP/0.9, also its default for malformed requests.
        self.request_version = 'HTTP/1.0'
        self.send_response(code)
        for name, value in (('Content-Type', content_type + '; charset=utf-8'),
                            ('Content-Length', str(len(body))), *HEADERS, *extra):
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        """The base class calls this for malformed requests and, with 501, for every method
        without a do_ function. Its own page would echo the request and lack HEADERS."""
        self.close_connection = True
        if code == 501:
            self.reply(405, 'text/plain', 'method not allowed\n', ('Allow', 'GET, HEAD'))
        else:
            self.reply(code, 'text/plain', 'not found\n' if code == 404 else 'bad request\n')

    def do_GET(self):
        path = self.path.partition('?')[0]
        if path == '/':
            self.reply(200, 'text/html', render(collect(self.server.root), self.server.dashboard_url))
        elif path == '/status.json':
            self.reply(200, 'application/json', json.dumps(collect(self.server.root), indent=2) + '\n')
        elif path == '/healthz':
            self.reply(200, 'text/plain', 'ok')
        else:
            self.send_error(404)

    do_HEAD = do_GET


class Server(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer.server_bind looks up the host name, which can hang while the network is down.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        error = sys.exception()
        if not isinstance(error, (ConnectionError, TimeoutError)):
            print(f'status page request failed: {type(error).__name__}', file=sys.stderr)


def make_server(bind, port, root, dashboard_url=None):
    """A bound server that is not serving yet. Port 0 (any free port) is allowed, for tests."""
    bind = validate_bind(bind)
    port = 0 if port == 0 else validate_port(port)
    dashboard_url = None if dashboard_url is None else validate_url(dashboard_url)
    server = Server((bind, port), Handler)
    server.root, server.dashboard_url = root, dashboard_url
    return server


def serve(bind=DEFAULT_BIND, port=DEFAULT_PORT, root=DEFAULT_ROOT, dashboard_url=None):
    """Serve until interrupted."""
    with make_server(bind, validate_port(port), root, dashboard_url) as server:
        server.serve_forever()
