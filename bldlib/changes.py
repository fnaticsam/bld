"""Changes to other programs' files that can be shown first, made, and put back byte for byte.

A change is a dict: `path`, `kind` ('json', 'file', 'link' or 'folder') and `value`: for json a list of [keys, item] to add,
else the text, the link's target or the folder to copy. The journal, `setup.json`, remembers each path with its backup.
"""
import contextlib
import decimal
import errno
import fcntl
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import time

from bldlib import procs, store

WRONG = 'a section that bld added to has another shape now.'
LEFT_OUT = shutil.ignore_patterns('__pycache__', 'test', 'tests', '.git', '.gitignore')
ACL = 'system.posix_acl_access'
_UNCHECKED = object()  # None means the path must still be free.


# Reading settings

def unclear(path, why):
    return store.Refused('unclear_settings', f'{path}: {why}')


class _Number(decimal.Decimal):
    def __new__(cls, text):
        number = super().__new__(cls, text)
        number.text = text
        return number


def _settings_text(settings, indent):
    # A lone surrogate cannot occur in validated settings. Only numbers get this marker.
    text = json.dumps(settings, ensure_ascii=False, allow_nan=False, indent=indent, default=lambda number: '\ud800' + number.text)
    return re.sub('"\ud800([-+0-9.eE]+)"', r'\1', text)


def _uncomment(text):
    # Keep offsets into the original, including CRLF and comments between fields.
    return re.sub(r'"(?:[^"\\]|\\.)*"|//[^\r\n]*|/\*.*?\*/',
                  lambda m: m[0] if m[0][0] == '"' else ' ' * len(m[0]), text, flags=re.S)


def _hook_text(path, old, settings):
    """Only splice the changed members of hooks and its event arrays."""
    original = old or '{}\n'
    plain = _uncomment(original)
    decoder = json.JSONDecoder(parse_int=_Number, parse_float=_Number)

    def decode(at):
        return decoder.raw_decode(plain, at)

    spaces = re.compile(r'\s*')

    def skip(at):
        return spaces.match(plain, at).end()

    def edit(at, new):
        mapping = isinstance(new, dict)
        cursor = at + 1
        kept, fields = [], set()
        index = 0
        while plain[skip(cursor)] not in '}]':
            left = cursor
            if plain[skip(cursor)] == ',':
                left = skip(cursor) + 1
            start = value = skip(left)
            if mapping:
                key, after = decode(start)
                fields.add(key)
                value = skip(skip(after) + 1)
            item, cursor = decode(value)
            if mapping and key not in new:
                continue
            if not mapping:
                if index == len(new) or new[index] != item:
                    continue
                index += 1
            body = edit(value, new[key]) if mapping and item != new[key] else original[value:cursor]
            kept.append(original[left:value] + body)
        if mapping:
            additions = [json.dumps(k) + ': ' + json.dumps(v) for k, v in new.items() if k not in fields]
        else:
            additions = [json.dumps(v) for v in new[index:]]
        prefix = re.match(r'\s*', original[at + 1:])[0] or (' ' if kept else '')
        return original[at] + ','.join(kept + [prefix + v for v in additions]) + original[cursor:skip(cursor) + 1]

    start = skip(0)
    text = original[:start] + edit(start, settings) + original[decode(start)[1]:]
    if decoder.decode(_uncomment(text)) == settings:
        return text
    raise unclear(path, 'could not preserve the other hooks. Nothing was written.')


def read_json(path, exact=False, comments=False):
    """The settings in a file, {} when there is none. Refuses what a plain reader hides: a name that stands there twice."""
    def once(pairs):
        names = [name for name, _ in pairs]
        for name in names:
            if names.count(name) > 1:
                raise unclear(path, f'"{name}" stands there twice in one section. Join the two into one.')
        return dict(pairs)
    # Nobody is told to put {} here: a window whose settings are {} lets in every device of its owner, and with a journal that is {} undo leaves what setup changed.
    whole = path.endswith('/.ultimate/settings.json') or os.path.realpath(os.path.dirname(path)) == os.path.realpath(store.home())
    try:
        with open(path, encoding='utf-8', opener=store.no_wait) as file:
            text = file.read()
            if comments or path.endswith('/.gemini/settings.json'):
                text = _uncomment(text)
            value = json.loads(text, object_pairs_hook=once, parse_float=_Number if exact else float, parse_int=_Number if exact else int)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as error:
        raise unclear(path, f'line {error.lineno} is not valid JSON. Correct it' + ('.' if whole else ', or put {} in an empty file.'))
    except (OSError, UnicodeDecodeError, RecursionError):
        raise unclear(path, f'it cannot be read. Look at it with: ls -l {path}')
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False, default=str).encode()
    except ValueError:
        raise unclear(path, 'it holds a number that is too large or not a number, or half of a character like \\ud800. Correct that value.')
    if not isinstance(value, dict):
        raise unclear(path, 'it must hold one JSON object' + ('.' if whole else ', like {}.'))
    return value


def need(path, right, name, shape):
    if not right:
        raise unclear(path, f'"{name}" has the wrong shape. It must be {shape}.')


def _add(settings, keys, item):
    for key in keys[:-1]:
        settings = settings.setdefault(key, {})
    if keys[-1].endswith('[]'):
        items = settings.setdefault(keys[-1][:-2], [])
        if item not in items:
            items.append(item)
    else:
        settings[keys[-1]] = item


def _holds(settings, keys, item):
    for key in keys[:-1]:
        settings = settings.get(key)
        if not isinstance(settings, dict):
            return False
    if keys[-1].endswith('[]'):
        return item in (settings.get(keys[-1][:-2]) or [])
    return keys[-1] in settings and settings[keys[-1]] == item


def together(value):
    """Added items as one line, each section named once."""
    sections = {}
    for keys, item in value:
        sections.setdefault(' > '.join(keys).replace('[]', ''), []).append(json.dumps(item, ensure_ascii=False))
    return '; '.join(f'{name}: {", ".join(items)}' for name, items in sections.items())


def difference(path, value):
    """What a person reads before they agree: the items that are new in a file, and each value that another one replaces."""
    settings, added, replaced = read_json(path), [], []
    for keys, item in value:
        if _holds(settings, keys, item):
            continue
        place = settings
        for key in keys[:-1]:
            place = place.get(key) or {}
        if keys[-1] in place:
            replaced.append(f'{" > ".join(keys)}: {json.dumps(place[keys[-1]], ensure_ascii=False)} becomes {json.dumps(item, ensure_ascii=False)}')
        else:
            added.append([keys, item])
    return '; '.join(replaced + [f'added: {together(added)}'] * bool(added)) or 'what bld added before is brought up to date'


# Files, links and folders

def _bytes(path):
    with open(path, 'rb') as file:
        return file.read()


def fingerprint(path, kind):
    """What stands at a path now, or None. A folder counts without Python's own leftovers."""
    if kind == 'link' or os.path.islink(path):
        return 'link ' + os.readlink(path) if os.path.islink(path) else 'other' if os.path.exists(path) else None
    if os.path.isfile(path):
        return hashlib.sha256(_bytes(path)).hexdigest()
    if not os.path.isdir(path):
        return None
    total = hashlib.sha256()
    for folder, folders, names in os.walk(path):
        skipped = LEFT_OUT(folder, folders + names)
        folders[:] = sorted(set(folders) - skipped)
        for name in sorted({*names, *(one for one in folders if os.path.islink(os.path.join(folder, one)))} - skipped):  # `os.walk` does not go into a link to a folder.
            file = os.path.join(folder, name)
            total.update(f'{os.path.relpath(file, path)}\0{hashlib.sha256(_bytes(file)).hexdigest() if os.path.isfile(file) else fingerprint(file, "link")}\0'.encode())
    return total.hexdigest()


def theirs(folder):
    """What the owner put into a folder of bld's that `fingerprint` does not count, like a .git or tests of their own. bld never makes these."""
    return sorted(os.path.join(top, name) for top, folders, names in os.walk(folder) for name in LEFT_OUT(top, folders + names) - {'__pycache__'})


def clear(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.unlink(path)


def _changed(path, setup=False):
    return store.Refused('changed_now', f'{path} was changed by someone else a moment ago, so it was left as it is.' + (' Run bld setup again.' if setup else ''))


def _acl(path):
    if hasattr(os, 'getxattr'):
        try:
            acl = bytearray(os.getxattr(path, ACL))
            # Linux puts owner, mask and others in the first and last two eight-byte entries. Keep them closed until chmod.
            acl[6] = acl[-14] = acl[-6] = 0
            return acl
        except OSError as error:
            if error.errno not in (errno.ENODATA, errno.ENOTSUP):
                raise


def _replace(path, new, expected, setup=False, allowed=None):
    """Put `new` at a path, or nothing for None, if the file there still is the expected one. A save in the last moment keeps a name beside it."""
    def swap():
        mode, applied = allowed, None
        ready, access = os.stat(new), _acl(new)
        while True:
            if os.path.exists(path):
                previous = _acl(path)
                now = os.stat(path)
                mode &= now.st_mode
                if ready.st_gid != now.st_gid or previous and previous != access:
                    mode &= 0o700
                elif access and not previous:  # A named user need not belong to the group.
                    mode &= 0o707 | (now.st_mode & 7) << 3
            if mode == applied:
                break
            os.chmod(new, mode)
            applied = mode
        os.replace(new, path)

    if expected is _UNCHECKED:
        swap()
        return
    if expected is None:
        os.chmod(new, allowed)
        try:
            os.link(new, path)
            os.unlink(new)
        except OSError:
            if os.path.lexists(path):
                os.unlink(new)
                raise _changed(path, setup) from None
            swap()
        return
    old = f'{path}.bld-new-{secrets.token_hex(8)}'
    with contextlib.suppress(OSError):  # Not every disk can give a file two names.
        os.link(path, old, follow_symlinks=False)
    if fingerprint(path, 'file') != expected:
        for one in (old, new):
            if one and os.path.lexists(one):
                os.unlink(one)
        raise _changed(path, setup)
    swap() if new else os.unlink(path)
    if os.path.lexists(old) and fingerprint(old, 'file') == expected:
        os.unlink(old)


def _file(new, path, source=None, text=None, expected=_UNCHECKED, setup=False, private=False):
    current = os.stat(path) if os.path.exists(path) else None
    original = os.stat(source) if source else current
    access = _acl(source or path) if original else None
    mode = original.st_mode & 0o777 if original else 0o600
    if current:
        mode &= current.st_mode
    kept = {}
    if source and hasattr(os, 'listxattr'):
        try:
            kept = {name: os.getxattr(source, name) for name in os.listxattr(source) if name.startswith('user.')}
        except OSError as error:
            if error.errno != errno.ENOTSUP:
                raise
    with open(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as file:
        file.write(_bytes(source) if source else text.encode())
    for name, value in kept.items():  # Before the access list, which closes the file to its owner too until `_replace`.
        with contextlib.suppress(OSError):  # Not every disk keeps them.
            os.setxattr(new, name, value)
    if original:
        group = (current or original).st_gid
        if original.st_gid != group:
            mode &= 0o700
        try:
            if os.stat(new).st_gid != group:
                os.chown(new, -1, group)
            if access:
                os.setxattr(new, ACL, access)
            elif _acl(new):
                os.removexattr(new, ACL)
        except OSError:
            mode &= 0o700
    _replace(path, new, expected, setup, mode & 0o600 if private else mode)


def copy(source, path, expected=_UNCHECKED, private=False):
    """Put a copy of a file, link or folder at a path, whole or not at all."""
    new = f'{path}.bld-new-{secrets.token_hex(8)}'
    if os.path.islink(source):
        os.symlink(os.readlink(source), new)
    elif os.path.isdir(source):
        shutil.copytree(source, new, symlinks=True, ignore=LEFT_OUT)
        for folder, _, names in os.walk(new):
            for one in [folder] + [os.path.join(folder, name) for name in names]:
                if not os.path.islink(one):
                    os.chmod(one, os.stat(one).st_mode & 0o755 | 0o600)
    else:
        return _file(new, path, source=source, expected=expected, private=private)
    if os.path.isdir(path) and not os.path.islink(path):
        clear(path)
    os.replace(new, path)


def write(path, text, expected=_UNCHECKED, setup=False):
    """Replace a file's text and keep its mode. A new file is the owner's alone. Whether the disk confirmed it."""
    new = f'{path}.bld-new-{secrets.token_hex(8)}'
    _file(new, path, text=text, expected=expected, setup=setup)
    return store.force(path)


# One at a time

def _holder(folder, until=None):
    """The command that holds bld's folder now, such as 'bld undo (process 7)', and how to end it."""
    if procs.MAC:
        limit = 0.25 if until is None else until - time.monotonic()
        said = []
        if limit > 0:
            with contextlib.suppress(subprocess.TimeoutExpired):
                said = subprocess.run(['/usr/sbin/lsof', '-a', '-t', '-d', '^cwd', '--', store.home()],
                                      stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=limit).stdout.split()
    else:
        for _ in range(5):  # One look can miss a row, when other programs take or drop locks meanwhile.
            with open('/proc/locks') as file:
                rows = [line.split() for line in file]
            said = [row[4] for row in rows if row[1] == 'FLOCK' and row[5].rpartition(':')[2] == str(folder.st_ino)]
            if said:
                break
    for pid in said:
        if int(pid) == os.getpid():  # It has the folder open too, to ask for it.
            continue
        words = procs.arguments(int(pid)) or []
        if any(os.path.basename(word) == 'lane-start' for word in words):
            return f'bld start (process {pid})', 'wait for the window to finish starting a lane'
        at = next((at for at, word in enumerate(words) if os.path.basename(word) == 'bld'), None)
        if at is not None and words[at + 1:]:
            return f'{store.shown(" ".join(["bld", *words[at + 1:at + 2 + (words[at + 1] == "phone")]]))} (process {pid})', (
                'press Finish on its page, or Ctrl-C in its terminal' if words[at + 1:] == ['setup'] else f'end it with Ctrl-C in its terminal, or run: kill {pid}')
    return 'Another bld command', 'end it with Ctrl-C in its terminal'


def _only_counting(folder):
    """Whether nobody but Telemetry holds the folder: it shares the lock for one short write, a command never does."""
    try:
        fcntl.flock(folder, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    fcntl.flock(folder, fcntl.LOCK_UN)
    return True


_alone = False  # Whether this process holds bld's folder.


@contextlib.contextmanager
def alone(wait_for_start=False):
    """Hold bld's folder for one of the commands that write the journal or the answers, or start or stop the window: setup, undo, phone add,
    service start, service stop and lane start. The system lets go when the process ends. A command that holds it already, such as
    setup that pairs the phone too, just goes on, and only its first hold lets go."""
    global _alone
    if _alone:
        yield
        return
    home = store.home()
    made, held = not os.path.lexists(home), False
    os.makedirs(home, mode=0o700, exist_ok=True)
    store.private(home, 'folder')
    folder = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        until = time.monotonic() + 10 if wait_for_start else None
        retry_unknown, counted = wait_for_start, time.monotonic() + 5
        while True:
            try:
                fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = os.path.samestat(os.fstat(folder), os.stat(home))  # An undo can have taken the folder away a moment ago.
                break
            except FileNotFoundError:
                break
            except BlockingIOError:
                if time.monotonic() < counted and _only_counting(folder):
                    time.sleep(0.05)
                    continue
                if not wait_for_start or time.monotonic() >= until:
                    break
                who, _ = _holder(os.fstat(folder), until)
                if who.startswith('bld start (process '):
                    time.sleep(max(0, min(0.1, until - time.monotonic())))
                elif who == 'Another bld command' and retry_unknown:
                    retry_unknown = False  # The other start may have let go before we could name it.
                else:
                    break
    except OSError as error:
        os.close(folder)
        if made:
            with contextlib.suppress(OSError):
                os.rmdir(home)
        raise store.Refused('no_lock', f'The disk with {store.shown(home)} cannot keep two commands apart ({error.strerror}), so this one stops. {store.stopped or "Nothing was changed."} '
                                       "bld needs a home folder on this computer's own disk, not on a network drive. Log in as a user who has one, then run this again.") from None
    try:
        if not held:
            who, end = _holder(os.fstat(folder), until)
            raise store.Refused('busy', f'{who} is at work. Two at once could destroy the way back, so this one stops. '
                                        f'{store.stopped or "Nothing was changed."} Wait until the other one has ended, or {end}. Then run this again.')
        _alone = True
        try:
            yield
        finally:
            _alone = False
    finally:
        if made and held:
            with contextlib.suppress(OSError):  # It holds something now, or undo took it away.
                os.rmdir(home)
        os.close(folder)


# The journal

def _journal_path():
    return os.path.join(store.home(), 'setup.json')


def journal():
    return {'paths': {}, 'folders': [], 'number': 0, **read_json(_journal_path())}


def is_set_up():
    """The one proof that bld's folder is here, and not only the place where its disk belongs: notes of setup that can be read and name something.
    A notebook, a log or a lock is none: one look into an empty place can make them."""
    try:
        made = os.path.isfile(_journal_path()) and journal().get('made')  # Reading a pipe would wait for ever.
        return isinstance(made, list) and any(isinstance(one, str) and one for one in made)
    except store.Refused:
        return False


def remember(log):
    write(_journal_path(), json.dumps(log, indent=1))


def _saved(entry):
    name, folder = entry['backup'], os.path.join(store.home(), 'backups')
    if name and (not re.fullmatch('[0-9]+', str(name)) or os.path.islink(folder)):
        raise unclear(_journal_path(), f'it names a backup that bld did not make: {store.shown(str(name))}. Nothing was done with it.')
    return name and os.path.join(folder, str(name))


def _ours(path, entry):
    """'same' as bld left it, 'changed' since but still with bld's part in it, or 'gone'."""
    now = fingerprint(path, entry['kind'])
    if now is None:
        return 'gone'
    if now == entry['after']:
        return 'same'
    if now == entry['was'] or entry['kind'] == 'link':
        return 'gone'  # A link has no part that could remain: whatever stands there now is the person's.
    if entry['kind'] == 'json':
        try:
            if not any(_holds(read_json(path, exact=True), keys, item) for keys, item in entry['value']):
                return 'gone'
        except (TypeError, AttributeError, ValueError):
            raise unclear(path, WRONG)
    return 'changed'


def finish(change, log):
    """Work out `now`, `after` and, for text, the new `text` of a change. A file bld wrote before starts again from its backup."""
    path, kind, value = change['path'], change['kind'], change['value']
    entry = log['paths'].get(path)
    if entry and led_away(path, entry) and ('real' in entry or _ours(path, entry) == 'gone'):  # New notes would take the place of the old ones, and with them the way back there.
        raise store.Refused('led_away', f'{path} leads to {os.path.realpath(path)} now, and not where it led at the last setup. Let it lead there again, or run bld undo first. '
                                        'To shut another computer out before that, bld leave and bld computers remove work at once.')
    change['now'] = fingerprint(path, kind)
    if kind == 'link':
        change['after'] = 'link ' + value
    elif kind == 'folder':
        change['after'] = fingerprint(value, kind)
    else:
        text = value
        if kind == 'json':
            same = entry and _ours(path, entry) == 'same'
            lost = same and unusable(path, entry)  # From another text than the one that was copied, what the owner had would go.
            base = _saved(entry) if same and not lost else path
            hooks = change.get('group') in ('Gemini', 'Codex')
            settings = read_json(base, exact=True, comments=change.get('group') == 'Gemini') if base else {}
            old = _bytes(base).decode() if base and os.path.exists(base) else ''
            if hooks and entry and base == path:
                for one in entry['value']:
                    if one not in value and _holds(settings, *one):
                        _take(settings, {}, *one)
            missing = [one for one in value if not _holds(settings, *one)]
            for keys, item in missing:
                _add(settings, keys, item)
            indent = re.match(r'\s*\{\s*?\n([ \t]+)"', old)
            if hooks and missing:
                text = _hook_text(path, old, settings)
            else:
                text = _settings_text(settings, indent.group(1) if indent else 2) + '\n' if missing else old
            change['value'] = [one for one in entry['value'] if one not in missing and _holds(settings, *one)] + missing if lost else missing
        change['text'], change['after'] = text, hashlib.sha256(text.encode()).hexdigest()
        if change['now'] is None and not text:
            change['after'] = None
    if procs.MAC and kind == 'json' and change['now'] != change['after'] and not os.path.islink(path) and os.path.isfile(path):
        try:
            listing = subprocess.check_output(['/bin/ls', '-lde', path], stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.SubprocessError):
            listing = b''
        header, found, entries = listing.partition(b' ' + os.fsencode(path) + b'\n')
        name = shlex.quote(path)
        if not found or not re.match(rb'-[rwxstST-]{9}[+@ ]', header):
            raise unclear(path, f'bld could not check the access list. Check with ls -le {name}, then run the same command again.')
        if entries or header[10:11] == b'+':
            raise unclear(path, f'replacing this file would remove its access list. Look with ls -le {name}. '
                                f'If the list is not needed, remove it with chmod -N {name}, then run the same command again.')
    if kind in ('link', 'folder') and change['now'] not in (None, change['after'], entry and entry['after']):
        raise store.Refused('in_the_way', f'{path}: something else already has this name. Move it away.')
    return change


def place(path):
    """Where a path really is, though it may be a link itself."""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def make_folder(folder, log):
    """Make a folder, and note each new one so that undo can remove it when it is empty."""
    above = folder
    while not os.path.isdir(above):
        log['folders'].append(place(above))
        above = os.path.dirname(above)
    remember(log)
    os.makedirs(folder, exist_ok=True)


def make(change, log):
    """Write one change, unless the file is no longer the one that the plan was made from and the person saw."""
    if fingerprint(change['path'], change['kind']) != change['now']:
        raise _changed(change['path'], setup=True)
    path, kind, entry = change['path'], change['kind'], log['paths'].get(change['path'])
    make_folder(os.path.dirname(path), log)
    state, name = entry and _ours(path, entry), None
    edited = state == 'changed' and kind == 'file'
    if change['now'] is not None and (edited or state not in ('same', 'changed')):
        log['number'] += 1
        name = str(log['number'])
        os.makedirs(os.path.join(store.home(), 'backups'), mode=0o700, exist_ok=True)
        copy(path, os.path.join(store.home(), 'backups', name))
    if edited:  # All of such a file is written anew, so the owner's part of it would be gone.
        line = f'{path} had changed since the setup before. bld wrote it anew.' + keep_backup(path, {**entry, 'backup': name, 'was': change['now']})
        print(line)
        log['kept'] = [*(one for one in log.get('kept', []) if one != line), line]  # Undo names it too.
    if state == 'changed' and not edited:
        # The backup no longer has everything else in this file. Undo then leaves the file to the person.
        log['paths'][path] = {**entry, 'value': entry['value'] + change['value'] if kind == 'json' else change['value'], 'after': None}
    elif state in ('same', 'changed'):
        log['paths'][path] = {**entry, 'value': change['value'], 'after': change['after']}
    else:
        log['paths'][path] = {'kind': kind, 'group': change['group'], 'value': change['value'], 'was': change['now'], 'after': change['after'], 'backup': name,
                              'real': place(path)}
    remember(log)
    if kind == 'folder':
        own = ', '.join(theirs(path)).replace('\n', ' ')  # `fingerprint` counts none of these, so they can have come after the plan.
        if own:
            raise store.Refused('changed_now', f'{path} was left as it is, because something of yours came into it while setup ran: {store.shown(own)}. What this run changed for {change["group"]} before that '
                                               'was taken back, and the rest that setup wrote stays. Move that out of the folder, then run bld setup again.')
        copy(change['value'], path)
    elif kind == 'link':
        clear(path)
        os.symlink(change['value'], path)
    else:
        write(path, change['text'], change['now'], setup=True)


def led_away(path, entry):
    """Whether a noted path leads elsewhere than at setup. Then nothing proves that bld wrote there, equal content neither. Links of bld's own are known by where they lead."""
    return entry['kind'] != 'link' and os.path.realpath(path) != entry.get('real', path)


def left_alone(path, entry):
    real, held = os.path.realpath(path), []
    if not led_away(path, entry):
        return f'Nothing stands at {path} any more. If it was moved, what bld wrote is still in it' + (f': {together(entry["value"])}.' if entry['kind'] == 'json' else '.')
    if entry['kind'] != 'json':
        then = 'not where it led at setup' if 'real' in entry else 'the notes of that setup do not say where it led then'
        return f'{path} leads to {real} now, and {then}. bld left alone what is there. What bld wrote may be there or in the other place: if you find it, delete it yourself.'
    with contextlib.suppress(store.Refused, OSError, TypeError, AttributeError):
        settings = read_json(real)
        held = [one for one in entry['value'] if _holds(settings, *one)]
    return (f'{path} leads to {real} now.' + ('' if path.endswith('/.ultimate/settings.json') else ' If bld wrote into another folder, its rules and its skill are still there.')
            + ' bld left that file alone.' + (f' It holds this, so take it out there if you did not write it yourself: {together(held)}' if held else ''))


def check_way(path, entry):
    """Refuses, before anything is done, settings that `put_back` would have to leave."""
    if kept(path, entry) and entry['kind'] == 'json':
        _parted(path, entry, _saved(entry))


def _intact(entry, saved):  # Setup noted what it copied. One that cannot be read counts as changed.
    with contextlib.suppress(OSError):
        return fingerprint(saved, entry['kind']) == entry['was']


def unusable(path, entry):
    """Whether nothing can go back from the backup. bld's part of a file that changed since comes out without one too."""
    saved = _saved(entry)
    return bool(saved) and (os.path.lexists(saved) or _ours(path, entry) != 'changed') and not _intact(entry, saved)


def _copied(saved, path):
    """Copy a backup to a free name, for the owner alone from the moment it is there. False when something else has that name: nothing is written over it, or through it when it is a link."""
    link = os.path.islink(saved)
    if not link and not os.access(saved, os.R_OK):  # It cannot be copied, but it can have a second name, and that one stays.
        return os.path.samefile(saved, path) if os.path.exists(path) else not os.path.lexists(path) and bool((os.link(saved, path), store.force(path, gone=True)))
    text = None if link else _bytes(saved)
    try:
        made = os.symlink(os.readlink(saved), path) if link else os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, os.stat(saved).st_mode & 0o600)
    except FileExistsError:  # An undo before this one can have made it.
        with contextlib.suppress(OSError):
            if fingerprint(path, 'file') == fingerprint(saved, 'file') and (os.path.islink(path) or not os.stat(path).st_mode & 0o077):
                return store.force(path)
        return False
    try:
        if not link:
            with open(made, 'wb') as file:
                file.write(text)
        if not store.force(path):  # After a power cut it must be there when the original is gone.
            raise OSError(errno.EIO, 'the disk did not confirm it')
    except OSError:
        os.unlink(path)
        raise
    return True


def _replaced(entry, saved):
    """The values that bld wrote over in settings, as they were."""
    if entry['kind'] == 'json' and _intact(entry, saved):
        with contextlib.suppress(store.Refused):
            old = read_json(saved)
            return [[[key], old[key]] for key in sorted({keys[0] for keys, _ in entry['value'] if len(keys) == 1}) if key in old]
    return []


def had_before(path, entry):
    """What settings had before bld, where its value there was changed since. The backup is the only copy of that."""
    before = [one for one in _replaced(entry, _saved(entry)) if not _holds(read_json(path), *one)] if entry['backup'] and _ours(path, entry) == 'gone' else []
    return f'{path}: before bld it had {together(before)}.' if before else ''


def keep_backup(path, entry):
    """Before undo deletes the backups: keep what stood at a path before setup, for the owner alone, and say where. Beside bld's folder, not beside the path,
    which can lead into another project. Where that cannot be written, in bld's folder, which then stays. With no place at all this fails, and undo with it."""
    saved, home, name = _saved(entry), os.path.realpath(store.home()), f'before-setup-{os.path.basename(path)}'
    lost = f" What bld replaced there{', like an old port,' * path.endswith('/.ultimate/settings.json')} is lost."
    if not saved or not os.path.lexists(saved):
        return f"\nbld's copy of {path} from before setup is gone: {saved}.{lost}" if saved else ''
    for first in f'{home}-{name}', f'{home}/{name}':
        number, copied = 1, first
        try:
            while not _copied(saved, copied):
                number, copied = number + 1, f'{first}-{number + 1}'
            break
        except OSError as error:
            if first.startswith(home + '/'):
                raise store.Refused('no_room', f'{path}: what stood there before setup could not be copied to {copied} ({error.strerror}). It is still in {saved}.') from None
    before = _replaced(entry, saved)
    return f"\nbld's copy of {path} from before setup was changed, or cannot be read. It is in {copied}.{lost}" if not _intact(entry, saved) else f'\nWhat stood at {path} before setup is in {copied}' + (' (beside that folder nothing could be written)' if first.startswith(home + '/') else '') + (f', also what bld replaced: {together(before)}.' if before else '.')


def kept(path, entry):
    """Whether a file still holds bld's part, but is not as bld left it any more."""
    return _ours(path, entry) == 'changed'


def by_hand(path, entry):
    """What the person must do when a file of bld's own making has changed, or None. Settings need nothing: `put_back` takes out bld's part."""
    if entry['kind'] == 'json' or led_away(path, entry) or not kept(path, entry) and not (entry['kind'] == 'folder' and _ours(path, entry) == 'same' and theirs(path)):
        return None
    return f'{path} has changed since. Keep what you need of it, then delete it yourself.'


def _take(settings, before, keys, item):
    """Take one added item out, and each section that is empty by that and was not there before."""
    key, listed = keys[0].replace('[]', ''), keys[0].endswith('[]')
    before = before if isinstance(before, dict) else {}
    if len(keys) > 1:
        _take(settings[key], before.get(key), keys[1:], item)
    elif listed:
        items = settings[key]
        del items[len(items) - 1 - items[::-1].index(item)]  # bld appends its own copy.
    elif key in before:
        settings[key] = before[key]
    else:
        del settings[key]
    if key not in before and settings.get(key) in ({}, []):
        del settings[key]


def _parted(path, entry, saved):
    """The settings without bld's part, and that part."""
    if os.stat(path).st_uid != os.getuid():
        raise unclear(path, 'it belongs to another user, so bld does not write there.')
    settings, before = read_json(path, exact=True), read_json(saved, exact=True, comments=entry.get('group') == 'Gemini') if saved else {}
    try:
        out = [one for at, one in enumerate(entry['value']) if one not in entry['value'][:at] and _holds(settings, *one)]
        for keys, item in out:
            _take(settings, before, keys, item)
    except (TypeError, AttributeError, ValueError):
        raise unclear(path, WRONG)
    return settings, out


def _take_out(path, entry, saved):
    """Take bld's part out of settings that changed since, and keep everything else in its order. Returns what was done."""
    old = _bytes(path)
    settings, out = _parted(path, entry, saved)
    text = old.decode()
    number, copied = 1, f'{path}.before-undo'
    while os.path.lexists(copied):
        number, copied = number + 1, f'{path}.before-undo-{number + 1}'
    copy(path, copied, None, True)  # The owner may close the file just now.
    expected = hashlib.sha256(old).hexdigest()
    if (settings or saved) and entry.get('group') in ('Gemini', 'Codex'):
        write(path, _hook_text(path, text, settings), expected)
    elif settings or saved:
        indent = re.match(r'\s*\{\s*?\n([ \t]+)"', text)
        write(path, _settings_text(settings, indent.group(1) if indent else 2 if '\n' in text.strip() else None)
              + '\n' * text.endswith('\n'), expected)
    else:
        _replace(path, None, expected)
    return f'{path} had changed since setup. bld took out only what it had added ({together(out)}). The file as it was just before is {copied}.'


def put_back(path, log, undo=False):
    """Put one path back. Returns (problem, note): with a problem the path keeps its entry and its backup, a note is only for the person to read.

    Settings that cannot be read are left, with their entry, and the note says what is bld's in them."""
    entry, note = log['paths'][path], None
    if led_away(path, entry):
        return None, left_alone(path, entry)
    problem = by_hand(path, entry)
    if problem:
        return problem, None
    saved = _saved(entry)
    try:
        state = _ours(path, entry)
        if unusable(path, entry):
            state, note = 'left', f'{path} stays as it is now, because bld cannot use its copy from before setup. ' + (
                f'If {together(entry["value"]).replace(": ", " ", 1)} still stands there, take it out yourself.' if entry['kind'] == 'json' else 'If it is still what bld wrote, delete it yourself.') + keep_backup(path, entry)
        elif state == 'changed':
            note = _take_out(path, entry, saved) + ('' if saved and os.path.lexists(saved) else keep_backup(path, entry))
        elif state == 'gone' and saved and os.path.exists(path):
            before = had_before(path, entry)
            note = f'{before} What bld wrote there was changed since, so bld left it as it is now.' if before else None
        elif state == 'same' and entry['kind'] == 'link' and place(path) != entry.get('real', place(path)):
            note = f'{path} leads into {os.path.dirname(place(path))} now, and bld took its link out there.'
            if place(entry['real']) != place(path):  # Else that folder was moved, or a link took its place.
                note += f' At setup it led into {os.path.dirname(entry["real"])}. If the link is still there, delete it yourself.'
    except store.Refused as error:
        if error.code != 'unclear_settings':
            raise
        return None, f'{error} bld left it. When it can be read again, take this out yourself: {together(entry["value"])}'
    if state == 'same':
        if entry['kind'] in ('link', 'folder'):
            copy(saved, path) if saved else clear(path)
        elif saved:
            copy(saved, path, entry['after'])
        else:
            _replace(path, None, entry['after'])
    if note and (undo or state == 'left'):  # Undo can be stopped before it says this.
        log['kept'] = [*log.get('kept', []), note]
    del log['paths'][path]
    remember(log)
    if saved:
        clear(saved)
    return None, note


def remove_empty_folders(log):
    for folder in sorted(set(log['folders']), key=len, reverse=True):
        if place(folder) == folder and os.path.isdir(folder) and not os.listdir(folder):
            with contextlib.suppress(OSError):
                os.rmdir(folder)
    log['folders'] = [one for one in log['folders'] if os.path.isdir(one)]
