"""Совпадение маршрутов инструментов и панели."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import hum
from hum import server


class Tools(unittest.TestCase):
    def setUp(self):
        ctx = Mock()
        hum._register_tools(ctx)
        self.tools = {call.kwargs['name']: call.kwargs for call in ctx.register_tool.call_args_list}

    def test_runtime_lifecycle(self):
        ctx = Mock()
        with patch.object(hum, '_ensure_server'), patch('hum.agent_proxy.install_runtime') as install:
            hum.register(ctx)
            install.assert_called_once_with()
            for call in ctx.on_unload.call_args_list:
                call.args[0]()
            install.return_value.assert_called_once_with()

    def test_schema(self):
        params = self.tools['hum_connect']['schema']['parameters']
        self.assertEqual(set(params.get('required', [])), {'profile', 'provider', 'model'})

    def test_catalog(self):
        row = dict(id='cloud', name='Cloud', models=['sample'])
        with patch.object(server.providers, 'list_public', return_value=[row]):
            data = json.loads(self.tools['hum_models']['handler']({'provider': 'cloud'}))
            self.assertEqual(data['models'][0]['id'], 'sample')
            self.assertIsNone(data['models'][0]['in'])

    def test_connect(self):
        row = dict(id='cloud', name='Cloud', models=['sample'])
        with (patch.object(server.providers, 'list_public', return_value=[row]),
              patch.object(server.providers, 'get_route', return_value=row),
              patch.object(server.rules, 'list_bindings', return_value=[]),
              patch.object(server.connector, 'apply_route', return_value=(True, {})) as apply,
              patch.object(server.connector, 'restart_profile') as restart):
            handler = self.tools['hum_connect']['handler']
            args = dict(profile='target', provider='cloud', model='sample')
            self.assertTrue(json.loads(handler(args))['ok'])
            apply.assert_called_once_with('target', 'sample', 'cloud', row)
            restart.assert_not_called()
            self.assertFalse(json.loads(handler(dict(args, model='unknown')))['ok'])
            apply.assert_called_once()
