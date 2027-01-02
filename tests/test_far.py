import concurrent.futures, contextlib, fcntl, io, os, runpy, sqlite3, subprocess, tempfile, threading, time, types, unittest
from unittest import mock
import tests  # The guard, before all of bld.
from bldlib import caller, changes, chat, computers, far, lanes, messages, owner, phone, procs, questions, seal, setup, store, terminal, ultimate
CODE, KEY, ONE = '7KQM-2RXP-9TFW-H4CD', bytes(range(32)), '00000000-0000-4000-8000-000000000001'
SEND = 'send', ['send', '--actor', 'ultimate:owner@example.com', '--lane', 'l', '--session', ONE, '--key', ONE], 'Hello'

class Far(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        for context in (mock.patch.dict(os.environ, BLD_HOME=self.home), mock.patch.object(caller, 'service_process', return_value=0), store.notebook()):
            self.db = context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.db.execute('INSERT INTO switch VALUES (1, ?)', (time.time() + 60,))
        far.expect('studio-mac')
        far.permit(None, 'studio-mac', CODE)
        self.assertEqual(self.said(seal.make(CODE, 'join', [], KEY.hex(), time.time())), 'joined')

    def test_leaving_removes_only_temporary_files(self):
        old, new = far._path() + '.bld-new', far._path() + '.bld-new-0123456789abcdef'
        os.mkdir(old)
        changes.write(new, 'left')
        far._save(None)
        self.assertEqual((os.path.isdir(old), os.path.exists(new)), (True, False))

    def said(self, data, door=None):
        try:
            return next(iter(door() if door else far._serve(data)), '')
        except store.Refused as refused:
            return refused.code

    def test_only_a_whole_fresh_seal_counts_once_and_the_switch_alone_lets_nobody_answer(self):
        data, now = [seal.make(KEY, *one, time.time()) for one in (SEND, ('answer', ['answer'], '{}'))], time.time()
        bad = data[0][65:], data[0].replace(b'Hello', b'Hallo'), seal.make(KEY, 'list', [], '', now - 180), seal.make(KEY, 'cards', ['cards', 'x'], '', now)
        self.assertEqual([self.said(one) for one in (*bad, *data)], ['forbidden'] * 2 + ['clock', 'invalid_request'] + ['not_allowed'] * 2)
        far.permit(time.time() + 60, 'studio-mac')
        self.assertEqual([self.said(one) for one in (*data, seal.make(KEY, *SEND, now))], ['repeated'] * 2 + ['v'])  # The last one was let in.

    def test_no_note_is_lost_while_old_ones_go_and_without_a_note_nothing_is_done(self):
        os.utime(seal.once('old') or self.home + '/seals/old', (0, 0))
        with mock.patch.object(os, 'listdir', return_value=['gone', 'old']), concurrent.futures.ThreadPoolExecutor(12) as pool:
            list(pool.map(seal.once, map(str, range(12))))
        self.assertEqual(len(os.listdir(self.home + '/seals')), 13)  # With the one of the join.
        os.chmod(self.home + '/seals', 0o500)
        self.assertEqual([self.said(seal.make(KEY, *one, time.time())) for one in (SEND, ('hello', [], ''))], ['storage', 'v'])
    def test_only_the_doors_opened_by_name_let_main_in(self):
        asked = owner._parse(SEND[1])
        doors = {'phone': lambda: phone.answer('verify', '{}'), 'forward': lambda: owner._forward(self.db, asked), 'send': lambda: owner._send(self.db, asked),
                 'tell': lambda: owner.tell(self.db, ONE, '', '', ''), 'terminal': lambda: terminal.answer(self.db, 'i', 'question', '', 'l', ONE, '', ONE, ''),
                 'question': lambda: questions.answer(self.db, 'i', '', '', [], [], '')}
        shut = {}
        for main in (True, False):
            with mock.patch.object(caller, 'for_main', main), mock.patch('sys.stdin'):
                shut[main] = [name for name, door in doors.items() if self.said(None, door) == 'forbidden']
        self.assertEqual(shut, {True: ['phone', 'forward'], False: list(doors)})
        with mock.patch.object(caller, 'for_main', True), mock.patch('sys.stdout') as out:
            owner.command_tell([])
        self.assertIn('"forbidden"', str(out.write.call_args_list))

    def lane(self):
        self.db.execute("INSERT INTO lanes VALUES ('l', 'claude', 'h', 'shop', '/shop', 'shop', 1, NULL, 0, 0)")
        self.db.execute("INSERT INTO sessions (id, lane, pid, started, state, since, seen) VALUES (?, 'l', ?, ?, 'idle', 0, 0)", (ONE, os.getpid(), procs.born(os.getpid())))

    def test_nothing_of_a_main_that_is_out_is_stored(self):
        self.lane()
        far.permit(time.time() + 60, 'studio-mac')
        self.said(seal.make(KEY, 'hello', [], '', time.time()))
        save = messages.save
        with mock.patch.object(messages, 'save', lambda *a, **b: (save(*a, **b), os.unlink(self.home + '/main.json'))[0]):  # It leaves during the write.
            self.assertEqual(far._serve(seal.make(KEY, *SEND, time.time()))['code'], 'not_allowed')
        self.assertIsNone(self.db.execute('SELECT 1 FROM messages').fetchone())
        with store.write(self.db), concurrent.futures.ThreadPoolExecutor(1) as pool:
            leaving = pool.submit(far.forget)
            time.sleep(0.3)
            self.assertFalse(leaving.done())  # Leave waits for a write that has begun.
            self.db.execute('COMMIT')
            self.db.execute('BEGIN')

    def test_leave_takes_back_what_no_agent_has_got_yet_and_nothing_of_the_owners(self):
        self.lane()
        far.permit(time.time() + 60, 'studio-mac')
        with mock.patch.object(caller, 'for_main', True):
            owner.tell(self.db, ONE, 'Mine', SEND[1][2], ONE[:-1] + '2')
        for item, kind, body in (('0' * 26, 'ask', '{"approval":null,"questions":[{"question":"?","options":[{"label":"a"}],"multiSelect":false}]}'), ('p', 'permission', store.as_json({'card': {'terminal_only': None}}))):
            self.db.execute("INSERT INTO items VALUES (?, ?, ?, NULL, 'l', ?, ?, 'open', ?, ?, 0, NULL, NULL)",
                            (item, terminal._revision(item, ONE, body), kind, ONE, body, os.getpid(), procs.born(os.getpid())))
        revision = terminal._revision('p', ONE, store.as_json({'card': {'terminal_only': None}}))
        words = {'qid': 'h:ask:' + '0' * 26, 'revision': self.db.execute("SELECT revision FROM items WHERE kind = 'ask'").fetchone()[0], 'key': ONE[:-1] + '3', 'actor': SEND[1][2],
                 'selections': [[0]], 'comments': [None], 'confirmed': True}
        yes = [*SEND[1][:-1], ONE[:-1] + '4', '--permission', 'p', '--revision', revision]
        for one in (SEND, ('answer', ['answer'], store.as_json(words)), ('send', yes, '{"answer":"yes"}')):
            self.assertNotIn('refused', store.as_json(far._serve(seal.make(KEY, *one, time.time()))))
        self.assertTrue(far.forget())
        self.assertEqual([tuple(row) for row in self.db.execute('SELECT text, state FROM messages ORDER BY text')], [('Hello', 'expired'), ('Mine', 'waiting')])
        self.assertEqual([row[0] for row in self.db.execute('SELECT state FROM items ORDER BY id')], ['open', 'answered'])
        self.assertEqual([row[0] for row in self.db.execute('SELECT item FROM answers')], ['p'])  # The question can be answered anew.
        self.assertIsNone(terminal._claim(self.db, ONE, 'p', revision))

    def test_what_waits_outlives_a_clock_that_is_weeks_ahead_and_arrives_once_unless_main_is_out(self):
        self.lane()
        real, body, ask = time.time, '{"approval":null,"questions":[{"question":"?","options":[{"label":"a"}],"multiSelect":false}]}', '0' * 26
        ahead, keys = mock.patch.object(time, 'time', lambda: real() + 31 * 86400), [ONE[:-1] + str(at) for at in range(2, 9)]
        far.permit(real() + 40 * 86400, 'studio-mac')
        self.db.execute('UPDATE switch SET answering_until = ?', (real() + 40 * 86400,))
        self.db.execute("INSERT INTO items VALUES (?, ?, 'ask', NULL, 'l', ?, ?, 'open', ?, ?, ?, NULL, NULL)",
                        (ask, terminal._revision(ask, ONE, body), ONE, body, os.getpid(), procs.born(os.getpid()), real()))
        words = store.as_json({'qid': 'h:ask:' + ask, 'revision': terminal._revision(ask, ONE, body), 'key': keys[0], 'actor': SEND[1][2], 'selections': [[0]], 'comments': [None], 'confirmed': True})
        def serve(*asked):
            for one in asked:
                one = one if isinstance(one, tuple) else ('send', [*SEND[1][:-1], one], f'Text {one[-1]}')
                self.assertNotIn('refused', store.as_json(far._serve(seal.make(KEY, *one, time.time()))))
        def takes(between=lambda: None):
            text = messages.take(self.db, self.db.execute('SELECT * FROM sessions').fetchone(), 'hook') or ''
            between()
            messages.arrived()
            return [text.count(one) for one in ('Text 3', 'Hello', 'Chosen: a', 'Text 5')]
        def texts():
            return [row[0] for row in self.db.execute('SELECT text FROM messages ORDER BY rowid')]
        serve(keys[1])
        self.assertEqual(takes(), [1, 0, 0, 0])
        serve(SEND, ('answer', ['answer'], words))
        with ahead:
            questions.cards(self.db)
            self.assertEqual(texts(), ['Hello', 'Chosen: a'])  # What was read is over.
        serve(SEND, ('answer', ['answer'], words))
        self.assertEqual([takes(), takes()], [[0, 1, 1, 0], [0] * 4])
        serve(keys[3])
        with ahead:  # A look between the hand-over and its note: what was handed over just now is not old.
            self.assertEqual(takes(lambda: questions.cards(self.db)), [0, 0, 0, 1])
            self.assertEqual(texts(), ['Text 5'])
        serve(keys[4])
        with ahead:
            serve(keys[5])
        self.assertTrue(far.forget())
        self.assertIsNone(messages.take(self.db, self.db.execute('SELECT * FROM sessions').fetchone(), 'hook'))

    def test_an_approval_that_is_read_after_its_time_is_no_yes_and_a_no_stays_a_no(self):
        self.lane()
        real, options = time.time, [{'label': 'Go', 'approves': True}, {'label': 'Stop', 'approves': False}]
        body = store.as_json({'approval': {'kind': 'deletion', 'action': 'Delete it', 'target': '/x', 'way_back': 'none'}, 'questions': [{'question': '?', 'options': options, 'multiSelect': False}]})
        self.db.execute('UPDATE switch SET answering_until = ?', (real() + 86400,))
        session = self.db.execute('SELECT * FROM sessions').fetchone()
        def at(hours):
            return mock.patch.object(time, 'time', lambda: real() + hours * 3600)
        def given(number, choice):
            item = str(number) * 26
            self.db.execute("INSERT INTO items VALUES (?, 'r', 'ask', 'deletion', 'l', ?, ?, 'open', NULL, NULL, ?, ?, NULL)", (item, ONE, body, real(), real() + 86400))
            questions.answer(self.db, item, 'r', ONE[:-1] + str(number), [[choice]], [None], SEND[1][2])
            return self.db.execute('SELECT * FROM messages WHERE item = ?', (item,)).fetchone()
        def verified(row):
            with mock.patch('sys.stdout') as out:
                return messages.command_verify([row['id']]), out.write.call_args_list[0][0][0][:3]
        with mock.patch.object(caller, 'who', return_value='window'), mock.patch.object(questions, '_reachable', return_value=True), \
                mock.patch.object(lanes, 'current', return_value=session), mock.patch.object(messages, '_installed', return_value=True), mock.patch.dict(os.environ, BLD_TEST=''):
            for number, (hours, choice, word) in enumerate(((23, 0, 'Approved, '), (25, 0, 'It is too late '), (13 * 24, 0, 'It is too late '), (25, 1, 'Not approved'))):
                row = given(number, choice)
                with at(hours):
                    shown = ultimate._shown(self.db, row)
                    texts = shown['entry']['text'], shown['text'], messages.take(self.db, session, 'hook')
                    messages.arrived()
                    self.assertEqual([(word in text, 'Approved, ' in text) for text in texts], [(True, hours == 23)] * 3, (hours, choice))
                    self.assertEqual(verified(row), (1, 'No.') if word.startswith('It') else (0, 'Yes'))
            row = given(4, 0)
            with at(40 * 24):
                questions.cards(self.db)
            self.assertRegex(messages.take(self.db, session, 'hook'), r'Approved, .* After that it does not count: ask again\.\n')  # The clock is right again.
            with at(25):
                self.assertEqual(verified(row), (1, 'No.'))  # Taken in time, and used too late.
        for item, state in (('old', 'answered'), ('new', 'open')):  # A yes that waits in a dialog, and what the lane asks after it.
            self.db.execute("INSERT INTO items VALUES (?, 'r', 'permission', NULL, 'l', ?, '{}', ?, NULL, NULL, ?, NULL, NULL)", (item, ONE, state, real()))
        self.db.execute("INSERT INTO answers VALUES ('k', 'old', 'r', 'a', '[\"yes\"]', '', ?, NULL)", (real(),))
        for hours in (31 * 24, 0):
            with at(hours):
                self.assertIsNone(terminal._claim(self.db, ONE, 'new', 'r'))

    def test_leave_takes_back_an_answer_that_was_padded_to_hide_its_key(self):
        self.lane()
        far.permit(time.time() + 60, 'studio-mac')
        body, ask = '{"approval":null,"questions":[{"question":"?","options":[{"label":"a"}],"multiSelect":false}]}', '0' * 26
        revision = terminal._revision(ask, ONE, body)
        self.db.execute("INSERT INTO items VALUES (?, ?, 'ask', NULL, 'l', ?, ?, 'open', ?, ?, 0, NULL, NULL)", (ask, revision, ONE, body, os.getpid(), procs.born(os.getpid())))
        text = store.as_json({'qid': 'h:ask:' + ask, 'revision': revision, 'key': ONE, 'actor': SEND[1][2], 'selections': [[0]], 'comments': [None], 'confirmed': True})
        padded = text + ' ' * 65536
        with mock.patch.object(far, '_key', return_value='-'):  # Whatever hides the key: then nothing is stored.
            self.assertEqual(far._serve(seal.make(KEY, 'answer', ['answer'], text, time.time()))['error'], 'invalid_request')
        self.assertEqual(far._serve(seal.make(KEY, 'answer', ['answer'], padded + 'no JSON any more', time.time()))['error'], 'invalid_request')
        self.assertIsNone(self.db.execute('SELECT 1 FROM answers UNION SELECT 1 FROM messages').fetchone())
        self.assertEqual(far._serve(seal.make(KEY, 'answer', ['answer'], padded, time.time()))['decision'], 'accepted')
        self.assertTrue(far.forget())
        self.assertIsNone(self.db.execute('SELECT 1 FROM answers UNION SELECT 1 FROM messages').fetchone())

    def test_main_gets_the_lanes_in_time_when_claude_code_is_slow(self):
        self.lane()
        with open(os.open(self.home + '/claude', os.O_CREAT | os.O_WRONLY, 0o700), 'w') as file:
            file.write('#!/bin/sh\nexec sleep 2.5\n')
        began = time.monotonic()
        with mock.patch.object(lanes, '_program', return_value=self.home + '/claude'):
            self.assertEqual([row['name'] for row in far._serve(seal.make(KEY, 'list', [], '', time.time()))['lanes']], ['shop'])
        self.assertLess(time.monotonic() - began, 1.8)  # Main waits two seconds for all of it, ssh included.

    def test_a_request_that_overlaps_a_leave_leaves_nothing_of_main_behind_and_a_bye_neither(self):
        self.assertEqual(self.said(seal.make(KEY, 'bye', [], '', time.time())), 'bye')
        self.assertEqual([name for name in os.listdir(self.home) if name.startswith(('main', 'seals'))], [])
        self.setUp()
        once = seal.once
        with mock.patch.object(seal, 'once', lambda one: (far.forget(), once(one))):
            self.said(seal.make(KEY, *SEND, time.time()))
        self.assertEqual([name for name in os.listdir(self.home) if name.startswith(('main', 'seals'))], [])

    def test_a_bye_takes_back_what_no_agent_has_got_yet_and_is_confirmed_only_then(self):
        connect = sqlite3.connect
        for busy, told, left in (False, True, 'expired'), (True, False, 'waiting'):
            self.setUp(), self.lane()
            far.permit(time.time() + 60, 'studio-mac')
            self.assertEqual(far._serve(seal.make(KEY, *SEND, time.time()))['result'], 'queued')
            with mock.patch.object(sqlite3, 'connect', lambda path, **more: connect(path, **{**more, 'timeout': 0.1})), store.write(self.db) if busy else contextlib.nullcontext():
                self.assertEqual(far._serve(seal.make(KEY, 'bye', [], '', time.time())), {'bye': told})
            self.assertEqual((far.state(), self.db.execute('SELECT state FROM messages').fetchone()[0]), (None, left))  # Out in both cases.

    def test_a_question_keeps_its_lane_when_main_can_only_look(self):
        from bldlib import heard
        card = {'id': 'i', 'host': 'h', 'lane': 'l', 'session': ONE, 'revision': 'r', 'opened': store.stamp(time.time())}
        said = far._only_looks({'prompts': [card], 'permissions': [], 'in_terminal': []})
        shown, = heard.waiting('box', said, {ONE}, set())['in_terminal']
        self.assertEqual((shown.get('lane'), shown['session']), ('box:l', ONE))

    def test_without_the_yes_a_permission_request_shows_what_it_asks_and_takes_no_answer(self):
        self.lane()
        body = store.as_json({'card': {'tool': 'Bash', 'folder': '/shop', 'fields': [{'name': 'command', 'text': 'ls'}], 'terminal_only': None}, 'held': False, 'helper': None})
        revision = terminal._revision('p', ONE, body)
        self.db.execute("INSERT INTO items VALUES ('p', ?, 'permission', NULL, 'l', ?, ?, 'open', ?, ?, ?, NULL, NULL)", (revision, ONE, body, os.getpid(), procs.born(os.getpid()), time.time()))
        card, = far._serve(seal.make(KEY, 'terminal', ['cards'], '', time.time()))['permissions']
        self.assertEqual((card['fields'][0]['text'], card['terminal_only']), ('ls', 'not_allowed'))
        self.assertFalse(os.path.exists(self.home + '/cards-read'))  # No helper waits for this one.
        yes = [*SEND[1], '--permission', 'p', '--revision', revision]
        self.assertEqual(self.said(seal.make(KEY, 'send', yes, '{"answer":"yes"}', time.time())), 'not_allowed')
        self.assertIsNone(self.db.execute('SELECT 1 FROM answers').fetchone())

    def overtaken(self, sent, look, late):
        """Main asks while its request stands still: before the notebook, or `late`, after the last check and before the COMMIT. What main reads, and what the request says."""
        read, real, connect = [], far._work, sqlite3.connect

        def ask():
            kept = caller.for_main, store.before_commit
            try:
                read.append(far._serve(look))
            except sqlite3.OperationalError:  # `bld far` answers `unavailable`.
                read.append('not known')
            caller.for_main, store.before_commit = kept

        def work(asked):
            still = store.before_commit
            if asked['do'] != 'look' and late:
                store.before_commit = lambda db: (still(db), ask())[0]
            elif asked['do'] != 'look':
                ask()
            return real(asked)
        with mock.patch.object(far, '_work', work), mock.patch.object(sqlite3, 'connect', lambda path, **more: connect(path, **{**more, 'timeout': 0.1})):
            return read, far._serve(sent)

    def test_main_never_hears_that_nothing_arrived_when_the_disk_did_not_confirm_the_note_of_it(self):
        look = lambda: self.said(seal.make(KEY, 'look', ['status', '--key', ONE], '', time.time()))
        self.assertEqual(look(), 'v')
        with mock.patch.object(store, 'unsure', True):
            self.assertEqual(look(), 'storage')

    def test_what_main_was_told_did_not_arrive_never_does(self):
        self.lane()
        far.permit(time.time() + 60, 'studio-mac')
        asked, ask = [{'question': '?', 'options': [{'label': 'a'}], 'multiSelect': False}], '0' * 26
        body = store.as_json({'approval': None, 'questions': asked, 'card': {'terminal_only': None, 'questions': asked}})
        for number, item, kind, text in ((3, '-', 'ask', 'Hello'), (4, 'p', 'permission', '{"answer":"yes"}'), (5, 'q', 'question', '[[0]]'), (6, ask, 'ask', '')):
            key, now, revision = ONE[:-1] + str(number), time.time(), terminal._revision(item, ONE, body)
            self.db.execute("INSERT INTO items VALUES (?, ?, ?, NULL, 'l', ?, ?, 'open', ?, ?, 0, NULL, NULL)", (item, revision, kind, ONE, body, os.getpid(), procs.born(os.getpid())))
            about = [{'permission': '--permission', 'question': '--prompt'}[kind], item, '--revision', revision] if kind in ('permission', 'question') else []
            sent, look = ('send', [*SEND[1][:-1], key, *about], text), ('look', ['status', '--key', key], '')
            if item == ask:
                sent, look = ('answer', ['answer'], store.as_json({'qid': 'h:ask:' + ask, 'revision': revision, 'key': key, 'actor': SEND[1][2], 'selections': [[0]],
                                                                   'comments': [None], 'confirmed': True})), ('look', ['admission', SEND[1][2], key], '')
            read, said = self.overtaken(seal.make(KEY, *sent, now), seal.make(KEY, *look, now), False)
            self.assertIn((read[0].get('id', 0), read[0].get('admission'), said['code']), ((None, None, 'too_late'), (0, 'not_admitted', 'too_late')))
            read, said = self.overtaken(seal.make(KEY, *sent, now + 1), seal.make(KEY, *look, now), True)  # The same key again, a second later.
            self.assertEqual((read, said.get('result', said.get('decision'))), (['not known'], 'accepted' if item == ask else 'queued'))

    def test_what_main_was_told_outlives_a_no_and_a_yes_and_goes_when_main_is_out(self):
        self.lane()
        far.permit(time.time() + 60, 'studio-mac')
        now, real, count = time.time(), far._work, lambda: self.db.execute('SELECT count(*) FROM void').fetchone()[0]

        def work(asked):
            if asked['do'] == 'send':  # It hangs. Main asks, and the owner says no, then yes.
                kept = caller.for_main, store.before_commit
                self.assertIsNone(far._serve(seal.make(KEY, 'look', ['status', '--key', ONE], '', now))['id'])
                far.permit(None)
                far.permit(time.time() + 60, 'studio-mac')
                caller.for_main, store.before_commit = kept
            return real(asked)
        with mock.patch.object(far, '_work', work):
            self.assertEqual(far._serve(seal.make(KEY, *SEND, now)).get('code'), 'too_late')
        self.assertEqual((self.db.execute('SELECT count(*) FROM messages').fetchone()[0], count()), (0, 1))
        far.forget()
        self.assertEqual(count(), 0)

    def test_a_new_main_ends_the_old_one_a_join_ends_with_its_hour_and_a_yes_goes_only_to_the_one_it_names(self):
        self.said(seal.make(KEY, 'hello', [], '', time.time()))
        far.expect('attic-mac')
        self.assertEqual(self.said(seal.make(KEY, 'hello', [], '', time.time())), 'forbidden')  # Out with the yes, not with the first use of the new key.
        new = seal.make(CODE, 'join', [], 'ab' * 32, time.time())
        self.assertEqual(self.said(new), 'forbidden')
        far.permit(None, 'attic-mac', CODE)
        self.assertEqual(self.said(new), 'joined')
        with mock.patch.object(far.time, 'time', return_value=time.time() + 3601):
            self.assertEqual(self.said(seal.make(b'\xab' * 32, 'hello', [], '', time.time())), 'forbidden')
            self.assertRaises(store.Refused, far.permit, time.time() + 60, 'attic-mac')
            self.assertIsNone(far.state())

    def test_a_leave_during_a_join_holds_and_nothing_damaged_or_stuck_keeps_main_in(self):
        path = self.home + '/main.json'
        far.expect('attic-mac')
        far.forget()
        self.assertRaises(store.Refused, far.permit, None, 'attic-mac', CODE)
        for bad in (b'{"main"', b'[]', b'{"main": "x"}', b'\xff', b'{"main":7,"word":"x","key":null,"code":null,"ends":9e9,"since":1,"until":null}'):
            with open(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), 'wb') as file:
                file.write(bad)
            self.assertEqual((far.state(), self.said(seal.make(KEY, 'hello', [], '', time.time()))), (None, 'forbidden'))
        os.unlink(path)
        far.expect('studio-mac')
        far.permit(None, 'studio-mac', CODE)
        old = far._load()
        os.link(path, path + '.bld-new')
        with open(self.home + '/far.lock') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertTrue(far.forget())
        self.assertEqual([name for name in os.listdir(self.home) if name.startswith('main')], [])
        far._save(old)  # By a request that hung.
        self.assertIsNone(far.state())
        far.expect('attic-mac')
        far.expect('studio-mac')
        self.assertRaisesRegex(store.Refused, 'another join', far.permit, None, 'attic-mac', CODE)
        with mock.patch.object(store, 'notebook', side_effect=sqlite3.DatabaseError):
            self.assertFalse(far.forget())
        seal.once('old')
        with mock.patch.object(far.shutil, 'rmtree'):
            self.assertRaisesRegex(store.Refused, 'here now. But bld cannot clear', far.forget)
            with mock.patch.object(far, '_take_back', side_effect=sqlite3.OperationalError):
                self.assertRaisesRegex(store.Refused, 'may still reach a lane.* cannot clear', far.forget)

    def test_a_right_that_is_taken_back_is_out_first_then_forced_to_the_disk_and_no_disk_stops_or_delays_it(self):
        bld, wait = runpy.run_path(os.path.dirname(os.path.dirname(far.__file__)) + '/bld'), threading.Event()
        forced = []

        def good(file):
            forced.append((os.path.basename(os.readlink(f'/proc/self/fd/{file}') if os.path.exists('/proc/self/fd') else fcntl.fcntl(file, 50, bytes(1024)).rstrip(bytes(1)).decode()), bool(far.state()), sorted(set(os.listdir(self.home)) & {'main.json', 'main.word'})))
        home = os.path.basename(self.home)
        with mock.patch.object(store, 'to_disk', good), mock.patch.object(store.os, 'fsync', good):
            far.permit(None)
            self.assertEqual([one for one, *_ in forced[:2]], ['main.json', home])
            forced.clear()
            far.forget()
            self.assertEqual(forced[0], (home, False, []))
            computers._write({}, 'garden-box.json')
            forced.clear()
            computers._forget('garden-box')
            self.assertEqual((forced[0][0], os.listdir(self.home + '/computers')), ('computers', []))
        for disk in (mock.Mock(side_effect=OSError(5, 'Input/output error')), lambda _: wait.wait(20)):
            far.expect('attic-mac')
            with mock.patch.object(store, 'to_disk', disk), mock.patch.object(store, 'unsure', False), mock.patch('builtins.print') as said, mock.patch.object(setup, 'command_leave', lambda _: 0 if far.forget() else 1):
                begun = time.monotonic()
                self.assertEqual(bld['main'](['leave']), 0)
                self.assertLess(time.monotonic() - begun, 6)
            self.assertIsNone(far.state())
            self.assertIn('Run again: bld leave', str(said.call_args))
        wait.set()

    def test_a_shut_out_that_the_disk_did_not_confirm_is_said_however_the_command_ends(self):
        main, base, broken, clear = runpy.run_path(os.path.dirname(os.path.dirname(store.__file__)) + '/bld')['main'], os.path.dirname(self.home), OSError(5, 'Input/output error'), changes.clear
        stop, quiet, notes = {'side_effect': KeyboardInterrupt}, subprocess.CompletedProcess([], 0, '', ''), self.home + '/notebook.sqlite3'

        def word(then):  # Something comes right after the word was deleted.
            return mock.patch.object(changes, 'clear', lambda path: (clear(path), path.endswith('/main.word') and then(path)))
        ways = {'stopped': lambda: mock.patch.object(far, '_settle', **stop), 'failed': lambda: mock.patch.object(far, '_settle', side_effect=broken), 'moved': lambda: mock.patch.object(setup, '_proved', return_value=False),
                'stopped at the disk': lambda: mock.patch.object(threading.Thread, 'join', **stop), 'stopped at the word': lambda: word(mock.Mock(**stop)), 'no room': lambda: word(os.mkdir),
                'nobody out': lambda: mock.patch.object(changes, 'clear', side_effect=broken)}
        for command, ends, code in (('leave', 'well', 0), ('leave', 'refused', 2), ('leave', 'stopped', 130), ('leave', 'stopped at the disk', 130), ('leave', 'stopped at the word', 130), ('leave', 'nobody out', 2), ('leave', 'failed', 1),
                                    ('join', 'new', 130), ('join', 'only looks', 130), ('join', 'no room', 2), ('undo', 'moved', 2), ('undo', 'stopped', 130), ('undo', 'stopped at the word', 130), ('undo', 'well', 0)):
            for disk in 'good', 'bad':
                with self.subTest((command, ends, disk)), contextlib.ExitStack() as held:
                    os.makedirs(self.home, 0o700, exist_ok=True), os.path.exists(notes) and os.chmod(notes, 0o600)  # An undo before this one has taken all away.
                    with store.notebook():
                        far.expect('attic-mac')
                    changes.remember({**changes.journal(), 'made': ['setup.json', 'main.json', 'main.word', 'far.lock', 'seals', *setup.KEEPS]})
                    far.permit(time.time() + 60, 'attic-mac', None if ends == 'new' else CODE), os.chmod(notes, 0o644 if ends == 'refused' else 0o600)
                    new = ('attic-mac', None) if ends == 'only looks' else ('shed', CODE)  # The same one, which may not answer any more, or another one.
                    said, wrong = io.StringIO(), io.StringIO()
                    for one in (mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), mock.patch.multiple(store, unsure=command == 'undo', out=False),
                                mock.patch.multiple(setup, _only_owner=lambda *_, **__: None, _yes=lambda *_: True, _write_join=mock.Mock(**stop), command_join=lambda _: setup._let_in(
                                    *new, far.state(), None, {}, types.SimpleNamespace(log=changes.journal()), True)), mock.patch.multiple(setup.services, run=lambda *_, **__: quiet, program=lambda _: None),
                                mock.patch.multiple(setup.lanes, _account=lambda: base, _ask_claude=lambda *_: []), mock.patch.object(store, 'to_disk', side_effect=broken if disk == 'bad' else None),
                                ways.get(ends, contextlib.nullcontext)(), contextlib.redirect_stdout(said), contextlib.redirect_stderr(wrong), self.assertRaises(OSError) if ends == 'failed' else contextlib.nullcontext()):
                        held.enter_context(one)
                    self.assertEqual(main([command]), code, wrong.getvalue())
                told = ends != 'nobody out' and (disk == 'bad' or ends in ('stopped at the disk', 'stopped at the word', 'no room'))
                self.assertEqual((said.getvalue().count('disk did not confirm'), 'as it was before bld' in said.getvalue(), f'which was at {self.home}, whether main.word is there' in said.getvalue()),
                                 (int(told), (command, ends, told) == ('undo', 'well', False), told and command == 'undo'), (command, ends, disk, said.getvalue()))

    def test_force_says_whether_the_disk_confirmed_it(self):
        there, link = self.home + '/there', self.home + '/link'
        open(there, 'w').close()
        os.symlink('/nowhere', link)
        with mock.patch.object(store, 'unsure', False):
            self.assertEqual([store.force(), store.force(there), store.force(link), store.force(there + '1', gone=True), store.force('/no/where', gone=True), store.unsure], [True] * 5 + [False])
            self.assertEqual([store.force(there + '1'), store.force('/no/where'), store.unsure], [False, False, True])
            with mock.patch.object(threading.Thread, 'start', side_effect=RuntimeError):
                self.assertEqual((store.force(there), far.forget()), (False, True))

    def test_joined_gemini_shares_only_the_current_chat_after_consent(self):
        from bldlib import gemini
        home = os.path.realpath(self.home)
        path = home + '/.gemini/tmp/project/chats/session.jsonl'
        os.makedirs(os.path.dirname(path))
        changes.write(path, store.as_json(dict(sessionId=ONE)) + '\n')
        lanes._save_lane(self.db, 'garden', 'gemini', 'garden', home, True)
        self.db.execute("INSERT INTO starts VALUES ('garden', 42, '42')")
        def ask(do, text):
            return far._serve(seal.make(KEY, do, [], text, time.time()))
        def page(thread=ONE):
            return ask('chat', store.as_json(dict(gemini='garden', thread=thread, length=1)))
        with mock.patch.object(procs, 'born', str), mock.patch.multiple(lanes, _setup=lambda _: dict(home=home), _claude_sessions=lambda _: []):
            gemini.observe(self.db.execute('SELECT * FROM starts').fetchone(), dict(session_id=ONE, transcript_path=path,
                           hook_event_name='BeforeAgent', timestamp=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())), home)
            far._save({k: v for k, v in far._load().items() if k != 'gemini'})
            self.assertEqual((ask('list', 'codex gemini')['lanes'], page()), ([], {'state': 'missing'}))
            far.permit(None, 'studio-mac')
            row, = ask('list', 'codex gemini')['lanes']
            self.assertEqual((row['thread_id'], row['state'], 'chat_file' in row, ask('list', 'codex')['lanes']), (ONE, 'working', False, []))
            self.assertEqual((page()['start'], page(ONE[:-1] + '2')), (0, {'state': 'missing'}))
            piece = chat._piece
            with mock.patch.object(chat, '_piece', lambda *args: (piece(*args), changes.write(path, store.as_json(dict(sessionId=ONE, kind='subagent')) + '\n'))[0]):
                self.assertEqual(page(), {'state': 'missing'})

    def test_codex_shows_only_the_chat_its_lane_holds(self):
        from bldlib import codex
        home = os.path.realpath(self.home)
        os.mkdir(home + '/sessions')
        lock, path = f'{home}/{ONE}.lock', f'{home}/sessions/rollout-time-{ONE}.jsonl'
        open(lock, 'w').close()
        def write(source, mode='w'):
            with open(path, mode) as file:
                file.write(store.as_json(dict(type='session_meta', payload=dict(id=ONE, source=source))) + '\n')
        def ask(do, text):
            return far._serve(seal.make(KEY, do, [], text, time.time()))
        def page(**args):
            return ask('chat', store.as_json({'codex': 'garden', 'thread': ONE, **args}))['state']
        write('cli')
        lanes._save_lane(self.db, 'garden', 'codex', 'garden', home, True)
        self.db.execute("INSERT INTO starts VALUES ('garden', 42, '1')")
        piece = chat._piece
        with mock.patch.multiple(procs, born=lambda _: '1', program=lambda _: '/codex'), \
                mock.patch.object(codex, '_files', return_value=[(lock, os.stat(lock).st_ino)]), \
                mock.patch.multiple(lanes, _program=lambda _: None, _setup=lambda _: {'home': home}, _claude_sessions=lambda _: []):
            far._save({key: value for key, value in far._load().items() if key != 'codex'})  # Let in before bld named Codex.
            self.assertEqual((ask('list', 'codex')['lanes'], page()), ([], 'missing'))
            far.permit(None, 'studio-mac')
            self.assertEqual((ask('list', 'codex')['lanes'][0]['thread_id'], ask('list', '')['lanes'], page()), (ONE, [], 'read'))
            with mock.patch.object(chat, '_piece', lambda *args: (piece(*args), write('cli', 'a'))[0]):
                self.assertEqual(page(), 'read')
            with mock.patch.object(chat, '_piece', lambda *args: (piece(*args), write({'subagent': 'review'}))[0]):
                self.assertEqual(page(), 'missing')
            write('cli')
            for wrong in (dict(thread=ONE[:-1] + '2'), dict(codex='another'), dict(file=path)):
                self.assertEqual(page(**wrong), 'missing')
            self.db.execute('DELETE FROM starts')
            self.assertEqual(page(), 'missing')

    def test_a_chat_outside_of_claudes_folder_is_not_read(self):
        self.db.execute("INSERT INTO lanes VALUES ('l', 'claude', 'h', 'shop', '/shop', 'shop', 1, NULL, 0, 0)")
        self.db.execute("INSERT INTO sessions (id, lane, pid, started, state, since, seen, transcript) VALUES (?, 'l', 1, '', 'idle', 0, 0, ?)", (ONE, os.path.join(self.home, ONE + '.jsonl')))
        self.assertEqual(chat.read(self.db, f'{{"session":"{ONE}"}}'), {'state': 'missing'})
