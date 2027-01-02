"""The choice to count here, the window's source and the counter's own job."""
import contextlib
import errno
import fcntl
import json
import os
import secrets
import re
import stat
import time

from bldlib import changes, services, store
from bldlib.counter import ANSWERS_LIMIT

EXPLAIN = ('Counts tokens, code and changes. To do that, it reads Claude Code and Codex chats, plus Gemini chats if selected in setup, on this computer. '
           'bld keeps numbers, project names and one-way hashes, no chat text, and nothing is sent away')
PRIVACY = ('Telemetry reads Claude Code and Codex chats, plus Gemini chats if selected in setup, and projects on this computer. '
           'It keeps numbers, project names and one-way hashes, and sends nothing away.')
SYSTEM = 'cockpit-system'
GROUP = 'Telemetry'
RETRY = 'Telemetry did not start. Run: bld telemetry on'
RETRY_OFF = 'Telemetry could not finish switching off. Run: bld telemetry off'


def folder():
    return os.path.join(store.home(), 'telemetry')


def _text(settings):
    return json.dumps(settings, ensure_ascii=False, indent=2) + '\n'


def window(text, on, log):
    """Return the window text and the note undo needs. An owner's source always wins."""
    note = log.get('telemetry', {})
    if not on and not note:
        return text, None
    settings = json.loads(text)
    cockpit, extensions = settings.get('cockpit', {}), settings.get('extensions', {})
    if not isinstance(cockpit, dict) or not isinstance(extensions, dict) or not isinstance(extensions.get('enable', []), list):
        raise store.Refused('settings', 'The window settings cannot be read. Run: bld setup')
    enabled = extensions.get('enable', [])
    if not all(isinstance(name, str) for name in enabled):
        raise store.Refused('settings', 'The window needs a list of extension names. Run: bld setup')
    source = cockpit.get('telemetry')
    if on:
        home, base = os.path.realpath(os.path.expanduser('~')), os.path.realpath(store.home())
        if os.path.commonpath([base, home]) != home or base == home:
            raise store.Refused('outside', 'Telemetry needs bld’s folder inside your home folder so the window can read the summary. Leave Telemetry off here.')
        if 'telemetry' in cockpit and (not note or source != note['source']):
            raise store.Refused('own_source', 'Your window already has its own Telemetry source. bld cannot switch Telemetry on beside it. Leave Show Telemetry unticked.')
        if not note:
            note = {'added': SYSTEM not in enabled, 'missing': [key for key in ('cockpit', 'extensions') if key not in settings],
                    'no_list': 'enable' not in extensions}
            if text != _text(settings):  # Keep the owner's formatting only for an otherwise unchanged file.
                note['before'] = text
        source = {'summary': os.path.join(os.path.relpath(base, home), 'telemetry/summary.json')}
        if not re.fullmatch(r'[\w.-][\w. /-]{0,200}', source['summary'], re.ASCII):  # The window reads no other path.
            raise store.Refused('outside', 'Telemetry cannot be shown from this bld folder. Below your home folder its path may hold only plain letters, digits, spaces and . _ - and at most 178 characters. Leave Telemetry off here.')
        settings.setdefault('cockpit', {})['telemetry'] = source
        if SYSTEM not in enabled:
            names = [*enabled, SYSTEM]
            settings.setdefault('extensions', {})['enable'] = sorted(names) if enabled == sorted(enabled) else names
        return _text(settings), {**note, 'source': source}
    if 'telemetry' in cockpit and source != note['source']:
        return text, None  # The owner put a source there and needs the extension.
    if source == note['source']:
        del cockpit['telemetry']
    if note['added'] and 'telemetry' not in cockpit and SYSTEM in enabled:
        enabled.remove(SYSTEM)
        if not enabled and note['no_list']:
            del extensions['enable']
    for key in note['missing']:
        if not settings.get(key):
            settings.pop(key, None)
    if 'before' in note and _text(json.loads(note['before'])) == _text(settings):
        return note['before'], None
    return _text(settings), None


@contextlib.contextmanager
def _directory():
    fd = os.open(folder(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def _off(fd):
    # During a deletion that broke off even the off marker can be gone.
    try:
        active = os.stat('on', dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    try:
        os.stat('off', dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return not stat.S_ISREG(active.st_mode)


def _mark(fd, name, other):
    for marker in (name, other):
        with contextlib.suppress(FileNotFoundError):
            if not stat.S_ISREG(os.stat(marker, dir_fd=fd, follow_symlinks=False).st_mode):
                raise store.Refused('changed_now', f'Check the markers in {folder()} before trying again.')
    temporary = '.switch-' + secrets.token_hex(8)
    os.close(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd))
    os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(other, dir_fd=fd)
    store.to_disk(fd)


def _identity(fd):
    return os.fstat(fd).st_ino  # A Mac can number its drives anew when it starts.


def _ours(log, fd):
    number = log.get('telemetry', {}).get('folder')
    return type(number) is int and number > 0 and number == _identity(fd)


def begin(log, note):
    """Note ownership before the settings or job can be left half written."""
    try:
        os.mkdir(folder(), mode=0o700)
        made = True
    except FileExistsError:
        made = False
    store.private(folder(), 'folder')
    with _directory() as fd:
        if not made and not _ours(log, fd):
            raise store.Refused('in_use', 'The telemetry folder is already in use. Move it aside before switching Telemetry on.')
        log['telemetry'] = {**note, 'folder': _identity(fd)}
    log['made'] = sorted({*log.get('made', []), 'telemetry'})  # Older setups did not reserve this name.
    changes.remember(log)


def start(log):
    with _directory() as fd:
        if not _ours(log, fd):
            raise store.Refused('changed_now', 'The telemetry folder changed. Check it before running: bld telemetry on')
        _mark(fd, 'on', 'off')
    services.start_telemetry()


def mark(log):
    """Keep a late start from counting, even if power goes off before the job is removed."""
    try:
        info = os.lstat(folder())
    except FileNotFoundError:
        return
    if stat.S_ISDIR(info.st_mode):
        with _directory() as fd:
            if _ours(log, fd):
                _mark(fd, 'off', 'on')
                return os.fstat(fd)
    print(f'bld cannot tell that it made {folder()}, so it left it alone.')


def remove(marked):
    if not marked:
        return
    with _directory() as fd:
        if not os.path.samestat(marked, os.fstat(fd)) or not _off(fd):
            raise store.Refused('changed_now', 'The telemetry folder changed. Check it before running: bld telemetry off')
        until = time.monotonic() + 5  # launchd can return before the last count has ended.
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise store.Refused('counting', 'Telemetry is finishing its last count. Wait a minute and run: bld telemetry off')
                time.sleep(0.1)
        if not os.path.samestat(marked, os.lstat(folder())):
            raise store.Refused('changed_now', 'The telemetry folder changed. Check it before running: bld telemetry off')
        names = {'on', 'off', 'lock', 'summary.json', 'tokens.json', 'repos.json'}
        with os.scandir(fd) as entries:
            for entry in entries:
                temporary = re.fullmatch(r'\.new-[0-9a-f]{24}|\.switch-[0-9a-f]{16}', entry.name)
                if (entry.name in names or temporary) and entry.is_file(follow_symlinks=False):
                    os.unlink(entry.name, dir_fd=fd)
        if not os.path.samestat(marked, os.lstat(folder())):
            raise store.Refused('changed_now', 'The telemetry folder changed. Check it before running: bld telemetry off')
        try:
            os.rmdir(folder())
        except OSError as error:
            if error.errno != errno.ENOTEMPTY:
                raise
            print(f'bld left your other files in {folder()}.')


def stop(log, temporary=False):
    """Disable counting first. Leave the job files and journal for a retry on failure."""
    from bldlib import setup
    marked, problem = None, None
    try:
        marked = mark(log)
    except (OSError, store.Refused):
        problem = f'bld could not mark {folder()} as off.'
    if not marked:
        try:
            answers = setup._answers()
            if answers.get('telemetry'):
                setup._write_answers({**answers, 'telemetry': False})
        except (OSError, store.Refused):
            problem = 'bld could not switch off counting in settings.json.'
    try:
        if temporary or any(map(services.telemetry_job, log['paths'])):
            services.stop_telemetry(disable=not temporary)
    except (OSError, store.Refused):
        return 'The Telemetry job did not stop.'
    if not temporary:
        try:
            remove(marked)
        except (OSError, store.Refused):
            return f'bld could not remove the counts in {folder()}.'
    return problem


def forget(log):
    if log.pop('telemetry', None):
        changes.remember(log)


def _read(path):
    """Never wait on a pipe or read through a link in place of settings."""
    with open(path, 'rb', opener=lambda name, flags: store.no_wait(name, flags | os.O_NOFOLLOW)) as file:
        data = file.read(ANSWERS_LIMIT + 1)
    if len(data) > ANSWERS_LIMIT:
        raise store.Refused('settings', 'Settings exceed 1 MB. Make them smaller and run: bld setup')
    return data.decode()


def unplaced():
    """A line about places that the owner added to the window without a folder, so nothing can be counted for them by name."""
    try:
        places = json.loads(_read(os.path.join(store.home(), 'project/.ultimate/settings.json')))['cockpit']['places']
        number = sum(not one.get('repo') for one in places)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, store.Refused):
        return ''
    return f'{number} project{"s have" if number > 1 else " has"} no folder in the window settings, so work there counts as Other.' if number else ''


def _count():
    if not os.path.lexists(folder()):
        return
    try:
        with _directory() as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if _off(fd) or not os.path.samestat(os.fstat(fd), os.lstat(folder())):
                return
            if not _ours(json.loads(_read(os.path.join(store.home(), 'setup.json'))), fd):
                return
            answers = json.loads(_read(os.path.join(store.home(), 'settings.json')))
            if answers.get('telemetry') is not True or answers.get('only_joined'):
                return
            from bldlib import counter
            counter.count(fd)
    except Exception:  # Even an exception's words could come from a chat.
        return 1


def status(answers):
    from bldlib import check
    if answers.get('telemetry') is not True or answers.get('only_joined'):
        return check.found(GROUP, 'working', 'Off.')
    last = ''
    try:
        with _directory() as fd:
            if _off(fd):
                return check.found(GROUP, 'broken', 'Telemetry stopped before it could finish switching off.', 'Run: bld telemetry off')
            if 'summary.json' not in os.listdir(fd) and 0 <= time.time() - os.stat('on', dir_fd=fd, follow_symlinks=False).st_mtime < 400:  # One run may meet setup at work and leave it to the next.
                return check.found(GROUP, 'working', 'On. The first count comes within about five minutes.')
            info = os.stat('summary.json', dir_fd=fd, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                last = ' Last counted ' + time.strftime('%Y-%m-%d %H:%M %Z', time.localtime(info.st_mtime)) + '.'
                if 0 <= time.time() - info.st_mtime <= 3 * 300:  # Allow two missed runs.
                    return check.found(GROUP, 'working', 'On.' + last)
    except (OSError, ValueError, OverflowError):
        pass
    return check.found(GROUP, 'broken', 'On, but not counting.' + last, 'Wait five minutes. If this stays, run: bld telemetry on')


def _write_window(log, on):
    path = os.path.join(store.home(), 'project/.ultimate/settings.json')
    if not on and not log.get('telemetry'):
        return
    if not os.path.lexists(path) and not on:
        return
    if changes.place(path) != os.path.join(os.path.realpath(store.home()), 'project/.ultimate/settings.json') or os.path.islink(path) or not os.path.isfile(path):
        raise store.Refused('settings', 'The window settings are missing or damaged. Run: bld setup')
    before = _read(path)
    changes.read_json(path)  # As in setup, refuse duplicate keys before writing.
    text, note = window(before, on, log)
    if on:
        begin(log, note)
    if text != before:
        if _read(path) != before:
            raise store.Refused('changed_now', 'The window settings changed meanwhile. Run the same command again.')
        changes.write(path, text)


def undo(log, problem):
    _write_window(log, False)
    if not problem:
        forget(log)


def plan_jobs(answers, log):
    files = services.telemetry_files([one['folder'] for one in answers['projects']])
    return [changes.finish(dict(group=GROUP, kind='file', path=path, value=text), log) for path, text in files.items()]


def _switch(answers, log, on):
    from bldlib import setup
    if on:
        plan = plan_jobs(answers, log)
        _write_window(log, True)
        for change in plan:
            if change['now'] != change['after']:
                changes.make(change, log)
        setup._write_answers({**answers, 'telemetry': True})
        start(log)
    else:
        problem = stop(log)
        setup._write_answers({**answers, 'telemetry': False})
        _write_window(log, False)
        if problem:
            raise store.Refused('telemetry', problem + ' Run again: bld telemetry off')
        jobs = list(filter(services.telemetry_job, log['paths']))
        for path in jobs:
            problem, note = changes.put_back(path, log)
            if problem:
                raise store.Refused('service', problem)
            if note:
                print(note)
        if jobs:
            services.forget()
        forget(log)


def command_telemetry(arguments):
    if arguments == ['count']:
        return _count()
    from bldlib import setup
    if not arguments:
        setup._print([status(setup._settings())])
        print('\n'.join(filter(None, (PRIVACY, unplaced()))))
        return
    if arguments not in (['on'], ['off']):
        raise store.Refused('usage', 'Run: bld telemetry [on | off]')
    on = arguments == ['on']
    setup._only_owner('bld telemetry ' + arguments[0])
    with changes.alone():
        answers, log = setup._settings(), changes.journal()
        if on:
            print(PRIVACY)
            if not setup._yes('Show Telemetry?', 'n'):
                print('Nothing was changed.')
                return
        store.stopped = 'Run again: bld telemetry ' + arguments[0]
        try:
            _switch(answers, log, on)
        except OSError:
            raise store.Refused('telemetry', 'The files for Telemetry could not be changed. Check the disk and folder permissions. ' + store.stopped) from None
    print('\n'.join(filter(None, ('Telemetry is ' + arguments[0] + '. Reload the window if it has not changed.', on and unplaced()))))
