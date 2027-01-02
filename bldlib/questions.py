"""Questions agents ask the owner with `bld ask`, and the answers that come back from the window."""
import base64
import contextlib
import hashlib
import json
import os
import re
import socket
import stat
import struct
import sys
import time

from bldlib import lanes, procs, store

CONTEXT = 1600
APPROVAL = 600
OPEN_PER_SESSION = 5
APPROVAL_LIFE = 86400
ENDED_SHOWN = 86400
ANSWERING_LIFE = 30 * 86400
COMMENT_LIMIT = 8000
ANSWER_BYTES = 16 * 1024
ANSWER_REQUEST = 128 * 1024  # JSON can use six bytes to spell one byte of comment, plus the rest of the request.
PICTURE_BYTES = 2 * 1024 * 1024
PICTURE_PIXELS = 40000000
KINDS = ('spending', 'deletion', 'external-message', 'credentials')
ONLY_BLD_SAYS = 'once and only as quoted'
KEY = re.compile('[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
AGENTS = ('claude', 'codex', 'gemini', 'ultimate', 'ultimate.ts')
AGENT_SCRIPTS = ('/claude-code/cli.js', '/bin/codex.js', '/gemini-cli/bundle/gemini.js', '/server/main.ts')

HELP = '''Ask the owner. The question shows in their window and this command returns its ID at once.
The answer arrives later as a message, so carry on with what does not depend on it.

  bld ask < question.json

A question. One to four of them, each with two to four options:
  {"context": "The seeds arrive on Monday.",
   "questions": [{"question": "Which beds should the garden get?", "multiSelect": false, "options": [
     {"label": "Raised beds", "description": "Easier on the back, and costs more wood.", "recommended": true,
      "picture": {"path": "raised.png", "alt": "Three raised beds"}},
     {"label": "Flat beds", "description": "Ready this week."}]}]}

An approval. One action, one option that approves it and one that does not. It expires after 24 hours:
  {"approval": {"kind": "deletion", "action": "Delete the folder with last year's photos, once",
                "target": "/srv/shop/photos-2025", "way_back": "Restore the copy in /srv/backup until 1 March"},
   "questions": [{"question": "Delete last year's photos?", "options": [
     {"label": "Delete them", "description": "The folder is gone from the shop.", "approves": true},
     {"label": "Keep them", "description": "Nothing changes."}]}]}

Kinds: spending, deletion, external-message (reaching another person, or making something public) and
credentials (passwords or keys).
"context", "recommended", "multiSelect" and "picture" can be left out. The context holds at most 1,600 characters. In an
approval, context, action, target and way back hold 600 together. Pictures are PNG, JPEG or WebP, up to 2 MiB.
Take a question back with: bld withdraw ID
'''


# What an agent asks

def _wrong(text):
    return store.Refused('invalid_question', f'{text} See the examples: bld ask --help')


def _fields(value, where, required, optional=()):
    if not isinstance(value, dict):
        raise _wrong(f'{where} must be an object.')
    for name in required:
        if name not in value:
            raise _wrong(f'{where} needs "{name}".')
    for name in value:
        if name not in required and name not in optional:
            raise _wrong(f'{where} cannot have "{name}".')


def _text(value, where, limit, lines=False):
    if not isinstance(value, str) or not value.strip():
        raise _wrong(f'{where} must be a text.')
    value = value.strip()
    if store.hides(value) or not lines and ('\n' in value or '\t' in value):
        raise _wrong(f'{where} holds hidden characters{"" if lines else " or more than one line"}. Take them out.')
    if ONLY_BLD_SAYS in ' '.join(re.findall(r'\w+', value.casefold())):
        raise _wrong(f'{where} copies the words with which bld reports an approval. Use other words.')
    if len(value) > limit:
        raise _wrong(f'{where} has {len(value)} characters and may have {limit}. Shorten it.')
    return value


def _flag(value, where):
    if not isinstance(value, bool):
        raise _wrong(f'{where} must be true or false.')
    return value


def _list(value, where, least, most):
    if not isinstance(value, list) or not least <= len(value) <= most:
        raise _wrong(f'{where} must be a list of {least} to {most}.')
    return value


def _jpeg_size(data):
    at = 2
    while at + 9 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:
            at += 1
        elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack_from('>HH', data, at + 5)
            return width, height
        elif marker == 0xDA:
            break
        else:
            at += 2 + struct.unpack_from('>H', data, at + 2)[0]
    return 0, 0


def _webp_size(data):
    kind = data[12:16]
    if kind == b'VP8X':
        return int.from_bytes(data[24:27], 'little') + 1, int.from_bytes(data[27:30], 'little') + 1
    if kind == b'VP8L' and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], 'little')
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    if kind == b'VP8 ' and data[23:26] == b'\x9d\x01\x2a':
        width, height = struct.unpack_from('<HH', data, 26)
        return width & 0x3FFF, height & 0x3FFF
    return 0, 0


def _picture_type(data):
    """Type, width and height from the bytes themselves; the name of a file proves nothing."""
    kind, size = None, (0, 0)
    if len(data) >= 32:
        if data.startswith(b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR'):
            kind, size = 'image/png', struct.unpack_from('>II', data, 16)
        elif data.startswith(b'\xff\xd8\xff'):
            kind, size = 'image/jpeg', _jpeg_size(data)
        elif data.startswith(b'RIFF') and data[8:12] == b'WEBP':
            kind, size = 'image/webp', _webp_size(data)
    return (kind, *size) if 0 < size[0] * size[1] <= PICTURE_PIXELS else None


def _picture(value, where, found):
    _fields(value, where, ('path', 'alt'))
    path = _text(value['path'], f'{where}, "path"', 4096)
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as file:
            regular = stat.S_ISREG(os.fstat(file.fileno()).st_mode)
            data = file.read(PICTURE_BYTES + 1) if regular else b''
    except OSError:
        raise _wrong(f'{where}: the file cannot be read. Check its path.') from None
    shape = _picture_type(data) if len(data) <= PICTURE_BYTES else None
    if shape is None:
        raise _wrong(f'{where} must be a PNG, JPEG or WebP file of at most 2 MiB and 40 megapixels.')
    name = hashlib.sha256(data).hexdigest()
    found[name] = data
    return {'hash': name, 'type': shape[0], 'width': shape[1], 'height': shape[2], 'alt': _text(value['alt'], f'{where}, "alt"', 200)}


def _option(value, where, approval, found):
    _fields(value, where, ('label', 'description'), ('recommended', 'picture') + (('approves',) if approval else ()))
    return {
        'label': _text(value['label'], f'{where}, "label"', 60),
        'description': _text(value['description'], f'{where}, "description"', 300),
        'recommended': _flag(value.get('recommended', False), f'{where}, "recommended"'),
        'approves': _flag(value.get('approves', False), f'{where}, "approves"'),
        'picture': _picture(value['picture'], f'{where}, "picture"', found) if 'picture' in value else None,
    }


def _question(value, where, approval, found):
    _fields(value, where, ('question', 'options'), ('multiSelect',))
    text = _text(value['question'], f'{where}, "question"', 300)
    if not text.endswith('?'):
        raise _wrong(f'{where} must end with a question mark.')
    several = _flag(value.get('multiSelect', False), f'{where}, "multiSelect"')
    options = [_option(one, f'{where}, option {at}', approval, found)
               for at, one in enumerate(_list(value['options'], f'{where}, "options"', 2, 4), 1)]
    if len({one['label'].casefold() for one in options}) < len(options):
        raise _wrong(f'{where} has two options with the same label.')
    if not several and sum(one['recommended'] for one in options) > 1:
        raise _wrong(f'{where} recommends more than one option.')
    if approval and (several or len(options) != 2 or sum(one['approves'] for one in options) != 1):
        raise _wrong('An approval needs exactly two options, one of them with "approves": true, and no "multiSelect".')
    return {'question': text, 'multiSelect': several, 'options': options}


def _checked(value):
    """The question as bld keeps it, and the bytes of its pictures by their hash."""
    _fields(value, 'The question', ('questions',), ('context', 'approval'))
    context = _text(value['context'], '"context"', CONTEXT, lines=True) if 'context' in value else ''
    approval = None
    if 'approval' in value:
        _fields(value['approval'], '"approval"', ('kind', 'action', 'target', 'way_back'))
        if value['approval']['kind'] not in KINDS:
            raise _wrong(f'The kind of an approval must be one of: {", ".join(KINDS)}.')
        approval = {name: _text(value['approval'][name], f'"{name}"', APPROVAL) for name in ('kind', 'action', 'target', 'way_back')}
        size = len(context) + sum(len(approval[name]) for name in ('action', 'target', 'way_back'))
        if size > APPROVAL:
            raise _wrong(f'Context, action, target and way back have {size} characters together and may have {APPROVAL}. Shorten them.')
    pictures = {}
    most = 1 if approval else 4
    questions = [_question(one, f'Question {at}', approval, pictures)
                 for at, one in enumerate(_list(value['questions'], '"questions"', 1, most), 1)]
    return {'context': context, 'approval': approval, 'questions': questions}, pictures


def _picture_folder():
    folder = os.path.join(store.home(), 'pictures')
    os.makedirs(folder, mode=0o700, exist_ok=True)
    store.private(folder, 'folder')
    return folder


def _keep_pictures(pictures):
    for name, data in pictures.items():
        path = os.path.join(_picture_folder(), name)
        temporary = f'{path}.{os.getpid()}'
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as file:
            file.write(data)
        os.replace(temporary, path)


def _forget_pictures(db):
    """Remove pictures no question names any more. A young one may belong to a question that is being saved now."""
    folder = os.path.join(store.home(), 'pictures')
    if not os.path.isdir(folder):
        return
    old = [name for name in os.listdir(folder) if os.lstat(os.path.join(folder, name)).st_mtime < time.time() - 86400]
    if old:
        named = {picture['hash'] for row in db.execute("SELECT body FROM items WHERE kind = 'ask'")
                 for picture in _pictures(json.loads(row['body']))}
        for name in old:
            if name not in named:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(os.path.join(folder, name))


def _pictures(body):
    return [option['picture'] for question in body['questions'] for option in question['options'] if option['picture']]


def _session(db):
    session = lanes.current(db)
    if session is None:
        raise store.Refused('no_session', 'Only an agent in a lane can do this. Start one with: bld start NAME')
    return session


def _open(db, session):
    return db.execute("SELECT * FROM items WHERE kind = 'ask' AND state = 'open' AND session = ? AND (expires IS NULL OR expires > ?) "
                      'ORDER BY created', (session, time.time())).fetchall()


def open_items(db, session):
    return [{'id': row['id'], 'created': row['created'], 'text': asked(db, row['id'])} for row in _open(db, session)]


def command_ask(arguments):
    if arguments or sys.stdin.isatty():
        print(HELP, end='')
        return 0 if arguments in (['--help'], ['-h']) else 2
    try:
        value = json.loads(sys.stdin.buffer.read(65536).decode('utf-8'))
    except (ValueError, RecursionError):
        raise _wrong('Standard input must be one JSON object of at most 64 KiB.') from None
    body, pictures = _checked(value)
    text, now = store.as_json(body), time.time()
    with store.notebook() as db:
        session = _session(db)
        if db.execute('SELECT provider FROM lanes WHERE id = ?', (session['lane'],)).fetchone()['provider'] == 'ultimate':
            raise store.Refused('own_questions', 'Pi Durable questions appear in the bld window. Use your ask tool.')
        _keep_pictures(pictures)
        with store.write(db):
            waiting = _open(db, session['id'])
            item = next((row['id'] for row in waiting if row['body'] == text), None)
            if item is None:
                if len(waiting) >= OPEN_PER_SESSION:
                    raise store.Refused('too_many', f'{OPEN_PER_SESSION} of your questions are still open. Wait for an answer, or run: '
                                                    f'bld withdraw {waiting[0]["id"]}')
                item = store.new_id()
                revision = hashlib.sha256(f'{item}\n{text}'.encode()).hexdigest()
                db.execute("INSERT INTO items (id, revision, kind, approval_kind, lane, session, body, state, created, expires) "
                           "VALUES (?, ?, 'ask', ?, ?, ?, ?, 'open', ?, ?)",
                           (item, revision, body['approval'] and body['approval']['kind'], session['lane'], session['id'], text,
                            now, now + APPROVAL_LIFE if body['approval'] else None))
        reason = answering(db)['reason']
    print(item)
    if reason == 'on':
        print('The owner sees it now. The answer arrives as a message.')
    else:
        print('The owner sees it, but answering from the phone is off. Ask in this terminal too.')


def command_withdraw(arguments):
    if len(arguments) != 1 or not store.is_id(arguments[0]):
        raise store.Refused('usage', 'Name the question to take back: bld withdraw ID')
    with store.notebook() as db:
        session = _session(db)
        with store.write(db):
            row = db.execute("SELECT * FROM items WHERE id = ? AND kind = 'ask'", (arguments[0],)).fetchone()
            if row is None or row['session'] != session['id']:
                raise store.Refused('not_yours', 'This session asked no question with that ID. Use the ID that bld ask printed.')
            if row['state'] == 'answered':
                raise store.Refused('answered', 'The owner already answered. Read the answer with: bld read')
            db.execute("UPDATE items SET state = 'withdrawn', closed = ? WHERE id = ? AND state = 'open'", (time.time(), row['id']))
    print('The question is closed.')


# Whether the phone may answer

def health(db):
    now = answering(db)
    return [{'part': 'answers', 'state': 'working' if now['enabled'] else 'off', 'text': now['text'],
             'fix': None if now['enabled'] else 'Turn it on with: bld answers on'}]


def answering(db):
    row = db.execute('SELECT answering_until FROM switch').fetchone()
    until = row['answering_until'] if row else 0
    reason = 'on' if until > time.time() else 'expired' if until else 'off'
    return {'enabled': reason == 'on', 'since': store.stamp(until - ANSWERING_LIFE) if until else None,
            'expires_at': store.stamp(until) if until else None, 'reason': reason, 'text': _may_answer(until)}


def codex_allowed(until):
    try:
        with open(os.path.join(store.home(), 'codex-answers'), opener=store.no_wait) as file:
            return until > time.time() and file.read(64) == str(until)
    except (OSError, UnicodeError):
        return False


def _may_answer(until):
    if until <= time.time():
        return 'Your phone can read, but not answer Claude Code or Codex.'
    since, end = time.localtime(until - ANSWERING_LIFE), time.localtime(until)
    agents = 'Claude Code and local Codex permission requests' if codex_allowed(until) else 'Claude Code only'
    return f'Your phone may answer {agents} since {since.tm_mday} {time.strftime("%b, %H:%M", since)}, until {end.tm_mday} {time.strftime("%b", end)}.'


def _is_agent(arguments):
    names = arguments if os.path.basename(arguments[0]) in ('node', 'nodejs', 'bun') else arguments[:1]
    return any(os.path.basename(name) in AGENTS or name.endswith(AGENT_SCRIPTS) or '/claude/versions/' in name for name in names)


def _by_owner(db):
    """Whether a person at a terminal runs this command, as far as the running processes can tell.
    Where /proc hides the processes of other accounts (hidepid), one of those above this command, other than the first, is a no."""
    if not procs.at_a_terminal():
        return False
    known = {row['pid']: row['started'] for row in db.execute("SELECT pid, started FROM sessions WHERE state != 'ended' UNION ALL SELECT pid, started FROM starts")}
    try:
        return not any(_is_agent(words) or pid in known and procs.alive(pid, known[pid]) for pid, words in procs.above().items())
    except (OSError, ValueError):  # What cannot be found out is a no.
        return False


def _switch(db, on, codex=False):
    with store.write(db):
        until = time.time() + ANSWERING_LIFE if on else 0
        if on and codex:
            from bldlib import changes
            changes.write(os.path.join(store.home(), 'codex-answers'), str(until))
        db.execute('INSERT OR REPLACE INTO switch VALUES (1, ?)', (until,))


def allow_answers():
    """At the end of setup: ask the owner in this terminal, and switch answers on after a yes. True when they are on."""
    from bldlib import setup
    with store.notebook() as db:
        if answering(db)['enabled']:
            return True
        if not _by_owner(db):
            raise store.Refused('owner_only', 'Only the owner can switch this. In a terminal of your own, run: bld answers on')
        print('\nMay your phone answer Claude Code and local Codex permission requests for 30 days? Stop it any time with: bld answers off')
        on = setup._yes('Let it answer?', 'n')
        if on:
            _switch(db, True, codex=True)
    return on


def command_answers(arguments):
    if arguments not in ([], ['on'], ['off']):
        raise store.Refused('usage', 'Run: bld answers on, or: bld answers off')
    if arguments:
        from bldlib import setup
        setup._only_owner(f'bld answers {arguments[0]}')
    with store.notebook() as db:
        if arguments:
            _switch(db, arguments == ['on'], codex=True)
        state = answering(db)
    print(state['text'], 'Stop it with: bld answers off' if state['enabled'] else 'Allow it for 30 days with: bld answers on')


# What the owner sees and answers

def _reachable(row):
    """Whether the session that asked still runs. `row` has the session's fields beside the item's."""
    return row['session_state'] not in (None, 'ended') and procs.alive(row['pid'], row['started'])


ITEM = ('SELECT items.*, sessions.state AS session_state, sessions.pid, sessions.started, sessions.seen AS session_seen '
        "FROM items LEFT JOIN sessions ON sessions.id = items.session WHERE items.kind = 'ask' AND ")


def _host(name):
    return re.sub('[^A-Za-z0-9._-]', '-', name).strip('-._') or 'computer'


def _qid(row, host):
    # The middle part must never look like a session ID: the window takes those for questions of a terminal.
    return f'{_host(host)}:ask:{row["id"]}'


def _declared(approval):
    return f'{approval["action"]}\nTarget: {approval["target"]}\nWay back: {approval["way_back"]}'


def asked(db, item_id):
    """The questions as plain text, to quote above their answer."""
    row = db.execute("SELECT body FROM items WHERE id = ? AND kind = 'ask'", (item_id,)).fetchone()
    if row is None:
        return ''
    body = json.loads(row['body'])
    texts = [question['question'] for question in body['questions']]
    lines = texts if len(texts) == 1 else [f'{at}. {text}' for at, text in enumerate(texts, 1)]
    return '\n'.join(([_declared(body['approval'])] if body['approval'] else []) + lines)


def _card(row, lane, reachable):
    body = json.loads(row['body'])
    before = [] if reachable else ['The lane that asked has ended, so an answer cannot reach it. Open that same chat again to answer here, '
                                   'or tell another lane.']
    if body['context']:
        before.append(body['context'])
    questions = [{'header': '', 'question': question['question'], 'multiSelect': question['multiSelect'], 'pictures': [],
                  'options': [{name: option[name] for name in ('label', 'description', 'recommended', 'picture')}
                              for option in question['options']]} for question in body['questions']]
    questions[0]['question'] = '\n\n'.join(before + [questions[0]['question']])
    approval = body['approval'] and {'categories': [body['approval']['kind']], 'action': _declared(body['approval'])}
    # The id keeps the computer's first name. `host` is its name now, as in the lane list, or the window finds no lane for the card.
    return {'qid': _qid(row, lane['host']), 'host': lanes._host_now(), 'lane': lanes.label(lane), 'tmux': None,
            'lane_id': row['lane'], 'session_id': row['session'],
            'opened_at': store.stamp(row['created']), 'delivery': 'ready' if reachable else 'terminal', 'revision': row['revision'],
            'truncated': False, 'comments': True, 'prototype': None, 'approval': approval, 'questions': questions}


def cards(db):
    """The open questions, newest first. The window looks every few seconds, so old things are cleared here too."""
    store.tidy(db)
    _forget_pictures(db)
    shown, ended = [], []
    # The window reads at most 1 MiB, which 25 of the longest questions fit in.
    for row in db.execute(ITEM + "items.state = 'open' ORDER BY items.created DESC LIMIT 25").fetchall():
        reachable = _reachable(row)
        if not reachable and max(row['session_seen'] or 0, row['created']) < time.time() - ENDED_SHOWN:
            ended.append(row['id'])
            continue
        shown.append(_card(row, db.execute('SELECT * FROM lanes WHERE id = ?', (row['lane'],)).fetchone(), reachable))
    if ended:
        with store.write(db):
            for item in ended:
                db.execute("UPDATE items SET state = 'ended', closed = ? WHERE id = ? AND state = 'open'", (time.time(), item))
    return shown


def answered(db):
    rows = db.execute('SELECT items.*, answers.choices, answers.words, answers.created AS sent FROM answers '
                      "JOIN items ON items.id = answers.item WHERE items.kind = 'ask' ORDER BY answers.created DESC LIMIT 20").fetchall()
    shown = []
    for row in rows:
        lane = db.execute('SELECT * FROM lanes WHERE id = ?', (row['lane'],)).fetchone()
        given = zip(json.loads(row['body'])['questions'], json.loads(row['choices']), json.loads(row['words']))
        shown.append({'qid': _qid(row, lane['host']), 'host': lanes._host_now(), 'lane': lanes.label(lane), 'at': store.stamp(row['sent']),
                      'answers': [{'question': question['question'], 'selected': [question['options'][at]['label'] for at in chosen],
                                   'other': words or ''} for question, chosen, words in given]})
    return shown


def _clean(words):
    return ''.join(one for one in words if not store.hides(one)).strip()


def _fits(body, choices, words):
    """Whether the answer has one listed choice, or several where that is allowed, or the owner's own words, for each question."""
    questions = body['questions']
    if not all(isinstance(each, list) and len(each) == len(questions) for each in (choices, words)):
        return False
    for question, chosen, said in zip(questions, choices, words):
        if said is not None and not isinstance(said, str):
            return False
        if not isinstance(chosen, list) or any(type(at) is not int or not 0 <= at < len(question['options']) for at in chosen):
            return False
        if chosen != sorted(set(chosen)) or len(chosen) > 1 and not question['multiSelect']:
            return False
        if not chosen and (body['approval'] or not _clean(said or '')):
            return False
    return True


def _answer_text(body, choices, words, expires):
    parts = []
    for at, (question, chosen, said) in enumerate(zip(body['questions'], choices, words), 1):
        lines = [f'Chosen: {question["options"][one]["label"]}' for one in chosen]
        if _clean(said or ''):
            lines.append(('Comment: ' if chosen else 'In their own words: ') + _clean(said))
        if len(body['questions']) > 1:
            lines[0] = f'{at}. {lines[0]}'
        parts.append('\n'.join(lines))
    text = '\n'.join(parts)
    if body['approval']:
        if body['questions'][0]['options'][choices[0][0]]['approves']:
            return f'Approved, {ONLY_BLD_SAYS}, until {store.stamp(expires)}. After that it does not count: ask again.\n{text}'
        return f'Not approved.\n{text}'
    return text


def _state(row):
    if row['state'] == 'open' and row['expires'] is not None and row['expires'] <= time.time():
        return 'expired'
    return row['state']


CLOSED = {'answered': 'This question was already answered.', 'withdrawn': 'The lane took this question back.',
          'expired': 'This question expired. Ask the lane to send it again.', 'ended': 'The lane that asked has ended.'}


def _is_actor(actor):
    return isinstance(actor, str) and actor.strip() and len(actor.encode('utf-8', 'replace')) <= 256 and not store.hides(actor)


def answer(db, item_id, revision, key, choices, words, actor):
    """Store the owner's answer once and send it to the session that asked. `choices` holds the chosen places for each
    question and `words` a comment, own words or None. Everything it will not take is a `store.Refused`."""
    from bldlib import caller, messages
    if caller.who() is None:
        raise store.Refused('forbidden', 'Only the owner can answer, in the bld window. If you are the owner, run: bld check')
    if not isinstance(key, str) or not KEY.fullmatch(key) or not _is_actor(actor):
        raise store.Refused('invalid_request', 'This answer is not in the form the window sends. Reload the page.')
    with store.write(db):
        first = db.execute('SELECT * FROM answers WHERE key = ?', (key,)).fetchone()
        if first is not None:
            same = (first['item'], first['revision'], first['actor'], first['choices'], first['words'])
            if same != (item_id, revision, actor, store.as_json(choices), store.as_json(words)):
                raise store.Refused('key_conflict', 'Another answer was already sent with this key. Reload the page.')
            return {'item': item_id, 'at': store.stamp(first['created'])}
        row = db.execute(ITEM + 'items.id = ?', (item_id,)).fetchone()
        if row is None:
            raise store.Refused('unknown_qid', 'This question is gone. Reload the page.')
        if _state(row) != 'open':
            raise store.Refused('already_settled', CLOSED[_state(row)])
        if answering(db)['reason'] != 'on':
            raise store.Refused('host_unavailable', 'Answering from the phone is off. In a terminal on this computer, run: bld answers on')
        if not _reachable(row):
            raise store.Refused('terminal_only', 'The lane that asked has ended, so nothing was sent. Open that same chat again, then answer.')
        if revision != row['revision']:
            raise store.Refused('stale_card', 'This question changed. Reload the page and choose again.')
        body = json.loads(row['body'])
        if not _fits(body, choices, words):
            raise store.Refused('invalid_selection', 'Choose one of the listed answers, or write your own where the question takes one.')
        try:
            size = sum(len(said.encode('utf-8')) for said in words if said is not None)
        except UnicodeError:
            raise store.Refused('invalid_selection', 'The answer contains an incomplete character. Type it again.') from None
        if size > ANSWER_BYTES or any(len(said or '') > COMMENT_LIMIT for said in words):
            raise store.Refused('too_long', 'Each comment may have 8,000 characters, and all comments together may use 16 KiB of UTF-8. Shorten the answer.')
        now = time.time()
        message = messages.save(db, 'owner_answer', _answer_text(body, choices, words, row['expires']), row['lane'],
                                to_session=row['session'], item=item_id, repeat_key='answer ' + item_id)
        db.execute('INSERT INTO answers (key, item, revision, actor, choices, words, created) VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (key, item_id, revision, actor, store.as_json(choices), store.as_json(words), now))
        db.execute("UPDATE items SET state = 'answered', closed = ? WHERE id = ?", (now, item_id))
    try:
        messages.wake(db, message)
    except Exception as error:  # The answer is stored and waits; saying that it failed would be untrue.
        store.note_error('answer', error)
    return {'item': item_id, 'at': store.stamp(now)}


# What the window calls: compat/lane-question VERB, with one JSON line on standard input

ERRORS = ('forbidden', 'invalid_request', 'key_conflict', 'unknown_qid')


def _request(*names, limit=65536):
    try:
        given = sys.stdin.buffer.read(limit + 1)
        request = json.loads(given.decode('utf-8')) if len(given) <= limit else None
    except (ValueError, RecursionError):
        request = None
    if not isinstance(request, dict) or any(name not in request for name in names):
        raise store.Refused('invalid_request', 'This request is not in the form the window sends. Reload the page.')
    return request


def _item(db, qid):
    """The item a window's name for it means."""
    found = re.fullmatch('[A-Za-z0-9._-]+:ask:([0-9A-Z]{26})', qid) if isinstance(qid, str) else None
    row = found and db.execute("SELECT * FROM items WHERE id = ? AND kind = 'ask'", (found[1],)).fetchone()
    if not row:
        raise store.Refused('unknown_qid', 'This question is gone. Reload the page.')
    return row


def _settlement(row):
    state = _state(row)
    if state == 'open':
        return None
    return {'route': 'expired' if state == 'expired' else 'inbox', 'actor': 'system', 'at': store.stamp(row['closed'] or row['expires']),
            'reason': {'withdrawn': 'cancelled', 'ended': 'session_end'}.get(state, state)}


def _window_picture(db):
    request = _request('qid', 'hash')
    row = _item(db, request['qid'])
    named = next((one for one in _pictures(json.loads(row['body'])) if one['hash'] == request['hash']), None)
    if named is None or _state(row) != 'open':
        raise store.Refused('unknown_picture', 'No open question shows this picture. Reload the page.')
    try:
        with open(os.path.join(_picture_folder(), named['hash']), 'rb') as file:
            data = file.read()
    except FileNotFoundError:
        data = b''
    if hashlib.sha256(data).hexdigest() != named['hash']:
        raise store.Refused('picture_missing', 'This picture is gone. Ask the lane to send the question again.')
    return {'v': 3, 'qid': request['qid'], 'hash': named['hash'], 'type': named['type'], 'data': base64.b64encode(data).decode()}


def _window_answer(db):
    request = _request('qid', 'revision', 'key', 'actor', 'selections', 'comments', 'confirmed', limit=ANSWER_REQUEST)
    reply = {'v': 2, 'qid': request['qid'], 'key': request['key'], 'actor': request['actor']}
    row = None
    try:
        if 'confirmation' in request:
            raise store.Refused('confirm_off', 'This bld takes no face or fingerprint scans. Send the answer without one.')
        if request['confirmed'] is not True:
            raise store.Refused('invalid_request', 'This answer was not confirmed. Reload the page.')
        row = _item(db, request['qid'])
        result = answer(db, row['id'], request['revision'], request['key'], request['selections'], request['comments'], request['actor'])
        return {**reply, 'at': result['at'], 'decision': 'accepted', 'code': 'answered', 'settlement': None}
    except store.Refused as error:
        if error.code in ERRORS:
            raise
        code = 'answer_too_long' if error.code == 'too_long' else error.code
        final = _settlement(_item(db, request['qid'])) if row is not None else None
        return {**reply, 'at': store.stamp(time.time()), 'decision': 'refused', 'code': code, 'settlement': final, 'text': str(error),
                **({'host': socket.gethostname()} if code == 'confirm_off' else {})}


def _window(db, verb, rest):
    if verb == 'cards' and not rest:
        return {'v': 3, 'generated_at': store.stamp(time.time()), 'cards': cards(db)}
    if verb == 'answered' and not rest:
        return {'v': 1, 'answered': answered(db)}
    if verb == 'picture' and not rest:
        return _window_picture(db)
    if verb == 'answer' and not rest:
        return _window_answer(db)
    if verb == 'confirm' and not rest:
        return {'v': 2, 'decision': 'refused', 'code': 'confirm_off', 'host': socket.gethostname(), 'settlement': None,
                'text': 'This bld takes no face or fingerprint scans. Send the answer without one.'}
    if verb == 'state' and len(rest) == 1:
        row, since = _item(db, rest[0]), answering(db)['since']
        final = _settlement(row)
        if final:
            return {'v': 2, 'qid': rest[0], 'state': 'settled', 'settlement': final, 'since': since}
        return {'v': 2, 'qid': rest[0], 'state': 'open', 'since': since, 'revision': row['revision'], 'delivery': 'ready'}
    if verb == 'admission' and len(rest) == 2:
        stored = db.execute('SELECT 1 FROM answers WHERE actor = ? AND key = ?', tuple(rest)).fetchone()
        return {'v': 2, 'admission': 'admitted' if stored else 'not_admitted'}
    if [verb, *rest] == ['delegate', 'status']:
        return {'v': 2, **answering(db)}
    raise store.Refused('invalid_request', 'Only the bld window uses this file. To let your phone answer Claude Code, run: bld answers on')


def for_window(arguments):
    from bldlib import computers
    if arguments[:1] == ['close-key']:  # As `close` in owner.py: it only reports what is recorded.
        arguments = ['admission', *arguments[1:]]
    try:
        with store.notebook() as db:
            reply = computers.question(arguments, lambda: _window(db, arguments[0] if arguments else '', arguments[1:]))
        if store.unsure and arguments == ['answer'] and 'error' not in reply and reply.get('decision') != 'refused':
            reply = {'v': 2, 'error': 'unavailable', 'text': 'Not confirmed: the disk did not confirm it. Look at the question again before you send it once more. Run: bld check'}
    except store.Refused as error:
        reply = {'v': 2, 'error': error.code, 'text': str(error)}
    except Exception as error:
        store.note_error('lane-question', error)
        reply = {'v': 2, 'error': 'unavailable', 'text': 'bld could not read its notebook. Run: bld check'}
    print(store.as_json(reply))
    return 2 if 'error' in reply else 0
