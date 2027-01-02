"""What the computer with the window ("main") may ask here. `bld far` serves one request from standard input and ends.

The order never changes: seal, time, table, note, permission, work. It names no program, path or setting, and asks no other computer.
"""
import contextlib
import fcntl
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time

from bldlib import caller, changes, chat, heard, lanes, owner, procs, questions, seal, store, terminal
from bldlib.store import Refused

CODE_LIFE = 3600
LOG = 1024 * 1024
ID, KEY, SESSION, ACTOR = '[0-9A-Za-z_-]{1,64}', owner.KEY.pattern, owner.SESSION.pattern, owner.ACTOR.pattern
SEND = ['send', '--actor', ACTOR, '--lane', ID, '--session', SESSION, '--key', KEY]
TABLE = {  # Each word of a request must match its pattern as a whole.
    'join': [[]], 'bye': [[]], 'hello': [[]], 'list': [[]], 'chat': [[]],
    'cards': [['cards']], 'picture': [['picture']], 'terminal': [['cards']], 'answer': [['answer']],
    'look': [['state', '[A-Za-z0-9._-]{1,255}:ask:[0-9A-Z]{26}'], ['admission', ACTOR, KEY], ['answered'], ['status', '--key', KEY]],
    'send': [SEND, SEND + ['--prompt', ID, '--revision', ID], SEND + ['--permission', ID, '--revision', ID]],
}
ONCE = 'send', 'answer', 'join', 'bye'
FROM_MAIN = 'CREATE TABLE IF NOT EXISTS from_main (key TEXT PRIMARY KEY, created REAL NOT NULL)'

VOID = 'CREATE TABLE IF NOT EXISTS void (key TEXT PRIMARY KEY, at INTEGER NOT NULL)'


def may(do, args):
    """Whether the owner's yes on this computer covers this. The only place that decides it. The switch, `bld answers on`, is needed as well."""
    main = _load()
    return do not in ('answer', 'send') or bool(main and main['until'] and main['until'] > time.time())


# Who is main

@contextlib.contextmanager
def _locked():
    """Else a request that came during `bld leave` could write the key back. Setup holds the folder itself, so this is a file of its own."""
    try:
        os.makedirs(store.home(), mode=0o700, exist_ok=True)
        file = os.open(os.path.join(store.home(), 'far.lock'), os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise Refused('storage', f'bld cannot write in {store.home()}. {_who_is_in()} Correct that, then run this again.') from None
    try:
        end = time.monotonic() + 5
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:  # Somebody with a login here can freeze a request that holds this.
                    raise Refused('stuck', f'A request from the other computer hangs. {_who_is_in()} End it with: pkill -KILL -f "bld far". If this comes back, restart this computer. Then run this again.') from None
                time.sleep(0.05)
        yield
    finally:
        os.close(file)


def _path():
    return os.path.join(store.home(), 'main.json')


def _word():
    """Only an entry with the word in this file counts. So `forget` needs no lock, and what a request that hung writes back later lets nobody in."""
    return os.path.join(store.home(), 'main.word')


def _load():
    """The one computer that is let in, or None: main, key, until, word, and `since`, its first request. Before that also its join: code, ends."""
    try:
        store.private(_path(), 'file')
        with open(_path(), encoding='utf-8', opener=store.no_wait) as file:
            main = json.load(file)
        maybe = type(None), int, float
        right = all(isinstance(main[name], kind) for name, kind in (
            ('main', str), ('word', str), ('key', (type(None), str)), ('code', (type(None), str)), ('ends', maybe[1:]), ('since', maybe), ('until', maybe)))
        with open(_word(), encoding='utf-8', opener=store.no_wait) as file:
            right = right and main['word'] and main['word'] == file.read()
    except (OSError, ValueError, TypeError, KeyError, RecursionError):  # Missing, or damaged: that lets nobody in.
        return None
    return main if right and (main['since'] or main['ends'] > time.time()) else None


def _who_is_in():
    with contextlib.suppress(Refused):
        main = _load()
        return f'{store.shown(main["main"])} is still let in here.' if main and (main['key'] or main['code']) else f'As far as the folder at {store.home()} says, nobody is let in here now.'
    return f'As far as the folder at {store.home()} says, nobody can come in here now.'  # A main.json that is open to others is not read.


def _save(main):
    try:
        if main:
            return changes.write(_path(), json.dumps(main))
        with contextlib.suppress(FileNotFoundError):
            changes.clear(_path())
        names = ['main.json.bld-new']
        with contextlib.suppress(FileNotFoundError, PermissionError):  # A folder can let through and still not be listed.
            names = os.listdir(store.home())
        for name in names:  # A failed write can leave the code or the key too.
            left = os.path.join(store.home(), name)
            if re.fullmatch(r'main\.json\.bld-new(-[0-9a-f]{16})?', name) and os.path.isfile(left) and not os.path.islink(left):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(left)
        store.out = not store.force(_path(), gone=True)  # For `main.word` too, which went before.
        shutil.rmtree(os.path.join(store.home(), 'seals'), ignore_errors=True)
    except OSError:
        raise Refused('storage', f'bld cannot write in {store.home()}. {_who_is_in()} Correct that, then run this again.') from None


def expect(main):
    """A join begins: like `forget`, and nobody can come in yet. The last step is `permit` with the code, and a `forget` or another join between the two makes it refuse."""
    return _shut(main)


def _settle(out=False):
    """What was let in a moment ago is stored by now, or never will be: its check before the commit finds the key or the yes gone.
    And what main sent before counts no more, unless an agent has it already. False when that could not be done."""
    if os.path.lexists(os.path.join(store.home(), 'notebook.sqlite3')):  # A link to nothing too: what was sent before waits where it leads.
        try:
            with store.notebook() as db, store.write(db):
                _take_back(db)
                if out:  # Not on a no: main keeps its key then, and what still hangs could come in after the next yes. Once out, its key is gone, and `still` refuses all of it.
                    db.execute(VOID)
                    db.execute('DELETE FROM void')
        except sqlite3.Error as error:  # Somebody else holds the notebook, or it is damaged. Nothing of main's is being stored.
            store.note_error('leave', error)
            return False
        except Refused as error:
            raise Refused(error.code, f'{_who_is_in()} But what was sent before may still arrive. Correct this, then run it again: {error}') from None
    return True


def _take_back(db):
    db.execute(FROM_MAIN)
    unread = "state IN ('waiting', 'woken') AND "
    asked = [row['item'] for row in db.execute(f"SELECT item FROM messages WHERE {unread} sender = 'owner_answer' AND item IN "
                                               '(SELECT item FROM answers JOIN from_main USING (key))').fetchall()]
    for item in asked:  # The question is open again, or its lane would wait for ever.
        db.execute(f'DELETE FROM messages WHERE {unread} item = ?', (item,))
        db.execute('DELETE FROM answers WHERE item = ?', (item,))
        db.execute("UPDATE items SET state = 'open', closed = NULL WHERE id = ? AND state = 'answered'", (item,))
    db.execute(f"UPDATE messages SET state = 'expired', reason = 'taken_back' WHERE {unread} repeat_key IN (SELECT 'owner:' || key FROM from_main)")
    # To the hook that waits it looks like one that came too late, so the dialog stays with its own terminal.
    db.execute('UPDATE answers SET created = 0 WHERE used IS NULL AND key IN (SELECT key FROM from_main) '
               "AND item IN (SELECT id FROM items WHERE kind != 'ask' AND state = 'answered')")
    db.execute('DELETE FROM from_main')


def permit(until, main=None, code=None):
    """Until when `main` may answer, or None: it only looks. With `code` it may also come in from now on, for an hour. Without `main`: nobody may answer any more."""
    with _locked():
        found = _load()
        out = Refused('no_main', f'{main} is not let in: bld leave or another join came between, or its hour is over. To let it in, run on {main}: bld computers add NAME, with the name of this computer.')
        if main is not None and (not found or found['main'] != main):
            raise out
        try:
            if found and main is not None:
                found.update(codex=True, gemini=True)
            _save(found and {**found, 'until': until, **({'code': code, 'ends': time.time() + CODE_LIFE} if code else {})})
        except Refused:  # A `forget` needs no lock, and may have taken the half-written file away.
            if main is None or _load():
                raise
        if not _load():
            _save(None)
            if main is not None:
                raise out
    return main is not None or _settle()


def forget():
    """Main is out. False when the notebook was busy or damaged, so that what it sent before may still arrive."""
    return _shut(None)


def _shut(coming):
    word, seals, store.out = secrets.token_hex(16), os.path.join(store.home(), 'seals'), True
    try:  # First and without the lock: from here on the entry from before counts no more.
        with contextlib.suppress(FileNotFoundError):
            changes.clear(_word())
        if coming:
            with open(os.open(_word(), os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'w', encoding='utf-8') as file:
                file.write(word)
    except OSError:
        now = _who_is_in()
        store.out = 'is still let in' not in now  # The word can be gone already.
        raise Refused('storage', f'bld cannot write in {store.home()}. {now} Correct that, then run this again.') from None
    with _locked() if coming else contextlib.nullcontext():  # Leaving never waits for a request that hangs.
        _save(None)
        end = time.monotonic() + 1
        while os.path.lexists(seals) and time.monotonic() < end:  # Another leave clears them too, or a last request still wrote one.
            time.sleep(0.05)
            shutil.rmtree(seals, ignore_errors=True)
        stay = os.path.lexists(seals)
        if coming and not stay:
            _save({'main': coming, 'word': word, 'code': None, 'ends': time.time() + CODE_LIFE, 'key': None, 'until': None, 'since': None})
    done = _settle(out=True)
    if stay:  # The next one would get in, and then nothing that it sends.
        busy = '' if done or coming else ' What was sent before may still reach a lane, because the notebook is busy or damaged.'  # A join says that itself.
        raise Refused('storage', f'{_who_is_in()}{busy} But bld cannot clear {seals}, so the next one could send nothing. Remove that folder yourself, then run this again.')
    return done


def surely_nobody():
    """For `bld check`, when `state` names nobody: whether both files can be read and say so themselves. A file that is mended or put back could let its computer in again."""
    try:
        with open(_path(), encoding='utf-8', opener=store.no_wait) as file, open(_word(), encoding='utf-8', opener=store.no_wait) as other:
            main, word = json.load(file), other.read()
        return len(word) == 32 and (main['word'] != word or not main['since'] and main['ends'] <= time.time())
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return False


def state():
    main = _load()
    return main and {'main': main['main'], 'since': main['since'], 'joined': bool(main['since']), 'in': bool(main['key'] or main['code']), 'until': main['until']}


# One request

def _opened(main, data):
    """The request, and whether it is sealed with the code and not with the key."""
    for coded, secret in (False, main and main['key'] and bytes.fromhex(main['key'])), (True, main and not main['since'] and main['code']):
        if secret:
            try:
                return seal.opened(secret, data), coded
            except Refused as error:
                if error is not seal.FORBIDDEN:
                    raise
    raise seal.FORBIDDEN


def _admit(data):
    """Everything up to the work: (request, the main that asks, whether it may answer, the answer if there is nothing left to do)."""
    if not os.path.lexists(_path()):  # Before the lock, whose file would be left where nobody is let in.
        raise seal.FORBIDDEN
    with _locked():
        main = _load()
        try:
            asked, coded = _opened(main, data)
            do, args = asked['do'], asked['args']
            if coded != (do == 'join') or not any(
                    len(shape) == len(args) and all(re.fullmatch(one, given) for one, given in zip(shape, args)) for shape in TABLE.get(do, ())):
                raise seal.MALFORMED
            if do in ONCE:
                seal.once(data[:seal.LINE - 1].decode())
            if do == 'join':
                return asked, None, False, _join(main, asked['text'], data[seal.LINE:])
            if do == 'bye':
                if _load():  # Else the word is that of a join that has just begun.
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(_word())
                _save(None)
                return asked, None, False, {'bye': _settle(out=True) and not store.unsure}  # What it sent before counts no more either.
            if not main['since']:  # With the first use of the key its code is over.
                main = {**main, 'since': time.time(), 'code': None}
                _save(main)
            if not may(do, args):
                _trace(main['main'], asked, 'not_allowed')
                raise Refused('not_allowed', 'This computer has not said yes to answers from there. Run here: bld join')
            return asked, main, may('send', []), None
        finally:
            # `forget` needs no lock, so it may have run before the last write here. A read error is raised: it can pass, and then main is still in.
            if main and (open(_word(), encoding='utf-8', opener=store.no_wait).read() if os.path.lexists(_word()) else None) != main['word']:
                _save(None)


def _join(main, key, body):
    if not re.fullmatch('[0-9a-f]{64}', key):
        raise seal.MALFORMED
    if main['key'] not in (None, key):
        raise seal.FORBIDDEN
    _save({**main, 'key': key})
    return {'joined': seal.joined(main['code'], body)}


def _key(asked):
    """The window's own key of a `send` or `answer`, or `-`."""
    key = asked['args'][8] if asked['do'] == 'send' else None
    if asked['do'] == 'answer':
        with contextlib.suppress(ValueError, TypeError, KeyError, RecursionError):
            key = json.loads(asked['text'])['key']  # The seal already bounds what we read.
    return key if isinstance(key, str) and owner.KEY.fullmatch(key) else '-'


def _trace(main, asked, result):
    """Never any text. A key is written only in its own form, because this line outlives the request."""
    path = os.path.join(store.home(), 'far.log')
    try:
        if os.path.exists(path) and os.path.getsize(path) > LOG:
            os.replace(path, path + '.old')
        with open(os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'a', encoding='utf-8') as file:
            file.write(f'{store.stamp(time.time())} {store.shown(main)} {asked["do"]} {_key(asked)} {result}\n')
    except OSError as error:
        store.note_error('far.log', error)


def _entry(work, args, text):
    """What one of the window's own entries prints for this input."""
    before, sys.stdin = sys.stdin, io.TextIOWrapper(io.BytesIO(text.encode()))
    try:
        with contextlib.redirect_stdout(io.StringIO()) as said:
            work(args)
    finally:
        sys.stdin = before
    return json.loads(said.getvalue())


def _list(include_codex=False, include_gemini=False):
    """The lanes as the window reads them, and beside them the Ultimates: name and state only."""
    states, began = {}, time.monotonic()
    with store.notebook() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM lanes WHERE provider = 'ultimate' ORDER BY name").fetchall()]
        live = {row['id'] for row in rows if lanes.live(db, row['id'])}
        asking = [threading.Thread(target=lambda row=row: states.update({row['id']: lanes._ultimate_state(row)}), daemon=True) for row in rows if row['id'] in live]
        for one in asking:
            one.start()
        found = lanes.feed(db, 1, codex_lanes=include_codex, local=False, gemini_lanes=include_gemini)
        for lane in found['lanes']:
            lane.pop('repo', None)
            if lane['agent'] in lanes.READ_ONLY:
                for key in ('pid', 'socket', 'session', 'chat_file'):
                    lane.pop(key, None)
    for one in asking:  # Main waits two seconds for all of this, and one that hangs must not hide the others.
        one.join(max(0, began + 1 - time.monotonic()))
    return {**found, 'ultimates': [{'id': row['id'], 'name': lanes.label(row), 'state': states.get(row['id'], 'unknown') if row['id'] in live else 'offline'}
                                   for row in rows if row['id'] in live or row['seen'] > time.time() - store.KEEP]}


def _only_looks(said):
    """Without the owner's yes no card may look as if it took an answer."""
    for card in (*said.get('cards', ()), said):
        if card.get('delivery', 'terminal') != 'terminal':  # One that is, stays so with the owner's yes too.
            card.update(delivery='terminal', terminal_only='not_allowed')
    if 'in_terminal' in said:
        said['in_terminal'] += [heard.bare(one, 'not_allowed') for one in said['prompts']]
        said['prompts'] = []
        for card in said['permissions']:  # The owner agreed to looking, so what is asked stays.
            card['terminal_only'] = card['terminal_only'] or 'not_allowed'
            card.update({'held': False} if 'held' in card else {})
    return said


def _work(asked):
    do, args, text = asked['do'], asked['args'], asked['text']
    if do == 'hello':
        return {'v': 1, 'system': 'mac' if procs.MAC else 'linux', 'until': (state() or {}).get('until')}
    if do == 'list':
        return dict(_list(asked['codex'] and text in ('codex', 'codex gemini'),
                          asked['gemini'] and text == 'codex gemini'), gemini=asked['gemini'])
    if do == 'chat':
        with store.notebook() as db:
            return chat.read(db, text, asked['codex'], asked['gemini'])
    if do == 'terminal' and not caller.for_main:
        with store.notebook() as db:
            return terminal.cards(db, looks=True)
    said = _entry(owner.window if do in ('terminal', 'send') or args[0] == 'status' else questions.for_window, args, text)
    if do == 'cards':  # Before _only_looks, only a chat that has ended says terminal.
        for card in said.get('cards', ()):
            if card['delivery'] == 'terminal':
                card.pop('session_id', None)
    return said


def _never(asked, said):
    """Nothing is here under this key. Before main hears that, it is made true: what main sent under it until now is refused when it still comes.
    The note needs the notebook for itself, so a request in the middle of its write has ended by then."""
    if asked['do'] != 'look' or not (said.get('admission') == 'not_admitted' or asked['args'][0] == 'status' and said.get('id', '') is None):
        return said
    with store.notebook() as db, store.write(db):
        db.execute(VOID)
        db.execute('DELETE FROM void WHERE at < ?', (time.time() - 86400,))
        db.execute('INSERT INTO void VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET at = max(at, excluded.at)', (asked['args'][2], asked['at']))
    if store.unsure:  # After a power cut the late one could still get in.
        raise Refused('storage', 'The disk did not confirm the note.')
    return _work(asked)  # It can have been stored between the look and the note.


def _serve(data):
    asked, main, permitted, said = _admit(data)
    if said is not None:
        return said
    def still(db):
        now = _load()
        if not now or now['key'] != main['key'] or not may(asked['do'], asked['args']):
            raise Refused('not_allowed', 'This computer let that one out a moment ago. Nothing was stored.')
        if _key(asked) == '-':  # Without its key nobody could take it back.
            raise Refused('invalid_request', 'This request names no key. Nothing was stored.')
        db.execute(VOID)
        if abs(time.time() - asked['at']) > seal.LIFE or db.execute('SELECT 1 FROM void WHERE key = ? AND at >= ?', (_key(asked), asked['at'])).fetchone():
            raise Refused('too_late', 'This request came too late. Nothing was stored.')
        db.execute(FROM_MAIN)
        db.execute("DELETE FROM from_main WHERE created < ? AND key NOT IN (SELECT key FROM answers) AND 'owner:' || key NOT IN (SELECT repeat_key FROM messages WHERE repeat_key IS NOT NULL)", (time.time() - store.KEEP,))
        db.execute('INSERT OR IGNORE INTO from_main VALUES (?, ?)', (_key(asked), time.time()))

    caller.for_main, store.before_commit = permitted, still if asked['do'] in ('send', 'answer') else None
    try:
        asked['codex'] = main.get('codex') is True
        asked['gemini'] = main.get('gemini') is True
        said = _never(asked, _work(asked))
    finally:
        caller.for_main, store.before_commit = False, None
    if asked['do'] in ('send', 'answer'):
        _trace(main['main'], asked, said.get('code') or said.get('error') or said.get('result') or 'unknown')
    elif (_load() or {}).get('key') != main['key']:  # Let out while this was at work: it reads nothing more.
        raise seal.FORBIDDEN
    return said if permitted else _only_looks(said)


def command_far(arguments):
    """The answer is a line `bld1`, because a shell's start file may print something before it, and one JSON object: `said` or `refused`."""
    if arguments or sys.stdin.isatty():
        raise Refused('usage', 'Another computer runs `bld far` over ssh. There is nothing to do with it by hand. To let one in: bld join')
    try:
        reply = {'said': _serve(sys.stdin.buffer.read(seal.LINE + seal.LONGEST + 1))}
    except Refused as error:
        reply = {'refused': error.code, **({'now': int(time.time())} if error.code == 'clock' else {})}
    except Exception as error:
        store.note_error('far', error)
        reply = {'refused': 'unavailable'}
    print('bld1\n' + json.dumps(reply))
    return 0
