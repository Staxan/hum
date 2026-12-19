"""Изолированный мастер провайдеров. Только временные профили и имитация сети."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
import providers as p


class Providers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.profile = self.home / 'profiles' / 'demo'
        self.profile.mkdir(parents=True)
        for home in (self.home, self.profile):
            (home / 'config.yaml').write_text('{}')
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.profile)}, clear=True))
        self.dns = self.enterContext(patch('socket.getaddrinfo', return_value=[
            (2, 1, 6, '', ('8.8.8.8', 443))]))
        self.requests = []
        self.status = 200
        self.raw = b'{"choices":[{"message":{"content":"OK"}}]}'
        client = httpx.Client

        def respond(request):
            self.requests.append(request)
            return httpx.Response(self.status, content=self.raw, headers={'Location': 'https://other.example'})

        def create_client(**kwargs):
            kwargs.pop('proxy', None)
            return client(transport=httpx.MockTransport(respond), **kwargs)

        self.net = self.enterContext(patch('httpx.Client', side_effect=create_client))
        self.body: dict = dict(name='Демо', base_url='https://api.example.org/v1/',
                         api_key='dummy-secret', api_mode='chat_completions',
                         models=['m'], manual=False, model='m', profile='demo')

    def test_first_unorouter_preserves_catalog(self):
        body = dict(self.body, base_url='https://api.unorouter.com/v1')
        with patch.object(p, '_probe'):
            row = p.save(body)
        self.assertEqual(row['id'], 'unorouter')
        self.assertTrue(row['editable'])
        self.assertEqual(p.get_route(row['id'], 'demo')['base_url'], body['base_url'])

    def test_named_routes(self):
        url = self.body['base_url']
        for home, label in [(self.home, 'first'), (self.profile, 'second')]:
            (home / '.env').write_text(f'LOCAL={label}-secret\n')
            (home / 'config.yaml').write_text(json.dumps(dict(
                model=dict(provider='custom:demo', default=label),
                providers={'demo': dict(name=label, base_url=url, key_env='LOCAL',
                                        models=[label + '-secret'])},
                custom_providers=[dict(api='https://other.example/v1', api_mode='unsupported'),
                                  dict(api='https://user:***@other.example/v1')])))
        rows = p.list_public()
        self.assertEqual(len(rows), 2)
        self.assertNotIn('secret', repr(rows))
        for row in rows:
            self.assertTrue(row['in_use'])
            self.assertEqual(row['models'], [row['name']])
            profile, other = ('default', 'demo') if row['name'] == 'first' else ('demo', 'default')
            self.assertEqual(p.get_route(row['id'], profile)['api_key'], row['name'] + '-secret')
            with self.assertRaises(ValueError):
                p.get_route(row['id'], other)
        self.net.assert_not_called()

    def create(self):
        self.raw = b'{"choices":[{"message":{"content":"OK"}}]}'
        return p.save(self.body)['id']

    def test_edit(self):
        pid = self.create()
        edit: dict = dict(self.body, edit_id=pid, api_key='', name='New', model='fresh')
        self.raw = b'{"data":[{"id":"fresh"}]}'
        edit['models'] = p.discover(edit)
        self.assertEqual(self.requests[-1].headers['Authorization'], 'Bearer dummy-secret')
        self.raw = b'{"choices":[{"message":{"content":"OK"}}]}'
        p.test_provider(edit)
        self.assertEqual(p.list_public()[0]['models'], ['m'])
        updated = p.save(edit)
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
        row = p.save(dict(edit, api_key='replacement'))
        self.assertEqual(p.get_route(row['id'], 'demo')['api_key'], 'replacement')

    def test_manage(self):
        pid = self.create()
        p.manage(pid, 'disable')
        self.assertFalse(p.list_public()[0]['enabled'])
        with self.assertRaises(ValueError):
            p.get_route(pid, 'demo')
        p.manage(pid, 'enable')
        self.assertEqual(p.get_route(pid, 'demo')['api_key'], self.body['api_key'])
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
        self.assertEqual(p.get_route(rows[0]['id'], 'demo')['api_key'], 'private-value')
        self.assertNotIn('private-value', repr(rows))
        with self.assertRaises(ValueError):
            p.manage(rows[0]['id'], 'delete')

    def test_environment_is_ignored(self):
        os.environ['UNOROUTER_API_KEY'] = 'configured-secret'
        self.assertEqual(p.list_public(), [])
        (self.profile / 'config.yaml').write_text(json.dumps(dict(model=dict(
            base_url='https://api.unorouter.com/v1', key_env='UNOROUTER_API_KEY'))))
        self.assertFalse(p.list_public()[0]['has_key'])

    def test_old_route_still_in_use(self):
        pid = self.create()
        url = self.body['base_url'].rstrip('/')
        ref = p.connector.route_ref(pid, url)
        (self.profile / 'config.yaml').write_text(json.dumps(dict(
            model=dict(base_url=url, key_env=ref, default='m'))))
        updated = p.save(dict(self.body, edit_id=pid,
                                              base_url='https://new.example/v1', api_key='new-secret'))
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
                                    'enabled', 'editable', 'in_use', 'has_key', 'local'})
        self.assertTrue(chi['in_use'] and chi['has_key'] and chi['enabled'])
        self.assertFalse(chi['editable'])
        self.assertFalse(chi['local'])
        self.assertEqual(p.get_route('xingchi', 'demo')['api_key'], 'dummy-secret')
        with self.assertRaises(ValueError):
            p.get_route('unorouter')
        self.net.assert_not_called()

    def test_discover(self):
        self.raw = b'{"data":[{"id":"m"},{"id":"m"},{"id":"n"}]}'
        self.assertEqual(p.discover(self.body), ['m', 'n'])
        self.assertEqual((self.requests[-1].method, self.requests[-1].url.path), ('GET', '/v1/models'))
        self.assertEqual(self.requests[-1].headers['Authorization'], 'Bearer dummy-secret')

        request = self.requests[-1]
        self.assertEqual(request.url.host, '8.8.8.8')
        self.assertEqual(request.headers['host'], 'api.example.org')
        self.assertEqual(request.extensions['sni_hostname'], 'api.example.org')
        self.assertIs(self.net.call_args.kwargs['follow_redirects'], False)
        self.assertIs(self.net.call_args.kwargs['trust_env'], False)

    def test_invalid_addresses(self):
        # http для публичного адреса, логин и параметры запрещены; локальные адреса
        # проверяются отдельно в test_local_provider.
        for url in ('http://api.example.org', 'https://user@api.example.org',
                    'https://api.example.org/?a=b'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                p.discover(dict(self.body, base_url=url))
        self.dns.return_value.append((2, 1, 6, '', ('10.0.0.1', 443)))
        with self.assertRaises(ValueError):
            p.discover(self.body)
        self.net.assert_not_called()

    def test_redirect(self):
        self.status = 302
        with self.assertRaisesRegex(ValueError, '302'):
            p.discover(self.body)
        self.assertEqual(len(self.requests), 1)

    def test_wizard(self):
        self.assertNotIn('dummy-secret', repr(p.test_provider(self.body)))
        self.assertFalse(hasattr(p, '_TICKETS'))
        self.assertFalse((self.home / 'hum').exists())
        self.assertFalse((self.profile / '.env').exists())
        saved = p.save(self.body)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[-1].url.path, '/v1/chat/completions')
        self.assertEqual(p.list_public(), [saved])
        store = self.home / 'hum' / 'providers.json'
        self.assertNotIn('dummy-secret', store.read_text(encoding='utf8'))
        self.assertNotIn('api_key', json.loads(store.read_bytes())[0])
        if os.name != 'nt':
            self.assertEqual(store.stat().st_mode & 0o777, 0o600)
            self.assertEqual(store.parent.stat().st_mode & 0o777, 0o700)
        pid = saved['id']
        ref = p.connector.route_ref(pid, saved['base_url'])
        self.assertIn(ref, (self.profile / '.env').read_text())
        self.assertFalse((self.home / '.env').exists())
        os.environ[ref] = 'wrong-secret'
        with self.assertRaises(ValueError):
            p.get_route(pid)
        self.assertEqual(p.get_route(pid, 'demo')['key_env'], ref)
        self.assertEqual(p.check(pid, 'm', 'demo')['reply'], 'OK')

    def test_responses_manual(self):
        self.raw = b'{"output":[{"content":[{"type":"output_text","text":"OK"}]}]}'
        body = dict(self.body, api_mode='codex_responses', manual=True, models=[])
        p.test_provider(body)
        self.assertEqual((self.requests[-1].method, self.requests[-1].url.path), ('POST', '/v1/responses'))
        self.assertEqual(p.save(body)['models'], ['m'])

    def test_no_ticket(self):
        for raw in (b'{"error":"dummy-secret"}', b'{}', b'bad', b'{"choices":[]}'):
            self.raw = raw
            with self.assertRaises(ValueError) as err:
                p.test_provider(self.body)
            self.assertNotIn('dummy-secret', str(err.exception))
        with self.assertRaises(ValueError):
            p.save('fake')
        self.assertFalse((self.home / 'hum').exists())

    def test_atomic_failure(self):
        self.raw = b'{"choices":[{"message":{"content":"OK"}}]}'
        first = p.save(self.body)
        body = dict(self.body, name='Другой')
        with patch.object(os, 'replace', side_effect=OSError('dummy-secret')), self.assertRaises(ValueError) as err:
            p.save(body)
        self.assertNotIn('dummy-secret', str(err.exception))
        self.assertEqual(p.list_public(), [first])
        self.assertEqual([f.name for f in (self.home / 'hum').iterdir()], ['providers.json'])

    def test_profile_secret_not_public(self):
        (self.profile / 'config.yaml').write_text(json.dumps({'model': dict(
            base_url='https://api.xingchiapi.com/v1', default='dummy-secret', api_key='dummy-secret')}))
        self.assertNotIn('dummy-secret', json.dumps(p.list_public()))


    def test_recheck_failure(self):
        p.test_provider(self.body)
        self.status = 403
        with self.assertRaisesRegex(ValueError, '403'):
            p.save(self.body)
        self.assertFalse((self.profile / '.env').exists())
        self.assertFalse(p._path().exists())

    def test_model_only(self):
        row = p.save(dict(self.body, model_only=True, models=['m', 'n']))
        pid = row['id']
        ref = p.connector.route_ref(pid, row['base_url'] + '#m')
        self.assertEqual(p.get_route(pid, 'demo', 'm')['key_env'], ref)
        self.assertTrue(row['has_key'])
        for model in ('', 'n'):
            with self.assertRaises(ValueError):
                p.get_route(pid, 'demo', model)
        with self.assertRaises(ValueError):
            p.save(dict(self.body, model_only='false'))

    def test_legacy_catalog_is_read_only(self):
        path = p._path()
        path.parent.mkdir()
        path.write_bytes(json.dumps([dict(self.body, id='old', source='manual')]).encode())
        original = path.read_bytes()
        self.assertNotIn('dummy-secret', repr(p.list_public()))
        with self.assertRaises(ValueError):
            p.get_route('old', 'demo')
        with self.assertRaises(ValueError):
            p.manage('old', 'disable')
        with self.assertRaises(ValueError):
            p.save(self.body)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((self.profile / '.env').exists())

    def test_scoped_key_never_promoted_by_empty_edit(self):
        row = p.save(dict(self.body, model_only=True))
        with self.assertRaises(ValueError):
            p.save(dict(self.body, edit_id=row['id'], api_key=''))

    def test_profile_proxy(self):
        with patch.object(p.agent_proxy, 'proxy_url', return_value='http://proxy.example:8080') as proxy:
            p.test_provider(self.body)
            proxy.assert_called_once_with('demo')
        self.assertEqual(self.net.call_args.kwargs['proxy'], 'http://proxy.example:8080')
        self.assertEqual(self.requests[-1].url.host, '8.8.8.8')

    def test_builtin_uses_each_profiles_own_key(self):
        for home, label in ((self.home, 'first'), (self.profile, 'second')):
            (home / '.env').write_text(f'LOCAL={label}-secret\n')
            (home / 'config.yaml').write_text(json.dumps(dict(model=dict(
                base_url='https://api.unorouter.com/v1', key_env='LOCAL', default=label))))
        self.assertEqual([row['id'] for row in p.list_public()], ['unorouter'])
        for profile, label in (('default', 'first'), ('demo', 'second')):
            route = p.get_route('unorouter', profile)
            self.assertEqual((route['api_key'], route['key_env']), (label + '-secret', 'LOCAL'))

    def test_specific_overrides_general_for_one_profile(self):
        pid = self.create()
        p.save(dict(self.body, edit_id=pid, profile='default', api_key='another-secret'))
        p.save(dict(self.body, edit_id=pid, api_key='special-secret', model_only=True,
                    test_model='special', models=['m', 'special']))
        self.assertEqual(p.get_route(pid, 'demo', 'special')['api_key'], 'special-secret')
        self.assertEqual(p.get_route(pid, 'demo', 'm')['api_key'], 'dummy-secret')
        self.assertEqual(p.get_route(pid, 'default', 'special')['api_key'], 'another-secret')
        p.check(pid, 'special', 'demo')
        self.assertEqual(self.requests[-1].headers['Authorization'], 'Bearer special-secret')

    def test_activate_model_only_route(self):
        row = p.save(dict(self.body, model_only=True))
        pid = row['id']
        route = p.get_route(pid, 'demo', 'm')
        original = (self.profile / '.env').read_bytes()
        ok, result = p.connector.apply_route('demo', 'm', pid, route)
        self.assertTrue(ok, result)
        self.assertEqual(original, (self.profile / '.env').read_bytes())
        config = (self.profile / 'config.yaml').read_text(encoding='utf8')
        self.assertIn(route['key_env'], config)
        self.assertNotIn(self.body['api_key'], config)
        self.assertEqual(p.route_index()[row['base_url'], route['key_env']], pid)
        with self.assertRaises(ValueError):
            p.get_route(pid, 'demo', 'other')




class ProfileKeyTest(unittest.TestCase):
    """Ключ провайдера хранится в .env профиля и не требует записи в config.yaml."""

    BASE = 'https://api.unorouter.com/v1'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.profile = self.home / 'profiles' / 'demo'
        self.profile.mkdir(parents=True)
        for home in (self.home, self.profile):
            (home / 'config.yaml').write_text('{}')
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.profile)}, clear=True))

    def test_route_ref_contains_provider_name(self):
        ref = p.connector.route_ref('unorouter', self.BASE)
        self.assertTrue(ref.startswith('HUM_ROUTE_UNOROUTER_'), ref)
        self.assertTrue(ref.endswith('_API_KEY'))
        self.assertIn('XINGCHI', p.connector.route_ref('xingchi', self.BASE))
        self.assertNotEqual(p.connector.route_ref('unorouter', self.BASE),
                            p.connector.route_ref('xingchi', self.BASE))

    def test_key_in_env_without_config_entry(self):
        ref = p.connector.route_ref('unorouter', self.BASE)
        (self.profile / '.env').write_text(f"{ref}='profile-secret'\n")
        self.assertTrue(p.profile_has_key('demo', 'unorouter'))
        self.assertFalse(p.profile_has_key('demo', 'xingchi'))
        route = p.get_route('unorouter', 'demo')
        self.assertEqual((route['api_key'], route['key_env']), ('profile-secret', ref))
        self.assertEqual(route['base_url'], self.BASE)

    def test_set_profile_key_writes_only_target_profile(self):
        from dotenv import dotenv_values
        result = p.set_profile_key('demo', 'unorouter', 'new-secret')
        ref = p.connector.route_ref('unorouter', self.BASE)
        self.assertEqual(result['key_env'], ref)
        self.assertEqual(dotenv_values(self.profile / '.env')[ref], 'new-secret')
        self.assertNotIn('new-secret', (self.profile / 'config.yaml').read_text())
        self.assertFalse(dotenv_values(self.home / '.env').get(ref) if (self.home / '.env').exists() else False)
        self.assertEqual(p.get_route('unorouter', 'demo')['api_key'], 'new-secret')

    def test_set_profile_key_rejects_unknown_provider_and_bad_key(self):
        with self.assertRaises(ValueError):
            p.set_profile_key('demo', 'unknown-provider', 'secret')
        with self.assertRaises(ValueError):
            p.set_profile_key('demo', 'unorouter', 'bad key with spaces')
