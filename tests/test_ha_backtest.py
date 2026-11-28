r"""Проверяет расчёт и раскрытие свечей Хайкен Аши в ручном бэктесте.

Использует окно Qt без экрана, временные архивы Finam и журналы. Сверяет
формулы, скрытую предысторию, цены сделок, откат и продолжение из JSON.
Команда ниже запускается из корня проекта.
    .\.venv\Scripts\python.exe -m unittest tests.test_ha_backtest -v
"""

import csv
from datetime import date, timedelta
from decimal import Decimal
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from finam_delta_bar_chart.src.backtest import Backtest
from tests.test_finam_delta_chart import write_session
from tests.test_manual_backtest import sample_bars


class HABacktestTests(unittest.TestCase):
    """Проверяет свечи и торговые команды варианта с Хайкен Аши."""

    def setUp(self):
        """Подготавливает временный каталог и приложение Qt без экрана."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import pyqtgraph as pg

        self.app = pg.mkQApp()
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_candle_prices_and_rewind(self):
        """Сверяет OHLC со скрытым прогревом, доступность свечей и реальные цены выхода."""
        module = "finam_delta_bar_chart.src.ha_replay"
        self.assertIsNotNone(importlib.util.find_spec(module), "Модуль графика Хайкен Аши ещё не создан")
        from finam_delta_bar_chart.src.backtest_window import BacktestWindow
        from finam_delta_bar_chart.src.ha_replay import HAReplayChart, heikin_ashi_bar

        templates = sample_bars()
        history = [dict(templates[0], open=80, high=100, low=70, close=90)]
        bars = [
            dict(templates[0], open=100, high=110, low=95, close=105),
            dict(templates[2], open=90, high=91, low=85, close=86),
        ]
        self.assertEqual(heikin_ashi_bar(history[0]), dict(open=85, high=100, low=70, close=85))
        session = Backtest(bars, "RTS", self.folder / "positions.csv")
        window = BacktestWindow(session, chart_factory=lambda active: HAReplayChart(active, history),
                                toggle_legend=True, individual_close=True)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        chart = window.chart
        self.assertIsNone(chart.volume)
        self.assertEqual(chart.bodies[0].opts["x"], [])
        self.assertIn("Открытие 100", chart._bar_details(0))
        self.assertNotIn("Хайкен Аши", chart._bar_details(0))
        window.buttons[2].click()
        window.buttons[1].click()

        self.assertEqual(chart.bodies[0].opts["x"], [0])
        self.assertEqual(chart.bodies[0].opts["y0"], [85])
        self.assertEqual(chart.bodies[0].opts["y1"], [102.5])
        self.assertEqual(chart.wicks[0].getData()[1].tolist(), [85, 110])
        self.assertIn("Хайкен Аши O 85 H 110 L 85 C 102.5", chart.last_details.text())
        self.assertNotIn("Хайкен Аши", chart._bar_details(1))
        self.assertEqual(set(chart.day_dividers), {0.5})
        window.table.cellWidget(0, 0).click()
        self.assertEqual(session.realized_pnl, Decimal("-10"))
        with session.path.open(encoding="utf-8-sig", newline="") as stream:
            position = next(csv.DictReader(stream))
        self.assertEqual((position["entry_price"], position["exit_price"]), ("100", "90"))
        window.legend_button.click()
        self.assertFalse(chart.legend.isVisible())
        window.buttons[1].click()
        self.assertEqual(chart.bodies[1].opts["y0"], [93.75])
        self.assertEqual(chart.bodies[1].opts["y1"], [88])
        self.assertEqual(chart.wicks[1].getData()[1].tolist(), [85, 93.75])
        window.buttons[0].click()
        self.assertEqual(chart.bodies[1].opts["x"], [])
        window.buttons[0].click()
        self.assertEqual(chart.bodies[0].opts["x"], [])
        self.assertEqual(chart.day_dividers, {})

    def test_cli_restores_saved_ha_run(self):
        """Запускает CLI на временных ZIP и продолжает тот же шаг после появления нового архива."""
        module = "finam_delta_bar_chart.chart_HA_backtest"
        self.assertIsNotNone(importlib.util.find_spec(module), "Скрипт бэктеста Хайкен Аши ещё не создан")
        from PyQt6.QtCore import QTimer

        from finam_delta_bar_chart.chart_HA_backtest import main
        from finam_delta_bar_chart.src.backtest_window import BacktestWindow

        day, earlier = date(2026, 11, 9), date(2026, 11, 6)
        archives = self.folder / "data_finam_RTS_tick_zip"
        archives.mkdir()
        for offset in range(1, 33):
            past = earlier - timedelta(days=offset)
            if past.weekday() < 5:
                write_session(archives, past, [("10:00:00", 100, 4), ("10:06:00", 101, 4)])
        write_session(archives, earlier, [("10:00:00", 80, 1), ("10:00:01", 90, 20)])
        write_session(archives, day, [("10:00:00", 100, 1), ("10:00:01", 104, 20)])
        journal = self.folder / "ha.csv"
        state = journal.with_suffix(".state.json")
        observed = []

        def inspect_window():
            """Находит окно CLI, раскрывает первый бар и записывает видимое состояние."""
            try:
                for window in self.app.topLevelWidgets():
                    if isinstance(window, BacktestWindow) and window.isVisible():
                        if not window.session.finished:
                            window.buttons[2].click()
                            window.buttons[1].click()
                        observed.append((window.session.cursor, window.chart.last_details.text(),
                                         window.session.positions[0].entry_price))
                        window.close()
                        break
            finally:
                self.app.quit()

        QTimer.singleShot(0, inspect_window)
        self.assertEqual(main(["--input-root", str(self.folder), "--history-start", str(earlier),
                               "--trades", str(journal)]), 0)
        config = json.loads(state.read_text(encoding="utf-8"))["configuration"]
        self.assertEqual(config["indicator"], "ha")
        self.assertNotIn("preset", config)

        write_session(archives, day + timedelta(days=1), [("10:00:00", 200, 1), ("10:00:01", 204, 20)])
        QTimer.singleShot(0, inspect_window)
        self.assertEqual(main(["--resume", str(state)]), 0)
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[0], observed[1])
        self.assertEqual((observed[0][0], observed[0][2]), (1, Decimal("100")))
        self.assertIn("Хайкен Аши O 85 H 104 L 85 C 102", observed[0][1])
