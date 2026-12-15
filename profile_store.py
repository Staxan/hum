"""Проверка профилей Hermes и запись переменных окружения."""
from __future__ import annotations

import io
import os
import re
import stat
import threading
from pathlib import Path

if __package__:
    from . import portable
else:
    import portable

lock = threading.RLock()


def _valid_profile(name: str) -> bool:
    return isinstance(name, str) and bool(re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', name))


def hermes_home() -> Path:
    """Корень Hermes текущего процесса."""
    # Общий корень нужен и при запуске из именованного профиля.
    env_home = os.environ.get("HERMES_HOME", "").strip()
    if not env_home:
        try:
            from hermes_constants import get_default_hermes_root
        except ImportError:
            return Path.home() / '.hermes'
        return get_default_hermes_root()
    home = Path(env_home).expanduser()
    if home.parent.name == "profiles":
        home = home.parent.parent
    return home


def _check_file(path: Path, optional=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return None
        raise
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError('Недопустимый файл профиля')
    return info


def home(profile: str) -> Path:
    """Вернуть существующий профиль без переходов по ссылкам и точкам соединения."""
    if not _valid_profile(profile):
        raise ValueError('Недопустимое имя профиля')
    root = hermes_home().absolute()
    path = root if profile == 'default' else root / 'profiles' / profile
    try:
        for part in (*reversed(path.parents), path):
            info = part.lstat()
            if (part.name == '..' or not stat.S_ISDIR(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError('Недопустимый каталог профиля')
        _check_file(path / 'config.yaml')
        _check_file(path / '.env', optional=True)
    except OSError:
        raise ValueError('Профиль недоступен') from None
    return path


def _render(before: bytes, values: dict) -> bytes:
    from dotenv.parser import parse_stream

    # Сохраняем многострочные значения, комментарии и окончания чужих строк.
    bindings = list(parse_stream(io.StringIO(before.decode('utf-8-sig'))))
    if any(b.error for b in bindings):
        raise ValueError('Повреждённый .env')
    # Единственное актуальное определение оставляем на месте вместе с комментарием.
    values = {name: value for name, value in values.items()
              if value is None or [b.value for b in bindings if b.key == name] != [value]}
    text = ''.join(b.original.string for b in bindings if b.key not in values)
    for name, value in values.items():
        if value is None:
            continue
        if text and not text.endswith('\n'):
            text += '\n'
        escaped = value.replace('\\', '\\\\').replace("'", "\\'")
        text += f"{name}='{escaped}'\n"
    return text.encode()


def _write(fd: int, data: bytes) -> None:
    os.lseek(fd, 0, os.SEEK_SET)
    rest = memoryview(data)
    while rest:
        n = os.write(fd, rest)
        if n <= 0:
            raise OSError
        rest = rest[n:]
    os.ftruncate(fd, len(data))
    os.fsync(fd)


def _update(path: Path, render) -> None:
    info = _check_file(path, optional=True)
    flags = os.O_RDWR | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    if info is None:
        flags |= os.O_CREAT | os.O_EXCL
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, 'r+b', buffering=0) as stream:
            opened = os.fstat(fd)
            current = _check_file(path)
            if (current is None or not os.path.samestat(opened, current)
                    or (info and not os.path.samestat(info, opened))):
                raise OSError
            portable.protect(path)
            if os.name != 'nt' and stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                raise PermissionError
            before = stream.read()
            after = render(before)
            if before == after:
                return
            try:
                _write(fd, after)
                stream.seek(0)
                if stream.read() != after:
                    raise OSError
            except Exception:
                if info is not None:
                    _write(fd, before)
                raise
    except Exception:
        if info is None:
            path.unlink(missing_ok=True)
        raise


def _env_path(directory: Path) -> Path:
    name = 'default' if directory == hermes_home().absolute() else directory.name
    if directory != home(name):
        raise ValueError('Неизвестный профиль')
    return directory / '.env'


def update_env(home: Path, values: dict) -> None:
    """Изменить переменные профиля. Значение None удаляет все определения."""
    for name, value in values.items():
        if (not isinstance(name, str) or not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', name)
                or value is not None and (not isinstance(value, str) or not value.isprintable()
                                          or '${' in value)):
            raise ValueError('Некорректная переменная окружения')
    with lock:
        path = _env_path(home)
        if not path.exists() and all(v is None for v in values.values()):
            return
        try:
            _update(path, lambda before: _render(before, values))
        except Exception:
            raise OSError('Не удалось записать .env') from None


def restore_env(directory: Path, original: bytes | None) -> None:
    """Откатить изменение .env после сбоя при записи остальных файлов профиля."""
    with lock:
        path = _env_path(directory)
        if original is None:
            path.unlink(missing_ok=True)
        else:
            _update(path, lambda _: original)
