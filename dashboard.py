"""Данные обзора и каталог без тарифной информации."""
from contextlib import closing
from pathlib import Path
import sqlite3
import time


def usage(home, days):
    """Считаем сессии за период по дате начала, без создания базы."""
    path = Path(home) / 'state.db'
    empty = dict(tokens=None, requests=None, cost=None)
    if not path.is_file():
        return empty
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=0.3)) as db:
            columns = {row[1] for row in db.execute('PRAGMA table_info(sessions)')}
            def total(name):
                if name not in columns:
                    return 'NULL'
                return f'CASE WHEN COUNT({name})=COUNT(*) THEN SUM({name}) END'
            query = f"""SELECT {total('input_tokens')} + {total('output_tokens')},
                {total('api_call_count')}, {total('actual_cost_usd')}
                FROM sessions WHERE started_at >= ?"""
            values = db.execute(query, (time.time() - days * 86400,)).fetchone()
            return dict(zip(empty, values))
    except sqlite3.Error:
        return {**empty, 'stats_error': 'Не удалось прочитать статистику сессий'}


def catalog_for(provider):
    """Сохраняем неизвестные цены и доступность как неопределённые."""
    return {'models': [dict(id=model, vendor=provider['name'], type='text', chat=True,
                            online=None, is_free=False, input_price=None, output_price=None,
                            context_window=None, supported_parameters=[], tags=[])
                       for model in provider['models']], 'sources': {'source': provider.get('source')}}
