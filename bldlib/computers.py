"""Main's side of several computers: ask the others over ssh, and join their answers with this computer's own.

This file has the way there: names, keys, ssh, the seal, the join, and where an answer goes. What another computer says goes through
bldlib/heard.py before anything is kept or shown.
"""
import base64
import concurrent.futures
import contextlib
import fcntl
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import selectors
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

from bldlib import caller, heard, lanes, procs, store
from bldlib.store import Refused

LOOK, ACT, CHAT = 2, 10, 11  # Seconds for one computer. The window gives the lane list four.
NOTES = 5000  # So many notes of sent keys stay.
REST = 20  # So long a computer that did not answer is left alone by what only reads.
JOIN = 4  # Setup's page waits for it.
MOST = 12 * 1024 * 1024
LISTS = 4 * 1024 * 1024  # The window reads 1 MiB of cards. To clean 12 MiB of them takes seconds.
BEFORE = 64 * 1024  # A shell's start file may print something first.
SOCKET = 103 if procs.MAC else 107
NAME = re.compile('[a-z0-9][a-z0-9-]{0,62}')
CANNOT_WRITE = 'bld cannot write in its own folder on this computer. This try sent nothing. Run: bld check'
GONE = 'Not confirmed: this was sent before, to a computer that is not in this window any more. Look on that computer before you send it again.'
BUSY = "Another command holds bld's notebook on this computer. This try sent nothing. Try again in a minute."
NOTHING_DONE = 'forbidden', 'clock', 'storage', 'unsafe_folder', 'other_version', 'invalid_request', 'not_allowed', 'stuck'
WHY = {
    'silent': '{name} does not answer. It may be asleep or not in your network.',
    'closed': '{name} takes no ssh. On a Mac: System Settings > General > Sharing > Remote Login. On Linux: install openssh-server. '
              'That is a full login to {name}, on a Mac perhaps from every network it is in.',
    'unknown_key': 'ssh does not know {name} yet, or another key came than before. If you have never used it from here, run ssh {name} and compare the key it shows with the one on {name}. '
                   'If it worked before, find out first why the key is another one: {name} was set up anew, or another computer answers.',
    'no_login': 'ssh was not let in to {name}, and bld cannot type a passphrase. In ~/.ssh/config, on a Mac: UseKeychain yes. '
                "On Linux: name your agent's socket as IdentityAgent.",
    'no_bld': 'bld did not start on {name}: it is not there, or a start file of the shell there ends too early or prints too much. Run on {name}: bld check',
    'forbidden': '{name} does not let this computer in any more: it was shut out there, or {name} was set up anew. '
                 'If that was on purpose, leave it so. If you want it back, run bld computers add {name} on the main computer, paste the line at {name} itself and say yes there.',
    'other_version': "Update bld on {name}, in the folder it came in: git pull && ./bld join",
    'clock': 'The clock on {name} is wrong.',
    'wrong': 'Another computer answers under the name {name}: it did not know the code of your line. So bld asks it nothing. Look first where that name leads, in your ssh settings '
             'and your network. Only when it leads to the right computer again: bld computers add {name}, and paste the line at {name} itself, not over ssh from here.',
    'too_much': '{name} answers with more than this window can show. Look on {name} itself.',
    'odd': '{name} answered in a form this bld does not know. Update both, then run: bld check',
    'storage': "{name} cannot write in bld's folder. Nothing was done.",
    'unsafe_folder': "bld's folder on {name} is open to others, so nothing was done. Run there: bld check",
    'stuck': 'An earlier request hangs on {name}, so nothing was done. Restart {name}, then try again.',
    'not_allowed': '{name} does not let this computer answer now. If that was on purpose, leave it so. To allow it for 30 days, run there: bld join',
}
REFUSALS = {
    'invalid_request': 'The two copies of bld do not understand each other. Update both, then run: bld check',
    'invalid_text': 'The text is empty or holds a hidden character. Type it again.',
    'invalid_selection': 'Those choices do not fit the question. Read it again, then answer.',
    'too_long': 'That is too long. Shorten it.', 'answer_too_long': 'That is too long. Shorten it.',
    'lane_gone': 'That session has ended. Write to the lane as it is now.',
    'session_changed': 'Another session runs in that lane now. Read its chat first.',
    'stale_card': 'This changed since you read it. Read it again, then answer.',
    'already_answered': 'This was already answered. Read the chat to see how.',
    'already_settled': 'This question is no longer open.',
    'unknown_qid': 'This question is gone. Reload the page.',
    'unknown_picture': 'No open question shows this picture. Reload the page.',
    'picture_missing': 'This picture is gone. Ask the lane to send the question again.',
    'terminal_only': 'Only its own terminal can take an answer now. Answer it there.',
    'switched_off': 'Answering from the phone is off on {name}. Run there: bld answers on',
    'host_unavailable': 'Answering from the phone is off on {name}. Run there: bld answers on',
    'key_conflict': 'That key was used for something else. Send this one again.',
    'timed_out': 'Claude Code refused this request itself after waiting without an answer.',
    'too_late': 'Nothing was sent to {name}. Send it again. If this comes again, set the clock of both computers.',
    'confirm_off': 'bld takes no face or fingerprint scans. Nothing was sent.',
}


class NoAnswer(Exception):
    """`why` is a word of WHY, or `repeated`."""
    def __init__(self, why):
        super().__init__(why)
        self.why = why


def _sentence(name, code):
    code = 'wrong' if code == 'forbidden' and _read(name + '.json').get('wrong') else code
    return {**REFUSALS, **WHY}.get(code, '{name} refused this, for a reason this bld does not know.').format(name=name)


THERE = {'forbidden': 'shut_out', 'switched_off': 'off_there'}  # For a message: the window has words of its own for the first ones, and those speak of this computer.


def _refused(name, code):
    """For a first try only. Never for a look, which would then speak of an earlier send. Its text did go to that computer, so not: Nothing was sent."""
    return ('This did not reach the lane. ' if code in ('forbidden', 'clock', 'other_version', 'invalid_request', 'not_allowed') else '') + _sentence(name, code)  # A command stands last.


# Names and files

def _path(*parts):
    return os.path.join(store.home(), 'computers', *parts)


def _this():
    return lanes._host_now().lower().split('.')[0]


def fit(name):
    """The window takes a name for this computer when it is the start of this computer's own, up to a dot or a dash."""
    given, own = str(name), lanes._host_now().lower()

    def good(one):
        return NAME.fullmatch(one) and one not in ('ultimate', 'other') and not (own + '-').startswith((one + '-', one + '.'))
    if good(given):
        return
    user, _, address = given.rpartition('@')
    better = re.sub('[^a-z0-9]+', '-', address.split('.')[0].lower()).strip('-')[:50] or 'computer'
    better = better if good(better) else better + '-box'
    lines = [f'Host {better}'] + [f'  {word} {value}' for word, value in (('HostName', address), ('User', user)) if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]*', value)]
    raise Refused('bad_name', 'This name does not work here: it needs small letters, digits and dashes only, and must not look like the name of this computer. '
                  'Add these lines to ~/.ssh/config, and the other lines you have there for it, then use ' + better + ':\n' + '\n'.join(lines))


def _read(*parts):
    try:
        with open(_path(*parts), encoding='utf-8') as file:
            value = json.load(file)
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _write(value, *parts):
    path = _path(*parts)
    for folder in (_path(), os.path.dirname(path)):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        store.private(folder, 'folder')
    new = f'{path}.{os.getpid()}-{threading.get_ident()}'
    try:
        with open(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'w', encoding='utf-8') as file:
            file.write(store.as_json(value))
        os.replace(new, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(new)
        raise


def _keep(value, *parts):
    """What can be read again. A full disk must not cost the list."""
    with contextlib.suppress(OSError, Refused):
        _write(value, *parts)


def _names():
    try:
        found = sorted(one[:-5] for one in os.listdir(_path()) if one.endswith('.json'))
    except OSError:
        return []
    return [one for one in found if NAME.fullmatch(one)]


def _joined():
    return [name for name in _names() if _read(name + '.json').get('key')]


def _state(name, **changes):
    state = {**_read('last', name + '.state'), **changes}
    if changes:
        _keep(state, 'last', name + '.state')
    return state


def _of(name):
    """Which computer that is: a mark of the key that both share. After a new join it is another one."""
    return _mark(str(_read(name + '.json').get('key')))


def _last(name, kind):
    """What was kept, when the computer that has the name now said it. Else somebody could write to one what another one showed."""
    kept = _read('last', f'{name}.{kind}')
    return kept if kept.get('of') == _of(name) else {}


def _shown(name, kind, of=None, ids=()):
    """{id: when} of all that this computer showed within a day, with `ids` added. The day counts from the last showing; `when` can be an hour behind it, so that not every reading writes."""
    known = {one: at for one, at in _last(name, kind).get('ids', {}).items() if time.time() - at < heard.DAY}
    if any(time.time() - known.get(one, 0) > 3600 for one in ids):
        for one in ids:  # To the end: what goes first is what was shown longest ago.
            known.pop(one, None)
            known[one] = time.time()
        known = dict(list(known.items())[-2000:])
        _keep({'of': of, 'ids': known}, 'last', f'{name}.{kind}')
    return known


def _resting(name):
    return 0 <= time.time() - (_state(name).get('failed') or 0) < REST


# One request

def _mark(name):
    return hashlib.sha256(name.encode()).hexdigest()[:8] + '-'


def _ssh(name):
    """A kept connection has the asked name in its own name: two computers behind one inner address must never share it."""
    folder = os.path.join(os.path.realpath(store.home()), 's')
    path = f'{folder}/{_mark(name)}'
    longest = len(os.fsencode(path)) + 40 + 17  # %C, and what ssh adds while it opens the connection.
    if longest <= SOCKET and re.fullmatch(r'[\w/.,:+@-]+', path):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        store.private(folder, 'folder')
        kept = 'ControlMaster=auto', f'ControlPath={path}%C', 'ControlPersist=75', 'ServerAliveInterval=4', 'ServerAliveCountMax=2'
    else:
        kept = 'ControlMaster=no', 'ControlPath=none'
    options = ('BatchMode=yes', 'StrictHostKeyChecking=yes', 'ConnectTimeout=2', 'ConnectionAttempts=1', 'ClearAllForwardings=yes', 'RequestTTY=no',
               'ForwardAgent=no', 'ForwardX11=no', 'GSSAPIDelegateCredentials=no', 'PermitLocalCommand=no', 'RemoteCommand=none', *kept)
    return ['ssh', *(word for one in options for word in ('-o', one)), '--', name, '~/.bld/program/bld far']


def address(name):
    """Where ssh goes for this name, as the person's own ssh settings say: another name, or an address. None when ssh does not say it."""
    try:
        said = subprocess.run(['ssh', '-G', '--', name], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=True).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return next((line[9:].strip().lower().rstrip('.') for line in said.splitlines() if line.startswith('hostname ')), None) or None


def _carry(child, data, end):
    """Give the program `data` and take what it prints, until it is done or the time is over. The kept connection has the same pipes, and
    after ssh is killed it can hold them open for many seconds. So nothing here waits for a pipe itself."""
    printed, data = bytearray(), memoryview(data)
    with selectors.DefaultSelector() as pipes:
        for pipe, what in ((child.stdin, selectors.EVENT_WRITE), (child.stdout, selectors.EVENT_READ)):
            os.set_blocking(pipe.fileno(), False)
            pipes.register(pipe, what)
        while len(printed) <= BEFORE + MOST and end > time.monotonic():
            for ready, _ in pipes.select(max(end - time.monotonic(), 0)):
                if ready.fileobj is child.stdout:
                    part = os.read(ready.fd, 1 << 16)
                    if not part:
                        return bytes(printed)
                    printed += part
                    continue
                try:
                    data = data[os.write(ready.fd, data[:1 << 16]):]
                except BlockingIOError:
                    continue
                except OSError:  # It reads no more, but may still say why.
                    data = data[:0]
                if not data:
                    pipes.unregister(child.stdin)
                    child.stdin.close()
    return bytes(printed)


def _run(name, data, limit):
    """What the other computer printed, what ssh said, and its exit code. That is below 0 when the time was over."""
    with tempfile.TemporaryFile() as said:  # Not a pipe: the connection that is kept can hold it open.
        try:
            child = subprocess.Popen(_ssh(name), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=said, cwd='/')
        except OSError:
            return b'', 'ssh is not installed', 255
        # The window kills this program without a warning when it waits too long. Then this pipe closes, and ssh ends too.
        watch = subprocess.Popen(['/bin/sh', '-c', 'read -r line; kill -9 "$1"', 'sh', str(child.pid)], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd='/')
        end = time.monotonic() + limit
        try:
            printed = _carry(child, data, end)
        finally:
            watch.kill()  # Before ssh is over: its number must not be another program's by then.
            watch.wait()
            watch.stdin.close()
            child.stdin.close()
            child.stdout.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(min(max(end - time.monotonic(), 0), 1))
            child.kill()
            child.wait()
        said.seek(0)
        return printed, said.read(65536).decode('utf-8', 'replace'), child.returncode


def _why(said, code):
    if 0 <= code < 255:  # ssh got through: 255 is its own code, and below 0 the time was over. A start file there can print the same words as ssh.
        return 'no_bld'
    for words, why in (('Connection refused', 'closed'), ('Host key verification failed', 'unknown_key'), ('HOST IDENTIFICATION HAS CHANGED', 'unknown_key'),
                       ('Permission denied', 'no_login')):
        if words in said and code == 255:
            return why
    return 'silent'


NO_FORCE, _to_disk = store.NO_FORCE, store.to_disk


def _talk(name, key, do, args, text, end, noted=None):
    """(the answer, the sealed body). `end` is when the time for this computer is over. The time of a request goes into the note of the key `noted`, for `_unsure`."""
    from bldlib import seal
    for again in (False, True):
        ahead = _state(name).get('ahead')
        stamp = int(time.time() + (ahead if type(ahead) is int else 0))
        if noted:
            try:
                with open(os.open(_path('keys', noted), os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW), 'w') as file:
                    newest = max(time.time(), os.fstat(file.fileno()).st_mtime)
                    file.write(f' {"+" * again}{stamp}')  # With a + the time before it was refused, so nothing arrived with that one.
                    file.flush()
                    os.utime(file.fileno(), (newest, newest))  # What `note` gave it.
                    _to_disk(file.fileno())  # Before it goes out: after a power cut without the note, bld would say that nothing arrived.
                folder = os.open(_path('keys'), os.O_RDONLY)
                try:
                    _to_disk(folder)  # Else the file can be there without its name.
                except OSError as error:
                    if error.errno not in NO_FORCE:
                        raise
                finally:
                    os.close(folder)
            except OSError:
                raise NoAnswer('silent') if again else Refused('storage', CANNOT_WRITE) from None  # Again: then ssh has run already.
        data = seal.make(key, do, list(args), text, stamp)
        try:
            printed, said, code = _run(name, data, end - time.monotonic())
        except Refused as error:  # Before ssh, but not before the first one.
            raise NoAnswer('silent') if again else error from None
        at = 0 if printed.startswith(b'bld1\n') else printed.find(b'\nbld1\n', 0, BEFORE + 6) + 1
        if not printed.startswith(b'bld1\n', at):
            raise NoAnswer(_why(said, code))
        if len(printed) - at > (MOST if do in ('chat', 'picture') else LISTS):
            raise NoAnswer('too_much')
        try:
            reply = json.loads(printed[at + 5:], parse_int=lambda one: int(one[:20]))  # A Python before 3.9.14 takes minutes for a number of a million digits, and every other computer waits.
        except (ValueError, RecursionError):
            raise NoAnswer('silent') from None
        if isinstance(reply, dict) and isinstance(reply.get('said'), dict):
            return {**reply['said'], **({'stamp': stamp} if do == 'look' else {})}, data.partition(b'\n')[2]
        code = reply.get('refused') if isinstance(reply, dict) else None
        if code == 'clock' and not again and type(reply.get('now')) is int and abs(reply['now']) < 1 << 40:
            _state(name, ahead=reply['now'] - int(time.time()))
            continue
        raise NoAnswer(code if code in NOTHING_DONE or code == 'repeated' else 'silent')


def _ask(name, do, args=(), text='', end=None, rests=False, of=None, noted=None):
    """One request with the shared key. What only reads leaves a computer alone for a while after a failure. With `of` it goes to that computer or to none."""
    key = _read(name + '.json').get('key')
    if not isinstance(key, str) or not heard.HASH.fullmatch(key):
        raise NoAnswer('forbidden')
    if of not in (None, _mark(key)):
        raise NoAnswer('another')
    if rests and _resting(name) or end and end - time.monotonic() < 1:  # Too late for an answer, and that is not its fault.
        raise NoAnswer('silent')
    try:
        said, _ = _talk(name, bytes.fromhex(key), do, args, text, end or time.monotonic() + ACT, noted)
    except NoAnswer as error:
        if _read(name + '.json').get('key') == key:  # With one of these words it did answer, and the first two say nothing about the computer.
            answers = error.why in ('repeated', 'not_allowed', 'storage', 'unsafe_folder', 'invalid_request', 'stuck')
            _state(name, failed=None if answers else time.time(), why=None if error.why in ('repeated', 'not_allowed') else error.why)
        raise
    if _read(name + '.json').get('key') != key:  # Removed or joined again meanwhile: nothing of this answer may be kept.
        raise NoAnswer('silent')
    if _state(name).get('why'):
        _state(name, failed=None, why=None)
    return said


def _everywhere(work, names, end=None, limit=LOOK):
    """All at once, so that one that hangs costs only its own time. A surprise from one computer never costs the others."""
    def one(name):
        try:
            return work(name, min(time.monotonic() + limit, end or float('inf')))
        except NoAnswer:
            return None
        except Exception as error:
            store.note_error('computers', error)
            return None
    with concurrent.futures.ThreadPoolExecutor(len(names)) as pool:
        return dict(zip(names, pool.map(one, names)))


# The window's three lists

def _read_list(name, end, rests=True):
    of = _of(name)
    # 0.3.9 sends Codex only for the exact word. Ask for Gemini once the peer advertises it.
    agents = 'codex gemini' if _last(name, 'list').get('gemini') else 'codex'
    said = _ask(name, 'list', text=agents, end=end, rests=rests, of=of)
    kept = {'of': of, 'at': time.time(), 'gemini': said.get('gemini') is True, **heard.shortened(heard.lanes(name, said))}
    _keep(kept, 'last', name + '.list')
    _shown(name, 'sessions', kept['of'], _sessions(kept))
    return kept


def feed(own, end=None):
    names = _names()
    if not names or caller.who() == 'main':
        return own

    def work(name, end):
        if (_read(name + '.json').get('until') or 0) > time.time() and not _resting(name):  # The person has the line, and may have run it by now.
            with contextlib.suppress(Refused):  # The page or `bld computers add` says it.
                finish(name, end)
        return _read_list(name, end)
    read, unplaced = _everywhere(work, names, end), []
    for name in _names():
        record, state, kept = _read(name + '.json'), _state(name), read.get(name) or _last(name, 'list')
        if not record.get('key'):
            if not record.get('wrong') and not record.get('was_wrong'):
                continue
            kept, state = {'at': _read('last', name + '.list').get('at')}, {'why': 'wrong'}  # Its row stays, or its lanes would be gone without a word.
        elif not state.get('placed'):  # Setup was at work, or there was no window yet.
            unplaced.append(name)
        heard.add_lanes(own, name, kept, time.time())
        if state.get('why'):
            own['hosts'][name]['why'] = {'forbidden': 'shut_out'}.get(state['why'], state['why'])
    if unplaced:
        _place(unplaced, True)
    return own


def cards(own):
    names = _joined()
    if not names or caller.who() != 'window':
        return own

    def work(name, end):
        kept = {'of': _of(name), 'at': time.time(), 'cards': heard.cards(name, _ask(name, 'cards', ['cards'], end=end, rests=True))}
        _keep(kept, 'last', name + '.cards')
        _shown(name, 'asked', kept['of'], [card['qid'] for card in kept['cards']])
        return kept
    read = _everywhere(work, names)
    for card in own['cards']:  # This computer can have had the name of another one before.
        first, _, rest = card['qid'].partition(':')
        if first in names:
            card['qid'] = f'{_this()}:{rest}'
    for name in names:
        heard.add_cards(own, read[name] or _last(name, 'cards'), time.time())
    return own


def _sessions(kept):
    return {row['session_id'] for row in kept.get('lanes', []) if row.get('session_id') and row.get('agent') not in lanes.READ_ONLY} | set(kept.get('cut', []))


def _waiting(name, end):
    of, said, known = _of(name), _ask(name, 'terminal', ['cards'], end=end, rests=True), _sessions(_last(name, 'list'))
    if any(isinstance(card, dict) and card.get('session') not in list(known) for kind in heard.KINDS for card in (said.get(kind) if isinstance(said.get(kind), list) else [])):
        with contextlib.suppress(NoAnswer):  # A lane can be a second old. Once more, within the same time.
            known = _sessions(_read_list(name, end, rests=False))
    kept = {'of': of, 'at': time.time(), **heard.waiting(name, said, known, _shown(name, 'showed'), _last(name, 'list').get('cut', []))}
    _shown(name, 'showed', of, [card['id'] for kind in heard.KINDS for card in kept[kind]])
    _keep(kept, 'last', name + '.terminal')
    return kept


def terminal(own):
    names = _joined()
    if not names or caller.who() != 'window':
        return own
    read = _everywhere(_waiting, names)
    with store.notebook() as db:
        taken = {row['id'] for row in db.execute('SELECT id FROM sessions')}
    for name in names:
        kept = read[name] or _last(name, 'terminal')
        if read[name] is None:
            own['unreachable'].append(name)  # The window then keeps the permission requests it has, and says so.
            kept = {**kept, 'permissions': []}
        heard.add_waiting(own, kept, taken, time.time())
        taken |= _sessions(_last(name, 'list'))
    return own


# Where an answer goes

def route(given):
    """(computer or None, the id as that one knows it)."""
    name, sep, rest = given.partition(':') if isinstance(given, str) else ('', '', '')
    if not sep or name not in _joined():
        return None, given
    return name, given if rest.startswith('ask:') else rest


def note(key, name):
    """Before anything is sent. Without this note nobody could ask the right computer what became of it. True when the key was sent there before."""
    from bldlib import owner
    if not isinstance(key, str) or not owner.KEY.fullmatch(key):
        raise Refused('invalid_request', REFUSALS['invalid_request'])
    try:
        with store.notebook() as db:
            with store.write(db):
                db.execute(SENT_ON)
                before = not db.execute('INSERT OR IGNORE INTO sent_on VALUES (?)', (key,)).rowcount
                if before:
                    db.execute('INSERT OR IGNORE INTO sent_on VALUES (?)', (key + '+',))  # For the first try, which may still be under way in another tab.
    except sqlite3.Error as error:
        raise (Refused('busy', BUSY) if 'locked' in str(error) else Refused('storage', CANNOT_WRITE)) from None
    if store.unsure:  # A power cut could take the row back, so nothing goes out.
        raise Refused('storage', CANNOT_WRITE)
    try:
        os.makedirs(_path('keys'), mode=0o700, exist_ok=True)
        notes = []
        for one in os.scandir(_path('keys')):
            with contextlib.suppress(FileNotFoundError):
                if one.name != key:  # A second try needs its own.
                    notes.append((one.stat(follow_symlinks=False).st_mtime, one.path))
        newest = max([time.time(), *(at + 0.001 for at, _ in notes)])  # Also after the clock was set back, so that this one is the last to go.
        for _, path in sorted(notes)[:-NOTES]:  # By number and not by age: one jump of the clock would make them all old.
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
        try:
            with open(os.open(_path('keys', key), os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'w') as file:
                file.write(f'{name} {_of(name)}' + ' ?' * before)  # Its first note is gone, so `_unsure` must never trust this one.
            os.utime(_path('keys', key), (newest, newest))
            return before
        except FileExistsError:
            if holder(key) == CUT:
                raise NoAnswer('silent')  # It may have been sent, so: Not confirmed.
            if holder(key) != name:
                raise Refused('key_conflict', REFUSALS['key_conflict']) from None
            os.utime(_path('keys', key), (newest, newest))
            return True
    except OSError:
        raise Refused('storage', CANNOT_WRITE) from None


def _not_read(name, what):
    """Why nothing was sent: the page shows more than what was kept of this computer. When nothing can be kept, a new look does not help.
    The code is `not_read`: for `lane_gone` the window says that the session has ended, and holds it for two minutes."""
    try:
        os.makedirs(_path('last'), mode=0o700, exist_ok=True)
        store.private(_path('last'), 'folder')
        with tempfile.TemporaryFile(dir=_path('last')) as file:
            file.write(b' ' * 4096)
    except (OSError, Refused):
        raise Refused('storage', CANNOT_WRITE) from None
    return f'bld has no fresh reading of this {what} from {name}. This try sent nothing. Reload the page and try again.'


def _unsure(key, stamp):
    """Whether "nothing arrived" says nothing: that computer has joined again since, so it can have a new notebook or be another one.
    Or a send of this key carries a later time than the look: only what is not later than the look is refused there when it still comes."""
    with open(_path('keys', key), errors='replace') as file:
        _, of, *said = file.read().split()
        try:
            sent = [int(one) for one in said] or [0]  # Without a time, or with one that is cut off, the note is not whole.
        except ValueError:
            return True
        first = min(one for one, after in zip(sent, [*said[1:], '']) if not after.startswith('+'))
        old = stamp - first > store.KEEP - 86400  # That computer forgets a message after this time. Both are by its clock: this one's can be wrong.
        return min(sent) < 1 << 30 or stamp < max(sent) or old or of != _of(holder(key))


CUT = '?'  # No computer has this name.
SENT_ON = 'CREATE TABLE IF NOT EXISTS sent_on (key TEXT PRIMARY KEY)'  # Each key that went to another computer. Nothing deletes from it.


def _sent_on(key):
    with store.notebook() as db:
        return db.execute("SELECT 1 FROM sqlite_master WHERE name = 'sent_on'").fetchone() and db.execute('SELECT 1 FROM sent_on WHERE key = ?', (key,)).fetchone()


def _tried(row):
    """Whether another tab has sent this too, or nobody can tell. The row is the key until this try has its own, and then the key with a +."""
    try:
        return bool(_sent_on(row))
    except (OSError, sqlite3.Error, Refused):
        return True


def holder(key):
    """The computer that the note of this key names, None when it was never sent to one, or CUT when that is all that is known:
    a power cut left the note empty or too short, or it is gone and only the notebook still has the key."""
    from bldlib import owner
    if not isinstance(key, str) or not owner.KEY.fullmatch(key):
        return None
    try:
        with open(_path('keys', key), errors='replace') as file:
            words = file.read(80).split()
            return words[0] if len(words) > 1 and NAME.fullmatch(words[0]) else CUT
    except FileNotFoundError:
        return CUT if _sent_on(key) else None


def _known(code, other='unknown_refusal'):
    return code if isinstance(code, str) and (code in REFUSALS or code in ('forbidden', 'not_allowed')) else other


def _error(name, said, words=_sentence):
    code = _known(said.get('error'), 'unavailable')
    return {'v': 2, 'error': code, 'text': words(name, code)}


def _this_try(error, where):
    """This computer sent nothing now, and that says nothing about an earlier try. What to run stands last."""
    return f'Not confirmed: an earlier try may have arrived. Look {where} before you send it again. This time nothing went out: {str(error).replace(" This try sent nothing.", "")}'


def _over(name, answered):
    """Else what was just answered would come back, open, as soon as that computer does not answer."""
    for kind, lists in (('cards', ['cards']), ('terminal', ['prompts', 'permissions'])):
        kept = _read('last', f'{name}.{kind}')
        left = {one: [card for card in kept.get(one, []) if answered not in (card.get('qid'), card.get('id'))] for one in lists}
        if any(left[one] != kept.get(one, []) for one in lists):
            _keep({**kept, **left}, 'last', f'{name}.{kind}')


def _answer(name, given):
    asked = json.loads(given)
    reply = {'v': 2, **{key: asked[key] for key in ('qid', 'key', 'actor')}, 'at': store.stamp(time.time())}
    of, before, row = _of(name), holder(asked['key']), asked['key']
    try:
        if asked['qid'] not in _shown(name, 'asked'):
            raise NoAnswer('another')
        before, row = note(asked['key'], name), row + '+'
        said = _ask(name, 'answer', ['answer'], given, of=of, noted=asked['key'])
    except Refused as error:
        if error.code != 'key_conflict' and (before or _tried(row)):
            return {'v': 2, 'error': 'unavailable', 'text': _this_try(error, 'at the question')}
        raise
    except NoAnswer as error:
        before = before or _tried(row)
        if error.why == 'another':  # An open page can still have the question of another computer.
            if before:
                return {'v': 2, 'error': 'unavailable', 'text': f'Not confirmed: {name} has joined again since. Look at the question again before you send it once more.'}
            return {**reply, 'decision': 'refused', 'code': 'not_read', 'settlement': None, 'text': _not_read(name, 'question')}
        if error.why in NOTHING_DONE and not before:  # Else it is true for this try only, and the first can still be under way.
            return {**reply, 'decision': 'refused', 'code': error.why, 'settlement': None, 'text': _refused(name, error.why)}
        return {'v': 2, 'error': 'unavailable', 'text': f'Not confirmed: {name} did not answer. Look at the question again before you send it once more.'}
    before = before or _tried(row)
    if not before and _known(said.get('error'), 'unavailable') != 'unavailable':  # That one can come after the answer was stored.
        return _error(name, said, _refused)
    if said.get('decision') == 'accepted':
        _over(name, asked['qid'])
        return {**reply, 'decision': 'accepted', 'code': 'answered', 'settlement': None}
    if said.get('decision') != 'refused':
        return {'v': 2, 'error': 'unavailable', 'text': f'Not confirmed: {name} gave no clear answer.'}
    if before:
        return {'v': 2, 'error': 'unavailable', 'text': f'Not confirmed: {name} did not take it this time, but an earlier try can still arrive.'}
    code = _known(said.get('code'))
    text = _refused(name, code)
    comments = asked.get('comments')
    if code == 'answer_too_long' or (code == 'invalid_selection' and isinstance(comments, list)
                                    and any(isinstance(one, str) and len(one) > 2000 for one in comments)):
        text = f'{name} refused this answer. Its bld may have a shorter comment limit. Update bld there, or shorten the comments and try again.'
    return {**reply, 'decision': 'refused', 'code': code, 'settlement': heard.perhaps(heard.SETTLED)(said.get('settlement')), 'text': text}


def _picture(name, given):
    asked = json.loads(given)
    said = _ask(name, 'picture', ['picture'], given)
    return _error(name, said) if 'error' in said else {'v': 3, 'qid': asked['qid'], 'hash': asked['hash'], **heard.picture(said, asked['hash'])}


def _look(name, verb, rest):
    said = _ask(name, 'look', [verb, *rest], end=time.monotonic() + LOOK)
    if 'error' in said:
        return _error(name, said)
    if verb == 'admission':
        found = heard.one_of('admitted', 'not_admitted')(said.get('admission'))
        return {'v': 2, 'admission': found} if found == 'admitted' or not _unsure(rest[1], said.get('stamp', 0)) else {
            'v': 2, 'error': 'unavailable', 'text': f'Not confirmed: bld cannot tell whether it arrived on {name}. Look at the question again before you send it once more.'}
    shown = heard.QUESTION_STATE(said)
    return {'v': 2, 'qid': rest[0], **{key: one for key, one in shown.items() if key not in (('revision', 'delivery', 'terminal_only') if shown['settlement'] else ('settlement',))}}


def question(arguments, own):
    """compat/lane-question: `own` gives this computer's answer."""
    names, asks = _joined(), arguments[:1] == ['admission'] and len(arguments) == 3 and holder(arguments[2])
    if not (names or asks or arguments == ['answer']) or caller.who() != 'window' or not arguments:
        return own()
    verb, *rest = arguments
    if verb == 'cards':
        return cards(own())
    if verb == 'answered' and not rest:
        reply = own()
        there = _everywhere(lambda name, end: heard.answered(name, _ask(name, 'look', ['answered'], end=end, rests=True)), names)
        for one in sorted((one for each in there.values() for one in each or []), key=lambda one: one['at'], reverse=True):
            if heard.size(reply) + heard.size(one) < heard.ROOM:
                reply['answered'].append(one)
        return reply
    name = given = None
    if verb in ('answer', 'picture') and not rest:
        from bldlib.questions import ANSWER_REQUEST
        given = sys.stdin.buffer.read(ANSWER_REQUEST + 1 if verb == 'answer' else 65536)
        sys.stdin = io.TextIOWrapper(io.BytesIO(given), encoding='utf-8')
        if verb == 'answer' and len(given) > ANSWER_REQUEST:
            return own()
        with contextlib.suppress(ValueError, RecursionError):
            asked = json.loads(given)
            if isinstance(asked, dict) and all(isinstance(asked.get(key), str) for key in (('qid', 'key', 'actor') if verb == 'answer' else ('qid', 'hash'))):
                name = route(asked['qid'])[0]
                if verb == 'answer' and name is None and holder(asked['key']):
                    return {'v': 2, 'error': 'unavailable', 'text': GONE}
    elif verb == 'state' and len(rest) == 1:
        name = route(rest[0])[0]
    elif verb == 'admission' and len(rest) == 2:
        name = holder(rest[1])
        if name == CUT:
            return {'v': 2, 'error': 'unavailable', 'text': 'Not confirmed: the note of what was sent is damaged or gone on this computer. Look at the question again before you send it once more.'}
    if name is None:
        return own()
    try:
        if verb == 'answer':
            return _answer(name, given.decode())
        return _picture(name, given.decode()) if verb == 'picture' else _look(name, verb, rest)
    except NoAnswer as error:
        text = _sentence(name, error.why)
        short = re.sub('(, so n|[.] N)othing was done', '', text)
        if verb == 'admission' and short != text:  # That is true for this look only, and the person asks about an earlier send.
            text = f'Not confirmed: bld cannot tell whether it arrived on {name}. Look at the question again before you send it once more. {short}'
        return {'v': 2, 'error': 'unavailable', 'text': text}
    except heard.Odd:
        return {'v': 2, 'error': 'unavailable', 'text': _sentence(name, 'odd')}


def message(asked, own):
    """compat/lane-message: `asked` is what the window named, `own` gives this computer's answer."""
    if not (_joined() or asked.verb in ('status', 'send') and holder(asked.key)) or caller.who() != 'window':
        return own()
    if asked.verb == 'cards':
        return terminal(own())
    if asked.verb == 'status' and holder(asked.key):
        try:
            if holder(asked.key) == CUT:
                raise NoAnswer('silent')
            said = _ask(holder(asked.key), 'look', ['status', '--key', asked.key], end=time.monotonic() + LOOK)
        except NoAnswer:
            return {'v': 1, 'state': 'unknown'}  # Without an id: `id: null` means that nothing arrived.
        shown = heard.perhaps(heard.STATUS)(said)
        if not shown or 'id' not in said or (shown['id'] is None) != (shown['state'] == 'unknown') or shown['id'] is None and _unsure(asked.key, said.get('stamp', 0)):
            return {'v': 1, 'state': 'unknown'}
        return {'v': 1, **shown, **({'reason': f'{holder(asked.key)} did not take it.'} if shown['state'] == 'refused' else {})}
    name, lane = route(asked.lane)
    if asked.verb == 'send' and name is None and holder(asked.key):
        return {'v': 1, 'result': 'unknown', 'reason': GONE}
    if asked.verb != 'send' or name is None:
        return own()
    return _send(name, lane, asked)


def _send(name, lane, asked):
    from bldlib import owner
    if asked.forwarded or asked.approves or asked.confirmed:
        raise Refused('not_there', f'{name} takes messages and answers from here, but nothing passed on and no scans. Nothing was sent.')
    if not all((asked.actor, asked.session, asked.key)):
        raise owner.INVALID
    given = sys.stdin.buffer.read(64 * 1024 + 1)
    if len(given) > 64 * 1024:
        raise Refused('too_long', REFUSALS['too_long'])
    text = given.decode('utf-8')
    args = ['send', '--actor', asked.actor, '--lane', lane, '--session', asked.session, '--key', asked.key]
    for word in ('prompt', 'permission', 'revision'):
        if getattr(asked, word):
            args += ['--' + word, getattr(asked, word)]
    of, before, row = _of(name), holder(asked.key), asked.key
    try:
        if asked.session not in _shown(name, 'sessions'):
            raise NoAnswer('another')
        before, row = note(asked.key, name), row + '+'
        said = _ask(name, 'send', args, text, of=of, noted=asked.key)
    except Refused as error:
        if error.code != 'key_conflict' and (before or _tried(row)):
            return {'v': 1, 'result': 'unknown', 'reason': _this_try(error, 'in the chat')}
        raise
    except NoAnswer as error:
        before = before or _tried(row)
        if error.why == 'another':  # An open page can still have the lane of another computer.
            if before:
                return {'v': 1, 'result': 'unknown', 'reason': f'Not confirmed: {name} has joined again since. Look in the chat before you send it again.'}
            raise Refused('not_read', _not_read(name, 'session')) from None
        if error.why in NOTHING_DONE and not before:  # Else it is true for this try only, and the first can still be under way.
            raise Refused(THERE.get(error.why, error.why), _refused(name, error.why)) from None
        return {'v': 1, 'result': 'unknown', 'reason': f'Not confirmed: {name} did not answer. Look in the chat before you send it again.'}
    if said.get('result') == 'refused':
        if before or _tried(row):
            return {'v': 1, 'result': 'unknown', 'reason': f'Not confirmed: {name} did not take it this time, but an earlier try can still arrive. Look in the chat before you send it again.'}
        code = _known(said.get('code'))
        raise Refused(THERE.get(code, code), _refused(name, code))
    _over(name, asked.prompt or asked.permission or '')
    return {'v': 1, 'result': heard.perhaps(heard.one_of('sent', 'queued'), 'unknown')(said.get('result')), 'id': heard.perhaps(heard.word)(said.get('id'))}


def command_chat(arguments):
    """compat/lane-chat NAME ARGUMENT. The exit code 255 means: no answer."""
    if caller.who() != 'window':
        print("bld: only bld's own window may read a chat this way.", file=sys.stderr)
        return 2
    if len(arguments) != 2 or arguments[0] not in _joined():
        return 255
    name = arguments[0]
    try:
        given = json.loads(base64.urlsafe_b64decode(arguments[1]))
        ended, lane = given.get('ended'), given.get('lane')
    except (ValueError, AttributeError, RecursionError):
        print('bld: the window asked in a form this bld does not know. Update both, then run: bld check', file=sys.stderr)
        return 2
    if given.get('file'):
        reply = {'why': 'EACCES'}  # Files go over plain ssh, not this way.
    elif given.get('worker') or given.get('lead') not in ('claude', *lanes.READ_ONLY):
        reply = {'state': 'missing'}
    else:
        kept = _last(name, 'list')
        listed = next((row for row in kept.get('lanes', []) if row['id'] == lane), {})
        lead = given['lead']
        session = heard.perhaps(heard.like(heard.UUID))(str(ended).split(':')[0] if ended else given.get('session') or listed.get('session_id'))
        request = {'session': session}
        if lead in lanes.READ_ONLY:
            if (ended or not session or listed.get('agent') != lead or listed.get('state') == 'offline' or
                    listed.get('thread_id') != session or listed.get('session_id') != session or
                    any(given.get(key) not in (None, session) for key in ('session', 'thread', 'thread_id', 'session_id')) or
                    not lane.startswith(name + ':') or not kept.get('of')):
                print(store.as_json({'state': 'missing'}))
                return 0
            request = {lead: lane[len(name) + 1:], 'thread': session}
        request.update({one: given.get(one) for one in ('before', 'length', 'after', 'identity')})
        try:
            reply = heard.chat(_ask(name, 'chat', text=store.as_json(request), of=kept.get('of'),
                                    end=time.monotonic() + (LOOK if _state(name).get('failed') else CHAT), rests=True),
                               session, lead) if session else {'state': 'none'}
        except (NoAnswer, heard.Odd):
            return 255
    print(store.as_json(reply))
    return 0


# Joining

@contextlib.contextmanager
def _alone(wait=0):
    """Whether this process alone works on who has joined. The window and setup's page can ask at the same moment."""
    mine, end = False, time.monotonic() + wait
    os.makedirs(_path(), mode=0o700, exist_ok=True)
    store.private(_path(), 'folder')
    with open(os.open(_path('lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)) as file:
        while not mine:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                mine = True
            except OSError:
                if time.monotonic() >= end:
                    break
                time.sleep(0.05)
        yield mine


def known():
    found = []
    for name in _names():
        record, state, seen = _read(name + '.json'), _state(name), _read('last', name + '.list').get('at')
        how = 'wrong' if record.get('wrong') else 'waiting' if not record.get('key') else 'old' if state.get('why') == 'other_version' else 'off' if state.get('failed') else 'in'
        found.append({'name': name, 'state': how, 'seen': seen, 'until': record.get('until') if how == 'waiting' else state.get('until')})
    return found


def _is_device(name):
    """Refuse a computer that may open bld. None when bld cannot see whether it may."""
    from bldlib import check, setup
    status, devices = check.tailscale('status', '--json'), [*(setup._answers().get('devices') or []), *(setup.window_devices() or [])]
    opens = setup.opens_bld(name, devices, status, setup.shown_here(setup._answers()).get(name, ()), empty=not check.own(status) and not devices and setup.no_device_listed())
    if opens:
        raise Refused('agents_there', f'{name} is one of the devices that may open bld ({", ".join(opens)}). Its lanes cannot be in this window too: a program there could answer in your name. Nothing was written. '
                      f'Run bld setup and leave it out of the devices. Then run again: bld computers add {name}')
    return opens


def invite(name):
    """A new code, for every way to a line. A computer that has joined before keeps its key until the new one is in use."""
    from bldlib import changes, setup
    fit(name)
    this = _this()
    if not NAME.fullmatch(this):
        raise Refused('bad_name', 'This computer has no name that ssh can use. Give it one of small letters, digits and dashes, then try again.')
    code = '-'.join(''.join(secrets.choice(store.ALPHABET) for _ in range(4)) for _ in range(4))
    until = time.time() + 3600
    with changes.alone():  # Setup and `bld phone add` write the devices under this one. It is always taken before the other, and whoever holds only the other never waits for it.
        unseen = _is_device(name) is None  # Here, because a device can have come in since anybody looked. Before the other lock: this can take seconds, and `remove` waits for that one.
        with _alone() as mine:
            if not mine:
                raise Refused('busy', 'bld is asking another computer to join right now. Try again in a moment.')
            old = _read(name + '.json')
            mark = {'was_wrong': True} if old.get('wrong') or old.get('was_wrong') else {}  # Until it has joined, the list goes on saying so.
            _write({**{key: value for key, value in old.items() if key in ('key', 'since')}, **mark, 'code': code, 'until': until}, name + '.json')
            _state(name, failed=None, why=None)
    return {'name': name, 'line': f'git clone {setup.PROGRAM_SOURCE} && cd bld && ./bld join {this} {code}', 'until': until, 'unseen': unseen}


def _wrong(name):
    return Refused('wrong_computer', f'What answers as {name} does not know the code, so it is not the computer where you ran the line. Nothing was shared with it that '
                   f'counts. Look first which computer this leads to: ssh {name}. Then close that connection: a new line belongs at {name} itself, '
                   f'not over ssh from here. Go on only if it is the right computer. Then run: bld computers add {name}')


def finish(name, end=None):
    """Whether it has joined. Sends the new key, sealed with the code. The same key again does no harm."""
    end = end or time.monotonic() + JOIN
    with _alone() as mine:
        record = _read(name + '.json')
        if record.get('wrong'):
            raise _wrong(name)
        if not mine:
            return False  # Not known yet. Whoever is at it now will say it.
        if not record.get('code'):
            return bool(record.get('key'))
        if time.time() > record['until']:
            return False
        if not record.get('next'):
            record['next'] = secrets.token_hex(32)
            _write(record, name + '.json')  # Before it is sent, or an answer that gets lost would cost the key.
        from bldlib import seal
        code = record['code']
        try:
            said, body = _talk(name, code, 'join', [], record['next'], end)
        except NoAnswer as error:
            if not record.get('key'):
                _state(name, failed=time.time(), why=error.why)
            return False
        if not hmac.compare_digest(str(said.get('joined')).encode('utf-8', 'replace'), seal.joined(code, body).encode()):
            _write({'wrong': True}, name + '.json')  # Without a key, an old one too, nothing goes there any more: only a new line or `remove` ends this.
            raise _wrong(name)
        _write({'key': record['next'], 'since': time.time()}, name + '.json')
        _state(name, failed=None, why=None)
    _place([name], True)
    with contextlib.suppress(NoAnswer):
        _hello(name, end)
    return True


def _hello(name, end):
    until = _ask(name, 'hello', end=end).get('until')
    _state(name, until=until if isinstance(until, (int, float)) and 0 < until < 1 << 40 else None)


def trouble(name):
    """What keeps this computer from being asked, or None. Before it has joined, bld need not be there."""
    if _read(name + '.json').get('wrong'):
        return str(_wrong(name))
    try:
        if _read(name + '.json').get('key'):
            _hello(name, time.monotonic() + ACT)
        else:
            _talk(name, secrets.token_bytes(32), 'hello', [], '', time.monotonic() + ACT)
    except NoAnswer as error:
        if not _read(name + '.json').get('key') and error.why in ('no_bld', 'forbidden', 'other_version', 'clock'):
            return None
        return _sentence(name, error.why)
    return None


def _forget(name):
    for path in [_path(name + '.json'), *(_path('last', f'{name}.{kind}') for kind in ('state', 'list', 'cards', 'terminal', 'showed', 'sessions', 'asked'))]:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
    store.force(_path(name + '.json'), gone=True)


def _hang_up(name):
    """End the connection that is kept. Without the person's own settings, which could name another one; the last word is a host that is not used."""
    folder = os.path.join(store.home(), 's')
    if os.path.isdir(folder) and not os.path.islink(folder):
        for one in os.listdir(folder):
            if one.startswith(_mark(name)):
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    subprocess.run(['ssh', '-F', '/dev/null', '-O', 'exit', '-S', os.path.join(folder, one), 'bld'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=ACT)


def refused_us(names):
    """Not surely shut out: a main.json that cannot be read for a moment refuses too."""
    return f'{", ".join(names)} refused this computer, so it is probably shut out there already. To be sure, run there: {store.look_there()}'


def _bye(name, end=None):
    """True: it confirmed that this computer is shut out there. 'refused': bld there does not let this one in. Else no word came."""
    if not heard.HASH.fullmatch(str(_read(name + '.json').get('key'))):  # Then `_ask` says `forbidden` itself, without asking there.
        return False
    try:
        return _ask(name, 'bye', end=end).get('bye') is True
    except NoAnswer as error:
        return error.why == 'forbidden' and 'refused'


def remove(name):
    from bldlib import setup
    if name not in _names() and name not in setup.shown_here(setup._answers()):  # One that was ticked in setup may never have got its line.
        raise Refused('no_computer', f'No computer is called "{store.shown(str(name))}" here. See their names with: bld computers')
    with _alone(ACT + 2) as mine:  # Nobody holds it longer than ACT: a silent computer must not keep a person from this.
        if not mine:
            raise Refused('busy', 'bld is at work on another computer right now. Try again in a moment.')
        told = _bye(name)
        _forget(name)
    _hang_up(name)
    _place([name], False)
    return [f'{name} is out of this window' + ('.' if told is True else f'. {refused_us([name])}' if told else f', but it did not confirm that. Run there: {store.look_there()}'),
            f'Your ssh login to {name} stays as it was: bld did not make it and does not take it away.']


def say_bye():
    """For undo: tells every joined computer at once that this one comes in no more, with as much time as `remove` has. Returns what `_bye` says of each.
    Only their keys go here, each at once: an undo that was broken off asks the others again. A silent one never stops it."""
    def tell(name, end):
        said = _bye(name, end)
        if said is True:
            _forget(name)
        return said
    told = {}
    with contextlib.suppress(OSError, Refused):
        if _joined():
            with _alone(ACT + 2) as mine:
                names = _joined() if mine else []
                told = _everywhere(tell, names, limit=ACT) if names else {}
    return told


def place_again():
    """For setup, when it writes the window's settings new: the places in the old ones are lost, so the next list gives them again."""
    for name in _joined():
        _state(name, placed=None)


def _place(names, present):
    """The entries under which the window lists the lanes of these computers. Without one they stand under "Other".
    All in one write: after two within a few milliseconds the window's watcher hears of no later one."""
    from bldlib import changes, setup
    path = os.path.join(store.home(), 'project/.ultimate/settings.json')
    with contextlib.suppress(OSError, Refused), changes.alone():  # Not while setup writes the same file. The next list tries again.
        settings = changes.read_json(path)
        cockpit = settings.get('cockpit')
        old = cockpit.get('places') if isinstance(cockpit, dict) else None
        if not isinstance(old, list):
            return  # No window here yet.
        if present:
            names = [name for name in names if name in _joined()]  # One can have been taken off a moment ago.
        new = list(old)
        for name in names:
            others = [one for one in new if not (isinstance(one, dict) and one.get('lanes') == [f'computer/{name}'])]
            if not present:
                new = others
            elif len(others) == len(new):
                new.append({'id': f'computer-{name}', 'title': name, 'color': setup.COLORS[len(new) % len(setup.COLORS)], 'lanes': [f'computer/{name}']})
        if new != old:
            settings['cockpit']['places'] = new
            changes.write(path, json.dumps(settings, ensure_ascii=False, indent=2) + '\n')
        if present:
            for name in names:
                _state(name, placed=True)
            return
        path = os.path.join(store.home(), 'settings.json')  # Or setup would offer it as chosen again.
        answers = changes.read_json(path)
        if any(one.get('ssh') in names for one in answers.get('fleet', [])):
            answers['fleet'] = [one for one in answers['fleet'] if one.get('ssh') not in names]
            changes.write(path, json.dumps(answers, ensure_ascii=False, indent=2) + '\n')


def _clock(at):
    return time.strftime('%H:%M' if abs(time.time() - at) < heard.DAY / 2 else '%d %b, %H:%M', time.localtime(at))


def _only_owner(what):
    from bldlib import setup
    setup._only_owner(f'bld computers {store.shown(what)}')


def _add(name):
    fit(name)
    _only_owner(f'add {name}')
    unseen = f'bld cannot see whether {name} is one of the devices that may open it. If it is, take it off with: bld setup\n'
    told = _is_device(name) is None  # An address at home, another name, or a way through a third computer: an ordinary setup.
    if told:
        print(unseen)
    wrong = trouble(name)
    if wrong:
        print(wrong + '\nThe line below works as soon as that is right.\n')
    new = invite(name)
    if new['unseen'] and not told:  # A device came in meanwhile.
        print(unseen)
    print(f'In a terminal on {name}, run this before {_clock(new["until"])}:\n\n  {new["line"]}\n\nIf bld is there already, run only the last part in its folder.\n\nWaiting for {name}.', flush=True)
    store.stopped = f'The line still counts until {_clock(new["until"])}. See whether it has joined with: bld computers'
    while time.time() < new['until']:
        if finish(name):
            print(f'{name} has joined. Its lanes are in the window.')
            return 0
        time.sleep(3)
    raise Refused('over', 'The code is over, mistyped or already used. Run on ' + name + ': bld leave. Then here again: bld computers add ' + name)


def command_computers(arguments):
    if len(arguments) == 2 and arguments[0] == 'add':
        return _add(arguments[1])
    if len(arguments) == 2 and arguments[0] == 'remove':
        _only_owner(f'remove {arguments[1]}')
        print('\n'.join(remove(arguments[1])))
        return 0
    if arguments:
        raise Refused('usage', 'Run: bld computers, bld computers add NAME, or: bld computers remove NAME')
    for one in known():
        if one['state'] == 'waiting':
            with contextlib.suppress(Refused):  # The state then says it.
                finish(one['name'])
            one = next((each for each in known() if each['name'] == one['name']), one)
        if one['state'] == 'wrong':
            print(f'{one["name"]}: {_wrong(one["name"])}')
            continue
        seen = f', last seen {_clock(one["seen"])}' if one['seen'] else ''
        more = _last(one['name'], 'list').get('more')
        seen += f'. {more} more of its lanes are not in the window' if more else ''
        print(f'{one["name"]}: ' + {'waiting': 'waiting for the line you got', 'in': 'joined', 'off': 'no answer', 'old': 'needs a newer bld'}[one['state']] + seen)
    if not known():
        print('No other computer is in this window. Add one with: bld computers add NAME')
    return 0
