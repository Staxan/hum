"""HTTP-сервер плагина hum: JSON API + статика веб-интерфейса.

Только стандартная библиотека — чтобы установка была одной командой без pip-зависимостей.
Слушает 127.0.0.1:8780.
"""

from __future__ import annotations

import json
import os
import logging
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

try:  # обычная загрузка плагина — пакетом
    from .portable import acquire
    from . import catalog, connector, favorites, rules, watcher, providers, dashboard
except ImportError:  # прямой импорт модуля: отладочный запуск и тесты
    import providers, dashboard
    import catalog  # type: ignore
    from portable import acquire
    import connector  # type: ignore
    import favorites  # type: ignore
    import rules  # type: ignore
    import watcher  # type: ignore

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
# Межпроцессная блокировка HTTP-сервера. Дескриптор хранится глобально,
# иначе lock снялся бы после выхода из start().
_SERVER_LOCK_HANDLE = None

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
    """Состояние ключа определяется тем же маршрутом, что и проверка модели."""
    try:
        return providers.get_route('unorouter')['api_key']
    except ValueError:
        return ''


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


def invoke_get(path: str) -> tuple[int, Dict[str, Any]]:
    """Выполнить GET-маршрут без сокета — удобно для точечных тестов API."""
    parsed = urlparse(path)
    route = parsed.path
    query = parse_qs(parsed.query)
    if route == "/api/operations/restart":
        operation_id = (query.get("id", [""])[0] or "").strip()
        if not operation_id:
            return 400, {"ok": False, "error": "Не указан id операции"}
        operation = connector.get_restart_operation(operation_id)
        if not operation:
            return 404, {"ok": False, "error": "Операция не найдена"}
        return 200, {"ok": True, "operation": operation}
    return 404, {"ok": False, "error": "Маршрут не найден"}


def favorite_key(pid, model):
    return model if pid == 'unorouter' else f'{pid}\x1f{model}'


def public_provider(pid):
    for provider in providers.list_public():
        if provider['id'] == pid:
            if not provider.get('enabled', True):
                raise ValueError('Провайдер отключён')
            if provider.get('local'):
                # Модели из профилей плюс то, что сейчас отдаёт сам локальный сервер.
                known = list(provider.get('models') or [])
                extra = [mid for mid in providers.local_discover(pid) if mid not in known]
                provider = dict(provider, models=known + extra)
            return provider
    raise ValueError('Неизвестный провайдер')


def provider_catalog(pid, force=False):
    if pid == 'unorouter':
        return get_catalog(force=force)
    provider = public_provider(pid)
    data = dashboard.catalog_for(provider)
    if provider.get('local'):
        # Пометка, что список моделей дополнен ответом запущенного локального сервера.
        from_profile = next((r['models'] for r in providers.list_public() if r['id'] == pid), [])
        data['sources']['local_server'] = any(m['id'] not in from_profile for m in data['models'])
    return data


def connect(profile_id, model_id, pid, restart=False, rule_id=None, api_key=None):
    """Общий маршрут подключения из панели и инструментов Hermes."""
    if not profile_id or not model_id or not pid or not isinstance(restart, bool):
        raise ValueError('Укажите профиль, модель, провайдера и корректный режим перезапуска')
    if pid != 'unorouter' and model_id not in public_provider(pid)['models']:
        raise ValueError('Выберите модель из каталога провайдера')
    if pid != 'unorouter' and (rule_id or any(
            b['profile_id'] == profile_id and b.get('enabled') for b in rules.list_bindings())):
        raise ValueError('Сначала отключите правило UnoRouter для этого агента')
    # Ключ, введённый в мастере, сохраняется в .env именно этого профиля.
    if isinstance(api_key, str) and api_key.strip():
        providers.set_profile_key(profile_id, pid, api_key)
    ok, result = connector.apply_route(profile_id, model_id, pid, providers.get_route(pid, profile_id, model_id))
    if not ok:
        return {"ok": False, **result}
    restart_msg = ""
    if restart:
        restart_result = connector.restart_profile(profile_id, asynchronous=True)
        if isinstance(restart_result, dict):
            result["restarted"] = bool(restart_result.get("ok"))
            result["restart_message"] = restart_result.get("error") or restart_result.get("message") or ""
            result["restart_operation"] = restart_result
        else:
            result["restarted"] = bool(restart_result[0])
            result["restart_message"] = restart_result[1]
    return {"ok": True, **result}


def agent_list(days):
    index = providers.route_index()
    agents = connector.list_profiles()
    public_rows = providers.list_public()
    provider_ids = [row['id'] for row in public_rows]
    for agent in agents:
        url = str(agent.pop('base_url', '') or '').rstrip('/')
        pid = str(agent.get('provider') or '').removeprefix('custom:')
        ref = agent.pop('route_ref', '')
        if (url, ref) in index:
            pid = index[url, ref]
        elif url == catalog.API_BASE:
            pid = 'unorouter'
        elif urlparse(url).hostname == 'api.xingchiapi.com':
            pid = 'xingchi'
        agent['provider_id'] = pid
        if pid not in provider_ids:
            # Нативное подключение из профиля (например, providers.ollama) узнаём по имени.
            pid = next((row['id'] for row in public_rows
                        if row['name'].lower() == pid.lower()), pid)
            agent['provider_id'] = pid
        # Какие провайдеры уже имеют ключ в этом профиле (для мастера подключения).
        agent['keys'] = {name: providers.profile_has_key(agent['id'], name) for name in provider_ids}
        agent['running'] = connector.gateway_running(agent['id'])
        agent.update(dashboard.usage(agent['home'], days))
    return agents


class Handler(BaseHTTPRequestHandler):
    @property
    def listener_port(self) -> int:
        if not isinstance(self.server, ThreadingHTTPServer):
            raise TypeError('hum требует ThreadingHTTPServer')
        return self.server.server_port
    server_version = "hum/1.3.0"

    def parse_request(self):
        if not super().parse_request():
            return False
        host = self.headers.get('Host', '').lower()
        origin = self.headers.get('Origin')
        if host not in {f'{name}:{self.listener_port}' for name in ('localhost', '127.0.0.1')} or (
                origin and origin != 'http://' + host):
            self.send_error(403)
            return False
        return True

    def log_message(self, format: str, *args: Any) -> None:  # тише в логах gateway
        pass

    # ── ответы ────────────────────────────────────────────────────────────
    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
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
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; connect-src 'self'; form-action 'none'; base-uri 'none'")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # Стили и скрипты меняются при обновлении плагина — запрещаем кэш,
        # иначе браузер продолжит держать старую версию файла.
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    # ── маршруты ──────────────────────────────────────────────────────────
    def do_GET(self):
        self._guard(self._get)

    def do_POST(self):
        self._guard(self._post)

    def _guard(self, action):
        try:
            return action()
        except (BrokenPipeError, ConnectionResetError):
            return
        except ValueError as exc:
            return self._send_json({'ok': False, 'error': str(exc)}, 400)
        except Exception as exc:
            logging.error('hum: ошибка обработки запроса %s', type(exc).__name__)
            return self._send_json({'ok': False, 'error': 'Ошибка обработки запроса hum'}, 500)

    def _get(self):
        parsed = urlparse(self.path)
        route = parsed.path
        query = parse_qs(parsed.query)

        if route in ("/", "/index.html"):
            return self._send_file("index.html")
        if route.count("/") == 1 and route.endswith((".css", ".js")):
            return self._send_file(route.lstrip("/"))
        if route == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if route == '/api/providers':
            return self._send_json({'providers': providers.list_public()})
        if route == '/api/catalog':
            pid = query.get('provider', ['unorouter'])[0]
            data = provider_catalog(pid, query.get('refresh', ['0'])[0] == '1')
            favorites_set = set(favorites.list_favorites())
            models = [dict(m, favorite=favorite_key(pid, m['id']) in favorites_set)
                      for m in data.get('models', [])]
            return self._send_json({'models': models, 'sources': data.get('sources', {}),
                                    'stale': data.get('stale', False),
                                    'favorites': [m['id'] for m in models if m['favorite']]})
        if route == '/api/agents':
            days = query.get('days', ['7'])[0]
            if days not in ('1', '7', '30'):
                raise ValueError('Выберите период 1, 7 или 30 дней')
            return self._send_json({'agents': agent_list(int(days))})
        if route == '/api/update-version':
            # Отправляем только запрос публичного манифеста без данных профиля.
            import httpx
            try:
                response = httpx.get('https://raw.githubusercontent.com/Staxan/hum/master/plugin.yaml',
                                     timeout=7, trust_env=False, follow_redirects=False)
                response.raise_for_status()
                match = re.search(r'(?m)^version: (\d+\.\d+\.\d+)\s*$', response.text)
                if not match or 'name: hum' not in response.text.splitlines():
                    raise ValueError
                return self._send_json({'ok': True, 'version': match[1]})
            except (httpx.HTTPError, ValueError):
                return self._send_json({'ok': False, 'error': 'GitHub недоступен'}, 502)
        if route == '/api/health':
            return self._send_json({'ok': True, 'port': self.listener_port,
                                    'version': '1.3.0', 'has_key': bool(api_key())})
        if route == "/api/operations/restart":
            operation_id = (query.get("id", [""])[0] or "").strip()
            if not operation_id:
                return self._send_json({"ok": False, "error": "Не указан id операции"}, 400)
            operation = connector.get_restart_operation(operation_id)
            if not operation:
                return self._send_json({"ok": False, "error": "Операция не найдена"}, 404)
            return self._send_json({"ok": True, "operation": operation})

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

    def _post(self):
        route = urlparse(self.path).path
        if self.headers.get_content_type() != 'application/json':
            return self._send_json({'error': 'Ожидается JSON'}, 415)
        length = int(self.headers.get('Content-Length') or 0)
        if not 0 <= length <= 1048576:
            return self._send_json({'error': 'Слишком большой запрос'}, 413)
        try:
            body = json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            raise ValueError('Некорректный JSON') from None
        if not isinstance(body, dict):
            raise ValueError('Ожидается объект JSON')
        try:
            return self._dispatch_post(route, body)
        except ValueError as exc:
            # Не возвращаем введённые значения даже при ошибке сторонней библиотеки.
            message = str(exc)
            if any(body.get(k) and str(body[k]) in message for k in ('api_key', 'password', 'username')):
                raise ValueError('Проверьте параметры подключения') from None
            raise

    def _dispatch_post(self, route, body):
        if route == '/api/providers/manage':
            providers.manage(body.get('provider_id'), body.get('action'))
            return self._send_json({'ok': True, 'providers': providers.list_public()})
        if route == '/api/providers/models':
            return self._send_json({'ok': True, 'models': providers.discover(body)})
        if route == '/api/providers/test':
            providers.test_provider(body)
            return self._send_json({'ok': True})
        if route == '/api/providers/save':
            return self._send_json({'ok': True, 'provider': providers.save(body)})
        if route.startswith(('/api/proxy/', '/api/migration/')):
            if __package__:
                from . import agent_proxy, migration
            else:
                import agent_proxy, migration
            profile = body.get('profile')
            handlers = {
                '/api/proxy/read': lambda: agent_proxy.read(profile),
                '/api/proxy/save': lambda: agent_proxy.save(body),
                '/api/proxy/check': lambda: agent_proxy.check(body),
                '/api/migration/scan': lambda: migration.scan(profile),
                '/api/migration/apply': lambda: migration.apply(profile, body.get('item_id')),
            }
            if route not in handlers:
                return self._send_json({'ok': False, 'error': 'Маршрут не найден'}, 404)
            return self._send_json({'ok': True, **handlers[route]()})
        if route == '/api/profile/key':
            profile = str(body.get('profile') or '').strip()
            provider = str(body.get('provider') or '').strip()
            if not profile or not provider:
                raise ValueError('Укажите профиль и провайдера.')
            return self._send_json({'ok': True, **providers.set_profile_key(profile, provider, body.get('api_key'))})
        pid = str(body.get('provider', 'unorouter'))
        if route in ('/api/connect', '/api/check', '/api/favorite'):
            model = str(body.get('model') or '').strip()
            if not model or (pid != 'unorouter' and model not in public_provider(pid)['models']):
                raise ValueError('Выберите модель из каталога провайдера')

        if route == "/api/connect":
            model_id = str(body.get("model") or "").strip()
            profile_id = str(body.get("profile") or "").strip()
            restart = body.get("restart", True)
            result = connect(profile_id, model_id, pid, restart, body.get('rule_id'), body.get('api_key'))
            if not result['ok']:
                return self._send_json(result, 400)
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
            profile = body.get('profile')
            if not profile:
                raise ValueError('Выберите агента')
            result = providers.check(pid, model_id, profile)
            return self._send_json(result, 200 if result.get('ok') else 502)

        if route == "/api/favorite":
            model_id = str(body.get("model") or "").strip()
            state = favorites.toggle(favorite_key(pid, model_id))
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
                result = watcher.confirm_pending(int(parts[2]), str(body.get("profile") or ""),
                                                str(body.get("action") or "switch"))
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


def stop(httpd: ThreadingHTTPServer) -> None:
    """При выгрузке освободить порт и оба файла блокировок."""
    global _SERVER_LOCK_HANDLE
    httpd.shutdown()
    httpd.server_close()
    watcher.stop()
    if _SERVER_LOCK_HANDLE is not None:
        _SERVER_LOCK_HANDLE.close()
        _SERVER_LOCK_HANDLE = None


def start(port: Optional[int] = None) -> Optional[ThreadingHTTPServer]:
    """Поднять сервер в фоне. Возвращает объект или None, если он уже работает."""
    global PORT, _SERVER_LOCK_HANDLE
    if port:
        PORT = port
    lock_path = rules.hum_home() / "server.lock"
    handle = acquire(lock_path)
    if handle is None:
        return None
    _SERVER_LOCK_HANDLE = handle
    try:
        httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        handle.close()
        _SERVER_LOCK_HANDLE = None
        raise
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    # Наблюдатель за ценами — один на систему (защита файловой блокировкой).
    watcher.start()
    return httpd
