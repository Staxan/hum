"""Проверка фактического адреса слушателя hum."""
import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import server


class PortTest(unittest.TestCase):
    def test_ephemeral_port(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as httpd, patch.object(server, 'api_key', return_value=''):
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            client = HTTPConnection('127.0.0.1', httpd.server_port, timeout=3)
            try:
                client.request('GET', '/api/health')
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)['port'], httpd.server_port)
                with patch.object(server.providers, 'manage', create=True) as manage:
                    client.request('POST', '/api/providers/manage',
                                   json.dumps(dict(provider_id='cloud', action='disable')),
                                   {'Content-Type': 'application/json'})
                    self.assertEqual(client.getresponse().status, 200)
                    manage.assert_called_once_with('cloud', 'disable')
                client.request('GET', '/api/health', headers={'Host': 'localhost:0'})
                self.assertEqual(client.getresponse().status, 403)
            finally:
                client.close()
                httpd.shutdown()
                worker.join()
