import json
import os
import sys
import subprocess
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ruamel.yaml import YAML
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import connector


class RouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / 'profiles' / 'target'
        self.home.mkdir(parents=True)
        env = patch.dict(os.environ, {'HERMES_HOME': str(self.root / 'profiles' / 'host')})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = self.home / 'config.yaml'
        self.cfg.write_text('# profile\nmodel:\n  default: old\n  provider: custom\n'
                            '  base_url: https://old.example/v1\n  api_key: old-secret\n'
                            '  timeout: 90\n  context_length: 123\n  extra_body: {old: true}\n'
                            '  api_key_env: OLD\n  transport: old\nother: keep\n')
        self.route = dict(base_url='https://new.example/v1', api_key='dummy-secret',
                          api_mode='codex_responses')

    def test_profiles(self):
        row, = connector.list_profiles()
        self.assertEqual(row['base_url'], 'https://old.example/v1')
        self.assertNotIn('old-secret', repr(row))
        self.assertEqual(connector.read_current_model(self.cfg), ('old', 'custom'))
        for url in ['https://name:secret@example.org/v1', 'https://example.org?token=secret',
                    'https://example.org/#secret', 'https://[bad']:
            self.cfg.write_text(f'model:\n  base_url: "{url}"\n')
            self.assertEqual(connector.list_profiles()[0]['base_url'], '')

    def apply(self):
        return connector.apply_route('target', 'vendor/model:free', 'xingchi', self.route)

    def test_shared_overrides(self):
        directory = self.root / 'sessions'
        directory.mkdir()
        entries = {f'agent:{name}:chat': {'model_override': {'model': 'old'}}
                   for name in ('main', 'target', 'other')}
        mirror = directory / 'sessions.json'
        mirror.write_text(json.dumps(entries))
        db = sqlite3.connect(self.root / 'state.db')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE gateway_routing(scope TEXT, session_key TEXT, entry_json TEXT)')
        db.executemany('INSERT INTO gateway_routing VALUES (?,?,?)',
                       [(str(directory), k, json.dumps(v)) for k, v in entries.items()])
        db.commit()
        ok, result = self.apply()
        self.assertTrue(ok, result)
        self.assertTrue(result['session_override_cleared'])
        entries['agent:target:chat']['model_override'] = None
        self.assertEqual(json.loads(mirror.read_text()), entries)
        rows = db.execute('SELECT session_key,entry_json FROM gateway_routing')
        self.assertEqual({k: json.loads(v) for k, v in rows}, entries)

    def test_rollback(self):
        before = self.cfg.read_bytes()
        env = self.home / '.env'
        def broken(path, cfg):
            path.write_text('model: corrupt')
            raise OSError(self.route['api_key'])
        for writer in (broken, lambda path, cfg: None):
            with patch('connector._save_yaml', side_effect=writer):
                ok, result = self.apply()
            self.assertFalse(ok)
            self.assertNotIn(self.route['api_key'], repr(result))
            self.assertEqual(self.cfg.read_bytes(), before)
            self.assertFalse(env.exists())
        env.write_bytes(b'OTHER=keep\r\n')
        inode = env.stat().st_ino
        (self.home / 'sessions').mkdir()
        (self.home / 'sessions' / 'sessions.json').write_text('{')
        self.assertFalse(self.apply()[0])
        self.assertEqual(env.read_bytes(), b'OTHER=keep\r\n')
        self.assertEqual(inode, env.stat().st_ino)
        self.assertEqual(self.cfg.read_bytes(), before)

    def test_invalid_route(self):
        for update in ({'base_url': 'file:///tmp'}, {'api_key': ''}, {'api_mode': 'responses'},
                       {'api_key': 'dummy\nINJECT=x'}, {'base_url': 'https://user:secret@example.org'}):
            with patch.dict(self.route, update):
                self.assertFalse(self.apply()[0])
        self.assertEqual(list(self.home.iterdir()), [self.cfg])

    def test_hermes_runtime(self):
        # Отдельный процесс исключает кэш настроек и локальный модуль providers.py.
        import hermes_cli
        for mode in ('chat_completions', 'codex_responses'):
            self.route['api_mode'] = mode
            self.assertTrue(self.apply()[0])
            subprocess.run([sys.executable, '-B', '-c', """
from dotenv import load_dotenv
load_dotenv('.env')
from hermes_cli.runtime_provider import resolve_runtime_provider
import sys
runtime = resolve_runtime_provider()
assert runtime['api_mode'] == sys.argv[1]
assert runtime['base_url'] == 'https://new.example/v1'
assert runtime['api_key'] == 'dummy-secret'
""", mode], cwd=self.home, check=True, env={
                'PATH': os.environ['PATH'], 'HOME': str(self.root),
                'PYTHONPATH': str(Path(hermes_cli.__file__).resolve().parents[1]),
                'HERMES_HOME': str(self.home), 'TMPDIR': str(self.root),
            })

    def test_switch(self):
        env = self.home / '.env'
        env.write_text('KEEP=other\n')
        sessions = self.home / 'sessions' / 'sessions.json'
        sessions.parent.mkdir()
        sessions.write_text('{"meta":1,"sessions":{"chat":{"model_override":{"model":"old"}}}}')
        ok, result = self.apply()
        self.assertTrue(ok, result)
        self.assertTrue(result['session_override_cleared'])
        self.assertEqual(json.loads(sessions.read_text()), {'meta':1,'sessions':{'chat':{'model_override':None}}})
        self.assertIsNone(result['backup'])
        self.assertFalse(list(self.home.glob('*hum-backup*')))
        for path in (env, self.cfg):
            self.assertTrue(path.is_file())
            if os.name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        data = YAML(typ='safe').load(self.cfg)
        self.assertEqual(data['other'], 'keep')
        name = data['model']['key_env']
        self.assertEqual(data['model'], dict(default='vendor/model:free', provider='custom:hum-xingchi',
                         key_env=name, timeout=90, base_url=self.route['base_url'], api_mode='codex_responses'))
        self.assertEqual(dotenv_values(env), {'KEEP':'other', name:self.route['api_key']})
        self.assertNotIn('secret', repr(result) + self.cfg.read_text())
        self.route.update(api_mode='chat_completions', api_key='rotated')
        ok, again = self.apply()
        self.assertTrue(ok, again)
        self.assertIsNone(again['backup'])
        self.assertEqual(dotenv_values(env)[name], 'rotated')
        self.assertEqual(YAML(typ='safe').load(self.cfg)['model']['api_mode'], 'chat_completions')

    def test_local_reference(self):
        env = self.home / '.env'
        self.route['key_env'] = 'LOCAL_API_KEY'
        with patch.dict(os.environ, {'LOCAL_API_KEY': self.route['api_key']}):
            self.assertFalse(self.apply()[0])
        self.assertFalse(env.exists())
        env.write_bytes(b'LOCAL_API_KEY=other\n')
        self.assertFalse(self.apply()[0])
        self.assertEqual(env.read_bytes(), b'LOCAL_API_KEY=other\n')
        env.write_bytes(b'LOCAL_API_KEY=dummy-secret\n')
        for _ in range(2):
            ok, result = self.apply()
            self.assertTrue(ok, result)
            cfg = YAML(typ='safe').load(self.cfg)
            self.assertEqual(cfg['model']['key_env'], 'LOCAL_API_KEY')
            self.assertEqual(cfg['providers']['hum-xingchi']['key_env'], 'LOCAL_API_KEY')
            self.assertEqual(env.read_bytes(), b'LOCAL_API_KEY=dummy-secret\n')


    def test_duplicate_reference(self):
        env = self.home / '.env'
        self.route['key_env'] = 'LOCAL_API_KEY'
        env.write_bytes(b'LOCAL_API_KEY=old\nLOCAL_API_KEY=dummy-secret\n')
        self.assertTrue(self.apply()[0])
        self.assertEqual(env.read_bytes().count(b'LOCAL_API_KEY='), 1)
        if os.name != 'nt':
            self.assertEqual(env.stat().st_mode & 0o777, 0o600)

    def test_invalid_yaml_no_copy(self):
        self.cfg.write_bytes(b'model: [\n')
        self.assertFalse(self.apply()[0])
        self.assertEqual(list(self.home.iterdir()), [self.cfg])

    def test_wrong_agent(self):
        self.route['profile'] = 'other'
        self.assertFalse(self.apply()[0])
        self.assertFalse((self.home / '.env').exists())
