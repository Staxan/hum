"""Фоновый helper асинхронного перезапуска общего Hermes Gateway.

Helper переживает перезапуск HTTP-сервера, проверяет смену PID и готовность
``/api/health``. Никаких внешних зависимостей.
"""

from __future__ import annotations

import json
import os

if __package__:
    from . import portable
else:
    import portable
import re
import tempfile
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict


def _root() -> Path:
    home = Path(os.environ.get("HERMES_HOME", "").strip() or "~/.hermes").expanduser()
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
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(json.dumps(payload, ensure_ascii=False, indent=2).encode())
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes as ct
        from ctypes import wintypes as wt
        kernel = ct.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        kernel.CloseHandle.argtypes = [wt.HANDLE]
        # SYNCHRONIZE позволяет только ожидать завершения процесса.
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return ct.get_last_error() != 87  # Недействительный PID.
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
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
        port = int(os.environ.get("HUM_PORT", "8780"))
        if not 1 <= port <= 65535:
            return False
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            body = json.loads(response.read().decode("utf-8"))
            return response.status == 200 and bool(body.get("ok"))
    except (OSError, ValueError, urllib.error.URLError):
        return False


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        return 2
    operation_id, profile, old_pid_raw, wait_raw = argv[1:]
    if not re.fullmatch('[a-f0-9]{32}', operation_id) or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', profile):
        return 2
    old_pid = int(old_pid_raw)
    wait_s = int(wait_raw)
    state = _read(operation_id)
    state.update(state="waiting_old_pid", old_pid=old_pid, helper_pid=os.getpid())
    _write(operation_id, state)

    # Сначала инициируем рестарт штатной командой. Она не блокирует helper.
    import subprocess
    try:
        if _multiplex_pid(profile) != old_pid:
            raise RuntimeError("Gateway изменился до запуска операции")
        cmd = ["hermes", "-p", "default", "gateway", "restart", "--yes", "--detach"]
        try:
            from gateway.host_topology import host_gateway_topology
        except ImportError:
            topology = None
        else:
            topology = host_gateway_topology()
        if topology is not None:
            if topology.pid != old_pid:
                raise RuntimeError("Изменился владелец Gateway")
            owner = topology.home or _root()
            if owner != _root():
                if owner.parent != _root() / 'profiles' or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', owner.name):
                    raise RuntimeError("Неизвестный владелец Gateway")
                cmd[2] = owner.name
                cmd.append('--all')
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, **portable.detached(),
        )
    except Exception as exc:
        state.update(state="failed", error=f"Не удалось запустить рестарт: {exc}")
        _write(operation_id, state)
        return 1

    deadline = time.time() + wait_s
    while time.time() < deadline:
        code = proc.poll()
        if code:
            state.update(state="failed", error=f"Рестарт завершился с кодом {code}")
            _write(operation_id, state)
            return 1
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
