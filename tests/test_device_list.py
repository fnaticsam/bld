import contextlib, io, unittest
from unittest import mock

from bldlib import check, setup


class DeviceList(unittest.TestCase):
    def test_malformed_address_keeps_a_saved_device_visible_and_selected(self):
        address = '100.64.0.2'
        status = {'Peer': {'phone': {'HostName': 'phone', 'TailscaleIPs': ['invalid\nforged row']}}}
        old = {'devices': [address], 'projects': [], 'agents': [], 'allow': True, 'skills': False}
        output = io.StringIO()
        with mock.patch.object(check, 'tailscale', return_value=status), mock.patch.object(setup, '_let_in_now', return_value=old['devices']):
            finder = setup.Finder(old, {})
            with contextlib.redirect_stdout(output):
                setup._list('Devices', check.own_devices(status))
            self.assertNotIn('forged row', output.getvalue())
            self.assertIn('did not understand', finder.devices()[0]['name'])
            old['devices'].append('fd7a::2')
            status['Peer']['phone']['TailscaleIPs'] = old['devices'][:]
            finder.devices()
            status['Peer']['phone']['TailscaleIPs'][1] = 'invalid\nforged row'
            self.assertEqual(([one['id'] for one in finder.devices()], finder.both(finder.saved())['devices']), (old['devices'], old['devices']))
        for left in old['devices']:  # The other address was taken off meanwhile.
            status['Peer']['phone']['TailscaleIPs'] = old['devices'][:]
            with mock.patch.object(check, 'tailscale', return_value=status), mock.patch.object(setup, '_let_in_now', return_value=[left]):
                finder.devices()
                status['Peer']['phone']['TailscaleIPs'] = ['invalid']
                finder.devices()
                self.assertEqual(finder.both(finder.saved())['devices'], [left])

    def test_phone_add_lists_phones_first_and_reads_the_number_shown(self):
        systems = ('macOS', 'iOS', 'android', 'windows', 'linux', 'unknown\nOS', None)
        peers = {str(n): {'UserID': 1, 'HostName': f'device-{n}', 'TailscaleIPs': [f'100.64.0.{n}'],
                          **({'OS': system} if system else {})} for n, system in enumerate(systems, 2)}
        status = {'Self': {'UserID': 1, 'TailscaleIPs': ['100.64.0.1']}, 'Peer': peers}
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown), mock.patch.object(check, 'tailscale', return_value=status), \
                mock.patch.multiple(setup, _answers=lambda: {'devices': []}, window_devices=list, _fleet=mock.DEFAULT,
                                    _others=list, _unseen=lambda *_: [], _yes=lambda *_: False) as patched, \
                mock.patch('builtins.input', return_value='1'):
            self.assertFalse(setup.allow_phone(mock.Mock(), None))
        lines = shown.getvalue().strip().splitlines()
        self.assertEqual(lines[0], 'If your phone is missing, open Tailscale on it, sign in with the same account, and run bld phone add again.')
        self.assertEqual([line.split('  ')[2] for line in lines[3:10]],
                         ['device-3 (iPhone or iPad)', 'device-4 (Android)', 'device-2 (Mac)',
                          'device-5 (Windows)', 'device-6 (Linux)', 'device-7 (kind unknown)',
                          'device-8 (kind unknown)'])
        self.assertEqual(patched['_fleet'].call_args.args[2], ['100.64.0.3'])
