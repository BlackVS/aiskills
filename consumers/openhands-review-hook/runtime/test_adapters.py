"""Exercise both real adapter processes against local HTTP forge/agent fakes."""
import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


# The only real-time constant of these tests: a ceiling for a wait that only a hang reaches. A working
# path never comes near it, and no test asserts it as an expectation: each test waits only on what the
# service itself reports (its answer to a request, a request it sends to a fake, a line of its log), never
# on a side effect such as a file it writes or a sender that returned, and never for time.
HANG_GUARD = 300


def wait_until(condition):
    """Look again until CONDITION holds; False only when the hang guard is reached."""
    deadline = time.monotonic() + HANG_GUARD
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(.05)  # the pace of the look, not an expectation
    return True


def stored_size(path):
    """The size of PATH from its directory's listing, or None when it is not there. The file is
    never opened: on Windows a file another process holds open cannot be replaced, and the
    service writes its state by replacing the file, so a look by opening it would make the
    service's write fail. An empty run state is the two bytes {}."""
    with os.scandir(path.parent) as entries:
        for entry in entries:
            if entry.name == path.name:
                return entry.stat().st_size
    return None


def deliver(request):
    """Send a webhook once the receiver accepts connections, and return its answer's status. A
    refused connection is a receiver still starting; an HTTP error is an answer and is raised."""
    deadline = time.monotonic() + HANG_GUARD
    while True:
        try:
            with urllib.request.urlopen(request, timeout=HANG_GUARD) as response:
                return response.status
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError:
            if time.monotonic() > deadline:
                raise AssertionError('the receiver never accepted the webhook')
            time.sleep(.05)  # the pace of the retry, not an expectation


class FakeServer(ThreadingHTTPServer):
    """The fakes' server. A test stops the adapter at its end, sometimes with a request to the
    fake still open: that connection reset is the test's own doing, not an error to print."""

    def server_bind(self):  # no reverse lookup (35 s on some macOS runners), as LocalHTTPServer
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            super().handle_error(request, client_address)


class Service:
    """A receiver or poller a test started, its output read as it comes. A test waits on a line
    the service prints, never on a file it writes: the run file is cleared before the PR is
    released, so its state proves no release. A test that waits on a line depends on its text:
    an edit of the line fails the test, loudly. EVENTS maps a text to an event the caller made
    before the service starts: the reader sets it when a line holds the text, so a fake can wait
    on it from the moment the service exists."""

    def __init__(self, args, env, events=None, **options):
        self.events = dict(events or {})
        self.lines, self.added = [], threading.Condition()
        self.proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **options)
        self.reader = threading.Thread(target=self.read, daemon=True); self.reader.start()

    def read(self):
        for line in self.proc.stdout:
            with self.added:
                self.lines.append(line); self.added.notify_all()
            for text, event in self.events.items():
                if text in line: event.set()

    def logged(self, text):
        """The service printed TEXT, waited for under the hang guard."""
        with self.added:
            return self.added.wait_for(lambda: any(text in line for line in self.lines), HANG_GUARD)

    def stop(self):
        """Stop the service; its whole output."""
        self.proc.terminate(); self.proc.wait(timeout=HANG_GUARD); self.reader.join(HANG_GUARD)
        if self.reader.is_alive():
            raise AssertionError('the service ended but its output was never read to the end')
        return ''.join(self.lines)


class AdapterTests(unittest.TestCase):
    def run_adapter(self, github, refused=False, blocked=False, stuck=False, lost=False, kept=False, blind=False, own=False,
                    two=False, swept=False, raced=False, outage=False, ambiguous=False):
        """A request runs the primary, hits a rate limit and completes on the fallback. REFUSED: the
        forge stores the first write of hands-reviewing but answers it 503, so no run starts and the
        label is taken off again; the request is put back
        and must run then: the failed start released the PR (#64 item 16). hands-reviewing is the
        start's first write, so the request label is still on: GitHub's next poll retries without a
        comment, and Gitea's note says the label is still there. BLOCKED (GitHub): another
        PR, listed first, keeps failing its start on every poll; the request still runs. STUCK (with
        REFUSED): taking hands-reviewing off fails too; that is logged and the PR is still released.
        LOST: the first removal of the request label is applied but answered 503; KEPT: it is refused and
        the label stays. Only LOST (like REFUSED) leaves nothing to ask again, so only it is reported on
        the PR on GitHub (#64 item 18); Gitea, which sends a webhook once, reports both, KEPT with
        advice to take the label off first (#64 item 21). BLIND: after the failed write, the labels
        cannot be read for a while (three answers of 503, as many as a read is tried), so how far the
        start got decides. OWN (Gitea, with KEPT): a stale hands-reviewing is on the PR, and its removal
        by the failed start's report sends a webhook by the receiver's own account that still lists the
        request label; it starts nothing, so the note is posted once (#64 item 22), and the request then
        asked again from that same account (a site whose token is a person's) runs. With REFUSED instead
        of KEPT the request label is already off, so that webhook carries none, and must still use up
        the count before the request-label filter, or the re-request would be the one skipped.
        OWN='idle': the request itself comes from the token's account, and the webhook of the run's own
        relabelling at its end is not counted as the receiver's (only a start and its failure report are).
        OWN='other' (with KEPT): the same webhook comes from another account, so it is no own change:
        it is served, and runs the request whose label is still on. TWO (Gitea): the PR has two request
        labels; the start removes the first, whose webhook (by the token's account) still lists the
        second, and is refused the second: that webhook is the receiver's own and starts nothing, so
        the note is posted once (#64 item 23). OWN='quiet' (Gitea): no webhook of the start's own label
        changes ever comes (lost, as Gitea sends each once), so their counts are still due when the run
        ends; the run's end drops them, and the request then asked again from the token's account runs
        again (#64 item 24). With OWN (other than 'quiet') or TWO, the fake forge sends a webhook for every
        label change it applies, as Gitea does. SWEPT (Gitea): no webhook comes at all (it was lost in
        an outage); the receiver's sweep finds the request on the open PRs and runs it. With KEPT, the
        sweep's failed start leaves its label on and comments nothing, as GitHub's poll does: the next
        sweep runs it. RACED (with SWEPT): the sweep's read of the PR's labels is held, and a webhook for
        the same request comes meanwhile. The webhook must find the PR reserved and leave it: had it
        read the labels too, it would run the request, and the held sweep, released after that run
        ended, would start the consumed request again. OUTAGE (Gitea, with REFUSED, the sweep off): the
        labels were read, then the start's write failed on the forge: the status file must say so.
        AMBIGUOUS (GitHub): another PR, listed first, carries two explicit reviewer labels on every
        poll. It is skipped with one note, whatever the number of polls, and the request still runs."""
        head = 'a' * 40
        names = ['review-this', 'hands-reviewing', 'hands-reviewed', 'review-this:codex-astra', 'review-this:claude-opus']
        labels = ({'review-this', 'hands-reviewing'} if own in (True, 'other') and kept else
                  {'review-this', 'review-this:codex-astra'} if two else {'review-this'})
        labels_at_start = frozenset(labels)
        request_deletes = []
        echo = []  # OWN, TWO: sends the webhook of a label change the fake forge applied
        echo_threads, echo_errors = [], []  # each sender, and what failed in one (asserted in the test's thread)
        seen = []  # the PR's labels after every change the fake forge applied
        def report():
            seen.append(frozenset(labels))
            if echo:
                sender = threading.Thread(target=echo[0], daemon=True)
                echo_threads.append(sender); sender.start()
        starts, failures, errors = [], [], []
        fallback_notes = []  # the runner's note that the fallback wrote the review
        label_reads = []  # the repository labels the adapter looked up
        done, refusal, cleanup = threading.Event(), threading.Event(), threading.Event()
        blind_left = [3 if blind else 0]
        ambiguous_notes = []  # AMBIGUOUS: the notes posted on PR 3
        held, release, second_read = threading.Event(), threading.Event(), threading.Event()  # RACED
        gate = {'armed': False}
        hold_comments = []  # OWN: one entry per start whose worker's next comments read waits for settle()
        cycles = []  # one entry per poll (GitHub) or sweep (Gitea) begun
        cycle_started, cycle_go = threading.Event(), threading.Event()
        def refuse():
            if (refused or lost or kept) and (github or swept) and not refusal.is_set():
                gate['armed'] = True
            refusal.set()
        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self): self.handle_request()
            def do_POST(self): self.handle_request()
            def do_DELETE(self): self.handle_request()
            def handle_request(self):
                path = urllib.parse.unquote(self.path.split('?')[0])
                body = json.loads(self.rfile.read(int(self.headers['Content-Length']))) if self.headers.get('Content-Length') else None
                result, link = None, None
                full = urllib.parse.unquote(self.path)
                cycle = self.command == 'GET' and (
                    (github and path == '/forge/search/issues' and 'label:' not in full) or
                    (not github and path == '/forge/repos/issues/search' and 'labels=' not in full))
                if cycle:
                    cycles.append(1)
                if cycle and gate['armed']:
                    gate['armed'] = False  # the next poll or sweep begins: the refused one has ended
                    gate['holding'] = True; cycle_started.set()
                if cycle and gate.get('holding'):
                    # every attempt of that cycle waits for the test, a retry after the adapter's own read
                    # timeout included, so a stall of the test thread cannot let the cycle through
                    cycle_go.wait(HANG_GUARD)
                if raced and self.command == 'GET' and path == '/forge/repos/owner/repo/issues/1/labels':
                    if not held.is_set():  # the first read of the request's labels waits for the test
                        held.set(); release.wait(HANG_GUARD)
                    elif not release.is_set():
                        second_read.set()  # another caller read them while the first was held
                if path == '/forge/search/issues':
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)['q'][0]
                    items = [] if 'label:' in query else [{'repository_url': 'https://example.test/repos/owner/repo', 'number': 1, 'title': 'test', 'labels': [{'name': n} for n in labels]}]
                    if ambiguous and items:
                        items.insert(0, {'repository_url': 'https://example.test/repos/owner/repo', 'number': 3, 'title': 'two reviewers',
                                         'labels': [{'name': 'review-this:codex-astra'}, {'name': 'review-this:claude-opus'}]})
                    if blocked and items:
                        items.insert(0, {'repository_url': 'https://example.test/repos/owner/repo', 'number': 2, 'title': 'other', 'labels': [{'name': 'review-this'}]})
                    result = {'items': items}
                elif path == '/forge/repos/issues/search':
                    # the sweep asks for every open PR; restart recovery asks for those with hands-reviewing
                    sweeping = swept and 'labels=' not in self.path
                    result = [{'repository': {'full_name': 'owner/repo'}, 'number': 1, 'title': 'test',
                               'labels': [{'name': n} for n in labels]}] if sweeping else []
                    if sweeping:  # listed first: two explicit reviewer labels are skipped, the sweep goes on
                        result.insert(0, {'repository': {'full_name': 'owner/repo'}, 'number': 2, 'title': 'two',
                                          'labels': [{'name': 'review-this:codex-astra'}, {'name': 'review-this:claude-opus'}]})
                elif path == '/forge/user': result = {'login': 'test-bot'}  # the token's account
                elif path == '/forge/repos/owner/repo/pulls/1': result = {'state': 'open', 'head': {'sha': head}}
                elif ambiguous and path == '/forge/repos/owner/repo/issues/3/comments':
                    if self.command == 'POST':
                        ambiguous_notes.append(body['body'])
                    result = [{'user': {'login': 'test-bot'}, 'body': b} for b in ambiguous_notes]
                elif blocked and path.startswith('/forge/repos/owner/repo/issues/2/labels'):
                    if self.command == 'DELETE':  # PR 2's request label cannot be taken off: its start fails on every poll
                        refuse(); self.send_response(403); self.send_header('Content-Length', '0'); self.end_headers(); return
                    result = [{'name': 'review-this', 'id': 1}]
                elif stuck and refusal.is_set() and not cleanup.is_set() and self.command == 'DELETE' \
                        and path.startswith('/forge/repos/owner/repo/issues/1/labels/'):
                    cleanup.set(); self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers(); return
                elif refusal.is_set() and blind_left[0] and self.command == 'GET' and path == '/forge/repos/owner/repo/issues/1/labels':
                    blind_left[0] -= 1; self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers(); return
                elif two and self.command == 'DELETE' and path.startswith('/forge/repos/owner/repo/issues/1/labels/') \
                        and names[int(path.split('/')[-1])-1].startswith('review-this'):
                    request_deletes.append(path)
                    if len(request_deletes) == 2:  # the second request label cannot be taken off
                        refuse(); self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers(); return
                    labels.discard(names[int(path.split('/')[-1])-1]); report()  # its webhook still lists the second
                elif (lost or kept) and not refusal.is_set() and self.command == 'DELETE' \
                        and path.startswith('/forge/repos/owner/repo/issues/1/labels/') \
                        and path.split('/')[-1] in ('review-this', '1'):
                    if lost:
                        labels.discard('review-this'); report()
                    refuse(); self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers(); return
                elif refused and not refusal.is_set() and self.command == 'POST' and path.endswith('/issues/1/labels') \
                        and (2 in body['labels'] or 'hands-reviewing' in body['labels']):
                    # the write is stored, its answer lost: hands-reviewing is set with no run behind it
                    labels.add('hands-reviewing'); report()
                    refuse(); self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers(); return
                elif path == '/forge/repos/owner/repo/issues/1/labels':
                    if self.command == 'POST':
                        labels.update(body['labels'] if github else (names[i-1] for i in body['labels']))
                        report()
                        if 'hands-reviewed' in labels and 'hands-reviewing' not in labels: done.set()  # the end's swap is complete
                    result = [{'name': n, 'id': names.index(n)+1} for n in labels]
                elif path.startswith('/forge/repos/owner/repo/issues/1/labels/'):
                    name = path.split('/')[-1]
                    name = name if github else names[int(name)-1]
                    labels.discard(name); report()
                    if 'hands-reviewed' in labels and 'hands-reviewing' not in labels: done.set()
                elif path == '/forge/orgs/owner/labels' or path == '/forge/repos/owner/repo/labels':
                    result = [{'name': n, 'id': i+1} for i,n in enumerate(names)]
                elif path.startswith('/forge/repos/owner/repo/labels/'):
                    label_reads.append(urllib.parse.unquote(path.split('/')[-1]))
                    result = {'name': path.split('/')[-1]}
                elif path == '/forge/repos/owner/repo/issues/1/comments':
                    if self.command == 'POST':
                        (fallback_notes if 'ran on the fallback profile' in body.get('body', '') else failures).append(body)
                    elif hold_comments and hold_comments.pop():
                        # the worker's first read after a start waits until the receiver has handled the
                        # webhook of every label change so far: the run cannot end, and drop its counts,
                        # before a late echo was counted against them. The receiver answers before it
                        # handles a webhook, so a sender that returned proves nothing; its answer to one
                        # more webhook that changes nothing comes only after the last echo was handled
                        settle()
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    if query.get('page') == ['2']:
                        result = [{'user': {'login': 'test-bot'}, 'body': f'[test-bot review] reviewed at head {head}\n\nVERDICT\nREADY_FOR_HUMAN_MERGE'}]
                    else:  # page 1 never holds the review: only a receiver that follows the Link header finds it
                        result = [{'user': {'login': 'someone'}, 'body': 'first page: discussion only'}]
                        if len(starts) >= 2:
                            link = f'<http://127.0.0.1:{self.server.server_port}/forge/repos/owner/repo/issues/1/comments?since=x&page=2>; rel="next"'
                elif path == '/api/conversations':
                    if own and own != 'quiet':  # QUIET loses its echoes on purpose and is not held
                        hold_comments.append(True)  # answered at once; the worker's next comments read is held
                    starts.append(body); result = {'id': str(len(starts))}
                elif path.endswith('/events/search'):
                    result = {'items': [{'kind': 'ConversationErrorEvent', 'code': 'ACPPromptError', 'detail': 'limit: {"errorKind":"rate_limit"}'}]}
                elif path.startswith('/api/conversations/'):
                    result = {'execution_status': 'error' if len(starts) == 1 else 'finished'}
                else: errors.append((self.command, path))
                payload = json.dumps(result).encode()
                self.send_response(200); self.send_header('Content-Type', 'application/json')
                if link: self.send_header('Link', link)
                self.send_header('Content-Length', str(len(payload))); self.end_headers(); self.wfile.write(payload)

        server = FakeServer(('127.0.0.1', 0), Fake)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); profiles = root/'profiles'; profiles.mkdir()
            for p in ['codex-astra','claude-opus','default']:  # Canvas's `default` gets no request label
                (profiles/(p+'.json')).write_text(json.dumps({'id': p,'agent_kind':'acp','acp_model':p}))
            (root/'token').write_text('test-only')
            (root/'settings').write_text(json.dumps({'revision':1,'primary':'codex-astra','fallback':'claude-opus'}))
            (root/'prompt').write_text('Review {repo} #{num}, model {model}, marker {marker}, label {label}')
            with socket.socket() as sock: sock.bind(('127.0.0.1',0)); hook_port = sock.getsockname()[1]
            base = f'http://127.0.0.1:{server.server_port}'
            env = dict(os.environ, GITHUB_API=base+'/forge', GITEA_API=base+'/forge',
                GITHUB_TOKEN_FILE=str(root/'token'), GITEA_TOKEN_FILE=str(root/'token'),
                OPENHANDS_API=base, LOCAL_BACKEND_API_KEY='test-only', HOOK_SECRET='test-only',
                PROFILES_DIR=str(profiles), REVIEW_SETTINGS_FILE=str(root/'settings'),
                PROMPT_FILE=str(root/'prompt'), WORKSPACES_DIR='/tmp/reviews', REVIEW_POLL_SECONDS='1',
                GITHUB_OWNER='owner', GITHUB_REPOS='owner/repo', REVIEW_ORG='owner',
                BOT_NAME='test-bot', MARKER='[test-bot review]', POLL_SECONDS='1', HOOK_PORT=str(hook_port),
                SWEEP_MINUTES='0' if outage else '0.02', REVIEW_RUNS_DIR=str(root), PYTHONUNBUFFERED='1',
                # the receiver's forge read timeout and its window for the webhooks of its own label
                # writes are lengthened to the hang guard: a retry of a held read, or an echo delivered
                # late, is then an outcome of the fake's events, not of the runner's speed
                REVIEW_FORGE_READ_SECONDS=str(HANG_GUARD), REVIEW_OWN_WINDOW_SECONDS=str(HANG_GUARD))
            script = 'github_review_poller.py' if github else 'review_hook.py'
            proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name(script))],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            lines, line_added = [], threading.Condition()
            def read_output():
                for line in proc.stdout:
                    with line_added: lines.append(line); line_added.notify_all()
            reader = threading.Thread(target=read_output, daemon=True); reader.start()
            def logged(text):
                """The service printed TEXT, waited for under the hang guard. A test that waits on a
                log line depends on its text: an edit of the line fails the test here."""
                with line_added:
                    return line_added.wait_for(lambda: any(text in line for line in lines), HANG_GUARD)
            def request(sender='someone', listed=('review-this',), action='label_updated'):
                if github or (swept and not raced):
                    return  # the poller, or the sweep, finds the request label on its own
                body = json.dumps({'action':action,'repository':{'full_name':'owner/repo'},'sender':{'login':sender},
                                   'pull_request':{'number':1,'title':'test','labels':[{'name': n} for n in listed]}}).encode()
                hook = urllib.request.Request(f'http://127.0.0.1:{hook_port}/hooks/gitea',data=body,
                    headers={'X-Gitea-Signature':hmac.new(b'test-only',body,hashlib.sha256).hexdigest()})
                self.assertEqual(deliver(hook), 204)  # an HTTP error is an answer: a refused webhook fails the test
            def send_echo():
                try:
                    request('someone' if own == 'other' else 'test-bot', sorted(labels))
                except BaseException as e:
                    echo_errors.append(repr(e))
            def settle():
                """Every echo delivered and handled before the receiver stops. The receiver serves one
                webhook at a time, so its answer to a webhook that changes nothing comes only after the
                last echo was handled; handling one can send more, so repeat until none is new."""
                count = -1
                while count != len(echo_threads):
                    count = len(echo_threads)
                    for sender in echo_threads[:]:
                        sender.join(HANG_GUARD)
                    try:
                        request('someone', (), action='synchronized')
                    except BaseException as e:
                        echo_errors.append(repr(e))
            if (own or two) and own != 'quiet':  # Gitea reports each label change as the token's account, with the labels it left
                echo.append(send_echo)
            try:
                if raced:
                    self.assertTrue(held.wait(HANG_GUARD), 'the sweep never read the labels')
                    request('someone')  # the webhook of the same request
                    # the receiver serves one webhook at a time: this one's answer comes after the
                    # request's webhook was handled whole, so a read of the labels by it has happened by now
                    request('someone', (), action='synchronized')
                    if second_read.is_set():  # it read them too: let its run end before the sweep goes on
                        done.wait(HANG_GUARD)
                    release.set()
                else:
                    request('test-bot' if own == 'idle' else 'someone')
                if outage:  # the labels were read, then the forge refused the start's write
                    self.assertTrue(refusal.wait(HANG_GUARD), 'the request never reached the label change')
                    # the failed write is recorded in the request's webhook handling, which has ended once
                    # the receiver answers a later webhook; with the sweep off, nothing writes it meanwhile
                    settle()
                    status = json.loads((root/'forge-status-gitea.json').read_text())
                    self.assertEqual((status['ok'], status['error'], status['interval']), (False, 'HTTP 503', 0), status)
                    self.assertIsNotNone(status['since'])
                if two:  # the start fails on the second label; the first removal's webhook comes back
                    self.assertTrue(refusal.wait(HANG_GUARD), 'the start never reached the second request label')
                    settle()  # every webhook of the start's own label changes was handled before its answer
                    success = True
                elif own == 'other':  # the echo by another account is served: it runs the request itself
                    self.assertTrue(refusal.wait(HANG_GUARD), 'the request never reached the label change')
                elif refused or lost or kept:
                    self.assertTrue(refusal.wait(HANG_GUARD), 'the request never reached the label change')
                    if blind:  # a blind read is retried: wait for all three answers
                        self.assertTrue(wait_until(lambda: not blind_left[0]), 'the labels were never read again')
                    # the failed start unwinds within the cycle or webhook that made it: the next poll or
                    # sweep begins only after that one has ended (and waits here), and the receiver answers
                    # a later webhook only after the request's webhook was handled whole
                    if github or swept:
                        self.assertTrue(cycle_started.wait(HANG_GUARD), 'no later poll or sweep came')
                    else:
                        settle()
                    self.assertEqual(starts, [])
                    if stuck:  # the forge refused that too: the label stays, the PR is released all the same
                        self.assertTrue(cleanup.is_set()); self.assertIn('hands-reviewing', labels)
                    elif kept and (github or swept):
                        pass  # the request label stayed: the next poll or sweep may already have run it
                    else:
                        self.assertNotIn('hands-reviewing', labels, 'the failed start takes hands-reviewing off again (#64 item 17)')
                    if own is True:  # the webhook of the receiver's own removal is handled, and starts nothing
                        settle()  # its answer comes after every webhook of the receiver's own changes was handled
                        self.assertEqual(starts, [], 'a label change by the receiver itself started a review')
                    labels.add('review-this')  # the user asks again
                    cycle_go.set()  # the held poll or sweep goes on, and finds the request
                    request('test-bot' if own else 'someone')
                if not two:
                    success = done.wait(HANG_GUARD)
                if own == 'quiet' and success:  # the run has ended once its watch released the PR
                    # nothing on the wire follows the release: the service says so in its output
                    self.assertTrue(logged('review released: owner/repo#1'), 'the run never released the PR')
                    labels.clear(); labels.add('review-this'); done.clear()
                    request('test-bot')  # asked again from the token's account
                    success = done.wait(HANG_GUARD)
                if success and not outage:
                    # the status below is the last cycle's: a cycle has run whole once the one after it
                    # begins, so a failure recorded before now is followed by a cycle's ok
                    begun = len(cycles)
                    self.assertTrue(wait_until(lambda: len(cycles) >= begun + 2), 'no further poll or sweep came')
            finally:
                cycle_go.set()
                if echo:
                    settle()  # stopping the receiver earlier reset the last echo's connection
                proc.terminate(); proc.wait(timeout=HANG_GUARD); reader.join(HANG_GUARD); output = ''.join(lines)
                server.shutdown(); server.server_close(); thread.join()
            self.assertTrue(success,output)
            self.assertLessEqual(len(fallback_notes), 1, 'the fallback note is posted once')
            if not (two or refused or blocked or stuck or lost or kept or own):
                self.assertEqual(len(fallback_notes), 1, 'the runner says the fallback wrote the review')
            if github:
                self.assertIn('review-this:claude-opus', label_reads, 'every reviewer profile gets its request label')
                self.assertNotIn('review-this:default', label_reads, "Canvas's default profile gets no request label")
            self.assertEqual(echo_errors, [], 'every echo webhook reaches the receiver')
            # the poll or sweep reached the forge, and says so for the Auto Reviews page
            status = json.loads((root/f'forge-status-{"github" if github else "gitea"}.json').read_text())
            self.assertEqual((status['forge'], status['ok'], status['since'], status['error']),
                             ('github' if github else 'gitea', True, None, None), output)
            if raced:
                self.assertFalse(second_read.is_set(), 'the webhook read the labels of a PR the sweep had reserved')
                self.assertEqual(output.count('review trigger: owner/repo#1'), 1, output)
            if swept:
                self.assertIn('request found by the sweep: owner/repo#1', output)
                self.assertNotIn('owner/repo#2', output); self.assertNotIn('sweep error', output)
            if two:
                self.assertEqual(starts, [], "the webhook of the start's own label change started a review")
                self.assertEqual([f['body'].split('\n')[0] for f in failures],
                                 ['⚠️ [test-bot review] could not run: the review could not start (HTTPError 503); '
                                  'its request label is still on the pull request: remove it before adding it again'])
                # hands-reviewing on, the first request label off, and the report taking hands-reviewing off
                self.assertEqual(output.count('own label change ignored: owner/repo#1'), 3, output)
                return
            if refused or lost or kept:
                self.assertIn('review start failed: owner/repo#1: HTTPError 503', output)
            if stuck:  # the cleanup was refused too: no failure comment could follow it
                self.assertIn('failed start not cleaned up: owner/repo#1: HTTPError 503', output)
            # a start that failed after its request label was taken off says so on the PR, once (#64 item 18);
            # one that still has its request label (PR 2) is retried by the next poll and never comments
            reported = '⚠️ [test-bot review] could not run: the review could not start (HTTPError 503)'
            # REFUSED fails the first write (hands-reviewing), before the request label comes off
            expected = ([] if stuck else [reported] if lost else
                        [reported + '; its request label is still on the pull request: remove it before adding it again']
                        if (kept or refused) and not (github or swept) else [])
            self.assertEqual([f['body'].split('\n')[0] for f in failures], expected)
            if blind:
                self.assertEqual(blind_left, [0], 'the labels were read after the failed write')
            skipped = output.count('own label change ignored: owner/repo#1')
            if own is True:
                # KEPT (a stale hands-reviewing is on, so the start adds nothing): the report's own removal,
                # then the re-request's two start writes. LOST: the start's hands-reviewing and the report's
                # own removal (no request label: it must use up its count, or the re-request would be the one
                # skipped), then the re-request's two start writes. The lost removal's webhook is uncounted.
                self.assertEqual(skipped, 4 if lost else 3, output)
            if own == 'other':
                self.assertEqual(skipped, 0, output)
            if own == 'idle' and not refused:
                # the start's two label changes (request label off, hands-reviewing on) are its own; the
                # run's relabelling at its end is not counted, so its two webhooks are served
                self.assertEqual(skipped, 2, output)
            failures.clear()
            if blocked:
                self.assertIn('review start failed: owner/repo#2: HTTPError 403', output)
            if ambiguous:
                self.assertEqual(len(ambiguous_notes), 1, ambiguous_notes)
                self.assertIn('more than one explicit reviewer label', ambiguous_notes[0])
                self.assertIn('`review-this:claude-opus`, `review-this:codex-astra`', ambiguous_notes[0])
                self.assertGreaterEqual(output.count('polling'), 1)
                self.assertNotIn('poll error', output)
                self.assertEqual(output.count('request skipped: owner/repo#3'), 1, output)
            if own == 'quiet':
                # the start's two writes were counted and their webhooks never came: the run's end drops
                # them, so the re-request is served and starts a run again (#64 item 24)
                self.assertEqual(skipped, 0, output)
                self.assertEqual([s['agent_profile_id'] for s in starts[2:]], ['codex-astra'], output)
                del starts[2:]
            self.assertEqual([s['agent_profile_id'] for s in starts],['codex-astra','claude-opus'])
            self.assertFalse(failures); self.assertFalse(errors)
            self.assertEqual(labels,{'hands-reviewed'})
            self.assertIn(head,starts[1]['initial_message']['content'][0]['text'])
            if not (refused or lost or kept or blocked or own == 'quiet'):
                # A label change never leaves the PR with no hands label: the new state label goes on
                # before the old one comes off, at the start and at the end of the run. A client that
                # read the labels in between saw none and asked again (2026-10-16).
                state = lambda l: l.startswith('review-this') or l in ('hands-reviewing', 'hands-reviewed')
                self.assertTrue(seen, 'no label change was recorded')
                gaps = [sorted(s) for s in seen if not any(state(l) for l in s)]
                self.assertEqual(gaps, [], f'a moment with no hands label: {[sorted(s) for s in seen]}')
                self.assertEqual(seen[0], frozenset(labels_at_start | {'hands-reviewing'}),
                                 'the start puts hands-reviewing on before taking anything off')

    def run_unchanged(self, github, author='test-bot', owner='test-bot', review_author=None, gitea_json=False, requests=1,
                      flaky=None):
        """The newest review, by `author`, is of an older head; the forge's compare diff of both
        heads has the same patch identity. With `requests` > 1 (GitHub), the request label is
        put back after each outcome, so one poller process handles that many requests. `flaky`
        maps a forge path (or "METHOD path") to how many times it first answers 503. Returns what the adapter did:
        the posted comments, the compares read, the conversations started, the labels, the forge
        paths read."""
        flaky = dict(flaky or {})
        head, old = 'a' * 40, 'b' * 40
        names = ['review-this', 'hands-reviewing', 'hands-reviewed']
        labels, posted, compares, starts, paths, errors = {'review-this'}, [], [], [], [], []
        outcome = threading.Event()  # labelled done, or a conversation started
        # One request at a time, and the labels reset under the same lock: a handler never reads
        # `labels` while the test thread refills it for the next request.
        guard = threading.Lock()
        diff = b'diff --git a/x b/x\nindex 1..2 100644\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n'
        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self): self.locked()
            def do_POST(self): self.locked()
            def do_DELETE(self): self.locked()
            def locked(self):
                with guard:
                    self.handle_request()
            def handle_request(self):
                path = urllib.parse.unquote(self.path.split('?')[0])
                query = urllib.parse.urlsplit(self.path).query
                body = json.loads(self.rfile.read(int(self.headers['Content-Length']))) if self.headers.get('Content-Length') else None
                result, raw = None, None
                paths.append(path)
                key = path if flaky.get(path) else f'{self.command} {path}'
                if flaky.get(key):
                    flaky[key] -= 1
                    self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers()
                    return
                if path == '/forge/search/issues':
                    q = urllib.parse.parse_qs(query)['q'][0]
                    result = {'items': [] if 'label:' in q else [{'repository_url': 'https://example.test/repos/owner/repo', 'number': 1, 'title': 'test', 'labels': [{'name': n} for n in labels]}]}
                elif path == '/forge/repos/issues/search': result = []
                elif path == '/forge/user': result = {'login': owner}
                elif path == '/forge/repos/owner/repo/pulls/1': result = {'state': 'open', 'head': {'sha': head}, 'base': {'ref': 'release/1'}}
                elif path.startswith('/forge/repos/owner/repo/compare/'):
                    compares.append((path, query, self.headers.get('Accept')))
                    raw = (b'{"total_commits":1,"commits":[]}' if gitea_json else
                           diff.replace(b'\n', b'\r\n') if head in path else diff)
                elif path == '/forge/repos/owner/repo/issues/1/labels':
                    if self.command == 'POST':
                        labels.update(body['labels'] if github else (names[i-1] for i in body['labels']))
                        if 'hands-reviewed' in labels and 'hands-reviewing' not in labels: outcome.set()  # the swap is complete
                    result = [{'name': n, 'id': names.index(n)+1} for n in labels]
                elif path.startswith('/forge/repos/owner/repo/issues/1/labels/'):
                    name = path.split('/')[-1]
                    labels.discard(name if github else names[int(name)-1])
                    if 'hands-reviewed' in labels and 'hands-reviewing' not in labels: outcome.set()
                elif path == '/forge/orgs/owner/labels' or path == '/forge/repos/owner/repo/labels':
                    result = [{'name': n, 'id': i+1} for i, n in enumerate(names)]
                elif path.startswith('/forge/repos/owner/repo/labels'): result = {'name': path.split('/')[-1]}
                elif path == '/forge/repos/owner/repo/issues/1/comments':
                    if self.command == 'POST': posted.append(body['body'])
                    result = [{'user': {'login': author}, 'body': f'[test-bot review] reviewed at head {old}\n\nVERDICT\nREADY_FOR_HUMAN_MERGE'}]
                elif path == '/api/conversations': starts.append(body); result = {'id': '1'}; outcome.set()
                elif path.startswith('/api/conversations'): result = {'execution_status': 'running'}
                else: errors.append((self.command, path))
                payload = raw if raw is not None else json.dumps(result).encode()
                self.send_response(200); self.send_header('Content-Length', str(len(payload))); self.end_headers(); self.wfile.write(payload)
        server = FakeServer(('127.0.0.1', 0), Fake)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); profiles = root/'profiles'; profiles.mkdir()
            (profiles/'codex-astra.json').write_text(json.dumps({'id': 'codex-astra', 'agent_kind': 'acp', 'acp_model': 'codex-astra'}))
            (root/'token').write_text('test-only')
            (root/'settings').write_text(json.dumps({'revision': 1, 'primary': 'codex-astra', 'fallback': None}))
            (root/'prompt').write_text('Review {repo} #{num}, model {model}, marker {marker}, label {label}')
            with socket.socket() as sock: sock.bind(('127.0.0.1', 0)); hook_port = sock.getsockname()[1]
            base = f'http://127.0.0.1:{server.server_port}'
            env = dict(os.environ, GITHUB_API=base+'/forge', GITEA_API=base+'/forge',
                GITHUB_TOKEN_FILE=str(root/'token'), GITEA_TOKEN_FILE=str(root/'token'), OPENHANDS_API=base,
                LOCAL_BACKEND_API_KEY='test-only', HOOK_SECRET='test-only', PROFILES_DIR=str(profiles),
                REVIEW_SETTINGS_FILE=str(root/'settings'), PROMPT_FILE=str(root/'prompt'), WORKSPACES_DIR='/tmp/reviews',
                REVIEW_POLL_SECONDS='1', GITHUB_OWNER='owner', GITHUB_REPOS='owner/repo', REVIEW_ORG='owner',
                BOT_NAME='test-bot', MARKER='[test-bot review]', POLL_SECONDS='1', HOOK_PORT=str(hook_port),
                REVIEW_RUNS_DIR=str(root), PYTHONUNBUFFERED='1',
                # every receiver and poller the tests start waits the hang guard on a forge read,
                # not 20 s (the restart's recovery search is held by the fake)
                REVIEW_FORGE_READ_SECONDS=str(HANG_GUARD))
            env.pop('REVIEW_AUTHOR', None)
            if review_author:
                env['REVIEW_AUTHOR'] = review_author
            script = 'github_review_poller.py' if github else 'review_hook.py'
            proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name(script))], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                if not github:
                    body = json.dumps({'action': 'label_updated', 'repository': {'full_name': 'owner/repo'},
                                       'pull_request': {'number': 1, 'title': 'test', 'labels': [{'name': 'review-this'}]}}).encode()
                    request = urllib.request.Request(f'http://127.0.0.1:{hook_port}/hooks/gitea', data=body,
                        headers={'X-Gitea-Signature': hmac.new(b'test-only', body, hashlib.sha256).hexdigest()})
                    self.assertEqual(deliver(request), 204)
                success = outcome.wait(HANG_GUARD)
                for _ in range(requests - 1):
                    if not success:
                        break
                    with guard:
                        outcome.clear(); labels.clear(); labels.add('review-this')
                    success = outcome.wait(HANG_GUARD)
            finally:
                proc.terminate(); output = proc.communicate(timeout=HANG_GUARD)[0]
                server.shutdown(); server.server_close(); thread.join()
        self.assertTrue(success, output)
        self.assertEqual(errors, [], output)
        return posted, compares, starts, labels, paths, (head, old)

    def assert_verdict_stands(self, posted, starts, labels, old):
        self.assertEqual(starts, [], 'no conversation is started')
        [note] = posted
        self.assertTrue(note.startswith(f'⚠️ [test-bot review] note: patch unchanged since {old}; previous verdict stands'), note)
        self.assertEqual(labels, {'hands-reviewed'})

    def test_github_adapter_keeps_the_verdict_of_an_unchanged_patch(self):
        # the review comment is trusted as the token owner's (GET /user)
        posted, compares, starts, labels, paths, (head, old) = self.run_unchanged(True)
        self.assert_verdict_stands(posted, starts, labels, old)
        self.assertEqual(compares, [(f'/forge/repos/owner/repo/compare/release/1...{old}', '', 'application/vnd.github.diff'),
                                    (f'/forge/repos/owner/repo/compare/release/1...{head}', '', 'application/vnd.github.diff')])
        self.assertEqual(paths.count('/forge/user'), 1)

    def test_github_adapter_reads_the_token_owner_once(self):
        # two requests in one poller process: the second uses the login read for the first
        posted, compares, starts, _, paths, _ = self.run_unchanged(True, requests=2)
        self.assertEqual((len(posted), len(compares), starts), (2, 4, []), 'both requests keep the verdict')
        self.assertEqual(paths.count('/forge/user'), 1)

    def test_github_adapter_trusts_only_the_reviewer_login(self):
        # REVIEW_AUTHOR names the login that posts the reviews; the token owner is then not read
        posted, _, starts, labels, paths, (_, old) = self.run_unchanged(True, author='review-app', review_author='Review-App')
        self.assert_verdict_stands(posted, starts, labels, old)
        self.assertNotIn('/forge/user', paths)
        # a review-looking comment by anyone else is not a review: the request is reviewed in full
        for name, kw in {'not the token owner': {'author': 'stranger'},
                         'not REVIEW_AUTHOR': {'author': 'test-bot', 'review_author': 'review-app'}}.items():
            with self.subTest(name):
                posted, compares, starts, _, _, _ = self.run_unchanged(True, **kw)
                self.assertEqual(([s['agent_profile_id'] for s in starts], posted, compares), (['codex-astra'], [], []))

    def test_gitea_adapter_keeps_the_verdict_of_an_unchanged_patch(self):
        # Gitea 1.27+ serves the compare as a raw diff with ?output=diff
        posted, compares, starts, labels, paths, (head, old) = self.run_unchanged(False)
        self.assert_verdict_stands(posted, starts, labels, old)
        self.assertEqual(compares, [(f'/forge/repos/owner/repo/compare/release/1...{old}', 'output=diff', 'text/plain'),
                                    (f'/forge/repos/owner/repo/compare/release/1...{head}', 'output=diff', 'text/plain')])
        self.assertNotIn('/forge/user', paths)
        # the receiver trusts only BOT_NAME's reviews
        posted, compares, starts, _, _, _ = self.run_unchanged(False, author='stranger')
        self.assertEqual(([s['agent_profile_id'] for s in starts], posted, compares), (['codex-astra'], [], []))

    def test_a_forge_read_that_fails_once_is_tried_again(self):
        # a brief forge outage (503) on a read must not fail the request: both receivers retry GETs
        for github in (True, False):
            with self.subTest('github' if github else 'gitea'):
                posted, _, starts, labels, paths, (_, old) = self.run_unchanged(
                    github, flaky={'/forge/repos/owner/repo/pulls/1': 1})
                self.assert_verdict_stands(posted, starts, labels, old)
                self.assertGreaterEqual(paths.count('/forge/repos/owner/repo/pulls/1'), 3, 'the failed read was asked again')

    def test_a_forge_write_is_never_sent_twice(self):
        # a write that failed may still have happened: the note's POST is not retried, so the
        # verdict check gives up and the request is reviewed in full instead
        for github in (True, False):
            with self.subTest('github' if github else 'gitea'):
                posted, _, starts, _, _, _ = self.run_unchanged(
                    github, flaky={'POST /forge/repos/owner/repo/issues/1/comments': 1})
                self.assertEqual(posted, [], 'the one note POST failed and was not sent again')
                self.assertEqual([s['agent_profile_id'] for s in starts], ['codex-astra'])

    def test_gitea_before_1_27_reviews_in_full(self):
        # an older Gitea ignores ?output=diff and answers JSON: no identity, a full review
        posted, compares, starts, labels, _, _ = self.run_unchanged(False, gitea_json=True)
        self.assertEqual(([s['agent_profile_id'] for s in starts], posted), (['codex-astra'], []))
        self.assertTrue(compares)

    def test_github_adapter_quota_fallback(self): self.run_adapter(True)
    def test_gitea_adapter_quota_fallback(self): self.run_adapter(False)
    def test_github_adapter_runs_a_request_after_a_failed_start(self): self.run_adapter(True, refused=True)
    def test_gitea_adapter_runs_a_request_after_a_failed_start(self): self.run_adapter(False, refused=True)
    def test_github_adapter_releases_a_pr_whose_label_cannot_be_cleaned(self): self.run_adapter(True, refused=True, stuck=True)
    def test_gitea_adapter_releases_a_pr_whose_label_cannot_be_cleaned(self): self.run_adapter(False, refused=True, stuck=True)
    def test_github_adapter_reports_a_start_whose_label_removal_lost_its_answer(self): self.run_adapter(True, lost=True)
    def test_gitea_adapter_reports_a_start_whose_label_removal_lost_its_answer(self): self.run_adapter(False, lost=True)
    def test_github_adapter_stays_quiet_while_the_request_label_remains(self): self.run_adapter(True, kept=True)
    def test_gitea_adapter_reports_a_start_whose_request_label_remains(self): self.run_adapter(False, kept=True)
    def test_github_adapter_falls_back_to_the_start_when_labels_cannot_be_read(self):
        self.run_adapter(True, refused=True, blind=True)
        self.run_adapter(True, kept=True, blind=True)
    def test_gitea_adapter_falls_back_to_the_start_when_labels_cannot_be_read(self):
        self.run_adapter(False, refused=True, blind=True)
        self.run_adapter(False, kept=True, blind=True)
    def test_gitea_adapter_sweep_runs_a_request_whose_webhook_was_lost(self): self.run_adapter(False, swept=True)
    def test_gitea_adapter_sweep_stays_quiet_while_the_request_label_remains(self): self.run_adapter(False, kept=True, swept=True)
    def test_gitea_adapter_sweep_and_webhook_start_a_request_once(self): self.run_adapter(False, swept=True, raced=True)
    def test_gitea_adapter_records_a_start_that_fails_on_the_forge(self): self.run_adapter(False, refused=True, outage=True)
    def test_gitea_adapter_ignores_its_own_label_changes(self): self.run_adapter(False, kept=True, own=True)
    def test_gitea_adapter_uses_up_its_own_change_without_a_request_label(self): self.run_adapter(False, lost=True, own=True)
    def test_gitea_adapter_serves_the_same_change_from_another_account(self): self.run_adapter(False, kept=True, own='other')
    def test_gitea_adapter_reports_a_start_with_two_request_labels_once(self): self.run_adapter(False, two=True)
    def test_gitea_adapter_does_not_count_a_failed_cleanup(self):
        # the report's own label change is refused, so no webhook follows it: its count is dropped, and
        # the re-request from the token's account (a site whose token is a person's) still runs
        self.run_adapter(False, lost=True, stuck=True, own='idle')
    def test_gitea_adapter_serves_a_request_from_its_own_account(self): self.run_adapter(False, own='idle')
    def test_gitea_adapter_ends_its_own_counts_with_the_run(self): self.run_adapter(False, own='quiet')
    def test_github_adapter_serves_other_prs_past_a_failing_start(self): self.run_adapter(True, blocked=True)
    def test_github_adapter_skips_a_pr_with_two_reviewer_labels(self): self.run_adapter(True, ambiguous=True)

    def start_poller(self, read_seconds):
        """Start the GitHub poller with REVIEW_FORGE_READ_SECONDS at READ_SECONDS, until its first poll.
        The poller runs unchanged, through runpy; only urllib.request.urlopen is wrapped so that each
        forge request's socket timeout is printed before the request is made. Returns those timeouts."""
        ready = threading.Event()
        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                path = urllib.parse.unquote(self.path.split('?')[0])
                if path == '/forge/search/issues' and 'label:' not in urllib.parse.unquote(self.path):
                    ready.set()  # the first poll: the start, and its recovery search, are over
                result = {'items': []} if path == '/forge/search/issues' else []
                payload = json.dumps(result).encode()
                self.send_response(200); self.send_header('Content-Length', str(len(payload))); self.end_headers()
                self.wfile.write(payload)
        server = FakeServer(('127.0.0.1', 0), Fake)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        observe = ('import runpy, sys, urllib.request\n'
                   'real = urllib.request.urlopen\n'
                   'def urlopen(req, *args, timeout=None, **kwargs):\n'
                   '    if "/forge/" in getattr(req, "full_url", str(req)): print("forge read timeout:", timeout, flush=True)\n'
                   '    return real(req, *args, timeout=timeout, **kwargs)\n'
                   'urllib.request.urlopen = urlopen\n'
                   'runpy.run_path(sys.argv[1], run_name="__main__")\n')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); profiles = root/'profiles'; profiles.mkdir()
            (profiles/'codex-astra.json').write_text(json.dumps({'id': 'codex-astra', 'agent_kind': 'acp', 'acp_model': 'codex-astra'}))
            (root/'token').write_text('test-only')
            (root/'settings').write_text(json.dumps({'revision': 1, 'primary': 'codex-astra', 'fallback': None}))
            (root/'prompt').write_text('Review {repo} #{num}, model {model}, marker {marker}, label {label}')
            base = f'http://127.0.0.1:{server.server_port}'
            env = dict(os.environ, GITHUB_API=base+'/forge', GITHUB_TOKEN_FILE=str(root/'token'), OPENHANDS_API=base,
                LOCAL_BACKEND_API_KEY='test-only', PROFILES_DIR=str(profiles), REVIEW_SETTINGS_FILE=str(root/'settings'),
                PROMPT_FILE=str(root/'prompt'), WORKSPACES_DIR='/tmp/reviews', GITHUB_OWNER='owner',
                GITHUB_REPOS='owner/repo', BOT_NAME='test-bot', MARKER='[test-bot review]', POLL_SECONDS='1',
                REVIEW_RUNS_DIR=str(root), PYTHONUNBUFFERED='1', REVIEW_FORGE_READ_SECONDS=read_seconds)
            env.pop('REVIEW_AUTHOR', None)
            poller = str(Path(__file__).with_name('github_review_poller.py'))
            proc = subprocess.Popen([sys.executable, '-c', observe, poller], env=env, cwd=str(Path(__file__).parent),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                started = ready.wait(HANG_GUARD)
            finally:
                proc.terminate(); output = proc.communicate(timeout=HANG_GUARD)[0]
                server.shutdown(); server.server_close(); thread.join()
        self.assertTrue(started, output)
        timeouts = [line.split(': ')[1] for line in output.splitlines() if line.startswith('forge read timeout: ')]
        self.assertTrue(timeouts, output)
        return set(timeouts), output

    def test_github_poller_lengthens_its_forge_read_with_the_setting(self):
        timeouts, output = self.start_poller(str(HANG_GUARD))
        self.assertEqual(timeouts, {f'{float(HANG_GUARD)}'}, output)
        self.assertNotIn('ignored', output)

    def test_github_poller_ignores_a_setting_that_would_shorten_its_forge_read(self):
        timeouts, output = self.start_poller('5')
        self.assertIn('REVIEW_FORGE_READ_SECONDS ignored: not a number of seconds from 20 to 86400; using 20', output)
        self.assertEqual(timeouts, {'20'}, output)

    def run_restart(self, github, held=False, down=False, boundary=False, broken=False):
        """The receiver is killed while a review conversation runs and started again:
        the restarted service watches the same conversation, and its stale-label
        recovery leaves that PR alone. HELD: the service starts with a run on disk whose
        review was posted but never labelled (the forge was down at its deadline, #64
        item 7): it is labelled done, and the recovery, which no longer sees that review
        in its window, leaves the PR alone instead of calling the run lost. DOWN: the forge still
        refuses label writes at that start: the run is kept again, and recovery still leaves the PR
        alone (on GitHub the live labels no longer tell it so). BOUNDARY: such a held run is on
        disk when a new request arrives: it is gone before the request's labels change, so a
        restart from then on cannot answer the new request with the older review. BROKEN: the run
        state cannot be read at all: the request is still reviewed, and the receiver says so."""
        head = 'a' * 40
        names = ['review-this', 'hands-reviewing', 'hands-reviewed']
        labels = {'hands-reviewing'} if held else set() if boundary or broken else {'review-this'}
        at_working = []  # the run state file's size as the request's working label is set (never opened)
        starts, failures, errors = [], [], []
        posted, done, searched, attempted = threading.Event(), threading.Event(), threading.Event(), threading.Event()
        polled = threading.Event()  # GitHub: the poll loop began, so the start's recovery has returned
        watched = threading.Event()  # the new conversation's first watch read, which follows its saved record
        # HELD: the search answers as the PR stood when it was asked, after the resumed run released
        # it (a search index lags; the run takes no time): only the record of the resumed runs keeps
        # recovery off. The service says when it released the PR: its output reader sets RELEASED,
        # which exists before the service starts. Without that line the search gets no answer and
        # the fixture's failure is the test's.
        released, fixture_failures = threading.Event(), []
        def stale():
            if held and not released.wait(HANG_GUARD):
                fixture_failures.append('the service never logged that it released owner/repo#1')
                return False
            return True
        item = {'repository_url': 'https://example.test/repos/owner/repo', 'repository': {'full_name': 'owner/repo'}, 'number': 1, 'title': 'test'}
        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self): self.handle_request()
            def do_POST(self): self.handle_request()
            def do_DELETE(self): self.handle_request()
            def handle_request(self):
                path = urllib.parse.unquote(self.path.split('?')[0])
                body = json.loads(self.rfile.read(int(self.headers['Content-Length']))) if self.headers.get('Content-Length') else None
                result = None
                if path == '/forge/search/issues':
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)['q'][0]
                    if 'label:' in query:  # the restart recovery's search for working PRs
                        # HELD: the seeded stale PR, whatever the live labels, answered after the resumed
                        # run released it, so recovery always meets it (a search index lags)
                        if not stale():
                            self.send_response(500); self.send_header('Content-Length', '0'); self.end_headers(); return
                        searched.set()
                        listed = {'hands-reviewing'} if held else labels
                        items = [dict(item, labels=[{'name': n} for n in listed])] if 'hands-reviewing' in listed else []
                    else:
                        items = [dict(item, labels=[{'name': n} for n in labels])]
                        polled.set()
                    result = {'items': items}
                elif path == '/forge/repos/issues/search':
                    if not stale():  # HELD: answered as above, after the resumed run released the PR
                        self.send_response(500); self.send_header('Content-Length', '0'); self.end_headers(); return
                    searched.set()
                    result = [item] if held or 'hands-reviewing' in labels else []
                elif down and self.command in ('POST', 'DELETE') and '/issues/1/labels' in path:
                    attempted.set(); self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers(); return
                elif path == '/forge/repos/owner/repo/pulls/1': result = {'state': 'open', 'head': {'sha': head}}
                elif path == '/forge/repos/owner/repo/issues/1/labels':
                    if self.command == 'POST':
                        if boundary and (2 in body['labels'] or 'hands-reviewing' in body['labels']):
                            at_working.append(stored_size(runs_file))
                        labels.update(body['labels'] if github else (names[i-1] for i in body['labels']))
                        if 'hands-reviewed' in labels and 'hands-reviewing' not in labels: done.set()  # the swap is complete
                    result = [{'name': n, 'id': names.index(n)+1} for n in labels]
                elif path.startswith('/forge/repos/owner/repo/issues/1/labels/'):
                    name = path.split('/')[-1]
                    labels.discard(name if github else names[int(name)-1])
                    if 'hands-reviewed' in labels and 'hands-reviewing' not in labels: done.set()
                elif path == '/forge/orgs/owner/labels' or path == '/forge/repos/owner/repo/labels':
                    result = [{'name': n, 'id': i+1} for i,n in enumerate(names)]
                elif path.startswith('/forge/repos/owner/repo/labels/'):
                    result = {'name': path.split('/')[-1]}
                elif path == '/forge/repos/owner/repo/issues/1/comments':
                    if self.command == 'POST': failures.append(body)
                    result = [{'user': {'login': 'test-bot'}, 'body': f'[test-bot review] reviewed at head {head}\n\nVERDICT\nREADY_FOR_HUMAN_MERGE'}] if posted.is_set() else []
                elif path == '/api/conversations':
                    starts.append(body); result = {'id': 'conv-' + str(len(starts))}
                elif path.startswith('/api/conversations/'):
                    if path == '/api/conversations/conv-1': watched.set()
                    result = {'execution_status': 'running'}
                else: errors.append((self.command, path))
                payload = json.dumps(result).encode()
                self.send_response(200); self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload))); self.end_headers(); self.wfile.write(payload)

        server = FakeServer(('127.0.0.1', 0), Fake)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); profiles = root/'profiles'; profiles.mkdir()
            (profiles/'codex-astra.json').write_text(json.dumps({'id': 'codex-astra','agent_kind':'acp','acp_model':'codex-astra'}))
            (root/'token').write_text('test-only')
            (root/'settings').write_text(json.dumps({'revision':1,'primary':'codex-astra','fallback':None}))
            (root/'prompt').write_text('Review {repo} #{num}')
            with socket.socket() as sock: sock.bind(('127.0.0.1',0)); hook_port = sock.getsockname()[1]
            base = f'http://127.0.0.1:{server.server_port}'
            env = dict(os.environ, GITHUB_API=base+'/forge', GITEA_API=base+'/forge',
                GITHUB_TOKEN_FILE=str(root/'token'), GITEA_TOKEN_FILE=str(root/'token'),
                OPENHANDS_API=base, LOCAL_BACKEND_API_KEY='test-only', HOOK_SECRET='test-only',
                PROFILES_DIR=str(profiles), REVIEW_SETTINGS_FILE=str(root/'settings'),
                PROMPT_FILE=str(root/'prompt'), WORKSPACES_DIR='/tmp/reviews', REVIEW_POLL_SECONDS='1',
                GITHUB_OWNER='owner', GITHUB_REPOS='owner/repo', REVIEW_ORG='owner',
                BOT_NAME='test-bot', MARKER='[test-bot review]', POLL_SECONDS='1', HOOK_PORT=str(hook_port),
                REVIEW_RUNS_DIR=str(root), PYTHONUNBUFFERED='1',
                # every receiver and poller the tests start waits the hang guard on a forge read,
                # not 20 s (the restart's recovery search is held by the fake)
                REVIEW_FORGE_READ_SECONDS=str(HANG_GUARD))
            script = str(Path(__file__).with_name('github_review_poller.py' if github else 'review_hook.py'))
            runs_file = root / ('review-runs-github.json' if github else 'review-runs-gitea.json')
            def start():
                return Service([sys.executable, script], env, {'review released: owner/repo#1': released})
            wait_for = wait_until
            if held:
                now = time.time()
                runs_file.write_text(json.dumps({'owner/repo#1': {
                    'repo': 'owner/repo', 'num': 1, 'title': 'test', 'label': 'review-this', 'profile': 'codex-astra',
                    'choices': ['codex-astra'], 'reading': None, 'head': head, 'since': '2026-01-01T00:00:00Z',
                    'attempt': 0, 'conversation': 'conv-0', 'started': now - 7200, 'deadline': now - 4500, 'posted': True}}))
                proc = start(); outputs = []
                try:
                    success = (attempted if down else done).wait(HANG_GUARD)
                    self.assertTrue(wait_for(lambda: searched.is_set() or fixture_failures), 'the service never ran its recovery')
                    self.assertEqual(fixture_failures, [])
                    # the recovery would act on the PR here, from its stale search answer. The service
                    # starts its poll loop (GitHub) or serves webhooks (Gitea) only once it has returned.
                    if github:
                        self.assertTrue(polled.wait(HANG_GUARD), 'the poll loop never began')
                    else:
                        noop = json.dumps({'action': 'synchronized', 'repository': {'full_name': 'owner/repo'}}).encode()
                        self.assertEqual(deliver(urllib.request.Request(f'http://127.0.0.1:{hook_port}/hooks/gitea', data=noop,
                            headers={'X-Gitea-Signature': hmac.new(b'test-only', noop, hashlib.sha256).hexdigest()})), 204)
                    if down:  # after the refused label write the run keeps its record and ends
                        self.assertTrue(proc.logged('posted review kept for the next start: owner/repo#1'),
                                        'the service never logged that it kept the posted review')
                finally:
                    outputs.append(proc.stop())
                    server.shutdown(); server.server_close(); thread.join()
                self.assertTrue(success, outputs[-1])
                self.assertNotIn('restarted mid-run', outputs[0]); self.assertNotIn('recover error', outputs[0])
                if down:
                    self.assertIn('posted review kept for the next start: owner/repo#1', outputs[0])
                    self.assertEqual((starts, failures, errors, labels), ([], [], [], {'hands-reviewing'}))
                    self.assertEqual([r.get('posted') for r in json.loads(runs_file.read_text()).values()], [True])
                    return
                self.assertIn('review done (posted before the restart): owner/repo#1', outputs[0])
                self.assertEqual((starts, failures, errors), ([], [], []))  # no conversation, nothing said on the PR
                self.assertEqual(labels, {'hands-reviewed'})
                self.assertEqual(json.loads(runs_file.read_text()), {})
                return
            proc = start(); outputs = []
            try:
                if boundary:  # once the service is up, an older run's posted review is held, then a request comes
                    self.assertTrue(wait_for(searched.is_set), 'the service never ran its recovery')
                    now = time.time()
                    runs_file.write_text(json.dumps({'owner/repo#1': {
                        'repo': 'owner/repo', 'num': 1, 'title': 'test', 'label': 'review-this', 'profile': 'codex-astra',
                        'choices': ['codex-astra'], 'reading': None, 'head': head, 'since': '2026-01-01T00:00:00Z',
                        'attempt': 0, 'conversation': 'conv-0', 'started': now - 7200, 'deadline': now - 4500, 'posted': True}}))
                    labels.add('review-this')
                if broken:  # the file cannot be read (a directory stands in for an I/O error), once the service is up
                    self.assertTrue(wait_for(searched.is_set), 'the service never ran its recovery')
                    runs_file.mkdir(); labels.add('review-this')
                if not github:
                    body = json.dumps({'action':'label_updated','repository':{'full_name':'owner/repo'},'pull_request':{'number':1,'title':'test','labels':[{'name':'review-this'}]}}).encode()
                    request = urllib.request.Request(f'http://127.0.0.1:{hook_port}/hooks/gitea',data=body,
                        headers={'X-Gitea-Signature':hmac.new(b'test-only',body,hashlib.sha256).hexdigest()})
                    self.assertEqual(deliver(request), 204)
                if broken:
                    started = wait_for(lambda: len(starts) == 1)
                    outputs.append(proc.stop())
                    self.assertTrue(started, outputs[-1])
                    self.assertIn('run state not updated for the new request: owner/repo#1', outputs[-1])
                    self.assertEqual(labels, {'hands-reviewing'})
                    return
                # the run file is read once, after the process ended: a read while the service replaces
                # it can make that replacement fail on Windows
                started = watched.wait(HANG_GUARD)
                outputs.append(proc.stop())
                self.assertTrue(started, outputs[-1])
                self.assertEqual(labels, {'hands-reviewing'})
                record = json.loads(runs_file.read_text())['owner/repo#1']
                self.assertEqual((record['conversation'], record['head'], record['attempt']), ('conv-1', head, 0))
                self.assertAlmostEqual(record['deadline'] - record['started'], 45 * 60, places=3)
                proc = start()  # the restart: the run is re-attached, then the stale-label recovery runs
                self.assertTrue(wait_for(searched.is_set), 'the restarted service never ran its recovery')
                posted.set()  # the review comment lands after the restart
                success = done.wait(HANG_GUARD)
                self.assertTrue(proc.logged('review released: owner/repo#1'), 'the resumed run never released the PR')
            finally:
                outputs.append(proc.stop())
                server.shutdown(); server.server_close(); thread.join()
            self.assertTrue(success, outputs[-1])
            self.assertIn('review attempt: owner/repo#1', outputs[0]); self.assertIn('conversation=conv-1', outputs[0])
            self.assertIn('review resume: owner/repo#1 conversation=conv-1', outputs[1])
            self.assertIn('review resumed: owner/repo#1', outputs[1]); self.assertIn('review done: owner/repo#1', outputs[1])
            self.assertNotIn('recovered after restart', outputs[1]); self.assertNotIn('restarted mid-run', outputs[1])
            self.assertEqual(len(starts), 1)  # the same conversation, no second one
            self.assertFalse(failures); self.assertFalse(errors)
            self.assertEqual(labels, {'hands-reviewed'})
            self.assertEqual(json.loads(runs_file.read_text()), {})  # nothing left to resume
            if boundary:
                self.assertEqual(len(at_working), 1, at_working)
                self.assertIn(at_working[0], (None, 2), 'the held run outlived the new request\'s label change')

    def test_github_adapter_resumes_after_restart(self): self.run_restart(True)
    def test_gitea_adapter_resumes_after_restart(self): self.run_restart(False)
    def test_github_adapter_labels_a_held_posted_review_at_start(self): self.run_restart(True, held=True)
    def test_gitea_adapter_labels_a_held_posted_review_at_start(self): self.run_restart(False, held=True)
    def test_github_adapter_drops_a_held_review_before_a_new_request(self): self.run_restart(True, boundary=True)
    def test_gitea_adapter_drops_a_held_review_before_a_new_request(self): self.run_restart(False, boundary=True)
    def test_github_adapter_reviews_when_the_run_state_is_unreadable(self): self.run_restart(True, broken=True)
    def test_gitea_adapter_reviews_when_the_run_state_is_unreadable(self): self.run_restart(False, broken=True)
    def test_github_adapter_keeps_a_held_review_while_the_forge_is_down(self): self.run_restart(True, held=True, down=True)
    def test_gitea_adapter_keeps_a_held_review_while_the_forge_is_down(self): self.run_restart(False, held=True, down=True)


if __name__ == '__main__': unittest.main()
