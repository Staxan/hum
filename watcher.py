"""Наблюдатель за ценами: проверяет пороги правил и переключает модели.

Работает внутри процесса gateway (там же, где живёт веб-сервис hum). Экземпляр
должен быть ровно один на всю систему: профилей несколько, и каждый загружает
плагин, поэтому запуск защищён файловой блокировкой ``~/.hermes/hum/watcher.lock``.

Один тик делает:
  1. Берёт активные привязки «правило ↔ агент».
  2. Проверяет, у каких из них истёк интервал проверки.
  3. Сравнивает цены целевой модели (вход и выход) с порогами правила.
  4. При превышении — либо уведомляет и ждёт подтверждения, либо переключает.
  5. При возврате цены в порог — возвращает целевую модель.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:  # обычная загрузка плагина — пакетом
    from .portable import acquire
    from . import connector, rules
except ImportError:  # прямой импорт модуля: тесты и отладочный запуск
    from portable import acquire
    import connector  # type: ignore
    import rules  # type: ignore

# Как часто просыпается поток. Сами проверки идут по интервалам из правил.
TICK_SECONDS = 20
# Каталог цен нельзя дёргать чаще минуты: страница UnoRouter тяжёлая.
REFRESH_MIN_SECONDS = 60

_STOP = threading.Event()
_STARTED = False
_THREAD: Optional[threading.Thread] = None
_LAST_REFRESH = 0.0
_CATALOG_AT = 0.0
# Дескриптор блокировки держим глобально: локальная переменная была бы закрыта
# сборщиком мусора сразу после start(), и блокировка перестала бы защищать singleton.
_LOCK_HANDLE = None


def decide(rule: Dict[str, Any], price_in: Optional[float],
           price_out: Optional[float]) -> str:
    """Решение по правилу и текущим ценам.

    Возвращает:
      ``no_data``  — цен нет, трогать ничего нельзя;
      ``ok``       — цены в пределах порогов;
      ``exceeded`` — хотя бы один порог превышен.
    """
    if price_in is None and price_out is None:
        return "no_data"

    max_in = rule.get("max_in")
    max_out = rule.get("max_out")
    # Порог задан, а цены нет — не повод переключаться: неизвестность не ошибка.
    if max_in is not None and price_in is not None and float(price_in) > float(max_in) + 1e-9:
        return "exceeded"
    if max_out is not None and price_out is not None and float(price_out) > float(max_out) + 1e-9:
        return "exceeded"
    return "ok"


def _prices(models: List[Dict[str, Any]]) -> Dict[str, Tuple[Optional[float], Optional[float]]]:
    out: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for m in models:
        out[str(m.get("id"))] = (m.get("input_price"), m.get("output_price"))
    return out


def _load_prices(force: bool) -> Tuple[Dict[str, Tuple[Optional[float], Optional[float]]], bool]:
    """Цены моделей из каталога hum. Возвращает (цены, удалось ли получить данные)."""
    global _CATALOG_AT
    # Импорт внутри функции: server импортирует watcher, обратный импорт на уровне
    # модуля дал бы цикл.
    from .server import get_catalog
    try:
        data = get_catalog(force=force)
    except Exception:
        return {}, False
    models = data.get("models") or []
    if not models:
        return {}, False
    _CATALOG_AT = time.time()
    return _prices(models), True


def _tick() -> None:
    global _LAST_REFRESH
    bindings = [b for b in rules.list_bindings() if b.get("enabled")]
    if not bindings:
        return

    # Обновляем каталог не чаще раза в минуту и не реже самого частого правила.
    min_interval = min(int(b.get("interval_min") or rules.DEFAULT_INTERVAL_MIN)
                       for b in bindings)
    need = max(REFRESH_MIN_SECONDS, min_interval * 60)
    force = time.time() - _LAST_REFRESH >= need
    prices, has_data = _load_prices(force)
    if force:
        _LAST_REFRESH = time.time()
    if not has_data:
        return

    now = time.time()
    restart_profiles: List[str] = []

    for b in bindings:
        rule_id = int(b["rule_id"])
        profile_id = str(b["profile_id"])
        if not b.get("enabled"):
            continue
        interval = int(b.get("interval_min") or rules.DEFAULT_INTERVAL_MIN)
        last_check = b.get("last_check") or 0
        if last_check and now - float(last_check) < interval * 60:
            continue

        rule = rules.get_rule(rule_id)
        if not rule or not rule.get("enabled"):
            continue

        target = str(rule["target_model"])
        price_in, price_out = prices.get(target, (None, None))
        decision = decide(rule, price_in, price_out)
        state = str(b.get("state") or "active")
        name = rule.get("name") or f"правило {rule_id}"

        if decision == "no_data":
            rules.set_binding(rule_id, profile_id, last_check=now,
                              last_in=price_in, last_out=price_out)
            continue

        if decision == "ok":
            if state == "paused":
                # Пауза снимается только ручным решением, даже если цена вернулась.
                rules.set_binding(rule_id, profile_id, last_check=now,
                                  last_in=price_in, last_out=price_out)
            elif state == "switched":
                ok, result = connector.apply_model(profile_id, target)
                if ok:
                    if rule.get("auto_restart"):
                        restart_profiles.append(profile_id)
                    rules.set_binding(rule_id, profile_id, state="active",
                                      last_check=now, last_in=price_in, last_out=price_out)
                    rules.add_journal(rule_id, name, profile_id, "return", None, target,
                                      price_in, price_out,
                                      "Цена вернулась в порог — возвращена целевая модель")
                    rules.add_event("return", f"Возврат: {name}",
                                    f"{profile_id} → {target}", rule_id, profile_id)
                else:
                    rules.add_journal(rule_id, name, profile_id, "error", None, target,
                                      price_in, price_out, str(result.get("error", "")))
                    rules.add_event("error", f"Ошибка возврата: {name}",
                                    str(result.get("error", ""))[:300], rule_id, profile_id)
            elif state == "pending":
                rules.set_binding(rule_id, profile_id, state="active", last_check=now,
                                  last_in=price_in, last_out=price_out)
                rules.add_journal(rule_id, name, profile_id, "cancel_pending", None, None,
                                  price_in, price_out,
                                  "Цена вернулась в порог — переключение не требуется")
            else:
                rules.set_binding(rule_id, profile_id, last_check=now,
                                  last_in=price_in, last_out=price_out)
            continue

        # decision == "exceeded"
        if rule.get("mode") == rules.MODE_PAUSE:
            # Настоящая профильная пауза: модель этого профиля не должна работать,
            # а агент не отвечает до ручного решения. Сам gateway не останавливаем.
            if state != "paused":
                rules.set_binding(rule_id, profile_id, state="paused", from_model=target,
                                  last_check=now, last_in=price_in, last_out=price_out)
                rules.add_journal(rule_id, name, profile_id, "pause", target, None,
                                  price_in, price_out,
                                  "Цена выше порога — профиль приостановлен до ручного решения")
                rules.add_event(
                    "pause", f"Профиль приостановлен: {name}",
                    f"{profile_id}: {target} — вход ${price_in}, выход ${price_out}",
                    rule_id, profile_id)
            else:
                rules.set_binding(rule_id, profile_id, last_check=now,
                                  last_in=price_in, last_out=price_out)
            continue

        # Автоматический режим: переключаем на выбранную другую модель.
        target_switch = rule.get("switch_model") or rule.get("reserve_model")
        if not target_switch:
            rules.add_journal(rule_id, name, profile_id, "error", target, None,
                              price_in, price_out, "Не задана модель для переключения")
            continue
        if state in ("switched", "paused") and b.get("from_model") == target_switch:
            # Уже переключены — только обновляем отметку времени, без новых рестартов.
            rules.set_binding(rule_id, profile_id, last_check=now,
                              last_in=price_in, last_out=price_out)
            continue
        ok, result = connector.apply_model(profile_id, str(target_switch))
        if ok:
            if rule.get("auto_restart"):
                restart_profiles.append(profile_id)
            new_state = "switched"
            rules.set_binding(rule_id, profile_id, state=new_state, from_model=target,
                              last_check=now, last_in=price_in, last_out=price_out)
            rules.add_journal(rule_id, name, profile_id, "switch", target,
                              str(target_switch), price_in, price_out,
                              "Цена выше порога — выполнено переключение")
            rules.add_event("switch", f"Переключение: {name}",
                            f"{profile_id}: {target} → {target_switch}", rule_id, profile_id)
        else:
            rules.add_journal(rule_id, name, profile_id, "error", target, str(target_switch),
                              price_in, price_out, str(result.get("error", "")))
            rules.add_event("error", f"Ошибка переключения: {name}",
                            str(result.get("error", ""))[:300], rule_id, profile_id)

    # Один перезапуск на все профили: gateway общий (мультиплексор), повторные
    # вызовы только плодили бы бэкапы конфигов и рвали работу.
    if restart_profiles:
        connector.restart_profile(restart_profiles[0], asynchronous=True)


def confirm_pending(rule_id: int, profile_id: str, action: str = "switch") -> Dict[str, Any]:
    """Подтвердить ожидающее переключение: выполнить его по настройкам правила."""
    rule = rules.get_rule(rule_id)
    if not rule:
        return {"ok": False, "error": "Правило не найдено"}
    bindings = [b for b in rules.list_bindings(rule_id) if b["profile_id"] == profile_id]
    if not bindings:
        return {"ok": False, "error": "Правило не подключено к этому агенту"}
    if rule.get("mode") == rules.MODE_PAUSE and action == "resume":
        # Ручное решение может продолжить работу на целевой модели.
        ok, result = connector.apply_model(profile_id, str(rule["target_model"]))
        if not ok:
            return {"ok": False, **result}
        if rule.get("auto_restart"):
            connector.restart_profile(profile_id, asynchronous=True)
        rules.set_binding(rule_id, profile_id, state="active", from_model=None)
        rules.add_journal(rule_id, rule["name"], profile_id, "resumed",
                          rule["target_model"], rule["target_model"], None, None,
                          "Профильная пауза снята, работа продолжена на целевой модели")
        return {"ok": True, "action": "resume", "to": str(rule["target_model"])}
    if rule.get("mode") == rules.MODE_PAUSE:
        # Ручное решение снимает профильную паузу и переключает его на
        # заранее выбранную другую модель.
        target_switch = rule.get("switch_model") or rule.get("reserve_model")
        if not target_switch:
            return {"ok": False, "error": "В правиле не задана модель для переключения"}
        ok, result = connector.apply_model(profile_id, str(target_switch))
        if not ok:
            return {"ok": False, **result}
        if rule.get("auto_restart"):
            connector.restart_profile(profile_id, asynchronous=True)
        rules.set_binding(rule_id, profile_id, state="switched", from_model=rule["target_model"])
        rules.add_journal(rule_id, rule["name"], profile_id, "switch_confirmed",
                          rule["target_model"], str(target_switch), None, None,
                          "Профильная пауза снята, переключение подтверждено пользователем")
        return {"ok": True, "action": "switch", "to": str(target_switch)}
    target_switch = rule.get("switch_model") or rule.get("reserve_model")
    if not target_switch:
        return {"ok": False, "error": "В правиле не задана модель для переключения"}
    ok, result = connector.apply_model(profile_id, str(target_switch))
    if not ok:
        return {"ok": False, **result}
    if rule.get("auto_restart"):
        connector.restart_profile(profile_id)
    new_state = "switched"
    rules.set_binding(rule_id, profile_id, state=new_state, from_model=rule["target_model"])
    rules.add_journal(rule_id, rule["name"], profile_id, "switch_confirmed",
                      rule["target_model"], str(target_switch), None, None,
                      "Переключение подтверждено пользователем")
    return {"ok": True, "action": "switch", "to": str(target_switch)}


def current_profile_id(profile_id: Optional[str] = None) -> Optional[str]:
    """Определить профиль вызова без предположения о HERMES_HOME.

    В мультиплексоре hook загружается в профильном scope Hermes. Явный profile_id
    используется тестами и внутренними вызовами; иначе имя выводится из
    profile-safe ``get_hermes_home()``.
    """
    if profile_id:
        return str(profile_id)
    try:
        from hermes_constants import get_hermes_home
        home = Path(get_hermes_home()).resolve()
        if home.parent.name == "profiles":
            return home.name
        return "default"
    except Exception:
        return None


def paused_profiles() -> Dict[str, Dict[str, Any]]:
    """Привязки, которые сейчас запрещают inference конкретному профилю."""
    out: Dict[str, Dict[str, Any]] = {}
    for binding in rules.list_bindings():
        if binding.get("state") != "paused":
            continue
        rule = rules.get_rule(int(binding["rule_id"]))
        if rule and rule.get("enabled") and rule.get("mode") == rules.MODE_PAUSE:
            out[str(binding["profile_id"])] = rule
    return out


def pre_llm_call(**kwargs: Any) -> Optional[Dict[str, str]]:
    """Hook Hermes: заблокировать inference приостановленного профиля.

    Возвращаем ровно документированный словарь ``action=block``. Ошибки чтения
    не блокируют агента: Hermes сам считает hook fail-open.
    """
    profile = current_profile_id(kwargs.get("profile_id"))
    if not profile:
        return None
    rule = paused_profiles().get(profile)
    if not rule:
        return None
    return {
        "action": "block",
        "message": (
            f"Профиль {profile} приостановлен правилом «{rule.get('name') or rule.get('id')}»: "
            "цена целевой модели выше порога. Inference не выполняется. "
            "Примите ручное решение в веб-интерфейсе hum."
        ),
    }


def _loop() -> None:
    while not _STOP.is_set():
        try:
            _tick()
        except Exception as exc:  # наблюдатель не должен умирать от одной ошибки
            try:
                rules.add_event("error", "Сбой проверки правил", str(exc)[:300])
            except Exception:
                pass
        _STOP.wait(TICK_SECONDS)


def start() -> Optional[threading.Thread]:
    """Запустить наблюдатель, если он ещё не работает в этом процессе.

    Возвращает поток или None, если блокировка занята другим процессом —
    это нормальная ситуация: плагин загружают все профили, а наблюдатель нужен один.
    """
    global _STARTED, _THREAD, _LOCK_HANDLE
    if _STARTED:
        return _THREAD
    lock_path: Path = rules.hum_home() / "watcher.lock"
    handle = acquire(lock_path)
    if handle is None:
        return None
    _LOCK_HANDLE = handle
    _STOP.clear()
    _STARTED = True
    _THREAD = threading.Thread(target=_loop, daemon=True, name="hum-watcher")
    _THREAD.start()
    return _THREAD


def stop() -> None:
    """Дождаться конца текущей проверки, затем освободить файл наблюдателя."""
    global _STARTED, _THREAD, _LOCK_HANDLE
    _STOP.set()
    if _THREAD is not None:
        _THREAD.join()
        _THREAD = None
    if _LOCK_HANDLE is not None:
        _LOCK_HANDLE.close()
        _LOCK_HANDLE = None
    _STARTED = False


def is_running() -> bool:
    return _STARTED
