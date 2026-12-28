import contextlib, http.client, io, json, os, re, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time, types, unittest
from unittest import mock

import tests  # The guard, before all of bld.
from bldlib import page, setup

SEEN, WRITES = [], {'os.remove', 'os.rename', 'os.rmdir', 'os.mkdir', 'os.link', 'os.symlink', 'os.chmod', 'os.truncate', 'subprocess.Popen', 'os.posix_spawn', 'os.fork', 'os.exec', 'os.system', 'sqlite3.connect'}


def watch(event, about):
    if threading.current_thread() is not threading.main_thread() and '/usr/sbin/lsof' not in about and (
            event in WRITES or event == 'open' and about[0] != os.devnull and (about[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)):
        SEEN.append((event, about))


sys.addaudithook(watch)


class Page(unittest.TestCase):
    def setUp(self):
        folder, (keys, self.keys), self.way, self.pass_ = tempfile.TemporaryDirectory(), os.pipe(), page.PageWay(), {}
        stdin = os.fdopen(keys)
        os.mkdir(folder.name + '/page')
        for name, _ in page.FILES.values():
            open(f'{folder.name}/page/{name}', 'w').close()
        for clean in (folder.cleanup, stdin.close, os.fdopen(self.keys, 'w').close, self.way.close):
            self.addCleanup(clean)
        for patch in (mock.patch.object(page, '__file__', folder.name + '/bldlib/page.py'), mock.patch.object(sys, 'stdin', stdin),
                      mock.patch.dict(os.environ, SSH_CONNECTION='yes'), contextlib.redirect_stdout(io.StringIO())):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)
        self.way._listen()
        self.way._show(computer='studio', projects=[{'path': '/home/ann/garden'}])
        self.here = '%s:%d' % self.way.server.server_address

    def ask(self, method, path, body=None, **headers):
        """(status, what the answer says, its proof)"""
        given = {'Host': self.here, **({'Origin': 'http://' + self.here, 'Content_Type': 'application/json'} if body else {}), **self.pass_, **headers}
        with contextlib.closing(http.client.HTTPConnection(self.here, timeout=10)) as line:
            line.request(method, path, body and json.dumps(body), {name.replace('_', '-'): one for name, one in given.items()})
            got = line.getresponse()
            return got.status, got.read().decode(), got.headers['X-Bld-Proof']

    def test_a_stranger_learns_nothing(self):
        self.way._open()
        key = {'key': self.way.key}
        for status, asked in ((403, ('GET', '/', None, {'Host': 'garden.example'})), (403, ('GET', '/state', None, {'Host': self.here.replace('127.0.0.1', 'localhost')})),
                              (403, ('POST', '/enter', key, {'Origin': 'http://garden.example'})), (400, ('POST', '/enter', key, {'Content_Type': 'text/plain'})),
                              (401, ('GET', '/state', None, {})), (401, ('GET', '/state', None, {'X_Bld': 'wrong'})), (401, ('POST', '/do', {'do': 'look', 'rev': 1}, {}))):
            got, text, proof = self.ask(*asked[:3], **asked[3])
            self.assertEqual((got, proof, 'studio' in text or 'garden' in text), (status, None, False), asked)
        self.assertEqual(self.way.server.server_address[0], '127.0.0.1')

    def enter(self, key):
        got, text, _ = self.ask('POST', '/enter', {'key': key})
        return json.loads(text) if got == 200 else got

    def test_a_key_opens_one_page_for_its_owner_and_the_end_is_told_first(self):
        self.way._open()
        key = self.way.key
        with mock.patch.object(page, '_mine', return_value=False):
            self.assertEqual(self.enter(key), 403)
        first = self.enter(key)
        self.assertEqual((self.enter(key), self.ask('GET', '/state', X_Bld=first['secret'])[::2]), (401, (200, first['proof'])))
        self.way._open()
        second = self.enter(self.way.key)
        self.assertEqual(self.ask('GET', '/state', X_Bld=first['secret'])[::2], (401, None))
        ending = threading.Thread(target=self.way.close)
        ending.start()
        while not self.way.state['ended']:
            time.sleep(0.01)
        self.assertTrue(json.loads(self.ask('GET', '/state', X_Bld=second['secret'])[1])['ended'])
        ending.join()
        with socket.socket() as line:
            self.assertNotEqual(line.connect_ex(self.way.server.server_address), 0)

    def test_only_the_main_thread_takes_a_ctrl_c(self):
        def blocked(*_):
            seen[threading.current_thread()] = signal.SIGINT in signal.pthread_sigmask(signal.SIG_BLOCK, [])
            return True
        seen, take = {}, self.way.server.process_request
        self.way._open()
        with mock.patch.object(page, '_mine', blocked), mock.patch.object(self.way.server, 'process_request', lambda *about: blocked() and take(*about)):
            self.enter(self.way.key)
        blocked()
        self.assertEqual(sorted(seen.values()), [False, True, True])  # The server's thread and the one of the request, never the main one.
        self.assertFalse(seen[threading.main_thread()])

    def test_a_stranger_who_resets_does_not_use_up_the_key(self):
        self.way._open()
        key, looked = self.way.key, threading.Event()
        body = json.dumps({'key': key})
        for more in ('', 'more'):
            looked.clear()
            line = socket.create_connection(self.way.server.server_address)

            def look(*about):  # The port is the owner's by now, so the look says yes.
                line.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
                line.close()
                time.sleep(0.05)
                looked.set()
                return True
            with mock.patch.object(page, '_mine', look):
                line.sendall(f'POST /enter HTTP/1.1\r\nHost: {self.here}\r\nOrigin: http://{self.here}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n{body}{more}'.encode())
                self.assertTrue(looked.wait(5))
            time.sleep(0.1)
            self.assertEqual(self.way.key, key)
        self.assertIn('secret', self.enter(key))

    def test_only_the_other_end_of_the_connection_counts(self):
        me, theirs, ours = str(os.getuid()), '0100007F:9C40', '0100007F:1F90'
        mine, other = (theirs, ours, '01', me), (theirs, ours, '01', '4321')
        for looks, right, count in (([[mine]], True, 1), ([[(theirs, ours, '01', '0')]], True, 1), ([[other], [mine]], False, 1), ([[mine, other]], False, 1), ([[mine, mine]], True, 1),
                                    ([[], [], [mine]], True, 3), ([[], [other], [mine]], False, 2), ([[]] * 9, False, 5),
                                    ([[(ours, theirs, '01', me)]] * 9, False, 5), ([[(theirs, ours, '06', '0')]] * 9, False, 5)):
            tables = [io.StringIO('\n'.join(['head'] + [f'0: {here} {there} {state} 0:0 0:0 0 {uid} 0' for here, there, state, uid in rows])) for rows in looks]
            with mock.patch.object(page, 'MAC', False), mock.patch('builtins.open', side_effect=tables) as opened:
                self.assertEqual((page._mine(('127.0.0.1', 0x9C40), 0x1F90), opened.call_count), (right, count), looks)

    def test_one_yes_for_the_shown_plan_none_after_back_and_only_the_main_thread_acts(self):
        SEEN.clear()
        asked, typed, said, plans = threading.Event(), threading.Event(), [], iter('123')
        finder = types.SimpleNamespace(old={}, log={}, listed=set(), both=dict, told='', chosen=None, anyway=lambda refused: refused, kept_in=lambda rest: rest, saved=lambda: None, tailscale=dict, projects=list, agents=list, computers=list, devices=list)
        self.way._open()

        def do(what, **more):
            state = json.loads(self.ask('GET', '/state')[1])
            got = json.loads(self.ask('POST', '/do', {'do': what, 'rev': state['rev'], **more})[1])
            return do(what, **more) if got.get('refused') in ('terminal_busy', 'stale') or what == 'make' and state['screen'] == 'tailscale' else got.get('refused')

        def click():
            self.pass_ = {'X_Bld': self.enter(self.way.key)['secret']}
            said.extend([do('make', plan='2'), do('make', plan='1'), asked.wait(5), do('back'), typed.set(), do('make', plan='2'), do('back')])

        def confirm(prepared, again, way):
            asked.set()
            return typed.wait(5)  # The right password, each time.
        clicks = threading.Thread(target=click)
        with mock.patch.multiple(setup, checked=mock.DEFAULT, confirm=confirm, prepare=lambda *_: types.SimpleNamespace(
                id=next(plans), same=False, new_window=False, rows=[], choices=[], answers={})), mock.patch.object(page.phone, '_no_password', return_value=None):
            clicks.start()
            self.assertEqual([self.way.agree(self.way.ask(finder)[1]) for _ in range(2)], [False, True])
        clicks.join()
        self.way._show(screen='over')
        self.assertEqual((said, SEEN), (['plan_changed', None, True, None, None, None, 'too_late'], []))

    def test_a_tick_taken_away_counts_once_the_person_goes_on_and_not_after_back(self):
        old, less, now = {'projects': [], 'agents': [], 'devices': ['100.64.0.2', '100.64.0.4'], 'allow': True, 'skills': True}, ['100.64.0.2'], []
        refused = setup.store.Refused('no_folder', 'Choose at least one project.')

        def confirm(back):
            def one(*_):
                if back:
                    self.way._back()
                raise setup.store.Refused('no_password', 'The password was not confirmed, so nothing was changed.') from (KeyboardInterrupt() if back is None else None)
            return one
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), mock.patch.object(setup.check, 'tailscale', return_value={}), mock.patch.multiple(
                self.way, server=None, _listen=mock.DEFAULT, _open=mock.DEFAULT, _look=mock.DEFAULT, _reply=mock.DEFAULT), mock.patch.multiple(setup, missing=lambda *_: [], checked=mock.Mock(side_effect=refused)):
            os.makedirs(setup._in_home('project/.ultimate'))
            for step in {'do': 'answer', 'screen': 'phone'}, {'do': 'answer', 'screen': 'extras'}, {'do': 'plan'}, True, None, False:
                setup._write_answers(old), setup.changes.write(setup._in_home('project/.ultimate/settings.json'), json.dumps({'cockpit': old}))
                self.way.finder = finder = setup.Finder(setup._answers(), {})
                if isinstance(step, dict):
                    self.way.prepared = 'a list of changes from before'
                    self.way._show(answers=old, saved=old)
                    with mock.patch.object(self.way, '_next', side_effect=[{**step, 'answers': {**page.NEW, 'agents': ['claude'], 'devices': less}}, KeyboardInterrupt]), contextlib.suppress(KeyboardInterrupt):
                        self.way.ask(finder)
                    if step.get('screen') != 'phone':  # Neither a reload of the page nor that list lets it in again, and the other answers of the click stay.
                        self.assertEqual((self.way.prepared, self.way.state['answers']['devices'], self.way.state['answers']['agents'], self.way.state['saved']['devices']), (None, less, ['claude'], less))
                else:  # The click on the changes was the yes, and `back` takes it back while the terminal waits for the password.
                    finder.chosen = less
                    self.way._to_terminal(types.SimpleNamespace(choices=[]), 'password')  # What the click does.
                    with mock.patch.object(setup, 'confirm', confirm(step)):
                        self.assertFalse(self.way.agree(types.SimpleNamespace(choices=[])))
                    self.assertEqual('Taken off: 100.64.0.4.' in str(self.way.state['error']), step is False)
                now.append((setup.window_devices(), setup._answers()['devices']))
        self.assertEqual(now, [(old['devices'],) * 2, (less,) * 2, (less,) * 2, (old['devices'],) * 2, (old['devices'],) * 2, (less,) * 2])

    def test_the_page_holds_what_the_person_chose_also_when_another_command_was_first_or_back_comes_late(self):
        old, less = {'projects': [], 'agents': [], 'devices': ['100.64.0.2', '100.64.0.4'], 'allow': True, 'skills': True}, ['100.64.0.2']
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), mock.patch.object(self.way, '_reply'):
            os.makedirs(setup._in_home('project/.ultimate'))
            for case in 'first', 'late', 'stopped':
                setup._write_answers(old), setup.changes.write(setup._in_home('project/.ultimate/settings.json'), json.dumps({'cockpit': {'devices': less if case == 'first' else old['devices']}}))
                self.way.finder = finder = setup.Finder(setup._answers(), {})
                finder.chosen = less
                self.way._show(answers=old, saved=old)
                self.way._to_terminal(types.SimpleNamespace(choices=[]), 'password')

                def names(*_):  # Tailscale is asked for the names once the device is off, and `back` comes before it answers.
                    if case == 'late' and not self.way.withdrawn:
                        self.way._back()
                    return {}

                def confirm(*_):
                    raise setup.store.Refused('no_password', 'Not confirmed.') from (KeyboardInterrupt() if case == 'stopped' else None)
                with mock.patch.object(setup.check, 'tailscale', names), mock.patch.object(setup, 'confirm', confirm):
                    self.assertFalse(self.way.agree(types.SimpleNamespace(choices=[])))
                    self.assertIs(finder.chosen, None)  # Nobody goes off after a no, but the last words name who is still in.
                    self.assertEqual(str(finder.anyway(setup.store.Refused('no_answer', 'Closed.'))), 'Still let in: 100.64.0.4; closed.' if case == 'stopped' else 'Closed.')
                self.assertEqual((self.way.state['answers']['devices'], self.way.state['saved']['devices']), (less, old['devices'] if case == 'stopped' else less), case)
                self.assertRegex(self.way.state['error']['text'], {'first': 'not confirmed', 'late': r'^Taken off: 100\.64\.0\.4\.', 'stopped': r'^Still let in: 100\.64\.0\.4;'}[case])

    def test_a_first_setup_that_broke_off_goes_on_with_what_is_missing(self):
        answers = {'devices': ['100.64.0.2'], 'projects': [], 'port': 4770}
        off = [{'part': part, 'state': state, 'text': 'It is not there.', 'fix': None} for part, state in (('window', 'working'), ('private address', 'off'), ('answers', 'off'))]
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), mock.patch.object(setup.check, 'everything', return_value=off), \
                mock.patch.object(setup.check, 'private_address', return_value={'state': 'working', 'text': 'https://studio'}), \
                mock.patch.multiple(setup, _own_code=list, prepare=lambda *_: types.SimpleNamespace(id='1', same=True, new_window=False, rows=[], notes=[], answers=answers), checked=mock.DEFAULT), \
                mock.patch.object(setup.services, 'insist'), mock.patch.multiple(self.way, server=None, _listen=mock.DEFAULT, _open=mock.DEFAULT, _phone=mock.DEFAULT, _allow=mock.DEFAULT, _question=mock.DEFAULT) as did, \
                mock.patch.object(self.way, '_next', side_effect=[{'do': 'keep'}, {'do': 'finish'}]):
            setup._write_answers(answers)
            setup.changes.remember({**setup.changes.journal(), 'unfinished': True})
            finder = types.SimpleNamespace(old=answers, log=setup.changes.journal(), listed=set(), both=dict, saved=lambda: answers, tailscale=dict, projects=list, agents=list, computers=list,
                                           devices=lambda: [{'id': '100.64.0.2', 'name': 'phone', 'system': 'iOS'}])
            setup._set_up(self.way, finder)
            self.assertEqual([one['text'] for one in self.way.state['missing']], ['private address: It is not there.', 'answers: It is not there.'])
            self.assertTrue(did['_phone'].called and did['_allow'].called and did['_question'].called)
            self.assertNotIn('unfinished', setup.changes.journal())

    def test_back_ends_the_code_that_was_shown_and_no_newer_one(self):
        said, left, here, phone = io.StringIO(), [], 'https://garden.example.ts.net', page.phone
        last = lambda: re.findall(r'\d{4} \d{4}', said.getvalue())[-1]

        def back(newer=False):
            newer and phone._new_code('other')  # `bld phone add` in another terminal.
            self.way._back()

        def tried():
            left.append(phone.pair(last(), here).get('left', 'paired'))
        steps = iter([lambda: {'do': 'code'}, back, tried, lambda: {'do': 'code'}, lambda: back(True), tried, lambda: {'do': 'skip'}])
        new = phone._new_code

        def late(name):  # `back` comes while the code is made.
            self.way._back()
            return new(name)
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home), mock.patch.object(page, 'MAC', True), mock.patch.multiple(phone, ROUNDS=1, _prove_owner=mock.DEFAULT, _shown={}), \
                mock.patch.object(setup, 'insist_for_code'), mock.patch.object(self.way, '_reply'), mock.patch.object(self.way, '_next', lambda _: next(steps)()), contextlib.redirect_stdout(said):
            self.assertFalse(self.way._phone({'name': 'phone', 'system': 'iOS'}, here))
            steps = iter([lambda: {'do': 'code'}, lambda: None, tried, lambda: {'do': 'skip'}])
            with mock.patch.object(phone, '_new_code', late):
                self.way._phone({'name': 'phone', 'system': 'iOS'}, here)
        self.assertEqual((left, said.getvalue().count('It works no more')), ([0, 'paired', 0], 2))

    def test_back_before_the_password_gives_no_code(self):
        def proved(*_):
            with self.way.lock:
                self.way._back()
        with mock.patch.object(setup, 'insist_for_code'), mock.patch.multiple(page.phone, _live=list, _prove_owner=proved, _new_code=mock.DEFAULT) as fake:
            self.way._code('anns-iphone')
        fake['_new_code'].assert_not_called()
        self.assertEqual((self.way.state['screen'], self.way.state['terminal']), ('open', None))

    def test_the_fleet_comes_in_one_after_the_other_and_later_leads_to_the_next(self):
        """One line at a time: a new one only for the computer whose turn it is, and a click during the look by ssh waits for its end."""
        names, clicks, seen, asked, refusals = ['garden-box', 'attic-box', 'shed-box'], iter([('line', 'attic-box'), ('line', 'garden-box'), ('skip', None), ('skip', None)]), [], [], []

        def click(kind, computer):
            body = json.dumps({'do': kind, 'rev': self.way.state['rev'], **({'computer': computer} if computer else {})})
            try:
                self.way.do(self.way.secret, body)
            except page.store.Refused as refused:
                refusals.append(refused.code)  # From a thread of its own, so its place among the lines is not fixed.

        def finish(name):
            asked.append(name)
            if name == 'shed-box':
                return True
            threading.Thread(target=click, args=next(clicks)).start()
            while not self.way.click:
                time.sleep(0.01)
            return False

        def invite(name):
            seen.append(name)
            return {'name': name, 'line': f'./bld join studio {len(seen)}', 'until': time.time() + 60}
        self.way._open()
        self.enter(self.way.key)
        known = [{'name': 'cellar-box', 'state': 'off'}, {'name': 'attic-box', 'state': 'waiting'}]
        fleet = {'fleet': [{'id': name, 'ssh': name} for name in ['cellar-box', *names]]}
        with mock.patch.multiple(page.computers, create=True, known=lambda: known, invite=invite, finish=finish):
            self.assertEqual(self.way._not_in(fleet), names)
            ending = threading.Timer(1, click, ('skip', None))
            ending.start()
            self.way._crew(fleet, names)
        self.way._reply()
        ending.join()
        self.assertEqual((seen, refusals, asked), (['garden-box', 'garden-box', 'attic-box', 'shed-box'], ['not_now'], ['garden-box'] * 3 + ['attic-box', 'shed-box']))
        self.assertEqual([one['is'] for one in self.way.state['crew']], ['in', 'waiting', 'waiting', 'in'])
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'page', 'setup.js'), encoding='utf-8') as file:
            self.assertRegex(file.read(), r'When setup is done, run this here[^<]*</p>\$\{cmd\(`bld computers add')  # Until then setup's lock refuses it.

    def test_a_wrong_computer_is_named_before_it_gets_a_new_line(self):
        known, seen, box = [{'name': 'garden-box', 'state': 'wrong'}], [], {'id': 'garden-box', 'ssh': 'garden-box'}
        clicks = iter([{'do': 'line', 'computer': 'garden-box'}, {'do': 'skip'}])

        def click(*_):
            seen.append((self.way.state['crew'][0]['is'], (self.way.state['error'] or {}).get('text')))
            return next(clicks)
        with mock.patch.multiple(page.computers, known=lambda: known, trouble=lambda name: 'Another one answers. Then run: bld computers add garden-box', invite=lambda name: {'line': 'x', 'until': time.time() + 60}), \
                mock.patch.object(self.way, '_next', click):
            self.assertEqual(self.way._not_in({'fleet': [box]}), ['garden-box'])
            self.way._crew({'fleet': [box]}, ['garden-box'])
        self.assertEqual(seen, [('over', page.WRONG.replace(r'\1', 'garden-box')), ('waiting', None)])

    @unittest.skipUnless(shutil.which('node'), 'The window needs Node, and so does this test.')
    def test_a_refusal_does_not_cover_the_row_it_names(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'page', 'setup.js'), encoding='utf-8') as file:
            text = file.read()
        self.assertRegex(text, r'S\.said = got\.said\.text [^}]*}\n  draw\(\)\n  uncover\(S\.said\)')
        run = """
            const moved = [], style = { bottom: '88px' }, $ = () => ({ offsetHeight: 263 }), getComputedStyle = () => style
            const row = (value) => ({ value, closest: () => ({ style: {}, scrollIntoView(how) { moved.push([value, this.style.scrollMarginBottom, how.block, how.behavior]) } }) })
            const document = { querySelectorAll: (q) => q === '[data-tick="devices"]:checked' ? ['phone', '100.64.0.7', '100.64.0.70', '100.64.0.8'].map(row) : [] }
            for (const said of ['100.64.0.8, 100.64.0.70 is this computer.', 'Take its tick away where you chose your phones.', '100.64.0.9 is cellar.', '']) uncover(said)
            style.bottom = 'auto'
            uncover('100.64.0.7 is cellar.')
            console.log(JSON.stringify(moved))"""
        function = text[text.index('function uncover('):].partition('\n}\n')[0] + '\n}\n'
        done = subprocess.run(['node', '-e', function + run], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout.strip(), '[["100.64.0.70","363px","nearest","instant"],["100.64.0.7","12px","nearest","instant"]]', done.stderr)

    def test_what_the_terminal_says_to_run_is_a_click_on_the_page(self):
        status = {'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.1'], 'UserID': 1}, 'Peer': {'a': {'DNSName': 'garden-box.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.3'], 'UserID': 1}}}
        old, garden = {'devices': [], 'fleet': []}, {'fleet': [{'id': '100.64.0.3', 'ssh': 'garden-box'}]}
        with mock.patch.object(setup.check, 'tailscale', return_value=status), mock.patch.object(setup, '_others', lambda: ['garden-box']), \
                mock.patch.object(setup, '_answers', lambda: {'devices': ['100.64.0.3']}), mock.patch.object(setup, 'window_devices', lambda: []), mock.patch.object(page.computers, 'address', side_effect=['100.64.0.3', '100.64.0.3', None]), \
                mock.patch.dict(os.environ, BLD_HOME=os.path.dirname(os.path.dirname(page.__file__)) + '/bld'), mock.patch.object(setup.changes.fcntl, 'flock', side_effect=BlockingIOError):
            refused = {}
            for name, do in (('mine', lambda: setup._fleet({}, old, ['100.64.0.1'], status)), ('both', lambda: setup._fleet(garden, old, ['100.64.0.3'], status)), ('window', lambda: setup._fleet({}, old, ['100.64.0.3'], status)),
                             ('added', lambda: page.computers._is_device('garden-box')), ('silent', lambda: setup._fleet({}, old, ['100.64.0.4'], status)), ('busy', lambda: setup.changes.alone().__enter__()),
                             ('wrong', lambda: page.computers.finish('garden-box'))):
                with mock.patch.object(page.computers, '_read', return_value={'wrong': True}), self.assertRaises(page.store.Refused) as caught:
                    do()
                refused[name] = caught.exception
        used = set()
        for name, one in refused.items():
            found = [i for i, (code, end, _) in enumerate(page.HERE) if code == one.code and page.re.search(end + r'\Z', str(one))]
            said = json.loads(page._refusal(one))['text']
            self.assertEqual((len(found), page._error(one)['text']), (1, said), name)
            self.assertNotRegex(said, 'with: bld setup|in bld setup|run this again|run again', name)
            if name != 'wrong':  # The rule itself is not touched.
                self.assertTrue(said.startswith(str(one)[:page.re.search(page.HERE[found[0]][1] + r'\Z', str(one)).start()]), name)
            used.update(found)
            other = page.store.Refused(one.code, str(one) + ' And more.')
            self.assertEqual(page._error(other)['text'], str(other))
        self.assertEqual(used, set(range(len(page.HERE))))
        self.way.finder = setup.Finder({}, {})
        self.way.trouble(page.store.Refused('changed', 'Something changed meanwhile. Run this again.'))
        self.assertRegex(self.way.state['trouble']['text'], r'Run again: (\./)?bld setup\Z')

    def test_a_line_that_was_refused_has_a_reason_and_one_that_ran_out_has_none(self):
        clicks, seen = iter([{'do': 'line', 'computer': 'garden-box'}, None, {'do': 'skip'}]), []

        def click(_, meanwhile=None):
            seen.append((self.way.state['crew'][0]['is'], (self.way.state['error'] or {}).get('code')))
            if meanwhile:
                meanwhile()
            return next(clicks)
        lines = mock.Mock(side_effect=[page.store.Refused('agents_there', 'ssh does not say where it is.'), {'line': 'x', 'until': time.time() - 1}])
        with mock.patch.multiple(page.computers, known=lambda: [], invite=lines, finish=lambda name: False), mock.patch.object(self.way, '_next', click):
            self.way._crew({'fleet': [{'id': '100.64.0.3', 'ssh': 'garden-box'}]}, ['garden-box'])
        self.assertEqual(seen, [('over', 'agents_there'), ('waiting', None), ('over', None)])
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'page', 'setup.js'), encoding='utf-8') as file:
            self.assertRegex(file.read(), "wrong [?] 'Another computer answered.' : trouble [?] html`No line for .* yet.` : over [?] 'That line is over.'")

    def test_a_new_line_is_refused_for_a_computer_that_became_a_device(self):
        status = {'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.1']}, 'Peer': {'a': {'DNSName': 'garden-box.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.3']}}}
        locked, look = [], page.computers._is_device
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home + '/bld'), mock.patch.object(setup.check, 'tailscale', return_value=status), \
                mock.patch.multiple(page.computers, _this=lambda: 'studio', address=lambda name: name, _is_device=lambda name: locked.append(setup.changes._alone) or look(name)), \
                mock.patch.object(self.way, '_next', side_effect=lambda *_: next(turns)):
            os.mkdir(home + '/bld', 0o700)

            def turn():  # The first line comes. Then the computer becomes a device, and the person asks for a new line.
                seen.append(self.way.state['crew'][0]['is'])
                os.unlink(home + '/bld/computers/garden-box.json')
                setup.changes.write(home + '/bld/settings.json', '{"devices": ["100.64.0.3"]}')
                yield {'do': 'line', 'computer': 'garden-box'}
                seen.append((self.way.state['crew'][0]['is'], self.way.state['error']['code'], os.path.exists(home + '/bld/computers/garden-box.json')))
                yield {'do': 'skip'}
            seen, turns = [], turn()
            self.way._crew({'fleet': [{'id': '100.64.0.3', 'ssh': 'garden-box'}]}, ['garden-box'])
        self.assertEqual((seen, locked), (['waiting', ('over', 'agents_there', False)], [True, True]))

    def test_the_page_says_when_bld_cannot_see_whether_a_new_device_is_a_computer_of_the_window(self):
        status = {'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.1']}, 'Peer': {'a': {'DNSName': 'phone.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.4']}}}
        answers = {'projects': [], 'agents': [], 'devices': ['100.64.0.4'], 'owner': 'you@example.com', 'port': 1, 'https': 2, 'allow': False, 'skills': False}
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, BLD_HOME=home + '/bld', HOME=home), mock.patch.object(setup.check, 'tailscale', return_value=status), \
                mock.patch.multiple(setup, _release=lambda: ('/window', 'a' * 40), _plan=lambda *_: ([], []), _skill_links=lambda *_: ([], []), _home_links=lambda *_: {}, _home_differs=lambda *_: False), \
                mock.patch.object(setup.services, 'lingers', return_value=True), mock.patch.object(page.computers, 'address', return_value='192.168.0.7'):
            os.makedirs(home + '/bld/computers', 0o700)
            setup.changes.write(home + '/bld/computers/garden.json', '{}')
            for old, says in ({}, True), (answers, False):
                made = setup.prepare(answers, {}, old)
                self.way._to_terminal(made, 'password')
                self.way._open()
                self.pass_ = {'X_Bld': self.enter(self.way.key)['secret']}
                shown = json.loads(self.ask('GET', '/state')[1])['terminal']['lines']
                line = 'Is one of these devices garden? bld cannot tell.'
                self.assertEqual((line in shown, line in made.summary), (says, says))

    def test_a_phone_that_tailscale_does_not_show_is_one_row_and_goes_with_both_addresses(self):
        phone, laptop, lone = ['100.64.0.4', 'fd7a:115c:a1e0::4'], ['100.64.0.5', 'fd7a:115c:a1e0::5'], ['100.64.0.6']
        finder = setup.Finder({'projects': [], 'agents': [], 'devices': phone + laptop + lone, 'allow': True, 'skills': True}, {})
        me = {'UserID': 1, 'OS': 'iOS'}
        listed = {'Self': me, 'Peer': {'x': {**me, 'DNSName': 'phone.tail1.ts.net.', 'TailscaleIPs': phone}}}
        for status, names in (({}, [' and '.join(phone), ' and '.join(laptop), *lone]), (listed, ['phone', ' and '.join(laptop), *lone])):
            with mock.patch.object(setup.check, 'tailscale', return_value=status):
                saved, rows = finder.saved()['devices'], finder.devices()
            self.assertEqual(([one['name'] for one in rows], [one['id'] for one in rows]), (names, saved))
            self.assertEqual(finder.both({'devices': [saved[0], lone[0]]})['devices'], (phone if not status else phone[:1]) + lone)  # Without the laptop both of its addresses go.
            self.assertEqual(finder.off([saved[0], lone[0]]), laptop)  # A ticked row keeps both of its addresses, and the other loses both.
        with mock.patch.object(setup.check, 'tailscale', return_value={}), mock.patch.object(setup, '_let_in_now', return_value=phone[1:]):
            self.assertEqual((setup.Finder(finder.old, {}).saved()['devices'], len(setup.Finder(finder.old, {}).devices())), (phone[1:], 4))  # One that was taken off does not come back with the other.

    def test_two_devices_that_tailscale_named_apart_are_never_one_row_and_an_unticked_one_stays_out(self):
        me = {'UserID': 1, 'OS': 'iOS'}
        named = {'Self': me, 'Peer': {name: {**me, 'DNSName': name + '.tail1.ts.net.', 'TailscaleIPs': there} for name, there in (
            ('phone', ['100.64.0.4', 'fd7a:115c:a1e0::4']), ('laptop', ['100.64.0.5', 'fd7a:115c:a1e0::5']))}}
        finder = setup.Finder({'projects': [], 'agents': [], 'devices': ['100.64.0.4', 'fd7a:115c:a1e0::5'], 'allow': True, 'skills': True}, {})
        with mock.patch.object(setup.check, 'tailscale', side_effect=[named, named, {}]):
            self.assertEqual((finder.saved()['devices'], [one['name'] for one in finder.devices()]), (['100.64.0.4', '100.64.0.5'], ['phone', 'laptop']))
            ticked = ['100.64.0.4']  # The laptop is unticked, and then the page looks again.
            self.assertEqual([(one['name'], one['id'] in ticked) for one in finder.devices()], [('100.64.0.4', True), ('fd7a:115c:a1e0::5', False)])
        self.assertEqual(finder.both({'devices': ticked})['devices'], ticked)

    def test_a_listed_folder_counts_only_where_it_was(self):
        with tempfile.TemporaryDirectory() as home:
            garden, way = os.path.join(os.path.realpath(home), 'garden'), os.path.join(home, 'way')
            os.mkdir(garden)
            os.symlink(garden, way)
            self.way.finder = setup.Finder({'projects': [{'folder': way}], 'agents': [], 'devices': [], 'allow': True, 'skills': True}, {})
            with mock.patch.object(setup.check, 'tailscale', return_value={}):
                self.way.finder.saved()
            self.assertEqual(self.way._given({'projects': [way, garden]})['projects'], [garden])
            os.rmdir(garden)
            os.symlink('/etc', garden)
            for one in (way, garden, '/etc'):
                with self.assertRaises(setup.store.Refused):
                    self.way._given({'projects': [one]})
