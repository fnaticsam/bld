"""The notebook: one private SQLite file that holds lanes, messages, questions and answers."""
import contextlib
import errno
import fcntl
import json
import os
import re
import select
import shlex
import sqlite3
import stat
import sys
import termios
import threading
import time
import unicodedata

VERSION = 1
MESSAGE_LIFE = 14 * 86400
KEEP = 30 * 86400
ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
ELSEWHERE = 'The owner approved this for another lane. Ask again here.'

SCHEMA = '''
CREATE TABLE lanes (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL CHECK (provider IN ('claude', 'codex', 'ultimate')),
  host TEXT NOT NULL, name TEXT NOT NULL, folder TEXT NOT NULL, project TEXT NOT NULL,
  lasting INTEGER NOT NULL, port INTEGER, created REAL NOT NULL, seen REAL NOT NULL);
CREATE TABLE sessions (
  id TEXT PRIMARY KEY, lane TEXT NOT NULL REFERENCES lanes (id), pid INTEGER NOT NULL, started TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('idle', 'busy', 'asking', 'ended')), since REAL NOT NULL, seen REAL NOT NULL,
  listener_pid INTEGER, listener_started TEXT, transcript TEXT, tmux TEXT);
CREATE TABLE starts (lane TEXT PRIMARY KEY REFERENCES lanes (id), pid INTEGER NOT NULL, started TEXT NOT NULL);
CREATE INDEX sessions_by_lane ON sessions (lane, state);
CREATE TABLE messages (
  id TEXT PRIMARY KEY, thread TEXT NOT NULL, reply_to TEXT REFERENCES messages (id),
  sender TEXT NOT NULL CHECK (sender IN ('lane', 'owner', 'owner_answer', 'forwarded')),
  from_lane TEXT, from_session TEXT, to_lane TEXT NOT NULL, to_session TEXT,
  item TEXT, source_lane TEXT, source_session TEXT, source_writer TEXT, note TEXT,
  type TEXT NOT NULL CHECK (type IN ('note', 'question', 'result')), text TEXT NOT NULL,
  needs_reply INTEGER NOT NULL DEFAULT 0, repeat_key TEXT UNIQUE,
  route TEXT CHECK (route IN ('hook', 'read', 'ultimate', 'claude', 'codex')),
  state TEXT NOT NULL CHECK (state IN ('waiting', 'woken', 'read', 'answered', 'sent', 'expired', 'refused', 'unknown')),
  reason TEXT, created REAL NOT NULL, woken REAL, read REAL, answered REAL, expires REAL NOT NULL,
  CHECK (sender = 'lane' OR to_session IS NOT NULL));
CREATE INDEX messages_waiting ON messages (to_lane, state);
CREATE TABLE items (
  id TEXT PRIMARY KEY, revision TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('ask', 'question', 'permission')),
  approval_kind TEXT, lane TEXT NOT NULL, session TEXT NOT NULL, body TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('open', 'answered', 'terminal', 'withdrawn', 'ended', 'expired')),
  hook_pid INTEGER, hook_started TEXT, created REAL NOT NULL, expires REAL, closed REAL);
CREATE INDEX items_open ON items (state, kind);
CREATE TABLE answers (
  key TEXT PRIMARY KEY, item TEXT NOT NULL REFERENCES items (id), revision TEXT NOT NULL, actor TEXT NOT NULL,
  choices TEXT NOT NULL, words TEXT NOT NULL, created REAL NOT NULL, used REAL);
CREATE UNIQUE INDEX one_answer ON answers (item);
CREATE TABLE switch (one INTEGER PRIMARY KEY CHECK (one = 1), answering_until REAL NOT NULL);
CREATE TABLE devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, secret_hash TEXT NOT NULL, paired REAL NOT NULL, used REAL);
CREATE TABLE pairing (one INTEGER PRIMARY KEY CHECK (one = 1), name TEXT NOT NULL, code_hash TEXT NOT NULL, expires REAL NOT NULL, tries INTEGER NOT NULL);
'''


class Refused(Exception):
    """A command that will not do what was asked. `code` is for programs, the text for people and names the fix."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


stopped = ''  # What is true when the person stops the running command with Ctrl-C now. A command that asks something keeps it right.


def home():
    return os.environ.get('BLD_HOME') or os.path.join(os.path.expanduser('~'), '.bld')


def _there(path):
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:  # Cannot see is not the same as not there.
        pass
    return True


def away(link):
    """Whether this link leads to nothing. Where a disk belongs, its place can stand there empty."""
    return os.path.islink(link) and (not os.path.isdir(link) or os.access(link, os.R_OK) and not os.listdir(link))


def look_there():
    """What to run on a computer that this one's window showed. `bld leave` shuts out whoever is let in there, and by now that can be another one.
    With the name of this one, because it is read over there."""
    from bldlib import computers
    return f'bld check. Look at its line "main computer". If it names {computers._this()}, run there: bld leave. If it names another computer, or if there is no such line, leave it so. Else do what it says. If it says that bld is not set up there, that is no all-clear: the folder of bld can be away, and with it whoever is let in comes back.'


def _linked(path, kind):
    """What to run when a link stands where bld needs a file or folder of its own. For bld's whole folder the real one moves there, because undo needs its notes.
    `bld leave` comes first, and the rest only after it: with that folder another computer could come in again."""
    says, link = f'{path} is a link, and bld needs a {kind} of its own there.', shlex.quote(path)
    gone = f'{path} is a link to {os.path.realpath(path)}, and nothing is there now. Connect the disk that belongs there, then run this again.\n'
    if path == os.path.join(home(), 'computers') and away(path):
        return f'{gone}If that disk is gone for good: First run on every other computer whose lanes this window showed: {look_there()} Only then delete this link.'
    if path != home():
        return (f'{says} Run exactly this, without a slash at the end and without -r: rm {link}\nbld then starts with a new one. '
                + ('Do not move the old one back.' if kind == 'file' else 'If other computers are in your window, let each one join again: bld computers add NAME' if path == os.path.join(home(), 'computers') else ''))
    if away(path):
        back = (shlex.quote(path) if os.environ.get('BLD_HOME') else '~/.bld') + '/program/bld'
        return (f'{gone}Only if that disk is gone for good: nobody can come in through it any more, so delete the link yourself. If you ever put a backup of it back, run at once: {back} leave. Until then the other computer can come in again. '
                f"If this computer's window showed other computers, the disk and its backups hold keys to them. So run on each of them: {look_there()} If the backup has no program in it, get bld again first.")
    from bldlib import changes, services
    real, only_joined = os.path.realpath(path), False
    program = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'bld')  # The command `bld` leads through the link.
    moves = os.path.isfile(os.path.join(real, 'setup.json')) and os.stat(real).st_uid == os.getuid()
    with contextlib.suppress(OSError, ValueError, AttributeError), open(os.path.join(real, 'settings.json'), encoding='utf-8', opener=no_wait) as file:
        only_joined = bool(json.load(file).get('only_joined'))
    # `bld service stop` refuses here too, so the system's own command stops the window.
    # Without a proof `bld leave` refuses, and nothing after it would run. So it stands there only when it can prove something or has somebody to shut out.
    leaves = changes.is_set_up() or any(_there(os.path.join(real, one)) for one in ('main.json', 'main.word', 'main.json.bld-new'))
    if not leaves:
        says = f'If that folder belongs on a disk that is away, do nothing of this: connect that disk, then run this again. {says}'
    anew = f'run setup again and use the new line: {shlex.quote(program)} setup\n'
    fails = f'If its first step fails, do what that says, then {anew}' * leaves
    steps = [*[f'{shlex.quote(program)} leave'] * leaves, *services.stop_line(), f'rm {link}']
    if not moves:
        return f'{says} Run exactly this, without a slash at the end and without -r: {" && ".join(steps)}\n{fails}Then run: {shlex.quote(program)} setup'
    far = os.stat(real).st_dev != os.stat(os.path.dirname(path)).st_dev
    if far:  # To another disk it is a copy, which can break off. So the link stays until the copy is whole, and mkdir keeps a second try out of half a copy.
        new = next(name for name in (f'{path}-new', *(f'{path}-new-{one}' for one in range(2, 1000))) if not os.path.lexists(name))
        steps[-1:] = [f'mkdir -m 700 {shlex.quote(new)}', f'cp -a {shlex.quote(real + "/.")} {shlex.quote(new)}', steps[-1], f'mv {shlex.quote(new)} {link}']
    else:
        steps.append(f'mv {shlex.quote(real)} {link}')
    if not only_joined:
        steps.append(f'{shlex.quote(path + program[len(real):] if program.startswith(real + os.sep) else program)} service start')
    return (f'{says} ' + 'First end all your agents: the folder goes to another disk, bld could not reach its lanes there, and what an agent writes during the copy would be lost. ' * far
            + f'This puts {"a copy of the real folder" if far else "the real folder"} in its place. Run exactly this, without a slash at the end: {" && ".join(steps)}\n'
            + fails
            + (f'If the copy breaks off, for example on a full disk, nothing is lost: make room, delete {shlex.quote(new)}, then {anew}'
               f'The old folder stays in {shlex.quote(real)}. Delete it yourself when all is well: It holds your messages and keys to other computers. Do not use it as the folder of bld again. ' if far else '')
            + 'No other computer is let in here after it. To let one in again, run on that one: bld computers add NAME' * leaves)


def private(path, kind):
    """Refuse a file or folder that someone else owns, or that others may open."""
    found = os.lstat(path)
    if stat.S_ISLNK(found.st_mode):  # chmod would change what it leads to.
        raise Refused('unsafe_folder', _linked(path, kind))
    right = stat.S_ISDIR(found.st_mode) if kind == 'folder' else stat.S_ISREG(found.st_mode)
    if not right or found.st_uid != os.getuid() or found.st_mode & 0o077:
        raise Refused('unsafe_folder', f'{path} must be your own {kind}, no link and closed to others. Run: chmod go-rwx {shlex.quote(path)}')
    if kind == 'file' and found.st_nlink > 1:  # Through a second name an agent could open it with settings of its own.
        raise Refused('unsafe_folder', f'{path} has a second name elsewhere. Remove that one. Find it with: find ~ -samefile {shlex.quote(path)}')


def no_wait(path, flags):
    """For `open`: a pipe in the place of a file would hold its reader for good, and `bld leave` with it."""
    file = os.open(path, flags | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(file).st_mode):
        os.close(file)
        raise OSError(f'{path} is no file')
    return file


_behind = False


@contextlib.contextmanager
def behind_a_link():
    """For `bld leave` alone: the notebook also opens when bld's folder is a link. The folder it leads to must still be the owner's own and closed to others."""
    global _behind
    before, _behind = _behind, True
    try:
        yield
    finally:
        _behind = before


@contextlib.contextmanager
def notebook():
    """The open notebook. Reads need nothing more; put every change inside `with write(db):`."""
    folder = os.path.realpath(home()) if _behind else home()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    private(folder, 'folder')
    path = os.path.join(folder, 'notebook.sqlite3')
    if not os.path.lexists(path):
        os.close(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
    private(path, 'file')
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        for name, value in (('synchronous', 2), ('fullfsync', 1)):  # The Python of a Mac has other defaults. Apple's SQLite makes `fullfsync` only keep the order of the writes, so `write` does the rest.
            db.execute(f'PRAGMA {name} = {value}')
            if db.execute(f'PRAGMA {name}').fetchone()[0] != value:
                raise Refused('storage', f'The sqlite3 of this Python does not take {name} = {value}, so bld could lose what it recorded. Run bld with another Python.')
        if db.execute('PRAGMA user_version').fetchone()[0] == 0:
            db.execute('PRAGMA journal_mode = WAL')
            with write(db):
                if db.execute('PRAGMA user_version').fetchone()[0] == 0:
                    for statement in SCHEMA.split(';\n'):
                        if statement.strip():
                            db.execute(statement)
                    db.execute(f'PRAGMA user_version = {VERSION}')
        found = db.execute('PRAGMA user_version').fetchone()[0]
        if found != VERSION:
            raise Refused('other_version', f'The notebook has format {found} and this bld needs {VERSION}. Update bld, then run: bld check')
        yield db
    finally:
        db.close()


NO_FORCE = errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOTTY  # A disk that does not know this, not one that failed.


def to_disk(file):
    full = getattr(fcntl, 'F_FULLFSYNC', None)  # On a Mac `fsync` alone leaves it in the drive's own memory.
    if full:
        try:
            return fcntl.fcntl(file, full)
        except OSError as error:
            if error.errno not in NO_FORCE:
                raise
    os.fsync(file)


unsure = False  # True once a change of this process stands, but the disk did not confirm it: a power cut could take it back. That is no error, and never a reason to do it again.

out = False  # True from the moment another computer is shut out here until the disk has confirmed it. `bld` says so, however a command ends.


def force(path=None, gone=False):
    """On a Mac, empty the drive's memory: what was given to the disk of bld's folder before is safe then. Linux has done that in COMMIT.
    With a path, on every system: that file, and its name in its folder, or with `gone` that it was removed. Else a power cut could bring back whom it let in.
    Whether the disk confirmed this."""
    global unsure

    def work():
        try:
            if path and not gone and not os.path.islink(path):  # Of a link only its name is bld's.
                with open(path, 'rb') as file:
                    os.fsync(file.fileno())
            folder = os.open(os.path.dirname(path) if path else home(), os.O_RDONLY)  # Never the notebook itself: to close it a second time would drop SQLite's locks.
            try:
                to_disk(folder)
            finally:
                os.close(folder)
        except OSError as error:
            if error.errno not in NO_FORCE and not (gone and isinstance(error, FileNotFoundError)):  # Without the folder nothing in it can come back.
                return note_error('disk', error)
        done.append(True)
    done = []
    if path or getattr(fcntl, 'F_FULLFSYNC', None):
        one = threading.Thread(target=work, daemon=True)
        with contextlib.suppress(RuntimeError):  # No thread can start: not confirmed.
            one.start()
            one.join(2)  # A drive that hangs stops nobody.
        unsure = unsure or not done
        return bool(done)
    return True


before_commit = None  # `bld far` puts a check here: work for another computer is kept only while that one is let in.


@contextlib.contextmanager
def write(db):
    """One change that happens whole or not at all, with nobody else writing meanwhile."""
    db.execute('BEGIN IMMEDIATE')
    try:
        yield
        if before_commit:
            before_commit(db)
    except BaseException:
        db.execute('ROLLBACK')
        raise
    try:
        db.execute('COMMIT')
    except sqlite3.Error as error:
        error.maybe = True  # It can stand all the same.
        raise
    force()


def tidy(db):
    """Forget what is over. Runs when the window looks and at `bld start`. A message that still waits stays, however old: this clock can be wrong."""
    now = time.time()
    old = "SELECT id FROM messages WHERE state NOT IN ('waiting', 'woken') AND max(created, coalesce(woken, 0), coalesce(read, 0)) <= ? AND id NOT IN (SELECT reply_to FROM messages WHERE state IN ('waiting', 'woken') AND reply_to IS NOT NULL)"
    over = 'SELECT id FROM items WHERE closed <= ? AND id NOT IN (SELECT item FROM messages WHERE item IS NOT NULL)'
    with write(db):
        db.execute("UPDATE items SET state = 'expired', closed = ? WHERE state = 'open' AND expires <= ?", (now, now))
        db.execute(f'UPDATE messages SET reply_to = NULL WHERE reply_to IN ({old})', (now - KEEP,))
        db.execute(f'DELETE FROM messages WHERE id IN ({old})', (now - KEEP,))
        db.execute(f'DELETE FROM answers WHERE item IN ({over})', (now - KEEP,))
        db.execute(f'DELETE FROM items WHERE id IN ({over})', (now - KEEP,))


def new_id():
    """26 characters that sort by time."""
    value = int(time.time() * 1000) << 80 | int.from_bytes(os.urandom(10), 'big')
    return ''.join(ALPHABET[value >> shift & 31] for shift in range(125, -1, -5))


def is_id(text):
    return isinstance(text, str) and re.fullmatch('[0-9A-HJKMNP-TV-Z]{26}', text) is not None


BLANK = re.compile('[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]')


SIGN = '[\u2190-\u21ff\u2300-\u23ff\u25a0-\u27bf\u2b00-\u2bff\U0001f000-\U0001faff]'
JOINER = re.compile(f'(?<={SIGN})\ufe0f?\u200d(?={SIGN})')  # Between two signs it makes one of them, such as a family.


def _hidden(text):
    """For each character: is it one that a person cannot see, or that turns the order around? The mark that makes a sign colourful is fine right behind that sign."""
    before, joiners = '', {found.end() - 1 for found in JOINER.finditer(text)}
    for at, one in enumerate(text):
        colours = one == '\ufe0f' and before and (unicodedata.category(before) in ('So', 'Sm') or before in '0123456789#*\u203c\u2049')
        yield not colours and at not in joiners and (BLANK.match(one) is not None or unicodedata.category(one) in ('Cc', 'Cf', 'Cs', 'Co', 'Cn', 'Zl', 'Zp') and one not in '\n\t')
        before = one


def hides(text):
    return any(_hidden(text))


def shown(text):
    """The same text with every hidden character replaced by a visible mark."""
    return ''.join('\N{REPLACEMENT CHARACTER}' if hidden else one for one, hidden in zip(text, _hidden(text)))


def forget_keys():
    """Drop what was typed before now. Directly before each yes and each password: a key pressed while the text still printed answers nothing."""
    sys.stdout.flush()
    with contextlib.suppress(termios.error, ValueError):  # No terminal.
        termios.tcdrain(sys.stdout)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
            if not select.select([sys.stdin], [], [], 0.3)[0]:  # Over ssh, text and keys are on their way for a moment.
                break
        else:  # Also a terminal that was closed.
            raise Refused('keys', f'The keyboard did not rest for five seconds, so bld did not ask. Let go of all keys, then run this again. {stopped}'.rstrip())
        termios.tcflush(sys.stdin, termios.TCIFLUSH)


@contextlib.contextmanager
def no_echo():
    """Show no key in this terminal, for a password that is typed before its question. Afterwards the terminal is as before, also after Ctrl-C."""
    before = None
    with contextlib.suppress(termios.error, ValueError):  # No terminal.
        before = termios.tcgetattr(sys.stdin)
    try:
        if before:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, [*before[:3], before[3] & ~termios.ECHO, *before[4:]])
        yield
    finally:
        if before:
            with contextlib.suppress(termios.error):  # The terminal is gone.
                termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)  # Keys that nobody read must not reach the shell.


def stamp(when):
    return None if when is None else time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(when)) + f'.{int(when % 1 * 1000):03d}Z'


def note_error(where, error):
    """One line with time, place and kind. Never any text, because an error can quote a message."""
    try:
        os.makedirs(home(), mode=0o700, exist_ok=True)
        with open(os.open(os.path.join(home(), 'errors.log'), os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600), 'a') as log:
            log.write(f'{stamp(time.time())} {where} {type(error).__name__} {getattr(error, "code", "")}\n')
    except OSError:
        pass


def as_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
