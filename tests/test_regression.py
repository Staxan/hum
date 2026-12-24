import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ruamel.yaml import YAML

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
catalog = importlib.import_module('hum.catalog')
connector = importlib.import_module('hum.connector')
server = importlib.import_module('hum.server')


class RegressionTests(unittest.TestCase):
    def test_public_catalog_without_prices(self):
        # Каталог с ценами недоступен, но список моделей API работает:
        # показываем модели с пустой ценой, а не пустую панель.
        api = {'data': [{'id': 'sample:free', 'owned_by': 'Example'}]}
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'HERMES_HOME': home}):
            with patch.object(catalog, '_get_json', side_effect=[
                    (False, 'HTTP 503'), (True, api)]), patch.object(
                    catalog.UnorouterSource, '_meta', return_value=None):
                data = catalog.catalog_for({'id': 'unorouter', 'models': []})
        self.assertEqual(data['models'][0]['id'], 'sample:free')
        self.assertIsNone(data['models'][0]['input_price'])
        self.assertTrue(data['sources']['api_models'])

    def test_prices_preserved_in_merged_catalog(self):
        # Цены приходят из публичного каталога UnoRouter уже в $/1M.
        public = {'models': [{'model_name': 'sample', 'vendor': 'Example',
                              'input_price': 0.5, 'output_price': 2}]}
        api = {'data': [{'id': 'sample', 'owned_by': 'Example'}]}
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'HERMES_HOME': home}):
            with patch.object(catalog, '_get_json', side_effect=[
                    (True, public), (True, api)]), patch.object(
                    catalog.UnorouterSource, '_meta', return_value={'context_window': 128000}):
                data = catalog.catalog_for({'id': 'unorouter', 'models': []})
        self.assertEqual(data['models'][0]['input_price'], 0.5)
        self.assertEqual(data['models'][0]['vendor'], 'Example')
        self.assertEqual(data['models'][0]['context_window'], 128000)
        self.assertEqual(data['sources']['price_source'], 'UnoRouter')

    def test_only_selected_config_is_changed(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'HERMES_HOME': directory}):
            root = Path(directory)
            home = root / 'profiles' / 'test'
            home.mkdir(parents=True)
            default = root / 'config.yaml'
            target = home / 'config.yaml'
            default.write_text('model: {default: original}\nother: default\n')
            target.write_text('# Профиль\nmodel:\n  default: old\n  provider: custom\n  api_key: ${TEST_KEY}\nother: target\n')
            before = target.read_bytes()
            self.assertEqual(connector.read_current_model(target), ('old', 'custom'))
            ok, result = connector.apply_model('test', 'new-model')
            self.assertTrue(ok, result)
            self.assertEqual(target.read_bytes(), before.replace(b'default: old', b'default: new-model'))
            self.assertIsNone(result['backup'])
            self.assertFalse(list(home.glob('*hum-backup*')))
            self.assertEqual(YAML(typ='safe').load(default.read_text())['other'], 'default')
            target.write_text('model: [invalid\n')
            ok, _ = connector.apply_model('test', 'third')
            self.assertFalse(ok)
            self.assertEqual(target.read_text(), 'model: [invalid\n')

    def test_served_profile_uses_host_gateway(self):
        with patch('gateway.status.get_running_pid', return_value=None), patch(
            'gateway.status.multiplexer_liveness_for_profile', return_value=(123, {})
        ) as probe:
            self.assertTrue(connector.gateway_running('hefest'))
            self.assertEqual(probe.call_args.args[0].name, 'hefest')

    def test_shared_gateway_restart_is_asynchronous(self):
        with patch('gateway.status.multiplexer_liveness_for_profile', return_value=(123, {})), patch.object(
            connector.subprocess, 'Popen'
        ) as start:
            result = connector.restart_profile('hefest', asynchronous=True)
        self.assertTrue(result['ok'])
        self.assertTrue(result['operation_id'])
        start.assert_called_once()

    def test_catalog_keeps_previous_prices_when_source_fails(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'HERMES_HOME': home}):
            public = {'models': [{'model_name': 'sample', 'input_price': 0.5}]}
            api = {'data': [{'id': 'sample'}]}
            with patch.object(catalog, '_get_json', side_effect=[
                    (True, public), (True, api)]), patch.object(
                    catalog.UnorouterSource, '_meta', return_value=None):
                first = server.get_catalog(force=True)
            with patch.object(catalog, '_get_json', return_value=(False, 'HTTP 503')):
                data = server.get_catalog(force=True)
        self.assertEqual(first['models'][0]['input_price'], 0.5)
        self.assertTrue(data['stale'])
        self.assertEqual(data['models'][0]['input_price'], 0.5)
