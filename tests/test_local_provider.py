"""Локальные модели без API-ключа: определение адреса, каталог, маршрут и запись в профиль."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import connector  # noqa: E402
import providers as p  # noqa: E402
import server  # noqa: E402

OLLAMA = 'http://192.168.1.108:11434/v1'
MODEL = 'qwen4:35b-a3b-q4_K_M'
# Исходники Hermes для проверки разрешения маршрута в отдельном процессе.
HERMES_ROOT = Path.home() / '.hermes' / 'hermes-agent'
if not (HERMES_ROOT / 'hermes_cli' / 'runtime_provider.py').is_file():
    HERMES_ROOT = None


class LocalAddress(unittest.TestCase):
    """Какие адреса считаются локальными."""

    def test_local_addresses(self):
        for url in ('http://127.0.0.1:11434/v1', 'http://localhost:11434/v1',
                    'http://192.168.1.108:11434/v1', 'http://10.0.0.5:8000/v1',
                    'http://172.16.0.1:8000/v1', 'https://[::1]:11434/v1',
                    'http://ollama.lan:11434/v1', 'http://gpu:11434/v1'):
            with self.subTest(url=url):
                self.assertTrue(connector.is_local_url(url))

    def test_public_and_invalid_addresses(self):
        for url in ('https://api.example.org/v1', 'http://api.example.org/v1', 'http://8.8.8.8/v1',
                    'http://172.32.0.1/v1', 'http://user@192.168.1.108:11434/v1',
                    'http://192.168.1.108:11434/v1?x=1', 'file:///tmp/v1', '', None):
            with self.subTest(url=url):
                self.assertFalse(connector.is_local_url(url))


class LocalProvider(unittest.TestCase):
    """Обнаружение, каталог, проверка и подключение локальной модели."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / 'profiles' / 'demo'
        self.root.mkdir(parents=True)
        self.base_path = os.environ.get('PATH', '')
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.root)}, clear=True))
        self.write_configs()
        self.requests = []
        self.status = 200
        self.raw = b'{"choices":[{"message":{"content":"OK"}}]}'
        self.models_raw = b'{"data":[{"id":"qwen4:35b-a3b-q4_K_M"},{"id":"ornith-35b"}]}'
        client = httpx.Client

        def respond(request):
            self.requests.append(request)
            body = self.models_raw if request.url.path.endswith('/models') else self.raw
            return httpx.Response(self.status, content=body)

        def create_client(**kwargs):
            kwargs.pop('proxy', None)
            return client(transport=httpx.MockTransport(respond), **kwargs)

        self.enterContext(patch('httpx.Client', side_effect=create_client))
        # Имена хостов в тестах не разрешаем через настоящий DNS.
        self.enterContext(patch('socket.getaddrinfo', side_effect=OSError('нет сети')))

    def write_configs(self, demo_provider: str = 'ollama'):
        ollama = {'api': OLLAMA, 'discover_models': True,
                  'models': {MODEL: {'context_length': 65536}}, 'default_model': MODEL}
        (self.home / 'config.yaml').write_text(json.dumps({'providers': {'ollama': ollama}}))
        (self.root / 'config.yaml').write_text(json.dumps({
            'model': {'provider': demo_provider, 'default': MODEL},
            'providers': {'ollama': ollama}}))

    def local_row(self):
        rows = [row for row in p.list_public() if row['local']]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_detected_once_for_all_profiles(self):
        # Два профиля с одним и тем же локальным сервером дают одну карточку.
        self.write_configs(demo_provider='ollama')
        row = self.local_row()
        self.assertTrue(row['id'].startswith('local-'))
        self.assertEqual(row['base_url'], OLLAMA)
        self.assertEqual(row['name'], 'ollama')
        self.assertEqual(row['models'], [MODEL])
        self.assertTrue(row['has_key'])
        self.assertFalse(row['editable'])
        self.assertTrue(row['in_use'])

    def test_route_without_key(self):
        pid = self.local_row()['id']
        self.assertEqual(p.get_route(pid, 'demo'), dict(
            base_url=OLLAMA, api_mode='chat_completions', api_key='', key_env=''))
        self.assertTrue(p.profile_has_key('demo', pid))

    def test_discover_and_probe_without_auth(self):
        pid = self.local_row()['id']
        self.assertEqual(p.discover(dict(
            name='Ollama', base_url=OLLAMA, api_key='', api_mode='chat_completions',
            profile='demo')), [MODEL, 'ornith-35b'])
        self.assertNotIn('authorization', self.requests[-1].headers)
        # Локальный адрес не подменяется IP и не требует SNI.
        self.assertEqual(self.requests[-1].url.host, '192.168.1.108')
        self.assertIsNone(self.requests[-1].extensions.get('sni_hostname'))
        result = p.check(pid, MODEL, 'demo')
        self.assertTrue(result['ok'])
        self.assertNotIn('authorization', self.requests[-1].headers)

    def test_probe_accepts_reasoning_only_reply(self):
        # qwen/deepseek-r1 при малом лимите отдают пустой content и блок reasoning.
        pid = self.local_row()['id']
        self.raw = ('{"choices":[{"message":{"role":"assistant","content":"",'
                    '"reasoning":"Пользователь просит ответить ОК"},"finish_reason":"length"}]}').encode()
        result = p.check(pid, MODEL, 'demo')
        self.assertTrue(result['ok'])
        self.assertIn('ОК', result['reply'])

    def test_save_local_without_key(self):
        row = p.save(dict(name='Ollama', base_url=OLLAMA, api_key='', api_mode='chat_completions',
                          models=[MODEL], manual=True, model=MODEL, profile='demo'))
        self.assertTrue(row['local'])
        self.assertTrue(row['has_key'])
        self.assertTrue(row['editable'])
        self.assertFalse((self.root / '.env').exists())
        self.assertFalse((self.home / '.env').exists())

    def test_public_keyless_rejected(self):
        with self.assertRaises(ValueError):
            p.discover(dict(name='X', base_url='https://api.example.org/v1', api_key='',
                            api_mode='chat_completions', profile='demo'))
        ok, result = connector.apply_route('demo', 'm', 'x', dict(
            base_url='https://api.example.org/v1', api_key='', api_mode='chat_completions'))
        self.assertFalse(ok)
        self.assertIn('error', result)

    def test_catalog_adds_server_models(self):
        pid = self.local_row()['id']
        data = server.provider_catalog(pid)
        ids = [m['id'] for m in data['models']]
        self.assertEqual(ids, [MODEL, 'ornith-35b'])
        self.assertTrue(data['sources'].get('local_server'))

    def test_catalog_survives_offline_server(self):
        pid = self.local_row()['id']
        self.status = 500
        data = server.provider_catalog(pid)
        self.assertEqual([m['id'] for m in data['models']], [MODEL])
        self.assertFalse(data['sources'].get('local_server'))

    def test_connect_discovered_model(self):
        # Модель, которой нет в config.yaml, но которую отдаёт сервер, подключается.
        pid = self.local_row()['id']
        result = server.connect('demo', 'ornith-35b', pid, restart=False)
        self.assertTrue(result['ok'], result)
        self.assertIn('ornith-35b', (self.root / 'config.yaml').read_text(encoding='utf-8'))

    def test_connect_writes_config_without_key(self):
        pid = self.local_row()['id']
        result = server.connect('demo', MODEL, pid, restart=False)
        self.assertTrue(result['ok'], result)
        self.assertFalse((self.root / '.env').exists())
        from ruamel.yaml import YAML
        cfg = YAML(typ='safe').load((self.root / 'config.yaml').read_text(encoding='utf-8'))
        alias = f'hum-{pid}'
        self.assertEqual(cfg['providers'][alias], dict(base_url=OLLAMA, api_mode='chat_completions'))
        self.assertEqual(cfg['model'], dict(
            default=MODEL, provider=f'custom:{alias}', base_url=OLLAMA, api_mode='chat_completions'))
        self.assertNotIn('key_env', cfg['model'])
        # После подключения hum узнаёт агента и его локального провайдера.
        agent = next(a for a in server.agent_list(1) if a['id'] == 'demo')
        self.assertEqual(agent['provider_id'], pid)
        self.assertTrue(agent['keys'][pid])

    @unittest.skipUnless(HERMES_ROOT, 'нужны исходники Hermes')
    def test_hermes_runtime_uses_placeholder(self):
        pid = self.local_row()['id']
        self.assertTrue(server.connect('demo', MODEL, pid, restart=False)['ok'])
        probe = (
            "from hermes_cli.runtime_provider import resolve_runtime_provider\n"
            "runtime = resolve_runtime_provider()\n"
            "assert runtime['base_url'] == %r, runtime\n"
            "assert runtime['api_mode'] == 'chat_completions', runtime\n"
            "assert runtime.get('api_key') in ('no-key-required', ''), runtime\n" % OLLAMA
        )
        subprocess.run([sys.executable, '-B', '-c', probe], cwd=self.root, check=True, env={
            'PATH': self.base_path, 'HOME': str(self.home),
            'PYTHONPATH': str(HERMES_ROOT), 'TMPDIR': str(self.home),
            'HERMES_HOME': str(self.root),
        })


if __name__ == '__main__':
    unittest.main()
