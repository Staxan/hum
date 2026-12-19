"""Регрессионные тесты согласованного релиза hum 0.2.0.

Все данные и файлы состояния создаются во временных каталогах: рабочий
``~/.hermes`` тесты не изменяют.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

rules = importlib.import_module("rules")
watcher = importlib.import_module("watcher")
connector = importlib.import_module("connector")
hum = importlib.import_module("hum")


class RuleModes020Test(unittest.TestCase):
    """В релизе ровно два режима и нет отдельного флага уведомления."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hum-release-")
        self.env = patch.dict(os.environ, {"HERMES_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def payload(self, **kw):
        data = {
            "name": "Лимит цены",
            "target_model": "model-a",
            "switch_model": "model-b",
            "max_in": 1,
            "mode": "switch",
        }
        data.update(kw)
        return data

    def test_only_switch_and_pause_modes_are_accepted(self):
        self.assertEqual(rules.MODES, ("switch", "pause"))
        self.assertEqual(rules.normalize(self.payload(mode="switch"))["mode"], "switch")
        self.assertEqual(rules.normalize(self.payload(mode="pause"))["mode"], "pause")
        for old_mode in ("reserve", "notify", "teleport"):
            with self.subTest(mode=old_mode):
                with self.assertRaises(ValueError):
                    rules.normalize(self.payload(mode=old_mode))

    def test_old_reserve_and_notify_rows_are_migrated(self):
        # API принимает только новые режимы, но существующие строки старой БД
        # мигрируются при подключении к общей базе.
        with patch.dict(os.environ, {"HERMES_HOME": self.tmp.name}):
            with rules._LOCK:
                con = rules._connect()
                try:
                    con.execute(
                        "INSERT INTO rules (name,target_model,switch_model,max_in,mode,interval_min,created_at,updated_at) "
                        "VALUES ('Старое reserve','a','b',1,'reserve',5,0,0)"
                    )
                    con.execute(
                        "INSERT INTO rules (name,target_model,switch_model,max_in,mode,interval_min,created_at,updated_at) "
                        "VALUES ('Старое notify','a','b',1,'notify',5,0,0)"
                    )
                    con.commit()
                finally:
                    con.close()
            modes = sorted(r["mode"] for r in rules.list_rules())
            self.assertEqual(modes, ["pause", "switch"])

    def test_notify_checkbox_is_not_part_of_rule(self):
        rule = rules.create_rule(self.payload(notify=False))
        self.assertNotIn("notify", rule)

    def test_pause_rule_requires_another_model(self):
        with self.assertRaises(ValueError):
            rules.normalize(self.payload(mode="pause", switch_model=""))


class ProfilePauseHookTest(unittest.TestCase):
    """Профильная пауза блокирует inference только выбранного профиля."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hum-hook-")
        self.env = patch.dict(os.environ, {"HERMES_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_hook_blocks_only_paused_profile(self):
        rule = rules.create_rule({
            "name": "Пауза", "target_model": "model-a", "switch_model": "model-b",
            "max_in": 1, "mode": "pause",
        })
        rules.bind(rule["id"], "hefest")
        rules.set_binding(rule["id"], "hefest", state="paused")

        blocked = watcher.pre_llm_call(profile_id="hefest")
        self.assertEqual(blocked["action"], "block")
        self.assertIn("hefest", blocked["message"])
        self.assertIsNone(watcher.pre_llm_call(profile_id="mira"))

    def test_active_profile_is_not_blocked(self):
        rule = rules.create_rule({
            "name": "Пауза", "target_model": "model-a", "switch_model": "model-b",
            "max_in": 1, "mode": "pause",
        })
        rules.bind(rule["id"], "hefest")
        self.assertIsNone(watcher.pre_llm_call(profile_id="hefest"))

    def test_plugin_registers_pre_llm_hook(self):
        registered = {}

        class Ctx:
            def register_hook(self, name, callback):
                registered[name] = callback

            def register_tool(self, **kw):
                pass

        with patch.object(hum, "_ensure_server", return_value=None):
            hum.register(Ctx())
        self.assertIn("pre_llm_call", registered)
        self.assertEqual(registered["pre_llm_call"](profile_id="mira"), None)


    def test_pause_manual_resume_can_keep_target_model(self):
        rule = rules.create_rule({
            "name": "Пауза", "target_model": "model-a", "switch_model": "model-b",
            "max_in": 1, "mode": "pause",
        })
        rules.bind(rule["id"], "hefest")
        rules.set_binding(rule["id"], "hefest", state="paused")
        with patch.object(watcher.connector, "apply_model", return_value=(True, {})) as apply:
            result = watcher.confirm_pending(rule["id"], "hefest", action="resume")
        self.assertTrue(result["ok"])
        apply.assert_called_once_with("hefest", "model-a")
        self.assertEqual(rules.list_bindings()[0]["state"], "active")

class SelectedModelPriorityTest(unittest.TestCase):
    """Выбранная в мастере модель не должна молча уступать старой target_model."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hum-select-")
        self.env = patch.dict(os.environ, {"HERMES_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_selected_model_updates_existing_rule_target(self):
        old = rules.create_rule({
            "name": "Старое", "target_model": "old-model", "switch_model": "other-model",
            "max_in": 1, "mode": "switch",
        })
        updated = rules.update_rule(old["id"], {"target_model": "selected-model"})
        self.assertEqual(updated["target_model"], "selected-model")


class WatcherModeBehaviorTest(unittest.TestCase):
    """Наблюдатель реализует оба режима без отдельного notify-флага."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hum-tick-")
        self.env = patch.dict(os.environ, {"HERMES_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _binding(self, mode):
        rule = rules.create_rule({
            "name": "Тест", "target_model": "model-a", "switch_model": "model-b",
            "max_in": 1, "mode": mode,
        })
        rules.bind(rule["id"], "hefest")
        return rule

    def test_switch_mode_applies_other_model_automatically(self):
        self._binding("switch")
        with patch.object(watcher, "_load_prices", return_value=({"model-a": (2, 2)}, True)), \
             patch.object(watcher.connector, "apply_model", return_value=(True, {})) as apply:
            watcher._tick()
        apply.assert_called_once_with("hefest", "model-b")
        binding = rules.list_bindings()[0]
        self.assertEqual(binding["state"], "switched")

    def test_pause_mode_does_not_switch_model_but_blocks_profile(self):
        self._binding("pause")
        with patch.object(watcher, "_load_prices", return_value=({"model-a": (2, 2)}, True)), \
             patch.object(watcher.connector, "apply_model") as apply:
            watcher._tick()
        apply.assert_not_called()
        binding = rules.list_bindings()[0]
        self.assertEqual(binding["state"], "paused")
        blocked = watcher.pre_llm_call(profile_id="hefest")
        self.assertEqual(blocked["action"], "block")

class AsyncRestartTest(unittest.TestCase):
    """Restart общего gateway возвращает operation id и не ждёт в HTTP-запросе."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hum-restart-")
        self.env = patch.dict(os.environ, {"HERMES_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_multiplex_restart_is_asynchronous_operation(self):
        with patch("gateway.status.multiplexer_liveness_for_profile", return_value=(123, {})), \
             patch.object(connector.subprocess, "Popen") as popen:
            result = connector.restart_profile("hefest", asynchronous=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["operation_id"])
        self.assertEqual(result["state"], "started")
        self.assertNotEqual(result.get("old_pid"), result.get("new_pid"))
        popen.assert_called_once()

    def test_operation_state_can_be_read(self):
        with patch("gateway.status.multiplexer_liveness_for_profile", return_value=(123, {})), \
             patch.object(connector.subprocess, "Popen"):
            result = connector.restart_profile("hefest", asynchronous=True)
        state = connector.get_restart_operation(result["operation_id"])
        self.assertEqual(state["operation_id"], result["operation_id"])
        self.assertIn(state["state"], {"started", "waiting_old_pid", "ready", "failed"})

    def test_restart_helper_forces_interrupt_confirmation(self):
        helper = Path(__file__).resolve().parents[1] / "restart_helper.py"
        text = helper.read_text(encoding="utf-8")
        self.assertIn('"restart", "--yes", "--detach"', text)
        # Общий Gateway адресуется явно через default: bare-команда может
        # перечитать sticky active_profile и остановиться на другом профиле.
        self.assertIn('"-p", "default", "gateway"', text)

    def test_http_api_exposes_restart_operation(self):
        server = importlib.import_module("server")
        payload = {"operation_id": "op-test", "state": "ready", "new_pid": 456}
        with patch.object(server.connector, "get_restart_operation", return_value=payload):
            status, body = server.invoke_get("/api/operations/restart?id=op-test")
        self.assertEqual(status, 200)
        self.assertEqual(body["operation"]["state"], "ready")
        self.assertEqual(body["operation"]["new_pid"], 456)

    def test_http_api_rejects_missing_operation_id(self):
        server = importlib.import_module("server")
        status, body = server.invoke_get("/api/operations/restart")
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])


class SingletonTest(unittest.TestCase):
    """HTTP-сервер и watcher используют межпроцессные singleton-блокировки."""

    def test_server_and_watcher_keep_lock_handles_globally(self):
        server = importlib.import_module("server")
        self.assertTrue(hasattr(server, "_SERVER_LOCK_HANDLE"))
        self.assertTrue(hasattr(watcher, "_LOCK_HANDLE"))


class CentralInstallTest(unittest.TestCase):
    """Процедура централизованной установки готовит symlink, но не меняет home."""

    def test_deploy_script_exists_and_uses_symlink(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "deploy-central.sh"
        self.assertTrue(script.exists())
        text = script.read_text(encoding="utf-8")
        self.assertIn("ln -s", text)
        self.assertIn("plugins/hum", text)

    def test_deploy_dry_run_does_not_touch_hermes_home(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "deploy-central.sh"
        with tempfile.TemporaryDirectory(prefix="hum-deploy-") as directory:
            env = patch.dict(os.environ, {"HERMES_ROOT": directory})
            env.start()
            try:
                import subprocess
                result = subprocess.run([str(script)], check=False, capture_output=True, text=True)
            finally:
                env.stop()
            self.assertEqual(result.returncode, 0)
            self.assertIn("dry-run", result.stdout)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_deploy_apply_creates_backup_and_symlinks(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "deploy-central.sh"
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="hum-deploy-") as directory:
            root = Path(directory)
            central = root / "plugins" / "hum"
            central.mkdir(parents=True)
            (central / "plugin.yaml").write_text("name: hum\nversion: 0.2.0\n")
            profile_target = root / "profiles" / "hefest" / "plugins" / "hum"
            profile_target.mkdir(parents=True)
            (profile_target / "old.txt").write_text("old")
            env = patch.dict(os.environ, {
                "HERMES_ROOT": str(root), "HUM_APPLY": "1",
            })
            env.start()
            try:
                import subprocess
                result = subprocess.run(
                    [str(script), str(source)], check=False, capture_output=True, text=True
                )
            finally:
                env.stop()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(profile_target.is_symlink())
            self.assertEqual(profile_target.resolve(), central.resolve())
            self.assertTrue((root / "hum" / "backups").is_dir())
            self.assertFalse((central / ".git").exists())

    def test_plugin_manifest_declares_current_version_and_hook(self):
        manifest = (Path(__file__).resolve().parents[1] / "plugin.yaml").read_text(encoding="utf-8")
        self.assertIn("version: 1.3.0", manifest)
        self.assertIn("pre_llm_call", manifest)


class WebContractTest(unittest.TestCase):
    """Статический контракт интерфейса: два режима, разрешение и system notification."""

    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.js = (root / "web" / "app.js").read_text(encoding="utf-8")
        self.html = (root / "web" / "index.html").read_text(encoding="utf-8")

    def test_no_notify_checkbox_and_no_old_third_mode(self):
        self.assertNotIn("rf-notify", self.js)
        self.assertNotIn("Только уведомление", self.js)
        self.assertNotIn("Пауза (страховочная модель)", self.js)

    def test_notification_permission_and_test_exist(self):
        self.assertIn("Notification.requestPermission", self.js)
        self.assertIn("btn-notify-test", (Path(__file__).resolve().parents[1] / "web/settings.js").read_text(encoding="utf-8"))
        self.assertIn("new Notification", self.js)

    def test_another_model_wording(self):
        self.assertNotIn("дешёв", self.js.lower())
        self.assertIn("другую модель", self.js.lower())


if __name__ == "__main__":
    unittest.main()
