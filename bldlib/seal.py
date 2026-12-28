"""The seal on what one computer asks another. Both share a key, or for the first request the code that a person pasted."""
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import time

from bldlib import store
from bldlib.store import Refused

LONGEST, LINE = 256 * 1024, 65  # Bytes of a body, and of the seal with its line break.
LIFE = 120  # Seconds that a request counts, by the clock of the computer that is asked.
FIELDS = {'v': int, 'at': int, 'once': str, 'do': str, 'args': list, 'text': str}
FORBIDDEN = Refused('forbidden', 'This computer does not let that one in. Join again.')
MALFORMED = Refused('invalid_request', 'This request is not in the form that bld sends. Update bld on both computers.')


def _mac(key, word, body):
    """`key` is bytes, or a code as text, which may be typed with or without its dashes."""
    return hmac.new(key.replace('-', '').upper().encode() if isinstance(key, str) else key, word + body, hashlib.sha256).hexdigest()


def make(key, do, args, text, at):
    body = json.dumps({'v': 1, 'at': int(at), 'once': secrets.token_hex(16), 'do': do, 'args': args, 'text': text}).encode()
    if len(body) > LONGEST:
        raise Refused('too_long', 'That is too long for another computer. Shorten it.')
    return _mac(key, b'bld1 ask', body).encode() + b'\n' + body


def opened(key, data):
    """The request. Nothing in it is read before its seal is right."""
    line, _, body = data.partition(b'\n')
    if len(body) > LONGEST or not hmac.compare_digest(line, _mac(key, b'bld1 ask', body).encode()):
        raise FORBIDDEN
    try:
        asked = json.loads(body.decode())
        if isinstance(asked, dict) and asked.get('v') != 1:
            raise Refused('other_version', 'The other computer has another version of bld. Update both.')
        if (not isinstance(asked, dict) or {name: type(value) for name, value in asked.items()} != FIELDS or not re.fullmatch('[0-9a-f]{32}', asked['once'])
                or not all(isinstance(one, str) for one in asked['args'])):
            raise MALFORMED
        ''.join([asked['do'], *asked['args'], asked['text']]).encode()  # Half a character would break the work later.
    except (ValueError, RecursionError):
        raise MALFORMED from None
    if abs(int(time.time()) - asked['at']) > LIFE:
        raise Refused('clock', 'The clocks of the two computers differ.')
    return asked


def once(seal):
    """Note a seal that counts only once. The caller has checked it with `opened`, so it is 64 hex characters."""
    folder = os.path.join(store.home(), 'seals')
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for one in os.listdir(folder):
            with contextlib.suppress(FileNotFoundError):  # Another request cleans up too.
                if os.stat(os.path.join(folder, one)).st_mtime < time.time() - 3 * LIFE:
                    os.unlink(os.path.join(folder, one))
        os.close(os.open(os.path.join(folder, seal), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        raise Refused('repeated', 'This request was already taken once.') from None
    except OSError:
        raise Refused('storage', "This computer cannot write in bld's folder. Nothing was done.") from None


def joined(code, body):
    """What only somebody with the code can answer to a `join`."""
    return _mac(code, b'bld1 joined', body)
