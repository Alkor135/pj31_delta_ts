"""Оценивает сторону следующего пика MIX и проверяет прогнозы по раскрытым барам."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from itertools import groupby
import json
import sqlite3
import zlib

from .trade_rates import RATE_PRECISION


def entry_allowed(stamp):
    """Проверяет, попадает ли московское время открытия stamp в будни с 10 до 16 часов."""
    return "10" <= stamp[11:13] < "16" and date.fromisoformat(stamp[:10]).weekday() < 5


def peak_side(bar):
    """Возвращает сторону пика закрытого bar (+1/-1), 0 для равенства или None без пика."""
    buy = round(bar["buy_rate"], RATE_PRECISION)
    sell = round(bar["sell_rate"], RATE_PRECISION)
    if bar["is_complete"] and max(buy, sell) > 50:
        return (buy > sell) - (buy < sell)
    return None


def month_number(day):
    """Возвращает порядковый номер календарного месяца даты day в формате ISO."""
    return int(day[:4]) * 12 + int(day[5:7]) - 1


def month_start(number):
    """Возвращает ISO-дату первого дня месяца с порядковым номером number."""
    year, month = divmod(number, 12)
    return date(year, month + 1, 1).isoformat()


def opening_features(bars):
    """Выдаёт для каждого открытия дня базовые признаки, направление и изменение ширины веера.

    Использует только закрытия до текущего открытия. В начале дня и после равного пика
    базовый ключ отсутствует до первого нового направленного пика.
    """
    closes, ranges, widths = [0.0], [0.0], []
    last_index = last_peak = None
    previous_side = 0
    for i, bar in enumerate(bars):
        base = fan = width = shape = None
        if last_index is not None:
            age = i - last_index - 1
            band = 0 if age == 0 else 1 if age <= 3 else 2 if age <= 9 else 3
            base = last_peak, previous_side, band
        if i >= 34:
            fast, middle, slow = ((closes[i] - closes[i - period]) / period for period in (5, 13, 34))
            fan = 1 if fast > middle > slow else -1 if fast < middle < slow else 0
            span = (ranges[i] - ranges[i - 13]) / 13
            if span > 0:
                width = abs(fast - slow) / span
                if widths[i - 3] is not None:
                    change = width - widths[i - 3]
                    shape = (change > 0.25) - (change < -0.25)
        yield base, fan, shape
        widths.append(width)
        closes.append(closes[-1] + bar["close"])
        ranges.append(ranges[-1] + (bar["high"] - bar["low"]))
        side = peak_side(bar)
        if side is not None:
            last_index, last_peak = (i if side else None), side
        buy, sell = (round(bar[key], RATE_PRECISION) for key in ("buy_rate", "sell_rate"))
        previous_side = (buy > sell) - (buy < sell)


def clock_key(stamp):
    """Возвращает час МСК и признак выходного для частоты пика до конца дня."""
    return stamp[11:13], date.fromisoformat(stamp[:10]).weekday() >= 5


def train_day(bars, counts):
    """Добавляет в counts наблюдения всех часов дня bars, размеченные до его конца."""
    target = None
    for bar, (base, fan, _) in zip(reversed(bars), reversed(list(opening_features(bars)))):
        side = peak_side(bar)
        if side is not None:
            target = side
        if base is None:
            continue
        clock = clock_key(bar["start_time"])
        counts[clock, "opens"] += 1
        if target is not None:
            counts[clock, "events"] += 1
        if target in (-1, 1):
            counts["directed"] += 1
            counts[base, target] += 1
            if fan is not None:
                counts[(*base, fan), target] += 1


def forecast_bars(path, bars):
    """Возвращает копии торговых bars с прогнозами на открытии из дневной SQLite-базы path.

    Месячные частоты учитывают доступные дни предыдущих 12 календарных месяцев.
    База читается одним снимком. Число представленных месяцев передаётся в интерфейс.
    """
    if not bars:
        return []
    first = month_number(bars[0]["start_time"])
    last = month_number(bars[-1]["start_time"])
    history = defaultdict(Counter)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for day, blob in db.execute("SELECT day,bars FROM chart_days WHERE day>=? AND day<? ORDER BY day",
                                    (month_start(first - 12), month_start(last))):
            try:
                past = json.loads(zlib.decompress(blob))
                if past:
                    train_day(past, history[month_number(day)])
            except (ValueError, TypeError, KeyError, zlib.error) as exc:
                raise ValueError(f"Не удалось прочитать обучающие бары за {day}: {exc}") from exc
    result = []
    for month, month_bars in groupby(bars, key=lambda b: month_number(b["start_time"])):
        counts = Counter()
        months = 0
        for prior in range(month - 12, month):
            if prior in history:
                counts.update(history[prior])
                months += 1
        for _, day_bars in groupby(month_bars, key=lambda b: b["start_time"][:10]):
            day_bars = list(day_bars)
            for bar, (base, fan, shape) in zip(day_bars, opening_features(day_bars)):
                buy = event = None
                if base is not None:
                    if counts["directed"]:
                        buy = (counts[base, 1] + 1) / (counts[base, 1] + counts[base, -1] + 2)
                        if fan is not None:
                            key = (*base, fan)
                            buy = (counts[key, 1] + 50 * buy) / (counts[key, 1] + counts[key, -1] + 50)
                    clock = clock_key(bar["start_time"])
                    if counts[clock, "opens"]:
                        event = counts[clock, "events"] / counts[clock, "opens"]
                result.append(dict(bar, forecast=dict(buy=buy, event=event, fan=fan, shape=shape,
                                                      last=base[0] if base else None, months=months)))
    return result


def calibration(closed, current_day, entry_indices=None):
    """Считает пять диапазонов уверенности по закрытым барам closed в окне входа.

    current_day — дата текущего открытия или None по завершении прогона. Прогнозы
    с неизвестным исходом текущего дня остаются в ожидании. entry_indices ограничивает
    выборку индексами открытий от нуля, сохраняя все последующие бары для проверки исхода.
    """
    groups = [Counter() for _ in range(5)]
    for day, iterator in groupby(enumerate(closed), key=lambda pair: pair[1]["start_time"][:10]):
        target = None
        for index, bar in reversed(list(iterator)):
            side = peak_side(bar)
            if side is not None:
                target = side
            buy = bar["forecast"]["buy"]
            if (buy is None or not entry_allowed(bar["start_time"])
                or (entry_indices is not None and index not in entry_indices)):
                continue
            confidence = max(buy, 1 - buy)
            group = groups[min(9, int(confidence * 10)) - 5]
            if target is None:
                group["pending" if day == current_day else "none"] += 1
            elif target == 0:
                group["tie"] += 1
            else:
                group["resolved"] += 1
                group["confidence"] += confidence
                group["hit"] += (buy >= 0.5) == (target == 1)
    return groups
