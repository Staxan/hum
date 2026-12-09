"""Правила автопереключения моделей и журнал событий.

Правило — универсальный набор настроек: целевую модель, на что переключаться,
пороги цены входа/выхода, режим при превышении и частоту проверки. Правило само
по себе ни к кому не привязано; привязка (binding) появляется, когда правило
подключают к агенту. Одно правило можно применить к любому числу агентов.

Данные лежат в общем каталоге Hermes (``~/.hermes/hum/rules.db``), а не в каталоге
профиля: правила должны быть видны всем профилям, которые загружают этот плагин.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_LOCK = threading.Lock()

# Режимы при превышении порога цены. В релизе 0.2.0 их ровно два:
# автоматическое переключение и уведомление с настоящей профильной паузой.
MODE_SWITCH = "switch"
MODE_PAUSE = "pause"
MODES = (MODE_SWITCH, MODE_PAUSE)

# Старые значения встречаются в базах, созданных до 0.2.0. Миграция однозначна:
# reserve -> switch, notify -> pause. Старый pause уже означал профильную паузу.
_LEGACY_MODE_MAP = {"reserve": MODE_SWITCH, "notify": MODE_PAUSE, "pause": MODE_PAUSE}


def canonical_mode(value: Any, default: str = MODE_SWITCH) -> str:
    """Проверить актуальный режим API.

    Старые значения допускаются только при миграции существующих строк БД;
    новый или обновляемый через API объект обязан использовать новый контракт.
    """
    mode = str(value or default).strip()
    if mode in MODES:
        return mode
    raise ValueError("Режим может быть: switch или pause")

# Минимальный интервал проверки — одна минута, как договорились.
MIN_INTERVAL_MIN = 1
DEFAULT_INTERVAL_MIN = 15


def hum_home() -> Path:
    """Общий каталог данных hum.

    ``HERMES_HOME`` в мультиплекс-режиме может указывать на каталог профиля
    (``~/.hermes/profiles/<name>``). Правила обязаны быть общими, поэтому из
    каталога профиля поднимаемся на уровень выше.
    """
    home = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
    if home.parent.name == "profiles":
        home = home.parent.parent
    data_dir = home / "hum"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def db_path() -> Path:
    return hum_home() / "rules.db"


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(db_path(), timeout=15)
    con.row_factory = sqlite3.Row
    # WAL: пишет watcher, читает веб-сервис — обычная блокировка мешала бы им.
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(
        """CREATE TABLE IF NOT EXISTS rules (
               id            INTEGER PRIMARY KEY AUTOINCREMENT,
               name          TEXT NOT NULL,
               target_model  TEXT NOT NULL,
               switch_model  TEXT,
               max_in        REAL,
               max_out       REAL,
               mode          TEXT NOT NULL DEFAULT 'switch',
               reserve_model TEXT,
               interval_min  INTEGER NOT NULL DEFAULT 15,
               auto_restart  INTEGER NOT NULL DEFAULT 1,
               enabled       INTEGER NOT NULL DEFAULT 1,
               created_at    REAL NOT NULL,
               updated_at    REAL NOT NULL
           )"""
    )
    # Миграция значений режима из 0.1.x. Колонка notify в старой схеме
    # остаётся технически, но больше не участвует в API и логике.
    con.execute("UPDATE rules SET mode='switch' WHERE mode='reserve'")
    con.execute("UPDATE rules SET mode='pause' WHERE mode='notify'")
    con.commit()
    con.execute(
        """CREATE TABLE IF NOT EXISTS bindings (
               id         INTEGER PRIMARY KEY AUTOINCREMENT,
               rule_id    INTEGER NOT NULL,
               profile_id TEXT NOT NULL,
               state      TEXT NOT NULL DEFAULT 'active',
               from_model TEXT,
               created_at REAL NOT NULL,
               last_check REAL,
               last_in    REAL,
               last_out   REAL,
               UNIQUE(rule_id, profile_id)
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS journal (
               id         INTEGER PRIMARY KEY AUTOINCREMENT,
               ts         REAL NOT NULL,
               rule_id    INTEGER,
               rule_name  TEXT,
               profile_id TEXT,
               event      TEXT NOT NULL,
               from_model TEXT,
               to_model   TEXT,
               price_in   REAL,
               price_out  REAL,
               message    TEXT
           )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS events (
               id         INTEGER PRIMARY KEY AUTOINCREMENT,
               ts         REAL NOT NULL,
               kind       TEXT NOT NULL,
               title      TEXT NOT NULL,
               body       TEXT,
               rule_id    INTEGER,
               profile_id TEXT,
               read       INTEGER NOT NULL DEFAULT 0
           )"""
    )
    return con


# ── валидация ─────────────────────────────────────────────────────────────

def _as_float(value: Any, field: str) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Поле «{field}» должно быть числом")
    if num < 0:
        raise ValueError(f"Поле «{field}» не может быть отрицательным")
    return num


def normalize(payload: Dict[str, Any], current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Проверить и привести правило к виду для записи.

    ``current`` — существующее правило при частичном обновлении: незаданные поля
    берутся из него.
    """
    base = dict(current or {})
    out: Dict[str, Any] = {}

    name = str(payload.get("name", base.get("name", "")) or "").strip()
    if not name:
        raise ValueError("Укажите название правила")
    out["name"] = name[:80]

    target = str(payload.get("target_model", base.get("target_model", "")) or "").strip()
    if not target:
        raise ValueError("Укажите целевую модель")
    out["target_model"] = target

    mode = canonical_mode(payload.get("mode", base.get("mode", MODE_SWITCH)), MODE_SWITCH)
    out["mode"] = mode

    switch = str(payload.get("switch_model", base.get("switch_model", "")) or "").strip()
    reserve = str(payload.get("reserve_model", base.get("reserve_model", "")) or "").strip()
    out["switch_model"] = switch or None
    out["reserve_model"] = reserve or None

    # Без модели переключения оба режима бессмысленны.
    if mode in MODES and not (switch or reserve):
        raise ValueError("Для режима переключения укажите модель, на которую переключаться")

    max_in = _as_float(payload.get("max_in", base.get("max_in")), "порог входа")
    max_out = _as_float(payload.get("max_out", base.get("max_out")), "порог выхода")
    if max_in is None and max_out is None:
        raise ValueError("Задайте хотя бы один порог цены — входа или выхода")
    out["max_in"] = max_in
    out["max_out"] = max_out

    try:
        interval = int(payload.get("interval_min", base.get("interval_min", DEFAULT_INTERVAL_MIN)))
    except (TypeError, ValueError):
        raise ValueError("Интервал проверки должен быть целым числом минут")
    if interval < MIN_INTERVAL_MIN:
        raise ValueError(f"Интервал проверки — не меньше {MIN_INTERVAL_MIN} минуты")
    out["interval_min"] = interval

    out["auto_restart"] = 1 if payload.get("auto_restart", base.get("auto_restart", 1)) else 0
    out["enabled"] = 1 if payload.get("enabled", base.get("enabled", 1)) else 0
    return out


# ── правила ───────────────────────────────────────────────────────────────

def _rule_row(row: sqlite3.Row) -> Dict[str, Any]:
    item = dict(row)
    # Старые базы могли сохранить колонку notify. В актуальном API она скрыта:
    # отдельного checkbox больше нет, решение задаёт mode.
    item.pop("notify", None)
    item["auto_restart"] = bool(item.get("auto_restart"))
    item["enabled"] = bool(item.get("enabled"))
    return item


def list_rules() -> List[Dict[str, Any]]:
    with _LOCK:
        con = _connect()
        try:
            rows = con.execute("SELECT * FROM rules ORDER BY updated_at DESC").fetchall()
            return [_rule_row(r) for r in rows]
        finally:
            con.close()


def get_rule(rule_id: int) -> Optional[Dict[str, Any]]:
    with _LOCK:
        con = _connect()
        try:
            row = con.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
            return _rule_row(row) if row else None
        finally:
            con.close()


def create_rule(payload: Dict[str, Any]) -> Dict[str, Any]:
    data = normalize(payload)
    now = time.time()
    with _LOCK:
        con = _connect()
        try:
            cur = con.execute(
                """INSERT INTO rules
                   (name, target_model, switch_model, max_in, max_out, mode, reserve_model,
                    interval_min, auto_restart, enabled, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (data["name"], data["target_model"], data["switch_model"], data["max_in"],
                 data["max_out"], data["mode"], data["reserve_model"], data["interval_min"],
                 data["auto_restart"], data["enabled"], now, now),
            )
            con.commit()
            rule_id = int(cur.lastrowid or 0)
        finally:
            con.close()
    add_journal(rule_id, data["name"], None, "created", None, None, None, None,
                "Правило создано")
    return get_rule(rule_id) or {}


def update_rule(rule_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    current = get_rule(rule_id)
    if not current:
        raise ValueError(f"Правило {rule_id} не найдено")
    data = normalize(payload, current)
    with _LOCK:
        con = _connect()
        try:
            con.execute(
                """UPDATE rules SET name=?, target_model=?, switch_model=?, max_in=?, max_out=?,
                   mode=?, reserve_model=?, interval_min=?, auto_restart=?, enabled=?,
                   updated_at=? WHERE id=?""",
                (data["name"], data["target_model"], data["switch_model"], data["max_in"],
                 data["max_out"], data["mode"], data["reserve_model"], data["interval_min"],
                 data["auto_restart"], data["enabled"], time.time(), rule_id),
            )
            con.commit()
        finally:
            con.close()
    add_journal(rule_id, data["name"], None, "updated", None, None, None, None,
                "Правило изменено; новые настройки вступят в силу на следующей проверке")
    return get_rule(rule_id) or {}


def delete_rule(rule_id: int) -> bool:
    rule = get_rule(rule_id)
    if not rule:
        return False
    with _LOCK:
        con = _connect()
        try:
            con.execute("DELETE FROM bindings WHERE rule_id = ?", (rule_id,))
            con.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
            con.commit()
        finally:
            con.close()
    add_journal(rule_id, rule["name"], None, "deleted", None, None, None, None,
                "Правило удалено")
    return True


# ── привязки ──────────────────────────────────────────────────────────────

def _binding_row(row: sqlite3.Row) -> Dict[str, Any]:
    return dict(row)


def bind(rule_id: int, profile_id: str) -> Dict[str, Any]:
    """Привязать правило к агенту. Повторная привязка обновляет существующую."""
    rule = get_rule(rule_id)
    if not rule:
        raise ValueError(f"Правило {rule_id} не найдено")
    profile_id = (profile_id or "").strip()
    if not profile_id:
        raise ValueError("Не указан агент")
    now = time.time()
    with _LOCK:
        con = _connect()
        try:
            con.execute(
                """INSERT INTO bindings (rule_id, profile_id, state, created_at, last_check)
                   VALUES (?,?, 'active', ?, NULL)
                   ON CONFLICT(rule_id, profile_id) DO UPDATE SET state='active'""",
                (rule_id, profile_id, now),
            )
            con.commit()
        finally:
            con.close()
    add_journal(rule_id, rule["name"], profile_id, "bound", None, rule["target_model"],
                None, None, "Правило подключено к агенту")
    return {"ok": True, "rule_id": rule_id, "profile_id": profile_id}


def unbind(rule_id: int, profile_id: str) -> bool:
    with _LOCK:
        con = _connect()
        try:
            cur = con.execute(
                "DELETE FROM bindings WHERE rule_id = ? AND profile_id = ?", (rule_id, profile_id))
            con.commit()
            return cur.rowcount > 0
        finally:
            con.close()


def list_bindings(rule_id: Optional[int] = None) -> List[Dict[str, Any]]:
    with _LOCK:
        con = _connect()
        try:
            if rule_id is None:
                rows = con.execute(
                    """SELECT b.*, r.name AS rule_name, r.target_model, r.switch_model, r.mode,
                              r.interval_min, r.enabled
                       FROM bindings b JOIN rules r ON r.id = b.rule_id
                       ORDER BY b.id""").fetchall()
            else:
                rows = con.execute(
                    """SELECT b.*, r.name AS rule_name, r.target_model, r.switch_model, r.mode,
                              r.interval_min, r.enabled
                       FROM bindings b JOIN rules r ON r.id = b.rule_id
                       WHERE b.rule_id = ? ORDER BY b.id""", (rule_id,)).fetchall()
            return [_binding_row(r) for r in rows]
        finally:
            con.close()


def set_binding(rule_id: int, profile_id: str, **fields: Any) -> None:
    """Обновить состояние привязки (state, from_model, last_check, last_in, last_out)."""
    allowed = {"state", "from_model", "last_check", "last_in", "last_out"}
    sets, values = [], []
    for key, value in fields.items():
        if key in allowed:
            sets.append(f"{key} = ?")
            values.append(value)
    if not sets:
        return
    values.extend([rule_id, profile_id])
    with _LOCK:
        con = _connect()
        try:
            con.execute(
                f"UPDATE bindings SET {', '.join(sets)} WHERE rule_id = ? AND profile_id = ?",
                values)
            con.commit()
        finally:
            con.close()


# ── журнал и события ──────────────────────────────────────────────────────

def add_journal(rule_id: Optional[int], rule_name: Optional[str], profile_id: Optional[str],
                event: str, from_model: Optional[str], to_model: Optional[str],
                price_in: Optional[float], price_out: Optional[float],
                message: str = "") -> None:
    with _LOCK:
        con = _connect()
        try:
            con.execute(
                """INSERT INTO journal
                   (ts, rule_id, rule_name, profile_id, event, from_model, to_model,
                    price_in, price_out, message)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (time.time(), rule_id, rule_name, profile_id, event, from_model, to_model,
                 price_in, price_out, message[:500]),
            )
            con.commit()
        finally:
            con.close()


def list_journal(limit: int = 200, profile_id: Optional[str] = None) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit or 200), 1000))
    with _LOCK:
        con = _connect()
        try:
            if profile_id:
                rows = con.execute(
                    "SELECT * FROM journal WHERE profile_id = ? ORDER BY id DESC LIMIT ?",
                    (profile_id, limit)).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM journal ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()


def add_event(kind: str, title: str, body: str = "", rule_id: Optional[int] = None,
              profile_id: Optional[str] = None) -> int:
    """Событие для всплывающей плашки в интерфейсе (звук + текст)."""
    with _LOCK:
        con = _connect()
        try:
            cur = con.execute(
                "INSERT INTO events (ts, kind, title, body, rule_id, profile_id, read) "
                "VALUES (?,?,?,?,?,?,0)",
                (time.time(), kind, title[:200], body[:500], rule_id, profile_id),
            )
            con.commit()
            return int(cur.lastrowid or 0)
        finally:
            con.close()


def list_events(since_id: int = 0, limit: int = 50) -> List[Dict[str, Any]]:
    with _LOCK:
        con = _connect()
        try:
            rows = con.execute(
                "SELECT * FROM events WHERE id > ? ORDER BY id ASC LIMIT ?",
                (int(since_id or 0), max(1, min(int(limit or 50), 200)))).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()


def mark_events_read(ids: List[int]) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    with _LOCK:
        con = _connect()
        try:
            con.execute(f"UPDATE events SET read = 1 WHERE id IN ({placeholders})",
                        [int(i) for i in ids])
            con.commit()
        finally:
            con.close()


def snapshot() -> Dict[str, Any]:
    """Всё, что нужно интерфейсу одним запросом."""
    return {"rules": list_rules(), "bindings": list_bindings()}


def _json_default(value: Any) -> Any:
    return str(value)


def to_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=_json_default)
