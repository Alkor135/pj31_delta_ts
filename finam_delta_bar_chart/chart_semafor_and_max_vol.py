r"""Показывает Семафор, острова SMA и цены максимальных объёмов на дельта-барах Finam.

Загружает дельта-бары RTS или MIX через дневной SQLite-кэш. Рассчитывает
Семафор и SMA с учётом скрытой предыстории, а для видимых баров загружает
кластеры из кэша или рассчитывает их по тикам. Рисует все индикаторы
на одной ценовой панели и показывает их значения при наведении курсора.
Открывает интерактивное окно или сохраняет PNG.

Команды ниже запускаются из корня проекта.
    .\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart_semafor_and_max_vol.py --symbol RTS --date 2026-11-11
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_and_max_vol --symbol MIX --start 2026-11-10 --history-start 2026-11-09 --date 2026-11-11 --ma-fast 3 --ma-slow 34 --png MIX_semafor_and_max_vol.png
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_and_max_vol --symbol MIX --start 2026-09-01 --history-start 2026-08-01
"""

from pathlib import Path
import sqlite3
import sys
from zipfile import BadZipFile

if __package__:
    from .chart import ConsoleProgress
    from .chart_claster_max_volume import cluster_details, draw_clusters
    from .chart_semafor import draw_semafor, load_semafor_bars, semafor_parser, semafor_settings
    from .src.chart_view import show_delta_chart
    from .src.cluster_volume import load_clusters
    from .src.semafor_style import semafor_details
else:
    from chart import ConsoleProgress
    from chart_claster_max_volume import cluster_details, draw_clusters
    from chart_semafor import draw_semafor, load_semafor_bars, semafor_parser, semafor_settings
    from src.chart_view import show_delta_chart
    from src.cluster_volume import load_clusters
    from src.semafor_style import semafor_details


def show_chart(bars, symbol, points, clusters, png=None, *, depths, preset, offset):
    """Показывает бары symbol с данными Семафора и SMA из points и кластерами clusters.

    depths задаёт глубины уровней, preset — оформление, offset — отступ меток.
    Если задан путь png, сохраняет график по этому пути.
    """
    def draw_overlay(fplt, axis, x):
        """Рисует Семафор, SMA и кластеры на оси axis по номерам баров x через fplt."""
        draw_semafor(fplt, axis, x, points, depths=depths, preset=preset, offset=offset)
        draw_clusters(fplt, axis, x, clusters)

    def read_overlay(index):
        """Возвращает показания индикаторов для номера бара index с нуля."""
        semafor = semafor_details(points, index, depths) or "Семафор · —"
        return f"{semafor}\n{cluster_details(clusters, index)}"

    show_delta_chart(bars, symbol, png, title="Дельта-бары · Семафор, SMA и максимальный объём",
                     draw_overlay=draw_overlay, read_overlay=read_overlay)


def main(argv=None):
    """Разбирает аргументы argv, строит совместный график и возвращает код завершения."""
    parser = semafor_parser("Дельта-бары Finam с Семафором, островами SMA и максимумами объёма")
    parser.add_argument("--png", type=Path, help="сохранить график в PNG")
    args = parser.parse_args(argv)
    settings, offset = semafor_settings(parser, args)
    try:
        print(f"{args.symbol} · Поиск архивов и проверка дневного кэша…", file=sys.stderr, flush=True)
        progress = ConsoleProgress(sys.stderr)
        try:
            bars, points = load_semafor_bars(args.input_root, args.symbol, args.date, args.start,
                                            history_start=args.history_start, progress=progress, **settings)
            clusters = load_clusters(args.input_root, args.symbol, bars, progress=progress)
        finally:
            progress.finish_line()
        print(f"Построение графика · свечей {len(bars)}", file=sys.stderr, flush=True)
        show_chart(bars, args.symbol, points, clusters, args.png,
                   depths=settings["depths"], preset=args.preset, offset=offset)
    except (ImportError, OSError, ValueError, BadZipFile, sqlite3.Error) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    if args.png:
        print(f"Сохранено {len(bars)} свечей: {args.png.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
