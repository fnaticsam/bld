"""Setting bld up, looking at it, and taking it away again.

Setup asks, reads every settings file it would touch, shows each change and only then writes. Undo puts everything back.
"""
import contextlib
import functools
import ipaddress
import json
import os
import re
import secrets
import select
import shlex
import signal
import socket
import sqlite3
import stat
import sys
import time
import types
import urllib.parse

from bldlib import changes, check, codex, lanes, messages, phone, procs, questions, services, store, telemetry, ultimate

# The window has a repository of its own. Each release of bld names the exact commit that belongs to it.
WINDOW_SOURCE = 'https://github.com/fnaticsam/bld-window'
PROGRAM_SOURCE = 'https://github.com/fnaticsam/bld'  # Where another computer gets bld from.
WINDOW_COMMIT = '8147ff80e36896a1ac768b0e645ce2cbc7cf1a54'
COLORS = '#7341ce', '#2f7d5b', '#b4541a', '#2563a8', '#a8326b', '#7a6a12'
# Everything bld makes in its own folder: by setup, by its commands, and what the person may want to keep.
FOLDERS = 'program', 'window', 'project', 'user', 'backups', 'pictures', 'computers', 'seals', 's', 'telemetry', 'gemini', 'lane-starts'
KEEPS = 'notebook.sqlite3', 'notebook.sqlite3-wal', 'notebook.sqlite3-shm', 'errors.log', 'pictures'
LAST = 'backups', 'settings.json', 'program', 'setup.json'  # Undo needs these to go on after a failure.
NAMES = {*FOLDERS, *KEEPS, *LAST, 'window.log', 'cards-read', 'codex-answers', 'codex-read', 'lanes', 'main.json', 'main.word', 'far.log', 'far.log.old', 'far.lock'}
SKILLS = {  # Each skill's name, its folder in the program, and what it does.
    'grill-me': ('skills/grill-me', 'asks you the few questions that decide a build, before work starts'),
    'quiet-ui': ('skills/quiet-ui', 'makes screens calmer, without losing their charts, colour or character'),
    'proto-feedback': ('skills/proto-feedback-kit/skills/proto-feedback', 'pins comments on a clickable prototype, and turns them into its next version'),
}
SHARED, CLAUDE, ULTIMATE = 'bld', 'Claude Code', 'Ultimate'
# Where people keep their projects, in their home. In the second row macOS asks for permission first, so setup never looks there.
USUAL = 'projects', 'Projects', 'code', 'Code', 'dev', 'src', 'work', 'repos', 'git', 'GitHub', 'Developer'
CLOSED = 'Documents', 'Desktop', 'Downloads', 'Library', 'Pictures', 'Music', 'Movies', '.Trash'
TEMPORARY = '/tmp', '/private/tmp', '/var/tmp', '/var/folders', '/private/var', '/dev/shm'
MOST = 15  # So many projects are listed.


# Where things are

def _in_home(*parts):
    return os.path.join(os.path.realpath(store.home()), *parts)


def _claude(*parts):
    return os.path.join(os.environ.get('CLAUDE_CONFIG_DIR') or os.path.join(os.path.expanduser('~'), '.claude'), *parts)


def _ultimate(*parts):
    return os.path.join(os.environ.get('ULTIMATE_USER_HOME') or os.path.expanduser('~'), '.ultimate', *parts)


def _project_settings(folder):
    path = os.path.join(folder, '.ultimate/settings.json')
    real = os.path.realpath(path)
    if not real.startswith(os.path.join(folder, '')):
        raise changes.unclear(path, f'it is a link to {real}, outside its project. Put a file of its own there.')
    return real


# What is bld's

def _is(name):
    """Whether the thing at a name of bld's has the form that bld gives it. bld makes no links there."""
    mode = os.lstat(_in_home(name)).st_mode
    if name == 'pictures' and stat.S_ISDIR(mode):  # Made later than setup, so somebody else could have made it: bld names each picture by its hash.
        return all(re.fullmatch(r'[0-9a-f]{64}(\.\d+)?', one) and stat.S_ISREG(os.lstat(_in_home(name, one)).st_mode) for one in os.listdir(_in_home(name)))
    return stat.S_ISDIR(mode) if name in FOLDERS else stat.S_ISREG(mode)


def _own_notebook():
    """Whether bld was here before: its commands work without setup, and undo can leave the notebook."""
    try:
        store.private(_in_home('notebook.sqlite3'), 'file')
        db = sqlite3.connect(f'file:{urllib.parse.quote(_in_home("notebook.sqlite3"))}?mode=ro', uri=True)
        try:
            return {'lanes', 'sessions', 'items'} <= {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            db.close()
    except (OSError, sqlite3.Error, store.Refused):
        return False


def _own_errors():
    """Whether `errors.log` holds only lines as `store.note_error` writes them, with one of the places that call it."""
    places = r'claude agents|lanes|computers|window|answer|lane-message|lane-question|leave|far|far\.log|(check|hook) .+'
    try:
        if not _is('errors.log'):  # Opening a pipe would wait for ever.
            return False
        with open(_in_home('errors.log'), encoding='utf-8') as file:
            return all(re.fullmatch(rf'\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{{3}}Z ({places}) \w+ \S*\n', line) for line in file)
    except (OSError, ValueError):
        return False


def _own_user():
    """Whether `user` is a window's own home that an undo left: nothing but the links and the folder that bld puts there."""
    home = _in_home('user')
    if not _is('user') or not set(os.listdir(home)) <= {'.claude', '.codex', '.ultimate', 'bin'}:
        return False
    links = [os.path.join(home, name) for name in ('.claude', '.codex', '.ultimate/projects')]
    links += [os.path.join(home, 'bin', name) for name in (os.listdir(home + '/bin') if os.path.isdir(home + '/bin') else [])]
    return all(os.path.islink(one) or not os.path.exists(one) for one in links)


def _free(path):
    """This name, or the first with a number that nothing has yet: what somebody kept there from before must stay."""
    return next(name for name in (path, *(f'{path}-{one}' for one in range(2, 1000))) if not os.path.lexists(name))


def _mcp_files(here):
    return {name for name in here if (name == 'mcp.json' or re.fullmatch(r'mcp-(\.names|\w[\w.-]{0,39})\.lock', name)) and _is(name)}


def _own_names(log):
    """The names in bld's folder that are bld's, for the journal: what it noted before, and each one that is still free.

    A folder that someone uses for other things is refused, because undo deletes these names."""
    made, here = set(log.get('made', [])) & NAMES, set(os.listdir(_in_home())) if os.path.isdir(_in_home()) else set()
    if 'setup.json' in here:
        others = (here & NAMES) - made
    else:
        made = set()
        if _own_notebook():
            made = {name for name in here & {*KEEPS, 'cards-read', 'codex-answers', 'codex-read', 'lanes'} if (lanes.own_server() if name == 'lanes' else _is(name))}
            made.update(_mcp_files(here))
        others = here - made
        if 'user' in others and _own_user():
            made, others = made | {'user'}, others - {'user'}
    others.discard('telemetry')  # The switch checks its own folder and never removes a stranger's.
    if 'errors.log' in others and _own_errors():  # Also written before there is a journal: when the look for lanes in a first setup fails.
        made, others = made | {'errors.log'}, others - {'errors.log'}
    if others:
        old = _free(_in_home() + '-old')
        raise store.Refused('folder_in_use', f'{_in_home()} holds things that this setup did not make: {", ".join(sorted(others))}. An earlier undo may have left them. '
                                             f'Move them away with: mkdir {shlex.quote(old)} && mv {" ".join(shlex.quote(_in_home(one)) for one in sorted(others))} {shlex.quote(old)}\n'
                                             + (GONE.format(shlex.quote(old + '/program/bld')) + '\n' if 'program' in others and _source() == os.path.realpath(_in_home('program')) else '')
                                             + (f'Or leave them there, but then run first: {_command()} leave. Else another computer may still come in through that folder, also when a bld in a new one says that nobody can. After that set BLD_HOME to a new folder.'
                                                if os.path.lexists(_in_home('main.json')) else 'Or set BLD_HOME to a new folder.') + ' Then run bld setup again.')
    return sorted(made | (NAMES - here))


def _window_data():
    return os.path.join(os.path.realpath(_ultimate('projects')), os.path.basename(services.data(_in_home('project'))))


def _is_window_data(path):
    """Whether this very folder, reached by no link, says that it belongs to the window's project."""
    if not os.path.isdir(path) or os.path.realpath(path) != path:
        return False
    try:
        root = changes.read_json(os.path.join(path, 'project.json')).get('root')
        return isinstance(root, str) and os.path.realpath(root) == _in_home('project')
    except (store.Refused, ValueError):  # A path with a NUL character is none.
        return False


GONE = 'After that the command bld is not found. Until setup is done, use this in its place: {}'


def _command():
    """How the person starts bld now: before setup only from the folder it came in."""
    return 'bld' if os.path.exists(os.path.join(os.path.expanduser('~'), '.local/bin/bld')) else './bld'


# Who asks

def _only_owner(command, harmless=False):
    """An agent could answer every question itself, so these commands need a person's own terminal. A `harmless` one goes on when the notebook cannot be read."""
    if os.path.isdir(store.home()) and not os.access(store.home(), os.X_OK):  # With no more than that right main can come in, so then `bld leave` goes on.
        raise store.Refused('unseen', f'{store.home()} is closed, so bld cannot see who is let in here, and changed nothing. Run: chmod u+rwx {shlex.quote(store.home())}\n'
                            'Then run at once: bld leave. Until then a computer that was let in there can come in again.' + f'\nThen run: {command}' * (not harmless))
    right = phone._typed_by_a_person()
    if right and os.path.lexists(_in_home('notebook.sqlite3')):
        fault = '' if harmless else _notebook_fault()  # Else the command would end in the middle.
        if fault:
            raise store.Refused('damaged', f'{fault}\nThen run: {command}')
        try:
            with store.notebook() as db:
                right = questions._by_owner(db)
        except (OSError, sqlite3.Error, store.Refused):  # Only the notebook: who asks is known by then, or is a no.
            if not harmless:
                raise
    if not right:
        raise store.Refused('owner_only', f'Only you can do this. Open a new window of your terminal program, outside tmux and without an agent in it, and run: {command}')


def _notebook_fault():
    """What the person must do before the notebook can be used again, or nothing: then it is at most busy, which passes."""
    path = _in_home('notebook.sqlite3')
    if not os.access(_in_home(), os.R_OK | os.W_OK | os.X_OK):
        return f'bld cannot write in its folder. Run: chmod u+rwx {shlex.quote(_in_home())}'
    try:
        with store.notebook() as db:
            whole = db.execute('PRAGMA quick_check(1)').fetchone()[0] == 'ok'
    except store.Refused as error:
        return str(error)
    except sqlite3.Error as error:
        whole = isinstance(error, sqlite3.OperationalError)
    if not all(os.access(one, os.R_OK | os.W_OK) for one in (path, path + '-wal', path + '-shm') if os.path.exists(one)):  # SQLite gives the other two its rights.
        return f'bld cannot write in its notebook. Run: chmod u+rw {shlex.quote(path)}*'
    if whole:
        return ''
    here, there = shlex.quote(_in_home()), shlex.quote(_free(_in_home() + '-damaged'))
    before = os.path.exists(_in_home('settings.json'))  # Until setup has written its answers nobody can have sent anything.
    return (f'The notebook of bld is damaged. Move it away: mkdir {there} && mv {here}/notebook.sqlite3* {there}'
            + '\nAfter that bld does not know what was sent before. Look in the chat before you send something again.' * before)


# Finding projects

def _line(text):
    """A name or path as one line for the terminal, with a mark for each character that hides or moves something."""
    return re.sub('[\n\t]', '\N{REPLACEMENT CHARACTER}', store.shown(text))


def _apart():
    """The folders in which setup looks for no project: closed ones, temporary ones, other disks, and bld itself."""
    homes = {os.path.expanduser('~'), os.path.realpath(os.path.expanduser('~'))}
    return [os.path.join(home, name) for home in homes for name in CLOSED] + [
        *TEMPORARY, os.environ.get('TMPDIR') or '/tmp', '/Volumes', _in_home(), os.path.dirname(os.path.dirname(os.path.realpath(__file__)))]


def _open(folder, apart):
    """Whether setup may look into a folder. It compares names only, because a look is what macOS asks about. Capitals do not count there."""
    return not any(os.path.join(path, '').lower().startswith(os.path.join(one, '').lower()) for path in (folder, os.path.realpath(folder)) for one in apart)


def _claude_projects():
    """{folder: when it was last used} from Claude Code's own list of projects, the last used first. Nothing else is taken from that file."""
    try:
        projects = changes.read_json(os.path.join(os.environ.get('CLAUDE_CONFIG_DIR') or os.path.expanduser('~'), '.claude.json')).get('projects')
    except store.Refused:
        return {}

    def used(folder):
        when = projects[folder].get('lastStartTime') if isinstance(projects[folder], dict) else 0
        return when if type(when) in (int, float) else 0
    return {one: used(one) for one in sorted(filter(os.path.isabs, projects), key=used, reverse=True)} if isinstance(projects, dict) else {}


def _children(folder, apart):
    try:
        return [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if name[0] != '.'] if _open(folder, apart) else []
    except OSError:
        return []


def _find_projects(chosen):
    """The folders chosen before, then every other project that setup finds by itself. A linked worktree has a file .git, and is none."""
    apart, home = _apart(), os.path.expanduser('~')
    try:
        here = [os.getcwd()]
    except OSError:
        here = []  # Somebody deleted it.
    usual = [one for one in _children(home, apart) if os.path.basename(one) in USUAL]
    found, seen = list(chosen), [os.stat(one) for one in (home, *chosen) if os.path.isdir(one)]
    seen = {(one.st_dev, one.st_ino) for one in seen}  # On a Mac one folder answers to projects and to Projects.
    for folder in list(_claude_projects()) + here + [one for place in here + usual for one in _children(place, apart)]:
        try:
            real = os.path.realpath(folder)
            real.encode()  # The settings could not hold another name.
            if _open(folder, apart) and os.path.isdir(os.path.join(real, '.git')):
                same = os.stat(real)
                if (same.st_dev, same.st_ino) not in seen:
                    seen.add((same.st_dev, same.st_ino))
                    found.append(real)
        except (OSError, ValueError):
            pass  # Not readable, so nothing to offer.
    return found


# Questions

def _ask(text, default, read):
    """Ask until `read` accepts the answer. An empty answer means the default."""
    while True:
        try:
            given = input(f'{text}{f" [{default}]" if default else ""}: ').strip()
        except EOFError:
            raise store.Refused('no_answer', f'This needs your answers, so run it in a terminal. {store.stopped}')
        try:
            return read(given or default)
        except store.Refused as error:
            print(f'  {error}')


def _yes(text, default='y'):
    store.forget_keys()
    return _ask(f'{text} (y/n)', default, lambda given: given.lower() in ('y', 'yes'))


def _parts(text):
    return [one.strip() for one in text.split(',') if one.strip()]


def _ask_folders(before):
    chosen = list(filter(os.path.isdir, before))
    known = _find_projects(chosen)
    listed = known[:max(MOST, len(chosen))]
    if not known:
        example = _line(os.path.join(os.path.expanduser('~'), 'projects/shop'))
        return _ask(f'Your project folders, with commas between them. Write full paths, like {example}', '', _read_folders([], 0))
    _list('Which projects do you want to use with bld? Setup found these:', [(_line(os.path.basename(one)), [_line(one)]) for one in listed])
    if len(known) > len(listed):
        print(f'  and {len(known) - len(listed)} more. For one of those, write its full path.')
    default = ', '.join(str(number + 1) for number in range(len(chosen) or len(known) == 1))
    return _ask('Their numbers or names, with commas between them, or a full path', default, _read_folders(known, len(listed)))


def _read_folders(known, listed):
    """Reads numbers, names and full paths. Only the first `listed` of the known projects have a number that the person saw."""
    def folder(text):
        if text.isdecimal() and 1 <= int(text) <= listed:
            return known[int(text) - 1]
        same = [(number, one) for number, one in enumerate(known, 1) if os.path.basename(one).lower() == text.lower()]
        if len(same) > 1:
            each = ', '.join(f'{number} ({_line(one)})' if number <= listed else _line(one) for number, one in same)
            raise store.Refused('several_projects', f'{len(same)} projects are called {_line(text)}: {each}. Write the number or the full path of the one you mean.')
        if same:
            return same[0][1]
        if '/' not in text and text not in ('.', '..', '~'):
            raise store.Refused('no_project', f'No project here is called {_line(text)}. ' + ('Choose a number from the list, or write a full path.' if known else 'Write its full path.'))
        path = os.path.realpath(os.path.expanduser(text))
        if not os.path.isdir(path):
            raise store.Refused('no_folder', f'There is no folder {_line(path)}. Write its full path.')
        return path

    def read(text):
        folders = [folder(one) for one in _parts(text)]
        if not folders:
            raise store.Refused('no_folder', 'Choose at least one project: a number from the list, or a full path.' if known else 'Name at least one project folder.')
        return list(dict.fromkeys(folders))
    return read


def _read_agents(text):
    return _agents(one.lower() for one in _parts(text))


def _agents(names):
    agents = list(dict.fromkeys(names))
    if 'gemini' in agents and not services.program('gemini'):
        raise store.Refused('no_gemini', 'Install Gemini CLI first, or leave Gemini out of setup.')
    if 'codex' in agents and not services.program('codex'):
        raise store.Refused('no_codex', 'bld cannot find Codex on this computer. Install it first, or choose claude, ultimate, or both.')
    if not agents or not set(agents) <= set(lanes.AGENTS):
        raise store.Refused('no_agent', 'Choose claude, ultimate, codex or gemini. Separate names with commas.')
    return agents


def _read_port(taken):
    def read(text):
        if text == '-':
            return None
        if not text.isdecimal() or not 1024 <= int(text) <= 65535 or int(text) in taken:
            raise store.Refused('bad_port', 'Write a number from 1024 to 65535 that no other project here has, or - for none.')
        return int(text)
    return read


def _read_login(text):
    if not re.fullmatch(r'\S+@\S+', text):
        raise store.Refused('bad_login', 'Write the login that Tailscale shows for you, like you@example.com or you@github.')
    return text


def _list(text, known):
    print('\n' + text)
    number = 0
    for name, places in known:
        if places:
            number += 1
            print(f'  {number}  {name}  {", ".join(places)}')
        else:
            print(f'     {name}')


def _device_order(devices, known):
    order = {address: n for n, (_, addresses) in enumerate(known) for address in addresses}
    return sorted(devices, key=lambda one: order.get(check.plain(one), len(known)))


NOT_NAMED = ('Tailscale does not say which addresses this computer has. Without them bld takes no new device and no new computer: one that runs agents could answer in your name. '
             'Nothing was written. Start Tailscale and sign in, then try again. Or go on without it now and add it later: a phone with bld phone add, a computer with bld computers add.')


def _not_here(devices, old, status, fleet=None):
    """Refuse a list of devices that holds this computer, and anything new while Tailscale does not say which addresses that has. Every way to a device or a computer asks this.
    (whether the rest of the list must be compared too, whether something new comes in). Only taking something off is never refused."""
    before, pairs = set(map(check.plain, old.get('devices', []))), [{(check.plain(one['id']), one['ssh']) for one in some} for some in (old.get('fleet', []), old.get('fleet', []) if fleet is None else fleet)]
    now = set(map(check.plain, devices))
    more, less = now - check.whole(before, status) or pairs[1] - pairs[0], before - now or pairs[0] - pairs[1]
    known = bool(check.own(status))
    if more and not known:
        raise store.Refused('no_tailscale', NOT_NAMED)
    look = bool(more or known and not less)
    mine = look and check.here(devices, status)
    if mine:
        raise store.Refused('this_computer', f'{", ".join(mine)} is this computer. Agents run here, so it may never be an allowed device. Leave it out. If it is on the list already, take it off with: bld setup')
    return look, bool(more)


def _read_devices(known, old, status):
    def read(text):
        addresses = []
        for one in _parts('' if text == '-' else text):
            if one.isdecimal() and 1 <= int(one) <= len(known):
                addresses += known[int(one) - 1][1]
                continue
            try:
                one = check.plain(str(ipaddress.ip_address(one)))
                whole, held = next((there for _, there in known if one in there), [one]), {*map(check.plain, old.get('devices', [])), *(_let_in_now() or ())}
                addresses += [other for other in whole if other in held or one not in held]  # It stands for its whole device. Of a saved one nothing new comes in.
            except ValueError:
                raise store.Refused('bad_device', f'"{one}" is no number from the list and no address.')
        addresses = list(dict.fromkeys(addresses))
        _fleet({}, old, addresses, status)  # Here already, so that a wrong one can be left out at once.
        _listed(addresses, [one for _, there in known for one in there], old)
        return addresses
    return read


def _port_of(folder):
    try:
        port = changes.read_json(_project_settings(folder)).get('port')
    except store.Refused:
        return None  # The plan reads this file again, and says what is wrong with it.
    return port if type(port) is int else None


def _free_port(first, taken):
    while first in taken or check.used(first):
        first += 1
    return first


# What there is to choose from, and what was chosen

NOTHING = re.compile(r'\bNothing was (written|changed)\.\s?|, so nothing was (written|changed|done)(?=\.)')  # Not true any more once a device was taken off.


class Finder:
    """What setup finds on this computer, in the form that its page shows. `listed` holds each folder it named, at the place where its links led then: the page can choose no other."""

    def __init__(self, old, log=None):
        self.old, self.log, self.listed = old, changes.journal() if log is None else log, set()
        self.pairs, self.named = {}, {}  # The rows that Tailscale does not name now, with their addresses; what it named once in this setup.
        self.first, self.chosen, self.kept, self.gone, self.unsure = {}, None, None, [], ''  # Each device's address on the page; the devices with which the person went on; those at the last no, only for the words; the addresses that this run took off.

    def still_listed(self, malformed=False):  # One that was taken off does not come back by itself, also when that broke off before the saved answers.
        listed = _let_in_now()
        if malformed and listed is not None:
            return listed
        return self._whole([one for one in self.old.get('devices', []) if listed is None or check.plain(one) in listed], listed)

    def off(self, chosen):  # The old addresses that the person did not choose again, and what else the window lets in of the same devices.
        return self._whole([one for one in map(check.plain, self.old.get('devices', [])) if chosen is not None and not self._again(one, chosen)], self.left(chosen))

    def left(self, chosen):  # What the window lets in now and the person did not choose. Without its list, what was saved.
        listed = _let_in_now()
        return [one for one in (map(check.plain, self.old.get('devices', [])) if listed is None else listed) if chosen is not None and not self._again(one, chosen)]

    def _whole(self, some, listed):  # With every address there of the same devices, as far as Tailscale named them in this setup.
        return some + [one for one in listed or () if one not in some and self.first.get(one, one) in [self.first.get(other, other) for other in some]]

    def _again(self, one, chosen):  # The page names a device by its first address.
        return self.first.get(one, one) in [self.first.get(other, other) for other in map(check.plain, chosen or [])]

    @property
    def told(self):
        """Who is out by this run, as it is now: one that was chosen again, or let in again meanwhile, is not named."""
        listed = _let_in_now()
        out = [one for one in self.gone if one not in (listed or ()) and not self._again(one, self.chosen)]
        if out and listed is None:
            return f'bld took this off: {self.names(out)}. But it cannot read the list of the window now to make sure. Look with: bld check.'
        return f'Taken off: {self.names(out, listed)}. From now on bld refuses what they ask or send.{self.unsure}' if out else ''

    @property
    def also(self):  # Whom this run could not know to be one of those, or another command let in.
        rest = [one for one in self.left(self.chosen) if one not in self.off(self.chosen)]
        return f' Still let in: {self.names(rest)}.' if rest else ''

    def names(self, off, listed=()):  # A device of which one address is still `listed` is not named as a whole.
        names = {check.plain(address): _line(name) for name, addresses in check.own_devices(check.tailscale('status', '--json')) if not set(addresses) & set(listed) for address in addresses}
        return ', '.join(dict.fromkeys(names.get(one, _line(one)) for one in off))

    def kept_in(self, rest):  # After a no or a Ctrl-C. An earlier round on the page, or a run that broke off, can have taken some of them off already.
        still = self.left(self.kept if self.chosen is None else self.chosen)
        return f'Still let in: {self.names(still)}; {rest[:1].lower()}{rest[1:]}' if still else rest

    def take_off(self):
        """Take them off and do nothing else, or refuse. Both lists are read anew, so what another command changed in them stays. The window's own comes first, because that one lets devices in."""
        path, off, stay = _in_home('project/.ultimate/settings.json'), self.off(self.chosen), lambda devices: [one for one in devices if check.plain(one) not in off]
        if not off:
            return
        try:
            with changes.alone():
                listed, settings = window_devices(), changes.read_json(path)
                assert listed is not None, _damaged(path)  # Without its file the window may let in every device of the owner.
                sure = stay(listed) == listed or changes.write(path, json.dumps({**settings, 'cockpit': {**settings['cockpit'], 'devices': stay(listed)}}, ensure_ascii=False, indent=2) + '\n')
                if stay(listed) != listed:
                    self.gone += off
                    self.unsure = self.unsure if sure else ' But the disk did not confirm it: after a power cut it could come in again. Look then with: bld check.'
                    store.stopped = f'Taken off: {", ".join(off)}.'
                with contextlib.suppress(Exception):  # They are out already, and `still_listed` makes up for it.
                    _write_answers({**_answers(), 'devices': stay(_answers()['devices'])})
                    self.old['devices'] = stay(self.old['devices'])  # This run knows its own change, and still sees one by another command.
        except Exception as error:
            raise store.Refused('still_in', f'STILL let in: {self.names(off)}. bld could not take that off the list of the window. To shut it out now, remove it in Tailscale. This is why: {error}') from None
        store.stopped = self.told or store.stopped  # The names only now: a Tailscale that is slow to answer holds up nothing.

    def anyway(self, error):
        """Whatever stops setup once the person went on from the devices keeps none in that they took off. Returns the error to go on with, which says what became of them."""
        if self.chosen is None or getattr(error, 'code', None) in ('no_answer', 'still_in') or isinstance(error.__cause__, KeyboardInterrupt):
            said = str(error) if self.chosen is None and getattr(error, 'code', None) != 'no_answer' else self.kept_in(str(error))
            return error if said == str(error) else store.Refused('still_in', said)
        try:
            self.take_off()
        except store.Refused as still:
            return store.Refused('still_in', f'{still}{self.also}\n{error}')  # The page has words of its own for other codes.
        said = self.told
        return store.Refused('taken_off', f'{said}{self.also} A page that is open there can still show new text until the window restarts. Your other choices were not carried out.\n{NOTHING.sub("", str(error))}') if said else store.Refused('still_in', self.kept_in(str(error))) if self.also else error

    def saved(self):
        """The answers of an earlier setup as the page gives them, or None. A device goes by its first address."""
        if not self.old:
            return None
        projects = [one['folder'] for one in self.old['projects'] if os.path.isdir(one['folder'])]
        self.listed.update(map(os.path.realpath, projects))
        reported = check.my_devices(check.tailscale('status', '--json'))
        malformed = any(one['malformed'] for one in reported)
        self._unseen([one['addresses'] for one in reported if one['addresses']], self.still_listed(malformed))
        return {'projects': projects, 'agents': self.suggested(),
                'devices': list(dict.fromkeys(self.first.get(one, one) for one in map(check.plain, self.still_listed(malformed)))), 'allow': self.old['allow'], 'skills': self.old['skills'],
                'window_starts': self.old.get('window_starts') is True, 'telemetry': self.old.get('telemetry') is True, 'fleet': self.old.get('fleet', [])}

    def tailscale(self):
        status = check.tailscale('status', '--json')
        found = {'is': 'missing', 'login': _line(check.login(status) or '') or None, 'link': None, 'command': None}
        if status.get('BackendState') == 'Running':
            return {**found, 'is': 'on' if status.get('CertDomains') else 'https'}
        if services.program('tailscale') or services.MAC and os.path.exists(check.TAILSCALE_APP):
            link = str(status.get('AuthURL') or '')
            return {**found, 'is': 'signin', 'link': link if re.fullmatch(r'https://login\.tailscale\.com/[A-Za-z0-9/_-]+', link) else None,
                    'command': None if services.MAC else check.typed('up')}
        return {**found, 'command': None if services.MAC else check.private_address({})['fix']}

    def projects(self):
        known, apart = _find_projects([one['folder'] for one in self.old.get('projects', []) if os.path.isdir(one['folder'])]), _apart()
        used = {os.path.realpath(folder): when for folder, when in _claude_projects().items() if _open(folder, apart)}
        self.listed.update(map(os.path.realpath, known))
        # Claude Code writes thousandths of a second.
        return [{'path': one, 'name': _line(os.path.basename(one)), 'short': _line(_short(one)), 'used': used.get(one, 0) // 1000 or None} for one in known]

    def suggested(self):
        agents = self.old.get('agents', [])
        if any(one in agents and not services.program(one) for one in lanes.READ_ONLY):
            there = [one['id'] for one in self.agents() if one['there']]
            return [one for one in agents if one in there] or [one for one in there if one != 'gemini']
        return agents

    def agents(self):
        claude = bool(services.program('claude'))
        return [{'id': 'claude', 'there': claude, 'command': None if claude else 'curl -fsSL https://claude.ai/install.sh | bash'},
                {'id': 'ultimate', 'there': True, 'command': None},
                *[{'id': name, 'there': installed, 'command': None} for name in lanes.READ_ONLY
                  if (installed := bool(services.program(name))) or name in self.old.get('agents', [])]]

    def devices(self):
        """The owner's devices, then the saved ones that Tailscale does not show now."""
        reported = check.my_devices(check.tailscale('status', '--json'))
        mine = [one for one in reported if one['addresses']]
        warning = f' ({check.ADDRESS_UNKNOWN})'
        malformed = any(one['malformed'] for one in reported)
        self.pairs = self._unseen([one['addresses'] for one in mine], self.still_listed(malformed))
        return [{'id': one['addresses'][0], 'name': _line(one['name']) + (warning if one['malformed'] else ''),
                 'system': _line(one['system'])} for one in mine] + [
            {'id': id_, 'name': ' and '.join(some) + (warning if malformed else ''),
             'system': ''} for id_, some in self.pairs.items()]

    def _unseen(self, mine, listed):
        """{id: addresses} of each saved device that is not among these. What Tailscale named once in this setup goes by that, also when it is silent now.
        For the others the order tells: bld saves the IPv4 of a device and right after it the IPv6, as Tailscale gives them."""
        visible = {address: some[0] for some in mine for address in some}
        self.named.update(visible)
        saved = list(dict.fromkeys(map(check.plain, [*self.old.get('devices', []), *listed])))
        pairs, before, still = {}, None, set(map(check.plain, listed))
        for one in saved:
            if one in self.named:
                before = None  # Its neighbours do not belong together.
                if one not in visible:
                    id_ = self.named[one]
                    pairs.setdefault(one if id_ in visible else id_, []).append(one)
            elif before and ':' in one and (one in still) == (before in still):  # One that was taken off does not come back with the other.
                pairs[before].append(one)
                before = None
            else:
                pairs[one], before = [one], None if ':' in one else one
        pairs = {id_: [one for one in some if one in still] or some for id_, some in pairs.items()}  # An address that was taken off does not come back with the rest of its device.
        self.first = {**self.named, **{address: id_ for id_, some in pairs.items() for address in some}}
        return pairs

    def both(self, given):
        """These answers of the page, with both addresses of each device that it showed as such a pair."""
        return {**given, 'devices': [address for one in given['devices'] for address in self.pairs.get(one, [one])]}

    def computers(self):
        """The owner's other computers that could join, then the saved ones that Tailscale does not show now. bld runs on Linux and the Mac."""
        mine = [one for one in check.my_devices(check.tailscale('status', '--json')) if one['addresses'] and one['system'].lower() in ('linux', 'macos')]
        shown = {address for one in mine for address in one['addresses']}
        return [{'id': one['addresses'][0], 'name': _line(one['name']), 'system': _line(one['system'])} for one in mine] + [
            {'id': one['id'], 'name': _line(one['ssh']), 'system': ''} for one in self.old.get('fleet', []) if one['id'] not in shown]

    def folders(self, path):
        """The folders in one folder of the home, for somebody who looks for a project there."""
        home, apart, real = os.path.realpath(os.path.expanduser('~')), _apart(), os.path.realpath(path)

        def allowed(folder):
            inner = os.path.relpath(folder, home)
            return folder == home or not any(one.startswith('.') for one in inner.split(os.sep)) and _open(folder, apart)
        if not allowed(real) or not os.path.isdir(real):
            raise store.Refused('no_folder', f'Setup does not look into {_line(_short(real))}. For a project there, run: {_command()} setup --terminal')
        inside = []
        for one in _children(real, apart):
            try:
                one.encode()
                there = os.path.realpath(one)
                if allowed(there) and there != home and os.path.isdir(there):
                    inside.append({'path': there, 'name': _line(os.path.basename(one))})
            except (OSError, ValueError):
                pass  # Not readable, or a name that the settings could not hold.
        self.listed.update([one['path'] for one in inside] + [real] * (real != home))
        return {'path': real, 'short': _line(_short(real)), 'inside': inside}


def _short(path):
    home = os.path.realpath(os.path.expanduser('~'))
    return '~' + path[len(home):] if (path + '/').startswith(home + '/') else path


@functools.lru_cache(None)
def _release():
    """The window of this run. Asked once, so that all that is shown and written is about the same one."""
    return _window()


def _window_port(old):
    """The port that the window has, unless another program took it while the window was stopped."""
    port = old.get('port')
    return None if port and not services.holds(port) and check.used(port) else port


def _port(folder, old, here, taken):
    """The port to offer for Ultimate in a project, or None where the person wanted none before."""
    before = {one['folder']: one for one in old.get('projects', [])}
    if folder in before and 'ultimate' in old['agents'] and not before[folder]['port']:
        return None
    port = before.get(folder, {}).get('port') or _port_of(folder)
    in_the_way = port and here.get(folder) != port and check.used(port)
    return port if port and port not in taken and not in_the_way else _free_port(4749, taken)


def _running_ports():
    return {one['folder']: one['port'] for one in ultimate.places()}


def _listed(given, known, old):
    """Refuse a new device that is not among these. One that an earlier setup saved stays, also when Tailscale does not list it now."""
    if set(given) - set(known) - set(map(check.plain, old.get('devices', []))):
        raise store.Refused('bad_device', 'Tailscale does not show that device any more. Look again, then choose.')


def _devices(given, old, status):
    """All addresses of the devices that the page named by their first one."""
    reported = check.my_devices(status)
    known = {one['addresses'][0]: one['addresses'] for one in reported if one['addresses']}
    held = _let_in_now() if any(one['malformed'] for one in reported) else None
    _listed(given, [*known, *(held or ())], old)
    return [address for one in given for address in known.get(one, [one])]


def opens_bld(name, devices, status, more=(), empty=False):
    """Those of these devices that are the computer which ssh reaches as `name`, by any address. Tailscale can have another name for it, and `more` are addresses known for it.
    None when Tailscale lists no such computer: then bld cannot see it. Refused when ssh does not say where it goes, or Tailscale says nothing to compare with,
    unless both lists were really read and are `empty`: then there is nothing to compare, and every later device is compared with this computer."""
    from bldlib import computers
    goes, devices, seen = computers.address(name), set(map(check.plain, devices)), False
    there = {name.lower(), check.plain(goes), *map(check.plain, more)} if goes else {name.lower(), *map(check.plain, more)}
    sure = {goes, check.plain(goes or ''), *map(check.plain, more)}  # The same name alone can be another computer than the one ssh reaches.
    for one in (status.get('Peer') or {}).values():
        addresses, long = set(check.device_addresses(one)[0]), str(one.get('DNSName') or one.get('HostName')).lower().rstrip('.')
        if there & {*addresses, long, long.split('.')[0]}:
            if addresses & devices:
                return sorted(addresses & devices)
            seen = seen or bool(sure & {*addresses, long, long.split('.')[0]})
    if there & devices:  # Also when Tailscale gives no answer.
        return sorted(there & devices)
    if not check.own(status) and not empty:
        raise store.Refused('no_tailscale', NOT_NAMED)
    if not goes:
        raise store.Refused('agents_there', f'ssh did not say within 5 seconds where {name} is, so bld cannot tell whether that computer is one of the devices that may open bld. Nothing was written. '
                            f'Run: ssh -G {name}. Correct what it says, or what makes it slow in ~/.ssh/config, until it shows a line that begins with hostname. Then run this again.')
    if not devices:
        return []
    if not seen and check.silent(status):
        raise store.Refused('agents_there', f'Tailscale does not answer, so bld cannot tell whether {name} is one of the devices that may open bld. Nothing was written. Start Tailscale, then run this again.')
    return [] if seen else None


def shown_here(answers):
    """The computers whose lanes the window shows or shall show, each with the addresses that setup knows for it. Also one that came with `bld computers add`, which no setup knows."""
    return {**dict.fromkeys(_others(), ()), **{one['ssh']: [one['id']] for one in answers.get('fleet', [])}}


def _fleet(given, old, devices, status):
    """The computers whose lanes the window shall show too, as [{'id', 'ssh'}]. None of them may open bld: its agents could then answer as the owner."""
    fleet = given.get('fleet', old.get('fleet', []))
    look, more = _not_here(devices, old, status, fleet)
    known, saved = {one['addresses'][0] for one in check.my_devices(status) if one['addresses']}, [one['id'] for one in old.get('fleet', [])]
    for one in fleet:
        if one['id'] not in known and one['id'] not in saved:
            raise store.Refused('bad_device', 'Tailscale does not show that computer any more. Look again, then choose.')
        both = look and sorted(check.whole([one['id']], status) & set(map(check.plain, devices)))
        if both:
            raise store.Refused('agents_there', f'{", ".join(both)} is {_line(one["ssh"])}. It runs agents, so it cannot be a device that opens bld: a program there could answer in your name. Choose it in one of the two lists only. If it is on the list of devices already, take it off with: bld setup')
    new = [one['ssh'] for one in fleet if one not in old.get('fleet', [])]
    if new:  # A saved name stays, also when this computer has another name now: a device can always be taken off.
        from bldlib import computers
        for name in new:
            computers.fit(name)
        names = [one['ssh'] for one in fleet]
        if len(set(names)) < len(names):
            raise store.Refused('bad_name', 'Two computers have the same name. Each needs one of its own.')
    for name, ids in shown_here({'fleet': fleet}).items() if look else ():
        try:
            opens = opens_bld(name, devices, status, ids)
        except store.Refused:
            if more:
                raise
            continue  # Nothing new comes in, so what cannot be told now keeps nobody from the rest of setup.
        if opens:
            raise store.Refused('agents_there', f'{", ".join(opens)} is {name}, which shows its lanes in this window. It runs agents, so it cannot be a device that opens bld: a program there could answer in your name. '
                                f'Leave it out of the devices in bld setup, or take that computer out of the window first: bld computers remove {name}')
    return [{'id': one['id'], 'ssh': one['ssh']} for one in fleet]


def _still_so(answers, old, others, unseen):
    """Under the lock and before anything is written: what was compared before the questions must still hold. `others`: the computers of the window then, `unseen`: the notice that was shown."""
    news = set(map(check.plain, answers['devices'])) - set(map(check.plain, old.get('devices', []))) or any(one not in old.get('fleet', []) for one in answers.get('fleet', []))
    if not news:
        return  # Only taking off waits for nothing.
    if _others() != others:
        raise store.Refused('changed', 'Something changed meanwhile: a computer came into this window or went out of it. Nothing was written. Run this again.')
    _fleet({'fleet': answers.get('fleet', [])}, old, answers['devices'], check.tailscale('status', '--json'))
    if _unseen(answers, old) != unseen:
        raise store.Refused('changed', 'Something changed meanwhile, so nothing was written. Run this again.')


def _unseen(answers, old):
    """Before the yes to a new device: the computers of the window that Tailscale lists under no name bld knows. Only the person can tell whether that device is one of them."""
    devices = answers['devices']
    new = [one['ssh'] for one in answers.get('fleet', []) if one not in old.get('fleet', [])]
    if not devices or not new and set(map(check.plain, devices)) <= set(map(check.plain, old.get('devices', []))):
        return []  # Nothing new, so a Tailscale that hangs is not asked once more.
    status = check.tailscale('status', '--json')
    unseen = []
    for name, ids in shown_here(answers).items():
        with contextlib.suppress(store.Refused):  # Refusing was `_fleet`'s part. This one only says what bld cannot see.
            if opens_bld(name, devices, status, ids) is not None:
                continue
        unseen.append(name)
    some = _line(' or '.join(filter(None, [', '.join(unseen[:-1]), *unseen[-1:]])))
    return ['', f'Is one of these devices {some}? bld cannot tell.', 'If so, answer no and leave it out: agents run there.'] if unseen else []


def checked(given, old, finder=None):
    """The full answers for what a person chose, or a refusal. Every way of asking ends here.

    `given` is {'projects', 'agents', 'devices', 'allow', 'skills', 'window_starts', 'telemetry'}, and 'fleet' where that was asked. The terminal adds 'owner' and 'ports'. The page gives its
    `finder`: then only what that one showed, or an earlier setup saved, can be chosen."""
    status, folders = check.tailscale('status', '--json'), []
    for one in given['projects']:
        real = os.path.realpath(one)
        if finder and real not in finder.listed and one not in [saved['folder'] for saved in old.get('projects', [])] or not os.path.isdir(real):
            raise store.Refused('no_folder', f'There is no folder {_line(_short(real))} to choose. Look again, then choose.')
        folders.append(real)
    folders = list(dict.fromkeys(folders))
    if not folders:
        raise store.Refused('no_folder', 'Choose at least one project.')
    agents = _agents(given['agents'])
    lacking = [one['id'] for one in finder.agents() if one['id'] in agents and not one['there']] if finder else []
    if lacking:
        raise store.Refused('no_agent', f'{" and ".join({"claude": CLAUDE, "ultimate": ULTIMATE}.get(one, one.title()) for one in lacking)} is not installed. Install it and look again, or leave it out.')
    window_port, here, projects = _window_port(old), _running_ports(), []
    taken = {window_port}
    for folder in folders:
        port = None
        if 'ultimate' in agents:
            port = given['ports'][folder] if 'ports' in given else _port(folder, old, here, taken)
            taken.add(port)
        projects.append({'folder': folder, 'port': port})
    window_port, https = window_port or _free_port(4770, taken), old.get('https')
    if not https:
        # An address of an earlier bld stays, so that the phone's icon still opens. One that is public under any name does not.
        leads, public = ({int(name.rpartition(':')[2]) for name in names} for names in check.addresses(window_port))
        busy = set(check.https_ports()) - (leads - public)
        https = next(port for port in range(8450, 8550) if port not in busy)
    devices = list(dict.fromkeys(map(check.plain, given['devices'])))
    _, more = _not_here(devices, old, status, given.get('fleet'))
    # Without Tailscale the saved login does, as long as nothing new comes in: a device can always be taken off.
    owner = given.get('owner') or check.login(status) or not more and old.get('owner')
    if not owner:
        raise store.Refused('no_tailscale', 'Tailscale names no login of yours on this computer. Sign in there, then look again.')
    devices = list(dict.fromkeys(_devices(devices, old, status))) if finder else devices
    # Lanes are known by these two: sessions of this program, with their records in this folder.
    claude, fleet = 'claude' in agents or _joined(), _fleet(given, old, devices, status)
    known = _known_by() if claude else {}
    if 'gemini' in agents:
        home = os.environ.get('GEMINI_CLI_HOME') or os.path.expanduser('~')
        known['gemini'] = codex.installation(services.program('gemini'), home)
        if not known['gemini']:
            raise store.Refused('no_agent', 'Gemini must belong to you or root, and no other account may change it.')
    if 'codex' in agents:
        program = services.program('codex')
        known['codex'] = codex.installation(program, os.environ.get('CODEX_HOME') or os.path.expanduser('~/.codex'))
        if not known['codex']:
            raise store.Refused('no_agent', f'Codex must belong to you or root, and no other account may change it. If it is yours, run this, then set up again: chmod go-w {shlex.quote(os.path.realpath(program))}')
    return {**known, **({'fleet': fleet} if fleet else {}), 'projects': projects, 'agents': agents, 'owner': _read_login(owner), 'devices': devices, 'allow': claude and given['allow'],
            'window_starts': given.get('window_starts') is True,
            'telemetry': given.get('telemetry') is True, 'skills': given['skills'], 'port': window_port, 'https': https, 'ultimate': [one['folder'] for one in projects if one['port']], 'commit': _release()[1]}


def _known_by():
    program = services.program('claude')
    return {'claude': os.path.abspath(_claude()), **({'claude_program': program} if program else {})}


class TerminalWay:
    """Asks in the terminal. Another way of asking has the same calls: it brings answers and shows things, and writes nothing."""
    asks_again = False  # After a no, setup ends.

    def ask(self, finder):
        """(answers, prepared), or None to keep everything as it is."""
        answers = checked(self._given(finder), finder.old)
        return answers, prepare(answers, finder.log, finder.old)

    def _given(self, finder):
        old, there = finder.old, [one['id'] for one in finder.agents() if one['there']]  # The same suggestion as on the page.
        status, here = check.tailscale('status', '--json'), _running_ports()
        print('An answer in [brackets] is a suggestion: press Enter to take it. Nothing is written until you say yes at the end.')
        folders = _ask_folders([one['folder'] for one in old.get('projects', [])])
        prompt = 'Which agents do you use in these projects? Write claude, ultimate, or both with a comma between them'
        if 'codex' in there:
            prompt = 'Which agents do you use in these projects? Write claude, ultimate or codex, separated by commas'
        elif 'codex' in old.get('agents', []):
            print('Codex is not installed, so you can continue without it.')
        if 'gemini' in there:
            prompt = 'Which agents do you use? Separate names with commas. Choose from ' + ', '.join(there)
        agents = _ask(prompt, ', '.join(finder.suggested() or [one for one in there if one != 'gemini'] or ['claude']), _read_agents)
        ports, taken = {}, {_window_port(old)}
        for folder in folders if 'ultimate' in agents else ():
            port = _port(folder, old, here, taken)
            ports[folder] = _ask(f'A port number for the Pi Durable agent in {_line(os.path.basename(folder))}. Enter is fine. Write - if you do not use one there', str(port or '-'), _read_port(taken))
            taken.add(ports[folder])
        owner = _ask('Your Tailscale login, the same account as on your phone', old.get('owner') or check.login(status) or '', _read_login)
        known = check.own_devices(status)
        malformed = any(check.ADDRESS_UNKNOWN in name for name, _ in known)
        still = finder.still_listed(malformed)
        if malformed:
            reported = {address for _, addresses in known for address in addresses}
            known += [(f'Still let in. {check.ADDRESS_UNKNOWN}.', [address])
                      for address in still if address not in reported]
        _list('Tailscale does not name this computer yet, so bld can take no new device now. Press Enter to go on without one. Add your phone later with: bld phone add' if not check.own(status) else
              'Which of your devices may open bld? Choose your own phone and laptop, never a computer that runs agents.' if known else
              'Which of your devices may open bld? Tailscale shows no other device of yours yet. Your phone can come later: docs/start.md, step 4.', known)
        known = [(name, addresses) for name, addresses in known if addresses]
        finder.first = {address: addresses[0] for _, addresses in known for address in addresses}
        print(unread(old), end='\n' * bool(unread(old)))
        suggested = [] if unread(old) else _device_order(still, known)
        devices = _ask('Their numbers or Tailscale addresses, with commas between them. Write - to choose none now', ', '.join(suggested) or '-',
                       _read_devices(known, old, status))
        allow = ('claude' in agents or _joined()) and _may_use_bld(old)
        print('\nThree starter skills come with bld. A skill is a set of instructions for your agents:')
        for name, (_, text) in SKILLS.items():
            print(f'  {name}: {text}')
        skills = _yes('Add the three starter skills?', 'y' if old.get('skills', True) else 'n')
        starts = _yes('Let an admitted phone start agents in the project folders chosen here?', 'y' if old.get('window_starts') is True else 'n')
        print('\n' + telemetry.EXPLAIN + '.')
        show = _yes('Show Telemetry?', 'y' if old.get('telemetry') is True else 'n')
        finder.chosen = devices
        return {'window_starts': starts, 'telemetry': show, 'projects': folders, 'agents': agents, 'ports': ports, 'owner': owner, 'devices': devices, 'allow': allow, 'skills': skills}

    def agree(self, prepared, again=False):
        """Whether the owner says yes to exactly this. `again` is the second look, after the window was installed."""
        if again:
            print('\nA file changed while the window was installed. These are the changes now:\n')
            return _agreed(prepared, prepared.anew) and _may_end_lanes(self, prepared)
        print('\nbld will make these changes. It keeps a copy of each file outside its own folder, and bld undo puts them back.\n')
        chosen = '\n'.join(f'  {_line(one["folder"])}' for one in prepared.answers['projects'])  # A number or a name was typed, so the yes needs to see the folder.
        chosen += '\n\nNo device may open bld.' * bool(unread(_answers()) and not prepared.answers['devices'])
        open_computer = _open_computer()
        if not _agreed(prepared, prepared.inside, f'  Then the window is started.\n\nYour projects in bld:\n{chosen}\n' + ''.join(f'{one}\n' for one in prepared.unseen) + (f'\n{open_computer}\n' if open_computer else '')) \
                or not _may_end_lanes(self, prepared, True):
            return False
        if not open_computer:
            phone._prove_owner('bld is set up', f'{_command()} setup')
        return True

    def lanes(self, names, unknown=''):
        """The question about the lanes with these names stands in the terminal now, or with None no more. `unknown`: why there can be others."""

    def job(self, name, state, note=None):
        """Which part of the work is 'now', 'ok' or 'bad'. The parts are fetch, agents, start and address."""

    def trouble(self, refused, retry=False):
        """What went wrong after the yes. With `retry` the answer True means: try the same again."""
        return False

    def after(self, answers, log, results):
        """The rest, once the files are written. True when the way has come to its end."""
        _left(answers, log)
        return not any(results.values()) and not missing(answers, {**log, 'unfinished': False})  # The phone and its answers have commands of their own here.

    def close(self):
        """Always called at the end."""


def _may_use_bld(old):
    return _yes(f'May Claude Code run these commands of bld without asking you each time: {", ".join(messages.ALLOW)}?', 'y' if old.get('allow', True) else 'n')


def allow_phone(prove, held):
    """Let the owner choose a phone that joined Tailscale after setup, and `prove` themselves last. True when the window knows a new one now.
    From the yes on, the caller's `held` keeps other commands out.
    Both files are in bld's own folder and in the journal since setup, so undo needs no new note."""
    saved, status = _answers(), check.tailscale('status', '--json')
    listed = window_devices() if saved else None
    answers = {**saved, 'devices': listed} if saved else {}  # The window's own list counts: a setup that broke off can have taken a device off there alone.
    if not answers and _joined():
        _settings()  # Its lanes are in the window of another computer, and phones open that one.
    if answers and listed is None:
        raise store.Refused('no_settings', 'The settings of the window are gone, so bld cannot check which devices may open it. Nothing was changed. Run: bld setup')
    if answers and (check.silent(status) or not check.own(status)):
        raise store.Refused('no_tailscale', 'Tailscale does not answer on this computer, so bld cannot list your devices. Nothing was changed. Start Tailscale, then run this again.')
    if answers:
        _fleet({}, answers, answers['devices'], status)  # Before any way out below: on a Mac the code for the phone comes next.
    print('If your phone is missing, open Tailscale on it, sign in with the same account, and run bld phone add again.')
    own = check.own_devices(status) if answers else []
    allowed = set(map(check.plain, listed or ()))
    known = [(name, addresses) for name, addresses in own if addresses and not set(addresses) <= allowed]
    for name, addresses in own:
        if check.ADDRESS_UNKNOWN in name and set(addresses) <= allowed:
            print(f'  {name}')
    if any(check.ADDRESS_UNKNOWN in name for name, _ in own):
        for address in sorted(allowed - {address for _, addresses in own for address in addresses}):
            print(f'  {address}  Still let in. {check.ADDRESS_UNKNOWN}.')
    if not known:
        return False

    def read(text):
        if text != '-' and not (text.isdecimal() and 1 <= int(text) <= len(known)):
            raise store.Refused('bad_device', 'Write one number from the list, or - for none.')
        chosen = [] if text == '-' else known[int(text) - 1][1]
        _not_here(chosen, {}, status)
        return chosen

    _list('These devices of yours may not open bld yet. Choose your phone, never a computer that runs agents.', known)
    chosen = _ask('Its number, or - when your phone is not among them', '-', read)
    if not chosen:
        return False
    devices, others = list(dict.fromkeys(map(check.plain, answers['devices'] + chosen))), _others()
    _fleet({}, answers, devices, status)
    names = {address: name for name, addresses in own for address in addresses}
    print('\nThen these may open bld, and no others:')
    for address in _device_order(devices, own):
        print(f'  {address}  {names.get(address, "not among your devices in Tailscale now")}')
    unseen = _unseen({**answers, 'devices': devices}, answers)
    print('\n'.join(unseen))
    if not _yes('Is that right? To take one out, say n and run: bld setup', 'n') or not _may_end_lanes(TerminalWay(), first=True):
        return False
    held.enter_context(changes.alone())
    prove()
    if _answers() != saved or window_devices() != listed:
        raise store.Refused('changed', "Setup's answers changed meanwhile, so nothing was written. Run again: bld phone add")
    _still_so({**answers, 'devices': devices}, answers, others, unseen)
    answers['devices'] = devices
    path, text, _ = _window_settings(answers)
    store.stopped = 'Your phone may be on the list already. Run: bld service start. Then run again: bld phone add'
    changes.write(path, text)
    _write_answers(answers)
    print('This device may open bld now. The window starts again to know it.')
    _end_lanes(TerminalWay(), 'bld service start', 'This device is on the list already, and the window knows it after its next start. ')
    if not _given_up:
        print('Your lanes keep running.')
    services.start()
    services.wait(answers['port'])
    if not services.answers(answers['port']):
        why = services.refusal()
        raise store.Refused('service', (f'The window refused to start. It says: {why}\nAfter that, run: bld service start.' if why else
                                        'The window does not answer yet. Run: bld service start. If that does not help, see why with: bld check.')
                            + (' Then get the code with: bld phone add' if services.MAC else ''))
    services.insist(answers['port'], known=True)
    return True


def insist_for_code():
    """Before a code for a phone that the window knows already: only a window that asks for it can take one."""
    settings = _answers()
    if settings:
        services.insist(settings['port'], known=True)


def _write_answers(answers):
    changes.write(_in_home('settings.json'), json.dumps(answers, ensure_ascii=False, indent=2) + '\n')


# The plan

NO_LOGIN = {'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': ''}  # For git: nobody is asked for a login.


def _window():
    """The window's source and the exact commit. BLD_WINDOW names another source, a folder with a clone or an address. Only there the newest is taken."""
    own = os.environ.get('BLD_WINDOW')
    source = own or WINDOW_SOURCE
    if not source:
        raise store.Refused('no_window', "This copy of bld does not name its window. Set BLD_WINDOW to the folder of the window's repository, then run " + _command() + " setup again.")
    if not own and not re.fullmatch('[0-9a-f]{40}', WINDOW_COMMIT):
        raise store.Refused('no_window', "This copy of bld does not name its window's exact version, so nothing was downloaded or changed. Get bld again from its page, then run its setup.")
    commit = services.run('git', 'ls-remote', source, 'HEAD', **NO_LOGIN).stdout[:40] if own else WINDOW_COMMIT
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise store.Refused('no_window', f'The window cannot be read from {source}. Check your connection and that address.')
    return source, commit


def _node():
    """Node's own file. A name that leads to it is better: that one stays when Homebrew brings a newer Node."""
    real, name = services.run('node', '-p', 'process.execPath').stdout.strip(), services.program('node')
    return name if os.path.realpath(name) == os.path.realpath(real) else real


def _places(projects, old):
    places, ids = [one for one in old if not one.get('repo')], {one.get('id') for one in old}
    for number, project in enumerate(projects):
        folder, name = project['folder'], os.path.basename(project['folder'])
        place = next((one for one in old if one.get('repo') == folder), None)
        if not place:
            plain = first = re.sub('[^a-z0-9]+', '-', name.lower()).strip('-') or 'project'
            while plain in ids:
                plain = f'{first}-{len(ids)}'
            ids.add(plain)
            place = {'id': plain, 'title': name, 'color': COLORS[number % len(COLORS)], 'repo': folder}
        place = {**place, 'lanes': [name]}
        place.pop('ultimate', None)
        places.append({**place, 'ultimate': project['port']} if project['port'] else place)
    return places


def _damaged(path):
    return changes.unclear(path, 'these settings of the window are damaged, so bld cannot read which devices may open it. Nothing was written. Repair them with: bld setup. '
                                 'It puts your answers in again, and you choose there which devices may open it. If it cannot read the file, it writes a new one and keeps the damaged one beside it, with .damaged at the end of its name. Then run this again.')


def _window_now(path, answers):
    """The settings in the window's file with bld's own in them, or None when the file is damaged."""
    try:
        settings = changes.read_json(path)
        if not isinstance(settings.get('name', ''), str) or not isinstance(settings.get('cockpit', {}), dict):
            return None
        return _with_ours(settings, answers)
    except (store.Refused, AttributeError, TypeError, ValueError):
        return None


def _beside(path):
    """A free name for a damaged file."""
    return _free(path + '.damaged')


def _keep_damaged(path, answers):
    """A copy of a damaged file. The file itself stays until the new one takes its place in one step: while the window has none, it lets in other devices of the owner for a moment."""
    from bldlib import computers
    if os.path.lexists(path):
        if _window_now(path, answers) is not None:
            return
        os.chmod(path, 0o600)
        changes.copy(path, _beside(path))
    computers.place_again()


def _window_settings(answers, repair=False):
    """The settings of the project that the window runs in: path, text and the line about them. What the owner changed there stays. Only setup may `repair` a damaged file."""
    path = _in_home('project/.ultimate/settings.json')
    settings, plain = _window_now(path, answers), _with_ours({}, answers)
    if settings is None:
        if not repair or os.path.islink(path) or not os.path.isfile(path):
            raise _damaged(path) if not repair else changes.unclear(path, 'this is no plain file, so setup does not write over it. Stop the window, put it aside and run setup again, '
                                                                                f'which starts the window: bld service stop && mkdir {shlex.quote(_beside(path))} && mv {shlex.quote(path)} {shlex.quote(_beside(path))} && bld setup')
        return path, json.dumps(plain, ensure_ascii=False, indent=2) + '\n', 'the settings of the window, written new, because the file is damaged. The damaged one stays beside it, with .damaged at the end of its name'
    kept = sum(name not in plain or not isinstance(value, dict) and value != plain[name] or
               isinstance(value, dict) and sum(key != 'places' and (key not in plain[name] or one != plain[name][key]) for key, one in value.items())
               for name, value in settings.items())
    text = json.dumps(settings, ensure_ascii=False, indent=2) + '\n'
    what = f'the settings of the window, {_lines(text)}: its port, your projects, your login and your devices'
    return path, text, what + (f', and keeps {kept} other setting{"s" * (kept > 1)}' if kept else '')


def _with_ours(settings, answers):
    cockpit = settings.get('cockpit') or {}
    commands = {'laneQuestion': 'lane-question', 'laneMessage': 'lane-message', 'laneList': 'lane-list', 'laneChat': 'lane-chat'}
    extensions = settings.get('extensions') or {}
    settings.update({
        'name': settings.get('name', 'bld'), 'app': {'name': 'bld', **(settings.get('app') or {})}, 'defaultSurface': 'cockpit', 'port': answers['port'],
        'extensions': {**extensions, 'enable': sorted({'tailscale', 'cockpit-frame', *extensions.get('enable', [])}),
                       # push would put question text on the lock screen. mcp starts programs from settings inside the server's own session.
                       # update would change the window's code; bld setup does that.
                       'disable': sorted({'mcp', 'push', 'update', *extensions.get('disable', [])})},
        'cockpit': {**cockpit, 'owner': answers['owner'], 'devices': answers['devices'], 'bld': _in_home('program/bld'),
                    **{name: _in_home('program/compat', file) for name, file in commands.items()},
                    'places': _places(answers['projects'], cockpit.get('places') or [])}})
    if not services.MAC:
        settings['tailscale'] = {'port': answers['https']}
    return settings


def window_devices():
    """The list of devices that the window itself goes by, from its own settings file. None without that file, and refused when it holds no such list."""
    path = _in_home('project/.ultimate/settings.json')
    if not os.path.lexists(path):
        return None
    try:
        cockpit = changes.read_json(path).get('cockpit')
    except store.Refused:
        cockpit = None
    devices = cockpit.get('devices') if isinstance(cockpit, dict) else None
    if not isinstance(devices, list) or not all(isinstance(one, str) and check._address(one) for one in devices):
        raise _damaged(path)
    return devices


def _let_in_now():
    with contextlib.suppress(store.Refused):  # None also for a damaged list.
        listed = window_devices()
        return listed and [check.plain(one) for one in listed]


def unread(old):
    """Why setup chooses none of the saved devices beforehand: without the window's own list it cannot tell which of them was taken off."""
    return ('bld cannot read which devices may open the window, so none is chosen now. Choose each one that may open it.'
            if old.get('devices') and _let_in_now() is None else '')


def no_device_listed():
    """Whether the window's list and setup's saved one are both there and empty, or both not there yet. Whatever cannot be read, or has another shape, is not empty."""
    path = _in_home('settings.json')
    window, saved = window_devices(), changes.read_json(path).get('devices') if os.path.lexists(path) else None
    return window == saved == [] or window is None and not os.path.lexists(path)


def _own_code():
    """The two folders the window could load other code from. Setup keeps them empty and closed."""
    return [os.path.join(services.user_home(), '.ultimate/extensions'), _in_home('project/.ultimate/extensions')]


def _skill_links(answers, log):
    """(group, path, target) for each starter skill, and the paths where the person has something of that name already."""
    links, theirs = [], []
    for group, agent, folder in ((CLAUDE, 'claude', _claude('skills')), (ULTIMATE, 'ultimate', _ultimate('skills'))):
        for name, (inside, _) in SKILLS.items():
            if answers['skills'] and agent in answers['agents']:
                path, entry = os.path.join(folder, name), log['paths'].get(os.path.join(folder, name))
                free = not os.path.lexists(path) or entry and changes.fingerprint(path, 'link') == entry['after']
                links.append((group, path, _in_home('program', inside))) if free else theirs.append(path)
    return links, theirs


def _claude_settings():
    path = os.path.realpath(_claude('settings.json'))
    settings = changes.read_json(path)
    hooks, permissions = settings.get('hooks', {}), settings.get('permissions', {})
    changes.need(path, isinstance(hooks, dict), 'hooks', 'an object with one list for each event')
    for event, groups in hooks.items():
        changes.need(path, isinstance(groups, list) and all(isinstance(one, dict) and isinstance(one.get('hooks'), list) for one in groups),
                     f'hooks > {event}', 'a list of objects that each have a "hooks" list')
    changes.need(path, isinstance(permissions, dict), 'permissions', 'an object')
    changes.need(path, isinstance(permissions.get('allow', []), list), 'permissions > allow', 'a list')
    return path


CODEX_TRUST = 'In Codex, open /hooks and trust the bld permission hook to answer from your phone.'


def _codex_hooks(saved):
    path = os.path.join(saved['home'], 'hooks.json')
    if os.path.islink(path):
        raise changes.unclear(path, 'Codex hooks must be a regular file. Replace the link or leave Codex out of setup.')
    hooks = changes.read_json(path).get('hooks', {})
    changes.need(path, isinstance(hooks, dict), 'hooks', 'an object')
    groups = hooks.get('PermissionRequest', [])
    changes.need(path, isinstance(groups, list) and all(isinstance(g, dict) and isinstance(g.get('hooks'), list) for g in groups),
                 'PermissionRequest', 'a list of hook groups')
    command = shlex.join(['exec', '/usr/bin/env', 'BLD_HOME=' + _in_home(), sys.executable, '-IS',
                          _in_home('program/bld'), 'hook', 'codex', 'PermissionRequest'])
    if not command.isprintable():
        raise changes.unclear(path, 'Choose Python and bld paths without hidden characters.')
    hook = dict(type='command', command=command, timeout=600,
                statusMessage='If bld is waiting on your phone, press any key to answer here.')
    return 'Codex', 'json', path, [[['hooks', 'PermissionRequest[]'], {'hooks': [hook]}]]


def _gemini_hooks(saved):
    from bldlib.gemini import STATES
    path = os.path.join(saved['home'], '.gemini', 'settings.json')
    if os.path.islink(path):
        raise changes.unclear(path, 'Gemini settings must be a regular file, not a link.')
    hooks = changes.read_json(path).get('hooks', {})
    changes.need(path, isinstance(hooks, dict), 'hooks', 'an object')
    recorded = changes.journal()['paths'].get(path, {}).get('value', [])
    command = shlex.join([sys.executable, '-IS', _in_home('program/bldlib/gemini.py'), _in_home()])
    if '$' in command or not command.isprintable():
        raise changes.unclear(path, 'Choose paths for Python and bld without dollar signs or hidden characters. Gemini expands variables in hooks.')
    additions = []
    for event in STATES:
        name = 'bld-observe-' + event
        run = command + (' --messages 2>/dev/null || :' if event in ('BeforeAgent', 'AfterAgent') else ' >/dev/null 2>&1 || :')
        group = {'hooks': [dict(type='command', name=name, command=run, timeout=1500)]}
        groups = hooks.get(event, [])
        changes.need(path, isinstance(groups, list), event, 'a list')
        for other in groups:
            changes.need(path, isinstance(other, dict) and isinstance(other.get('hooks'), list), event, 'a list of hook groups')
        for key, entries in hooks.items():
            for other in entries if isinstance(entries, list) else ():
                if not isinstance(other, dict) or not isinstance(other.get('hooks'), list):
                    continue
                if key == event and (other == group or [['hooks', event + '[]'], other] in recorded):
                    continue
                if any(isinstance(one, dict) and one.get('name') == name for one in other['hooks']):
                    raise changes.unclear(path, f'Another hook already uses {name}. Rename it or leave Gemini out of setup.')
        additions.append([['hooks', event + '[]'], group])
    return 'Gemini', 'json', path, additions


def _plan(answers, log):
    """Every change to a file outside bld's own folder, by group. Reads all of them first, and refuses with one line for each unclear one."""
    folders, only_joined = [one['folder'] for one in answers['projects']], answers.get('only_joined')
    source, plan, problems = _source(), [], []

    def add(group, kind, path, value):
        plan.append({'group': group, 'kind': kind, 'path': path, 'value': value})

    def claude():
        path = _claude_settings()
        if answers['allow']:
            add(CLAUDE, 'json', path, [[['permissions', 'allow[]'], rule] for rule in messages.ALLOW])
        add(CLAUDE, 'link', _claude('skills/bld'), _in_home('program/plugins/claude'))

    def project(one):
        path = _project_settings(one['folder'])
        changes.need(path, isinstance(changes.read_json(path).get('port', 1), int), 'port', 'a number')
        add(ULTIMATE, 'json', path, [[['port'], one['port']]])

    for group, path, target in _skill_links(answers, log)[0]:
        add(group, 'link', path, target)
    steps = [] if only_joined else [lambda: _window_settings(answers, True)]
    if 'codex' in answers['agents']:
        steps.append(lambda: add(*_codex_hooks(answers['codex'])))
    if 'gemini' in answers['agents']:
        steps.append(lambda: add(*_gemini_hooks(answers['gemini'])))
    if 'claude' in answers['agents'] or _joined():
        steps.append(claude)
    if 'ultimate' in answers['agents']:
        steps += [lambda one=one: project(one) for one in answers['projects'] if one['port']]
        add(ULTIMATE, 'folder', _ultimate('extensions/bld'), os.path.join(source, 'addons/ultimate'))
    add(SHARED, 'link', os.path.join(os.path.expanduser('~'), '.local/bin/bld'), _in_home('program/bld'))
    extra = {'gemini': answers['gemini']['home']} if 'gemini' in answers['agents'] else {}
    files = services.lanes_file(folders) if only_joined else services.files(_node(), _in_home('window', answers['commit']), _in_home('project'), folders, **extra)
    for path, text in files.items():
        add(SHARED, 'file', path, text)
    for step in steps:
        try:
            step()
        except store.Refused as error:
            problems.append(str(error))
    for change in plan:
        try:
            changes.finish(change, log)
        except store.Refused as error:
            problems.append(str(error))
            continue
        own = change['kind'] == 'folder' and change['now'] != change['after'] and changes.theirs(change['path'])
        if own:  # The new copy would take its place.
            problems.append(f'{change["path"]} is written anew, but it holds something of yours: {_line(", ".join(own))}. Move that out of the folder, then set bld up again.')
    dropped = [path for path, entry in log['paths'].items() if path not in {one['path'] for one in plan} and not (entry['kind'] == 'json' and changes.led_away(path, entry))]
    if answers.get('telemetry') is True:
        dropped = [path for path in dropped if not services.telemetry_job(path)]
    problems += [text for text in (changes.by_hand(path, log['paths'][path]) for path in dropped) if text]
    if any('/.local/bin/bld: ' in one for one in problems):
        problems.append(GONE.format(shlex.quote(_source() + '/bld')))
    if problems:
        raise store.Refused('unclear', store.shown('\n  '.join(['Nothing was written. First correct this:', *dict.fromkeys(problems)])))
    return [one for one in plan if one['now'] != one['after']], dropped


class Prepared(types.SimpleNamespace):
    """One plan, and all that would be written. What the owner agrees to is what is carried out:
    answers, source: the full answers, and where the window comes from
    plan, dropped: the changes outside bld's own folder, and the paths that go back to what they were
    window, links, home: the window's settings (path, text, what), and the links and files of its own home
    program: the fingerprint of the program that is copied
    inside: (path, what, text) for each other change; anew: those of them that a second look found changed
    rows, choices, summary: for the page, for its picture of the terminal, and for the terminal
    others, unseen: the computers of the window when this was made, and the notice about those that bld cannot see
    notes: what to say before the list; same: nothing at all would change; id: names exactly this plan"""


def prepare(answers, log, old):
    """Works out one plan from the files as they are now. It only reads."""
    source, commit = _release()
    plan, dropped = _plan(answers, log)
    window, links, home = _window_settings(answers, True), _home_links(answers), _own_home(answers['owner'])
    window_path, window_text, window_what = window
    new_window = not os.path.exists(_in_home('window', commit, '.git/bld-ready'))
    new_settings = not os.path.exists(window_path) or _window_now(window_path, answers) is None or changes.fingerprint(window_path, 'file') != changes.hashlib.sha256(window_text.encode()).hexdigest()
    # The window watches extension settings. A change to Telemetry alone need not end a lane.
    restart = new_settings
    on = answers.get('telemetry') is True
    try:
        text, note = telemetry.window(window_text, on, log)
        if on:
            plan.extend(one for one in telemetry.plan_jobs(answers, log) if one['now'] != one['after'])
    except (OSError, store.Refused):
        text, note = window_text, False
    if text != window_text:
        window = window_path, text, window_what + (', and shows Telemetry' if on else ', and removes Telemetry')
        new_settings = True
    new_home = _home_differs(links, home)
    linger = not services.MAC and not services.lingers()
    inside = [text for wanted, text in (
        (_program_differs(), (_in_home('program'), 'a copy of this program', '')),
        (new_window, (_in_home('window', commit), f'the window, from {source}, with its packages', '')),
        (new_settings, (window[0], window[2], window[1])),
        (on != bool(log.get('telemetry')), (telemetry.folder(), 'Telemetry counts every five minutes' if on else 'Telemetry stops and its counts are deleted', '')),
        (new_home, (services.user_home(), "the window's own home, with links to your agents' chats. Your own Pi Durable extensions are not loaded in the window", '')),
        (answers != old, (_in_home('settings.json'), 'your answers', '')),
        (linger, ('lingering', 'switched on for you, so bld runs while nobody is logged in', '')),
    ) if wanted]
    same = not (plan or dropped or inside) and services.running()
    if not os.path.lexists(_ultimate('projects')):
        inside.append((_ultimate('projects'), 'a new folder, where the window keeps its own records', ''))
    if services.MAC and not check.addresses(answers['port'])[0]:
        inside.append(('Tailscale', "a private https address for the window. The devices you choose can open bld through it. The window makes it when it starts, and takes it away when it stops", ''))
    if _new_logins():
        inside.append((_agent_logins(), 'an empty file, which the window makes. Undo deletes it if it is still empty', ''))
    if new_window:
        inside.append(("pnpm's store", "the window's packages, about 1.2 GB on disk. Undo leaves them, because other projects may share them, and names the folder", ''))
    if os.path.isdir(_in_home('window')):
        inside += [(_in_home('window', name), 'an older window, kept for projects that may still use it', '') for name in sorted(os.listdir(_in_home('window'))) if name != commit]
    program = changes.fingerprint(_source(), 'folder')
    rows = _rows(plan, dropped, inside, log)
    named = [answers, source, window[:2], links, home, program, dropped, rows, [[one[key] for key in ('path', 'kind', 'now', 'after')] + [one.get('text')] for one in plan]]
    unseen = _unseen(answers, old)
    choices = _choices(answers, len(rows)) + [one.replace('answer no', 'go back') for one in unseen]  # Here, so that the page's way says it too.
    return Prepared(answers=answers, source=source, plan=plan, dropped=dropped, log=log, window=window, links=links, home=home, program=program, inside=inside, anew=[],
                    telemetry=note, plain_window=window_text, new_window=new_window, restart=new_window or restart or new_home, linger=linger, same=same, others=_others(), unseen=unseen, rows=rows, choices=choices,
                    summary=['bld will make these changes. It keeps a copy of each file outside its own folder, and bld undo puts them back.', '',
                             *(line for path, what, _ in _paths(plan, dropped, inside, log) for line in (f'  {_line(path)}', f'      {store.shown(what)}')), '', *choices],
                    notes=[f'{_line(path)} is there already and is yours, so bld leaves it as it is.' for path in _skill_links(answers, log)[1]],
                    id=changes.hashlib.sha256(json.dumps(named, sort_keys=True).encode()).hexdigest())


def _paths(plan, dropped, inside, log):
    return inside + [(change['path'], *_what(change)) for change in plan] + [(path, _way_back(path, log), '') for path in dropped]


def _rows(plan, dropped, inside, log):
    """The same list for the page. Only a service file comes with its text: settings can hold keys of the person's."""
    groups = {**{one['path']: one['group'] for one in plan}, **{path: log['paths'][path]['group'] for path in dropped}}
    texts = {one['path']: _what(one)[1] for one in plan}
    return [{'group': "In bld's own folder" if (path + '/').startswith(_in_home() + '/') else groups[path] if groups.get(path) in (CLAUDE, ULTIMATE, 'Gemini', 'Codex') else 'On this computer',
             'path': _line(_short(path)), 'what': _line(what), 'text': texts.get(path) or None} for path, what, _ in _paths(plan, dropped, inside, log)]


def _choices(answers, count):
    reported = check.my_devices(check.tailscale('status', '--json'))
    warning = f' ({check.ADDRESS_UNKNOWN})'
    names = {address: one['name'] + (warning if one['malformed'] else '') for one in reported for address in one['addresses']}
    unnamed = 'a device that Tailscale does not show now' + (warning if any(one['malformed'] for one in reported) else '')
    devices = {}
    for address in answers['devices']:
        devices.setdefault(names.get(address, unnamed), []).append(address)
    extras = ['Claude Code may use six commands of bld without asking'] * bool(answers['allow']) + ['three starter skills'] * bool(answers['skills'])
    extras += ['An admitted phone can start agents in the project folders chosen here'] * bool(answers.get('window_starts'))
    extras += ['Show Telemetry'] * bool(answers.get('telemetry'))
    return [_line(f'{name if number == 0 else "":10} {one}') for name, ones in (
        ('Projects', [one['folder'] for one in answers['projects']]),
        ('Agents', [' and '.join({'claude': CLAUDE, 'ultimate': 'Pi Durable', 'codex': 'Codex', 'gemini': 'Gemini'}[one] for one in answers['agents'])]),
        ('May open', [f'{name}  {", ".join(addresses)}' for name, addresses in devices.items()] or ['no device may open bld' if unread(_answers()) else 'no device yet']),
        ('Login', [answers['owner']]), *([('Computers', [f'{one["ssh"]}  its lanes too, once it has joined' for one in answers['fleet']])] if answers.get('fleet') else []), ('Extras', extras or ['none']), ('Changes', [f'{count}, as on the page'])) for number, one in enumerate(ones)]


def _open_computer():
    """What to say on a computer that asks for no password, or None."""
    why = phone._no_password()
    return why and ('This computer lets every program act as administrator without a password.' if os.path.exists(phone.SUDO) else why) + ' An agent here could do what you do now.'


_given_up = {}  # The lanes that the owner agreed to lose, as `lanes.ending` names them. Also what bld could not find out.


def _may_end_lanes(way, prepared=None, first=False):
    """The owner's yes in this terminal to losing the lanes that end with the window, before it stops for the changes in `prepared`.
    Each is asked about once. With `first` an earlier yes counts no more: what it stood for was not done."""
    if first:
        _given_up.clear()
    new = {key: lane for key, lane in lanes.ending().items() if key not in _given_up} if not prepared or _restarts(prepared) else {}
    if not new:
        return True
    named, unknown = lanes.named(new)
    if named:
        print(f'\nThese lanes were started from inside the window. They {"may END" if services.MAC else "END"} when it stops or starts again, and that comes now:')
    for name, again in named:
        print(f'  {_line(name)}' + (f'\n      go on later with: {_line(again)}' if again else ''))
    if unknown:
        print(f'\nbld cannot tell which {"other " if named else ""}lanes run in the window: {unknown}.\n'
              f'A lane that was started from inside the window {"may END" if services.MAC else "ENDS"} when it stops or starts again, and that comes now.')
    print('Their chats stay. A Claude Code that bld start opens has a new chat: type /resume in it to choose the old one.')
    way.lanes([name for name, _ in named], unknown)
    try:
        if not _yes('Go on anyway?' if unknown else 'End these lanes?', 'n'):
            return False
    finally:
        way.lanes(None)
    _given_up.update(new)
    return True


def _end_lanes(way, again, written=''):
    """Directly before the window stops. Lanes that came since the yes are asked about too, and only named ones are closed.
    `written`: what a no at this point does not take back."""
    while True:
        if not _may_end_lanes(way):
            raise store.Refused('lanes_run', f'You did not agree, so the window was not stopped. If lanes run in it, they run on. {written}When they may end, run: {again}')
        if lanes.close_ending(_given_up, again):
            return


def _restarts(prepared):
    return prepared.restart or any(one['kind'] == 'file' and not services.telemetry_job(one['path']) for one in prepared.plan) or not services.running()


def confirm(prepared, again=False, way=TerminalWay()):
    """The owner's yes in this terminal for a plan that a page asked for. The page is not believed: all of it is shown here."""
    if again:
        print('\nA file changed while the window was installed. These are the changes now.')
    open_computer = _open_computer()
    print('\n' + '\n'.join(prepared.summary) + '\n\n' + (f'{open_computer}\n' if open_computer else '') + 'Did you not just click this? Press Ctrl-C.')
    if again or open_computer:
        return _yes('Make these changes?', 'n') and _may_end_lanes(way, prepared, not again)
    if not _may_end_lanes(way, prepared, True):
        return False
    phone._prove_owner('bld is set up', f'{_command()} setup')
    return True


def _agreed(prepared, inside, last=''):
    """Show each path with one line on what happens there, and ask. `all` shows the whole text of each file too, and asks again."""
    rows = _paths(prepared.plan, prepared.dropped, inside, prepared.log)
    whole = False
    while True:
        for path, what, text in rows:
            print(f'  {_line(path)}\n      {store.shown(what)}')
            if whole and text:
                print('      | ' + store.shown(text).rstrip().replace('\n', '\n      | '))
        print(last)
        store.forget_keys()
        given = _ask('Make these changes? (y/n, or all to see every line)', 'n', str.lower)
        if given != 'all':
            return given in ('y', 'yes')
        whole = True
        print()


def _what(change):
    """(what a change is, its whole text when there is more to see)"""
    if change['kind'] == 'json':
        note = ('Gemini hooks report the chat and lane state. These replace any earlier bld hooks. BeforeAgent adds messages to the next prompt. '
                'AfterAgent starts another turn for waiting messages. bld cannot wake idle Gemini. '
                'With bld answers on, the window can send Gemini notes, never approvals. '
                if change.get('group') == 'Gemini' else CODEX_TRUST + ' ' if change.get('group') == 'Codex' else '')
        return note + changes.difference(change['path'], change['value']), ''
    if change['kind'] == 'file':
        if services.telemetry_job(change['path']):
            return 'a service file for Telemetry, which counts every five minutes', change['text']
        what = "bld's own terminal server, which holds the lanes" if services.LANES in change['path'] else 'the window'
        when = 'at login' if services.MAC else 'when the computer starts'
        return f'a service file of {_lines(change["text"])}: it starts by itself {when} and runs {what}', change['text']
    thing = ('a starter skill' if os.path.basename(change['path']) in SKILLS else "bld's add-on for Pi Durable agents" if change['kind'] == 'folder' else
             'the command bld' if change['group'] == SHARED else "bld's plugin for Claude Code, with its hooks")
    return f'{thing}, {"a link to" if change["kind"] == "link" else "a copy of"} {change["value"]}', ''


def _lines(text):
    return f'{len(text.splitlines())} lines'


# Making the changes

def _source():
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def _install_program():
    source, place = _source(), _in_home('program')
    if os.path.realpath(source) != place:
        changes.copy(source, place)


def _program_differs():
    source, place = _source(), _in_home('program')
    return source != place and changes.fingerprint(source, 'folder') != changes.fingerprint(place, 'folder')


# Seconds without a sign of life from pnpm: a line about a package that is done or, on Linux, ENOUGH bytes that it read. It holds a package in memory until
# it is whole, so on a Mac only its lines tell. At 1 Mbit/s they were three minutes apart at most, and the first one, for which it can fetch itself, came
# after 442 seconds. Its lines about another try are no sign of life, and what it reads for one is far less than ENOUGH.
# Bytes can also come from its own store or from unpacking, so without a line they keep it alive for LONGEST at most.
SILENT, SILENT_FIRST, ENOUGH, LONGEST = 300, 600, 1 << 20, 3600
# pnpm's own limit, by itself a minute for each package, would end a slow line that still moves. A day, in thousandths of a second, so that only ours counts.
# In the environment, because pnpm first fetches the version that the window names, and calls it. Older ones read the second name.
NO_LIMIT = dict.fromkeys(('pnpm_config_fetch_timeout', 'npm_config_fetch_timeout'), str(24 * 60 * 60 * 1000))


# What git and pnpm write when the network is the reason. pnpm's own last line can blame the lockfile all the same.
SLOW = re.compile(r'error \(23\)|BODY_TIMEOUT|aborted due to timeout')
NO_NETWORK = re.compile(SLOW.pattern + r'|ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENETUNREACH|EHOSTUNREACH|UND_ERR|META_FETCH_FAIL|Could not resolve host|Failed to connect|Operation too slow')


MARK = 'BLD_STEP'


def _tree(pid, mark):
    """{pid: when it started} of a program and all that it started. `mark` stands in the environment of these alone, so it also finds one that has lost its parent.
    The list of processes is a moment old, and a number can belong to another program by now: so each is asked again."""
    rows, held = procs.every(), {pid: procs.born(pid)}

    def ours(child, above):
        return procs.variable(child, MARK) == mark or procs.parent(child) == above and held[above] and procs.born(above) == held[above]
    order = [pid]
    for one in order:
        for child, above, _ in rows:
            if child not in held and (above == one or one == pid and procs.variable(child, MARK) == mark):
                born = procs.born(child)
                if born and ours(child, one) and procs.born(child) == born:
                    held[child] = born
                    order.append(child)
    return held


def _bytes_read(pid, mark):
    """What a program and all that it started have read, from the network too. A Mac does not tell."""
    count = 0
    for one in [] if services.MAC else _tree(pid, mark):
        with contextlib.suppress(OSError), open(f'/proc/{one}/io') as file:
            count += int(file.readline().split()[1])
    return count


def _end(pid, mark):
    """Kill a program with all that it started. Again until none is left, because one can start another during the look."""
    for _ in range(20):
        found = {one: born for one, born in _tree(pid, mark).items() if born}
        if not found:
            return
        for one, born in found.items():
            if procs.alive(one, born):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(one, signal.SIGKILL)
        time.sleep(0.05)


LOGINS = [(re.compile(pattern, re.I), kept) for pattern, kept in (
    (r'//[^/\s]*@', '//'),  # In an address.
    (r'((?:authorization|cookie)[\\"\']*\s*[=:]\s*)[^\r\n"\'\\]*(?:[\\"\']+[^\r\n"\'\\]+)?', r'\1...'),  # A header: all that follows, also in quotes.
    (r'((?:(?:token|_auth|passw(?:or)?d|passphrase|secret|signature|(?<![a-z])t?otp|api[_-]?key)[\w-]{0,40}|(?:(?<![a-z])|(?<=%3F))(?:sig|jwt))[\\"\']*\s*(?:[=:]|%3D)\s*)(?:\\?"[^"]*"?|\\?\'[^\']*\'?|[^\s&"\']+)', r'\1...'),
    (r'(--?(?:[\w-]{0,40}token|password|_auth|otp)\s+)\S+', r'\1...'),
    (r'((?:npm_config_|:)(?:username|key)[\\"\']*\s*=\s*)(?:"[^"]*"?|\'[^\']*\'?|\S+)', r'\1...'),  # Settings of npm and pnpm.
    (r'(-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----).*', r'\1...'),
    (r'((?:^|[\s>m])\d+(?:\x1b\[[\d;]*m|\s)*[|\u2502]).*', r'\1 ...'),  # A piece of a file with its line numbers, as pnpm shows of settings it cannot read. It can start in the middle of a key.
    (r'(\bbearer\s+)[^\s"\']+', r'\1...'),
    (r'\b(gh[a-z]_|github_pat_|glpat-|sk-(?:ant|proj)-|npm_(?=[a-z0-9]{30}))[\w-]+', r'\1...'))]  # Known by how they begin.
# A private key goes with all its lines, whatever stands before each. One without its last line takes the rest of the output with it.
PRIVATE_KEY = re.compile(r'(-{4,5} ?BEGIN [^-\r\n]{0,40}PRIVATE KEY[^-\r\n]{0,10}-{4,5}).*?(?:-{4,5} ?END [^-\r\n]{0,40}PRIVATE KEY[^-\r\n]{0,10}-{4,5}|\Z)', re.I | re.S)
# Rows that look like one also go without its first line, with the short ones beside them. A commit, a path, a package and its hash are none.
KEY_ROWS = re.compile(r'''^(.*?(?:^|[ \t"'`]|\\[nr]|\x1b\[[\d;]{{0,9}}m))(?:{short}(?:(?:\\+[nr])+|(?:\x1b\[[\d;]{{0,9}}m)?\r?\n(?:\1)?))?{row}.*(?:\r?\n(?:\1)?(?:{row}.*|{short}{end}|-{{4,5}} ?END .*))*'''.format(
    row=r'(?!(?:[0-9a-f]{40}|[0-9a-f]{64}|(?:/\w{1,24}){2,}/?)(?![\w@+/=-]|\.\w))(?=[A-Za-z+/]*\d)[A-Za-z0-9+/]{40,}={0,2}(?![\w@+/=-]|\.\w)',
    short=r'(?![A-Z]?[a-z]{0,38}\s{0,99}$)[A-Za-z0-9+/]{1,39}={0,2}', end=r'(?=(?:\x1b\[[\d;]{0,9}m|\s){0,99}$)'), re.M)


def _without_logins(line):
    """What git and pnpm say can hold a password or a token, and people paste errors elsewhere. Rather a word too few than a login."""
    for pattern, kept in LOGINS:
        line = pattern.sub(kept, line)
    return line


def _step(command, folder, failed, tell=lambda text: None, patient=True, **more):
    """Runs one command to its end, with `more` in its environment. `tell` gets the end of its output as it grows, and at least once a second.
    One that is not `patient` fails when no sign of life comes for too long. In `failed` a second line says what to do from the terminal; the page has its own button."""
    path, mark = os.pathsep.join([os.path.dirname(_node()), services.places()]), secrets.token_hex(8)
    done, said = services.subprocess.Popen([services.program(command[0]), *command[1:]], cwd=folder, stdin=services.subprocess.DEVNULL,
                                           env={**os.environ, 'PATH': path, 'CI': '1', MARK: mark, **NO_LOGIN, **more},
                                           stdout=services.subprocess.PIPE, stderr=services.subprocess.STDOUT, bufsize=0), b''
    since, begun, silent, had, look = time.monotonic(), False, 0, 0, 0
    line = since
    with done:
        try:
            while True:
                if select.select([done.stdout], [], [], 1)[0]:
                    more = done.stdout.read(65536)
                    if not more:
                        break
                    said += more
                    if any(one.strip() and b'WARN' not in one for one in more.split(b'\n')):
                        since = line = time.monotonic()
                        begun = True
                if not patient and time.monotonic() > look:
                    look, count = time.monotonic() + SILENT / 10, _bytes_read(done.pid, mark)
                    if count - had >= ENOUGH:
                        since = time.monotonic()
                    if count - had >= ENOUGH or count < had:  # Less, when one of them has ended.
                        had = count
                if not patient and (time.monotonic() - since > (SILENT if begun else SILENT_FIRST) or time.monotonic() - line > LONGEST):
                    silent = time.monotonic() - line
                    _end(done.pid, mark)
                    break
                tell(said[-4096:].decode('utf-8', 'replace'))
        except BaseException:
            _end(done.pid, mark)
            raise
    if silent:
        ended = f'No package arrived for {silent // 60:.0f} minutes, so the download was ended. The network is gone, or very slow.'
    if done.returncode:
        failed, _, then = failed.partition('\n')
        lines = [_without_logins(line) for line in KEY_ROWS.sub(r'\1...', PRIVATE_KEY.sub(r'\1...', said.decode('utf-8', 'replace'))).strip().splitlines()]
        # The end can be a bare stack. The address or package that failed then stands further up.
        named = [line for line in lines[:-5] if re.search(r'https?://|ERR_|[\w-]@\d', line)][-2:]
        shown, network = named + lines[-5:], [line for line in lines[-200:] if NO_NETWORK.search(line)][-3:]
        if silent or network:
            failed, shown = ended if silent else 'The network was too slow, or broke off.' if SLOW.search(network[-1]) else 'The network did not answer. Is this computer online?', network or shown
        error = store.Refused('window', f'{failed} {then}'.rstrip() + '\nThe lines that matter were:\n    ' + '\n    '.join(shown))
        error.failed, error.lines = failed, shown  # Apart, for the page.
        raise error


def _fetch(way, source, commit):
    """Until here nothing outside bld's own folder was written, so a failed download can be tried again under the same yes."""
    while True:
        way.job('fetch', 'now')
        try:
            _install_window(source, commit, lambda note: way.job('fetch', 'now', note))
            return way.job('fetch', 'ok')
        except store.Refused as error:
            way.job('fetch', 'bad')
            if not way.trouble(error, retry=True):
                raise


def _install_window(source, commit, note=lambda text: None):
    count = []

    def packages(text):
        count.extend(re.findall(r'^Progress: .*\badded (\d+)', text, re.M)[-1:])
        note(f'{count[-1]} packages so far' if count else None)

    folder = _in_home('window', commit)
    if os.path.exists(folder + '/.git/bld-ready'):
        return
    changes.clear(folder)
    os.makedirs(os.path.dirname(folder), mode=0o700, exist_ok=True)
    print('Installing the window. This takes some minutes.')
    public = ['-c', 'credential.helper='] if source == WINDOW_SOURCE else []  # No login from a credential helper goes to bld's own address. One in ~/.netrc, a header setting or an address rewrite still does.
    quiet = {'GIT_SSH_COMMAND': 'ssh -oBatchMode=yes'} if public else {}  # A rewrite can lead to ssh, which would ask for a key's passphrase.
    alive = ['-c', 'http.lowSpeedLimit=1', '-c', 'http.lowSpeedTime=300']  # A line that is silent for five minutes ends it.
    _step(['git', *public, *alive, 'clone', '-q', '--no-checkout', source, folder], None, "The window's repository cannot be read. It may not be public "
          f'yet, or has moved: then get the newest bld.\nRun {_command()} setup again, or take away what is there with: {_command()} undo', packages, **quiet)
    _step(['git', 'checkout', '-q', '--detach', commit], folder, f'This release of the window is not in its repository. Get the newest bld, or take away what is there with: {_command()} undo')
    _step(['pnpm', 'install', '--frozen-lockfile'], folder, 'The packages of the window could not be installed.\n'
          f"Setup needs the internet, with npm's registry (registry.npmjs.org) and GitHub. Run {_command()} setup again, and what is already downloaded is kept. Or take it away with: {_command()} undo", packages, patient=False, **NO_LIMIT)
    with open(folder + '/.git/bld-ready', 'w'):
        pass


def _install_project(path, text):
    folder = _in_home('project')
    if not os.path.isdir(folder + '/.git'):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        _step(['git', 'init', '-q', '-b', 'main'], folder, 'The project of the window could not be made.')
        _step(['git', '-c', 'user.name=bld', '-c', 'user.email=bld@localhost', '-c', 'commit.gpgsign=false', 'commit', '-q', '--allow-empty', '-m', 'Start'],
              folder, 'The project of the window could not be made.')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    changes.write(path, text)


def _own_home(owner):
    """What the window's own home holds, as {path: text}: only its project is trusted, and only the owner may come in."""
    folder = os.path.join(services.user_home(), '.ultimate')
    return {os.path.join(folder, 'trust.json'): json.dumps({_in_home('project'): True}) + '\n',
            os.path.join(folder, 'settings.json'): json.dumps({'onboarding': False, 'tailscale': {'allow': [owner]}}) + '\n'}


def _home_links(answers):
    """The links in the window's own home: to the chats and running projects that it shows, and to the programs it starts."""
    links = {'.claude': _claude(), '.codex': os.path.join(os.path.expanduser('~'), '.codex'), '.ultimate/projects': _ultimate('projects')}
    if answers.get('codex'):
        links['.codex'] = answers['codex']['home']
    found = services.programs(_node(), [one['folder'] for one in answers['projects']])
    links.update({f'bin/{name}': path for name, path in found.items()})
    return {os.path.join(services.user_home(), name): target for name, target in links.items()}


def _home_differs(links, files):
    return (any(changes.fingerprint(path, 'link') != 'link ' + target for path, target in links.items())
            or any(not os.path.exists(path) or open(path).read() != text for path, text in files.items()))


def _install_home(prepared):
    home = services.user_home()
    changes.make_folder(_ultimate('projects'), prepared.log)
    os.makedirs(os.path.join(home, '.ultimate'), mode=0o700, exist_ok=True)
    changes.clear(os.path.join(home, 'bin'))
    os.mkdir(os.path.join(home, 'bin'), 0o700)
    for path, target in prepared.links.items():
        changes.clear(path)
        os.symlink(target, path)
    for path, text in prepared.home.items():
        changes.write(path, text)
    for folder in _own_code():
        if not os.path.isdir(folder):
            os.mkdir(folder)
        os.chmod(folder, 0o500)


def _ask_projects():
    """A running project looks at the list of Ultimate lanes only when somebody asks."""
    for place in ultimate.places():
        ultimate._ask(place['port'], 'collect')


def _keep_lost(log):
    """Before a note can go: where nothing stands any more, the backup is the only copy of what stood there before bld. It is kept, and named now and by undo. Without a place for it nothing goes on.
    Settings that had no file before are named too: they can have been moved, with bld's part in them."""
    for path, entry in log['paths'].items():
        if (entry['backup'] or entry['kind'] == 'json') and not changes.led_away(path, entry):
            line = ''
            try:
                if not os.path.lexists(path):
                    line = changes.left_alone(path, entry) + changes.keep_backup(path, entry)
                else:
                    with contextlib.suppress(store.Refused, OSError):  # One that cannot be read now stops nothing here. Undo looks again.
                        line = changes.had_before(path, entry)
            except store.Refused as error:
                raise store.Refused(error.code, f'{error} So this stopped here. When there is room, run it again.') from None
            if line and line not in log.get('kept', []):  # One that was broken off can have named it.
                print(line)
                log['kept'] = [*log.get('kept', []), line]
                changes.remember(log)


def _make_group(group, plan, log):
    """All changes of one agent, or none: after an error its files are as they were a moment ago."""
    mine, before = [one for one in plan if one['group'] == group], json.dumps(log)
    keep = _in_home('backups', 'now')
    changes.clear(keep)
    os.makedirs(keep, mode=0o700)
    done = []
    try:
        for number, change in enumerate(mine):
            if os.path.lexists(change['path']):
                changes.copy(change['path'], os.path.join(keep, str(number)))
            done.append((number, change['path']))
            changes.make(change, log)
        return None
    except (OSError, store.Refused) as error:
        for number, path in reversed(done):
            saved = os.path.join(keep, str(number))
            if changes.fingerprint(path, mine[number]['kind']) != mine[number]['after']:
                continue  # Never written, or newer than what bld wrote.
            try:
                changes.copy(saved, path) if os.path.lexists(saved) else changes.clear(path)
            except OSError:
                pass  # The same folder that refused the change. It still holds what it held.
        changes.remove_empty_folders(log)
        log.clear()
        log.update(json.loads(before))
        changes.remember(log)
        return f'{error.strerror}: {error.filename}' if isinstance(error, OSError) else str(error)
    finally:
        changes.clear(keep)


def _read():
    """The journal and the last answers, as they stand now."""
    return changes.journal(), _answers()


def _answers():
    """The answers of a setup. A computer that only joined another one has a few of its own in that file, and no window."""
    settings = changes.read_json(_in_home('settings.json'))
    return {} if settings.get('only_joined') else settings


MEANWHILE = '\nAnother bld command changed something meanwhile, so nothing was done yet. This is how it is now:'


def command_setup(arguments):
    if arguments not in ([], ['--terminal']):
        raise store.Refused('usage', 'Run: bld setup')
    store.stopped = 'Nothing was written.'
    if os.path.lexists(store.home()):
        store.private(store.home(), 'folder')
    log, old = _read()
    _own_names(log)
    _only_owner(f'{_command()} setup')
    lacking = [one for one, optional in check.tools([]) if not optional]
    if lacking:
        print(f'bld needs these programs first. Install them, then run {_command()} setup again:')
        _print(lacking)
        return 1
    with changes.alone():  # Only a try: a disk that cannot lock is named before the questions.
        pass
    source, commit = _release()
    if os.environ.get('BLD_WINDOW'):
        print(f'WARNING: BLD_WINDOW is set. The window comes from {source}, commit {commit}, and not from bld.\n'
              'That is the newest one there, whatever it is. On a Mac, bld asks it after the start whether it opens only for a paired device, and stops it if not.\n'
              'Whatever that code is, it can read your chats and answer in your name. Go on only if you set this yourself.\n')
    way = _way(arguments)
    try:
        try:
            return _set_up(way, Finder(old, log))
        except Exception as error:
            raise way.finder.anyway(error)
    except KeyboardInterrupt:  # Also in the instant in which one is taken off.
        store.stopped = way.finder.kept_in(store.stopped)
        raise
    finally:
        way.close()


def _way(arguments):
    if '--terminal' in arguments or services.MAC and os.environ.get('SSH_CONNECTION'):  # From afar a Mac's own screen cannot be reached.
        return TerminalWay()
    from bldlib import page
    return page.PageWay()


def _set_up(way, finder):
    """All ways of asking come through here, and only here something is written."""
    way.finder = finder
    window = _let_in_now()  # The list that the page or the terminal suggests from.
    asked = way.ask(finder)
    while True:
        for line in asked[1].notes if asked else ():
            print(line)
        if not asked or asked[1].same:
            answers = asked[0] if asked else finder.old
            services.insist(answers['port'])
            if missing(answers, finder.log):
                print('\nYour answers are in place, so no file is written again. bld goes on with what is still missing.')
                with changes.alone():
                    log, old = _read()
                    if old != answers:
                        raise store.Refused('changed', f"Setup's answers changed meanwhile, so nothing was done. Run again: {_command()} setup")
                    _finish(way, answers, log, {})
                return 0
            print('\nEverything is already as you want it. Nothing was changed.')
            if finder.log.get('unfinished'):  # What was missing came right by itself. Else answers that are switched off later would count as missing.
                with contextlib.suppress(store.Refused), changes.alone():  # Another command at work: then the next setup does it.
                    log, old = _read()
                    if old == answers and log.pop('unfinished', None):
                        changes.remember(log)
            return _left(answers, finder.log)
        answers, prepared = asked
        if way.agree(prepared):
            with contextlib.suppress(store.Refused):  # A damaged list: what comes now writes it new without them, or stops and says who is still in.
                finder.take_off()
                print(finder.told, end='\n' * bool(finder.told))
            try:
                with changes.alone():  # Until the end. The questions can stand there for hours, and another setup can have finished.
                    log, old = _read()
                    listed = _let_in_now()
                    if old != finder.old or listed != (window and [one for one in window if one not in finder.gone]):  # A device that somebody took out meanwhile, also in the window's own list alone, must not come back through these answers.
                        raise store.Refused('changed', f"Setup's answers changed meanwhile, so nothing was written. Run again: {_command()} setup")
                    if log == prepared.log:
                        _still_so(prepared.answers, old, prepared.others, prepared.unseen)
                        return _carry_out(way, prepared, old, listed)
            except store.Refused as error:
                way.trouble(finder.anyway(error))
                raise
            print(MEANWHILE)
            finder.log = log
            _own_names(log)
        elif not way.asks_again:
            print(finder.kept_in('Nothing was written.'))
            return 1
        asked = way.ask(finder) if way.asks_again else (answers, prepare(answers, finder.log, finder.old))


def missing(answers, log):
    """The findings of `bld check` that keep an earlier setup from being all right. What is only off counts until the first setup came to its end."""
    first = ('phone', 'answers') if log.get('unfinished') else ()
    return [one for one in check.everything(answers, log, _own_code()) if one['state'] in ('broken', 'missing') and one['part'] != 'error log'  # That tells of what was.
            or one['state'] == 'off' and one['part'] in ('window', 'private address', *first)]


def _finish(way, answers, log, results):
    """What comes after the files. Only when the way has come to its end is a first setup finished."""
    if way.after(answers, log, results) and log.pop('unfinished', None):
        changes.remember(log)


def _second_look(prepared, old):
    """The same plan from the files as they are after the download, which took minutes. `anew` holds what is not as it was agreed to."""
    if changes.fingerprint(_in_home('program'), 'folder') != prepared.program:
        raise store.Refused('changed_now', f'The program in {_source()} was changed while setup ran. No file outside bld\'s own folder was changed. Run {_command()} setup again.')
    now = prepare(prepared.answers, prepared.log, old)
    now.anew = [now.window[::2] + (now.window[1],)] * (now.window[1] != prepared.window[1]) + [
        (services.user_home(), "the window's own home: a program or folder that it leads to has moved", '')] * ((now.links, now.home) != (prepared.links, prepared.home))
    files = [[(change['path'], change['now'], change['after']) for change in one.plan] for one in (now, prepared)]
    return now, bool(now.anew) or files[0] != files[1] or now.dropped != prepared.dropped


def _carry_out(way, prepared, old, listed=None):
    log, answers, commit = prepared.log, prepared.answers, prepared.answers['commit']
    store.stopped = (f'What setup has written so far is still there, in {_in_home()} and in the files it had named. '
                     f'Run {_command()} setup again and it goes on from there, or take it away with: {_command()} undo')
    log['made'] = _own_names(log)
    if not os.path.lexists(_window_data()) or _is_window_data(_window_data()):
        log['data'] = _window_data()
    above = _ultimate('projects')
    if os.path.lexists(_window_data()) and os.path.dirname(_window_data()) == above:  # Left by an undo that kept it. Only when empty does the next one take these.
        log['folders'] += [changes.place(one) for one in (above, os.path.dirname(above)) if len(os.listdir(one)) == 1]
    if not old:
        log['unfinished'] = True  # Its phone and its answers come last. Until then a new start goes on with them.
    os.makedirs(store.home(), mode=0o700, exist_ok=True)
    # A crash from here on leaves a journal, so that undo knows every file.
    if services.MAC and 'power' not in log:
        log['power'] = check.power()
    if _new_logins():
        log['logins'] = _agent_logins()  # The window's agent library makes this file, empty, and the folders above it.
        above = os.path.dirname(_agent_logins())
        log['folders'] += [changes.place(one) for one in (above, os.path.dirname(above)) if not os.path.lexists(one)]
    log.pop('ports', None)  # Of an undo that was broken off. Another program can have such a port by now.
    changes.remember(log)
    _install_program()
    _fetch(way, prepared.source, commit)
    first, (prepared, changed) = prepared, _second_look(prepared, old)
    if changed and not way.agree(prepared, again=True):
        print(f'{way.finder.told} A page that is open there can still show new text until the window restarts.\n' * bool(way.finder.told) + way.finder.kept_in('No file outside its own folder was changed. Run bld setup again, or bld undo.'))
        return 1
    plan, dropped = prepared.plan, prepared.dropped
    way.job('agents', 'now')
    _keep_damaged(prepared.window[0], answers)
    if _let_in_now() != listed:  # By hand, while the download ran or the second yes was awaited: no other command can.
        raise store.Refused('changed_now', "The window's list of devices was changed while setup ran, or it cannot be read any more, so setup stopped before it wrote there. "
                            f"No file outside bld's own folder was changed. Run {_command()} setup again.")
    on = answers.get('telemetry') is True
    problem, window = None, prepared.window[1]
    if on:
        try:
            if prepared.telemetry:
                telemetry.begin(log, prepared.telemetry)
            else:
                problem = telemetry.RETRY
        except (OSError, store.Refused):
            problem = telemetry.RETRY
        if problem:
            window = prepared.plain_window
            answers = {**answers, 'telemetry': False}
    elif log.get('telemetry') or any(map(services.telemetry_job, dropped)):
        problem = telemetry.stop(log)
        if prepared.telemetry is False:
            problem = telemetry.RETRY_OFF
    _install_project(prepared.window[0], window)
    way.finder.chosen = None  # The rest has words of its own.
    _install_home(prepared)
    _write_answers(answers)
    if set(old.get('ultimate', [])) - set(answers['ultimate']):
        _ask_projects()  # Before the add-on goes, so that a project that is no lane any more drops its tool.
    _keep_lost(log)  # Not before the devices are written: taking one off waits for nothing.
    for path in dropped:
        if not (problem and services.telemetry_job(path)):
            for text in filter(None, changes.put_back(path, log)):
                print(text)
    results = {group: _make_group(group, plan, log) for group in
               [SHARED] + [CLAUDE] * ('claude' in answers['agents']) + [ULTIMATE] * ('ultimate' in answers['agents']) +
               [a.title() for a in ('gemini', 'codex') if a in answers['agents']]}
    if on:
        try:
            if problem or _make_group(telemetry.GROUP, plan, log):
                problem = telemetry.RETRY
        except (OSError, store.Refused):
            problem = telemetry.RETRY
        results[telemetry.GROUP] = problem
    elif problem:
        results[telemetry.GROUP] = telemetry.RETRY_OFF
    elif log.get('telemetry'):
        services.forget()
        telemetry.forget(log)
    if first.linger:
        log['linger'] = services.linger(True)
        changes.remember(log)
    way.job('agents', 'bad' if any(value for group, value in results.items() if group != telemetry.GROUP) else 'ok')
    way.job('start', 'now')
    if results[SHARED] is None:
        try:
            if first.restart or _restarts(prepared):
                _end_lanes(way, 'bld service start', 'The new files and settings are written already, and the window uses them after its next start. ')
                services.start()
                services.wait(answers['port'], lambda: way.job('start', 'now'))
            services.insist(answers['port'], known=True)
        except store.Refused as error:
            results[SHARED] = str(error)
    if on and not results[telemetry.GROUP]:
        try:
            telemetry.start(log)
        except (OSError, store.Refused):
            results[telemetry.GROUP] = telemetry.RETRY
    way.job('start', 'bad' if results[SHARED] else 'ok')
    if answers['ultimate'] != old.get('ultimate', []):
        _ask_projects()
    print()
    for group, problem in results.items():
        print(f'{"Pi Durable agent" if group == ULTIMATE else group}: {"ready" if problem is None else "failed. " + problem}')
    if not any(results.values()):
        if 'codex' in answers['agents']:
            print(CODEX_TRUST, 'Run bld answers on again if you allowed Claude Code only.')
        inside = answers['devices'] and not services.MAC  # On Linux a chosen device is in already.
        store.stopped = ('bld is set up.' + ('' if inside else ' For your phone, run: bld phone add.')
                         + (' To let your phone answer, run: bld answers on' if {'claude', 'codex'}.intersection(answers['agents']) else ''))
    _finish(way, answers, log, results)
    return 1 if any(results.values()) else 0


# Joining another computer, whose window then shows the lanes of this one

NAME = re.compile('[a-z0-9][a-z0-9-]{0,62}')
CODE = re.compile('[0-9A-Z]{4}(-[0-9A-Z]{4}){3}')
STAYS = 'The ssh login from there stays as it is: bld neither made it nor takes it away.'


def _joined():
    """Whether another computer is let in here, or shall be."""
    return any(os.path.lexists(_in_home(name)) for name in ('main.json', 'main.word'))


def _lost(name):
    return f'Lost {name}? Run `bld leave` here, take every key of it out of `~/.ssh/authorized_keys`, remove it in Tailscale, and restart this computer: that ends the connections it has open.'


def command_join(arguments):
    """Let the computer with the window show the lanes of this one. Without arguments the same one goes on, with the program in this folder.
    However it stops before it writes, it says who is still let in: a new line for another one does not shut out the one from before."""
    store.stopped = nothing = 'Nothing was written.'
    try:
        done = _join(arguments)
    except store.Refused as error:
        raise store.Refused(error.code, f'{error}{_stays_in(nothing)}') from None
    except KeyboardInterrupt:
        store.stopped += _stays_in(nothing)
        raise
    if _stays_in(nothing):
        print(_stays_in(nothing)[1:])
    return done


def _stays_in(nothing):
    now = store.stopped == nothing and _who_is_in()  # From the first write on, `_how_it_stands` says it.
    return f'\n{_line(now["main"])} is STILL let in here. To shut it out, run: bld leave' if now and now['in'] else ''


def _join(arguments):
    if arguments and not (len(arguments) == 2 and NAME.fullmatch(arguments[0]) and CODE.fullmatch(arguments[1].upper())):
        raise store.Refused('usage', 'Paste the whole line that the other computer shows, like: ./bld join studio-mac 7KQM-2RXP-9TFW-H4CD')
    from bldlib import far
    if os.path.lexists(store.home()):
        store.private(store.home(), 'folder')
    _own_names(changes.journal())
    again = f'{_command()} join' + (f' {arguments[0]} CODE' if arguments else '')
    _only_owner(again)
    lacking = [one for one, optional in check.tools(['claude'], window=False) if not optional]
    if lacking:
        print('bld needs these programs first. Install them, then paste the line again:')
        _print(lacking)
        return 1

    def let_in():
        try:
            return far.state()
        except store.Refused:  # Not with the command that makes the file safe: then the one from before would be in again.
            raise store.Refused('unsafe_folder', check.UNSAFE + (f' Then run here: {again}' if arguments else ' Then make a new line on the one with the window: bld computers add NAME')) from None
    seen = (log, old), now = _read(), let_in()
    if not arguments and not (now and now['joined']):  # A join that broke off leaves its name, and only its line has the code.
        raise store.Refused('not_joined', (f'{now["main"]} has not come in yet. Paste its line again, or a new one.' if now else 'No computer is let in here.') + ' The one with the window shows the line for that: bld computers add NAME')
    main, code = (arguments[0], arguments[1].upper()) if arguments else (now['main'], None)
    if main == socket.gethostname().split('.')[0].lower():
        raise store.Refused('this_computer', f'This is {main} itself. Paste the line on the computer whose lanes it shall show.')
    if old and _program_differs():
        raise store.Refused('other_version', f'This computer has a bld of its own, from another version. Bring that one up to date first, in this folder: ./bld setup. Then run here: {again}')
    answers, prepared = _join_plan(log, old)
    may = _may_come_in(main, now, bool(old), prepared, again, bool(code))
    if may is None:
        print('Nothing was written.')
        return 1
    with changes.alone():
        if (_read(), let_in()) != seen:
            raise store.Refused('changed', f'Something changed meanwhile, so nothing was written. Run again: {again}')
        return _let_in(main, code, now, may, answers, prepared, old)


def _join_plan(log, old):
    """What this computer needs so that another one can show its lanes: (the answers to save, the plan). A bld of its own has that already, and stays as it is."""
    before = old or changes.read_json(_in_home('settings.json'))
    if 'claude' in old.get('agents', []) or old and old.get('claude'):
        return old, Prepared(plan=[], dropped=[], inside=[], log=log, linger=False)
    small = {**_known_by(), 'only_joined': True, 'agents': ['claude'], 'projects': [], 'skills': False, 'allow': _may_use_bld(before)}
    plan, dropped = _plan(small, log)
    if old:
        return {**old, **_known_by(), 'allow': small['allow']}, Prepared(plan=[one for one in plan if one['group'] == CLAUDE], dropped=[], inside=[], log=log, linger=False)
    linger = not services.MAC and not services.lingers()
    inside = [(_in_home('program'), 'a copy of this program', '')] * _program_differs() + [
        ('lingering', 'switched on for you, so your lanes run while nobody is logged in', '')] * linger
    return small, Prepared(plan=plan, dropped=dropped, inside=inside, log=log, linger=linger)


def _may_come_in(main, now, own, prepared, again, replaces):
    """The owner's yes with the password, and then until when `main` may answer: a time, or 0 for only looking. None without a yes."""
    if now and now['in'] and replaces:
        print(f'\n{_line(now["main"])} stays let in until you have answered the last question and bld says that {main} may come in. '
              f'If {_line(now["main"])} is lost or stolen, stop here and run first: bld leave. That shuts it out at once. Then paste this line again.')
    print(f'\nThe window on {main} will show the lanes of this computer: Pi Durable agents by name, project and state, and Claude Code lanes also with their chats, questions and permission requests. '
          'It can also show Codex and Gemini lanes and read their current chats while they run, even if you say no to answers. Write and answer in Codex or Gemini itself. '
          f'Each Claude Code permission request comes with the whole command, also when {main} may not answer. Only one that is too long or hides something comes without. '
          'bld keeps a copy of each file that it changes outside its own folder, and bld undo puts them back.\n')
    inside = [*prepared.inside, (_in_home('main.json'), f'that {main} is let in, with the secret that both share', '')]
    open_computer = _open_computer()
    if not _agreed(prepared, inside, f'\nEvery program that runs as you on {main}, agents included, can log in here. '
                   'If you also allow answers it can answer Claude Code in your name, approvals included.\n' + (f'\n{open_computer} So your yes proves nothing here.\n' if open_computer else '')):
        return None
    if not open_computer:
        phone._prove_owner(f'{main} is let in', again)
    # Always asked, also when answers are on already: that switch is about the phone, and this is about another computer.
    off = own and not _answers_on()
    print(f'\nMay {main} answer here, for 30 days?' + (" This also switches answers on for the phone of this computer's own bld." if off else '') + ' Without a yes it can only look.')
    return time.time() + questions.ANSWERING_LIFE if _yes('Let it answer?', 'n') else 0


def _answers_on():
    if not os.path.exists(_in_home('notebook.sqlite3')):  # Nothing is made before the yes.
        return False
    with store.notebook() as db:
        return questions.answering(db)['enabled']


def _let_in(main, code, now, may, answers, prepared, old):
    from bldlib import far
    log, done = prepared.log, False
    store.stopped = f'What was written so far is still there. Run the same line again and it goes on, or take it away with: {_command()} undo'
    cleared = False
    try:
        log['made'] = _own_names(log)
        changes.remember(log)  # From here on undo knows every file.
        # The one before goes first, and what it sent. In its place stands a note that lets nobody in. A `bld leave` takes that away, and the last step refuses.
        cleared = far.expect(main) if code else bool(may) or far.permit(None)
        if not cleared:
            if code:
                raise store.Refused('busy', _notebook_fault() or 'The notebook is busy. If that comes back, restart this computer first.')
            _taken_back(False, 'bld join, and say no again')  # `bld leave` would shut this one out.
        _keep_lost(log)  # Not before the one from before is out.
        if not _write_join(main, may, answers, prepared, old):
            print(f'Correct that first. {_how_it_stands(main, code, now, cleared)}')
            return 1
        with _undisturbed():
            try:
                far.permit(may or None, main, code)  # The last step, in one write. Before it nobody new can come in, however this ends.
                done, store.stopped = True, f'{main} ' + ('may come in now. Shut it out with: bld leave' if code else 'may answer here now.' if may else 'can look here, but not answer.')
            except BaseException:  # It can have written already, and then the new one could come in.
                if code:
                    far.forget()
                raise
    except KeyboardInterrupt:
        if not done:
            store.stopped = _how_it_stands(main, code, now, cleared)
        raise
    except Exception as error:  # Whatever it is, the person reads it first.
        first, kind = (str(error), error.code) if isinstance(error, store.Refused) else (f'{type(error).__name__}: {error}', 'broken_off')
        raise store.Refused(kind, first if kind == 'no_main' else f'{first}\n{_how_it_stands(main, code, now, cleared)}') from error
    print(f'\n{main} ' + ('may come in now. Go on there, within an hour after its line was made.' if code else 'goes on as before.') + (' It may answer here for 30 days.' if may else ' It can look, but not answer.'))
    print(f'Shut it out any time with: bld leave. {_lost(main)}')
    if not old:
        _path_hints()
    return 0


MAY_ARRIVE = 'What it sent before may still reach a lane until this has run to its end.'
FROM_EARLIER = 'If a computer was let in here before, what it sent may still reach a lane until this has run to its end.'


@contextlib.contextmanager
def _undisturbed():
    """A Ctrl-C in here waits until the end, so that it cannot stop between a write and what must follow it."""
    before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


def _how_it_stands(main, code, now, cleared):
    """For every way out of a join before its last step: who is out, who is in, what may still arrive, and what to run."""
    still = _who_is_in()
    if still and still['joined']:
        return f'{still["main"]} is still let in, ' + ('as before.' if still['until'] == now['until'] else 'and may answer now.' if still['until'] else 'but can only look now.' + ('' if cleared else f' {MAY_ARRIVE}')) + (' Run the same line again.' if code else f' Run again: {_command()} join')
    out = 'The connection from before is out. ' if now and now['joined'] else ''
    if not cleared and (out or os.path.exists(_in_home('notebook.sqlite3'))):  # On a second try nobody was in any more as it began, and without a notebook nothing can wait.
        out += (MAY_ARRIVE if out else FROM_EARLIER) + ' '
    return f'{out}{main} is not let in yet. Run the same line again. To take away what was written so far: {_command()} undo'


def _write_join(main, may, answers, prepared, old):
    """All that a join writes, but not yet who may come in. False when an agent's files could not be changed."""
    log = prepared.log
    if not old:
        _install_program()
    _write_answers(answers)
    for path in prepared.dropped:
        for text in filter(None, changes.put_back(path, log)):
            print(text)
    if prepared.linger:
        log['linger'] = services.linger(True)
        changes.remember(log)
    failed = {group: problem for group in (SHARED, CLAUDE) for problem in [_make_group(group, prepared.plan, log)] if problem}
    if failed:
        print('\n'.join(f'{group}: failed. {problem}' for group, problem in failed.items()))
        return False
    if not old:
        services.start(window=False)
    if may:
        with store.notebook() as db:
            if not questions.answering(db)['enabled']:
                questions._switch(db, True)
            ends = questions.answering(db)['expires_at']
        if ends < store.stamp(may - 60):  # Both must be on.
            print(f'Answers were on here already, and end before the 30 days: on {ends[:10]}. For the rest, run then: bld answers on')
    return True


AWAY = 'One on a disk that was away was not looked at.'
CANNOT_SAY = 'bld cannot say whether another computer is let in here. If its folder belongs on a disk, connect it.'
BUSY = 'What that computer sent before may still reach a lane, because the notebook is busy. Run in a minute: {}. If this comes back, restart this computer and run it again.'


def _taken_back(done, again='bld leave'):
    if not done:
        fault = _notebook_fault()
        print(f'bld could not look whether something that computer sent before may still reach a lane. {fault}\nThen run: {again}' if fault else BUSY.format(again))


def _who_is_in():
    from bldlib import far
    try:
        return far.state()
    except Exception:  # A main.json that is open to others counts for nobody. Whatever it is, it must not stop a `bld leave`.
        return None


def _shut_out():
    """Nobody is let in from here on. False when the notebook was busy, so that what was sent before may still arrive."""
    from bldlib import far
    return far.forget()


def _proved(place, seen):  # In this order: its disk can come back or go away in between. Then this was another folder than the one that lets somebody in.
    return (seen or changes.is_set_up()) and _place() == place and not _joined()


def _nobody(says='No other computer is let in any more'):
    return f'{says} through the folder that bld found at {store.home()}. {AWAY}'


def _shutting_stopped(place, seen):
    """After a Ctrl-C while bld shuts the other computer out."""
    still = _who_is_in()
    return (f'{_line(still["main"])} is still let in here.' if still else f'{_nobody()} {MAY_ARRIVE}' if _proved(place, seen) else CANNOT_SAY) + ' Run: bld leave'


def _place():
    with contextlib.suppress(OSError):
        found = os.stat(store.home())
        return found.st_dev, found.st_ino


@store.behind_a_link()
def command_leave(arguments):
    """Shut the other computer out, at once: also while a setup is at work, which holds the lock for minutes."""
    if arguments:
        raise store.Refused('usage', 'Run: bld leave')
    _only_owner('bld leave', harmless=True)
    place, joined, now = _place(), _joined(), _who_is_in()
    try:
        done = _shut_out()  # First, whatever comes after. Also when nobody is in: an earlier leave can have ended before this.
    except KeyboardInterrupt:  # Shutting out comes first, and then only the notebook can keep this waiting.
        store.stopped = _shutting_stopped(place, now)
        raise
    if not _proved(place, now):
        if joined and not _joined() and _place() == place:
            print('An entry of another computer, damaged or out of date, was here. It is gone now.')
        _taken_back(done)
        if _joined() or changes.is_set_up():
            raise store.Refused('moved', (f'An entry of another computer stands in {store.home()} now, and may let it in.' if _joined() else f'{store.home()} was moved, replaced or changed while bld leave ran.')
                                + ' So bld cannot say that nobody is let in here. If that folder belongs on a disk, connect it. Run again at once: bld leave')
        raise store.Refused('no_setup', f'bld found no setup of its own in {store.home()}, so it cannot say that nobody is let in. If bld was never set up here, or you took it away with bld undo, there is nothing to do. '
                                        'If that folder belongs on a disk, connect it and run this again.')
    store.stopped = _nobody() + ('' if done else f' {MAY_ARRIVE} Run again: bld leave')
    if not joined:
        print(_nobody('No other computer is let in'))
        _taken_back(done)
        return 0 if done else 1
    name = _line(now['main']) if now else 'The other computer'
    print(f'{name} can no longer look or answer here through the folder that bld found at {store.home()}, from the first moment of this command on. {AWAY} {STAYS}\n{_lost(name if now else "it")}')
    print('bld itself stays on this computer. To take it away: bld undo')
    _taken_back(done)
    return 0 if done else 1


# Looking

def _print(findings):
    for one in findings:
        print(f'{one["state"]:8} {one["part"]}: {one["text"]}')
        if one['fix']:
            print(f'{"":8}   {one["fix"]}')


def _left(answers, log):
    left = [one for one in check.everything(answers, log, _own_code()) if one['state'] != 'working']
    if left:
        print('\nLeft for you:')
        _print(left)
    print(f'\nNext: open docs/start.md in {_in_home("program")} for the steps on your phone. Look again any time with: bld check')
    _path_hints()
    return 0


def _path_hints():
    if os.environ.get('BLD_HOME'):
        print("BLD_HOME is set. Set it in your shell's profile too, or your lanes will not find this bld.")
    if not {os.path.join(os.path.expanduser('~'), '.local/bin')} & set(os.environ.get('PATH', '').split(os.pathsep)):
        print('~/.local/bin is not on your PATH, so you must type ~/.local/bin/bld. Add it to your shell\'s profile. Lanes find bld without that.')


def command_check(arguments):
    if arguments not in ([], ['--json']):
        raise store.Refused('usage', 'Run: bld check, or: bld check --json')
    try:
        findings = check.everything(changes.read_json(_in_home('settings.json')), changes.journal(), _own_code())
    except store.Refused as error:
        findings = [*check.main_computer(), check.found('bld', 'broken', str(error), 'Do what the line says, then run: bld check')]  # With a damaged file or a closed folder too: other computers' advice asks for that line.
    if arguments:
        print(store.as_json(findings))
    else:
        _print(findings)
    # Setup can do nothing about a list that could not be checked, so that is no part that is missing. But a script must not read it as well.
    return 1 if any(one['state'] in ('broken', 'missing') or one['part'] == 'devices' and one['text'].startswith(check.UNCHECKED) for one in findings) else 0


def command_service(arguments):
    """Start or stop the window, or say how it is."""
    if arguments not in (['start'], ['stop'], ['state']):
        raise store.Refused('usage', 'Run: bld service start | stop | state')
    if arguments == ['state']:
        _print(services.state(_settings()['port']))
        return
    _only_owner(f'bld service {arguments[0]}')
    with changes.alone():  # A start while undo works would bring the window back.
        _start_or_stop(arguments, _settings())


def _settings():
    settings = _answers()
    if not settings:
        raise store.Refused('no_setup', 'This computer has no window of its own: another one shows its lanes. For one here too, run: bld setup' if _joined() else
                            'bld is not set up on this computer. Run: bld setup')
    return settings


def _start_or_stop(arguments, settings):
    way = TerminalWay()
    if arguments == ['start']:
        _end_lanes(way, 'bld service start')
        services.start()
        services.wait(settings['port'])
        services.insist(settings['port'])
        if settings.get('telemetry') is True:
            try:
                telemetry.start(changes.journal())
            except (OSError, store.Refused):
                print(telemetry.RETRY)
        _print(services.state(settings['port'])[:1] + (check.pairing(settings['port'])[:1] if services.MAC else []))
        return
    services.insist(settings['port'])  # One that opens to anybody must not come back at the next login.
    _end_lanes(way, 'bld service stop')
    if settings.get('telemetry') is True:
        try:
            log = changes.journal()
        except (OSError, store.Refused):
            log = {}  # No proof of ownership. Disable counting in the answers instead.
        problem = telemetry.stop(log, temporary=True)
        if problem:
            print(problem + ' Run: bld telemetry off')
    address = services.stop()
    print('The window is stopped until you start it, or until this computer starts again.' + ('' if _given_up else ' Your lanes run on.') + (f'\n{address}' if address else ''))


# Taking it away

AS_BEFORE = 'put back as it was before bld'


def _way_back(path, log):
    if not os.path.lexists(path):
        return 'not there any more, so bld puts nothing back'
    if changes.led_away(path, log['paths'][path]):
        return 'bld cannot tell that this still leads where it led at setup, so it is left as it is'
    try:
        if changes.unusable(path, log['paths'][path]):
            return 'bld cannot use its copy from before setup, so this is left as it is'
        changes.check_way(path, log['paths'][path])
        changed = changes.kept(path, log['paths'][path])
    except store.Refused:
        return 'bld cannot take its part out of this file, so it is left as it is. The end of undo names the lines'
    return 'changed since setup, so only what bld added is taken out, and a copy is kept' if changed else AS_BEFORE


def _agent_logins():
    return os.path.join(os.path.expanduser('~'), '.pi/agent/auth.json')


def _new_logins():
    """Whether the file of the window's agent library will be bld's: at the first setup, when there is none yet."""
    return (not os.path.lexists(_in_home('setup.json')) or changes.read_json(_in_home('settings.json')).get('only_joined')) and not os.path.lexists(_agent_logins())


def _holds_nothing(path):
    try:
        with open(path, 'rb') as file:
            text = file.read()
        return not text.strip() or json.loads(text) == {}
    except (OSError, ValueError, RecursionError):
        return False


def _pnpm_cache():
    """pnpm names this folder only when the person chose one. Else it is the usual place for caches."""
    chosen = services.run('pnpm', '-C', _in_home(), 'config', 'get', 'cache-dir').stdout.strip()
    usual = os.path.join(os.path.expanduser('~'), 'Library/Caches' if services.MAC else '.cache')
    return chosen if os.path.isabs(chosen) else os.path.join(os.environ.get('XDG_CACHE_HOME') or usual, 'pnpm')


def _pnpm_versions():
    """Where pnpm 12 keeps the version of itself that the window asks for. `pnpm store path` does not name it."""
    usual = os.path.join(os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), 'Library' if services.MAC else '.local/share'), 'pnpm')
    return os.path.join(os.environ.get('PNPM_HOME') or usual, 'package-manager-store')


def _program():
    """This bld by its full path, for a line to copy: its link can be gone, and then the program too."""
    return _in_home('program/bld') if os.path.isfile(_in_home('program/bld')) else os.path.join(_source(), 'bld')


def _still_in():
    """The first line of an undo that does nothing, while another computer is let in here."""
    now = _who_is_in()
    return f'{_line(now["main"]) + " is STILL" if now and now["joined"] else "Another computer may STILL be"} let in here. End that first, run: {shlex.quote(_program())} leave\n' if _joined() else ''


def _stuck(log):
    lines = [text for text in (changes.by_hand(path, entry) for path, entry in log['paths'].items()) if text]
    if lines:
        print(_still_in() + 'Nothing was changed. These files hold your own newer changes, so bld does not put its old copies over them:')
        print('  ' + '\n  '.join(lines))
        print('Then run bld undo again.')
    return bool(lines)


def command_undo(arguments):
    if arguments:
        raise store.Refused('usage', 'Run: bld undo')
    store.stopped = 'Nothing was changed.'
    try:
        _only_owner('bld undo')
    except store.Refused as error:
        now = _who_is_in() if error.code == 'damaged' else None
        if now:  # Undo has to wait for the notebook. This need not.
            place, name = _place(), _line(now['main'])
            still = f'{name} is STILL let in here. To shut it out, run: bld leave'
            store.stopped = f'Nothing was changed. {still}'
            print(f'bld undo cannot begin yet, because of its notebook. But {name} can still come in here.')
            try:
                if _yes('Shut it out now? A yes ends the connection, and joining again needs a new line', 'n'):
                    store.stopped = 'Undo has not begun. To shut the other computer out, run: bld leave'
                    done = _shut_out()
                    print((_nobody('Nobody is let in any more') if _proved(place, now) else CANNOT_SAY) + ' But bld cannot take back what that computer sent before, so that may still reach a lane.' * (not done))
                else:
                    print(store.stopped)
            except KeyboardInterrupt:
                store.stopped = f'Undo has not begun. {_shutting_stopped(place, now)}' if store.stopped.startswith('Undo') else store.stopped
                raise
            except store.Refused as refused:  # No answer, or bld's folder cannot be written. What to do about the notebook follows.
                print(refused if refused.code == 'no_answer' or not _who_is_in() else f'{refused}\n{still}')
        raise
    with contextlib.ExitStack() as held:
        return _undo(held)


def _traces(log):
    """What outside bld's folder surely leads into it, while the notes do not say what stood there before: the commands that take it away, and a line about a folder that holds something of the owner's too. bld only names them here."""
    found, home, config = [], os.path.expanduser('~'), os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
    jobs = [(os.path.join(home, 'Library/LaunchAgents', f'{one}.plist'), f'launchctl bootout gui/{os.getuid()}/{one}') for one in (services.WINDOW, services.LANES, services.TELEMETRY)] if services.MAC else [
        (os.path.join(config, 'systemd/user', unit), f'systemctl --user disable --now {unit}') for unit in (services.UNIT, services.TIMER, services.COUNTER)]
    for path, end in jobs:
        entry = log['paths'].get(path)
        if entry and changes.led_away(path, entry):
            continue  # Undo leaves it alone and names it.
        state = changes._ours(path, entry) if entry else 'gone'
        # What will stand there after undo: the copy from before, which can be bld's own too after a setup without the older notes, or what is there now. A file that the owner changed is not for this list: `_stuck` names it.
        after = {'same': entry and changes._saved(entry), 'gone': path}.get(state)
        with contextlib.suppress(OSError), open(after or os.devnull, encoding='utf-8', errors='replace') as file:
            if _in_home('') in file.read():
                found.append(f'{end}; rm {shlex.quote(path)}')
    addon, names, same = _ultimate('extensions/bld'), ('bld', *SKILLS), os.path.join(os.path.dirname(_program()), 'addons/ultimate')
    for path in [*(_claude('skills', one) for one in names), *(_ultimate('skills', one) for one in names), addon, os.path.join(home, '.local/bin/bld')]:
        if path not in log['paths'] and os.path.islink(path) and os.readlink(path).startswith(_in_home('')):
            found.append(f'rm {shlex.quote(path)}')
    if addon in log['paths'] or not os.path.isdir(addon) or os.path.islink(addon) or changes.fingerprint(addon, 'folder') != changes.fingerprint(same, 'folder'):
        return found, ''
    own = changes.theirs(addon)
    return found + [f'rm -r {shlex.quote(addon)}'] * (not own), f'{addon} is of bld, but it holds something of yours: {_line(", ".join(own))}. Keep what you need of it, then delete that folder yourself.\n' if own else ''


def _led_here(path, log):
    """Whether a noted path leads to this file now, but not at setup. `put_back` names such a file."""
    return any(one != path and os.path.realpath(one) == path for one in log['paths'])


def _rules(log):
    """The rules for bld in Claude Code's settings that the notes do not name. The owner can have written them, so undo never takes them out."""
    path = os.path.realpath(_claude('settings.json'))
    noted = [item for _, item in log['paths'].get(path, {}).get('value', [])]
    with contextlib.suppress(store.Refused, KeyError, TypeError):
        return [one for one in messages.ALLOW if one not in noted and one in changes.read_json(path)['permissions']['allow'] and not _led_here(path, log)]
    return []


def _last_word(notes, left):
    """The only place where undo says that all is as before. Whatever speaks against that, or that bld could not see, must be in `notes`."""
    return 'bld is gone. Please read these lines:' if notes or store.out else 'Every file that setup changed is as it was before bld.' if left else 'Everything is as it was before bld.'


def _not_noted(log, answers):
    """At the end of undo: what is still there and can be the owner's own or bld's. With one of these, not everything is surely as before."""
    rules, lines = _rules(log), []
    if rules:
        lines.append(f'{_claude("settings.json")} still holds {", ".join(rules)}. bld has no note that it wrote them, so it leaves them.')
    for one in answers.get('projects', []):
        with contextlib.suppress(store.Refused, OSError):
            path = _project_settings(one['folder'])
            if one.get('port') and path not in log['paths'] and not _led_here(path, log) and changes.read_json(path).get('port') == one['port']:
                lines.append(f'{path} still holds the port {one["port"]}. bld has no note that it wrote it, so it leaves it.')
    return lines


def _any_other():
    return f'On every other computer whose lanes this window showed, run: {store.look_there()}'


def _must_leave(log, settings):
    """The computers that must run `bld leave`, by all four places that can name one, and whether that is surely all: False when a place is silent that should speak."""
    names, sure, window = {*_others(), *log.get('others', [])}, not log.get('unsure') and bool(settings), _in_home('project/.ultimate/settings.json')
    try:
        names |= {_line(one['ssh']) for one in settings.get('fleet', [])}
        if 'project' in log['made']:  # Else an undo that did not finish has deleted it, and noted what it said.
            sure = sure and os.path.isfile(window)
            places = [one.get('lanes') or [] for one in changes.read_json(window).get('cockpit', {}).get('places', [])] if os.path.isfile(window) else []
            shown = {_line(lane[len('computer/'):]) for some in places for lane in some if lane.startswith('computer/')}
            names, sure = names | shown, sure and (not shown or os.path.isdir(_in_home('computers')))
    except (store.Refused, AttributeError, KeyError, TypeError):
        sure = False
    return sorted(names), sure


def _shut_us_out(names):
    return f'Run on {", ".join(names)}: {store.look_there()} Your ssh logins there stay.'


def _removed(log):
    """The noted things that are not there, or without bld's part: the owner took them out, or their disk is away. First those that undo asks about, then those of projects that are gone, which it only names."""
    asked, named = [], []
    for path, entry in log['paths'].items():
        try:
            os.lstat(path)
        except PermissionError:
            raise store.Refused('unseen', f'Nothing was changed, because undo cannot look at {_line(path)}: a folder above it is closed to you. Open it with chmod u+rwx, then run bld undo again.\n{_still_in()}'.rstrip()) from None
        except OSError:
            pass
        if os.path.exists(path) and changes.led_away(path, entry):
            continue  # `put_back` names it.
        with contextlib.suppress(store.Refused):  # Settings that cannot be read: `put_back` names them too.
            there = os.path.lexists(path) if entry['kind'] == 'link' else os.path.exists(path)
            if not there or changes._ours(path, entry) == 'gone' and changes.fingerprint(path, entry['kind']) != entry['was']:
                project = path.endswith('/.ultimate/settings.json') and path != _ultimate('settings.json') and not os.path.isdir(path[:-len('/.ultimate/settings.json')])
                (named if project else asked).append(path)
    return asked, named


LINGER_OFF = f'sudo loginctl disable-linger {os.environ.get("USER") or os.getuid()}'
STAY = 'window', 'project'  # A Pi Durable agent can run from the one after undo, and the other can hold somebody's work. Undo names them and deletes neither.
OWN = {'program', 'backups', 'settings.json'}  # Only setup makes these. A notebook, a log or a lock can come from one look into an empty place.


def _old_address(ports, serve):
    """What takes away each address that leads to the window, what to say of those under an old name of this computer, and whether bld cannot tell. `serve` is what Tailscale said."""
    leads = check.paths(serve or {}, ports)
    status = check.tailscale('status', '--json') if leads else {}
    if serve is None or serve and not ports or leads and not (status.get('Self') or {}).get('DNSName'):
        return [], '', True
    old = check.old_names(list(dict(leads)), status)
    away = [check.typed(check.off(*one)) for one in leads if one[0] not in old]
    return away, f'The private address {", ".join(old)} stands under an old name of this computer. {check.reset_takes(*ports)} Run: {check.typed("serve reset")}' if old else '', False


def _insist_on_notes(log):
    """Refuse an undo whose notes do not name all that is still there of bld. It could only leave that and say that everything is as before."""
    for one in store.home(), os.path.join(store.home(), 'computers'):
        if os.path.isdir(one) and not os.access(one, os.R_OK | os.X_OK):
            raise store.Refused('unseen', f'Nothing was changed, because undo cannot look into {one}. Run: chmod u+rwx {shlex.quote(one)}\nThen run bld undo again.\n{_still_in()}'.rstrip())
        if store.away(one) or one == store.home() and os.path.islink(one):
            raise store.Refused('unsafe_folder', f'Nothing was changed. {store._linked(one, "folder")}\n{_still_in()}'.rstrip())
    made, here = log.get('made'), set(os.listdir(_in_home())) if os.path.isdir(_in_home()) else set()
    (traces, shared), rules = _traces(log), _rules(log)
    if not (traces or shared) and (log['paths'] or made or not here & OWN):
        # An undo that goes on after a failure has put all files back. And a notebook alone is what an undo leaves.
        if not rules or not (log['paths'] or made) or _yes(f'{_claude("settings.json")} holds these rules, and bld has no note that it wrote them: {", ".join(rules)}. Did you write them yourself?', 'n'):
            return
    answers, ports, bld, empty, data = {}, '', shlex.quote(_program()), not made and not here & OWN, _window_data()
    if empty:  # Never a word about deleting that folder: it can be the place of a disk.
        connect = f'If {_in_home()} belongs on a disk that is away, do nothing else: connect that disk, then run again: {bld} undo'
        print(f'Nothing was changed. Nothing of bld is in {_in_home()} now, but bld is still in other places. {connect}\n{_still_in()}'.rstrip())
        if not _yes('Is that disk gone for good, or did you delete the folder yourself?', 'n'):
            raise store.Refused('no_notes', connect)
    with contextlib.suppress(store.Refused, AttributeError, KeyError, TypeError):
        answers = changes.read_json(_in_home('settings.json'))
        ports = ', '.join(_line(os.path.join(one['folder'], '.ultimate/settings.json')) for one in answers.get('projects', []) if one.get('port'))
    led = services._ports()
    away, reset, unseen = _old_address(led, {} if answers.get('only_joined') else services.served(5))
    steps = away * (not services.MAC) + [f'{bld} service stop'] * ('port' in answers) + traces  # A computer that only joined has no window. On Linux its address stays when it stops, and then leads to a free port.
    steps += [f'{bld} undo'] if made else [f'mv {shlex.quote(_in_home())} {shlex.quote(_free(_in_home() + "-old"))}'] * (os.path.isdir(_in_home()) and not empty)
    others = sorted({*_others(), *log.get('others', [])})
    others = _shut_us_out(others) if others else '' if answers.get('only_joined') else _any_other()
    raise store.Refused('no_notes', f'bld is still here, but its notes of what it changed are gone, empty or lack a part: {_in_home("setup.json")}. So undo cannot know what to put back. It changed nothing.\n'
                        + _still_in() + 'You can take away yourself what bld still sees.\n'
                        + (f'Take these out of {_claude("settings.json")}, if you did not write them yourself: {", ".join(rules)}\n' if rules else '') + shared
                        + (f'A private address may still lead to the window. Before the window stops, look with: {services.by_hand(led)}\n' if unseen and not services.MAC else '')
                        + 'Close your lanes, then run these one after the other:\n  ' + '\n  '.join(steps) + f'\n{others}' * bool(others)
                        + f'\nYour lanes run on after you log out, because lingering is on. If you did not switch that on yourself, switch it off with: {LINGER_OFF}' * (not services.MAC and services.lingers())
                        + '\nbld may have changed other files too'
                        + ('' if answers.get('only_joined') else f', like the port in {ports or "the .ultimate/settings.json of a project"}') + ', and cannot tell which.'
                        + (' The folder that you move holds your notebook, and in backups copies of files from before.' if here and not made and not empty else '')
                        # Setup notes that folder by this same proof.
                        + f"\n{_line(data)} holds the window's own chats and records, also what you wrote in the window. Deleting it cannot be undone." * _is_window_data(data) + f'\n{reset}' * bool(reset))


def _undo(held, alone=False):
    """Delete what the journal says bld made. Everything else is named and left. `alone`: no other command can come in between any more."""
    _insist_on_notes(changes.journal())
    if not os.path.exists(_in_home('setup.json')):
        now = _who_is_in()
        rules = _not_noted(changes.journal(), {})
        print(f'bld is not set up in {_in_home()}. ' + ('\n'.join(rules) or 'There is nothing to undo there. If that folder belongs on a disk, connect it and run this again.') + (f' But {_line(now["main"])} is STILL let in here. To end that, run: bld leave' if now else ''))
        return 0
    (log, settings), seen = _read(), _read()
    if lanes.inside():
        raise store.Refused('own_terminal', "This terminal is one of bld's own, and undo ends those. Open a new window of your terminal program, start no lane in it, and run there: bld undo")
    if _stuck(log):
        return 1
    gone = _removed(log)
    if gone[0] and not _yes('These are not there, or without what bld wrote:\n  ' + '\n  '.join(map(_line, gone[0])) + '\nDid you remove these yourself? A disk that is away looks the same.', 'n'):
        print(f'Nothing was changed. Connect that disk, then run bld undo again.\n{_still_in()}'.rstrip())
        return 1
    made = log['made'] = sorted(set(log.get('made', [])) & NAMES)
    place = _identity()
    print('bld undo puts these back as they were before setup:')
    for path, entry in log['paths'].items():
        print(f'  {_line(path)}' if _way_back(path, log) == AS_BEFORE else f'  {_line(path)}\n      {_way_back(path, log)}')
    only_joined, others = changes.read_json(_in_home('settings.json')).get('only_joined'), _others()
    ends_there = 'That ends too, and undo tells them.' if others else 'That ends too.'
    if 'computers' not in made:  # An undo that did not finish has deleted that folder. It left their names here.
        others = sorted({*others, *log.get('others', [])})
    print(f'It removes the program and its settings from {_in_home()}.' if only_joined else f'It stops the window and removes the program and its settings from {_in_home()}. It leaves the folders window and project there, and names them at the end.')
    if log.get('telemetry'):
        print('It stops Telemetry and deletes its counts.')
    print('While undo runs, bld start refuses. Try again when undo is done.')
    if _joined():
        print('The computer whose window shows the lanes of this one is no longer let in.')
    if others:
        print(f'The window here also shows the lanes of {", ".join(others)}. {ends_there}')
    others, sure = (others, True) if only_joined else _must_leave(log, settings)
    print("It leaves your agents' chats and logins, and unless you say otherwise the notebook with your messages and questions.")
    data = str(log.get('data') or _window_data())
    noted = 'data' in log and data == _window_data()
    if noted and _is_window_data(data):
        print(f"The window's own chats and settings are in {data} ({_size(data)}).")
    elif os.path.lexists(data):
        print(_not_ours(data))
    ends = lanes.ending('lanes' in made)  # Also what runs inside the window, but not in bld's own terminals.
    named, unknown = lanes.named(ends)
    if unknown:
        print(f'bld cannot tell which {"other " if named else ""}lanes run in the window: {unknown}. One that was started from there {"may END" if services.MAC else "ENDS"} with it.')
    if named:
        print(f'It ends the lanes that run now: {", ".join(name for name, _ in named)}. Their chats stay. To go on with a Claude Code session, run in its folder: claude --resume')
    if not _yes('Undo?', 'n'):
        print('Nothing was changed.')
        return 1
    notebook = _yes("Delete the notebook, the error log and the window's own chats and settings too?", 'n')
    if not alone:
        held.enter_context(changes.alone())
    if _read() != seen or _removed(log) != gone:
        print(MEANWHILE)
        return _undo(held, True)
    if lanes.ending('lanes' in made).keys() - ends.keys():  # A lane could have started before undo took the lock.
        print('\nThe lanes that run changed meanwhile, so nothing was done yet. This is how it is now:')
        return _undo(held, True)
    _same_place(place)
    if _stuck(log):  # The questions can stand there for hours.
        return 1
    # Said now: systemd deletes a service file that is a link when it is disabled. What is gone, with only the backup left, is named too. A link to nothing is among the things that undo asked about.
    aside = {path: '' if path in gone[0] and changes.led_away(path, entry) else changes.left_alone(path, entry) for path, entry in log['paths'].items()
             if (entry['kind'] != 'json' or path in gone[0] if changes.led_away(path, entry) else entry['backup'] and not os.path.lexists(path))}
    for path in aside:
        if aside[path] and log['paths'][path]['kind'] == 'file' and changes.led_away(path, log['paths'][path]):
            aside[path] += f' {os.path.basename(path)} is stopped and switched off all the same.'
    store.stopped = f'Undo is not finished. Run it again and it goes on from there: {_in_home("program/bld")} undo'
    if others:
        log['others'] = others
        changes.remember(log)
    if not sure:
        log['unsure'] = True
        changes.remember(log)
    if any(gone):  # Also for an undo that goes on after a failure.
        log['gone'] = sorted({*(one for one in gone[0] + gone[1] if not aside.get(one)), *log.get('gone', [])})  # Each is named once.
        changes.remember(log)
    joined = _joined()
    try:
        out = not (joined or os.path.lexists(_in_home('far.lock'))) or _shut_out()  # First, so that nobody comes in while the rest goes.
    except KeyboardInterrupt:
        store.stopped += f'\n{_shutting_stopped(place[1:], joined)}'
        raise
    if not _proved(place[1:], True):  # Nothing goes from another folder than the one that was agreed to.
        raise store.Refused('moved', f'{place[0]} was moved, replaced or changed while undo ran. Nothing else was undone. {CANNOT_SAY} If you moved it, put it back. Then run at once: bld leave. Then run bld undo again.')
    if not out:
        fault = _notebook_fault()
        if not fault:
            raise store.Refused('busy', f'Undo is not finished: the notebook is busy, so what the other computer sent before may still reach a lane. {_nobody()} Nothing else was undone.\n'
                                f'Run again in a minute: {_in_home("program/bld")} undo\nIf this comes back, restart this computer and run it again.')
        raise store.Refused('damaged', f'Undo is not finished. {_nobody()} {MAY_ARRIVE} {fault}\nThen run: {_in_home("program/bld")} undo')
    if joined:
        store.stopped += f'\n{_nobody()}'
    if 'settings.json' in made and settings.get('devices'):  # The window's list goes, and one that it does not let in any more must not come back when this breaks off.
        settings['devices'] = Finder(settings, log).still_listed()
        with contextlib.suppress(OSError):  # A full disk keeps nobody from an undo.
            _write_answers(settings)
    if 'settings.json' in made and os.path.exists(_in_home('program/bld')) and settings.get('ultimate'):
        changes.write(_in_home('settings.json'), json.dumps({**settings, 'ultimate': []}, indent=2) + '\n')
        _ask_projects()
    address, ports = [], services._ports().union(log.get('ports', []))
    log['ports'] = sorted(ports)  # The window's lock goes with it, and this undo can be broken off.
    with contextlib.suppress(OSError):  # A full disk keeps nobody from an undo.
        changes.remember(log)

    counting = log.get('telemetry') or any(map(services.telemetry_job, log['paths']))
    telemetry_problem = telemetry.stop(log) if counting else None

    def stop(*look):
        services.end(log['paths'], address, *look)
        store.stopped = '\n'.join([store.stopped, *address])
    try:
        lanes.close_all(stop, ends) if 'lanes' in made else stop()
        _same_place(place)
    except store.Refused as refused:
        raise store.Refused(refused.code, '\n'.join([str(refused), *address]))
    outside = _lanes_outside()
    failed, notes, out_there = [], [], []
    if telemetry_problem:
        failed.append(telemetry_problem + ' bld kept the Telemetry settings to try again.')
    if log.get('telemetry'):
        try:
            telemetry.undo(log, telemetry_problem)
        except (OSError, store.Refused, ValueError):
            failed.append('bld could not put back the window settings for Telemetry. Check the settings and run bld undo again.')
    if others:  # After every refusal, and while the keys are still there.
        from bldlib import computers
        told = computers.say_bye()
        out_there, refused = ([one for one in told if told[one] == what] for what in (True, 'refused'))
        others = log['others'] = [one for one in others if one not in out_there]
        changes.remember(log)
        if refused:
            notes.append(f'{computers.refused_us(refused)} Your ssh logins there stay.')
        if silent := [one for one in others if one not in refused]:
            notes.append(f'No word came from {", ".join(silent)} that this computer is shut out there, so an old copy of {_in_home()} may still get in. '
                         f'Run there: {store.look_there()} Your ssh logins there stay.')
    if out_there:
        address.append(f'{", ".join(out_there)} confirmed that this computer is shut out there. Your ssh logins there stay.')

    def keep(path):
        where = changes.keep_backup(path, log['paths'][path])
        if ' is gone: ' in where and any(path in one and 'before-setup-' in one for one in log.get('kept', [])):
            return ''  # An undo before this one kept it. That line comes at the end.
        if where and where.strip() not in log.get('kept', []):  # Undo can be stopped before it says this.
            log['kept'] = [*log.get('kept', []), where.strip()]
            changes.remember(log)
        return where

    def put_back(path):
        problem, note = changes.put_back(path, log, undo=True)
        if note and path in log['paths']:  # Left alone, so its backup must not go with bld's folder.
            note += keep(path)
        notes.extend([note] if note else [])
        return problem

    def attempt(path, act):
        try:
            problem = act()
        except OSError as error:
            problem = f'{error.filename or path}: {error.strerror}'
        except store.Refused as error:
            problem = str(error)
        if problem:
            failed.append(problem)

    def remove(name):
        if name in made and os.path.lexists(_in_home(name)) and _is(name):
            changes.clear(_in_home(name))
            if name != 'setup.json':
                made.remove(name)  # Whatever gets this name from now on is not bld's.
                changes.remember(log)

    if notebook and noted and _is_window_data(data):
        attempt(data, lambda: _clear_window_data(data))
    for path in sorted(log['paths'], key=lambda one: changes.led_away(one, log['paths'][one])):  # Last, what is left alone: its line says what is still there.
        if telemetry_problem and services.telemetry_job(path):
            continue
        attempt(path, lambda: notes.extend(filter(None, [(aside[path] + keep(path)).strip()])) if path in aside else put_back(path))
    logins = log.get('logins')
    if logins == _agent_logins() and os.path.isfile(logins) and not os.path.islink(logins):
        attempt(logins, lambda: changes.clear(logins)) if _holds_nothing(logins) else notes.append(
            f'{logins} holds logins that were made since setup, so bld leaves it.')
    changes.remove_empty_folders(log)
    services.forget()
    notes += [one for one in log.get('kept', []) if not any(one in note for note in notes)]  # What a later setup had to name.
    if 's' in made:
        _end_connections()
    made.extend(_mcp_files(os.listdir(_in_home())))
    for name in sorted(set(made) - {*LAST, *STAY, 'lanes', 'telemetry', *([] if notebook else KEEPS)}):
        attempt(_in_home(name), lambda: remove(name))
    if failed:
        return _unfinished(failed, notes + address)
    left = [*address]
    if joined:
        left.append(STAYS)
    if not sure:
        left.append(_any_other())
    sent = os.path.join(os.path.expanduser('~'), '.local/state/cockpit-files')
    if joined and os.path.isdir(sent):
        left.append(f'Files that were sent here from the window stay in {sent}')
    if log.get('linger') and not services.linger(False):
        left.append(f'Lingering is still on. Switch it off with: {LINGER_OFF}')
    old = log.get('power')
    if old and old['sleep'] is not None and check.power()['sleep'] != old['sleep']:
        left.append(f'To let this Mac sleep as before, run: sudo pmset -c sleep {old["sleep"]}')
    away, reset, unseen = _old_address(ports, {} if only_joined else services.served(5))
    if unseen and 'private address' not in '\n'.join(address):  # On a Mac `services.end` can have said it.
        left.append(f'A private address may still lead to the window. Look with: {services.by_hand(ports)}')
    left += [f'To take the private address away, run: {one}' for one in away if one not in '\n'.join(address)]
    left += [reset] * bool(reset)
    if logins == _agent_logins() and os.path.lexists(logins) and not any(logins in one for one in notes):
        left.append(f'{logins} came with the window and is there again. If you did not make it, run: rm {shlex.quote(logins)}')
    if outside:
        left.append(f'These were started without bld and run on: {", ".join(outside)}. Close and open each once, or their terminals complain about missing hooks.')
    # Where pnpm keeps its downloads depends on the disk, so it is asked for bld's own folder.
    downloads = [services.run('pnpm', '-C', _in_home(), 'store', 'path').stdout.strip(), _pnpm_cache()] if services.program('pnpm') else []
    downloads = [f'{one} ({_size(one)})' for one in downloads if os.path.isabs(one) and os.path.isdir(one)]
    if downloads:
        left.append(f"pnpm keeps what it downloaded, for the window and for others. Other projects may share that, so bld leaves it: {' and '.join(downloads)}. "
                    'To delete what no project uses any more, run: pnpm store prune')
    if os.path.isdir(versions := _pnpm_versions()):
        left.append(f'pnpm keeps other versions of itself in {_line(versions)}. Other projects may use them, so bld leaves them. pnpm gets one again when a project needs it.')
    store.stopped = '\n'.join(['Undo is nearly finished. Run it again from the folder that bld came in: ./bld undo', *notes, *left])
    for name in LAST:
        closed = [folder for folder, _, _ in os.walk(_in_home(name)) if not os.access(folder, os.W_OK | os.X_OK)]
        if closed:  # Half a program could not run undo again.
            failed.append(f'{closed[0]}: you may not write there')
        else:
            attempt(_in_home(name), lambda: remove(name))
        if failed:
            return _unfinished(failed, notes + left)
    rest = set(os.listdir(_in_home()))
    stay = [_in_home(name) for name in STAY if name in rest & set(made)]
    for path in stay:
        left.append(f'bld leaves {_line(path)} ({_size(path)}). ' + (
            'Look inside first, it can hold work of yours. If you need nothing there, delete it with: ' if path == _in_home('project') else
            'A Pi Durable agent may still run from there. When none does, delete it with: ') + f'rm -rf {shlex.quote(path)}')
    kept = set() if notebook else {name for name in rest & set(KEEPS) if name in made and _is(name)}
    others_own = sorted(one for one in rest - kept if _in_home(one) not in stay and not any(_in_home(one) in note for note in notes))  # A backup that could only be kept here is named there.
    if others_own:
        left.append(f'Not noted as made by bld, so left in {_in_home()}: {", ".join(others_own)}')
    if kept:
        left.append(f'The notebook is still in {_in_home()} ({_size(*map(_in_home, kept))}).')
    if not rest:
        os.rmdir(_in_home())
    if noted and _is_window_data(data):
        left.append(f"The window's own chats and settings are still in {data} ({_size(data)}).")
    elif os.path.lexists(data):
        left.append(_not_ours(data))
    notes += _not_noted(log, settings)
    if log.get('gone'):
        notes.append(f'These were not there, or without what bld wrote, so bld put nothing back. If one lies on a disk that is away, what bld wrote is still on that disk: {_line(", ".join(log["gone"]))}')
    print(f'This is about the bld that was in {_in_home()}:\n{_last_word(notes, left)}')
    for line in notes + left:
        print(line)
    return 0


def _end_connections():
    """End the ssh connections that bld keeps to other computers. The files of dead ones go with their folder."""
    folder = _in_home('s')
    if os.path.isdir(folder) and not os.path.islink(folder):
        # Without the person's own settings: they could name another connection. The last word is a host that ssh asks for and never uses here.
        ending = [services.subprocess.Popen(['ssh', '-F', '/dev/null', '-O', 'exit', '-S', os.path.join(folder, name).replace('%', '%%'), 'bld'], stdin=services.subprocess.DEVNULL,
                                            stdout=services.subprocess.DEVNULL, stderr=services.subprocess.DEVNULL) for name in os.listdir(folder)] if services.program('ssh') else []
        end = time.monotonic() + 5  # For all of them together.
        for one in ending:
            try:
                one.wait(max(0, end - time.monotonic()))
            except services.subprocess.TimeoutExpired:
                one.kill()
                one.wait()


def _others():
    """The computers whose lanes the window here shows, by their names."""
    folder = _in_home('computers')
    return sorted(_line(one[:-5]) for one in os.listdir(folder) if one.endswith('.json')) if os.path.isdir(folder) else []


def _identity():
    found = os.stat(_in_home())
    return _in_home(), found.st_dev, found.st_ino


def _same_place(place):
    if not os.path.isdir(_in_home()) or _identity() != place:
        raise store.Refused('moved', f'{place[0]} was moved or replaced while undo ran. Nothing was deleted. Put it back, then run at once: bld leave. '
                            'Until then a computer that was let in there can come in again. Then run bld undo again.')


def _clear_window_data(data):
    for name in os.listdir(data):
        if name != 'project.json':  # It goes last: after a failure the next undo still knows whose folder this is.
            changes.clear(os.path.join(data, name))
    changes.clear(data)


def _unfinished(failed, notes):
    print('Undo is not finished. The window is stopped, and this is left:')
    print('  ' + '\n  '.join(failed + notes))
    program = _in_home('program/bld')
    print('Correct that, then run again' + (f': {program} undo' if os.path.exists(program) else ' from the folder that bld came in: ./bld undo'))
    return 1


def _not_ours(data):
    why = 'is a link, or is reached by one' if os.path.realpath(data) != data else "is not noted as the window's, or does not say so itself"
    return f"{data} has the name of the window's own chats and settings, but {why}. bld leaves it."


def _lanes_outside():
    """The lanes that still run when bld's own terminals are closed: the person started them in another one."""
    if not os.path.exists(_in_home('notebook.sqlite3')):
        return []
    with store.notebook() as db:
        return [lanes.label(one) for one in db.execute("SELECT * FROM lanes WHERE provider != 'ultimate' ORDER BY name").fetchall() if lanes.live(db, one['id'])]


def _size(*paths):
    total = sum(os.lstat(path).st_size for path in paths if not os.path.isdir(path))
    total += sum(os.lstat(os.path.join(place, name)).st_size for path in paths for place, _, names in os.walk(path) for name in names)
    return f'{total / 1e6:.0f} MB' if total >= 1e6 else f'{total / 1e3:.0f} KB'


if __name__ == '__main__':
    sys.exit('Run: bld setup')
