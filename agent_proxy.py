"""Прокси моделей для отдельных профилей Hermes."""
from __future__ import annotations

import ipaddress
import re
import io
from pathlib import Path
from urllib.parse import quote

from dotenv import dotenv_values
from ruamel.yaml import YAML

if __package__:
    from . import profile_store
else:
    import profile_store

_KEY = 'HUM_MODEL_PROXY_AUTH'
_DIRECT = {'type': 'direct', 'host': '', 'port': 0}


def _endpoint(data):
    kind = data.get('type')
    if kind == 'direct':
        return _DIRECT.copy()
    if kind not in ('http', 'https', 'socks5'):
        raise ValueError('Неизвестный тип прокси')
    host = data.get('host')
    if not isinstance(host, str) or not host or len(host) > 253 or '%' in host:
        raise ValueError('Некорректный адрес прокси')
    if ':' in host:
        host = str(ipaddress.IPv6Address(host[1:-1] if host.startswith('[') and host.endswith(']') else host))
    elif not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
                 for label in host.split('.')):
        raise ValueError('Некорректный адрес прокси')
    port = data.get('port')
    if isinstance(port, str) and re.fullmatch('[0-9]{1,5}', port):
        port = int(port)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Некорректный порт прокси')
    return dict(type=kind, host=host.lower(), port=port)


def _url(endpoint, auth=''):
    if endpoint['type'] == 'direct':
        return None
    host = endpoint['host']
    if ':' in host:
        host = f'[{host}]'
    return f"{endpoint['type']}://{auth}{host}:{endpoint['port']}"


def _load(profile):
    home = profile_store.home(profile)
    yaml = YAML()
    yaml.preserve_quotes = True
    try:
        config = yaml.load(home / 'config.yaml')
    except Exception:
        raise ValueError('Ошибка чтения config.yaml') from None
    if config is None:
        config = {}
    if not isinstance(config, dict) or not isinstance(config.get('hum_proxy', {}), dict):
        raise ValueError('Некорректный config.yaml')
    endpoint = _endpoint(config.get('hum_proxy', _DIRECT))
    # Привязка к адресу защищает и при ручной правке YAML, и при сбое между записями.
    secret = dotenv_values(home / '.env', interpolate=False).get(_KEY) or ''
    address, _, auth = secret.partition('|')
    if address != _url(endpoint) or not re.fullmatch(r'[\w.%~-]+:[\w.%~-]+@', auth, re.ASCII):
        auth = ''
    return home, yaml, config, endpoint, auth


def read(profile) -> dict:
    with profile_store.lock:
        *_, endpoint, auth = _load(profile)
        return dict(endpoint, has_auth=bool(auth))


def proxy_url(profile) -> str | None:
    with profile_store.lock:
        *_, endpoint, auth = _load(profile)
        return _url(endpoint, auth)


def _draft(body, current, auth):
    endpoint = _endpoint(body)
    if endpoint != current or body.get('clear_auth') or endpoint['type'] == 'direct':
        auth = ''
    user, password = body.get('username', ''), body.get('password', '')
    if endpoint['type'] != 'direct' and not body.get('clear_auth') and (user or password):
        if not all(isinstance(s, str) and s and s.isprintable() for s in (user, password)):
            raise ValueError('Укажите логин и пароль вместе')
        auth = quote(user, safe='') + ':' + quote(password, safe='') + '@'
    return endpoint, auth


def save(body):
    with profile_store.lock:
        home, yaml, config, current, old = _load(body.get('profile'))
        endpoint, auth = _draft(body, current, old)
        config['hum_proxy'] = endpoint
        stream = io.StringIO()
        yaml.dump(config, stream)
        content = stream.getvalue().encode('utf-8')
        secret = f'{_url(endpoint)}|{auth}' if auth else None
        env = home / '.env'
        previous = env.read_bytes() if env.exists() else None
        profile_store.update_env(home, {_KEY: secret})
        try:
            profile_store._update(home / 'config.yaml', lambda _: content)
        except Exception:
            profile_store.restore_env(home, previous)
            raise
        return dict(endpoint, has_auth=bool(auth))


def check(body) -> dict:
    """Проверить черновик без сохранения и без блокировки других профилей на время сети."""
    import httpx
    with profile_store.lock:
        *_, current, old = _load(body.get('profile'))
        url = _url(*_draft(body, current, old))
    try:
        with httpx.Client(proxy=url, trust_env=False, timeout=10) as client:
            response = client.get('https://api64.ipify.org?format=json')
            response.raise_for_status()
            ip = response.json()['ip']
            if not isinstance(ip, str) or '%' in ip:
                raise ValueError
            return {'ip': str(ipaddress.ip_address(ip))}
    except Exception:
        raise ValueError('Не удалось проверить внешний IP') from None



def _model_client(base_url='', *, async_mode=False, verify=True):
    import httpx
    from hermes_constants import get_hermes_home
    from agent.codex_headers import codex_request_compression_hooks, codex_zstd_replay_client_cls

    # Создание клиента происходит в контексте профиля, отправка может идти в другом потоке.
    home = Path(get_hermes_home()).absolute()
    profile = 'default' if home == profile_store.hermes_home().absolute() else home.name
    pools = {}
    limits = httpx.Limits(keepalive_expiry=20)

    def pool():
        with profile_store.lock:
            if profile_store.home(profile) != home:
                raise RuntimeError('Профиль клиента Hermes недоступен')
            url = proxy_url(profile)
            private = bool(url and '@' in url)
            if not private and url in pools:
                return pools[url], False
            transport = httpx.AsyncHTTPTransport if async_mode else httpx.HTTPTransport
            try:
                item = transport(proxy=url, verify=verify, trust_env=False, limits=limits)
            except Exception:
                raise RuntimeError('Не удалось создать транспорт модели') from None
            if not private:
                pools[url] = item
            return item, private

    # У авторизованного прокси транспорт живёт только до закрытия ответа.
    class SyncTransport(httpx.BaseTransport):
        def handle_request(self, request):
            item, private = pool()
            assert isinstance(item, httpx.HTTPTransport)
            if not private:
                return item.handle_request(request)
            try:
                response = item.handle_request(request)
                stream = response.stream
                assert isinstance(stream, httpx.SyncByteStream)

                class Stream(httpx.SyncByteStream):
                    def __iter__(self):
                        yield from stream

                    def close(self):
                        try:
                            stream.close()
                        finally:
                            item.close()

                response.stream = Stream()
                return response
            except BaseException:
                item.close()
                raise

        def close(self):
            for item in pools.values():
                item.close()

    class AsyncTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            item, private = pool()
            assert isinstance(item, httpx.AsyncHTTPTransport)
            if not private:
                return await item.handle_async_request(request)
            try:
                response = await item.handle_async_request(request)
                stream = response.stream
                assert isinstance(stream, httpx.AsyncByteStream)

                class Stream(httpx.AsyncByteStream):
                    async def __aiter__(self):
                        async for chunk in stream:
                            yield chunk

                    async def aclose(self):
                        try:
                            await stream.aclose()
                        finally:
                            await item.aclose()

                response.stream = Stream()
                return response
            except BaseException:
                await item.aclose()
                raise

        async def aclose(self):
            for item in pools.values():
                await item.aclose()

    hooks = codex_request_compression_hooks(base_url, async_mode=async_mode)
    client = httpx.AsyncClient if async_mode else httpx.Client
    if hooks:
        client = codex_zstd_replay_client_cls(async_mode)
    return client(transport=AsyncTransport() if async_mode else SyncTransport(),
                  event_hooks=hooks, trust_env=False,
                  timeout=httpx.Timeout(connect=15, read=None, write=15, pool=10))


def install_runtime():
    """Подключить фабрику Hermes и вернуть обработчик для ctx.on_unload."""
    from agent import anthropic_adapter, process_bootstrap as bootstrap
    from threading import RLock

    # В общем шлюзе одна фабрика, но несколько независимых загрузок плагина.
    lock = vars(bootstrap).setdefault('_hum_proxy_lock', RLock())
    with lock:
        state = getattr(bootstrap, '_hum_proxy_state', None)
        if state is None:
            original_sdk = anthropic_adapter._new_sdk_client

            def routed_sdk(sdk, kwargs, headers, route=None):
                client = _model_client(str(route or kwargs.get('base_url') or ''))
                # Вариант Foundry передаёт обработчик авторизации через httpx.
                existing = kwargs.get('http_client')
                if existing is not None:
                    client.event_hooks = existing.event_hooks
                    client.auth = existing.auth
                return original_sdk(sdk, dict(kwargs, http_client=client), headers, route=route)

            state = (bootstrap.build_keepalive_http_client, _model_client, original_sdk, routed_sdk, set())
            bootstrap._hum_proxy_state = state
            bootstrap.build_keepalive_http_client = _model_client
            anthropic_adapter._new_sdk_client = routed_sdk
        original, installed, previous_sdk, installed_sdk, users = state
        token = object()
        users.add(token)

    def unload():
        with lock:
            if token in users:
                users.remove(token)
                if not users:
                    if bootstrap.build_keepalive_http_client is installed:
                        bootstrap.build_keepalive_http_client = original
                    if anthropic_adapter._new_sdk_client is installed_sdk:
                        anthropic_adapter._new_sdk_client = previous_sdk
                    del bootstrap._hum_proxy_state

    return unload
