import contextlib, io, json, os, runpy, tempfile, time, unittest
from unittest import mock
import tests  # The guard, before all of bld.
from bldlib import caller, computers, messages, owner, procs, questions, store, terminal, ultimate

SESSION, KEY, ME = '00000000-0000-0000-0000-000000000000', '00000000-0000-4000-8000-00000000000%d', 'ultimate:owner@example.com'


class Owner(unittest.TestCase):
    def setUp(self):
        for context in (mock.patch.dict(os.environ, BLD_HOME=tempfile.mkdtemp()), mock.patch.object(caller, '_window', return_value=True), store.notebook()):
            self.db = context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        me, body = (os.getpid(), procs.born(os.getpid())), store.as_json({'card': {'terminal_only': None}, 'held': False})
        self.revision = terminal._revision('i', SESSION, body)
        self.db.execute("INSERT INTO lanes VALUES ('l', 'claude', 'h', 'shop', '/shop', 'shop', 1, NULL, 0, 0)")
        self.db.execute("INSERT INTO sessions (id, lane, pid, started, state, since, seen) VALUES (?, 'l', ?, ?, 'idle', 0, 0)", (SESSION, *me))
        self.db.execute('INSERT INTO switch VALUES (1, ?)', (time.time() + 60,))
        self.db.execute("INSERT INTO items VALUES ('i', ?, 'permission', NULL, 'l', ?, ?, 'open', ?, ?, 0, NULL, NULL)", (self.revision, SESSION, body, *me))

    def refused(self, work):
        with self.assertRaises(store.Refused) as found:
            work()
        return found.exception.code

    def answer(self, key=1):
        return terminal.answer(self.db, 'i', 'permission', self.revision, 'l', SESSION, ME, KEY % key, '{"answer":"yes"}')

    def test_codex_permissions(self):
        from bldlib import codex, hook, lanes
        pid, home = os.getppid(), os.path.realpath(store.home())
        self.db.execute("UPDATE items SET state = 'ended', hook_pid = NULL")
        os.mkdir(home + '/sessions')
        lock, path = f'{home}/{SESSION}.lock', f'{home}/sessions/rollout-time-{SESSION}.jsonl'
        terminal.Path(lock).touch()
        terminal.Path(path).write_text(json.dumps(dict(type='session_meta', payload=dict(id=SESSION, source='cli'))))
        lanes._save_lane(self.db, 'garden', 'codex', 'garden', home, True)
        self.db.execute("INSERT INTO starts VALUES ('garden', ?, '1')", (pid,))
        event = dict(session_id=SESSION, transcript_path=path, cwd=home, tool_name='Bash', tool_input=dict(command='pwd'))
        def ask():
            with mock.patch('sys.stdin', io.StringIO(json.dumps(event))), contextlib.redirect_stdout(io.StringIO()) as out:
                hook.command_hook(['codex', 'PermissionRequest'])
                return json.loads(out.getvalue())['hookSpecificOutput']['decision']['behavior'] if out.getvalue() else None
        def wait(seconds):
            card, = [c for c in terminal.cards(self.db)['permissions'] if c['lane'] == 'garden']
            self.assertFalse(here.return_value)
            if choice != 'key':
                terminal.answer(self.db, card['id'], 'permission', card['revision'], 'garden', SESSION, ME, store.new_id(),
                                json.dumps(dict(answer='yes' if choice == 'race' else choice)))
            if choice in ('key', 'race'):
                here.return_value = ['owner']
        with mock.patch.multiple(procs, born=lambda _: '1', parent=lambda _: pid, program=lambda _: '/codex'), \
                mock.patch.object(codex, '_files', return_value=[(lock, os.stat(lock).st_ino)]), \
                mock.patch.multiple(lanes, _setup=lambda _: {'home': home}, _matching_pane=lambda *_: '%1'), \
                mock.patch.object(terminal, '_onlookers', return_value=[]) as here, mock.patch.object(terminal, '_fits', return_value=True), \
                mock.patch.object(time, 'sleep', wait), mock.patch.object(terminal.signal, 'signal'):
            terminal._listened(now=True, codex=True)
            self.assertIsNone(ask())
            questions._switch(self.db, True, codex=True)
            with mock.patch.object(os, 'getppid', return_value=pid + 1):
                self.assertIsNone(ask())
            here.assert_not_called()
            for choice, expected in [('yes', 'allow'), ('no', 'deny'), ('key', None), ('race', None)]:
                here.return_value = []
                self.assertEqual(ask(), expected)
                self.assertEqual(terminal.cards(self.db)['ended'][0]['how'], 'passed' if expected else 'handed_over')
            self.assertEqual(self.db.execute('SELECT count(*) FROM answers WHERE used IS NOT NULL').fetchone()[0], 2)

    def test_terminal_only_cards_and_tool_summaries_keep_the_lane(self):
        body = store.as_json({'card': {'terminal_only': 'quotes', 'tool': 'Bash'}, 'held': False})
        with mock.patch.object(caller, 'who', return_value=None):
            for kind, group in (('permission', 'permissions'), ('question', 'in_terminal')):
                self.db.execute("UPDATE items SET kind = ?, body = ?", (kind, body))
                card, = terminal.cards(self.db)[group]
                with self.subTest(group=group):
                    self.assertEqual((card.get('lane'), card['session']), ('l', SESSION))

    def test_only_the_window_and_only_while_switched_on(self):
        calls = [self.answer, lambda: owner.tell(self.db, SESSION, 'Hello', ME, KEY % 2)]
        with mock.patch.object(caller, '_window', return_value=False):
            self.assertEqual([self.refused(call) for call in calls], ['forbidden'] * 2)
        self.db.execute('UPDATE switch SET answering_until = 0')
        self.assertEqual([self.refused(call) for call in calls], ['switched_off'] * 2)

    def test_an_answer_counts_once_and_only_for_what_the_hook_holds(self):
        self.answer()
        self.assertEqual(self.refused(lambda: self.answer(2)), 'already_answered')
        self.assertIsNone(terminal._claim(self.db, SESSION, 'i', 'another revision'))
        self.assertIsNotNone(terminal._claim(self.db, SESSION, 'i', self.revision))
        self.assertIsNone(terminal._claim(self.db, SESSION, 'i', self.revision))

    def test_the_last_look_at_a_key_reports_what_is_recorded_and_changes_nothing(self):
        def look(door, *words):
            with contextlib.redirect_stdout(io.StringIO()) as said:
                door(list(words))
            self.assertNotIn('closed', said.getvalue())
            return json.loads(said.getvalue())

        def files():
            return {name: open(os.path.join(store.home(), name), 'rb').read() for name in os.listdir(store.home()) if not name.endswith('-shm')}  # That one holds only locks.
        ask = store.as_json({'approval': None, 'questions': [{'question': '?', 'options': [{'label': 'a'}], 'multiSelect': False}]})
        self.db.execute("INSERT INTO items VALUES ('a', 'r', 'ask', NULL, 'l', ?, ?, 'open', ?, ?, 0, NULL, NULL)", (SESSION, ask, os.getpid(), procs.born(os.getpid())))
        questions.answer(self.db, 'a', 'r', KEY % 1, [[0]], [None], ME)  # Recorded, and its reply is lost.
        owner.tell(self.db, SESSION, 'Hello', ME, KEY % 2)
        before, said = files(), []
        for key in (KEY % 1, KEY % 2, KEY % 3):
            said.append((look(owner.window, 'close', '--key', key, '--actor', ME), look(questions.for_window, 'close-key', ME, key)))
            self.assertEqual(said[-1], (look(owner.window, 'status', '--key', key), look(questions.for_window, 'admission', ME, key)))
        self.assertEqual([(bool(one['id']), other['admission']) for one, other in said], [(True, 'admitted'), (True, 'not_admitted'), (False, 'not_admitted')])
        self.assertEqual(said[2], ({'v': 1, 'id': None, 'state': 'unknown'}, {'v': 2, 'admission': 'not_admitted'}))
        self.assertEqual(files(), before)

    def test_every_connection_and_every_commit_reaches_the_disk_itself(self):
        with mock.patch.dict(os.environ, BLD_HOME=tempfile.mkdtemp()), store.notebook() as db, store.notebook() as other:
            self.assertEqual([other.execute(f'PRAGMA {name}').fetchone()[0] for name in ('synchronous', 'fullfsync', 'journal_mode')], [2, 1, 'wal'])
            seen, calls = lambda file, call: calls.append((call, os.path.samestat(os.fstat(file), os.stat(store.home())), store.sqlite3.connect(store.home() + '/notebook.sqlite3').execute('SELECT count(*) FROM switch').fetchone()[0])), []
            with mock.patch.object(store.fcntl, 'F_FULLFSYNC', 51, create=True), mock.patch.object(store.fcntl, 'fcntl', side_effect=seen):
                questions._switch(db, True)
            self.assertEqual((calls, store.unsure), ([(51, True, 1)], False))
        with mock.patch.object(store, 'unsure', True), contextlib.redirect_stdout(io.StringIO()) as out:
            for name, module in ('ask', questions), ('withdraw', questions), ('lane-message', ultimate), ('send', messages):
                with mock.patch.object(module, 'command_' + name.replace('-', '_'), return_value=0):
                    self.assertEqual(runpy.run_path(os.path.dirname(os.path.dirname(store.__file__)) + '/bld')['main']([name]), 0)
        self.assertEqual(out.getvalue().count('the disk did not confirm it'), 4)
        with mock.patch.object(store.sqlite3, 'connect', return_value=mock.MagicMock()), self.assertRaisesRegex(store.Refused, 'does not take synchronous'):
            with store.notebook():  # It reads back something else.
                pass

    def test_what_the_disk_does_not_confirm_stands_and_reads_as_not_confirmed(self):
        with mock.patch.dict(os.environ, BLD_HOME=tempfile.mkdtemp()), mock.patch.object(store, 'unsure', False), store.notebook() as db, contextlib.redirect_stdout(io.StringIO()) as out:
            db.execute("INSERT INTO lanes VALUES ('l', 'claude', 'h', 'shop', '/shop', 'shop', 1, NULL, 0, 0)")
            db.execute("INSERT INTO sessions (id, lane, pid, started, state, since, seen) VALUES (?, 'l', ?, ?, 'idle', 0, 0)", (SESSION, os.getpid(), procs.born(os.getpid())))
            questions._switch(db, True)
            tell = lambda: owner._print(lambda db: owner._sent(owner.tell(db, SESSION, 'Hello', ME, KEY % 1)))
            with mock.patch.object(store.fcntl, 'F_FULLFSYNC', 51, create=True), mock.patch.object(caller, 'who', return_value='window'):
                with mock.patch.object(store.fcntl, 'fcntl', side_effect=OSError(5, 'Input/output error')):
                    for _ in range(2):
                        store.unsure = False  # As in a new process.
                        tell()
                    with mock.patch.object(computers, 'question', return_value={'v': 2, 'item': 'i'}):
                        questions.for_window(['answer'])
                    self.assertRaises(store.Refused, computers.note, KEY % 2, 'garden-box')
                store.unsure = False
                with mock.patch.object(store.fcntl, 'fcntl'):
                    tell()
                with mock.patch.object(store.fcntl, 'fcntl', side_effect=OSError(5, 'Input/output error')):  # Its agent gets it all the same.
                    self.assertIn('Hello', messages.take(db, {'id': SESSION, 'pid': os.getpid(), 'started': procs.born(os.getpid()), 'lane': 'l'}, 'hook'))
        self.assertEqual([one.get('result') or one['error'] for one in map(json.loads, out.getvalue().splitlines())], ['unknown', 'unknown', 'unavailable', 'queued'])

    def test_a_helpers_permission_belongs_to_the_chat_that_asked(self):
        pid, record, claim = os.getppid(), terminal.Path(store.home()) / 'record', terminal._claim
        folder = terminal.Path(store.home()) / 'chat' / 'subagents'
        (folder / 'workflows').mkdir(parents=True)
        for path in ('agent-one.jsonl', 'agent-two.jsonl', 'workflows/agent-step.jsonl'):
            (folder / path).touch()
        terminal._listened(now=True)
        yes, keep = {'decision': {'behavior': 'allow'}}, ('one', 'two', 'step', 'dialog', 'once', 'settings')
        handovers = 'changed', 'handed', 'relocated'

        def wait(seconds):
            if seconds == 0.05:
                return record.write_text(good) if case == 'once' else None
            rows = self.db.execute("SELECT id, revision FROM items WHERE session = ? AND state = 'open' ORDER BY rowid", (session,)).fetchall()
            if case in handovers:
                if case == 'changed':
                    record.write_text(good.replace(session, 'next'))
                with self.assertRaises(store.Refused):
                    terminal.answer(self.db, rows[-1][0], 'permission', rows[-1][1], 'other', session, ME, store.new_id(), '{"answer":"yes"}')
                return
            if case == 'two' and len(rows) == 1:
                self.assertEqual(terminal.on_permission(dict(event, agent_id='two'), 'claude'), yes)
            if case in ('settings', 'unreadable'):
                terminal.lanes._record_file.side_effect = [OSError(), record if case == 'settings' else OSError()]
            if case in ('record', 'resume', 'broken', 'once'):
                record.write_text('{' if case in ('broken', 'once') else good.replace(session, 'next'))
            if case in ('resume', 'moved'):
                terminal.lanes.register(self.db, 'claude', 'next', pid, '/shop')
                terminal.lanes.register(self.db, 'claude', session, os.getpid(), '/shop')
            terminal.answer(self.db, rows[-1][0], 'permission', rows[-1][1], lane, session, ME, store.new_id(), '{"answer":"yes"}')
            if case == 'ended':
                terminal.lanes.register(self.db, 'claude', 'next', pid, '/shop')
            if case == 'missing':
                record.unlink()
        def claimed(*args):
            answer = claim(*args)
            if case == 'claimed':
                record.write_text(good.replace(session, 'next'))
            return answer
        for case in keep + ('resume', 'claimed', 'record', 'moved', 'ended', 'missing', 'broken', 'unreadable') + handovers:
            session = store.new_id()
            lane = terminal.lanes.register(self.db, 'claude', session, pid, '/shop')
            good = json.dumps(dict(pid=pid, procStart=procs.born(pid).rpartition('-')[2], sessionId=session, status='waiting', waitingFor='permission prompt', statusUpdatedAt=1))
            record.write_text(good)
            event = dict(session_id=session, tool_name='Read', tool_input={}, cwd='/shop', transcript_path=str(folder.parent), agent_id={'dialog': None, 'step': 'step'}.get(case, 'one'))
            with self.subTest(case=case), mock.patch.object(terminal.lanes, '_record_file', return_value=record), mock.patch.object(time, 'sleep', wait), \
                    mock.patch.object(terminal, '_claim', claimed), mock.patch.object(terminal.signal, 'signal'):
                self.assertEqual(terminal.on_permission(event, 'claude'), yes if case in keep else None)
                if case in handovers:
                    row = self.db.execute('SELECT * FROM items WHERE session = ?', (session,)).fetchone()
                    if case != 'changed':
                        self.assertEqual(terminal.standing(self.db, row), 'open')
                        terminal.lanes.register(self.db, 'claude', 'next', pid, '/shop')
                        if case == 'relocated':
                            terminal.lanes.register(self.db, 'claude', session, os.getpid(), '/shop')
                    self.assertEqual(terminal.standing(self.db, row), 'withdrawn')

    def test_a_held_helper_does_not_run_ps_each_second_on_a_mac(self):
        pid, record, looks = os.getppid(), terminal.Path(store.home()) / 'record', []

        def wait(seconds):
            if seconds == 1:
                looks.append(ps.call_count)
                self.assertLessEqual(len(looks), 2)
                if len(looks) == 2:
                    item, revision = self.db.execute("SELECT id, revision FROM items WHERE session = 'chat'").fetchone()
                    terminal.answer(self.db, item, 'permission', revision, lane, 'chat', ME, store.new_id(), '{"answer":"yes"}')
                    ps.return_value = 'later'
        with mock.patch.multiple(procs, MAC=True, ancestors=lambda: [pid]), mock.patch.object(procs, '_ps', return_value='then') as ps, \
                mock.patch.object(terminal.lanes, '_record_file', return_value=record), mock.patch.object(time, 'sleep', wait), mock.patch.object(terminal.signal, 'signal'):
            lane = terminal.lanes.register(self.db, 'claude', 'chat', pid, '/shop')
            record.write_text(json.dumps(dict(pid=pid, procStart='then', sessionId='chat')))
            terminal._listened(now=True)
            event = dict(session_id='chat', tool_name='Read', tool_input={})
            helper = dict(held=True, name='one', transcript=str(record))
            self.assertIsNone(terminal._beside(event, 'permission', {'terminal_only': None}, helper))
            self.assertEqual(looks, [looks[0], looks[0]])

    def test_a_question_that_no_phone_can_show_goes_back_only_when_a_phone_would_have_had_it(self):
        def ask(question, *labels):
            asked = {'question': question, 'header': 'Now', 'multiSelect': False, 'options': [{'label': one, 'description': ''} for one in labels]}
            return terminal.on_permission({'tool_name': 'AskUserQuestion', 'session_id': SESSION, 'tool_input': {'questions': [asked]}}, 'claude')
        lane = {'id': SESSION, 'pid': os.getppid(), 'lane': 'l', 'started': 'then'}
        with mock.patch.object(terminal.lanes, 'current', return_value=lane), mock.patch.object(terminal, '_beside', return_value=None) as beside:
            self.assertIsNone(ask('Say "x"="y"?', 'Yes', 'No'))  # No window reads the cards, so the terminal keeps it.
            terminal._listened(now=True)
            for words, asked in (('quotation marks', ('Say "x"="y"?', 'Yes', 'No')), ('one line', ('Now?\nReally?', 'Yes', 'No')), ('different words', ('Now?', 'Yes', 'Yes'))):
                self.db.execute("DELETE FROM items WHERE kind = 'question'")
                decision = ask(*asked)['decision']
                self.assertEqual((decision['behavior'], words in decision['message'], beside.call_count), ('deny', True, 1))
            self.assertIsNone(ask('Now\u200b?', 'Yes', 'No'))
            self.db.execute('UPDATE switch SET answering_until = 0')
            self.assertIsNone(ask('Now?', 'Yes', 'Yes'))
            self.assertEqual([call[0][2]['terminal_only'] for call in beside.call_args_list], ['quotes', 'hidden_text', 'same_words'])

    def test_a_question_goes_back_at_most_twice_in_a_row(self):
        lane = {'id': SESSION, 'pid': os.getppid(), 'lane': 'l', 'started': 'then'}

        def back(why='quotes'):
            with mock.patch.object(terminal, '_unfit', return_value=why):
                return terminal.on_question({'session_id': SESSION, 'tool_name': 'AskUserQuestion', 'tool_input': {'questions': []}}, 'claude') is not None

        def beside(event, kind, card):  # Like the real one: the card stands in the notebook, and the terminal answers.
            body = store.as_json({'card': card})
            self.db.execute("INSERT INTO items (id, revision, kind, lane, session, body, state, created) VALUES (?, 'r', 'question', 'l', ?, ?, 'terminal', ?)",
                            (store.new_id(), SESSION, body, time.time()))
        terminal._listened(now=True)
        with mock.patch.object(terminal.lanes, 'current', return_value=lane), mock.patch.object(terminal, '_beside', beside):
            self.assertEqual([back() for _ in range(5)], [True, True, False, False, False])
            self.assertEqual((back(None), back(), back(), back()), (False, True, True, False))
            lane['started'] = 'now'
            self.assertEqual([back() for _ in range(3)], [True, True, False])
            self.db.execute("DELETE FROM items WHERE id = 'i'")
            self.assertEqual(terminal.cards(self.db)['prompts'] + terminal.cards(self.db)['in_terminal'], [])
