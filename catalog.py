"""Единый каталог цен hum.

У каждого провайдера свой адаптер (PriceSource): он знает публичный API
сайта, приводит ответ к общей схеме модели и сохраняет снимок в кэш.
Чтобы подключить нового провайдера, добавьте адаптер в SOURCES и тест на
сохранённом ответе сайта — сервер и интерфейс подхватят его сами.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import quote, urlsplit

try:  # обычная загрузка плагина — пакетом
    from .profile_store import hermes_home
except ImportError:  # прямой импорт модуля: отладочный запуск и тесты
    from profile_store import hermes_home  # type: ignore

API_BASE = "https://api.unorouter.com/v1"

# Сайты отдают JSON только браузеру, поэтому представляемся браузером.
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
_TIMEOUT = 25
_WORKERS = 10

_SOURCE_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _source_lock(source_id: str) -> threading.Lock:
    """Свой замок на источник: тяжёлый a6api не блокирует каталог UnoRouter."""
    with _LOCKS_GUARD:
        lock = _SOURCE_LOCKS.get(source_id)
        if lock is None:
            lock = _SOURCE_LOCKS[source_id] = threading.Lock()
        return lock


def _model(**fields: Any) -> Dict[str, Any]:
    """Пустая запись модели. Неизвестные поля — None, а не 0 и не False:
    «нет данных» не должно выглядеть как «бесплатно» или «недоступно»."""
    row = {
        "id": "",
        "vendor": "",
        "type": "text",
        "is_free": False,
        "online": None,
        "chat": True,
        "input_price": None,
        "output_price": None,
        "original_input_price": None,
        "original_output_price": None,
        "cache_read_price": None,
        "cache_write_price": None,
        "per_request_price": None,
        "is_fixed_price": False,
        "channels": None,
        "price_from": False,
        "context_window": None,
        "max_input_tokens": None,
        "max_output_tokens": None,
        "input_modalities": [],
        "output_modalities": [],
        "series": "",
        "categories": [],
        "supports_tools": False,
        "supports_vision": False,
        "supports_cache": False,
        "is_reasoning": False,
        "tags": [],
        "supported_parameters": [],
        "endpoints": [],
        "release_ts": None,
        "uptime_24h": None,
        "success_rate": None,
        "avg_latency_ms": None,
        "description": "",
    }
    row.update(fields)
    return row


def _get(url: str, headers: Dict[str, str] | None = None,
         timeout: float = _TIMEOUT) -> Tuple[bool, Any]:
    """GET с таймаутом. Возвращает (ok, текст) либо (False, сообщение об ошибке)."""
    request = urllib.request.Request(
        url, headers=headers or {"User-Agent": _UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code} от {url}"
    except Exception as exc:  # сеть, таймаут, SSL
        return False, f"Сеть недоступна: {exc}"
    return True, raw.decode("utf-8", errors="replace")


def _get_json(url: str, timeout: float = _TIMEOUT) -> Tuple[bool, Any]:
    """GET и разбор JSON. Ошибку возвращает текстом, исключений не бросает."""
    ok, body = _get(url, timeout=timeout)
    if not ok:
        return False, body
    try:
        return True, json.loads(body)
    except ValueError:
        return False, f"Не JSON в ответе {url}"


def _parallel(func, items, workers: int, budget: float) -> Dict[str, Any]:
    """Запросы пачкой. Возвращает результаты успевших за отведённый бюджет."""
    out: Dict[str, Any] = {}
    if not items:
        return out
    pool = ThreadPoolExecutor(max_workers=max(1, min(workers, len(items))))
    futures = {pool.submit(func, item): item for item in items}
    done, _ = wait(futures, timeout=max(1.0, budget))
    for future in done:
        try:
            value = future.result()
        except Exception:  # одна модель не должна ронять остальные
            continue
        if value is not None:
            out[futures[future]] = value
    # Не ждём хвост: медленные запросы догорят сами, а каталог уже отдаём.
    pool.shutdown(wait=False, cancel_futures=True)
    return out


def _cache_path(source_id: str) -> Path:
    return hermes_home() / "hum" / "cache" / f"catalog-{source_id}.json"


def _read_cache(source_id: str) -> Dict[str, Any]:
    try:
        data = json.loads(_cache_path(source_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_cache(source_id: str, data: Dict[str, Any]) -> None:
    path = _cache_path(source_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass  # кэш ускоряет каталог, но без него панель работать не перестаёт


class PriceSource:
    """Адаптер сайта-агрегатора: список моделей, цены и параметры в общей схеме."""

    id = ""
    title = ""
    hosts: Tuple[str, ...] = ()
    ids: Tuple[str, ...] = ()
    ttl = 6 * 3600

    def matches(self, provider: Dict[str, Any]) -> bool:
        """Провайдер узнаётся по id или по хосту его базового URL."""
        if str(provider.get("id") or "") in self.ids:
            return True
        host = (urlsplit(str(provider.get("base_url") or "")).hostname or "").lower()
        return host in self.hosts

    def fetch(self, provider: Dict[str, Any], cache: Dict[str, Any],
              force: bool) -> Tuple[bool, Dict[str, Any], Dict[str, Any]]:
        """Подкласс возвращает (ok, модели, метаданные источников)."""
        raise NotImplementedError

    def model_ids(self, provider: Dict[str, Any], models: Dict[str, Any]) -> List[str]:
        own = [mid for mid in (provider.get("models") or []) if isinstance(mid, str)]
        return own if own else list(models)

    def catalog(self, provider: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        """Каталог провайдера: свежий снимок, кэш или прошлые цены со stale."""
        with _source_lock(self.id):
            cache = _read_cache(self.id)
            raw_models = cache.get("models")
            models: Dict[str, Any] = raw_models if isinstance(raw_models, dict) else {}
            now = time.time()
            fresh_cache = models and now - float(cache.get("at") or 0) < self.ttl
            if fresh_cache and not force:
                meta = dict(cache.get("sources") or {}, price_source=self.title, cached=True)
                return self._view(provider, models, meta, stale=False)
            try:
                ok, fresh, meta = self.fetch(provider, models, force)
            except Exception as exc:  # ответ чужого сайта не должен ронять панель
                ok, fresh, meta = False, {}, {
                    "errors": [f"Ошибка источника {self.title}: {type(exc).__name__}"]}
            meta: Dict[str, Any] = dict(meta or {}, price_source=self.title)
            errors = list(meta.get("errors") or [])
            if ok and fresh:
                merged = dict(models)
                merged.update(fresh)
                meta["fetched_at"] = now
                # Если источник ответил частично, повторяем попытку раньше TTL.
                at = now - self.ttl + 300 if errors else now
                _write_cache(self.id, {"at": at, "models": merged, "sources": meta})
                return self._view(provider, merged, meta, stale=False)
            if models:
                old_meta: Dict[str, Any] = dict(cache.get("sources") or {}, price_source=self.title)
                old_meta["errors"] = errors
                old_meta["fetched_at"] = cache.get("at")
                return self._view(provider, models, old_meta, stale=True)
            return self._view(provider, {}, meta, stale=False)

    def _view(self, provider: Dict[str, Any], models: Dict[str, Any],
              meta: Dict[str, Any], stale: bool) -> Dict[str, Any]:
        ids = self.model_ids(provider, models)
        rows = [{k: v for k, v in models[mid].items() if not k.startswith("_")}
                for mid in ids if mid in models]
        rows.sort(key=lambda m: ((m.get("vendor") or "").lower(), (m.get("id") or "").lower()))
        return {"models": rows, "sources": dict(meta), "stale": bool(stale)}


class UnorouterSource(PriceSource):
    """UnoRouter: публичный каталог с ценами в $/1M и metadata на каждую модель."""

    id = "unorouter"
    title = "UnoRouter"
    ids = ("unorouter",)
    hosts = ("api.unorouter.com",)
    ttl = 3600
    meta_ttl = 24 * 3600
    catalog_url = "https://api.unorouter.com/api/pricing/catalog"
    model_url = "https://api.unorouter.com/api/pricing/catalog/model?model={}"

    def model_ids(self, provider, models):
        # Список моделей задаёт сам сайт: сохранённый список провайдера устаревает.
        return list(models)

    def fetch(self, provider, cache, force):
        errors: List[str] = []
        now = time.time()
        models: Dict[str, Any] = {mid: dict(row) for mid, row in cache.items()
                                  if isinstance(row, dict)}

        ok, data = _get_json(self.catalog_url)
        if ok and isinstance(data, dict) and data.get("models"):
            for raw in data["models"]:
                if isinstance(raw, dict) and raw.get("model_name"):
                    mid = str(raw["model_name"])
                    row = models.get(mid) or _model(id=mid)
                    row.update(self._from_catalog(raw))
                    models[mid] = row
        else:
            errors.append(f"Каталог UnoRouter: {data if not ok else 'пустой ответ'}")

        ok_api, api = _get_json(f"{API_BASE}/models")
        api_count = 0
        if ok_api and isinstance(api, dict):
            for raw in api.get("data") or []:
                mid = str((raw or {}).get("id") or "")
                if not mid:
                    continue
                api_count += 1
                if mid not in models:
                    models[mid] = _model(
                        id=mid, vendor=str(raw.get("owned_by") or ""),
                        endpoints=list(raw.get("supported_endpoint_types") or []),
                        is_free=mid.endswith(":free"),
                    )
        else:
            errors.append(f"Список API: {api}")

        if not models:
            return False, {}, {"errors": errors, "api_models": bool(ok_api)}
        if not (ok or ok_api):
            # Оба источника недоступны: пусть catalog() пометит прошлый снимок stale.
            return False, {}, {"errors": errors, "api_models": False}

        # Контекст и модальности есть только в отдельном ответе на модель.
        # Неудачную попытку не повторяем на каждом тике: ждём час.
        need = [mid for mid, row in models.items()
                if now - float(row.get("_meta_at") or 0) > self.meta_ttl
                and now - float(row.get("_meta_try") or 0) > 3600]
        if need:
            for mid in need:
                models[mid]["_meta_try"] = now
            fresh = _parallel(self._meta, need, _WORKERS, budget=120)
            for mid, fields in fresh.items():
                if mid in models:
                    models[mid].update(fields)
                    models[mid]["_meta_at"] = now

        meta = {"price_source": self.title, "api_models": bool(ok_api),
                "api_models_count": api_count, "errors": errors}
        return True, models, meta

    @staticmethod
    def _from_catalog(raw: Dict[str, Any]) -> Dict[str, Any]:
        """Поля публичного каталога (цены уже в $ за 1M токенов)."""
        fixed = bool(raw.get("is_fixed_price"))
        return {
            "id": str(raw.get("model_name") or ""),
            "vendor": str(raw.get("vendor") or ""),
            "type": str(raw.get("type") or "text"),
            "is_free": bool(raw.get("is_free")),
            "online": bool(raw.get("online")),
            "chat": bool(raw.get("chat", True)),
            "input_price": raw.get("input_price"),
            "output_price": raw.get("output_price"),
            "original_input_price": raw.get("original_input_price"),
            "original_output_price": raw.get("original_output_price"),
            "is_fixed_price": fixed,
            "per_request_price": raw.get("fixed_price") if fixed else None,
            "price_from": False,
            "tags": list(raw.get("tags") or []),
            "endpoints": list(raw.get("supported_endpoint_types") or []),
            "release_ts": raw.get("release_ts"),
            "uptime_24h": raw.get("uptime_24h"),
            "success_rate": raw.get("success_rate"),
            "avg_latency_ms": raw.get("avg_latency_ms"),
        }

    def _meta(self, mid: str) -> Dict[str, Any] | None:
        ok, data = _get_json(self.model_url.format(quote(mid, safe="")), timeout=15)
        if not ok or not isinstance(data, dict):
            return None
        meta = data.get("metadata") or {}
        if not isinstance(meta, dict):
            meta = {}
        inputs = list(meta.get("inputModalities") or [])
        return {
            "context_window": meta.get("contextWindow"),
            "max_input_tokens": meta.get("maxInputTokens"),
            "max_output_tokens": meta.get("maxOutputTokens"),
            "input_modalities": inputs,
            "output_modalities": list(meta.get("outputModalities") or []),
            "series": str(meta.get("series") or ""),
            "categories": list(meta.get("categories") or []),
            "supports_tools": bool(meta.get("supportsTools")),
            "supports_vision": bool(meta.get("supportsVision")) or "image" in inputs,
            "supports_cache": bool(meta.get("supportsCache")),
            "is_reasoning": bool(meta.get("isReasoning")),
            "supported_parameters": list(meta.get("supportedParametersAll") or []),
        }


class A6ApiSource(PriceSource):
    """a6api.cc: модель и минимум по каналам из публичного маркетплейса.

    Витрина сайта показывает самую дешёвую цену среди поставщиков и число
    каналов — эти же значения попадают в hum (флаги price_from и channels).
    """

    id = "a6api"
    title = "a6api.cc"
    ids = ("custom-7bfb042954e468c5c8bcef6c", "custom-6010fc46df173b9dae0418a2")
    hosts = ("a6api.cc", "api.a6api.cc", "a6api.com", "api-a6api.com",
             "api-a6api.asia", "a6api666.top")
    ttl = 6 * 3600
    detail_ttl = 6 * 3600
    list_url = "https://a6api.cc/api/pricing"
    hot_url = "https://a6api.cc/api/marketplace/hot-models?limit=1000"
    detail_url = ("https://a6api.cc/api/marketplace/public/channels/search"
                  "?model={}&page=1&page_size=1&sort=price_asc&exclude_unavailable=true")

    def fetch(self, provider, cache, force):
        errors: List[str] = []
        now = time.time()
        wanted = [mid for mid in (provider.get("models") or []) if isinstance(mid, str)]
        models: Dict[str, Any] = {mid: dict(row) for mid, row in cache.items()
                                  if isinstance(row, dict)}

        # 1. Справочник моделей: вендор, эндпоинты, тип, длинный контекст.
        ok_list, data = _get_json(self.list_url)
        info_by_id: Dict[str, Any] = {}
        vendors: Dict[str, str] = {}
        if ok_list and isinstance(data, dict):
            vendors = {str(v.get("id")): str(v.get("name"))
                       for v in data.get("vendors") or [] if isinstance(v, dict)}
            for raw in data.get("data") or []:
                if isinstance(raw, dict) and raw.get("model_name"):
                    info_by_id[str(raw["model_name"])] = raw
        else:
            errors.append(f"Каталог a6api: {data if not ok_list else 'пустой ответ'}")

        # 2. Витрина: минимальная цена и число каналов по всем моделям разом.
        ok_hot, hot = _get_json(self.hot_url)
        hot_by_id: Dict[str, Any] = {}
        if ok_hot and isinstance(hot, dict):
            for item in (hot.get("data") or {}).get("items") or []:
                if isinstance(item, dict) and item.get("model_name"):
                    hot_by_id[str(item["model_name"])] = item
        else:
            errors.append(f"Витрина a6api: {hot if not ok_hot else 'пустой ответ'}")

        if not wanted:
            wanted = list(hot_by_id) or list(info_by_id)
        if not wanted:
            return False, {}, {"errors": errors}

        for mid in wanted:
            row = models.get(mid) or _model(id=mid, vendor=str(provider.get("name") or ""))
            row["id"] = mid
            self._apply_row(row, info_by_id.get(mid) or {}, hot_by_id.get(mid) or {}, vendors)
            models[mid] = row

        # 3. Подробности канала (вывод, кэш, успешность, задержка) — по модели.
        need = []
        for mid in wanted:
            last = float(models[mid].get("_detail_at") or 0)
            if now - last > self.detail_ttl or (force and now - last > 600):
                need.append(mid)
        if need:
            fresh = _parallel(self._detail, need, _WORKERS, budget=150)
            for mid, fields in fresh.items():
                if mid in models:
                    models[mid].update(fields)
                    models[mid]["_detail_at"] = now

        meta = {"price_source": self.title, "errors": errors, "models": len(wanted)}
        return bool(hot_by_id or info_by_id), models, meta

    @staticmethod
    def _apply_row(row: Dict[str, Any], info: Dict[str, Any], item: Dict[str, Any],
                   vendors: Dict[str, str]) -> None:
        vendor = vendors.get(str(info.get("vendor_id"))) if info.get("vendor_id") is not None else ""
        if vendor:
            row["vendor"] = vendor
        elif item.get("brand"):
            row["vendor"] = str(item["brand"])
        endpoints = list(info.get("supported_endpoint_types") or [])
        if endpoints:
            row["endpoints"] = endpoints
        kind = str(item.get("category") or "").lower()
        if kind in ("image", "video", "audio", "embedding"):
            row["type"] = kind
        elif endpoints:
            row["type"] = ("video" if "openai-video" in endpoints
                           else "image" if "image-generation" in endpoints else "text")
        row["chat"] = row["type"] == "text"
        row["is_free"] = False
        row["price_from"] = True
        if info.get("long_context_pricing"):
            row["long_context_pricing"] = info["long_context_pricing"]
        if item:
            if item.get("listing_count") is not None:
                row["channels"] = int(item.get("listing_count") or 0)
            charge = str(item.get("charge_type") or "")
            micros = item.get("min_input_price_micros")
            if charge == "per_token" and micros:
                row["input_price"] = int(micros) / 1_000_000
            fixed = item.get("min_per_request_price_micros")
            if charge == "per_request" and fixed:
                row["per_request_price"] = int(fixed) / 1_000_000
                row["is_fixed_price"] = True
        row["tags"] = sorted(set(list(row.get("tags") or []) + endpoints))

    def _detail(self, mid: str) -> Dict[str, Any] | None:
        """Самый дешёвый канал модели: вывод, кэш, успешность, задержка."""
        ok, data = _get_json(self.detail_url.format(quote(mid, safe="")), timeout=20)
        if not ok or not isinstance(data, dict):
            return None
        payload = data.get("data") or {}
        items = payload.get("items") or []
        if not items:
            return None
        item = items[0] if isinstance(items[0], dict) else {}

        def money(key: str):
            value = item.get(key)
            return None if value is None else int(value) / 1_000_000

        fields: Dict[str, Any] = {
            "channels": int(payload.get("total") or len(items)),
            "price_from": True,
            "online": item.get("listing_availability") == 1,
            "cache_read_price": money("cache_read_price_micros"),
            "cache_write_price": money("cache_write_price_micros"),
        }
        if item.get("charge_type") == "per_request":
            # Фиксированная цена за вызов: по-токеновых цен у такой модели нет.
            fields["input_price"] = None
            fields["output_price"] = None
            fixed = money("per_request_price_micros")
            if fixed is not None:
                fields["per_request_price"] = fixed
                fields["is_fixed_price"] = True
        else:
            fields["input_price"] = money("input_price_micros")
            fields["output_price"] = money("output_price_micros")
        rate = item.get("recent_success_rate")
        if rate is not None:
            fields["success_rate"] = round(int(rate) / 100, 2)
        latency = item.get("recent_p50_ms")
        if latency is not None:
            fields["avg_latency_ms"] = int(latency)
        return fields


# Реестр адаптеров. Новый провайдер сайта = новый класс и строка здесь.
SOURCES: List[PriceSource] = [UnorouterSource(), A6ApiSource()]


def source_for(provider: Dict[str, Any]) -> PriceSource | None:
    """Адаптер для провайдера или None, если источника цен ещё нет."""
    for source in SOURCES:
        try:
            if source.matches(provider):
                return source
        except Exception:
            continue
    return None


def catalog_for(provider: Dict[str, Any], force: bool = False) -> Dict[str, Any] | None:
    """Каталог с ценами для провайдера; None — адаптера нет, цены неизвестны."""
    source = source_for(provider)
    if source is None:
        return None
    return source.catalog(provider, force=force)


def sources() -> List[Dict[str, Any]]:
    """Описание реестра для справки и тестов."""
    return [{"id": s.id, "title": s.title, "hosts": list(s.hosts),
             "ids": list(s.ids), "ttl": s.ttl} for s in SOURCES]
