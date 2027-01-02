"""Setup's page in the browser, served on 127.0.0.1 by the setup that runs in the terminal, and only while it runs.

The page proposes. The terminal shows every change and takes the password there. The threads of the server do two things: they read the state
under one lock, and they hand one checked click to the main thread, which does all the work. Two clicks are settled in the server's thread, under
the same lock: `/enter` swaps the key for a secret, and `back` withdraws a plan.
"""
import contextlib
import hmac
import http.server
import io
import json
import os
import re
import secrets
import select
import shlex
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time

from bldlib import check, computers, lanes, phone, questions, services, setup, store, telemetry
from bldlib.procs import MAC

SECONDS, LIMIT, CONNECTIONS, KEY_LIFE, LOOKS = 10, 64 * 1024, 32, 600, 5
FILES = {'/': ('setup.html', 'text/html; charset=utf-8'), '/setup.js': ('setup.js', 'text/javascript; charset=utf-8'),
         '/setup.css': ('setup.css', 'text/css; charset=utf-8'), '/gabarito.woff2': ('gabarito.woff2', 'font/woff2')}
PATHS = {**dict.fromkeys(FILES, 'GET'), '/state': 'GET', '/enter': 'POST', '/do': 'POST'}
HEADERS = {
    'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
    'Cross-Origin-Resource-Policy': 'same-origin', 'Cross-Origin-Opener-Policy': 'same-origin',
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src data:; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}
ASKING = 'tailscale', 'projects', 'agents', 'fleet', 'phone', 'extras'
BEFORE = *ASKING, 'again', 'changes'
CLICKS = {  # Each click: the screens it is for, and its fields.
    'answer': (BEFORE, {'answers', 'screen'}), 'plan': (BEFORE, {'answers'}), 'look': (ASKING[:5], set()), 'folders': (('projects',), {'path'}),
    'signin': (('tailscale',), set()), 'make': (('changes',), {'plan'}), 'keep': (('again',), set()), 'back': (('password', 'code'), set()),
    'retry': (('install',), set()), 'code': (('open', 'code'), set()), 'start_lane': (('question',), set()),
    'line': (('crew',), {'computer'}), 'skip': (('open', 'code', 'allow', 'question', 'crew'), set()), 'finish': (('done', 'install'), set())}
# A refusal of the shared checks counts once its screen is behind the person.
SCREEN_OF = {'no_tailscale': 'tailscale', 'no_folder': 'projects', 'no_agent': 'agents', 'bad_name': 'fleet', 'agents_there': 'phone', 'this_computer': 'phone', 'bad_device': 'phone'}
REFUSALS = {
    'ended': (401, 'This page is closed. Press Enter in your terminal, and setup opens again.'),
    'bad_key': (401, 'This address was used already, or is too old. Press Enter in your terminal for a new one.'),
    'forbidden': (403, 'Not allowed.'),
    'unknown': (404, 'There is nothing here.'),
    'too_large': (413, 'That is too much for one request.'),
    'invalid': (400, 'Setup does not understand this page. Press Enter in your terminal to open it again.'),
    'stale': (409, 'Something changed meanwhile. Look at the page again.'),
    'plan_changed': (409, 'The list of changes is another one now. Look through it again.'),
    'terminal_busy': (409, 'Your terminal is busy, or waits for your answer. Look there, then try again.'),
    'not_now': (409, 'That does not go here. Reload the page.'),
    'too_late': (409, 'You agreed already, so the changes are being made. To take them back later, run: bld undo')}
NEW = {'projects': [], 'agents': ['claude', 'ultimate'], 'fleet': [], 'devices': [], 'allow': True, 'skills': True, 'window_starts': False, 'telemetry': False}
JOBS = 'fetch', 'agents', 'start', 'address'
COMMAND = re.compile(r"(sudo|(\./)?bld|brew|curl|npm|git|eval|claude|tailscale|'?/[^ ]+) (?!.*[,.:] )")  # And no sentence.


def _refuse(code):
    return store.Refused(code, REFUSALS[code][1])


def _same(given, secret):
    return isinstance(given, str) and secret is not None and hmac.compare_digest(given.encode('utf-8', 'surrogatepass'), secret.encode())


def _clean(value, name=''):
    """The value with a mark for each hidden character. A command or link that would need one is None, because it must not be copied."""
    if isinstance(value, dict):
        return {key: _clean(one, key) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(one, name) for one in value]
    if not isinstance(value, str):
        return value
    line = setup._line(value)
    if name == 'link':
        return value if re.fullmatch(r'https://login\.tailscale\.com/[A-Za-z0-9/_-]+', value) else None
    if name in ('command', 'line', 'open', 'start', 'check', 'undo'):
        return value if line == value else None
    return store.shown(value) if name == 'text' else line


WRONG = r'Look which computer answers: ssh \1. Then close that connection. Only if it is the right one, get a new line and run it at \1 itself, not over ssh.'
OFF = 'take its tick away where you chose your phone.'
HERE = [  # A refusal's code, how its text for the terminal ends, and how it ends on the page. The rule before it stays, and so does a text that is not here.
    ('wrong_computer', r'.*Then run: bld computers add (\S+)', WRONG),
    ('this_computer', r'take it off with: bld setup', OFF),
    ('agents_there', r'take it off with: bld setup', OFF),
    ('agents_there', r'Leave it out of the devices in bld setup, or take that computer out of the window first: (bld computers remove \S+)',
     r'Leave it out of the devices: ' + OFF + r' Or take that computer out of the window first: \1'),
    ('agents_there', r'Run bld setup and leave it out of the devices\. Then run again: (bld computers add \S+)',
     r'Press Later and finish here. Then run bld setup and leave it out of the devices. After that: \1'),
    ('agents_there', r'hen run this again\.', 'hen try again.'),
    ('busy', r'hen run this again\.', 'hen try again.')]


def _error(refused):
    """Why bld refused, in words for the page: some texts name a command, where on the page a click does it."""
    here = {'no_password': 'The password was not confirmed in the terminal, so nothing was changed. You can try again here.',
            'keys': 'The keyboard did not rest for five seconds, so the terminal did not ask. Let go of all keys, then try again here.'}
    text = here.get(refused.code, str(refused))
    for code, end, words in HERE:
        if code == refused.code:
            text = re.sub(end + r'\Z', words, text)
    return {'code': refused.code, 'text': text}


def _left(found):
    """What is left, from a finding of `check`: with a command to copy when its fix is one, else in words.
    The page says itself that a command of bld waits until setup has ended."""
    fix = (found['fix'] or '').replace('bld service start, then wait a minute', 'bld service start')
    text = f'{found["part"]}: {found["text"]}'
    return {'text': text, 'command': fix} if COMMAND.match(fix) else {'text': f'{text} {fix}'.strip(), 'command': None}


def _plain(value):
    return isinstance(value, str) and len(value) <= 4096 and setup._line(value) == value


def _read(body, names):
    """The JSON object in a body, when it has exactly these fields."""
    try:
        given = json.loads(body)
    except (ValueError, RecursionError):
        given = None
    if not isinstance(given, dict) or set(given) != names(given):
        raise _refuse('invalid')
    return given


def _click(body):
    def names(given):
        do = given.get('do')
        return {'do', 'rev', *CLICKS[do][1]} if isinstance(do, str) and do in CLICKS else ()
    given = _read(body, names)
    answers = given.get('answers', NEW)
    if isinstance(answers, dict):
        answers.setdefault('telemetry', False)
        answers.setdefault('window_starts', False)
    if not (type(given['rev']) is int and all(_plain(given.get(name, '')) for name in ('screen', 'path', 'plan', 'computer'))
            and isinstance(answers, dict) and set(answers) == set(NEW) and all(type(answers[name]) is bool for name in ('allow', 'skills', 'window_starts', 'telemetry'))
            and all(isinstance(answers[name], list) and all(map(_plain, answers[name])) for name in ('projects', 'agents', 'devices'))
            and isinstance(answers['fleet'], list) and all(isinstance(one, dict) and set(one) == {'id', 'ssh'} and all(map(_plain, one.values())) for one in answers['fleet'])):
        raise _refuse('invalid')
    return given


def _mine(peer, port):
    """Whether the other end of this connection belongs to the person's own account, or to root. Any doubt means no."""
    host, theirs = peer
    if host != '127.0.0.1':
        return False
    if MAC:  # It lists our own end too, so only the line that starts at the other end counts.
        try:
            found = subprocess.run(['/usr/sbin/lsof', '-nP', '-a', '-u', str(os.getuid()), f'-iTCP@127.0.0.1:{port}', '-Fpn'], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={'LC_ALL': 'C'}, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        return f'n127.0.0.1:{theirs}->127.0.0.1:{port}'.encode() in found.splitlines()
    ends = [f'{int.from_bytes(socket.inet_aton(host), sys.byteorder):08X}:{one:04X}' for one in (theirs, port)]
    for look in range(LOOKS):
        if look:
            time.sleep(0.02)
        try:
            with open('/proc/net/tcp') as table:
                rows = [line.split() for line in table][1:]
        except OSError:
            return False
        owners = {row[7] for row in rows if row[1:3] == ends and row[3] == '01'}  # 01 is a connection that stands. A closed one shows root.
        if owners:  # The table comes in pieces while it changes, so a row can be missed or stand twice. Only a row says whose it is.
            return owners <= {'0', str(os.getuid())}
    return False


def _stands(line):
    """Whether this connection is still open and silent. While it is, nobody else can have its two ports, so what `_mine` saw was its other end."""
    try:
        line.settimeout(0)
        line.recv(1, socket.MSG_PEEK)
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False  # Reset, closed, or more bytes than its request had.


# The server

class _Reader(io.RawIOBase):
    """What a connection sends: for ten seconds in all, however slowly it comes, and never more than a request can need."""

    def __init__(self, connection):
        self.connection, self.end, self.left = connection, time.monotonic() + SECONDS, 2 * LIMIT

    def readable(self):
        return True

    def readinto(self, buffer):
        self.connection.settimeout(max(self.end - time.monotonic(), 0.001))
        count = self.connection.recv_into(buffer, min(len(buffer), self.left)) if self.left else 0
        self.left -= count
        return count


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address, daemon_threads, request_queue_size = False, True, CONNECTIONS

    def __init__(self, way):
        self.way, self.places = way, threading.BoundedSemaphore(CONNECTIONS)
        super().__init__(('127.0.0.1', 0), _Request)

    def process_request(self, request, address):
        if not self.places.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, address)
        except BaseException:
            self.places.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.places.release()

    def handle_error(self, request, address):
        pass  # Nothing about a request is printed.


class _Request(http.server.BaseHTTPRequestHandler):
    """One request on each connection."""

    def setup(self):
        super().setup()
        self.rfile.close()
        self.rfile = io.BufferedReader(_Reader(self.connection))

    def log_message(self, *arguments):
        pass

    def send_error(self, status, message=None, explain=None):
        """The library's own refusals: another method, or no proper request."""
        self._send(405 if status == 501 else 400, _refusal(_refuse('unknown' if status == 501 else 'invalid')))

    def _send(self, status, body, kind='application/json', proof=None):
        self.connection.settimeout(SECONDS)
        self.send_response_only(status)
        for name, value in {**HEADERS, 'Content-Type': kind, 'Content-Length': str(len(body)), 'Connection': 'close', **({'X-Bld-Proof': proof} if proof else {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _guard(self):
        """Stands before every path. The proof when the request has the right secret, else None; a wrong request is refused."""
        here = f'127.0.0.1:{self.server.server_address[1]}'
        if self.headers.get_all('Host') != [here]:
            raise _refuse('forbidden')
        if self.path not in PATHS:
            raise _refuse('unknown')
        if self.command != PATHS[self.path]:
            return self.send_error(501)
        if self.command == 'POST':
            length = self.headers.get_all('Content-Length') or ['']
            if self.headers.get_all('Origin') != [f'http://{here}']:
                raise _refuse('forbidden')
            if self.headers.get_all('Content-Type') != ['application/json'] or 'Transfer-Encoding' in self.headers or not re.fullmatch('[0-9]{1,9}', ' '.join(length)):
                raise _refuse('invalid')
            if int(length[0]) > LIMIT:
                raise _refuse('too_large')
            self.body = self.rfile.read(int(length[0]))
        if self.path in ('/state', '/do'):
            given = self.headers.get_all('X-Bld') or []
            proof = self.server.way.proof_for(given[0]) if len(given) == 1 else None
            if not proof:
                raise _refuse('ended')
            return proof
        return ''

    def do_GET(self):
        way, proof = self.server.way, None
        try:
            proof = self._guard()
            if proof is None:
                return
            if self.path in FILES:
                return self._send(200, way.files[self.path], FILES[self.path][1])
            if self.path == '/enter':
                return self._send(200, way.enter(self.body, self.client_address, self.server.server_address[1], self.connection))
            body, last = way.do(self.headers['X-Bld'], self.body) if self.path == '/do' else way.now()
        except store.Refused as refused:
            status = REFUSALS.get(refused.code, (422,))[0]
            return self._send(status, _refusal(refused, way.now()[0] if refused.code == 'stale' else None), proof=proof)
        self._send(200, body, proof=proof)
        if last:
            way.told.set()

    do_POST = do_GET


def _refusal(refused, state=None):
    found = {'refused': refused.code, **_clean({'text': _error(refused)['text']})}
    return json.dumps({**found, 'state': json.loads(state)} if state else found).encode()


# The way

class PageWay:
    """Brings setup the person's answers from the page, and shows there how far it is."""
    asks_again = True  # After a plan that got no yes, setup asks this way once more.

    def __init__(self):
        self.lock, self.told, self.server = threading.Lock(), threading.Event(), None
        self.key = self.secret = self.proof = self.click = self.prepared = self.browser = None
        self.key_ends, self.listening, self.withdrawn = 0, False, False
        self.state = {
            'v': 1, 'rev': 0, 'ended': False, 'screen': 'tailscale', 'mac': MAC, 'computer': _clean(socket.gethostname().split('.')[0]), 'again': False,
            'error': None, 'answers': NEW, 'saved': None, 'unread': False, 'missing': [], 'tailscale': None, 'projects': None, 'agents': None, 'computers': None, 'devices': None, 'plan': None,
            'terminal': None, 'jobs': [{'id': one, 'is': 'todo', 'note': None} for one in JOBS], 'trouble': None, 'telemetryNote': None,
            'phone': {'device': None, 'ios': False, 'address': None, 'code': 'none', 'needs_code': MAC},
            'lane': {'name': '', 'is': 'off', 'answer': None, 'open': None, 'say': None}, 'crew': None, 'left': None,
            'commands': {'start': None, 'check': 'bld check', 'undo': 'bld undo'}}

    # Called by the server's threads. They read, hand over one click, and change only what stands here.

    def proof_for(self, secret):
        with self.lock:
            return self.proof if _same(secret, self.secret) else None

    def now(self):
        """The state as it is sent, and whether it is the last one."""
        with self.lock:
            return json.dumps(self.state).encode(), self.state['ended'] or self.state['screen'] == 'over'

    def _fits(self, key):
        if not _same(key, self.key) or time.monotonic() > self.key_ends:
            raise _refuse('bad_key')

    def enter(self, body, peer, port, line):
        key = _read(body, lambda given: {'key'})['key']
        with self.lock:
            self._fits(key)
        if not _mine(peer, port):  # Without the lock, so that a stranger's tries never hold up the main thread.
            raise _refuse('forbidden')
        with self.lock:
            self._fits(key)  # Another page can have been faster.
            if not _stands(line):  # A stranger who resets can leave the port to the owner's next connection, and the look finds that one.
                raise _refuse('forbidden')
            self.key, self.secret, self.proof = None, secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            return json.dumps({'secret': self.secret, 'proof': self.proof}).encode()

    def do(self, secret, body):
        click = {**_click(body), 'secret': secret, 'done': threading.Event(), 'refused': None, 'result': None}
        with self.lock:
            self._allowed(click)
            if click['do'] == 'back':
                self._back()
                click['done'].set()
            elif self.listening and not self.click:
                self.click = click
            else:
                raise _refuse('terminal_busy')
            self.wake.send(b'.')
        click['done'].wait()
        if click['refused']:
            raise click['refused']
        return (click['result'], False) if click['result'] else self.now()

    # Both sides call these three, under the lock.

    def _allowed(self, click):
        """Asked when a click arrives, and again when the main thread takes it."""
        if not _same(click['secret'], self.secret):
            raise _refuse('ended')
        if click['rev'] != self.state['rev']:
            raise _refuse('stale')
        if self.state['screen'] not in CLICKS[click['do']][0]:
            raise _refuse('too_late' if self.state['screen'] == 'install' and click['do'] in ('make', 'back') else 'not_now')

    def _back(self):
        """The system may go on asking for the password. `agree` finds the mark after that."""
        waits = None if self.listening else {'waits': 'cancel', 'lines': []}
        if self.state['screen'] == 'password':
            self.withdrawn = True
            self._put(screen='changes', terminal=waits)
        else:
            self._put(screen='open', terminal=waits, phone={**self.state['phone'], 'code': 'none'})

    def _put(self, **parts):
        if any(self.state[name] != one for name, one in parts.items()):
            self.state = {**self.state, **parts, 'rev': self.state['rev'] + 1}

    # From here on everything runs in the main thread.

    def _show(self, **parts):
        parts = _clean(parts)
        with self.lock:
            self._put(**parts)

    def _listen(self):
        folder, self.files = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'page'), {}
        for path, (name, _) in FILES.items():
            with open(os.path.join(folder, name), 'rb') as file:
                self.files[path] = file.read()
        self.woken, self.wake = socket.socketpair()
        self.server = _Server(self)
        # Its threads, and those they start, never take a Ctrl-C: the main thread would go on waiting for a key at its question.
        before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
        threading.Thread(target=self.server.serve_forever, args=(0.2,), daemon=True).start()
        signal.pthread_sigmask(signal.SIG_SETMASK, before)

    def _open(self):
        """Open the page with a new key. The page before it ends when this key is used."""
        with self.lock:
            self.key, self.key_ends = secrets.token_urlsafe(32), time.monotonic() + KEY_LIFE
        port = self.server.server_address[1]
        address = f'http://127.0.0.1:{port}/#{self.key}'
        screen = not os.environ.get('SSH_CONNECTION') and (MAC or os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))
        if screen:
            program = '/usr/bin/open' if MAC else services.program('xdg-open')
            if program:  # Apart, so that Ctrl-C here does not end it and it cannot print between our lines.
                quiet = {name: subprocess.DEVNULL for name in ('stdin', 'stdout', 'stderr')}
                with contextlib.suppress(OSError):  # It cannot be run. The address stands below.
                    self.browser = subprocess.Popen([program, address], start_new_session=True, **quiet)
            print(f'\nSetup opens in your browser. If it does not, open this there: {address}')
        else:
            print(f'\nThis computer has no browser here. On your own computer run this, with the name you use for this one instead of NAME:\n'
                  f'  ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:{port}:127.0.0.1:{port} NAME\nThen open there: {address}\n'
                  f'Or stop with Ctrl-C and run: {setup._command()} setup --terminal')
        print('Keep this terminal open until setup is done. Page closed? Press Enter here, and it opens again where you were.', flush=True)

    def _wait(self, seconds, *others):
        """Wait for the others and for Enter, which opens the page again."""
        ready = select.select([sys.stdin, *others], [], [], seconds)[0]
        if sys.stdin in ready:
            if not os.read(sys.stdin.fileno(), 4096):
                raise store.Refused('no_answer', f'Setup needs its terminal, and that is closed. {store.stopped}')
            self._open()
        return ready

    def _next(self, seconds=None, meanwhile=None):
        """The next click, checked again now that it is taken. None after so many seconds, or when `back` changed the screen.
        One that comes during `meanwhile` waits for its end, and gets the new state when that says True: something changed."""
        self._reply()
        with self.lock:
            self.listening = True
        try:
            if meanwhile and meanwhile():
                return None
            while True:
                ready = self._wait(seconds, self.woken)
                woken = self.woken in ready and self.woken.recv(4096)
                with self.lock:
                    try:
                        if self.click:
                            self._allowed(self.click)
                    except store.Refused as refused:
                        self._answer(refused)
                        continue
                    if self.click or woken or not ready:
                        self.listening = False  # In the same moment, so that no click comes in between and stays.
                        return self.click
        finally:
            with self.lock:
                self.listening = False

    def _answer(self, refused=None, result=None):
        """Under the lock: the click that was taken gets its answer, by itself the state as it is then."""
        click, self.click = self.click, None
        if click:
            click.update(refused=refused, result=result)
            click['done'].set()

    def _reply(self, refused=None, result=None):
        with self.lock:
            self._answer(refused, result)

    # Before the yes

    def _look(self):
        find = self.finder
        self._show(tailscale=find.tailscale(), projects=find.projects(), agents=find.agents(), computers=find.computers(), devices=find.devices())

    def _given(self, answers):
        """The answers of a click, with each folder where its links lead. Only a folder that setup itself showed counts."""
        folders = list(dict.fromkeys(map(os.path.realpath, answers['projects'])))
        if not set(folders) <= self.finder.listed:
            raise store.Refused('no_folder', 'Setup has not found that folder. Choose one from the list, or look again.')
        return {**answers, 'projects': folders}

    def _propose(self, answers, screen):
        if screen not in ASKING and not (screen == 'again' and self.state['again']):
            raise _refuse('invalid')
        self.finder.chosen, self.finder.kept = answers['devices'] if screen in ('extras', 'again') else None, None if self.finder.kept is None else answers['devices']  # A tick alone is no going on.
        given = self._given(answers)
        try:
            setup.checked(self.finder.both(given), self.finder.old, self.finder)
        except store.Refused as refused:
            if screen == 'again' or ASKING.index(screen) > ASKING.index(SCREEN_OF.get(refused.code, 'tailscale')):
                raise
        if given != self.state['answers']:
            self.prepared = None
        self._show(answers=given, screen=screen, error=None, plan=self.state['plan'] if self.prepared else None)

    def _plan(self, answers, screen='changes', error=None):
        given, self.prepared = self._given(answers), None
        full = setup.checked(self.finder.both(given), self.finder.old, self.finder)
        self.prepared = made = setup.prepare(full, self.finder.log, self.finder.old)
        self._show(answers=given, screen=screen, error=error, terminal=None, plan={
            'id': made.id, 'same': made.same, 'download': made.new_window, 'rows': [{name: row[name] for name in ('group', 'path', 'what', 'text')} for row in made.rows]})

    def ask(self, finder):
        first, self.finder = self.server is None, finder
        if first:
            self._listen()
            saved, unread = finder.saved(), setup.unread(finder.old)
            self._show(answers={**saved, 'devices': []} if unread else saved or NEW, again=bool(saved), unread=bool(unread), error={'code': 'no_list', 'text': unread} if unread else None)
        self._show(saved=finder.saved())  # Another setup can have finished meanwhile.
        self._look()
        if first and saved:
            self._show(missing=[_left(one) for one in setup.missing(finder.old, finder.log)])
        if not first or self.state['again']:
            try:
                self._plan(self.state['answers'], 'again' if first else 'changes', self.state['error'])
            except store.Refused as refused:
                self._show(screen='again' if self.state['again'] else 'extras', terminal=None, plan=None, error=_error(self._anyway(refused)))
        elif self.state['tailscale']['is'] == 'on':
            self._show(screen='projects')
        if first:
            self._open()
        while True:
            click = self._next()
            do = click and click['do']
            try:
                if do == 'answer':
                    self._propose(click['answers'], click['screen'])
                elif do == 'plan':
                    finder.chosen = click['answers']['devices']
                    self._plan(click['answers'])
                elif do == 'look':
                    self._look()
                elif do == 'folders':
                    self._reply(result=json.dumps(_clean(self.finder.folders(click['path'] or os.path.expanduser('~')))).encode())
                elif do == 'signin' and MAC:
                    services.run('/usr/bin/open', '-a', 'Tailscale')
                elif do == 'keep' and self.prepared and self.prepared.same:
                    self._show(screen='install' if self.state['missing'] else 'over')
                    return None
                elif do == 'make' and self.prepared and click['plan'] == self.prepared.id:
                    finder.chosen = self.state['answers']['devices']  # Also after a `back`.
                    self._to_terminal(self.prepared, 'yes' if phone._no_password() else 'password')
                    return self.prepared.answers, self.prepared
                elif do:
                    raise _refuse('not_now' if do == 'signin' else 'plan_changed')
            except store.Refused as refused:
                self._reply(self._anyway(refused, click.get('answers')))

    def _anyway(self, refused, answers=None):
        """The finder's, and the page holds what the person chose: neither a reload nor an older list of changes lets in again who was to go."""
        told = self.finder.anyway(refused)
        if self.finder.chosen is not None:
            self.prepared = None
            self._show(saved=self.finder.saved(), answers={**(answers or self.state['answers']), 'devices': self.finder.chosen})
        return told

    # The yes

    def _to_terminal(self, prepared, waits):
        lines = _clean(['A file changed meanwhile.'] * (waits == 'changed') + prepared.choices)
        with self.lock:
            self.withdrawn = False
            self._put(screen='password', error=None, terminal={'waits': waits, 'lines': lines})
            self._answer()

    def agree(self, prepared, again=False):
        """True only after the owner's yes in the terminal for exactly this plan, and only when the page did not withdraw it meanwhile."""
        if again:
            self._to_terminal(prepared, 'changed')
        yes, error = False, None
        try:
            yes = not self.withdrawn and setup.confirm(prepared, again, self)
        except KeyboardInterrupt:
            print()
        except store.Refused as refused:
            error = refused
        self.finder.chosen = self.finder.kept = None if self.withdrawn else self.finder.chosen  # `back` took the yes back, and with it who was to go. Only this thread changes it, so nothing turns halfway.
        error = error and _error(self._anyway(error))
        with self.lock:  # Here `back` either came first, or comes too late.
            if yes is True and not self.withdrawn:
                self._put(screen='install', terminal=None)
                return True
            self._put(error=None if self.withdrawn and (error or {}).get('code') not in ('taken_off', 'still_in') else error)
        print(self.finder.kept_in('There was no yes, so these changes are not made.'), flush=True)
        self.finder.chosen = None  # What stops setup later is no yes to it.
        return False

    def lanes(self, names, unknown=''):
        """The terminal asks about lanes that end with the window, or with None no more. A `back` meanwhile keeps what it shows.
        `unknown` is why bld could not find out which lanes run, or not all of them."""
        with self.lock:
            if names is not None:
                self.before, waits = self.state['terminal'], {'waits': 'lanes', 'lines': _clean(names), **({'unknown': unknown} if unknown else {})}
                self._put(terminal=self.state['terminal'] if self.withdrawn else waits)
            elif (self.state['terminal'] or {}).get('waits') == 'lanes':
                self._put(terminal=self.before)

    # After the yes

    def job(self, id, state, note=None):
        self._show(jobs=[{'id': id, 'is': state, 'note': note} if one['id'] == id else one for one in self.state['jobs']])
        self._wait(0)

    def trouble(self, refused, retry=False):
        """Shows what went wrong. With `retry` it waits for the person: True to try again."""
        text, _, lines = str(refused).partition('\n')
        text = re.sub(r'un this again\.\Z', f'un again: {setup._command()} setup', text)  # The page is over then, so nothing on it is `this`.
        self._show(ended=not retry, trouble={'text': f'{self.finder.told} '.lstrip() * retry + getattr(refused, 'failed', text), 'lines': getattr(refused, 'lines', lines.split('\n') if lines else []), 'command': None})
        if not retry:
            return False
        print('The download failed. The page says why, and can try again.', flush=True)
        if self._until('retry', 'finish') == 'retry':
            self._show(trouble=None)
            self._reply()
            return True
        self._show(screen='over')
        return False

    def _until(self, *wanted):
        """The first of these clicks. Any other one does not go here."""
        while True:
            click = self._next()
            if click and click['do'] in wanted:
                return click['do']
            self._reply(_refuse('not_now'))

    def after(self, answers, log, results):
        if results.get(telemetry.GROUP):
            self._show(telemetryNote=telemetry.RETRY_OFF if results[telemetry.GROUP] == telemetry.RETRY_OFF else telemetry.RETRY)
        failed = [f'{group}: {problem}' for group, problem in results.items() if problem and group != telemetry.GROUP]
        if failed:
            return self._show(ended=True, trouble={'text': ' '.join(failed), 'lines': [], 'command': f'{setup._command()} setup'})
        goes_on, unfinished = not results, log.get('unfinished')
        if goes_on:  # No file is written this time.
            self._show(screen='install', jobs=[{**one, 'is': 'ok'} if one['id'] != 'address' else one for one in self.state['jobs']])
        old = [] if unfinished else self.finder.old.get('devices', [])
        new = [one for one in self.state['devices'] if one['id'] in answers['devices'] and one['id'] not in old]
        address = self._address(answers)
        crew = self._not_in(answers) if address else []
        if address and (new or unfinished or goes_on or crew):
            device = next((one for one in new if one['system'] in ('iOS', 'android')), new[0] if new else None)
            if device and self._phone(device, address) and (not {'claude', 'codex'}.intersection(answers.get('agents', ['claude'])) or self._allow()):
                self._question(answers)
            if crew:
                self._crew(answers, crew)
            self._done(answers, log)
        if address:
            self._until('finish')
        self._show(screen='over')
        print('\nSetup is done. Look again any time with: bld check' if address else
              '\nbld runs, but no private address leads to it yet. See what helps with: bld check')
        return bool(address)

    def _address(self, answers):
        """The window's private address, once it is there. On Linux the person makes it, with the command that is shown. None when they end setup here."""
        self.job('address', 'now')
        since, said = time.monotonic(), None
        while True:
            found = check.private_address(answers)
            if found['state'] == 'working':
                self._show(trouble=None)
                self.job('address', 'ok')
                return found['text']
            left = _left(found)
            left['text'] = left['text'].partition(': ')[2]  # The page's headline names it here.
            if left != said and (left['command'] or time.monotonic() - since > 60):  # On a Mac the window makes it, in its first minute.
                said = left
                print(f'\n{left["text"]}\n  {left["command"] or ""}', flush=True)
                self._show(trouble={**left, 'lines': []})
            click = self._next(3)
            if click and click['do'] == 'finish':
                return None
            self._reply(_refuse('not_now'))

    def _phone(self, device, address):
        """Bring bld to the phone. True when it goes on from there, False when the person skips the rest."""
        self._show(screen='open', phone={**self.state['phone'], 'device': device['name'], 'ios': device['system'] == 'iOS', 'address': address})
        while True:
            click = self._next(1)
            if self.state['screen'] == 'open':  # `back` can have come at any moment, also while the code was made.
                phone.take_back()
            do, code = click and click['do'], self.state['phone']['code']
            if do == 'skip':
                return False
            if do == 'code' and not MAC:
                return True
            if do == 'code' and (self.state['screen'] == 'open' or code == 'over'):
                self._code(device['name'])
            elif do:
                self._reply(_refuse('not_now'))
            elif self.state['screen'] == 'code':
                code = phone.waiting()
                with self.lock:
                    if self.state['screen'] == 'code':
                        self._put(phone={**self.state['phone'], 'code': code})
                        if code == 'paired':
                            return True

    def _code(self, name):
        self._show(screen='code', error=None, terminal={'waits': 'password', 'lines': []}, phone={**self.state['phone'], 'code': 'none'})
        self._reply()
        try:
            phone.pair_code(name, lambda: self.state['screen'] == 'code')
        except store.Refused as refused:
            print(store.shown(str(refused)), flush=True)
            return self._show(screen='open', terminal=None, error=_error(refused))
        with self.lock:
            shown = self.state['screen'] == 'code'  # And not `back` meanwhile.
            self._put(terminal={'waits': 'code', 'lines': []} if shown else None, phone={**self.state['phone'], 'code': 'shown' if shown else 'none'})

    def _allow(self):
        self._show(screen='allow', error=None, terminal={'waits': 'answers', 'lines': []})
        store.stopped = 'bld is set up, and your phone may open it. To let it answer Claude Code and local Codex permissions, run: bld answers on'
        self._reply()
        try:
            allowed, error = questions.allow_answers(), None
        except store.Refused as refused:
            allowed, error = False, _error(refused)
        self._show(terminal=None, error=error)
        store.stopped = 'bld is set up.' + ('' if allowed else ' To let your phone answer Claude Code and local Codex permissions, run: bld answers on')
        return allowed

    def _question(self, answers):
        """Start one lane with a fixed task. Claude Code asks its question through bld."""
        self._show(screen='question', lane=lanes.first_state(answers))
        started = False
        while True:
            click = self._next(1)
            if click and click['do'] == 'skip':
                return
            if click and not started:
                started = True
                self._show(lane={**self.state['lane'], 'is': 'starting'})
                self._reply()
                self._show(lane=lanes.first(answers))
            elif click:
                self._reply(_refuse('not_now'))
            elif started and 'claude' in answers['agents']:
                self._show(lane=lanes.first_state(answers))

    def _not_in(self, answers):
        """The ssh names of the fleet's computers that have not joined yet."""
        joined = {one['name'] for one in computers.known() if one['state'] not in ('waiting', 'wrong')}
        return [one['ssh'] for one in answers.get('fleet', []) if one['ssh'] not in joined]

    def _crew(self, answers, names):
        """The other computers come in one after the other: each gets one line, which the person runs there. The next one's turn comes when it is in, or later."""
        self._show(terminal=None, error=None, crew=[{'name': one['ssh'], 'is': 'waiting' if one['ssh'] in names else 'in', 'line': None} for one in answers['fleet']])
        came = False
        for name in names:
            came = self._bring(name) or came
        while came:  # The page shows who is in, until the person goes on.
            click = self._next()
            if click and click['do'] == 'skip':
                return
            self._reply(_refuse('not_now'))

    def _bring(self, name):
        """True when this computer is in, False for later. Only its row has a line, or is over."""
        def row(state, line=None, error=None):
            self._show(screen='crew', error=error, crew=[{'name': name, 'is': state, 'line': line} if one['name'] == name else one for one in self.state['crew']])
            return True

        def invite():
            nonlocal until
            try:
                made = computers.invite(name)
                until = made['until']
                row('waiting', made['line'])
            except store.Refused as refused:
                row('over', error=_error(refused))

        def ask():
            try:
                if computers.finish(name):
                    return row('in')
                return time.time() > until and row('over')
            except store.Refused as refused:
                return row('over', error=_error(refused))
        until = 0
        # Another computer answered under this name. A new line wipes that warning, so the person sees it first and asks for the line.
        wrong = any(one['name'] == name and one['state'] == 'wrong' for one in computers.known()) and computers.trouble(name)
        if wrong:
            row('over', error=_error(store.Refused('wrong_computer', wrong)))
        else:
            invite()
        while True:
            state = next(one['is'] for one in self.state['crew'] if one['name'] == name)
            if state == 'in':
                return True
            click = self._next(4, ask if state == 'waiting' else None)
            if click and click['do'] == 'skip':
                row('waiting')
                return False
            if click and click['do'] == 'line' and click['computer'] == name:
                invite()
            elif click:
                self._reply(_refuse('not_now'))

    def _done(self, answers, log):
        start = None
        if len(answers['projects']) > 1:
            folder = answers['projects'][1]['folder']
            agent = [] if 'claude' in answers['agents'] else ['--agent', lanes._first_of(answers)[1]]
            start = ' '.join(map(shlex.quote, ['bld', 'start', os.path.basename(folder), *agent, folder]))
        self._show(screen='done', terminal=None, commands={**self.state['commands'], 'start': start})
        self._reply()
        order = 'broken', 'missing', 'old', 'off', 'note'
        found = [one for one in check.everything(answers, log, setup._own_code()) if one['state'] in order]
        self._show(left=[_left(one) for one in sorted(found, key=lambda one: order.index(one['state']))])

    def close(self):
        """Tell the page first, for two seconds at most, and only then free the port."""
        if self.server is None:
            return
        try:
            with self.lock:
                if self.state['screen'] != 'over':
                    self._put(ended=True)
                self.key, live = None, self.secret is not None
                self._answer()
            if live:
                self.told.wait(2)
        finally:
            with self.lock:
                self.secret = self.proof = None
            self.server.shutdown()
            self.server.server_close()
            self.woken.close()
            self.wake.close()
