from contextlib import ExitStack, closing
from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from finam_delta_bar_chart.src import day_cache


def candles(day, rates, *, hour=10):
    result = []
    for i, (buy, sell) in enumerate(rates):
        stamp = f"{day} {hour:02d}:{i // 60:02d}:{i % 60:02d}"
        result.append(dict(start_time=stamp + ".001", end_time=stamp + ".002",
                           open=100+i, close=101+i, low=99+i, high=102+i,
                           is_complete=1, buy_rate=buy, sell_rate=sell))
    return result


class PeakTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = day_cache.chart_db_path(self.root, "MIX")
        self.db.parent.mkdir()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE chart_days(day TEXT PRIMARY KEY, bars BLOB)")
        self.day = "2026-11-02"

    def insert(self, day, rates, hour=10):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO chart_days VALUES (?,?)",
                       (day, day_cache.pack_bars(candles(day, rates, hour=hour))))

    def prepare(self, bars):
        from finam_delta_bar_chart.src.peak_forecast import forecast_bars
        return forecast_bars(self.db, bars)

    def test_month_window_and_no_use_of_current_bar(self):
        self.insert("2025-10-31", [(55, 1), (60, 1)])
        self.insert("2025-11-01", [(55, 1), (1, 60)], hour=19)
        self.insert("2026-10-04", [(55, 1), (1, 60)])
        self.insert(self.day, [(55, 1), (60, 1)])
        self.insert("2026-12-01", [(55, 1), (60, 1)])
        rates = [(55, 1), (4, 2), (62, 60)]
        november = candles(self.day, rates)
        december = candles("2026-12-01", rates)
        forecasts = self.prepare(november+december)
        self.assertIsNone(forecasts[0]["forecast"]["buy"])
        self.assertEqual(forecasts[1]["forecast"]["buy"], 1/4)
        self.assertIsNone(forecasts[3]["forecast"]["buy"])
        self.assertEqual(forecasts[4]["forecast"]["buy"], 1/2)
        november[1].update(buy_rate=999, close=5000)
        self.assertEqual(forecasts[1]["forecast"], self.prepare(november)[1]["forecast"])

    def test_fan_before_open_and_session_reset(self):
        bars = candles(self.day, [(60, 1)]*38)
        res = self.prepare(bars)
        self.assertIsNone(res[33]["forecast"]["fan"])
        self.assertEqual(res[34]["forecast"]["fan"], 1)
        self.assertIsNone(res[36]["forecast"]["shape"])
        self.assertEqual(res[37]["forecast"]["shape"], 0)
        self.assertIsNone(res[-1]["forecast"]["buy"])

    def test_hourly_chance_counts_no_peak_and_ties(self):
        self.insert("2026-10-01", [(60, 1), (1, 60)])
        self.insert("2026-10-02", [(60, 1), (2, 1)])
        self.insert("2026-10-05", [(60, 1), (51, 51)])
        self.insert("2026-10-03", [(60, 1), (2, 1)])  # Суббота.
        bars = candles(self.day, [(60, 1), (51, 51), (61, 1), (1, 1)])
        out = self.prepare(bars)
        self.assertEqual(out[1]["forecast"]["event"], 2/3)
        self.assertEqual(out[1]["forecast"]["buy"], 1/3)
        self.assertIsNone(out[2]["forecast"]["buy"])
        self.assertIsNotNone(out[3]["forecast"]["buy"])

    def test_statistics_classify_only_revealed_outcomes(self):
        from finam_delta_bar_chart.src.peak_forecast import calibration, peak_side
        self.insert("2026-10-01", [(60, 1), (60, 1)])
        bars = self.prepare(candles(self.day, [(60, 2), (50, 50), (61, 1), (53, 53), (70, 1), (2, 1)]))
        self.assertIsNone(peak_side(dict(bars[0], is_complete=0)))
        self.assertIsNone(peak_side(bars[1]))
        self.assertEqual(peak_side(bars[3]), 0)
        a = calibration(bars[:2], self.day)
        self.assertEqual(sum(g["pending"] for g in a), 1)
        b = calibration(bars[:3], self.day)
        self.assertEqual(sum(g["resolved"] for g in b), 2)
        c = calibration(bars, None)
        self.assertEqual(sum(g["tie"] for g in c), 1)
        self.assertEqual(sum(g["none"] for g in c), 1)
        entries = calibration(bars, None, {1})
        self.assertEqual(sum(g["resolved"] for g in entries), 1)
        self.assertEqual(sum(g["none"] + g["tie"] for g in entries), 0)

    def test_autoexit_entry_window_undo_and_resume(self):
        from finam_delta_bar_chart.src.backtest_state import ResumeSettings, read_saved_run
        from finam_delta_bar_chart.src.peak_session import PeakBacktest
        from finam_delta_bar_chart.src.semafor import validate_settings
        rates = [(4, 1), (2, 113), (4, 1)]
        bars = self.prepare(candles(self.day, rates)+candles("2026-11-03", [(3, 1)], hour=16))
        config = ResumeSettings("MIX", self.root, date(2026,11,2),date(2026,11,3),None,
                                "nuf", 100, validate_settings((5, 12, 34), 1, 3, 1), indicator="peak")
        with ExitStack() as work:
            s = PeakBacktest(bars, 0, config, work, path=self.root / "one.csv")
            s.open_position("BUY")
            s.forward()
            self.assertIsNone(s.positions[0].exit_price)
            s.forward()
            self.assertEqual(s.positions[0].exit_price, bars[2]["open"])
            s.open_position("SELL")
            s.forward()
            self.assertEqual(s.positions[1].exit_price, bars[2]["close"])
            self.assertEqual(s.positions[1].exit_time, bars[2]["end_time"])
            s.open_position("BUY")
            self.assertEqual(len(s.positions), 2)
        with ExitStack() as work:
            saved = read_saved_run(s.state_path, work, indicator="peak")
            s = PeakBacktest(bars, 0, saved.config, work, saved=saved)
            s.back()
            self.assertIsNone(s.positions[1].exit_price)
            self.assertIsNotNone(s.positions[0].exit_price)
            s.back()
            self.assertEqual(len(s.positions), 1)
            self.assertIsNone(s.positions[0].exit_price)

    def test_only_opposite_peak_closes_each_position(self):
        from finam_delta_bar_chart.src.backtest_state import ResumeSettings
        from finam_delta_bar_chart.src.peak_session import PeakBacktest
        from finam_delta_bar_chart.src.semafor import validate_settings

        rates = [(50, 1), (55, 55), (55, 26), (61, 52), (56, 70), (4, 2)]
        bars = self.prepare(candles(self.day, rates))
        config = ResumeSettings("MIX", self.root, date.fromisoformat(self.day), date.fromisoformat(self.day),
                                None, "nuf", 100, validate_settings((5, 12, 34), 1, 3, 1), indicator="peak")
        with ExitStack() as work:
            s = PeakBacktest(bars, 0, config, work, path=self.root / "opposite.csv")
            s.open_position("BUY")
            s.open_position("SELL")
            s.forward()  # Ровно 50.
            s.forward()  # Выше 50 с обеих сторон, равенство.
            self.assertEqual([p.exit_bar for p in s.positions], [None, None])
            s.forward()  # Покупки 55, продажи 26: закрывается только SELL.
            self.assertEqual([p.exit_bar for p in s.positions], [None, 4])
            self.assertEqual(s.positions[1].exit_price, bars[3]["open"])
            s.close_position(0)  # Ручная фиксация BUY на том же открытии.
            self.assertEqual(s.positions[0].exit_price, bars[3]["open"])
            s.open_position("BUY")
            s.forward()  # Обе скорости выше порога, преобладают покупатели.
            self.assertIsNone(s.positions[2].exit_price)
            s.open_position("SELL")
            s.forward()  # Теперь преобладают продавцы.
            self.assertEqual([p.exit_bar for p in s.positions], [4, 4, 6, None])
            self.assertEqual(s.positions[2].exit_price, bars[5]["open"])
            s.close_position(3)
            self.assertEqual(s.positions[3].exit_price, bars[5]["open"])

    def test_entry_window(self):
        from finam_delta_bar_chart.src.peak_forecast import entry_allowed
        for stamp,ok in [("2026-11-02 09:59:59",False),("2026-11-02 10:00:00",True),
                         ("2026-11-02 15:59:59",True),("2026-11-02 16:00:00",False),
                         ("2026-11-01 12:00:00",False)]:
            self.assertEqual(entry_allowed(stamp), ok)

    def test_new_launcher_shows_forecast_statistics_and_restores_step(self):
        import os
        from unittest.mock import patch
        from finam_delta_bar_chart import chart_semafor_backtest as launcher
        from finam_delta_bar_chart.chart_peak_backtest import main
        from tests.test_manual_backtest import sample_bars
        from tests.test_semafor_max_vol_backtest import SemaforMaxVolumeBacktestTests
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import pyqtgraph as pg
        self.app = pg.mkQApp()
        self.insert("2026-10-01", [(60, 1), (1, 65)])
        rates = [(60, 1), (1, 65)] + [(1, 2)] * 50
        bars = [dict(sample_bars()[0], **bar) for bar in candles(self.day, rates)]
        bars[37]["high"] += 30
        path = self.root / "gui.csv"

        def inspect(window):
            self.assertEqual(window.session.symbol, "MIX")
            self.assertIn("первого пика", window.prediction.text())
            window.buttons[1].click()
            self.assertIn("66,7%", window.prediction.text())
            self.assertIn("100,0%", window.prediction.text())
            self.assertRegex(window.prediction.text(), r"^Если пик состоится.*Веер 5/13/34.*История")
            self.assertFalse(window.prediction.wordWrap())
            window.buttons[2].click()
            window.buttons[1].click()
            self.assertEqual(window.session.positions[0].exit_bar, 3)
            self.assertEqual(sum(g["resolved"] for g in window.session.forecast_statistics()), 1)

        def resumed(window):
            self.assertEqual(window.session.cursor, 2)
            window.buttons[0].click()
            self.assertIn("66,7%", window.prediction.text())
            self.assertEqual(sum(g["resolved"] for g in window.session.forecast_statistics()), 0)
            for index, state in ((34, "недостаточно данных"), (37, "почти без изменений"),
                                 (38, "сужение"), (51, "расширение")):
                while window.session.cursor < index:
                    window.buttons[1].click()
                self.assertIn(f"Веер 5/13/34 · вверх  |  Ширина · {state}", window.prediction.text())

        with patch.object(launcher, "load_semafor_range", return_value=(bars, 0)), \
             patch.object(launcher, "load_clusters", return_value=[(100, 10)]*len(bars)):
            SemaforMaxVolumeBacktestTests.run_window(self, main,
                ["--input-root", str(self.root), "--trades", str(path)], inspect)
            SemaforMaxVolumeBacktestTests.run_window(self, main,
                ["--resume", str(path.with_suffix(".state.json"))], resumed)
