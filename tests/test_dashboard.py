"""Проверки статистики и разделения каталогов hum."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import dashboard


class DashboardTest(unittest.TestCase):
    def test_period_and_partial_cost(self):
        with tempfile.TemporaryDirectory() as path:
            db = Path(path) / 'state.db'
            self.assertIsNone(dashboard.usage(path, 1)['cost'])
            self.assertFalse(db.exists())
            con = sqlite3.connect(db)
            con.execute('CREATE TABLE sessions(started_at, input_tokens, output_tokens, api_call_count, actual_cost_usd)')
            con.executemany('INSERT INTO sessions VALUES(?,?,?,?,?)', [(999999, 4, 6, 2, 0), (800000, 50, 10, 3, None)])
            con.commit()
            con.close()
            with patch('dashboard.time.time', return_value=1000000):
                day = dashboard.usage(path, 1)
                self.assertEqual((day['tokens'], day['requests'], day['cost']), (10, 2, 0))
                week = dashboard.usage(path, 7)
                self.assertEqual(week['tokens'], 70)
                self.assertIsNone(week['cost'])

    def test_no_price_is_not_free(self):
        data = dashboard.catalog_for({'id':'other','name':'Другой','models':['chat']})
        model = data['models'][0]
        self.assertIsNone(model['input_price'])
        self.assertFalse(model['is_free'])
        self.assertIsNone(model['online'])
