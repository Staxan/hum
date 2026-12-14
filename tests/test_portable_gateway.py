import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import connector
import restart_helper as helper


class Gateway(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.root), 'HUM_PORT': '9911'}))
        self.spawn = self.enterContext(patch('subprocess.Popen'))
        self.spawn.return_value.poll.return_value = 0
        self.spawn.return_value.returncode = 0
        self.enterContext(patch('time.sleep'))
        self.mux = self.enterContext(patch('gateway.status.multiplexer_liveness_for_profile', return_value=None))
        self.pid = self.enterContext(patch('gateway.status.get_running_pid', return_value=None))

    def test_health_uses_configured_port(self):
        with patch('urllib.request.urlopen', side_effect=OSError) as fetch:
            self.assertFalse(helper._health_ready())
            self.assertEqual(fetch.call_args.args[0], 'http://127.0.0.1:9911/api/health')

    def test_confirm_standalone_after_cli_success(self):
        (self.root / 'config.yaml').touch()
        self.pid.side_effect = [10, 11]
        result = connector.restart_profile('default', wait_s=1)
        self.assertTrue(result['ok'], result)

    def test_invalid_target(self):
        self.assertFalse(connector.restart_profile('../other', wait_s=0)['ok'])
        self.spawn.assert_not_called()

    def test_named_host(self):
        owner = self.root / 'profiles' / 'hosting'
        topology = SimpleNamespace(pid=21, home=owner)
        self.mux.side_effect = [(21, {}), (22, {}), (22, {})]
        with patch('gateway.host_topology.host_gateway_topology', return_value=topology), \
                patch.object(helper, '_pid_alive', return_value=False), \
                patch.object(helper, '_health_ready', return_value=True):
            status = helper.main(['helper', 'a'*32, 'work', '21', '1'])
        cmd = self.spawn.call_args.args[0]
        self.assertEqual(cmd[2], 'hosting')
        self.assertIn('--all', cmd)
        self.assertEqual(status, 0)

    def test_stale_pid(self):
        self.mux.return_value = (22, {})
        self.assertEqual(helper.main(['helper', 'b'*32, 'work', '21', '0']), 1)
        self.spawn.assert_not_called()

    def test_operation_path(self):
        (self.root / 'hum').mkdir()
        (self.root / 'hum' / 'other.json').write_text('{}')
        self.assertIsNone(connector.get_restart_operation('../other'))

    def test_fast_helper_result_survives_spawn(self):
        self.mux.return_value = (21, {})
        def done(cmd, **kwargs):
            helper._write(cmd[2], {'state': 'failed'})
            return SimpleNamespace(pid=123)
        self.spawn.side_effect = done
        result = connector.restart_profile('work', asynchronous=True)
        self.assertEqual(connector.get_restart_operation(result['operation_id'])['state'], 'failed')
