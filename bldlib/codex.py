"""Codex has a start, never a messaging session."""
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
    saved = json.loads(sys.argv[1])
    if installation(saved['program'], saved['home']) != saved:
        sys.exit('Codex changed. Run bld setup again.')
    os.environ['CODEX_HOME'] = saved['home']
    os.execv(saved['real'], [saved['program'], '--no-daemon'])


from bldlib import procs, store, tokens


def command(saved):
    if not isinstance(saved, dict) or installation(saved.get('program'), saved.get('home', '')) != saved:
        raise store.Refused('no_agent', 'Codex is missing, changed or not set up. Choose it in bld setup.')
    return [sys.executable, '-I', '-S', os.path.abspath(__file__), json.dumps(saved)]


def running(db, lane):
    start = db.execute('SELECT * FROM starts WHERE lane = ?', (lane,)).fetchone()
    if start and procs.alive(start['pid'], start['started']):
        return start


def launched(pid):
    file = procs.program(pid)
    return file and file not in (os.path.realpath('/bin/sh'), os.path.realpath(sys.executable))


def exclude(db, parents=None, pid=None):
    for row in db.execute("""SELECT pid, started FROM starts JOIN lanes ON lane = lanes.id WHERE provider = 'codex'
                            UNION SELECT pid, started FROM sessions JOIN lanes ON lane = lanes.id WHERE provider = 'codex' AND state != 'ended'"""):
        if parents is None:
            parents = [pid, *procs.ancestors(pid)]
        if row['pid'] in parents and procs.alive(row['pid'], row['started']):
            raise store.Refused('codex', 'Codex and the programs it starts cannot use lane messages or questions.')


def _files(pid):
    if procs.MAC:
        result = subprocess.run(['/usr/sbin/lsof', '-nP', '-a', '-p', str(pid), '-F0ftiln'], capture_output=True, timeout=1, check=True)
        for group in result.stdout.split(b'\0\n'):
            fields = {part[:1]: part[1:] for part in group.split(b'\0') if part}
            if fields.get(b't') == b'REG' and fields.get(b'l', b' ').strip() and b'i' in fields:
                yield os.fsdecode(fields.get(b'n', b'')), int(fields[b'i'])
    else:
        for fd in os.listdir(f'/proc/{pid}/fd'):
            path = f'/proc/{pid}/fd/{fd}'
            try:
                name = os.readlink(path)
                if name.endswith('.lock'):
                    with open(f'/proc/{pid}/fdinfo/{fd}', 'rb') as info:
                        if any(line.startswith(b'lock:') for line in info):
                            yield name, os.stat(path).st_ino
            except FileNotFoundError:
                continue


def _native(pid):
    if os.path.basename(procs.program(pid) or '') not in ('node', 'nodejs'):
        return pid
    rows = subprocess.check_output(['/bin/ps', '-A', '-o', 'pid=', '-o', 'ppid='], timeout=1).splitlines()
    child, = [int(one) for one, parent in map(bytes.split, rows) if int(parent) == pid
              and re.fullmatch('codex(-.+)?', os.path.basename(procs.program(int(one)) or ''))]
    if procs.parent(child) != pid:
        raise ValueError
    return child


def _locks(pid, home):
    from bldlib.lanes import SESSION
    held = set()
    for path, inode in _files(pid):
        chat = os.path.basename(path)[:-5]
        if path.startswith(home + '/') and path.endswith('.lock') and SESSION.fullmatch(chat):
            info = os.lstat(path)
            if info.st_ino == inode and stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and os.path.realpath(path) == path:
                held.add(chat)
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
                source = first.get('payload', {}).get('source')
            except (ValueError, AttributeError, RecursionError):
                return
            if first.get('type') == 'session_meta' and isinstance(source, dict) and 'subagent' in source:
                continue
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


def _read(pid, home, index):
    native = _native(pid)
    born = procs.born(native)
    match = _latest(index, _locks(native, home))
    if match:
        _, chat, path, info = match
        with os.fdopen(tokens._open(path), 'rb') as file:
            now = os.fstat(file.fileno())
            if os.path.samestat(info, now) and now.st_nlink == 1 and procs.alive(native, born) and (native == pid or procs.parent(native) == pid):
                return chat, _state(file), now.st_mtime


def discover(starts, views, end):
    from bldlib.lanes import _setup
    saved, index = _setup('codex'), None
    home = saved.get('home') if isinstance(saved, dict) else None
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
            match = index and time.monotonic() < end and _read(pid, home, index)
            if match and procs.alive(pid, started) and time.monotonic() < end:
                views[lane] = pid, *match
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
