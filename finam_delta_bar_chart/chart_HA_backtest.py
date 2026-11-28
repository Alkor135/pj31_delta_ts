r"""Запускает ручной бэктест дельта-баров Finam со свечами Хайкен Аши.

--history-start задаёт начало скрытого прогрева. Каждый шаг раскрывает
завершённую свечу Хайкен Аши и отмечает фактическое открытие следующего бара.
Стрелки влево и вправо перематывают бары, вверх и вниз открывают позиции.
Кнопка «Закрыть» в строке завершает выбранную позицию, C закрывает все.
Позиции и PnL рассчитываются по ценам исходных дельта-баров. Скрипт ведёт
CSV позиций и JSON состояния рядом с ним. --resume восстанавливает шаг.

Добавление в git сохранения JSON
    git add -f -- .\finam_delta_bar_chart\backtests\MIX_HA.state.json

Команды ниже запускаются из корня проекта.
    .\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart_HA_backtest.py --symbol RTS --date 2026-11-11
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --symbol MIX --start 2026-11-11 --end 2026-11-11 --history-start 2026-11-10 --trades .\finam_delta_bar_chart\backtests\MIX_HA.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --symbol MIX --start 2026-09-01 --history-start 2026-08-01 --trades .\finam_delta_bar_chart\backtests\MIX_HA.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --resume .\finam_delta_bar_chart\backtests\MIX_HA.state.json
"""

from contextlib import ExitStack
from datetime import date
from functools import partial
from pathlib import Path
import sqlite3
import sys
from zipfile import BadZipFile

if __package__:
    from .chart import ConsoleProgress, chart_range_parser, load_chart_range
    from .src.backtest_state import ResumeSettings, SavedBacktest, read_saved_run
else:
    from chart import ConsoleProgress, chart_range_parser, load_chart_range
    from src.backtest_state import ResumeSettings, SavedBacktest, read_saved_run


def main(argv=None):
    """Разбирает аргументы argv, запускает новый или сохранённый прогон и возвращает код завершения."""
    parser = chart_range_parser("Ручной бэктест Finam с Хайкен Аши")
    journal = parser.add_mutually_exclusive_group()
    journal.add_argument("--trades", type=Path, help="путь к новому CSV позиций")
    journal.add_argument("--resume", type=Path, help="продолжить прогон из JSON с сохранёнными настройками")
    args = parser.parse_args(argv)
    if args.resume is None:
        if args.history_start and args.history_start > (args.start or args.date or date.max):
            parser.error("Начало предыстории должно быть не позже начала графика")
        if args.start and args.date and args.start > args.date:
            parser.error("Начало графика позже конечной даты")

    try:
        with ExitStack() as resources:
            saved = read_saved_run(args.resume, resources, indicator="ha") if args.resume else None
            source = saved.config if saved else args
            end = source.end if saved else args.date
            print(f"{source.symbol} · Поиск архивов и проверка дневного кэша…", file=sys.stderr, flush=True)
            progress = ConsoleProgress(sys.stderr)
            try:
                bars, first = load_chart_range(source.input_root, source.symbol, end, source.start,
                                               history_start=source.history_start, progress=progress)
            finally:
                progress.finish_line()
            if first == len(bars):
                raise ValueError("Для бэктеста нужен хотя бы один бар в торговом диапазоне")

            if __package__:
                from .src.backtest_window import show_backtest
                from .src.ha_replay import HAReplayChart
            else:
                from src.backtest_window import show_backtest
                from src.ha_replay import HAReplayChart

            config = saved.config if saved else ResumeSettings(
                source.symbol, source.input_root.resolve(), date.fromisoformat(bars[first]["start_time"][:10]),
                date.fromisoformat(bars[-1]["end_time"][:10]), source.history_start, indicator="ha",
            )
            session = SavedBacktest(bars, first, config, resources, path=args.trades, saved=saved)
            print(f"Файл позиций: {session.path}", flush=True)
            print(f"Файл состояния: {session.state_path}", flush=True)
            show_backtest(session, chart_factory=partial(HAReplayChart, history=bars[:first]),
                          toggle_legend=True, individual_close=True)
    except (ImportError, OSError, ValueError, BadZipFile, sqlite3.Error) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
