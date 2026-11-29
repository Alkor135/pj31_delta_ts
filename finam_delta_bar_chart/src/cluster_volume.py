r"""Рассчитывает и кэширует максимальный объём по цене каждого дельта-бара.

Суммирует объём сделок по ценам между начальной и конечной строками бара.
Цена максимального объёма и число контрактов сохраняются по дням в
chart.sqlite3. Запись зависит от содержимого ZIP и границ баров.
Подходящие записи из прежнего clusters.sqlite3 копируются при запросе дня.
Команда ниже запускает график из корня проекта.
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_claster_max_volume --symbol RTS --date 2026-11-11
"""

from collections import defaultdict
from contextlib import closing
from datetime import date
from hashlib import sha256
from itertools import groupby
import json
import sqlite3

from .day_cache import chart_db_path, csv_identity
from .delta_core import read_day
from .finam_archives import archive_folder

CACHE_VERSION = "price-volume-v1"
CLUSTER_COLOUR = "#0000ff"
CLUSTER_LABEL = "Цена максимального объёма"


def cluster_details(clusters, index):
    """Возвращает подпись с ценой и объёмом из clusters для номера бара index с нуля."""
    price, volume = clusters[index]
    return f"Макс. кластер · цена {price:.12g} · {volume} контр."


def calculate_clusters(ticks, bars):
    """Возвращает пары (цена, объём) для bars по исходным сделкам дня ticks.

    Границы бара заданы номерами строк с единицы и включаются в расчёт.
    При одинаковом объёме на нескольких ценах выбирается меньшая цена.
    """
    result = []
    for bar in bars:
        first, last = bar["start_row"], bar["end_row"]
        if not 1 <= first <= last <= len(ticks.prices):
            raise ValueError(f"{ticks.day} — границы бара не совпадают с архивом сделок")
        volumes = defaultdict(int)
        for i in range(first - 1, last):
            volumes[ticks.prices[i]] += ticks.volumes[i]
        if sum(volumes.values()) != bar["volume"]:
            raise ValueError(f"{ticks.day} — объём бара изменился. Повторите запуск.")
        result.append(max(volumes.items(), key=lambda cluster: (cluster[1], -cluster[0])))
    return result


def cached_clusters(db, day, signature, count):
    """Возвращает из db число count кластеров дня day с нужной подписью или None."""
    row = db.execute("SELECT levels FROM cluster_days WHERE day=? AND signature=?",
                     (day.isoformat(), signature)).fetchone()
    if row is None:
        return None
    try:
        levels = [(price, volume) for price, volume in json.loads(row[0])]
    except (ValueError, TypeError):
        return None
    return levels if len(levels) == count else None


def read_legacy_clusters(path, day, signature, count):
    """Читает count кластеров дня day с подписью signature из прежней базы по пути path.

    Открывает базу только для чтения. Если подходящая запись недоступна, возвращает None.
    """
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            return cached_clusters(db, day, signature, count)
    except sqlite3.Error:
        return None


def load_clusters(input_root, symbol, bars, *, progress=None):
    """Возвращает кластеры в порядке bars для инструмента symbol под input_root.

    Сохраняет кластеры по дням в chart.sqlite3. Для пропущенной записи сначала
    проверяет прежний кэш, затем при необходимости рассчитывает кластеры из ZIP.
    Подпись записи учитывает содержимое ZIP и границы баров.
    progress при задании получает этап, счётчики дней, дату и название операции.
    """
    days = [(date.fromisoformat(day), list(group)) for day, group in
            groupby(bars, key=lambda bar: bar["end_time"][:10])]
    if not days:
        return []

    source = archive_folder(input_root, symbol)
    path = chart_db_path(input_root, symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path = path.with_name("clusters.sqlite3")
    result = []
    hits = 0
    with closing(sqlite3.connect(path, timeout=30)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS cluster_days (
            day TEXT PRIMARY KEY, signature TEXT NOT NULL, levels TEXT NOT NULL
        )""")
        for done, (day, day_bars) in enumerate(days):
            archive = source / f"{day:%Y%m%d}.zip"
            identity = csv_identity(archive)
            ranges = [(bar["start_row"], bar["end_row"]) for bar in day_bars]
            key = json.dumps((CACHE_VERSION, identity, ranges), separators=(",", ":"))
            signature = sha256(key.encode()).hexdigest()
            levels = cached_clusters(db, day, signature, len(day_bars))
            needs_save = levels is None
            if needs_save:
                levels = read_legacy_clusters(legacy_path, day, signature, len(day_bars))
            if progress is not None:
                action = "из кэша" if levels is not None else "расчёт"
                progress("Кластеры", done, len(days), day, action)
            if levels is None:
                ticks = read_day(archive, day)
                if csv_identity(archive) != identity:
                    raise ValueError(f"Архив изменился во время расчёта — {archive}. Повторите запуск.")
                levels = calculate_clusters(ticks, day_bars)
            else:
                hits += 1
            if needs_save:
                with db:
                    db.execute("""INSERT INTO cluster_days(day, signature, levels) VALUES(?,?,?)
                        ON CONFLICT(day) DO UPDATE SET signature=excluded.signature, levels=excluded.levels""",
                               (day.isoformat(), signature, json.dumps(levels, separators=(",", ":"))))
            result.extend(levels)
    if progress is not None:
        progress("Кластеры", len(days), len(days), days[-1][0], f"готово, из кэша {hits}")
    return result
