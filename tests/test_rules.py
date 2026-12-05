"""Тесты хранилища правил и журнала (без сети и без gateway).

Запуск: ``python3 -m unittest discover -s tests -v``
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

# Изолированный HERMES_HOME: тесты не должны трогать рабочие правила.
_TMP = tempfile.mkdtemp(prefix="hum-tests-")
os.environ["HERMES_HOME"] = _TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rules  # noqa: E402


def _payload(**kw):
    base = {
        "name": "Экономный",
        "target_model": "model-a",
        "switch_model": "model-b",
        "max_in": 0.5,
        "max_out": 2.0,
        "mode": "reserve",
        "interval_min": 5,
        "notify": True,
        "auto_restart": True,
    }
    base.update(kw)
    return base


class NormalizeTest(unittest.TestCase):
    def test_requires_name(self):
        with self.assertRaises(ValueError):
            rules.normalize(_payload(name="  "))

    def test_requires_target_model(self):
        with self.assertRaises(ValueError):
            rules.normalize(_payload(target_model=""))

    def test_requires_at_least_one_threshold(self):
        with self.assertRaises(ValueError):
            rules.normalize({**_payload(max_in=None), "max_out": None})

    def test_switch_mode_requires_model(self):
        with self.assertRaises(ValueError):
            rules.normalize(_payload(switch_model="", reserve_model="", mode="reserve"))

    def test_interval_minimum_is_one_minute(self):
        with self.assertRaises(ValueError):
            rules.normalize(_payload(interval_min=0))
        self.assertEqual(rules.normalize(_payload(interval_min=1))["interval_min"], 1)

    def test_negative_threshold_rejected(self):
        with self.assertRaises(ValueError):
            rules.normalize(_payload(max_in=-1))

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            rules.normalize(_payload(mode="teleport"))

    def test_notify_mode_allows_no_switch_model(self):
        data = rules.normalize(_payload(mode="notify", switch_model="", reserve_model=""))
        self.assertEqual(data["mode"], "notify")
        self.assertIsNone(data["switch_model"])


class RulesStorageTest(unittest.TestCase):
    def setUp(self):
        for rule in rules.list_rules():
            rules.delete_rule(int(rule["id"]))

    def test_create_and_read(self):
        rule = rules.create_rule(_payload())
        self.assertIsInstance(rule["id"], int)
        self.assertEqual(rule["name"], "Экономный")
        self.assertEqual(rule["mode"], "reserve")
        self.assertTrue(rule["enabled"])

    def test_update_keeps_other_fields(self):
        rule = rules.create_rule(_payload())
        updated = rules.update_rule(rule["id"], {"max_in": 0.25})
        self.assertEqual(updated["max_in"], 0.25)
        self.assertEqual(updated["max_out"], 2.0)
        self.assertEqual(updated["name"], "Экономный")

    def test_delete_removes_bindings(self):
        rule = rules.create_rule(_payload())
        rules.bind(rule["id"], "hefest")
        self.assertTrue(rules.delete_rule(rule["id"]))
        self.assertEqual(rules.list_bindings(), [])

    def test_bind_is_unique_per_rule_and_profile(self):
        rule = rules.create_rule(_payload())
        rules.bind(rule["id"], "hefest")
        rules.bind(rule["id"], "hefest")
        self.assertEqual(len(rules.list_bindings()), 1)

    def test_same_rule_can_be_bound_to_many_profiles(self):
        rule = rules.create_rule(_payload())
        rules.bind(rule["id"], "hefest")
        rules.bind(rule["id"], "tim")
        self.assertEqual(len(rules.list_bindings()), 2)

    def test_journal_records_create_and_update(self):
        rule = rules.create_rule(_payload())
        rules.update_rule(rule["id"], {"max_in": 0.1})
        events = [e["event"] for e in rules.list_journal(limit=20)]
        self.assertIn("created", events)
        self.assertIn("updated", events)

    def test_events_are_returned_after_id(self):
        first = rules.add_event("confirm", "Требуется переключение", "hefest")
        rules.add_event("switch", "Переключение", "hefest")
        items = rules.list_events(since_id=first)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "switch")


if __name__ == "__main__":
    unittest.main()
