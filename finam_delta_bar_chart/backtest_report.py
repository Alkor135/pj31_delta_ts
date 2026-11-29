r"""Создаёт автономный HTML-отчёт из CSV позиций ручного бэктеста Finam.

Читает журнал, рассчитывает статистику по закрытым позициям и встраивает
данные в шаблон src/backtest_report_template.html. По умолчанию готовый
отчёт сохраняется рядом с CSV с тем же именем и расширением .html.

Запуск из корня проекта в PowerShell:
    .\.venv\Scripts\python.exe .\finam_delta_bar_chart\backtest_report.py .\finam_delta_bar_chart\backtests\MIX_semafor.csv
    .\.venv\Scripts\python.exe .\finam_delta_bar_chart\backtest_report.py .\finam_delta_bar_chart\backtests\MIX_HA.csv --output .\finam_delta_bar_chart\backtests\MIX_HA.html
"""

import argparse
import csv
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from itertools import groupby
import json
from math import isfinite
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


COLUMNS = {"position_id", "symbol", "side", "entry_time", "entry_price",
           "exit_time", "exit_price", "pnl_points"}
TIMESTAMP = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?")
TEMPLATE = Path(__file__).resolve().parent / "src" / "backtest_report_template.html"


@dataclass(frozen=True)
class Trade:
    """Хранит поля одной позиции для расчёта показателей и вывода журнала."""

    id: str
    symbol: str
    side: str
    entry: str
    entry_price: Decimal
    exit: str | None
    exit_price: Decimal | None
    pnl: Decimal | None


def parse_time(value: str, field: str) -> str:
    """Проверяет московское время value из поля field и возвращает его с девятью знаками дробной секунды."""
    match = TIMESTAMP.fullmatch(value)
    if match:
        day, time, fraction = match.groups()
        try:
            datetime.fromisoformat(f"{day}T{time}")
            return f"{day} {time}.{(fraction or '').ljust(9, '0')}"
        except ValueError:
            pass
    raise ValueError(f"некорректное время в {field}: {value!r}")


def parse_number(value: str, field: str) -> Decimal:
    """Возвращает конечное число value из поля field или сообщает об ошибке формата."""
    try:
        number = Decimal(value)
        if number.is_finite() and isfinite(float(number)):
            return number
    except InvalidOperation:
        pass
    raise ValueError(f"некорректное число в {field}: {value!r}")


def read_trades(path: Path) -> list[Trade]:
    """Читает журнал path в UTF-8 и проверяет обязательные поля каждой позиции."""
    trades = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if missing := COLUMNS.difference(reader.fieldnames or ()):
            raise ValueError(f"отсутствуют столбцы: {', '.join(sorted(missing))}")
        for row in reader:
            try:
                if None in row or None in row.values():
                    raise ValueError("число значений не совпадает с заголовком")
                position, symbol, side = (row[field].strip() for field in ("position_id", "symbol", "side"))
                if not position or not symbol or side not in ("BUY", "SELL"):
                    raise ValueError("нужны номер позиции, инструмент и направление BUY или SELL")
                entry = parse_time(row["entry_time"].strip(), "entry_time")
                entry_price = parse_number(row["entry_price"].strip(), "entry_price")
                exit_time, exit_price, pnl = (row[field].strip() for field in ("exit_time", "exit_price", "pnl_points"))
                if exit_time or exit_price or pnl:
                    exit_time = parse_time(exit_time, "exit_time")
                    pnl = parse_number(pnl, "pnl_points")
                    exit_price = parse_number(exit_price, "exit_price")
                    if exit_time < entry:
                        raise ValueError("время закрытия раньше времени входа")
                else:
                    exit_time = exit_price = pnl = None
                trades.append(Trade(position, symbol, side, entry, entry_price, exit_time, exit_price, pnl))
            except ValueError as exc:
                raise ValueError(f"Строка {reader.line_num}: {exc}") from exc
    return trades


def summarize(values: list[Decimal]) -> dict:
    """Возвращает итог, число прибыльных, убыточных и нулевых сделок, средний PnL, долю прибыльных и Profit Factor."""
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_profit, gross_loss = sum(wins, Decimal(0)), -sum(losses, Decimal(0))
    count = len(values)
    net = gross_profit - gross_loss
    factor = gross_profit / gross_loss if gross_loss else "∞" if gross_profit else None
    return dict(net=net, count=count, wins=len(wins), losses=len(losses), flat=count - len(wins) - len(losses),
                mean=net / count if count else None,
                win_rate=Decimal(100) * len(wins) / count if count else None, factor=factor)


def report_data(source: str, trades: list[Trade]) -> dict:
    """Собирает данные отчёта source, включая просадку от пиков закрытого PnL и итог по московским датам выхода."""
    closed = sorted((trade for trade in trades if trade.exit is not None), key=lambda trade: trade.exit)
    opened = sorted((trade for trade in trades if trade.exit is None), key=lambda trade: trade.entry)
    net = peak = deepest = Decimal(0)
    equity = [dict(time=None, net=net, drawdown=deepest, count=0)]
    days = {}
    for time, group in groupby(closed, key=lambda trade: trade.exit):
        batch = list(group)
        change = sum((trade.pnl for trade in batch), Decimal(0))
        net += change
        peak = max(peak, net)
        drawdown = net - peak
        deepest = min(deepest, drawdown)
        equity.append(dict(time=time, net=net, drawdown=drawdown, count=len(batch)))
        day = days.setdefault(time[:10], dict(date=time[:10], net=Decimal(0), count=0))
        day["net"] += change
        day["count"] += len(batch)
    summary = summarize([trade.pnl for trade in closed])
    summary["drawdown"] = deepest
    return dict(source=source, symbols=sorted({trade.symbol for trade in trades}),
                start=min((trade.entry for trade in trades), default=None),
                end=max((trade.exit or trade.entry for trade in trades), default=None),
                summary=summary, equity=equity, days=list(days.values()),
                sides={side: summarize([trade.pnl for trade in closed if trade.side == side]) for side in ("BUY", "SELL")},
                trades=[asdict(trade) for trade in closed + opened])


def write_report(path: Path, data: dict) -> None:
    """Встраивает данные в шаблон и атомарно заменяет HTML по пути path после успешной записи."""
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, default=float, separators=(",", ":"))
    html = TEMPLATE.read_text(encoding="utf-8").replace("<!-- REPORT_DATA -->", payload.replace("<", "\\u003c"), 1)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                prefix=".backtest_report_", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(html)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main() -> None:
    """Разбирает аргументы командной строки, создаёт отчёт и выводит его путь или сообщение об ошибке."""
    parser = argparse.ArgumentParser(description="Автономный HTML-отчёт по CSV ручного бэктеста Finam.")
    parser.add_argument("csv", type=Path, help="путь к CSV с журналом позиций")
    parser.add_argument("-o", "--output", type=Path, help="путь к HTML, по умолчанию рядом с CSV")
    args = parser.parse_args()
    try:
        source = args.csv.resolve()
        output = (args.output or args.csv.with_suffix(".html")).resolve()
        if output == source or output.suffix.lower() not in (".html", ".htm"):
            raise ValueError("укажите отдельный выходной файл с расширением .html или .htm")
        write_report(output, report_data(args.csv.name, read_trades(source)))
    except (OSError, ValueError, csv.Error, ArithmeticError, RuntimeError) as exc:
        parser.error(str(exc))
    print(output)


if __name__ == "__main__":
    main()
