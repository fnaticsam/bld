import contextlib, io, json, os, re, shlex, shutil, subprocess, sys, tempfile, types, unittest
from unittest import mock

import tests  # The guard, before all of bld.
from bldlib import changes, check, far, phone, services, setup, store

HERE, ELSEWHERE = 'https://garden.example.ts.net', 'https://garden.example.ts.net:8450'


REAL = check.tailscale  # For the one test that brings its own answers one step deeper.


class Pairing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.dict(os.environ, BLD_HOME=folder.name), mock.patch.object(setup, '_only_owner'),
                      mock.patch.object(phone, 'ROUNDS', 1), mock.patch.object(phone, 'MAC', True), mock.patch.object(phone, '_sudo', self.sudo),
                      mock.patch.object(check, 'tailscale', return_value={}), mock.patch.object(setup.lanes, 'ending', return_value={})):  # Else it asks the Claude Code of this computer.
            patch.start()
            self.addCleanup(patch.stop)

    knows_password, asks = True, True

    def sudo(self, *options, **streams):
        return not self.asks if '-n' in options else options == ('-k',) or self.knows_password

    def in_the_window(self):
        """The window's own list, as setup writes it beside its answers."""
        path = setup._in_home('project/.ultimate/settings.json')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        setup.changes.write(path, json.dumps({'cockpit': {'devices': setup._answers()['devices']}}))

    def code(self, name='phone'):
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            phone.add(name)
        return re.search(r'\d{4} \d{4}', shown.getvalue()).group()

    def test_a_link_in_the_place_of_the_notebook_or_the_folder_says_what_to_run(self):
        path = os.path.join(os.environ['BLD_HOME'], 'notebook.sqlite3')
        os.symlink('/dev/null', path)
        with self.assertRaisesRegex(store.Refused, f' -r: rm {path}\n.*Do not move the old one back'):
            store.private(path, 'file')

    def test_the_line_for_a_linked_folder_shuts_out_first_and_keeps_the_way_back(self):
        home, real = os.environ['BLD_HOME'] + '/link', os.environ['BLD_HOME'] + '/it is real'
        os.mkdir(real, 0o700)
        os.symlink(real, home)
        with mock.patch.dict(os.environ, BLD_HOME=home), mock.patch.object(services, 'stop_line', return_value=['STOP']):
            def says(path=home):
                with self.assertRaises(store.Refused) as found:
                    store.private(path, 'folder')
                return str(found.exception)
            open(real + '/other', 'w').close()
            self.assertRegex(says(), f'^If that folder belongs on a disk that is away, do nothing of this: .*-r: STOP && rm {home}\nThen run: .*/bld setup$')  # Nothing of bld's in there.
            for name in 'main.json', 'main.word', 'main.json.bld-new':  # Also a damaged one: leave takes it away.
                os.symlink('nowhere', f'{real}/{name}')
                self.assertRegex(says(), f'-r: [^ ]*/bld leave && STOP && rm {home}\nIf its first step fails.* use the new line: /.*/bld setup\n')
                os.unlink(f'{real}/{name}')
            for joined, start in (False, ' && [^ ]*/bld service start'), (True, ''):
                for name, text in ('setup.json', {'made': ['program']}), ('settings.json', {'only_joined': joined}):
                    with open(f'{real}/{name}', 'w') as file:
                        json.dump(text, file)
                self.assertRegex(says(), f"/bld leave && STOP && rm {home} && mv '{real}' {home}{start}\n")
            stat = os.stat
            with mock.patch.object(store.os, 'stat', side_effect=lambda one, *a, **k: types.SimpleNamespace(st_dev=one == real, st_uid=os.getuid(), st_mode=stat(one, *a, **k).st_mode)):  # On another disk.
                aside = re.search('mkdir .* && mv .*', says())[0]
            self.assertEqual(aside, f"mkdir -m 700 {home}-new && cp -a '{real}/.' {home}-new && rm {home} && mv {home}-new {home}")
            os.mkdir(home + '-new')  # Half a copy from before: a second try leaves the link and it alone.
            self.assertEqual((subprocess.run(aside, shell=True, stderr=subprocess.DEVNULL).returncode, os.path.islink(home), os.listdir(home + '-new')), (1, True, []))
            os.symlink(real, real + '/s')
            self.assertNotRegex(says(home + '/s'), 'STOP|setup|leave')
            for name, text in ('main.json', '{}'), ('main.word', 'x'):
                with open(f'{real}/{name}', 'w') as file:
                    file.write(text)
            with store.behind_a_link(), store.notebook():
                pass
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual((setup.command_leave([]), os.path.exists(real + '/main.word')), (0, False))
            self.assertRaises(store.Refused, store.notebook().__enter__)  # Every other command still refuses.

    def test_leave_says_that_nobody_is_let_in_only_with_notes_of_setup_and_shuts_out_first(self):
        home = os.environ['BLD_HOME'] + '/place'
        with mock.patch.dict(os.environ, BLD_HOME=home), contextlib.redirect_stdout(io.StringIO()) as said:
            for make in (lambda: None, lambda: os.mkdir(home, 0o700), lambda: open(home + '/stray', 'w').close(), lambda: changes.write(home + '/setup.json', '{'),
                         lambda: changes.write(home + '/setup.json', '{"made": "program"}'), lambda: changes.write(home + '/setup.json', '{"made": [""]}')):
                make()
                with self.assertRaisesRegex(store.Refused, f'no setup of its own in {home}, so .* connect it and run this again'):
                    setup.command_leave([])
            with mock.patch.object(far, 'state', return_value={'main': 'studio-mac'}), mock.patch.object(far, 'forget', return_value=True) as out:
                self.assertEqual((setup.command_leave([]), out.call_count), (0, 1))  # Damaged notes never stop it.
            changes.write(home + '/main.json', '{')  # Damaged, and the notebook is busy.
            with mock.patch.object(far, '_settle', return_value=False), self.assertRaisesRegex(store.Refused, 'no setup of its own'):
                setup.command_leave([])
            self.assertRegex(said.getvalue(), '(?s)It is gone now.*may still reach a lane.* Run in a minute: bld leave')
            self.assertFalse(os.path.lexists(home + '/main.json'))
            changes.write(home + '/setup.json', '{"made": ["program"]}')
            said.truncate(0)
            self.assertEqual(setup.command_leave([]), 0)
        self.assertIn(f'No other computer is let in through the folder that bld found at {home}. One on a disk that was away was not looked at.', said.getvalue())

    def test_on_linux_the_way_to_take_a_lost_phone_out_is_named(self):
        for mac, way in (False, 'run: bld setup.*take the tick away'), (True, 'bld phone list'):
            with unittest.mock.patch.object(phone, 'MAC', mac), self.assertRaisesRegex(store.Refused, way):
                phone.remove('lost')
        with unittest.mock.patch.object(phone, 'MAC', False), contextlib.redirect_stdout(io.StringIO()) as said:
            phone.show()
        self.assertIn('take the tick away', said.getvalue())

    def test_a_damaged_notebook_says_that_no_device_was_taken_out(self):
        with open(os.path.join(os.environ['BLD_HOME'], 'notebook.sqlite3'), 'w') as file:
            file.write('no database ' * 900)
        os.chmod(file.name, 0o600)
        for arguments in ['remove', 'phone'], ['list']:
            with contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(phone.command_phone(arguments), 2)
            self.assertRegex(said.getvalue(), '(?s)no device was taken out. The notebook of bld is damaged.* && mv .*remove it in Tailscale')

    def test_a_code_works_once_and_its_secret_only_here_until_removed(self):
        code = self.code()
        secret = phone.pair(code, HERE)['secret']
        self.assertEqual(phone.pair(code, HERE), {'left': 0})
        self.assertEqual([phone.allowed(secret, HERE), phone.allowed(secret, ELSEWHERE), phone.allowed('', HERE)], ['phone', None, None])
        with contextlib.redirect_stdout(io.StringIO()): phone.remove('phone')
        self.assertIsNone(phone.allowed(secret, HERE))

    def test_the_list_for_the_window_loses_a_removed_device(self):
        def listed():
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertIsNone(phone.command_phone(['list', '--json']))
            return json.loads(shown.getvalue())
        for name in ('one', 'two'):
            phone.pair(self.code(name), HERE)
        before = listed()
        self.assertEqual([(sorted(one), one['name']) for one in before], [(['name', 'paired'], 'one'), (['name', 'paired'], 'two')])
        with contextlib.redirect_stdout(io.StringIO()): phone.remove('one')
        self.assertEqual(listed(), before[1:])

    def test_five_wrong_tries_or_five_minutes_end_a_code(self):
        code = self.code()
        self.assertEqual([phone.pair('wrong', HERE)['left'] for _ in range(6)], [4, 3, 2, 1, 0, 0])
        self.assertEqual(phone.pair(code, HERE), {'left': 0})
        code, later = self.code(), phone.time.time() + 301
        with mock.patch.object(phone.time, 'time', return_value=later):
            self.assertEqual(phone.pair(code, HERE), {'left': 0})

    def test_a_device_not_used_for_30_days_is_out_and_a_wrong_clock_costs_none(self):
        secret, day, now = phone.pair(self.code(), HERE)['secret'], 86400, phone.time.time()
        for later, name, state in ((29, 'phone', 'working'), (58, 'phone', 'working'), (89, None, 'off'), (80, 'phone', 'working'), (60, 'phone', 'working'), (91, None, 'off')):
            with mock.patch.object(phone.time, 'time', return_value=now + later * day):
                self.assertEqual((phone.state()['state'], phone.allowed(secret, HERE)), (state, name))

    def test_a_new_phone_is_chosen_before_its_code(self):
        me = {'UserID': 1, 'TailscaleIPs': ['100.64.0.1']}
        peers = {'a': {**me, 'HostName': 'old', 'TailscaleIPs': ['100.64.0.2']}, 'b': {**me, 'HostName': 'ci', 'Tags': ['tag:ci'], 'TailscaleIPs': ['100.64.0.3']},
                 'c': {**me, 'HostName': 'new', 'TailscaleIPs': ['100.64.0.4']}}
        setup.changes.write(setup._in_home('settings.json'), '{"projects": [], "devices": ["100.64.0.2"], "port": 1, "https": 2, "owner": "you@example.com"}')
        self.in_the_window()
        with mock.patch.object(check, 'tailscale', return_value={'Self': me, 'Peer': peers}), mock.patch.object(setup, 'services') as service, \
                mock.patch('builtins.input', side_effect=['2', '1', 'y']):
            self.code()
        self.assertEqual(setup.changes.read_json(setup._in_home('project/.ultimate/settings.json'))['cockpit']['devices'], ['100.64.0.2', '100.64.0.4'])
        service.start.assert_called_once()

    def test_a_new_phone_is_refused_while_this_computer_is_on_the_list(self):
        me = {'UserID': 1, 'TailscaleIPs': ['100.64.0.1', 'fd7a:115c:a1e0::1']}
        path = setup._in_home('settings.json')
        setup.changes.write(path, '{"projects": [], "devices": ["100.64.0.2", "fd7a:115c:a1e0::1"], "port": 1, "https": 2, "owner": "you@example.com"}')
        self.in_the_window()
        before, status = setup.changes.read_json(path), {'BackendState': 'Running', 'Self': me, 'Peer': {'a': {**me, 'HostName': 'new', 'TailscaleIPs': ['100.64.0.4']}}}
        with mock.patch.object(check, 'tailscale', return_value=status), mock.patch('builtins.input', side_effect=['1']), self.assertRaisesRegex(store.Refused, 'fd7a:115c:a1e0::1 is this computer.*bld setup'):
            self.code()
        self.assertEqual(setup.changes.read_json(path), before)

    def test_no_code_while_a_saved_device_runs_agents_also_when_no_phone_is_new(self):
        me, phone_ = {'UserID': 1, 'TailscaleIPs': ['100.64.0.1']}, {'UserID': 1, 'HostName': 'old', 'TailscaleIPs': ['100.64.0.2']}
        os.makedirs(setup._in_home('computers'))
        setup.changes.write(setup._in_home('computers/shed.json'), '{}')
        shed = {**phone_, 'HostName': 'shed', 'TailscaleIPs': ['100.64.0.3']}
        for wrong, words in ('100.64.0.1', '100.64.0.1 is this computer'), ('100.64.0.3', '100.64.0.3 is shed'), (None, None):
            devices = ['100.64.0.2', *([wrong] if wrong else [])]
            setup.changes.write(setup._in_home('settings.json'), json.dumps({'projects': [], 'devices': devices, 'port': 1, 'https': 2, 'owner': 'you@example.com'}))
            self.in_the_window()
            status = {'BackendState': 'Running', 'Self': me, 'Peer': {'a': phone_, **({'b': shed} if wrong == '100.64.0.3' else {'b': {**shed, 'UserID': 2}})}}
            with mock.patch.object(check, 'tailscale', return_value=status), mock.patch('bldlib.computers.address', return_value='shed'), mock.patch.object(setup, 'insist_for_code'):
                with self.assertRaisesRegex(store.Refused, words) if wrong else contextlib.nullcontext():
                    self.code()

    def test_a_computer_that_comes_in_while_the_question_stands_keeps_the_phone_out(self):
        me = {'UserID': 1, 'TailscaleIPs': ['100.64.0.1']}
        path = setup._in_home('settings.json')
        setup.changes.write(path, '{"projects": [], "devices": [], "port": 1, "https": 2, "owner": "you@example.com"}')
        self.in_the_window()
        os.makedirs(setup._in_home('computers'))
        before, status = setup.changes.read_json(path), {'BackendState': 'Running', 'Self': me, 'Peer': {'a': {**me, 'HostName': 'new', 'TailscaleIPs': ['100.64.0.4']}}}

        def answer(question):
            if 'Is that right' in question:
                setup.changes.write(setup._in_home('computers/garden.json'), '{}')
            return 'y' if 'Is that right' in question else '1'
        with mock.patch.object(check, 'tailscale', return_value=status), mock.patch('builtins.input', answer), self.assertRaisesRegex(store.Refused, 'Something changed meanwhile'):
            self.code()
        self.assertEqual(setup.changes.read_json(path), before)

    def test_a_tailscale_that_is_silent_or_talks_nonsense_adds_no_phone_and_says_so(self):
        setup.changes.write(setup._in_home('settings.json'), '{"projects": [], "devices": ["100.64.0.2"], "port": 1, "https": 2, "owner": "you@example.com"}')
        self.in_the_window()
        for code, said in ((1, '{}'), (0, ''), (0, '{"Peer'), (0, '[]'), (0, 'null'), (0, '{"BackendState": "Stopped", "Peer": null}')):
            with mock.patch.object(check, 'tailscale', REAL), mock.patch.object(check, 'run', return_value=subprocess.CompletedProcess([], code, said, '')) as asked, self.assertRaisesRegex(store.Refused, 'Start Tailscale'):
                self.code()
            self.assertEqual(asked.call_args[1], {'limit': 5})

    def test_only_the_window_may_pair_or_verify(self):
        with mock.patch.object(phone.caller, 'allowed', return_value=False), self.assertRaises(store.Refused):
            phone.answer('pair', '{}')

    def test_no_code_without_a_password_that_is_really_asked_for(self):
        for self.knows_password, self.asks in ((False, True), (True, False)):
            with self.assertRaises(store.Refused):
                self.code()
        with mock.patch.object(phone, 'SUDO', '/missing/sudo'), self.assertRaises(store.Refused):
            phone._prove_owner()
        with store.notebook() as db:
            self.assertIsNone(db.execute('SELECT * FROM pairing').fetchone())


class Tailscale(unittest.TestCase):
    def test_before_the_first_login_there_is_no_owner(self):
        before = {'BackendState': 'NeedsLogin', 'Self': None, 'User': None, 'Peer': None}
        self.assertEqual((check.login(before), check.own_devices(before)), (None, []))


# What an agent can do to look like a person: a terminal of its own, whose processes hang below no agent.
IN_A_TERMINAL = '''
import sys
from unittest import mock
from bldlib import phone, questions, setup, store
said = []
with mock.patch.object(setup, 'services'), mock.patch.object(setup, 'changes', read_json=lambda path: {'port': 1}):
    for run in ((lambda: setup._only_owner('')), (lambda: setup.command_service(['stop'])), (lambda: setup.command_setup([])),
                (lambda: setup.command_undo([])), (lambda: questions.command_answers(['on'])), (lambda: phone.add('phone')))[:int(sys.argv[2])]:
        try: said.append(str(run()))
        except store.Refused as refused: said.append(refused.code)
open(sys.argv[1], 'w').write(' '.join(said))
'''


@unittest.skipUnless(shutil.which('tmux'), 'needs tmux')
class OwnTerminal(unittest.TestCase):
    def says(self, commands, **marks):
        with tempfile.TemporaryDirectory() as home:
            env = {'HOME': home, 'BLD_HOME': home + '/bld', 'PATH': os.defpath, 'TERM': 'xterm', 'PYTHONPATH': os.path.dirname(os.path.dirname(__file__)), **marks}
            tmux, out = [shutil.which('tmux'), '-f', '/dev/null', '-S', home + '/s'], home + '/out'
            inside = shlex.join([sys.executable, '-c', IN_A_TERMINAL, out, str(commands)]) + '; ' + shlex.join([*tmux, 'wait-for', '-S', 'done'])
            subprocess.run([*tmux, 'new-session', '-d', inside], env=env, check=True)
            try:
                subprocess.run([*tmux, 'wait-for', 'done'], env=env, check=True, timeout=20)
            finally:
                subprocess.run([*tmux, 'kill-server'], env=env, capture_output=True)  # A command that got through waits for its answers.
            with open(out) as file:
                return file.read().split()

    def test_a_terminal_that_an_ultimate_opened_is_not_the_owners(self):
        for mark in ('ULTIMATE_SUPERVISED', 'ULTIMATE_INSTANCE_OWNER'):  # Its preview carries only the second.
            self.assertEqual(self.says(6, **{mark: '1'}), ['owner_only'] * 6, mark)

    def test_a_person_with_ultimates_own_settings_in_the_shell_passes(self):
        self.assertEqual(self.says(1, ULTIMATE_HOME='/x', ULTIMATE_PROJECT='/y', ULTIMATE_PORT='4747'), ['None'])
