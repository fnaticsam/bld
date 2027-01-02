"""Pairing a phone: a code from the computer's own terminal, traded once for a secret that only the phone keeps."""
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time

from bldlib import caller, procs, store
from bldlib.procs import MAC

CODE_LIFE = 300
TRIES = 5
UNUSED = 30 * 24 * 3600  # A device that was not used for so long must pair again.
LIVE = 'coalesce(used, paired) >= ?'
ROUNDS = 4_000_000  # about half a second: eight digits must not be found from the notebook while the code lives
SUDO = '/usr/bin/sudo'
AGENT = re.compile(r'(.*/)?(claude|codex|ultimate)([.-][^/]*)?|.*/claude/versions/.*|.*/claude-code/.*'
                   r'|(.*/)?(gemini|gemini-cli|cursor-agent|agent|copilot|opencode|aider|amp|droid|kiro-cli|pi|qwen|cline|goose|vibe|auggie|crush|kilo)(\.[cm]?js)?'
                   r'|(.*/)?(@google/gemini-cli|@qwen-code/qwen-code)/dist/index\.js'
                   r'|(.*/)?(@github/copilot|cursor-agent(/versions/[^/]+)?)/index\.js'
                   r'|(.*/)?pi-coding-agent/dist/(bundle/)?cli\.js'
                   r'|(.*/)?(server/main|bin/ultimate)\.ts')


def command_phone(arguments):
    verb, *rest = arguments or ['']
    try:
        if verb == 'add' and len(rest) < 2:
            add(*rest)
        elif verb == 'list' and not rest:
            show()
        elif verb == 'list' and rest == ['--json']:
            print(store.as_json(paired()))
        elif verb == 'remove' and len(rest) == 1:
            remove(rest[0])
        elif verb in ('pair', 'verify') and not rest:
            print(store.as_json(answer(verb, sys.stdin.read(4096))))
        else:
            raise store.Refused('usage', 'Run: bld phone add [NAME] | list [--json] | remove NAME')
    except store.Refused as refused:
        print(f'bld: {refused}', file=sys.stderr)
        return 2
    except sqlite3.Error:
        if verb not in ('list', 'remove') or rest == ['--json']:  # The window reads those, and a person this.
            raise
        from bldlib import setup
        fault = setup._notebook_fault() or 'The notebook is busy. Wait a minute.'
        print(f'bld: The notebook says which devices are paired, and bld cannot use it now, so no device was taken out. {fault}\nThen run: bld phone list\n'
              'To shut a device out before that, remove it in Tailscale.', file=sys.stderr)
        return 2


def _is_agent(arguments):
    runs_a_script = re.fullmatch(r'(.*/)?(node|nodejs|bun)', arguments[0])
    return any(AGENT.fullmatch(one) for one in (arguments if runs_a_script else arguments[:1]))


def _runs_agent(pid):
    """The same by the file that runs, whatever the process calls itself. This needs no notebook, so one that is damaged or gone hides no such agent.
    Its own path tells, not where a command `claude` leads: that can be a tool manager, which also starts the owner's shell. A file that cannot be read is no agent."""
    return _is_agent([(procs.program(pid) or '').replace(' (deleted)', '')])  # An update takes the old file away.


def _typed_by_a_person():
    if not procs.at_a_terminal():
        return False
    try:
        above = procs.above()
        return not any(map(_is_agent, above.values())) and not any(map(_runs_agent, above))
    except (OSError, ValueError):  # What cannot be found out is a no.
        return False


def _sudo(*options, **streams):
    return subprocess.run([SUDO, *options], cwd='/', env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C'}, **streams).returncode == 0


QUIET = {name: subprocess.DEVNULL for name in ('stdin', 'stdout', 'stderr')}


def _no_password():
    """Why this computer cannot ask for a password, or None when it does."""
    if not os.access(SUDO, os.X_OK):
        return f'{SUDO} is missing here.'
    # Rules can free one command or the check itself from the password, so both are tried.
    if _sudo('-k', '-n', '/usr/bin/true', **QUIET) or _sudo('-k', '-n', '-v', **QUIET):
        return 'sudo asks for no password here, so an agent could do this too.'


def _prove_owner(what='A phone is paired', command='bld phone add'):
    """Go on only after the computer's password: without it nobody can say yes here, also no agent that opens a terminal of its own. Only sudo asks for it and sees it."""
    why = _no_password()
    if why:
        raise store.Refused('no_password', f"{why} {what} only after this computer's own password. Give your user a password for sudo, "
                                           f'or log in as a user who has one, then run: {command}')
    try:
        with store.no_echo():
            print("The system now asks for this computer's password. bld never sees it.", flush=True)
            store.forget_keys()
            proved = _sudo('-k', '-v')  # In one call: another terminal's login in between must not count.
    except KeyboardInterrupt as stop:
        proved, why = False, stop
    finally:
        _sudo('-k', **QUIET)
    if not proved:
        raise store.Refused('no_password', f'The password was not confirmed, so nothing was changed. To try again, run: {command}') from why or None  # For setup a Ctrl-C is a no.


def _slow_hash(code, salt):
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', code.encode(), bytes.fromhex(salt), ROUNDS).hex()


def _new_code(name):
    """Makes the one code that works now, and returns it with its hash. A code from before ends."""
    code = f'{secrets.randbelow(10 ** 8):08d}'
    hashed = _slow_hash(code, secrets.token_hex(16))
    with store.notebook() as db, store.write(db):
        db.execute('REPLACE INTO pairing (one, name, code_hash, expires, tries) VALUES (1, ?, ?, ?, 0)',
                   (name, hashed, time.time() + CODE_LIFE))
    print(f'Open BLD on the device and type this code: {code[:4]} {code[4:]}\nIt works once, for five minutes.')
    return hashed


TAKE_OUT = 'To take one out, run: bld setup. On its page, take the tick away where you chose your phone. With --terminal, write only the numbers of the devices that stay, or - for none.'
_shown = {}  # The last code that this process printed: its hash, for whom, and since when.


def pair_code(name, wanted=lambda: True):
    """For setup, which knows its owner: the password, then a code in this terminal for a device that the window knows already.
    `wanted` is asked after the password: the page can have taken it back meanwhile."""
    from bldlib import setup
    setup.insist_for_code()
    name, number = re.sub('[^A-Za-z0-9._-]+', '-', name).strip('-')[:36] or 'phone', 1
    taken = {row['name'] for row in _live()}
    plain = name
    while name in taken:
        number += 1
        name = f'{plain}-{number}'
    print(f'\nPairing {name}. Did you not just click this? Press Ctrl-C.')
    _prove_owner(f'{name} is paired')
    if not wanted():
        print('It was taken back on the page, so there is no code.', flush=True)
        return
    since = time.time()
    _shown.update(code=_new_code(name), name=name, since=since)


def waiting():
    """What became of the code from `pair_code`: 'none' before it, 'shown', 'paired', or 'over' when it takes no more."""
    if not _shown:
        return 'none'
    with store.notebook() as db:
        if db.execute('SELECT 1 FROM devices WHERE name = ? AND paired >= ?', (_shown['name'], _shown['since'])).fetchone():
            return 'paired'
        return 'shown' if db.execute('SELECT 1 FROM pairing WHERE code_hash = ? AND expires > ? AND tries < ?',
                                     (_shown['code'], time.time(), TRIES)).fetchone() else 'over'


def _hash(*parts):
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()


def add(name='phone'):
    from bldlib import changes, setup  # Here, because setup needs this part too.
    setup._only_owner('bld phone add')
    if not 0 < len(name) <= 40 or name != name.strip() or store.shown(name) != name or '\n' in name or '\t' in name:
        raise store.Refused('bad_name', 'Give the phone a short plain name, like: bld phone add my-phone')
    with store.notebook() as db:
        if db.execute(f'SELECT 1 FROM devices WHERE name = ? AND {LIVE}', (name, time.time() - UNUSED)).fetchone():
            raise store.Refused('name_taken', f'"{name}" is paired already. Give this one another name: bld phone add NAME. '
                                              f'Or remove the old one first: bld phone remove "{name}"')
    store.stopped = 'Nothing was changed.'
    if not os.path.exists(os.path.join(store.home(), 'settings.json')):  # A first setup can be at work.
        with changes.alone():
            if not MAC:
                setup._settings()
    with contextlib.ExitStack() as held:
        _add(name, held)


def _add(name, held):
    from bldlib import changes, setup  # Here, because setup needs this part too.
    new = setup.allow_phone(lambda: _prove_owner(command='bld phone add' if MAC else 'bld phone add. Or choose the phone in: bld setup'), held)
    unknown = ('If the phone shows "403" and no place for the code, bld does not know it yet. ' if MAC else 'No device was added. ') + (
        'If you chose it before, run: bld service start')
    if not MAC:  # There the window knows a device by its address in Tailscale alone.
        print('Open bld on the phone. It needs no code.' if new else unknown)
        return
    if not new:
        held.enter_context(changes.alone())
        setup.insist_for_code()
        _prove_owner()
    _new_code(name)
    if not new:
        print(unknown)


def _live():
    with store.notebook() as db:
        return db.execute(f'SELECT * FROM devices WHERE {LIVE} ORDER BY paired', (time.time() - UNUSED,)).fetchall()


def paired():
    """The devices that still get in, for the window: it sends notifications to no other. The time tells a new pairing from an old one of the same name."""
    if not os.path.exists(os.path.join(store.home(), 'notebook.sqlite3')):  # An empty list would say that every phone was taken out.
        raise store.Refused('no_notebook', f'There is no notebook in {store.home()}. Look with: bld check')
    return [{'name': row['name'], 'paired': row['paired']} for row in _live()]


def show():
    rows = _live()
    for row in rows:
        paired, used = (time.strftime('%Y-%m-%d %H:%M', time.localtime(when)) for when in (row['paired'], row['used'] or row['paired']))
        print(f'{row["name"]}  paired {paired}, last used {used}')
    if not rows:
        print('No device is paired. Run: bld phone add' if MAC else
              'On Linux a device needs no pairing: the window lets in the devices that you chose in setup. To let in another, run: bld phone add\n' + TAKE_OUT)


def remove(name):
    with store.notebook() as db, store.write(db):
        if not db.execute('DELETE FROM devices WHERE name = ?', (name,)).rowcount:
            raise store.Refused('no_device', f'No device is called "{store.shown(name)}". See their names with: bld phone list' if MAC else
                                f'Nothing was taken out: on Linux no device is paired, and the window lets in the ones that you chose in setup. {TAKE_OUT}')
    print(f'"{name}" is out within half a minute.')


def answer(verb, body):
    """What the window's server asks. A secret and a code come on standard input, never as an argument others can see."""
    if not caller.allowed():
        raise store.Refused('forbidden', "Only bld's own window may ask this. Start it with: bld setup")
    try:
        asked = json.loads(body)
        address, given = asked['address'], asked['code' if verb == 'pair' else 'secret']
        if not isinstance(given, str) or not re.fullmatch(r'https://[a-z0-9.-]+(:[0-9]+)?', address):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise store.Refused('invalid', 'The window asked in a form this bld does not know. Update both, then run: bld check') from None
    return pair(given, address) if verb == 'pair' else {'name': allowed(given, address)}


def take_back():
    """The code from `pair_code` ends. One that another command made since has another hash and stays."""
    if _shown:
        with store.notebook() as db, store.write(db):
            ended = db.execute('DELETE FROM pairing WHERE code_hash = ?', (_shown['code'],)).rowcount
        _shown.clear()
        print('That code was taken back on the page. It works no more.\n' * ended, end='', flush=True)


def pair(code, address):
    """The secret for this one address, or how many tries the code has left. No tries left means: ask for a new code."""
    with store.notebook() as db:
        # Every guess takes its try before the slow work and outside of it, so guesses side by side get five in all and lock nothing.
        with store.write(db):
            db.execute('UPDATE pairing SET tries = tries + 1')
            found = db.execute('SELECT * FROM pairing WHERE expires > ? AND tries <= ?', (time.time(), TRIES)).fetchone()
        if not found:
            return {'left': 0}
        os.nice(10)
        hashed = _slow_hash(re.sub(r'[\s-]', '', code), found['code_hash'].partition(':')[0])
        if not hmac.compare_digest(hashed, found['code_hash']):
            return {'left': TRIES - found['tries']}
        secret = secrets.token_urlsafe(32)
        with store.write(db):
            if not db.execute('DELETE FROM pairing WHERE code_hash = ? AND expires > ?', (hashed, time.time())).rowcount:
                return {'left': 0}
            db.execute(f'DELETE FROM devices WHERE NOT {LIVE}', (time.time() - UNUSED,))
            db.execute('INSERT INTO devices (id, name, secret_hash, paired) VALUES (?, ?, ?, ?)',
                       (store.new_id(), found['name'], _hash(address, secret), time.time()))
        return {'secret': secret}


def allowed(secret, address):
    """The name of the paired device that holds this secret for this address, or None. One that was not used for too long is refused
    and stays in the notebook until the next pairing: a wrong clock must not cost every device."""
    given, now = _hash(address, secret), time.time()
    with store.notebook() as db:
        found = [row for row in db.execute(f'SELECT * FROM devices WHERE {LIVE}', (now - UNUSED,)).fetchall() if hmac.compare_digest(row['secret_hash'], given)]
        if not found:
            return None
        if abs(now - (found[0]['used'] or 0)) > 60:  # Also when a clock that was ahead left a time to come.
            with store.write(db):
                db.execute('UPDATE devices SET used = ? WHERE id = ?', (now, found[0]['id']))
        return found[0]['name']


def state():
    with store.notebook() as db:
        count = db.execute(f'SELECT count(*) FROM devices WHERE {LIVE}', (time.time() - UNUSED,)).fetchone()[0]
    if count:
        return {'part': 'phone', 'state': 'working', 'text': f'{count} paired', 'fix': None}
    return {'part': 'phone', 'state': 'off', 'text': 'No device is paired', 'fix': 'bld phone add'}
