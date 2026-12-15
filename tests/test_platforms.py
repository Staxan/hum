"""Проверки в системном Python без запуска рабочего Gateway."""
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
import hum
from hum import connector, restart_helper


class Platforms(unittest.TestCase):
    def test_register(self):
        with tempfile.TemporaryDirectory() as home, socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
            sock.close()
            code = """
import json, sys
from unittest.mock import Mock, patch
from http.client import HTTPConnection
sys.path.insert(0, sys.argv[1])
import hum
ctx = Mock()
from hum import server
with patch.object(server.watcher, '_loop'), patch('hum.agent_proxy.install_runtime', return_value=lambda: None):
    hum.register(ctx)
    assert ctx.register_tool.call_count == 3 and ctx.register_hook.call_count == 1
    assert hum.server.start() is None
    conn = HTTPConnection('127.0.0.1', int(sys.argv[2]), timeout=5)
    conn.request('GET', '/api/health')
    with conn.getresponse() as r:
        assert json.load(r)['ok']
    conn.close()
    ctx.on_unload.call_args.args[0]()
    assert hum._SERVER is None and not server.watcher.is_running()
    hum.register(ctx)
    assert hum._SERVER is not None
    ctx.on_unload.call_args.args[0]()
"""
            subprocess.run([sys.executable, '-B', '-c', code, str(ROOT.parent), str(port)],
                           env=dict(os.environ, HERMES_HOME=home, HUM_PORT=str(port)),
                           timeout=75, check=True)

    def test_lock(self):
        from hum.portable import acquire
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / 'проверка.lock'
            code = 'import sys;sys.path.insert(0,sys.argv[1]);from hum.portable import acquire;print(bool(acquire(sys.argv[2])))'
            def second():
                return subprocess.check_output([sys.executable, '-B', '-c', code, str(ROOT.parent), str(path)], text=True).strip()
            with acquire(path):
                self.assertEqual(second(), 'False')
            self.assertEqual(second(), 'True')

    def test_pid(self):
        with subprocess.Popen([sys.executable, '-c', 'import sys;sys.stdin.read()'], stdin=subprocess.PIPE) as proc:
            try:
                self.assertTrue(restart_helper._pid_alive(proc.pid))
                self.assertIsNone(proc.poll())
            finally:
                proc.communicate(timeout=5)
            self.assertFalse(restart_helper._pid_alive(proc.pid))

    def test_restart_transition(self):
        # Проверяем смену процессов без обращения к установленному Gateway.
        from hum import portable
        import types
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HERMES_HOME=home):
            old = subprocess.Popen([sys.executable, '-c', 'import sys;sys.stdin.read()'], stdin=subprocess.PIPE)
            new = subprocess.Popen([sys.executable, '-c', 'import sys;sys.stdin.read()'],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, **portable.detached())
            try:
                self.assertTrue(restart_helper._pid_alive(new.pid))
                old.communicate(timeout=5)
                topology = types.ModuleType('gateway.host_topology')
                topology.host_gateway_topology = lambda: None
                with patch.dict(sys.modules, {'gateway.host_topology': topology}), \
                        patch.object(restart_helper, '_multiplex_pid', side_effect=[old.pid, new.pid]), \
                        patch.object(restart_helper, '_health_ready', return_value=True), \
                        patch('subprocess.Popen', return_value=new) as launch:
                    op = 'd' * 32
                    result = restart_helper.main(['helper', op, 'default', str(old.pid), '3'])
                    self.assertEqual(result, 0)
                    self.assertEqual(launch.call_args.args[0][:5], ['hermes', '-p', 'default', 'gateway', 'restart'])
                    self.assertEqual(connector.get_restart_operation(op)['new_pid'], new.pid)
            finally:
                for proc in (old, new):
                    if proc.poll() is None:
                        proc.communicate(timeout=5)

    def test_store(self):
        from hum import providers
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HERMES_HOME=home):
            providers._write([])
            providers._write([{'name': 'тест'}])
            path = providers._path()
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), [{'name': 'тест'}])
            if os.name == 'nt':
                acl = subprocess.check_output([shutil.which('pwsh') or 'powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                    '(Get-Acl -LiteralPath $env:HUM_TEST_PATH).AreAccessRulesProtected'],
                    env=dict(os.environ, HUM_TEST_PATH=str(path)), text=True)
                self.assertEqual(acl.strip(), 'True')
            else:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
