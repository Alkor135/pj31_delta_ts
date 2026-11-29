r"""Запускает ручной бэктест дельта-баров Finam с семафорами и островами SMA.

Шаг раскрывает свечу и пересчитывает метки по доступной истории. Стрелки
перематывают бары и открывают позиции. Кнопка «Закрыть» в строке завершает
выбранную позицию по текущему открытию, C закрывает все.
CSV сохраняет сделки и прежние поля журнала. В окне показаны цена,
интенсивности и индикаторы СФ/SMA. Кнопка «Легенда» скрывает подписи.
Каждое действие записывается в JSON рядом с CSV. Параметр --resume
продолжает сохранённый прогон на том же шаге.
Точка входа chart_peak_backtest.py также включает прогноз следующего пика и правила выхода.

Добавление в git сохранения JSON
    git add -f -- .\finam_delta_bar_chart\backtests\MIX_semafor.state.json

Команды ниже запускаются из корня проекта.
    .\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart_semafor_backtest.py --symbol RTS --date 2026-11-11
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --symbol MIX --start 2026-11-11 --history-start 2026-11-10 --date 2026-11-11 --trades MIX_semafor.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --symbol MIX --start 2026-09-01 --history-start 2026-08-01 --trades .\finam_delta_bar_chart\backtests\MIX_semafor.csv
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --resume .\finam_delta_bar_chart\backtests\MIX_semafor.state.json
"""

from contextlib import ExitStack
from datetime import date
from functools import partial
from pathlib import Path
import sqlite3
import sys
from zipfile import BadZipFile

if __package__:
    from .chart import ConsoleProgress
    from .chart_semafor import load_semafor_range, semafor_parser, semafor_settings
    from .src.backtest_state import ResumeSettings, SavedBacktest, read_saved_run
    from .src.cluster_volume import load_clusters
    from .src.day_cache import chart_db_path
    from .src.peak_forecast import forecast_bars
    from .src.peak_session import PeakBacktest
else:
    from chart import ConsoleProgress
    from chart_semafor import load_semafor_range, semafor_parser, semafor_settings
    from src.backtest_state import ResumeSettings, SavedBacktest, read_saved_run
    from src.cluster_volume import load_clusters
    from src.day_cache import chart_db_path
    from src.peak_forecast import forecast_bars
    from src.peak_session import PeakBacktest


def main(argv=None):
    """Разбирает argv, начинает или продолжает ручной прогон и возвращает код завершения."""
    return _run_backtest(argv)


def _run_backtest(argv, *, show_max_volume=False, peak_mode=False):
    """Запускает или восстанавливает прогон по argv и возвращает код завершения.

    show_max_volume добавляет кластеры, peak_mode включает ежемесячный прогноз и внутридневной выход.
    """
    description = "Ручной бэктест Finam с Семафором и островами SMA"
    if show_max_volume:
        description += " и максимальным объёмом по ценам"
    if peak_mode:
        description += "; ежемесячный прогноз следующего пика, входы в будни 10:00–16:00 МСК"
    parser = semafor_parser(description)
    if peak_mode:
        parser.set_defaults(symbol="MIX")
    journal = parser.add_mutually_exclusive_group()
    journal.add_argument("--trades", type=Path, help="путь к новому CSV позиций")
    journal.add_argument("--resume", type=Path, help="продолжить прогон из JSON с сохранёнными настройками")
    args = parser.parse_args(argv)

    try:
        with ExitStack() as resources:
            indicator = "peak" if peak_mode else "semafor"
            saved = read_saved_run(args.resume, resources, indicator=indicator) if args.resume is not None else None
            source = saved.config if saved is not None else args
            if saved is None:
                settings, offset = semafor_settings(parser, args)
            end = source.end if saved is not None else args.date
            print(f"{source.symbol} · Поиск архивов и проверка дневного кэша…", file=sys.stderr, flush=True)
            progress = ConsoleProgress(sys.stderr)
            try:
                bars, first = load_semafor_range(source.input_root, source.symbol, end, source.start,
                                                 history_start=source.history_start, progress=progress)
                if first == len(bars):
                    raise ValueError("Для бэктеста нужен хотя бы один бар в торговом диапазоне")
                clusters = (load_clusters(source.input_root, source.symbol, bars[first:], progress=progress)
                            if show_max_volume else None)
                if peak_mode:
                    print("Расчёт прогнозов по предыдущим 12 месяцам…", file=sys.stderr, flush=True)
                    database = chart_db_path(source.input_root, source.symbol)
                    bars = bars[:first] + forecast_bars(database, bars[first:])
            finally:
                progress.finish_line()

            config = saved.config if saved is not None else ResumeSettings(
                source.symbol, source.input_root.resolve(), date.fromisoformat(bars[first]["start_time"][:10]),
                date.fromisoformat(bars[-1]["end_time"][:10]), source.history_start, source.preset, offset, settings, indicator,
            )
            session_type = PeakBacktest if peak_mode else SavedBacktest
            session = session_type(bars, first, config, resources, path=args.trades, saved=saved)
            print(f"Файл позиций: {session.path}", flush=True)
            print(f"Файл состояния: {session.state_path}", flush=True)
            if __package__:
                from .src.backtest_window import BacktestWindow, show_backtest
                from .src.peak_window import PeakWindow
                from .src.semafor_replay import SemaforMaxVolumeReplayChart, SemaforReplayChart
            else:
                from src.backtest_window import BacktestWindow, show_backtest
                from src.peak_window import PeakWindow
                from src.semafor_replay import SemaforMaxVolumeReplayChart, SemaforReplayChart

            chart_factory = (partial(SemaforMaxVolumeReplayChart, clusters=clusters)
                             if show_max_volume else SemaforReplayChart)
            chart_factory = partial(chart_factory, history=bars[:first], settings=config.settings,
                                    preset=config.preset, offset=config.offset)
            show_backtest(session, chart_factory=chart_factory, toggle_legend=True, individual_close=True,
                          window_class=PeakWindow if peak_mode else BacktestWindow)
    except (ImportError, OSError, ValueError, BadZipFile, sqlite3.Error) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
