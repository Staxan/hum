"""Изолированный мастер провайдеров. Только временные профили и имитация сети."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import providers as p


class Providers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.profile = self.home / 'profiles' / 'demo'
        self.profile.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.profile)}, clear=True))
        self.dns = self.enterContext(patch('socket.getaddrinfo', return_value=[
            (2, 1, 6, '', ('8.8.8.8', 443))]))
        self.net = self.enterContext(patch('http.client.HTTPSConnection'))
        self.http = self.net.return_value
        self.response = self.http.getresponse.return_value
        self.response.status = 200
        self.body: dict = dict(name='Демо', base_url='https://api.example.org/v1/',
                         api_key='dummy-secret', api_mode='chat_completions',
                         models=['m'], manual=False, model='m')

    def test_first_unorouter_preserves_catalog(self):
        body = dict(self.body, base_url='https://api.unorouter.com/v1')
        with patch.object(p, '_probe'):
            row = p.save(p.test_provider(body))
        self.assertEqual(row['id'], 'unorouter')
        self.assertTrue(row['editable'])
        self.assertEqual(p.get_route(row['id'])['base_url'], body['base_url'])

    def test_named_routes(self):
        url = self.body['base_url']
        for home, label in [(self.home, 'first'), (self.profile, 'second')]:
            (home / '.env').write_text(f'LOCAL={label}-secret\n')
            (home / 'config.yaml').write_text(json.dumps(dict(
                model=dict(provider='custom:demo', default=label),
                providers={'demo': dict(name=label, base_url=url, key_env='LOCAL',
                                        models=[label + '-secret'])},
                custom_providers=[dict(api='https://other.example/v1', api_mode='unsupported'),
                                  dict(api='https://user:private@other.example/v1')])))
        rows = p.list_public()
        self.assertEqual(len(rows), 2)
        self.assertNotIn('secret', repr(rows))
        for row in rows:
            self.assertTrue(row['in_use'])
            self.assertEqual(row['models'], [row['name']])
            self.assertEqual(p.get_route(row['id'])['api_key'], row['name'] + '-secret')
        self.net.assert_not_called()

    def create(self):
        self.response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
        return p.save(p.test_provider(self.body))['id']

    def test_edit(self):
        pid = self.create()
        edit: dict = dict(self.body, edit_id=pid, api_key='', name='New', model='fresh')
        self.response.read.return_value = b'{"data":[{"id":"fresh"}]}'
        edit['models'] = p.discover(edit)
        self.assertEqual(self.http.request.call_args.kwargs['headers']['Authorization'], 'Bearer dummy-secret')
        self.response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
        ticket = p.test_provider(edit)
        self.assertEqual(p.list_public()[0]['models'], ['m'])
        updated = p.save(ticket)
        self.assertEqual(p.list_public(), [updated])
        self.assertEqual((updated['id'], updated['name'], updated['models']), (pid, 'New', ['fresh']))
        self.assertNotIn('dummy-secret', repr(updated))

    def test_no_key_reuse(self):
        edit = dict(self.body, edit_id=self.create(), base_url='https://other.example/v1')
        self.net.reset_mock()
        for fn in (p.test_provider, p.discover):
            for key in ('', 'dummy-secret'):
                with self.assertRaises(ValueError):
                    fn(dict(edit, api_key=key))
        self.net.assert_not_called()
        row = p.save(p.test_provider(dict(edit, api_key='replacement')))
        self.assertEqual(p.get_route(row['id'])['api_key'], 'replacement')

    def test_manage(self):
        pid = self.create()
        ticket = p.test_provider(dict(self.body, edit_id=pid))
        p.manage(pid, 'disable')
        self.assertFalse(p.list_public()[0]['enabled'])
        with self.assertRaises(ValueError):
            p.get_route(pid)
        with self.assertRaises(ValueError):
            p.save(ticket)
        p.manage(pid, 'enable')
        self.assertEqual(p.get_route(pid)['api_key'], self.body['api_key'])
        with self.assertRaises(ValueError):
            p.manage(pid, 'invalid')
        p.manage(pid, 'delete')
        self.assertEqual(p.list_public(), [])

    def test_in_use(self):
        pid = self.create()
        other = self.create()
        url = self.body['base_url'].rstrip('/')
        ref = p.connector.route_ref(pid, url)
        entry = dict(base_url=url, key_env=ref)
        config = self.profile / 'config.yaml'
        config.write_text(json.dumps(dict(model=dict(entry, default='m', provider='custom:hum-' + pid),
                                          providers={'hum-' + pid: entry})))
        self.assertEqual({r['id']: r['in_use'] for r in p.list_public()}, {pid: True, other: False})
        with self.assertRaises(ValueError):
            p.manage(pid, 'delete')
        p.manage(other, 'delete')
        self.assertEqual(p.route_index()[url, ref], pid)
        config.write_text(json.dumps(dict(providers={'hum-' + pid: entry})))
        p.manage(pid, 'delete')
        self.assertEqual(p.list_public(), [])

    def test_rotation_keeps_old_key_private(self):
        pid = self.create()
        with self.assertRaises(ValueError):
            p.test_provider(dict(self.body, edit_id=pid, name='dummy-secret', api_key='replacement'))

    def test_profile_env_and_legacy(self):
        (self.profile / '.env').write_text('TOKEN=private-value\n')
        (self.profile / 'config.yaml').write_text(json.dumps(dict(custom_providers=[
            dict(name='Demo', api='https://demo.example/v1', api_key='${TOKEN}', model='demo'),
            dict(name='Other', api='https://other.example/v1', models=['private-value'])])))
        rows = p.list_public()
        self.assertEqual(p.get_route(rows[0]['id'])['api_key'], 'private-value')
        self.assertNotIn('private-value', repr(rows))
        with self.assertRaises(ValueError):
            p.manage(rows[0]['id'], 'delete')

    def test_unorouter_env(self):
        with patch.dict(os.environ, {'UNOROUTER_API_KEY': 'configured-secret'}):
            row, = p.list_public()
            self.assertEqual(row['id'], 'unorouter')
            self.assertTrue(row['has_key'])
            self.assertFalse(row['in_use'])
            self.assertEqual(p.get_route(row['id'])['api_key'], 'configured-secret')
            self.assertNotIn('configured-secret', repr(row))

    def test_old_route_still_in_use(self):
        pid = self.create()
        url = self.body['base_url'].rstrip('/')
        ref = p.connector.route_ref(pid, url)
        (self.profile / 'config.yaml').write_text(json.dumps(dict(
            model=dict(base_url=url, key_env=ref, default='m'))))
        updated = p.save(p.test_provider(dict(self.body, edit_id=pid,
                                              base_url='https://new.example/v1', api_key='new-secret')))
        self.assertTrue(updated['in_use'])
        self.assertEqual(p.route_index()[url, ref], pid)
        with self.assertRaises(ValueError):
            p.manage(pid, 'delete')

    def test_clean(self):
        self.assertEqual(p.list_public(), [])
        self.assertFalse((self.home / 'hum').exists())

    def test_profiles(self):
        x = 'https://api.xingchiapi.com/v1'
        (self.home / 'config.yaml').write_text(json.dumps({
            'model': dict(base_url=x + '/other', default='wrong', api_key='bad')}))
        (self.profile / 'config.yaml').write_text(json.dumps({
            'model': dict(base_url=x, default='m', api_key='dummy-secret'),
            'providers': {'x': dict(base_url=x, models={'m': {}, 'n': {}})}}))
        rows = p.list_public()
        self.assertEqual(len(rows), 2)
        chi = next(row for row in rows if row['base_url'] == x)
        self.assertEqual(chi['id'], 'xingchi')
        self.assertEqual(chi['models'], ['m', 'n'])
        self.assertEqual(set(chi), {'id', 'name', 'source', 'models', 'base_url', 'api_mode',
                                    'enabled', 'editable', 'in_use', 'has_key'})
        self.assertTrue(chi['in_use'] and chi['has_key'] and chi['enabled'])
        self.assertFalse(chi['editable'])
        self.assertEqual(p.get_route('xingchi')['api_key'], 'dummy-secret')
        with self.assertRaises(ValueError):
            p.get_route('unorouter')
        self.net.assert_not_called()

    def test_discover(self):
        self.response.read.return_value = b'{"data":[{"id":"m"},{"id":"m"},{"id":"n"}]}'
        self.assertEqual(p.discover(self.body), ['m', 'n'])
        self.assertEqual(self.http.request.call_args.args[:2], ('GET', '/v1/models'))
        self.assertEqual(self.http.request.call_args.kwargs['headers']['Authorization'], 'Bearer dummy-secret')

    def test_invalid_addresses(self):
        for url in ('http://api.example.org', 'https://localhost', 'https://127.0.0.1',
                    'https://[::1]', 'https://user@api.example.org', 'https://api.example.org/?a=b'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                p.discover(dict(self.body, base_url=url))
        self.dns.return_value.append((2, 1, 6, '', ('10.0.0.1', 443)))
        with self.assertRaises(ValueError):
            p.discover(self.body)
        self.net.assert_not_called()

    def test_redirect(self):
        self.response.status = 302
        with self.assertRaisesRegex(ValueError, '302'):
            p.discover(self.body)
        self.http.request.assert_called_once()
        self.response.read.assert_not_called()

    def test_wizard(self):
        self.response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
        ticket = p.test_provider(self.body)
        self.assertIsInstance(ticket, str)
        self.assertEqual(self.http.request.call_args.args[:2], ('POST', '/v1/chat/completions'))
        self.assertFalse((self.home / 'hum').exists())
        self.body['models'].append('injected')
        saved = p.save(ticket)
        self.assertEqual(saved['models'], ['m'])
        self.assertEqual(p.list_public()[-1], saved)
        self.assertNotIn('dummy-secret', json.dumps(saved))
        self.assertEqual(p.get_route(saved['id'])['api_key'], 'dummy-secret')
        store = self.home / 'hum' / 'providers.json'
        if os.name != 'nt':
            self.assertEqual(store.stat().st_mode & 0o777, 0o600)
            self.assertEqual(store.parent.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(ValueError):
            p.save(ticket)
        self.assertEqual(p.check(saved['id'], 'm')['reply'], 'OK')

    def test_responses_manual(self):
        self.response.read.return_value = b'{"output":[{"content":[{"type":"output_text","text":"OK"}]}]}'
        ticket = p.test_provider(dict(self.body, api_mode='codex_responses', manual=True, models=[]))
        self.assertEqual(self.http.request.call_args.args[:2], ('POST', '/v1/responses'))
        self.assertEqual(p.save(ticket)['models'], ['m'])

    def test_no_ticket(self):
        for raw in (b'{"error":"dummy-secret"}', b'{}', b'bad', b'{"choices":[]}'):
            self.response.read.return_value = raw
            with self.assertRaises(ValueError) as err:
                p.test_provider(self.body)
            self.assertNotIn('dummy-secret', str(err.exception))
        with self.assertRaises(ValueError):
            p.save('fake')
        self.assertFalse((self.home / 'hum').exists())

    def test_atomic_failure(self):
        self.response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
        first = p.save(p.test_provider(self.body))
        ticket = p.test_provider(dict(self.body, name='Другой'))
        with patch.object(os, 'replace', side_effect=OSError('dummy-secret')), self.assertRaises(ValueError) as err:
            p.save(ticket)
        self.assertNotIn('dummy-secret', str(err.exception))
        self.assertEqual(p.list_public(), [first])
        self.assertEqual([f.name for f in (self.home / 'hum').iterdir()], ['providers.json'])

    def test_profile_secret_not_public(self):
        (self.profile / 'config.yaml').write_text(json.dumps({'model': dict(
            base_url='https://api.xingchiapi.com/v1', default='dummy-secret', api_key='dummy-secret')}))
        self.assertNotIn('dummy-secret', json.dumps(p.list_public()))


    def test_expiry(self):
        self.response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
        with patch.object(p.time, 'monotonic', return_value=0):
            ticket = p.test_provider(self.body)
        with patch.object(p.time, 'monotonic', return_value=601), self.assertRaises(ValueError):
            p.save(ticket)


