"""Подтверждаем перенос одного ключа в .env выбранного профиля."""
from __future__ import annotations

import hmac
import io
import json
from dataclasses import dataclass
import re
import secrets
from urllib.parse import urlsplit

from dotenv import dotenv_values
from dotenv.parser import parse_stream
from ruamel.yaml import YAML

if __package__:
    from . import connector, profile_store, providers
else:
    import connector, profile_store, providers

_SIGNING_KEY = secrets.token_bytes(32)


def _canonical_id(source, url):
    """Идентификатор провайдера для канонического имени переменной .env."""
    for pid, (_, builtin_url, _) in providers._BUILTINS.items():
        if url == builtin_url:
            return pid
    return source


def _entries(config):
    model = config.get('model')
    if isinstance(model, dict):
        yield 'model', model
    for section in ('providers', 'custom_providers'):
        rows = config.get(section)
        if isinstance(rows, (dict, list)):
            for name, entry in (rows.items() if isinstance(rows, dict) else enumerate(rows)):
                if isinstance(entry, dict):
                    yield f'{section}.{name}', entry


@dataclass(repr=False)
class _Candidate:
    item: dict
    route: dict
    model: str
    name: str
    entry: dict
    document: dict | list
    yaml: YAML | None

    def render(self):
        self.entry.pop('api_key')
        if self.yaml is None:
            return json.dumps(self.document, ensure_ascii=False).encode()
        self.entry['key_env'] = self.name
        stream = io.StringIO()
        self.yaml.dump(self.document, stream)
        return stream.getvalue().encode()


def _inventory(profile):
    home = profile_store.home(profile)
    yaml = YAML()
    yaml.preserve_quotes = True
    config = yaml.load((home / 'config.yaml').read_bytes()) or {}
    env = {}
    conflicts = set()
    if (home / '.env').exists():
        with (home / '.env').open(encoding='utf-8-sig') as stream:
            for binding in parse_stream(stream):
                if binding.error:
                    raise ValueError
                if binding.key in env and env[binding.key] != binding.value:
                    conflicts.add(binding.key)
                env[binding.key] = binding.value
    path = providers._path()
    if path.parent.is_symlink():
        raise ValueError
    profile_store._check_file(path, optional=True)
    rows = providers._saved()
    entries = [(source, entry, False) for source, entry in _entries(config)]
    entries.extend((row['id'], row, True) for row in rows)
    active = config.get('model')
    active = active if isinstance(active, dict) else {}
    selected = str(active.get('provider', '')).removeprefix('custom:')
    candidates = []
    for source, entry, legacy in entries:
        url = connector._safe_url(entry.get('base_url') or entry.get('api')).rstrip('/')
        key = entry.get('api_key') or ''
        ref = re.fullmatch(r'\$\{(?:env:)?([A-Za-z_]\w*)\}', key)
        name = entry.get('key_env') or entry.get('api_key_env')
        if ref:
            name, key = ref[1], ''
        if legacy:
            name = connector.route_ref(source, entry['base_url'])
            source = 'hum/' + source
        else:
            name = name or connector.route_ref(_canonical_id(source, url), url)
        saved = env.get(name)
        status = 'inline' if key else 'env' if saved else 'missing'
        if legacy and key:
            status = 'legacy'
        refs = {entry.get('key_env'), entry.get('api_key_env')} - {None, ''}
        if (name in conflicts or (key and saved and key != saved) or refs - {name}
                or entry.get('key_cmd') or not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*', name)):
            status = 'conflict'
        model = entry.get('default') or entry.get('model') or entry.get('default_model')
        model = model or next(iter(entry.get('models') or []), '')
        if (not model and not legacy and selected and source != 'model'
                and selected in (source.partition('.')[2], entry.get('name'))
                and (not active.get('base_url') or active['base_url'].rstrip('/') == url)):
            model = active.get('default')
        if not isinstance(model, str):
            model = ''
        mode = entry.get('api_mode') or entry.get('transport') or 'chat_completions'
        # Подтверждение привязано к профилю и снимку маршрута, ключ наружу не отдаём.
        payload = repr((profile, source, url, mode, model, name, key, saved)).encode()
        token = hmac.digest(_SIGNING_KEY, payload, 'sha256').hex()
        label = f'{source} ({urlsplit(url).hostname or "—"})'
        valid = (url and model.strip() and mode in ('chat_completions', 'codex_responses')
                 and key and key.isascii() and key.isprintable() and ' ' not in key
                 and '${' not in key and key not in url and key not in model)
        item = dict(id=token, label=label, status=status,
                    can_migrate=bool(valid and status in ('inline', 'legacy')))
        route = dict(profile=profile, base_url=url, api_mode=mode, api_key=key)
        candidates.append(_Candidate(item, route, model, name, entry,
                                     rows if legacy else config, None if legacy else yaml))
    # Одна переменная не должна передавать ключ другому адресу.
    keys = {c.route['api_key'] for c in candidates} | {env.get(c.name) for c in candidates}
    for index, candidate in enumerate(candidates, 1):
        if any(key and key.lower() in candidate.item['label'].lower() for key in keys):
            candidate.item['label'] = f'Подключение №{index}'
        for other in candidates:
            if other.name != candidate.name or other is candidate:
                continue
            if (other.route['base_url'] != candidate.route['base_url'] or
                    other.route['api_key'] and candidate.route['api_key'] and
                    other.route['api_key'] != candidate.route['api_key']):
                candidate.item.update(status='conflict', can_migrate=False)
        yield candidate


def scan(profile) -> dict:
    with profile_store.lock:
        try:
            return dict(profile=profile, items=[row.item for row in _inventory(profile)])
        except Exception:
            raise ValueError('Не удалось прочитать настройки профиля.') from None


def _selected(profile, item_id):
    return next(row for row in _inventory(profile)
                if row.item['id'] == item_id and row.item['can_migrate'])


def apply(profile, item_id) -> dict:
    try:
        with profile_store.lock:
            candidate = _selected(profile, item_id)
        if providers._probe(candidate.route, candidate.model) is False:
            raise ValueError
    except Exception:
        raise ValueError('Перенос недоступен или авторизация не подтверждена.') from None

    # За время сетевого запроса профиль мог измениться.
    with profile_store.lock:
        try:
            candidate = _selected(profile, item_id)
            home = profile_store.home(profile)
            name, key = candidate.name, candidate.route['api_key']
            content = candidate.render()
            path = home / 'config.yaml' if candidate.yaml else providers._path()
            previous = dotenv_values(home / '.env', interpolate=False).get(name)
            profile_store.update_env(home, {name: key})
            try:
                if dotenv_values(home / '.env', interpolate=False).get(name) != key:
                    raise ValueError
                connector._write_private(path, content)
            except Exception:
                if previous != key:
                    profile_store.update_env(home, {name: previous})
                raise
            return dict(ok=True, profile=profile)
        except Exception:
            raise ValueError('Не удалось завершить перенос. Обновите список.') from None
