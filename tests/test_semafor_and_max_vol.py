from datetime import date, timedelta
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from contextlib import closing

from tests.test_finam_delta_chart import write_session


class SemaforAndMaxVolumeTests(unittest.TestCase):
    def test_png_combines_indicators_on_the_visible_session(self):
        from PyQt6.QtGui import QColor, QImage

        project = Path(__file__).resolve().parents[1]
        day, earlier = date(2026, 11, 9), date(2026, 11, 6)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            archives = root / "data_finam_RTS_tick_zip"
            archives.mkdir()
            for offset in range(1, 29):
                previous = earlier - timedelta(days=offset)
                if previous.weekday() < 5:
                    write_session(archives, previous, [("10:00:00", 100, 4), ("10:06:00", 101, 4)])
            write_session(archives, earlier, [("10:00:00", 100, 4), ("10:06:00", 101, 4)])
            prices = list(range(100, 114)) + list(range(112, 89, -1)) + list(range(91, 106))
            write_session(archives, day, [
                (f"10:00:{index:02d}", price, 400) for index, price in enumerate(prices)
            ])

            png = root / "semafor_and_max_vol.png"
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "finam_delta_bar_chart.chart_semafor_and_max_vol",
                 "--date", str(day), "--history-start", str(earlier), "--input-root", str(root), "--png", str(png),
                 "--preset", "fxi", "--depths", "0", "3", "5", "--offset", "2",
                 "--ma-fast", "3", "--ma-slow", "8"],
                cwd=project, capture_output=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

            image = QImage(str(png))
            self.assertFalse(image.isNull())
            # Синяя точка кластера, жёлтая метка FXi и обе заливки SMA на белом фоне.
            missing = {QColor(color).rgb() for color in ("#0000ff", "#e5b400", "#a3dbb7", "#f9b5b5")}
            for y in range(100, image.height() * 5 // 6):
                for x in range(110, image.width() - 90, 2):
                    missing.discard(image.pixel(x, y))
                if not missing:
                    break
            self.assertFalse(missing, f"На ценовой панели отсутствуют цвета индикаторов — {missing}")

            cache = root / "delta_bar_finam_RTS" / "chart.sqlite3"
            with closing(sqlite3.connect(f"{cache.as_uri()}?mode=ro", uri=True)) as db:
                days = db.execute("SELECT day FROM cluster_days").fetchall()
            self.assertEqual(days, [(day.isoformat(),)])
            self.assertFalse(cache.with_name("clusters.sqlite3").exists())
