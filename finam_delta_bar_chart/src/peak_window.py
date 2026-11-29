"""Показывает прогноз на текущем открытии и калибровку по уже раскрытым исходам бэктеста."""

from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout,
                             QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .backtest_window import BacktestWindow


def percent(value):
    """Форматирует вероятность value с десятыми процента или возвращает прочерк для None."""
    return "—" if value is None else f"{value * 100:.1f}%".replace(".", ",")


class PeakWindow(BacktestWindow):
    """Дополняет график Семафора панелью вероятностей и проверкой прогнозов."""

    def __init__(self, session, **options):
        """Создаёт окно прогона session с параметрами графика options и панелью месячной модели."""
        super().__init__(session, **options)
        self.setWindowTitle(f"{session.symbol} · Ручной бэктест по пикам")
        row = QHBoxLayout()
        self.prediction = QLabel()
        self.prediction.setWordWrap(True)
        row.addWidget(self.prediction, 1)
        button = QPushButton("Статистика прогнозов")
        button.clicked.connect(self.show_statistics)
        row.addWidget(button)
        self.centralWidget().layout().insertLayout(1, row)
        self.refresh_prediction()

    def execute(self, action):
        """Выполняет действие action и синхронизирует прогноз с фактически сохранённым шагом."""
        super().execute(action)
        self.refresh_prediction()

    def refresh_prediction(self):
        """Показывает условные вероятности, состояние веера и доступность ручного входа."""
        active = self.session.can_enter
        for button in self.buttons[2:4]:
            button.setEnabled(active)
        point = self.session.forecast
        if point is None:
            self.prediction.setText("Прогноз доступен на открытии бара")
            return
        buy = point["buy"]
        if point["last"] is None:
            direction = "Ожидание первого пика с определённой стороной"
        elif buy is None:
            direction = "Недостаточно истории для оценки стороны"
        else:
            direction = f"Если пик состоится · покупатели {percent(buy)} · продавцы {percent(1 - buy)}"
        fan = {None: "прогрев", -1: "вниз", 0: "смешанный", 1: "вверх"}[point["fan"]]
        shape = {-1: ", сужается", 0: ", стабилен", 1: ", расширяется"}.get(point["shape"], "")
        gate = "Вход разрешён" if active else "Вход вне окна 10:00–16:00 в будни"
        self.prediction.setText(
            f"{direction}     |     Пик до конца дня {percent(point['event'])}\n"
            f"Веер 5/13/34 · {fan}{shape}     |     {gate}     |     История {point['months']}/12 мес."
        )

    def show_statistics(self):
        """Открывает таблицу исходов до текущего шага с фильтром по фактическим барам входа."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Подтверждение прогнозов · будни 10:00–16:00 МСК")
        layout = QVBoxLayout(dialog)
        entries = QCheckBox("Только бары с ручным входом")
        layout.addWidget(entries)
        table = QTableWidget(5, 8)
        table.setHorizontalHeaderLabels(["Уверенность", "Ср. прогноз", "Пиков со стороной", "Угадано",
                                         "Доля верных", "Без пика", "Равенство", "В ожидании"])
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(table)

        def fill():
            """Заполняет таблицу статистикой выбранных баров до текущего шага."""
            for i, group in enumerate(self.session.forecast_statistics(entries.isChecked())):
                n = group["resolved"]
                cells = (f"{50 + i * 10}–{60 + i * 10}%", percent(group["confidence"] / n if n else None),
                         n, group["hit"], percent(group["hit"] / n if n else None),
                         group["none"], group["tie"], group["pending"])
                for col, value in enumerate(cells):
                    table.setItem(i, col, QTableWidgetItem(str(value)))
            table.resizeColumnsToContents()

        entries.toggled.connect(fill)
        fill()
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.resize(max(800, table.horizontalHeader().length() + 55), 310)
        dialog.exec()
