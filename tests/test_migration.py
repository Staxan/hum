"""Перенос ключей только в изолированных профилях, без сети."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values
from ruamel.yaml import YAML

import connector
import providers

URL = 'https://example.org/v1'
KEY = 'dummy-local-key'


class Migration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / 'profiles' / 'demo'
        self.home.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.root)}, clear=True))
        self.cfg = self.home / 'config.yaml'
        self.env = self.home / '.env'
        self.cfg.write_text(f'model:\n  default: m\n  provider: custom\n  base_url: {URL}\n  api_key: {KEY}\n')
        self.probe = self.enterContext(patch.object(providers, '_probe', return_value=None))
        import migration
        self.api = migration

    def items(self):
        result = self.api.scan('demo')
        self.assertNotIn(KEY, json.dumps(result))
        return result['items']

    def test_scan_does_not_resolve_process_or_other_profiles(self):
        os.environ['REMOTE_KEY'] = KEY
        (self.root / '.env').write_text('REMOTE_KEY=other\n')
        with self.cfg.open('a') as out:
            out.write(f'providers:\n  remote: {{base_url: {URL}, key_env: REMOTE_KEY}}\n')
        before = self.cfg.read_bytes()
        self.assertEqual([(x['status'], x['can_migrate']) for x in self.items()],
                         [('inline', True), ('missing', False)])
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertFalse(self.env.exists())
        self.probe.assert_not_called()

    def test_confirm_inline(self):
        item, = self.items()
        self.probe.side_effect = ValueError(KEY)
        before = self.cfg.read_bytes()
        with self.assertRaises(ValueError) as failure:
            self.api.apply('demo', item['id'])
        self.assertNotIn(KEY, str(failure.exception))
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertFalse(self.env.exists())
        self.probe.assert_called_once_with(dict(profile='demo', base_url=URL, api_key=KEY,
                                                api_mode='chat_completions'), 'm')
        self.probe.side_effect = None
        result = self.api.apply('demo', item['id'])
        self.assertNotIn(KEY, json.dumps(result))
        model = YAML(typ='safe').load(self.cfg)['model']
        self.assertNotIn('api_key', model)
        self.assertEqual(dotenv_values(self.env)[model['key_env']], KEY)
        self.assertEqual(set(self.home.iterdir()), {self.cfg, self.env})
        self.assertEqual(self.items()[0]['status'], 'env')
        with self.assertRaises(ValueError):
            self.api.apply('demo', item['id'])

    def test_legacy_only_by_explicit_confirmation(self):
        path = providers._path()
        path.parent.mkdir()
        row = dict(id='demo1', name='Demo', base_url=URL, api_mode='chat_completions',
                   models=['a'], source='manual', api_key='legacy-value')
        path.write_text(json.dumps([row]))
        before = self.cfg.read_bytes()
        inline, legacy = self.items()
        self.assertEqual(legacy['status'], 'legacy')
        self.assertNotIn('legacy-value', str(legacy))
        ref = connector.route_ref('demo1', URL)
        self.env.write_text(f'{ref}=different\n')
        self.assertEqual(self.items()[1]['status'], 'conflict')
        with self.assertRaises(ValueError):
            self.api.apply('demo', legacy['id'])
        self.probe.assert_not_called()
        self.env.write_text(f'{ref}=legacy-value\n')
        self.api.apply('demo', self.items()[1]['id'])
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertEqual(dotenv_values(self.env)[ref], row.pop('api_key'))
        self.assertEqual(json.loads(path.read_text()), [row])
        self.assertEqual(self.items()[1]['status'], 'env')
        self.probe.assert_called_once()

    def test_shared_variable_must_not_supply_another_endpoint(self):
        with self.cfg.open('a') as out:
            out.write('  key_env: SHARED\ncustom_providers:\n'
                      '  - {base_url: https://other.org, api_key: "${SHARED}", model: n}\n')
        item = self.items()[0]
        self.assertEqual(item['status'], 'conflict')
        with self.assertRaises(ValueError):
            self.api.apply('demo', item['id'])
        self.probe.assert_not_called()
        self.assertFalse(self.env.exists())

    def test_no_staging_with_multiple_keys(self):
        with self.cfg.open('a') as stream:
            stream.write('providers: {other: {api_key: other-marker}}\n')
        with patch('tempfile.mkstemp', side_effect=AssertionError):
            self.api.apply('demo', self.items()[0]['id'])
        self.assertIn('other-marker', self.cfg.read_text())

    def test_rollback_after_source_write_error(self):
        original = self.cfg.read_bytes()
        self.env.write_text('KEEP=hello\n')
        with patch.object(connector, '_write_private', side_effect=OSError(KEY)):
            with self.assertRaises(ValueError):
                self.api.apply('demo', self.items()[0]['id'])
        self.assertEqual(self.cfg.read_bytes(), original)
        self.assertEqual(self.env.read_text(), 'KEEP=hello\n')

    def test_named_provider_duplicate_and_preserve_other_fields(self):
        self.cfg.write_text('model: {provider: custom:main, default: m}\n'
                            'providers:\n  main:\n'
                            f'    base_url: {URL}\n    api_key: {KEY}\n'
                            '    key_env: LOCAL_KEY\n    timeout: 30  # keep\n')
        self.env.write_text(f'LOCAL_KEY={KEY}\nLOCAL_KEY={KEY}\n')
        item = self.items()[1]
        self.api.apply('demo', item['id'])
        self.assertNotIn(KEY, self.cfg.read_text())
        self.assertIn('# keep', self.cfg.read_text())
        self.assertEqual(self.env.read_text().count('LOCAL_KEY='), 1)
        self.assertEqual(self.probe.call_args.args[1], 'm')

    def test_conflicting_env_duplicates(self):
        with self.cfg.open('a') as out:
            out.write('  key_env: LOCAL_KEY\n')
        self.env.write_text(f'LOCAL_KEY=different\nLOCAL_KEY={KEY}\n')
        self.assertEqual(self.items()[0]['status'], 'conflict')

    def test_reject_ambiguous_or_invalid_key(self):
        original = self.cfg.read_text()
        for fields in ['  key_env: A\n  api_key_env: B\n', '  key_cmd: other\n',
                       '  api_mode: unknown\n', '  key_env: bad-name\n']:
            with self.subTest(fields=fields):
                self.cfg.write_text(original + fields)
                self.assertFalse(self.items()[0]['can_migrate'])
        self.cfg.write_text(original.replace(KEY, '${invalid-value}'))
        self.assertFalse(self.items()[0]['can_migrate'])

    def test_secret_in_provider_alias_is_hidden(self):
        with self.cfg.open('a') as out:
            out.write(f'providers:\n  {KEY}: {{base_url: {URL}, model: n}}\n')
        self.items()

    def test_legacy_transfer_and_profile_binding(self):
        path = providers._path()
        path.parent.mkdir()
        row = dict(id='test', name='Demo', base_url=URL, api_mode='chat_completions',
                   models=['n'], source='manual', api_key='old-value')
        path.write_text(json.dumps([row]))
        (self.root / 'config.yaml').write_bytes(self.cfg.read_bytes())
        token = self.items()[1]['id']
        with self.assertRaises(ValueError):
            self.api.apply('default', token)
        self.probe.assert_not_called()
        self.api.apply('demo', token)
        self.assertEqual(dotenv_values(self.env)[connector.route_ref('test', URL)], 'old-value')
        self.assertNotIn('old-value', path.read_text())
        self.assertFalse((self.root / '.env').exists())

    def test_recheck_after_probe(self):
        token = self.items()[0]['id']
        updated = self.cfg.read_text().replace(KEY, 'changed')
        self.probe.side_effect = lambda *_: self.cfg.write_text(updated)
        with self.assertRaises(ValueError):
            self.api.apply('demo', token)
        self.assertEqual(self.cfg.read_text(), updated)
        self.assertFalse(self.env.exists())
