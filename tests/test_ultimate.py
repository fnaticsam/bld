import json
import os
import tempfile
import unittest
from unittest import mock

import tests  # The guard, before all of bld.
from bldlib import store, ultimate


class WhoCalls(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = os.path.join(os.path.realpath(folder.name), 'garden')
        os.makedirs(self.home)
        self.code, self.session, self.known = '/opt/ultimate', os.getsid(0), [self.home]
        for where, name, value in ((ultimate, '_homes', lambda: self.known), (ultimate, '_code', lambda pid, entry: self.code),
                                   (ultimate.procs, 'variable', lambda pid, name: self.home), (ultimate.procs, 'session', lambda pid: self.session)):
            patch = mock.patch.object(where, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def running(self, core, launcher):
        for name, value in (('ultimate', {'pid': launcher, 'port': 4801, 'project': self.home}), ('storage', {'pid': core})):
            with open(os.path.join(self.home, name + '.lock'), 'w') as file:
                json.dump(value, file)

    def refused(self):
        with self.assertRaises(store.Refused) as found:
            ultimate._caller()
        return found.exception.code

    def test_a_reused_number_is_no_running_project(self):
        self.running(os.getpid(), os.getpid())
        self.assertEqual(ultimate.places(), [])

    def test_version_2_for_pi_roam_is_not_taken_for_the_app(self):
        from bldlib import check, lanes
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, HOME=home, PATH=home + '/two' + os.pathsep + home + '/one'), mock.patch.object(lanes, 'PLACES', ()):
            for place, text in (('two', '#!/bin/sh\n# Turns this machine into Ultimate on Pi Roam, updates it\n'), ('one', '#!/usr/bin/env node\n')):
                os.mkdir(f'{home}/{place}')
                with open(f'{home}/{place}/ultimate', 'w', opener=lambda path, flags: os.open(path, flags, 0o755)) as file:
                    file.write(text)
                if place == 'two':
                    self.assertIn('version 2, for Pi Roam', check.ultimate_there(True)['text'])
            self.assertEqual(lanes._ultimate_program()[0], home + '/one/ultimate')

    def test_only_ultimates_own_child_in_the_same_session_speaks_for_the_project(self):
        self.running(os.getppid(), ultimate.procs.parent(os.getppid()))
        self.assertEqual(ultimate._caller()['port'], 4801)
        self.session = 0
        self.assertEqual(self.refused(), 'use_lane_message')
        self.session, self.code = os.getsid(0), None
        self.assertEqual(self.refused(), 'use_lane_message')

    def test_another_data_folder_cannot_speak_for_a_project_that_has_one(self):
        self.running(os.getppid(), ultimate.procs.parent(os.getppid()))
        real = os.path.join(self.home, 'real')
        os.makedirs(real)
        with open(os.path.join(real, 'project.json'), 'w') as file:
            json.dump({'root': self.home}, file)
        self.known = [real]
        self.assertEqual(self.refused(), 'other_data')
        self.known = [real, self.home]  # Both are the account's own: the notebook keeps the first one that runs.
        self.assertEqual(ultimate._caller()['port'], 4801)
