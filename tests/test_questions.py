import io, json, os, sys
import tempfile
import time
import unittest
from unittest import mock

import tests  # The guard, before all of bld.
from bldlib import computers, far, heard, labels, lanes, messages, phone, questions, seal, setup, store

KEYS = ['11111111-1111-4111-8111-11111111111%d' % at for at in range(2)]
BODY = ('{"context":"","approval":null,"questions":[{"question":"Now?","multiSelect":false,"options":['
        '{"label":"Yes","description":"","recommended":true,"picture":null},{"label":"No","description":"","recommended":false,"picture":null}]}]}')


class Answers(unittest.TestCase):
    def test_a_moved_chat_needs_a_fresh_card(self):
        with mock.patch.dict(os.environ, BLD_HOME=tempfile.mkdtemp()), mock.patch.object(lanes.procs, 'born', return_value='start'), \
                mock.patch('bldlib.caller.who', return_value='window'), mock.patch.object(messages, 'wake'), store.notebook() as db:
            garden = lanes.register(db, 'claude', 'A', 1, '/project', 'garden')
            db.execute('INSERT INTO switch VALUES (1, ?)', (time.time() + 60,))
            db.execute("INSERT INTO items (id, revision, kind, lane, session, body, state, created) VALUES ('I', 'R', 'ask', ?, 'A', ?, 'open', ?)",
                       (garden, BODY, time.time()))
            with store.write(db):
                messages.save(db, 'owner', 'For A', garden, 'A')
            other = lanes.register(db, 'claude', 'A', 1, '/project', 'other')
            lanes.register(db, 'claude', 'B', 2, '/project', 'garden')
            card, = questions.cards(db)
            self.assertEqual((card['lane'], card['lane_id'], card['session_id']), ('other', other, 'A'))
            with self.assertRaises(store.Refused) as refused:
                questions.answer(db, 'I', 'R', KEYS[0], [[0]], [None], 'owner')
            self.assertEqual(refused.exception.code, 'stale_card')
            questions.answer(db, 'I', card['revision'], KEYS[1], [[0]], [None], 'owner')
            self.assertEqual(len(messages._unread(db, other, 'A')), 2)
            with store.write(db):
                yes = messages.save(db, 'owner_answer', 'Approved, only bld says so, until later.\nWater it', other, 'A')
            lanes.register(db, 'claude', 'A', 1, '/project', 'third')
            chat = db.execute("SELECT * FROM sessions WHERE id = 'A'").fetchone()
            text, no = messages.take(db, chat, 'hook'), 'The owner approved this for another lane. Ask again here.'
            self.assertEqual((no in text, 'Approved, ' in text, 'Water it' in text), (True, False, False))
            with mock.patch.object(messages, '_installed', return_value=True), mock.patch.object(lanes, 'current', return_value=chat), mock.patch('builtins.print') as said:
                self.assertEqual((messages.command_verify([yes]), said.call_args.args[0]), (1, 'No. ' + no))

    def test_a_question_names_the_lane_and_session_that_asked(self):
        with mock.patch.dict(os.environ, BLD_HOME=tempfile.mkdtemp()), mock.patch.object(lanes, '_claude_sessions', return_value=[]), store.notebook() as db:
            for lane in ('a', 'b'):
                lanes._save_lane(db, lane, 'claude', 'garden', '/' + lane, True)
            db.execute("INSERT INTO items (id, revision, kind, lane, session, body, state, created) VALUES ('I', 'R', 'ask', 'b', ?, ?, 'open', ?)",
                       (KEYS[0], BODY, time.time()))
            card, = questions.cards(db)
            self.assertEqual((card['lane'], card.get('lane_id'), card.get('session_id')), ('garden', lanes.feed(db)['lanes'][1]['id'], KEYS[0]))
            self.assertNotIn('session_id', far._work({'do': 'cards', 'args': ['cards'], 'text': ''})['cards'][0])

    def test_like_named_projects_match_their_places_only_here(self):
        with mock.patch.dict(os.environ, BLD_HOME=tempfile.mkdtemp()), mock.patch.object(lanes, '_claude_sessions', return_value=[]), store.notebook() as db:
            projects = [{'folder': folder, 'port': None} for folder in ('/a/shop', '/b/shop')]
            for place in setup._places(projects, []):
                lanes._save_lane(db, place['id'], 'claude', 'garden', place['repo'], True)
            rows = lanes.feed(db)['lanes']
            self.assertEqual({row['id']: row.get('repo') for row in rows}, {'shop': '/a/shop', 'shop-1': '/b/shop'})
            self.assertEqual([row['project'] for row in rows], ['shop', 'shop'])
            self.assertTrue(all('repo' not in row for row in far._list()['lanes'] + heard.lanes('box', {'lanes': rows})))

    def test_long_answer_survives_the_window_and_lane_delivery(self):
        words = ['~' * 8000, '~' * 8000, '😀' * 96]
        item = 'A' * 26
        given = store.as_json(dict(qid='fixture:ask:' + item, revision='R', actor='owner', selections=[[0], [], []],
                                   comments=words, confirmed=True, key=KEYS[0])).replace('~', r'\u007e')
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), \
                mock.patch('bldlib.caller.who', return_value='window'), mock.patch('bldlib.computers._joined', return_value=[]), \
                mock.patch('bldlib.lanes._host_now', return_value='fixture'), mock.patch('bldlib.procs.alive', return_value=True), \
                mock.patch('bldlib.messages.stuck', return_value=None), mock.patch.object(messages, '_handed', []), store.notebook() as db:
            lanes._save_lane(db, 'L', 'claude', 'lane', home, True)
            db.execute("INSERT INTO sessions (id, lane, pid, started, state, since, seen) VALUES ('S', 'L', 7, 'start', 'idle', 1, 1)")
            body = {**json.loads(BODY), 'questions': json.loads(BODY)['questions'] * 3}
            db.execute("INSERT INTO items (id, revision, kind, lane, session, body, state, created) VALUES (?, 'R', 'ask', 'L', 'S', ?, 'open', 1)", (item, store.as_json(body)))
            db.execute('INSERT INTO switch VALUES (1, ?)', (time.time() + 60,))
            with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(given.encode()))):
                self.assertEqual(computers.question(['answer'], lambda: questions._window_answer(db))['decision'], 'accepted')
            self.assertEqual(far._key(seal.opened(b'key', seal.make(b'key', 'answer', ['answer'], given, time.time()))), KEYS[0])
            self.assertEqual([one['other'] for one in heard.answered('fixture', {'answered': questions.answered(db)})[0]['answers']], words)
            session = {'id': 'S', 'lane': 'L', 'pid': 7, 'started': 'start'}
            first, second = 'first ' * 900, 'second ' * 900
            with store.write(db):
                for ordinary in (first, second):
                    messages.save(db, 'owner', ordinary, 'L', 'S')
            for expected in (first, second, ''):
                delivered = messages.take(db, session, 'hook')
                messages.arrived()
                self.assertEqual(delivered.count(messages.LONG_NOTICE), 1)
                self.assertLessEqual(labels.size(delivered), labels.LIMIT)
                self.assertEqual(delivered.partition('\n> ')[2], expected)
            output = io.StringIO()
            with mock.patch.object(messages, '_caller', return_value=session), mock.patch.object(sys, 'stdout', output):
                messages.command_read([])
                messages.command_read([])
            text = output.getvalue()
            self.assertTrue(all(word + '\n' in text for word in words))
            self.assertEqual(text.count(words[-1]), 1)
            self.assertTrue(text.endswith('No message is waiting.\n'))

    def test_what_bld_cannot_tell_about_who_asks_is_a_no(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=os.path.join(home, 'bld')), store.notebook() as db:
            for chain, words, right in (([7, 1], ['-zsh'], True), ([7], ['-zsh'], False), ([7, 1], None, False), ([7, 1], ['claude'], False), ([7, 1], ['', ''], False)):
                with mock.patch.multiple('bldlib.procs', MAC=False, ancestors=lambda: chain, arguments=lambda pid: words if pid > 1 else None, program=lambda pid: None, at_a_terminal=lambda: True):
                    self.assertEqual((questions._by_owner(db), phone._typed_by_a_person()), (right, right), (chain, words))

    def test_without_a_notebook_an_agent_is_known_by_its_program_and_a_tool_manager_is_none(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), mock.patch.multiple('bldlib.procs', above=lambda: {7: ['helper']}, at_a_terminal=lambda: True):
            with open(home + '/settings.json', 'w') as file:
                file.write('{"claude_program": "/x/bin/volta-shim"}')
            for program, code in ((None, None), ('/bin/zsh', None), ('/x/bin/volta-shim', None), ('/home/x/.local/share/claude/versions/2.1.9', 'owner_only'), ('/x/claude (deleted)', 'owner_only'),
                                  ('/opt/homebrew/Caskroom/claude-code/2.1.9/claude', 'owner_only')):
                with mock.patch('bldlib.procs.program', return_value=program):
                    try:
                        self.assertEqual((setup._only_owner('bld undo'), code), (None, None), program)
                    except store.Refused as refused:
                        self.assertEqual(refused.code, code, program)

    def test_only_the_window_answers_and_only_once(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=os.path.join(home, 'bld')), \
                mock.patch('bldlib.caller._window') as allowed, mock.patch('bldlib.questions._reachable') as reachable, \
                mock.patch('bldlib.messages.save') as save, mock.patch('bldlib.messages.wake'), store.notebook() as db:
            db.execute("INSERT INTO items (id, revision, kind, lane, session, body, state, created) VALUES ('I', 'R', 'ask', 'L', 'S', ?, 'open', 1)", (BODY,))

            def give(key=KEYS[0], revision='R', choice=0):
                return questions.answer(db, 'I', revision, key, [[choice]], [None], 'owner')

            def refused(code, **changed):
                with self.assertRaises(store.Refused) as error:
                    give(**changed)
                self.assertEqual(error.exception.code, code)
            allowed.return_value = False
            refused('forbidden')
            allowed.return_value = True
            refused('host_unavailable')
            db.execute('INSERT INTO switch VALUES (1, ?)', (time.time() + 60,))
            reachable.return_value = False
            refused('terminal_only')
            reachable.return_value = True
            refused('stale_card', revision='old')
            save.assert_not_called()
            self.assertEqual(give(), give())
            refused('key_conflict', choice=1)
            refused('already_settled', key=KEYS[1])
            self.assertEqual((save.call_count, save.call_args[1]['to_session']), (1, 'S'))

    def test_a_question_keeps_its_lane_when_the_computer_changes_its_name(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=os.path.join(home, 'bld')), \
                mock.patch('bldlib.questions._reachable', return_value=True), mock.patch('bldlib.lanes._claude_sessions', return_value=[]), \
                mock.patch('socket.gethostname') as name, store.notebook() as db:
            name.return_value = 'Garden-Mac.local'
            lanes._save_lane(db, 'L', 'claude', 'garden', home, True)
            db.execute("INSERT INTO items (id, revision, kind, lane, session, body, state, created) VALUES ('I', 'R', 'ask', 'L', 'S', ?, 'open', ?)",
                       (BODY, time.time()))
            name.return_value = 'garden-mac.example.net'
            card = questions.cards(db)[0]
            self.assertEqual(card['host'], lanes.feed(db)['lanes'][0]['host'])
            self.assertEqual(card['qid'], 'Garden-Mac.local:ask:I')
