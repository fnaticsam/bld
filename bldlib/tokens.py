"""Read local token counts. Only hashes, place ids, times and counters survive a run."""
import hashlib
import json
import os
import stat
from datetime import datetime, timedelta, timezone

KEEP = 8 * 86400
LINE = 16 * 1024 * 1024
BUDGET = 1024 * 1024 * 1024  # `stop` ends most runs before this.
MARKS = {'claude': (b'"usage"',), 'codex': (b'"token_count"', b'"session_meta"', b'"turn_context"')}  # Other lines are passed over unread.
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def roots():
    return {'claude': os.environ.get('CLAUDE_CONFIG_DIR') or os.path.expanduser('~/.claude'),
            'codex': os.environ.get('CODEX_HOME') or os.path.expanduser('~/.codex')}


def _hash(*parts):
    return hashlib.blake2b(json.dumps(parts, separators=(',', ':')).encode(), digest_size=12).hexdigest()


def _open(path, directory=False):
    # Check every component again on opening. A folder may have changed since the walk.
    parts = os.path.abspath(path).split('/')
    parent = os.open('/', FLAGS | os.O_DIRECTORY)
    try:
        for part in parts[1:-1]:
            if part:
                child = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=parent)
                os.close(parent)
                parent = child
        return os.open(parts[-1] or '.', FLAGS | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
    finally:
        os.close(parent)


def _files(state, cutoff, stop, found):
    skipped, seen = state['skipped'], state['seen'] = {}, []
    for tool, root in roots().items():
        missed = 0
        folders = [('projects', -1)] if tool == 'claude' else [('sessions', 3), ('archived_sessions', 0)]
        pending = [(os.path.realpath(os.path.join(root, name)), depth) for name, depth in folders]  # The person may keep these behind a link of their own.
        while pending:
            if stop():
                return False
            path, depth = pending.pop()
            try:
                folder = _open(path, True)
            except FileNotFoundError:
                continue
            except OSError:
                missed += 1
                continue
            skipped.setdefault(tool, dict(files=0, lines=0))
            try:
                with os.scandir(folder) as entries:
                    for index, entry in enumerate(entries):
                        if index and index % 128 == 0 and stop():
                            return False
                        name = entry.name
                        child = os.path.join(path, name)
                        if name.endswith('.jsonl') and tool not in seen:
                            seen.append(tool)
                        try:
                            if depth and entry.is_dir(follow_symlinks=False):
                                if depth < 0 or (name.isdigit() and len(name) == (4 if depth == 3 else 2)):
                                    pending.append((child, depth - 1))
                            elif entry.is_symlink() or (depth <= 0 and name.endswith('.jsonl')):
                                info = entry.stat(follow_symlinks=False)
                                if not stat.S_ISREG(info.st_mode):
                                    missed += 1
                                elif info.st_mtime >= cutoff:
                                    found.append((info.st_mtime, child, tool, info))
                        except OSError:
                            missed += 1
            except OSError:
                missed += 1
            finally:
                os.close(folder)
        if tool in skipped:
            skipped[tool]['files'] = missed
        elif missed:
            skipped[tool] = None
    return True


def _place(cwd, places):
    if isinstance(cwd, str) and cwd.startswith('/'):
        path = os.path.normpath(cwd)
        for key, folder in places:
            if path == folder or path.startswith(folder.rstrip('/') + '/'):
                return key
    return 'other'


def _time(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError
    date = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if date.tzinfo is None:
        raise ValueError
    return date.timestamp()


def _numbers(usage, claude=False):
    def number(key):
        value = usage.get(key, 0)
        if type(value) is not int or not 0 <= value < 2 ** 63:
            raise ValueError
        return value

    inputs = number('input_tokens')
    cached = number('cache_read_input_tokens' if claude else 'cached_input_tokens')
    if claude:
        inputs += cached + number('cache_creation_input_tokens')
    return [inputs, number('output_tokens'), cached]


def _remove(state, tool, call):
    hour, project, *counts = state['calls'].pop(call)
    bucket = state['hours'][str(hour)][tool][project]
    for i, value in enumerate(counts):
        bucket[i] -= value
    return project


def _record(state, tool, call, stamp, project, counts, cutoff):
    if stamp < cutoff or stamp > cutoff + KEEP:
        return
    hour = int(stamp // 3600) * 3600
    calls = state['calls']
    if call in calls:
        # A copy cannot move a call. Claude can finish reporting it in a later run.
        if tool == 'codex':
            return
        project = _remove(state, tool, call)
    calls[call] = [hour, project, *counts]
    bucket = state['hours'].setdefault(str(hour), {}).setdefault(tool, {}).setdefault(project, [0, 0, 0])
    for i, value in enumerate(counts):
        bucket[i] += value


def _integer(text):
    # Older Python versions have no limit on the cost of reading a decimal integer.
    if len(text) > 20:
        raise ValueError
    return int(text)


def _line(state, cursor, tool, line, places, cutoff):
    event = json.loads(line.decode('utf-8'), parse_int=_integer)
    kind = event.get('type')
    if tool == 'claude':
        if kind != 'assistant' or event.get('entrypoint') == 'pi-agent':
            return
        message = event['message']
        mid = message.get('id')
        if not isinstance(mid, str) or not mid:
            return
        call = _hash(tool, mid, event.get('requestId'))
        _record(state, tool, call, _time(event['timestamp']), _place(event.get('cwd'), places),
                _numbers(message.get('usage') or {}, True), cutoff)
        return

    data = event.get('payload')
    if kind == 'session_meta' and 'session' not in cursor:
        sid = data['id']
        if not isinstance(sid, str) or not sid:
            raise ValueError
        cursor['session'] = _hash(sid)
        cursor['project'] = _place(data.get('cwd'), places)
        start = event.get('timestamp') or data.get('timestamp')
        if start:
            cursor['start'] = _time(start)
        if data.get('forked_from_id'):
            cursor['parent'] = _hash(data['forked_from_id'])
        return
    if 'session' not in cursor:
        return
    if kind == 'turn_context':
        if data.get('cwd') and (not event.get('timestamp') or _time(event['timestamp']) >= cursor.get('start', 0)):
            cursor['project'] = _place(data['cwd'], places)
        return
    if kind != 'event_msg' or data.get('type') != 'token_count' or not data.get('info'):
        return
    info = data['info']
    total = _numbers(info['total_token_usage'])
    prior = cursor.get('total', [0, 0, 0])
    if total == prior:
        return
    stamp = _time(event['timestamp'])
    rise = [a - b for a, b in zip(total, prior)]
    if min(rise) < 0:
        rise = _numbers(info['last_token_usage']) if info.get('last_token_usage') else total
    # Timestamps can tie, even across a reset and a return to the same total.
    cursor['sequence'] = cursor['sequence'] + 1 if stamp == cursor.get('stamp') else 0
    cursor['stamp'], cursor['total'] = stamp, total
    # A fork copies older events after its own header. Keep their baseline, not their cost.
    if stamp < cursor.get('start', 0):
        return
    call = _hash(cursor['session'], stamp, total, cursor['sequence'])
    _record(state, tool, call, stamp, cursor['project'], rise, cutoff)
    if 'parent' in cursor and call in state['calls']:
        state.setdefault('forks', {})[call] = _hash(cursor['parent'], stamp, total, cursor['sequence'])


def _scan(file, state, cursor, tool, places, cutoff, stop, budget):
    file.seek(cursor.get('discard', cursor['pos']))
    while file.tell() < cursor['size'] and budget > 0 and not stop():
        size = min(budget, LINE + 1, cursor['size'] - file.tell())
        line = file.readline(size)
        budget -= len(line)
        if not line:
            break
        if 'discard' in cursor or len(line) > LINE:
            if not line.endswith(b'\n'):
                cursor['discard'] = file.tell()
                continue
            cursor.pop('discard', None)
            cursor['skipped'] += 1
        elif not line.endswith(b'\n'):
            # Leave a partial record for the next run, including one cut by our budget.
            if file.tell() == cursor['size']:
                cursor['partial'] = file.tell()
            break
        elif any(mark in line for mark in MARKS[tool]):
            try:
                _line(state, cursor, tool, line, places, cutoff)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError, OSError):
                cursor['skipped'] += 1
        cursor['pos'] = file.tell()
    return budget


def read(state, places, now, stop):
    cutoff = now.timestamp() - KEEP
    oldest = int(cutoff // 3600) * 3600
    state['calls'] = {key: v for key, v in state.get('calls', {}).items() if v[0] >= oldest}
    state['hours'] = {key: v for key, v in state.get('hours', {}).items() if int(key) >= oldest}
    places = sorted(places, key=lambda pair: -len(pair[1]))
    found = []
    if not _files(state, cutoff, stop, found):
        return state, 0
    previous = state.get('files', {})
    files = state['files'] = {}
    budget, total, done = BUDGET, 0, 0
    for _, path, tool, info in sorted(found, key=lambda row: -row[0]):
        key = _hash(path)
        cursor = previous.get(key)
        if (not cursor or cursor['dev'] != info.st_dev or cursor['ino'] != info.st_ino
                or info.st_size < cursor['size']):
            cursor = dict(dev=info.st_dev, ino=info.st_ino, pos=0, skipped=0)
        files[key] = cursor
        cursor['size'] = info.st_size
        total += info.st_size
        skipped = state['skipped'][tool]
        if cursor.get('partial', cursor.get('discard', cursor['pos'])) < info.st_size and budget > 0 and not stop():
            cursor.pop('partial', None)
            try:
                with open(_open(path), 'rb') as file:
                    actual = os.fstat(file.fileno())
                    if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(info, actual):
                        raise OSError
                    budget = _scan(file, state, cursor, tool, places, cutoff, stop, budget)
            except OSError:
                skipped['files'] += 1
                done += info.st_size
                continue
        skipped['lines'] += cursor['skipped']
        done += cursor.get('partial', cursor.get('discard', cursor['pos']))
    # Tied or missing header times: an exact match in the parent wins even if read later.
    forks = state.get('forks', {})
    for call, parent in list(forks.items()):
        if call not in state['calls']:
            del forks[call]
        elif parent in state['calls'] and parent != call:
            _remove(state, 'codex', call)
            del forks[call]
    return state, 100 if done == total else done * 100 // total


def _utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _series(rows, tool, keep, start, step, length):
    sums = {}
    for hour, source, project, counts in rows:
        if source != tool or hour < start:
            continue
        index = min((hour - start) // step, length - 1)
        key = index, project if project in keep else 'other'
        bucket = sums.setdefault(key, [0, 0, 0])
        for i, count in enumerate(counts):
            bucket[i] += count
    return dict(startsAt=_utc(start), stepSeconds=step,
                rows=[[i, project, *counts, 0] for (i, project), counts in sorted(sums.items())])


def usage(state, places, now, zone, host):
    hour = int(now.timestamp() // 3600 - 23) * 3600
    midnight = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    day = int((midnight - timedelta(days=6)).timestamp())
    known = {key for key, _ in places}
    rows, weights = [], {}
    for stamp, tools in state.get('hours', {}).items():
        if int(stamp) < day:
            continue
        for tool, projects in tools.items():
            for project, counts in projects.items():
                if project not in known:
                    project = 'other'
                if any(counts):
                    rows.append((int(stamp), tool, project, counts))
                    weights[project] = weights.get(project, 0) + counts[0] + counts[1]
    ranked = sorted(weights, key=lambda key: (-weights[key], key))
    keep = set(ranked if len(ranked) <= 40 else [key for key in ranked if key != 'other'][:39])
    result = {'windows': {'hour': dict(startsAt=_utc(hour), stepSeconds=3600), 'day': dict(startsAt=_utc(day), stepSeconds=86400)}}
    for tool in ('claude', 'codex'):
        skipped = state.get('skipped', {})
        if not skipped.get(tool) or tool not in state['seen'] and not skipped[tool]['files']:
            result[tool] = dict(state='missing', reason='unreadable' if skipped.get(tool, 0) is None else 'absent')
            continue
        data = dict(hosts=[dict(id=host, observedAt=_utc(now.timestamp()), coveredFrom=_utc(day))],
                    hour=_series(rows, tool, keep, hour, 3600, 24),
                    day=_series(rows, tool, keep, day, 86400, 7), skipped=skipped[tool])
        result[tool] = dict(state='ok', data=data)
    return result
