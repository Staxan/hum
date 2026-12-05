"""Тесты решения наблюдателя: срабатывать или нет.

Запуск: ``python3 -m unittest discover -s tests -v``
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HERMES_HOME", tempfile.mkdtemp(prefix="hum-tests-"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watcher import decide  # noqa: E402


class DecideTest(unittest.TestCase):
    def rule(self, **kw):
        base = {"max_in": 0.5, "max_out": 2.0}
        base.update(kw)
        return base

    def test_both_prices_within_thresholds(self):
        self.assertEqual(decide(self.rule(), 0.3, 1.0), "ok")

    def test_input_price_above_threshold(self):
        self.assertEqual(decide(self.rule(), 0.9, 1.0), "exceeded")

    def test_output_price_above_threshold(self):
        self.assertEqual(decide(self.rule(), 0.3, 3.0), "exceeded")

    def test_equal_to_threshold_is_ok(self):
        self.assertEqual(decide(self.rule(), 0.5, 2.0), "ok")

    def test_no_prices_means_no_data(self):
        self.assertEqual(decide(self.rule(), None, None), "no_data")

    def test_only_input_threshold_set(self):
        rule = {"max_in": 0.2, "max_out": None}
        self.assertEqual(decide(rule, 0.3, 999.0), "exceeded")
        self.assertEqual(decide(rule, 0.1, 999.0), "ok")

    def test_free_model_never_exceeds(self):
        self.assertEqual(decide(self.rule(), 0.0, 0.0), "ok")

    def test_missing_price_for_set_threshold_does_not_trigger(self):
        # Порог задан, цена неизвестна — переключаться нельзя.
        self.assertEqual(decide({"max_in": 0.1, "max_out": None}, None, None), "no_data")
        self.assertEqual(decide({"max_in": 0.1, "max_out": None}, None, 5.0), "ok")


if __name__ == "__main__":
    unittest.main()
