import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import tests  # The guard, before all of bld.
from bldlib import changes, lanes, store

MINE, THEIRS = '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'


class Lanes(unittest.TestCase):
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
                mock.patch.object(changes, '_holder', return_value=('bld undo', 'end it')) as holder:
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
