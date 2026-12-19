"""Подключение выбранной модели к профилю Hermes.

Что делает «Подключить»:
  1. Находит профиль агента (каталог ``~/.hermes/profiles/<name>`` + дефолтный ``~/.hermes``).
  2. Записывает ``model.default`` в ``config.yaml`` с проверкой и откатом в памяти.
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

if __package__:
    from . import portable, profile_store
else:
    import portable, profile_store
import ipaddress
import re
import hashlib
import socket
import tempfile
import sqlite3
import subprocess
from contextlib import closing
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_AGENT_LABELS = {"default": "default"}


_valid_profile = profile_store._valid_profile
hermes_home = profile_store.hermes_home


def profiles_root() -> Path:
    """Каталог профилей (внутри дефолтного Hermes — profiles/)."""
    return hermes_home() / "profiles"


def list_profiles() -> List[dict]:
    """Профили с собственным config.yaml, начиная с основного."""
    root = profiles_root()
    found: List[dict] = []
    candidates = [("default", root.parent)]
    if root.is_dir() and not root.is_symlink():
        candidates.extend((p.name, p) for p in sorted(root.iterdir())
                          if p.name != "default" and _valid_profile(p.name) and p.is_dir())
    for name, home in candidates:
        cfg = home / "config.yaml"
        if home.is_symlink() or cfg.is_symlink() or not cfg.is_file():
            continue
        model, provider, base_url, key_env = _read_route(cfg)
        found.append({
            "id": name or "default",
            "label": DEFAULT_AGENT_LABELS.get(name, name),
            "home": str(home),
            "model": model,
            "provider": provider,
            "base_url": base_url,
            "route_ref": key_env if key_env.startswith("HUM_ROUTE_") else "",
            "config_path": str(cfg),
        })
    return found


def read_current_model(config_path: Path) -> Tuple[str, str]:
    """Текущие (model.default, provider) из config.yaml. Безопасный разбор: при битом YAML — пусто."""
    return _read_route(config_path)[:2]


def _safe_url(url: Any) -> str:
    if not isinstance(url, str) or re.search(r'[\s\\?#\x00-\x1f\x7f]|\$\{', url):
        return ""
    try:
        parts = urlsplit(url)
        if (parts.scheme in ('http', 'https') and parts.hostname and parts.username is None
                and parts.port != 0 and '%' not in parts.netloc):
            return url
    except ValueError:
        pass
    return ""


def _local_ip(ip: Any) -> bool:
    """IP из этой машины или частной сети: петля, LAN, link-local."""
    try:
        addr = ipaddress.ip_address(str(ip).split('%')[0])
    except ValueError:
        return False
    return not addr.is_unspecified and (addr.is_loopback or addr.is_private or addr.is_link_local)


def is_local_url(url: Any) -> bool:
    """Адрес локального сервера (Ollama, LM Studio, vLLM) — работает без ключа.

    Локальным считается http/https без логина и параметров, если хост — петля,
    частный или link-local адрес, либо имя без точки / с суффиксом .local, .lan,
    .internal, .localhost. Имена, которые не разрешаются в этой среде, всё равно
    признаются локальными по суффиксу; всё остальное требует публичный адрес и ключ.
    """
    if not isinstance(url, str) or not url:
        return False
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').rstrip('.').lower()
        port = parts.port
        if (parts.scheme not in ('http', 'https') or not host or parts.username is not None
                or port == 0 or any(c in url for c in '? #\\') or '%' in host or not url.isascii()):
            return False
        try:
            return _local_ip(ipaddress.ip_address(host))
        except ValueError:
            pass
        if (host == 'localhost' or host.endswith(('.localhost', '.local', '.lan', '.internal'))
                or '.' not in host):
            return True
        addresses = socket.getaddrinfo(host, port or (443 if parts.scheme == 'https' else 80),
                                       type=socket.SOCK_STREAM)
        return bool(addresses) and all(_local_ip(a[4][0]) for a in addresses)
    except (ValueError, OSError, OverflowError):
        return False


def _read_route(config_path: Path) -> Tuple[str, str, str, str]:
    try:
        from ruamel.yaml import YAML

        data = YAML(typ="safe").load(config_path.read_text(encoding="utf-8")) or {}
    except Exception:
        return "", "", "", ""
    model_cfg = data.get("model") if isinstance(data, dict) else None
    if isinstance(model_cfg, dict):
        return (str(model_cfg.get("default") or ""), str(model_cfg.get("provider") or ""),
                _safe_url(model_cfg.get("base_url")), str(model_cfg.get("key_env") or ""))
    if isinstance(model_cfg, str):
        return model_cfg, "", "", ""
    return "", "", "", ""


def _block_style(node):
    """Снять flow-стиль у загруженного документа.

    config.yaml может оказаться JSON: ruamel сохранил бы его в фигурных скобках,
    а компактная запись вида {provider: custom:x} не читается безопасным парсером.
    """
    if isinstance(node, (dict, list)):
        fa = getattr(node, 'fa', None)
        if fa is not None:
            fa.set_block_style()
    if isinstance(node, dict):
        for value in node.values():
            _block_style(value)
    elif isinstance(node, list):
        for value in node:
            _block_style(value)


def _save_yaml(path, config):
    """Запись без промежуточных копий старых секретов на диске."""
    import io
    from ruamel.yaml import YAML
    _block_style(config)
    stream = io.StringIO()
    YAML().dump(config, stream)
    _write_private(path, stream.getvalue().encode('utf-8'))


def _rollback(undo: dict, error: str) -> str:
    for target, content in reversed(undo.items()):
        try:
            if target.name == '.env':
                profile_store.restore_env(target.parent, content)
            elif content is None:
                target.unlink(missing_ok=True)
            elif not target.exists() or target.read_bytes() != content:
                _write_private(target, content)
        except (OSError, ValueError):
            error += '. Неполный откат изменений'
    return error


def _serialized(fn):
    from functools import wraps

    @wraps(fn)
    def locked(*args, **kwargs):
        with _WRITE_LOCK:
            return fn(*args, **kwargs)
    return locked


@_serialized
def apply_model(profile_id: str, model_id: str) -> Tuple[bool, Dict[str, Any]]:
    """Записать модель в config.yaml профиля. (ok, детали/ошибка)."""
    profiles = {p["id"]: p for p in list_profiles()}
    profile = profiles.get(profile_id)
    if not profile:
        return False, {"error": f"Профиль «{profile_id}» не найден"}
    # UnoRouter accepts plain model ids as well as vendor-prefixed ids and
    # tagged/free-tier ids. Do not require ':' or '/': models such as
    # ``gpt-6.1-sol`` and ``gpt-6-luna`` are valid identifiers.
    if (not isinstance(model_id, str) or not 0 < len(model_id) <= 200
            or not model_id.isprintable() or re.search(r'\s|\$\{', model_id)):
        return False, {"error": "Некорректное имя модели"}

    config_path = Path(profile["config_path"])
    undo = {}

    try:
        from ruamel.yaml import YAML
        config_path = profile_store.home(profile_id) / 'config.yaml'
        cfg = YAML().load(config_path.read_bytes()) or {}
        model_cfg = cfg.get("model")
        if not isinstance(model_cfg, dict):
            model_cfg = {}
            cfg["model"] = model_cfg
        model_cfg["default"] = model_id
        undo[config_path] = config_path.read_bytes()
        _save_yaml(config_path, cfg)
        portable.protect(config_path)
        if read_current_model(config_path)[0] != model_id:
            raise ValueError
        cleared = _clear_overrides(config_path.parent, profile_id, undo)
    except Exception as exc:
        error = f"Не удалось обновить config.yaml ({type(exc).__name__})"
        return False, {"error": _rollback(undo, error)}

    return True, {
        "profile": profile["id"],
        "label": profile["label"],
        "model": model_id,
        "config_path": str(config_path),
        "backup": None,
        "session_override_cleared": cleared,
    }


_WRITE_LOCK = profile_store.lock


def _write_private(path: Path, content: bytes) -> None:
    if path.exists() and (path.name == 'config.yaml' or (
            path.name == 'providers.json' and any(row.get('api_key') for row in json.loads(content)))):
        # Во время миграции в документе ещё могут оставаться другие ключи.
        with profile_store.lock:
            profile_store._update(path, lambda _: content)
        return
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            portable.protect(Path(tmp))
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _clear_json(path: Path, belongs, undo: dict) -> bool:
    if not path.exists():
        return False
    before = path.read_bytes()
    raw = json.loads(before)
    entries = raw.get('sessions', raw)
    changed = False
    for key, entry in entries.items():
        if belongs(key) and isinstance(entry, dict) and entry.get('model_override'):
            entry['model_override'] = None
            changed = True
    if changed:
        undo[path] = before
        _write_private(path, json.dumps(raw, ensure_ascii=False, indent=2).encode())
    return changed


def _clear_overrides(home: Path, profile_id: str, undo: dict) -> bool:
    # Hermes keeps multiplexed routes in the host index under agent:<profile>:.
    ns = {'default': 'main', 'main': 'main~'}.get(profile_id, profile_id)
    changed = False
    with closing(sqlite3.connect(':memory:', uri=True)) as db, db:
        for index, root in enumerate(dict.fromkeys((home, hermes_home()))):
            def belongs(key):
                return (key.startswith(f'agent:{ns}:') or
                        (root == home and (key.startswith('agent:main:') or not key.startswith('agent:'))))

            state = root / 'state.db'
            mirror = root / 'sessions' / 'sessions.json'
            if any(x.is_symlink() for x in (state, mirror.parent, mirror)):
                raise ValueError
            if state.exists():
                alias = f'store{index}'
                db.execute(f'ATTACH DATABASE ? AS {alias}', (state.resolve().as_uri() + '?mode=rw',))
                if db.execute(f"SELECT 1 FROM {alias}.sqlite_master WHERE type='table' "
                              "AND name='gateway_routing'").fetchone():
                    scope = str(mirror.parent.resolve())
                    rows = db.execute(f'SELECT session_key, entry_json FROM {alias}.gateway_routing '
                                      'WHERE scope=?', (scope,)).fetchall()
                    for key, text in rows:
                        if not belongs(key):
                            continue
                        entry = json.loads(text)
                        if entry.get('model_override'):
                            entry['model_override'] = None
                            cursor = db.execute(f'UPDATE {alias}.gateway_routing SET entry_json=? '
                                                'WHERE scope=? AND session_key=? AND entry_json=?',
                                                (json.dumps(entry), scope, key, text))
                            if cursor.rowcount != 1:
                                raise ValueError
                            changed = True
            changed |= _clear_json(mirror, belongs, undo)
    return changed


@_serialized
def clear_session_override(profile_home: str) -> bool:
    undo = {}
    try:
        home = Path(profile_home)
        if home.is_symlink() or (home != hermes_home() and home.parent != profiles_root()):
            return False
        profile = 'default' if home == hermes_home() else home.name
        return _clear_overrides(home, profile, undo)
    except Exception:
        _rollback(undo, '')
        return False


def legacy_route_ref(provider_id: str, url: str) -> str:
    """Старое имя переменной (до 1.2.1): без имени провайдера. Только для чтения."""
    identity = hashlib.sha256(f'{provider_id}:{url}'.encode()).hexdigest()[:20].upper()
    return f'HUM_ROUTE_{identity}_API_KEY'


def route_ref(provider_id: str, url: str) -> str:
    """Каноническое имя переменной .env: HUM_ROUTE_<ПРОВАЙДЕР>_<хеш>_API_KEY.

    Имя провайдера стоит в начале, чтобы ключи легко различались глазами
    (UNOROUTER, XINGCHI и т. д.), хеш отделяет разные адреса и модели.
    """
    identity = hashlib.sha256(f'{provider_id}:{url}'.encode()).hexdigest()[:20].upper()
    name = re.sub(r'[^A-Za-z0-9]+', '_', str(provider_id)).strip('_').upper()[:24] or 'PROVIDER'
    return f'HUM_ROUTE_{name}_{identity}_API_KEY'


@_serialized
def apply_route(profile_id: str, model_id: str, provider_id: str, route: dict) -> Tuple[bool, Dict[str, Any]]:
    """Сохранить маршрут custom. Перезапуском Gateway управляет вызывающая сторона."""
    from dotenv import dotenv_values
    from ruamel.yaml import YAML

    if not isinstance(route, dict) or route.get('profile', profile_id) != profile_id:
        return False, {'error': 'Некорректный маршрут'}
    url, key, mode = route.get('base_url'), route.get('api_key') or '', route.get('api_mode')
    keyless = not key
    if (not isinstance(provider_id, str) or not re.fullmatch(r'[\w.-]{1,128}', provider_id)
            or not isinstance(model_id, str) or not 0 < len(model_id) <= 200
            or not model_id.isprintable() or re.search(r'\s|\$\{', model_id)
            or not isinstance(url, str) or not _safe_url(url) or mode not in ('chat_completions', 'codex_responses')
            or (key and (not isinstance(key, str) or not key.isascii() or not key.isprintable()
                         or ' ' in key or '${' in key))
            or (keyless and not is_local_url(url))):
        return False, {'error': 'Некорректные параметры маршрута'}

    undo = {}
    try:
        home = profile_store.home(profile_id)
        path, env = home / 'config.yaml', home / '.env'
        name = route.get('key_env', route_ref(provider_id, url)) if key else ''
        # Ссылка должна вести на ключ именно этого профиля, даже в общем Gateway.
        if key and 'key_env' in route:
            if (not isinstance(name, str) or not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', name)
                    or dotenv_values(env, interpolate=False).get(name) != key):
                raise ValueError
        # Штатная диагностика Hermes сохраняет копию повреждённого YAML на диск.
        cfg = YAML().load(path.read_bytes()) or {}
        old = cfg.get('model')
        model = dict(old) if isinstance(old, dict) else {}
        for field in ('api', 'api_key', 'api_key_env', 'key_cmd', 'transport', 'context_length',
                      'max_tokens', 'max_output_tokens', 'extra_body', 'extra_headers', 'headers',
                      'default_model', 'model', 'api_base', 'base_url_env'):
            model.pop(field, None)
        # Именованное подключение сохраняет режим Responses для стороннего API.
        alias = f'hum-{provider_id}'
        providers = cfg.setdefault('providers', {})
        # Локальный сервер без ключа: key_env не пишем — Hermes подставит no-key-required.
        endpoint = dict(base_url=url, api_mode=mode)
        if name:
            endpoint['key_env'] = name
        previous = providers.get(alias) if isinstance(providers.get(alias), dict) else {}
        previous_env = str(previous.get('key_env', '') or '')
        if alias in providers and previous_env != name and not previous_env.startswith('HUM_ROUTE_'):
            raise ValueError
        providers[alias] = endpoint
        model.update(default=model_id, provider=f'custom:{alias}', **endpoint)
        cfg['model'] = model
        if key:
            original = env.read_bytes() if env.exists() else None
            profile_store.update_env(home, {name: key})
            undo[env] = original
            if dotenv_values(env, interpolate=False).get(name) != key:
                raise ValueError
        # Старый YAML может содержать ключи. Снимок нужен только до конца операции.
        undo[path] = path.read_bytes()
        _save_yaml(path, cfg)
        portable.protect(path)
        saved = YAML(typ='safe').load(path.read_bytes())
        if saved.get('model') != model or saved.get('providers', {}).get(alias) != endpoint:
            raise ValueError
        cleared = _clear_overrides(home, profile_id, undo)
    except Exception:
        error = 'Не удалось сохранить маршрут'
        error = _rollback(undo, error)
        return False, {'error': error}
    return True, {'profile': profile_id, 'label': DEFAULT_AGENT_LABELS.get(profile_id, profile_id), 'model': model_id,
                  'provider_id': provider_id, 'config_path': str(path), 'backup': None,
                  'session_override_cleared': cleared}


def _operations_dir() -> Path:
    """Каталог состояний фоновых операций в общем хранилище hum."""
    path = hermes_home() / "hum" / "operations"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_operation(operation_id: str, payload: Dict[str, Any]) -> None:
    path = _operations_dir() / f"{operation_id}.json"
    _write_private(path, json.dumps(payload, ensure_ascii=False, indent=2).encode())


def get_restart_operation(operation_id: str) -> Optional[Dict[str, Any]]:
    """Прочитать состояние фонового restart; отсутствующая операция — None."""
    if not isinstance(operation_id, str) or not re.fullmatch('[0-9a-f]{32}', operation_id):
        return None
    path = hermes_home() / 'hum' / 'operations' / f'{operation_id}.json'
    if path.is_symlink():
        return None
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
    if not _valid_profile(profile_id):
        return {"ok": False, "error": "Некорректное имя профиля"}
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
            subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, **portable.detached(),
                env=dict(os.environ, HERMES_HOME=str(hermes_home())),
            )
        except Exception as exc:
            state.update(state="failed", error=f"Не удалось запустить helper: {exc}")
            _write_operation(operation_id, state)
            return {"ok": False, "error": state["error"], "operation_id": operation_id}
        # Only the helper updates the operation once spawned.
        return {"ok": True, "operation_id": operation_id, "state": "started",
                "old_pid": multiplex_pid, "new_pid": None}

    # Отдельный профиль: прежнее поведение, ожидание живого gateway.
    if multiplex_pid is not None:
        return {"ok": False, "error": "Общий multiplex Gateway перезапускается асинхронно",
                "operation_id": None}
    if not any(p['id'] == profile_id for p in list_profiles()):
        return {"ok": False, "error": "Профиль не найден"}
    try:
        from gateway.status import get_running_pid
        old_pid = get_running_pid(home / 'gateway.pid', cleanup_stale=False)
    except (ImportError, OSError):
        return {"ok": False, "error": "Не удалось проверить состояние Gateway"}
    cmd = ["hermes", "-p", profile_id, "gateway", "restart", "--detach"]
    logs_dir = Path(hermes_home()) / "logs"
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        log = open(logs_dir / "hum-restart.log", "a", encoding="utf-8")
    except Exception:
        log = subprocess.DEVNULL  # type: ignore[assignment]
    try:
        proc = subprocess.Popen(
            cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            **portable.detached(),
        )
    except FileNotFoundError:
        return {"ok": False, "error": "Команда hermes не найдена в PATH"}
    except Exception as exc:
        return {"ok": False, "error": f"Не удалось запустить рестарт: {exc}"}
    finally:
        try:
            if not isinstance(log, int):
                log.close()
        except Exception:
            pass
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        code = proc.poll()
        if code:
            return {"ok": False, "error": f"Рестарт завершился с кодом {code}"}
        try:
            pid = get_running_pid(home / 'gateway.pid', cleanup_stale=False)
        except OSError:
            pid = None
        if pid and pid != old_pid:
            return {"ok": True, "message": "gateway запущен"}
        time.sleep(1)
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