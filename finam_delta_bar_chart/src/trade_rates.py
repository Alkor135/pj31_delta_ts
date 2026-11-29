"""Рассчитывает интенсивность покупок и продаж по тикам дельта-бара."""

from .delta_core import NS_SECOND

RATE_PRECISION = 2


def trade_rates(ticks, first, last):
    """Возвращает пару интенсивностей покупок и продаж для тиков от first до last.

    Индексы считаются с нуля, обе границы включены. Результат без округления
    позволяет проверять подписи свечей в прежних сохранениях бэктеста.
    """
    values = ticks.path.values
    previous = values[first - 1] if first else 0
    buys = sells = 0
    for index in range(first, last + 1):
        value = values[index]
        buys += value > previous
        sells += value < previous
        previous = value
    # Доли секунды в архивах могут кодировать только порядок сделок.
    seconds = max(1, ticks.times[last] // NS_SECOND - ticks.times[first] // NS_SECOND)
    return buys / seconds, sells / seconds
