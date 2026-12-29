import contextlib, io, json, os, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from bldlib import tokens

MARK = 'PRIVATE_MARKER_WORDS'
NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
PLACES = [('big', '/' + MARK), ('small', '/' + MARK + '/inside')]

def line(kind, minutes=0, **fields):
    stamp = (NOW + timedelta(minutes=minutes)).isoformat()
    return json.dumps(dict(type=kind, timestamp=stamp, title=MARK, text=MARK, **fields)) + '\n'

def claude(n, mid=MARK, entrypoint=MARK, cwd=PLACES[1][1]):
    usage = dict(input_tokens=2, cache_creation_input_tokens=3, cache_read_input_tokens=5, output_tokens=n)
    return line('assistant', cwd=cwd, requestId=MARK, entrypoint=entrypoint, message=dict(id=mid, content=MARK, usage=usage))

def codex(minute, n, last=None):
    total = dict(input_tokens=n, cached_input_tokens=n // 2, output_tokens=n)
    info = dict(total_token_usage=total, last_token_usage=last)
    return line('event_msg', minute, payload=dict(type='token_count', info=info, text=MARK))

class Tokens(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix=MARK)
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(home), CODEX_HOME=str(home)).start()
        self.addCleanup(mock.patch.stopall)
        self.a = home / 'projects' / MARK / 'agents' / (MARK + '.jsonl')
        self.b = home / 'sessions/2026/01/02' / (MARK + '.jsonl')
        self.state = {}

    def count(self, places=PLACES):
        out = io.StringIO()
        with contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
            try:
                state, self.done = tokens.read(self.state, places, NOW, lambda: False)
                self.state = json.loads(json.dumps(state))
                result = tokens.usage(self.state, places, NOW, timezone.utc, 'host')
            except Exception as error:
                self.assertNotIn(MARK, str(error))
                raise
        self.assertNotIn(MARK, out.getvalue() + json.dumps([state, result]))
        self.result = result
        self.data = next(part['data'] for part in result.values() if part.get('state') == 'ok')
        return self.data['hour']['rows']

    def test_claude(self):
        self.a.parent.mkdir(parents=True)
        self.a.write_text(claude(1) + claude(2) + claude(8, '') + claude(7, 'pi', 'pi-agent'))
        self.assertEqual(self.count(), [[23, 'small', 10, 2, 5, 0]])
        self.assertEqual(self.result['codex'], dict(state='missing', reason='absent'))
        self.assertEqual(self.data['day']['rows'], [[6, 'small', 10, 2, 5, 0]])
        next(iter(self.state['files'].values()))['dev'] = self.a.stat().st_dev + 1
        with mock.patch.object(tokens, '_scan', wraps=tokens._scan) as scan:
            self.assertEqual(self.count(), [[23, 'small', 10, 2, 5, 0]])
            scan.assert_not_called()
        with self.a.open('a') as f:
            f.write(claude(3))
        self.assertEqual(self.count(), [[23, 'small', 10, 3, 5, 0]])
        self.a.with_name('copy.jsonl').write_text(claude(3, cwd=PLACES[0][1]))
        self.assertEqual(self.count(), [[23, 'small', 10, 3, 5, 0]])
        with self.a.open('a') as f:
            f.write(claude(1))
        self.assertEqual(self.count([]), [[23, 'other', 10, 3, 5, 0]])

    def test_codex(self):
        self.b.parent.mkdir(parents=True)
        meta = line('session_meta', -60, payload=dict(id=MARK, cwd=PLACES[0][1]))
        parent = meta + codex(-52, 4) + codex(-50, 10) + codex(-49, 10)
        self.b.write_text(parent + line('event_msg', payload=dict(type='token_count', info=None)) +
                          codex(-40, 4, dict(input_tokens=3)) + codex(-40, 2) + codex(-40, 4))
        fork = self.b.parents[4] / 'archived_sessions' / (MARK + '.jsonl')
        fork.parent.mkdir()
        fork.write_text(line('session_meta', -50, payload=dict(id=MARK+'2', forked_from_id=MARK, cwd='/')) +
                        parent + line('turn_context', -30, payload=dict(cwd=PLACES[1][1])) + codex(-20, 16))
        self.assertEqual(self.count(), [[22, 'big', 17, 14, 7, 0], [22, 'small', 6, 6, 3, 0]])
        self.b.write_text(parent)
        self.assertEqual(self.count(), [[22, 'big', 17, 14, 7, 0], [22, 'small', 6, 6, 3, 0]])

    def test_untrusted_and_partial(self):
        self.a.parent.mkdir(parents=True)
        self.a.with_name('link.jsonl').symlink_to(self.a)
        os.mkfifo(self.a.with_name('pipe.jsonl'))
        self.a.write_text(MARK + '"usage"\n' + line('assistant', message=MARK, usage=MARK) + claude(4)[:-2])
        self.assertEqual(self.count(), [])
        self.assertEqual(self.data['skipped'], dict(files=2, lines=2))
        with self.a.open('a') as f:
            f.write('}\n')
        self.assertEqual(self.count(), [[23, 'small', 10, 4, 5, 0]])
        new = self.a.with_suffix('.tmp')
        new.write_text(claude(4) + claude(5, MARK+'2'))
        new.replace(self.a)
        self.assertEqual(self.count(), [[23, 'small', 20, 9, 10, 0]])
