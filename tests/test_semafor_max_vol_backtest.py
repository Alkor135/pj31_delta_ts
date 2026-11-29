from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from tests.test_finam_delta_chart import write_session


class SemaforMaxVolumeBacktestTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import pyqtgraph as pg

        self.app = pg.mkQApp()
        self.root = Path(self.enterContext(TemporaryDirectory()))
        archives = self.root / "data_finam_RTS_tick_zip"
        archives.mkdir()
        day, earlier = date(2026, 11, 9), date(2026, 11, 6)
        for offset in range(33):
            previous = earlier - timedelta(days=offset)
            if previous.weekday() < 5:
                write_session(archives, previous, [("10:00:00", 100, 4), ("10:06:00", 101, 4)])
        write_session(archives, day, [("10:00:00", 100, 3), ("10:00:01", 101, 50), ("10:00:02", 103, 25)])
        self.journal = self.root / "replay.csv"
        self.args = ["--date", str(day), "--history-start", str(earlier), "--input-root", str(self.root),
                     "--trades", str(self.journal)]

    def run_window(self, main, args, inspect):
        from PyQt6.QtCore import QTimer

        from finam_delta_bar_chart.src.backtest_window import BacktestWindow

        errors = []
        inspected = []

        def check_window():
            try:
                window = next(w for w in self.app.topLevelWidgets() if isinstance(w, BacktestWindow) and w.isVisible())
                inspect(window)
                inspected.append(True)
            except Exception as exc:
                errors.append(exc)
            finally:
                self.app.quit()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(check_window)
        timer.start(0)
        try:
            self.assertEqual(main(args), 0)
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        self.assertTrue(inspected)

    def test_cluster_appears_on_reveal_and_disappears_on_rewind(self):
        from finam_delta_bar_chart.chart_semafor_max_vol_backtest import main

        def inspect(window):
            chart = window.chart
            self.assertEqual(len(chart.cluster_markers.points()), 0)
            self.assertNotIn("Макс. кластер", chart._bar_details(0))

            window.buttons[1].click()
            (marker,) = chart.cluster_markers.points()
            self.assertEqual((marker.pos().x(), marker.pos().y(), marker.brush().color().name()), (0, 101, "#0000ff"))
            self.assertIn("Макс. кластер · цена 101 · 50 контр.", chart.last_details.text())
            chart._hover(chart.price.vb.mapViewToScene(marker.pos()))
            self.assertIn("Макс. кластер · цена 101 · 50 контр.", chart.hover_details.text())
            self.assertNotIn("Макс. кластер", chart._bar_details(1))

            window.buttons[1].click()
            self.assertTrue(window.session.finished)
            self.assertEqual([point.pos().y() for point in chart.cluster_markers.points()], [101, 103])
            self.assertIn("Макс. кластер · цена 103 · 25 контр.", chart.last_details.text())

            window.buttons[0].click()
            self.assertEqual([point.pos().y() for point in chart.cluster_markers.points()], [101])
            window.buttons[0].click()
            self.assertEqual(len(chart.cluster_markers.points()), 0)
            self.assertNotIn("Макс. кластер", chart.last_details.text())
            self.assertNotIn("Макс. кластер", chart.hover_details.text())

        self.run_window(main, self.args, inspect)

    def test_resumes_plain_semafor_and_caches_only_visible_days(self):
        from finam_delta_bar_chart.chart_semafor_backtest import main as plain_main
        from finam_delta_bar_chart.chart_semafor_max_vol_backtest import main

        def start(window):
            window.buttons[2].click()
            window.buttons[1].click()

        def inspect(window):
            self.assertEqual(window.session.cursor, 1)
            self.assertEqual(len(window.session.positions), 1)
            self.assertIn("Макс. кластер · цена 101 · 50 контр.", window.chart.last_details.text())
            self.assertIn("Цена максимального объёма", [label.text for _, label in window.chart.legend.items])

        self.run_window(plain_main, self.args, start)
        self.run_window(main, ["--resume", str(self.journal.with_suffix(".state.json"))], inspect)
        cache = self.root / "delta_bar_finam_RTS" / "chart.sqlite3"
        with closing(sqlite3.connect(f"{cache.as_uri()}?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT day FROM cluster_days").fetchall(), [("2026-11-09",)])
        self.assertFalse(cache.with_name("clusters.sqlite3").exists())
