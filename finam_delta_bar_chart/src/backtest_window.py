r"""Показывает дельта-бары, индикаторы и позиции пошагового бэктеста в окне Qt.

По стрелкам меняет бар или открывает позицию, по C закрывает все позиции.
Окно показывает раскрытые данные, показатели последнего завершённого бара и
бара под курсором, треугольники входа и выхода, позиции и PnL. В сводке
показаны общие счётчики позиций и число входов и выходов за дату текущего бара.
Обычный бэктест рисует разницу
объёмов знаковыми столбцами. Бэктесты с Семафором и Хайкен Аши используют
ценовую панель с разделителями дат, кнопкой легенды и закрытием по строкам.
Строка состояния показывает пути сохранения и ошибки обновления журнала.
Команды ниже запускаются из корня проекта.
    .\.venv\Scripts\python.exe finam_delta_bar_chart\chart.py --backtest --date 2026-11-11
    .\.venv\Scripts\python.exe finam_delta_bar_chart\chart.py --backtest --symbol MIX --trades mix.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --symbol RTS --date 2026-11-11
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --resume MIX_semafor.state.json
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --symbol RTS --date 2026-11-11
"""

from collections import Counter
from functools import partial
from math import ceil, floor

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QKeySequence, QPainter, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QGraphicsProxyWidget, QHBoxLayout, QHeaderView, QLabel, QMainWindow,
                             QPushButton, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from . import BUY_COLOR, SELL_COLOR, VOLUME_DIFF_LABEL, WINDOW, format_volume_diff
from .backtest import COLUMNS

TRADE_MARKER_SIZE = 13


class TimeAxis(pg.AxisItem):
    """Подписывает видимые бары московским временем, известным на текущем шаге."""

    def __init__(self, session):
        """Привязывает нижнюю ось к доступной истории session."""
        super().__init__("bottom")
        self.session = session

    def tickStrings(self, values, scale, spacing):
        """Возвращает подписи целых номеров из values при масштабе scale и шаге spacing."""
        labels = []
        for value in values:
            index = round(value)
            bar = self.session.bar_at(index) if abs(index - value) < 0.01 else None
            stamp = bar.get("end_time", bar["start_time"]) if bar else ""
            labels.append(stamp[8:10] + "." + stamp[5:7] + "\n" + stamp[11:19] if stamp else "")
        return labels


class BarReadout(QLabel):
    """Показывает показатели бара в одной строке выделенной ширины."""

    def paintEvent(self, event):
        """Рисует текст при событии event, при нехватке ширины сжимает его только по горизонтали."""
        rect = self.contentsRect()
        width = self.fontMetrics().horizontalAdvance(self.text()) + 2
        if width <= rect.width():
            super().paintEvent(event)
            return
        with QPainter(self) as painter:
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.translate(rect.topLeft())
            painter.scale(rect.width() / width, 1)
            painter.drawText(QRectF(0, 0, width, rect.height()), self.alignment(), self.text())


class ReplayChart(pg.GraphicsLayoutWidget):
    """Рисует раскрытую историю, метки сделок, интенсивности и разницу объёмов."""

    def __init__(self, session, *, show_volume_diff=True, show_day_dividers=False):
        """Создаёт панели session и показания. Флаги включают разницу объёмов и разделители дат."""
        pg.setConfigOptions(background="w", foreground="#263a40")
        super().__init__()
        self.session = session
        self.show_day_dividers = show_day_dividers
        self.day_dividers = {}
        self.time_axis = TimeAxis(session)
        self.price = self.addPlot(row=0, col=0, axisItems={} if show_volume_diff else {"bottom": self.time_axis})
        self.volume = None
        self.plots = (self.price,)
        if show_volume_diff:
            self.volume = self.addPlot(row=1, col=0, axisItems={"bottom": self.time_axis})
            self.plots = (self.price, self.volume)
            self.ci.layout.setRowStretchFactor(0, 3)
            self.ci.layout.setRowStretchFactor(1, 1)
            self.price.hideAxis("bottom")
            self.volume.setLabel("left", "Контракты")
            self.volume.showAxis("right")
            self.volume.getAxis("right").setStyle(showValues=False)
            self.volume.setXLink(self.price)
        self.price.setLabel("right", "Цена")
        self.price.setLabel("left", "Сделок/с")
        self.plots[-1].setLabel("bottom", "Московское время")
        self.time_axis.setHeight(60)
        for plot in self.plots:
            plot.getAxis("left").setWidth(82)
            plot.getAxis("right").setWidth(85)
            plot.setMouseEnabled(x=True, y=False)
            plot.disableAutoRange()
            plot.hideButtons()
            plot.showGrid(x=True, y=True, alpha=0.15)

        self.rates = pg.ViewBox(enableMenu=False)
        self.rates.setMouseEnabled(x=False, y=False)
        self.price.scene().addItem(self.rates)
        self.price.getAxis("left").linkToView(self.rates)
        self.rates.setXLink(self.price)
        self.price.vb.sigResized.connect(self._align_rates)
        self._align_rates()
        self.rate_lines = []
        self.volume_bars = []
        self.bodies = []
        self.wicks = []
        self.legend = self.price.addLegend(offset=(5, 4), brush="#ffffffda")
        if self.volume is not None:
            vol_legend = self.volume.addLegend(offset=(5, 4), brush="#ffffffda")
            self.volume.addItem(pg.InfiniteLine(0, angle=0, pen="#9aa7ac"), ignoreBounds=True)
        for color, name, vol_name in (
            (BUY_COLOR, "Покупки", "Выше среднего"),
            (SELL_COLOR, "Продажи", "Ниже среднего"),
        ):
            curve = pg.PlotDataItem(pen=pg.mkPen(color, width=1.4), symbol="o", symbolSize=3,
                                    symbolBrush=color, symbolPen=None)
            self.rates.addItem(curve)
            self.legend.addItem(curve, name)
            self.rate_lines.append(curve)
            if self.volume is not None:
                item = pg.BarGraphItem(x=[], y0=0, height=[], width=0.86, brush=color, pen=None)
                self.volume.addItem(item)
                vol_legend.addItem(item, f"{vol_name} за {WINDOW} будних сессий")
                self.volume_bars.append(item)
            body = pg.BarGraphItem(x=[], y0=[], y1=[], width=0.65, pen=color, brush=color)
            self.price.addItem(body)
            self.bodies.append(body)
            self.wicks.append(self.price.plot(pen=color, connect="pairs"))
        self.open_mark = self.price.plot(pen=pg.mkPen("#2457aa", width=3))
        self.trade_brushes = {"BUY": pg.mkBrush("#2563eb"), "SELL": pg.mkBrush("#800020")}
        self.trade_markers = pg.ScatterPlotItem(size=TRADE_MARKER_SIZE, pen=pg.mkPen("w", width=1),
                                               hoverable=True, tip=self._trade_tooltip)
        self.trade_markers.setZValue(30)
        self.price.addItem(self.trade_markers, ignoreBounds=True)
        self._setup_overlays()
        self.last_details, self.hover_details = BarReadout(), BarReadout()
        details = QWidget()
        details.setStyleSheet("background: white; color: #263a40; font-size: 9pt;")
        details.setFixedHeight(24)
        row = QHBoxLayout(details)
        row.setContentsMargins(4, 0, 4, 0)
        row.setSpacing(12)
        for label in (self.last_details, self.hover_details):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
            row.addWidget(label, 1)
        proxy = QGraphicsProxyWidget()
        proxy.setWidget(details)
        self.ci.addItem(proxy, row=len(self.plots), col=0)
        self.hover_point = None
        self.scene().sigMouseMoved.connect(self._hover)
        self.price.setXRange(-2, 25, padding=0)
        self.price.vb.sigXRangeChanged.connect(self.draw_visible)
        self.price.vb.sigResized.connect(self.draw_trade_markers)
        self.step()

    def _setup_overlays(self):
        """Создаёт дополнительные индикаторы ценовой панели в специализированном графике."""

    def _draw_overlays(self, first, stop):
        """Возвращает цены дополнительных индикаторов на интервале от first до stop исключительно."""
        return ()

    def _draw_day_dividers(self, first, stop):
        """Рисует границы дат от first до stop включительно, учитывая доступное открытие нового дня."""
        positions = set()
        previous = self.session.bar_at(first - 1)
        for index in range(first, stop + 1):
            bar = self.session.bar_at(index)
            if previous and bar and previous["start_time"][:10] != bar["start_time"][:10]:
                positions.add(index - 0.5)
            previous = bar

        for position in self.day_dividers.keys() - positions:
            self.price.removeItem(self.day_dividers.pop(position))
        for position in positions - self.day_dividers.keys():
            divider = pg.InfiniteLine(pos=position, angle=90, pen=pg.mkPen("#000000", width=3))
            divider.setZValue(25)
            self.price.addItem(divider, ignoreBounds=True)
            self.day_dividers[position] = divider

    def _candle_prices(self, first, bars):
        """Возвращает OHLC для отрисовки завершённых bars, начиная с индекса first."""
        return bars

    def _align_rates(self):
        """Совмещает область независимой шкалы интенсивности с областью ценовых свечей."""
        self.rates.setGeometry(self.price.vb.sceneBoundingRect())
        self.rates.linkedViewChanged(self.price.vb, pg.ViewBox.XAxis)

    def step(self):
        """Обновляет постоянные показания и прокручивает текущий бар в поле зрения, сохраняя масштаб."""
        self.time_axis.picture = None
        self.time_axis.update()
        cursor = self.session.cursor
        latest = self._bar_details(cursor - 1)
        self.last_details.setText(f"Последний {latest}" if latest else "Нет завершённых баров")
        left, right = self.price.viewRange()[0]
        if cursor >= 0 and not left + 0.5 <= cursor <= right - 1:
            width = max(8, right - left)
            right = max(width - 2, cursor + max(2, width * 0.10))
            self.price.setXRange(right - width, right, padding=0)
        self.draw_visible()

    def _hover(self, point):
        """Запоминает положение мыши point в координатах сцены и обновляет показания под ней."""
        self.hover_point = point
        self._update_hover()

    def leaveEvent(self, event):
        """Очищает показания курсора при событии выхода мыши event за пределы графика."""
        super().leaveEvent(event)
        self._hover(None)

    def _update_hover(self):
        """Находит бар под неподвижной или движущейся мышью с учётом текущего масштаба и шага."""
        info = ""
        if self.hover_point is not None:
            for plot in self.plots:
                if plot.vb.sceneBoundingRect().contains(self.hover_point):
                    index = round(plot.vb.mapSceneToView(self.hover_point).x())
                    info = self._bar_details(index)
                    break
        self.hover_details.setText(f"Курсор {info}" if info else "")

    def _bar_details(self, index):
        """Возвращает для номера index от нуля раскрытые показания или пустую строку для скрытого бара."""
        bar = self.session.bar_at(index)
        if not bar:
            return ""
        stamp = bar.get("end_time", bar["start_time"])
        if "." in stamp:
            stamp = stamp.rstrip("0").rstrip(".")
        prefix = f"№{index + 1} · {stamp} МСК"
        if "close" not in bar:
            return f"{prefix} · Открытие {bar['open']}"
        details = (f"{prefix} · Δ {bar['delta']:+}/{bar['threshold']} · "
                   f"Пок. {bar['buy_rate']:.2f} · Прод. {bar['sell_rate']:.2f} сд/с")
        if self.volume is not None:
            details += f" · {VOLUME_DIFF_LABEL} {format_volume_diff(bar['volume_diff'])}"
        return details

    @staticmethod
    def _trade_tooltip(x, y, data):
        """Возвращает готовый текст data для метки в координатах x и y."""
        return data

    def draw_trade_markers(self):
        """Строит видимые метки сделок по позициям текущего шага и группирует совпадения."""
        left, right = self.price.viewRange()[0]
        groups = {}
        for position in self.session.positions:
            for action, number, price in (("entry", position.entry_bar, position.entry_price),
                                          ("exit", position.exit_bar, position.exit_price)):
                if number is None or not left - 0.5 <= number - 1 <= right + 0.5:
                    continue
                counts = groups.setdefault((number - 1, price), Counter())
                counts[action, position.side] += 1

        # Разводим разные виды сделок на одной цене внутри ширины бара.
        spacing = min(0.30, (TRADE_MARKER_SIZE + 2) * (right - left) / max(1, self.price.vb.width()))
        spots = []
        for (bar, price), counts in groups.items():
            middle = (len(counts) - 1) / 2
            for slot, ((action, side), count) in enumerate(sorted(counts.items())):
                entering = action == "entry"
                label = "Вход" if entering else "Выход"
                direction = "Покупка" if side == "BUY" else "Продажа"
                spots.append({
                    "pos": (bar + (slot - middle) * spacing, float(price)),
                    "symbol": "t2" if entering else "t3",
                    "brush": self.trade_brushes[side],
                    "data": f"{direction} · {label} · Бар {bar + 1}\nЦена {price:f} · Сделок {count}",
                })
        self.price.vb.setToolTip("")
        self.trade_markers.setData(spots=spots)

    def draw_visible(self):
        """Обновляет свечи, сделки, шкалы и показания видимого интервала X."""
        left, right = self.price.viewRange()[0]
        first = max(0, floor(left))
        stop = max(first, min(self.session.cursor, ceil(right) + 1))
        x = list(range(first, stop))
        bars = [self.session.bar_at(i) for i in x]
        candles = self._candle_prices(first, bars)
        for rising, body, wick in zip((True, False), self.bodies, self.wicks):
            group = [(i, b) for i, b in zip(x, candles) if (b["close"] >= b["open"]) == rising]
            body.setOpts(x=[i for i, _ in group], y0=[b["open"] for _, b in group],
                         y1=[b["close"] for _, b in group])
            wick.setData(np.repeat([i for i, _ in group], 2),
                         [b[key] for _, b in group for key in ("low", "high")], connect="pairs")
        # Линии интенсивности обрываются на смене московского дня.
        days = [b["end_time"][:10] for b in bars]
        connect = np.zeros(len(x), dtype=bool)
        connect[:-1] = [a == b for a, b in zip(days, days[1:])]
        for line, field in zip(self.rate_lines, ("buy_rate", "sell_rate")):
            line.setData(x, [b[field] for b in bars], connect=connect)
        cursor = self.session.cursor
        current = self.session.bar_at(cursor)
        prices = [b[field] for b in candles for field in ("low", "high")]
        if current and left - 0.5 <= cursor <= right + 0.5:
            price = current["open"]
            self.open_mark.setData([cursor - 0.36, cursor + 0.36], [price, price])
            prices.append(price)
        else:
            self.open_mark.setData([], [])
        if self.show_day_dividers:
            self._draw_day_dividers(first, stop)
        prices.extend(self._draw_overlays(first, stop))
        if prices:
            low, high = min(prices), max(prices)
            pad = max((high - low) * 0.06, abs(high) * 0.0001, 0.000001)
            self.price.setYRange(low - pad, high + pad, padding=0)
        else:
            self.price.setYRange(0, 1, padding=0)
        peak_rate = max((max(b["buy_rate"], b["sell_rate"]) for b in bars), default=0)
        self.rates.setYRange(0, max(1, peak_rate * 1.45), padding=0)
        if self.volume is not None:
            differences = [b["volume_diff"] for b in bars]
            for sign, item in zip((1, -1), self.volume_bars):
                group = [(i, value) for i, value in zip(x, differences) if sign * value > 0]
                item.setOpts(x=[i for i, _ in group], height=[value for _, value in group])
            low = min(0, min(differences, default=0))
            high = max(0, max(differences, default=0))
            pad = max(0.05, (high - low) * 0.15) if high > low else 1
            self.volume.setYRange(low - pad, high + pad, padding=0)
        self.draw_trade_markers()
        self._update_hover()


class BacktestWindow(QMainWindow):
    """Объединяет управление, график и таблицу с открытым и закрытым PnL в пунктах."""

    def __init__(self, session, *, chart_factory=ReplayChart, toggle_legend=False, individual_close=False):
        """Создаёт окно session с графиком chart_factory.

        toggle_legend добавляет кнопку легенды, individual_close — кнопки выхода в строках.
        """
        super().__init__()
        self.session = session
        self.setWindowTitle(f"{session.symbol} · Ручной бэктест")
        self.resize(1280, 830)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        commands = QHBoxLayout()
        layout.addLayout(commands)
        self.buttons = []
        key = Qt.Key
        for title, keys, action in (
            ("← Назад", [key.Key_Left], session.back),
            ("→ Вперёд", [key.Key_Right], session.forward),
            ("↑ Купить", [key.Key_Up], partial(session.open_position, "BUY")),
            ("↓ Продать", [key.Key_Down], partial(session.open_position, "SELL")),
            ("C Закрыть все", [key.Key_C, ord("С")], session.close_all),
        ):
            button = QPushButton(title)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            callback = partial(self.execute, action)
            button.clicked.connect(callback)
            commands.addWidget(button)
            self.buttons.append(button)
            for code in keys:
                shortcut = QShortcut(QKeySequence(code), self)
                shortcut.setAutoRepeat(False)
                shortcut.activated.connect(callback)
        self.chart = chart_factory(session)
        if toggle_legend:
            self.legend_button = QPushButton("Легенда")
            self.legend_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.legend_button.setCheckable(True)
            self.legend_button.setChecked(True)
            self.legend_button.toggled.connect(self.chart.legend.setVisible)
            commands.addWidget(self.legend_button)
        commands.addStretch()
        self.quote = QLabel()
        commands.addWidget(self.quote)
        splitter = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(splitter)
        splitter.addWidget(self.chart)
        ledger = QWidget()
        ledger_layout = QVBoxLayout(ledger)
        self.summary = BarReadout()
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ledger_layout.addWidget(self.summary)
        headers = {
            "position_id": "№", "symbol": "Инструмент", "side": "Позиция",
            "entry_bar": "Бар входа", "entry_time": "Время входа, МСК", "entry_price": "Цена входа",
            "exit_bar": "Бар выхода", "exit_time": "Время выхода, МСК", "exit_price": "Цена выхода",
            "open_pnl": "Открытый PnL, п.", "pnl_points": "Закрытый PnL, п.",
            "entry_volume_diff": f"{VOLUME_DIFF_LABEL} при входе, контр.",
            "entry_buy_rate": "Покупки при входе, сд/с", "entry_sell_rate": "Продажи при входе, сд/с",
            "close_buy_rate": "Покупки при выходе, сд/с", "close_sell_rate": "Продажи при выходе, сд/с",
        }
        self.table_fields = list(COLUMNS)
        if self.chart.volume is None:
            self.table_fields.remove("entry_volume_diff")
        self.first_field_column = int(individual_close)
        open_pnl_index = self.table_fields.index("pnl_points")
        self.table_fields.insert(open_pnl_index, "open_pnl")
        self.open_pnl_column = open_pnl_index + self.first_field_column
        self.table = QTableWidget(0, len(self.table_fields) + self.first_field_column)
        for column, field in enumerate(self.table_fields, self.first_field_column):
            header = QTableWidgetItem(headers.get(field, field))
            header.setToolTip(field if field != "open_pnl" else "Текущий результат открытой позиции в пунктах")
            self.table.setHorizontalHeaderItem(column, header)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        if individual_close:
            self.table.setHorizontalHeaderItem(0, QTableWidgetItem("Действие"))
            self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(0, 86)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        ledger_layout.addWidget(self.table)
        splitter.addWidget(ledger)
        splitter.setSizes([565, 190])
        self.statusBar().showMessage(session.journal_status)
        self.refresh_positions()
        self.refresh_pnl()
        self.refresh_cursor()

    def execute(self, action):
        """Выполняет action и обновляет статус, курсор и оценки после сохранения шага."""
        cursor, positions = self.session.cursor, self.session.positions
        try:
            action()
        except OSError as exc:
            self.statusBar().showMessage(f"Не удалось сохранить действие: {exc}. Повторите действие.")
            return
        self.statusBar().showMessage(self.session.journal_status)
        positions_changed = self.session.positions is not positions
        if positions_changed:
            self.refresh_positions()
        if self.session.cursor != cursor:
            self.chart.step()
        elif positions_changed:
            self.chart.draw_trade_markers()
        self.refresh_pnl()
        self.refresh_cursor()

    def refresh_cursor(self):
        """Показывает доступное открытие, обновляет команды и кнопки закрытия строк."""
        session = self.session
        bar = session.bar_at(session.cursor)
        if bar:
            self.quote.setText(f"Бар {session.cursor + 1}  ·  {bar['start_time']} МСК  ·  Открытие {bar['open']}")
        else:
            self.quote.setText("Конец диапазона" if session.finished else "До первого бара")
        enabled = (session.cursor >= 0, not session.finished, bool(bar), bool(bar),
                   bool(bar) and any(p.exit_bar is None for p in session.positions))
        for button, available in zip(self.buttons, enabled):
            button.setEnabled(available)
        for button in self.position_close_buttons:
            button.setEnabled(bar is not None)

    def refresh_positions(self):
        """Заполняет таблицу из журнала и добавляет кнопки выхода для открытых строк, если включены."""
        positions = self.session.positions
        self.position_close_buttons = []
        self.table.setRowCount(len(positions))
        for row, p in enumerate(positions):
            if self.first_field_column:
                button = self.table.cellWidget(row, 0)
                if p.exit_bar is None:
                    if button is None:
                        button = QPushButton("Закрыть")
                        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                        button.setToolTip("Закрыть эту позицию по текущей цене открытия")
                        button.clicked.connect(partial(self.execute, partial(self.session.close_position, row)))
                        self.table.setCellWidget(row, 0, button)
                    self.position_close_buttons.append(button)
                elif button is not None:
                    self.table.removeCellWidget(row, 0)
            values = p.journal_record(row + 1, self.session.symbol)
            values["side"] = "Покупка (BUY)" if p.side == "BUY" else "Продажа (SELL)"
            if values["pnl_points"] is not None:
                values["pnl_points"] = f"{values['pnl_points']:+f}"
            values["open_pnl"] = None
            for column, field in enumerate(self.table_fields, self.first_field_column):
                value = values[field]
                self.table.setItem(row, column, QTableWidgetItem("—" if value is None else str(value)))
        self.table.scrollToBottom()

    def refresh_pnl(self):
        """Обновляет PnL, общие счётчики позиций, входы и выходы за текущую московскую дату."""
        session = self.session
        price = session.mark_price
        bar = session.bar_at(session.cursor - 1 if session.finished else session.cursor)
        day = bar["start_time"][:10] if bar else None
        opened = 0
        opened_today = closed_today = 0
        entry_days = set()
        for row, position in enumerate(session.positions):
            entry_day = position.entry_time[:10]
            entry_days.add(entry_day)
            opened_today += entry_day == day
            if position.exit_bar is None:
                opened += 1
                item = self.table.item(row, self.open_pnl_column)
                item.setText(f"{position.pnl_at(price):+f}" if price is not None else "—")
            elif position.exit_time[:10] == day:
                closed_today += 1
        self.summary.setText(f"Реализованный PnL: {session.realized_pnl:+f} п.     "
                             f"Нереализованный PnL: {session.unrealized_pnl:+f} п.     "
                             f"Закрыто: {len(session.positions) - opened}     Открыто: {opened}     "
                             f"Общий дневной PnL: {session.daily_pnl:+f} п.     "
                             f"Закрыто в тек. день: {closed_today}     Открыто в тек. день: {opened_today}     "
                             f"Торговых дней с входами: {len(entry_days)}")


def show_backtest(session, *, chart_factory=ReplayChart, toggle_legend=False, individual_close=False,
                  window_class=BacktestWindow):
    """Открывает окно window_class для session с графиком chart_factory и выбранными кнопками."""
    app = pg.mkQApp()
    window = window_class(session, chart_factory=chart_factory, toggle_legend=toggle_legend,
                          individual_close=individual_close)
    window.show()
    app.exec()
