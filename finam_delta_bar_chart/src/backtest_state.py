r"""Хранит состояние прогонов с Семафором или Хайкен Аши в JSON рядом с CSV.

Атомарно сохраняет настройки, контрольную сумму свечей, шаг и позиции.
При продолжении проверяет свечи и восстанавливает CSV из JSON. Блокировка
удерживается до закрытия окна и освобождается при завершении процесса.
Для прежних сохранений при необходимости восстанавливает точные интенсивности
по тикам, чтобы сверить исходную контрольную сумму свечей.
Команды ниже запускаются из корня проекта.
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --trades MIX_semafor.csv --symbol MIX
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --resume MIX_semafor.state.json
    .\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --resume MIX_HA.state.json
"""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from errno import EACCES, EAGAIN
from hashlib import sha256
from itertools import groupby
import json
from math import isfinite
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .backtest import Backtest, Position
from .delta_core import read_day
from .finam_archives import archive_folder
from .trade_rates import RATE_PRECISION, trade_rates

STATE_VERSION = 2
UNROUNDED_STATE_VERSION = 1
BARS_CHANGED_MESSAGE = "Свечи сохранённого прогона изменились. Восстановите исходные данные."


@dataclass(frozen=True)
class ResumeSettings:
    """Хранит источник, фактический диапазон прогона и параметры выбранного индикатора."""

    symbol: str
    input_root: Path
    start: date
    end: date
    history_start: date | None
    preset: str | None = None
    offset: float | None = None
    settings: dict | None = None
    indicator: str = "semafor"

    def record(self):
        """Возвращает настройки JSON с типом прогона и параметрами его индикатора."""
        source = dict(symbol=self.symbol, input_root=str(self.input_root), start=self.start.isoformat(),
                      end=self.end.isoformat(),
                      history_start=self.history_start.isoformat() if self.history_start else None)
        if self.indicator == "ha":
            return dict(source, indicator=self.indicator)
        if self.indicator != "semafor":
            source["indicator"] = self.indicator
        return dict(source, preset=self.preset, offset=self.offset, settings=self.settings)

    @classmethod
    def from_record(cls, record, *, indicator="semafor"):
        """Возвращает проверенные настройки из record для ожидаемого индикатора indicator."""
        if not isinstance(record, dict):
            raise ValueError("некорректные настройки прогона")
        if record.get("indicator", "semafor") != indicator:
            raise ValueError("состояние сохранено для другого индикатора")
        symbol = record["symbol"]
        if symbol not in ("RTS", "MIX"):
            raise ValueError("неизвестный инструмент")
        start, end = date.fromisoformat(record["start"]), date.fromisoformat(record["end"])
        history_start = record["history_start"]
        history_start = date.fromisoformat(history_start) if history_start is not None else None
        if start > end or (history_start is not None and history_start > start):
            raise ValueError("некорректный диапазон дат")
        input_root = Path(record["input_root"])
        if not input_root.is_absolute():
            raise ValueError("корень архивов должен быть абсолютным путём")
        if indicator == "ha":
            return cls(symbol, input_root, start, end, history_start, indicator=indicator)

        from .semafor import PRESETS, validate_settings

        preset = record["preset"]
        if preset not in PRESETS:
            raise ValueError("неизвестный пресет")
        offset = float(record["offset"])
        if not 0 <= offset <= 100000:
            raise ValueError("некорректный отступ семафоров")
        settings = validate_settings(**record["settings"])
        return cls(symbol, input_root, start, end, history_start, preset, offset, settings, indicator)


@dataclass(frozen=True)
class SavedRun:
    """Хранит проверенные поля JSON до сопоставления с загруженными свечами."""

    state_path: Path
    csv_path: Path
    config: ResumeSettings
    fingerprint: str
    cursor: int
    positions: tuple
    version: int


@contextmanager
def state_lock(path):
    """Удерживает блокировку прогона path до выхода из контекста."""
    with path.with_name(path.name + ".lock").open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (EACCES, EAGAIN):
                raise FileExistsError(f"Прогон уже открыт в другом окне — {path}") from exc
            raise
        yield


def bars_fingerprint(bars, first):
    """Возвращает подпись свечей bars по порядку с учётом границы предыстории first."""
    digest = sha256(f"{first}\n".encode())
    for bar in bars:
        digest.update(json.dumps(bar, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def legacy_rate_bars(bars, config):
    """Перечисляет копии свечей bars с исходными интенсивностями из ZIP по config.

    Читает тики для сверки подписи бэктеста, сохранённого до округления.
    Если интенсивность отличается от результата округления, поднимает ValueError.
    """
    folder = archive_folder(config.input_root, config.symbol)
    for day, session in groupby(bars, key=lambda bar: bar["end_time"][:10]):
        day = date.fromisoformat(day)
        ticks = read_day(folder / f"{day:%Y%m%d}.zip", day)
        for bar in session:
            buy_rate, sell_rate = trade_rates(ticks, bar["start_row"] - 1, bar["end_row"] - 1)
            if (round(buy_rate, RATE_PRECISION), round(sell_rate, RATE_PRECISION)) != (
                    bar["buy_rate"], bar["sell_rate"]):
                raise ValueError(BARS_CHANGED_MESSAGE)
            yield dict(bar, buy_rate=buy_rate, sell_rate=sell_rate)


def position_from_record(record):
    """Возвращает Position из record с точными ценами и проверенной фазой выхода."""
    entry = Decimal(record["entry_price"])
    exit_price = record["exit_price"]
    exit_price = Decimal(exit_price) if exit_price is not None else None
    if not entry.is_finite() or (exit_price is not None and not exit_price.is_finite()):
        raise ValueError("некорректная цена позиции")
    position = Position(**dict(record, entry_price=entry, exit_price=exit_price))
    if type(position.exit_at_close) is not bool or (position.exit_at_close and exit_price is None):
        raise ValueError("некорректная фаза выхода")
    if position.side not in ("BUY", "SELL"):
        raise ValueError("некорректное направление позиции")
    for value in (position.entry_volume_diff, position.entry_buy_rate, position.entry_sell_rate,
                  position.close_buy_rate, position.close_sell_rate):
        if value is not None and (type(value) not in (int, float) or not isfinite(value)):
            raise ValueError("некорректное значение индикатора в позиции")
    return position


def read_saved_run(path, resources, *, indicator="semafor"):
    """Читает прогон indicator текущей или прежней версии из JSON и удерживает блокировку в resources."""
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Файл состояния не найден — {path}")
    with ExitStack() as locked:
        locked.enter_context(state_lock(path))
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            version = saved["version"]
            if type(version) is not int or version not in (UNROUNDED_STATE_VERSION, STATE_VERSION):
                raise ValueError("неподдерживаемая версия")
            csv_name = saved["csv_name"]
            csv_path = path.with_name(csv_name)
            if csv_path.with_suffix(".state.json") != path:
                raise ValueError("имя журнала не соответствует имени JSON")
            if type(saved["cursor"]) is not int or not isinstance(saved["positions"], list):
                raise ValueError("некорректный шаг или список позиций")
            if not isinstance(saved["bars_sha256"], str):
                raise ValueError("некорректная подпись свечей")
            config = ResumeSettings.from_record(saved["configuration"], indicator=indicator)
            positions = tuple(position_from_record(record) for record in saved["positions"])
        except (TypeError, KeyError, ValueError, InvalidOperation, OverflowError) as exc:
            raise ValueError(f"Не удалось прочитать состояние {path} — {exc}") from exc
        resources.enter_context(locked.pop_all())
    return SavedRun(path, csv_path, config, saved["bars_sha256"], saved["cursor"], positions, version)


def matches_opening(bars, number, stamp, price, limit):
    """Проверяет цену и время открытия бара number от единицы в доступных bars до limit."""
    if type(number) is not int or not 1 <= number <= limit:
        return False
    bar = bars[number - 1]
    return stamp == bar["start_time"] and price == Decimal(str(bar["open"]))


class SavedBacktest(Backtest):
    """Сохраняет каждый шаг ручного прогона в JSON и обновляет журнал CSV."""

    def __init__(self, bars, first, config, resources, *, path=None, saved=None):
        """Создаёт прогон bars с границей first и настройками config или восстанавливает saved.

        path задаёт новый CSV. resources держит блокировку прогона до выхода.
        При восстановлении проверяет подпись, при необходимости по исходным тикам.
        """
        self.config = config
        self._resources = resources
        self._csv_error = None
        self._fingerprint = bars_fingerprint(bars, first)
        visible = bars[first:]
        if saved is None:
            super().__init__(visible, config.symbol, path)
        elif saved.fingerprint == self._fingerprint or (
            saved.version == UNROUNDED_STATE_VERSION
            and saved.fingerprint == bars_fingerprint(legacy_rate_bars(bars, config), first)
        ):
            self._restore(visible, saved)
        else:
            raise ValueError(BARS_CHANGED_MESSAGE)

    def _create_file(self, path):
        """Резервирует новый журнал path вместе с JSON и удерживает блокировку прогона."""
        state_path = path.with_suffix(".state.json")
        if path.exists() or state_path.exists():
            raise FileExistsError(f"Прогон уже существует — {path}")
        with ExitStack() as locked:
            locked.enter_context(state_lock(state_path))
            if state_path.exists():
                raise FileExistsError(f"Состояние уже существует — {state_path}")
            super()._create_file(path)
            self.state_path = state_path
            try:
                self._write_state(self.cursor, self.positions)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            self._resources.enter_context(locked.pop_all())

    def _restore(self, bars, saved):
        """Сверяет позиции saved с открытиями bars или раскрытым концом дня и восстанавливает CSV."""
        if not -1 <= saved.cursor <= len(bars):
            raise ValueError("Сохранённый шаг выходит за пределы диапазона")
        limit = min(saved.cursor + 1, len(bars))
        for position in saved.positions:
            if not matches_opening(bars, position.entry_bar, position.entry_time, position.entry_price, limit):
                raise ValueError("Сохранённый вход не совпадает с открытием бара")
            if position.exit_bar is None:
                if position.exit_time is not None or position.exit_price is not None:
                    raise ValueError("Неполные данные сохранённого выхода")
            elif type(position.exit_bar) is not int or not position.entry_bar <= position.exit_bar <= limit:
                raise ValueError("Сохранённый бар выхода за пределами позиции")
            elif position.exit_at_close:
                number = position.exit_bar
                bar = bars[number - 1]
                if (self.config.indicator != "peak" or number > saved.cursor
                    or (number < len(bars) and bars[number]["start_time"][:10] == bar["end_time"][:10])
                    or position.exit_time != bar["end_time"] or position.exit_price != Decimal(str(bar["close"]))):
                    raise ValueError("Сохранённый выход не совпадает с закрытием дня")
            elif not matches_opening(bars, position.exit_bar, position.exit_time, position.exit_price, limit):
                raise ValueError("Сохранённый выход не совпадает с открытием бара")
        self._init_state(bars, saved.config.symbol, saved.cursor, saved.positions)
        self.path, self.state_path = saved.csv_path, saved.state_path
        self._sync_csv(skip_if_unchanged=True)

    @property
    def journal_status(self):
        """Возвращает пути прогона либо пояснение о не обновившемся CSV."""
        if self._csv_error is not None:
            return f"Состояние сохранено. CSV не обновлён — {self._csv_error}"
        return f"{self.path}   ·   Состояние {self.state_path}"

    def _write_state(self, cursor, positions):
        """Атомарно сохраняет cursor и позиции positions в JSON, отмечая выходы по закрытию дня."""
        records = [dict(vars(p), entry_price=str(p.entry_price),
                        exit_price=str(p.exit_price) if p.exit_price is not None else None)
                   for p in positions]
        for record in records:
            if not record["exit_at_close"]:
                del record["exit_at_close"]
        payload = dict(version=STATE_VERSION, configuration=self.config.record(), csv_name=self.path.name,
                       bars_sha256=self._fingerprint, cursor=cursor, positions=records)
        temp = NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=self.state_path.parent,
                                  prefix=self.state_path.name + ".", suffix=".tmp", delete=False)
        try:
            with temp:
                json.dump(payload, temp, ensure_ascii=False, allow_nan=False, indent=2)
                temp.write("\n")
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp.name, self.state_path)
        finally:
            Path(temp.name).unlink(missing_ok=True)

    def _sync_csv(self, *, skip_if_unchanged=False):
        """Обновляет CSV, при skip_if_unchanged сверяет содержимое и запоминает ошибку для повтора."""
        try:
            self._write_csv(self.positions, skip_if_unchanged=skip_if_unchanged)
        except OSError as exc:
            self._csv_error = exc
        else:
            self._csv_error = None

    def _commit(self, cursor, positions):
        """Сохраняет шаг cursor и позиции в JSON, затем обновляет память и CSV."""
        changed = positions != self.positions
        self._write_state(cursor, positions)
        self.cursor = cursor
        if changed:
            self.positions = positions
        if changed or self._csv_error is not None:
            self._sync_csv()
