r"""Запускает ручной бэктест с Семафором, максимумами объёма и прогнозом стороны следующего пика.

Каждый месяц использует бары всех часов из кэша за предыдущие 12 месяцев.
Входы разрешены с понедельника по пятницу с 10:00 до 16:00 МСК. При шаге вперёд
позиции закрываются по открытию после пика либо по последнему закрытию дня.
В окне доступны вероятности и статистика уже раскрытой части прогона.

Примеры из корня проекта:
    .\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart_peak_backtest.py --help
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_peak_backtest --symbol MIX --date 2026-11-11 --trades MIX_peak.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_peak_backtest --resume MIX_peak.state.json
"""

if __package__:
    from .chart_semafor_backtest import _run_backtest
else:
    from chart_semafor_backtest import _run_backtest


def main(argv=None):
    """Запускает новый или сохранённый бэктест с прогнозами по argv и возвращает код завершения."""
    return _run_backtest(argv, show_max_volume=True, peak_mode=True)


if __name__ == "__main__":
    raise SystemExit(main())
