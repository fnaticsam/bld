"""Count the changes brought in by each commit on a clone's main line."""
import collections
import datetime as dt
import hashlib
import os
import re
import subprocess

ID = re.compile(r'[a-z0-9][a-z0-9-]{0,80}')
HASH = re.compile(rb'[0-9a-f]{40}(?:[0-9a-f]{24})?')
LIMIT = 20000
KEEP = 35 * 86400


class Unreadable(Exception):
    pass


def _git(folder, stop, *args, absent=None):
    if stop():
        raise Unreadable
    env = {
        'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'GIT_CONFIG_NOSYSTEM': '1',
        'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_ATTR_NOSYSTEM': '1',
        'GIT_NO_LAZY_FETCH': '1', 'GIT_OPTIONAL_LOCKS': '0',
        'GIT_TERMINAL_PROMPT': '0', 'GIT_ALLOW_PROTOCOL': '',
        'GIT_PROTOCOL_FROM_USER': '0',
    }
    try:
        result = subprocess.run(
            ['/usr/bin/git', '--no-pager', '--no-replace-objects',
             '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=' + os.devnull,
             '-c', 'core.attributesFile=' + os.devnull, '-c', 'credential.helper=',
             '-c', 'diff.orderFile=' + os.devnull, *args],
            cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise Unreadable from None
    if result.returncode == 0:
        return result.stdout.removesuffix(b'\n')
    # Apple's wrapper can warn about its temp folder even when Git exits normally.
    error = result.stderr.removeprefix(
        b"git: warning: confstr() failed with code 5: couldn't get path of DARWIN_USER_TEMP_DIR; using /tmp instead\n")
    if absent in ('ref', 'ancestor') and result.returncode == 1 and not error:
        return None
    if absent == 'repo' and error.startswith(b'fatal: not a git repository (or any of the parent directories):'):
        # Git can report an inaccessible .git directory as absent.
        while not stop():
            try:
                os.lstat(os.path.join(folder, '.git'))
            except FileNotFoundError:
                parent = os.path.dirname(folder)
                if parent == folder:
                    return None
                folder = parent
                continue
            break
    raise Unreadable


def _tip(folder, stop, ref):
    tip = _git(folder, stop, 'rev-parse', '--verify', '--quiet', ref + '^{commit}', absent='ref')
    if tip is not None and not HASH.fullmatch(tip):
        raise Unreadable
    return tip


def _branch(folder, stop):
    origin = _tip(folder, stop, 'refs/remotes/origin/HEAD')
    local = _tip(folder, stop, 'refs/heads/main')
    reason = 'local-main'
    if local is None:
        local = _tip(folder, stop, 'refs/heads/master')
        reason = 'local-master'
    if local is None:
        local = _tip(folder, stop, 'HEAD')
        reason = 'present'
    if origin and local and origin != local:
        def stamp(tip):
            return int(_git(folder, stop, 'rev-list', '--timestamp', '-1', tip).split()[0])
        remote_time, local_time = stamp(origin), stamp(local)
        if remote_time < local_time or (remote_time == local_time and _git(
                folder, stop, 'merge-base', '--is-ancestor', origin, local, absent='ancestor') is not None):
            return local, reason + '-newer'
    return (origin, 'origin-head') if origin else (local, reason)


def _days(now, zone):
    today = now.astimezone(zone).date()
    return [today - dt.timedelta(days=ago) for ago in range(34, -1, -1)]


def _totals(folder, stop, commit):
    out = _git(folder, stop, 'diff-tree', '--root', '--diff-merges=first-parent',
               '--no-commit-id', '-r', '--shortstat', '--no-ext-diff', '--no-textconv',
               '--no-relative', '--ignore-submodules=all', '--find-renames', commit)
    added = re.search(rb'(\d+) insertion', out)
    removed = re.search(rb'(\d+) deletion', out)
    return int(added[1]) if added else 0, int(removed[1]) if removed else 0


def _cached(row, stamp):
    return (isinstance(row, list) and len(row) == 3 and row[0] == stamp
            and all(type(n) is int and n >= 0 for n in row))


def expire(state, now):
    cutoff = now.timestamp() - KEEP
    changed = False
    for repo in state.get('repos', {}).values():
        commits = repo.get('commits', {})
        for key in list(commits):
            if commits[key][0] <= cutoff:
                del commits[key]
                changed = True
    return changed


def read(state, places, now, zone, stop):
    expire(state, now)
    left, cutoff = LIMIT, now.timestamp() - KEEP
    start = dt.datetime.combine(_days(now, zone)[0], dt.time(), zone)
    old = state.get('repos')
    old = old if isinstance(old, dict) else {}
    new = {'repos': {}, 'missing': []}
    seen, checked, visited = set(), set(), 0
    for place, folder in places:
        previous = old.get(place)
        if stop():
            new['missing'].append(place)
            continue
        visited += 1
        if not left:
            new['missing'].append(place)
            continue
        try:
            gitdir = _git(folder, stop, 'rev-parse', '--git-common-dir', absent='repo')
            if gitdir is None:
                if place in old:
                    new['missing'].append(place)
                continue
            if not gitdir:
                raise Unreadable
            directory = os.stat(os.path.join(os.fsencode(folder), gitdir))
            # Drive numbers distinguish folders on different drives only within this run.
            folder_id = directory.st_dev, directory.st_ino
            if folder_id in seen:
                continue
            seen.add(folder_id)
            identity = hashlib.sha256(str(directory.st_ino).encode()).hexdigest()
            cache = previous.get('commits') if isinstance(previous, dict) and previous.get('repo') == identity else None
            cache = cache if isinstance(cache, dict) else {}
            tip, branch = _branch(folder, stop)
            commits = {}
            history = _git(folder, stop, 'rev-list', '--first-parent', '--timestamp',
                           f'--since-as-filter=@{int(start.timestamp())}', f'--max-count={left + 1}', tip) if tip else b''
            new['repos'][place] = {'repo': identity, 'branch': branch, 'commits': commits}
            checked.add(place)
            lines = history.splitlines()
            limit = left
            for line in lines[:limit]:
                stamp, commit = line.split()
                if not HASH.fullmatch(commit):
                    raise Unreadable
                stamp = int(stamp)
                if not cutoff < stamp <= now.timestamp():
                    continue
                key = commit.decode('ascii')
                saved = cache.get(key)
                if _cached(saved, stamp):
                    commits[key] = saved
                else:
                    commits[key] = [stamp, *_totals(folder, stop, commit)]
                left -= 1
            if len(lines) > limit:
                raise Unreadable
        except (Unreadable, OSError, ValueError, IndexError, OverflowError):
            new['missing'].append(place)
    # Only use spare room for untouched caches. They help the next run.
    for place in new['missing']:
        previous = old.get(place)
        if place not in checked and isinstance(previous, dict):
            if len(previous.get('commits', {})) > left:
                previous = {**previous, 'commits': {}}  # Remember it was a Git project.
            new['repos'][place] = previous
            left -= len(previous.get('commits', {}))
    new['checked'] = sorted(checked)
    done = 100 if not places else (99 if stop() and visited == len(places) else visited * 100 // len(places))
    return new, done


def _buckets(state, places, now, zone, lines):
    days = _days(now, zone)
    totals = {day: collections.defaultdict(lambda: [0, 0, 0]) for day in days}
    missing, checked = set(state['missing']), set(state['checked'])
    for number, (place, _) in enumerate(places):
        entry = state['repos'].get(place)
        if place not in checked or not entry:
            continue
        project = place if number < 40 else 'other'
        for stamp, added, removed in entry['commits'].values():
            day = dt.datetime.fromtimestamp(stamp, zone).date()
            if day in totals:
                row = totals[day][project]
                row[0] += added
                row[1] += removed
                row[2] += 1
    absent = sorted(missing)
    return [
        {'date': day.isoformat(), 'coverage': 'partial' if absent else 'current' if day == days[-1] else 'complete',
         'missing': absent,
         'output' if lines else 'projects': [[project, *(row[:2] if lines else row[2:])]
                                            for project, row in sorted(totals[day].items())]}
        for day in days
    ]


def code(state, places, now, zone):
    return {'buckets': _buckets(state, places, now, zone, True)}


def changes(state, places, now, zone):
    return {'days': _buckets(state, places, now, zone, False), 'rows': []}
