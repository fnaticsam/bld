"""Write this computer's private telemetry summary."""
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import secrets
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bldlib import repos, store

SCRATCH = re.compile(r'\.new-[0-9a-f]{24}')
PARTS = ['usage', 'code', 'changes', 'machines']
SUMMARY_LIMIT = 256 * 1024
STATE_LIMIT = 32 * 1024 * 1024
ANSWERS_LIMIT = 1 << 20
PLAIN = os.O_NOFOLLOW | os.O_NONBLOCK
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | PLAIN


def folder():
    return os.path.join(store.home(), 'telemetry')


def _read(name, limit, directory=None):
    with os.fdopen(os.open(name, os.O_RDONLY | PLAIN, dir_fd=directory), 'rb') as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError
        data = file.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        return data


def _json(name, limit, directory=None):
    try:
        value = json.loads(_read(name, limit, directory))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _places():
    settings = _json(os.path.join(store.home(), 'project/.ultimate/settings.json'), SUMMARY_LIMIT)
    cockpit = settings.get('cockpit')
    places = cockpit.get('places') if isinstance(cockpit, dict) else None
    result = {}
    if isinstance(places, list):
        for row in places:
            if not isinstance(row, dict):
                continue
            key, path = row.get('id'), row.get('repo')
            if (isinstance(key, str) and repos.ID.fullmatch(key) and isinstance(path, str)
                    and '\0' not in path and os.path.isabs(path) and key not in result):
                with contextlib.suppress(OSError, ValueError, RecursionError):
                    result[key] = os.path.realpath(path)
    return list(result.items())


def _zone():
    local = ''
    with contextlib.suppress(OSError):
        local = os.path.realpath('/etc/localtime').partition('/zoneinfo/')[2]
    override = os.environ.get('TZ', '').removeprefix(':')
    if override.startswith('/'):
        override = override.partition('/zoneinfo/')[2]
    for name in (override, local):
        try:
            if name and '..' not in name.split('/'):
                return name, ZoneInfo(name)
        except (OSError, ValueError, ZoneInfoNotFoundError):
            pass
    return 'UTC', dt.timezone.utc


def _iso(now):
    return now.astimezone(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _host():
    with contextlib.suppress(OSError):
        name = socket.gethostname().split('.', 1)[0]
        if repos.ID.fullmatch(name):
            return name
    return 'this-computer'


def _pct(used, total):
    return round(100 * used / total) if 0 <= used <= total and total else None


def _memory():
    if sys.platform.startswith('linux'):
        info = _read('/proc/meminfo', 16384)
        total = int(re.search(rb'^MemTotal:\s+(\d+)', info, re.M)[1])
        available = int(re.search(rb'^MemAvailable:\s+(\d+)', info, re.M)[1])
        return _pct(total - available, total)
    if sys.platform == 'darwin':
        def output(*args):
            return subprocess.check_output(args, timeout=1, stderr=subprocess.DEVNULL,
                                           env={'LC_ALL': 'C'}, stdin=subprocess.DEVNULL)
        info = output('/usr/bin/vm_stat')
        page = int(re.search(rb'page size of (\d+) bytes', info)[1])
        pages = sum(int(re.search(rb'^' + name + rb':\s+(\d+)', info, re.M)[1])
                    for name in (b'Pages active', b'Pages wired down', b'Pages occupied by compressor'))
        return _pct(pages * page, int(output('/usr/sbin/sysctl', '-n', 'hw.memsize')))
    return None


def machine(now):
    memory = disk = None
    with contextlib.suppress(OSError, subprocess.SubprocessError, TypeError, ValueError):
        memory = _memory()
    with contextlib.suppress(OSError):
        disk_info = os.statvfs(os.path.expanduser('~'))
        disk = _pct(disk_info.f_blocks - disk_info.f_bfree, disk_info.f_blocks)
    return {'id': _host(), 'state': 'ok', 'availability': 'healthy', 'observedAt': _iso(now),
            'cpuPct': None, 'memoryUsedPct': memory, 'diskUsedPct': disk, 'cpu24h': None}


class Disabled(Exception):
    pass


class OutOfTime(BaseException):
    pass


def _alarm(*_):
    raise OutOfTime


@contextlib.contextmanager
def _time_limit():
    # The job runs on the main thread. Leave an enclosing caller's timer alone.
    if threading.current_thread() is not threading.main_thread() or any(signal.getitimer(signal.ITIMER_REAL)):
        yield
        return
    handler = signal.signal(signal.SIGALRM, _alarm)
    try:
        signal.setitimer(signal.ITIMER_REAL, 60)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)


def _active(path, directory):
    linked = os.stat(path, follow_symlinks=False)
    opened = os.fstat(directory)
    if (linked.st_dev, linked.st_ino) != (opened.st_dev, opened.st_ino):
        raise Disabled
    try:
        os.stat('off', dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise Disabled


@contextlib.contextmanager
def _agreed():
    """Hold the saved yes for one write. A command that takes it back holds bld's folder too, so it comes before or after."""
    home = os.open(store.home(), DIRECTORY)
    try:
        try:
            fcntl.flock(home, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Disabled from None  # The next run counts what this one leaves out.
        if _json('settings.json', ANSWERS_LIMIT, home).get('telemetry') is not True:
            raise Disabled
        yield
    finally:
        os.close(home)


def _tidy(directory):
    """Remove what a run that was killed left half written. The lock is held, so no other run is writing."""
    with os.scandir(directory) as entries:
        left = [entry.name for entry in entries if SCRATCH.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)]
    for name in left:
        os.unlink(name, dir_fd=directory)


def _encode(value):
    return json.dumps(value, separators=(',', ':'), allow_nan=False).encode('ascii') + b'\n'


def _save(path, directory, name, data):
    scratch = '.new-' + secrets.token_hex(12)
    with _agreed():
        _active(path, directory)
        fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | PLAIN, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb') as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            _active(path, directory)
            os.replace(scratch, name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(scratch, dir_fd=directory)


def _missing(reason):
    return {'state': 'missing', 'reason': reason}


def _last(previous, part, now, zone):
    saved = previous.get(part)
    if isinstance(saved, dict) and saved.get('state') == 'ok' and {'observedAt', 'data'} <= saved.keys():
        with contextlib.suppress(TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            observed = dt.datetime.fromisoformat(saved['observedAt'].replace('Z', '+00:00'))
            if not dt.timedelta() <= now - observed < dt.timedelta(days=1):
                return _missing('unreadable')
            # Local days can be longer than 24 hours. Drop a section before its first day expires.
            if part in ('code', 'changes', 'usage'):
                days, keep = (7, 8) if part == 'usage' else (35, 35)
                first = observed.astimezone(zone).date() - dt.timedelta(days=days - 1)
                if dt.datetime.combine(first, dt.time(), zone).timestamp() <= now.timestamp() - keep * 86400:
                    return _missing('unreadable')
            _encode(saved)
            return saved
    return _missing('unreadable')


def _fit(summary, previous, errors):
    for part in sorted(PARTS, key=lambda part: len(_encode(summary[part])), reverse=True):
        data = _encode(summary)
        if len(data) <= SUMMARY_LIMIT:
            return data
        errors[part] = 'size'
        old = previous.get(part, _missing('unreadable'))
        summary[part] = old if len(_encode(old)) < len(_encode(summary[part])) else _missing('unreadable')
    data = _encode(summary)
    if len(data) <= SUMMARY_LIMIT:
        return data
    for part in PARTS:
        if part in errors:
            summary[part] = _missing('unreadable')
    return _encode(summary)


def _collect(path, directory, stop):
    from bldlib import tokens

    now = dt.datetime.now(dt.timezone.utc)
    name, zone = _zone()
    # Commit expiry before opening any source. Even an alarm can interrupt a scan.
    previous = _json('summary.json', SUMMARY_LIMIT, directory)
    if previous:
        if previous.get('timeZone', name) != name:
            previous['usage'] = previous['code'] = previous['changes'] = None
        kept = {part: _last(previous, part, now, zone) for part in PARTS}
        if any(previous.get(part) != kept[part] for part in PARTS):
            previous.update(kept)
            _save(path, directory, 'summary.json', _encode(previous))
    states = {}
    for filename, module in (('tokens.json', tokens), ('repos.json', repos)):
        state = _json(filename, STATE_LIMIT, directory)
        try:
            changed = module.expire(state, now)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            state, changed = {}, True
        if changed:
            _save(path, directory, filename, _encode(state))
        states[filename] = state

    places = _places()
    projects = [(key if i < 40 else 'other', repo) for i, (key, repo) in enumerate(places)]
    summary = {'schemaVersion': 1, 'source': 'bld', 'timeZone': name, 'parts': PARTS, 'progress': None}
    errors, progress, pending = {}, [], {}

    def record(part, make):
        try:
            section = {'state': 'ok', 'observedAt': _iso(now), 'data': make()}
            _encode(section)
            summary[part] = section
        except Exception:
            errors[part] = 'unreadable'
            summary[part] = previous.get(part, _missing('unreadable'))

    def scan(filename, read, parts):
        try:
            _active(path, directory)
            state, done = read(states.pop(filename))
            data = _encode(state)
            if len(data) > STATE_LIMIT:
                raise ValueError
        except Disabled:
            raise
        except Exception:
            _active(path, directory)
            for part in parts:
                errors[part] = 'unreadable'
                summary[part] = previous.get(part, _missing('unreadable'))
            progress.append(100)
        else:
            pending[filename] = data
            progress.append(done)
            for part, make in parts.items():
                record(part, lambda: make(state))

    def stop_reading():
        if stop():
            return True
        _active(path, directory)
        return False

    record('machines', lambda: [machine(now)])
    # Give chat counting time on the same run even if a clone is slow.
    repo_until = time.monotonic() + 25
    scan('repos.json', lambda state: repos.read(
        state, places, now, zone, lambda: time.monotonic() >= repo_until or stop_reading()),
         {'code': lambda state: repos.code(state, places, now, zone),
          'changes': lambda state: repos.changes(state, places, now, zone)})
    scan('tokens.json', lambda state: tokens.read(state, projects, now, stop_reading),
         {'usage': lambda state: tokens.usage(state, projects, now, zone, _host())})

    if min(progress) < 100 and (not previous or previous.get('progress') is not None):
        summary['progress'] = {'done': sum(progress) // len(progress)}
        for part in PARTS[:-1]:
            summary[part] = _missing('first')

    data = _fit(summary, previous, errors)
    for filename, state in pending.items():
        try:
            _save(path, directory, filename, state)
        except OSError:
            _active(path, directory)
            for part in ('usage',) if filename == 'tokens.json' else ('code', 'changes'):
                errors[part] = 'write'
                if summary['progress'] is None:
                    summary[part] = previous.get(part, _missing('unreadable'))
            data = _fit(summary, previous, errors)
    _save(path, directory, 'summary.json', data)


def count(directory=None):
    start = time.monotonic()
    path = folder()
    try:
        with _time_limit(), contextlib.ExitStack() as stack:
            if directory is None:
                directory = os.open(path, DIRECTORY)
                stack.callback(os.close, directory)
            _active(path, directory)
            lock = os.open('lock', os.O_RDWR | os.O_CREAT | PLAIN, 0o600, dir_fd=directory)
            stack.callback(os.close, lock)
            if not stat.S_ISREG(os.fstat(lock).st_mode):
                return
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with contextlib.suppress(OSError):
                os.nice(10)
            _tidy(directory)
            _collect(path, directory, lambda: time.monotonic() - start >= 55)
    except (Disabled, OSError, OutOfTime):
        return
