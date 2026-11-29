r"""Запускает ручной бэктест Finam с Семафором, островами SMA и максимумами объёма.

Для торговых баров загружает из дневного кэша или рассчитывает цену
максимального суммарного объёма сделок. Синяя точка и показания кластера
появляются при раскрытии свечи и исчезают при откате. Скрытая предыстория
прогревает Семафор и SMA. Сделки сохраняются в CSV, шаг и настройки —
в соседний JSON. Параметр --resume продолжает в том числе обычный прогон Семафора.

Команды ниже запускаются из корня проекта.
    .\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart_semafor_max_vol_backtest.py --symbol RTS --date 2026-11-11
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_max_vol_backtest --symbol MIX --start 2026-11-11 --date 2026-11-11 --history-start 2026-11-10 --trades MIX_semafor_max_vol.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_max_vol_backtest --symbol MIX --start 2026-09-01 --history-start 2026-08-01 --trades .\finam_delta_bar_chart\backtests\MIX_semafor.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_max_vol_backtest --resume .\finam_delta_bar_chart\backtests\MIX_semafor.state.json
"""

if __package__:
    from .chart_semafor_backtest import _run_backtest
else:
    from chart_semafor_backtest import _run_backtest


def main(argv=None):
    """Запускает новый или сохранённый прогон с кластерами по argv и возвращает код завершения."""
    return _run_backtest(argv, show_max_volume=True)


if __name__ == "__main__":
    raise SystemExit(main())
