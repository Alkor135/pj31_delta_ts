r"""Рисует семафоры и острова SMA в ручном бэктесте раскрываемых дельта-баров.

При перемещении курсора рассчитывает индикаторы по скрытой предыстории
и завершённым свечам прогона. На ценовой панели показывает раскрытые метки,
острова и интенсивности. Крупные солнышки обведены синим кольцом.
График с кластерами дополнительно показывает цены и объёмы раскрытых баров.
Границы московских дат рисует общее окно бэктеста.
Команды ниже запускаются из корня проекта.
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --symbol RTS --date 2026-11-11
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_max_vol_backtest --symbol RTS --date 2026-11-11
"""

from itertools import chain

import numpy as np
import pyqtgraph as pg

from .backtest_window import ReplayChart
from .cluster_volume import CLUSTER_COLOUR, CLUSTER_LABEL, cluster_details
from .semafor import DEFAULT_MA_FAST, DEFAULT_MA_SLOW, calculate_semafor
from .semafor_style import (
    FXI_CENTER_COLOUR, ISLAND_COLOURS, LEVEL_STYLES, MARKER_SIDES, RING_COLOUR,
    SMA_COLOURS, marker_style, semafor_details, sun_symbol,
)


class SemaforReplayChart(ReplayChart):
    """Добавляет к ценовой панели бэктеста семафоры и острова SMA."""

    def __init__(self, session, history, *, settings, preset, offset):
        """Задаёт прогон session, предысторию history, настройки settings, пресет и отступ меток."""
        self.history = tuple(history)
        self.settings = settings
        self.preset = preset
        self.offset = offset
        self.completed_count = None
        super().__init__(session, show_volume_diff=False, show_day_dividers=True)

    def _setup_overlays(self):
        """Создаёт слои SMA, метки и легенду."""
        self.sma_lines = {}
        self.islands = {}
        for direction, colour in ISLAND_COLOURS:
            fill = pg.BarGraphItem(x=[], y0=[], y1=[], width=1, pen=None, brush=pg.mkBrush(colour))
            fill.setZValue(-10)
            self.price.addItem(fill)
            self.islands[direction] = fill
        for name, colour in SMA_COLOURS:
            self.sma_lines[name] = self.price.plot(pen=pg.mkPen(colour, width=1), connect="finite")
        fast = self.settings.get("ma_fast", DEFAULT_MA_FAST)
        slow = self.settings.get("ma_slow", DEFAULT_MA_SLOW)
        self.legend.addItem(self.sma_lines["ma_fast"], f"Острова · SMA {fast}/{slow}")

        self.markers = []
        sun = sun_symbol()
        for level, (depth, (size, label)) in enumerate(zip(self.settings["depths"], LEVEL_STYLES), 1):
            if not depth:
                continue
            for side, _, colour, sign in MARKER_SIDES:
                shape, colour = marker_style(level, self.preset, colour, sun)
                mark = pg.ScatterPlotItem(symbol=shape, size=size, pen=pg.mkPen(colour, width=0.9),
                                          brush=pg.mkBrush(colour))
                mark.setZValue(19 + level)
                self.price.addItem(mark)
                if side == "low":
                    self.legend.addItem(mark, f"СФ {depth} · {label}")
                ring = center = None
                if level == 3:
                    ring = pg.ScatterPlotItem(symbol="o", size=size + 8, pen=pg.mkPen(RING_COLOUR, width=2),
                                              brush=None)
                    ring.setZValue(23)
                    self.price.addItem(ring, ignoreBounds=True)
                    if self.preset == "fxi":
                        center = pg.ScatterPlotItem(symbol="o", size=6, pen=None,
                                                    brush=pg.mkBrush(FXI_CENTER_COLOUR))
                        center.setZValue(24)
                        self.price.addItem(center, ignoreBounds=True)
                self.markers.append((f"sf{level}_{side}", sign, mark, ring, center))

    def step(self):
        """Обновляет индикаторы по завершённым свечам и вызывает обычное обновление графика."""
        count = max(0, self.session.cursor)
        if count != self.completed_count:
            visible = (self.session.bar_at(index) for index in range(count))
            points = calculate_semafor(chain(self.history, visible), **self.settings)
            self.points = points.iloc[len(self.history):].reset_index(drop=True)
            self.completed_count = count
        super().step()

    def _draw_overlays(self, first, stop):
        """Обновляет индикаторы в интервале first–stop. Возвращает цены для масштаба."""
        points = self.points.iloc[first:stop]
        x = np.arange(first, first + len(points))
        bounds = []
        for name, line in self.sma_lines.items():
            values = points[name].to_numpy()
            line.setData(x, values, connect="finite")
            bounds.extend(values[np.isfinite(values)])
        fast, slow = points.ma_fast.to_numpy(), points.ma_slow.to_numpy()
        directions = points.island_direction.to_numpy()
        for direction, island in self.islands.items():
            mask = directions == direction
            island.setOpts(x=x[mask], y0=slow[mask], y1=fast[mask])
        for field, sign, mark, ring, center in self.markers:
            values = points[field].to_numpy()
            mask = np.isfinite(values)
            positions = values[mask] + sign * self.offset
            mark.setData(x[mask], positions)
            if ring is not None:
                ring.setData(x[mask], positions)
            if center is not None:
                center.setData(x[mask], positions)
            bounds.extend(positions)
        return bounds

    def _bar_details(self, index):
        """Добавляет к показаниям завершённого бара index доступные значения SMA и семафоров."""
        details = super()._bar_details(index)
        if 0 <= index < self.completed_count:
            indicators = semafor_details(self.points, index, self.settings["depths"])
            if indicators:
                details += f" · {indicators}"
        return details


class SemaforMaxVolumeReplayChart(SemaforReplayChart):
    """Дополняет Семафор и SMA отметками цены максимального объёма раскрытых баров."""

    def __init__(self, session, history, *, settings, preset, offset, clusters):
        """Создаёт график session с предысторией history и настройками Семафора.

        clusters содержит пары (цена, объём) в порядке торговых баров session.
        settings задаёт расчёт Семафора и SMA, preset и offset задают вид и отступ меток.
        """
        self.clusters = clusters
        super().__init__(session, history, settings=settings, preset=preset, offset=offset)

    def _setup_overlays(self):
        """Создаёт индикаторы Семафора и SMA и добавляет точки кластеров в легенду."""
        super()._setup_overlays()
        self.cluster_markers = pg.ScatterPlotItem(symbol="o", size=7, pen=None, brush=pg.mkBrush(CLUSTER_COLOUR))
        self.cluster_markers.setZValue(18)
        self.price.addItem(self.cluster_markers, ignoreBounds=True)
        self.legend.addItem(self.cluster_markers, CLUSTER_LABEL)

    def _draw_overlays(self, first, stop):
        """Рисует индикаторы раскрытых баров [first, stop) и возвращает границы масштаба."""
        bounds = super()._draw_overlays(first, stop)
        prices = [price for price, _ in self.clusters[first:stop]]
        self.cluster_markers.setData(np.arange(first, stop), prices)
        return bounds

    def _bar_details(self, index):
        """Добавляет цену и объём кластера в показания раскрытого бара index."""
        details = super()._bar_details(index)
        if 0 <= index < self.completed_count:
            details += f" · {cluster_details(self.clusters, index)}"
        return details
