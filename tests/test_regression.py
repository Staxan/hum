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
        body = json.dumps({'data': [{'id': 'sample:free'}]})
        with patch.object(catalog, '_get', return_value=(True, body)) as request:
            with patch.object(catalog, 'fetch_page_metadata', return_value=(False, 'HTTP 403')):
                ok, result = catalog.merge_catalog('')
        self.assertTrue(ok)
        self.assertEqual(result['models'][0]['id'], 'sample:free')
        self.assertIsNone(result['models'][0]['input_price'])
        self.assertNotIn('Authorization', request.call_args.args[1])

    def test_prices_preserved_in_merged_catalog(self):
        model = catalog._flatten_model({'model_name': 'sample', 'input_price': 0.5, 'output_price': 2})
        with patch.object(catalog, 'fetch_page_metadata', return_value=(True, [model])), patch.object(
            catalog, 'fetch_models', return_value=(True, [{'id': 'sample', 'vendor': 'Example'}])
        ):
            ok, result = catalog.merge_catalog('')
        self.assertTrue(ok and result['sources']['page_metadata'])
        self.assertEqual(result['models'][0]['input_price'], 0.5)
        self.assertEqual(result['models'][0]['vendor'], 'Example')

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

    def test_catalog_keeps_previous_prices_when_page_fails(self):
        result = lambda price, metadata: (True, {
            'models': [{'id': 'sample', 'input_price': price}], 'sources': {'page_metadata': metadata},
        })
        with patch.object(server, '_CATALOG_CACHE', {'at': 0, 'data': None}), patch.object(
            catalog, 'merge_catalog', side_effect=[result(0.5, True), result(None, False)]
        ):
            server.get_catalog(force=True)
            data = server.get_catalog(force=True)
        self.assertTrue(data['stale'])
        self.assertEqual(data['models'][0]['input_price'], 0.5)
