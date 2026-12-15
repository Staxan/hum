"""Проверки прокси на временных профилях без внешнего трафика."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class ProxyTest(unittest.TestCase):
    def setUp(self):
        import agent_proxy as proxy
        self.proxy = proxy
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ('a', 'b'):
            home = self.root / name
            home.mkdir()
            (home / 'config.yaml').write_text('# сохранить\nmodel: {}\n', encoding='utf8')
        self.enterContext(patch.object(proxy.profile_store, 'home', self.root.joinpath))
        self.body = dict(profile='a', type='http', host='proxy.test', port=8080)
        self.auth = dict(username='alice', password='secret@:/%#')

    def test_profile_roundtrip(self):
        p = self.proxy
        self.assertIsNone(p.proxy_url('a'))
        p.save(dict(self.body, **self.auth))
        self.assertEqual(p.read('a'), dict(type='http', host='proxy.test', port=8080, has_auth=True))
        self.assertEqual(p.proxy_url('a'), 'http://alice:secret%40%3A%2F%25%23@proxy.test:8080')
        self.assertIsNone(p.proxy_url('b'))
        home = self.root / 'a'
        config = (home / 'config.yaml').read_text(encoding='utf8')
        self.assertIn('# сохранить', config)
        self.assertNotIn('secret', config)
        self.assertNotIn('alice', config)
        self.assertEqual({f.name for f in home.iterdir()}, {'config.yaml', '.env'})

    def test_check_and_change(self):
        p = self.proxy
        p.save(dict(self.body, **self.auth))
        with patch('httpx.Client') as client:
            response = client.return_value.__enter__.return_value.get.return_value
            response.json.return_value = {'ip': '2001:4860::1'}
            self.assertEqual(p.check(self.body), {'ip': '2001:4860::1'})
            self.assertEqual(client.call_args.kwargs['proxy'], p.proxy_url('a'))
            self.assertFalse(client.call_args.kwargs['trust_env'])
            for change in [dict(host='other.test'), dict(type='https'), dict(port='90'), dict(clear_auth=True)]:
                p.check(dict(self.body, **change))
                self.assertNotIn('@', client.call_args.kwargs['proxy'])
            self.assertTrue(p.read('a')['has_auth'])
            client.reset_mock()
            client.side_effect = ImportError('secret')
            with self.assertRaises(ValueError) as err:
                p.check(self.body)
            self.assertNotIn('secret', str(err.exception))
            self.assertEqual(client.call_count, 1)
        p.save(dict(self.body, host='::1', type='socks5'))
        self.assertEqual(p.proxy_url('a'), 'socks5://[::1]:8080')
        self.assertNotIn('secret', (self.root / 'a' / '.env').read_text())

    def test_invalid(self):
        for change in (dict(port=True), dict(port=65536), dict(host='user@host'), dict(host='[::1'),
                       dict(username='alice'), dict(type='ftp'), dict(host='x/path')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.proxy.save(dict(self.body, **change))


    def test_gateway(self):
        import asyncio
        import os
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        with patch.dict(os.environ, {'HERMES_HOME': str(self.root)}):
            try:
                from agent import process_bootstrap as bootstrap
                import hermes_constants as hc
            except ImportError:
                self.skipTest('Нужна установка Hermes')
        import httpx
        hits = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append((self.server.server_address[1], self.path))
                self.send_response(200)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        def listen():
            server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Handler))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            return server.server_port

        origin, first, second = listen(), listen(), listen()
        url = f'http://127.0.0.1:{origin}/v1/models'
        p = self.proxy
        body = dict(self.body, host='127.0.0.1', port=first)
        p.save(body)
        original = bootstrap.build_keepalive_http_client
        cleanup = p.install_runtime()
        self.addCleanup(cleanup)
        cleanup2 = p.install_runtime()
        self.addCleanup(cleanup2)
        cleanup()
        token = hc.set_hermes_home_override(self.root / 'a')
        self.addCleanup(hc.reset_hermes_home_override, token)
        client = self.enterContext(bootstrap.build_keepalive_http_client(url))
        client.get(url)
        from agent import anthropic_adapter
        with patch.object(anthropic_adapter, '_custom_provider_extra_headers', return_value={}):
            class SDK:
                @staticmethod
                def Anthropic(**kwargs):
                    return kwargs.get('http_client')
            anthropic = anthropic_adapter._new_sdk_client(SDK, {}, {})
            self.assertIsInstance(anthropic, httpx.Client)
            with anthropic:
                anthropic.get(url)
        p.save(dict(body, port=second))
        token = hc.set_hermes_home_override(self.root / 'b')
        self.addCleanup(hc.reset_hermes_home_override, token)
        client.get(url)

        async def direct():
            async with bootstrap.build_keepalive_http_client(url, async_mode=True) as other:
                await other.get(url)
        asyncio.run(direct())
        p.save(dict(body, port=1))
        with self.assertRaises(httpx.ConnectError):
            client.get(url)
        self.assertEqual(hits, [(first, url), (first, url), (second, url), (origin, '/v1/models')])
        cleanup2()
        self.assertIs(bootstrap.build_keepalive_http_client, original)

    def test_authenticated_proxy_is_released(self):
        import httpx
        try:
            import hermes_constants as hc
        except ImportError:
            self.skipTest('Нужна установка Hermes')
        token = hc.set_hermes_home_override(self.root / 'a')
        self.addCleanup(hc.reset_hermes_home_override, token)
        self.proxy.save(dict(self.body, **self.auth))
        response = httpx.Response(200, stream=httpx.ByteStream(b'ok'))
        client = self.proxy._model_client()
        self.assertIsInstance(client, httpx.Client)
        with patch.object(httpx.HTTPTransport, 'handle_request', return_value=response), \
             patch.object(httpx.HTTPTransport, 'close') as close, client:
            self.assertEqual(client.get('https://example.org').content, b'ok')
            close.assert_called_once()

    def test_failed_save(self):
        p = self.proxy
        p.save(dict(self.body, **self.auth))
        before = p.proxy_url('a')
        update = p.profile_store._update
        def fail_config(path, render):
            if path.name == 'config.yaml':
                raise OSError
            return update(path, render)
        with patch.object(p.profile_store, '_update', side_effect=fail_config), self.assertRaises(OSError):
            p.save(dict(self.body, clear_auth=True))
        self.assertEqual(p.proxy_url('a'), before)
