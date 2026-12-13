"""
Парсер официального PDF-расписания БГ:ВОЗ 2026/2027 (rv_bg_voza_za_2026-2027.pdf)
на базе PyMuPDF (fitz).

Извлекает 4 таблицы по точным координатам (x, y) текстовых блоков и определяет
режим курсирования ("workdays" / "daily") по векторным заливкам колонок
(page.get_drawings()).

Запуск (из корня репозитория):
    .venv\\Scripts\\python.exe scripts/parse_bgvoz_pdf.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

try:
    import pymupdf as fitz
except ImportError:
    import fitz  # type: ignore[no-redef]

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PDF = ROOT_DIR / "rv_bg_voza_za_2026-2027.pdf"
DEFAULT_OUT = ROOT_DIR / "data" / "schedule" / "bg_voz_new.json"

# Цвет заливки колонок «не саобраћа у дан 6,7 и државни празник*» в официальном PDF
WORKDAYS_FILL_RGB = (0.949, 0.863, 0.859)
COLOR_TOLERANCE = 0.025

# Единый справочник станций на сербской кириллице (совместим с redvoz-tg-bot, docs/app.js и redvoz-centar-bot)
STATION_MAP: dict[str, str] = {
    "батајница": "Батајница",
    "камендин стајалиште": "Камендин",
    "камендин": "Камендин",
    "земунско поље": "Земун Поље",
    "земун поље": "Земун Поље",
    "алтина стајалиште": "Алтина",
    "алтина": "Алтина",
    "земун": "Земун",
    "тошин бунар стај.": "Тошин бунар",
    "тошин бунар": "Тошин бунар",
    "нови београд": "Нови Београд",
    "београд центар": "Београд Центар",
    "карађорђев парк": "Карађорђев парк",
    "вуков споменик": "Вуков споменик",
    "панчевачки мост": "Панчевачки мост",
    "крњача мост": "Крњача мост",
    "крњача укр.": "Крњача",
    "крњача укрсница": "Крњача",
    "крњача": "Крњача",
    "себеш стај.": "Себеш",
    "себеш": "Себеш",
    "овча": "Овча",
    "лазаревац": "Лазаревац",
    "вреоци": "Вреоци",
    "степојевац": "Степојевац",
    "лесковац колубарски": "Лесковац Колубарски",
    "велики борак": "Велики Борак",
    "барајево центар": "Барајево Центар",
    "барајево укрсница": "Барајево",
    "барајево": "Барајево",
    "бела река": "Бела Река",
    "ресник": "Ресник",
    "кијево стај.": "Кијево",
    "кијево": "Кијево",
    "кнежевац": "Кнежевац",
    "раковица": "Раковица",
}

# Точечные исправления опечаток заливки в официальном PDF (по эталону сайта Србијавоз)
PDF_DAYS_OVERRIDES: dict[str, str] = {
    "8036": "workdays",
}

# Контрольные списки days с сайта Србијавоз для автосверки
EXPECTED_DAILY = [
    "8001", "8002", "8005", "8009", "8010", "8013", "8014", "8016", "8017",
    "8019", "8021", "8022", "8023", "8024", "8025", "8026", "8029", "8030",
    "8033", "8034", "8037", "8039", "8040", "8041", "8044", "8045", "8050",
    "8340",
]
EXPECTED_WORKDAYS = [
    "8000", "8003", "8004", "8007", "8008", "8011", "8012", "8015", "8020",
    "8027", "8028", "8031", "8032", "8035", "8036", "8042", "8043", "8048",
]

TIME_STRICT_RE = re.compile(r"^\d{2}:\d{2}$")
NON_STOP_MARKERS = {"│", "|", "¦", "-", "—", "–", ""}


def is_workdays_fill(rgb: tuple[float, ...] | list[float] | None) -> bool:
    """Проверяет, соответствует ли заливка прямоугольника цвету колонок workdays."""
    if not rgb or len(rgb) < 3:
        return False
    return all(abs(rgb[i] - WORKDAYS_FILL_RGB[i]) <= COLOR_TOLERANCE for i in range(3))


def normalize_station_name(raw_name: str) -> str:
    """Приводит название станции из PDF к единому справочнику на сербской кириллице."""
    cleaned = re.sub(r"\s+", " ", raw_name).strip()
    key = cleaned.lower()
    if key in STATION_MAP:
        return STATION_MAP[key]
    raise ValueError(f"Неизвестное название станции в PDF: {raw_name!r}")


def normalize_time(raw_value: str) -> tuple[str | None, bool]:
    """
    Нормализует текст ячейки к формату HH:MM.
    Возвращает (нормализованное_время | None, была_ли_исправлена_опечатка).
    """
    cleaned = re.sub(r"\s+", " ", raw_value).strip()
    if cleaned in NON_STOP_MARKERS:
        return None, False

    # Стандартное время H:MM или HH:MM
    m_std = re.fullmatch(r"(\d{1,2}):(\d{2})", cleaned)
    if m_std:
        h, m = int(m_std.group(1)), int(m_std.group(2))
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}", False

    # Опечатка с точкой, запятой или пробелом вместо двоеточия (11.11, 19 36, 6.40)
    m_sep = re.fullmatch(r"(\d{1,2})\s*[.,\s]\s*(\d{2})", cleaned)
    if m_sep:
        h, m = int(m_sep.group(1)), int(m_sep.group(2))
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}", True

    # Опечатка без разделителя (например, 1013 -> 10:13)
    m_compact = re.fullmatch(r"(\d{2})(\d{2})", cleaned)
    if m_compact:
        h, m = int(m_compact.group(1)), int(m_compact.group(2))
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}", True

    raise ValueError(f"Не удалось распознать время из ячейки PDF: {raw_value!r}")


def hhmm_to_minutes(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def extract_page_spans(page: Any) -> list[tuple[tuple[float, float, float, float], str]]:
    """Извлекает все непустые текстовые спаны страницы с их координатами bbox."""
    spans: list[tuple[tuple[float, float, float, float], str]] = []
    text_dict = page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                txt = span.get("text", "").strip()
                if txt:
                    spans.append((tuple(span["bbox"]), txt))
    return spans


def extract_workdays_rects(page: Any) -> list[Any]:
    """Возвращает векторные прямоугольники с заливкой цвета workdays."""
    rects = []
    for drawing in page.get_drawings():
        if is_workdays_fill(drawing.get("fill")):
            rect = drawing["rect"]
            # Отсекаем широкий прямоугольник легенды (ширина колонки поезда ~36-38 pt)
            if (rect.x1 - rect.x0) < 60:
                rects.append(rect)
    return rects


def collapse_double_station_rows(raw_stops: list[dict[str, str]]) -> list[dict[str, str]]:
    """
    Объединяет последовательные дублирующиеся строки одной станции
    («Београд Центар» прибытие/отправление на стр. 1 и «Ресник» на стр. 2):
      - если поезд продолжает движение после этой станции -> берём время отправления (второе);
      - если это конечная станция поезда -> берём время прибытия (первое).
    """
    if not raw_stops:
        return []

    # Сначала сгруппируем подряд идущие одинаковые станции
    grouped: list[tuple[str, list[str]]] = []
    for stop in raw_stops:
        st_name = stop["station"]
        st_time = stop["time"]
        if grouped and grouped[-1][0] == st_name:
            grouped[-1][1].append(st_time)
        else:
            grouped.append((st_name, [st_time]))

    result: list[dict[str, str]] = []
    for idx, (st_name, times) in enumerate(grouped):
        is_last = idx == len(grouped) - 1
        chosen_time = times[0] if is_last else times[-1]
        result.append({"station": st_name, "time": chosen_time})
    return result


def parse_pdf(pdf_path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """
    Разбирает все 4 таблицы PDF и возвращает:
      - итоговый плоский словарь расписания {номер_поезда: {line, days, stops}}
      - диагностическую сводку (таблицы, исправленные опечатки, проезды без остановки, дубли)
    """
    doc = fitz.open(pdf_path)
    if len(doc) != 2:
        raise RuntimeError(f"Ожидалось 2 страницы в PDF, найдено: {len(doc)}")

    schedule: dict[str, dict[str, Any]] = {}
    meta: dict[str, Any] = {
        "tables": [],
        "typo_fixes": [],
        "non_stop_cells": [],
        "duplicates": [],
    }

    for page_idx in range(len(doc)):
        page = doc[page_idx]
        spans = extract_page_spans(page)
        workdays_rects = extract_workdays_rects(page)

        # Находим Y-центры заголовков таблиц по надписи «Број воза»
        header_ys = sorted({
            round((bb[1] + bb[3]) / 2.0, 1)
            for bb, txt in spans
            if "Број воза" in txt
        })
        if len(header_ys) != 2:
            raise RuntimeError(f"На стр. {page_idx + 1} ожидалось 2 таблицы, найдено заголовков: {header_ys}")

        for tbl_local_idx, hy in enumerate(header_ys):
            table_num = page_idx * 2 + tbl_local_idx + 1
            y_min = hy + 8.0
            y_max = (header_ys[tbl_local_idx + 1] - 40.0) if tbl_local_idx + 1 < len(header_ys) else 755.0

            # 1. Собираем строки станций из левой колонки (x0 < 155)
            raw_row_spans = [
                ((bb[1] + bb[3]) / 2.0, bb[0], txt)
                for bb, txt in spans
                if y_min <= (bb[1] + bb[3]) / 2.0 <= y_max
                and bb[0] < 155.0
                and "празника" not in txt
                and "БГ:ВОЗ" not in txt
            ]
            raw_row_spans.sort(key=lambda item: (item[0], item[1]))

            station_rows: list[list[Any]] = []
            for cy, _x0, txt in raw_row_spans:
                if station_rows and abs(station_rows[-1][0] - cy) < 4.5:
                    station_rows[-1][1] = f"{station_rows[-1][1]} {txt}"
                else:
                    station_rows.append([cy, txt])

            # Нормализуем названия станций строк
            norm_rows: list[tuple[float, str, str]] = [
                (ry, raw_st, normalize_station_name(raw_st))
                for ry, raw_st in station_rows
            ]

            # 2. Собираем колонки поездов из строки заголовка (hy ± 10 pt, x0 > 160)
            train_cols: list[tuple[float, str]] = []
            for bb, txt in spans:
                cy = (bb[1] + bb[3]) / 2.0
                if abs(cy - hy) < 10.0 and bb[0] > 160.0 and re.fullmatch(r"\d{4}", txt):
                    cx = (bb[0] + bb[2]) / 2.0
                    train_cols.append((cx, txt))
            train_cols.sort(key=lambda item: item[0])

            # Вычисляем границы X для каждой колонки (середины между соседними центрами)
            col_bounds: list[tuple[float, float, float, str]] = []
            for i, (cx, num) in enumerate(train_cols):
                half_left = (cx - train_cols[i - 1][0]) / 2.0 if i > 0 else 19.0
                half_right = (train_cols[i + 1][0] - cx) / 2.0 if i + 1 < len(train_cols) else 19.0
                col_bounds.append((cx - half_left, cx + half_right, cx, num))

            # Вычисляем границы Y для каждой строки станций
            row_bounds: list[tuple[float, float, float, str, str]] = []
            for i, (ry, raw_st, norm_st) in enumerate(norm_rows):
                half_up = (ry - norm_rows[i - 1][0]) / 2.0 if i > 0 else 6.5
                half_down = (norm_rows[i + 1][0] - ry) / 2.0 if i + 1 < len(norm_rows) else 6.5
                row_bounds.append((ry - half_up, ry + half_down, ry, raw_st, norm_st))

            # Отбираем спаны тела текущей таблицы (x > 160, y в пределах строк станций)
            body_y_low = row_bounds[0][0]
            body_y_high = row_bounds[-1][1]
            body_spans = [
                (bb, (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0, txt)
                for bb, txt in spans
                if bb[0] > 158.0
                and body_y_low <= (bb[1] + bb[3]) / 2.0 <= body_y_high
                and "саобраћа" not in txt
                and "јануар" not in txt
                and "фебруар" not in txt
            ]

            table_trains_list: list[str] = []

            # 3. Извлекаем каждый поезд по сетке (col_bounds × row_bounds)
            for x_lo, x_hi, cx, train_num in col_bounds:
                table_trains_list.append(train_num)

                # Определяем days по заливке колонки в теле таблицы (с учётом точечных правок PDF)
                is_workdays = any(
                    r.x0 <= cx <= r.x1 and r.y1 > body_y_low and r.y0 < body_y_high
                    for r in workdays_rects
                )
                days = PDF_DAYS_OVERRIDES.get(train_num, "workdays" if is_workdays else "daily")

                raw_stops: list[dict[str, str]] = []
                for y_lo, y_hi, _ry, _raw_st, norm_st in row_bounds:
                    cell_parts = [
                        (bb[0], txt)
                        for bb, scx, scy, txt in body_spans
                        if x_lo <= scx < x_hi and y_lo <= scy < y_hi
                    ]
                    if not cell_parts:
                        continue
                    cell_parts.sort(key=lambda item: item[0])
                    cell_text = " ".join(part for _, part in cell_parts).strip()

                    if cell_text in NON_STOP_MARKERS:
                        if norm_st != "Нови Београд":
                            meta["non_stop_cells"].append({
                                "table": table_num,
                                "train": train_num,
                                "station": norm_st,
                                "raw": cell_text,
                            })
                        continue

                    norm_t, was_fixed = normalize_time(cell_text)
                    if norm_t is None:
                        continue
                    if was_fixed:
                        meta["typo_fixes"].append({
                            "table": table_num,
                            "train": train_num,
                            "station": norm_st,
                            "raw": cell_text,
                            "fixed": norm_t,
                        })
                    raw_stops.append({"station": norm_st, "time": norm_t})

                stops = collapse_double_station_rows(raw_stops)
                line_name = f"{stops[0]['station']} — {stops[-1]['station']}" if len(stops) >= 2 else ""

                record = {
                    "line": line_name,
                    "days": days,
                    "stops": stops,
                }

                # Обработка дубля (например, 8340 есть на стр. 1 и стр. 2):
                # сохраняем более полную версию (больше остановок; при равенстве — со стр. 1)
                if train_num in schedule:
                    prev = schedule[train_num]
                    kept = "existing"
                    if len(record["stops"]) > len(prev["stops"]):
                        schedule[train_num] = record
                        kept = "new"
                    meta["duplicates"].append({
                        "train": train_num,
                        "table": table_num,
                        "existing_stops": len(prev["stops"]),
                        "new_stops": len(record["stops"]),
                        "kept": kept,
                    })
                else:
                    schedule[train_num] = record

            meta["tables"].append({
                "table": table_num,
                "page": page_idx + 1,
                "train_count": len(table_trains_list),
                "trains": table_trains_list,
            })

    # Сортируем словарь по числовому номеру поезда для аккуратного диффа
    sorted_schedule = dict(sorted(schedule.items(), key=lambda kv: (int(kv[0]), kv[0])))
    return sorted_schedule, meta


def validate_schedule(schedule: dict[str, dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    """Выполняет комплексную проверку качества сформированного расписания."""
    issues: list[str] = []
    segment_outliers: list[dict[str, Any]] = []
    novi_beograd_trains: list[str] = []
    daily_list: list[str] = []
    workdays_list: list[str] = []

    prokop_to_vuk = 0
    vuk_to_prokop = 0

    for num, train in schedule.items():
        if train["days"] == "daily":
            daily_list.append(num)
        elif train["days"] == "workdays":
            workdays_list.append(num)
        else:
            issues.append(f"Поезд {num}: недопустимое значение days={train['days']!r}")

        stops = train.get("stops", [])
        if len(stops) < 2:
            issues.append(f"Поезд {num}: меньше 2 остановок ({len(stops)})")
            continue

        expected_line = f"{stops[0]['station']} — {stops[-1]['station']}"
        if train.get("line") != expected_line:
            issues.append(f"Поезд {num}: line={train.get('line')!r} != {expected_line!r}")

        names: list[str] = []
        prev_min: int | None = None
        prev_station: str | None = None

        for st in stops:
            st_name = st["station"]
            st_time = st["time"]
            names.append(st_name)

            if st_name == "Нови Београд":
                novi_beograd_trains.append(num)

            if not TIME_STRICT_RE.match(st_time):
                issues.append(f"Поезд {num}: некорректный формат времени {st_time!r} на {st_name}")
                continue

            cur_min = hhmm_to_minutes(st_time)
            if prev_min is not None and prev_station is not None:
                diff = cur_min - prev_min
                # Учитываем возможный переход через полночь
                if diff < -720:
                    diff += 1440
                if diff < 1 or diff > 35:
                    segment_outliers.append({
                        "train": num,
                        "from": prev_station,
                        "to": st_name,
                        "from_time": stops[len(names) - 2]["time"],
                        "to_time": st_time,
                        "diff_min": diff,
                    })
            prev_min = cur_min
            prev_station = st_name

        if "Београд Центар" in names and "Вуков споменик" in names:
            if names.index("Београд Центар") < names.index("Вуков споменик"):
                prokop_to_vuk += 1
            else:
                vuk_to_prokop += 1

    if len(schedule) != 102:
        issues.append(f"Ожидалось 102 уникальных поезда, получено: {len(schedule)}")
    if novi_beograd_trains:
        issues.append(f"Найдена станция «Нови Београд» у поездов: {novi_beograd_trains}")

    # Сверка контрольных списков days с эталоном сайта Србијавоз
    days_mismatches: list[dict[str, str]] = []
    for num in EXPECTED_DAILY:
        actual = schedule.get(num, {}).get("days", "<отсутствует>")
        if actual != "daily":
            days_mismatches.append({"train": num, "expected": "daily", "actual": actual})
    for num in EXPECTED_WORKDAYS:
        actual = schedule.get(num, {}).get("days", "<отсутствует>")
        if actual != "workdays":
            days_mismatches.append({"train": num, "expected": "workdays", "actual": actual})

    return {
        "total_trains": len(schedule),
        "daily_count": len(daily_list),
        "workdays_count": len(workdays_list),
        "workdays_trains": workdays_list,
        "unique_stations": sorted({s["station"] for t in schedule.values() for s in t["stops"]}),
        "novi_beograd_trains": novi_beograd_trains,
        "prokop_to_vuk": prokop_to_vuk,
        "vuk_to_prokop": vuk_to_prokop,
        "days_mismatches": days_mismatches,
        "segment_outliers": segment_outliers,
        "issues": issues,
        "typo_fixes": meta["typo_fixes"],
        "non_stop_cells": meta["non_stop_cells"],
        "duplicates": meta["duplicates"],
    }


def atomic_write_json(target: Path, payload: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def print_report(schedule: dict[str, dict[str, Any]], meta: dict[str, Any], report: dict[str, Any]) -> None:
    print("=" * 72)
    print("ОТЧЁТ ПАРСИНГА ОФИЦИАЛЬНОГО PDF БГ:ВОЗ 2026/2027")
    print("=" * 72)
    print(f"Всего уникальных поездов: {report['total_trains']}")
    print(f"  - daily (ежедневно):    {report['daily_count']}")
    print(f"  - workdays (Пн-Пт):     {report['workdays_count']} -> {', '.join(report['workdays_trains'])}")
    print(f"Уникальных станций:       {len(report['unique_stations'])}")
    print(f"Станция «Нови Београд»:   {len(report['novi_beograd_trains'])} поездов")
    print(f"Прокоп -> Вуков споменик: {report['prokop_to_vuk']} поездов")
    print(f"Вуков споменик -> Прокоп: {report['vuk_to_prokop']} поездов")

    print("\n--- Таблицы в PDF ---")
    for t in meta["tables"]:
        print(f"  Таблица {t['table']} (стр. {t['page']}): {t['train_count']} поездов ({t['trains'][0]} .. {t['trains'][-1]})")

    if meta["duplicates"]:
        print("\n--- Обработка дублей ---")
        for dup in meta["duplicates"]:
            print(
                f"  Поезд {dup['train']} (повтор в табл. {dup['table']}): "
                f"было {dup['existing_stops']} ост., повтор {dup['new_stops']} ост. -> оставлен {dup['kept']}"
            )

    print("\n--- Сверка контрольных days (эталон Србијавоз на 14.12.2026) ---")
    if not report["days_mismatches"]:
        print("  OK: все 46 контрольных поездов (28 daily + 18 workdays) совпали 100%.")
    else:
        print(f"  ВНИМАНИЕ! Найдены расхождения ({len(report['days_mismatches'])}):")
        for m in report["days_mismatches"]:
            print(f"    - Поезд {m['train']}: эталон={m['expected']}, в PDF (по цвету заливки)={m['actual']}")

    print(f"\n--- Исправленные опечатки времени в PDF ({len(report['typo_fixes'])}) ---")
    for fix in report["typo_fixes"]:
        print(
            f"  [табл. {fix['table']}] Поезд {fix['train']} @ {fix['station']}: "
            f"{fix['raw']!r} -> {fix['fixed']}"
        )

    print(f"\n--- Проезды без остановки «│» кроме Нови Београд ({len(report['non_stop_cells'])}) ---")
    for cell in report["non_stop_cells"]:
        print(f"  [табл. {cell['table']}] Поезд {cell['train']} @ {cell['station']}: {cell['raw']!r} (пропущено)")

    print(f"\n--- Выбросы перегонов (< 1 мин или > 35 мин): {len(report['segment_outliers'])} ---")
    for out in report["segment_outliers"]:
        print(
            f"  Поезд {out['train']}: {out['from']} ({out['from_time']}) -> "
            f"{out['to']} ({out['to_time']}) = {out['diff_min']} мин"
        )

    print("\n--- Проверка критичных ошибок схемы ---")
    if not report["issues"]:
        print("  OK: критичных ошибок схемы нет.")
    else:
        for err in report["issues"]:
            print(f"  [ERR] {err}")

    print("\n--- Примеры поездов (по 2 из каждой таблицы) ---")
    sample_ids_per_table = [
        ("Таблица 1 (Батајница — Овча)", ["8001", "8013"]),
        ("Таблица 2 (Овча — Батајница)", ["8006", "8340"]),
        ("Таблица 3 (Лазаревац/Ресник — Овча/Прокоп)", ["7100", "7108", "8307"]),
        ("Таблица 4 (Овча/Прокоп/Земун — Ресник/Лазаревац)", ["7101", "7107", "7111"]),
    ]
    for title, ids in sample_ids_per_table:
        print(f"\n  {title}:")
        for tid in ids:
            tr = schedule.get(tid)
            if not tr:
                continue
            first_stop = tr["stops"][0]
            last_stop = tr["stops"][-1]
            print(
                f"    {tid} ({tr['days']}): {tr['line']} | "
                f"{len(tr['stops'])} ост. | {first_stop['station']} {first_stop['time']} -> "
                f"{last_stop['station']} {last_stop['time']}"
            )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Парсер официального PDF расписания БГ:ВОЗ 2026/2027")
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF, help="Путь к исходному PDF")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT, help="Путь к выходному JSON")
    args = parser.parse_args()

    if not args.pdf.exists():
        print(f"Ошибка: файл {args.pdf} не найден.", file=sys.stderr)
        return 1

    schedule, meta = parse_pdf(args.pdf)
    atomic_write_json(args.output, schedule)
    print(f"Сохранено в {args.output} ({len(schedule)} поездов).\n")

    report = validate_schedule(schedule, meta)
    print_report(schedule, meta, report)

    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
