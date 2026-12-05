"""HTTP-сервер плагина hum: JSON API + статика веб-интерфейса.

Только стандартная библиотека — чтобы установка была одной командой без pip-зависимостей.
Слушает 127.0.0.1:8780.
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

try:  # обычная загрузка плагина — пакетом
    from . import catalog, connector, favorites, rules, watcher
    from .model_check import probe_model
except ImportError:  # прямой импорт модуля: отладочный запуск и тесты
    import catalog  # type: ignore
    import connector  # type: ignore
    import favorites  # type: ignore
    import rules  # type: ignore
    import watcher  # type: ignore
    from model_check import probe_model  # type: ignore

HOST = "127.0.0.1"
# Порт по умолчанию — 8780. НЕ используем диапазон 8644-8648: его целиком занимают
# служебные порты Hermes (webhook, line, gateway-профили), и плагин получил бы чужой сокет.
PORT = int(os.environ.get("HUM_PORT", "8780"))

# После установки файлы плагина находятся в его корне, рядом с каталогом web/.
WEB_DIR = Path(__file__).resolve().parent / "web"

# Кэш каталога: цены у UnoRouter обновляются редко, а страница тяжёлая.
_CATALOG_CACHE: Dict[str, Any] = {"at": 0.0, "data": None}
_CATALOG_TTL = 300.0
_CATALOG_LOCK = threading.Lock()

# MIME по расширению. Раньше всё, кроме .html, отдавалось как application/octet-stream,
# и браузер отказывался применять style.css — страница выходила совсем без стилей.
_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".woff2": "font/woff2",
}


def api_key() -> str:
    """Ключ UnoRouter: сперва переменная профиля, затем его config.yaml."""
    key = os.environ.get("UNOROUTER_API_KEY", "").strip()
    if key:
        return key
    try:
        from hermes_cli.config import read_user_config_raw
        from hermes_constants import get_hermes_home

        model = read_user_config_raw(Path(get_hermes_home()) / "config.yaml").get("model")
        if isinstance(model, dict) and str(model.get("base_url", "")).rstrip("/") == catalog.API_BASE:
            value = str(model.get("api_key") or "").strip()
            if value and not value.startswith(("«", "${")):
                return value
    except Exception:
        # Каталог публичный: ошибка чтения ключа не должна блокировать загрузку.
        return ""
    return ""


def get_catalog(force: bool = False) -> Dict[str, Any]:
    """Каталог из кэша либо свежая загрузка."""
    with _CATALOG_LOCK:
        now = time.time()
        if not force and _CATALOG_CACHE["data"] and now - _CATALOG_CACHE["at"] < _CATALOG_TTL:
            return _CATALOG_CACHE["data"]
        ok, data = catalog.merge_catalog("")
        if not ok or not data.get("models"):
            # Отдаём прошлый каталог, если он есть: интерфейс не должен пустеть.
            if _CATALOG_CACHE["data"]:
                stale = dict(_CATALOG_CACHE["data"])
                stale["stale"] = True
                return stale
            return {"models": [], "sources": {"page_metadata": False, "api_models": False,
                                              "errors": data.get("sources", {}).get("errors", []) if ok else [str(data)]}}
        # Страница UnoRouter недоступна — сохраняем прошлые цены: строка каталога
        # с ценой полезнее, чем строка без цены.
        previous = _CATALOG_CACHE["data"]
        if previous and not data["sources"]["page_metadata"]:
            old = {row["id"]: row for row in previous["models"]}
            data["models"] = [old.get(row["id"], row) for row in data["models"]]
            data["stale"] = bool(previous["sources"]["page_metadata"] or previous.get("stale"))
        _CATALOG_CACHE["at"] = now
        _CATALOG_CACHE["data"] = data
        return data


class Handler(BaseHTTPRequestHandler):
    server_version = "hum/0.2"

    def log_message(self, format: str, *args: Any) -> None:  # тише в логах gateway
        pass

    # ── ответы ────────────────────────────────────────────────────────────
    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, name: str) -> None:
        path = (WEB_DIR / name).resolve()
        if not str(path).startswith(str(WEB_DIR.resolve())) or not path.is_file():
            self.send_error(404)
            return
        ctype = _MIME_TYPES.get(path.suffix, "application/octet-stream")
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # Стили и скрипты меняются при обновлении плагина — запрещаем кэш,
        # иначе браузер продолжит держать старую версию файла.
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    # ── маршруты ──────────────────────────────────────────────────────────
    def do_GET(self) -> None:  # noqa: N802 - имя задано базовым классом
        parsed = urlparse(self.path)
        route = parsed.path
        query = parse_qs(parsed.query)

        if route in ("/", "/index.html"):
            return self._send_file("index.html")
        if route in ("/style.css", "/app.js"):
            return self._send_file(route.lstrip("/"))
        if route == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if route == "/api/catalog":
            data = get_catalog(force=query.get("refresh", ["0"])[0] == "1")
            favs = set(favorites.list_favorites())
            models = data.get("models", [])
            # Избранное помечаем на сервере — фронт просто сортирует строки.
            for m in models:
                m["favorite"] = m["id"] in favs
            return self._send_json({
                "models": models,
                "sources": data.get("sources", {}),
                "stale": data.get("stale", False),
                "favorites": sorted(favs),
            })
        if route == "/api/agents":
            agents = connector.list_profiles()
            for a in agents:
                a["running"] = connector.gateway_running(a["id"])
            return self._send_json({"agents": agents})
        if route == "/api/health":
            return self._send_json({"ok": True, "port": PORT, "has_key": bool(api_key())})

        # ── правила автопереключения ──────────────────────────────────
        if route == "/api/rules":
            data = rules.snapshot()
            data["watcher"] = watcher.is_running()
            return self._send_json(data)
        if route.startswith("/api/rules/"):
            parts = [p for p in route.split("/") if p]
            if len(parts) == 3:  # /api/rules/<id>
                try:
                    rule = rules.get_rule(int(parts[2]))
                except ValueError:
                    return self._send_json({"ok": False, "error": "Некорректный id"}, 400)
                if not rule:
                    return self._send_json({"ok": False, "error": "Правило не найдено"}, 404)
                return self._send_json({"ok": True, "rule": rule,
                                        "bindings": rules.list_bindings(rule["id"])})
        if route == "/api/journal":
            limit = int(query.get("limit", ["200"])[0] or 200)
            profile = (query.get("profile", [""])[0] or "").strip() or None
            return self._send_json({"ok": True, "items": rules.list_journal(limit, profile)})
        if route == "/api/events":
            since = int(query.get("since", ["0"])[0] or 0)
            return self._send_json({"ok": True, "items": rules.list_events(since)})
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        except Exception:
            return self._send_json({"ok": False, "error": "Некорректный JSON"}, 400)

        if route == "/api/connect":
            model_id = str(body.get("model") or "").strip()
            profile_id = str(body.get("profile") or "").strip()
            restart = bool(body.get("restart", True))
            ok, result = connector.apply_model(profile_id, model_id)
            if not ok:
                return self._send_json({"ok": False, **result}, 400)
            restart_msg = ""
            if restart:
                r_ok, restart_msg = connector.restart_profile(profile_id)
                result["restarted"] = r_ok
                result["restart_message"] = restart_msg
            # Мастер передаёт правило: подключаем его к этому агенту. Само правило
            # универсальное и может быть применено к любому числу профилей.
            rule_id = body.get("rule_id")
            if rule_id:
                try:
                    rules.bind(int(rule_id), profile_id)
                    result["rule_id"] = int(rule_id)
                except (ValueError, TypeError) as exc:
                    result["rule_error"] = str(exc)
            return self._send_json({"ok": True, **result})

        if route == "/api/check":
            model_id = str(body.get("model") or "").strip()
            ok, result = probe_model(api_key(), model_id)
            return self._send_json(result, 200 if ok else 502)

        if route == "/api/favorite":
            model_id = str(body.get("model") or "").strip()
            state = favorites.toggle(model_id)
            return self._send_json({"ok": True, "model": model_id, "favorite": state})

        # ── правила автопереключения ──────────────────────────────────
        if route == "/api/rules":
            try:
                rule = rules.create_rule(body)
            except ValueError as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 400)
            return self._send_json({"ok": True, "rule": rule})

        if route.startswith("/api/rules/"):
            parts = [p for p in route.split("/") if p]
            if len(parts) == 4 and parts[3] == "bind":
                try:
                    return self._send_json(rules.bind(int(parts[2]), str(body.get("profile") or "")))
                except (ValueError, TypeError) as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, 400)
            if len(parts) == 4 and parts[3] == "unbind":
                removed = rules.unbind(int(parts[2]), str(body.get("profile") or ""))
                return self._send_json({"ok": removed})
            if len(parts) == 4 and parts[3] == "confirm":
                result = watcher.confirm_pending(int(parts[2]), str(body.get("profile") or ""))
                return self._send_json(result, 200 if result.get("ok") else 400)

        if route == "/api/events/read":
            rules.mark_events_read([int(i) for i in (body.get("ids") or [])])
            return self._send_json({"ok": True})

        self.send_error(404)

    def do_PATCH(self) -> None:  # noqa: N802
        """Изменение правила: применяется на следующей проверке наблюдателя."""
        parsed = urlparse(self.path)
        route = parsed.path
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        except Exception:
            return self._send_json({"ok": False, "error": "Некорректный JSON"}, 400)

        if route.startswith("/api/rules/"):
            parts = [p for p in route.split("/") if p]
            if len(parts) == 3:
                try:
                    rule = rules.update_rule(int(parts[2]), body)
                except (ValueError, TypeError) as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, 400)
                return self._send_json({"ok": True, "rule": rule})
        self.send_error(404)

    def do_DELETE(self) -> None:  # noqa: N802
        """Удаление правила вместе с привязками."""
        parsed = urlparse(self.path)
        route = parsed.path
        if route.startswith("/api/rules/"):
            parts = [p for p in route.split("/") if p]
            if len(parts) == 3:
                try:
                    removed = rules.delete_rule(int(parts[2]))
                except ValueError:
                    return self._send_json({"ok": False, "error": "Некорректный id"}, 400)
                return self._send_json({"ok": removed})
        self.send_error(404)


def start(port: Optional[int] = None) -> ThreadingHTTPServer:
    """Поднять сервер в фоне. Возвращает объект — для остановки и проверки порта."""
    global PORT
    if port:
        PORT = port
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    # Наблюдатель за ценами — один на систему (защита файловой блокировкой).
    watcher.start()
    return httpd