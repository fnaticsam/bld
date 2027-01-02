"""What the owner says from the window: a message to one session, or words of a lane passed on to another."""
import argparse
import json
import os
import re
import sys

from bldlib import caller, lanes, messages, store, terminal
from bldlib.store import Refused

KEY = re.compile('[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
SESSION = re.compile('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}')
NAME = re.compile('[0-9A-Za-z_:.-]{1,128}')
ACTOR = re.compile(r'ultimate:[^\s\0-\x1f\x7f]{1,247}')  # The login the window has checked.
FORBIDDEN = Refused('forbidden', "Only bld's own window can write as the owner. Open the window on your phone.")
INVALID = Refused('invalid_request', 'The request is not in the form bld reads. Update bld, then run: bld check')
STATES = {'waiting': 'queued', 'woken': 'queued', 'answered': 'read'}


def _text(value, needed=True):
    if value is None and not needed:
        return None
    if not isinstance(value, str) or not value.strip() or store.hides(value):
        raise Refused('invalid_text', 'The text is empty or holds a hidden character. Type it again.')
    return value


def _lane(db, name):
    """The lane's id. The window knows an Ultimate lane by its project folder."""
    if not name.startswith('ultimate:/'):
        return name
    row = db.execute("SELECT id FROM lanes WHERE provider = 'ultimate' AND folder = ?", (os.path.realpath(name[9:]),)).fetchone()
    return row and row['id']


def _gemini(db, lane):
    row = db.execute('SELECT provider, port FROM lanes WHERE id = ?', (lane,)).fetchone()
    return row and lanes.agent_of(row) == 'gemini'


def tell(db, session, text, actor, key, source=None, note=None, *, gemini_lane=None):
    """Save the owner's own message for one session, or a forward: `text` are then the quoted words, `source` says
    where they stood ({'lane', 'session', 'writer'}) and `note` is what the owner adds."""
    who = caller.who()
    if who is None or gemini_lane and who != 'window':
        raise FORBIDDEN
    if not (all(isinstance(one, str) for one in (session, actor, key)) and KEY.fullmatch(key)
            and (SESSION if source is None else NAME).fullmatch(session) and ACTOR.fullmatch(actor)) or note is not None and source is None:
        raise INVALID
    if source is not None and isinstance(text, str):  # Quoted words may hold anything: a mark shows where something hid.
        text = store.shown(text.replace('\r\n', '\n'))
    text, note = _text(text), _text(note, needed=False)
    if source is not None:
        if not isinstance(source, dict) or not all(isinstance(source.get(name), str) for name in ('lane', 'session')):
            raise INVALID
        known = db.execute('SELECT lane FROM sessions WHERE id = ?', (source['session'],)).fetchone()
        lane = known['lane'] if known else _lane(db, source['lane'])
        if _gemini(db, lane):
            raise Refused('gemini', 'Copy the words from Gemini yourself.')
        stranger = lane is None  # An Ultimate that bld does not know. Nothing the window says about it can be proved.
        if stranger:
            lane = store.shown(source['lane'])[:1024]
        elif not NAME.fullmatch(lane):
            raise INVALID
        if not NAME.fullmatch(source['session']):
            raise INVALID
        writer = 'unknown' if stranger else source.get('writer')
        # The window can only guess who wrote a line. The notebook knows what the owner sent.
        if writer == 'owner' and not db.execute("SELECT 1 FROM messages WHERE sender = 'owner' AND to_session = ? AND text = ?",
                                                (source['session'], text)).fetchone():
            writer = 'unknown'
        source = {'lane': lane, 'session': source['session'],
                  'writer': writer if writer in ('owner', 'another agent') else 'unknown'}
    sender, repeat = 'forwarded' if source else 'owner', 'owner:' + key
    if gemini_lane:
        session = 'gemini:' + session
    first = db.execute('SELECT * FROM messages WHERE repeat_key = ?', (repeat,)).fetchone()
    if first is not None:
        if gemini_lane and first['to_lane'] != gemini_lane:
            raise Refused('key_conflict', 'That key was used in another lane. Send this one again.')
        if (first['sender'], first['to_session'], first['text'], first['note'], first['source_session']) != (
                sender, session, text, note, source and source['session']):
            raise Refused('key_conflict', 'That key was used for another message. Send this one again.')
        store.force()  # The first try may have stopped at this.
        return {'id': first['id'], 'state': first['state'], 'reason': first['reason']}
    target = gemini_lane
    if not target:
        row = db.execute('SELECT lane FROM sessions WHERE id = ?', (session,)).fetchone()
        running = row and lanes.live(db, row['lane'])
        if not running:
            raise Refused('lane_gone', 'That session has ended. Write to the lane as it is now.')
        if running['id'] != session:
            raise Refused('session_changed', 'Another session runs in that lane now. Read its chat first.')
        target = row['lane']
    with store.write(db):
        if not terminal.answering(db):
            raise Refused('switched_off', 'Answering from the phone is off. Run in a terminal: bld answers on')
        message = messages.save(db, sender, text, target, to_session=session, source=source, note=note, repeat_key=repeat)
    return {'id': message, **messages.wake(db, message)}


def _refused(error):
    # The window's readiness test ends here, and learns from `knows` that it may send a forward.
    knows = {'knows': ['forwarded', 'forwarded_ultimate']} if error is INVALID else {}
    return {'v': 1, 'result': 'refused', 'code': error.code, 'reason': str(error), **knows}


def _sent(result):
    state = STATES.get(result['state'], result['state'])
    return {'v': 1, 'result': 'sent' if state == 'read' else state if state in ('queued', 'sent') else 'unknown', 'id': result['id']}


def _print(work):
    maybe = {'v': 1, 'result': 'unknown', 'reason': 'It may or may not have arrived. Run: bld check'}
    try:
        with store.notebook() as db:
            result = work(db)
        if store.unsure and result.get('result') in ('sent', 'queued'):
            result = maybe
    except Refused as error:
        result = _refused(error)
    except (RecursionError, UnicodeDecodeError):
        result = _refused(INVALID)
    except Exception as error:
        store.note_error('window', error)
        result = maybe
    print(store.as_json(result))
    return 0


def command_tell(arguments):
    """One JSON object on standard input: session, text, actor, key, and for a forward `forwarded` and maybe `note`."""
    def work(db):
        if not caller.allowed():
            raise FORBIDDEN
        try:
            given = json.loads(sys.stdin.buffer.read(256 * 1024))
        except ValueError:
            raise INVALID from None
        if arguments or not isinstance(given, dict) or not {'session', 'text', 'actor', 'key'} <= set(given) or (
                set(given) - {'session', 'text', 'actor', 'key', 'forwarded', 'note'}):
            raise INVALID
        return _sent(tell(db, given['session'], given['text'], given['actor'], given['key'], given.get('forwarded'), given.get('note')))
    return _print(work)


# --- compat/lane-message: what the window calls today -------------------------------------------------------------

class _Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise INVALID


def _parse(arguments):
    parser = _Arguments(add_help=False, allow_abbrev=False)
    parser.add_argument('verb', choices=('cards', '_cards', 'send', 'confirm', 'status', 'close'))
    for name in ('actor', 'lane', 'session', 'key', 'prompt', 'permission', 'revision', 'approves'):
        parser.add_argument('--' + name)
    parser.add_argument('--codex', action='store_true')
    parser.add_argument('--confirmed', action='store_true')
    parser.add_argument('--forwarded', action='store_true')
    return parser.parse_args(arguments)


def _forward(db, asked):
    """Standard input holds {"v": 1, "text", "note", "source": {"lane", "session", "writer"}}."""
    if not caller.allowed():  # Not for main.
        raise FORBIDDEN
    try:
        given = json.loads(sys.stdin.buffer.read(256 * 1024))
    except ValueError:
        raise INVALID from None
    if not isinstance(given, dict) or set(given) != {'v', 'text', 'note', 'source'} or given['v'] != 1 or given['source'] is None:
        raise INVALID
    lane, session = _lane(db, asked.lane), asked.session
    if lane != asked.lane:
        first = db.execute('SELECT to_session AS id FROM messages WHERE repeat_key = ? AND to_lane = ?', ('owner:' + asked.key, lane)).fetchone()
        running = first or lane and lanes.live(db, lane)  # A repeat gets its first result, also after the lane ended.
        session = running and running['id']
    row = db.execute('SELECT lane FROM sessions WHERE id = ?', (session,)).fetchone()
    if row is None or row['lane'] != lane:
        raise Refused('lane_gone', 'That lane is not running. Start it, then forward again.')
    return _sent(tell(db, session, given['text'], asked.actor, asked.key, given['source'], given['note'] or None))


def _send(db, asked):
    if caller.who() is None:
        raise FORBIDDEN
    about = asked.prompt or asked.permission
    if (not all((asked.actor, asked.lane, asked.session, asked.key)) or not KEY.fullmatch(asked.key)
            or not ACTOR.fullmatch(asked.actor)
            or bool(about) != bool(asked.revision)
            or sum(map(bool, (asked.prompt, asked.permission, asked.approves, asked.forwarded))) > 1):
        raise INVALID
    if asked.approves or asked.confirmed or asked.verb == 'confirm':  # bld has no scan, so nothing counts as scanned.
        raise Refused('confirm_off', 'Approving by a scan of your face or finger is not part of bld. Nothing was sent.')
    gemini = _gemini(db, asked.lane)
    if gemini and (about or asked.forwarded):
        raise Refused('gemini', 'Send a note only. Answer questions and permissions in Gemini itself.')
    if asked.forwarded:
        return _forward(db, asked)
    if not SESSION.fullmatch(asked.session) or not NAME.fullmatch(asked.lane):  # To Ultimate only a forward goes this way.
        raise INVALID
    given = sys.stdin.buffer.read(64 * 1024 + 1)
    if len(given) > 64 * 1024:
        raise Refused('too_long', 'That text is too long. Shorten it.')
    text = given.decode('utf-8')
    if gemini:
        return _sent(tell(db, asked.session, text.rstrip('\n'), asked.actor, asked.key, gemini_lane=asked.lane))
    if about:
        return {'v': 1, **terminal.answer(db, about, 'question' if asked.prompt else 'permission', asked.revision, asked.lane,
                                          asked.session, asked.actor, asked.key, text)}
    row = db.execute('SELECT lane FROM sessions WHERE id = ?', (asked.session,)).fetchone()
    if row is None or row['lane'] != asked.lane:
        raise Refused('lane_gone', 'That session has ended. Write to the lane as it is now.')
    return _sent(tell(db, asked.session, text.rstrip('\n'), asked.actor, asked.key))


def _status(db, key):
    given = db.execute('SELECT items.* FROM answers JOIN items ON items.id = item WHERE key = ?', (key,)).fetchone()
    if given is not None:
        return {'v': 1, 'id': given['id'], 'state': terminal.standing(db, given)}
    row = db.execute('SELECT * FROM messages WHERE repeat_key = ?', (f'owner:{key}',)).fetchone()
    if row is None:
        return {'v': 1, 'id': None, 'state': 'unknown'}
    state = STATES.get(row['state'], row['state'])
    return {'v': 1, 'id': row['id'], 'state': state, **({'reason': row['reason']} if state == 'refused' else {})}


def window(arguments):
    """The entry of compat/lane-message."""
    from bldlib import computers

    def here(db, asked):
        if asked.verb == 'cards':
            return terminal.cards(db, codex=asked.codex)
        if asked.verb == '_cards':
            return {'v': 1, 'permissions': terminal.open_permissions(db)}
        return _status(db, asked.key) if asked.verb == 'status' else _send(db, asked)

    def work(db):
        asked = _parse(arguments)
        if asked.verb == 'close':  # The window's last look at a key. It only reports what is recorded, and closes nothing.
            asked.verb = 'status'
        return computers.message(asked, lambda: here(db, asked))
    return _print(work)
