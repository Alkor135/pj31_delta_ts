# Вспомогательные модули графика Finam

| Модуль | Назначение |
| --- | --- |
| `finam_archives.py` | Формирование пути к папке выбранного инструмента под `--input-root` и поиск в ней дневных ZIP. |
| `delta_core.py` | Чтение дневных ZIP с тиками, подбор целого порога дельты по историческим сессиям и расчёт свечей по выбранному порогу. |
| `day_cache.py` | Путь к общей базе инструмента `chart.sqlite3`, чтение и запись баров с проверкой архивов, версии расчёта и округлением старых интенсивностей до сотых при чтении. |
| `trade_rates.py` | Расчёт интенсивностей по диапазону тиков бара для графика и проверки ранее сохранённых бэктестов. Задаёт число знаков после запятой для записи интенсивностей. |
| `cluster_volume.py` | Суммирование объёмов по ценам бара, выбор максимума, хранение в таблице `cluster_days` общей базы и общие цвет, подпись и формат показаний кластера. |
| `chart_view.py` | Общее окно свечей, интенсивностей и разницы объёма для расширенных графиков. Вызывающий скрипт передаёт функции отрисовки индикатора и формирования его показаний у курсора. |
| `backtest.py` | Состояние ручного бэктеста, расчёт накопленного и дневного PnL, закрытие позиций и журнал CSV. Поле `entry_volume_diff` хранит разницу объёмов по предыдущему раскрытому бару той же сессии. |
| `backtest_state.py` | Автосохранение шага, настроек и позиций прогонов с Семафором или Хайкен Аши в JSON. При продолжении проверяет индикатор и подпись свечей, при необходимости восстанавливая исходные интенсивности из тиков. Восстанавливает CSV и блокирует параллельную запись в тот же прогон. |
| `backtest_window.py` | Окно Qt, раскрытие свечей, метки входов и выходов с подсказками, таблица позиций, сводка PnL и статус сохранения. Для прогонов с Семафором или Хайкен Аши отображает разделители дат, кнопку легенды и закрытие позиции из строки. |
| `finplot_compat.py` | Загрузка `finplot` с поддержкой русской локали без правок установленных файлов. |
| `supertrend.py` | Расчёт Supertrend по максимуму, минимуму и закрытию баров. Первый ATR — среднее истинных диапазонов, следующие рассчитываются сглаживанием Уайлдера. |
| `semafor.py` | Расчёт трёх уровней CountZZ и островов SMA из `pj24_delta_bars`. Скользящие экстремумы фильтруются по допуску и расстоянию, средние строятся по ценам закрытия. |
| `semafor_style.py` | Общие цвета, размеры, формы меток и формат показаний СФ/SMA для графика и бэктеста. |
| `semafor_replay.py` | Обновление СФ/SMA по доступным свечам. В прогоне с кластерами показывает точки и объёмы только раскрытых баров. |
| `ha_replay.py` | Преобразование раскрытых дельта-баров в свечи Хайкен Аши и вывод их OHLC в показаниях. При откате удаляет скрытые свечи. |
| `__init__.py` | Окно из 20 исторических сессий, цвета и формат разницы объёмов для графика и бэктеста. |

Вспомогательные модули загружают `chart.py`, `chart_2_supertrend.py`, `chart_claster_max_volume.py`, `chart_semafor.py`, `chart_semafor_backtest.py` и `chart_HA_backtest.py`. Функция `calculate_supertrend(bars, period, multiplier)` принимает хронологический ряд баров, период ATR в барах и множитель. Она возвращает уровень и направление для каждого бара после прогрева.

`calibrate(history)` принимает исторические сессии с тиками и возвращает целый порог. `build_bars(ticks, threshold)` строит свечи текущей сессии по этому порогу. Команды запуска `chart.py` ниже используют обе функции при первом расчёте дня.

Функция `load_clusters(input_root, symbol, bars)` принимает корень архивов, инструмент и готовые бары. Она возвращает пары «цена, объём в контрактах» в порядке баров. Если в общей базе нет подходящей записи, функция пробует скопировать её из прежней базы `clusters.sqlite3` с той же подписью ZIP и границ баров. При отсутствии подходящей записи она рассчитывает кластеры из тиков и сохраняет их в `chart.sqlite3`.

`calculate_semafor(bars, depths, deviation, backstep, point, ma_fast, ma_slow)` принимает хронологические бары, настройки CountZZ и периоды SMA. Возвращает таблицу цен вершин и впадин, значений SMA и направления заливки для каждого бара. Отсутствие метки и непрогретые значения SMA обозначены `NaN`. Периоды по умолчанию равны 3 и 34 барам.

`heikin_ashi_bar(bar, previous=None)` принимает завершённый дельта-бар и предыдущую свечу Хайкен Аши. Возвращает OHLC новой свечи. При наличии `--history-start` для первой свечи прогона используется результат расчёта по скрытой предыстории.

```powershell
.\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart.py --help
.\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart.py --symbol MIX --date 2026-11-11
.\.venv\Scripts\python.exe .\finam_delta_bar_chart\chart.py --backtest --symbol RTS --trades rts.csv
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_2_supertrend --fast-period 10 --fast-multiplier 2 --slow-period 21 --slow-multiplier 4
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_claster_max_volume --symbol MIX --date 2026-11-11
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor --symbol RTS --depths 5 12 34 --ma-fast 3 --ma-slow 34
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --symbol RTS --date 2026-11-11 --history-start 2026-11-10
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_backtest --resume MIX_semafor.state.json
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_semafor_max_vol_backtest --resume MIX_semafor.state.json
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --symbol RTS --date 2026-11-11 --history-start 2026-11-10
.\.venv\Scripts\python.exe -m finam_delta_bar_chart.chart_HA_backtest --resume MIX_HA.state.json
```

[Параметры и примеры запуска графика](../README.md#запуск)
