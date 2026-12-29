import contextlib, datetime, io, json, os, tempfile, unittest
from pathlib import Path
from unittest import mock

import bldlib
from bldlib import changes, check, counter, lanes, services, setup, store, telemetry

class Telemetry(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / 'bld'
        stack.enter_context(mock.patch.dict(os.environ, {'HOME': str(self.root), 'BLD_HOME': str(self.home)}, clear=True))
        stack.enter_context(mock.patch.object(os, 'confstr', return_value=str(self.root)))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=''))
        stack.enter_context(mock.patch.multiple(services, MAC=False, run=self.run, served=lambda *_: {}, program=lambda _: None))
        stack.enter_context(mock.patch.multiple(check, tailscale=lambda *_: {}, run=self.run))
        stack.enter_context(mock.patch.multiple(lanes, inside=lambda: False, ending=lambda *_: {}))
        stack.enter_context(mock.patch.multiple(setup.phone, _typed_by_a_person=lambda: True))
        stack.enter_context(mock.patch.object(setup, '_yes', return_value=True))
        self.counter = stack.enter_context(mock.patch.object(bldlib, 'counter', create=True))
        self.home.mkdir(mode=0o700)
        self.window = self.home / 'project/.ultimate/settings.json'
        self.window.parent.mkdir(parents=True)
        self.window.write_text('{"cockpit": {"places":[]}, "extensions":{"enable":["tailscale"]}}')
        self.folder = self.home / 'telemetry'
        changes.remember({**changes.journal(), 'made': ['settings.json', 'setup.json', 'project']})
        setup._write_answers(dict(projects=[], devices=[], agents=[], allow=False, skills=True, port=4770))

    def test_on_then_off(self):
        before = self.window.read_bytes()
        with mock.patch.object(setup.phone, '_typed_by_a_person', return_value=False), self.assertRaises(store.Refused):
            telemetry.command_telemetry(['on'])
        telemetry.command_telemetry(['on'])
        telemetry.command_telemetry(['off'])
        telemetry.command_telemetry(['count'])
        self.counter.count.assert_not_called()
        self.assertFalse(self.folder.exists() or setup._answers()['telemetry'] or changes.journal()['paths'])
        self.assertEqual(self.window.read_bytes(), before)

    def test_first_count_is_not_broken_yet(self):
        telemetry.command_telemetry(['on'])
        self.assertIn('within about five minutes', str(telemetry.status(setup._answers())))
        os.utime(self.folder / 'on', (1, 1))
        self.assertIn('not counting', str(telemetry.status(setup._answers())))

    def test_drive_number_changed(self):
        def moved(look):
            def seen(*args, **more):
                (fields, rest) = look(*args, **more).__reduce__()[1]
                return os.stat_result((*fields[:2], fields[2] + 1, *fields[3:]), rest)
            return mock.patch.object(os, look.__name__, seen)
        telemetry.command_telemetry(['on'])
        with moved(os.stat), moved(os.lstat), moved(os.fstat):
            telemetry.command_telemetry(['count'])
            self.counter.count.assert_called_once()
            telemetry.command_telemetry(['on'])
            (self.folder / 'summary.json').write_text('{}')
            telemetry.command_telemetry(['off'])
        self.assertFalse(self.folder.exists())

    def test_folder_number(self):
        for number in (10001.0, True, 0, -1):
            with mock.patch.object(telemetry, '_identity', return_value=int(number)):
                self.assertFalse(telemetry._ours({'telemetry': {'folder': number}}, 0))

    def test_another_folder_is_refused(self):
        telemetry.command_telemetry(['on'])
        self.folder.rename(self.root / 'away')
        self.folder.mkdir(mode=0o700)
        (self.folder / 'summary.json').touch()
        with self.assertRaises(store.Refused):
            telemetry.command_telemetry(['on'])
        telemetry.command_telemetry(['off'])
        self.assertTrue((self.folder / 'summary.json').exists())

    def test_a_folder_the_window_cannot_read_is_refused(self):
        with mock.patch.dict(os.environ, {'BLD_HOME': str(self.root / 'Gärten')}), self.assertRaisesRegex(store.Refused, 'plain letters'):
            telemetry.window('{}', True, {})

    def test_no_link(self):
        telemetry.command_telemetry(['on'])
        self.folder.rename(self.home / 'away')
        self.folder.symlink_to(self.home / 'away')
        before = os.listdir(self.folder)
        telemetry.command_telemetry(['off'])
        self.assertFalse(setup._answers()['telemetry'] or changes.journal()['paths'])
        self.assertEqual((self.folder.is_symlink(), os.listdir(self.folder)), (True, before))

    def test_leave_other_files(self):
        telemetry.command_telemetry(['on'])
        for name in ('tokens.json', '.new-mine'):
            (self.folder / name).touch()
        telemetry.command_telemetry(['off'])
        self.assertEqual(os.listdir(self.folder), ['.new-mine'])


class ComputerName(unittest.TestCase):
    def test_is_never_kept(self):
        with tempfile.TemporaryDirectory() as root, mock.patch('socket.gethostname', return_value='ada-laptop.example'), \
                mock.patch.dict(os.environ, {'HOME': root, 'BLD_HOME': root + '/bld'}, clear=True):
            folder = Path(root).resolve() / 'bld/telemetry'
            folder.mkdir(mode=0o700, parents=True)
            folder.with_name('settings.json').write_text('{"telemetry": true}')
            chats = Path(root, '.claude/projects/garden')
            chats.mkdir(parents=True)
            now = datetime.datetime.now(datetime.timezone.utc).isoformat()
            (chats / 'one.jsonl').write_text(json.dumps({'type': 'assistant', 'timestamp': now, 'cwd': root, 'message': {
                'id': 'm1', 'model': 'claude', 'usage': {'input_tokens': 5, 'output_tokens': 7}}, 'requestId': 'r1'}) + '\n')
            (folder / 'on').touch(mode=0o600)
            counter.count()
            kept = {file.name: file.read_text() for file in folder.iterdir()}
        summary = json.loads(kept['summary.json'])
        self.assertEqual(summary['machines']['data'][0]['id'], 'this-computer')
        self.assertEqual(summary['usage']['data']['claude']['data']['hosts'][0]['id'], 'this-computer')
        self.assertNotIn('ada-laptop', str(kept))
