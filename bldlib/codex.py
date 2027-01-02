"""Codex has a start, never a messaging session."""
import contextlib
import json
import os
import re
import stat
import subprocess
import sys
import time


def installation(program, home):
    if program and os.path.isabs(program) and os.access(program, os.X_OK):
        real = os.path.realpath(program)
        try:
            info = os.stat(real)
        except OSError:
            return
        if stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022:
            return dict(program=program, real=real, home=os.path.realpath(home),
                        file=[info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size])


if __name__ == '__main__':
    saved, agent = json.loads(sys.argv[1]), sys.argv[2]
    if installation(saved['program'], saved['home']) != saved:
        sys.exit(f'{agent.title()} changed. Run bld setup again.')
    if agent == 'gemini':
        os.environ['GEMINI_CLI_HOME'] = saved['home']
        os.execv(saved['real'], [saved['program']])
    os.environ['CODEX_HOME'] = saved['home']
    os.execv(saved['real'], [saved['program'], '--no-daemon'])


from bldlib import procs, store, tokens


def command(saved, agent='codex'):
    if not isinstance(saved, dict) or installation(saved.get('program'), saved.get('home', '')) != saved:
        raise store.Refused('no_agent', f'{agent.title()} is missing, changed or not set up. Choose it in bld setup.')
    return [sys.executable, '-I', '-S', os.path.abspath(__file__), json.dumps(saved), agent]


def running(db, lane):
    start = db.execute('SELECT * FROM starts WHERE lane = ?', (lane,)).fetchone()
    if start and procs.alive(start['pid'], start['started']):
        return start


def launched(pid):
    file = procs.program(pid)
    return file and file not in (os.path.realpath('/bin/sh'), os.path.realpath(sys.executable))


def exclude(db, parents=None, pid=None, sending=False):
    sender = None
    for row in db.execute("""SELECT lane, pid, started, port, 1 AS launched FROM starts JOIN lanes ON lane = lanes.id WHERE provider = 'codex'
                            UNION SELECT lane, pid, started, port, 0 FROM sessions JOIN lanes ON lane = lanes.id WHERE provider = 'codex' AND state != 'ended'"""):
        if parents is None:
            parents = [pid, *procs.ancestors(pid)]
        if row['pid'] in parents and procs.alive(row['pid'], row['started']):
            agent = 'gemini' if row['port'] == -1 else 'codex'
            if agent == 'gemini':
                from bldlib import gemini, lanes
                if sending and row['launched'] and sender is None and (saved := lanes._setup(agent)) and gemini._instance(row['pid'], saved):
                    sender = dict(row, id=None)
                    continue
                raise store.Refused(agent, 'Gemini can only send and reply. Answer questions and permissions in Gemini itself.')
            raise store.Refused(agent, 'Codex and the programs it starts cannot use lane messages or questions.')
    return sender


def _files(pid):
    if procs.MAC:
        result = subprocess.run(['/usr/sbin/lsof', '-nP', '-a', '-p', str(pid), '-F0ftin'], capture_output=True, timeout=1, check=True)
        for group in result.stdout.split(b'\0\n'):
            fields = {part[:1]: part[1:] for part in group.split(b'\0') if part}
            if fields.get(b't') == b'REG' and b'i' in fields:
                yield os.fsdecode(fields.get(b'n', b'')), int(fields[b'i'])
    else:
        for fd in os.listdir(f'/proc/{pid}/fd'):
            path = f'/proc/{pid}/fd/{fd}'
            try:
                name = os.readlink(path)
                if name.endswith('.lock'):
                    with open(f'/proc/{pid}/fdinfo/{fd}', 'rb') as info:
                        if any(line.startswith(b'lock:') and b'->' not in line and b'WRITE' in line.split() for line in info):
                            held = os.stat(path)
                            if held.st_dev == os.lstat(name).st_dev:
                                yield name, held.st_ino
            except FileNotFoundError:
                continue


def _native(pid):
    program = os.path.basename(procs.program(pid) or '')
    if re.fullmatch('codex(-.+)?', program):
        return pid
    if program not in ('node', 'nodejs'):
        raise ValueError
    rows = subprocess.check_output(['/bin/ps', '-A', '-o', 'pid=', '-o', 'ppid='], timeout=1).splitlines()
    child, = [int(one) for one, parent in map(bytes.split, rows) if int(parent) == pid
              and re.fullmatch('codex(-.+)?', os.path.basename(procs.program(int(one)) or ''))]
    if procs.parent(child) != pid:
        raise ValueError
    return child


def _locks(pid, home):
    from bldlib.lanes import SESSION
    held = {}
    for path, inode in _files(pid):
        chat = os.path.basename(path)[:-5]
        if path.startswith(home + '/') and path.endswith('.lock') and SESSION.fullmatch(chat):
            info = os.lstat(path)
            if chat in held or info.st_ino != inode or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or os.path.realpath(path) != path:
                raise ValueError
            with os.fdopen(tokens._open(path), 'rb') as lock:
                if not os.path.samestat(info, os.fstat(lock.fileno())):
                    raise ValueError
            held[chat] = (path, info.st_dev, inode)
    return held


def _index(home, end):
    pending, left, found = [(home + '/sessions', 3)], tokens.ENTRIES, {}
    while pending:
        folder, depth = pending.pop()
        fd = tokens._open(folder, True)
        try:
            with os.scandir(fd) as entries:
                for entry in entries:
                    left -= 1
                    if left < 0 or time.monotonic() >= end:
                        return {}
                    path = folder + '/' + entry.name
                    if depth and entry.name.isdigit() and entry.is_dir(follow_symlinks=False):
                        pending.append((path, depth - 1))
                    elif entry.name.startswith('rollout-') and entry.name.endswith('.jsonl'):
                        chat = entry.name[-42:-6]
                        if entry.name.endswith('-' + chat + '.jsonl'):
                            found[chat] = None if chat in found else path
        finally:
            os.close(fd)
    return found


def _latest(index, held):
    found = {}
    for chat in held:
        if not (path := index.get(chat)):
            return
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return
        with os.fdopen(tokens._open(path), 'rb') as file:
            if not os.path.samestat(info, os.fstat(file.fileno())):
                return
            try:
                first = json.loads(file.readline(tokens.JSON_LINE))
                payload = first.get('payload') or {}
                source = payload.get('source')
            except (ValueError, AttributeError, RecursionError):
                return
            if first.get('type') != 'session_meta' or payload.get('id', chat) != chat:
                return
            if isinstance(source, dict) and 'subagent' in source:
                continue
            if isinstance(source, dict):
                return
        found[chat] = (info.st_mtime_ns, chat, path, info)
    ordered = sorted(found.values(), reverse=True)
    if ordered and (len(ordered) == 1 or ordered[0][0] > ordered[1][0]):
        return ordered[0]


MARKERS = {'task_started': 'working', 'task_complete': 'idle', 'turn_aborted': 'idle'}


def _lines(file):
    size = os.fstat(file.fileno()).st_size
    floor, tail = max(0, size - 8 * 1024 * 1024), b''
    for stop in range(size, floor, -tokens.JSON_LINE):
        start = max(floor, stop - tokens.JSON_LINE)
        file.seek(start)
        lines = (file.read(stop - start) + tail).split(b'\n')
        yield from reversed(lines[1 if start else 0:-1])
        tail = lines[0] + (b'\n' if len(lines) > 1 else b'')


def _state(file):
    for line in _lines(file):
        if b'"event_msg"' in line and any(b'"' + key.encode() + b'"' in line for key in MARKERS):
            try:
                event = json.loads(line)
                if event.get('type') == 'event_msg' and (state := MARKERS.get(event['payload']['type'])):
                    return state
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                return 'unknown'
    return 'unknown'


def _stamp(info):
    """A chat grows while it is read, so its size and time say nothing."""
    return info.st_dev, info.st_ino, info.st_nlink


@contextlib.contextmanager
def _rollout(pid, started, home, index):
    native = _native(pid)
    born = started if native == pid else procs.born(native)
    held = _locks(native, home)
    match = _latest(index, held)
    if not match:
        raise ValueError
    _, chat, path, info = match
    with os.fdopen(tokens._open(path), 'rb') as file:
        if _stamp(os.fstat(file.fileno())) != _stamp(info):
            raise ValueError
        if native != pid and (not procs.alive(native, born) or procs.parent(native) != pid):
            raise ValueError
        if not procs.alive(pid, started):
            raise ValueError
        yield file, chat, info, (native, born, held, path, _stamp(info))


def _home():
    from bldlib.lanes import _setup
    saved = _setup('codex')
    home = saved.get('home') if isinstance(saved, dict) else None
    if isinstance(home, str) and os.path.isabs(home) and os.path.realpath(home) == home:
        return home


def _start(db, lane):
    row = db.execute('''SELECT pid, started FROM starts JOIN lanes ON lane = lanes.id WHERE lane = ? AND provider = 'codex' AND port IS NOT -1
                        AND NOT EXISTS (SELECT 1 FROM starts other WHERE other.lane != starts.lane
                                        AND other.pid = starts.pid AND other.started = starts.started)''', (lane,)).fetchone()
    if not row or not procs.alive(*row) or not launched(row['pid']):
        raise ValueError
    return tuple(row)


def read(db, lane, thread, piece):
    try:
        start, home, end = _start(db, lane), _home(), time.monotonic() + 8
        if not home:
            raise ValueError
        with _rollout(*start, home, _index(home, end)) as (file, chat, info, binding):
            if chat != thread:
                raise ValueError
            busy = {'working': True, 'idle': False}.get(_state(file))
            identity = f'{chat}:{start[0]}:{start[1]}:{info.st_dev}:{info.st_ino}'
            answer = piece(file, dict(identity=identity, busy=busy))
            with _rollout(*start, home, _index(home, end)) as (_, current, _, now):
                if current != chat or now != binding or _home() != home or _start(db, lane) != start:
                    raise ValueError
                last = os.fstat(file.fileno())
                if _stamp(last) == _stamp(info) and last.st_size >= info.st_size and time.monotonic() < end:
                    return answer
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        pass
    return {'state': 'missing'}


def discover(starts, views, end):
    try:
        home, index = _home(), None
    except (OSError, ValueError, RecursionError):
        return
    for lane, pid, started in starts:
        if time.monotonic() >= end:
            break
        try:
            if not procs.alive(pid, started) or not launched(pid):
                if time.monotonic() < end:
                    views[lane] = None
                continue
            views[lane] = pid, None, 'unknown', None
            if home and index is None:
                index = {}
                index = _index(home, end)
            if index and time.monotonic() < end:
                with _rollout(pid, started, home, index) as (file, chat, info, _):
                    state = _state(file)
                    if procs.alive(pid, started) and time.monotonic() < end:
                        views[lane] = pid, chat, state, info.st_mtime
        except (OSError, ValueError, subprocess.SubprocessError):
            continue


def permission_lane(db, event):
    """Only a hook exec'd by the native process with this chat open, including behind the Node launcher."""
    from bldlib import lanes
    parent, home = os.getppid(), _home()
    if not home or event.get('agent_id') is not None or event.get('agent_type') is not None:
        return
    found = db.execute('SELECT lane, name FROM starts JOIN lanes ON lane = lanes.id WHERE pid IN (?, ?)',
                       (parent, procs.parent(parent))).fetchall()
    if len(found) != 1:
        return
    row = found[0]
    start = _start(db, row['lane'])
    if _native(start[0]) != parent:
        return
    with _rollout(*start, home, _index(home, time.monotonic() + 2)) as (_, chat, info, binding):
        if (binding[0], chat, binding[3]) == (parent, event['session_id'], event['transcript_path']):
            return dict(lane=row['lane'], name=row['name'], pid=start[0], started=start[1], id=chat,
                        identity=(binding[:3], info.st_dev, info.st_ino))
