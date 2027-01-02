"""Lanes: which agents run here, who is calling, and starting one that outlives its terminal.

A named lane has a lasting id made of computer, folder and name, so a message can wait for its next session.
An unnamed lane is one session only.
"""
import contextlib
import ctypes
import errno
import functools
import hashlib
import importlib.util
import json
import os
import pwd
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time

from bldlib import codex, procs, store

READ_ONLY = ('codex', 'gemini')
AGENTS = ('claude', 'ultimate', *READ_ONLY)
NAME = re.compile(r'\w[\w.-]{0,39}')
SESSION = re.compile('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}')
FEED_STATES = {'busy': 'working', 'working': 'working', 'asking': 'waiting', 'waiting': 'waiting', 'blocked': 'waiting',
               'idle': 'idle', 'shell': 'idle'}
# How Claude Code notes who started it: Ultimate, the SDK or `claude -p`. A terminal is 'cli', and an editor or the desktop app has a name of its own.
PROGRAMS = re.compile('pi-agent|sdk-.*')
PLACES = '~/.local/bin', '/opt/homebrew/bin', '/usr/local/bin'


# Who is who

def _id(*parts):
    return 'l-' + hashlib.sha256('\0'.join(parts).encode()).hexdigest()[:16]


def _host(db):
    """The name this computer had first. A Mac takes another one in another network, and lasting ids must not change."""
    first = db.execute('SELECT host FROM lanes ORDER BY created LIMIT 1').fetchone()
    return first['host'] if first else _host_now()


def _host_now():
    return re.sub('[^A-Za-z0-9.-]', '-', socket.gethostname()).lstrip('.-')[:63] or 'computer'


def _lasting_id(db, provider, folder, name):
    return _id('lane', _host(db), folder, '@ultimate' if provider == 'ultimate' else name)


def _session_lane_id(db, session_id):
    return _id('session', _host(db), session_id)


# Format 1 has one provider for terminal-only lanes. Its unused port distinguishes
# Gemini so older versions still deny messages, questions and MCP access.
def agent_of(row):
    return 'gemini' if row['provider'] == 'codex' and row['port'] == -1 else row['provider']


def _available(db, provider, name, lane_id, lasting=True):
    from bldlib import mcp
    if name.strip().casefold() in mcp.agents():
        raise store.Refused('taken', 'That name belongs to an MCP agent. Choose another name.')
    if re.fullmatch('l-[0-9a-fA-F]{16}', name) and not db.execute('SELECT 1 FROM lanes WHERE id = ? AND name = ?', (lane_id, name)).fetchone():
        raise store.Refused('bad_name', 'That name looks like a lane id. Choose another name.')
    others = db.execute("""SELECT * FROM lanes WHERE id = ? OR (? AND name = ?)""", (lane_id, lasting, name))
    for other in others:
        existing = agent_of(other)
        if existing == provider or (existing not in READ_ONLY and provider not in READ_ONLY):
            continue
        if other['id'] == lane_id or other['lasting'] or live(db, other['id']):
            raise store.Refused('taken', f'That name belongs to a {existing} lane. Choose another name.')


def _save_lane(db, lane_id, provider, name, folder, lasting, port=None):
    if provider == 'gemini':
        provider, port = 'codex', -1
    now = time.time()
    db.execute('''INSERT INTO lanes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE
                  SET provider = excluded.provider, name = excluded.name, seen = excluded.seen, port = coalesce(excluded.port, port)''',
               (lane_id, provider, _host(db), name, folder, os.path.basename(folder) or folder, lasting, port, now, now))


def _taken(db, lane_id, session_id, pid, started):
    """Whether another process holds this lane. A session that is over, or that this process left with /clear, ends here."""
    others = db.execute("SELECT * FROM sessions WHERE lane = ? AND id != ? AND state != 'ended'", (lane_id, session_id)).fetchall()
    held = False
    for other in others:
        if (other['pid'], other['started']) != (pid, started) and procs.alive(other['pid'], other['started']):
            held = True
        else:
            db.execute("UPDATE sessions SET state = 'ended', since = ? WHERE id = ?", (time.time(), other['id']))
    return held


def _holds(pid):
    from bldlib import ultimate
    return ultimate.holds(pid)


def _default_name(db, folder, session_lane=None):
    from bldlib import mcp
    reserved = mcp.agents()
    base = name = os.path.basename(folder)
    if session_lane and name.strip().casefold() not in reserved:
        return name or folder
    tag = '-claude' if session_lane else '-pi'
    number = 0
    while name.strip().casefold() in reserved or any(row['id'] != session_lane and (row['lasting'] or live(db, row['id'])) for row in
              db.execute("SELECT id, lasting FROM lanes WHERE name = ? AND (? OR provider != 'ultimate')", (name, number))):
        number += 1
        suffix = tag if number == 1 else f'{tag}-{number}'
        name = base[:40 - len(suffix)] + suffix
    return name


def register(db, provider, session_id, pid, folder, name=None, transcript=None, tmux=None, port=None):
    """Bind a session to its running process and to its lane, and return the lane's id."""
    if provider in READ_ONLY:
        raise store.Refused(provider, f'{provider.title()} cannot register for messages or questions.')
    started = procs.born(pid)
    if started is None:
        raise store.Refused('process_gone', 'That agent has already stopped. Start it again.')
    folder, now = os.path.realpath(folder), time.time()
    with contextlib.nullcontext() if db.in_transaction else store.write(db):
        codex.exclude(db, pid=pid)
        before = db.execute('SELECT * FROM sessions WHERE id = ?', (session_id,)).fetchone()
        if before and before['state'] != 'ended' and (before['pid'], before['started']) != (pid, started) \
                and procs.alive(before['pid'], before['started']) and (provider != 'ultimate' or _holds(before['pid'])):
            raise store.Refused('session_runs', 'That session already runs in another process. Close it there first.')
        lane = db.execute('SELECT * FROM lanes WHERE id = ?', (before['lane'],)).fetchone() if before else None
        if provider == 'ultimate':
            lane_id = _lasting_id(db, provider, folder, None)
            known = db.execute('SELECT name FROM lanes WHERE id = ?', (lane_id,)).fetchone()
            name, lasting = (known['name'] if known else name or _default_name(db, folder)), True
        elif name and NAME.fullmatch(name):
            lane_id, lasting = _lasting_id(db, provider, folder, name), True
        elif lane:
            lane_id, name, folder, lasting = lane['id'], lane['name'], lane['folder'], bool(lane['lasting'])
        else:
            lasting = False
        if lasting:
            _available(db, provider, name, lane_id)
        if not lasting or _taken(db, lane_id, session_id, pid, started):
            lane_id, lasting, tmux = _session_lane_id(db, session_id), False, None
            name = _default_name(db, folder, lane_id)
            _available(db, provider, name, lane_id, False)
            if _taken(db, lane_id, session_id, pid, started):
                raise store.Refused('lane_runs', 'Another session holds that lane. Close it first.')
        _save_lane(db, lane_id, provider, name, folder, lasting, port)
        if before and before['lane'] != lane_id:
            db.execute("UPDATE items SET lane = ?, revision = lower(hex(randomblob(32))) "
                       "WHERE session = ? AND kind = 'ask' AND state = 'open' AND (expires IS NULL OR expires > ?)",
                       (lane_id, session_id, now))
            # A yes counts only in the lane the owner saw, so the chat gets word to ask again in place of it.
            db.execute("UPDATE messages SET to_lane = ?, text = CASE WHEN sender = 'owner_answer' AND text GLOB 'Approved, *' THEN ? ELSE text END "
                       "WHERE to_session = ? AND state IN ('waiting', 'woken')", (lane_id, store.ELSEWHERE, session_id))
        db.execute("UPDATE sessions SET state = 'ended', since = ? WHERE pid = ? AND started = ? AND id != ? AND state != 'ended'",
                   (now, pid, started, session_id))
        if before and (before['pid'], before['started']) == (pid, started) and before['state'] != 'ended':
            db.execute('UPDATE sessions SET lane = ?, seen = ?, transcript = coalesce(?, transcript), tmux = coalesce(?, tmux) WHERE id = ?',
                       (lane_id, now, transcript, tmux, session_id))
        else:
            db.execute('''INSERT INTO sessions (id, lane, pid, started, state, since, seen, transcript, tmux)
                          VALUES (?, ?, ?, ?, 'idle', ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET lane = excluded.lane,
                          pid = excluded.pid, started = excluded.started, state = 'idle', since = excluded.since, seen = excluded.seen,
                          listener_pid = NULL, listener_started = NULL, transcript = coalesce(excluded.transcript, transcript),
                          tmux = excluded.tmux''', (session_id, lane_id, pid, started, now, now, transcript, tmux))
    return lane_id


def current(db, *, sending=False):
    """The live session the calling process belongs to. An agent's shell inside Ultimate is refused: only its tool may speak for that lane."""
    parents = procs.ancestors()
    sender = codex.exclude(db, parents, sending=sending)
    if sender:
        return sender
    for pid in parents:
        for row in db.execute("SELECT * FROM sessions WHERE pid = ? AND state != 'ended' ORDER BY since DESC", (pid,)).fetchall():
            if procs.alive(pid, row['started']):
                if os.environ.get('CLAUDE_CODE_SESSION_ID') not in (None, '', row['id']):
                    return None
                if db.execute('SELECT provider FROM lanes WHERE id = ?', (row['lane'],)).fetchone()['provider'] == 'ultimate':
                    raise store.Refused('use_lane_message', 'A Pi Durable agent writes to other lanes with the tool lane_message. '
                                        'Ask @ultimate to send it.')
                return row
    return None


def live(db, lane_id):
    for row in db.execute("""SELECT * FROM sessions WHERE lane = ? AND state != 'ended'
                             AND lane NOT IN (SELECT id FROM lanes WHERE provider = 'codex') ORDER BY seen DESC""", (lane_id,)).fetchall():
        if procs.alive(row['pid'], row['started']):
            return row
    return None


def find(db, name, *, message=False):
    explicit = message and re.fullmatch('id:l-[0-9a-f]{16}', name)
    exact = db.execute('SELECT * FROM lanes WHERE id = ?', (name[3:] if explicit else name,)).fetchone()
    if exact and (not message or explicit):
        return exact
    rows = [row for row in db.execute('SELECT * FROM lanes WHERE name = ? ORDER BY created', (name,)).fetchall()
            if not explicit and (row['lasting'] or live(db, row['id']))]
    if exact:
        others = [row for row in rows if row['id'] != name]
        if not others:
            return exact
        listed = '\n'.join(f'  id:{row["id"]}  {label(row)} in {store.shown(row["folder"])}' for row in [exact, *others])
        raise store.Refused('several_lanes', f'"{name}" names one lane and is the id of another. Choose a destination from this list:\n{listed}')
    if not rows:
        if message:
            from bldlib import mcp
            agent = mcp.agents().get(name.casefold())
            if agent:
                return mcp.recipient(agent)
        raise store.Refused('no_lane', f'There is no lane "{store.shown(name)}". See them all with: bld lanes')
    if len(rows) > 1:
        listed = '\n'.join(f'  {row["id"]}  {agent_of(row)} in {store.shown(row["folder"])}' for row in rows)
        raise store.Refused('several_lanes', f'Several lanes are called "{store.shown(name)}". Use the id of the one you mean:\n{listed}')
    return rows[0]


def label(row):
    return ' '.join(store.shown(row['name']).split())


# Hooks

class NoAccount(KeyError):
    """The system does not know this user now: a Mac that shuts down ends its account service before the agents."""


def _account():
    """The home folder of the account. HOME would be the caller's word for it."""
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except KeyError as error:
        raise NoAccount(*error.args) from None


def _setup(key):
    """What `bld setup` wrote down: `claude`, Claude Code's settings folder, and `claude_program`, the file that its command stands for."""
    try:
        with open(os.path.join(store.home(), 'settings.json'), encoding='utf-8', opener=store.no_wait) as file:
            return json.load(file).get(key)
    except FileNotFoundError:
        return None


def _installed():
    """Where Claude Code's own program files are: its installer's folder, and the installation that setup found."""
    places = [os.path.realpath(os.path.join(_account(), '.local/share/claude/versions')) + os.sep]
    program = _setup('claude_program') or shutil.which('claude', path=os.pathsep.join(one.replace('~', _account(), 1) for one in PLACES))
    if program:
        program = os.path.realpath(program)
        whole = re.match('.*/(@anthropic-ai|Caskroom/claude-code|claude/versions)/', program)  # An update changes the file, not this folder.
        places.append(whole[0] if whole else program)
    return places


def _is_claude(pid, places):
    """Judged by the file that runs. The name in the first argument is whatever the starter wrote there."""
    file = procs.program(pid) or ''
    return any(file == one or one.endswith(os.sep) and file.startswith(one) for one in places)


def _agent():
    """The process of the agent that called the hook: the nearest parent that is Claude Code."""
    places = _installed()
    for pid in procs.ancestors():
        if _is_claude(pid, places):
            return pid
    raise LookupError('no agent above this hook')


def _ours(event, provider):
    """A session of Claude Code in a terminal: not a helper inside one, and not a program that runs Claude Code."""
    return provider == 'claude' and not event.get('agent_id') and os.environ.get('CLAUDE_CODE_ENTRYPOINT', 'cli') == 'cli'


def _began_as(pid, written, started=None):
    """Whether a process has the start time in Claude Code's record: what `ps` says on a Mac, the second half of ours on Linux."""
    if started is None:
        started = procs.born(pid)
    return (started or '').rpartition('-')[2] == ' '.join(written.split())  # `ps` puts two spaces before a day of one digit.


def _record_file(pid):
    return os.path.join(_setup('claude') or os.path.join(_account(), '.claude'), 'sessions', f'{pid}.json')


def _record(pid, started=None):
    """What Claude Code wrote about this process of its own. No environment says where to look: an agent can start a process with any."""
    for again in (True, False):
        try:
            with open(_record_file(pid), encoding='utf-8') as file:
                found = json.load(file)
            if found['pid'] == pid and _began_as(pid, found['procStart'], started):
                return found
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        if again:
            time.sleep(0.05)  # It may have been half written.
    return {}


def _started_as(db, pid):
    """The Claude Code lane that `bld start` opened for this process. A name in the environment proves nothing: any agent can set one."""
    for one in [pid, *procs.ancestors(pid)]:
        row = db.execute('SELECT * FROM starts WHERE pid = ? AND started = ?', (one, procs.born(one))).fetchone()
        if row:
            return db.execute("SELECT * FROM lanes WHERE id = ? AND provider = 'claude'", (row['lane'],)).fetchone()
    return None


def on_start(event, provider):
    if not _ours(event, provider):
        return
    pid, session_id = _agent(), event['session_id']
    record = _record(pid)
    if not SESSION.fullmatch(session_id) or record.get('sessionId') != session_id:
        raise store.Refused('not_its_session', 'Claude Code does not say that this process runs that session.')
    if record.get('entrypoint') != 'cli':
        return
    with store.notebook() as db:
        lane = _started_as(db, pid)
        folder, name = (lane['folder'], lane['name']) if lane else (procs.folder(pid), None)
        register(db, provider, session_id, pid, folder, name, event.get('transcript_path'), _terminal(lane['id'], name) if lane else None)


def _turn(event, provider, state):
    if not _ours(event, provider):
        return
    pid = _agent()
    now, mine = time.time(), (event['session_id'], pid, procs.born(pid))
    change = '''UPDATE sessions SET since = CASE state WHEN ? THEN since ELSE ? END, state = ?, seen = ?
                WHERE id = ? AND pid = ? AND started = ? AND state != 'ended\''''
    with store.notebook() as db:
        with store.write(db):
            known = db.execute(change, (state, now, state, now, *mine)).rowcount
        if known:
            return
        row = db.execute('SELECT * FROM sessions WHERE id = ?', mine[:1]).fetchone()
        if row and row['state'] != 'ended' and procs.alive(row['pid'], row['started']):
            return  # the same session was resumed in a newer process, which holds the lane now
        on_start(event, provider)  # bld was added while this session was running
        with store.write(db):
            db.execute(change, (state, now, state, now, *mine))


def on_busy(event, provider):
    _turn(event, provider, 'busy')


def on_idle(event, provider):
    _turn(event, provider, 'idle')


def on_end(event, provider):
    if not _ours(event, provider):
        return
    try:
        pid = _agent()
    except NoAccount:
        return  # Nothing is lost: every look at the session sees that its process has ended.
    with store.notebook() as db, store.write(db):
        db.execute("UPDATE sessions SET state = 'ended', since = ? WHERE id = ? AND pid = ? AND started = ?",
                   (time.time(), event['session_id'], pid, procs.born(pid)))


# The list

def _program(name):
    # The window and launchd call bld with a short PATH.
    return shutil.which(name, path=os.pathsep.join([os.environ.get('PATH', ''), *map(os.path.expanduser, PLACES)]))


def _claude_sessions(limit=3):
    """The same for the window's list, which shows what it has when Claude Code gives no answer."""
    try:
        return _readable(_ask_claude(limit))
    except NO_ANSWER as error:
        store.note_error('claude agents', error)
        return []


NO_ANSWER = OSError, ValueError, subprocess.SubprocessError


def _ask_claude(limit=10):
    """What Claude Code itself says is running: it also knows sessions without our hooks, and turns that were interrupted.
    Without Claude Code none runs. One that does not answer, or not with a list, is an error."""
    program = _program('claude')
    if not program:
        return []
    found = subprocess.run([program, 'agents', '--json'], stdin=subprocess.DEVNULL, capture_output=True, timeout=limit, check=True)
    listed = json.loads(found.stdout)
    if not isinstance(listed, list) or not all(isinstance(one, dict) for one in listed):
        raise ValueError('no list')
    if listed and not _readable(listed):
        raise ValueError('no session that bld can read')
    return listed


def _readable(listed):
    return [one for one in listed if one.get('sessionId') and one.get('cwd')]


def _stuck(db, lane):
    if not importlib.util.find_spec('bldlib.messages'):
        return None
    from bldlib import messages
    return messages.stuck(db, lane)


def _claude_says(listed):
    """The process of a session without bld: only the one that Claude Code's list names, while it is a running Claude Code."""
    pid = listed.get('pid')
    known = isinstance(pid, int) and _is_claude(pid, _installed())
    return {'session_id': listed['sessionId'], 'pid': pid} if known else {}


def _all(db, listed=None, ultimates=True, codex_lanes=True, limit=None, gemini_lanes=True):
    """Every lane as (row, live session or None, state, Claude's own title, what keeps messages from it, its running process).
    A running process has a pid and, if its chat is known, a session_id."""
    asked = time.time()
    starts = codex_lanes and db.execute("SELECT lane, pid, started FROM starts JOIN lanes ON lane = lanes.id WHERE provider = 'codex' AND port IS NOT -1").fetchall()
    if starts:
        end, views = time.monotonic() + 1, {row['lane']: (None, None, 'unknown', None) for row in starts}
        worker = threading.Thread(target=codex.discover, args=(starts, views, end), daemon=True)
        worker.start()
    if listed is None and limit is not None:
        listed = _claude_sessions(limit)
    listed = {one['sessionId']: one for one in (_claude_sessions() if listed is None else listed)}
    if starts:
        worker.join(max(0, end - time.monotonic()))
    found = []
    for lane in db.execute('SELECT * FROM lanes WHERE lasting OR id IN (SELECT lane FROM sessions WHERE state != \'ended\') ORDER BY project, name'):
        if lane['provider'] == 'ultimate' and not ultimates:  # To ask one that hangs takes two seconds.
            continue
        if agent_of(lane) == 'gemini':
            if gemini_lanes:
                from bldlib import gemini
                state, process, seen = gemini.view(db, lane['id'])
                if process or lane['seen'] >= asked - store.KEEP:
                    found.append(({**lane, 'provider': 'gemini', 'port': None, 'seen': seen or lane['seen']}, None, state, None, None, process))
            continue
        if lane['provider'] == 'codex':
            if not codex_lanes:
                continue
            if starts and (view := views.get(lane['id'])):
                pid, chat, state, activity = view
                process = {'pid': pid, **({'session_id': chat} if chat else {})} if pid else {}
                found.append(({**lane, 'seen': activity or lane['seen']}, None, state, None, None, process))
            elif lane['lasting'] and lane['seen'] >= asked - store.KEEP:
                found.append((dict(lane), None, 'offline', None, None, {}))
            continue
        session = live(db, lane['id'])
        if not session and (not lane['lasting'] or lane['seen'] < asked - store.KEEP):
            continue
        claude = listed.pop(session['id'], {}) if session else {}
        state = session['state'] if session else 'offline'
        if claude.get('status') == 'idle' and state != 'idle' and session['seen'] < asked - 10:
            # An interrupted turn calls no hook. Without this the lane would look busy and take no message until its next prompt.
            with store.write(db):
                db.execute("UPDATE sessions SET state = 'idle', since = ? WHERE id = ? AND state = ? AND seen = ?",
                           (asked, session['id'], state, session['seen']))
            state = 'idle'
        elif claude:
            state = claude.get('status') or claude.get('state') or state
        found.append((dict(lane), session, FEED_STATES.get(state, state), claude.get('name'), _stuck(db, lane),
                      {'session_id': session['id'], 'pid': session['pid']} if session else {}))
    for claude in listed.values():
        if isinstance(claude.get('pid'), int):
            try:
                codex.exclude(db, pid=claude['pid'])
            except store.Refused:
                continue
        if isinstance(claude.get('pid'), int) and PROGRAMS.fullmatch(str(_record(claude['pid']).get('entrypoint'))):
            continue  # Nobody sits at it, so nobody can close and resume it.
        folder = claude['cwd']
        began = claude.get('startedAt')
        lane = {'id': _session_lane_id(db, claude['sessionId']), 'provider': 'claude', 'name': os.path.basename(folder) or folder, 'folder': folder,
                'project': os.path.basename(folder) or folder, 'lasting': 0, 'port': None, 'seen': None}
        found.append((lane, None, FEED_STATES.get(claude.get('status') or claude.get('state'), 'unknown'), claude.get('name'), {
            'since': began / 1000 if isinstance(began, (int, float)) else None, 'reason': 'without_bld',
            'fix': 'This session started without bld. Close it and resume it.'}, _claude_says(claude)))
    return found


def _when(value):
    return store.stamp(value) if isinstance(value, (int, float)) else value


def health(db):
    running = sum((codex.running if lane['provider'] == 'codex' else live)(db, lane['id']) is not None
                  for lane in db.execute('SELECT id, provider FROM lanes').fetchall())
    return [{'part': 'lanes', 'state': 'working' if running else 'off', 'fix': None if running else 'bld start NAME',
             'text': f'{running} running.' if running else 'No lane is running.'}]


def feed(db, limit=3, codex_lanes=True, local=True, gemini_lanes=False):
    """The lane list as the window reads it. Ultimate lanes are not in it: the window has them from its own settings."""
    now, host, rows = store.stamp(time.time()), _host_now(), []
    for lane, session, state, title, stuck, process in _all(db, ultimates=False, codex_lanes=codex_lanes, limit=limit, gemini_lanes=local or gemini_lanes):
        row = {'id': lane['id'], 'host': host, 'project': lane['project'], 'name': label(lane), 'agent': lane['provider'], 'state': state,
               'task': title if title != lane['name'] else None, 'last_activity': store.stamp(session['seen'] if session else lane['seen']),
               'workers': None, 'repo': lane['folder'], **process}
        if session:
            row['questions'] = db.execute("SELECT count(*) FROM items WHERE session = ? AND state = 'open' AND kind != 'permission'",
                                          (session['id'],)).fetchone()[0]
            if session['tmux']:
                row.update(socket='lanes', session=session['tmux'])
        elif lane['provider'] in READ_ONLY and process:
            row.update(socket='lanes', session=_terminal(lane['id'], lane['name']), questions=0)
            if (not local or lane['provider'] == 'codex') and 'session_id' in process:
                row['thread_id'] = process['session_id']
        if stuck:
            row.update(deaf_since=_when(stuck['since']), deaf_reason=stuck['reason'])
        rows.append(row)
    return {'v': 1, 'generated_at': now, 'stale': [], 'hosts': {host: {'checked_at': now}}, 'lanes': rows, 'workers': []}


# Starting and looking

def _socket():
    # A file of bld's own, so its server never meets another tmux server. The window knows it by its last part, "lanes".
    return os.path.join(os.path.realpath(store.home()), 'lanes')


def _terminal(lane_id, name):
    return re.sub('[^A-Za-z0-9_-]', '_', name) + '-' + lane_id[2:8]


def _tmux():
    program = _program('tmux')
    if not program:
        raise store.Refused('no_tmux', 'bld needs tmux to keep a lane running. Install it: '
                            + ('brew install tmux' if procs.MAC else 'sudo apt install tmux, or with your own package manager'))
    return [program, '-S', _socket(), '-f', '/dev/null']


def server_command():
    """The server that holds the lanes, as one program that stays in the foreground. On a Mac setup's launchd job runs it."""
    return [*_tmux(), '-D']


def _ask_tmux(*arguments, env=None, limit=10, starting=False):
    try:
        return subprocess.run([*_tmux(), *arguments], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, cwd='/', timeout=limit)
    except subprocess.TimeoutExpired:  # Never taken for `no lane runs`: then lanes would end unasked.
        if starting:
            raise _start_unknown() from None
        raise store.Refused('no_answer', 'The terminal server that holds your lanes has not answered for ten seconds, so bld cannot tell which lanes run. '
                            'See whether your lanes still react, then try again. If they stay frozen, restart this computer: that ends them, and their chats stay. '
                            'The window by itself can still be stopped with: bld service stop') from None


def own_server():
    """Whether `lanes` is the socket of bld's own terminal server, and not a way to another one by a link or a second name."""
    try:
        found = os.lstat(_socket())
    except FileNotFoundError:
        return False
    if not stat.S_ISSOCK(found.st_mode) or found.st_uid != os.getuid():
        return False
    said = _ask_tmux('display-message', '-p', '#{socket_path}')
    return bool(said.returncode) or said.stdout.rstrip('\n') == _socket()  # Nothing answers on the socket of a server that has ended.


def inside():
    """Whether this terminal is one of bld's own, which end with its server."""
    named = os.environ.get('TMUX', '').rsplit(',', 2)[0]
    return bool(named) and os.path.realpath(named) == _socket()


def _listens():
    """Whether a server is behind bld's socket. After its end nothing is, also while the file stands there."""
    with socket.socket(socket.AF_UNIX) as line:
        line.settimeout(10)
        try:
            line.connect(_socket())
        except socket.timeout:
            return True
        except OSError as error:  # None: the path is too long for a socket, so for tmux too.
            return error.errno not in (errno.ENOENT, errno.ECONNREFUSED, errno.ENOTSOCK, None)
    return True


def _tells(*arguments):
    """What bld's terminal server says to this. '' only when there is none any more, never after an error of one that runs."""
    said = _ask_tmux(*arguments)
    if said.returncode and _listens():
        raise store.Refused('no_answer', 'The terminal server that holds your lanes answers with an error, so bld cannot tell which lanes run. '
                            'Close your lanes yourself, then try again. If that does not help, restart this computer: that ends them, and their chats stay. '
                            'The window by itself can still be stopped with: bld service stop')
    return said.stdout if not said.returncode else ''


def _sessions():
    """{'server $number': (name of the lane, how to go on with it)} of bld's terminals. The server never gives a number twice."""
    known = {}
    if os.path.exists(os.path.join(store.home(), 'notebook.sqlite3')):
        with store.notebook() as db:
            known = {lane['id'][2:8]: (label(lane), _to_go_on(lane)) for lane in db.execute('SELECT * FROM lanes').fetchall()}
    rows = [line.rsplit(' ', 1) for line in _tells('list-sessions', '-F', '#{pid} #{session_id} #{session_name}').splitlines()]
    return {key: known.get(one[-6:], (re.sub('-[0-9a-f]{6}$', '', one), None)) for key, one in rows}


def _to_go_on(lane):
    if lane['lasting']:
        return f'bld start {_typed(lane["name"])} --agent {agent_of(lane)} {_typed(lane["folder"])}'
    return f'cd {_typed(lane["folder"])} && claude --resume'  # Without a lasting name it is a Claude Code that somebody opened by hand.


def _group(pid):
    try:
        return os.getpgid(pid)
    except ProcessLookupError:
        return None


def _in_window(pid):
    """Whether a process belongs to the window, and so ends with it. What it runs under counts too: better one named too many.
    An OSError when the system does not say.
    On Linux the window is its service. A tmux there can give each pane a scope of its own, which still ends with its server.
    A session below a hidden process of another account and in a scope of its own is not seen.
    On a Mac launchd ends the group of the window's main process, also what has lost its parent."""
    from bldlib import services
    procs.born(pid, sure=True)  # A hidden parent is another account's, so not the window. The process itself must be known.
    line = (pid, *procs.ancestors(pid))
    if procs.MAC:
        main = services.main_process()
        return main > 0 and any(one == main or _group(one) == main for one in line)  # launchd gives each job a group of its own.
    return any(services.UNIT in re.split('[/\n]', _cgroup(one)) for one in line)


def _cgroup(pid):
    try:
        with open(f'/proc/{pid}/cgroup') as file:
            return file.read()
    except OSError:
        if procs.born(pid) is None:
            return ''
        raise


def _server():
    """The process of bld's terminal server, or None. It runs inside the window after a `bld start` from there."""
    if not _listens() or not own_server():
        return None
    said = _tells('display-message', '-p', '#{pid}')
    return int(said) if said else None


SYSTEM = 'this computer did not say what belongs to the window'


@contextlib.contextmanager
def _or_not_known(found, why):
    """What cannot be found out becomes an entry of its own in `found`: an empty one would mean that no lane runs."""
    try:
        yield
    except (*NO_ANSWER, store.Refused) as error:
        store.note_error('lanes', error)
        found['not known: ' + why] = None, why


def ending(undo=False):
    """{key: (name, how to go on with it)} of the lanes that end when the window stops or starts again, also those without bld's hooks.
    Another start of the same lane has another key. What bld could not find out is in it too, as (None, why), and `named` puts that in words.
    With `undo` all of bld's own terminals end, so there it is a refusal when their server does not tell which they are."""
    found, server, own, listed, rows = {}, None, {}, [], []
    with contextlib.nullcontext() if undo else _or_not_known(found, 'tmux did not answer, or only with an error'):
        server = _server()
        own = _sessions() if server else {}
    with _or_not_known(found, SYSTEM):
        if own and (undo or _in_window(server)):
            found.update(own)
    if os.path.exists(os.path.join(store.home(), 'notebook.sqlite3')):
        listed = None
        with _or_not_known(found, 'Claude Code did not say which of its sessions run'):
            listed = _ask_claude()
        with store.notebook() as db:  # An agent of the window can also have opened one in a terminal of its own.
            with _or_not_known(found, SYSTEM):
                rows = _all(db, _readable(listed or []))
            for lane, _, _, _, _, process in rows:
                pid = process.get('pid')
                with _or_not_known(found, SYSTEM):
                    if pid and server not in procs.ancestors(pid) and _in_window(pid):
                        found[f'{pid} {procs.born(pid)}'] = label(lane), _to_go_on(lane)
    if listed is not None:  # Without a notebook the processes alone must tell.
        with _or_not_known(found, SYSTEM):
            found.update(_lasting({one['pid'] for one in listed if isinstance(one.get('pid'), int)}, {process.get('pid') for *_, process in rows}, server))
    return found


PASSING, _seen = 4, {}  # Seconds, and when `_lasting` saw a process first.


# Why, for one process and for several.
UNREAD = 'bld cannot read which program is process {}', 'bld cannot read which programs are processes {}'
NO_SESSION = ('process {} is a Claude Code without a session that bld can name, perhaps one that Claude Code keeps ready for background work',
              'processes {} are Claude Codes without a session that bld can name, perhaps ones that Claude Code keeps ready for background work')


# They hold keys, start by themselves when an agent needs one, stay, and hide what they are. Asked about at each restart, people would say yes without reading.
# So one with such a name and no process below it is left out. Any program can take the name, but then it must also hide itself.
KEY_AGENTS = 'ssh-agent', 'gpg-agent'


def _lasting(listed, placed, server):
    """What `_unexplained` finds. What has no record counts only when it is still there after PASSING seconds: bld's own `claude agents` has ended by then.
    So nothing is left out for how it was called. One without a record that comes after the first look is not waited for."""
    first = None
    while True:
        (found, unsure), now = _unexplained(listed, placed, server), time.monotonic()
        first = set(unsure) if first is None else first
        found.update({key: why for key, why in unsure.items() if now - _seen.setdefault(key, now) >= PASSING})
        if not first & unsure.keys() - found.keys():
            return found
        time.sleep(0.2)


def _unexplained(listed, placed, server):
    """The processes in the window that can be a lane which nobody has named, as two dicts: those with a record of Claude Code's own, and those without.
    That is each Claude Code that is not in `placed`, whoever started it, and what bld cannot read. It is known by its program file, by its record,
    or because Claude Code's list has its number. One with another settings folder and an unknown program file has none of these."""
    found, places, rows = ({}, {}), _installed(), procs.every()
    if not rows:
        raise OSError('ps gave no answer')
    for pid in ({pid for pid, _, _ in rows} | listed) - placed:
        hidden, record = procs.program(pid) is None, _record(pid) if os.path.exists(_record_file(pid)) else {}
        if not (hidden or record or pid in listed or _is_claude(pid, places)) or _by_window(pid, record):
            continue
        born = procs.born(pid, sure=pid in listed)  # Another account's can be hidden. One that Claude Code names must be known.
        if born and _in_window(pid) and server not in procs.ancestors(pid):  # In bld's own terminals it is named already.
            if isinstance(record.get('cwd'), str) and os.path.isabs(record['cwd']):  # It says itself where it works, so it is named like any other.
                found[0][f'{pid} {born}'] = _of_folder(record['cwd'])
                continue
            name = procs.calls_itself(pid) if hidden and not record else ''
            if name in KEY_AGENTS and pid not in listed and not any(above == pid for _, above, _ in rows):
                continue
            found[not record][f'not known: {pid} {born}'] = None, (NO_SESSION, str(pid)) if record or not hidden else \
                (UNREAD, f'{pid} (it calls itself "{"".join(one for one in name if one.isprintable() and one != chr(34))[:30].strip()}")')
    return found


def _of_folder(folder):
    lane = {'name': os.path.basename(folder) or folder, 'folder': folder, 'lasting': 0}
    return label(lane), _to_go_on(lane)


def _by_window(pid, record):
    """Whether the window itself runs this Claude Code, so that nobody sits at it. The word in the record alone does not say so: what such an agent starts inherits it.
    The window's main process holds its lock. Below it stands the core, for a moment also two, and below that a helper that starts the agents."""
    from bldlib import services
    if not PROGRAMS.fullmatch(str(record.get('entrypoint'))):
        return False
    above, main = procs.ancestors(pid), services.lock()[1]
    helper = bool(above) and (procs.arguments(above[0]) or [''])[-1].endswith('/lib/spawn-helper.ts')
    return main > 0 and above[1 + helper:][:1] == [main]


LAST = 'if-shell', '-F', '#{==:#{server_sessions},0}', 'kill-server'  # One step for tmux, so no lane can come in between.


def named(found):
    """What `ending` found: [(name, how to go on)] of the lanes, and why there can be others, or ''. One background session is several processes, so each reason stands there once."""
    whys = [why for name, why in found.values() if not name]
    reasons = [why for why in whys if isinstance(why, str)]
    for one, several in (UNREAD, NO_SESSION):
        *first, last = sorted((why[1] for why in whys if why[0] == (one, several)), key=lambda text: int(text.split()[0])) or ['']
        if last:
            reasons.append(several.format(', '.join(first) + ' and ' + last) if first else one.format(last))
    return [one for one in found.values() if one[0]], ', and '.join(reasons)


def close_ending(named, again):
    """Close bld's terminals in the window that are in `named`, and no other. Returns whether every lane that ends with the window now is in it."""
    server, held = None, {}
    with _or_not_known({}, 'the look at the end says it'):
        server = _server()
        server = server if server and _in_window(server) else None
        if server:
            ids = [key.split()[1] for key in _sessions() if key in named]
            rows = [line.split() for line in _tells('list-panes', '-a', '-F', '#{session_id} #{pane_pid}').splitlines()]
            panes = {int(pid) for one, pid in rows if one in ids}
            held = {**{(pid, procs.born(pid)): 'a lane' for pid in panes}, **{one: name for one, name in _held().items() if panes & {one[0], *procs.ancestors(one[0])}}}
            for one in ids:
                _ask_tmux('kill-session', '-t', one)
    _until_closed(held, again)
    if server:
        with _or_not_known({}, 'the look at the end says it'):
            _ask_tmux(*LAST)
    return ending().keys() <= named.keys()


def _held():
    """{(pid, start): lane} for what must end with bld's terminals: the process `bld start` opened, and the core of an Ultimate, which outlives it."""
    if not os.path.exists(os.path.join(store.home(), 'notebook.sqlite3')):
        return {}
    held = {}
    with store.notebook() as db:
        for row in db.execute("SELECT lanes.*, starts.pid, starts.started FROM starts JOIN lanes ON lanes.id = starts.lane").fetchall():
            opened = procs.alive(row['pid'], row['started'])
            if opened:
                held[row['pid'], row['started']] = label(row)
            core = live(db, row['id']) if row['provider'] == 'ultimate' else None
            if core and (opened or core['tmux']):  # Without either, the person started this Ultimate in a terminal of their own.
                held[core['pid'], core['started']] = label(row)
    return held


CLOSING = 60  # Seconds. An Ultimate took 39 to close on a busy Mac.


def close_all(stop, named):
    """End bld's terminal server with the lanes in it, which are all in `named`. `stop` ends the services first: a Mac's job would start
    the server again. It gets the last look, for directly before that job ends.

    Returns when the lanes are gone, so that their last hooks still find bld."""
    held, own = _held(), own_server()

    def look():
        found = _sessions() if own else {}
        new = ', '.join(name for key, (name, _) in found.items() if key not in named)
        if new:
            raise store.Refused('lanes_run', f'Started while undo was at work, so not ended: {new}. To end that too, run again: bld undo')
        return [key.split()[1] for key in found]
    if own and _sessions():  # Without a lane tmux has no pane to list and calls that an error.
        panes = [int(pid) for pid in _tells('list-panes', '-a', '-F', '#{pane_pid}').split()]
        held = {**{(pid, procs.born(pid)): 'a lane' for pid in panes}, **held}
    stop(look)
    for one in look():
        _ask_tmux('kill-session', '-t', one)
    if own:
        _ask_tmux(*LAST)
    _until_closed(held, 'bld undo', lambda: own and not _ask_tmux('show-options', '-g').returncode and look() is not None)
    if own and os.path.lexists(_socket()):
        os.unlink(_socket())


def _until_closed(held, again, serves=lambda: False):
    began, told = time.time(), False
    while serves() or any(procs.alive(*one) for one in held):
        left = ', '.join(f'{name} (process {pid})' for (pid, born), name in held.items() if procs.alive(pid, born)) or "bld's terminal server"
        waited = time.time() - began
        if waited > CLOSING:
            raise store.Refused('lanes_run', f'Still running after {CLOSING} seconds: {left}. Wait until it has ended, or end it yourself. Then run again: {again}')
        if waited > 3 and not told:
            told = True
            print(f'Waiting for {left} to close. This can take up to a minute.', flush=True)
        time.sleep(0.1)


def _in_login_session():
    """Whether this process belongs to the session of the Mac's screen. Elsewhere the Keychain is locked and Claude Code is signed out."""
    buffer = ctypes.create_string_buffer(48)
    if ctypes.CDLL(None).getaudit_addr(buffer, 48):
        return False
    try:
        screen = subprocess.run(['/bin/launchctl', 'print', f'gui/{os.getuid()}'], capture_output=True, text=True, timeout=2).stdout
    except subprocess.TimeoutExpired:
        raise store.Refused('no_server', "This Mac did not answer about its login session. Try again with bld start.") from None
    return re.search(r'\basid = (\d+)', screen + 'asid = 0')[1] == str(int.from_bytes(buffer.raw[36:40], sys.byteorder))


def _serve():
    if _ask_tmux('show-options', '-g', starting=True).returncode == 0:
        return
    if procs.MAC and not _in_login_session():
        from bldlib import services  # Here, because services needs this part too.
        if not services.screen():
            raise store.Refused('no_server', "Nobody is logged in on this Mac's own screen, and lanes run only there. Log in on it first, then run this again.")
        raise store.Refused('no_server', "Lanes on a Mac must start in the session of its own screen, or Claude Code is signed out there. "
                            'Run once: bld setup. Or start this lane in the Terminal app on the Mac itself.')
    small = {name: os.environ[name] for name in ('HOME', 'USER', 'LOGNAME', 'SHELL', 'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR') if name in os.environ}
    command = server_command()
    if not procs.MAC and _in_window(os.getpid()):  # A scope of its own, so that the lanes go on when the window stops.
        command = ['systemd-run', '--user', '--scope', '--quiet', '--collect', '--', *command]
        small['XDG_RUNTIME_DIR'] = f'/run/user/{os.getuid()}'
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, cwd='/', env=small)
    until = time.monotonic() + 5
    while (left := until - time.monotonic()) > 0:
        time.sleep(min(0.1, left))
        left = until - time.monotonic()
        if left > 0 and _ask_tmux('show-options', '-g', limit=left, starting=True).returncode == 0:
            return
    raise store.Refused('no_server', 'tmux did not start. Look for its error with: ' + shlex.join(server_command()))


def other_bld(path):
    """The program that `bld` means with this PATH, when it is not this one. '' when there is none."""
    there = shutil.which('bld', path=path) or ''
    return None if there and _is_bld(there) else there


THIS = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'bld')


def _is_bld(path):
    return os.path.realpath(path) in (THIS, os.path.join(os.path.realpath(store.home()), 'program/bld'))


def _with_bld(path):
    """A lane asks and answers with the command `bld`, also when the shell that started it did not find that. The folder goes last,
    so it hides none of the owner's programs."""
    if other_bld(path) is None:
        return path
    link = os.path.expanduser('~/.local/bin/bld')  # Setup makes it.
    folder = os.path.dirname(link if _is_bld(link) else THIS)
    return path if folder in path.split(os.pathsep) else os.pathsep.join(filter(None, [path, folder]))


def _window_variable(name):
    from bldlib import caller
    return caller.LOADERS.fullmatch(name) or name in {
        'ULTIMATE_USER_HOME', 'ULTIMATE_HOME', 'ULTIMATE_BLD', 'ULTIMATE_BUILTIN_EXTENSIONS',
        'ULTIMATE_REQUIRE_GATE', 'PI_CLAUDE_CODE_COMMAND'}


def _environment(ultimate=False):
    """The caller's environment without what belongs to its own terminal, or to the agent that called. Every lane starts with it."""
    drop = {'TMUX', 'TMUX_PANE', 'TERM', 'PWD', 'OLDPWD', 'SHLVL', '_', 'AI_AGENT', *procs.AGENT_MARKS}
    marks = [name for name in procs.AGENT_MARKS if name in os.environ]
    # What else that agent set is its own too: another Ultimate must not open its homes.
    its = tuple(prefix for prefix in ('CLAUDE_', 'ULTIMATE_') if any(name.startswith(prefix[:-1]) for name in marks))
    if ultimate:
        drop.update(name for name in os.environ if _window_variable(name))
        home = os.environ.get('ULTIMATE_USER_HOME', '')
        if os.path.isabs(home) and not (os.path.realpath(home) + '/').startswith(os.path.realpath(store.home()) + '/'):
            drop.discard('ULTIMATE_USER_HOME')  # The person's own choice. Setup put bld's add-on there.
    mine = {**os.environ, 'PATH': _with_bld(os.environ.get('PATH') or os.defpath)}
    return {name: value for name, value in mine.items() if re.fullmatch('[A-Za-z_][A-Za-z0-9_]*', name) and name not in drop
            and (name == 'CLAUDE_CONFIG_DIR' or not name.startswith(its))}


def _ultimate_program():
    from bldlib import caller, services
    release = os.path.join(os.path.realpath(store.home()), 'window', _setup('commit') or '')
    launcher, node = os.path.join(release, caller.LAUNCHER), os.path.join(services.user_home(), 'bin/node')
    if not os.path.isfile(os.path.join(release, '.git/bld-ready')) or not os.path.isfile(launcher) or not os.access(node, os.X_OK):
        raise store.Refused('no_agent', 'The window that Pi Durable agents come with is missing or incomplete. In the folder of bld, run: ./bld setup')
    return [node, caller.SHUT, launcher, '--no-open']


def _start_unknown():
    return store.Refused('no_answer', 'bld could not confirm whether the lane started. Look with bld lanes, then try again if it is not running.')


# The pane waits until its process is in the notebook, and ends without its agent when nobody releases it. It waits two seconds longer than the
# one who releases it, so a release that arrived always starts the agent. The folder goes to `cd`: tmux itself runs a `#(...)` in the folder it gets.
WAIT = """cd -- "$1" || exit
"$2" -I -S -c '
import subprocess, sys, time
until = float(sys.argv[4]) + 2 - time.clock_gettime(time.CLOCK_MONOTONIC)
try:
    sys.exit(subprocess.call([sys.argv[1], "-S", sys.argv[2], "-N", "wait-for", sys.argv[3]], timeout=max(0, until)))
except subprocess.TimeoutExpired:
    sys.exit(1)
' "$3" "$4" "$5" "$6" || exit
shift 6
exec "$@"
"""


def _run(db, lane_id, terminal, folder, command, ultimate=False, read_only=False, record=None):
    _serve()
    environment = _environment(ultimate)
    update = list(environment)
    if ultimate:
        # Mark old server variables absent in this session too.
        update += [name for line in _ask_tmux('-N', 'show-environment', '-g', env=environment, starting=True).stdout.splitlines()
                   if (name := line.partition('=')[0]) and re.fullmatch('[A-Za-z_][A-Za-z0-9_]*', name) and _window_variable(name)]
    until = time.clock_gettime(time.CLOCK_MONOTONIC) + 15
    if record:
        command = ['/bin/sh', '-c', '[ "$(pwd -P)" = "$1" ] || exit 1; shift; exec "$@"', 'bld', folder, *command]
    channel = terminal + '-' + store.new_id()
    program = ['/bin/sh', '-c', WAIT, 'bld', folder, sys.executable, _tmux()[0], _socket(), channel, str(until), *command]
    # tmux copies the named variables from its caller, so no value shows up in the argument list of a program.
    # `-N`: without a server this fails, and tmux starts none by itself.
    made = _ask_tmux('-N', 'set-option', '-g', 'update-environment', ' '.join(update), ';', 'set-option', '-g', 'mouse', 'on', ';',
                     'set-option', '-g', 'status-right', ' leave: Ctrl-b, then d ', ';',
                     'new-session', '-d', '-P', '-F', '#{pane_pid}', '-s', terminal, '-x', '150', '-y', '50',
                     # A `;` at the end of a word would end the command for tmux.
                     *(one[:-1] + '\\;' if one.endswith(';') else one for one in program), env=environment, limit=5, starting=True)
    if made.returncode:
        raise store.Refused('not_started', 'tmux could not start the lane: ' + made.stderr.strip())
    pid = int(made.stdout)
    started = procs.born(pid)
    if started is None:
        raise _start_unknown()
    with store.write(db):
        db.execute('INSERT OR REPLACE INTO starts VALUES (?, ?, ?)', (lane_id, pid, started))
    if record:
        record(pid, started)
    left = until - time.clock_gettime(time.CLOCK_MONOTONIC)
    if left <= 0 or _ask_tmux('wait-for', '-S', channel, limit=left, starting=True).returncode:
        raise _start_unknown()
    if read_only:
        while procs.alive(pid, started) and time.clock_gettime(time.CLOCK_MONOTONIC) < until:
            if codex.launched(pid):
                return
            time.sleep(0.05)
        raise _start_unknown()


def _typed(text):
    """A folder or name as part of a command that a person may copy."""
    return shlex.quote(store.shown(text))


def _runs(terminal):
    return _ask_tmux('has-session', '-t', '=' + terminal).returncode == 0


def _command(function):
    @functools.wraps(function)
    def run(arguments):
        try:
            return function(arguments)
        except store.Refused as error:
            print(f'bld: {error}', file=sys.stderr)
            return 1
    return run


@_command
def command_start(arguments):
    usage = store.Refused('usage', 'Use: bld start NAME [--agent claude|codex|gemini|ultimate] [FOLDER]')
    agent, rest = None, list(arguments)
    if '--agent' in rest:
        at = rest.index('--agent')
        agent = (rest[at + 1:at + 2] or [''])[0]
        del rest[at:at + 2]
    if agent not in (None, *AGENTS) or '--agent' in rest or not 1 <= len(rest) <= 2 or rest[0].startswith('-'):
        raise usage
    name = rest[0]
    folder = os.path.realpath(rest[1]) if len(rest) > 1 else None
    waits, look, folder = _start(name, agent, folder)
    if waits:
        print(f'"{name}" waits for you: open it once with {look}. If you trust {folder}, choose "Yes, I trust this folder". "No" stands first. If it asks nothing there, run: bld check')
    else:
        print(f'"{name}" runs in {folder}. Look at it with: {look}')
    return 0


def _start(name, agent, folder, task=None, *, record=None):
    """Opens a lane, a Claude Code with its first `task`. Returns whether it waits for its owner, the command that shows it, and its folder."""
    if folder is not None:
        agent = agent or 'claude'
    claude = _program('claude') if agent in (None, 'claude') else None
    from bldlib import changes
    with contextlib.ExitStack() as opened:
        with changes.alone(wait_for_start=True):
            db = None
            if folder is None:
                db = opened.enter_context(store.notebook())
                agent, folder = _meant(db, name, agent)
            if agent != 'ultimate' and not NAME.fullmatch(name):
                raise store.Refused('bad_name', 'A lane name has up to 40 letters, digits, dots, dashes or underscores, and no spaces.')
            if not os.path.isdir(folder):
                raise store.Refused('no_folder', f'There is no folder {folder}. Create it first.')
            if db is None:
                db = opened.enter_context(store.notebook())
            lane_id = _lasting_id(db, agent, folder, name)
            _available(db, agent, name, lane_id)
            if agent in READ_ONLY:
                if agent == 'gemini' and not record:
                    from bldlib import caller
                    if caller.who():
                        raise store.Refused('gemini', 'Start Gemini in a local terminal with bld start NAME --agent gemini FOLDER.')
                command = codex.command(_setup(agent), agent)
            elif agent == 'claude':
                if not claude:
                    raise store.Refused('no_agent', 'claude is not installed, or not on your PATH.')
                command = [claude, '--name', name, *filter(None, [task])]
            store.tidy(db)
            terminal = _terminal(lane_id, 'ultimate' if agent == 'ultimate' else name)
            running = codex.running(db, lane_id) if agent in READ_ONLY else live(db, lane_id)
            if running or _runs(terminal):
                if agent in READ_ONLY:
                    if not running:
                        raise store.Refused('lane_runs', _remaining(db, name, lane_id))
                    if not _runs(terminal):
                        raise _no_terminal(running)
                row = db.execute('SELECT name FROM lanes WHERE id = ?', (lane_id,)).fetchone()
                name = row['name'] if row else name
                raise store.Refused('lane_runs', f'"{name}" already runs in {folder}. Look at it with: {_to_open(db, name, lane_id)}')
            if agent == 'ultimate':
                if _place(folder):
                    raise store.Refused('lane_runs', f'A Pi Durable agent already runs in {folder}, in a terminal of its own. Look for it there.')
                command = [*_ultimate_program(), folder]
            with store.write(db):
                _available(db, agent, name, lane_id)
                _save_lane(db, lane_id, agent, name, folder, True)
            try:
                _run(db, lane_id, terminal, folder, command, agent == 'ultimate', agent in READ_ONLY, record)
            except BaseException:
                if agent in READ_ONLY:
                    _close_pane(terminal, codex.running(db, lane_id))
                raise
        look = _to_open(db, name, lane_id)
        if record:
            return False, look, folder  # The window checks the process and waits for the hook itself.
        if agent == 'ultimate':
            _wait_for_ultimate(db, name, folder, terminal, look)
        elif agent == 'claude':
            until = time.time() + 10
            while time.time() < until and _runs(terminal) and not live(db, lane_id):
                time.sleep(0.3)
        if not _runs(terminal):
            if agent == 'ultimate':
                raise store.Refused('not_started', 'The Pi Durable agent stopped before it was ready. Run bld check, then try again with bld start.')
            if agent in READ_ONLY:
                raise store.Refused('not_started', f'{agent.title()} stopped before it was ready. Check its installation and run bld setup.')
            raise store.Refused('not_started', f'{agent} stopped before it was ready. See why with: cd {_typed(folder)} && {os.path.basename(command[0])}')
        return agent == 'claude' and not live(db, lane_id), look, folder


# The first lane, at the end of setup

TASK = 'Ask me through bld whether to plant tomatoes or beans. When my answer comes, say in one sentence what I chose, and do nothing else.'
PI_TASK = 'Read the project and tell me in one sentence what it does.'
_first = {}  # What this process started: the lane, since when, and what went wrong.


def _first_of(answers):
    folder = answers['projects'][0]['folder']
    agent = next(one for one in AGENTS if one in answers['agents'])
    return (re.sub('[^A-Za-z0-9._-]+', '-', os.path.basename(folder)).strip('-.')[:40] or 'project'), agent, folder


def first(answers):
    """Start the first chosen project's lane, once, with one fixed task. Ultimate takes none at its start, so its owner says it there."""
    if not _first:
        name, agent, folder = _first_of(answers)
        with store.notebook() as db:
            _first.update(lane=_lasting_id(db, agent, folder, name), since=time.time())
        try:
            _start(name, agent, folder, TASK)
        except store.Refused as error:
            _first['failed'] = str(error)
            print(f'bld: {error}', file=sys.stderr)
    return first_state(answers)


def first_state(answers):
    name, agent, _ = _first_of(answers)
    found = {'name': name, 'is': 'off', 'answer': None, 'open': None, 'say': PI_TASK if agent != 'claude' else None}
    if not _first:
        return found
    with store.notebook() as db:
        lane = _first['lane']
        agent_terminal = _terminal(lane, 'ultimate' if agent == 'ultimate' else name)
        if _runs(agent_terminal) and db.execute('SELECT 1 FROM lanes WHERE id = ?', (lane,)).fetchone():
            found['open'] = _to_open(db, name, lane)
        asked = None if agent == 'ultimate' else db.execute("SELECT * FROM items WHERE lane = ? AND kind = 'ask' AND created >= ? ORDER BY created DESC", (lane, _first['since'])).fetchone()
        given = asked and db.execute("SELECT choices, words FROM answers JOIN messages ON messages.item = answers.item WHERE answers.item = ? AND messages.sender = 'owner_answer' "
                                     "AND messages.state IN ('read', 'answered')", (asked['id'],)).fetchone()
        if given:
            options, picked, words = json.loads(asked['body'])['questions'][0]['options'], json.loads(given['choices']), json.loads(given['words'])
            labels = [options[at]['label'] for at in (picked[0] or ())] if picked else []
            return {**found, 'is': 'answered', 'answer': store.shown(', '.join(labels) or next(filter(None, words or ()), '') or 'something of your own').replace('\n', ' ')[:200], 'say': None}
        if asked and asked['state'] in ('open', 'answered'):
            return {**found, 'is': 'asks', 'say': None}
        if live(db, lane) or agent in READ_ONLY and codex.running(db, lane):
            return {**found, 'is': 'working'}
        return {**found, 'is': 'failed' if 'failed' in _first or not _runs(agent_terminal) else 'starting'}


def _meant(db, name, agent):
    """The kind of agent and the folder of the one lane with this name, or a new one in the current folder."""
    rows = [row for row in db.execute('SELECT * FROM lanes WHERE lasting AND name = ? ORDER BY created', (name,))
            if agent is None or agent_of(row) == agent]
    if len(rows) > 1:
        listed = '\n'.join(f'  bld start {_typed(name)} --agent {agent_of(row)} {_typed(row["folder"])}' for row in rows)
        raise store.Refused('several_lanes', f'Several lanes are called "{store.shown(name)}". Start the one you mean:\n{listed}')
    if rows:
        return agent_of(rows[0]), rows[0]['folder']
    folder = os.path.realpath(os.getcwd())
    if agent:
        _available(db, agent, name, _lasting_id(db, agent, folder, name))
    if folder in (os.path.realpath(_account()), os.path.realpath(os.path.expanduser('~'))):
        raise store.Refused('home_folder', f'No {agent + " " if agent else ""}lane is called "{store.shown(name)}" yet, so name the folder it should work in: bld start {_typed(name)}{" --agent " + agent if agent else ""} FOLDER')
    return agent or 'claude', folder


def _to_open(db, name, lane_id):
    alone = db.execute('SELECT count(*) FROM lanes WHERE lasting AND name = ?', (name,)).fetchone()[0] == 1
    return 'bld open ' + (_typed(name) if alone else lane_id)


def _place(folder):
    from bldlib import ultimate
    return next((one for one in ultimate.places() if os.path.realpath(one['folder']) == folder), None)


def _ultimate_state(lane):
    # No hook tells the notebook, so ask Ultimate itself. Without bld's add-on it does not answer.
    from bldlib import ultimate
    state = ultimate.state(lane['port'])
    return FEED_STATES.get(state, state) or 'running'


def starting(folder):
    """Whether an Ultimate that `bld start` opened for this folder is running, ready or not."""
    with store.notebook() as db:
        rows = db.execute("SELECT starts.* FROM starts JOIN lanes ON lanes.id = starts.lane WHERE provider = 'ultimate' AND folder = ?",
                          (os.path.realpath(folder),)).fetchall()
    return any(procs.alive(row['pid'], row['started']) for row in rows)


def _wait_for_ultimate(db, name, folder, terminal, look):
    print('Waiting for the Pi Durable agent. Its first start can take a minute or two.', end='', flush=True)
    try:
        _until_ultimate_is_up(db, name, folder, terminal, look)
    finally:
        print(flush=True)


def _until_ultimate_is_up(db, name, folder, terminal, look):
    from bldlib import ultimate
    began = dotted = time.time()
    while time.time() - began < 120:
        time.sleep(0.5)
        if time.time() - dotted >= 3:
            dotted = time.time()
            print('.', end='', flush=True)
        place = _place(folder)
        if place:
            register(db, 'ultimate', ultimate._session(place), place['pid'], folder, name, None, terminal, place['port'])
            return
        if not _runs(terminal):
            return
    raise store.Refused('not_started', f'The Pi Durable agent is still starting after two minutes. Look at it with: {look}')


def _remaining(db, name, lane_id):
    return f'The agent has stopped. Open the remaining panes with {_to_open(db, name, lane_id)} and close them before starting again.'


def _no_terminal(start):
    return store.Refused('lane_runs', f'The agent process {start["pid"]} is still running without its terminal. Wait for it to stop.')


@_command
def command_close(arguments):
    if len(arguments) != 1:
        raise store.Refused('usage', 'Use: bld close NAME')
    from bldlib import changes
    with changes.alone(wait_for_start=True), store.notebook() as db:
        lane = find(db, arguments[0], message=True)
        if lane['provider'] != 'codex':
            raise store.Refused('not_codex', 'bld close is only for Codex and Gemini lanes.')
        terminal = _terminal(lane['id'], lane['name'])
        start = codex.running(db, lane['id'])
        if _close_pane(terminal, start):
            if _runs(terminal):
                print(_remaining(db, lane['name'], lane['id']))
            return 0
        if not _runs(terminal):
            if start:
                raise _no_terminal(start)
            raise store.Refused('gone', f'That {agent_of(lane).title()} has stopped. Start it again with bld start.')
        if not start:
            raise store.Refused('gone', _remaining(db, lane['name'], lane['id']))
        raise store.Refused('gone', 'Cannot find the pane that started this agent. Nothing was closed.')


def _matching_pane(terminal, start):
    if start:
        panes = _ask_tmux('list-panes', '-s', '-t', '=' + terminal, '-F', '#{pane_id} #{pane_pid}')
        for line in panes.stdout.splitlines():
            pane, pid = line.split()
            if pid == str(start['pid']) and procs.alive(start['pid'], start['started']):
                return pane


def _close_pane(terminal, start):
    pane = _matching_pane(terminal, start)
    if pane:
        pid = str(start['pid'])
        closed = _ask_tmux('if-shell', '-F', '-t', pane, '#{==:#{pane_pid},' + pid + '}',
                           'kill-pane -t ' + pane, 'display-message -p changed')
        if closed.returncode or closed.stdout.strip():
            return False
        until = time.monotonic() + 5
        while procs.alive(start['pid'], start['started']):
            left = until - time.monotonic()
            if left <= 0:
                raise store.Refused('lane_runs', f'The pane closed but agent process {pid} is still running.')
            time.sleep(min(0.1, left))
        return True
    return False


@_command
def command_open(arguments):
    if len(arguments) != 1:
        raise store.Refused('usage', 'Use: bld open NAME')
    with store.notebook() as db:
        lane = find(db, arguments[0])
        session = (codex.running if lane['provider'] == 'codex' else live)(db, lane['id'])
    terminal = _terminal(lane['id'], 'ultimate' if lane['provider'] == 'ultimate' else lane['name'])
    if not _runs(terminal):
        if session and lane['provider'] == 'codex':
            raise _no_terminal(session)
        raise store.Refused('not_here', f'"{label(lane)}" runs in a terminal of its own. Look for it there.' if session else
                            f'"{label(lane)}" is not running. Start it with: bld start {_typed(label(lane))} --agent {agent_of(lane)} {_typed(lane["folder"])}')
    if not sys.stdin.isatty() or os.environ.get('TERM', 'dumb') == 'dumb':
        raise store.Refused('no_terminal', 'This needs a real terminal. Over ssh use: ssh -t')
    os.environ.pop('TMUX', None)
    command = [*_tmux(), 'attach-session', '-t', '=' + terminal]
    os.execv(command[0], command)


@_command
def command_lanes(arguments):
    if arguments not in ([], ['--json']):
        raise store.Refused('usage', 'Use: bld lanes [--json]')
    with store.notebook() as db:
        found = [{'id': lane['id'], 'name': label(lane), 'agent': lane['provider'],
                  'state': _ultimate_state(lane) if session and lane['provider'] == 'ultimate' else state, 'folder': lane['folder'], 'lasting': bool(lane['lasting']), 'port': lane['port'],
                  'stuck': stuck and {**stuck, 'since': _when(stuck['since'])}, **process} for lane, session, state, _, stuck, process in _all(db)]
    if arguments:
        print(store.as_json(found))
        return 0
    from bldlib import mcp
    found.extend(dict(name=row['name'], state='unknown', agent='MCP', folder='', stuck=None)
                 for row in mcp.agents().values())
    if not found:
        print('No lanes yet. Start one with: bld start NAME')
    wide = max((len(one['name']) for one in found), default=0)
    for one in found:
        agent = 'Gemini' if one['agent'] == 'gemini' else one['agent']
        print(f'{one["name"]:{wide}}  {one["state"]:8}  {agent:8}  {store.shown(one["folder"])}')
        if one['stuck'] and one['state'] != 'offline':
            print(f'{"":{wide}}  takes no messages: {one["stuck"]["fix"]}')
    return 0


@_command
def command_feed(arguments):
    from bldlib import computers
    end = time.monotonic() + 3.3  # The window waits four seconds, for all of this.
    with store.notebook() as db:
        print(store.as_json(computers.feed(feed(db), end)))
    return 0
