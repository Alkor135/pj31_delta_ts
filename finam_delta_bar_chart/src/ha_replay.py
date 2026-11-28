r"""Рисует свечи Хайкен Аши в пошаговом бэктесте дельта-баров.

Скрытая предыстория задаёт исходное значение для рекурсивного расчёта.
При движении вперёд преобразует завершённые бары, при откате убирает
свечи закрытой части. Метка текущего открытия и сделки используют цены
исходных дельта-баров.
Команда ниже запускается из корня проекта.
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --symbol RTS --date 2026-11-11 --history-start 2026-11-10
"""

from .backtest_window import ReplayChart


def heikin_ashi_bar(bar, previous=None):
    """Возвращает OHLC Хайкен Аши для исходного bar и предыдущей свечи previous.

    Когда previous отсутствует, открытие равно среднему исходных открытия и закрытия.
    """
    close = (bar["open"] + bar["high"] + bar["low"] + bar["close"]) / 4
    opening = bar if previous is None else previous
    open_price = (opening["open"] + opening["close"]) / 2
    return dict(open=open_price, high=max(bar["high"], open_price, close),
                low=min(bar["low"], open_price, close), close=close)


class HAReplayChart(ReplayChart):
    """Отображает завершённые дельта-бары в виде свечей Хайкен Аши."""

    def __init__(self, session, history):
        """Подготавливает график session, прогревая Хайкен Аши по хронологическим барам history."""
        self.seed = None
        for bar in history:
            self.seed = heikin_ashi_bar(bar, self.seed)
        self.candles = []
        super().__init__(session, show_volume_diff=False, show_day_dividers=True)

    def _setup_overlays(self):
        """Добавляет в легенду подпись свечей Хайкен Аши."""
        self.legend.addItem(self.bodies[0], "Хайкен Аши")

    def step(self):
        """Синхронизирует свечи с шагом прогона и обновляет график."""
        count = max(0, self.session.cursor)
        del self.candles[count:]
        previous = self.candles[-1] if self.candles else self.seed
        for index in range(len(self.candles), count):
            previous = heikin_ashi_bar(self.session.bar_at(index), previous)
            self.candles.append(previous)
        super().step()

    def _candle_prices(self, first, bars):
        """Возвращает рассчитанные свечи для видимых завершённых bars с индекса first."""
        return self.candles[first:first + len(bars)]

    def _bar_details(self, index):
        """Дополняет показания раскрытого бара index ценами OHLC Хайкен Аши."""
        details = super()._bar_details(index)
        if 0 <= index < len(self.candles):
            candle = self.candles[index]
            details += (f" · Хайкен Аши O {candle['open']:.10g} H {candle['high']:.10g}"
                        f" L {candle['low']:.10g} C {candle['close']:.10g}")
        return details
