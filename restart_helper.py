"""Фоновый helper асинхронного перезапуска общего Hermes Gateway.

Helper переживает перезапуск HTTP-сервера, проверяет смену PID и готовность
``/api/health``. Никаких внешних зависимостей.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict


def _root() -> Path:
    home = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
    if home.parent.name == "profiles":
        home = home.parent.parent
    return home


def _operation_path(operation_id: str) -> Path:
    return _root() / "hum" / "operations" / f"{operation_id}.json"


def _read(operation_id: str) -> Dict[str, Any]:
    try:
        return json.loads(_operation_path(operation_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(operation_id: str, payload: Dict[str, Any]) -> None:
    path = _operation_path(operation_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def _multiplex_pid(profile: str) -> int | None:
    try:
        from gateway.status import multiplexer_liveness_for_profile
        home = _root() if profile == "default" else _root() / "profiles" / profile
        found = multiplexer_liveness_for_profile(home)
        return int(found[0]) if found else None
    except (ImportError, OSError):
        return None


def _health_ready() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8780/api/health", timeout=2) as response:
            body = json.loads(response.read().decode("utf-8"))
            return response.status == 200 and bool(body.get("ok"))
    except (OSError, ValueError, urllib.error.URLError):
        return False


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        return 2
    operation_id, profile, old_pid_raw, wait_raw = argv[1:]
    old_pid = int(old_pid_raw)
    wait_s = int(wait_raw)
    state = _read(operation_id)
    state.update(state="waiting_old_pid", old_pid=old_pid)
    _write(operation_id, state)

    # Сначала инициируем рестарт штатной командой. Она не блокирует helper.
    import subprocess
    try:
        subprocess.Popen(
            ["hermes", "-p", "default", "gateway", "restart", "--yes", "--detach"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
    except Exception as exc:
        state.update(state="failed", error=f"Не удалось запустить рестарт: {exc}")
        _write(operation_id, state)
        return 1

    deadline = time.time() + wait_s
    while time.time() < deadline:
        if _pid_alive(old_pid):
            time.sleep(1)
            continue
        new_pid = _multiplex_pid(profile)
        if new_pid and new_pid != old_pid and _health_ready():
            state.update(state="ready", new_pid=new_pid, finished_at=time.time())
            _write(operation_id, state)
            return 0
        time.sleep(1)

    state.update(state="failed", error="Новый gateway не подтверждён за отведённое время")
    _write(operation_id, state)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
