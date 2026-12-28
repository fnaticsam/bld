"""A piece of the chat of one session, for the computer that has the window. It names a session, never a file."""
import base64
import json
import os
import stat
import zlib

from bldlib import lanes, owner, procs, seal

PIECE, MOST = 512 * 1024, 8 * 1024 * 1024


def _whole(value):
    return type(value) is int and value >= 0


def read(db, text):
    """`text` is JSON with `session` and perhaps `before`, `length`, `after`, `identity`. The answer has the form of the window's own reader."""
    try:
        asked = json.loads(text)
    except (ValueError, RecursionError):
        asked = None
    if not isinstance(asked, dict) or not isinstance(asked.get('session'), str) or not owner.SESSION.fullmatch(asked['session']):
        raise seal.MALFORMED
    row = db.execute("SELECT sessions.* FROM sessions JOIN lanes ON lanes.id = lane WHERE sessions.id = ? AND provider = 'claude'", (asked['session'],)).fetchone()
    if not row:
        return {'state': 'none'}
    root = os.path.realpath(os.path.join(lanes._setup('claude') or os.path.join(lanes._account(), '.claude'), 'projects'))
    path = os.path.realpath(row['transcript'] or '')
    if not path.startswith(root + os.sep) or os.path.basename(path) != row['id'] + '.jsonl':
        return {'state': 'missing'}
    about = {'identity': f'{row["id"]}:{row["pid"]}:{row["started"]}',
             'busy': row['state'] not in ('idle', 'ended') and procs.alive(row['pid'], row['started'])}
    try:
        file = open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb')
    except FileNotFoundError:  # Claude Code makes it with the first prompt.
        return {'state': 'missing' if row['state'] == 'ended' else 'empty', **about}
    with file:
        found = os.fstat(file.fileno())
        if not stat.S_ISREG(found.st_mode):
            return {'state': 'missing'}
        before, length, after = (asked.get(name) for name in ('before', 'length', 'after'))
        end = min(before, found.st_size) if _whole(before) else found.st_size
        start = max(0, end - min(length if _whole(length) else PIECE, MOST))
        if _whole(after) and asked.get('identity') == about['identity'] and start <= after <= end:
            start = after
        file.seek(start)
        data = file.read(end - start)
    return {'state': 'read', **about, 'size': found.st_size, 'start': start, 'data': base64.b64encode(zlib.compress(data)).decode()}
