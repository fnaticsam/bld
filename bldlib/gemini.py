"""Local Gemini lanes use their recorded start and current chat, without registering a Claude session."""
import contextlib
import datetime
import fcntl
import json
import os
import re
import signal
import sqlite3
import stat
import sys
import time
import urllib.parse

if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from bldlib import codex, lanes, procs, store, tokens

STATES = {'SessionStart': 'idle', 'SessionEnd': 'unknown', 'BeforeAgent': 'working',
          'AfterAgent': 'idle', 'Notification': 'waiting', 'AfterTool': 'working'}
FRESH = 120


def _header(fields):
    if any(sum(name == key for name, _ in fields) > 1 for key in ('sessionId', 'kind')):
        raise ValueError
    return dict(fields)


def _cancelled(path):
    """Gemini calls no hook when the person presses Escape. Its chat then ends with this record."""
    with os.fdopen(tokens._open(path), 'rb') as file:
        file.seek(max(0, os.fstat(file.fileno()).st_size - 65536))
        for line in reversed(file.read().splitlines()):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and not any(name.startswith('$') for name in row):
                return row.get('type') == 'info' and row.get('content') == 'Request cancelled.'
    return False


@contextlib.contextmanager
def _open_chat(home, session, path):
    root = os.path.join(home, '.gemini', 'tmp') + '/'
    if not (isinstance(session, str) and lanes.SESSION.fullmatch(session) and isinstance(path, str)
            and os.path.isabs(root) and path.startswith(root) and os.path.normpath(path) == path):
        raise ValueError
    project, chats, name = path[len(root):].split('/')
    if not project or chats != 'chats' or not name.endswith('.jsonl'):
        raise ValueError
    with os.fdopen(tokens._open(path), 'rb') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError
        line = file.readline(65536)
        if not line.endswith(b'\n'):
            raise ValueError
        record = json.loads(line.decode('utf-8'), object_pairs_hook=_header)
        if not isinstance(record, dict) or record.get('sessionId') != session or record.get('kind', 'main') != 'main':
            raise ValueError
        yield file, info


def _chat(home, session, path):
    with _open_chat(home, session, path) as (_, info):
        return codex._stamp(info)


def _cache(lane):
    if not lanes.NAME.fullmatch(lane):
        raise ValueError
    return os.path.join(os.path.realpath(store.home()), 'gemini', lane)


def _read(file):
    try:
        return json.loads(file.read(32768))
    except ValueError:
        return {}


def observe(start, event, home):
    path = _cache(start['lane'])
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    store.private(os.path.dirname(path), 'folder')
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'r+b') as file:
        store.private(path, 'file')
        fcntl.flock(fd, fcntl.LOCK_EX)
        before = _read(file)
        now = time.time()
        try:
            when = datetime.datetime.fromisoformat(event['timestamp'].replace('Z', '+00:00')).timestamp()
        except (KeyError, AttributeError, ValueError, OverflowError):
            event, when = {}, now
        if before.get('start') == list(start) and before.get('when', 0) > when:
            return
        # Keep the time even for /clear or a missing file. A slower prior hook
        # must not bring the previous chat back.
        item = dict(start=list(start), when=min(when, now))
        file.seek(0)
        file.truncate()
        kind = event.get('hook_event_name')
        if (kind in STATES and kind != 'SessionEnd' and -1 <= now - when <= FRESH and
                (kind != 'Notification' or event.get('notification_type') == 'ToolPermission')):
            session, chat = event.get('session_id'), event.get('transcript_path')
            with contextlib.suppress(OSError, ValueError, RecursionError):
                _chat(home, session, chat)
                item.update(session_id=session, chat_file=chat, state=STATES[kind])
        file.write(json.dumps(item).encode())
        return item.get('session_id')


def view(db, lane):
    try:
        start = codex.running(db, lane)
    except OSError:
        return 'unknown', {}, None
    if not start:
        return 'offline', {}, None
    process = {'pid': start['pid']}
    try:
        with os.fdopen(tokens._open(_cache(lane)), 'rb') as file:
            item = _read(file)
        if item['start'] != list(start):
            raise ValueError
        chat, session, state = item['chat_file'], item['session_id'], item['state']
        _chat(lanes._setup('gemini')['home'], session, chat)
        if state not in STATES.values():
            raise ValueError
        if state in ('working', 'waiting') and _cancelled(chat):
            state = 'idle'
        if not procs.alive(start['pid'], start['started']):
            return 'offline', {}, None
        return state, dict(process, chat_file=chat, session_id=session), item['when']
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return 'unknown', process, None


def read(db, lane, thread, piece):
    def current():
        row = db.execute('SELECT provider, port FROM lanes WHERE id = ?', (lane,)).fetchone()
        if not row or lanes.agent_of(row) != 'gemini':
            raise ValueError
        state, process, _ = view(db, lane)
        if process.get('session_id') != thread:
            raise ValueError
        return state, process, lanes._setup('gemini')['home']

    try:
        state, process, home = current()
        path = process['chat_file']
        with _open_chat(home, thread, path) as (file, info):
            identity = f'{thread}:{process["pid"]}:{info.st_dev}:{info.st_ino}'
            answer = piece(file, dict(identity=identity, busy=state == 'working'))
            _, now, root = current()
            if now != process or root != home or _chat(root, thread, path) != codex._stamp(info):
                raise ValueError
            return answer
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {'state': 'missing'}


def _instance(pid, saved):
    program = procs.program(pid)
    if program == saved['real']:
        return True
    return (os.path.basename(program or '') in ('node', 'nodejs') and
            saved['real'] in (procs.arguments(pid) or [])[1:])


def _deliver(book, start, event, session):
    from bldlib import messages
    session = dict(start, id='gemini:' + session)
    if not messages._unread(book, session['lane'], session['id']):
        return
    kind = event['hook_event_name']
    if kind == 'AfterAgent' and _cancelled(event['transcript_path']):
        return
    with store.notebook() as db:
        text = messages.take(db, session, 'hook', gemini=True)
    if not text or not procs.alive(start['pid'], start['started']):
        return
    output = ({'hookSpecificOutput': {'hookEventName': kind, 'additionalContext': text}}
              if kind == 'BeforeAgent' else {'decision': 'deny', 'reason': text})
    print(json.dumps(output), flush=True)
    messages.arrived()


def _hook():
    os.environ['BLD_HOME'] = sys.argv[1]
    store.private(store.home(), 'folder')
    book = os.path.join(store.home(), 'notebook.sqlite3')
    store.private(book, 'file')
    with contextlib.closing(sqlite3.connect('file:' + urllib.parse.quote(book) + '?mode=ro', uri=True, timeout=0.1)) as db:
        db.row_factory = sqlite3.Row
        _watch(db)


def _watch(db):
    rows = db.execute("""SELECT lane, pid, started FROM starts JOIN lanes ON lane = lanes.id
                         WHERE provider = 'codex' AND port = -1""").fetchall()
    if not rows:
        return
    saved = lanes._setup('gemini')
    if not saved:
        return
    # The hook command runs in a shell. Gemini can relaunch itself under Node.
    pid = os.getppid()
    if not _instance(pid, saved):
        pid = procs.parent(pid)
    while pid and _instance(pid, saved):
        matches = [row for row in rows if row['pid'] == pid and procs.alive(pid, row['started'])]
        if matches:
            start, = matches
            try:
                event = json.loads(sys.stdin.buffer.read(8 * 1024 * 1024))
            except (ValueError, RecursionError):
                event = {}
            if not isinstance(event, dict) or event.get('session_id') != os.environ.get('GEMINI_SESSION_ID'):
                event = {}
            if procs.alive(pid, start['started']):
                session = observe(start, event, saved['home'])
                # The old observer command discarded stdout. Never let it claim a message.
                if session and sys.argv[2:] == ['--messages'] and event['hook_event_name'] in ('BeforeAgent', 'AfterAgent'):
                    _deliver(db, start, event, session)
            return
        if any(row['pid'] == pid for row in rows):
            return
        pid = procs.parent(pid)


if __name__ == '__main__':
    with contextlib.suppress(Exception):
        signal.signal(signal.SIGALRM, lambda *_: os._exit(0))
        signal.setitimer(signal.ITIMER_REAL, 1)
        _hook()
