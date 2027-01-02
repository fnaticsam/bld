"""What another computer says, before anybody here sees it. A stranger wrote it, and it may lie.

The shapes below name every field that may come through, and how. A field that no shape names does not exist. This file asks nobody,
writes nothing and knows no key: bldlib/computers.py does that.
"""
import base64
import datetime
import hashlib
import re

from bldlib import store
from bldlib.lanes import READ_ONLY

DAY, OLD = 86400, 60  # Seconds. After OLD without a reading a computer does not answer, after DAY its questions go.
LANES = 100  # Of each computer.
ROOM, STUBS = 1000 * 1000, 100 * 1000  # The window reads 1 MiB of cards. The last part is kept for cards without their text.
UUID = re.compile('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}')
WORD, HASH, ITEM = re.compile('[0-9A-Za-z_-]{1,64}'), re.compile('[0-9a-f]{64}'), re.compile('[^:]{1,255}:ask:([0-9A-Z]{26})')
KINDS = 'prompts', 'in_terminal', 'permissions'


class Odd(Exception):
    """It does not have the shape it must have."""


# Each of these takes a value and gives what may be shown, or raises Odd.

def need(right, value=None):
    if not right:
        raise Odd
    return value


def fields(**shape):
    return lambda value: {name: one(value.get(name)) for name, one in need(isinstance(value, dict), shape).items()}


def many(one, most, least=0):
    return lambda value: [one(each) for each in need(isinstance(value, list) and least <= len(value) <= most, value)]


def those(one, value, most):
    """The ones that fit. The others are left out."""
    found = []
    for each in value[:most] if isinstance(value, list) else []:
        try:
            found.append(one(each))
        except Odd:
            pass
    return found


def perhaps(one, other=None):
    def check(value):
        try:
            return one(value)
        except Odd:
            return other
    return check


def empty_or(one):
    return lambda value: None if value is None else one(value)


def always(this):
    return lambda value: this


def like(pattern):
    return lambda value: need(isinstance(value, str) and pattern.fullmatch(value), value)


def one_of(*known):
    return lambda value: need(isinstance(value, str) and value in known, value)


def number(least, most):
    return lambda value: need(type(value) is int and least <= value <= most, value)


def yes(value):
    return value is True


def words(most=20000, least=0):
    """Text as it is, with a visible mark for each hidden character."""
    return lambda value: store.shown(need(isinstance(value, str) and least <= len(value.strip()) and len(value) <= most, value))


def name(most=100):
    """One line, as the window cleans a name. Not when nothing is left, and not when it cannot be written."""
    def check(value):
        shown = re.sub('[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ufeff]', ' ', need(isinstance(value, str), value)).strip()[:most].strip()
        return need(shown and not re.search('[\ud800-\udfff]', shown), shown)
    return check


def when(value):
    try:
        datetime.datetime.strptime(like(re.compile(r'(?a:\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{3})?Z)'))(value)[:19], '%Y-%m-%dT%H:%M:%S')
    except ValueError:
        raise Odd from None
    return value


def same(shown, said):
    """Whether nothing in the shown text had to be replaced."""
    if isinstance(shown, dict) and isinstance(said, dict):
        return all(same(one, said.get(key)) for key, one in shown.items())
    if isinstance(shown, list) and isinstance(said, list):
        return all(map(same, shown, said))
    return not isinstance(shown, str) or not isinstance(said, str) or shown == said


word = like(WORD)
STATE = perhaps(one_of('working', 'waiting', 'idle', 'offline'), 'unknown')
LANE = fields(id=word, name=name(), agent=perhaps(one_of('claude', *READ_ONLY)), state=STATE, task=perhaps(name(240)), last_activity=perhaps(when), workers=always(None),
              session_id=perhaps(like(UUID)), thread_id=perhaps(like(UUID)), questions=perhaps(number(0, 999)), deaf_reason=perhaps(word), deaf_since=perhaps(when))
ULTIMATE = fields(id=word, name=name(), agent=always('ultimate'), state=STATE, task=always(None), last_activity=always(None), workers=always(None))
KIND_OF_PICTURE = one_of('image/png', 'image/jpeg', 'image/webp')
PICTURE = fields(hash=like(HASH), type=KIND_OF_PICTURE, width=number(1, 99999), height=number(1, 99999), alt=words())
APPROVAL = fields(categories=many(words(100), 8), action=words())
OPTIONS = many(fields(label=words(least=1), description=words(), recommended=yes, picture=empty_or(PICTURE)), 64, 1)
CARD = fields(lane=name(), tmux=always(None), opened_at=when, delivery=perhaps(one_of('ready'), 'terminal'), terminal_only=empty_or(perhaps(word, 'unknown')), revision=perhaps(like(HASH)), truncated=always(False), comments=yes,
              prototype=always(None), approval=empty_or(APPROVAL),
              questions=many(fields(header=always(''), question=words(), multiSelect=yes, pictures=always([]), options=OPTIONS), 64, 1))
ANSWERED = fields(lane=name(), at=when, answers=many(fields(question=words(), selected=many(words(), 64), other=words()), 64))
WAITS = {'id': word, 'session': like(UUID), 'revision': word, 'opened': when}  # What all that waits in a terminal has.
CHOICES = many(fields(label=words(least=1), description=perhaps(words(), ''), preview=perhaps(words(), '')), 64, 1)
WAITING = {
    'in_terminal': fields(**WAITS, lane=perhaps(word), terminal_only=perhaps(word, 'unknown')),
    'prompts': fields(**WAITS, lane=word, questions=many(fields(header=words(), question=words(), multiSelect=yes, options=CHOICES), 64, 1)),
    'permissions': fields(**WAITS, lane=word, tool=words(200), folder=empty_or(words()), fields=empty_or(many(fields(name=words(), text=words()), 100)), terminal_only=empty_or(perhaps(word, 'unknown')),
                          helper=perhaps(name()), held=yes, warning=always(None), warning_known=always(False), blocks_at=always(None))}
ENDED = fields(id=word, how=perhaps(word, 'unknown'))
SETTLED = fields(route=perhaps(one_of('expired', 'superseded'), 'inbox'), actor=always('system'), at=perhaps(when), reason=perhaps(word, 'unknown'))
QUESTION_STATE = fields(state=one_of('open', 'settled'), since=perhaps(when), revision=perhaps(like(HASH)), delivery=perhaps(one_of('ready'), 'terminal'),
                        terminal_only=empty_or(perhaps(word, 'unknown')), settlement=empty_or(SETTLED))
STATUS = fields(id=empty_or(word), state=one_of('unknown', 'queued', 'sent', 'read', 'withdrawn', 'expired', 'refused', 'answered_in_terminal', 'timed_out'))
CHAT = fields(state=one_of('read', 'empty'), identity=like(re.compile('[ -~]{1,200}')), busy=yes, size=perhaps(number(0, 1 << 50)), start=perhaps(number(0, 1 << 50)),
              data=perhaps(like(re.compile('[A-Za-z0-9+/=]*'))))


# What is kept of an answer. `here` is the name that this computer gave the other one.

def lanes(here, said):
    found = {}
    for row in [*those(LANE, said.get('lanes'), 1000), *those(ULTIMATE, said.get('ultimates'), 100)]:
        if row.get('agent') in READ_ONLY and (row['session_id'] != row['thread_id'] or row['state'] == 'offline'):
            row.update(session_id=None, thread_id=None)
        found.setdefault(row['id'], {**row, 'id': f'{here}:{row["id"]}', 'host': here, 'project': f'computer/{here}'})
    return list(found.values())


def shortened(rows):
    """What is kept of a list. When it is too long, the lanes that wait for somebody stay in, and the sessions of the others are known."""
    if len(rows) > LANES:
        rows = sorted(rows, key=lambda row: row['state'] != 'waiting')
    return {'lanes': rows[:LANES], 'more': len(rows[LANES:]), 'cut': [row['session_id'] for row in rows[LANES:] if row.get('session_id') and row.get('agent') not in READ_ONLY]}


def cards(here, said):
    """A card that cannot be shown keeps its place without its text. The window counts those."""
    found = {}
    for card in said['cards'][:25] if isinstance(said.get('cards'), list) else []:
        item = ITEM.fullmatch(str(card.get('qid'))) if isinstance(card, dict) else None
        if not item:
            continue
        about = {'qid': f'{here}:ask:{item[1]}'}
        try:
            shown = CARD(card)
        except Odd:
            shown = None
        if shown and (not shown['revision'] or shown['approval'] and not same(shown, card)):  # What was hidden cannot be approved.
            shown['delivery'] = 'terminal'
        if shown:
            if lane := perhaps(word)(card.get('lane_id')):
                shown['lane_id'] = f'{here}:{lane}'
            if session := perhaps(like(UUID))(card.get('session_id')):
                shown['session_id'] = session
        found.setdefault(about['qid'], {**about, 'host': here, **shown} if shown else about)
    return list(found.values())


def _waits(kind, card):
    """(what may be shown, why only its own terminal has the whole). Without its text when that has another shape: it still waits."""
    need(isinstance(card, dict))
    for given in card, {**card, 'tool': str(card.get('tool'))[:200], 'folder': None, 'fields': None, 'terminal_only': 'too_long'}:
        shown = perhaps(WAITING[kind])(given)
        if shown:
            return shown, None if same(shown, given) else 'hidden_text'
    return fields(**WAITS, lane=perhaps(word))(card), 'too_long'


def waiting(here, said, sessions, showed, cut=()):
    """What waits in its terminals: only for sessions in its own list, and endings only of what it showed before."""
    report = {kind: [] for kind in KINDS}
    for kind in KINDS:
        for shown, why in those(lambda card: _waits(kind, card), said.get(kind), 25):
            if shown['session'] in cut:
                why = why or 'not_listed'
            elif shown['session'] not in sessions:
                continue
            shown['host'] = here
            if lane := shown.pop('lane', None):
                shown['lane'] = f'{here}:{lane}'
            if why:  # Nobody can say yes to what was hidden.
                report['in_terminal'].append(bare(shown, why))
            else:
                report[kind].append(shown)
    open_now = {card['id'] for each in report.values() for card in each}
    return {**report, 'ended': [one for one in those(ENDED, said.get('ended'), 100) if one['id'] in showed and one['id'] not in open_now]}


def bare(card, why):
    """What waits, without its text: its own terminal must answer it."""
    return {**{key: card[key] for key in ('id', 'host', 'session', 'revision', 'opened', 'lane') if key in card}, 'terminal_only': why}


def answered(here, said):
    def one(value):
        return {**ANSWERED(value), 'qid': f'{here}:ask:{need(ITEM.fullmatch(str(value.get("qid"))), str(value.get("qid"))).rpartition(":")[2]}', 'host': here}
    return those(one, said.get('answered'), 20)


def picture(said, wanted):
    """Only the picture that the card named, by its hash."""
    try:
        data = base64.b64decode(said.get('data'), validate=True)
    except (TypeError, ValueError):
        data = b''
    return {'type': KIND_OF_PICTURE(said.get('type')), 'data': base64.b64encode(need(hashlib.sha256(data).hexdigest() == wanted, data)).decode()}


def chat(said, session, lead='claude'):
    if said.get('state') in ('none', 'missing') or (lead == 'gemini' and said.get('state') == 'large'):
        return {'state': said['state']}
    shown = CHAT(said)
    need(shown['identity'].split(':')[0] == session)
    need(shown['state'] == 'empty' or None not in shown.values())
    if lead in READ_ONLY and said.get('busy') is None:
        shown['busy'] = None
    return shown if shown['state'] == 'read' else {key: shown[key] for key in ('state', 'identity', 'busy')}


# Joined with this computer's own answer. `kept` is the last reading of one computer: {'at', ...}.

def age(kept, now):
    """Seconds since that reading. A clock that was set back makes it old too."""
    passed = now - kept['at'] if isinstance(kept.get('at'), (int, float)) else -1
    return passed if passed >= 0 else DAY + 1


def size(value):
    return len(store.as_json(value).encode()) + 1


def add_lanes(own, here, kept, now):
    own['hosts'][here] = {'checked_at': store.stamp(kept.get('at'))}
    if kept.get('at') is not None and age(kept, now) > OLD:
        own['stale'].append(here)
    seen = {row.get('session_id') for row in own['lanes']} - {None}
    room, more = ROOM - size(own), kept.get('more', 0)
    for row in kept.get('lanes', []):
        if row.get('session_id') not in seen:
            room -= size(row)
            if room > 0:
                own['lanes'].append(row)
                if row.get('session_id'):
                    seen.add(row['session_id'])
            else:
                more += 1
    if more:
        own['hosts'][here]['more'] = more


def add_cards(own, kept, now):
    room, late = ROOM - size(own), age(kept, now)
    for card in kept.get('cards', []) if late <= DAY else []:
        if late > OLD and len(card) > 1:  # Nobody could deliver an answer.
            card = {**card, 'delivery': 'terminal'}
        if size(card) > room - STUBS:
            card = {'qid': card['qid']}
        if size(card) <= room:
            room -= size(card)
            own['cards'].append(card)


def add_waiting(own, kept, taken, now):
    """`taken` are the sessions of this and of earlier computers: a card for one of them would show up in the wrong chat."""
    room, late, ids = ROOM - size(own), age(kept, now), {card['id'] for kind in (*KINDS, 'ended') for card in own[kind]}
    for kind in (*KINDS, 'ended') if late <= DAY else ():
        for card in kept.get(kind, []):
            if card['id'] in ids or card.get('session') in taken:
                continue
            where = kind
            if kind in ('prompts', 'permissions') and (late > OLD or size(card) > room - STUBS):
                where, card = 'in_terminal', bare(card, 'no_answer' if late > OLD else 'too_long')
            if size(card) <= room:
                room -= size(card)
                own[where].append(card)
