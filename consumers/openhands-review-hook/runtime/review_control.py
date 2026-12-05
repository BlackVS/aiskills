"""Authenticated settings API for the Auto Reviews Canvas App."""
import hmac
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import socketserver
from http.server import BaseHTTPRequestHandler, HTTPServer

from canvas_discovery import Refused, normalize_effort, probe_shape, selection_parts
from review_policy import PairMismatch, load_settings, profiles, save_settings

REPLIED = object()  # json_body() already answered the request
CANVAS_CHECK_PATH = '/api/settings'  # an authenticated Canvas read; only its status is used
CANVAS_CHECK_SECONDS = 5  # the whole check, from the start of connecting to the answer's last header
CREDENTIAL_HEADERS = ('X-Session-API-Key', 'Authorization')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect is an answer other than 2xx: the request is refused


def canvas_admits(headers):
    """Whether Canvas accepts these credentials: the request's own X-Session-API-Key and
    Authorization headers, and no other, are sent to Canvas's settings read, and only a 2xx
    answer admits. Its body is never read. A credential header that appears twice, a redirect,
    any other status, no complete answer within CANVAS_CHECK_SECONDS of the start, or a failed
    connection refuses, so a site whose Canvas checks keys keeps this API exactly as closed,
    and one whose Canvas does not opens both alike. A value folded over several lines
    (obs-fold, which http.server keeps with its CR LF) is refused rather than passed on, so
    what Canvas reads is never a matter of its parser.

    The request runs in a worker thread that is waited for at most CANVAS_CHECK_SECONDS, and an
    answer counts only when it was complete by then: a socket timeout bounds each read alone,
    and an answer whose headers arrive in parts could pass every read and still be late."""
    forwarded = {}
    for name in CREDENTIAL_HEADERS:
        values = headers.get_all(name) or []
        if len(values) > 1 or any('\r' in value or '\n' in value for value in values):
            return False
        if values:
            forwarded[name] = values[0]
    base = os.environ.get('OPENHANDS_API', 'http://127.0.0.1:8000').rstrip('/')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    deadline = time.monotonic() + CANVAS_CHECK_SECONDS
    answers = []

    def check():
        try:
            # the per-read timeout only ends a worker that the deadline has already given up on
            with opener.open(urllib.request.Request(base + CANVAS_CHECK_PATH, headers=forwarded),
                             timeout=CANVAS_CHECK_SECONDS) as response:
                admitted = 200 <= response.status < 300
        except (OSError, ValueError, http.client.HTTPException):
            admitted = False
        answers.append((admitted, time.monotonic()))

    worker = threading.Thread(target=check, daemon=True)
    worker.start()
    worker.join(max(0, deadline - time.monotonic()))
    return bool(answers) and answers[0][0] and answers[0][1] <= deadline


class DiscoveryFailed(OSError):
    """The discovery helper gave no usable answer. Its text stays generic; `reason` is a fixed
    description for the service log, never the helper's output (which may hold credentials)."""
    def __init__(self, reason):
        super().__init__('Canvas discovery failed')
        self.reason = reason


class ProfileLimitReached(Exception):
    """Canvas's profile store is full; the helper's message (counts only) is for the user."""


REFUSALS = {  # what the person reads for each reason the helper names
    'model': 'this model is no longer offered by its provider',
    'effort': 'this reasoning effort is no longer offered for the model',
}
ROLE_NAMES = {'primary': 'Primary reviewer', 'secondary': 'Secondary reading profile', 'fallback': 'Fallback reviewer'}


class SelectionRefused(Exception):
    """A selection its provider does not offer now. `reason` is a key of REFUSALS; `role` is the
    role it was chosen for, when known; `index` is its place in the helper's request."""
    def __init__(self, reason, role=None, index=None):
        super().__init__(reason)
        self.reason, self.role, self.index = reason, role, index

    def text(self):
        where = ROLE_NAMES.get(self.role, 'A selection')
        return f'{where}: {REFUSALS[self.reason]}. Nothing was saved. Reload, then choose again.'


def discovery(action, **kwargs):
    source = Path(__file__).with_name('canvas_discovery.py').read_text()
    command = ['docker', 'exec', '-i', '-e', 'OPENHANDS_SUPPRESS_BANNER=1',
        os.environ.get('CANVAS_CONTAINER', 'openhands-canvas'), 'python', '-c', source]
    result = subprocess.run(command, input=json.dumps(dict(action=action, **kwargs)),
        text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=55)
    if result.returncode:
        raise DiscoveryFailed(f'helper exited with status {result.returncode}')
    try:
        data = json.loads(result.stdout)
    except ValueError:  # a control-plane failure, not an invalid request
        raise DiscoveryFailed('helper output is not JSON') from None
    if not isinstance(data, dict):
        raise DiscoveryFailed('helper output is not a JSON object')
    if data.get('error') == 'profile-limit' and isinstance(data.get('message'), str):
        raise ProfileLimitReached(data['message'])
    # only a save asks for selections: the same answer to any other action is a helper failure
    if action == 'prepare_all' and data.get('error') == 'refused' and isinstance(data.get('reason'), str) and data['reason'] in REFUSALS:
        raise SelectionRefused(data['reason'], index=data.get('index'))
    if 'error' in data:
        raise DiscoveryFailed('helper reported an error')
    return data


def failure_reason(error):
    """What went wrong on the control plane, safe to log: fixed text and numbers only, never an
    exception's message (a timeout's quotes the whole command, a helper's may quote its output)."""
    if isinstance(error, DiscoveryFailed):
        return error.reason
    if isinstance(error, subprocess.TimeoutExpired):
        return f'helper timed out after {error.timeout:g} s'
    errno = getattr(error, 'errno', None)
    return type(error).__name__ + (f' (errno {errno})' if errno else '')


def log_unavailable(what, error):
    """The user sees a fixed "unavailable" text; the operator finds the reason in the journal."""
    print(f'review-control: {what} unavailable: {failure_reason(error)}', file=sys.stderr, flush=True)


def forge_status(directory=None, now=None):
    """The receivers' last contact with their forges, from the forge-status-<forge>.json files
    they write beside their run state (review_runner.ForgeStatus). A receiver that checks on a
    schedule (`interval` > 0) and has not written for three intervals and a minute is `stale`:
    it has stopped, or hangs. A file that cannot be read or has the wrong shape is listed as
    unreadable rather than dropped, so a broken receiver never looks like a missing one."""
    directory = Path(directory or os.environ.get('REVIEW_RUNS_DIR', '/opt/openhands/hooks'))
    now = time.time() if now is None else now
    forges = []
    for path in sorted(directory.glob('forge-status-*.json')):
        name = path.name[len('forge-status-'):-len('.json')]
        try:
            data = json.loads(path.read_text())
            fields = {'ok': bool, 'checked': int, 'interval': int}
            if not isinstance(data, dict) or any(type(data.get(k)) is not t for k, t in fields.items()):
                raise ValueError('shape')
            since, error = data.get('since'), data.get('error')
            if not (since is None or type(since) is int) or not (error is None or isinstance(error, str)):
                raise ValueError('shape')
        except (OSError, ValueError):
            forges.append({'forge': name, 'ok': False, 'checked': None, 'since': None,
                           'error': 'status file unreadable', 'interval': 0, 'stale': False})
            continue
        stale = data['interval'] > 0 and now - data['checked'] > 3 * data['interval'] + 60
        forges.append({'forge': name, 'ok': data['ok'], 'checked': data['checked'], 'since': since,
                       'error': error[:200] if error else None, 'interval': data['interval'], 'stale': stale})
    return {'forges': forges, 'now': int(now)}


MAX_DRAIN = 64 << 10  # bytes of an unread request body read before the close
DRAIN_SECONDS = 1.0   # at most this long: the server is single-threaded


class LocalHTTPServer(HTTPServer):
    """An HTTPServer that skips the reverse lookup HTTPServer.server_bind makes for its
    server_name (socket.getfqdn): it listens on a loopback address and never uses the name,
    and the lookup can take 35 s on a host whose resolver stalls on it (observed on GitHub's
    macOS runners)."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)
        self.body_read = False

    def finish(self):
        super().finish()  # the answer is flushed
        headers = getattr(self, 'headers', None) or {}  # none when the request line was unusable
        if not self.body_read and (headers.get('Content-Length', '0') != '0' or headers.get('Transfer-Encoding')):
            self.drain()

    def drain(self):
        """Close gracefully after an answer that left the request body unread (a 401, 413, 415,
        or a 400 for a bad Content-Length): end the answer with FIN, then read and discard what
        the client still sends, up to MAX_DRAIN bytes or DRAIN_SECONDS, so the close itself is
        not a reset. On Windows, closing with unread data resets the connection, and a client
        that had not read the answer yet loses it (#36)."""
        try:
            self.connection.shutdown(socket.SHUT_WR)
            deadline, left = time.monotonic() + DRAIN_SECONDS, MAX_DRAIN
            while left > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.connection.settimeout(remaining)
                chunk = self.connection.recv(min(left, 16 << 10))
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass  # the client went away: nothing left to protect

    def log_message(self, *args):
        pass

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def fail(self, status, text):
        """Answer an error. The connection test answers every outcome as {ok, message} (its
        results are {ok: true, models} or {ok: false, message}); the settings API as {error}.
        The app reads only a string message and treats anything but ok: true as a failure,
        whether the host's request helper resolves or throws on an error status."""
        if urlsplit(self.path).path == '/api/review-control/test-provider':
            self.reply(status, {'ok': False, 'message': text})
        else:
            self.reply(status, {'error': text})

    def json_body(self):
        """The request's JSON body (at most 4 KiB), or REPLIED after a 415 or 413 answer.
        Unparseable JSON raises ValueError, which each caller answers with its own 400."""
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            self.fail(415, 'Use application/json')
            return REPLIED
        length = int(self.headers.get('Content-Length', '0'))
        if not 0 < length <= 4096 or self.headers.get('Transfer-Encoding'):
            self.fail(413, 'Invalid request size')
            return REPLIED
        body = self.rfile.read(length)
        self.body_read = True
        return json.loads(body)

    def authorized(self):
        """The site's key admits at once; otherwise whatever Canvas itself admits (canvas_admits),
        so this page is open exactly where the rest of Canvas is."""
        expected = os.environ.get('LOCAL_BACKEND_API_KEY', '')
        supplied = self.headers.get('X-Session-API-Key', '')
        if not supplied and self.headers.get('Authorization', '').startswith('Bearer '):
            supplied = self.headers['Authorization'][7:]
        if expected and hmac.compare_digest(expected.encode(), supplied.encode()):
            return True
        if canvas_admits(self.headers):
            return True
        self.fail(401, 'Authentication required')
        return False

    def handle_settings(self, write=False):
        if not self.authorized():
            return
        path = urlsplit(self.path)
        if path.path not in ('/api/review-control/settings', '/api/review-control/providers', '/api/review-control/models',
                             '/api/review-control/status'):
            self.fail(404, 'Not found')
            return
        try:
            if not write and path.path == '/api/review-control/status':
                self.reply(200, forge_status())
                return
            if not write and path.path == '/api/review-control/providers':
                self.reply(200, discovery('inventory'))
                return
            if not write and path.path == '/api/review-control/models':
                query = parse_qs(path.query)
                provider = query.get('provider', [''])[0]
                if not provider or len(provider) > 256:
                    raise ValueError('Invalid provider')
                self.reply(200, discovery('models', provider=provider))
                return
            if path.path != '/api/review-control/settings':
                self.fail(405, 'Method not allowed')
                return
            if write:
                candidate = self.json_body()
                if candidate is REPLIED:
                    return
                roles = ('primary', 'secondary', 'fallback')
                if isinstance(candidate, dict) and any(isinstance(candidate.get(k), dict) for k in roles):
                    candidate = {'secondary': None, **candidate}
                    if set(candidate) != {'revision', *roles}:
                        raise ValueError('Invalid settings')
                    optional_ok = all(candidate[k] is None or isinstance(candidate[k], dict) for k in ('secondary', 'fallback'))
                    if type(candidate['revision']) is not int or not isinstance(candidate['primary'], dict) or not optional_ok:
                        raise ValueError('Invalid selections')
                    chosen_roles = [key for key in roles if isinstance(candidate[key], dict)]
                    for key in chosen_roles:  # every role first: one that is no selection makes the whole request malformed,
                        selection_parts(candidate[key])  # whatever another role would be refused for
                    for key in chosen_roles:  # compare what prepare() will actually create
                        provider = candidate[key]['provider']
                        try:
                            candidate[key] = dict(candidate[key], effort=normalize_effort(provider, candidate[key].get('effort')))
                        except Refused as refused:
                            raise SelectionRefused(refused.reason, role=key) from None
                    if candidate['revision'] != load_settings()[0]['revision']:
                        raise FileExistsError('Settings changed')
                    chosen = [json.dumps(candidate[k], sort_keys=True) for k in roles if candidate[k] is not None]
                    if len(set(chosen)) != len(chosen):
                        raise ValueError('Choose different reviewers')
                    if candidate['secondary'] is not None and any(
                            str(candidate[k].get('provider', '')).startswith('acp:') for k in ('primary', 'secondary')):
                        raise ValueError('Reasoning profiles need API providers')
                    asked = [key for key in roles if isinstance(candidate[key], dict)]
                    if asked:  # one helper call for all roles: every role is checked before the first profile is written
                        try:
                            names = discovery('prepare_all', selections=[
                                {'selection': candidate[key], 'switch': key == 'secondary'} for key in asked]).get('profiles')
                        except SelectionRefused as refused:  # the helper names the role by its place in the request
                            if type(refused.index) is int and 0 <= refused.index < len(asked):
                                refused.role = asked[refused.index]
                            raise
                        if not isinstance(names, list) or len(names) != len(asked) or not all(isinstance(name, str) and name for name in names):
                            raise DiscoveryFailed('helper answered without the profiles')
                        candidate.update(zip(asked, names))
                data, problems = save_settings(candidate), {}
            else:
                data, problems = load_settings()
            self.reply(200, {'settings': data, 'profiles': profiles(), 'problems': problems})
        except FileExistsError:
            self.fail(409, 'Settings changed; reload before saving')
        except ProfileLimitReached as error:  # counts only: the person has to delete profiles in Canvas
            self.fail(409, str(error))
        except SelectionRefused as error:  # fixed text: which role, and whether its model or its effort is gone
            self.fail(409, error.text())
        except PairMismatch as error:  # names profile fields only: the caller needs them to repair the pair
            self.fail(400, str(error))
        except (ValueError, TypeError):
            self.fail(400, 'Invalid settings. Select different, existing profiles and reload if needed.')
        except (OSError, subprocess.TimeoutExpired) as error:
            log_unavailable(f'{self.command} {path.path}', error)
            self.fail(503, 'Canvas discovery or settings unavailable. Check provider URL, credentials, and account login, then reload.')

    def do_POST(self):
        if not self.authorized():
            return
        if urlsplit(self.path).path != '/api/review-control/test-provider':
            self.fail(404, 'Not found')
            return
        try:
            candidate = self.json_body()
            if candidate is REPLIED:
                return
            probe_shape(candidate)
            self.reply(200, discovery('probe', request=candidate))
        except (ValueError, TypeError):
            self.fail(400, 'Invalid connection test')
        except (OSError, subprocess.TimeoutExpired) as error:
            # the control plane failed, not the provider: the user text stays, the reason goes to the log
            log_unavailable('connection test', error)
            self.reply(200, {'ok': False, 'message': 'Connection test unavailable or timed out. Try again.'})

    def do_GET(self):
        self.handle_settings()

    def do_PUT(self):
        self.handle_settings(write=True)


if __name__ == '__main__':
    LocalHTTPServer(('127.0.0.1', int(os.environ.get('REVIEW_CONTROL_PORT', '8082'))), Handler).serve_forever()
