"""Плагин hum — веб-каталог моделей провайдера с подключением к профилям Hermes.

При загрузке (старт gateway) поднимает HTTP-сервис на 127.0.0.1:8780 и регистрирует
инструменты, которыми агент может пользоваться: посмотреть каталог, подключить модель,
узнать текущее состояние.
"""

from __future__ import annotations

import json
from typing import Any

_SERVER = None


def _ensure_server():
    """Поднять сервер один раз за процесс; повторные вызовы — no-op."""
    global _SERVER
    if _SERVER is not None:
        return _SERVER
    from .server import start
    try:
        _SERVER = start()
    except OSError as exc:
        # Порт занят — это нормально: сервис уже поднят другим экземпляром.
        print(f"[hum] веб-сервис не поднят: {exc}")
        return None
    if _SERVER is None:
        print("[hum] веб-сервис уже обслуживает другой экземпляр; повторный запуск пропущен")
        return None
    from .server import PORT
    print(f"[hum] веб-интерфейс: http://127.0.0.1:{PORT}/")
    return _SERVER


def _unload() -> None:
    global _SERVER
    if _SERVER is not None:
        from .server import stop
        stop(_SERVER)
        _SERVER = None


def register(ctx: Any) -> None:
    """Точка входа плагина: сервер, инструменты и профильный hook."""
    from .agent_proxy import install_runtime
    on_unload = getattr(ctx, 'on_unload', None)
    release = install_runtime() if callable(on_unload) else None
    try:
        _ensure_server()
    except Exception:
        if release:
            release()
        raise
    if release and callable(on_unload):
        owner = _SERVER

        def cleanup():
            try:
                if owner is not None and owner is _SERVER:
                    _unload()
            finally:
                release()

        on_unload(cleanup)
    _register_tools(ctx)
    register_hook = getattr(ctx, "register_hook", None)
    if callable(register_hook):
        from .watcher import pre_llm_call
        register_hook("pre_llm_call", pre_llm_call)


def _register_tools(ctx: Any) -> None:
    register_tool = getattr(ctx, "register_tool", None)
    if not callable(register_tool):
        return

    def hum_models(query: str = "", free_only: bool = False, limit: int = 40, provider: str = "unorouter") -> str:
        """Каталог моделей провайдера: цены, контекст, бесплатные.

        Аргументы: query — поиск по имени/вендору, free_only — только бесплатные,
        limit — сколько вернуть.
        """
        from .server import provider_catalog
        models = provider_catalog(provider)["models"]
        if free_only:
            models = [m for m in models if m.get("is_free")]
        if query:
            q = query.lower()
            models = [m for m in models if q in m["id"].lower() or q in m.get("vendor", "").lower()]
        rows = [{
            "id": m["id"], "vendor": m.get("vendor"), "free": m.get("is_free"),
            "in": m.get("input_price"), "out": m.get("output_price"),
            "context": m.get("context_window"), "online": m.get("online"),
        } for m in models[:max(1, limit)]]
        return json.dumps({"count": len(models), "models": rows}, ensure_ascii=False)

    def hum_connect(model: str, profile: str, provider: str, restart: bool = False) -> str:
        from .server import connect
        return json.dumps(connect(profile, model, provider, restart), ensure_ascii=False)

    def hum_status() -> str:
        from .server import agent_list, providers
        return json.dumps({'agents': agent_list(1), 'providers': providers.list_public()}, ensure_ascii=False)

    def invoke(fn, args):
        try:
            return fn(**(args or {}))
        except ValueError as exc:
            return json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False)

    provider_field = {'type': 'string', 'description': 'ID провайдера из hum_status'}
    for name, fn, desc, schema in (
        ("hum_models", hum_models,
         "Каталог моделей провайдера с ценами и контекстом.",
         {"provider": provider_field, "query": {"type": "string", "description": "Поиск по имени или вендору"},
          "free_only": {"type": "boolean", "description": "Только бесплатные"},
          "limit": {"type": "integer", "description": "Сколько моделей вернуть"}}),
        ("hum_connect", hum_connect,
         "Подключить модель к профилю агента Hermes.",
         {"provider": provider_field, "model": {"type": "string", "description": "id модели, например gpt-4o-mini:free"},
          "profile": {"type": "string", "description": "ID профиля из hum_status"},
          "restart": {"type": "boolean", "description": "Перезапустить gateway (по умолчанию нет)"}}),
        ("hum_status", hum_status, "Модели и состояние gateway всех профилей агентов.", {}),
    ):
        try:
            register_tool(
                name=name,
                toolset="hum",
                schema={"name": name, "description": desc, "parameters": {
                    "type": "object", "properties": schema, "additionalProperties": False,
                    "required": ["profile", "model", "provider"] if name == "hum_connect" else [],
                }},
                handler=lambda args, _fn=fn: invoke(_fn, args),
                check_fn=lambda: True,
            )
        except Exception as exc:
            print(f"[hum] инструмент {name} не зарегистрирован: {exc}")