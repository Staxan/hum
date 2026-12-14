"""Провайдеры hum. Только get_route возвращает реквизиты подключения."""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from . import connector
else:
    import connector


_BUILTINS = {
    'unorouter': ('UnoRouter', 'https://api.unorouter.com/v1', 'chat_completions'),
    'xingchi': ('Xingchi', 'https://api.xingchiapi.com/v1', 'codex_responses'),
}
_MODES = ('chat_completions', 'codex_responses')
_LOCK = threading.Lock()
_TICKETS = {}


def _config(path):
    try:
        text = path.read_text(encoding='utf-8')
        if text.lstrip().startswith('{'):
            return json.loads(text)
        from ruamel.yaml import YAML
        return YAML(typ='safe').load(text)
    except Exception:
        # Нечитаемый профиль не мешает остальным. Ошибка YAML может содержать ключ.
        return None


def _profile_key(entry, env):
    key = entry.get('api_key') or ''
    if not isinstance(key, str):
        return ''
    ref = re.fullmatch(r'\$\{(?:env:)?([A-Za-z_]\w*)\}', key.strip())
    name = ref[1] if ref else entry.get('key_env') or entry.get('api_key_env')
    if (ref or not key.strip()) and isinstance(name, str):
        key = env.get(name, os.environ.get(name, '')) or ''
    key = key.strip()
    return key if key.isascii() and key.isprintable() and ' ' not in key and '${' not in key else ''


def _profiles():
    from dotenv import dotenv_values
    root = connector.hermes_home()
    for pid, (_, url, _) in _BUILTINS.items():
        entry = dict(base_url=url, key_env=pid.upper() + '_API_KEY')
        key = _profile_key(entry, {})
        if key:
            yield entry, False, key, 'environment'
    for path in [root / 'config.yaml', *sorted(root.glob('profiles/*/config.yaml'))]:
        if path.is_symlink() or path.parent.is_symlink():
            continue
        config = _config(path)
        if not isinstance(config, dict):
            continue
        env_path = path.with_name('.env')
        try:
            env = {} if env_path.is_symlink() else dotenv_values(env_path, interpolate=False)
        except (OSError, UnicodeError):
            env = {}
        model = config.get('model')
        model = model if isinstance(model, dict) else {}
        selected = str(model.get('provider', '')).removeprefix('custom:')
        named = []
        for field in ('providers', 'custom_providers'):
            entries = config.get(field)
            if isinstance(entries, list):
                entries = enumerate(entries)
            elif isinstance(entries, dict):
                entries = entries.items()
            else:
                continue
            for alias, item in entries:
                if not isinstance(item, dict):
                    continue
                entry = dict(item, name=item.get('name') or str(alias))
                if selected and selected in (alias, entry['name']):
                    if not model.get('base_url') or model['base_url'] == entry.get('base_url'):
                        model = {**entry, **model}
                named.append(entry)
        for i, entry in enumerate([model, *named]):
            yield entry, i == 0, _profile_key(entry, env), str(path.relative_to(root))


def _detected(saved):
    rows: dict[str, dict] = {}
    row: dict
    known = {url: (pid, name, mode) for pid, (name, url, mode) in _BUILTINS.items()}
    for entry, active, key, origin in _profiles():
        if not isinstance(entry, dict):
            continue
        url = connector._safe_url(entry.get('base_url') or entry.get('api')).rstrip('/')
        ref = entry.get('key_env') or ''
        alias = str(entry.get('provider', '')).removeprefix('custom:hum-')
        linked = [r for r in saved if r['id'] == alias or ref == connector.route_ref(r['id'], url)]
        if not linked and url and not ref:
            linked = [r for r in saved if r['base_url'] == url and (not key or key == r['api_key'])]
        if linked:
            if active:
                for linked_row in linked:
                    linked_row['in_use'] = True
                    if isinstance(ref, str) and ref.startswith('HUM_ROUTE_'):
                        linked_row.setdefault('_refs', []).append((url, ref))
            continue
        if not url or (not active and str(ref).startswith('HUM_ROUTE_')
                       and str(entry.get('name', '')).startswith('hum-custom-')):
            continue
        pid, name, default = known.get(url, (
            'profile-' + hashlib.sha256(url.encode()).hexdigest()[:20],
            entry.get('name') or urlsplit(url).hostname, 'chat_completions'))
        mode = entry.get('api_mode') or entry.get('transport') or default
        if mode not in _MODES:
            continue
        if key and key in url:
            continue
        if not isinstance(name, str) or (key and key in name):
            name = urlsplit(url).hostname
        matches = [r for r in rows.values() if r['base_url'] == url and r['api_mode'] == mode
                   and (not key or not r['api_key'] or key == r['api_key'])]
        if matches:
            row = matches[0]
        else:
            if pid in rows or any(r['id'] == pid for r in saved):
                identity = f'{origin}:{entry.get("name")}:{mode}:{url}'
                pid = 'profile-' + hashlib.sha256(identity.encode()).hexdigest()[:20]
            row = rows[pid] = dict(id=pid, name=name, source='profiles', models=[],
                                   base_url=url, api_mode=mode, api_key='', in_use=False)
        row['in_use'] |= active
        if key:
            row['api_key'] = key
        models = entry.get('models')
        ids = list(models) if isinstance(models, (list, dict)) else []
        for mid in [entry.get('default'), entry.get('model'), entry.get('default_model'), *ids]:
            if isinstance(mid, str) and mid.strip() and mid.strip() not in row['models']:
                row['models'].append(mid.strip())
    return list(rows.values())


def _path() -> Path:
    return connector.hermes_home() / 'hum' / 'providers.json'


def _saved():
    path = _path()
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError
        rows = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(rows, list):
            raise ValueError
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('models'), list):
                raise ValueError
            if not all(isinstance(row.get(k), str) for k in ('id', 'name', 'source', 'base_url', 'api_key', 'api_mode')):
                raise ValueError
            if row['id'] in _BUILTINS and (row['base_url'], row['api_mode']) != _BUILTINS[row['id']][1:]:
                raise ValueError
            if not all(isinstance(m, str) for m in row['models']):
                raise ValueError
        return rows
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError):
        raise ValueError('Не удалось прочитать хранилище провайдеров.') from None


def _public(row, keys=()):
    key = row['api_key']
    keys = keys or ([key] if key else [])
    public = {k: row[k] for k in ('id', 'name', 'source', 'base_url', 'api_mode')}
    for field in ('base_url', 'name'):
        if any(secret in public[field] for secret in keys):
            public[field] = ''
    return dict(public, models=[m for m in row['models'] if not any(secret in m for secret in keys)],
                enabled=row.get('enabled', True), editable=row['source'] != 'profiles',
                in_use=row.get('in_use', False), has_key=bool(key))


def _rows():
    saved = _saved()
    return [*_detected(saved), *saved]


def list_public() -> list[dict]:
    rows = _rows()
    keys = {r['api_key'] for r in rows if r['api_key']}
    return [_public(row, keys) for row in rows]


def route_index():
    """Связь профиля с конкретным подключением даже при одинаковых URL."""
    index = {}
    for row in _rows():
        url, pid = row['base_url'], row['id']
        index[url, connector.route_ref(pid, url)] = pid
        for ref in row.get('_refs', []):
            index[ref] = pid
        if row.get('in_use'):
            index.setdefault((url, ''), pid)
    return index


def get_route(provider_id) -> dict:
    row = next((r for r in _rows() if r['id'] == provider_id), None)
    if not row or not row['api_key'] or not row.get('enabled', True):
        raise ValueError('Провайдер отключён, не найден или не задан ключ API.')
    return {k: row[k] for k in ('base_url', 'api_key', 'api_mode')}


def _field(value, limit=512):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError('Проверьте заполнение полей провайдера.')
    return value.strip()


def _route(body):
    if not isinstance(body, dict) or body.get('api_mode') not in _MODES:
        raise ValueError('Укажите поддерживаемый режим API.')
    key = _field(body.get('api_key'), 8192)
    if not key.isascii() or ' ' in key or key.startswith('${'):
        raise ValueError('Проверьте ключ API.')
    return dict(base_url=_field(body.get('base_url'), 2048).rstrip('/'),
                api_key=key, api_mode=body['api_mode'])


def _external(ip):
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast and not addr.is_reserved


def _endpoint(url):
    try:
        parts = urlsplit(url)
        host = parts.hostname or ''
        port = parts.port
        if (parts.scheme != 'https' or not host or parts.username is not None or port == 0
                or any(c in url for c in '? #\\') or '%' in host or not url.isascii()
                or host.rstrip('.').endswith(('.localhost', '.local', '.internal'))):
            raise ValueError
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            if '.' not in host.rstrip('.'):
                raise ValueError
        else:
            if not _external(literal):
                raise ValueError
        addresses = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
        if not addresses or not all(_external(a[4][0]) for a in addresses):
            raise ValueError
        return parts, addresses[0][4][0]
    except (ValueError, OSError, OverflowError):
        raise ValueError('Нужен доступный публичный адрес HTTPS без параметров и логина.') from None


def _request(route, suffix, payload=None):
    parts, ip = _endpoint(route['base_url'])
    headers = {'Authorization': 'Bearer ' + route['api_key'], 'Accept': 'application/json'}
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode()
    # Сохраняем имя для TLS и Host, подключаемся только к проверенному IP.
    conn = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=45)
    def connect_ip(target, *args, **kwargs):
        return socket.create_connection((str(ip), target[1]), *args, **kwargs)

    setattr(conn, '_create_connection', connect_ip)
    try:
        conn.request('POST' if data else 'GET', parts.path + suffix, body=data, headers=headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise ValueError(f'Провайдер отклонил запрос (HTTP {response.status}).')
        raw = response.read(4194305)
    except (OSError, http.client.HTTPException):
        raise ValueError('Не удалось связаться с провайдером.') from None
    finally:
        conn.close()
    try:
        if len(raw) <= 4194304:
            result = json.loads(raw)
            if isinstance(result, dict) and not result.get('error'):
                return result
    except (ValueError, RecursionError):
        pass
    raise ValueError('Некорректный ответ провайдера.')


def _draft(body):
    if not isinstance(body, dict):
        raise ValueError('Проверьте поля провайдера.')
    pid = body.get('edit_id')
    old = None
    if pid not in (None, ''):
        old = next((r for r in _saved() if r['id'] == pid), None)
        if old is None:
            raise ValueError('Подключение недоступно для редактирования.')
        body = {**old, **body}
        if isinstance(body.get('api_key'), str) and not body['api_key'].strip():
            body['api_key'] = old['api_key']
    route = _route(body)
    if old and old['id'] in _BUILTINS and (route['base_url'], route['api_mode']) != _BUILTINS[old['id']][1:]:
        raise ValueError('Для другого адреса или протокола добавьте отдельное подключение.')
    if old and route['base_url'] != old['base_url'] and route['api_key'] == old['api_key']:
        raise ValueError('При изменении адреса укажите новый ключ API.')
    if route['api_key'] in route['base_url']:
        raise ValueError('Проверьте адрес провайдера.')
    return route, old


def discover(body) -> list[str]:
    route, _ = _draft(body)
    data = _request(route, '/models').get('data')
    if isinstance(data, list):
        models = dict.fromkeys(item['id'].strip() for item in data if isinstance(item, dict)
                               and isinstance(item.get('id'), str) and item['id'].strip()
                               and item['id'].isprintable() and route['api_key'] not in item['id'])
        if models:
            return list(models)
    raise ValueError('Нет доступных моделей. Укажите модель вручную.')


def _probe(route, model):
    prompt = 'Ответь одним словом: ОК.'
    if route['api_key'] in model:
        raise ValueError('Проверьте идентификатор модели.')
    if route['api_mode'] == 'chat_completions':
        data = _request(route, '/chat/completions', dict(
            model=model, messages=[dict(role='user', content=prompt)], max_tokens=64, stream=False))
        try:
            text = data['choices'][0]['message']['content']
        except (KeyError, IndexError, TypeError):
            text = None
    else:
        data = _request(route, '/responses', dict(
            model=model, input=prompt, max_output_tokens=64, stream=False, store=False))
        text = data.get('output_text')
        if not text and isinstance(data.get('output'), list):
            text = ''.join(part['text'] for item in data['output']
                           if isinstance(item, dict) and isinstance(item.get('content'), list)
                           for part in item['content'] if isinstance(part, dict)
                           and part.get('type') == 'output_text' and isinstance(part.get('text'), str))
    if not isinstance(text, str) or not text.strip() or route['api_key'] in text:
        raise ValueError('Модель не вернула корректный текстовый ответ.')
    text = text.strip()
    return dict(ok=True, model=model, prompt=prompt, reply=text[:400], reply_chars=len(text))


def check(provider_id, model_id) -> dict:
    return _probe(_route(get_route(provider_id)), _field(model_id))


def test_provider(body) -> str:
    route, old_row = _draft(body)
    name = _field(body.get('name'), 128)
    model = _field(body.get('model'))
    models = body.get('models', [])
    manual = body.get('manual', False)
    if not isinstance(models, list) or not isinstance(manual, bool):
        raise ValueError('Проверьте список моделей.')
    ids = list(dict.fromkeys(_field(mid) for mid in models))
    if manual and model not in ids:
        ids.append(model)
    keys = [route['api_key']]
    if old_row:
        keys.append(old_row['api_key'])
    if model not in ids or any(key and key in s for key in keys for s in [name, route['base_url'], *ids]):
        raise ValueError('Проверьте название провайдера и выбранную модель.')
    _probe(route, model)
    row = dict(route, name=name, models=ids, source='manual' if manual else 'api',
               id=old_row['id'] if old_row else 'custom-' + secrets.token_hex(12),
               enabled=old_row.get('enabled', True) if old_row else True)
    ticket = secrets.token_urlsafe(32)
    with _LOCK:
        now = time.monotonic()
        for old, (expiry, _, _) in list(_TICKETS.items()):
            if expiry <= now:
                del _TICKETS[old]
        _TICKETS[ticket] = (now + 600, row, old_row)
    return ticket


def _write(rows):
    path = _path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as tmp:
        try:
            os.fchmod(tmp.fileno(), 0o600)
            json.dump(rows, tmp, ensure_ascii=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def manage(provider_id, action) -> dict:
    if action not in ('enable', 'disable', 'delete'):
        raise ValueError('Неизвестное действие.')
    with _LOCK:
        rows = _saved()
        row = next((r for r in rows if r['id'] == provider_id), None)
        if not row:
            raise ValueError('Подключение недоступно для изменения.')
        current = next(r for r in list_public() if r['id'] == provider_id)
        if action == 'delete':
            if current.get('in_use'):
                raise ValueError('Сначала переключите профили, использующие провайдера.')
            rows.remove(row)
        else:
            current['enabled'] = row['enabled'] = action == 'enable'
        _persist(rows)
        return current


def _persist(rows):
    try:
        _write(rows)
    except OSError:
        raise ValueError('Не удалось сохранить провайдера.') from None


def save(ticket) -> dict:
    with _LOCK:
        pending = _TICKETS.pop(ticket, None) if isinstance(ticket, str) else None
        if not pending or pending[0] <= time.monotonic():
            raise ValueError('Проверка отсутствует или устарела. Повторите её.')
        _, row, old = pending
        rows = _saved()
        if old is None:
            # Только первое подключение к точному адресу получает специальный каталог.
            reserved = {r['id'] for r in list_public()}
            for pid, (_, url, mode) in _BUILTINS.items():
                if pid not in reserved and (row['base_url'], row['api_mode']) == (url, mode):
                    row['id'] = pid
                    break
            rows.append(row)
        elif old in rows:
            rows[rows.index(old)] = row
        else:
            raise ValueError('Подключение изменилось. Повторите проверку.')
        _persist(rows)
        return next(r for r in list_public() if r['id'] == row['id'])


