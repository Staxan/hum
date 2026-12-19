"""Провайдеры hum. Только get_route возвращает реквизиты подключения."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values

if __package__:
    from . import agent_proxy, connector, profile_store
else:
    import agent_proxy
    import connector
    import profile_store


_BUILTINS = {
    'unorouter': ('UnoRouter', 'https://api.unorouter.com/v1', 'chat_completions'),
    'xingchi': ('Xingchi', 'https://api.xingchiapi.com/v1', 'codex_responses'),
}
_MODES = ('chat_completions', 'codex_responses')
_LOCK = profile_store.lock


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
        key = env.get(name) or ''
    key = key.strip()
    return key if key.isascii() and key.isprintable() and ' ' not in key and '${' not in key else ''


def _homes(profile=None):
    root = connector.hermes_home()
    names = [profile] if profile is not None else ['default', *(
        path.name for path in sorted((root / 'profiles').glob('*')) if path.name != 'default')]
    for name in names:
        try:
            home = profile_store.home(name)
            yield name, home, _env(home)
        except (ValueError, OSError):
            continue


def _profiles(saved, profile=None, secrets_seen=None):
    for origin, home, env in _homes(profile):
        for row in saved:
            if secrets_seen is not None:
                for ref in _refs(row):
                    if env.get(ref):
                        row['has_key'] = True
                        secrets_seen.add(env[ref])
        config = _config(home / 'config.yaml')
        if not isinstance(config, dict):
            continue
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
                    entry_url = entry.get('base_url') or entry.get('api')
                    if not model.get('base_url') or model['base_url'] == entry_url:
                        model = {**entry, **model}
                named.append(entry)
        for i, entry in enumerate([model, *named]):
            yield entry, i == 0, _profile_key(entry, env), origin


def _detected(saved, profile=None, secrets_seen=None):
    rows: dict[str, dict] = {}
    row: dict
    known = {url: (pid, name, mode) for pid, (name, url, mode) in _BUILTINS.items()}
    for entry, active, key, origin in _profiles(saved, profile, secrets_seen):
        if key and secrets_seen is not None:
            secrets_seen.add(key)
        if not isinstance(entry, dict):
            continue
        url = connector._safe_url(entry.get('base_url') or entry.get('api')).rstrip('/')
        ref = entry.get('key_env') or ''
        alias = str(entry.get('provider', '')).removeprefix('custom:hum-')
        linked = [r for r in saved if r['id'] == alias or ref in _refs(r, url)]
        if not linked and url and not ref:
            linked = [r for r in saved if r['base_url'] == url]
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
            'profile-' + hashlib.sha256(f'{origin}:{url}:{entry.get("api_mode", "")}'.encode()).hexdigest()[:20],
            entry.get('name') or urlsplit(url).hostname, 'chat_completions'))
        mode = entry.get('api_mode') or entry.get('transport') or default
        if mode not in _MODES:
            continue
        if key and key in url:
            continue
        if not isinstance(name, str) or (key and key in name):
            name = urlsplit(url).hostname
        # Локальный сервер без ключа один на все профили: секретов у него нет,
        # поэтому не показываем отдельную карточку для каждого профиля.
        local = bool(url) and not key and connector.is_local_url(url)
        if local:
            pid = 'local-' + hashlib.sha256(f'{url}:{mode}'.encode()).hexdigest()[:20]
        matches = [r for r in rows.values() if r['base_url'] == url and r['api_mode'] == mode
                   and (r['origin'] == origin or pid in _BUILTINS or local)
                   and (pid in _BUILTINS or local or not key or not r.get('api_key') or key == r['api_key'])]
        if matches:
            row = matches[0]
        else:
            if pid in rows or any(r['id'] == pid for r in saved):
                identity = f'{origin}:{entry.get("name")}:{mode}:{url}'
                pid = 'profile-' + hashlib.sha256(identity.encode()).hexdigest()[:20]
            row = rows[pid] = dict(id=pid, name=name, source='profiles', models=[],
                                   base_url=url, api_mode=mode, api_key='', in_use=False, origin=origin)
        row['in_use'] |= active
        if key:
            row['api_key'] = key
            token = entry.get('api_key') or ''
            match = re.fullmatch(r'\$\{(?:env:)?([A-Za-z_]\w*)\}', token.strip())
            row['key_env'] = match[1] if match else ref or entry.get('api_key_env') or connector.route_ref(pid, url)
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
            if not all(isinstance(row.get(k), str) for k in ('id', 'name', 'source', 'base_url', 'api_mode')):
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
    key = row.get('api_key')
    keys = keys or ([key] if key else [])
    public = {k: row[k] for k in ('id', 'name', 'source', 'base_url', 'api_mode')}
    for field in ('base_url', 'name'):
        if any(secret in public[field] for secret in keys):
            public[field] = ''
    local = connector.is_local_url(row['base_url'])
    return dict(public, models=[m for m in row['models'] if not any(secret in m for secret in keys)],
                enabled=row.get('enabled', True), editable=row['source'] != 'profiles',
                in_use=row.get('in_use', False), has_key=bool(key or row.get('has_key') or local),
                local=local)


def _rows(secrets_seen=None):
    saved = _saved()
    return [*_detected(saved, secrets_seen=secrets_seen), *saved]


def list_public() -> list[dict]:
    keys = set()
    rows = _rows(keys)
    keys.update(r['api_key'] for r in rows if r.get('api_key'))
    return [_public(row, keys) for row in rows]


def route_index():
    """Связь профиля с конкретным подключением даже при одинаковых URL."""
    index = {}
    for row in _rows():
        url, pid = row['base_url'], row['id']
        for ref in _refs(row):
            index[url, ref] = pid
        for ref in row.get('_refs', []):
            index[ref] = pid
        if row.get('in_use'):
            index.setdefault((url, ''), pid)
    return index


def _env(home):
    return dotenv_values(home / '.env', interpolate=False)


def _refs(row, url=None):
    url = url or row['base_url']
    yield connector.route_ref(row['id'], url)
    for model in row['models']:
        yield connector.route_ref(row['id'], url + '#' + model)


def _credential(row, home, model=''):
    env = _env(home)
    url = row['base_url']
    ref = connector.route_ref(row['id'], url)
    if model:
        specific = connector.route_ref(row['id'], url + '#' + model)
        if specific in env:
            ref = specific
    if ref not in env:
        # Совместимость: имена переменных до 1.2.1 не содержали имя провайдера.
        legacy = connector.legacy_route_ref(row['id'], url)
        if legacy in env:
            ref = legacy
    return ref, _profile_key(dict(key_env=ref), env)


def _route_meta(provider_id):
    """Реквизиты провайдера без ключа: сохранённое подключение, встроенный или из профилей."""
    rows = _saved()
    row = next((r for r in rows if r['id'] == provider_id), None)
    if row is not None:
        return row
    if provider_id in _BUILTINS:
        name, url, mode = _BUILTINS[provider_id]
        return dict(id=provider_id, name=name, base_url=url, api_mode=mode, models=[])
    for detected in _detected(rows, None):
        if detected['id'] == provider_id:
            return detected
    return None


def get_route(provider_id, profile='default', model='') -> dict:
    home = profile_store.home(profile)
    rows = _saved()
    row = next((r for r in rows if r['id'] == provider_id), None)
    if row is None:
        for detected in _detected(rows, profile):
            if detected['id'] == provider_id and detected['api_key']:
                return {k: detected[k] for k in ('base_url', 'api_mode', 'api_key', 'key_env')}
    if row and row.get('enabled', True):
        ref, key = _credential(row, home, model)
        if key:
            return dict(base_url=row['base_url'], api_mode=row['api_mode'], api_key=key, key_env=ref)
    # Ключ профиля в .env без записи в config.yaml (например, профиль ещё не подключался
    # или ключ задан в настройках агента до первого переключения).
    meta = row or _route_meta(provider_id)
    if meta and meta.get('enabled', True):
        ref, key = _credential(meta, home, model)
        if key:
            return dict(base_url=meta['base_url'], api_mode=meta['api_mode'], api_key=key, key_env=ref)
        if connector.is_local_url(meta['base_url']):
            # Локальный сервер (Ollama, LM Studio) обычно без ключа: key_env не задаём,
            # Hermes сам подставит no-key-required.
            return dict(base_url=meta['base_url'], api_mode=meta['api_mode'], api_key='', key_env='')
    raise ValueError('Провайдер отключён, не найден или не задан ключ API.')


def profile_has_key(profile, provider_id) -> bool:
    """Есть ли у профиля ключ провайдера (в его .env или в config.yaml)."""
    try:
        home = profile_store.home(profile)
    except (ValueError, OSError):
        return False
    rows = _saved()
    row = next((r for r in rows if r['id'] == provider_id), None)
    if row and row.get('enabled', True) and _credential(row, home)[1]:
        return True
    for detected in _detected(rows, profile):
        if detected['id'] == provider_id and detected['api_key']:
            return True
    meta = row or _route_meta(provider_id)
    return bool(meta and meta.get('enabled', True) and (
        _credential(meta, home)[1] or connector.is_local_url(meta['base_url'])))


def set_profile_key(profile, provider_id, api_key) -> dict:
    """Записать ключ провайдера в .env выбранного профиля под каноническим именем."""
    meta = _route_meta(provider_id)
    if meta is None or not meta.get('enabled', True):
        raise ValueError('Провайдер не найден или отключён.')
    key = _field(api_key, 8192)
    if not key.isascii() or ' ' in key or key.startswith('${') or key in meta['base_url']:
        raise ValueError('Проверьте ключ API.')
    home = profile_store.home(profile)
    ref = connector.route_ref(provider_id, str(meta['base_url']))
    with _LOCK:
        try:
            profile_store.update_env(home, {ref: key})
        except OSError:
            raise ValueError('Не удалось сохранить ключ провайдера.') from None
    return dict(key_env=ref)


def _field(value, limit=512):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError('Проверьте заполнение полей провайдера.')
    return value.strip()


def _route(body):
    if not isinstance(body, dict) or body.get('api_mode') not in _MODES:
        raise ValueError('Укажите поддерживаемый режим API.')
    url = _field(body.get('base_url'), 2048).rstrip('/')
    raw = body.get('api_key')
    key = '' if raw in (None, '') else _field(raw, 8192)
    if key:
        if not key.isascii() or ' ' in key or key.startswith('${'):
            raise ValueError('Проверьте ключ API.')
    elif not connector.is_local_url(url):
        raise ValueError('Укажите ключ API. Без ключа допускается только локальный адрес.')
    return dict(base_url=url, api_key=key, api_mode=body['api_mode'])


def _external(ip):
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast and not addr.is_reserved


def _endpoint(url, local=False):
    try:
        parts = urlsplit(url)
        host = parts.hostname or ''
        port = parts.port
        if (not host or parts.username is not None or port == 0
                or any(c in url for c in '? #\\') or '%' in host or not url.isascii()):
            raise ValueError
        if local:
            # Локальная сеть: http допустим, адрес не выходит за пределы машины/LAN.
            if parts.scheme not in ('http', 'https') or not connector.is_local_url(url):
                raise ValueError
            return parts, None
        if parts.scheme != 'https' or host.rstrip('.').endswith(('.localhost', '.local', '.internal')):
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


def _proxy_tls(host):
    # В туннеле CONNECT httpcore подставляет IP вместо имени из расширения SNI.
    # Контекст относится только к целевому серверу, проверка сертификата обязательна.
    class ProviderTLS(ssl.SSLContext):
        def wrap_socket(self, *args, **kwargs):
            kwargs['server_hostname'] = host
            return super().wrap_socket(*args, **kwargs)

        def wrap_bio(self, *args, **kwargs):
            kwargs['server_hostname'] = host
            return super().wrap_bio(*args, **kwargs)

    context = ProviderTLS(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    return context


def _request(route, suffix, payload=None, profile='default', timeout=None):
    url = route['base_url']
    local = connector.is_local_url(url)
    parts, ip = _endpoint(url, local)
    headers = {'Accept': 'application/json', 'Accept-Encoding': 'identity'}
    if route.get('api_key'):
        headers['Authorization'] = 'Bearer ' + route['api_key']
    if ip:
        headers['Host'] = parts.netloc
    proxy = agent_proxy.proxy_url(profile)
    raw = bytearray()
    if timeout is None:
        timeout = httpx.Timeout(180.0, connect=3.0) if local else 45
    try:
        target = httpx.URL(url + suffix)
        if ip:
            target = target.copy_with(host=ip)
        with httpx.Client(proxy=proxy, trust_env=False, follow_redirects=False, timeout=timeout,
                          verify=_proxy_tls(parts.hostname) if proxy and ip else True) as client:
            with client.stream('POST' if payload else 'GET', target, headers=headers, json=payload,
                               extensions={'sni_hostname': parts.hostname} if ip else None) as response:
                status = response.status_code
                if 200 <= status < 300:
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 4194304:
                            break
    except (OSError, httpx.HTTPError, httpx.InvalidURL, ValueError, ImportError):
        raise ValueError('Не удалось связаться с провайдером.') from None
    if not 200 <= status < 300:
        raise ValueError(f'Провайдер отклонил запрос (HTTP {status}).')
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
    home = profile_store.home(body.get('profile', ''))
    if not isinstance(body.get('model_only', False), bool):
        raise ValueError('Проверьте область действия ключа.')
    previous = ''
    pid = body.get('edit_id')
    old = None
    if pid not in (None, ''):
        old = next((r for r in _saved() if r['id'] == pid), None)
        if old is None:
            raise ValueError('Подключение недоступно для редактирования.')
        model = body.get('test_model') or body.get('model', '')
        _, previous = _credential(old, home, _field(model) if model and body.get('model_only') else '')
        body = {**old, 'api_key': previous, **body}
        if isinstance(body.get('api_key'), str) and not body['api_key'].strip():
            body['api_key'] = previous
    route = _route(body)
    if old and old['id'] in _BUILTINS and (route['base_url'], route['api_mode']) != _BUILTINS[old['id']][1:]:
        raise ValueError('Для другого адреса или протокола добавьте отдельное подключение.')
    if old and route['api_key'] and route['base_url'] != old['base_url'] and route['api_key'] == previous:
        raise ValueError('При изменении адреса укажите новый ключ API.')
    if route['api_key'] and route['api_key'] in route['base_url']:
        raise ValueError('Проверьте адрес провайдера.')
    return route, old, previous


def discover(body) -> list[str]:
    route, _, _ = _draft(body)
    data = _request(route, '/models', profile=body['profile']).get('data')
    if isinstance(data, list):
        models = dict.fromkeys(item['id'].strip() for item in data if isinstance(item, dict)
                               and isinstance(item.get('id'), str) and item['id'].strip()
                               and item['id'].isprintable()
                               and (not route['api_key'] or route['api_key'] not in item['id']))
        if models:
            return list(models)
    raise ValueError('Нет доступных моделей. Укажите модель вручную.')


def local_discover(provider_id) -> list[str]:
    """Свежий список моделей локального сервера; пусто, если он недоступен."""
    meta = _route_meta(provider_id)
    if not meta or not connector.is_local_url(meta.get('base_url', '')):
        return []
    try:
        data = _request({'base_url': meta['base_url'], 'api_key': ''}, '/models', timeout=3.0).get('data')
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    return list(dict.fromkeys(
        item['id'].strip() for item in data
        if isinstance(item, dict) and isinstance(item.get('id'), str)
        and item['id'].strip() and item['id'].isprintable()))


def _probe(route, model, profile='default'):
    profile = route.get('profile', profile)
    prompt = 'Ответь одним словом: ОК.'
    if route.get('api_key') and route['api_key'] in model:
        raise ValueError('Проверьте идентификатор модели.')
    if route['api_mode'] == 'chat_completions':
        data = _request(route, '/chat/completions', dict(
            model=model, messages=[dict(role='user', content=prompt)], max_tokens=64, stream=False), profile)
        message = {}
        try:
            message = data['choices'][0]['message']
            text = message['content']
        except (KeyError, IndexError, TypeError):
            text = None
        if not (isinstance(text, str) and text.strip()) and isinstance(message, dict):
            # Reasoning-модели (qwen, deepseek-r1 и др.) при малом лимите отвечают
            # только блоком размышлений. Модель при этом жива — берём этот текст.
            text = message.get('reasoning') or message.get('reasoning_content')
    else:
        data = _request(route, '/responses', dict(
            model=model, input=prompt, max_output_tokens=64, stream=False, store=False), profile)
        text = data.get('output_text')
        if not text and isinstance(data.get('output'), list):
            text = ''.join(part['text'] for item in data['output']
                           if isinstance(item, dict) and isinstance(item.get('content'), list)
                           for part in item['content'] if isinstance(part, dict)
                           and part.get('type') == 'output_text' and isinstance(part.get('text'), str))
    if (not isinstance(text, str) or not text.strip()
            or (route.get('api_key') and route['api_key'] in text)):
        raise ValueError('Модель не вернула корректный текстовый ответ.')
    text = text.strip()
    return dict(ok=True, model=model, prompt=prompt, reply=text[:400], reply_chars=len(text))


def check(pid, model, profile='default') -> dict:
    model = _field(model)
    return _probe(_route(get_route(pid, profile, model)), model, profile)


def _verified(body):
    route, old_row, previous = _draft(body)
    name = _field(body.get('name'), 128)
    model = _field(body.get('test_model') or body.get('model'))
    models = body.get('models', [])
    manual = body.get('manual', False)
    if not isinstance(models, list) or not isinstance(manual, bool):
        raise ValueError('Проверьте список моделей.')
    ids = list(dict.fromkeys(_field(mid) for mid in models))
    if manual and model not in ids:
        ids.append(model)
    keys = [route['api_key']] if route['api_key'] else []
    if old_row:
        keys.append(previous)
    if model not in ids or (keys and any(key and key in s for key in keys for s in [name, route['base_url'], *ids])):
        raise ValueError('Проверьте название провайдера и выбранную модель.')
    _probe(route, model, body['profile'])
    row: dict = dict(base_url=route['base_url'], api_mode=route['api_mode'], name=name,
               models=ids, source='manual' if manual else 'api',
               id=old_row['id'] if old_row else 'custom-' + secrets.token_hex(12),
               enabled=old_row.get('enabled', True) if old_row else True)
    return row, old_row, route['api_key'], model


def test_provider(body) -> None:
    _verified(body)


def _editable_rows():
    rows = _saved()
    if any(row.get('api_key') for row in rows):
        raise ValueError('Сначала перенесите ключи из старого каталога в профили.')
    return rows


def _write(rows):
    _editable_rows()
    fields = ('id', 'name', 'source', 'base_url', 'api_mode', 'models', 'enabled')
    rows = [{k: row[k] for k in fields if k in row} for row in rows]
    path = _path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != 'nt':
        path.parent.chmod(0o700)
    connector._write_private(path, json.dumps(rows, ensure_ascii=False).encode('utf-8'))


def manage(provider_id, action) -> dict:
    if action not in ('enable', 'disable', 'delete'):
        raise ValueError('Неизвестное действие.')
    with _LOCK:
        rows = _editable_rows()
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


def save(body) -> dict:
    _editable_rows()
    row, old, key, model = _verified(body)
    with _LOCK:
        rows = _editable_rows()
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
        home = profile_store.home(body['profile'])
        suffix = '#' + model if body.get('model_only') else ''
        ref = connector.route_ref(row['id'], row['base_url'] + suffix)
        before = _env(home).get(ref)
        try:
            # Локальный сервер без ключа: .env профиля не трогаем.
            if key:
                profile_store.update_env(home, {ref: key})
            try:
                _persist(rows)
            except ValueError:
                if key:
                    profile_store.update_env(home, {ref: before})
                raise
        except OSError:
            raise ValueError('Не удалось сохранить ключ провайдера.') from None
        return next(r for r in list_public() if r['id'] == row['id'])


