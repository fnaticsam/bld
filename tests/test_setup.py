import contextlib
import http.server
import io
import itertools
import json
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import threading
import time
import types
import unittest
import unittest.mock

import tests  # The guard, before all of bld.
from bldlib import changes, check, computers, lanes, messages, phone, services, setup, store


ME = {'UserID': 1, 'HostName': 'box', 'DNSName': 'box.tail1.ts.net.', 'OS': 'linux', 'TailscaleIPs': ['100.64.0.1', 'fd7a:115c:a1e0::1']}
PEERS = {name: {**ME, 'HostName': name, 'DNSName': f'{name}.tail1.ts.net.', 'TailscaleIPs': there} for name, there in (('shed', ['100.64.0.3', 'fd7a:115c:a1e0::3']), ('phone', ['100.64.0.4']))}
NAMED = {'BackendState': 'Running', 'Self': ME, 'User': {'1': {'LoginName': 'you@example.com'}}, 'Peer': PEERS}
# Silent; logged out; a login without addresses; the same while the others are already listed.
UNNAMED = [{}, {'BackendState': 'NeedsLogin', 'Self': {'UserID': 1, 'TailscaleIPs': None}, 'User': None, 'Peer': None}, {**NAMED, 'Self': {**ME, 'TailscaleIPs': None}, 'Peer': None},
           {**NAMED, 'BackendState': 'Starting', 'Self': {**ME, 'TailscaleIPs': []}}]


class Guards(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        os.environ['BLD_HOME'] = os.path.join(self.folder.name, 'bld')
        os.mkdir(os.environ['BLD_HOME'], 0o700)
        self.path = os.path.join(self.folder.name, 'settings.json')
        account = unittest.mock.patch.object(lanes, '_account', lambda: self.folder.name)  # Else it reads the person's own sessions.
        account.start()
        self.addCleanup(account.stop)
        self.lingers, self.served, store.out = services.lingers, services.served, False  # As in a new process.
        asks = unittest.mock.patch.multiple(services, lingers=lambda: False, served=lambda limit=30: {})  # An undo without notes asks for both.
        asks.start()
        self.addCleanup(asks.stop)

    def test_a_name_that_stands_twice_is_refused(self):
        changes.write(self.path, '{"hooks": {"Stop": [], "Stop": []}}')
        with self.assertRaises(store.Refused):
            changes.read_json(self.path)

    def test_only_a_file_that_may_be_empty_is_told_to_hold_an_empty_object(self):
        own = [setup._in_home('project/.ultimate/settings.json'), self.folder.name + '/garden/.ultimate/settings.json', setup._in_home('settings.json'), setup._in_home('setup.json')]
        for path in [*own, self.folder.name + '/.claude/settings.json']:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            for text in '', '[]':
                changes.write(path, text)
                with self.assertRaises(store.Refused) as said:
                    changes.read_json(path)
                self.assertEqual('{}' in str(said.exception), path not in own, path)
        os.symlink(setup._in_home(), self.folder.name + '/linked')
        for home in self.folder.name + '/linked', setup._in_home() + '/':
            with unittest.mock.patch.dict(os.environ, BLD_HOME=home):
                for look in changes.journal, setup._answers:
                    self.assertRaisesRegex(store.Refused, r'JSON object\.$', look)
        self.assertRaisesRegex(store.Refused, 'Repair them with: bld setup', setup.window_devices)

    def test_this_computer_is_never_an_allowed_device(self):
        with self.assertRaises(store.Refused):
            setup._read_devices([], {}, {'Self': {'TailscaleIPs': ['100.64.0.1']}})('100.64.0.2, 100.64.0.1')

    def test_setup_finds_projects_and_looks_into_no_closed_folder(self):
        home = os.path.realpath(self.folder.name)
        for name in ('projects/shop', 'code/shop', 'code/a\x1bb', 'Documents/private', 'elsewhere/garden'):
            os.makedirs(os.path.join(home, name, '.git'))
        os.symlink(home + '/Documents', home + '/work')
        os.mkdir(home + '/projects/linked')
        changes.write(home + '/projects/linked/.git', 'gitdir: elsewhere')
        changes.write(home + '/.claude.json', json.dumps({'projects': {home + '/elsewhere/garden': {}, home + '/Documents/private': {}, home: {}}}))
        looked, listdir = [], os.listdir
        with unittest.mock.patch.dict(os.environ, {'HOME': home, 'TMPDIR': '/nowhere'}), unittest.mock.patch.object(setup, 'TEMPORARY', ()), \
                unittest.mock.patch.object(os, 'getcwd', return_value=home), unittest.mock.patch.object(os, 'listdir', lambda path: looked.append(path) or listdir(path)):
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
            known = setup._find_projects([])
        self.assertEqual([os.path.relpath(one, home) for one in known], ['elsewhere/garden', 'code/a\x1bb', 'code/shop', 'projects/shop'])
        self.assertFalse([one for one in looked if 'Documents' in one or one.endswith('work')])
        read = setup._read_folders(known, 3)
        self.assertEqual(read(f'garden, 3, {home}/projects'), [known[0], known[2], home + '/projects'])
        for text, words in (('shop', f'3 ({known[2]}), {known[3]}.'), ('infinite', 'No project here is called infinite. Choose a number'), ('4', 'called 4'), ('x\x1b', 'x\ufffd')):
            with self.assertRaises(store.Refused) as refused:
                read(text)
            self.assertIn(words, str(refused.exception))

    def test_a_copy_of_the_program_is_closed_to_the_group(self):
        source = os.path.join(self.folder.name, 'compat')
        os.mkdir(source)
        changes.write(os.path.join(source, 'lane-list'), '')
        os.chmod(os.path.join(source, 'lane-list'), 0o775)
        changes.copy(source, os.path.join(self.folder.name, 'copy'))
        self.assertEqual(os.stat(os.path.join(self.folder.name, 'copy/lane-list')).st_mode & 0o777, 0o755)

    def test_the_service_hands_nothing_of_the_shell_to_the_window(self):
        with unittest.mock.patch.dict(os.environ, {'NODE_OPTIONS': '--import /planted.mjs'}):
            text = ''.join(services.files('/bin/sh', '/release', '/project', []).values())
        self.assertNotIn('planted', text)
        self.assertRegex(text, '(?s)/usr/bin/env.{1,40}-i')

    def test_an_agent_cannot_run_setup_or_undo(self):
        with unittest.mock.patch.object(phone, '_typed_by_a_person', return_value=False):
            for command in (lambda: setup.command_setup([]), lambda: setup.command_undo([]), lambda: setup._only_owner('bld service stop')):
                with self.assertRaises(store.Refused) as refused:
                    command()
                self.assertEqual(refused.exception.code, 'owner_only')

    def test_a_file_that_changed_after_the_plan_is_left_alone(self):
        log = changes.journal()
        change = changes.finish({'group': 'bld', 'kind': 'json', 'path': self.path, 'value': [[['port'], 4750]]}, log)
        changes.write(self.path, '{"newer": 1}')
        with self.assertRaises(store.Refused):
            changes.make(change, log)
        self.assertEqual(changes.read_json(self.path), {'newer': 1})

    def test_copies_keep_user_attributes_and_the_safety_copy_is_private(self):
        changes.write(self.path, '{"own": 1}')
        os.chmod(self.path, 0o644)
        try:
            os.setxattr(self.path, 'user.note', b'mine')
        except (OSError, AttributeError) as error:
            self.skipTest(str(error))
        changes.copy(self.path, self.path + '.copy')
        with unittest.mock.patch.object(changes, '_parted', return_value=({}, [])):
            changes._take_out(self.path, {'after': ''}, self.path + '.copy')
        self.assertEqual((os.stat(self.path + '.before-undo').st_mode & 0o777, os.getxattr(self.path + '.copy', 'user.note')), (0o600, b'mine'))
        os.chmod(self.path + '.copy', 0o400)
        changes.copy(self.path + '.copy', self.path + '.closed')
        with unittest.mock.patch.object(os, 'listxattr', side_effect=OSError(changes.errno.ENOTSUP, 'not supported')):
            changes.copy(self.path, self.path + '.bare')
        self.assertEqual((os.getxattr(self.path + '.closed', 'user.note'), [name for name in os.listdir(self.folder.name) if '.bld-new-' in name]), (b'mine', []))

    def test_mac_refuses_to_replace_settings_with_an_access_list(self):
        path = self.path + ' with\n 0: everyone deny write'
        changes.write(path, '{}')
        change = {'kind': 'json', 'path': path, 'value': [[['port'], 4750]]}
        line = b'-rw-------@ 1 owner staff 2 Dec 31 12:00 ' + os.fsencode(path) + b'\n'
        with unittest.mock.patch.object(changes.procs, 'MAC', True), unittest.mock.patch.object(subprocess, 'check_output') as look:
            look.return_value = line + b' 0: everyone deny write\n'
            with self.assertRaisesRegex(store.Refused, 'access list.*') as said:
                changes.finish(change, {'paths': {}})
            self.assertIn(path, str(said.exception))
            look.return_value = line
            changes.finish(change, {'paths': {}})
            look.side_effect = OSError()
            self.assertRaises(store.Refused, changes.finish, change, {'paths': {}})

    def test_settings_keep_their_access_list(self):
        key = 'system.posix_acl_access'
        acl = bytes.fromhex('02000000 01000600ffffffff 02000400') + os.getuid().to_bytes(4, 'little')
        acl += bytes.fromhex('04000000ffffffff 10000400ffffffff 20000000ffffffff')
        changes.write(self.path, '{}')
        try:
            os.setxattr(self.path, 'user.note', b'mine')
            os.setxattr(self.path, key, acl)
        except (OSError, AttributeError) as error:
            self.skipTest(str(error))
        changes.copy(self.path, self.path + '.copy')
        changes.write(self.path, 'new')
        self.assertEqual([key in os.listxattr(path) and os.getxattr(path, key) for path in (self.path, self.path + '.copy')], [acl, acl])
        self.assertIn('user.note', os.listxattr(self.path + '.copy'))

    def test_a_lost_group_or_a_late_chmod_closes_settings(self):
        changes.write(self.path, '{}')
        stat, other = os.stat, types.SimpleNamespace(st_mode=0o644, st_gid=123456)
        with unittest.mock.patch.object(os, 'stat', lambda path: other if path == self.path else stat(path)), unittest.mock.patch.object(os, 'chown', side_effect=OSError):
            changes.write(self.path, 'new')
        group = os.stat(self.path).st_mode & 0o777
        os.chmod(self.path, 0o644)
        with unittest.mock.patch.object(os, 'link', side_effect=lambda *args, **kwargs: os.chmod(self.path, 0o600)):
            changes.write(self.path, 'last', changes.fingerprint(self.path, 'file'))
        self.assertEqual((group, os.stat(self.path).st_mode & 0o777), (0o600, 0o600))

    def test_undo_keeps_settings_that_were_made_private(self):
        changes.write(self.path, '{}')
        os.chmod(self.path, 0o644)
        log = changes.journal()
        changes.make(changes.finish({'group': 'bld', 'kind': 'json', 'path': self.path, 'value': [[['port'], 4750]]}, log), log)
        os.chmod(self.path, 0o600)
        changes.put_back(self.path, log)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_a_save_while_setup_writes_its_notes_is_kept(self):
        log = changes.journal()
        change = changes.finish({'group': 'bld', 'kind': 'json', 'path': self.path, 'value': [[['port'], 4750]]}, log)
        with unittest.mock.patch.object(changes, 'remember', lambda _: changes.write(self.path, '{"mine": 1}')), self.assertRaises(store.Refused) as refused:
            changes.make(change, log)
        self.assertEqual((refused.exception.code, changes.read_json(self.path)), ('changed_now', {'mine': 1}))

    def test_undo_names_the_versions_of_itself_that_pnpm_keeps_and_deletes_none(self):
        base = os.path.realpath(self.folder.name)
        for name, more, mac in ('.local/share/pnpm', {}, False), ('Library/pnpm', {}, True), ('data/pnpm', {'XDG_DATA_HOME': base + '/data'}, False), ('own', {'PNPM_HOME': base + '/own'}, False):
            kept = os.path.join(base, name, 'package-manager-store')
            for there in False, True:
                if there:
                    os.makedirs(kept)
                    changes.write(kept + '/pnpm', 'x' * 2000)
                os.makedirs(os.environ['BLD_HOME'], 0o700, exist_ok=True)  # The undo before took it.
                changes.remember({**changes.journal(), 'made': ['setup.json']})
                with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(setup, '_yes', return_value=True), unittest.mock.patch.object(services, 'MAC', mac), \
                        unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.dict(os.environ, {'TMUX': '', 'HOME': base, 'PNPM_HOME': '', 'XDG_DATA_HOME': '', **more}), \
                        unittest.mock.patch.object(lanes, '_lasting', return_value={}), unittest.mock.patch.object(services, 'main_process', return_value=0), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(setup.command_undo([]), 0)
                self.assertEqual(f'{kept}.' in out.getvalue(), there, (name, out.getvalue()))
            self.assertTrue(os.path.isfile(kept + '/pnpm'))

    def test_undo_deletes_only_what_the_journal_says_bld_made(self):
        from bldlib import mcp
        home = os.environ['BLD_HOME']
        os.mkdir(home + '/pictures')
        with self.assertRaises(store.Refused):  # Setup, in a folder that is used for something else.
            setup._own_names(changes.journal())
        with unittest.mock.patch.object(phone, '_typed_by_a_person', return_value=True), unittest.mock.patch('builtins.input', return_value='y'):
            mcp.command_mcp(['allow', 'Finch'])
        with self.subTest('before setup'):
            self.assertIn('mcp.json', setup._own_names(changes.journal()))
        with mcp._lock('finch'):
            changes.write(home + '/mcp-finch.lock.old', 'mine')
        os.mkdir(home + '/project')
        changes.write(home + '/project/notes', 'keep these')
        os.mkdir(self.folder.name + '/photos')
        changes.write(self.folder.name + '/photos/project.json', json.dumps({'root': os.path.realpath(home) + '/project'}))
        data, elsewhere = self.folder.name + '/data', os.path.join(self.folder.name, 'mine')
        os.symlink(self.folder.name + '/photos', data)
        changes.write(elsewhere, 'mine')
        os.symlink(elsewhere, home + '/lanes')
        changes.remember({**changes.journal(), 'made': ['project', 'lanes', 'setup.json', 'notebook.sqlite3', 'notebook.sqlite3-wal', 'notebook.sqlite3-shm'], 'data': data})
        with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(setup, '_yes', return_value=True), \
                unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.dict(os.environ, {'TMUX': ''}), \
                unittest.mock.patch.multiple(lanes, _lasting=lambda *args: {}, _ask_claude=lambda: []), unittest.mock.patch.object(services, 'main_process', return_value=0):
            with unittest.mock.patch.object(setup, '_yes', side_effect=KeyboardInterrupt), contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(runpy.run_path(lanes.THIS)['main'](['undo']), 130)
            self.assertEqual(said.getvalue(), '\nStopped. Nothing was changed.\n')
            self.assertEqual(setup.command_undo([]), 0)
        self.assertFalse(mcp.agents())
        self.assertEqual(sorted(os.listdir(home)), ['lanes', 'mcp-finch.lock.old', 'pictures', 'project'])
        with open(home + '/project/notes') as file:
            self.assertEqual(file.read(), 'keep these')
        self.assertTrue(os.path.exists(elsewhere) and os.path.exists(self.folder.name + '/photos/project.json'))

    def test_undo_deletes_the_windows_data_only_when_noted_no_link_its_own_word_and_a_yes(self):
        home, base = setup._in_home(), os.path.realpath(self.folder.name)
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base), unittest.mock.patch.object(setup, '_only_owner'), \
                unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.object(services, 'main_process', return_value=0):
            data, own = setup._window_data(), home + '/project'
            for link, root, noted, yes in ((True, own, True, True), (False, '/elsewhere', True, True), (False, own, False, True), (False, own, True, False), (False, own, True, True)):
                folder = base + '/mine' if link else data
                changes.clear(data), os.makedirs(folder, exist_ok=True), os.makedirs(home, 0o700, exist_ok=True)
                changes.write(folder + '/project.json', json.dumps({'root': root}))
                changes.write(folder + '/chats', '')
                if link:
                    os.makedirs(os.path.dirname(data)), os.symlink(folder, data)
                changes.remember({**changes.journal(), 'made': ['setup.json'], **({'data': data} if noted else {})})
                with unittest.mock.patch.object(setup, '_yes', side_effect=[True, yes]), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(setup.command_undo([]), 0)
                self.assertEqual(os.path.exists(folder + '/chats'), (link, root, noted, yes) != (False, own, True, True), (link, root, noted, yes))

    def test_undo_keeps_what_the_owner_has_where_bld_looks(self):
        book = ['notebook.sqlite3', 'notebook.sqlite3-wal', 'notebook.sqlite3-shm']
        self.assertLessEqual({*book}, {*setup.KEEPS})  # Without its name there, no yes deletes the notebook either.
        copy, (old, new) = changes.copy, (json.dumps({'mine': one, 'permissions': {'allow': [messages.ALLOW[0]]}}) for one in (1, 2))
        for case, name, made, text, left, code in (
                ('a no', 'bld/errors.log', 'errors.log', 'mine', 'mine', 0),
                ('added to', '.claude/settings.json', '', old, '{"mine": 1}', 0),
                ('changed meanwhile', '.claude/settings.json', '', old, new, 1),
                ('logins', '.pi/agent/auth.json', '', '{"key": "mine"}', '{"key": "mine"}', 0),
                ('a photo', 'bld/pictures/holiday.jpg', 'pictures', 'mine', 'mine', 0),
                ('a folder', 'bld/errors.log/mine', 'errors.log', 'mine', 'mine', 0),
                ('replaced', 'bld/errors.log', 'errors.log', 'of bld', 'mine', 'moved')):
            base = os.path.join(os.path.realpath(self.folder.name), case)
            home, path, settings = base + '/bld', f'{base}/{name}', base + '/.claude/settings.json'
            os.makedirs(home, 0o700), os.makedirs(os.path.dirname(path), exist_ok=True), changes.write(path, text)

            def end(*_):  # Another folder of the owner's gets the name of bld's while the window stops.
                if case == 'replaced':
                    os.rename(home, home + '-away'), os.mkdir(home, 0o700), copy(home + '-away/setup.json', home + '/setup.json'), changes.write(path, 'mine')

            def copied(source, target, *args):
                copy(source, target, *args)
                if case == 'changed meanwhile':
                    changes.write(settings, new)
            with unittest.mock.patch.dict(os.environ, BLD_HOME=home, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), unittest.mock.patch.object(changes, 'copy', copied), \
                    unittest.mock.patch.multiple(setup, _only_owner=lambda *_: None, _yes=lambda asked, _: case != 'a no' or 'notebook' not in asked), \
                    unittest.mock.patch.multiple(services, run=lambda *_, done=services.run('true'), **__: done, main_process=lambda: 0, end=end), contextlib.redirect_stdout(io.StringIO()), \
                    unittest.mock.patch.object(lanes, '_ask_claude', return_value=[]), store.notebook() if case == 'a no' else contextlib.nullcontext():  # Open, so that all its files are there.
                entry = {'kind': 'json', 'group': 'bld', 'value': [[['permissions', 'allow[]'], messages.ALLOW[0]]], 'was': None, 'after': 'x', 'backup': None}
                changes.remember({**changes.journal(), 'made': ['setup.json', made, *book], 'logins': setup._agent_logins(), 'paths': {settings: entry} if path == settings else {}})
                try:
                    self.assertEqual(setup.command_undo([]), code, case)
                except store.Refused as refused:
                    self.assertEqual(refused.code, code, case)
                self.assertEqual([one for one in book if os.path.exists(f'{home}/{one}')], book if case == 'a no' else [])
            self.assertTrue(os.path.exists(path), case)
            with open(path) as file:
                self.assertEqual(file.read().strip(), left, case)

    def test_a_tailscale_command_can_be_pasted_without_one_on_the_path(self):
        serve = {'TCP': {'8450': {'HTTPS': True}, '9000': {'HTTPS': True}}, 'Web': {'mac:9000': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:1'}}}}}
        with unittest.mock.patch.dict(os.environ, {'PATH': self.folder.name}), unittest.mock.patch.object(services, 'program', return_value=None), \
                unittest.mock.patch.object(services, 'missing_gate', return_value=[]), unittest.mock.patch.object(check, 'tailscale', return_value=serve):
            with unittest.mock.patch.object(check, 'MAC', True):
                self.assertEqual(check.pairing(4770)[-1]['fix'], check.TAILSCALE_APP + ' serve --https=9000 off')
            with unittest.mock.patch.object(check, 'MAC', False):
                self.assertTrue(check.typed('up').startswith('sudo '))

    def test_a_window_is_shut_only_when_it_says_so_itself(self):
        class Window(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if said[0]:
                    self.send_response(said[0])
                    self.end_headers()
                    self.wfile.write(said[1])

            log_message = lambda *line: None

        window = http.server.HTTPServer(('127.0.0.1', 0), Window)
        threading.Thread(target=window.serve_forever, daemon=True).start()
        self.addCleanup(window.server_close)
        self.addCleanup(window.shutdown)
        port, always = window.server_port, unittest.mock.Mock(return_value=True)
        with unittest.mock.patch.multiple(services, MAC=True, holds=always, running=always, main_process=lambda: 0, missing_gate=lambda: [], stop=unittest.mock.DEFAULT) as fake, \
                unittest.mock.patch.object(check, 'tailscale', return_value={}), unittest.mock.patch.object(services, '_home', return_value=self.path):
            for *said, state, stops in ((403, b'Open this at its https address, on a paired device.', 'working', 0), (0, b'', 'broken', 0),
                                        (403, b'Forbidden', 'broken', 0), (503, b'', 'broken', 0), (404, b'{"error":"Unknown endpoint"}', 'broken', 1)):
                self.assertEqual(check.pairing(port)[0]['state'], state)
                with contextlib.nullcontext() if state == 'working' else self.assertRaises(store.Refused):
                    services.insist(port, known=True)
                self.assertEqual(fake['stop'].call_count, stops)
            store.stopped, stop = 'Run setup again.', fake['stop']
            os.mkdir(self.path)  # A job file that cannot be deleted: the window is stopped all the same.
            with self.assertRaisesRegex(store.Refused, '(?s)could not delete.*ended with it: garden.*other lanes ran in it.*: why'), \
                    unittest.mock.patch.object(lanes, 'ending', return_value={'1 $0': ('garden', None), 'not known': (None, 'why')}):
                services.insist(port)
            self.assertEqual((stop.call_count, store.stopped[-16:]), (2, 'Run setup again.'))
            os.rmdir(self.path)
            store.stopped = 'Nothing was written.'
            changes.write(self.path, '')
            with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(changes, 'read_json', return_value={'port': port}):
                stop.side_effect = KeyboardInterrupt
                with self.assertRaises(KeyboardInterrupt):
                    setup.command_service(['stop'])
            self.assertTrue(not os.path.exists(self.path) and store.stopped.endswith('bld check'))

    def test_a_missing_git_name_is_a_hint(self):
        empty = {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull, 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'user.useConfigOnly', 'GIT_CONFIG_VALUE_0': 'true'}
        with unittest.mock.patch.dict(os.environ, empty):
            self.assertEqual(check.git_name([self.folder.name])['state'], 'note')
            os.environ.update({'GIT_COMMITTER_NAME': 'you', 'GIT_COMMITTER_EMAIL': 'you@example.com'})
            self.assertIsNone(check.git_name([self.folder.name]))

    def test_a_bare_mac_gets_homebrew_first(self):
        old_git = lambda *command: services.subprocess.CompletedProcess(command, 0, 'git version 2.50.1' if command[0] == 'git' else '99.0', '')
        with unittest.mock.patch.object(check, 'MAC', True), unittest.mock.patch.object(check, 'run', old_git), unittest.mock.patch.object(check.shutil, 'which', return_value=None):
            for tools, state, optional in (({'git', 'node', 'tmux'}, 'missing', True), ({'git', 'node'}, 'missing', False), ({'git', 'brew'}, 'off', False)):
                with unittest.mock.patch.object(services, 'program', lambda name: f'/opt/homebrew/bin/{name}' if name in tools or name in ('pnpm', 'python3') else None), \
                        unittest.mock.patch.object(services, 'npm_install', return_value=''):
                    brew, without = check.tools([])[0]
                self.assertEqual((brew['part'], brew['state'], without), ('Homebrew', state, optional))
        self.assertEqual(brew['fix'], 'eval "$(/opt/homebrew/bin/brew shellenv)"')

    def test_before_a_login_on_the_macs_screen_no_command_is_named(self):
        changes.write(services.log(), '[info] older\nThis project is already open without paired devices (process 7).\x1b[2J\n')
        for code, state in ((112, 'off'), (125, 'off'), (127, 'broken')):  # 127: launchctl itself failed, which says nothing about a login.
            answer = services.subprocess.CompletedProcess([], code, '', '')
            with unittest.mock.patch.object(services, 'MAC', True), unittest.mock.patch.object(services, 'run', return_value=answer):
                found = [one for one in services.state(1) if one['part'] in ('window', 'terminals')]
            self.assertEqual([(one['state'], bool(one['fix'])) for one in found], [(state, state == 'broken')] * 2)
        self.assertTrue('(process 7)' in found[0]['text'] and '\x1b' not in found[0]['text'])  # The window's own reason, without what hides.

    def test_phone_add_starts_from_the_list_of_the_window(self):
        me, there = {'UserID': 1, 'OS': 'iOS'}, {'lost': ['100.64.0.3', 'fd7a::3'], 'phone': ['100.64.0.4', 'fd7a::4'], 'new': ['100.64.0.5', 'fd7a::5']}
        status = {'BackendState': 'Running', 'Self': {**me, 'TailscaleIPs': ['100.64.0.1']}, 'Peer': {name: {**me, 'DNSName': name + '.x.', 'TailscaleIPs': some} for name, some in there.items()}}
        lost, phone, new = there.values()
        for listed, end in ((phone, phone + new), (phone + ['100.64.0.9'], phone + ['100.64.0.9'] + new), (phone[:1], phone[:1] + new), (None, 'no_settings'), ('{ broken', 'unclear_settings'), ([*phone, 'taken off meanwhile'], 'changed')):
            with self.subTest(listed), tempfile.TemporaryDirectory() as home, unittest.mock.patch.dict(os.environ, BLD_HOME=home), contextlib.ExitStack() as held, contextlib.redirect_stdout(io.StringIO()) as said:
                path, right = setup._in_home('project/.ultimate/settings.json'), lambda *_, **__: True
                os.makedirs(os.path.dirname(path))
                answers = {'projects': [], 'agents': [], 'devices': lost + phone, 'owner': 'you@example.com', 'port': 4770, 'https': 8450}
                setup._write_answers(answers)
                if end == 'changed':  # Another command takes one off while this one asks for the password.
                    listed, prove = phone, lambda: changes.write(path, json.dumps({'cockpit': {'devices': phone[:1]}}))
                else:
                    prove = right
                if listed:
                    changes.write(path, listed if isinstance(listed, str) else json.dumps({'cockpit': {'devices': listed}}))
                with unittest.mock.patch.object(check, 'tailscale', return_value=status), unittest.mock.patch.multiple(services, start=right, wait=right, answers=right, insist=right), \
                        unittest.mock.patch.multiple(setup, _yes=right, _may_end_lanes=right, _end_lanes=right, _ask=lambda _, __, read: read(str([line.split()[1] for line in said.getvalue().split('\n') if ' (iPhone or iPad)' in line].index('new') + 1))):
                    if isinstance(end, str):
                        with self.assertRaises(store.Refused) as refused:
                            setup.allow_phone(prove, held)
                        self.assertEqual((refused.exception.code, setup._answers()), (end, answers))
                    else:
                        self.assertTrue(setup.allow_phone(right, held))
                        self.assertEqual((setup.window_devices(), setup._answers()['devices'], 'lost (iPhone or iPad)' in said.getvalue()), (end, end, True))

    def test_the_list_says_which_value_is_replaced(self):
        changes.write(self.path, json.dumps({'port': 4700}))
        change = {'kind': 'json', 'path': self.path, 'value': [[['port'], 4999], [['allow[]'], 'x']]}
        self.assertEqual(setup._what(change)[0], 'port: 4700 becomes 4999; added: allow: "x"')

    def test_a_mapping_under_an_old_name_is_not_called_working(self):
        web = {'old.ts.net:8450': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4770'}}}}
        status = {'BackendState': 'Running', 'CertDomains': ['new.ts.net'], 'Self': {'DNSName': 'new.ts.net.'}, 'TCP': {'8450': {}, '9000': {}}, 'Web': web}
        for mac in (True, False):
            with unittest.mock.patch.object(check, 'MAC', mac), unittest.mock.patch.object(check, 'tailscale', return_value=status):
                one = check.private_address({'port': 4770, 'https': 8450})
            self.assertEqual((one['state'], 'port 9000.' in one['text'], 'serve reset && ' in (one['fix'] or '')), ('broken', True, True))

    def test_funnel_on_an_old_name_is_not_called_working(self):
        web = {name: {'Handlers': {'/': {'Proxy': f'http://127.0.0.1:{port}'}}} for name, port in (('new.net:8450', 4770), ('old.net:8451', 4770), ('new.net:9', 9))}
        now, old = ('shows the window to the whole internet', 'serve --bg --https=8450 http://127.0.0.1:4770'), ('for an old name of this computer, old.net:8451. So the window can be open', 'serve reset && ')
        for mac in (True, False):
            for on, state, (words, fix) in ((['new.net:8450'], 'broken', now), (['old.net:8451'], 'broken', old), (['new.net:8450', 'old.net:8451'], 'broken', now),
                                            (['new.net:9'], 'working', ('', '')), ([], 'working', ('', ''))):
                status = {'BackendState': 'Running', 'CertDomains': ['new.net'], 'Self': {'DNSName': 'new.net.'}, 'TCP': {'8450': {}}, 'Web': web, 'AllowFunnel': dict.fromkeys(on, True)}
                with unittest.mock.patch.object(check, 'MAC', mac), unittest.mock.patch.object(check, 'tailscale', return_value=status):
                    one = check.private_address({'port': 4770, 'https': 8450})
                self.assertEqual((one['state'], words in one['text'], fix in (one['fix'] or ''), 'Funnel' in one['text'], 'new.net:9/ (to ' in one['text']),
                                 (state, True, True, bool(words), words == old[0]), (mac, on, one))
                if words == old[0]:  # The reset takes the present address away too.
                    self.assertEqual((one['fix'].count('serve --bg --https=8450 '), one['fix'].endswith(' && bld service start')), (int(not mac), True))

    def test_a_silent_tailscale_is_not_taken_for_no_address(self):
        web = {'new:8450': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4770'}}}}
        full = {'status': {'BackendState': 'Running', 'CertDomains': ['new'], 'Self': {'DNSName': 'new.'}}, 'serve': {'TCP': {'8450': {}}, 'Web': web}, 'debug': {'ControlURL': 'x'}}
        for mac, silent, state, words in ((True, 'serve', 'broken', 'whether an address leads'), (False, 'serve', 'broken', 'whether an address leads'), (False, 'debug', 'broken', 'whether you are its operator'),
                                          (True, 'debug', 'working', 'https://new:8450'), (False, None, 'working', 'https://new:8450')):
            with unittest.mock.patch.object(check, 'MAC', mac), unittest.mock.patch.multiple(services, served=lambda limit=30: None, screen=lambda: True), \
                    unittest.mock.patch.object(check, 'tailscale', lambda what, *_: {} if what == silent else full[what]):
                one = check.private_address({'port': 4770, 'https': 8450})
            self.assertEqual((one['state'], words in one['text'], 'No private address' in one['text']), (state, True, False), (mac, silent, one))

    def test_what_else_has_the_private_port_is_named_before_the_command_that_takes_it_away(self):
        other = {'new:8450': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:9'}, '/files': {'Path': '/srv/files'}}}, 'new:9': {'Handlers': {'/': {'Text': 'x'}}}}
        for serve, words, flag in (({'TCP': {'8450': {'HTTPS': True}}, 'Web': other}, 'now: new:8450/ (to http://127.0.0.1:9), new:8450/files (to /srv/files). ', '--https'),
                                   ({'TCP': {'8450': {'TCPForward': '127.0.0.1:22'}}}, 'now: 127.0.0.1:22. ', '--tcp')):
            with unittest.mock.patch.object(check, 'MAC', False), unittest.mock.patch.object(check, 'tailscale', return_value={'BackendState': 'Running', 'CertDomains': ['new'], 'Self': {'DNSName': 'new.'}, **serve}):
                one = check.private_address({'port': 4770, 'https': 8450})
            self.assertTrue(words in one['text'] and one['fix'].endswith(f' serve {flag}=8450 off'), one)

    def test_a_port_that_another_program_took_is_named_with_the_key_when_tailscale_is_silent(self):
        for serve, words in ((None, True), ({}, False)):
            with unittest.mock.patch.multiple(services, MAC=True, screen=lambda: True, _taken=lambda _: ['other'], running=lambda: False, refusal=lambda: None, terminals=lambda _: [], served=lambda limit=30: serve,
                                              run=lambda *_, **__: services.subprocess.CompletedProcess([], 113, '', '')), unittest.mock.patch.object(services.time, 'sleep'), unittest.mock.patch.object(check, 'tailscale', return_value={}):
                one = services.state(4770)[0]
            self.assertEqual((one['state'], 'may have the key of your phone' in one['text'], 'serve status' in one['fix'], 'bld setup' in one['fix']), ('broken', words, words, True))

    def test_a_reset_names_all_it_takes_away(self):
        window, other = {'Proxy': 'http://127.0.0.1:4770'}, {'Proxy': 'http://127.0.0.1:9'}
        serve = {'TCP': {'8450': {}}, 'Web': {'old:8450': {'Handlers': {'/': window, '/x': other}}, 'new:8450': {'Handlers': {'/': other}}}}
        status = {'BackendState': 'Running', 'CertDomains': ['new'], 'Self': {'DNSName': 'new.'}}
        for second, words in ((serve, ('old:8450/x (', 'new:8450/ (')), ({}, ('could not be read',))):
            with unittest.mock.patch.object(check, 'MAC', True), unittest.mock.patch.object(check, 'tailscale', side_effect=[status, serve, second]):
                said = check.private_address({'port': 4770, 'https': 1})['text']
            self.assertTrue(all(one in said for one in words) and 'old:8450/ ' not in said, said)

    def test_a_reset_names_each_address_of_the_window_that_bld_does_not_serve_again(self):
        window = {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4770'}}}
        for names, public, lost in ((('old:8450', 'new:8450', 'new:443'), True, ['new:443/']), (('old:8451', 'new:8450'), True, []), (('old:8450', 'old:443'), False, ['old:443/']), (('old:8450',), False, [])):
            told = {'BackendState': 'Running', 'CertDomains': ['new'], 'Self': {'DNSName': 'new.'}, 'TCP': {'8450': {}}, 'Web': dict.fromkeys(names, window), 'AllowFunnel': {names[0]: public}}
            for mac, noted in ((False, {}), (True, {'ports': {'/x': {'port': 8450}}})):  # The Mac's window notes its number itself.
                with unittest.mock.patch.object(check, 'MAC', mac), unittest.mock.patch.object(check, 'tailscale', return_value=told), \
                        unittest.mock.patch.object(check.ultimate, '_json', return_value=noted):
                    said = check.private_address({'port': 4770, 'https': 8450 if not mac else 1})['text']
                self.assertEqual(([name + '/' for name in names if name + '/ (to ' in said], 'Nothing else is served here' in said), (lost, not lost), (names, mac, said))

    def test_undo_waits_until_the_window_has_closed(self):
        late = 'import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *_: (time.sleep(1), sys.exit()))\nprint(flush=True)\nwhile True: time.sleep(9)'
        window = services.subprocess.Popen([sys.executable, '-c', late], stdout=services.subprocess.PIPE)
        self.addCleanup(window.stdout.close)
        window.stdout.readline()
        loaded = [True]

        def launchctl(_, verb, job):  # The real `bootout` returns at once too.
            if verb == 'bootout':
                loaded.clear()
                window.terminate()
            return services.subprocess.CompletedProcess([], 0 if loaded or verb == 'bootout' else 113, f'\tpid = {window.pid}\n' if loaded else '', '')
        with unittest.mock.patch.object(services, 'MAC', True), unittest.mock.patch.object(services, 'run', launchctl), \
                unittest.mock.patch.object(services, '_withdraw', return_value=None):
            services.end(['fan.bld.window.plist'], [])
        self.assertIsNotNone(window.poll())

    def test_the_window_stops_only_after_its_address_is_gone(self):
        changes.write(os.environ['BLD_HOME'] + '/settings.json', '{"port": 4770}')

        def run(*command, **_):
            calls.append(command[-1] if command[0] == 'tailscale' else command[1])
            if command[0] == 'launchctl':
                loaded[:] = [] if command[1] == 'bootout' else loaded
                return services.subprocess.CompletedProcess(command, 0 if loaded or command[1] == 'bootout' else 113, '\tstate = not running\n', '')
            if command[-1] == 'off' and way == 'goes':
                web.clear()
            return services.subprocess.CompletedProcess(command, way == 'silent', json.dumps({'Web': web}), '')
        for way, anyway, stopped, words in (('goes', False, True, None), ('stays', False, False, 'serve --https=4747 --set-path=/ off'), ('silent', False, False, 'Open the Tailscale app'),
                                            ('stays', True, True, 'serve --https=4747 --set-path=/ off')):
            calls, loaded, web = [], [True], {'mac.ts.net:4747': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4770'}}}}
            with unittest.mock.patch.multiple(services, MAC=True, run=run, served=self.served, program=lambda name: name), unittest.mock.patch.object(check, 'run', run), \
                    unittest.mock.patch.object(services.procs, 'every', return_value=[]):
                if stopped:
                    self.assertIn(words or 'None', str(services.stop(anyway)))
                    self.assertLess(calls.index('off'), calls.index('bootout'))
                else:
                    with self.assertRaisesRegex(store.Refused, words):
                        services.stop(anyway)
                self.assertEqual('bootout' in calls, stopped)

    def test_only_the_paths_that_lead_to_the_window_are_taken_away(self):
        def run(*command, **_):  # As in Tailscale's own source: `off` without a path takes away every path at that number.
            if command[0] == 'launchctl':
                loaded[:] = [] if command[1] == 'bootout' else loaded
            elif command[-1] == 'off':
                ran.append(command)
                path = [one[11:] for one in command if one.startswith('--set-path=')]
                [one.pop(path[0], None) if path else one.clear() for name, one in served.items() if f'--https={name[7:]}' in command]
            said = {'Self': {'DNSName': 'my.net.'}} if command[1] == 'status' else {'Web': {name: {'Handlers': one} for name, one in served.items() if one}}
            return subprocess.CompletedProcess(command, int(silent) if command[0] != 'launchctl' else 0 if loaded or command[1] == 'bootout' else 113, '\tstate = not running\n' if command[0] == 'launchctl' else json.dumps(said), '')
        window, own, home = {'Proxy': 'http://127.0.0.1:4770'}, {'Proxy': 'http://127.0.0.1:9'}, setup._in_home()
        for what, paths, count in (('only ours', {'/': window}, 1), ("beside the owner's", {'/': window, '/notes': own}, 1), ("the owner's", {'/': own}, 0),
                                   ('another path', {'/': own, "/it's my; window": window}, 1), ('two', {'/': window, '/w': window, '/notes': own}, 2), ('silent', {'/': window, '/notes': own}, 0)):
            for mac in (True, False):
                served, loaded, ran, silent = {'my.net:8450': dict(paths)}, [True], [], what == 'silent'
                os.makedirs(home, 0o700, exist_ok=True)
                changes.remember({**changes.journal(), 'made': ['settings.json', 'setup.json']})
                changes.write(home + '/settings.json', '{"port": 4770}')
                with unittest.mock.patch.multiple(services, MAC=mac, run=run, served=self.served, program=lambda name: name if name == 'tailscale' else None), \
                        unittest.mock.patch.multiple(check, MAC=mac, run=run), unittest.mock.patch.object(services.procs, 'every', return_value=[]), \
                        unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _yes=lambda *_: True), unittest.mock.patch.object(lanes, 'inside', return_value=False), \
                        contextlib.redirect_stdout(io.StringIO()) as said:
                    if mac:
                        with self.assertRaisesRegex(store.Refused, 'NUMBER --set-path=PATH off') if silent else contextlib.nullcontext():
                            services.stop()
                    else:  # Undo only prints the commands, so a shell's reading of them is run here.
                        self.assertEqual(setup.command_undo([]), 0)
                        self.assertEqual((ran, '--set-path=PATH' in said.getvalue()), ([], silent), what)
                        for one in re.findall('To take the private address away, run: sudo (.*)', said.getvalue()):
                            run(*services.shlex.split(one))
                self.assertEqual((served['my.net:8450'], len(ran), bool(loaded)), ({path: one for path, one in paths.items() if silent or one is own}, count, silent or not mac), (what, mac))

    def test_undo_names_an_address_that_a_crashed_window_may_have_left(self):
        def run(*command, **_):  # launchd has no such job any more, and Tailscale does not answer.
            return services.subprocess.CompletedProcess(command, 1 if command[0] == 'tailscale' else 5 if odd and command[-1].endswith(services.LANES) else 113, '', '')
        odd, left, jobs = False, [], [f'{one}.plist' for one in (services.WINDOW, services.LANES)]
        changes.remember({**changes.journal(), 'made': ['setup.json']})
        with unittest.mock.patch.multiple(services, MAC=True, run=run, served=self.served, program=lambda name: name), unittest.mock.patch.object(check, 'run', run), \
                unittest.mock.patch.object(services.procs, 'every', return_value=[]):
            services.end(jobs, left)
            odd = True
            with self.assertRaisesRegex(store.Refused, 'launchd does not say'):
                services.end(jobs, left)
        line = left[0]
        self.assertIn('Open the Tailscale app', line)
        self.assertEqual(left, [line] * 2)

        def stuck(_, left):
            left.append(line)
            raise store.Refused('lanes_run', 'Still running')
        with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(setup, '_yes', return_value=True), \
                unittest.mock.patch.object(services, 'end', side_effect=lambda _, left: left.append(line)) as end, \
                unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.object(services, 'main_process', return_value=0), \
                unittest.mock.patch.dict(os.environ, {'TMUX': ''}), contextlib.redirect_stdout(io.StringIO()) as said:
            end.side_effect, ends = stuck, end.side_effect
            with self.assertRaises(store.Refused) as refused:
                setup.command_undo([])
            self.assertIn(line, str(refused.exception))
            end.side_effect = ends
            with unittest.mock.patch.object(setup, '_lanes_outside', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                setup.command_undo([])
            self.assertIn(line, store.stopped)
            self.assertEqual(setup.command_undo([]), 0)
        self.assertIn(line, said.getvalue())

    def test_a_repository_that_wants_a_login_gets_none_and_ends_setup(self):
        logins, config = [], os.path.join(self.folder.name, 'gitconfig')

        class Private(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                logins.append(self.headers.get('Authorization'))
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="x"')
                self.send_header('Content-Length', '0')
                self.end_headers()

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Private)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        source = f'http://127.0.0.1:{server.server_port}/window'
        changes.write(config, f'[credential "{source}"]\n\thelper = "!echo username=me; echo password=secret; true"\n')
        with unittest.mock.patch.object(setup, 'WINDOW_SOURCE', source), unittest.mock.patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': config, 'GIT_ASKPASS': 'echo'}), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(store.Refused, 'cannot be read.* undo\n'):
            setup._install_window(source, 'a' * 40)
        self.assertEqual(set(logins), {None})

    def test_only_an_exact_version_of_the_window_is_taken(self):
        newest = services.subprocess.CompletedProcess([], 0, 'b' * 40 + '\tHEAD\n', '')
        with unittest.mock.patch.object(setup, 'WINDOW_SOURCE', 'https://example.com/window'), unittest.mock.patch.dict(os.environ), \
                unittest.mock.patch.object(services, 'run', return_value=newest) as run:
            os.environ.pop('BLD_WINDOW', None)
            for commit in ('', 'a' * 7, 'main', 'a' * 41):
                with unittest.mock.patch.object(setup, 'WINDOW_COMMIT', commit), self.assertRaisesRegex(store.Refused, 'exact version'):
                    setup._window()
            with unittest.mock.patch.object(setup, 'WINDOW_COMMIT', 'a' * 40):
                self.assertEqual(setup._window()[1], 'a' * 40)
            run.assert_not_called()
            os.environ['BLD_WINDOW'] = '/clone'
            self.assertEqual(setup._window(), ('/clone', 'b' * 40))

    def test_what_a_page_chose_is_checked_again(self):
        home = os.path.realpath(self.folder.name)
        os.makedirs(home + '/shop/inner')
        status = {'BackendState': 'Running', 'Self': {'UserID': 1, 'TailscaleIPs': ['100.64.0.1']}, 'User': {'1': {'LoginName': 'you@example.com'}},
                  'Peer': {'a': {'UserID': 1, 'DNSName': 'phone.', 'OS': 'iOS', 'TailscaleIPs': ['100.64.0.2', 'fd7a::2']}, 'b': {'UserID': 2, 'TailscaleIPs': ['100.64.0.3']}}}
        given = {'projects': [home + '/shop'], 'agents': ['claude'], 'devices': ['100.64.0.2'], 'allow': True, 'skills': True}
        with unittest.mock.patch.object(setup.ultimate, 'places', return_value=[]), unittest.mock.patch.dict(os.environ, {'HOME': home}), unittest.mock.patch.object(check, 'tailscale', side_effect=lambda *a: status if a[0] == 'status' else {}), \
                unittest.mock.patch.object(setup, '_release', return_value=('/window', 'a' * 40)), unittest.mock.patch.object(setup, '_apart', return_value=[home + '/Documents']), \
                unittest.mock.patch.object(setup.Finder, 'agents', return_value=[{'id': 'claude', 'there': True}, {'id': 'ultimate', 'there': False}]):
            finder = setup.Finder({}, changes.journal())
            for wrong, code in (({}, 'no_folder'), ({'projects': []}, 'no_folder')):  # Not listed yet.
                with self.assertRaises(store.Refused) as refused:
                    setup.checked({**given, **wrong}, {}, finder)
                self.assertEqual(refused.exception.code, code)
            finder.folders(home)
            self.assertEqual(setup.checked(given, {}, finder)['devices'], ['100.64.0.2', 'fd7a::2'])
            for wrong, code in (({'devices': ['100.64.0.1']}, 'this_computer'), ({'devices': ['100.64.0.3']}, 'bad_device'), ({'projects': ['/etc']}, 'no_folder'),
                                ({'projects': [home]}, 'no_folder'), ({'projects': [home + '/shop/inner']}, 'no_folder'), ({'agents': ['ultimate']}, 'no_agent')):
                with self.assertRaises(store.Refused) as refused:
                    setup.checked({**given, **wrong}, {}, finder)
                self.assertEqual(refused.exception.code, code, wrong)

    def test_only_one_command_at_a_time_writes_the_journal(self):
        os.rmdir(os.environ['BLD_HOME'])
        with changes.alone():
            pass
        self.assertFalse(os.path.exists(os.environ['BLD_HOME']))  # Nothing was written, so no folder stays.
        os.mkdir(self.folder.name + '/program')
        script = os.path.join(self.folder.name, 'program/bld')
        changes.write(script, 'import time\nfrom bldlib import changes\nwith changes.alone():\n    with changes.alone():\n        pass\n    print(flush=True)\n    time.sleep(60)\n')
        other = services.subprocess.Popen([sys.executable, script, 'setup'], stdout=services.subprocess.PIPE, env={**os.environ, 'PYTHONPATH': os.path.dirname(os.path.dirname(setup.__file__))})
        self.addCleanup(other.stdout.close)
        self.addCleanup(other.kill)
        other.stdout.readline()
        with self.assertRaisesRegex(store.Refused, rf'bld setup \(process {other.pid}\).* or press Finish on its page'), changes.alone():
            self.fail('Two at once.')
        other.kill()
        other.wait()
        with changes.alone():
            changes.remember(changes.journal())
        self.assertTrue(os.path.exists(os.environ['BLD_HOME']))

    def test_a_command_that_one_look_at_the_locks_misses_is_named_all_the_same(self):
        folder = os.stat(os.environ['BLD_HOME'])
        other, row = '1: POSIX ADVISORY WRITE 7 08:02:1 0 EOF\n', f'2: FLOCK ADVISORY WRITE 4711 08:02:{folder.st_ino} 0 EOF\n'
        for looks, named in ([other, other + row], True), ([other] * 5, False):  # A sixth look would be an error here.
            with unittest.mock.patch.object(changes.procs, 'MAC', False), unittest.mock.patch.object(changes.procs, 'arguments', return_value=['python3', '/x/bld', 'setup']), \
                    unittest.mock.patch.object(changes, 'open', create=True, side_effect=map(io.StringIO, looks)) as opened:
                self.assertEqual(changes._holder(folder)[0], 'bld setup (process 4711)' if named else 'Another bld command')
            self.assertEqual(opened.call_count, len(looks))
        with unittest.mock.patch.object(changes.procs, 'MAC', True), unittest.mock.patch.object(changes.subprocess, 'run', return_value=types.SimpleNamespace(stdout='')) as asked:
            self.assertEqual((changes._holder(folder)[0], asked.call_count), ('Another bld command', 1))

    def test_a_refused_command_never_names_itself_and_a_refused_thread_leaves_the_first_ones_hold(self):
        with changes.alone():
            with unittest.mock.patch.object(changes, '_alone', False), self.assertRaisesRegex(store.Refused, '^Another bld command is at work'), changes.alone():
                self.fail('Two at once.')
            def taken(*_):  # The first one got it just after the second one had looked.
                changes._alone = True
                raise BlockingIOError
            changes._alone = False
            with unittest.mock.patch.object(changes.fcntl, 'flock', taken), self.assertRaises(store.Refused), changes.alone():
                self.fail('Two at once.')
            self.assertTrue(changes._alone)
            with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(changes, '_alone', False), self.assertRaisesRegex(store.Refused, 'at work'):
                setup.command_service(['start'])
        os.rmdir(os.environ['BLD_HOME'])
        with unittest.mock.patch.object(changes.fcntl, 'flock', side_effect=OSError(95, 'Not supported')), self.assertRaisesRegex(store.Refused, 'network drive'), \
                unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _way=unittest.mock.DEFAULT) as fake, unittest.mock.patch.object(check, 'tools', return_value=[]):
            setup.command_setup([])
        fake['_way'].assert_not_called()
        self.assertFalse(os.path.exists(os.environ['BLD_HOME']))

    def test_an_error_noted_during_the_first_setup_does_not_stop_it(self):
        home = os.environ['BLD_HOME']
        with unittest.mock.patch.object(lanes, '_lasting', side_effect=OSError), unittest.mock.patch.object(setup, '_yes', return_value=True), contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(setup._may_end_lanes(setup.TerminalWay(), first=True))
        self.assertEqual(os.listdir(home), ['errors.log'])
        self.assertIn('errors.log', setup._own_names(changes.journal()))  # So undo deletes it, or names it.
        os.mkdir(home + '/program')
        with self.assertRaisesRegex(store.Refused, 'did not make: program[.]'):
            setup._own_names(changes.journal())
        os.rmdir(home + '/program')
        changes.write(home + '/errors.log', '2026-12-26T10:00:00.123Z ERROR could not connect\n')  # Of another program.
        with self.assertRaisesRegex(store.Refused, 'did not make: errors.log'):
            setup._own_names(changes.journal())
        os.unlink(home + '/errors.log')
        os.mkfifo(home + '/errors.log')
        with unittest.mock.patch('builtins.open', side_effect=AssertionError('It would wait for ever.')):
            self.assertFalse(setup._own_errors())

    def test_undo_asks_again_when_the_journal_changed_at_its_question(self):
        changes.remember({**changes.journal(), 'made': ['setup.json']})

        def yes(text, _):
            asked.append(text)
            if len(asked) == 1:  # Another setup finishes meanwhile.
                changes.remember({**changes.journal(), 'made': ['setup.json', 'errors.log']})
            return len(asked) < 3
        asked = []
        with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(setup, '_yes', yes), unittest.mock.patch.object(lanes, 'inside', return_value=False), \
                unittest.mock.patch.object(services, 'main_process', return_value=0), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(setup.command_undo([]), 1)
        self.assertEqual((asked[0], asked[2], len(asked)), ('Undo?', 'Undo?', 3))
        self.assertEqual(changes.journal()['made'], ['setup.json', 'errors.log'])

    def test_undo_asks_again_when_a_lane_started_at_its_question(self):
        changes.remember({**changes.journal(), 'made': ['setup.json', 'lanes']})
        garden, asked = {'1 $0': ('garden', None)}, []
        with unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _yes=lambda text, _: asked.append(text) or len(asked) < 3), \
                unittest.mock.patch.multiple(lanes, inside=lambda: False, ending=lambda undo=False: garden if asked else {}, close_all=unittest.mock.DEFAULT) as fake, \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(setup.command_undo([]), 1)
        self.assertEqual((asked[0], asked[2], len(asked), said.getvalue().count('run now: garden.')), ('Undo?', 'Undo?', 3, 1))
        fake['close_all'].assert_not_called()

    def test_setup_stops_when_the_answers_changed_at_its_yes_and_asks_again_when_only_the_journal_did(self):
        path, same = setup._in_home('settings.json'), ['100.64.0.2']
        os.makedirs(setup._in_home('computers'))
        for changed, asked, written, devices in ((lambda: changes.write(path, '{"devices": []}'), 1, 0, same), (lambda: changes.remember({**changes.journal(), 'number': 7}), 2, 1, same),
                                                 (lambda: changes.write(setup._in_home('computers/garden.json'), '{}'), 1, 0, [*same, '100.64.0.4'])):
            changes.write(path, '{"devices": ["100.64.0.2"]}')
            changes.remember({**changes.journal(), 'made': ['settings.json', 'setup.json', 'computers']})
            plan, agree = lambda answers, log, old: setup.Prepared(log=log, notes=[], same=False, answers={'devices': devices}, others=setup._others(), unseen=[]), unittest.mock.Mock(side_effect=lambda *_: changed() or True)
            with unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _release=lambda: ('', 'a'), prepare=plan, _carry_out=unittest.mock.DEFAULT) as fake, \
                    unittest.mock.patch.multiple(setup.TerminalWay, ask=lambda way, finder: ({}, plan({}, finder.log, finder.old)), agree=agree), \
                    unittest.mock.patch.object(check, 'tools', return_value=[]), contextlib.redirect_stdout(io.StringIO()):
                with contextlib.nullcontext() if written else self.assertRaisesRegex(store.Refused, 'changed meanwhile'):
                    setup.command_setup(['--terminal'])
            self.assertEqual((agree.call_count, fake['_carry_out'].call_count), (asked, written))

    def test_no_lane_ends_with_the_window_that_the_question_did_not_name(self):
        way, asked, garden = unittest.mock.Mock(), [], {'1 $0': ('garden', 'bld start garden')}
        prepared = setup.Prepared(plan=[], restart=True)

        def run(first, answers, comes=None):
            """The question at the yes, then the one before the restart. `comes` starts while the first one is open."""
            def yes(text, default):
                asked.append((way.lanes.call_args[0][0], default))
                running.update(comes or {})
                return answers.pop(0)

            def close(named, again):
                for one in set(running) & set(named):
                    del running[one]
                return not running
            running = dict(first)
            asked.clear()
            with unittest.mock.patch.multiple(lanes, ending=lambda: dict(running), close_ending=close), unittest.mock.patch.object(setup, '_yes', yes), contextlib.redirect_stdout(io.StringIO()):
                if setup._may_end_lanes(way, prepared, True):
                    setup._end_lanes(way, 'bld service start', 'Files are written. ')
            return running
        self.assertEqual((run({}, []), asked), ({}, []))
        self.assertEqual((run(garden, [False]), asked), (garden, [(['garden'], 'n')]))
        self.assertEqual((run(garden, [True]), asked), ({}, [(['garden'], 'n')]))  # And an earlier yes counted no more.
        with self.assertRaisesRegex(store.Refused, 'they run on. Files are written. When'):
            run(garden, [True, False], {'1 $1': garden['1 $0']})  # The same name, started anew.
        self.assertEqual(asked, [(['garden'], 'n')] * 2)
        self.assertEqual(way.lanes.call_args, unittest.mock.call(None))

    def test_a_yes_typed_before_the_question_does_not_count(self):
        code = ("import time; from bldlib import setup; print('list', flush=True); time.sleep(0.5)\n"
                "print('all', setup._agreed(setup.Prepared(plan=[], dropped=[], log={}), []), setup._yes('Really?'))")
        ours, theirs = os.openpty()
        self.addCleanup(os.close, ours)
        child = services.subprocess.Popen([sys.executable, '-c', code], stdin=theirs, stdout=theirs, stderr=theirs, env={**os.environ, 'PYTHONPATH': os.path.dirname(os.path.dirname(setup.__file__))})
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        os.close(theirs)
        said = b''
        for until, typed in ((b'list', b'y\ny\n'), (b'every line)', b'\ny\n'), (b'Really?', b'n\n'), (b'all False False', b'')):
            while until not in said:
                said += os.read(ours, 4096)
            time.sleep(0.1)
            if typed:  # A Mac closes the terminal when its first program has ended.
                os.write(ours, typed)

    def test_keys_before_a_password_stay_hidden_and_a_keyboard_that_never_rests_gets_no_question(self):
        ours, theirs = os.openpty()
        self.addCleanup(os.close, ours)
        echo = lambda: bool(termios.tcgetattr(theirs)[3] & termios.ECHO)
        with os.fdopen(theirs, 'r+b', buffering=0) as raw, io.TextIOWrapper(raw) as terminal, unittest.mock.patch.multiple(sys, stdin=terminal, stdout=terminal):
            with self.assertRaises(KeyboardInterrupt), store.no_echo():
                self.assertFalse(echo())
                raise KeyboardInterrupt
            self.assertTrue(echo())
            with unittest.mock.patch.object(store.select, 'select', return_value=([terminal], [], [])), unittest.mock.patch.object(store.time, 'monotonic', side_effect=range(9)):
                with self.assertRaisesRegex(store.Refused, 'did not rest'):
                    setup._yes('Really?')

    def test_a_slow_package_is_not_ended_by_pnpm(self):
        """By itself pnpm allows a package one minute. At 1 Mbit/s no setup came to its end."""
        fake, limits = (os.path.join(self.folder.name, name) for name in ('fake', 'limits'))
        changes.write(fake, f'#!/bin/sh\nfor last; do :; done\ncase "$*" in *clone*) mkdir -p "$last/.git";; install*) echo $pnpm_config_fetch_timeout $npm_config_fetch_timeout > {limits};; esac\n')
        os.chmod(fake, 0o700)
        with unittest.mock.patch.object(services, 'program', return_value=fake), unittest.mock.patch.object(setup, '_node', return_value='/bin/sh'), contextlib.redirect_stdout(io.StringIO()):
            setup._install_window('/window', 'a' * 40)
        with open(limits) as file:
            self.assertEqual(file.read().split(), ['86400000'] * 2)

    @unittest.skipIf(services.MAC, 'a Mac does not tell what a program has read')
    def test_a_package_that_still_arrives_is_a_sign_of_life(self):
        """pnpm says nothing of a big package before it is whole."""
        pnpm = os.path.join(self.folder.name, 'pnpm')
        changes.write(pnpm, f'#!{sys.executable}\nimport time\nprint("Progress: added 82", flush=True)\nwith open("/dev/zero", "rb", 0) as line:\n    for _ in range(35):\n        line.read(2 << 20)\n        time.sleep(0.1)\n')
        os.chmod(pnpm, 0o700)
        with unittest.mock.patch.object(services, 'program', return_value=pnpm), unittest.mock.patch.multiple(setup, _node=lambda: '/bin/sh', SILENT=1.5):
            setup._step(['pnpm', 'install'], self.folder.name, 'It failed.', patient=False)
            with unittest.mock.patch.object(setup, 'LONGEST', 2), self.assertRaisesRegex(store.Refused, 'No package arrived'):  # Its own store is read like that too.
                setup._step(['pnpm', 'install'], self.folder.name, 'It failed.', patient=False)

    def test_a_number_that_belongs_to_another_program_by_now_is_not_ended(self):
        one, other = (setup.services.subprocess.Popen(['/bin/sleep', '60']) for _ in range(2))
        for each in (one, other):
            self.addCleanup(each.wait)
            self.addCleanup(each.kill)
        with unittest.mock.patch.object(setup.procs, 'every', return_value=[(one.pid, os.getpid(), 'pnpm'), (other.pid, one.pid, 'its child')]):
            self.assertEqual(list(setup._tree(one.pid, 'mark')), [one.pid])

    def test_a_silent_download_ends_with_all_that_it_started(self):
        pnpm, child = (os.path.join(self.folder.name, name) for name in ('pnpm', 'child'))
        changes.write(pnpm, f'#!/bin/sh\necho "Progress: added 82"\nsleep 60 &\necho $! > {child}\nwhile sleep 0.1; do echo "[WARN] GET https://npm.example/a error (23). Will retry"; done\n')
        os.chmod(pnpm, 0o700)
        with unittest.mock.patch.object(services, 'program', return_value=pnpm), unittest.mock.patch.multiple(setup, _node=lambda: '/bin/sh', SILENT=1):
            with self.assertRaisesRegex(store.Refused, 'No package arrived'):
                setup._step(['pnpm', 'install'], self.folder.name, 'It failed.', patient=False)
        with open(child) as file:
            pid, end = int(file.read()), time.monotonic() + 5
        while any(one == pid and 'sleep 60' in command for one, _, command in setup.procs.every()):
            self.assertLess(time.monotonic(), end, 'a process stayed behind')
            time.sleep(0.05)

    def test_a_first_setup_in_the_terminal_is_finished_by_its_end(self):
        setup.changes.remember({**changes.journal(), 'unfinished': True})
        old = [{'part': 'error log', 'state': 'broken'}, {'part': 'phone', 'state': 'off'}]
        with unittest.mock.patch.object(setup, '_left'), unittest.mock.patch.object(check, 'everything', side_effect=lambda answers, log, closed: check.installed(log) and old):
            setup._finish(setup.TerminalWay(), {}, changes.journal(), {'bld': None})
        self.assertNotIn('unfinished', changes.journal())

    def test_a_failed_download_names_its_address(self):
        pnpm = os.path.join(self.folder.name, 'pnpm')
        changes.write(pnpm, '#!/bin/sh\necho "[WARN] GET https://me:secret@npm.example/left-pad?a=1&token=secret //npm.example/:_authToken=secret error (ENOTFOUND)"\n'
                            'echo "TypeError: fetch failed"\nfor one in 1 2 3 4; do echo "    at stack$one"; done\nexit 1\n')
        os.chmod(pnpm, 0o700)
        with unittest.mock.patch.object(services, 'program', return_value=pnpm), unittest.mock.patch.object(setup, '_node', return_value='/bin/sh'):
            with self.assertRaises(store.Refused) as refused:
                setup._step(['pnpm', 'install'], self.folder.name, 'It failed.')
        self.assertIn('https://npm.example/left-pad', str(refused.exception))
        self.assertNotIn('secret', str(refused.exception))
        for line in ('Authorization: Bearer s3cret',
                     '"authorization":"Basic s3cret=="',
                     'password=s3cret',
                     '"password": "my s3cret words"',
                     'fatal: ghp_s3crets3crets3crets3cret was refused',
                     'https://me:p@s3cret@npm.example/a',
                     'npm --token s3cret',
                     'npm publish --otp s3cret',
                     'npm publish --otp=s3cret',
                     'https://bucket.example/a.tgz?X-Amz-Signature=s3cret&X-Amz-Expires=300',
                     'the key sk-ant-api03-s3cret_s3-cret was refused',
                     'the key sk-proj-s3cret_s3-cret was refused',
                     'https://blob.example/a.tgz?sv=1&sig=s3cret%2Fs3cret%3D&se=2',
                     'https://login.example/?to=https%3A%2F%2Fblob.example%2Fa%3Fsig%3Ds3cret',
                     '"jwt": "s3cret.s3cret.s3cret"',
                     'npm_config_otp=s3cret',
                     'npm_config_username=s3cret',
                     'npm_config_key="-----BEGIN PRIVATE KEY-----\\ns3cret"',
                     'key: -----BEGIN RSA PRIVATE KEY----- s3cret'):
            self.assertNotIn('s3cret', setup._without_logins(line))
        for line in 'https://blob.example/a.tgz?sv=1&sig=...&se=2 failed: 403', 'signal: SIGTERM', 'jwt-decode: 4.0.0', 'design=2', 'sk-project-1.2.0.tgz':
            self.assertEqual(setup._without_logins(line), line)

    def test_no_line_of_a_private_key_is_shown_from_a_failed_download_and_the_lines_around_it_stay(self):
        body, before, after = [f'M4DEUP{one}' + 'x' * 58 for one in range(8)], 'GET https://npm.example/left-pad failed', 'fatal: The requested URL returned error: 500'
        pnpm, text = os.path.join(self.folder.name, 'pnpm'), os.path.join(self.folder.name, 'text')
        with open(pnpm, 'w') as file:
            file.write(f'#!/bin/sh\ncat {text}\nexit 1\n')
        os.chmod(pnpm, 0o700)
        for kind in 'PRIVATE KEY', 'OPENSSH PRIVATE KEY', 'RSA PRIVATE KEY', 'EC PRIVATE KEY', 'ENCRYPTED PRIVATE KEY', 'PGP PRIVATE KEY BLOCK', 'SSH2':
            begin, end = (f'---- {word} SSH2 ENCRYPTED PRIVATE KEY ----' if kind == 'SSH2' else f'-----{word} {kind}-----' for word in ('BEGIN', 'END'))
            for mark, newline, whole in ('', '\n', True), ('', '\r\n', True), ('    ', '\n', True), ('remote: ', '\n', True), ('remote: ', '\r\n', False):
                key = [mark + one for one in (begin, *body, *[end] * whole)]
                with open(text, 'w', newline='') as file:
                    file.write(newline.join([before, *key * (1 + whole), after, '']))
                with self.subTest(kind=kind, mark=mark, whole=whole), unittest.mock.patch.object(services, 'program', return_value=pnpm), \
                        unittest.mock.patch.object(setup, '_node', return_value='/bin/sh'), self.assertRaises(store.Refused) as refused:
                    setup._step(['pnpm', 'install'], self.folder.name, 'It failed.')
                for shown in str(refused.exception), '\n'.join(refused.exception.lines):  # The terminal, and the page.
                    self.assertNotIn('M4DEUP', shown)
                    self.assertIn(before, shown)
                    self.assertEqual(after in shown, whole)  # Without its last line nobody can tell where a key ends.
        for piece in ' 12 |   {}', '> 12 | {}', ' \x1b[90m 12 |\x1b[39m {}', '\x1b[31m\x1b[1m>\x1b[22m\x1b[39m\x1b[90m 12 |\x1b[39m {}', '. postinstall:  12 \u2502 {}':  # Of a file, from the middle of a key.
            shown = setup._without_logins(piece.format(body[3]))
            self.assertNotIn('M4DEUP', shown)
            self.assertIn('12', shown)
        for line in ' src/left-pad.js | 3 +++', 'GET https://npm.example/a|b: 500':
            self.assertEqual(setup._without_logins(line), line)
        rows, end, commit = [body[0][40:], *body[1:], 'M4DEUP9='], '-----END PRIVATE KEY-----', 'a1b2c3d4' * 5
        cut = [newline.join(mark + one for one in (*rows, *last)) for mark in ('', '  ', 'remote: ', 'npm ERR! ', '\x1b[31m') for newline in ('\n', '\r\n') for last in ([], [end])]  # The end of a key.
        cut += [f'key: "{key}' for key in ('\n'.join(rows), '\x1b[39m\n\x1b[31m'.join(rows), '\\n'.join((*rows, end)), '\\n'.join(rows), '-----BEGIN PRIVATE KEY-----\\n' + '\\n'.join(rows))]
        cut += ['\n'.join(f'config: line {number}: Bad configuration option: {row.lower()}' for number, row in enumerate(body))]  # As ssh says it.
        kept = [f'not a tree: {commit}', commit, 'b2c3d4e5' * 8, '/home/me2/projects/window/node/modules/something/else', f'https://npm.example/{commit}', 'left-pad-of-a-long-name-1234567890123456@1.3.0', 'sha512-' + 'aB3/' * 21 + 'aB==', '+' * 60, 'x' + ' ' * 200000 + 'x']
        for passage in (*cut, '\n'.join(kept)):
            with open(text, 'w', newline='') as file:
                file.write('\n'.join([before, passage] + [after] * ('BEGIN' not in passage)))
            with unittest.mock.patch.object(services, 'program', return_value=pnpm), unittest.mock.patch.object(setup, '_node', return_value='/bin/sh'), self.assertRaises(store.Refused) as refused:
                setup._step(['pnpm', 'install'], self.folder.name, 'It failed.')
            self.assertNotIn('m4deup', str(refused.exception).lower())
            self.assertIn(before, str(refused.exception))
        self.assertEqual(setup.KEY_ROWS.sub('', '\n'.join(kept)), '\n'.join(kept))

    def test_a_setup_that_came_right_by_itself_is_no_longer_unfinished(self):
        log, kept = {**changes.journal(), 'unfinished': True}, []
        way = types.SimpleNamespace(ask=lambda finder: None)
        with unittest.mock.patch.multiple(setup, missing=lambda *_: [], _left=lambda *_: 0, _read=lambda: (log, {'port': 1})), \
                unittest.mock.patch.object(services, 'insist'), unittest.mock.patch.object(changes, 'alone', contextlib.nullcontext), \
                unittest.mock.patch.object(changes, 'remember', kept.append), contextlib.redirect_stdout(io.StringIO()):
            setup._set_up(way, types.SimpleNamespace(old={'port': 1}, log=dict(log)))
        self.assertEqual(['unfinished' in one for one in kept], [False])

    def test_a_skill_of_the_persons_own_stays_and_undo_takes_only_the_links_of_bld(self):
        mine = os.path.join(self.folder.name, 'skills/quiet-ui')
        os.makedirs(mine)
        answers, log = {'skills': True, 'agents': ['claude']}, changes.journal()
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.folder.name}):
            links, theirs = setup._skill_links(answers, log)
            self.assertEqual((len(links), theirs), (2, [mine]))
            for group, path, target in links:
                self.assertTrue(os.path.exists(os.path.join(os.path.dirname(setup.__file__), '..', os.path.relpath(target, setup._in_home('program')), 'SKILL.md')))
                changes.make(changes.finish({'group': group, 'kind': 'link', 'path': path, 'value': target}, log), log)
            replaced = links[0][1]
            os.unlink(replaced)
            os.mkdir(replaced)  # The person puts one of their own in the place of ours.
            self.assertEqual(setup._skill_links(answers, log)[1], [replaced, mine])
        for path in list(log['paths']):
            self.assertEqual(changes.put_back(path, log), (None, None))
        self.assertEqual(sorted(os.listdir(os.path.dirname(mine))), ['grill-me', 'quiet-ui'])

    def test_a_join_always_asks_names_the_main_it_replaces_and_a_no_leaves_the_answers_as_they_were(self):
        now, own = [None], {'agents': ['claude'], 'port': 4770}
        far = unittest.mock.Mock(state=lambda: now[0], expect=lambda main: now.__setitem__(0, {'main': main, 'since': 1, 'joined': False, 'in': True, 'until': None}) or True)
        also = "This also switches answers on for the phone of this computer's own bld."

        def join(main, may):
            said = io.StringIO()
            far.permit.reset_mock()
            with contextlib.redirect_stdout(said), unittest.mock.patch.object(setup, '_yes', side_effect=[may]) as asked:
                self.assertEqual(setup.command_join([main, '7KQM-2RXP-9TFW-H4CD']), 0)
            with store.notebook() as db:
                return asked.call_count, also in said.getvalue(), setup.questions.answering(db)['enabled'], bool(far.permit.call_args[0][0]), said.getvalue()
        changes.write(setup._in_home('settings.json'), json.dumps(own))
        changes.remember({**changes.journal(), 'made': ['settings.json', 'setup.json']})
        with unittest.mock.patch.dict(sys.modules, {'bldlib.far': far}), unittest.mock.patch.object(sys.modules['bldlib'], 'far', far, create=True), \
                unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _program_differs=lambda: False, _agreed=lambda *_: True, _open_computer=lambda: None), \
                unittest.mock.patch.object(phone, '_prove_owner') as proved, unittest.mock.patch.object(check, 'tools', return_value=[]):
            self.assertEqual(join('studio-mac', False)[:4], (1, True, False, False))
            self.assertEqual(join('studio-mac', True)[:4], (1, True, True, True))
            self.assertEqual(join('studio-mac', False)[:4], (1, False, True, False))  # Answers are on already: asked all the same.
            self.assertIn('\nstudio-mac stays let in until you have answered the last question and bld says that garden-main may come in. If studio-mac is lost', join('garden-main', False)[4])
            self.assertEqual(far.permit.call_args[0], (None, 'garden-main', '7KQM-2RXP-9TFW-H4CD'))
            self.assertEqual(proved.call_count, 4)
        self.assertEqual(json.load(open(setup._in_home('settings.json'))), own)

    def test_every_stop_of_a_join_before_it_writes_says_who_is_still_let_in(self):
        from bldlib import far
        code, refused, prepared = '7KQM-2RXP-9TFW-H4CD', store.Refused('x', 'Refused.'), setup.Prepared(plan=[], dropped=[], inside=[], log={}, linger=False)
        fine = {'_only_owner': None, '_read': ({}, {'port': 1}), '_program_differs': False, '_join_plan': ({}, prepared), '_agreed': True, '_open_computer': None, '_yes': False}
        stops = [({}, ['garden-main']), ({}, [setup.socket.gethostname().split('.')[0].lower(), code]), *(({name: does}, ['garden-main', code]) for name, does in (
            ('_only_owner', refused), ('tools', [('git', False)]), ('_program_differs', True), ('_agreed', False), ('_agreed', refused), ('_agreed', KeyboardInterrupt), ('_prove_owner', refused),
            ('_yes', refused), ('_yes', KeyboardInterrupt), ('alone', refused), ('_read', [({}, {'port': 1}), ({}, {})])))]
        for let_in in True, False:
            far.expect('studio-mac')
            if let_in:
                far.permit(None, 'studio-mac', code)
            for stop, line in stops:
                does = {**fine, 'tools': [], '_prove_owner': None, 'alone': contextlib.nullcontext(), **stop}
                mocks = {name: unittest.mock.Mock(**{'side_effect' if one in (refused, KeyboardInterrupt) or name == '_read' and stop.get(name) else 'return_value': one}) for name, one in does.items()}
                said = io.StringIO()
                with unittest.mock.patch.multiple(setup, _print=print, _let_in=self.fail, **{name: mocks[name] for name in fine}), unittest.mock.patch.object(check, 'tools', mocks['tools']), \
                        unittest.mock.patch.object(phone, '_prove_owner', mocks['_prove_owner']), unittest.mock.patch.object(changes, 'alone', mocks['alone']), contextlib.redirect_stdout(said):
                    try:
                        self.assertEqual(setup.command_join(line), 1)
                    except store.Refused as error:
                        print(error)
                    except KeyboardInterrupt:
                        print(store.stopped)
                self.assertEqual(said.getvalue().endswith('\nstudio-mac is STILL let in here. To shut it out, run: bld leave\n'), let_in, (stop, said.getvalue()))
                self.assertEqual(said.getvalue().count('STILL'), let_in, stop)

    def test_a_join_that_breaks_off_lets_nobody_in_and_the_same_line_goes_on(self):
        self.addCleanup(setup.signal.signal, setup.signal.SIGINT, setup.signal.signal(setup.signal.SIGINT, setup.signal.default_int_handler))  # A script's `&` starts it with Ctrl-C ignored.
        done, prepared = [], setup.Prepared(plan=[], dropped=[], inside=[], log=changes.journal(), linger=False)
        far = unittest.mock.Mock(state=lambda: None, expect=lambda main: done.append(main) or True, permit=lambda until, main=None, code=None: done.append((until, main, code)) or True)
        line = lambda: setup._let_in('garden-main', '7KQM-2RXP-9TFW-H4CD', {'main': 'studio-mac', 'joined': True}, 0, {}, prepared, {'port': 4770})
        stands = 'The connection from before is out. garden-main is not let in yet. Run the same line again.'
        with unittest.mock.patch.dict(sys.modules, {'bldlib.far': far}), unittest.mock.patch.object(sys.modules['bldlib'], 'far', far, create=True), contextlib.redirect_stdout(io.StringIO()):
            for error, first in ((store.Refused('storage', 'The disk is full.'), 'The disk is full.\n'), (OSError(28, 'No space'), 'OSError: [Errno 28] No space\n'), (KeyboardInterrupt(), '')):
                done.clear()
                with unittest.mock.patch.object(setup, '_write_answers', side_effect=error), self.assertRaises((store.Refused, KeyboardInterrupt)) as raised:
                    line()
                self.assertTrue((str(raised.exception) if first else store.stopped).startswith(first + stands), str(raised.exception))
                self.assertEqual(done, ['garden-main'])
            self.assertEqual((line(), done[-1]), (0, (None, 'garden-main', '7KQM-2RXP-9TFW-H4CD')))
            far.permit, far.forget = unittest.mock.Mock(side_effect=KeyboardInterrupt), lambda: done.append('out')
            with self.assertRaises(KeyboardInterrupt):
                line()
            self.assertEqual((done[-1], store.stopped.startswith(stands)), ('out', True))  # It can come right after the write.
            far.permit = lambda *given: given == (None,) or done.append([setup.signal.raise_signal(setup.signal.SIGINT) for _ in range(2)])  # A real one waits for the end of the write.
            with self.assertRaises(KeyboardInterrupt):
                line()
            self.assertEqual((done[-1], store.stopped), ([None, None], 'garden-main may come in now. Shut it out with: bld leave'))
            for may, said in ((time.time() + 60, 'may answer here now.'), (0, 'can look here, but not answer.')):
                with self.assertRaises(KeyboardInterrupt), unittest.mock.patch.object(setup, '_write_join', return_value=True), unittest.mock.patch.object(setup, '_taken_back'):
                    setup._let_in('garden-main', None, {'main': 'garden-main', 'joined': True}, may, {}, prepared, {'port': 4770})
                self.assertEqual(store.stopped, 'garden-main ' + said)

    def test_a_join_or_leave_that_stops_early_says_that_an_old_message_may_still_arrive(self):
        far, said = unittest.mock.Mock(state=lambda: None), []
        prepared, now = setup.Prepared(plan=[], dropped=[], inside=[], log=changes.journal(), linger=False), {'main': 'studio-mac', 'joined': True}
        with unittest.mock.patch.dict(sys.modules, {'bldlib.far': far}), unittest.mock.patch.object(sys.modules['bldlib'], 'far', far, create=True), \
                unittest.mock.patch.object(setup, '_only_owner'):
            for shut in (unittest.mock.Mock(return_value=False), unittest.mock.Mock(side_effect=store.Refused('stuck', 'It hangs.')), unittest.mock.Mock(side_effect=KeyboardInterrupt)):
                far.expect = far.forget = shut
                try:
                    setup._let_in('garden-main', '7KQM-2RXP-9TFW-H4CD', now, 0, {}, prepared, {'port': 4770})
                except store.Refused as error:
                    said.append(str(error))
                except KeyboardInterrupt:
                    said.append(store.stopped)
            with self.assertRaises(KeyboardInterrupt):
                setup.command_leave([])
        self.assertEqual([setup.MAY_ARRIVE in one for one in (*said, store.stopped)], [True] * 4)

    def test_a_device_can_always_be_taken_off_and_a_setup_that_adds_none_goes_on(self):
        os.makedirs(setup._in_home('computers'))
        changes.write(setup._in_home('computers/garden.json'), '{}')
        project = os.path.join(self.folder.name, 'shop')
        os.mkdir(project)
        old = {'devices': ['100.64.0.3', '100.64.0.4', 'fd7a::4'], 'owner': 'you@example.com', 'port': 4770, 'https': 8450}
        me = {'UserID': 1, 'OS': 'linux'}
        status = {'BackendState': 'Running', 'Self': {**me, 'TailscaleIPs': ['100.64.0.1']}, 'User': {'1': {'LoginName': 'you@example.com'}},
                  'Peer': {name: {**me, 'DNSName': f'{name}.tail1.ts.net.', 'TailscaleIPs': there} for name, there in (('shed', ['100.64.0.3']), ('phone', ['100.64.0.4', 'fd7a::4']), ('new', ['100.64.0.5']))}}

        def tried(devices, tailscale, there):
            given = {'projects': [project], 'agents': ['claude'], 'devices': devices, 'allow': True, 'skills': True, 'fleet': []}
            with unittest.mock.patch.object(check, 'tailscale', return_value=tailscale), unittest.mock.patch.object(computers, 'address', return_value=there), \
                    unittest.mock.patch.object(setup, '_known_by', return_value={}), unittest.mock.patch.object(services, 'holds', return_value=True), unittest.mock.patch.object(setup.ultimate, 'places', return_value=[]):
                try:
                    return setup.checked(given, old, types.SimpleNamespace(listed={os.path.realpath(project)}, agents=list))['devices']
                except store.Refused as error:
                    return error.code
        same, phone_only = old['devices'], ['100.64.0.4', 'fd7a::4']
        for tailscale, there in (({}, 'shed'), ({}, None), (status, None)):
            self.assertEqual([tried(devices, tailscale, there) for devices in (phone_only, [], same)], [phone_only, [], same])
        self.assertEqual([tried(devices, status, 'shed') for devices in (['100.64.0.4'], ['100.64.0.3'], same)], [phone_only, ['100.64.0.3'], 'agents_there'])
        self.assertEqual([tried(['100.64.0.4', '100.64.0.5'], *how) for how in ((status, None), ({}, 'shed'), (status, 'shed'))], ['agents_there', 'no_tailscale', [*phone_only, '100.64.0.5']])

    def test_whatever_stops_setup_keeps_no_device_in_that_was_taken_off(self):
        window, real, tablet = setup._in_home('project/.ultimate/settings.json'), changes.write, {'BackendState': 'Running', 'Self': {'UserID': 1}, 'Peer': {'a': {
            'UserID': 1, 'OS': 'iOS', 'DNSName': 'tablet.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.4', 'fd7a::4']}}}
        os.makedirs(os.path.dirname(window)), os.chmod(store.home(), 0o700)
        both, less = ['100.64.0.2', 'fd7a::2', '100.64.0.4', 'fd7a::4', '100.64.0.9'], ['100.64.0.2', 'fd7a::2', '100.64.0.9']

        def run(chosen, broken='', now=None, error=store.Refused('unclear', 'Nothing was written. First correct this: x'), sure=True):
            """One run in which another command let in ...9 meanwhile: what it says, then both lists and what a later setup offers."""
            finder, store.stopped = setup.Finder({'devices': both[:4], 'port': 4770}, {}), 'Nothing was written.'
            finder.first, finder.chosen = {'100.64.0.2': '100.64.0.2', 'fd7a::2': '100.64.0.2'}, chosen  # The page names the phone by its first address.
            real(window, now or json.dumps({'cockpit': {'devices': both, 'mine': 1}})), setup._write_answers({**finder.old, 'devices': both})
            write = lambda path, text: (_ for _ in ()).throw(OSError(28, 'No space left')) if broken and path == broken else real(path, text) and sure
            with unittest.mock.patch.object(check, 'tailscale', return_value=tablet), unittest.mock.patch.object(changes, 'write', write):
                said = str(finder.anyway(error))
            return said, None if now else changes.read_json(window)['cockpit']['devices'], setup._answers()['devices'], setup.Finder(setup._answers(), {}).still_listed()
        self.assertEqual([run(*how)[1:] for how in ((None,), (both,), (both[:1], '', None, store.Refused('no_answer', 'x')))], [(both,) * 3] * 3)  # Not yet chosen, nothing taken off, the terminal closed.
        for chosen in ['100.64.0.2'], ['100.64.0.2', '100.64.0.7']:  # The second one also adds a device.
            said, *lists = run(chosen)
            self.assertEqual(lists, [less] * 3)
            self.assertRegex(said, r'^Taken off: tablet \(iPhone or iPad\)\. .* window restarts\. Your other choices were not carried out\.\nFirst correct this: x$')
        self.assertIn('after a power cut it could come in again', run(both[:1], sure=False)[0])
        self.assertEqual(run(both[:1], setup._in_home('settings.json'))[1:], (less, both, less))  # It broke off between the two lists.
        for how in {'broken': window}, {'now': '{"cockpit": {"devices": 7}}'}:
            said, _, saved, _ = run(both[:1], **how)
            self.assertEqual((said.partition('. ')[0] + '.', 'remove it in Tailscale' in said, 'Taken off' in said, saved), ('STILL let in: tablet (iPhone or iPad).', True, False, both))
        real(window, json.dumps({'cockpit': {'devices': both}})), setup._write_answers({'devices': both})
        with unittest.mock.patch.object(check, 'tailscale', return_value=tablet):  # On the page a second one can be taken off after the first, and Ctrl-C then keeps that one in.
            finder = setup.Finder({'devices': both}, {})
            finder.chosen = [one for one in both if not one.endswith('4')]
            finder.take_off()
            finder.chosen = both[:2]
            self.assertRegex(finder.kept_in(store.stopped), r'^Still let in: 100\.64\.0\.9; taken off: tablet \(iPhone or iPad\)\. From now on')
            closed = str(finder.anyway(store.Refused('no_answer', f'The terminal is closed. {store.stopped}')))
            self.assertRegex(closed, r'^Still let in: 100\.64\.0\.9; the terminal is closed\. Taken off: tablet \(iPhone or iPad\)\. ')
            finder.chosen = both  # Chosen again, so nobody says that it is out.
            self.assertEqual(finder.told, '')
            finder.chosen = both[:2]
            with unittest.mock.patch.object(finder, 'take_off', side_effect=store.Refused('still_in', 'STILL let in: x.')):  # The page has a text of its own for the password.
                self.assertEqual(finder.anyway(store.Refused('no_password', 'y')).code, 'still_in')
            real(window, json.dumps({'cockpit': {'devices': both}})), setup._write_answers({'devices': both})
            finder = setup.Finder({'devices': both}, {})
            finder.chosen = both[:2]
            with unittest.mock.patch.object(setup, '_write_answers', side_effect=TypeError):  # Out is out, whatever fails after that.
                self.assertRegex(str(finder.anyway(store.Refused('unclear', 'x'))), r'^Taken off: tablet')
            with unittest.mock.patch.object(setup, 'window_devices', side_effect=store.Refused('unclear', 'closed')):
                self.assertRegex(finder.told, r'^bld took this off: tablet .* cannot read the list')
            finder = setup.Finder({'devices': both}, {})
            finder.chosen = both[:2]
            real(window, json.dumps({'cockpit': {'devices': both[:2]}}))  # A run that was killed between the two lists.
            self.assertEqual(finder.kept_in('Nothing was written.'), 'Nothing was written.')
        os.remove(window)  # Without its file the window may let in every device.
        with unittest.mock.patch.object(check, 'tailscale', return_value=tablet):
            finder = setup.Finder({'devices': both[:4]}, {})
            finder.chosen = both[:2]
            self.assertEqual(finder.kept_in('Nothing was written.'), 'Still let in: tablet (iPhone or iPad); nothing was written.')
            with unittest.mock.patch.multiple(phone, _no_password=lambda: '', _sudo=unittest.mock.Mock(side_effect=[KeyboardInterrupt, True])), self.assertRaises(store.Refused) as stop:
                phone._prove_owner()
            self.assertRegex(str(finder.anyway(stop.exception)), r'^Still let in: tablet \(iPhone or iPad\); the password was not confirmed, so nothing was changed\.')
            self.assertIn('STILL let in: tablet (iPhone or iPad).', str(finder.anyway(store.Refused('unclear', 'x'))))

    def test_a_device_goes_with_every_address_that_the_window_lets_in_or_the_rest_is_named(self):
        window, status = setup._in_home('project/.ultimate/settings.json'), {'BackendState': 'Running', 'Self': {'UserID': 1}, 'Peer': {'a': {
            'UserID': 1, 'OS': 'iOS', 'DNSName': 'tablet.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.4', 'fd7a::4']}}}
        os.makedirs(os.path.dirname(window)), os.chmod(store.home(), 0o700)
        saved, listed = ['100.64.0.2', '100.64.0.4'], ['100.64.0.2', '100.64.0.4', 'fd7a::4']  # A setup that was cut off between its two writes.
        old = {'projects': [], 'agents': ['claude'], 'devices': saved, 'allow': True, 'skills': True, 'port': 4770, 'owner': 'you@example.com'}

        def stopped(way, first, then, chosen, stop=None):
            """Tailscale says `first` at the start and `then` at the end, and the password is wrong. What the window lets in after it, and what setup says."""
            changes.write(window, json.dumps({'cockpit': {'devices': listed}})), setup._write_answers(old)

            def asked(way, finder):
                way.finder = finder
                with unittest.mock.patch.object(check, 'tailscale', return_value=first):
                    finder.saved() if way is page else setup.TerminalWay()._given(finder)
                finder.chosen = chosen
                raise store.Refused('no_password', 'Not confirmed.')
            page = types.SimpleNamespace(close=lambda: None)
            with unittest.mock.patch.multiple(setup, _set_up=asked, _way=lambda _: page if way == 'page' else types.SimpleNamespace(close=lambda: None), _release=lambda: ('', ''), _only_owner=lambda _: None, _own_names=lambda _: [], _running_ports=dict, _window_port=lambda _: 4770,
                                              _ask_folders=lambda _: [], _yes=lambda *_: True, _ask=lambda _, default, read: read(default)), \
                    unittest.mock.patch.multiple(check, tailscale=lambda *_: then, tools=lambda _: []), unittest.mock.patch.object(changes, 'write', side_effect=stop or changes.write), \
                    self.assertRaises((store.Refused, KeyboardInterrupt)) as end, contextlib.redirect_stdout(io.StringIO()):
                setup.command_setup([])
            return changes.read_json(window)['cockpit']['devices'], str(end.exception) or store.stopped
        for way in 'terminal', 'page':
            for first, then, stay, said in ((status, status, [], r'^Taken off: tablet \(iPhone or iPad\)\.(?!.*let in:)'), (status, {}, [], r'^Taken off: 100\.64\.0\.4, fd7a::4\.(?!.*let in:)'),
                                            ({}, {}, ['fd7a::4'], r'^Taken off: 100\.64\.0\.4\. .* Still let in: fd7a::4\.')):
                now, words = stopped(way, first, then, ['100.64.0.2'])
                self.assertEqual(now, ['100.64.0.2', *stay])
                self.assertRegex(words, said)
            self.assertEqual(stopped(way, status, status, saved), (listed, 'Not confirmed.'))  # A ticked one loses nothing.
            self.assertEqual(stopped(way, status, status, ['100.64.0.2'], KeyboardInterrupt), (listed, 'Still let in: tablet (iPhone or iPad); nothing was written.'))

    def test_a_typed_address_stands_for_its_whole_device(self):
        window, phone, laptop = setup._in_home('project/.ultimate/settings.json'), ['100.64.0.4', 'fd7a::4'], ['100.64.0.5', 'fd7a::5']
        os.makedirs(os.path.dirname(window)), os.chmod(store.home(), 0o700)
        known = [('phone (iOS)', phone), ('laptop (macOS)', laptop)]
        for typed, saved, listed, chosen in (('fd7a::4', phone + laptop, phone + laptop, phone), ('100.64.0.4, 100.64.0.5', phone, phone, phone + laptop),  # Without its IPv4 it was said to be off, and was in by the other.
                                             ('fd7a::4', phone[1:], phone, phone), ('fd7a::4', phone[1:], phone[1:], phone[1:]), ('100.64.0.9', ['100.64.0.9'], [], ['100.64.0.9']), ('-', phone, phone, [])):
            changes.write(window, json.dumps({'cockpit': {'devices': listed}}))
            self.assertEqual(setup._read_devices(known, {'devices': saved}, {'Self': {'TailscaleIPs': ['100.64.0.1']}})(typed), chosen, typed)

    def tried(self, status, devices, old=(), page=False, there='shed', **fleets):
        """What setup makes of these devices, with an earlier setup's `old` ones: the list, or the code of its refusal."""
        project = os.path.join(self.folder.name, 'shop')
        os.makedirs(project, exist_ok=True)
        finder = types.SimpleNamespace(listed={os.path.realpath(project)}, agents=list) if page else None
        given = {'projects': [project], 'agents': ['claude'], 'devices': list(devices), 'allow': True, 'skills': True, **({} if page else {'owner': 'you@example.com', 'ports': {}})}
        saved = {'devices': list(old), 'owner': 'you@example.com', 'port': 4770, 'https': 8450, 'fleet': fleets.get('saved', [])}
        with unittest.mock.patch.object(check, 'tailscale', return_value=status), unittest.mock.patch.object(computers, 'address', return_value=there), unittest.mock.patch.object(setup, '_known_by', return_value={}), \
                unittest.mock.patch.object(services, 'holds', return_value=True), unittest.mock.patch.object(setup.ultimate, 'places', return_value=[]):
            try:
                if not page:
                    setup._read_devices(check.own_devices(status), saved, status)(', '.join(devices))
                return setup.checked({**given, 'fleet': fleets.get('fleet', saved['fleet'])}, saved, finder)['devices']
            except store.Refused as error:
                return error.code

    def test_this_computer_is_no_device_and_nothing_new_comes_in_while_tailscale_does_not_name_it(self):
        phone_, new, mine = '100.64.0.4', '100.64.0.6', ['100.64.0.1', 'fd7a:115c:a1e0::1', 'FD7A:115C:A1E0:0:0:0:0:1', '::ffff:100.64.0.1']
        for page in False, True:
            for one in [*mine, '127.0.0.1', '::1']:
                self.assertEqual([self.tried(NAMED, *how, page) for how in (([one], []), ([one], [one]), ([phone_, one], [one]))], ['this_computer'] * 3)
            for status in UNNAMED:
                for one in mine:
                    self.assertEqual([self.tried(status, *how, page) for how in (([one], []), ([one, new], [one]), ([new], [phone_]))], ['no_tailscale'] * 3)
                    self.assertEqual([self.tried(status, *how, page) for how in (([phone_], [phone_, one]), ([], [one]), ([phone_], [phone_]))], [[phone_], [], [phone_]])

    def test_a_computer_of_the_window_is_no_device_by_any_address_and_none_comes_in_unseen(self):
        shed, other, phone_ = [{'id': '100.64.0.3', 'ssh': 'shed'}], [{'id': '100.64.0.4', 'ssh': 'phone'}], '100.64.0.4'
        long = 'FD7A:115C:A1E0:0:0:0:0:3'
        os.makedirs(setup._in_home('computers'))
        for page in False, True:
            def tried(status, devices, old, **more):
                return self.tried(status, devices, old, page, **more)
            for one in '100.64.0.3', 'fd7a:115c:a1e0::3', long, '::ffff:100.64.0.3':
                # An earlier setup saved the computer by its first address only. The page offers a new device only by its first one.
                self.assertEqual([tried(NAMED, [one], old, saved=shed) for old in ([one] if page else [], [one])] + [tried(NAMED, [one], [one], fleet=shed)], ['agents_there'] * 3)
                self.assertEqual(tried(NAMED, [phone_], [phone_, one], saved=shed), [phone_])
            # The name leads to a device, though its address in Tailscale is another one.
            self.assertEqual(tried(NAMED, [phone_], [phone_], fleet=shed, there='phone'), 'agents_there')
            self.assertEqual([tried(NAMED, [phone_], [phone_], there=None, **how) for how in ({'fleet': shed}, {'saved': shed})], ['agents_there', [phone_]])
            for status in UNNAMED:
                self.assertEqual([tried(status, [], [], fleet=shed, **how) for how in ({}, {'saved': other})], ['no_tailscale'] * 2)
                self.assertEqual([tried(status, [], [], saved=shed, there=None, **how) for how in ({}, {'fleet': []})], [[], []])
            # ssh writes the address in another way, and a computer that ssh says nothing about hides no other one.
            changes.write(setup._in_home('computers/garden.json'), '{}')
            self.assertEqual(tried(NAMED, ['100.64.0.3'], [], there=long.lower()), 'agents_there')
            changes.write(setup._in_home('computers/attic.json'), '{}')
            with unittest.mock.patch.object(setup, 'opens_bld', side_effect=[store.Refused('agents_there', ''), ['x']]):
                self.assertEqual(tried(NAMED, [phone_], [phone_]), 'agents_there')
            for name in 'garden', 'attic':
                os.unlink(setup._in_home(f'computers/{name}.json'))

    def test_a_device_comes_off_also_when_a_saved_computer_has_the_name_that_this_one_got_later(self):
        shed, box = [{'id': '100.64.0.3', 'ssh': 'shed'}], [{'id': '100.64.0.3', 'ssh': 'box'}]
        with unittest.mock.patch.object(lanes, '_host_now', return_value='Shed'):
            for page in False, True:
                self.assertEqual([self.tried(status, [], ['100.64.0.4'], page, saved=shed) for status in (NAMED, *UNNAMED)], [[]] * 5)
                self.assertEqual([self.tried(NAMED, [], [], page, saved=saved, fleet=shed) for saved in ([], box)], ['bad_name'] * 2)  # A new name, or another one for a saved computer.

    def test_a_wrong_device_from_before_is_named_and_comes_off_in_the_same_setup(self):
        saved = {'devices': ['100.64.0.1', '100.64.0.4', 'fd7a:115c:a1e0::3'], 'fleet': [{'id': '100.64.0.3', 'ssh': 'shed'}]}
        typed = iter([', '.join(saved['devices']), '100.64.0.4, fd7a:115c:a1e0::3', '100.64.0.9, fd7a:115c:a1e0::3', '100.64.0.4'])
        with unittest.mock.patch('builtins.input', lambda _: next(typed)), unittest.mock.patch.object(computers, 'address', return_value='shed'), contextlib.redirect_stdout(io.StringIO()) as said:
            read = setup._read_devices(check.own_devices(NAMED), saved, NAMED)
            self.assertEqual(setup._ask('', ', '.join(saved['devices']), read), ['100.64.0.4', 'fd7a:115c:a1e0::3'])  # Only taking off goes through, bld check names the other.
            self.assertEqual(setup._ask('', '', setup._read_devices(check.own_devices(NAMED), {**saved, 'devices': ['100.64.0.1', 'fd7a:115c:a1e0::3']}, NAMED)), ['100.64.0.4'])
        self.assertRegex(said.getvalue(), '(?s)100.64.0.1 is this computer.*fd7a:115c:a1e0::3 is shed')

    def test_a_new_device_that_tailscale_does_not_list_is_refused_on_both_ways_and_a_saved_one_stays(self):
        phone_, gone = '100.64.0.4', '100.64.0.9'
        away = {**NAMED, 'Peer': {**PEERS, 'phone': {**PEERS['phone'], 'Online': False, 'Active': False, 'LastSeen': '2026-12-01T10:00:00Z'}}}
        others = {**NAMED, 'Peer': {'phone': {**PEERS['phone'], 'UserID': 2}}}
        for page in False, True:
            self.assertEqual([self.tried(NAMED, *how, page) for how in (([gone], []), ([phone_, gone], [phone_]), ([phone_, gone], [gone]), ([gone], [gone]), ([], [gone]), ([phone_], [phone_, gone]))],
                             ['bad_device', 'bad_device', [phone_, gone], [gone], [], [phone_]])
            self.assertEqual([self.tried(away, [phone_], [], page), self.tried(others, [phone_], [], page)], [[phone_], 'bad_device'])  # Listed and switched off is listed.

    def test_a_tagged_computer_or_one_of_another_user_is_recognised(self):
        for more in {'Tags': ['tag:ci']}, {'UserID': 2}:
            status = {**NAMED, 'Peer': {**PEERS, 'shed': {**PEERS['shed'], **more}}}
            for how in {'saved': [{'id': '100.64.0.3', 'ssh': 'shed'}], 'there': 'x'}, {'saved': [{'id': '100.64.0.9', 'ssh': 'garden'}]}:
                self.assertEqual(self.tried(status, ['fd7a:115c:a1e0::3', '100.64.0.4'], ['fd7a:115c:a1e0::3'], **how), 'agents_there')

    def test_a_new_device_comes_with_the_computers_that_bld_cannot_compare_it_with(self):
        os.makedirs(setup._in_home('computers'))
        changes.write(setup._in_home('computers/garden.json'), '{}')
        for there, devices, words in (('192.168.0.7', ['100.64.0.4'], True), ('shed', ['100.64.0.4'], False), ('192.168.0.7', [], False), ('192.168.0.7', ['100.64.0.9'], False)):
            with unittest.mock.patch.object(computers, 'address', return_value=there), unittest.mock.patch.object(check, 'tailscale', return_value=NAMED) as asked:
                said = ' '.join(setup._unseen({'devices': devices}, {'devices': ['100.64.0.9']}))
            self.assertEqual(asked.called, devices == ['100.64.0.4'])
            self.assertEqual('devices garden? bld cannot tell. If so, answer no and leave it out' in said, words)
        for name in 'attic', 'shed':
            changes.write(setup._in_home(f'computers/{name}.json'), '{}')
        with unittest.mock.patch.object(computers, 'address', return_value='192.168.0.7'), unittest.mock.patch.object(check, 'tailscale', return_value=NAMED), \
                unittest.mock.patch.object(setup, 'checked', return_value={'devices': ['100.64.0.4'], 'projects': []}), \
                unittest.mock.patch.multiple(setup, prepare=lambda *_: types.SimpleNamespace(inside=[], answers={'projects': []}, unseen=setup._unseen({'devices': ['100.64.0.4']}, {})), _open_computer=lambda: None), \
                unittest.mock.patch.object(setup.TerminalWay, '_given'), unittest.mock.patch.object(setup, '_agreed', return_value=False) as asked:
            way = setup.TerminalWay()
            self.assertFalse(way.agree(way.ask(types.SimpleNamespace(old={}, log={}))[1]))
        self.assertIn('\n\nIs one of these devices attic, garden or shed? bld cannot tell.\n', asked.call_args[0][2])

    def test_under_the_lock_a_new_device_or_computer_is_compared_once_more(self):
        phone_, shed = {'devices': ['100.64.0.4']}, {'devices': [], 'fleet': [{'id': '100.64.0.3', 'ssh': 'shed'}]}

        def tried(answers, old, others=(), status=NAMED):
            with unittest.mock.patch.object(check, 'tailscale', return_value=status), unittest.mock.patch.object(computers, 'address', return_value='phone'):
                try:
                    return setup._still_so(answers, {'devices': [], **old}, list(others), [])
                except store.Refused as error:
                    return error.code
        self.assertEqual([tried(phone_, {}), tried(shed, {}), tried(phone_, {}, status={}), tried(phone_, {}, ['garden'])], [None, None, 'no_tailscale', 'changed'])
        os.makedirs(setup._in_home('computers'))
        changes.write(setup._in_home('computers/garden.json'), '{}')
        self.assertEqual([tried(phone_, {}), tried(shed, {}), tried(phone_, {}, ['garden']), tried({'devices': []}, phone_, status={})], ['changed', 'changed', 'agents_there', None])

    def test_a_notice_that_changed_since_the_yes_is_shown_or_stops_the_run(self):
        given, gone = {'devices': ['100.64.0.4'], 'projects': []}, {**NAMED, 'Peer': {'phone': PEERS['phone']}}
        os.makedirs(setup._in_home('computers'))
        changes.write(setup._in_home('computers/shed.json'), '{}')

        def journal():  # Another command finishes at the first yes, and a computer comes in.
            changes.remember({**changes.journal(), 'number': 7, 'made': ['setup.json', 'computers']})
            changes.write(setup._in_home('computers/garden.json'), '{}')
        with unittest.mock.patch.object(computers, 'address', side_effect=lambda name: {'shed': '100.64.0.3'}.get(name, '192.168.0.7')), unittest.mock.patch.object(check, 'tailscale') as status, \
                unittest.mock.patch.multiple(setup, checked=lambda *_: given, _open_computer=lambda: '', _may_end_lanes=lambda *_: True, _carry_out=unittest.mock.DEFAULT, _agreed=unittest.mock.DEFAULT,
                                             prepare=lambda answers, log, old: setup.Prepared(answers=answers, log=log, notes=[], same=False, inside=[], others=setup._others(), unseen=setup._unseen(answers, old))) as fake, \
                unittest.mock.patch.object(setup.TerminalWay, '_given'), unittest.mock.patch.object(setup.phone, '_prove_owner'), contextlib.redirect_stdout(io.StringIO()):
            for now, ends in (lambda: setattr(status, 'return_value', gone), 'changed'), (journal, 'written'):  # Tailscale lists the computer no more: bld cannot tell now.
                status.return_value, yes = NAMED, iter([now])
                fake['_agreed'].side_effect = lambda *_: next(yes, lambda: None)() or True
                with self.assertRaisesRegex(store.Refused, 'changed meanwhile') if ends == 'changed' else contextlib.nullcontext():
                    setup._set_up(setup.TerminalWay(), setup.Finder({}, changes.journal()))
                self.assertEqual(fake['_carry_out'].called, ends == 'written')
        self.assertEqual(['Is one of these devices garden?' in one[0][2] for one in fake['_agreed'].call_args_list], [False, False, True])

    def test_setup_writes_over_damaged_settings_of_the_window_and_keeps_them(self):
        window, answers = setup._in_home('project/.ultimate/settings.json'), {'devices': ['100.64.0.4'], 'port': 1, 'https': 2, 'owner': 'you@example.com', 'projects': []}
        for name in 'project/.ultimate', 'project/.git':
            os.makedirs(setup._in_home(name))
        kept = []
        for text in '{"cockpit": {"dev', '', '[]', '{"cockpit": "x"}', '{"cockpit": ["x"]}', '{"cockpit": null}', '{"name": {"a": 1}}', '{"extensions": {"enable": [1]}}', '{"name": "mine"}':
            changes.write(window, text)
            os.chmod(window, 0 if text == '[]' else 0o600)
            if text != '{"name": "mine"}':
                self.assertRaisesRegex(store.Refused, 'Repair them with: bld setup', setup._window_settings, answers)
                kept.append(text)
            path, new, _ = setup._window_settings(answers, True)
            setup._keep_damaged(path, answers)
            self.assertTrue(os.path.lexists(window))  # Never away: the window lets others in then.
            setup._install_project(path, new)
            self.assertEqual((setup.window_devices(), os.stat(window).st_mode & 0o777), (['100.64.0.4'], 0o600))
        self.assertEqual([open(f'{window}.damaged{end}').read() for end in ('', *(f'-{one}' for one in range(2, 9)))], kept)
        self.assertEqual((changes.read_json(window)['name'], os.path.exists(window + '.damaged-9')), ('mine', False))
        os.unlink(window), os.mkdir(window)
        with self.assertRaisesRegex(store.Refused, 'bld service stop && mkdir .*settings.json.damaged-9 && mv .*settings.json .*settings.json.damaged-9 && bld setup') as found:
            setup._window_settings(answers, True)
        aside = re.search('mkdir .* && mv .*(?= && bld setup)', str(found.exception)).group()
        for text, code in ('mine', 0), ('new', 1):  # Pasted twice, what was put aside first stays.
            shutil.rmtree(window, ignore_errors=True)
            changes.write(window, text)
            self.assertEqual(subprocess.run(aside, shell=True, stderr=subprocess.DEVNULL).returncode, code)
        self.assertEqual((open(window + '.damaged-9/settings.json').read(), open(window).read()), ('mine', 'new'))

    def test_check_names_a_device_that_runs_agents_and_how_to_take_it_off(self):
        window, setup_ = setup._in_home('project/.ultimate/settings.json'), {'devices': ['100.64.0.1'], 'port': 1, 'https': 2, 'fleet': [{'id': '100.64.0.4', 'ssh': 'phone'}]}
        for name in 'computers', 'project/.ultimate':
            os.makedirs(setup._in_home(name))
        changes.write(setup._in_home('computers/garden.json'), '{}')

        def said(status, *devices, there='shed'):
            changes.write(window, json.dumps({'cockpit': {'devices': devices}}))
            with unittest.mock.patch.object(check, 'tailscale', return_value=status), unittest.mock.patch.object(computers, 'address', lambda name: there if name == 'garden' else name):
                found = check.devices(setup_)  # What setup saved does not count: the window goes by its own file.
            self.assertTrue(all(one['fix'].startswith('bld setup, and leave that device out') for one in found if one['state'] == 'broken'))
            return [one['text'].split(', and it is')[0] if one['state'] == 'broken' else one['state'] for one in found]
        self.assertEqual(said(NAMED, '100.64.0.9', 'FD7A:115C:A1E0:0:0:0:0:1'), ['fd7a:115c:a1e0::1 is this computer'])
        self.assertEqual(said(NAMED, 'fd7a:115c:a1e0::3', '100.64.0.4', '::1'), ['::1 is this computer', 'fd7a:115c:a1e0::3 is garden', '100.64.0.4 is phone'])
        self.assertEqual([said(NAMED, '100.64.0.9'), said(NAMED, '100.64.0.9', there=None), said({})], [[], ['off'], []])
        for status in UNNAMED:
            self.assertEqual([said(status, '100.64.0.9'), said(status, '100.64.0.4', there=None)], [['off'], ['100.64.0.4 is phone', 'off']])
        with unittest.mock.patch.multiple(check, tools=lambda _: [(check.found('Node', 'working', ''), True)], homebrew=lambda _: None, computer=list, private_address=lambda _: check.found('x', 'off', ''),
                                          _looked=lambda looks: [part for part, _ in looks]), unittest.mock.patch.object(check.lanes, 'other_bld', return_value=None):
            self.assertIn('devices', check.everything(setup_, {}, None))
        for text in '{', '{"cockpit": {}}', '{"cockpit": {"devices": "100.64.0.4"}}', '{"cockpit": {"devices": [1]}}':
            changes.write(window, text)
            with self.assertRaisesRegex(store.Refused, 'Repair them with: bld setup'):
                check.devices(setup_)
        os.unlink(window)
        self.assertEqual([one['state'] for one in check.devices(setup_)], ['broken'])  # Setup writes the file again.

    def test_settings_of_the_window_that_are_gone_end_check_with_1_and_setup_brings_them_back(self):
        answers = {'projects': [], 'agents': [], 'devices': ['100.64.0.9'], 'owner': 'you@example.com', 'port': 1, 'https': 2, 'allow': False, 'skills': False, 'ultimate': [], 'commit': 'a' * 40}
        window, nothing = setup._in_home('project/.ultimate/settings.json'), unittest.mock.DEFAULT
        for name in 'project/.ultimate', 'window':
            os.makedirs(setup._in_home(name), 0o700)
        changes.write(window, setup._window_settings(answers, True)[1])
        setup._write_answers(answers)
        changes.remember({**changes.journal(), 'made': ['project', 'settings.json', 'setup.json', 'window']})
        before, ends = changes.read_json(window), []
        way = types.SimpleNamespace(asks_again=False, trouble=print, ask=lambda finder: (answers, setup.prepare(answers, finder.log, finder.old)), agree=lambda *_, **__: True, job=lambda *_: None)
        with unittest.mock.patch.object(check, 'tailscale', return_value=NAMED), unittest.mock.patch.object(check, 'everything', lambda saved, *_: check.devices(saved)), \
                unittest.mock.patch.multiple(setup, _only_owner=nothing, _install_program=nothing, _fetch=nothing, _install_home=nothing, _finish=nothing, _end_lanes=nothing, _release=lambda: ('/window', 'a' * 40),
                                             _plan=lambda *_: ([], []), _skill_links=lambda *_: ([], []), _home_links=lambda *_: {}, _home_differs=lambda *_: False, _new_logins=lambda: False, _second_look=lambda made, _: (made, False)), \
                unittest.mock.patch.multiple(services, lingers=lambda: True, start=nothing, wait=nothing, insist=nothing), contextlib.redirect_stdout(io.StringIO()):
            ends.append(setup.command_check([]))
            os.unlink(window)
            ends += [setup.command_check([]), setup._set_up(way, setup.Finder(answers)), setup.command_check([])]
        self.assertEqual((ends, changes.read_json(window)), ([0, 1, 0, 0], before))

    def test_check_ends_with_1_when_the_list_of_devices_could_not_be_checked(self):
        os.makedirs(setup._in_home('project/.ultimate'))
        changes.write(setup._in_home('project/.ultimate/settings.json'), json.dumps({'cockpit': {'devices': ['100.64.0.9']}}))
        os.makedirs(setup._in_home('computers'))
        changes.write(setup._in_home('computers/garden.json'), '{}')
        ends = []
        for status, there in (NAMED, 'shed'), ({'BackendState': 'Running'}, 'shed'), (NAMED, None):  # The last: ssh does not say where garden is.
            with unittest.mock.patch.object(check, 'tailscale', return_value=status), unittest.mock.patch.object(check, 'everything', lambda *_: check.devices({})), \
                    unittest.mock.patch.object(computers, 'address', return_value=there), contextlib.redirect_stdout(io.StringIO()):
                ends.append((setup.command_check([]), setup.missing({}, {})))
        self.assertEqual(ends, [(0, []), (1, []), (1, [])])  # Setup does not count it as missing: it could do nothing about it.

    def test_when_ssh_does_not_say_where_a_computer_is_no_device_is_taken(self):
        os.makedirs(setup._in_home('computers'))
        os.mkdir(self.folder.name + '/bin')
        status, run, seen = {'Self': {'TailscaleIPs': ['100.64.0.1']}, 'Peer': {'a': {'DNSName': 'shed.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.3']}}}, computers.subprocess.run, []

        def tried(devices):
            try:
                return setup._fleet({}, {}, devices, status)
            except store.Refused as error:
                return 'ssh -G garden' in str(error)
        with unittest.mock.patch.dict(os.environ, PATH=self.folder.name + '/bin:/usr/bin:/bin'), \
                unittest.mock.patch.object(computers.subprocess, 'run', lambda *given, **more: run(*given, **{**more, 'timeout': 0.5})):
            for text in ('exit 255', 'exec sleep 3', 'echo user you', 'echo hostname', 'echo hostname shed; exit 1', None):
                if text:
                    changes.write(self.folder.name + '/bin/ssh', f'#!/bin/sh\n{text}\n')
                    os.chmod(self.folder.name + '/bin/ssh', 0o700)
                else:
                    os.environ['PATH'] = self.folder.name  # No ssh at all.
                changes.write(setup._in_home('computers/garden.json'), '{}')
                seen.append((tried(['100.64.0.3']), tried([])))
                os.unlink(setup._in_home('computers/garden.json'))
                self.assertEqual(tried(['100.64.0.3']), [])  # Nobody was added, so ssh is not asked.
        self.assertEqual(seen, [(True, [])] * 6)

    def test_a_second_try_of_a_join_still_says_what_may_arrive_and_a_first_one_does_not(self):
        far, said = unittest.mock.Mock(state=lambda: None, expect=unittest.mock.Mock(side_effect=store.Refused('storage', 'The disk is full.'))), []
        prepared = setup.Prepared(plan=[], dropped=[], inside=[], log=changes.journal(), linger=False)
        with unittest.mock.patch.dict(sys.modules, {'bldlib.far': far}), unittest.mock.patch.object(sys.modules['bldlib'], 'far', far, create=True):
            for now in (None, {'main': 'garden-main', 'joined': False}):
                with self.assertRaises(store.Refused) as found:
                    setup._let_in('garden-main', '7KQM-2RXP-9TFW-H4CD', now, 0, {}, prepared, {'port': 4770})
                said.append(setup.FROM_EARLIER in str(found.exception))
                with store.notebook():
                    pass
        self.assertEqual(said, [False, True])

    def test_a_computer_whose_lanes_the_window_shows_is_never_a_device_that_opens_it(self):
        os.makedirs(setup._in_home('computers'))
        changes.write(setup._in_home('computers/garden.json'), '{}')
        peers = [{'UserID': 1, 'DNSName': f'{name}.tail1.ts.net.', 'HostName': 'localhost', 'OS': 'linux', 'TailscaleIPs': [f'100.64.0.{number}']} for number, name in enumerate(('garden', 'shed', 'phone'), 2)]
        status = {'Self': {'UserID': 1, 'TailscaleIPs': ['100.64.0.1']}, 'Peer': dict(enumerate(peers))}

        def refused(there, device):
            with unittest.mock.patch.object(computers, 'address', return_value=there):
                try:
                    setup._fleet({}, {}, [device], status)
                except store.Refused as error:
                    return error.code
        self.assertEqual([refused(there, '100.64.0.3') for there in ('shed', 'shed.tail1.ts.net', '100.64.0.3')], ['agents_there'] * 3)
        self.assertEqual([refused('192.168.0.7', '100.64.0.2'), refused('shed', '100.64.0.4'), refused('localhost', '100.64.0.4')], ['agents_there', None, None])

    def test_leave_leaves_nothing_of_the_main_computer(self):
        home = setup._in_home()
        far = unittest.mock.Mock(state=lambda: {'main': 'studio-mac'}, forget=lambda: [changes.clear(os.path.join(home, name)) for name in ('main.json', 'seals')])
        os.mkdir(home + '/seals')
        changes.write(home + '/main.json', '{}')
        with unittest.mock.patch.dict(sys.modules, {'bldlib.far': far}), unittest.mock.patch.object(sys.modules['bldlib'], 'far', far, create=True), \
                unittest.mock.patch.object(setup, '_only_owner'), contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(setup.command_leave([]), 0)
        self.assertEqual(os.listdir(home), [])
        self.assertIn('Lost studio-mac? Run `bld leave` here', said.getvalue())

    def test_undo_without_notes_names_lingering_when_it_is_on_and_with_notes_says_what_it_said(self):
        home, base, off = setup._in_home(), os.path.realpath(self.folder.name), 'witch it off with: sudo loginctl disable-linger '
        said, asked = {'on': (0, 'yes\n'), 'off': (0, 'no\n'), 'not to be read': (127, '')}, []

        def run(*command, **more):
            asked.append(command)
            code, text = said[now] if command[:2] == ('loginctl', 'show-user') else (1, '')
            return subprocess.CompletedProcess(command, code, text, '')
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), unittest.mock.patch.object(setup, '_only_owner'), \
                unittest.mock.patch.multiple(services, run=run, main_process=lambda: 0, lingers=self.lingers), unittest.mock.patch.object(lanes, 'inside', return_value=False), unittest.mock.patch.object(setup, '_yes', return_value=True):
            os.mkdir(home + '/program')
            for mac, now, named in (False, 'on', True), (False, 'off', False), (False, 'not to be read', False), (True, 'on', False):
                with unittest.mock.patch.object(services, 'MAC', mac), self.assertRaises(store.Refused) as refused:
                    setup.command_undo([])
                text = str(refused.exception)
                self.assertEqual((text.count('lingering is on. If you did not switch that on yourself, s' + off), 'inger' in text), (int(named), named), (mac, now))
            self.assertFalse([one for one in asked if 'disable-linger' in one])  # It only prints.
            changes.remember({**changes.journal(), 'made': ['program', 'setup.json'], 'linger': True})
            with unittest.mock.patch.object(services, 'MAC', False), contextlib.redirect_stdout(io.StringIO()) as out:
                now = 'on'
                self.assertEqual(setup.command_undo([]), 0)
        self.assertIn('\nLingering is still on. S' + off, out.getvalue())
        self.assertNotIn('Your lanes run on after you log out', out.getvalue())
        self.assertIn(('loginctl', 'disable-linger'), asked)

    def test_undo_without_notes_names_the_projects_it_knows_and_only_the_windows_own_folder(self):
        home, base = setup._in_home(), os.path.realpath(self.folder.name)
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), unittest.mock.patch.object(setup, '_only_owner'):
            window, other = setup._window_data(), base + '/.ultimate/projects/garden-12345678'
            for folder in home + '/program', window, other:
                os.makedirs(folder)
            changes.write(other + '/project.json', json.dumps({'root': base + '/garden'}))  # The owner's own project in Ultimate.

            def said(settings, root=home + '/project'):
                changes.write(home + '/settings.json', settings) if settings is not None else os.unlink(home + '/settings.json')
                changes.write(window + '/project.json', json.dumps({'root': root}))
                with self.assertRaises(store.Refused) as refused:
                    setup.command_undo([])
                self.assertNotIn(other, str(refused.exception))
                return str(refused.exception)
            projects = [{'folder': base + '/my garden', 'port': 4781}, {'folder': base + '/a\u202eb', 'port': 4782}, {'folder': base + '/library', 'port': None}]
            known, unknown = f', like the port in {base}/my garden/.ultimate/settings.json, {base}/a', ', like the port in the .ultimate/settings.json of a project, and cannot tell which.'
            text = said(json.dumps({'projects': projects}))
            self.assertIn(known, text)
            self.assertFalse('\u202e' in text or '/library' in text or unknown in text, text)
            for damaged in '{', '[]', '{"projects": 5}', '{"projects": [{"port": 1}]}', None:
                self.assertIn(unknown, said(damaged))
            changes.write(home + '/settings.json', '{}')
            self.assertNotIn('like the port', said('{"only_joined": true}'))
            own = f"\n{window} holds the window's own chats and records, also what you wrote in the window. Deleting it cannot be undone."
            self.assertIn(own, said('{}'))
            self.assertNotIn(window, said('{}', root=base + '/garden'))  # It does not say that it is the window's.
            os.rename(window, base + '/moved'), os.symlink(base + '/moved', window)
            self.assertNotIn(window, said('{}'))

    def test_undo_without_notes_names_each_private_address_under_an_old_name(self):
        home, base = setup._in_home(), os.path.realpath(self.folder.name)
        web = lambda *names, port=4781: {f'{name}.net.ts.net:443': {'Handlers': {'/': {'Proxy': f'http://127.0.0.1:{port}'}}} for name in names}
        serve, status, asked = {}, {'Self': {'DNSName': 'new.net.ts.net.'}}, []

        def tailscale(*words):
            asked.append(words)
            return serve if words[0] == 'serve' else status
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), unittest.mock.patch.object(setup, '_only_owner'), \
                unittest.mock.patch.object(check, 'tailscale', tailscale), unittest.mock.patch.object(services, 'served', lambda limit: serve):
            os.mkdir(home + '/program')
            for settings, serve, named in (
                    ('{"port": 4781}', {'Web': {**web('new', 'old', 'older'), **web('garden', port=9)}}, 'old.net.ts.net:443, older.net.ts.net:443'),
                    ('{"port": 4781}', {'Web': web('new')}, ''), ('{"port": 4781}', {}, '')):
                changes.write(home + '/settings.json', settings)
                with self.assertRaises(store.Refused) as refused:
                    setup.command_undo([])
                text = str(refused.exception)
                self.assertEqual((f'\nThe private address {named} stands under an old name of this computer. ' in text, 'private address' in text), (bool(named), bool(named)), text)
                if named:
                    self.assertTrue('garden.net.ts.net:443/ (to ' in text and text.endswith(f'Run: {check.typed("serve reset")}'), text)
            asked.clear()
            changes.write(home + '/settings.json', '{"port": 4781}')
            serve = None  # Tailscale does not answer: no second question.
            with self.assertRaises(store.Refused):
                setup.command_undo([])
            self.assertEqual(asked, [])
            serve = {'Web': web('old', 'older')}
            changes.remember({**changes.journal(), 'made': ['program', 'settings.json', 'setup.json']})
            with unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.object(services, 'main_process', return_value=0), unittest.mock.patch.object(services, 'end'), unittest.mock.patch.object(lanes, 'inside', return_value=False), \
                    unittest.mock.patch.object(setup, '_yes', return_value=True), contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(setup.command_undo([]), 0)
            self.assertIn('\nThe private address old.net.ts.net:443, older.net.ts.net:443 stands under an old name', said.getvalue())

    def test_undo_without_notes_takes_the_private_address_away_first_or_says_that_it_cannot_see_it(self):
        home, base, web = setup._in_home(), os.path.realpath(self.folder.name), lambda name, port: {f'{name}.net:8450': {'Handlers': {'/': {'Proxy': f'http://127.0.0.1:{port}'}}}}
        new, old, own = web('new', 4781), web('old', 4781), {'new.net:9': web('new', 9)['new.net:8450']}
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), unittest.mock.patch.object(setup, '_only_owner'):
            window, known = setup._window_data(), '{"port": 4781}'
            os.makedirs(home + '/program'), os.makedirs(window)
            changes.write(window + '/project.json', json.dumps({'root': '/a\0b'}))  # No path at all: it is not the window's, and no traceback.
            for what, mac, settings, served, first, reset, look in (
                    ('there', False, known, {**new, **own}, True, False, ''), ("the lock's port", False, known, web('new', 4790), True, False, ''), ('old', False, known, old, False, True, ''), ('both', False, known, {**new, **old}, True, True, ''),
                    ("the owner's own", False, known, own, False, False, ''), ('nothing', False, known, {}, False, False, ''), ('nothing, no port', False, None, {}, False, False, ''),
                    ('silent', False, known, None, False, False, '127.0.0.1:4781'), ('damaged answer', False, known, 'no', False, False, '127.0.0.1:4781'),
                    ('damaged settings', False, '{', new, False, False, "the window's port"), ('no settings', False, None, new, False, False, "the window's port"),
                    ('odd port', False, '{"port": [1]}', None, False, False, "the window's port"), ('not installed', False, known, 'none', False, False, ''),
                    ('only joined', False, '{"only_joined": true}', None, False, False, ''), ('Mac', True, known, new, False, False, ''), ('Mac, silent', True, known, None, False, False, '')):
                changes.write(home + '/settings.json', settings) if settings else os.path.exists(home + '/settings.json') and os.unlink(home + '/settings.json')
                answer = subprocess.CompletedProcess([], int(served is None), served if served == 'no' else json.dumps({'Web': served} if served else {}), '')
                tailscale = lambda *words: {'Self': {'DNSName': 'new.net.'}} if words[0] == 'status' else {'Web': served}
                with unittest.mock.patch.multiple(services, MAC=mac, served=self.served, run=lambda *_, **__: answer, program=lambda name: None if served == 'none' else name,
                                                  lock=lambda: (4790, 1) if what == "the lock's port" else (None, 0)), \
                        unittest.mock.patch.multiple(check, tailscale=tailscale, TAILSCALE_APP='/none'), self.assertRaises(store.Refused) as refused:
                    setup.command_undo([])
                text = str(refused.exception)
                stop = f'other:\n  {check.typed("serve --https=8450 --set-path=/ off")}\n  {setup._program()} service stop\n'
                self.assertEqual((stop in text, text.count('0 --set-path=/ off\n'), 'serve reset' in text, 'If an address there leads to ' + look in text, text.count('may still lead to the window')),
                                 (first, int(first), reset, bool(look), int(bool(look))), (what, text))
                self.assertFalse(window in text or 'https=9 ' in text or look and text.index('may still lead') > text.index('Close your lanes'), (what, text))

    def test_undo_does_not_say_that_all_is_as_before_when_it_cannot_see_the_private_address(self):
        home, web = setup._in_home(), {'Web': {'new.net:8450': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4781'}}}}}
        look = 'A private address may still lead to the window. Look with: ' + check.typed('serve status') + '\nIf an address there leads to '
        for what, mac, settings, served, words in (('there', False, True, web, 'To take the private address away, run: ' + check.typed('serve --https=8450 --set-path=/ off')), ('nothing', False, True, {}, ''),
                                                   ("the lock's port", False, True, json.loads(json.dumps(web).replace('4781', '4790')), 'To take the private address away, run: ' + check.typed('serve --https=8450 --set-path=/ off')),
                                                   ('silent', False, True, None, look + '127.0.0.1:4781,'), ('no settings', False, False, web, look + "the window's port,"),
                                                   ('no settings, nothing', False, False, {}, ''), ('not installed', False, True, 'none', ''), ('Mac', True, True, None, look + '127.0.0.1:4781,')):
            os.makedirs(home, 0o700, exist_ok=True)
            changes.remember({**changes.journal(), 'made': ['settings.json', 'setup.json']})
            settings and changes.write(home + '/settings.json', '{"port": 4781}')
            answer = subprocess.CompletedProcess([], int(served is None), json.dumps(served), '')
            locks = [(4790, 1)] if what == "the lock's port" else []  # The window takes its lock along when it stops.
            with unittest.mock.patch.multiple(services, MAC=mac, served=self.served, run=lambda *_, **__: answer, program=lambda name: None if served == 'none' or name != 'tailscale' else name,
                                              lock=lambda: (locks or [(None, 0)])[0], end=lambda *_: locks.clear(), main_process=lambda: 0), \
                    unittest.mock.patch.multiple(check, tailscale=lambda *words: {'Self': {'DNSName': 'new.net.'}} if words[0] == 'status' else served if isinstance(served, dict) else {}, TAILSCALE_APP='/none'), \
                    unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _yes=lambda *_: True), unittest.mock.patch.object(lanes, 'inside', return_value=False), \
                    contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(setup.command_undo([]), 0)
            text = said.getvalue()
            self.assertEqual((words in text, 'private address' in text, 'Everything is as it was before bld.' in text), (True, bool(words), settings and not words), (what, text))

    def test_a_device_that_is_off_the_windows_list_does_not_come_back_by_an_undo_that_broke_off_or_a_setup_that_stood_open(self):
        lost, phone_, home = '100.64.0.9', '100.64.0.4', setup._in_home()
        os.makedirs(home + '/project/.ultimate', 0o700)
        window, broke, clear = home + '/project/.ultimate/settings.json', OSError(13, 'Permission denied', home + '/user'), changes.clear

        def begin(listed):
            os.makedirs(os.path.dirname(window), exist_ok=True), os.makedirs(home + '/user', exist_ok=True)
            changes.write(window, json.dumps({'cockpit': {'devices': listed}})), changes.write(home + '/settings.json', json.dumps({'port': 4781, 'devices': [lost, phone_]}))
            changes.remember({**changes.journal(), 'made': ['project', 'settings.json', 'setup.json', 'user']})
        begin([phone_])
        with unittest.mock.patch.multiple(services, end=lambda *_: None, main_process=lambda: 0, forget=lambda: None), unittest.mock.patch.object(check, 'tailscale', return_value={}), \
                unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _yes=lambda *_: True), unittest.mock.patch.object(lanes, 'inside', return_value=False), \
                unittest.mock.patch.object(changes, 'clear', lambda path: clear(path) if path != home + '/user' else (_ for _ in ()).throw(broke)), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(setup.command_undo([]), 1)
        self.assertEqual((os.path.exists(window), setup._answers()['devices']), (True, [phone_]))
        both = [lost, phone_]
        for listed, chosen, now, ends in ((both, both, [phone_], 'changed'), (both, both, both, 'written'), (both, [phone_], both, 'written'), (both, both, None, 'changed'), ([phone_], both, [phone_], 'written'),
                                          ([phone_], [phone_], both, 'changed'), ([], both, [], 'written')):
            begin(listed)
            finder, answers = setup.Finder(setup._answers(), changes.journal()), {**setup._answers(), 'devices': chosen}
            made = setup.Prepared(answers=answers, log=changes.journal(), notes=[], same=False, others=setup._others(), unseen=setup._unseen(answers, finder.old))

            def agree(_):  # Another command, while this one waits for its yes.
                changes.write(window, json.dumps({'cockpit': {'devices': now}})) if now is not None else os.unlink(window)
                return True
            way = types.SimpleNamespace(asks_again=False, trouble=lambda _: None, ask=lambda _: (answers, made), agree=agree)
            with unittest.mock.patch.multiple(setup, _carry_out=unittest.mock.DEFAULT, _still_so=lambda *_: None) as fake, unittest.mock.patch.object(check, 'tailscale', return_value=NAMED), \
                    self.assertRaisesRegex(store.Refused, 'changed meanwhile') if ends == 'changed' else contextlib.nullcontext():
                setup._set_up(way, finder)
            self.assertEqual(fake['_carry_out'].called, ends == 'written', (listed, chosen, now))

    def test_without_a_readable_list_of_the_window_no_saved_device_is_chosen_beforehand(self):
        from bldlib import page
        lost, phone_, home, says = '100.64.0.9', '100.64.0.4', setup._in_home(), 'bld cannot read which devices may open the window, so none is chosen now. Choose each one that may open it.'
        saved = {'port': 4781, 'devices': [lost, phone_], 'projects': [], 'agents': ['claude'], 'allow': True, 'skills': True, 'owner': 'you@example.com'}
        os.makedirs(home + '/project/.ultimate', 0o700)
        window, good = home + '/project/.ultimate/settings.json', json.dumps({'cockpit': {'devices': [phone_]}})

        def suggested(kind, asked):
            """(the devices that are chosen beforehand, the reason, the devices that can be chosen)"""
            finder, way, said = setup.Finder(setup._answers(), {}), kind(), io.StringIO()
            with contextlib.redirect_stdout(said), unittest.mock.patch.object(check, 'tailscale', return_value=NAMED), unittest.mock.patch.object(setup.Finder, 'agents', lambda _: []), unittest.mock.patch.multiple(setup, _ask_folders=lambda _: [], _yes=lambda *_: True, _running_ports=dict, _window_port=lambda _: 4781,
                    missing=lambda *_: [], _ask=lambda text, given, _: asked.append((text, given)) or []), unittest.mock.patch.multiple(page.PageWay, _listen=lambda _: None, _open=lambda _: None,
                    _look=lambda way: way._show(devices=way.finder.devices(), tailscale={'is': 'signin'}), _plan=lambda way, answers, screen, error: way._show(answers=answers, error=error), _next=unittest.mock.Mock(side_effect=InterruptedError)):
                if kind is setup.TerminalWay:
                    way._given(finder)
                    return next(given for text, given in asked if 'numbers or Tailscale' in text), says if says in said.getvalue() else None, None
                with self.assertRaises(InterruptedError):
                    way.ask(finder)
            self.assertEqual(way.state['unread'], bool(way.state['error']))  # By this the page's heading says it too.
            return ', '.join(way.state['answers']['devices']) or '-', (way.state['error'] or {}).get('text'), {one['id'] for one in way.state['devices']}
        for text, answers, chosen in ((good, saved, phone_), *((bad, saved, '-') for bad in (None, '', '{ broken', '{}', '{"cockpit": {}}')), (None, {}, '-')):
            changes.write(window, text) if text is not None else os.path.exists(window) and os.unlink(window)
            changes.write(home + '/settings.json', json.dumps(answers)) if answers else os.unlink(home + '/settings.json')
            why = says if answers and text != good else None
            for kind in (setup.TerminalWay, page.PageWay):
                got = suggested(kind, [])
                self.assertEqual(got[:2], (chosen, why), (kind, text))
                self.assertTrue(got[2] is None or not answers or {lost, phone_} <= got[2], got)  # Each can be chosen again.
            with unittest.mock.patch.object(check, 'tailscale', return_value=NAMED):
                self.assertEqual('no device may open bld' in str(setup._choices({**saved, 'devices': []}, 0)), bool(why), text)
            for devices in [], [phone_]:
                plan = types.SimpleNamespace(answers={**saved, 'devices': devices}, inside=[], unseen=[])
                with unittest.mock.patch.multiple(setup, _agreed=unittest.mock.DEFAULT, _open_computer=lambda: '') as asked, contextlib.redirect_stdout(io.StringIO()):
                    asked['_agreed'].return_value = False
                    setup.TerminalWay().agree(plan)
                self.assertEqual('\n\nNo device may open bld.\n' in asked['_agreed'].call_args[0][2], bool(why) and not devices, text)

    def test_a_list_of_devices_that_changed_by_hand_during_the_download_stays_and_stops_setup(self):
        import itertools
        from bldlib import page
        lost, phone_, other, home = '100.64.0.9', '100.64.0.4', '100.64.0.7', setup._in_home()
        window, both, same = home + '/project/.ultimate/settings.json', [lost, phone_], object()
        os.makedirs(home + '/project/.ultimate', 0o700), os.mkdir(home + '/project/.git')
        for kind, (chosen, by_hand, left) in itertools.product((setup.TerminalWay, page.PageWay), (
                (both, same, both), ([phone_], same, [phone_]), (both, [phone_], [phone_]), (both, [*both, other], [*both, other]), ([phone_], [phone_, other], [phone_, other]), (both, 'damaged', 'damaged'), (both, None, None))):
            changes.write(window, json.dumps({'cockpit': {'devices': both}})), changes.write(home + '/settings.json', json.dumps({'port': 4781, 'devices': both}))
            changes.clear(changes._journal_path()), changes.remember({**changes.journal(), 'made': ['project', 'settings.json', 'setup.json']})
            finder, way = setup.Finder(setup._answers(), changes.journal()), kind()
            finder.chosen, answers = chosen, {**setup._answers(), 'devices': chosen, 'commit': 'c', 'agents': [], 'owner': 'ann', 'projects': [], 'https': 443}
            made = setup.Prepared(answers=answers, log=changes.journal(), notes=[], same=False, others=[], unseen=[], source='', plan=[], dropped=[], window=(window, json.dumps({'cockpit': {'devices': chosen}}), ''))

            def fetch(*_):
                if by_hand is None:
                    os.unlink(window)
                elif by_hand is not same:
                    changes.write(window, by_hand if by_hand == 'damaged' else json.dumps({'cockpit': {'devices': by_hand}}))
            with unittest.mock.patch.multiple(setup, _fetch=fetch, _second_look=lambda *_: (made, False), _still_so=lambda *_: None, _install_program=lambda: None, _new_logins=lambda: False,
                                              _install_home=unittest.mock.Mock(side_effect=InterruptedError('written'))), unittest.mock.patch.object(check, 'tailscale', return_value=NAMED), \
                    unittest.mock.patch.multiple(way, ask=lambda _: (answers, made), agree=lambda _: True), unittest.mock.patch.object(page.PageWay, '_wait'), contextlib.redirect_stdout(io.StringIO()), \
                    self.assertRaisesRegex(*(InterruptedError, 'written') if by_hand is same else (store.Refused, 'list of devices was changed while setup ran.* No file outside bld')):
                setup._set_up(way, finder)
            text = changes._bytes(window).decode() if os.path.exists(window) else None
            self.assertEqual(json.loads(text)['cockpit']['devices'] if text and text != 'damaged' else text, left, (kind, chosen))
            if kind is page.PageWay:
                self.assertEqual('was changed while setup ran' in str(way.state['trouble']), by_hand is not same, way.state['trouble'])

    def test_undo_names_the_address_also_after_a_stop_and_when_tailscale_answers_only_once(self):
        home, web, off = setup._in_home(), {'Web': {'new.net:8450': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4790'}}}}}, 'run: ' + check.typed('serve --https=8450 --set-path=/ off')
        look, owns = 'Look with: ' + check.typed('serve status'), 'new.net:443/ (to http://127.0.0.1:4781)'
        anew = {'Web': {'old.net:8450': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4770'}}}, 'new.net:443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:4781'}}}}}
        for what, mac, stops, answers, status, ended, words in (
                ('stopped', False, True, [web], True, '', off), ('answers once', False, False, [web, None], True, '', off), ('no names', False, False, [web], False, '', look),
                ("stopped, a new setup, the old port is the owner's", False, True, [anew], True, '', owns),
                ('Mac, second run', True, True, [None], True, '', look), ('Mac, said already', True, False, [None], True, 'The private address may be there', 'The private address may be there')):
            os.makedirs(home, 0o700, exist_ok=True)
            changes.remember({'paths': {}, 'folders': [], 'number': 0, 'made': ['settings.json', 'setup.json']})
            changes.write(home + '/settings.json', '{"port": 4781}')
            locks, left = [(4790, 1)], list(answers)

            def run(*command, **_):
                said = {'Self': {'DNSName': 'new.net.'}} if status else None
                if command[1:2] == ('serve',):
                    said = left.pop(0) if len(left) > 1 else left[0]
                return subprocess.CompletedProcess(command, int(said is None), json.dumps(said), '')

            def end(_, address, *__):
                locks.clear()  # The window takes its lock along.
                address += [ended] * bool(ended)
            with unittest.mock.patch.multiple(services, MAC=mac, served=self.served, run=run, main_process=lambda: 0, program=lambda name: name if name == 'tailscale' else None, end=end, lock=lambda: (locks or [(None, 0)])[0]), \
                    unittest.mock.patch.object(check, 'run', run), unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _yes=lambda *_: True), \
                    unittest.mock.patch.object(lanes, 'inside', return_value=False), contextlib.redirect_stdout(io.StringIO()):
                if stops:
                    with unittest.mock.patch.object(services, 'forget', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                        setup.command_undo([])
                if words == owns:
                    prepared = types.SimpleNamespace(log=changes.journal(), answers={'commit': 'c'})
                    with unittest.mock.patch.multiple(setup, _install_program=unittest.mock.Mock(side_effect=KeyboardInterrupt), _new_logins=lambda: False), self.assertRaises(KeyboardInterrupt):
                        setup._carry_out(None, prepared, {'port': 4781})  # Up to its notes.
                    changes.write(home + '/settings.json', '{"port": 4770}')
                with contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(setup.command_undo([]), 0)
            self.assertEqual((said.getvalue().count(words), said.getvalue().lower().count('private address'), 'Everything is as it was' in said.getvalue()), (1, 1, False), (what, said.getvalue()))

    def test_undo_without_notes_names_what_it_sees_and_never_says_that_all_is_as_before(self):
        home, base = setup._in_home(), os.path.realpath(self.folder.name)
        link, addon = base + '/.claude/skills/bld', base + '/.ultimate/extensions/bld'
        for folder in home + '/program/addons/ultimate', base + '/.claude/skills', addon + '/.git':
            os.makedirs(folder)
        for path in home + '/program/bld', home + '/program/addons/ultimate/server.ts', addon + '/server.ts', home + '/main.json':
            changes.write(path, '')
        os.symlink(home + '/program/plugins/claude', link)
        changes.write(base + '/.claude/settings.json', json.dumps({'permissions': {'allow': messages.ALLOW}}))
        entry = {'kind': 'folder', 'was': None, 'backup': None, 'after': changes.fingerprint(addon, 'folder')}
        with contextlib.redirect_stdout(io.StringIO()) as said:  # An undo with its notes leaves the owner's .git too.
            self.assertTrue(setup._stuck({'paths': {addon: entry}}))
        self.assertRegex(said.getvalue(), f'^Another computer may STILL be let in here. End that first, run: {home}/program/bld leave\nNothing was changed')

        def refused(notes, *words):
            changes.write(home + '/setup.json', notes)
            with self.assertRaises(store.Refused) as said:
                setup.command_undo([])
            self.assertEqual([one for one in words if one not in str(said.exception)], [], said.exception)
            self.assertTrue(os.path.islink(link) and os.path.exists(addon + '/.git'))
            return str(said.exception)
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), unittest.mock.patch.object(setup, '_only_owner'), \
                unittest.mock.patch.object(check, 'tailscale', return_value={}), unittest.mock.patch.object(setup, '_yes', side_effect=AssertionError('asked')), contextlib.redirect_stdout(io.StringIO()):
            refused('', 'not valid JSON. Correct it.')  # bld used to say here: put {} in an empty file. The next line does that.
            text = refused('{}', 'It changed nothing', f'first, run: {home}/program/bld leave', messages.ALLOW[0], f'\n  rm {link}\n  mv ', 'something of yours: ' + addon + '/.git', 'On every other computer whose lanes')
            self.assertFalse('rm -r' in text or 'service stop' in text or 'bld setup' in text, text)
            changes.write(home + '/settings.json', '{"port": 1}')
            os.mkdir(home + '/computers'), changes.write(home + '/computers/shed-box.json', '{}')
            self.assertNotIn('shed-box', text)
            refused('{"made": ["program"]}', 'Run on shed-box: bld check. Look at its line "main computer". If it names ', f'{home}/program/bld service stop\n', f'{home}/program/bld undo\n')
            for path in link, home + '/main.json', home + '/setup.json', home + '/settings.json':
                os.unlink(path)
            changes.clear(home + '/program'), changes.clear(home + '/computers'), changes.write(home + '/notebook.sqlite3', ''), changes.write(home + '/notebook.seen', '')
            self.assertEqual(setup.command_undo([]), 0)  # What an undo leaves is no bld.

    def test_undo_asks_about_each_noted_thing_that_is_not_there_and_only_names_a_project_that_is_gone(self):
        base, notes = os.path.realpath(self.folder.name) + '/seen', setup._in_home('setup.json')
        file, skill, shop = base + '/settings.json', base + '/skill', base + '/shop/.ultimate/settings.json'
        os.mkdir(base)
        changes.write(file, '{"theme": "dark"}')  # Newly made, while the disk with bld's part is away.
        entry = {'kind': 'json', 'was': 'x', 'after': 'y', 'value': [[['permissions', 'allow'], 'Bash(bld read)']]}
        log = {**changes.journal(), 'made': ['setup.json'], 'paths': {file: entry, skill: {'kind': 'link', 'was': None, 'after': 'link z'}, shop: entry}}
        self.assertEqual(setup._removed(log), ([file, skill], [shop]))
        os.symlink(base + '/off', base + '/addon')  # Its disk is away.
        self.assertEqual(setup._removed({'paths': {base + '/addon': {'kind': 'folder', 'was': None, 'after': 'y'}}})[0], [base + '/addon'])
        changes.remember(log)
        before = open(notes).read()
        with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(setup, '_insist_on_notes'), unittest.mock.patch.object(setup, '_stuck', return_value=False), \
                unittest.mock.patch.object(lanes, 'inside', return_value=False), unittest.mock.patch.object(setup, '_yes', return_value=False) as asked, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual((setup.command_undo([]), asked.call_count, open(notes).read()), (1, 1, before))
        self.assertIn('Did you remove these yourself? A disk that is away looks the same.', asked.call_args[0][0])
        os.chmod(base, 0), self.addCleanup(os.chmod, base, 0o700)
        self.assertRaisesRegex(store.Refused, 'chmod', setup._removed, log)

    def test_undo_with_an_empty_folder_asks_for_the_disk_first_and_never_says_to_delete_that_folder(self):
        with unittest.mock.patch.object(setup, '_traces', return_value=(['rm /a/skill'], '')), contextlib.redirect_stdout(io.StringIO()) as said:
            for yes in False, True:
                with unittest.mock.patch.object(setup, '_yes', return_value=yes) as asked, self.assertRaises(store.Refused) as refused:
                    setup._insist_on_notes(changes.journal())
                self.assertIn('Is that disk gone for good, or did you delete the folder yourself?', asked.call_args[0][0])
                self.assertEqual(('rm /a/skill' in str(refused.exception), 'mv ' in str(refused.exception)), (yes, False))
        self.assertIn('connect that disk', said.getvalue())

    def test_undo_comes_to_an_end_when_the_copy_of_the_service_file_from_before_is_its_own(self):
        home, base = setup._in_home(), os.path.realpath(self.folder.name)
        unit, old = f'{base}/.config/systemd/user/{services.UNIT}', f'ExecStart="{home}/old"'
        os.makedirs(os.path.dirname(unit)), os.mkdir(home + '/backups')
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude', XDG_CONFIG_HOME=base + '/.config'), unittest.mock.patch.object(services, 'MAC', False):
            for there, listed in (f'ExecStart="{home}/new"', True), (old, True), (f'ExecStart="{home}/new"\n# mine', False), ('ExecStart="/mine"', False), (None, False):
                changes.write(home + '/backups/1', old)
                changes.write(unit, f'ExecStart="{home}/new"')
                entry = {'kind': 'file', 'group': 'bld', 'value': '', 'was': changes.fingerprint(home + '/backups/1', 'file'), 'after': changes.fingerprint(unit, 'file'), 'backup': '1'}
                log = {'paths': {unit: entry}, 'folders': [], 'number': 1, 'made': ['program', 'setup.json']}
                changes.write(unit, there) if there else os.unlink(unit)
                if listed:
                    self.assertRaisesRegex(store.Refused, f'rm {unit}\n', setup._insist_on_notes, log)
                    os.unlink(unit)  # As the list says.
                setup._insist_on_notes(log)  # What the owner changed is no part of that list.
                with contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(setup._stuck(log), bool(there) and not listed)
                if there and not listed:
                    self.assertIn('Keep what you need of it', said.getvalue())
                    os.unlink(unit)
                self.assertEqual((changes.put_back(unit, log), os.path.exists(unit)), ((None, None), False))

    def test_undo_whose_notes_lack_a_part_refuses_and_leaves_rules_that_the_owner_can_have_written(self):
        home, base = setup._in_home(), os.path.realpath(self.folder.name)
        link, unit, rules, port = base + '/.claude/skills/bld', f'{base}/.config/systemd/user/{services.UNIT}', base + '/.claude/settings.json', base + '/shop/.ultimate/settings.json'
        for path in link, unit, port, home + '/program/bld':
            os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink(home + '/program/plugins/claude', link)
        changes.write(rules, json.dumps({'permissions': {'allow': ['Bash(ls)', *messages.ALLOW]}}))
        changes.write(port, '{"port": 4781}')
        os.mkdir(home + '/backups')
        for path in unit, home + '/backups/1', home + '/program/bld':
            changes.write(path, f'ExecStart="{home}/x"')
        entry = {'kind': 'file', 'group': 'bld', 'value': '', 'was': 'x', 'after': changes.fingerprint(unit, 'file'), 'backup': '1'}
        log = {'paths': {unit: entry}, 'folders': [], 'number': 1, 'made': ['program', 'setup.json']}
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude', XDG_CONFIG_HOME=base + '/.config'), \
                unittest.mock.patch.object(services, 'MAC', False), unittest.mock.patch.object(setup, '_yes', return_value=False) as asked:
            with self.assertRaises(store.Refused) as said:  # Its notes name the service file only, and the copy from before is bld's own.
                setup._insist_on_notes(log)
            for one in 'It changed nothing', f'rm {link}\n', f'rm {unit}\n', messages.ALLOW[0]:
                self.assertIn(one, str(said.exception))
            asked.assert_not_called()
            os.unlink(link), os.unlink(home + '/backups/1')
            log['paths'][unit]['backup'] = None
            with self.assertRaises(store.Refused):
                setup._insist_on_notes(log)
            asked.return_value = True
            setup._insist_on_notes(log)
            left = '\n'.join(setup._not_noted(log, {'projects': [{'folder': base + '/shop', 'port': 4781}]}))
            self.assertTrue(messages.ALLOW[0] in left and f'{port} still holds the port 4781' in left, left)
            log['paths'][port] = {'value': [[['port'], 4781]]}
            for folder in base + '/.claude', base + '/shop/.ultimate':  # Moved after setup, like into a folder of dotfiles.
                os.rename(folder, folder + '-moved'), os.symlink(folder + '-moved', folder)
            self.assertNotIn('the port', str(setup._not_noted(log, {'projects': [{'folder': base + '/shop', 'port': 4781}]})))
            log['paths'][rules] = {'value': [[['permissions', 'allow[]'], one] for one in messages.ALLOW]}
            self.assertEqual(setup._not_noted(log, {}), [])

    def test_undo_tells_the_other_computers_and_an_old_copy_of_its_folder_gets_in_only_where_nobody_answered(self):
        from bldlib import computers, far
        home, base, clear, key, silent = setup._in_home(), os.path.realpath(self.folder.name), changes.clear, 'a' * 64, ['barn', 'shed', 'shop']
        there, old = base + '/there', base + '/old'
        os.mkdir(there, 0o700)
        with unittest.mock.patch.dict(os.environ, BLD_HOME=there):
            far.expect('studio-mac'), far.permit(None, 'studio-mac', '7KQM-2RXP-9TFW-H4CD')
            far._save({**far._load(), 'key': key})
        for name in 'garden', *silent:
            computers._write({'key': key}, name + '.json')
        os.mkdir(home + '/pictures')
        changes.remember({**changes.journal(), 'made': ['computers', 'pictures', 'setup.json']})
        changes.shutil.copytree(home + '/computers', old)

        def ssh(name):  # The other side is a real `bld far` in a folder of its own.
            return ['env', 'BLD_HOME=' + there, sys.executable, '-B', os.path.join(os.path.dirname(setup.__file__), '../bld'), 'far'] if name == 'garden' else ['sleep', '30']

        def full(path):
            if path.endswith('/pictures'):
                raise OSError(5, 'Input/output error', path)
            return clear(path)
        with unittest.mock.patch.object(computers, '_ssh', ssh), unittest.mock.patch.object(computers, 'ACT', 3), unittest.mock.patch.object(setup, '_only_owner'), \
                unittest.mock.patch.object(lanes, 'inside', return_value=False), unittest.mock.patch.object(services, 'run', return_value=services.run('true')), \
                unittest.mock.patch.object(services, 'main_process', return_value=0):  # `true` is no answer of launchd's.
            for yes, broken, code in (False, clear, 1), (True, full, 1), (True, clear, 0):
                began = time.monotonic()
                with unittest.mock.patch.object(setup, '_yes', return_value=yes), unittest.mock.patch.object(changes, 'clear', broken), contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(setup.command_undo([]), code)
                self.assertLess(time.monotonic() - began, 8)  # Three silent ones cost no more than one.
                self.assertEqual((os.path.exists(there + '/main.json'), 'garden confirmed' in said.getvalue()), (not yes, broken is full))
                self.assertEqual('No word came from barn, shed, shop that' in said.getvalue(), yes)
            self.assertIn('bld is gone. Please read', said.getvalue())
            os.makedirs(home, 0o700), os.rename(old, home + '/computers')
            with self.assertRaises(computers.NoAnswer) as refused:
                computers._ask('garden', 'list')
        self.assertEqual(refused.exception.why, 'forbidden')

    def test_check_says_that_it_cannot_see_who_is_let_in_and_never_that_nobody_is(self):
        from bldlib import check, far
        files = [f'{setup._in_home()}/{name}' for name in ('main.json', 'main.word')]
        changes.remember({**changes.journal(), 'made': ['setup.json']})

        def says(harm, **more):
            far.expect('studio-mac'), far._save({**far._load(), 'key': 'a' * 64, 'since': 1, **more})
            harm()
            return check.main_computer()[0]
        harms = [lambda one=one, do=do: do(one) for one in files for do in (lambda path: os.chmod(path, 0), lambda path: changes.write(path, '{'), lambda path: changes.write(path, ''))]
        for harm in [*harms, lambda: os.unlink(files[1]), lambda: changes.write(files[0], '{}')]:
            said = says(harm)
            self.assertEqual((said['state'], 'cannot see who is let in here' in said['text'], 'No computer is let in' in said['text'], said['fix'][:10]), ('broken', True, False, 'bld leave,'))
            with contextlib.redirect_stdout(io.StringIO()), unittest.mock.patch.object(setup, '_only_owner'):
                setup.command_leave([])  # What it advises works then.
            self.assertFalse(any(map(os.path.lexists, files)))
        self.assertIn('studio-mac shows the lanes', says(lambda: None)['text'])
        for harm, more in (lambda: None, {'since': None, 'ends': 1}), (lambda: changes.write(files[1], 'b' * 32), {}):
            self.assertIn('No computer is let in here.', says(harm, **more)['text'])

    def test_check_has_a_line_about_the_main_computer_also_when_the_folder_is_away_or_closed(self):
        from bldlib import check, far
        home, away = setup._in_home(), os.path.realpath(self.folder.name) + '/away'

        def line():
            with contextlib.redirect_stdout(io.StringIO()) as said, unittest.mock.patch.multiple(check, tools=lambda *_, **__: [({'part': 'Git', 'state': 'working', 'text': 'there', 'fix': None}, False)], homebrew=lambda _: None,
                                                                                                 computer=lambda **_: [], private_address=lambda _: check.found('private address', 'off', ''), ultimate_there=lambda *_: check.found('Ultimate', 'off', '')):
                setup.command_check([])
            return next((one for one in said.getvalue().split('\n') if ' main computer: ' in one), '')
        changes.remember({**changes.journal(), 'made': ['setup.json']})
        far.expect('studio-mac'), far._save({**far._load(), 'key': 'a' * 64, 'since': 1})
        self.assertIn('studio-mac shows the lanes', line())
        changes.write(home + '/settings.json', '{')
        self.assertIn('studio-mac shows the lanes', line())
        os.unlink(home + '/settings.json')
        os.chmod(home, 0)
        self.addCleanup(lambda: os.path.isdir(home) and os.chmod(home, 0o700))
        self.assertIn('cannot see who is let in here: it finds no setup', line())
        os.chmod(home, 0o700), os.rename(home, away)
        for put in lambda: None, lambda: os.mkdir(home, 0o700), lambda: (os.rmdir(home), os.symlink(away + '-gone', home)):  # No folder, the empty place of a disk, a link to nothing.
            put()
            self.assertIn('cannot see who is let in here: it finds no setup', line())
        os.unlink(home), os.rename(away, home)
        self.assertIn('studio-mac shows the lanes', line())  # So the line was needed.

    def test_check_says_that_no_device_may_open_the_window_only_by_the_windows_own_list(self):
        from bldlib import check
        for saved, listed, says in ([], ['100.64.0.4'], False), (['100.64.0.4'], [], True), ([], [], True):
            with unittest.mock.patch.object(setup, 'window_devices', return_value=listed), unittest.mock.patch.multiple(check, MAC=False, _looked=lambda _: [], tools=lambda _: [({'part': 'Git'}, False)], homebrew=lambda _: None,
                                                                                                                     private_address=lambda _: {}, computer=lambda: []), unittest.mock.patch.object(check.lanes, 'other_bld', return_value=None):
                found = check.everything({'agents': [], 'devices': saved}, {}, None)
            self.assertEqual(any('No device may open the window.' in one.get('text', '') for one in found), says, (saved, listed))

    def test_a_pipe_in_the_place_of_a_file_holds_up_neither_check_nor_leave_nor_a_hook(self):
        from bldlib import check, far, hook
        files, pipe = [setup._in_home(name) for name in ('main.json', 'main.word')], os.path.realpath(self.folder.name) + '/pipe'
        os.mkfifo(pipe, 0o600)
        held = os.open(pipe, os.O_RDWR)  # Somebody holds it open and never writes.
        self.addCleanup(os.close, held)
        old = signal.signal(signal.SIGALRM, unittest.mock.Mock(side_effect=AssertionError('it hangs')))
        self.addCleanup(signal.signal, signal.SIGALRM, old), self.addCleanup(signal.alarm, 0)
        for path in files:
            for put in (lambda path: os.mkfifo(path, 0o600), lambda path: os.symlink(pipe, path), lambda path: os.link(pipe, path)):
                changes.remember({**changes.journal(), 'made': ['setup.json']})
                far.expect('studio-mac'), far._save({**far._load(), 'key': 'a' * 64, 'since': 1})
                os.unlink(path), put(path), signal.alarm(10)
                self.assertEqual((check.main_computer()[0]['state'], far.surely_nobody()), ('broken', False))
                with contextlib.redirect_stdout(io.StringIO()), unittest.mock.patch.object(setup, '_only_owner'):
                    setup.command_leave([])
                self.assertFalse(any(map(os.path.lexists, files)))
        os.symlink(pipe, setup._in_home('settings.json')), signal.alarm(10)
        with self.assertRaisesRegex(store.Refused, 'it cannot be read'):
            changes.read_json(setup._in_home('settings.json'))
        event = io.StringIO('{"session_id": "one"}')
        with unittest.mock.patch.object(sys, 'stdin', event), unittest.mock.patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT='cli'):
            self.assertEqual(hook.command_hook(['claude', 'UserPromptSubmit']), 0)  # It never stops the owner's Claude.
        with open(setup._in_home('errors.log')) as log:
            self.assertIn('hook lanes.on_busy OSError', log.read())  # And not the alarm's error.

    def test_check_speaks_of_a_main_json_that_is_away_because_its_computer_gets_in_again_with_it(self):
        from bldlib import check, far
        file, word, away = setup._in_home('main.json'), setup._in_home('main.word'), os.path.realpath(self.folder.name) + '/away'
        changes.remember({**changes.journal(), 'made': ['setup.json']})

        def leaves():
            said = check.main_computer()[0]
            self.assertEqual((said['state'], 'main.json is not in' in said['text'], said['fix'][:10]), ('off', True, 'bld leave,'))
            with contextlib.redirect_stdout(io.StringIO()), unittest.mock.patch.object(setup, '_only_owner'):
                setup.command_leave([])
            self.assertEqual((os.path.lexists(word), check.main_computer()), (False, []))
        far.expect('studio-mac'), far._save({**far._load(), 'key': 'a' * 64, 'since': 1})
        os.rename(file, away)
        self.assertEqual(check.main_computer()[0]['state'], 'off')
        os.rename(away, file)
        self.assertEqual(far._load()['key'], 'a' * 64)  # So the line was needed.
        os.rename(file, away)
        leaves()
        os.rename(away, file)
        self.assertIsNone(far._load())  # After the leave it lets nobody in.
        far.expect('studio-mac'), far._save({**far._load(), 'ends': 1}), far.permit(None)
        self.assertEqual((os.path.lexists(file), os.path.lexists(word)), (False, True))
        leaves()
        os.symlink(away, file)
        self.assertEqual(check.main_computer()[0]['text'], check.UNSAFE)  # A link to nothing.

    def test_a_computer_that_refuses_this_one_is_not_called_silent_and_leave_is_advised_only_after_a_look(self):
        from bldlib import computers, far
        home, base = setup._in_home(), os.path.realpath(self.folder.name)
        bld = [sys.executable, '-B', os.path.join(os.path.dirname(setup.__file__), '../bld'), 'far']
        prints = lambda what, code=0: ['sh', '-c', 'cat > /dev/null; printf "$0"; exit "$1"', what, str(code)]
        harm = {'backup': lambda there: changes.write(there + '/main.word', 'before'), 'closed': lambda there: os.chmod(there, 0), 'damaged': lambda there: changes.write(there + '/main.json', '{'),
                'unreadable': lambda there: os.chmod(there + '/main.json', 0)}
        refuse = sorted([*harm, 'nobody-in', 'other-main'])  # For the first four the old key is good again as soon as that is mended. So: probably.
        answers = {**{name: ['env', f'BLD_HOME={base}/{name}', *bld] for name in ('ours', *refuse)}, 'old-bld': prints('bld1\\n{"refused": "invalid_request"}'), 'no-bld': prints('forbidden', 127), 'broken': prints('bld1\\n{"refused": "forbid'),
                   'ssh-refuses': ['sh', '-c', 'echo "Permission denied (publickey)." >&2; exit 255'], 'bad-key': ['false']}
        look = 'bld check. Look at its line "main computer". If it names studio-mac, run there: bld leave. If it names another computer, or if there is no such line, leave it so. Else do what it says. If it says that bld is not set up there, that is no all-clear: the folder of bld can be away, and with it whoever is let in comes back.'
        silent = sorted({*answers} - {'ours', *refuse})

        def begin(*there):
            for name in there:
                os.makedirs(f'{base}/{name}', 0o700, exist_ok=True)
                with unittest.mock.patch.dict(os.environ, BLD_HOME=f'{base}/{name}'):
                    if name != 'nobody-in':
                        far.expect('new-main'), far._save({**far._load(), 'key': ('b' if name == 'other-main' else 'a') * 64, 'since': 1})
                harm.get(name, str)(f'{base}/{name}')
            for name in answers:
                computers._write({'key': 'x' if name == 'bad-key' else 'a' * 64}, name + '.json')
        sure = ' refused this computer, so it is probably shut out there already. To be sure, run there: ' + look
        with unittest.mock.patch.object(computers, '_ssh', answers.get), unittest.mock.patch.multiple(computers, _this=lambda: 'studio-mac', _hang_up=unittest.mock.DEFAULT, _place=unittest.mock.DEFAULT), \
                unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _yes=lambda *_: True), unittest.mock.patch.object(lanes, 'inside', return_value=False), \
                unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.object(services, 'main_process', return_value=0), contextlib.redirect_stdout(io.StringIO()) as said:
            begin('ours', *refuse), self.addCleanup(os.chmod, base + '/closed', 0o700)
            for name in answers:
                self.assertEqual(computers.remove(name)[0], f'{name} is out of this window' + ('.' if name == 'ours' else f'. {name}{sure}' if name in refuse else
                                                                                             f', but it did not confirm that. Run there: {look}'))
            with unittest.mock.patch.object(store, 'away', return_value=True): self.assertTrue(all(look in store._linked(home + one, 'folder') for one in ('/computers', '')))
            begin('ours')
            changes.remember({**changes.journal(), 'made': ['computers', 'setup.json']})
            setup.command_undo([])
        for words in 'ours confirmed that', ', '.join(refuse) + sure, f'No word came from {", ".join(silent)} that', f'may still get in. Run there: {look}':
            self.assertIn(words, said.getvalue())
        self.assertNotRegex(said.getvalue(), 'new-main|names this computer')

    def test_the_second_run_of_an_undo_still_names_the_computers_that_must_run_leave(self):
        home, clear, far = setup._in_home(), changes.clear, unittest.mock.Mock()
        for name in ('computers', 'pictures'):
            os.mkdir(f'{home}/{name}')
        changes.write(home + '/computers/garden-box.json', '{}')
        changes.remember({**changes.journal(), 'made': ['computers', 'pictures', 'setup.json']})

        def full(path):
            if path.endswith('/pictures'):
                raise OSError(5, 'Input/output error', path)
            return clear(path)
        with unittest.mock.patch.dict(sys.modules, {'bldlib.far': far}), unittest.mock.patch.object(sys.modules['bldlib'], 'far', far, create=True), \
                unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _yes=lambda *_: True), unittest.mock.patch.object(lanes, 'inside', return_value=False), \
                unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.object(services, 'main_process', return_value=0):
            for broken, code in ((full, 1), (clear, 0)):
                with unittest.mock.patch.object(changes, 'clear', broken), contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(setup.command_undo([]), code)
                self.assertFalse(os.path.exists(home + '/computers'))
        self.assertIn('No word came from garden-box that', said.getvalue())

    def test_closed_input_and_an_error_in_the_look_for_an_agent_are_a_no(self):
        there, look = unittest.mock.Mock(isatty=lambda: True), lambda: (phone._typed_by_a_person(), setup.questions._by_owner(unittest.mock.Mock(execute=lambda _: [])))
        clean = {name: value for name, value in os.environ.items() if name not in setup.procs.AGENT_MARKS}
        with unittest.mock.patch.dict(os.environ, clean, clear=True), unittest.mock.patch.object(setup.procs, 'ancestors', return_value=[1]) as above, \
                unittest.mock.patch.object(setup.procs, 'arguments', return_value=['init']), unittest.mock.patch.object(setup.questions, '_is_agent', return_value=False):
            for streams, right in (({}, True), ({'stdin': None}, False), ({'stdout': None}, False), ({'stdin': None, 'stdout': None}, False)):
                with unittest.mock.patch.multiple(sys, **{'stdin': there, 'stdout': there, **streams}):
                    found = look()
                self.assertEqual(found, (right, right), streams)
            above.side_effect = PermissionError
            with unittest.mock.patch.multiple(sys, stdin=there, stdout=there):
                found = look()
            self.assertEqual(found, (False, False))

    def test_leave_shuts_out_first_also_with_a_damaged_notebook(self):
        home, far = setup._in_home(), unittest.mock.Mock(state=lambda: {'main': 'studio-mac'})
        far.forget = lambda: changes.clear(home + '/main.json') and False
        changes.write(home + '/main.json', '{}')
        changes.remember({**changes.journal(), 'made': ['program']})
        changes.write(home + '/notebook.sqlite3', 'no notebook at all, but long enough to be read as one ' * 9)
        with unittest.mock.patch.dict(sys.modules, {'bldlib.far': far}), unittest.mock.patch.object(sys.modules['bldlib'], 'far', far, create=True), \
                unittest.mock.patch.object(phone, '_typed_by_a_person', return_value=True), contextlib.redirect_stdout(io.StringIO()) as said:
            setup.command_leave([])
            with self.assertRaisesRegex(store.Refused, 'notebook of bld is damaged'):  # Everything else says what to do first.
                setup._only_owner('bld undo')
            for still in ({'main': 'studio-mac'}, None):  # Ctrl-C, before it is out and after.
                far.state, far.forget = lambda: still, unittest.mock.Mock(side_effect=KeyboardInterrupt)
                with self.assertRaises(KeyboardInterrupt):
                    setup.command_leave([])
                self.assertIn('studio-mac is still let in' if still else 'No other computer', store.stopped)
            far.forget = unittest.mock.Mock(return_value=True)
            with unittest.mock.patch.object(far, 'state', side_effect=store.Refused('unsafe_folder', 'chmod')):
                self.assertEqual((setup.command_leave([]), far.forget.call_count), (0, 1))  # Nothing that is read stops it.
            os.chmod(home + '/notebook.sqlite3', 0o644)
            self.assertIn('chmod go-rwx', setup._notebook_fault())
        self.assertFalse(os.path.exists(home + '/main.json'))
        self.assertIn('studio-mac can no longer look or answer', said.getvalue())
        self.assertIn('could not look whether something', said.getvalue())

    def test_leave_shuts_out_in_a_folder_that_only_lets_through(self):
        home = os.environ['BLD_HOME']
        self.addCleanup(os.chmod, home, 0o700)
        changes.write(home + '/main.word', 'x')
        changes.write(home + '/setup.json', '{"made": ["program"]}')
        with unittest.mock.patch.object(phone, '_typed_by_a_person', return_value=True), contextlib.redirect_stdout(io.StringIO()):
            os.chmod(home, 0o600)
            self.assertRaisesRegex(store.Refused, 'Then run at once: bld leave. Until then', setup.command_leave, [])
            os.chmod(home, 0o300)  # Main can come in with no more than this.
            self.assertEqual((setup.command_leave([]), os.path.lexists(home + '/main.word')), (0, False))

    def test_window_settings_that_are_gone_or_unreadable_never_count_as_no_other_computer(self):
        window, log = setup._in_home('project/.ultimate/settings.json'), {'made': ['project']}
        os.makedirs(os.path.dirname(window))
        self.assertEqual(setup._must_leave(log, {'port': 1, 'fleet': [{'ssh': 'shed'}]}), (['shed'], False))
        for text, mode, sure in ('{', 0o600, False), ('{}', 0, False), ('{}', 0o600, True):
            changes.write(window, text), os.chmod(window, mode)
            self.assertEqual(setup._must_leave(log, {'port': 1}), ([], sure))

    def test_leave_never_says_that_nobody_is_let_in_when_its_folder_changed_meanwhile(self):
        with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(setup, '_place', side_effect=[1, 2]):
            changes.remember({'made': ['program']}), self.assertRaisesRegex(store.Refused, 'cannot say that nobody is let in', setup.command_leave, [])

    def test_leave_claims_nothing_about_a_folder_on_a_disk_that_was_away(self):
        home, away = os.environ['BLD_HOME'], self.folder.name + '/away'
        cannot, only = 'cannot say (that nobody|whether another computer) is let in', f'through the folder that bld found at {home}[.,].* One on a disk that was away was not looked at[.]'

        def swap(*_):  # The disk goes, or comes back.
            os.rename(home, away + '-2'), os.rename(away, home), os.rename(away + '-2', away)
        for case, moment, words in ((1, '_place', cannot), (2, '_shut_out', cannot), (3, 'busy', cannot), (4, 'older', only), ('stays', None, only)):
            with self.subTest(case):
                for folder, made in (home, True), (away, case == 4):
                    shutil.rmtree(folder, ignore_errors=True), os.makedirs(folder, 0o700)
                    made and changes.write(folder + '/setup.json', '{"made": ["program"]}')
                word = 'w' * 32
                changes.write(home + '/main.word', word), changes.write(home + '/main.json', json.dumps(
                    {'main': 'studio-mac', 'word': word, 'code': None, 'ends': 0.0, 'key': 'a' * 64, 'until': None, 'since': 1.0}))
                case in (1, 3, 4) and swap()
                looks, place, shut = [], setup._place, setup._shut_out

                def look():
                    found = place()
                    looks.append(found), case == 1 and len(looks) == 2 and swap()  # Back right after the second look.
                    return found

                def out():
                    if case == 3:
                        raise KeyboardInterrupt
                    case == 2 and swap()
                    return shut(), case == 2 and swap()
                with unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.DEFAULT, _place=look, _shut_out=out), contextlib.redirect_stdout(io.StringIO()) as said, contextlib.suppress(KeyboardInterrupt):
                    try:
                        setup.command_leave([])
                    except store.Refused as refused:
                        print(refused)
                self.assertRegex(store.stopped if case == 3 else said.getvalue(), words)
                self.assertNotRegex(said.getvalue() + store.stopped * (case == 3), 'No other computer is let in here|through bld' + f'|{only}' * (case in (1, 2, 3)))

    def test_undo_claims_nothing_about_a_folder_on_a_disk_that_was_away(self):
        home, away, damaged = os.environ['BLD_HOME'], self.folder.name + '/away', store.Refused('damaged', 'notebook')
        cannot, only = 'bld cannot say whether another computer is let in here', f'through the folder that bld found at {home}[.] One on a disk that was away was not looked at[.]'

        def swap(*_):  # The disk goes, or comes back.
            os.rename(home, away + '-2'), os.rename(away, home), os.rename(away + '-2', away)

        def undo(refused, disk, ends):
            """What bld says, when an older bld with an entry of its own lies in the place. `disk`: away from the start, goes before the shutting out, or there again after it."""
            for folder in home, away:
                shutil.rmtree(folder, ignore_errors=True), os.makedirs(folder, 0o700)
                changes.write(folder + '/setup.json', '{"made": ["program", "settings.json"]}'), changes.write(folder + '/settings.json', '{"port": 4781, "devices": ["100.64.0.4"]}')
                changes.write(folder + '/main.word', 'w' * 32), changes.write(folder + '/main.json', json.dumps(
                    {'main': 'studio-mac', 'word': 'w' * 32, 'code': None, 'ends': 0.0, 'key': 'a' * 64, 'until': None, 'since': 1.0}))
            if disk == 'late':  # Nobody at first, only the lock.
                changes.clear(home + '/main.word'), changes.clear(home + '/main.json'), changes.write(home + '/far.lock', '')
            shut = setup._shut_out

            def out():
                disk == 'goes' and swap()
                if ends == 'Ctrl-C':
                    changes.clear(home + '/main.word'), changes.clear(home + '/main.json')
                    raise KeyboardInterrupt
                return shut(), disk in ('back', 'late') and swap(), ends != 'busy'
            with unittest.mock.patch.multiple(setup, _only_owner=unittest.mock.Mock(side_effect=refused), _yes=lambda *_: True, _shut_out=lambda: out()[2], Finder=unittest.mock.Mock(side_effect=KeyboardInterrupt)), \
                    unittest.mock.patch.object(lanes, 'inside', return_value=False), unittest.mock.patch.object(services, 'main_process', return_value=0), contextlib.redirect_stdout(io.StringIO()) as said, self.assertRaises((store.Refused, KeyboardInterrupt)) as end:
                setup.command_undo([])
            return f'{said.getvalue()}\n{end.exception}\n{store.stopped}'
        for refused, ends in (damaged, ''), (damaged, 'busy'), (damaged, 'Ctrl-C'), (None, 'busy'), (None, 'Ctrl-C'), (None, ''):
            for disk, words in ('away', only), ('goes', cannot), *([('back', cannot)] * (ends != 'Ctrl-C')), *([('late', cannot)] * (not refused and ends != 'Ctrl-C')):
                with self.subTest((bool(refused), ends, disk)):
                    text = undo(refused, disk, ends)
                    self.assertRegex(text, words), self.assertNotRegex(text, 'let in here any more|out already|computer is out' + f'|{only}' * (disk != 'away'))
        with unittest.mock.patch.multiple(setup, _only_owner=lambda *_, **__: None, _shut_out=lambda: changes.write(home + '/main.json', '{}')), self.assertRaisesRegex(store.Refused, 'An entry of another computer stands in .* Run again at once: bld leave$'):
            setup.command_leave([])
        shutil.rmtree(home)
        with unittest.mock.patch.object(setup, '_only_owner'), contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(setup.command_undo([]), 0)
        self.assertIn(f'bld is not set up in {home}. There is nothing to undo there. If that folder belongs on a disk', said.getvalue())

    def test_before_another_folder_for_bld_the_old_one_lets_nobody_in(self):
        os.makedirs(setup._in_home('computers'), mode=0o700)
        for there in (False, True):
            if there:
                changes.write(setup._in_home('main.json'), '{}')
            with self.assertRaises(store.Refused) as refused:
                setup._own_names({})
            self.assertEqual(' leave. Else another computer may still come in' in str(refused.exception), there)
            self.assertIn('BLD_HOME to a new folder. Then run bld setup again.', str(refused.exception))
        os.makedirs(setup._in_home('program'))
        with unittest.mock.patch('bldlib.setup._source', return_value=os.path.realpath(setup._in_home('program'))), self.assertRaisesRegex(store.Refused, 'use this in its place: .*-old/program/bld\n'):
            setup._own_names({})

    def test_what_is_moved_away_never_goes_over_what_was_kept_before(self):
        os.makedirs(setup._in_home('computers'), mode=0o700)
        notebook, home = setup._in_home('notebook.sqlite3'), setup._in_home()
        changes.write(notebook, 'no database ' * 900)
        for end in '', '-2', '-3':
            self.assertIn(f'mkdir {home}-damaged{end} && mv {home}/notebook.sqlite3* {home}-damaged{end}', setup._notebook_fault())
            with self.assertRaisesRegex(store.Refused, f'mkdir {home}-old{end} && mv .* {home}-old{end}\n'):
                setup._own_names({})
            os.mkdir(f'{home}-damaged{end}')
            os.symlink('/nowhere', f'{home}-old{end}')
        self.assertNotIn('what was sent before', setup._notebook_fault())
        changes.write(home + '/settings.json', '{}')
        self.assertRegex(setup._notebook_fault(), f'mv {home}/notebook.sqlite3[*] {home}-damaged-4\nAfter that bld does not know what was sent before[.]')

    def test_a_later_setup_keeps_word_of_what_a_project_had_before_bld(self):
        path = os.path.realpath(self.folder.name) + '/garden/.ultimate/settings.json'
        moved, first = 'If it was moved, what bld wrote is still in it: port: 4750.', f'{path}: before bld it had port: 4700.'
        for before, since, words in ((4700, 'moved', 'also what bld replaced: port: 4700.'), (None, 'moved', moved), (4700, 4711, first), (4700, 4700, ''), (4700, 'shut', ''), (4700, None, ''), (None, None, '')):
            os.makedirs(os.path.dirname(path))
            if before:
                changes.write(path, json.dumps({'port': before}))
            log = changes.journal()
            changes.make(changes.finish({'group': 'bld', 'kind': 'json', 'path': path, 'value': [[['port'], 4750]]}, log), log)
            if since == 'moved':
                os.rename(path, self.path)
            elif since:
                changes.write(path, json.dumps({'port': since}))
                os.chmod(path, 0 if since == 'shut' else 0o600)
            with contextlib.redirect_stdout(io.StringIO()) as said:
                setup._keep_lost(log), setup._keep_lost(log)  # The second is the setup after that one: nothing is said twice.
            one = said.getvalue().strip()
            self.assertEqual(log.get('kept', []), [one] if one else [])
            self.assertTrue(words in one and bool(words) == bool(one), (before, since, one))
            shutil.rmtree(self.folder.name + '/garden'), setup.changes.clear(changes._journal_path())

    def test_nothing_goes_back_from_a_backup_that_is_not_what_setup_copied_and_undo_names_what_is_lost(self):
        top = os.path.realpath(self.folder.name)
        home, project, claude, service = (top + one for one in ('/bld', '/garden/.ultimate/settings.json', '/.claude/settings.json', '/.config/bld.service'))
        port, rule, first = [[['port'], 4750]], [[['permissions', 'allow[]'], 'Bash(bld:*)']], '{"port": 4700, "name": "garden"}'

        def make(path, value):
            log = {**changes.journal(), 'made': ['backups', 'settings.json', 'setup.json']}
            changes.make(changes.finish({'group': 'bld', 'kind': 'file' if path == service else 'json', 'path': path, 'value': value}, log), log)
            return changes._saved(log['paths'][path])

        def undo():
            with unittest.mock.patch.multiple(services, end=lambda *_: None, main_process=lambda: 0, forget=lambda: None), unittest.mock.patch.object(check, 'tailscale', return_value={}), \
                    unittest.mock.patch.multiple(setup, _only_owner=lambda *_: None, _yes=lambda *_: True, _lanes_outside=list), unittest.mock.patch.multiple(lanes, inside=lambda: False, ending=lambda *_: {}, named=lambda *_: ([], '')), \
                    unittest.mock.patch.dict(os.environ, HOME=top, CLAUDE_CONFIG_DIR=top + '/.claude'), contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(setup.command_undo([]), 0)
            return said.getvalue()
        for (path, value, old), backup, again in itertools.product(((project, port, first), (claude, rule, '{"theme": "dark"}'), (service, '[Service] bld', '[Service] mine')),
                                                                   ('good', 'closed', 'gone', '{"port": 47', '{}', '{"name": "garden"}', ''), (False, True)):
            shutil.rmtree(top), os.makedirs(os.path.dirname(path)), os.mkdir(home, 0o700), changes.write(path, old)
            saved = make(path, value)
            setup._write_answers({'devices': [], 'projects': [], 'agents': ['claude'], 'port': 4999})
            os.unlink(saved) if backup == 'gone' else backup == 'good' or (changes.write(saved, backup), os.chmod(saved, 0 if backup == 'closed' else 0o600))
            if again:  # A second setup keeps what the owner had.
                make(path, [*value, [['new'], 1]] if path != service else value)
                self.assertTrue(path == service or json.loads(old).items() - {('port', 4700)} <= {(key, str(one)) for key, one in changes.read_json(path).items()}, (path, backup))
            before, kept = changes._bytes(path), f'{home}-before-setup-{os.path.basename(path)}'
            changes.write(path + '.bld-new', 'half')
            with self.subTest((path, backup, again)):
                said = undo()
                self.assertEqual((changes._bytes(path), changes._bytes(path + '.bld-new')), (old.encode() if backup == 'good' else before, b'half'))
                self.assertEqual(('as it was before bld' in said, f"bld's copy of {path} from before setup" in said, 'is lost.' in said, kept in said, os.path.lexists(kept)),
                                 (backup == 'good', *[backup != 'good'] * 2, *[backup not in ('good', 'gone')] * 2))
        for step in (changes, 'remove_empty_folders'), (setup, '_last_word'):  # Stopped with Ctrl-C near its end: the old port is said then, or by the next undo.
            shutil.rmtree(top), os.makedirs(os.path.dirname(project)), os.mkdir(home, 0o700), changes.write(project, first), make(project, port), changes.write(project, '{"port": 4711}')
            with unittest.mock.patch.object(*step, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                undo()
            self.assertIn('before bld it had port: 4700', store.stopped + undo())

    def test_undo_takes_only_its_own_rules_out_of_settings_that_changed_since(self):
        first, *others = messages.ALLOW
        changes.write(self.path, json.dumps({'theme': 'dark', 'permissions': {'allow': ['Bash(ls:*)', first]}}, indent=4))
        log = changes.journal()
        value = [[['permissions', 'allow[]'], rule] for rule in messages.ALLOW]
        changes.make(changes.finish({'group': 'bld', 'kind': 'json', 'path': self.path, 'value': value}, log), log)
        now = changes.read_json(self.path)
        now['permissions']['allow'].insert(3, 'Bash(mine:*)')
        changed = json.dumps({**now, 'theme': 'light', 'new': True}, indent=4)
        changes.write(self.path, changed)
        for shape in (5, ' '.join(messages.ALLOW)):  # The list is no list any more: the file stays, and undo goes on.
            wrong = json.dumps({'permissions': {'allow': shape}})
            changes.write(self.path, wrong)
            self.assertIn(others[-1], changes.put_back(self.path, log)[1])
            with open(self.path) as left:
                self.assertEqual(left.read(), wrong)
        os.unlink(self.path)
        changes.write(self.path + '.mine', changed)
        os.symlink(self.path + '.mine', self.path)
        self.assertIn(f'leads to {self.path}.mine now', changes.put_back(self.path, log)[1])  # Another file now: undo leaves it alone.
        self.assertEqual(changes._bytes(self.path).decode(), changed)
        os.replace(self.path + '.mine', self.path)
        problem, note = changes.put_back(self.path, log)
        self.assertIsNone(problem)
        self.assertIn(others[-1], note)
        with open(self.path) as left, open(self.path + '.before-undo') as kept:
            self.assertEqual(left.read(), json.dumps({'theme': 'light', 'permissions': {'allow': ['Bash(ls:*)', first, 'Bash(mine:*)']}, 'new': True}, indent=4))
            self.assertEqual(kept.read(), changed)
        self.assertEqual(log['paths'], {})

    def test_undo_leaves_settings_alone_when_their_path_leads_elsewhere_than_at_setup(self):
        base, rules = os.path.realpath(self.folder.name), [[['permissions', 'allow[]'], one] for one in messages.ALLOW]
        own, shop, skill = base + '/.claude', base + '/shop/.claude', setup._in_home('program/plugins/claude')
        os.makedirs(shop + '/skills/bld')  # A real folder of the owner's.
        for before in {'permissions': {'allow': ['Bash(ls)']}}, None:
            for more in '', ' ':  # The same content, and one that changed.
                for linked, moved in (False, own), (False, own + '/settings.json'), (True, None):
                    os.makedirs(base + '/real' if linked else own)
                    linked and os.symlink(base + '/real', own)
                    before and changes.write(own + '/settings.json', json.dumps(before))
                    log, path = {'paths': {}, 'folders': [], 'number': 0}, os.path.realpath(own + '/settings.json')
                    for change in {'group': 'c', 'kind': 'json', 'path': path, 'value': rules}, {'group': 'c', 'kind': 'link', 'path': own + '/skills/bld', 'value': skill}:
                        changes.make(changes.finish(change, log), log)
                    text = changes._bytes(path).decode() + more
                    changes.write(shop + '/settings.json', text)
                    if moved:
                        os.rename(moved, base + '/first')
                        os.symlink(shop + moved[len(own):], moved)
                    with unittest.mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=own):
                        self.assertEqual(setup._rules(log), [])  # No question: undo goes through.
                    notes = [changes.put_back(one, log) for one in list(log['paths'])]
                    self.assertEqual((changes._bytes(shop + '/settings.json').decode(), os.path.isdir(shop + '/skills/bld')), (text, True))
                    self.assertEqual([problem for problem, _ in notes], [None, None])
                    if moved:
                        self.assertIn(f'{path} leads to {shop}/settings.json now. If bld wrote into another folder, its rules and its skill are still there.', notes[0][1])
                    else:  # A link before setup: as ever.
                        self.assertEqual((os.path.exists(path), os.path.lexists(own + '/skills/bld')), (bool(before), False))
                    for one in own, base + '/first', base + '/real':
                        changes.clear(one)

    def test_undo_deletes_no_add_on_and_no_service_file_behind_a_path_that_leads_elsewhere_than_at_setup(self):
        top, other, source, first, real = (f'{os.path.realpath(self.folder.name)}/{one}' for one in ('.ultimate', 'other', 'source', 'first', 'real'))
        os.mkdir(source), changes.write(source + '/server.ts', 'x')
        for linked, early, moved in [(one, two, three) for one in (False, True) for two in (False, True) for three in (False, True)]:  # A link before setup is as ever, but notes of an earlier setup do not know it.
            left = moved or linked and early
            os.mkdir(real), os.symlink(real, top) if linked else os.rename(real, top), changes.write(top + '/unit', 'mine')
            log = {'paths': {}, 'folders': [], 'number': 0}
            for kind, name, value in ('folder', '/extensions/bld', source), ('file', '/unit', 'bld'):
                changes.make(changes.finish({'group': 'c', 'kind': kind, 'path': top + name, 'value': value}, log), log)
                early and log['paths'][top + name].pop('real')
            if moved:
                changes.copy(os.path.realpath(top), other), os.mkdir(other + '/empty'), log['folders'].append(top + '/empty')
                os.rename(top, first), os.symlink(other, top)
            self.assertFalse(setup._stuck(log))
            notes = [changes.put_back(path, log) for path in list(log['paths'])]
            changes.remove_empty_folders(log)
            self.assertEqual((os.path.exists(top + '/extensions/bld/server.ts'), changes._bytes(top + '/unit'), os.path.exists(other + '/empty')), (left, b'bld' if left else b'mine', moved))
            self.assertEqual([f'leads to {os.path.realpath(top)}' in str(note) for _, note in notes], [left, left])
            list(map(changes.clear, (top, other, first, real)))

    def test_an_update_of_the_add_on_is_refused_while_the_owner_keeps_something_in_its_folder(self):
        base, answers = os.path.realpath(self.folder.name), {'agents': ['ultimate'], 'projects': [], 'allow': False, 'skills': False, 'only_joined': True}
        addon, source, log = base + '/.ultimate/extensions/bld', base + '/source/addons/ultimate', {'paths': {}, 'folders': [], 'number': 0}
        os.makedirs(source), changes.write(source + '/server.ts', 'old')
        with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude'), unittest.mock.patch.object(setup, '_source', return_value=base + '/source'):
            planned = lambda: [one for one in setup._plan(answers, log)[0] if one['kind'] == 'folder']
            changes.make(planned()[0], log)
            for name in '.git', 'tests':
                os.mkdir(f'{addon}/{name}'), changes.write(f'{addon}/{name}/mine', 'x')
            self.assertEqual(planned(), [])  # The same version writes nothing, so it deletes nothing.
            changes.write(source + '/server.ts', 'new')
            with self.assertRaises(store.Refused) as said:
                planned()
            self.assertIn(f'Nothing was written. First correct this:\n  {addon} is written anew, but it holds something of yours: {addon}/.git, {addon}/tests. Move that out', str(said.exception))
            self.assertEqual((changes._bytes(addon + '/server.ts'), changes._bytes(addon + '/.git/mine')), (b'old', b'x'))
            for name in '.git', 'tests':
                os.rename(f'{addon}/{name}', f'{base}/{name}')
            changes.make(planned()[0], log)
            self.assertEqual(changes._bytes(addon + '/server.ts'), b'new')

    def test_what_the_owner_puts_into_the_add_on_after_the_plan_stays_and_undo_still_works(self):
        base = os.path.realpath(self.folder.name)
        addon, source, port, mine = base + '/.ultimate/extensions/bld', base + '/source', base + '/shop/settings.json', base + '/.ultimate/extensions/bld/.git'
        for earlier in False, True:  # Whether this run wrote something else for the same agent before.
            log = {'paths': {}, 'folders': [], 'number': 0}
            os.makedirs(source), changes.write(source + '/server.ts', 'old'), os.mkdir(base + '/shop'), changes.write(port, '{"mine": 1}')

            def plan():
                wanted = [{'group': setup.ULTIMATE, 'kind': 'json', 'path': port, 'value': [[['port'], 4888]]}] * earlier + [{'group': setup.ULTIMATE, 'kind': 'folder', 'path': addon, 'value': source}]
                return [changes.finish(one, log) for one in wanted]
            os.makedirs(setup._in_home('backups'), exist_ok=True)
            self.assertIsNone(setup._make_group(setup.ULTIMATE, plan()[-1:], log))
            changes.write(source + '/server.ts', 'new')
            planned, before = plan(), json.dumps(log)
            os.mkdir(mine), changes.write(mine + '/x', 'x')
            said = setup._make_group(setup.ULTIMATE, planned, log)
            self.assertRegex(str(said), f'^{addon} was left as it is, because something of yours came into it while setup ran: {mine}[.] What this run changed for Ultimate before that was taken back')
            self.assertEqual((changes._bytes(addon + '/server.ts'), changes._bytes(mine + '/x'), changes._bytes(port), json.dumps(log)), (b'old', b'x', b'{"mine": 1}', before))
            self.assertIn('has changed since', changes.by_hand(addon, log['paths'][addon]))  # Undo names it and leaves it.
            os.rename(mine, base + '/kept')
            self.assertIsNone(setup._make_group(setup.ULTIMATE, plan(), log))
            self.assertEqual(changes._bytes(addon + '/server.ts'), b'new')
            self.assertEqual([note for path in list(log['paths']) for note in changes.put_back(path, log) if note], [])
            self.assertEqual((os.path.exists(addon), changes._bytes(port)), (False, b'{"mine": 1}'))
            list(map(changes.clear, (source, base + '/shop', base + '/kept', base + '/.ultimate')))

    def test_a_setup_behind_a_link_that_leads_elsewhere_now_is_refused_and_the_notes_and_the_backup_stay(self):
        base, log = os.path.realpath(self.folder.name), {'paths': {}, 'folders': [], 'number': 0}
        path, change = base + '/top/bld.service', {'group': 's', 'kind': 'file', 'path': base + '/top/bld.service', 'value': 'bld'}
        os.mkdir(base + '/a'), os.mkdir(base + '/c'), os.symlink(base + '/a', base + '/top'), changes.write(path, 'my own')
        changes.make(changes.finish(dict(change), log), log)
        before = json.dumps(log)
        os.unlink(base + '/top'), os.symlink(base + '/c', base + '/top')
        for entry in log['paths'][path], {key: one for key, one in log['paths'][path].items() if key != 'real'}:  # The second one is of an older bld.
            with self.assertRaisesRegex(store.Refused, 'top/bld.service leads to .*/c/bld.service now.* bld leave and bld computers remove work at once'):
                changes.finish(dict(change), {**log, 'paths': {path: entry}})
        self.assertEqual((json.dumps(log), changes._bytes(changes._saved(log['paths'][path]))), (before, b'my own'))
        os.unlink(base + '/top'), os.symlink(base + '/a', base + '/top')
        self.assertEqual(changes.finish(dict(change), log)['now'], log['paths'][path]['after'])

    def test_the_backup_that_undo_keeps_is_the_owners_alone_and_replaces_nothing(self):
        base, home, log = os.path.realpath(self.folder.name), os.path.realpath(store.home()), {'paths': {}, 'folders': [], 'number': 0}
        paths, first, real = [f'{base}/{one}/settings.json' for one in ('claude', 'shop')], home + '-before-setup-settings.json', os.open
        for number, path in enumerate(paths, 2):
            os.mkdir(os.path.dirname(path), 0o700), changes.write(path, f'{{"port": 400{number}}}'), os.chmod(path, 0o644)
            changes.make(changes.finish({'group': 'c', 'kind': 'json', 'path': path, 'value': [[['port'], 4781]]}, log), log)
        os.symlink(base + '/nowhere', first)
        for _ in range(2):  # An undo that broke off, and the next one.
            for number, path in enumerate(paths, 2):
                self.assertIn(f'What stood at {path} before setup is in {first}-{number}, also what bld replaced: port: 400{number}.', changes.keep_backup(path, log['paths'][path]))
                self.assertEqual((changes._bytes(f'{first}-{number}').decode(), os.stat(f'{first}-{number}').st_mode & 0o777), (f'{{"port": 400{number}}}', 0o600))
        self.assertFalse(os.path.lexists(base + '/nowhere') or os.path.lexists(first + '-4') or os.unlink(first + '-2'))
        for closed, place in (home + '-', home + '/before-setup-settings.json'), (home, None):
            with unittest.mock.patch.object(os, 'open', side_effect=lambda path, *more: os.rmdir(base) if path.startswith(closed) and 'before' in path else real(path, *more)):
                with contextlib.nullcontext() if place else self.assertRaisesRegex(store.Refused, 'It is still in .*/backups/1'):  # Undo stops there.
                    self.assertIn(f'is in {place} (', changes.keep_backup(paths[0], log['paths'][paths[0]]))
                    os.unlink(place)

    def test_undo_names_a_replaced_port_that_was_changed_again_and_a_link_in_a_folder_that_moved(self):
        base, log = os.path.realpath(self.folder.name), {'paths': {}, 'folders': [], 'number': 0}
        path, link = base + '/settings.json', base + '/top/bld'
        changes.write(path, '{"port": 1111}'), os.mkdir(base + '/a'), os.symlink(base + '/a', base + '/top')
        for one in {'kind': 'json', 'path': path, 'value': [[['port'], 2222]]}, {'kind': 'link', 'path': link, 'value': base}:
            changes.make(changes.finish({'group': 'c', **one}, log), log)
        changes.write(path, '{"port": 3333}'), os.unlink(base + '/top'), shutil.copytree(base + '/a', base + '/b', symlinks=True), os.symlink(base + '/b', base + '/top')
        notes = [changes.put_back(one, log)[1] for one in (path, link)]
        self.assertIn('before bld it had port: 1111.', notes[0])
        self.assertIn(f'{link} leads into {base}/b now, and bld took its link out there. At setup it led into {base}/a.', notes[1])
        self.assertEqual((changes.read_json(path), os.listdir(base + '/a'), os.listdir(base + '/b')), ({'port': 3333}, ['bld'], []))

    def test_a_link_to_a_folder_inside_the_add_on_counts_as_the_owners_change(self):
        top = self.folder.name + '/add-on'
        os.makedirs(top + '/lib'), changes.write(top + '/server.ts', 'bld')
        seen = {changes.fingerprint(top, 'folder')}
        for target in self.folder.name, '/nowhere':  # The second one leads to nothing.
            os.symlink(target, top + '/lib/mine')
            seen.add(changes.fingerprint(top, 'folder')), os.unlink(top + '/lib/mine')
        self.assertEqual(len(seen), 3)

    def test_a_kept_backup_is_forced_to_the_disk_with_its_name(self):
        saved, path, forced = self.folder.name + '/1', self.folder.name + '/kept', []
        changes.write(saved, 'mine')
        with unittest.mock.patch.object(store, 'force', side_effect=lambda one: forced.append(one) or True):
            self.assertEqual((changes._copied(saved, path), changes._copied(saved, path)), (True, True))  # The second finds the copy of the first.
        self.assertEqual(forced, [path] * 2)
        with unittest.mock.patch.object(store, 'force', return_value=False), self.assertRaisesRegex(OSError, 'did not confirm'):
            changes._copied(saved, path + '-2')
        self.assertFalse(os.path.lexists(path + '-2'))

    def test_undo_names_a_file_that_is_gone_and_keeps_what_stood_there_before(self):
        base, home = os.path.realpath(self.folder.name), os.path.realpath(store.home())
        path, kept = base + '/shop/settings.json', home + '-before-setup-settings.json'
        for moved in True, False:
            os.makedirs(os.path.dirname(path), exist_ok=True), os.makedirs(home, 0o700, exist_ok=True), changes.write(path, '{"port": 4000}')
            log = {**changes.journal(), 'made': ['backups', 'setup.json']}
            changes.make(changes.finish({'group': 'c', 'kind': 'json', 'path': path, 'value': [[['port'], 4781]]}, log), log)
            if moved:
                os.rename(base + '/shop', base + '/work')
            else:
                changes.write(path, '{"port": 5000}')  # The owner took bld's part out.
            with unittest.mock.patch.object(setup, '_only_owner'), unittest.mock.patch.object(setup, '_yes', side_effect=lambda question, _: 'Delete' not in question), \
                    unittest.mock.patch.object(services, 'run', return_value=services.run('true')), unittest.mock.patch.object(services, 'main_process', return_value=0), \
                    unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude', TMUX=''), contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(setup.command_undo([]), 0)
            self.assertEqual(os.path.lexists(home + '/backups'), False)
            self.assertEqual((f'before setup is in {kept}, also what bld replaced: port: 4000.' in said.getvalue(), moved and 'as it was before bld' in said.getvalue(), os.path.lexists(kept)), (moved, False, moved))
            moved and os.unlink(kept)

    def test_a_second_setup_keeps_the_only_copy_of_a_file_that_is_gone_and_undo_still_names_it(self):
        base, home, said = os.path.realpath(self.folder.name), os.path.realpath(store.home()), []
        written, path, answers = [], base + '/shop/settings.json', {'commit': 'c', 'agents': ['ultimate'], 'ultimate': [], 'port': 1, 'devices': []}
        os.mkdir(base + '/shop'), changes.write(path, '{"port": 4000}'), os.mkdir(home + '/window')
        rest = dict.fromkeys(('_only_owner', '_install_program', '_fetch', '_keep_damaged', '_install_project', '_install_home', '_finish', '_new_logins', '_restarts'), lambda *_: None)
        with unittest.mock.patch.multiple(setup, **rest, _write_answers=lambda _: written.append(len(written)), _own_names=lambda _: ['backups', 'setup.json'], _second_look=lambda prepared, _: (prepared, False), _yes=lambda question, _: 'Delete' not in question), \
                unittest.mock.patch.multiple(services, run=lambda *_, **__: types.SimpleNamespace(returncode=0, stdout='', stderr=''), main_process=lambda: 0, insist=lambda *_, **__: None), \
                unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, CLAUDE_CONFIG_DIR=base + '/.claude', TMUX=''):
            for step in 'setup', 'no room', 'setup', 'undo':  # After the first one the project moves away.
                (log, old), first = setup._read(), not said
                plan = [changes.finish({'group': setup.ULTIMATE, 'kind': 'json', 'path': path, 'value': [[['port'], 4781]]}, log)] if first else []
                prepared = types.SimpleNamespace(log=log, answers=answers, source='', plan=plan, dropped=[] if first else [path], window=('', ''), linger=False, restart=False)
                full = step == 'no room'
                with contextlib.redirect_stdout(io.StringIO()) as out, unittest.mock.patch.object(changes, '_copied', **({'side_effect': OSError(28, 'full')} if full else {'wraps': changes._copied})), \
                        self.assertRaisesRegex(store.Refused, 'still in .*/backups/1. So this stopped here') if full else contextlib.nullcontext():
                    self.assertEqual(setup.command_undo([]) if step == 'undo' else setup._carry_out(unittest.mock.Mock(), prepared, old), 0)
                full and self.assertEqual((setup._read()[0], os.listdir(home + '/backups'), written), (log, ['1'], [0, 1]))  # The answers, and the devices before them, are written.
                said.append(f'What stood at {path} before setup is in {home}-before-setup-settings.json, also what bld replaced: port: 4000.\n' in out.getvalue()), first and os.rename(base + '/shop', base + '/work')
        self.assertEqual((said, 'as it was before bld' in out.getvalue(), changes._bytes(home + '-before-setup-settings.json')), ([False, False, True, True], False, b'{"port": 4000}'))

    def test_a_service_file_that_the_owner_changed_is_kept_before_setup_writes_it_anew(self):
        base, home = os.path.realpath(self.folder.name), os.path.realpath(store.home())
        rest = dict(run=lambda *_, done=services.run('true'), **__: done, end=lambda *_: None, main_process=lambda: 0, _closed=lambda *_: True, gate=dict, program=lambda _: None)

        def write(release):
            log = changes.journal()
            log['made'] = ['backups', 'setup.json']
            plan = [changes.finish({'group': setup.SHARED, 'kind': 'file', 'path': path, 'value': text}, log) for path, text in services.files('/node', release, '/project', []).items()]
            return setup._make_group(setup.SHARED, [one for one in plan if one['now'] != one['after']], log)

        def edit(line):
            for path in paths:
                changes.write(path, changes._bytes(path).decode() + line)
        for mac in False, True:
            with unittest.mock.patch.dict(os.environ, HOME=base, ULTIMATE_USER_HOME=base, XDG_CONFIG_HOME=base + '/.config', TMUX=''), contextlib.redirect_stdout(io.StringIO()) as said, \
                    unittest.mock.patch.multiple(services, MAC=mac, **rest), unittest.mock.patch.multiple(setup, _only_owner=lambda *_: None, _yes=lambda *_: True):
                os.makedirs(home, 0o700, exist_ok=True)
                paths = list(services.files('/node', '/1', '/project', []))
                copies = lambda: [[changes._bytes(f'{base}/{one}').decode().split('\n')[-1] for one in sorted(os.listdir(base)) if one.startswith('bld-before-setup-' + os.path.basename(path))] for path in paths]
                self.assertEqual((len(paths), write('/1'), write('/2'), write('/2'), copies()), (1 + mac, None, None, None, [[]] * len(paths)))  # Nobody changed it: no copy.
                edit('mine')
                with unittest.mock.patch.object(changes, '_copied', side_effect=OSError(28, 'full')):
                    self.assertIn('full', str(write('/3')))
                self.assertTrue(all(changes._bytes(path).endswith(b'mine') for path in paths))
                with unittest.mock.patch.object(changes, 'write', side_effect=lambda path, text, *args, real=changes.write, **kw: real(path, text, *args, **kw) if path not in paths else unittest.mock.Mock(side_effect=KeyboardInterrupt)()), \
                        self.assertRaises(KeyboardInterrupt):
                    write('/3')  # Broken off between the copy and the file.
                self.assertEqual((write('/3'), copies(), any(changes._bytes(path).endswith(b'mine') for path in paths)), (None, [['mine']] * len(paths), False))
                edit('again')
                self.assertEqual((write('/4'), copies()), (None, [['mine', 'again']] * len(paths)))
                told = said.getvalue()
                self.assertEqual((setup.command_undo([]), copies(), any(map(os.path.exists, paths))), (0, [['mine', 'again']] * len(paths), False))
                for one in (f'{home}-before-setup-{os.path.basename(path)}{more}.\n' for path in paths for more in ('', '-2')):
                    self.assertEqual((one in told, one in said.getvalue()[len(told):]), (True, True))


if __name__ == '__main__':
    unittest.main()
