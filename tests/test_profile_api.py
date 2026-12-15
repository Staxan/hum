"""Контракт панели при работе с разными профилями."""
import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import server


class ProfileApiTest(unittest.TestCase):
    def setUp(self):
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.addCleanup(httpd.server_close)
        threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(httpd.shutdown)
        self.client = HTTPConnection('127.0.0.1', httpd.server_port, timeout=3)
        self.addCleanup(self.client.close)

    def post(self, path, **fields):
        self.client.request('POST', '/api/' + path, json.dumps(fields),
                            {'Content-Type': 'application/json'})
        response = self.client.getresponse()
        data = response.read()
        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
        return response.status, json.loads(data)

    def test_connect_selected_agent(self):
        with patch.object(server.providers, 'get_route') as route, \
             patch.object(server.connector, 'apply_route', return_value=(True, {})):
            server.connect('alpha', 'example', 'unorouter')
            route.assert_called_once_with('unorouter', 'alpha', 'example')

    def test_check_selected_agent(self):
        with patch.object(server.providers, 'check', return_value={'ok': True}) as check, \
             patch.object(server.providers, 'get_route'), \
             patch.object(server, 'probe_model', create=True, return_value=(True, {})):
            self.assertEqual(self.post('check', profile='alpha', model='example')[0], 200)
            check.assert_called_once_with('unorouter', 'example', 'alpha')

    def test_no_cached_ticket(self):
        with patch.object(server.providers, 'test_provider', return_value='unused'):
            self.assertEqual(self.post('providers/test', profile='alpha'), (200, {'ok': True}))

    def test_no_echo(self):
        with patch.object(server.providers, 'save', side_effect=ValueError('invalid test-marker')):
            status, result = self.post('providers/save', profile='alpha', api_key='test-marker')
            self.assertEqual(status, 400)
            self.assertNotIn('test-marker', str(result))
