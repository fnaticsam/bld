"""Messages for Ultimate lanes. One lane for each chosen project: its lead agent, @ultimate.

Ultimate's add-on starts bld directly, so the parent process tells which project speaks. That is looser than the check
on the owner's words, so nothing here may ever store or answer for the owner.
"""
import glob
import hashlib
import http.client
import json
import os
import pwd
import re
import subprocess
import sys
import time

from bldlib import caller, labels, lanes, messages, procs, store

# What these load runs inside Ultimate and would pass for it. People set many other NODE_ names for themselves, and those load nothing.
LOADERS = re.compile('NODE_OPTIONS|NODE_COMPILE_CACHE|(OPENSSL|LD|DYLD)_.*')
SHELL = 'Only Ultimate itself can run this. To write to another lane, @ultimate uses its tool lane_message.'


def _json(path):
    try:
        with open(path, encoding='utf-8') as file:
            found = json.load(file)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _homes():
    """The data folders in the account's own ~/.ultimate. HOME and Ultimate's variables are the caller's to choose, so they do not count."""
    account = pwd.getpwuid(os.getuid()).pw_dir
    return sorted({os.path.realpath(one) for one in glob.glob(os.path.join(glob.escape(account), '.ultimate/projects/*'))})


def _place(home):
    """The project that runs on this data folder, or None."""
    launcher, core = _json(os.path.join(home, 'ultimate.lock')), _json(os.path.join(home, 'storage.lock'))
    # Both files outlive a crash. A core whose parent is its launcher is a running one, not a reused number.
    if not launcher.get('port') or not core.get('pid') or procs.parent(core['pid']) != launcher.get('pid'):
        return None
    project = _json(os.path.join(home, 'project.json'))
    folder = os.path.realpath(launcher.get('project') or project.get('root') or home)
    return {'folder': folder, 'name': project.get('name') or os.path.basename(folder), 'port': launcher['port'], 'pid': core['pid']}


def places():
    """The running Ultimate projects, lanes or not. `pid` is the process that agents and add-ons run in."""
    return [place for place in map(_place, _homes()) if place]


def holds(pid):
    """Whether this process still has its project's data. In a restart the old core lives on for a moment without it."""
    home = procs.variable(pid, 'ULTIMATE_HOME')
    return bool(home) and _json(os.path.join(home, 'storage.lock')).get('pid') == pid


def chosen(folder):
    """Whether the person made this project a lane. `bld setup` writes the list."""
    listed = _json(os.path.join(store.home(), 'settings.json')).get('ultimate') or []
    return os.path.realpath(folder) in [os.path.realpath(one) for one in listed]


def distrusted(folder):
    """Whether the person told Ultimate not to trust this project. For a linked worktree the main checkout decides."""
    root = os.path.realpath(folder)
    if os.path.isfile(os.path.join(root, '.git')):
        common = subprocess.run(['git', '-C', root, 'rev-parse', '--git-common-dir'], stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout.strip()
        if os.path.basename(common) == '.git':
            root = os.path.dirname(os.path.realpath(os.path.join(root, common)))
    return _json(os.path.join(pwd.getpwuid(os.getuid()).pw_dir, '.ultimate/trust.json')).get(root) is False


def loader(pid):
    """The variable this process was started with that can load other code into it, or None."""
    return next((name for name, _, value in (one.partition('=') for one in procs.environment(pid) or ()) if LOADERS.fullmatch(name) and value), None)


def _code(pid, entry):
    """The folder of the Ultimate whose `entry` this process runs with Node, or None."""
    if os.path.basename(caller._program(pid)) not in ('node', 'nodejs'):
        return None
    if procs.environment(pid) is None:
        return None
    name = loader(pid)
    if name:
        raise store.Refused('loads_code', f'This Pi Durable agent was started with {name}, which can load other code into it. Start it without {name}.')
    given = next((one for one in procs.arguments(pid)[1:] if not caller.HARMLESS.fullmatch(one)), '')
    path = os.path.realpath(os.path.join(procs.folder(pid), given))
    return path[:-len(entry) - 1] if path.endswith('/' + entry) else None


def _claimed(folder, home):
    """Whether this data folder is not one of the account's own, and one of those has the project. Of two own ones the first live one keeps the lane."""
    known = _homes()
    return home not in known and folder in [os.path.realpath(_json(os.path.join(one, 'project.json')).get('root') or one) for one in known]


def _caller():
    """The project whose add-on runs this. An agent's shell can be a child of Ultimate too, but it runs in a session of its own.

    The limit: a program of the same user that writes into the real ~/.ultimate, or that imitates Ultimate for a project which
    has no data there, can still speak as that project. It can also open a debugger in a running Ultimate. There it speaks only
    as that lane, never as the owner. The same goes for an add-on inside a trusted project: who may write into the project's
    .ultimate/extensions may speak as its lane, never as the owner.
    """
    core = os.getppid()
    try:
        code = _code(core, caller.SERVER) if procs.session(core) == os.getsid(0) else None
        if code and code == _code(procs.parent(core), caller.LAUNCHER):
            home = os.path.realpath(procs.variable(core, 'ULTIMATE_HOME'))
            place = _place(home)
            if place and place['pid'] == core == os.getppid():
                if _claimed(place['folder'], home):
                    raise store.Refused('other_data', 'This project has another data folder in ~/.ultimate. Close this agent, and start it without ULTIMATE_HOME.')
                return place
    except (OSError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    raise store.Refused('use_lane_message', SHELL)


def _session(place):
    return 'ultimate-' + hashlib.sha256(os.fsencode(place['folder'])).hexdigest()[:16]


def _lane(db, place):
    return lanes.register(db, 'ultimate', _session(place), place['pid'], place['folder'], port=place['port'])


def _ask(port, action):
    """What the add-on answers: idle, busy or paused. None when nothing answers there."""
    line = http.client.HTTPConnection('127.0.0.1', port, timeout=30 if action == 'collect' else 2)
    try:
        line.request('POST', f'/api/extensions/bld/actions/{action}', '{"args":null}',
                     {'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json'})
        answer = line.getresponse()
        found = json.loads(answer.read(1024))
        said = found.get('result') if answer.status == 200 and isinstance(found, dict) else None
        return next((one for one in ('idle', 'busy', 'paused') if one == said), None)  # Another program can have the port.
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        return None
    finally:
        line.close()


def state(port):
    """'idle', 'busy' or 'paused', or None when the add-on does not answer."""
    return _ask(port, 'state')


def wake(db, message_id):
    """Have Ultimate look for its messages. The call carries no text: the add-on asks bld for it."""
    row = db.execute('SELECT * FROM messages WHERE id = ?', (message_id,)).fetchone()
    lane = db.execute('SELECT * FROM lanes WHERE id = ?', (row['to_lane'],)).fetchone()
    if not lanes.live(db, lane['id']):
        return {'state': row['state'], 'reason': 'lane_closed'}
    seen = _ask(lane['port'], 'collect')
    now = db.execute('SELECT state FROM messages WHERE id = ?', (message_id,)).fetchone()['state']
    return {'state': now, 'reason': 'not_listening' if seen is None else 'paused' if seen == 'paused' else None}


def command_collect(arguments):
    """Every message that Ultimate has not shown yet. Nothing is claimed: a repeat does no harm, Ultimate knows the id."""
    place = _caller()
    if not chosen(place['folder']):
        print('{"messages":[]}')
        return
    with store.notebook() as db:
        lane = _lane(db, place)
        print(store.as_json({'messages': [_shown(db, row) for row in messages._unread(db, lane, _session(place))]}))


def _shown(db, row):
    lane = row['source_lane'] if row['sender'] == 'forwarded' else row['from_lane']
    entry = {'id': row['id'], 'from': messages._title(db, lane) if lane else None, 'sender': row['sender'], 'text': labels.visible(messages.current(db, row)['text']),
             'note': row['note'] and labels.visible(row['note']), 'writer': row['source_writer']}
    return {'entry': entry, 'text': messages.finished(db, row)}


def command_taken(arguments):
    """`taken ID`: queued in Ultimate. `taken ID read`: @ultimate has it. `taken ID removed`: taken out of the queue there."""
    message_id, to = arguments[0], (arguments[1:] or ['woken'])[0]
    changes = {
        'woken': "state = 'woken', woken = :now WHERE state = 'waiting'",
        'read': "state = 'read', reason = NULL, woken = COALESCE(woken, :now), read = :now WHERE state IN ('waiting', 'woken')",
        'removed': "state = 'refused', reason = 'removed_in_ultimate' WHERE state IN ('waiting', 'woken')",
    }
    place = _caller()
    with store.notebook() as db, store.write(db):
        db.execute(f"UPDATE messages SET route = 'ultimate', {changes[to]} AND id = :id "
                   'AND to_lane = (SELECT lane FROM sessions WHERE id = :session AND pid = :pid AND started = :started)',
                   {'now': time.time(), 'id': message_id, 'session': _session(place), 'pid': place['pid'], 'started': procs.born(place['pid'])})


def command_lane_message(arguments):
    """The tool lane_message. All of it comes on standard input, as JSON, so no list of processes shows a text."""
    place = _caller()
    if not chosen(place['folder']):
        raise store.Refused('no_lane', 'This project is not a lane. Add it with: bld setup')
    asked = json.load(sys.stdin)
    with store.notebook() as db:
        lane, session = _lane(db, place), _session(place)
        with store.write(db):
            to, first = asked['to'], asked.get('reply_to')
            row = db.execute('SELECT * FROM messages WHERE id = ? AND to_lane = ?', (first, lane)).fetchone()
            if row and row['sender'] != 'lane':
                raise store.Refused('from_owner', 'That message is from the owner, who reads your answer in this chat. Write it here.')
            if row and to in (row['from_lane'], messages.sender_name(db, row), messages._title(db, row['from_lane'])):
                to = row['from_lane']  # Two lanes can have one name. An answer goes to the one that wrote.
            else:
                to = lanes.find(db, to, message=True)['id']
            saved = messages.save(db, 'lane', asked['text'], to, type='result' if first else 'note', reply_to=first,
                                  from_lane=lane, from_session=session, repeat_key=f"{session}:{asked['key']}")
        messages._sent(db, saved)
