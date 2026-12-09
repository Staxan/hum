"""Подключение выбранной модели к профилю Hermes.

Что делает «Подключить»:
  1. Находит профиль агента (каталог ``~/.hermes/profiles/<name>`` + дефолтный ``~/.hermes``).
  2. Пишет ``model.default`` в его ``config.yaml`` через ``atomic_config_write`` — с бэкапом
     файла и без риска оставить обрезанный YAML.
  3. Сбрасывает ``model_override`` в ``sessions.json``: сессионный override имеет приоритет
     над конфигом, поэтому старый ручной ``/model`` иначе победил бы свежее значение.
  4. Перезапускает gateway этого профиля.

Модель пишется прямо в ``model.default``, а не через ``${VAR}``: gateway читает конфиг
через ``read_raw_config()``, который НЕ раскрывает переменные окружения — плейсхолдер
остался бы строкой. Это проверено живьём, см. README.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Профили, которые всегда доступны как агенты, плюс всё, что реально лежит на диске.
DEFAULT_AGENT_LABELS = {
    "default": "Гера",
    "hefest": "Гефест",
    "mira": "Мира",
    "nika-redaktor": "Ника",
    "tim": "Тим",
}


def hermes_home() -> Path:
    """Корень Hermes текущего процесса."""
    # Resolve every agent relative to the shared Hermes root, not the
    # profile-local HERMES_HOME used by the Gateway that loaded this plugin.
    # This central hum instance must be able to manage sibling profiles.
    env_home = os.environ.get("HERMES_HOME", "").strip()
    home = Path(env_home).expanduser() if env_home else Path.home() / ".hermes"
    if home.parent.name == "profiles":
        home = home.parent.parent
    return home


def profiles_root() -> Path:
    """Каталог профилей (внутри дефолтного Hermes — profiles/)."""
    home = hermes_home()
    # В мультиплекс-режиме HERMES_HOME уже указывает на профиль; ищем общий корень.
    if home.parent.name == "profiles":
        return home.parent
    return home / "profiles"


def list_profiles() -> List[dict]:
    """Все профили: имя, текущая модель, запущен ли gateway."""
    root = profiles_root()
    found: List[dict] = []

    # Дефолтный профиль — каталог Hermes. Если HERMES_HOME уже указывает на профиль,
    # корень профилей — его родитель, а дефолтный профиль лежит уровнем выше.
    default_home = root.parent if root.name == "profiles" else root
    candidates = [("", default_home)]
    if root.is_dir():
        candidates += [(p.name, p) for p in sorted(root.iterdir()) if p.is_dir()]

    seen = set()
    for name, home in candidates:
        cfg = home / "config.yaml"
        if not cfg.exists() or home in seen:
            continue
        seen.add(home)
        model, provider = read_current_model(cfg)
        found.append({
            "id": name or "default",
            "label": DEFAULT_AGENT_LABELS.get(name or "default", name or "Гера"),
            "home": str(home),
            "model": model,
            "provider": provider,
            "config_path": str(cfg),
        })
    return found


def read_current_model(config_path: Path) -> Tuple[str, str]:
    """Текущие (model.default, provider) из config.yaml. Безопасный разбор: при битом YAML — пусто."""
    try:
        from ruamel.yaml import YAML

        data = YAML(typ="safe").load(config_path.read_text(encoding="utf-8")) or {}
    except Exception:
        return "", ""
    model_cfg = data.get("model") if isinstance(data, dict) else None
    if isinstance(model_cfg, dict):
        return str(model_cfg.get("default") or ""), str(model_cfg.get("provider") or "")
    if isinstance(model_cfg, str):
        return model_cfg, ""
    return "", ""


def _backup_config(config_path: Path) -> Optional[Path]:
    """Скопировать config.yaml в .backup — за один шаг от отката."""
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = config_path.with_suffix(f".yaml.hum-backup-{stamp}")
        shutil.copy2(config_path, backup)
        return backup
    except Exception:
        return None


def apply_model(profile_id: str, model_id: str) -> Tuple[bool, Dict[str, Any]]:
    """Записать модель в config.yaml профиля. (ok, детали/ошибка)."""
    profiles = {p["id"]: p for p in list_profiles()}
    profile = profiles.get(profile_id)
    if not profile:
        return False, {"error": f"Профиль «{profile_id}» не найден"}
    # UnoRouter accepts plain model ids as well as vendor-prefixed ids and
    # tagged/free-tier ids. Do not require ':' or '/': models such as
    # ``gpt-6.1-sol`` and ``gpt-6-luna`` are valid identifiers.
    if not model_id or any(ch.isspace() for ch in model_id) or len(model_id) > 200:
        return False, {"error": "Некорректное имя модели"}

    config_path = Path(profile["config_path"])

    try:
        from hermes_cli.config import atomic_config_write, require_readable_config_before_write

        cfg = require_readable_config_before_write(config_path)
        model_cfg = cfg.get("model")
        if not isinstance(model_cfg, dict):
            model_cfg = {}
            cfg["model"] = model_cfg
        model_cfg["default"] = model_id
        backup = _backup_config(config_path)
        if backup is None:
            return False, {"error": "Не удалось сохранить резервную копию config.yaml"}
        atomic_config_write(config_path, cfg)
    except Exception as exc:
        return False, {"error": f"Не удалось обновить config.yaml ({type(exc).__name__})"}

    written, _ = read_current_model(config_path)
    if written != model_id:
        return False, {"error": f"Запись не подтверждена: в файле «{written}»"}

    cleared = clear_session_override(profile["home"])

    return True, {
        "profile": profile["id"],
        "label": profile["label"],
        "model": model_id,
        "config_path": str(config_path),
        "backup": str(backup) if backup else None,
        "session_override_cleared": cleared,
    }


def clear_session_override(profile_home: str) -> bool:
    """Сбросить model_override в sessions.json — иначе старый /model перебьёт конфиг."""
    sessions_file = Path(profile_home) / "sessions" / "sessions.json"
    if not sessions_file.exists():
        return False
    try:
        raw = json.loads(sessions_file.read_text(encoding="utf-8"))
    except Exception:
        return False
    if isinstance(raw, dict) and "sessions" in raw:
        raw = raw["sessions"]
    if not isinstance(raw, dict):
        return False
    changed = False
    for entry in raw.values():
        if isinstance(entry, dict) and entry.get("model_override"):
            entry["model_override"] = None
            changed = True
    if changed:
        try:
            sessions_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            return False
    return changed


def _operations_dir() -> Path:
    """Каталог состояний фоновых операций в общем хранилище hum."""
    path = hermes_home() / "hum" / "operations"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_operation(operation_id: str, payload: Dict[str, Any]) -> None:
    path = _operations_dir() / f"{operation_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def get_restart_operation(operation_id: str) -> Optional[Dict[str, Any]]:
    """Прочитать состояние фонового restart; отсутствующая операция — None."""
    path = _operations_dir() / f"{str(operation_id)}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _restart_helper_script() -> Path:
    """Маленький helper запускается отдельным процессом и переживает gateway."""
    return Path(__file__).resolve().parent / "restart_helper.py"


def restart_profile(profile_id: str, wait_s: int = 90, asynchronous: bool = False) -> Any:
    """Перезапустить gateway профиля.

    Для общего multiplex Gateway HTTP-вызов обязан завершиться до рестарта.
    Поэтому запускается отдельный helper, а клиенту сразу возвращается operation id.
    Helper проверяет исходный PID, дожидается нового PID и готовности health.
    """
    home = hermes_home() if profile_id == "default" else profiles_root() / profile_id
    multiplex_pid: Optional[int] = None
    try:
        from gateway.status import multiplexer_liveness_for_profile
        mux = multiplexer_liveness_for_profile(home)
        if mux:
            multiplex_pid = int(mux[0])
    except (ImportError, OSError):
        pass

    if multiplex_pid is not None and asynchronous:
        operation_id = uuid.uuid4().hex
        state = {
            "operation_id": operation_id, "state": "started", "profile": profile_id,
            "old_pid": multiplex_pid, "new_pid": None, "created_at": time.time(),
        }
        _write_operation(operation_id, state)
        cmd = [
            sys.executable, str(_restart_helper_script()), operation_id, str(profile_id),
            str(multiplex_pid), str(wait_s),
        ]
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, start_new_session=True,
            )
        except Exception as exc:
            state.update(state="failed", error=f"Не удалось запустить helper: {exc}")
            _write_operation(operation_id, state)
            return {"ok": False, "error": state["error"], "operation_id": operation_id}
        state.update(helper_pid=int(getattr(proc, "pid", 0) or 0))
        _write_operation(operation_id, state)
        return {"ok": True, "operation_id": operation_id, "state": "started",
                "old_pid": multiplex_pid, "new_pid": None}

    # Отдельный профиль: прежнее поведение, ожидание живого gateway.
    if multiplex_pid is not None:
        return {"ok": False, "error": "Общий multiplex Gateway перезапускается асинхронно",
                "operation_id": None}
    cmd = ["hermes", "-p", profile_id, "gateway", "restart"]
    logs_dir = Path(hermes_home()) / "logs"
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        log = open(logs_dir / "hum-restart.log", "a", encoding="utf-8")
    except Exception:
        log = subprocess.DEVNULL  # type: ignore[assignment]
    try:
        proc = subprocess.Popen(
            cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return {"ok": False, "error": "Команда hermes не найдена в PATH"}
    except Exception as exc:
        return {"ok": False, "error": f"Не удалось запустить рестарт: {exc}"}
    finally:
        try:
            if hasattr(log, "close"):
                log.close()
        except Exception:
            pass
    deadline = time.time() + wait_s
    while time.time() < deadline:
        time.sleep(2)
        if proc.poll() is not None:
            return {"ok": False, "error": f"Рестарт завершился с кодом {proc.returncode}"}
        if gateway_running(profile_id):
            return {"ok": True, "message": "gateway запущен"}
    return {"ok": False, "error": f"Gateway не поднялся за {wait_s} с"}


def gateway_running(profile_id: str) -> Optional[bool]:
    """Проверить отдельный или общий gateway по штатному статусу Hermes."""
    home = hermes_home()
    if profile_id != "default":
        home = profiles_root() / profile_id
    try:
        from gateway.status import get_running_pid, multiplexer_liveness_for_profile

        return bool(get_running_pid(home / "gateway.pid", cleanup_stale=False)
                    or multiplexer_liveness_for_profile(home))
    except (ImportError, OSError):
        return None