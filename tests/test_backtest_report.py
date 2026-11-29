import csv
import json
import os
from pathlib import Path
import re
from shutil import which
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from finam_delta_bar_chart.src.backtest import COLUMNS


SCRIPT = Path(__file__).resolve().parents[1] / "finam_delta_bar_chart" / "backtest_report.py"


class BacktestReportTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.csv_path = self.folder / "Сделки MIX.csv"

    def write_journal(self, *rows):
        with self.csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS)
            writer.writeheader()
            for number, (side, exit_time, pnl) in enumerate(rows, start=1):
                writer.writerow(dict(position_id=number, symbol="MIX", side=side,
                                     entry_time="2026-09-01 10:00:00.000000000", entry_price=200,
                                     exit_time=exit_time, pnl_points=pnl,
                                     exit_price=None if pnl is None else 200 + (pnl if side == "BUY" else -pnl)))

    def run_cli(self, *options):
        return subprocess.run([sys.executable, str(SCRIPT), str(self.csv_path), *options],
                              capture_output=True, text=True, encoding="utf-8", check=False,
                              cwd=self.folder, env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def read_report(self, path):
        html = path.read_text(encoding="utf-8")
        match = re.search(r'<script type="application/json" id="report-data">(.*?)</script>', html, re.S)
        self.assertIsNotNone(match)
        self.assertNotRegex(html, r'<(?:script|link)\b[^>]*(?:src|href)=')
        return json.loads(match[1])

    def test_metrics_use_only_closed_trades_and_group_simultaneous_exits(self):
        self.write_journal(("BUY", "2026-09-02 11:00:00", 7),
                           ("BUY", "2026-09-01 11:00:00.000000001", -4),
                           ("SELL", "2026-09-01 11:00:00.000000002", 10),
                           ("SELL", "2026-09-01 11:00:00.000000002", -8),
                           ("BUY", "2026-09-02 11:01:00", 0),
                           ("SELL", None, None))

        result = self.run_cli()

        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.read_report(self.csv_path.with_suffix(".html"))
        self.assertEqual(report["summary"], dict(net=5, count=5, wins=2, losses=2, flat=1,
                                                 mean=1, win_rate=40, factor=17 / 12, drawdown=-4))
        self.assertEqual([point["net"] for point in report["equity"]], [0, -4, -2, 5, 5])
        self.assertEqual([point["drawdown"] for point in report["equity"]], [0, -4, -2, 0, 0])
        self.assertEqual([day["net"] for day in report["days"]], [-2, 7])
        self.assertEqual([trade["id"] for trade in report["trades"]], ["2", "3", "4", "1", "5", "6"])
        self.assertEqual(report["sides"]["BUY"]["net"], 3)
        self.assertIsNone(report["trades"][-1]["pnl"])

    def test_open_only_and_header_only_create_reports_at_selected_path(self):
        for rows in ((), (("BUY", None, None),)):
            with self.subTest(rows=rows):
                self.write_journal(*rows)
                target = self.folder / f"Итог {len(rows)}.html"

                result = self.run_cli("--output", str(target))

                self.assertEqual(result.returncode, 0, result.stderr)
                report = self.read_report(target)
                self.assertEqual(report["summary"]["count"], 0)
                self.assertIsNone(report["summary"]["factor"])
                self.assertEqual(report["days"], [])
                self.assertEqual(len(report["trades"]), len(rows))
                self.assertFalse(self.csv_path.with_suffix(".html").exists())

    def test_profit_factor_is_infinite_only_when_gross_profit_is_positive(self):
        self.write_journal(("BUY", "2026-09-01 11:00:00", 5),
                           ("SELL", "2026-09-01 12:00:00", 0))

        result = self.run_cli()

        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.read_report(self.csv_path.with_suffix(".html"))
        self.assertEqual(report["summary"]["factor"], "∞")
        self.assertIsNone(report["sides"]["SELL"]["factor"])

    def test_invalid_rows_report_the_line_and_preserve_previous_report(self):
        self.write_journal(("BUY", "2026-09-01 11:00:00", None))
        self.csv_path.with_suffix(".html").write_text("Предыдущий отчёт", encoding="utf-8")

        result = self.run_cli()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Строка 2", result.stderr)
        self.assertIn("pnl_points", result.stderr)
        self.assertEqual(self.csv_path.with_suffix(".html").read_text(encoding="utf-8"), "Предыдущий отчёт")

    def test_rejects_output_pointing_to_the_input(self):
        self.write_journal()
        contents = self.csv_path.read_bytes()

        result = self.run_cli("--output", str(self.csv_path))

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.csv_path.read_bytes(), contents)

    @unittest.skipUnless(which("node"), "Node.js нужен для проверки синтаксиса JavaScript")
    def test_embedded_chart_and_journal_script_has_valid_syntax(self):
        self.write_journal()
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        html = self.csv_path.with_suffix(".html").read_text(encoding="utf-8")
        script = re.search(r"<script>(.*?)</script>", html, re.S)
        self.assertIsNotNone(script)

        parsed = subprocess.run(["node", "--check"], input=script[1], capture_output=True,
                                text=True, encoding="utf-8", check=False)

        self.assertEqual(parsed.returncode, 0, parsed.stderr)
