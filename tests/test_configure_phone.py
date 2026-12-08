import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import configure_phone

STATUS = {'BackendState': 'Running', 'Self': {'DNSName': 'Margin.Example-Tail.ts.net.', 'UserID': 7},
          'User': {'7': {'LoginName': 'owner@example.com'}}}


class ConfigurePhoneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        patch.object(configure_phone, 'ACCESS', root / 'data' / 'phone-access.json').start()
        patch.object(configure_phone, 'NETWORK', root / 'data' / 'private-network').start()
        patch.object(configure_phone, 'tailscale', return_value=['tailscale']).start()
        self.calls = []
        self.status = STATUS
        self.serve_code = 0
        def run(command, capture=True, timeout=30):
            self.calls.append(command)
            if 'status' in command:
                return SimpleNamespace(returncode=0, stdout=json.dumps(self.status))
            return SimpleNamespace(returncode=self.serve_code, stdout='')
        patch.object(configure_phone, 'run', side_effect=run).start()

    def tearDown(self):
        patch.stopall()
        self.temp.cleanup()

    def main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            configure_phone.main(list(args))
        return out.getvalue()

    def test_one_command_serves_privately_and_records_the_owner(self):
        output = self.main()
        self.assertIn('https://margin.example-tail.ts.net', output)
        self.assertEqual(self.calls[1], ['tailscale', 'serve', '--bg', '--https=443', 'http://127.0.0.1:19483'])
        self.assertFalse(any('funnel' in part for call in self.calls for part in call))
        self.assertEqual(json.loads(configure_phone.ACCESS.read_text()), {'host': 'margin.example-tail.ts.net', 'login': 'owner@example.com'})
        self.assertEqual(configure_phone.ACCESS.stat().st_mode & 0o777, 0o600)

    def test_nothing_is_recorded_until_tailscale_is_ready(self):
        for status in [{'BackendState': 'NeedsLogin'}, {**STATUS, 'Self': {'DNSName': '', 'UserID': 7}}, {**STATUS, 'User': {}}]:
            self.status = status
            with self.assertRaises(SystemExit):
                self.main()
        self.status, self.serve_code = STATUS, 1
        with self.assertRaises(SystemExit):
            self.main()
        self.assertFalse(configure_phone.ACCESS.exists())

    def test_no_serve_only_records_and_off_removes_access(self):
        self.main('--no-serve')
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(configure_phone.ACCESS.exists())
        self.main('--off')
        self.assertFalse(configure_phone.ACCESS.exists())
        self.assertEqual(self.calls[-1], ['tailscale', 'serve', '--https=443', 'off'])

    def test_missing_tailscale_explains_how_to_install_it(self):
        patch.stopall()
        with patch.object(configure_phone, 'NETWORK', Path(self.temp.name) / 'none'), \
             patch.object(configure_phone.shutil, 'which', return_value=None), \
             patch.object(configure_phone.Path, 'exists', return_value=False):
            with self.assertRaisesRegex(SystemExit, 'tailscale.com/download'):
                configure_phone.tailscale()


if __name__ == '__main__':
    unittest.main()
