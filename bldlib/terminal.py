"""Questions and permission requests that are asked by Claude Code and Codex, answered from the phone.

A hook waits beside the open dialog. Whoever answers first wins, and a hook that gives up leaves the dialog alone.
A permission is allowed for this one call or denied. Never a rule, a mode or a changed input.
"""
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from bldlib import caller, labels, lanes, procs, store
from bldlib.store import Refused

HOOK_TIME = 604800  # What the plugin gives this hook, in seconds.
LISTENING = 150  # The window reads the cards every minute. Longer ago than this, nobody would see one.
AT_IT = 60  # Seconds after a key or a click in which somebody still counts as being at the terminal.
UNTOLD = 900  # Longer than this no helper waits for the phone where bld cannot tell the terminal so.
IN_TIME = 120  # An answer that has not arrived by then must not arrive later.
SHOWN = 16384  # Bytes a phone can show whole.
KEPT = 12 * 3600  # A request can hold private text, so it goes long before the rest of the notebook.
LOOK_BACK = 4 * 1024 * 1024  # Bytes of the chat file that surely hold the call a dialog is about.
FILES = ('file_path', 'notebook_path')
BLOCKED = 'denied by a built-in Claude Code safety check, not by the user'
DENIED = ('The owner answered No to this one call, on their phone and through bld. Do not make it again or work around '
          'it unless they ask for it.')
# A phone cannot show these questions safely, but the agent can put them another way. What it reads then:
AGAIN = {
    'quotes': 'without any quotation marks in the question and in the labels of the choices',
    'line_break': 'with the question and each label on one line',
    'same_words': 'with different words for each question and for each choice'}
UNSEEN_QUESTION = ("bld sent this question back before anybody saw it, because the owner's phone cannot show it safely. This is not an answer "
                   'from the owner: they did not refuse or choose anything. Ask the same question again now, {}.')

# These show nothing or cross out what is before them.
UNSEEN = re.compile('[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufffb'
                    '\u0334-\u0338\u20d2\u20d3\u20d8-\u20da\u20e0\u20e5\u20e6\u20ea\u20eb\U000e0100-\U000e01ef'
                    '\U00013441\U00013442\U00016fe4\U0001d159]')
GAP = re.compile(r'[ \t]{80}|(\n[ \t]*){12}')  # On a phone what follows such a gap is out of sight.
# Claude Code tells the agent "question"="answer", so a quotation mark could end the question and add an answer.
MARKS = '"\u02ba\u05f4\u201c-\u201f\u2033\u2036\u275d\u275e\u301d-\u301f\uff02'
WORDS = rf'[^\s{MARKS}](?:[^\n{MARKS}]*[^\s{MARKS}])?'
QUOTED = re.compile(rf'(?<![^\s(])(?:"{WORDS}"|\u201c{WORDS}\u201d)(?=[\s.,:;!?)]|$)')


def hides(text):
    """Whether a phone could show something else than what is there, a strange space included."""
    text = re.sub('(?<=[\u2190-\u2bff\U0001f000-\U0001faff])\ufe0f', '', text)  # It only gives an emoji its colours.
    return store.hides(text) or bool(UNSEEN.search(text) or GAP.search(text)) or any(
        unicodedata.category(one) == 'Zs' and one != ' ' for one in text)


def answering(db, codex=False):
    from bldlib.questions import codex_allowed
    row = db.execute('SELECT answering_until FROM switch WHERE answering_until > ?', (time.time(),)).fetchone()
    return row is not None and (not codex or codex_allowed(row[0]))


def _listened(now=False, codex=False):
    """Whether the window has lately read the cards and could send an answer. `now` notes that it does."""
    path = os.path.join(store.home(), 'codex-read' if codex else 'cards-read')
    if now:
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
        os.utime(path)
    try:
        return -2 < time.time() - os.stat(path).st_mtime < LISTENING
    except FileNotFoundError:
        return False


# --- what Claude Code itself says ---------------------------------------------------------------------------------

def _dialog(pid, session, kinds):
    """When the dialog now open in this session appeared, by Claude Code's own record. None without one."""
    record = lanes._record(pid)
    if (record.get('sessionId'), record.get('status')) == (session, 'waiting') and record.get('waitingFor') in kinds:
        return record.get('statusUpdatedAt')
    return None


def _records(path, start, end=None):
    if not os.path.exists(path):
        return
    with open(path, 'rb') as file:
        file.seek(start)
        for line in file:
            start += len(line)
            if end is not None and start > end:
                return
            try:
                value = json.loads(line)
            except ValueError:
                continue  # Claude Code is still writing its last line.
            if isinstance(value, dict):
                yield value


def _blocks(record, kind):
    content = (record.get('message') or {}).get('content')
    return [one for one in content if isinstance(one, dict) and one.get('type') == kind] if isinstance(content, list) else []


def _decided(body, yes=None):
    """How the dialog closed, by the chat file: 'answered' as the phone said, 'terminal' or 'expired'. None: not yet."""
    def full(given, folder):  # The chat file can keep a path as the model wrote it. The hook gets it whole.
        return {name: os.path.normpath(os.path.join(folder, os.path.expanduser(value)))
                if name in FILES and isinstance(value, str) else value for name, value in given.items()}

    def same(record):
        folder = record.get('cwd') or ''
        return {one['id'] for one in _blocks(record, 'tool_use')
                if one['name'] == body['tool'] and full(one['input'], folder) == full(body['input'], folder)}

    calls = set()
    for record in _records(body['transcript'], max(0, body['offset'] - LOOK_BACK), body['offset']):
        calls |= same(record)
        calls -= {one.get('tool_use_id') for one in _blocks(record, 'tool_result')}  # The same call, made earlier.
    for record in _records(body['transcript'], body['offset']):
        calls |= same(record)  # It can be written down after the dialog is answered.
        said = record.get('attachment') or {}
        if said.get('type') == 'hook_permission_decision' and said.get('toolUseID') in calls:
            return 'answered' if said.get('decision') == ('allow' if yes else 'deny') else 'terminal'
        for one in _blocks(record, 'tool_result'):
            if one.get('tool_use_id') in calls:
                return 'expired' if BLOCKED in json.dumps(one.get('content')) else 'terminal'
    return None


def _helper(event):
    """The helper that asks, and its own chat file. For a step of a workflow Claude Code does draw the dialog."""
    folder = Path(event['transcript_path'].removesuffix('.jsonl')) / 'subagents'
    if not re.fullmatch('[A-Za-z0-9_-]{1,128}', event['agent_id']):
        return None
    for _ in range(25):  # A helper that asks at once can be faster than its own chat file.
        path = next(folder.rglob(f'agent-{event["agent_id"]}.jsonl'), None)
        if path:
            break
        time.sleep(0.2)
    name = event.get('agent_type') or ''
    return path and {'name': name if re.fullmatch(r'[\w .:-]{1,64}', name) else 'unnamed', 'transcript': str(path),
                     'held': 'workflows' not in path.relative_to(folder).parts}


# --- what the phone shows -----------------------------------------------------------------------------------------

def _permission_card(event):
    tool, given = event['tool_name'], event['tool_input']
    fields = [{'name': name, 'text': value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)}
              for name, value in given.items()]
    card = {'tool': tool, 'folder': event['cwd'], 'fields': fields, 'terminal_only': None}
    texts = [tool, event['cwd'], *(field['text'] for field in fields)]
    if tool == 'ExitPlanMode':
        plan = given.get('plan')
        card.update(terminal_only='plan', fields=[{'name': 'plan', 'text': plan}]
                    if isinstance(plan, str) and not hides(plan) else None)
    elif not all(re.fullmatch('[A-Za-z0-9_.-]{1,128}', name) for name in (tool, *given)):
        card.update(terminal_only='unknown_field', fields=None)
    # Letters written from right to left turn the order of a command around.
    elif any(map(hides, texts)) or any(unicodedata.bidirectional(one) in ('R', 'AL', 'AN') for one in ''.join(texts)):
        card.update(terminal_only='hidden_text', fields=None)
    elif len('\n'.join(texts).encode()) > SHOWN:
        card.update(terminal_only='too_long', fields=None)
    if hides(tool + event['cwd']):
        card.update(tool='unknown', folder=None)
    return card


def _imitates(text):
    rest = QUOTED.sub('\0', text)
    return bool(re.search(f'[{MARKS}]', text if '=' in text else rest) or re.search(r'\0[^\w\0]*\0', rest))


def _unfit(questions):
    """Why only its own terminal can show these questions whole and take an answer that is surely the owner's."""
    try:
        for question in questions:
            labels = [option['label'] for option in question['options']]
            texts = [question['question'], *labels]
            more = [question['header'], *(option.get(name, '') for option in question['options']
                                          for name in ('description', 'preview'))]
            for why, found in (
                    ('unknown_field', type(question['multiSelect']) is not bool or not labels
                     or set(question) - {'question', 'header', 'options', 'multiSelect'}
                     or any(set(option) - {'label', 'description', 'preview'} for option in question['options'])),
                    ('line_break', any('\n' in text for text in texts)), ('quotes', any(map(_imitates, texts))),
                    ('hidden_text', any(map(hides, texts + more))), ('same_words', len(set(labels)) != len(labels))):
                if found:
                    return why
        if len({question['question'] for question in questions}) != len(questions):
            return 'same_words'
        return 'too_long' if len(store.as_json(questions).encode()) > SHOWN else None
    except (KeyError, TypeError, AttributeError):
        return 'unknown_field'


# --- the hook beside the dialog -----------------------------------------------------------------------------------

def _revision(item, session, body):
    return hashlib.sha256(store.as_json([item, session, body]).encode()).hexdigest()


def _same_session(db, session, pid, started, lane):
    return db.execute("SELECT 1 FROM sessions WHERE id = ? AND pid = ? AND started = ? AND lane = ? AND state != 'ended'",
                      (session, pid, started, lane)).fetchone() is not None


def _hand_over(db, item, lane, kind, body):
    """From now on only its terminal can answer this helper. False when an answer came first."""
    card = body['card']
    text = store.as_json({**body, 'card': {**card, 'terminal_only': card['terminal_only'] or 'helper'}})
    with store.write(db):
        return db.execute(
            'INSERT INTO items (id, revision, kind, lane, session, body, state, hook_pid, hook_started, created) '
            "VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?) ON CONFLICT (id) DO UPDATE SET revision = excluded.revision, "
            'body = excluded.body, hook_pid = excluded.hook_pid, hook_started = excluded.hook_started '
            "WHERE state = 'open'",
            (item, _revision(item, lane['id'], text), kind, lane['lane'], lane['id'], text, lane['pid'], lane['started'],
             time.time())).rowcount == 1


def _asking(db, session, item, now):
    """Keep the session's state in step with its dialogs. Inside the caller's `write`."""
    if now:
        db.execute("UPDATE sessions SET state = 'asking', since = ? WHERE id = ? AND state != 'ended'", (time.time(), session))
    else:
        db.execute("UPDATE sessions SET state = 'busy', since = ? WHERE id = ? AND state = 'asking' AND NOT EXISTS (SELECT 1 "
                   "FROM items WHERE session = sessions.id AND id != ? AND kind != 'ask' AND state = 'open' "
                   "AND NOT json_extract(body, '$.held'))", (time.time(), session, item))


def _claim(db, session, item, revision):
    """Use the answer up, once. It must name what this hook holds in memory, so an edited card gets no answer.

    An agent that writes a fitting `answers` row into the notebook by hand does get an allow. bld cannot prevent that:
    every program of one user account can write that user's files.
    """
    with store.write(db):
        row = _take(db, item, revision)
        if row:
            _asking(db, session, item, False)
        return row


def _take(db, item, revision, codex=False):
    row = db.execute("SELECT answers.* FROM answers JOIN items ON items.id = item WHERE item = ? AND state = 'answered' AND items.revision = answers.revision",
                     (item,)).fetchone()
    if (row is None or row['revision'] != revision or row['used'] is not None or not answering(db, codex)
            or codex and row['choices'] not in ('["yes"]', '["no"]')
            or not -2 < time.time() - row['created'] < IN_TIME):
        return None
    db.execute('UPDATE answers SET used = ? WHERE key = ?', (time.time(), row['key']))
    return row


def _onlookers(pane=None, watching=None):
    """The tmux clients of whoever is at this lane's terminal, or None when bld cannot tell them anything."""
    if pane is None:
        pane = os.environ.get('TMUX_PANE', '')
        if os.environ.get('TMUX', '').split(',')[0] != lanes._socket() or not re.fullmatch('%[0-9]+', pane):
            return None
    try:
        seen = subprocess.run([*lanes._tmux(), 'display-message', '-p', '-t', pane, '#{window_id}', ';', 'list-clients', '-F',
                               '#{window_id} #{client_activity} #{client_flags} #{client_name}'], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True, text=True).stdout
        window, *clients = seen.splitlines()
        if not re.fullmatch('@[0-9]+', window):
            return None
        clients = [client.split(' ', 3) for client in clients]
        here = {name: int(active) for shown, active, flags, name in clients if shown == window}
        if watching is not None:
            if watching and any(watching[0].get(name) != active for name, active in here.items()):
                return list(here)
            watching[:] = [here]
        return [name for shown, active, flags, name in clients
                if shown == window and 'focused' in flags.split(',') and time.time() - here[name] < AT_IT]
    except (OSError, ValueError, Refused, subprocess.SubprocessError):
        return None


def _say_where(clients):
    """One line of tmux's own, which a key clears. Nothing is typed, and with -C the lane keeps moving behind it."""
    for client in clients:
        try:
            subprocess.run([*lanes._tmux(), 'display-message', '-C', '-c', client, '-d', '10000',
                            'A helper of this lane waits for your answer in the window on your phone.'],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        except (OSError, Refused, subprocess.SubprocessError):
            pass


def _fits(card):
    """Run the installed window's own filter before holding a request it would redact."""
    release = Path(store.home()) / 'window' / lanes._setup('commit')
    check = """import {hideSecrets, hideField} from './lib/hide-secrets.shared.ts';
import {readFileSync} from 'node:fs';
const {tool, folder, fields} = JSON.parse(readFileSync(0, 'utf8'))
if ([tool, folder].some(s => s !== hideSecrets(s)) ||
    fields.some(({name, text}) => name !== hideSecrets(name) || text !== hideField(name, text))) process.exit(1)"""
    return subprocess.run([os.path.join(store.home(), 'user/bin/node'), '--input-type=module', '-e', check],
                          input=json.dumps(card), text=True, cwd=release, env={}, capture_output=True, timeout=2).returncode == 0


def _post(db, item, revision, kind, lane, text, asking):
    with store.write(db):
        db.execute('INSERT INTO items (id, revision, kind, lane, session, body, state, hook_pid, hook_started, '
                   "created) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)",
                   (item, revision, kind, lane['lane'], lane['id'], text, os.getpid(), procs.born(os.getpid()), time.time()))
        if asking:
            _asking(db, lane['id'], item, True)


def _before(event, card):
    from bldlib import codex
    end, parent, watching = time.monotonic() + 540, os.getppid(), []
    answer = None

    def ready():
        return not store.unsure and time.monotonic() < end and answering(db, True) and _listened(codex=True)

    with store.notebook() as db:
        if card['terminal_only'] or not card['fields'] or not card['folder'] or not ready():
            return
        lane = codex.permission_lane(db, event)
        if not lane:
            return
        pane = lanes._matching_pane(lanes._terminal(lane['lane'], lane['name']), lane)
        if not pane or _onlookers(pane, watching) != [] or not _fits(card) or not ready():
            return
        text = store.as_json(dict(card=card, codex=True, held=False, helper=None))
        item = store.new_id()
        revision = _revision(item, lane['id'], text)
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            _post(db, item, revision, 'permission', lane, text, False)
            while True:
                time.sleep(0.5)
                row = db.execute('SELECT state, revision, body FROM items WHERE id = ?', (item,)).fetchone()
                if not row or (row['revision'], row['body']) != (revision, text):
                    break
                if row['state'] != 'open' or os.getppid() != parent or _onlookers(pane, watching) != [] or not ready():
                    break
            with store.write(db):
                if (row and row['state'] == 'answered' and (row['revision'], row['body']) == (revision, text)
                        and codex.permission_lane(db, event) == lane and _onlookers(pane, watching) == [] and ready()):
                    answer = _take(db, item, revision, codex=True)
                if not answer:
                    _handoff(db, item)
            if answer and not store.unsure and time.monotonic() < end:
                event['_claimed'] = item
                return answer
        except BaseException:
            with store.write(db):
                _handoff(db, item)
            raise


def _handoff(db, item):
    db.execute("UPDATE items SET state = 'terminal', closed = ?, hook_pid = NULL WHERE id = ? AND hook_pid IS NOT NULL "
               "AND NOT EXISTS (SELECT 1 FROM answers WHERE item = items.id AND used IS NOT NULL)",
               (time.time(), item))


def passed(item):
    with store.notebook() as db, store.write(db):
        db.execute("UPDATE items SET hook_pid = NULL WHERE id = ? AND state = 'answered' AND hook_pid = ?", (item, os.getpid()))


def _beside(event, kind, card, helper=None):
    """The owner's answer to the dialog this hook runs beside, or None when the terminal has it.

    For a helper Claude Code draws no dialog until this ends. So that request stays on the phone for as long as the
    window reads the cards, and whoever is at the terminal is told. It is handed to the terminal when nobody would see
    it on the phone, and after a while when nobody at the terminal can be told.
    """
    begun, parent, held = time.time(), os.getppid(), bool(helper and helper['held'])
    with store.notebook() as db:
        lane = lanes.current(db)
        # An agent's shell that calls this hook with a made-up request is not started by Claude Code itself.
        if lane is None or lane['id'] != event['session_id'] or lane['pid'] != parent:
            return None
        told, untold = 0, False
        kinds = ('input needed',) if kind == 'question' else ('permission prompt', 'input needed')[:2 if helper else 1]

        def front():
            """What stays the same while the dialog is open. Another's can be in front of a workflow step's."""
            if held:
                return lanes._record(parent, lane['started'] if procs.MAC else None).get('sessionId')
            now = _dialog(lane['pid'], lane['id'], kinds)
            return now if helper is None or now is None else True

        for _ in range(25):  # The dialog is drawn just after this starts.
            since = lane['id'] if held else front()
            if since is not None:
                break
            time.sleep(0.2)
        else:
            return None
        transcript = helper['transcript'] if helper else event['transcript_path']

        def size():
            return os.path.getsize(transcript) if os.path.exists(transcript) else 0

        seen = size()
        body = {'card': card, 'tool': event['tool_name'], 'input': event['tool_input'], 'transcript': transcript,
                'offset': seen, 'helper': helper and helper['name'], 'held': held}
        item, text = store.new_id(), store.as_json(body)
        revision = _revision(item, lane['id'], text)

        def let_go():
            return held and (not _listened() or time.time() - begun > (UNTOLD if untold else HOOK_TIME - 60))

        def is_open():
            nonlocal seen
            if os.getppid() != parent or front() != since:
                return False
            if held:
                return _same_session(db, lane['id'], parent, lane['started'], lane['lane'])
            # While a helper's dialog waits too, Claude Code's record can stay the same. Only the chat file tells then.
            grown, seen = size() != seen, size()
            return not grown or _decided(body) is None

        if let_go() or held and card['terminal_only']:
            _hand_over(db, item, lane, kind, body)
            return None
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # Claude Code ends the hook when the terminal says No.
        over, settled = 'terminal', False
        try:
            _post(db, item, revision, kind, lane, text, not held)
            while is_open():
                time.sleep(1 if held else 0.5)
                if held and time.time() - told > AT_IT:
                    told, here = time.time(), _onlookers()
                    untold = here is None
                    _say_where(here or ())
                row = db.execute('SELECT state, revision, body FROM items WHERE id = ?', (item,)).fetchone()
                if held and (let_go() or row is None or (row['revision'], row['body']) != (revision, text)):
                    if not is_open():
                        over = 'ended'
                        return None
                    if _hand_over(db, item, lane, kind, body):
                        settled = True
                        return None
                if row is not None and row['state'] == 'open':
                    continue
                answer = _claim(db, lane['id'], item, revision)
                if answer is None:
                    over = 'withdrawn'  # The dialog is still open, but only its terminal can answer it now.
                    return None
                if held and procs.MAC:  # While waiting we used the start time that lanes.current checked.
                    try:
                        if not procs.alive(parent, lane['started']):
                            return None
                    except OSError:
                        return None
                if not is_open():
                    return None
                settled = True
                return answer
            return None
        finally:
            if not settled:
                _close(db, lane['id'], item, over, body, parent)


def _close(db, session, item, over, body, parent):
    """Write down that nobody can answer this any more, and then how it ended, which shows a moment later."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    with store.write(db):
        db.execute('UPDATE items SET state = ?, closed = ? WHERE id = ?', (over, time.time(), item))
        _asking(db, session, item, False)
    if over == 'terminal':
        for _ in range(15):
            how = 'ended' if body['held'] or os.getppid() != parent else _decided(body)
            if how is not None:
                over = how if how in ('ended', 'expired') else over
                break
            time.sleep(0.2)
    with store.write(db):
        db.execute('UPDATE items SET state = ?, hook_pid = NULL WHERE id = ?', (over, item))


def _sent_back(event):
    """Whether this question goes back to the agent, and a note of it. It stays in the terminal when the owner's window would not have
    shown it, and after two in a row, or an agent that never learns would hide its question for ever. One that can be shown ends the row."""
    with store.notebook() as db:
        lane = lanes.current(db)
        if lane is None or (lane['id'], lane['pid']) != (event['session_id'], os.getppid()) or not answering(db) or not _listened():
            return False
        run = f'{lane["pid"]} {lane["started"]}'  # The same chat in a new process starts from zero.
        with store.write(db):
            before = db.execute(
                "SELECT count(*) FROM items WHERE session = :session AND kind = 'question' AND revision = :run AND json_extract(body, '$.sent_back') "
                "AND created > (SELECT coalesce(max(created), 0) FROM items WHERE session = :session AND kind = 'question' "
                "AND json_extract(body, '$.sent_back') IS NULL AND json_extract(body, '$.card.terminal_only') IS NULL)", {'session': lane['id'], 'run': run}).fetchone()[0]
            if before < 2:  # The note is over from the start, so no list shows it.
                db.execute('INSERT INTO items (id, revision, kind, lane, session, body, state, created, closed) '
                           """VALUES (?, ?, 'question', ?, ?, '{"sent_back":true}', 'ended', ?, ?)""", (store.new_id(), run, lane['lane'], lane['id'], time.time(), time.time()))
        return before < 2


def on_question(event, provider):
    """Claude Code asks permission for its own question tool too. Before that, no question is on the screen yet."""
    if event.get('agent_id'):
        return None
    questions = event['tool_input']['questions']
    why = _unfit(questions)
    if why in AGAIN and _sent_back(event):
        return {'decision': {'behavior': 'deny', 'message': UNSEEN_QUESTION.format(AGAIN[why])}}
    answer = _beside(event, 'question', {'questions': questions, 'terminal_only': why})
    return answer and {'decision': {'behavior': 'allow', 'updatedInput': {
        'questions': questions, 'answers': _chosen(questions, picks(questions, answer['choices']))}}}


def on_permission(event, provider):
    if provider == 'codex':
        answer = _before(event, _permission_card(event))
    else:
        if event.get('tool_name') == 'AskUserQuestion':
            return on_question(event, provider)
        helper = _helper(event) if event.get('agent_id') else None
        if event.get('agent_id') and helper is None:
            return None
        answer = _beside(event, 'permission', _permission_card(event), helper)
    if answer is None:
        return None
    if answer['choices'] == '["yes"]':
        return {'decision': {'behavior': 'allow'}}
    words = answer['words'] and ' They wrote:\n\n' + labels.quoted(answer['words'])
    return {'decision': {'behavior': 'deny', 'message': DENIED + words}}


# --- an answer from the window ------------------------------------------------------------------------------------

def picks(questions, text):
    """[(choices, the owner's own words or None)] from one row per question: its choices, then any words."""
    try:
        rows = [(row[:-1], row[-1]) if row and isinstance(row[-1], str) else (row, None) for row in json.loads(text)]
        good = len(rows) == len(questions) and all(
            isinstance(picked, list) and all(type(one) is int for one in picked) and (picked or words is not None)
            and picked == sorted(set(picked)) and (question['multiSelect'] or len(picked) < 2)
            and all(0 <= one < len(question['options']) for one in picked)
            for question, (picked, words) in zip(questions, rows))
    except (ValueError, TypeError, KeyError, RecursionError):
        good = False
    if not good:
        raise Refused('invalid_selection', 'Those choices do not fit the question. Read it again, then answer.')
    if any(words is not None and (not words.strip() or store.hides(words)) for _, words in rows):
        raise Refused('invalid_text', 'Your words are empty or hold a hidden character. Type them again.')
    return rows


def _chosen(questions, rows):
    """What Claude Code's own question takes. Words beside a choice are marked, so they never read as one."""
    def said(options, picked, words):
        labels = ', '.join(options[one]['label'] for one in picked)
        return f'{labels} (added in my own words: {words})' if labels and words else words or labels

    return {question['question']: said(question['options'], *row) for question, row in zip(questions, rows)}


def _decision(text):
    """(choices, words) from {"answer":"yes"} or {"answer":"no","words":...}."""
    try:
        value = json.loads(text)
        words = value.pop('words', None)
        good = value in ({'answer': 'yes'}, {'answer': 'no'}) and (
            words is None or value['answer'] == 'no' and isinstance(words, str))
    except (ValueError, AttributeError, RecursionError):
        good = False
    if not good:
        raise Refused('invalid_selection', 'Answer with yes or no, and give words only with no.')
    if words is not None and (not words.strip() or store.hides(words)):
        raise Refused('invalid_text', 'Your words are empty or hold a hidden character. Type them again.')
    return store.as_json([value['answer']]), words or ''


def _open_item(db, item, kind, revision, lane, session):
    """The card of a dialog that is still open, unchanged and unanswered."""
    row = db.execute('SELECT * FROM items WHERE id = ? AND kind = ? AND lane = ? AND session = ?',
                     (item, kind, lane, session)).fetchone()
    if row is not None and row['state'] == 'expired':
        raise Refused('timed_out', 'Claude Code refused this request itself after waiting without an answer.')
    if row is not None and row['state'] != 'open' and row['revision'] == revision:
        raise Refused('already_answered', 'This was already answered. Read the chat to see how.')
    if row is None or row['revision'] != revision or _revision(item, session, row['body']) != revision:
        raise Refused('stale_card', 'This changed since you read it. Read it again, then answer.')
    card = json.loads(row['body'])['card']
    if card['terminal_only'] or not procs.alive(row['hook_pid'], row['hook_started']):
        raise Refused('terminal_only', 'Only its own terminal can take an answer now. Answer it there.')
    return card


def answer(db, item, kind, revision, lane, session, actor, key, text):
    """Store the owner's answer for the hook that waits. Only the window may call this."""
    if caller.who() is None:
        raise Refused('forbidden', "Only bld's own window can answer. Open the window on your phone.")
    if kind == 'permission':
        choices, words = _decision(text)
    else:
        choices, words = text, ''
    if len(text.encode('utf-16-le')) // 2 > 9900:
        raise Refused('too_long', 'That answer is too long. Shorten it.')
    first = db.execute('SELECT * FROM answers WHERE key = ?', (key,)).fetchone()
    if first is not None:
        if (first['item'], first['revision'], first['actor'], first['choices'], first['words']) != (
                item, revision, actor, choices, words):
            raise Refused('key_conflict', 'That key was used for another answer. Read it again, then answer.')
        store.force()  # The first try may have stopped at this.
        return {'result': 'queued', 'id': item}
    local = db.execute("SELECT json_extract(body, '$.codex') FROM items WHERE id = ?", (item,)).fetchone()
    codex = bool(local and local[0])
    if codex and (kind != 'permission' or not caller.allowed()):
        raise Refused('forbidden', 'Only the local window can answer Codex.')
    try:
        running = None if codex else lanes.live(db, lane)
        if running is None and not codex:
            raise Refused('lane_gone', 'That lane is not running. Start it again with: bld start')
        if running and running['id'] != session:
            raise Refused('session_changed', 'Another session runs in that lane now. Read its chat first.')
    except Refused:
        with store.write(db):  # A helper's hook sees this and hands its request to the terminal.
            db.execute("UPDATE items SET revision = '' WHERE id = ? AND state = 'open' AND json_extract(body, '$.held') "
                       'AND hook_pid != (SELECT pid FROM sessions WHERE id = items.session)', (item,))
        raise
    with store.write(db):
        if not answering(db, codex):
            raise Refused('switched_off', 'Answering from the phone is off. Run in a terminal: bld answers on')
        card = _open_item(db, item, kind, revision, lane, session)
        if kind == 'question':
            picks(card['questions'], choices)
        db.execute('INSERT INTO answers (key, item, revision, actor, choices, words, created) VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (key, item, revision, actor, choices, words, time.time()))
        db.execute("UPDATE items SET state = 'answered', closed = ? WHERE id = ?", (time.time(), item))
    return {'result': 'queued', 'id': item}


# --- what the window reads ----------------------------------------------------------------------------------------

ENDINGS = {'answered': 'read', 'terminal': 'answered_in_terminal', 'expired': 'timed_out', 'ended': 'withdrawn',
           'withdrawn': 'expired'}


def standing(db, row):
    """How an item stands, in the window's words. An item without a hook has its final state."""
    if row['kind'] == 'permission' and json.loads(row['body']).get('codex'):
        if row['hook_pid'] is None:
            return 'passed' if row['state'] == 'answered' else 'handed_over'
        if procs.alive(row['hook_pid'], row['hook_started']):
            return 'open' if row['state'] == 'open' else 'queued'
        with store.write(db):
            if not db.execute('SELECT 1 FROM answers WHERE item = ? AND used IS NOT NULL', (row['id'],)).fetchone():
                _handoff(db, row['id'])
                return 'handed_over'
        return 'unknown'
    if row['hook_pid'] is None:
        return ENDINGS[row['state']]
    alive, final = procs.alive(row['hook_pid'], row['hook_started']), None
    if row['state'] == 'open':
        if alive:
            body = json.loads(row['body'])
            if body['held'] and body['card']['terminal_only']:
                if _same_session(db, row['session'], row['hook_pid'], row['hook_started'], row['lane']):
                    final = _decided(body)
                else:
                    final = 'ended'
        else:  # Its hook was stopped before it could say how this ended.
            session = db.execute('SELECT pid, started FROM sessions WHERE id = ?', (row['session'],)).fetchone()
            final = 'withdrawn' if session and procs.alive(session['pid'], session['started']) else 'ended'
    elif row['state'] == 'answered':
        given = db.execute('SELECT * FROM answers WHERE item = ?', (row['id'],)).fetchone()
        if given['used'] is not None:
            final = _decided(json.loads(row['body']), given['choices'] != '["no"]')
        elif not alive:
            final = 'ended'
    elif not alive:
        final = row['state']
    if final is None:
        if row['state'] == 'open':
            return 'open'
        return 'queued' if row['state'] == 'answered' and given['used'] is None else 'unknown'
    with store.write(db):
        db.execute('UPDATE items SET state = ?, hook_pid = NULL, closed = coalesce(closed, ?) WHERE id = ? AND state = ? '
                   'AND hook_pid = ?', (final, time.time(), row['id'], row['state'], row['hook_pid']))
    return ENDINGS[final]


def _drawn(row, body):
    """A helper's request that went to the terminal shows only once Claude Code asks there."""
    return not (body['held'] and body['card']['terminal_only']) or _dialog(
        row['hook_pid'], row['session'], ('permission prompt', 'input needed')) is not None


def open_permissions(db):
    rows = db.execute("SELECT * FROM items WHERE kind = 'permission' AND state = 'open'").fetchall()
    return [{'id': row['id']} for row in rows if standing(db, row) == 'open' and _drawn(row, json.loads(row['body']))]


def cards(db, looks=False, codex=False):
    """What waits in terminals and what is over, in the form the window reads. `looks`: for somebody who may read it all but not answer, so no helper waits for them."""
    who = caller.who()
    seen = who is not None
    if seen:
        with store.write(db):
            db.execute("UPDATE items SET body = '{}' WHERE kind != 'ask' AND hook_pid IS NULL AND closed < ?",
                       (time.time() - KEPT,))
        if answering(db):
            if codex and who == 'window':
                _listened(now=True, codex=True)
            _listened(now=True)  # Otherwise an answer would be refused, so no helper may wait for one.
    report = {'v': 1, 'prompts': [], 'in_terminal': [], 'permissions': [], 'ended': [], 'unreachable': []}
    host = lanes._host_now()  # As the lane list names this computer, or the window finds no lane for the card.
    for row in db.execute("SELECT * FROM items WHERE kind != 'ask' AND (state = 'open' OR closed > ?) ORDER BY created DESC LIMIT 100",
                          (time.time() - KEPT,)).fetchall():
        if (looks or who == 'main') and json.loads(row['body']).get('codex'):
            continue
        now = standing(db, row)
        if now != 'open':
            if row['kind'] == 'permission':
                report['ended'].append({'id': row['id'], 'how': {
                    'passed': 'passed', 'handed_over': 'handed_over', 'read': 'answered_here',
                    'answered_in_terminal': 'answered_in_terminal', 'timed_out': 'timed_out',
                    'withdrawn': 'gone'}.get(now, 'unknown')})
            continue
        body = json.loads(row['body'])
        card, about = body['card'], {'id': row['id'], 'host': host, 'session': row['session'], 'lane': row['lane'],
                                     'revision': row['revision'], 'opened': store.stamp(row['created'])}
        if row['kind'] == 'question':
            if card['terminal_only']:
                report['in_terminal'].append({**about, 'terminal_only': card['terminal_only']})
            else:
                report['prompts'].append({**about, 'questions': card['questions']})
        elif not (seen or looks):  # A command can hold private text. Only the window shows it.
            report['permissions'].append({**about, 'tool': card['tool']})
        elif _drawn(row, body):
            report['permissions'].append({
                **about, **card, **({'codex': True} if body.get('codex') else {}), 'warning': None, 'warning_known': False, 'blocks_at': None,
                **({'helper': body['helper'], 'held': body['held'] and not card['terminal_only']} if body['helper'] else {})})
    return report
