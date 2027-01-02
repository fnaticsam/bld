import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import tests  # The guard, before all of bld.
from bldlib import changes, codex, lanes, messages, store

MINE, THEIRS = '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'


class Lanes(unittest.TestCase):
    def test_window_starts(self):
        from bldlib import caller, lane_start
        def launch(db, lane, terminal, folder, command, ultimate, read_only, record):
            db.execute("INSERT INTO starts VALUES (?,42,'42')", (lane,))
            record(42, '42')
            if agent == 'claude': lanes.register(db, agent, MINE, 42, folder, 'garden')
            self.assertNotEqual(os.getpid(), parent); os._exit(42)
        def tap(**more): return lane_start.handle('start', **{**key, 'agent': agent, **more}, kind='project', project='garden')
        for agent in ('claude', *lanes.READ_ONLY):
            with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), mock.patch.object(caller, 'allowed') as allowed, \
                    mock.patch.object(changes, '_holder', return_value=('bld start (process 42)', 'wait')), mock.patch.multiple(lanes, _runs=lambda _: False, _program=str, _matching_pane=lambda *_: '%1', _run=launch), \
                    mock.patch.multiple(codex, command=mock.DEFAULT, launched=lambda _: True), mock.patch.multiple(lanes.procs, born=str, ancestors=lambda _: []):
                parent, folder, key = os.getpid(), home + '/garden', dict(actor='ultimate:me', host=lanes._host_now(), request='a' * 64)
                os.symlink(home, folder)
                for enabled, allowed.return_value, code in ((False, True, 'disabled'), (True, False, 'forbidden'), (True, True, 'folder')):
                    changes.write(home + '/settings.json', store.as_json(dict(window_starts=enabled, projects=[dict(folder=folder)], agents=list(lanes.AGENTS))))
                    self.assertEqual(tap()['code'], code)
                os.unlink(folder); os.mkdir(folder)
                children = [os.fork() or os._exit(int(tap()['result'] != 'opened')) for _ in range(2)]
                self.assertEqual(sorted(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in children), [0, 42])
                self.assertEqual([lane_start.handle('started', **key)['result'], tap(request='b' * 64)['result']], ['opened', 'opened'])
                self.assertEqual(tap(agent='codex' if agent == 'claude' else 'claude', request='c' * 64)['code'], 'taken')
                with mock.patch.object(lanes.procs, 'born', return_value='later'): self.assertEqual(tap()['code'], 'ended')
    def test_gemini_observes_only_a_matching_chat(self):
        from bldlib import gemini, setup
        from bldlib import owner
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home, GEMINI_SESSION_ID=MINE), store.notebook() as db, \
                mock.patch.multiple(lanes.procs, born=str, parent=lambda _: 42, program=lambda pid: '/gemini' if pid == 42 else '/sh'), \
                mock.patch.multiple(lanes, _claude_sessions=lambda _: [], _setup=lambda _: dict(home=home, real='/gemini')):
            lanes._save_lane(db, 'garden', 'gemini', 'garden', home, True)
            db.execute("INSERT INTO starts VALUES ('garden', 42, '42')")
            chat = home + '/.gemini/tmp/project/chats/session.jsonl'
            os.makedirs(os.path.dirname(chat))
            changes.write(chat, store.as_json(dict(sessionId=MINE)) + '\n')
            with mock.patch.multiple(sys, argv=['hook', home], stdin=mock.DEFAULT) as fake:
                fake['stdin'].buffer.read.return_value = store.as_json(dict(session_id=MINE, transcript_path=chat, hook_event_name='BeforeAgent', timestamp=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())))
                gemini._hook()
            self.assertTrue(dict(agent='gemini', chat_file=chat, session_id=MINE, state='working').items() <= lanes.feed(db)['lanes'][0].items())
            lanes._save_lane(db, 'shop', 'claude', 'shop', home, True)
            first = messages.save(db, 'lane', 'hello', 'garden', from_lane='shop')
            with mock.patch.multiple(sys, argv=['hook', home, '--messages'], stdin=fake['stdin']), \
                    mock.patch('builtins.print') as output, mock.patch.object(lanes.procs, 'ancestors', return_value=[42]):
                gemini._hook()
                self.assertIn('another agent', json.loads(output.call_args.args[0])['hookSpecificOutput']['additionalContext'])
                messages.command_send(['shop', 'on my way'])
                messages.command_reply([first, 'hi'])
                self.assertEqual([m['from']['lane'] for m in messages.rows(db)[:2]], ['garden', 'garden'])
                with mock.patch.object(owner.caller, 'who', return_value='window'), mock.patch.object(owner.terminal, 'answering', return_value=True):
                    owner.tell(db, MINE, 'look', 'ultimate:me', THEIRS, gemini_lane='garden')
                fake['stdin'].buffer.read.return_value = fake['stdin'].buffer.read.return_value.replace('BeforeAgent', 'AfterAgent')
                output.reset_mock()
                for _ in range(2):
                    gemini._hook()
                output.assert_called_once()
                self.assertRegex(output.call_args.args[0], '"decision": "deny".*no approval.*look')
                self.assertEqual(messages.rows(db)[0]['state'], 'read')
            changes.write(chat, store.as_json(dict(sessionId=THEIRS)) + '\n')
            self.assertNotIn('session_id', lanes.feed(db)['lanes'][0])
            self.assertRaisesRegex(store.Refused, 'Gemini', messages.save, db, 'owner', 'hello', 'garden')
            old, log = '{ /* mine */ "theme" : "dark", "hooks": {"AfterAgent":[{"hooks":[]}]}}', changes.journal()
            changes.write(home + '/.gemini/settings.json', old)
            group, kind, path, value = setup._gemini_hooks(dict(home=home))
            prior = json.loads(store.as_json(value).replace(' --messages 2>/dev/null', ' >/dev/null 2>&1'))
            changes.make(changes.finish(dict(group=group, kind=kind, path=path, value=prior), log), log)
            changes.write(path, changes._bytes(path).decode().replace('dark', 'light'))
            group, kind, path, value = setup._gemini_hooks(dict(home=home))
            changes.make(changes.finish(dict(group=group, kind=kind, path=path, value=value), log), log)
            self.assertEqual(changes.read_json(path)['hooks']['AfterAgent'], [{'hooks': []}, value[3][1]])
            changes.write(path, changes._bytes(path).decode().replace('dark', 'light'))
            changes.put_back(path, log)
            self.assertEqual(changes._bytes(path).decode(), old.replace('dark', 'light'))

    def test_codex_has_no_mail_or_lane_authority(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), store.notebook() as db, \
                mock.patch.multiple(lanes.procs, born=lambda pid: str(pid), ancestors=lambda pid=None: [42] if pid else [43, 42]):
            lanes._save_lane(db, 'garden', 'codex', 'garden', home, True)
            lanes.register(db, 'claude', MINE, 43, home, 'shop')
            db.execute("INSERT INTO starts VALUES ('garden', 42, '42')")
            for sender in ('lane', 'owner', 'forwarded', 'owner_answer'):
                for kind in ('note', 'question', 'result'):
                    with self.assertRaisesRegex(store.Refused, 'Write in Codex itself'):
                        messages.save(db, sender, 'hello', 'garden', type=kind, reply_to='first', repeat_key='again')
            self.assertFalse(db.execute('SELECT 1 FROM messages').fetchone())
            with self.assertRaisesRegex(store.Refused, 'Codex'):
                lanes.current(db)
            with self.assertRaisesRegex(store.Refused, 'Codex'):
                lanes.register(db, 'claude', THEIRS, 44, home, 'other')
            self.assertFalse(db.execute('SELECT 1 FROM sessions WHERE pid = 44').fetchone())

    def test_long_codex_turn(self):
        with tempfile.TemporaryFile() as chat:
            chat.write(b'{"type":"event_msg","payload":{"type":"task_started"}}\n')
            chat.write(b'{}\n' * ((512 * 1024 - 80) // 3))
            chat.write(b'{"type":"event_msg","payload":{"type":"task_complete"}}')
            chat.flush()
            self.assertEqual(codex._state(chat), 'working')
            chat.seek(0, os.SEEK_END)
            chat.write(b'\n')
            chat.flush()
            self.assertEqual(codex._state(chat), 'idle')
            chat.seek(9 * 1024 * 1024)
            chat.write(b'\n')
            chat.flush()
            self.assertEqual(codex._state(chat), 'unknown')

    def test_latest_held_chat(self):
        with tempfile.TemporaryDirectory() as folder:
            home = os.path.realpath(folder)
            os.makedirs(home + '/sessions/2026/12/31')
            files = []
            for index, chat in enumerate((MINE, THEIRS)):
                lock = home + '/' + chat + '.lock'
                open(lock, 'w').close()
                files.append((lock, os.stat(lock).st_ino))
                path = home + '/sessions/2026/12/31/rollout-time-' + chat + '.jsonl'
                with open(path, 'w') as file:
                    file.write('{"type":"session_meta","payload":{"source":"cli"}}\n')
                    for marker in ('task_started', 'turn_aborted'):
                        file.write('{"type":"event_msg","payload":{"type":"' + marker + '"}}\n')
                os.utime(path, (index, index))
            with mock.patch.object(codex, '_files', return_value=files), mock.patch.multiple(lanes.procs, program=lambda _: '/codex', born=lambda _: '1'), \
                    mock.patch.multiple(lanes, _claude_sessions=lambda _: [], _setup=lambda _: {'home': home}), mock.patch.dict(os.environ, BLD_HOME=home), store.notebook() as db:
                lanes._save_lane(db, 'garden', 'codex', 'garden', home, True)
                db.execute("INSERT INTO starts VALUES ('garden', 42, '1')")
                row, = lanes.feed(db)['lanes']
                self.assertEqual((row['session_id'], row['thread_id'], row['state']), (THEIRS, THEIRS, 'idle'))
                with open(path, 'w') as file:
                    file.write('{"type":"session_meta","payload":{"source":{"subagent":"review"}}}\n')
                with self.subTest('subagent'):
                    row, = lanes.feed(db)['lanes']
                    self.assertEqual(row.get('thread_id'), MINE)
                os.unlink(path)
                with self.subTest('new chat'):
                    row, = lanes.feed(db)['lanes']
                    self.assertEqual((row.get('thread_id'), row.get('session_id'), row['state']), (None, None, 'unknown'))

    def test_ultimate_default_name(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), store.notebook() as db, \
                mock.patch.object(lanes.procs, 'born', return_value='1'):
            folder = home + '/garden'
            lanes._save_lane(db, 'one', 'codex', 'garden', folder, True)
            with self.assertRaisesRegex(store.Refused, 'belongs to'):
                lanes.register(db, 'ultimate', MINE, 42, folder, 'garden')
            lane = lanes.register(db, 'ultimate', MINE, 42, folder)
            self.assertEqual(lanes.find(db, lane)['name'], 'garden-pi')
            lanes.register(db, 'ultimate', MINE, 42, folder, 'new')
            self.assertEqual(lanes.find(db, lane)['name'], 'garden-pi')
            other = lanes.register(db, 'ultimate', THEIRS, 43, home + '/other/garden')
            self.assertEqual(lanes.find(db, other)['name'], 'garden-pi-2')

    def test_only_a_released_pane_runs_its_agent(self):
        with tempfile.TemporaryDirectory() as home:
            tmux, waited, ran = (home + '/' + name for name in ('tmux', 'waited', 'ran'))
            with open(tmux, 'w') as script:
                script.write('#!/bin/sh\n: > "$2"\nexec /bin/sleep 10\n')
            os.chmod(tmux, 0o700)
            open_ = lambda: subprocess.run(['/bin/sh', '-c', lanes.WAIT, 'bld', home, sys.executable, tmux, waited, 'channel',
                                            str(time.clock_gettime(time.CLOCK_MONOTONIC) - 1), '/bin/sh', '-c', ': > "$1"', 'agent', ran], timeout=8).returncode
            self.assertEqual((open_(), os.path.exists(waited), os.path.exists(ran)), (1, True, False))
            with open(tmux, 'w') as script:
                script.write('#!/bin/sh\nexit 0\n')
            self.assertEqual((open_(), os.path.exists(ran)), (0, True))

    def test_only_a_missing_account_ends_a_session_quietly(self):
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_ENTRYPOINT': 'cli'}):
            with mock.patch('pwd.getpwuid', side_effect=KeyError('uid not found')):
                lanes.on_end({'session_id': 's'}, 'claude')
            with mock.patch.object(lanes, '_agent', side_effect=KeyError('another')), self.assertRaises(KeyError):
                lanes.on_end({'session_id': 's'}, 'claude')

    def test_a_lane_finds_bld_behind_the_owners_own_programs(self):
        with mock.patch.dict(os.environ, {'PATH': '/usr/bin:/bin', 'HOME': '/nowhere'}):
            path = lanes._environment()['PATH']
            self.assertTrue(path.startswith('/usr/bin:/bin:') and lanes.other_bld(path) is None and lanes._with_bld(path) == path, path)

    def test_start_uses_the_changes_lock_until_the_lane_is_noted(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {'BLD_HOME': home}), \
                mock.patch.multiple(lanes, _program=lambda _: '/codex', _runs=mock.Mock(), _run=mock.DEFAULT, live=lambda *_: not changes._alone and lanes._run.called) as fake, \
                mock.patch.object(codex, 'command', return_value=['/codex']), mock.patch.object(changes, '_holder', return_value=('bld undo', 'end it')) as holder:
            fake['_run'].side_effect = lambda *_: self.assertTrue(changes._alone)
            lanes._runs.side_effect = lambda _: not changes._alone and fake['_run'].called
            with mock.patch.object(changes.fcntl, 'flock', side_effect=BlockingIOError), self.assertRaisesRegex(store.Refused, 'bld undo is at work'):
                lanes._start('garden', 'codex', home)
            lanes._runs.assert_not_called()
            holder.return_value = ('bld start (process 42)', 'end it')
            with mock.patch.object(changes.fcntl, 'flock', side_effect=[BlockingIOError, BlockingIOError, None]), mock.patch.object(lanes.time, 'sleep'):
                lanes._start('garden', 'codex', home)
            self.assertFalse(changes._alone)
            fake['_run'].assert_called_once()

    def test_a_session_that_a_program_started_is_no_lane(self):
        kinds = ['cli', 'claude-vscode', 'pi-agent', 'sdk-ts', None]
        listed = [{'sessionId': str(at), 'cwd': '/garden', 'pid': at} for at in range(len(kinds))]
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {'BLD_HOME': home + '/bld'}), store.notebook() as db, \
                mock.patch.multiple(lanes, _claude_sessions=lambda: listed, _claude_says=lambda one: {}, _record=lambda pid: {'entrypoint': kinds[pid]}):
            self.assertEqual({one[0]['id'] for one in lanes._all(db)}, {lanes._session_lane_id(db, one) for one in '014'})

    def test_a_lane_in_a_scope_of_its_own_ends_with_the_tmux_that_holds_it(self):
        above, groups = {2: [1], 3: [2, 1], 5: [4, 1]}, {2: '0::/app.slice/bld.service/core\n', 4: '0::/app.slice/tmux-spawn-1.scope\n'}
        with mock.patch.multiple(lanes.procs, MAC=False, ancestors=lambda pid: above[pid]), \
                mock.patch.object(lanes, '_cgroup', lambda pid: groups.get(pid, f'0::/app.slice/tmux-spawn-{pid}.scope\n')):
            self.assertEqual([lanes._in_window(pid) for pid in (2, 3, 5)], [True, True, False])  # The third one's tmux stands outside.

    @unittest.skipIf(lanes.procs.MAC, 'a Mac has no /proc')
    def test_a_hidden_process_of_another_user_is_no_traceback(self):
        """With hidepid=1 nobody can read what /proc says about process 1, where every line of parents ends."""
        def hidden(path, *more, **named):
            if str(path).startswith('/proc/1/'):
                raise PermissionError(13, 'Permission denied', path)
            return whole(path, *more, **named)
        whole = open
        with mock.patch('builtins.open', hidden):
            self.assertIn(1, lanes.procs.ancestors())
            self.assertFalse(lanes._in_window(os.getpid()))
            with self.assertRaises(PermissionError):  # Of the process itself it must be known. `ending` makes "cannot tell" of it.
                lanes._in_window(1)

    def test_undo_of_an_empty_terminal_server(self):
        """A Mac's job keeps the server without a lane, and tmux then has no pane to list."""
        def tmux(*asked):
            return mock.Mock(returncode=int(asked[0] in broken), stdout='')
        stop = mock.Mock()
        with mock.patch.multiple(lanes, own_server=lambda: True, _listens=lambda: True, _held=dict, _ask_tmux=tmux, _until_closed=mock.Mock()):
            broken = ['list-panes']
            lanes.close_all(stop, {})
            stop.assert_called_once()
            broken = ['list-panes', 'list-sessions']
            with self.assertRaises(store.Refused):
                lanes.close_all(stop, {})
            stop.assert_called_once()

    def test_what_bld_cannot_find_out_is_never_an_empty_list(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {'BLD_HOME': home + '/bld'}), mock.patch.multiple(lanes, _program=lambda name: home + '/claude', _account=lambda: home):
            with store.notebook():
                pass
            self.assertEqual([one for one, _ in lanes.ending().values()], [None])  # It is there, but does not start.
            for says, known in (('echo "[]"', True), ('echo "[]"; exit 1', False), ('echo no', False), ("echo '[{}]'", False)):
                with open(os.open(home + '/claude', os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o700), 'w') as file:
                    file.write('#!/bin/sh\n' + says)
                self.assertEqual([one for one, _ in lanes.ending().values()], [] if known else [None], says)
            with mock.patch.multiple(lanes, _ask_claude=lambda: [], _listens=lambda: True, own_server=lambda: True, _ask_tmux=lambda *_: mock.Mock(returncode=1)):
                self.assertEqual([one for one, _ in lanes.ending().values()], [None])
                with self.assertRaises(store.Refused):  # Undo ends all of them, so it must know them.
                    lanes.ending(undo=True)
            with store.notebook() as db:
                lanes.register(db, 'claude', THEIRS, os.getpid(), home, 'shop')
            with mock.patch.object(lanes, '_ask_claude', lambda: []), mock.patch.object(lanes, '_in_window', side_effect=PermissionError):
                self.assertEqual([one for one, _ in lanes.ending().values()], [None])

    def test_a_claude_code_in_the_window_that_nothing_names_is_not_dropped(self):
        """The list can lack one, or its pid. Old background sessions in it, agents that a program runs, and calls that end soon must not make bld ask."""
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {'BLD_HOME': home + '/bld'}), mock.patch.object(lanes, 'PASSING', 1):
            with store.notebook():
                pass
            start = lambda *words: subprocess.Popen(['/bin/sh', '-c', *words], stdin=subprocess.PIPE, start_new_session=True)
            stays, passes = start('read x'), start('sleep 0.3')
            self.addCleanup(stays.wait)
            self.addCleanup(stays.stdin.close)
            self.addCleanup(passes.communicate)
            old, whole = {'sessionId': THEIRS, 'cwd': home, 'kind': 'background'}, {'sessionId': MINE, 'cwd': home, 'pid': stays.pid}
            for listed, claude, record, inside, right in (([old], (passes, stays), {}, True, [None]), ([old], (passes,), {}, True, []), ([old], (stays,), {}, False, []),
                                                          ([whole], (stays,), {}, True, ['w']), ([old, {'pid': stays.pid}], (), {}, True, [None]),
                                                          ([old], (stays,), {'entrypoint': 'sdk-cli', 'main': os.getppid()}, True, []), ([old], (stays,), {'entrypoint': 'sdk-cli', 'main': os.getpid(), 'cwd': '/a/garden'}, True, ['w'])):
                numbers = {one.pid for one in claude}
                with mock.patch('bldlib.services.lock', lambda: (None, record.get('main', 0))), \
                        mock.patch.multiple(lanes, _ask_claude=lambda: listed, _server=lambda: None, _in_window=lambda pid: inside and pid in (stays.pid, passes.pid), label=lambda lane: 'w',
                                         _is_claude=lambda pid, _: pid in numbers, _record=lambda pid: record, _record_file=lambda pid: home if record and pid == stays.pid else ''):
                    self.assertEqual([name for name, _ in lanes.ending().values()], right, (listed, inside))
            os.unlink(home + '/bld/notebook.sqlite3')  # Then nobody asks Claude Code, and the processes are looked at all the same.
            with mock.patch.multiple(lanes, _ask_claude=None, _server=lambda: None, _in_window=lambda pid: pid == stays.pid, _is_claude=lambda pid, _: pid == stays.pid, _record=lambda pid: {}):
                self.assertEqual([name for name, _ in lanes.ending().values()], [None])

    def test_a_live_session_cannot_be_taken(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.environ['BLD_HOME'] = os.path.join(folder.name, 'bld')
        with store.notebook() as db, mock.patch.object(lanes, '_claude_sessions', lambda: []):
            lanes.register(db, 'claude', THEIRS, os.getppid(), folder.name, 'shop')
            self.assertEqual([one[-1] for one in lanes._all(db)], [{'session_id': THEIRS, 'pid': os.getppid()}])
            before = tuple(db.execute('SELECT * FROM sessions').fetchone())
            with self.assertRaises(store.Refused):  # Even with a record that names it.
                lanes.register(db, 'claude', THEIRS, os.getpid(), folder.name)
            with mock.patch.object(lanes, '_agent', lambda: os.getpid()), \
                    mock.patch.object(lanes, '_record', lambda pid: {'sessionId': MINE, 'entrypoint': 'cli'}):
                for made_up in (THEIRS, folder.name + '\0shop'):
                    with self.assertRaises(store.Refused):
                        lanes.on_start({'session_id': made_up, 'cwd': folder.name}, 'claude')
                self.assertEqual(before, tuple(db.execute('SELECT * FROM sessions').fetchone()))
                db.execute("UPDATE sessions SET state = 'ended'")
                with self.assertRaises(store.Refused):
                    lanes.on_start({'session_id': THEIRS, 'cwd': folder.name}, 'claude')


if __name__ == '__main__':
    unittest.main()
