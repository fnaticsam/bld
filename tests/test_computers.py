import argparse, contextlib, errno, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, time, types, unittest
from unittest import mock
import tests  # The guard, before all of bld.
from bldlib import caller, changes, check, computers, heard, setup, store


class Computers(unittest.TestCase):
    def setUp(self):
        self.real_ask = computers._ask
        self.said = {}  # What each computer answers. One that is missing does not answer.
        for context in (mock.patch.dict(os.environ, BLD_HOME=tempfile.mkdtemp()), mock.patch.object(caller, 'who', return_value='window', create=True),
                        mock.patch.object(computers.lanes, '_host_now', return_value='studio-mac'), mock.patch.object(computers, '_ask', side_effect=self.ask)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        [computers._write({'key': 'a' * 64}, name + '.json') for name in ('garden-box', 'shop-box')]

    def ask(self, name, do, args=(), *_, **__):
        if name not in self.said:
            raise computers.NoAnswer('silent')
        return self.said[name].get(do, {})

    def test_the_last_look_at_a_key_asks_the_other_computer_with_the_words_that_every_bld_knows(self):
        from bldlib import owner, questions
        key, asked = '00000000-0000-4000-8000-000000000001', []
        computers.note(key, 'garden-box')

        def ask(name, do, args, **_):
            asked.append((name, do, *args))
            return {'v': 1, 'id': 'm-1', 'state': 'sent', 'admission': 'admitted'}
        with mock.patch.object(computers, '_ask', ask), mock.patch('builtins.print') as said:
            owner.window(['close', '--key', key, '--actor', 'a'])
            questions.for_window(['close-key', 'a', key])
        self.assertEqual(asked, [('garden-box', 'look', 'status', '--key', key), ('garden-box', 'look', 'admission', 'a', key)])
        self.assertEqual([json.loads(one[0][0]) for one in said.call_args_list], [{'v': 1, 'id': 'm-1', 'state': 'sent'}, {'v': 2, 'admission': 'admitted'}])

    def test_a_look_that_fails_never_says_that_nothing_was_done_with_what_was_sent_before(self):
        key = '00000000-0000-4000-8000-000000000001'
        computers.note(key, 'garden-box')
        for why, last in ('storage', "cannot write in bld's folder."), ('unsafe_folder', 'Run there: bld check'), ('stuck', 'then try again.'):
            with mock.patch.object(computers, '_ask', side_effect=computers.NoAnswer(why)):
                text = computers.question(['admission', 'a', key], None)['text']
            self.assertTrue(text.startswith('Not confirmed: bld cannot tell whether it arrived on garden-box.') and text.endswith(last), text)
            self.assertNotIn('othing was done', text)

    def test_a_name_is_refused_and_never_changed(self):
        computers.fit('garden-box')
        for name in ('studio', 'studio-mac', 'garden.example', 'Garden', '-x', 'other', ''):
            with self.assertRaises(store.Refused) as found:
                computers.fit(name)
            self.assertIn('\nHost ', str(found.exception))

    def test_two_names_never_share_a_connection(self):
        with mock.patch.object(computers, 'SOCKET', 300):
            found = [computers._ssh(name) for name in ('garden-box', 'shop-box')]
        paths = [next(word for word in one if word.startswith('ControlPath=')) for one in found]
        # ssh makes the same of %C for both when they stand behind one address, so what is before it must differ.
        self.assertEqual((len({path[:-2] for path in paths}), {path[-2:] for path in paths}, 'ForwardAgent=no' in found[0]), (2, {'%C'}, True))
        with mock.patch.object(computers, 'SOCKET', 50):
            self.assertIn('ControlPath=none', computers._ssh('garden-box'))

    def test_a_computer_counts_as_silent_after_a_minute_not_before(self):
        self.said['garden-box'] = {'list': {'lanes': [{'id': 'l-1', 'name': 'beds'}, {'id': 'l-2', 'name': '\u202e'}, {'id': 'l-3', 'name': 'half \ud800'}]}, 'cards': {'cards': [
            {'qid': 'x:ask:' + 'A' * 26, 'lane': 'beds', 'opened_at': '2026-12-26T10:00:00.000Z', 'delivery': 'ready', 'revision': 'b' * 64, 'questions': [
                {'question': 'Now?', 'options': [{'label': 'Yes', 'description': ''}]}]}]}}
        now, seen = time.time(), []
        for later in (0, 59, 61):
            with mock.patch.object(computers.time, 'time', return_value=now + later):
                feed, cards = computers.feed({'stale': [], 'hosts': {}, 'lanes': []}), computers.cards({'cards': []})
            seen.append(([row['id'] for row in feed['lanes']], feed['stale'], cards['cards'][0]['delivery']))
            self.said.clear()
        self.assertEqual(seen, [(['garden-box:l-1'], [], 'ready')] * 2 + [(['garden-box:l-1'], ['garden-box'], 'terminal')])

    def test_only_the_noted_computer_says_what_became_of_an_answer(self):
        key, sent = '00000000-0000-4000-8000-000000000001', {'result': 'queued', 'id': 'i'}
        self.said = {'garden-box': {'send': sent, 'look': {'id': None, 'state': 'unknown', 'stamp': int(time.time()) + 60}}, 'shop-box': {'look': {'id': 'i', 'state': 'read'}}}
        asked = argparse.Namespace(verb='send', actor='a', lane='garden-box:l-1', session='s', key=key, prompt=None, permission=None, revision=None, approves=None,
                                   confirmed=False, forwarded=False)
        computers._shown('garden-box', 'sessions', computers._of('garden-box'), ['s'])
        with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))), mock.patch.object(computers, 'note', side_effect=store.Refused('storage', '')):
            self.assertRaises(store.Refused, computers.message, asked, None)
        computers._ask.assert_not_called()
        with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))):
            self.assertEqual(computers.message(asked, None)['result'], 'queued')
        with open(computers._path('keys', key), 'a') as file:
            file.write(f' {int(time.time())}')  # As `_talk` does.
        asked.verb = 'status'
        self.assertIsNone(computers.message(asked, None)['id'])

    def test_a_refusal_of_a_second_try_says_nothing_about_the_first(self):
        key, reads = '00000000-0000-4000-8000-000000000001', []
        asked = argparse.Namespace(verb='send', actor='a', lane='garden-box:l-1', session='s', key=key, prompt=None, permission=None, revision=None, approves=None,
                                   confirmed=False, forwarded=False)
        shown = mock.patch.object(computers, '_shown', return_value=('s', 'q'), create=True)
        shown.start()
        self.addCleanup(shown.stop)
        for why in ('silent', 'stuck'):  # The first one can still be under way there.
            with mock.patch.object(computers, '_ask', side_effect=computers.NoAnswer(why)), mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))):
                reads.append((computers.message(asked, None)['result'], computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key[:-1] + '2', 'actor': 'a'})).get('error')))
        self.assertEqual(reads, [('unknown', 'unavailable')] * 2)
        with mock.patch.object(computers, '_ask', side_effect=computers.NoAnswer('stuck')):
            self.assertEqual(computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key[:-1] + '3', 'actor': 'a'}))['code'], 'stuck')  # A first one is refused for good.

    def test_a_note_that_is_empty_or_cut_off_never_reads_as_nothing_arrived(self):
        key, own = '00000000-0000-4000-8000-000000000001', lambda: {'v': 2, 'id': None, 'admission': 'not_admitted'}  # What this computer itself knows.
        self.said['garden-box'] = {'look': {'id': None, 'state': 'unknown', 'admission': 'not_admitted', 'stamp': int(time.time()) + 60}}
        whole, reads = f'garden-box {computers._of("garden-box")} {int(time.time())}', []
        shown = mock.patch.object(computers, '_shown', return_value=('s', 'q'))
        shown.start()
        self.addCleanup(shown.stop)
        computers.note(key, 'garden-box')
        for note in (whole, '', whole[:5], whole[:10], whole.rpartition(' ')[0], whole[:-5], '\xff\xfe ' + whole, whole + ' \xff'):
            with open(computers._path('keys', key), 'wb') as file:
                file.write(note.encode('latin-1'))
            sure = (computers.message(argparse.Namespace(verb='status', key=key), own).get('id', ''), computers.question(['admission', 'a', key], own).get('admission'))
            again = computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'}))
            reads.append((sure, again.get('error')))
        self.assertEqual(reads, [((None, 'not_admitted'), 'unavailable')] + [(('', None), 'unavailable')] * 7)

    def test_nothing_goes_out_before_the_note_of_it_is_on_the_disk(self):
        done, full = [], []

        def disk(file):
            if full:
                raise OSError(28, 'No space left on device')
            done.append('folder' if os.fstat(file).st_mode & 0o40000 else 'note')
        with mock.patch.object(computers, '_ask', self.real_ask), mock.patch.object(computers, '_shown', return_value=('s', 'q')), mock.patch.object(computers, '_to_disk', disk), \
                mock.patch.object(computers, '_run', side_effect=lambda *_: done.append('sent') or (b'', '', -9)):
            answer = lambda number: computers._answer('garden-box', store.as_json({'qid': 'q', 'key': f'00000000-0000-4000-8000-00000000000{number}', 'actor': 'a'}))
            answer(1)
            self.assertEqual(done, ['note', 'folder', 'sent'])
            full.append(True)
            self.assertIn('an earlier try may have arrived', answer(1)['text'])
            with self.assertRaises(store.Refused) as found:
                answer(2)
        self.assertEqual((str(found.exception), done), (computers.CANNOT_WRITE, ['note', 'folder', 'sent']))

    def test_a_disk_that_cannot_force_a_folder_still_sends_and_one_that_fails_does_not(self):
        reads, real = [], os.fsync
        for number, (code, both) in enumerate(((errno.EINVAL, False), (errno.ENOTSUP, False), (errno.EIO, False), (errno.EINVAL, True))):
            def fsync(file):
                if both or os.fstat(file).st_mode & 0o40000:
                    raise OSError(code, 'no')
                real(file)
            with mock.patch.object(computers, '_ask', self.real_ask), mock.patch.object(computers, '_shown', return_value=('s', 'q')), mock.patch.object(computers, '_run', return_value=(b'', '', -9)) as run, \
                    mock.patch.object(computers.fcntl, 'F_FULLFSYNC', None, create=True), mock.patch.object(os, 'fsync', fsync), contextlib.suppress(store.Refused):
                computers._answer('garden-box', store.as_json({'qid': 'q', 'key': f'00000000-0000-4000-8000-00000000000{number}', 'actor': 'a'}))
            reads.append(run.called)
        self.assertEqual(reads, [True, True, False, False])

    def test_what_was_refused_before_it_went_out_leaves_no_note_of_its_key(self):
        key, own = '00000000-0000-4000-8000-00000000000', {'v': 1, 'id': None, 'state': 'unknown'}
        asked = argparse.Namespace(verb='send', actor='a', lane='garden-box:l-1', session='s', key=key + '1', prompt=None, permission=None, revision=None, approves=None,
                                   confirmed=False, forwarded=False)
        with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))), self.assertRaises(store.Refused):
            computers.message(asked, None)
        self.assertEqual(computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key + '2', 'actor': 'a'}))['code'], 'not_read')
        self.assertEqual([computers.holder(key + one) for one in '12'], [None, None])  # Else the next try would count as a second one.
        asked.verb = 'status'
        self.assertEqual(computers.message(asked, lambda: own), own)  # This computer knows by itself that nothing went out.
        computers._ask.assert_not_called()

    def test_a_second_try_that_is_refused_there_leaves_open_what_became_of_the_first(self):
        no = {'v': 1, 'result': 'refused', 'code': 'switched_off'}
        self.said['garden-box'] = {'send': no, 'answer': {**no, 'decision': 'refused'}}
        for kind, one in (('sessions', 's'), ('asked', 'q')):
            computers._shown('garden-box', kind, computers._of('garden-box'), [one])
        for number, about in enumerate(({}, {'prompt': 'i', 'revision': 'r'}, {'permission': 'i', 'revision': 'r'}, None)):
            key, reads = f'00000000-0000-4000-8000-00000000000{number}', []
            for _ in range(2):
                asked = argparse.Namespace(**{**dict.fromkeys(('prompt', 'permission', 'revision', 'approves', 'confirmed', 'forwarded')), 'verb': 'send', 'actor': 'a',
                                              'lane': 'garden-box:l-1', 'session': 's', 'key': key, **(about or {})})
                with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))):
                    try:
                        said = computers.message(asked, None) if about is not None else computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'}))
                        reads.append(said.get('code') or said.get('reason') or said['text'])
                    except store.Refused as error:
                        reads.append(error.code)
            self.assertEqual((reads[0], reads[1][:14]), ('switched_off' if about is None else 'off_there', 'Not confirmed:'))

    def test_a_refused_first_try_says_it_did_not_reach_the_lane_and_a_look_never_does(self):
        asked = argparse.Namespace(**{**dict.fromkeys(('prompt', 'permission', 'revision', 'approves', 'confirmed', 'forwarded')), 'verb': 'send', 'actor': 'a', 'lane': 'garden-box:l-1', 'session': 's'})
        with mock.patch.object(computers, '_shown', return_value=('s', 'q')):
            for number, code in enumerate(('forbidden', 'clock', 'other_version', 'invalid_request', 'not_allowed')):
                key, texts = f'00000000-0000-4000-8000-000000000{number}', []
                there = {'send': {'result': 'refused', 'code': code}, 'answer': {'decision': 'refused', 'code': code}}
                for way, ask in enumerate((mock.Mock(side_effect=computers.NoAnswer(code)), lambda name, do, *_, **__: there[do])):  # Before the work over there, and in it.
                    asked.key = f'{key}{way}1'
                    with mock.patch.object(computers, '_ask', ask), mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))), self.assertRaises(store.Refused) as found:
                        computers.message(asked, None)
                    self.assertEqual(found.exception.code == 'shut_out', code == 'forbidden')
                    with mock.patch.object(computers, '_ask', ask):
                        texts += str(found.exception), computers._answer('garden-box', store.as_json({'qid': 'q', 'key': f'{key}{way}2', 'actor': 'a'}))['text']
                self.assertEqual([one.startswith('This did not reach the lane. ') or code in ('clock', 'other_version') and way > 1 for way, one in enumerate(texts)], [True] * 4)
                with mock.patch.object(computers, '_ask', return_value={'error': 'invalid_request'}):
                    self.assertIn('reach', computers._answer('garden-box', store.as_json({'qid': 'q', 'key': f'{key}21', 'actor': 'a'}))['text'])
                with mock.patch.object(computers, '_ask', side_effect=computers.NoAnswer(code)):
                    self.assertNotIn('reach', computers.question(['admission', 'a', f'{key}02'], None)['text'])

    def test_nothing_arrived_is_believed_only_when_no_send_carries_a_later_time_than_the_look(self):
        clock, there, meanwhile, now = [0], [0], [], time.time()

        def run(name, data, _):  # Every send hangs there, and nothing is stored yet.
            asked = json.loads(data.partition(b'\n')[2])
            if asked['do'] != 'look':
                return b'', '', -9
            if abs(int(time.time()) + there[0] - asked['at']) > 120:
                return b'bld1\n' + store.as_json({'refused': 'clock', 'now': int(time.time()) + there[0]}).encode(), '', 0
            [send() for send in meanwhile]
            return b'bld1\n{"said": {"id": null, "state": "unknown", "admission": "not_admitted"}}', '', 0
        for mocked in (mock.patch.object(computers, '_ask', self.real_ask), mock.patch.object(computers, '_run', run), mock.patch.object(computers, '_shown', return_value=('s', 'q')),
                       mock.patch.object(computers.time, 'time', lambda: now + clock[0])):
            mocked.start()
            self.addCleanup(mocked.stop)
        for number, about in enumerate(({}, {'permission': 'i', 'revision': 'r'}, None)):
            for case, (sends, look, off, during, sure) in enumerate((
                    ([0], 0, 0, None, True), ([0, 5], 9, -200, None, True), ([0], 200, -300, None, False), ([0], 400, -300, None, True),  # Known before, or learned with the look.
                    ([0], -60, 0, None, False), ([0, -60], -60, 0, None, False), ([0, 60], 0, 0, None, False), ([0], 1, -121, None, False), ([0], 1, 0, 2, False))):
                key = f'00000000-0000-4000-8000-0000000000{number}{case}'

                def send(at):
                    clock[0] = at
                    with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))):
                        return computers.message(argparse.Namespace(**{**dict.fromkeys(('prompt', 'permission', 'revision', 'approves', 'confirmed', 'forwarded')), 'verb': 'send', 'actor': 'a',
                            'lane': 'garden-box:l-1', 'session': 's', 'key': key, **about}), None) if about is not None else computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'}))
                computers._state('garden-box', ahead=off if sure else None)
                [send(at) for at in sends]
                clock[0], there[0], meanwhile[:] = look, off, [lambda: send(during)] if during else []
                said = computers._look('garden-box', 'admission', ['a', key]) if about is None else computers.message(argparse.Namespace(verb='status', key=key), None)
                self.assertEqual('admission' in said or 'id' in said, sure, (number, case, said))

    def test_once_that_computer_can_have_forgotten_it_nothing_is_said_for_sure_whatever_this_clock_says(self):
        day, there, wrong, start = 86400, [0], [0], time.time()

        def run(name, data, _):  # Every answer to a send is lost, and later nothing is there any more.
            asked = json.loads(data.partition(b'\n')[2])
            if abs(there[0] - asked['at']) > 120:
                return b'bld1\n' + store.as_json({'refused': 'clock', 'now': int(there[0])}).encode(), '', 0
            return (b'bld1\n{"said": {"id": null, "state": "unknown", "admission": "not_admitted"}}', '', 0) if asked['do'] == 'look' else (b'', '', -9)
        with mock.patch.object(computers, '_ask', self.real_ask), mock.patch.object(computers, '_run', run), mock.patch.object(computers, '_shown', return_value=('s', 'q')), \
                mock.patch.object(computers.time, 'time', lambda: there[0] + wrong[0]):
            for number, (sends, late) in enumerate((  # The day of each try and how wrong this clock is then, in days, and how wrong it is at the look.
                    ([(0, 0)], 0), ([(0, -3)], -3), ([(0, 3)], 3), ([(0, 0)], -31), ([(0, 0)], 31), ([(0, 10)], 0), ([(0, -10)], 0), ([(0, 0), (20, 0)], 0), ([(0, -3), (20, 3)], -3))):
                for answers in False, True:
                    key = f'00000000-0000-4000-8000-0000000001{number}{int(answers)}'
                    computers._state('garden-box', ahead=None)
                    for at, off in sends:
                        there[0], wrong[0] = start + at * day, off * day
                        with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))):
                            computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'})) if answers else computers.message(argparse.Namespace(
                                **{**dict.fromkeys(('prompt', 'permission', 'revision', 'approves', 'confirmed', 'forwarded')), 'verb': 'send', 'actor': 'a', 'lane': 'garden-box:l-1', 'session': 's', 'key': key}), None)
                    for days in 28, 30, 45:
                        there[0], wrong[0] = start + days * day, late * day
                        said = computers._look('garden-box', 'admission', ['a', key]) if answers else computers.message(argparse.Namespace(verb='status', key=key), None)
                        self.assertEqual('admission' in said or 'id' in said, days == 28, (sends, late, answers, days, said))

    def test_a_second_try_never_reads_as_refused_when_its_computer_is_gone_or_answers_with_an_error(self):
        no, there = store.Refused('lane_gone', 'That session has ended.'), [computers.NoAnswer('silent')]

        def ask(*_, **__):
            if isinstance(there[0], Exception):
                raise there[0]
            return there[0]

        def send(number):
            key, reads = f'00000000-0000-4000-8000-000000000{number}', []
            for about in ({}, {'prompt': 'i', 'revision': 'r'}, {'permission': 'i', 'revision': 'r'}):
                asked = argparse.Namespace(**{**dict.fromkeys(('prompt', 'permission', 'revision', 'approves', 'confirmed', 'forwarded')), 'verb': 'send', 'actor': 'a',
                                              'lane': 'garden-box:l-1', 'session': 's', 'key': f'{key}{len(reads)}1', **about})
                with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))):
                    reads.append(computers.message(asked, mock.Mock(side_effect=no))['result'])
            given = store.as_json({'qid': 'garden-box:ask:' + '0' * 26, 'key': key + '91', 'actor': 'a'})
            with mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(given.encode()))):
                return reads + [computers.question(['answer'], mock.Mock(side_effect=no))['error']]
        unsure = ['unknown'] * 3 + ['unavailable']
        with mock.patch.object(computers, '_ask', ask), mock.patch.object(computers, '_shown', return_value=('s', 'garden-box:ask:' + '0' * 26)):
            self.assertEqual(send(1), unsure)
            there[0] = {'result': 'refused', 'code': 'invalid_request', 'error': 'invalid_request'}
            self.assertEqual(send(1), unsure)
            for name in ('garden-box', 'shop-box'):  # Taken off, or another computer answers for it. At last none is left.
                computers._write({'key': None}, name + '.json')
                self.assertEqual(send(1), unsure)
            self.assertRaises(store.Refused, send, 2)  # Never sent before: this computer's own word stands.

    def test_a_jump_of_the_clock_takes_no_note_away_and_after_thirty_days_nothing_is_said_for_sure(self):
        keys, now = ['00000000-0000-4000-8000-00000000000%d' % one for one in range(5)], int(time.time())
        for number, key in enumerate(keys[:3]):
            computers.note(key, 'garden-box')
            with open(computers._path('keys', key), 'a') as file:
                file.write(f' {now}')
            os.utime(computers._path('keys', key), (now - 9 + number, now - 9 + number))
        with mock.patch.object(time, 'time', return_value=now + 31 * 86400):
            computers.note(keys[3], 'garden-box')
        self.assertEqual([computers.holder(key) for key in keys], ['garden-box'] * 4 + [None])
        for days in (0, 28, 31):
            with mock.patch.object(time, 'time', return_value=now + days * 86400):
                self.assertEqual(computers._unsure(keys[0], now + days * 86400), days == 31)
        with mock.patch.object(computers, 'NOTES', 2):
            computers.note(keys[4], 'garden-box')
        self.assertEqual([computers.holder(key) for key in keys], [computers.CUT] * 2 + ['garden-box'] * 3)

    def test_a_clock_set_back_takes_away_neither_the_note_just_made_nor_that_of_a_second_try(self):
        keys, later = ['00000000-0000-4000-8000-00000000000%d' % one for one in range(6)], time.time() + 86400

        def answer(key):
            return computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'}))['text'][:14]
        with mock.patch.object(computers, 'NOTES', 2), mock.patch.object(computers, '_ask', self.real_ask), \
                mock.patch.object(computers, '_run', return_value=(b'', '', -9)) as run, mock.patch.object(computers, '_shown', return_value=('q',)):
            for number, key in enumerate(keys[:3]):  # From before the clock was set back.
                computers.note(key, 'garden-box')
                os.utime(computers._path('keys', key), (later + number, later + number))
            self.assertEqual([answer(keys[3]), answer(keys[4])], ['Not confirmed:'] * 2)
            self.assertEqual([computers.holder(key) for key in keys[3:5]], ['garden-box'] * 2)
            os.utime(computers._path('keys', keys[3]), (0, 0))  # The oldest of all by now.
            run.return_value = b'bld1\n{"refused": "forbidden"}', '', 0
            self.assertEqual([answer(keys[3]), answer(keys[5])], ['Not confirmed:', 'This did not r'])

    def looks(self, key):
        """What the window hears about this key, and what a second try hears that is refused."""
        own = {'v': 1, 'id': None, 'state': 'unknown'}, {'v': 2, 'admission': 'not_admitted'}
        nothing = {'stamp': int(time.time()) + 60, **own[0], **own[1]}
        with mock.patch.object(computers, '_ask', return_value=nothing), mock.patch.object(computers, '_shown', return_value=('q',)):
            said = [computers.message(argparse.Namespace(verb='status', lane=None, key=key), lambda: own[0]), computers.question(['admission', 'a', key], lambda: own[1])]
        return ['id' in said[0], said[1].get('admission')]

    def test_a_key_that_went_out_is_never_called_not_sent_when_its_note_is_gone(self):
        keys, old = ['00000000-0000-4000-8000-00000000000%d' % one for one in range(6)], computers._path() + '-old'
        for key in keys[:4]:
            computers.note(key, 'garden-box')
            with open(computers._path('keys', key), 'a') as file:
                file.write(f' {int(time.time())}')
            if key == keys[1]:
                shutil.copytree(computers._path(), old)
        sure, unsure = [True, 'not_admitted'], [False, None]
        self.assertEqual([self.looks(key) for key in (keys[0], keys[5])], [sure] * 2)
        os.unlink(computers._path('keys', keys[3]))
        self.assertEqual([self.looks(key) for key in keys[2:4]], [sure, unsure])
        shutil.rmtree(computers._path())
        self.assertEqual([self.looks(key) for key in (keys[0], keys[5])], [unsure, sure])
        shutil.copytree(old, computers._path())  # An older copy of the folder: it has the notes of the first two.
        self.assertEqual([self.looks(key) for key in (*keys[:3], keys[5])], [sure, sure, unsure, sure])
        shutil.rmtree(computers._path())
        given = store.as_json({'qid': 'garden-box:ask:' + '0' * 26, 'key': keys[0], 'actor': 'a'}).encode()
        with mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(given))):  # No other computer is left, and it is sent again.
            self.assertEqual(computers.question(['answer'], None)['text'], computers.GONE)
        for name in ('garden-box', 'shop-box'):  # The same one and another one joined again.
            computers._write({'key': 'b' * 64}, name + '.json')
        self.assertEqual([self.looks(key) for key in (keys[0], keys[5])], [unsure, sure])
        self.assertTrue(computers.note(keys[0], 'garden-box'))  # A second try. Its new note knows nothing of the first one.
        with open(computers._path('keys', keys[0]), 'a') as file:
            file.write(f' {int(time.time())}')
        self.assertEqual(self.looks(keys[0]), unsure)

    def test_nothing_goes_out_while_the_notebook_is_held_and_after_an_earlier_try_nothing_reads_as_refused(self):
        keys, went, connect = ['00000000-0000-4000-8000-00000000000%d' % one for one in range(4)], [], sqlite3.connect
        steps = []

        def answer(key):
            try:
                return computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'}))
            except store.Refused as error:
                return {'error': error.code, 'text': str(error)}

        def traced(path, **more):
            db = connect(path, **{**more, 'timeout': 0.1})
            db.set_trace_callback(steps.append)
            return db
        with store.notebook() as db, mock.patch.object(computers, '_ask', self.real_ask), mock.patch.object(computers, '_shown', return_value=('q', 's')), \
                mock.patch.object(computers, '_run', side_effect=lambda *_: went.append(1) or (b'', '', -9)):
            answer(keys[0])  # It goes out, and no reply comes.
            with store.write(db), mock.patch.object(sqlite3, 'connect', traced):
                said = [answer(keys[1]), answer(keys[0])]
            self.assertEqual((went, said[0]), ([1], {'error': 'busy', 'text': computers.BUSY}))
            self.assertIsNone(computers.holder(keys[1]))
            self.assertEqual([one.split()[1] for one in steps if one.startswith('PRAGMA') and '=' in one][-2:], ['synchronous', 'fullfsync'])  # Forced to the disk.
            with mock.patch.object(computers, '_run', side_effect=store.Refused('unsafe_folder', 'Run: chmod go-rwx s')):
                said += [answer(keys[0]), answer(keys[2])]
                asked = argparse.Namespace(forwarded=None, approves=None, confirmed=False, actor='a', session='s', key=keys[0], prompt=None, permission=None, revision=None)
                with mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(b'Hello'))):
                    self.assertEqual(computers._send('garden-box', 'l-1', asked)['result'], 'unknown')
        self.assertEqual([one['error'] for one in said[1:]], ['unavailable'] * 2 + ['unsafe_folder'])
        self.assertEqual([one['text'][:42] for one in said[1:3]], ['Not confirmed: an earlier try may have arr'] * 2)
        self.assertTrue(said[2]['text'].endswith('Run: chmod go-rwx s'))
        with mock.patch.object(computers, '_ask', return_value={'v': 2, 'error': 'unavailable'}), mock.patch.object(computers, '_shown', return_value=('q',)):
            self.assertEqual(answer(keys[3])['text'], 'Not confirmed: garden-box gave no clear answer.')  # Over there it can break right after storing it.

    def test_a_try_that_fails_never_says_nothing_was_sent_when_another_tab_has_sent_it(self):
        def run(kind, key, there=lambda: None, held=False, said=None, shown=('q', 's')):
            def other(*_, **__):
                there()
                if isinstance(said, Exception):
                    raise said
                return said
            with store.notebook() as db, mock.patch.object(computers, '_ask', side_effect=other), mock.patch.object(computers, '_shown', side_effect=lambda *_: held and there() or shown), \
                    mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(b'Hello'))), \
                    mock.patch.object(store, 'write', side_effect=sqlite3.OperationalError('database is locked')) if held == 'now' else contextlib.nullcontext():
                try:
                    return computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'})) if kind == 'answer' else computers._send('garden-box', 'l', argparse.Namespace(
                        forwarded=None, approves=None, confirmed=False, actor='a', session='s', key=key, prompt=None, permission=None, revision=None))
                except store.Refused as error:
                    return {'text': str(error)}
        write, at = store.write, 0
        faults = [{'said': store.Refused('storage', computers.CANNOT_WRITE)}, {'said': computers.NoAnswer('not_allowed')}, {'held': 'now'}, {'shown': (), 'held': True},
                  {'said': {'result': 'refused', 'decision': 'refused', 'code': 'lane_gone'}}]
        for kind in ('answer', 'send'):
            for fault in faults:
                for sent in (True, False):
                    at += 1
                    key = '00000000-0000-4000-8000-%012d' % at

                    def tab():
                        with mock.patch.object(store, 'write', write):
                            computers.note(key, 'garden-box')
                    said = run(kind, key, tab if sent else lambda: None, **fault)
                    self.assertEqual('Not confirmed' in (said.get('text') or said.get('reason')), sent, (kind, fault, said))
            with mock.patch.object(computers, '_sent_on', side_effect=[None, sqlite3.OperationalError('disk I/O error')]):  # Nobody can tell.
                self.assertIn('Not confirmed', str(run(kind, '00000000-0000-4000-8000-%012d' % (90 + len(kind)), held='now')))

    def test_after_an_ssh_no_later_fault_says_that_this_try_sent_nothing(self):
        for at, fault in enumerate(('note', 'ssh')):
            key, went = '00000000-0000-4000-8000-%012d' % at, []

            def run(*_):
                went.append(1)
                if len(went) > 1:
                    raise store.Refused('unsafe_folder', 'Run: chmod go-rwx s')
                if fault == 'note':
                    os.unlink(computers._path('keys', key))  # So the second time cannot be written.
                return b'bld1\n{"refused": "clock", "now": %d}' % (time.time() + 500), '', 0
            with mock.patch.object(computers, '_ask', self.real_ask), mock.patch.object(computers, '_shown', return_value=('q',)), mock.patch.object(computers, '_run', run):
                said = computers._answer('garden-box', store.as_json({'qid': 'q', 'key': key, 'actor': 'a'}))['text']
            self.assertEqual((said[:14], 'nothing' in said), ('Not confirmed:', False), said)

    def test_a_computer_that_does_not_know_the_code_has_not_joined(self):
        with mock.patch.object(computers, 'address', return_value='garden-box'), mock.patch.object(check, 'tailscale', return_value={'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.1']}}):
            line = computers.invite('garden-box')['line']
        self.assertRegex(line, '^git clone https://[^ ]+ && cd bld && ./bld join [a-z0-9-]+ [0-9A-Z]{4}(-[0-9A-Z]{4}){3}$')
        with mock.patch.dict(sys.modules, {'bldlib.seal': types.SimpleNamespace(joined=lambda *_: 'right')}), mock.patch('bldlib.seal', sys.modules['bldlib.seal'], create=True), \
                mock.patch.object(computers, '_talk', return_value=({'joined': 'wrong'}, b'')):
            computers.feed({'stale': [], 'hosts': {}, 'lanes': []})  # The window's list meets it first.
            self.assertRaises(store.Refused, computers.finish, 'garden-box')
        self.assertRaises(store.Refused, computers.finish, 'garden-box')  # A second screen reads it too.
        self.assertEqual((computers._read('garden-box.json'), computers._joined(), computers.route('garden-box:l-1')[0]), ({'wrong': True}, ['shop-box'], None))
        with self.assertRaises(computers.NoAnswer), mock.patch.object(computers, '_talk') as talk:
            self.real_ask('garden-box', 'send', text='Hello')
        talk.assert_not_called()

    def places(self, *left):
        """After one more list: the titles of the places, and how often the window's settings were written. With `left` the owner leaves only these places first."""
        path, empty = os.path.join(store.home(), 'project/.ultimate/settings.json'), {'stale': [], 'hosts': {}, 'lanes': []}
        if left:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            changes.write(path, json.dumps({'cockpit': {'devices': [], 'places': [{'title': one, 'lanes': [one]} for one in left]}}))
        with mock.patch.object(changes, 'write', side_effect=changes.write) as write:
            computers.feed(empty)
        return [one['title'] for one in changes.read_json(path)['cockpit']['places']], write.call_count

    def test_computers_get_their_places_in_one_write(self):  # The window's watcher hears nothing more after two that come close together.
        self.assertEqual(self.places('garden'), (['garden', 'garden-box', 'shop-box'], 1))
        computers._forget('shop-box')
        computers._place(['shop-box'], False)
        computers._place(['shop-box'], True)  # A list that began before it was taken off.
        self.assertEqual(self.places(), (['garden', 'garden-box'], 0))

    def test_a_place_comes_back_after_a_repair_but_not_when_the_owner_took_it_out(self):
        self.places('garden')
        self.assertEqual(self.places('garden'), (['garden'], 0))
        path, answers = os.path.join(store.home(), 'project/.ultimate/settings.json'), {'devices': [], 'port': 1, 'https': 2, 'owner': 'you@example.com', 'projects': []}
        changes.write(path, '{"cockpit": {')
        text = setup._window_settings(answers, True)[1]
        setup._keep_damaged(path, answers)
        changes.write(path, text)
        self.assertEqual(self.places(), (['garden-box', 'shop-box'], 1))

    def test_what_is_hidden_or_of_another_session_cannot_be_allowed(self):
        mine, theirs = ('%s-0000-0000-0000-000000000000' % (one * 8) for one in '12')
        card = {'id': 'i', 'session': mine, 'revision': 'r', 'opened': '2026-12-26T10:00:00.000Z', 'lane': 'l-1', 'tool': 'Bash', 'folder': '/', 'fields': [{'name': 'command', 'text': 'ls'}]}
        hidden = {**card, 'id': 'j', 'fields': [{'name': 'command', 'text': 'ls \u202e'}]}
        said = {'permissions': [card, hidden, {**card, 'id': 'k', 'session': theirs}], 'ended': [{'id': 'x', 'how': 'gone'}]}
        got = heard.waiting('garden-box', said, {mine}, {})
        self.assertEqual([[one['id'] for one in got[kind]] for kind in ('permissions', 'in_terminal', 'ended')], [['i'], ['j'], []])
        self.assertEqual(got['in_terminal'][0]['terminal_only'], 'hidden_text')

    def test_a_message_goes_whole_or_not_at_all(self):
        asked = argparse.Namespace(verb='send', actor='a', lane='garden-box:l-1', session='s', key='00000000-0000-4000-8000-000000000002', prompt=None, permission=None,
                                   revision=None, approves=None, confirmed=False, forwarded=False)
        self.said = {'garden-box': {'send': {'result': 'refused', 'code': 'not_allowed'}}}
        computers._shown('garden-box', 'sessions', computers._of('garden-box'), ['s'])
        for size, code, asks in ((65537, 'too_long', 0), (65536, 'not_allowed', 1)):
            with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'x' * size))), self.assertRaises(store.Refused) as found:
                computers.message(asked, None)
            self.assertEqual((found.exception.code, computers._ask.call_count), (code, asks))
        self.assertEqual(len(computers._ask.call_args[0][3]), 65536)
        self.assertIn('bld join', str(found.exception))

    def test_a_question_keeps_the_reason_why_it_takes_no_answer(self):
        card = {'qid': 'x:ask:' + 'A' * 26, 'lane': 'beds', 'opened_at': '2026-12-26T10:00:00.000Z', 'questions': [{'question': 'Now?', 'options': [{'label': 'Yes', 'description': ''}]}]}
        for given, shown in (('not_allowed', 'not_allowed'), ('a_new_word', 'a_new_word'), ('a \u202e', 'unknown'), (['x'], 'unknown'), (None, None)):
            got = heard.cards('garden-box', {'cards': [{**card, 'terminal_only': given}]})[0], heard.QUESTION_STATE({'state': 'open', 'terminal_only': given})
            self.assertEqual([one['terminal_only'] for one in got], [shown] * 2)
        self.assertTrue({'lane_id', 'session_id'}.isdisjoint(got[0]))
        card.update(lane_id='l-1', session_id='00000000-0000-4000-8000-000000000001')
        shown, = heard.cards('garden-box', {'cards': [card]})
        self.assertEqual((shown.get('lane_id'), shown.get('session_id')), ('garden-box:l-1', card['session_id']))

    def test_a_name_that_the_window_reads_as_empty_costs_only_its_own_lane(self):
        rows = heard.lanes('garden-box', {'lanes': [{'id': 'l-1', 'name': '\ufeff'}, {'id': 'l-2', 'name': '\ufeffbeds'}]})
        self.assertEqual([(row['id'], row['name']) for row in rows], [('garden-box:l-2', 'beds')])

    def test_what_waits_is_shown_even_when_its_text_has_another_shape(self):
        card = {'id': 'i', 'session': '1' * 8 + '-0000-0000-0000-000000000000', 'revision': 'r', 'opened': '2026-12-26T10:00:00.000Z', 'lane': 'l-1', 'tool': 'Bash', 'folder': '/'}
        text = {'name': 'command', 'text': 'ls'}
        for odd in ({'fields': [text] * 101}, {'fields': [{**text, 'text': 'x' * 20001}]}, {'fields': 7}, {'fields': [text], 'tool': 'x' * 201}):
            got = heard.waiting('garden-box', {'permissions': [{**card, **odd}]}, {card['session']}, {})['permissions']
            self.assertEqual([(one['id'], one['fields'], one['terminal_only']) for one in got], [('i', None, 'too_long')])
        got = heard.waiting('garden-box', {'prompts': [{**card, 'questions': 7}, {**card, 'id': 7}]}, {card['session']}, {})
        self.assertEqual([(one['id'], one['terminal_only']) for one in got['in_terminal']], [('i', 'too_long')])
        self.assertEqual(got['in_terminal'][0].get('lane'), 'garden-box:l-1')

    def test_nothing_that_waits_vanishes_when_there_are_too_many_lanes(self):
        rows = [{'id': f'l-{at}', 'name': 'beds', 'state': 'waiting' if at == 119 else 'idle', 'session_id': f'{at:08d}-0000-0000-0000-000000000000'} for at in range(120)]
        waits = [{'id': f'p-{at}', 'session': rows[at]['session_id'], 'revision': 'r', 'opened': '2026-12-26T10:00:00.000Z', 'lane': f'l-{at}', 'tool': 'Bash', 'folder': '/',
                  'fields': [{'name': 'command', 'text': 'ls'}]} for at in (5, 110, 119)]
        self.said = {'garden-box': {'list': {'lanes': rows}, 'terminal': {'permissions': waits}}}
        feed = computers.feed({'stale': [], 'hosts': {}, 'lanes': []})
        got = computers.terminal({'prompts': [], 'in_terminal': [], 'permissions': [], 'ended': [], 'unreachable': []})
        self.assertEqual((len(feed['lanes']), feed['lanes'][0]['id'], feed['hosts']['garden-box']['more']), (100, 'garden-box:l-119', 20))
        self.assertEqual([[one['id'] for one in got[kind]] for kind in ('permissions', 'in_terminal')], [['p-5', 'p-119'], ['p-110']])

    def test_the_time_is_over_also_when_another_program_holds_the_pipes(self):
        for prints, data in ((b'', b'x' * 300000), (b'bld1', b'x')):  # The first cannot even be written.
            began = time.monotonic()
            with mock.patch.object(computers, '_ssh', return_value=['/bin/sh', '-c', f'printf "{prints.decode()}"; sleep 4 <&0 & exec sleep 4']):
                self.assertEqual(computers._run('garden-box', data, 0.3)[0], prints)
            self.assertLess(time.monotonic() - began, 2)

    def test_a_time_in_the_digits_of_another_script_costs_only_its_own_row(self):
        at = ['2026-12-26T10:00:00.000Z', '2026-12-2\u0666T10:00:00.000Z', '2026-12-26T10:00:00.\u0661\u0662\u0663Z']
        rows = [{'qid': 'x:ask:' + str(number) * 26, 'lane': 'beds', 'at': one, 'answers': []} for number, one in enumerate(at)]
        self.assertEqual([row['at'] for row in heard.answered('garden-box', {'answered': rows})], at[:1])

    def test_a_device_that_opens_bld_is_not_added_and_nothing_is_written(self):
        status, before = {'Self': {'TailscaleIPs': ['100.64.0.1']}, 'Peer': {'a': {'DNSName': 'shed.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.3']}}}, sorted(os.listdir(computers._path()))
        with mock.patch.object(computers, '_only_owner'), mock.patch.object(setup, '_answers', return_value={'devices': ['100.64.0.3']}), \
                mock.patch.object(computers, 'trouble', side_effect=InterruptedError) as asked:
            for there, tailscale in (('shed', status), ('shed.tail1.ts.net', status), ('100.64.0.3', {})):
                with mock.patch.object(computers, 'address', return_value=there), mock.patch.object(check, 'tailscale', return_value=tailscale), self.assertRaisesRegex(store.Refused, 'Run bld setup'):
                    computers._add('garden')
            asked.assert_not_called()
            with mock.patch.object(computers, 'address', return_value='192.168.0.7'), mock.patch.object(check, 'tailscale', return_value=status):
                self.assertRaises(InterruptedError, computers._add, 'garden')  # Another computer goes on.
        self.assertEqual(sorted(os.listdir(computers._path())), before)

    def test_a_device_that_comes_in_while_an_add_waits_keeps_the_computer_out(self):
        status, saved = {'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.1']}, 'Peer': {'a': {'DNSName': 'shed.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.3']}}}, {'devices': []}
        with mock.patch.object(computers, '_only_owner'), mock.patch.object(setup, '_answers', return_value=saved), mock.patch.object(computers, 'address', return_value='shed'), \
                mock.patch.object(check, 'tailscale', return_value=status), mock.patch.object(computers, 'trouble', side_effect=lambda _: saved.update(devices=['100.64.0.3'])), \
                self.assertRaisesRegex(store.Refused, 'one of the devices that may open bld'):
            computers._add('garden')
        self.assertNotIn('garden.json', os.listdir(computers._path()))

    def test_a_computer_comes_in_without_tailscale_only_while_both_lists_are_really_empty(self):
        saved, window = os.path.join(store.home(), 'settings.json'), os.path.join(store.home(), 'project/.ultimate/settings.json')
        os.makedirs(os.path.dirname(window))
        none, one = '{"devices": []}', '{"devices": ["100.64.0.3"]}'
        cases = [(None, None, 'in'), (none, none, 'in'), (none, None, 'no_tailscale'), (None, none, 'no_tailscale'), (one, none, 'no_tailscale'), (none, one, 'no_tailscale'),
                 ('{}', none, 'no_tailscale'), ('{"devices": null}', none, 'no_tailscale'), ('{"only_joined": true}', None, 'no_tailscale'), ('{', none, 'unclear_settings'),
                 (none, '{', 'unclear_settings'), (none, '{}', 'unclear_settings'), (none, '{"devices": {}}', 'unclear_settings')]
        for answers, list_, wanted in cases:
            for path, text in (saved, answers), (window, list_ if list_ in (None, '{') else f'{{"cockpit": {list_}}}'):
                changes.write(path, text) if text else changes.clear(path)
            with mock.patch.multiple(computers, _only_owner=mock.DEFAULT, trouble=lambda _: '', finish=lambda _: True, address=lambda _: 'shed'), mock.patch.object(check, 'tailscale', return_value={}), mock.patch('builtins.print'):
                try:
                    computers._add('garden')
                    got = 'in'
                    with self.assertRaises(store.Refused):  # It only waits to join, and already keeps itself off the list.
                        status = {'Self': {'TailscaleIPs': ['100.64.0.1']}, 'Peer': {'a': {'DNSName': 'shed.', 'TailscaleIPs': ['100.64.0.3']}}}
                        setup._fleet({}, {}, ['100.64.0.3'], status)
                except store.Refused as error:
                    got = error.code
            self.assertEqual((answers, list_, got, os.path.exists(computers._path('garden.json'))), (answers, list_, wanted, wanted == 'in'))
            changes.clear(computers._path('garden.json'))
        with mock.patch.multiple(computers, _only_owner=mock.DEFAULT, address=lambda _: None), mock.patch.object(check, 'tailscale', return_value={}), self.assertRaisesRegex(store.Refused, 'ssh -G garden'):
            changes.clear(saved), changes.clear(window), computers._add('garden')

    def test_adding_refuses_while_tailscale_is_silent_and_says_when_bld_cannot_see_a_computer(self):
        status, seen = {'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.1']}, 'Peer': {'a': {'DNSName': 'shed.tail1.ts.net.', 'TailscaleIPs': ['100.64.0.3']}}}, []
        for devices in ['100.64.0.4'], []:
            for tailscale in {}, {'BackendState': 'Stopped', 'Peer': None}, status:
                for there in 'shed', 'attic.example', '192.168.0.7':
                    with mock.patch.object(computers, '_only_owner'), mock.patch.object(setup, '_answers', return_value={'devices': devices}), mock.patch('builtins.print') as said, \
                            mock.patch.object(computers, 'trouble', side_effect=InterruptedError), mock.patch.object(computers, 'address', return_value=there), \
                            mock.patch.object(check, 'tailscale', return_value=tailscale):
                        try:
                            computers._add('garden')
                        except store.Refused as error:
                            seen.append('Start Tailscale' in str(error) and 'refused')
                        except InterruptedError:  # It goes on.
                            seen.append(' '.join(map(str, said.call_args_list)).count('bld cannot see whether garden'))
        self.assertEqual(seen, ['refused'] * 6 + [0, 1, 1] + [0] * 9)  # With no list at all there is nothing to compare.

    def test_a_computer_that_greets_and_hangs_does_not_answer_and_one_that_ends_has_no_bld(self):
        for does, why in (('echo Hi; exec sleep 4', 'silent'), ('echo Hi; echo "x: command not found" >&2; exec sleep 4', 'silent'), ('echo Hi; exit 255', 'silent'),
                          ('echo Hi; exit 127', 'no_bld'), ('exit 127', 'no_bld'), ('exit 1', 'no_bld'), ('echo "x: Permission denied" >&2; exit 127', 'no_bld'),
                          ('echo "x: Permission denied" >&2; exec sleep 4', 'silent'), ('echo Hi; echo "Permission denied" >&2; exit 255', 'no_login'),
                          ('echo "Connection refused" >&2; exit 255', 'closed'), ('echo "Host key verification failed" >&2; exit 255', 'unknown_key')):
            with mock.patch.object(computers, '_ssh', return_value=['/bin/sh', '-c', does]), mock.patch('bldlib.seal', mock.Mock(make=lambda *_: b'x'), create=True), \
                    self.assertRaises(computers.NoAnswer) as found:
                computers._talk('garden-box', b'', 'list', [], '', time.monotonic() + 0.4)
            self.assertEqual((does, found.exception.why), (does, why))

    def test_a_huge_number_from_another_computer_is_never_read_whole(self):
        with mock.patch.object(computers, '_run', return_value=(b'bld1\n{"said": {"lanes": [], "n": %s}}' % (b'9' * 5000), '', 0)):
            said, _ = computers._talk('garden-box', b'x', 'list', [], '', time.monotonic() + 1)
        self.assertEqual(said, {'lanes': [], 'n': int('9' * 20)})  # Without the limit it is a longer number, or none at all where Python itself refuses it.

    def test_the_list_says_why_a_computer_is_missing(self):
        computers._write({'wrong': True}, 'shop-box.json')
        computers._write({'code': 'x', 'until': 0}, 'new-box.json')
        for why, shown in (('forbidden', 'shut_out'), ('silent', 'silent'), (None, None)):
            computers._state('garden-box', failed=why and time.time(), why=why)
            hosts = computers.feed({'stale': [], 'hosts': {}, 'lanes': []})['hosts']
            self.assertEqual({name: row.get('why') for name, row in hosts.items()}, {'garden-box': shown, 'shop-box': 'wrong'})

    def test_a_reason_goes_when_the_computer_answers_again_and_stays_while_a_wrong_one_is_awaited(self):
        said = []
        for why in ('silent', 'storage', 'silent', 'not_allowed', 'silent', None):
            with mock.patch.object(computers, '_talk', side_effect=why and computers.NoAnswer(why), return_value=({}, b'')), contextlib.suppress(computers.NoAnswer):
                self.real_ask('garden-box', 'list')
            state = computers._state('garden-box')
            said.append((bool(state['failed']), state['why']))
        self.assertEqual(said, [(True, 'silent'), (False, 'storage')] + [(True, 'silent'), (False, None)] * 2)
        computers._write({'wrong': True}, 'shop-box.json')
        with mock.patch.object(computers, '_is_device'):  # Else it asks Tailscale.
            computers.invite('shop-box')
        with mock.patch.object(computers, '_talk', side_effect=computers.NoAnswer('silent')):
            self.assertEqual(computers.feed({'stale': [], 'hosts': {}, 'lanes': []})['hosts']['shop-box']['why'], 'wrong')

    def test_what_one_computer_showed_is_gone_when_another_one_has_its_name(self):
        session, qid, at = '1' * 8 + '-0000-0000-0000-000000000000', 'garden-box:ask:' + 'A' * 26, '2026-12-26T10:00:00.000Z'
        self.said = {'garden-box': {'list': {'lanes': [{'id': 'l-1', 'name': 'beds', 'session_id': session}]}, 'cards': {'cards': [{'qid': qid, 'lane': 'beds', 'opened_at': at, 'questions': [
            {'question': 'Now?', 'options': [{'label': 'Yes', 'description': ''}]}]}]}, 'terminal': {'prompts': [{'id': 'i', 'session': session, 'revision': 'r', 'opened': at, 'lane': 'l-1',
                'questions': [{'header': '', 'question': 'Now?', 'options': [{'label': 'Yes'}]}]}]}}}
        asked = argparse.Namespace(verb='send', actor='a', lane='garden-box:l-1', session=session, prompt=None, permission=None, revision=None, approves=None, confirmed=False, forwarded=False)
        seen = []
        for at in 1, 2:
            lists = (computers.feed({'stale': [], 'hosts': {}, 'lanes': []})['lanes'], computers.cards({'cards': []})['cards'],
                     computers.terminal({'prompts': [], 'in_terminal': [], 'permissions': [], 'ended': [], 'unreachable': []})['prompts'])
            computers._ask.reset_mock()
            asked.key = f'00000000-0000-4000-8000-{at:012d}'
            for work, given in ((lambda: computers.message(asked, None), 'Hello'), (lambda: computers.question(['answer'], None), store.as_json({'qid': qid, 'key': asked.key[:-1] + '9', 'actor': 'a'}))):
                with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(given.encode()))), contextlib.suppress(store.Refused):
                    work()
            seen.append(([len(one) for one in lists], [call[0][1] for call in computers._ask.call_args_list]))
            computers._write({'key': 'b' * 64}, 'garden-box.json')  # Another computer joins under the name, and does not answer yet.
            self.said.clear()
        self.assertEqual(seen, [([1, 1, 1], ['send', 'answer']), ([0, 0, 0], [])])

    def test_what_is_shown_all_along_counts_for_a_day_after_the_last_time(self):
        session, qid = '1' * 8 + '-0000-0000-0000-000000000000', 'garden-box:ask:' + 'A' * 26
        self.said = {'garden-box': {'list': {'lanes': [{'id': 'l-1', 'name': 'beds', 'session_id': session}]}, 'cards': {'cards': [{'qid': qid, 'lane': 'beds', 'opened_at': '2026-12-26T10:00:00.000Z',
            'questions': [{'question': 'Now?', 'options': [{'label': 'Yes', 'description': ''}]}]}]}}}
        start, seen = time.time(), []
        with mock.patch.object(computers.time, 'time') as clock, mock.patch.object(computers, '_keep', side_effect=computers._keep) as keep:
            def known(minutes):
                clock.return_value = start + minutes * 60
                return session in computers._shown('garden-box', 'sessions'), qid in computers._shown('garden-box', 'asked')
            for minutes in range(0, 48 * 60 + 1, 10):
                seen.append(known(minutes))  # Before the next reading, as when somebody sends then.
                computers.feed({'stale': [], 'hosts': {}, 'lanes': []}), computers.cards({'cards': []})
            writes = sum(call[0][2] == 'garden-box.sessions' for call in keep.call_args_list)
            self.said = {'garden-box': {'list': {'lanes': []}, 'cards': {'cards': []}}}
            computers.feed({'stale': [], 'hosts': {}, 'lanes': []}), computers.cards({'cards': []})
            after = known(48 * 60 + 22 * 60), known(48 * 60 + 24 * 60 + 1)
        self.assertEqual((set(seen[1:]), writes < 50, after), ({(True, True)}, True, ((True, True), (False, False))))

    def test_nothing_goes_to_a_computer_that_gets_the_name_between_the_check_and_the_sending(self):
        key, qid, note, seen = '00000000-0000-4000-8000-00000000000', 'garden-box:ask:' + 'A' * 26, computers.note, []

        def late(*given):
            known = note(*given)
            computers._write({'key': 'b' * 64}, 'garden-box.json')
            return known
        with mock.patch.object(computers, '_ask', self.real_ask), mock.patch.object(computers, '_talk') as talk, mock.patch.object(computers, 'note', late):
            for number, before in ((1, False), (2, True)):
                asked = argparse.Namespace(verb='send', actor='a', lane='garden-box:l-1', session='s', key=f'{key}{number}', prompt=None, permission=None, revision=None, approves=None,
                                           confirmed=False, forwarded=False)
                answer = store.as_json({'qid': qid, 'key': f'{key}{number + 2}', 'actor': 'a'})
                for work, given in ((lambda: computers.message(asked, None)['result'], 'Hello'), (lambda: computers.question(['answer'], None).get('code', 'unknown'), answer)):
                    computers._write({'key': 'a' * 64}, 'garden-box.json')
                    [computers._shown('garden-box', kind, computers._of('garden-box'), [one]) for kind, one in (('sessions', 's'), ('asked', qid))]
                    if before:
                        note(asked.key if given == 'Hello' else f'{key}{number + 2}', 'garden-box')
                    with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(given.encode()))):
                        try:
                            seen.append(work())
                        except store.Refused as error:
                            seen.append(error.code)
        talk.assert_not_called()
        self.assertEqual(seen, ['not_read', 'not_read', 'unknown', 'unknown'])

    def test_a_refusal_says_whether_a_new_look_helps_or_the_folder_cannot_be_written(self):
        asked = argparse.Namespace(verb='send', actor='a', lane='garden-box:l-1', session='s', key='00000000-0000-4000-8000-000000000001', prompt=None, permission=None, revision=None,
                                   approves=None, confirmed=False, forwarded=False)
        answer, seen = store.as_json({'qid': 'garden-box:ask:' + 'A' * 26, 'key': asked.key, 'actor': 'a'}), []
        for writable in True, False:
            with contextlib.nullcontext() if writable else mock.patch.object(computers.tempfile, 'TemporaryFile', side_effect=PermissionError):
                with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'Hello'))), self.assertRaises(store.Refused) as found:
                    computers.message(asked, None)
                seen.append((found.exception.code, str(found.exception)))
                with mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(answer.encode()))):
                    try:
                        said = computers.question(['answer'], None)
                        seen.append((said['code'], said['text']))
                    except store.Refused as error:
                        seen.append((error.code, str(error)))
        fresh = 'bld has no fresh reading of this {} from garden-box. This try sent nothing. Reload the page and try again.'
        self.assertEqual(seen, [('not_read', fresh.format('session')), ('not_read', fresh.format('question'))] + [('storage', computers.CANNOT_WRITE)] * 2)
        computers._ask.assert_not_called()
