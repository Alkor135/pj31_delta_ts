"""Ведёт ручные входы в торговом окне и исполняет выходы по встречному пику либо в конце дня."""

from dataclasses import replace
from decimal import Decimal

from .backtest_state import SavedBacktest
from .peak_forecast import calibration, entry_allowed, peak_side


class PeakBacktest(SavedBacktest):
    """Дополняет сохраняемый бэктест прогнозом на открытии и внутридневным исполнением."""

    @property
    def forecast(self):
        """Возвращает только известные на текущем открытии признаки и прогноз или None вне диапазона."""
        if 0 <= self.cursor < len(self._bars):
            return self._bars[self.cursor]["forecast"]
        return None

    @property
    def can_enter(self):
        """Проверяет, разрешён ли ручной вход на текущем открытии по московскому времени."""
        bar = self.bar_at(self.cursor)
        return bool(bar and entry_allowed(bar["start_time"]))

    def open_position(self, side):
        """Открывает side по текущему open в торговом окне; вне окна пропускает команду."""
        if self.can_enter:
            super().open_position(side)

    def forward(self):
        """Раскрывает бар и сохраняет шаг с выходами по встречному пику на следующем open.

        При равных скоростях позиции ведутся дальше. В конце дня все оставшиеся позиции
        закрываются по последнему close, в том числе при пике своей стороны.
        """
        if self.finished or self.cursor < 0:
            return super().forward()
        bar = self._bars[self.cursor]
        following = self.cursor + 1
        day_end = (following == len(self._bars)
                   or self._bars[following]["start_time"][:10] != bar["start_time"][:10])
        positions = self.positions
        side_to_close = {1: "SELL", -1: "BUY"}.get(peak_side(bar))
        if day_end or side_to_close is not None:
            execution = bar if day_end else self._bars[following]
            price = Decimal(str(execution["close" if day_end else "open"]))
            stamp = execution["end_time" if day_end else "start_time"]
            number = following if day_end else following + 1
            positions = tuple(
                replace(p, exit_bar=number, exit_price=price, exit_time=stamp, exit_at_close=day_end,
                        close_buy_rate=bar["buy_rate"], close_sell_rate=bar["sell_rate"])
                if p.exit_bar is None and (day_end or p.side == side_to_close) else p
                for p in positions
            )
        self._commit(following, positions)

    def forecast_statistics(self, entered_only=False):
        """Возвращает статистику раскрытых прогнозов, при entered_only только по барам ручных входов."""
        opening = self.bar_at(self.cursor)
        day = opening["start_time"][:10] if opening else None
        entries = {p.entry_bar - 1 for p in self.positions} if entered_only else None
        return calibration(self._bars[:max(0, self.cursor)], day, entries)
