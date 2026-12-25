"""Проверка доступа к hum по публичному адресу из HUM_PUBLIC_HOSTS."""
import os
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import server


class PublicHostsTest(unittest.TestCase):
    def _get_status(self, port: int, headers: dict) -> int:
        """Отдельное соединение на запрос: 403 закрывает keep-alive."""
        client = HTTPConnection('127.0.0.1', port, timeout=3)
        try:
            client.request('GET', '/api/health', headers=headers)
            response = client.getresponse()
            response.read()
            return response.status
        finally:
            client.close()

    def test_env_host_allowed(self):
        """Адрес из HUM_PUBLIC_HOSTS пускается; чужой хост и чужой Origin — 403."""
        with patch.dict(os.environ, {'HUM_PUBLIC_HOSTS': '192.168.1.140'}), \
                patch.object(server, 'api_key', return_value=''):
            with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as httpd:
                worker = threading.Thread(target=httpd.serve_forever, daemon=True)
                worker.start()
                try:
                    port = httpd.server_port
                    self.assertEqual(self._get_status(port, {'Host': f'192.168.1.140:{port}'}), 200)
                    self.assertEqual(
                        self._get_status(port, {'Host': f'192.168.1.140:{port}',
                                                'Origin': f'http://192.168.1.140:{port}'}), 200)
                    # Соседний адрес в списке не указан — по-прежнему закрыт.
                    self.assertEqual(self._get_status(port, {'Host': f'192.168.1.141:{port}'}), 403)
                    # Origin с другого сайта не совпадает с Host.
                    self.assertEqual(
                        self._get_status(port, {'Host': f'192.168.1.140:{port}',
                                                'Origin': 'http://evil.example'}), 403)
                finally:
                    httpd.shutdown()
                    worker.join()

    def test_env_port_mismatch_ignored(self):
        """Если порт в HUM_PUBLIC_HOSTS не совпадает со слушателем — адрес не добавляется."""
        with patch.dict(os.environ, {'HUM_PUBLIC_HOSTS': '192.168.1.140:9999'}), \
                patch.object(server, 'api_key', return_value=''):
            with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as httpd:
                worker = threading.Thread(target=httpd.serve_forever, daemon=True)
                worker.start()
                try:
                    port = httpd.server_port
                    self.assertEqual(self._get_status(port, {'Host': f'192.168.1.140:{port}'}), 403)
                finally:
                    httpd.shutdown()
                    worker.join()


if __name__ == '__main__':
    unittest.main()
