"""
Парсер официальных PDF-расписаний «Србијавоз» на график 2026/2027
(папка data/schedule/pdfs_2026_2027/) на базе PyMuPDF (fitz).

Поддерживает:
  - обычный шаблон (станции слева, поезда справа, сверху вниз);
  - шаблон «бабочка» (станции по центру; левые поезда сверху вниз, правые снизу вверх);
  - многостраничные таблицы (перенос на следующую страницу) и по 2 таблицы на странице;
  - определение бренда Soko по логотипу-картинке между Vrsta voza и Broj voza;
  - локальный разбор легенд сносок (❶..❺, *, **) на каждой странице/таблице;
  - объединение двойных строк станций (arr/dep) и расчёт day_offset при переходе через полночь.

Сохраняет каждый распарсенный PDF отдельно в data/schedule/sources/<slug>.json.

Запуск (из корня репозитория):
    .venv\\Scripts\\python.exe scripts/parse_serbia_pdfs.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import pymupdf as fitz
except ImportError:
    import fitz  # type: ignore[no-redef]

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PDF_DIR = ROOT_DIR / "data" / "schedule" / "pdfs_2026_2027"
DEFAULT_SOURCES_DIR = ROOT_DIR / "data" / "schedule" / "sources"

# Преобразование кружковых цифр сносок к унифицированным ключам
CIRCLED_MAP: dict[str, str] = {
    "❶": "1", "❷": "2", "❸": "3", "❹": "4", "❺": "5", "❻": "6",
    "①": "1", "②": "2", "③": "3", "④": "4", "⑤": "5", "⑥": "6",
}

ROMAN_MONTHS: dict[str, int] = {
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6,
    "VII": 7, "VIII": 8, "IX": 9, "X": 10, "XI": 11, "XII": 12,
}

NON_STOP_MARKERS = {"│", "|", "¦", "-", "—", "–", "○", "●", "•", ""}
VALID_TRAIN_TYPES = {"IC", "IR", "REX", "RE", "B", "RG", "PT", "BG:VOZ"}


def make_slug(filename: str) -> str:
    """Формирует безопасный ASCII-slug из имени PDF-файла (кириллица и латиница)."""
    stem = Path(filename).stem
    # Сначала кириллица -> латиница
    cyr_to_lat = {
        "А": "a", "Б": "b", "В": "v", "Г": "g", "Д": "d", "Ђ": "dj", "Е": "e",
        "Ж": "z", "З": "z", "И": "i", "Ј": "j", "К": "k", "Л": "l", "Љ": "lj",
        "М": "m", "Н": "n", "Њ": "nj", "О": "o", "П": "p", "Р": "r", "С": "s",
        "Т": "t", "Ћ": "c", "У": "u", "Ф": "f", "Х": "h", "Ц": "c", "Ч": "c",
        "Џ": "dz", "Ш": "s",
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ђ": "dj", "е": "e",
        "ж": "z", "з": "z", "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj",
        "м": "m", "н": "n", "њ": "nj", "о": "o", "п": "p", "р": "r", "с": "s",
        "т": "t", "ћ": "c", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "c",
        "џ": "dz", "ш": "s",
        "Đ": "dj", "đ": "dj", "Č": "c", "č": "c", "Ć": "c", "ć": "c",
        "Š": "s", "š": "s", "Ž": "z", "ž": "z",
    }
    out = "".join(cyr_to_lat.get(ch, ch) for ch in stem).lower()
    out = re.sub(r"[^a-z0-9]+", "_", out).strip("_")
    return out


def normalize_train_type(raw_type: str) -> str:
    """Нормализует тип поезда: IC, IR, REx, Re."""
    t = re.sub(r"\s+", "", raw_type).strip()
    up = t.upper()
    if up == "IC":
        return "IC"
    if up == "IR":
        return "IR"
    if up == "REX":
        return "REx"
    if up == "RE":
        return "Re"
    if up == "B":
        return "B"
    return t


def normalize_classes(raw_cls: str) -> list[str]:
    """Разбирает строку Kolski razred ('1, 2', '1,2', '2') в массив ['1', '2'] / ['2']."""
    digits = re.findall(r"[12]", raw_cls or "")
    if not digits:
        return ["2"]
    return sorted(set(digits))


def normalize_time(raw_value: str) -> tuple[str | None, bool]:
    """
    Приводит текст времени ('9 50', '6.06', '17\\n16', '09:50', '1013') к строгому HH:MM.
    Возвращает (HH:MM | None, was_reformatted_typo).
    """
    cleaned = re.sub(r"\s+", " ", raw_value).strip()
    if cleaned in NON_STOP_MARKERS:
        return None, False

    m_colon = re.fullmatch(r"(\d{1,2}):(\d{2})", cleaned)
    if m_colon:
        h, m = int(m_colon.group(1)), int(m_colon.group(2))
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}", False

    m_sep = re.fullmatch(r"(\d{1,2})\s*[.,\s]\s*(\d{2})", cleaned)
    if m_sep:
        h, m = int(m_sep.group(1)), int(m_sep.group(2))
        if 0 <= h <= 23 and 0 <= m <= 59:
            was_dot = "." in cleaned or "," in cleaned
            return f"{h:02d}:{m:02d}", was_dot

    m_compact = re.fullmatch(r"(\d{2})(\d{2})", cleaned)
    if m_compact:
        h, m = int(m_compact.group(1)), int(m_compact.group(2))
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}", True

    return None, False


def hhmm_to_minutes(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def extract_page_tokens(page: Any) -> list[dict[str, Any]]:
    """
    Извлекает все текстовые спаны страницы с координатами.
    Если в одном спане случайно склеились «Broj voza 6001», разделяет их с оценкой X.
    """
    tokens: list[dict[str, Any]] = []
    text_dict = page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                txt = span.get("text", "").strip()
                if not txt:
                    continue
                x0, y0, x1, y1 = span["bbox"]
                # Редкий случай: "Broj voza 6001" в одном спане (Pančevo Vojlovica)
                m_bv = re.fullmatch(r"(Broj voza)\s+(\d{3,5})", txt)
                if m_bv:
                    mid = x0 + (x1 - x0) * 0.60
                    tokens.append({
                        "x0": x0, "y0": y0, "x1": mid, "y1": y1,
                        "cx": (x0 + mid) / 2.0, "cy": (y0 + y1) / 2.0,
                        "text": m_bv.group(1),
                    })
                    tokens.append({
                        "x0": mid, "y0": y0, "x1": x1, "y1": y1,
                        "cx": (mid + x1) / 2.0, "cy": (y0 + y1) / 2.0,
                        "text": m_bv.group(2),
                    })
                    continue
                tokens.append({
                    "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                    "cx": (x0 + x1) / 2.0, "cy": (y0 + y1) / 2.0,
                    "text": txt,
                })
    return tokens


def extract_page_lines(page: Any) -> list[dict[str, Any]]:
    """Собирает визуальные строки (группировка токенов по Y с допуском 3.5 pt)."""
    tokens = extract_page_tokens(page)
    tokens.sort(key=lambda t: (t["cy"], t["x0"]))
    lines: list[list[dict[str, Any]]] = []
    for tok in tokens:
        if lines and abs(lines[-1][0]["cy"] - tok["cy"]) < 3.5:
            lines[-1].append(tok)
        else:
            lines.append([tok])
    result = []
    for grp in lines:
        grp.sort(key=lambda t: t["x0"])
        result.append({
            "y0": min(t["y0"] for t in grp),
            "y1": max(t["y1"] for t in grp),
            "cy": sum(t["cy"] for t in grp) / len(grp),
            "x0": grp[0]["x0"],
            "x1": grp[-1]["x1"],
            "text": " ".join(t["text"] for t in grp),
            "tokens": grp,
        })
    return result


def parse_roman_date(day_str: str, month_roman: str, default_year: int = 2027) -> str | None:
    """Преобразует дату вида ('11', 'VI', 2027) -> '2027-06-11'."""
    month = ROMAN_MONTHS.get(month_roman.upper().strip())
    if not month:
        return None
    day = int(day_str)
    year = 2026 if month == 12 and day >= 13 and default_year == 2027 else default_year
    return f"{year:04d}-{month:02d}-{day:02d}"


def extract_active_ranges(note_text: str) -> list[dict[str, str]]:
    """Извлекает сезонные периоды вида 'do 10. VI 2027.g. i od 13. IX 2027.g.' или 'od 11.VI do 12.IX 2027.g.'."""
    ranges: list[dict[str, str]] = []
    year_match = re.findall(r"\b(202[6-8])\b", note_text)
    year = int(year_match[-1]) if year_match else 2027

    # 1) "od DD. ROM do DD. ROM" или "u periodu DD.ROM - DD.ROM" или "od DD.ROM - DD.ROM"
    m_between = re.search(
        r"(?:od|u periodu)\s+(\d{1,2})\.\s*([IVX]+)(?:\s*202\d\.?g?\.?)?\s*(?:do|-|–)\s*(\d{1,2})\.\s*([IVX]+)",
        note_text,
        flags=re.IGNORECASE,
    )
    if m_between:
        d_from = parse_roman_date(m_between.group(1), m_between.group(2), year)
        d_to = parse_roman_date(m_between.group(3), m_between.group(4), year)
        if d_from and d_to:
            ranges.append({"from": d_from, "to": d_to})
            return ranges

    # 2) "do DD. ROM ... i od DD. ROM" (два полусезона: зима-весна и осень)
    m_to = re.search(r"\bdo\s+(\d{1,2})\.\s*([IVX]+)", note_text, flags=re.IGNORECASE)
    m_from = re.search(r"\bod\s+(\d{1,2})\.\s*([IVX]+)", note_text, flags=re.IGNORECASE)
    if m_to:
        d_to = parse_roman_date(m_to.group(1), m_to.group(2), year)
        if d_to:
            ranges.append({"from": "2026-12-13", "to": d_to})
    if m_from:
        d_from = parse_roman_date(m_from.group(1), m_from.group(2), year)
        if d_from:
            ranges.append({"from": d_from, "to": "2027-12-11"})
    return ranges


def extract_legends_and_notes(
    pages_spec: list[tuple[Any, float, float]],
) -> tuple[dict[str, str], list[str]]:
    """
    Собирает сноски календаря ({'1': 'ne saobraća...', '*': '...', '**': '...'}) и общие примечания
    с указанных страниц/диапазонов Y (для одной логической таблицы).
    """
    legends: dict[str, str] = {}
    table_notes: list[str] = []

    for page, y_top, y_bot in pages_spec:
        lines = extract_page_lines(page)
        prev_star_key: str | None = None

        for ln in lines:
            if not (y_top <= ln["cy"] <= y_bot):
                continue
            txt = ln["text"].strip()
            low = txt.lower()

            # Продолжение двухстрочной сноски про автобусный подвоз Novi Sad - Novi Sad Ranžirna
            if prev_star_key and "autobuski prevoz" in low:
                legends[prev_star_key] = f"{legends[prev_star_key]} {txt}".strip()
                prev_star_key = None
                continue
            prev_star_key = None

            # Общие примечания таблицы (Rudnica и т.д.)
            if "vozovi privremeno saobraćaju do stanice" in low:
                table_notes.append(txt.strip("() "))
                continue
            if "rezervacija mesta je obavezna" in low:
                continue

            # Если в одной строке две сноски (например "❶ ne saobraća...   * privremeno ne saobraća")
            star_split = re.split(r"(?<!\*)\s+(?=\*\s*(?:privremeno|polazak))", txt, flags=re.IGNORECASE)
            for chunk in star_split:
                chunk = chunk.strip()
                if not chunk:
                    continue
                # Кружковая цифра в начале: ❶..❻ или ①..⑥ (отсекаем короткие ячейки шапки len <= 5)
                if chunk[0] in CIRCLED_MAP:
                    key = CIRCLED_MAP[chunk[0]]
                    body = chunk[1:].strip()
                    if len(body) > 5:
                        legends[key] = body
                elif re.match(r"^\*\s*\*", chunk):
                    body = re.sub(r"^\*\s*\*\s*", "", chunk).strip()
                    if len(body) > 5 and any(w in body.lower() for w in ("privremeno", "saobra", "autobus", "polazak")):
                        legends["**"] = body
                        if "autobus" in body.lower():
                            prev_star_key = "**"
                elif chunk.startswith("*"):
                    body = chunk[1:].strip()
                    if len(body) > 5 and any(w in body.lower() for w in ("privremeno", "saobra", "autobus", "polazak")):
                        legends["*"] = body
                        if "autobus" in body.lower():
                            prev_star_key = "*"

    return legends, table_notes


def parse_calendar_codes(
    raw_cell: str,
    legends: dict[str, str],
    unrecognized_log: list[dict[str, str]],
    context_label: str,
) -> tuple[str, dict[str, Any], list[str], bool]:
    """
    Преобразует строку кодов ячейки Kalendar saobraćaja ('❶', '*', '**', '❸', 'R❺')
    в (days_compat, calendar_obj, extra_notes, has_mandatory_reservation).
    """
    cleaned = raw_cell.strip()
    weekdays = [0, 1, 2, 3, 4, 5, 6]
    exclude_holidays = False
    exclude_holiday_eve = False
    active_ranges: list[dict[str, str]] = []
    suspended = False
    notes_parts: list[str] = []
    extra_notes: list[str] = []
    has_reservation = False

    if not cleaned:
        return (
            "daily",
            {
                "weekdays": weekdays,
                "exclude_holidays": False,
                "exclude_holiday_eve": False,
                "active_ranges": [],
                "suspended": False,
                "note": "",
            },
            [],
            False,
        )

    # Флаг обязательной резервации (R / R❺ / R ❸ в поездах на Бар)
    s = cleaned
    if re.search(r"\bR\b|^R(?=[❶-❻①-⑥\d\s*])", s):
        has_reservation = True
        s = re.sub(r"R", "", s).strip()

    # Извлекаем отдельные ключи сносок
    keys: list[str] = []
    if "**" in s or re.search(r"\*\s+\*", s):
        keys.append("**")
        s = re.sub(r"\*\s*\*", "", s)
    elif "*" in s:
        keys.append("*")
        s = s.replace("*", "")
    for ch in s:
        if ch in CIRCLED_MAP:
            keys.append(CIRCLED_MAP[ch])
        elif ch.isdigit():
            keys.append(ch)

    for key in keys:
        legend_text = legends.get(key)
        if not legend_text:
            unrecognized_log.append({
                "context": context_label,
                "code": key,
                "raw": cleaned,
                "reason": "Ключ сноски не найден в легенде таблицы",
            })
            notes_parts.append(f"[{key}]")
            continue

        low = legend_text.lower()
        # Случай автобусного подвоза (Novi Sad Ranžirna) — это примечание, не ограничение календаря!
        if "autobus" in low:
            extra_notes.append(legend_text)
            continue

        notes_parts.append(legend_text)
        matched_rule = False

        if "privremeno ne saobra" in low:
            suspended = True
            matched_rule = True

        if "ne saobra" in low and not suspended:
            if "subotom" in low and "nedeljom" in low:
                weekdays = [d for d in weekdays if d not in (5, 6)]
                matched_rule = True
            elif "nedeljom" in low:
                weekdays = [d for d in weekdays if d != 6]
                matched_rule = True
            elif "subotom" in low:
                weekdays = [d for d in weekdays if d != 5]
                matched_rule = True

            if "dan pre državnog praznika" in low or "dan pre drzavnog praznika" in low:
                exclude_holiday_eve = True
                matched_rule = True
            elif "državnim praznikom" in low or "drzavnim praznikom" in low:
                exclude_holidays = True
                matched_rule = True

        if "saobraća do" in low or "saobraća od" in low or "saobraća u periodu" in low:
            found_ranges = extract_active_ranges(legend_text)
            if found_ranges:
                active_ranges.extend(found_ranges)
                matched_rule = True

        if not matched_rule:
            unrecognized_log.append({
                "context": context_label,
                "code": key,
                "raw": legend_text,
                "reason": "Нераспознанный текст сноски",
            })

    # Обратно совместимое поле days
    if weekdays == [0, 1, 2, 3, 4]:
        days_compat = "workdays"
    elif weekdays == [5, 6]:
        days_compat = "weekends"
    else:
        days_compat = "daily"

    calendar_obj = {
        "weekdays": weekdays,
        "exclude_holidays": exclude_holidays,
        "exclude_holiday_eve": exclude_holiday_eve,
        "active_ranges": active_ranges,
        "suspended": suspended,
        "note": "; ".join(notes_parts),
    }
    return days_compat, calendar_obj, extra_notes, has_reservation


def collapse_stops_with_arr_dep(raw_stops: list[dict[str, str]]) -> list[dict[str, Any]]:
    """
    Объединяет две подряд идущие строки одной станции в одну остановку с arr/dep/time
    и рассчитывает day_offset при переходе через полночь.
    """
    if not raw_stops:
        return []

    grouped: list[tuple[str, list[str]]] = []
    for st in raw_stops:
        name = st["station"]
        tm = st["time"]
        if grouped and grouped[-1][0] == name:
            grouped[-1][1].append(tm)
        else:
            grouped.append((name, [tm]))

    stops: list[dict[str, Any]] = []
    day_offset = 0
    prev_min: int | None = None

    for idx, (name, times) in enumerate(grouped):
        arr = times[0]
        dep = times[-1]
        is_last = idx == len(grouped) - 1
        compat_time = arr if is_last else dep

        arr_min = hhmm_to_minutes(arr)
        if prev_min is not None and arr_min < prev_min - 60:
            day_offset += 1
        stop_day_offset = day_offset

        dep_min = hhmm_to_minutes(dep)
        if dep_min < arr_min - 60:
            day_offset += 1
            if not is_last:
                stop_day_offset = day_offset
        prev_min = dep_min

        stops.append({
            "station": name,
            "arr": arr,
            "dep": dep,
            "time": compat_time,
            "day_offset": stop_day_offset,
        })

    return stops


def clean_raw_station(name: str) -> str:
    """Базовая чистка сырого названия станции из PDF (детальная нормализация — в build_schedules.py)."""
    s = re.sub(r"\s+", " ", name).strip()
    s = s.replace("\u00d0", "Đ").replace("\u00f0", "đ")
    # Убираем прилипший маркер «z» у пограничной станции Bijelo Polje z
    if s == "Bijelo Polje z":
        s = "Bijelo Polje"
    return s


def is_auxiliary_row(station_text: str) -> bool:
    """Отсекает служебные строки 'iz', 'za', 'iz za', заголовки, даты и легенды."""
    s = re.sub(r"\s+", " ", station_text).strip().lower()
    if not s:
        return True
    if s in {"iz", "za", "iz za", "za iz", "↓", "↑", "↓ ↑"}:
        return True
    if any(k in s for k in (
        "vrsta voza", "broj voza", "kolski razred", "kalendar", "endar saobraćaja",
        "ne saobraća", "privremeno", "rezervacija mesta", "polazak autobusa",
        "autobuski prevoz", "saobraća do", "saobraća od", "saobraća u periodu",
        "xii 2026", "xii 2027", "vozovi privremeno",
    )):
        return True
    if s[0] in CIRCLED_MAP or s.startswith("*"):
        return True
    return False


def detect_table_blocks_on_page(page: Any) -> list[dict[str, Any]]:
    """
    Находит все заголовки таблиц ('Broj voza') на странице.
    Возвращает список описателей с координатами заголовка и границами Y.
    """
    tokens = extract_page_tokens(page)
    bv_tokens = [t for t in tokens if "broj voza" in t["text"].lower()]
    bv_tokens.sort(key=lambda t: t["cy"])

    blocks: list[dict[str, Any]] = []
    for idx, bv in enumerate(bv_tokens):
        y_top = (bv["y0"] - 35.0) if idx == 0 else (bv["y0"] - 25.0)
        y_bot = (bv_tokens[idx + 1]["y0"] - 25.0) if idx + 1 < len(bv_tokens) else page.rect.height
        blocks.append({
            "bv": bv,
            "y_top": max(0.0, y_top),
            "y_bot": y_bot,
        })
    return blocks


def parse_logical_table(
    pages_spec: list[tuple[Any, float, float]],
    pdf_name: str,
    table_idx: int,
    unrecognized_footnotes: list[dict[str, str]],
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Парсит одну логическую таблицу (занимающую 1 страницу, половину страницы или 2 страницы подряд).
    pages_spec: [(page, y_top, y_bot), ...], где на pages_spec[0] находится заголовок таблицы.
    Возвращает (layout_type: 'normal'|'butterfly', trains_list, typo_fixes).
    """
    first_page, y_top0, y_bot0 = pages_spec[0]
    tokens0 = [
        t for t in extract_page_tokens(first_page)
        if y_top0 <= t["cy"] <= y_bot0
    ]

    # Находим строки шапки: Vrsta voza, Broj voza, Kolski razred, Kalendar saobraćaja
    bv_tok = next(t for t in tokens0 if "broj voza" in t["text"].lower())
    vv_tok = next((t for t in tokens0 if "vrsta voza" in t["text"].lower()), None)
    kr_tok = next((t for t in tokens0 if "kolski razred" in t["text"].lower()), None)
    ks_tok = next(
        (t for t in tokens0 if "kalendar" in t["text"].lower() or "endar saobra" in t["text"].lower()),
        None,
    )

    header_y_end = max(
        t["y1"] for t in (bv_tok, vv_tok, kr_tok, ks_tok) if t is not None
    )

    # Все номера поездов в строке Broj voza (3-5 цифр)
    train_num_tokens = [
        t for t in tokens0
        if abs(t["cy"] - bv_tok["cy"]) <= 7.0
        and re.fullmatch(r"\d{3,5}", t["text"])
        and abs(t["cx"] - bv_tok["cx"]) > 15.0
    ]
    train_num_tokens.sort(key=lambda t: t["cx"])

    if not train_num_tokens:
        return "empty", [], []

    # Автоопределение шаблона: если есть поезда и слева, и справа от Broj voza -> бабочка!
    left_trains = [t for t in train_num_tokens if t["cx"] < bv_tok["x0"]]
    right_trains = [t for t in train_num_tokens if t["cx"] > bv_tok["x1"]]
    is_butterfly = bool(left_trains and right_trains)
    layout_type = "butterfly" if is_butterfly else "normal"

    # Определяем X-диапазон колонки станций
    if is_butterfly:
        st_x_min = max(t["x1"] for t in left_trains) + 2.0
        st_x_max = min(t["x0"] for t in right_trains) - 2.0
    else:
        st_x_min = 0.0
        st_x_max = min(t["x0"] for t in right_trains) - 2.0
        # Защита от слишком широкой зоны, если первый поезд правее заголовка
        st_x_max = min(st_x_max, bv_tok["x1"] + 6.0)

    # Строим X-границы каждой колонки поезда
    def make_col_bounds(col_toks: list[dict[str, Any]], side: str) -> list[dict[str, Any]]:
        res = []
        for i, tok in enumerate(col_toks):
            cx = tok["cx"]
            if i > 0:
                x_lo = (col_toks[i - 1]["cx"] + cx) / 2.0
            else:
                x_lo = (st_x_max if side == "right" else max(0.0, cx - 22.0))
            if i + 1 < len(col_toks):
                x_hi = (cx + col_toks[i + 1]["cx"]) / 2.0
            else:
                x_hi = (st_x_min if side == "left" else cx + 22.0)
            res.append({
                "num": tok["text"],
                "cx": cx,
                "x_lo": x_lo,
                "x_hi": x_hi,
                "side": side,  # 'left' (top->down) или 'right' (bottom->up в butterfly, top->down в normal)
                "direction": "down" if (not is_butterfly or side == "left") else "up",
            })
        return res

    columns: list[dict[str, Any]] = []
    if is_butterfly:
        columns.extend(make_col_bounds(left_trains, "left"))
        columns.extend(make_col_bounds(right_trains, "right"))
    else:
        columns.extend(make_col_bounds(right_trains, "right"))

    # Картинки логотипа Soko на первой странице (между Vrsta voza и Broj voza)
    soko_img_xs: list[tuple[float, float]] = []
    if vv_tok is not None and (bv_tok["cy"] - vv_tok["cy"]) > 15.0:
        for img in first_page.get_image_info(xrefs=True):
            ix0, iy0, ix1, iy1 = img["bbox"]
            icy = (iy0 + iy1) / 2.0
            if vv_tok["y0"] <= icy <= bv_tok["y1"] and (ix1 - ix0) < 40.0:
                soko_img_xs.append((ix0, ix1))

    # Считываем метаданные из шапки для каждой колонки
    for col in columns:
        x_lo, x_hi = col["x_lo"], col["x_hi"]

        def read_header_cell(row_tok: dict[str, Any] | None) -> str:
            if row_tok is None:
                return ""
            parts = [
                t["text"]
                for t in tokens0
                if x_lo <= t["cx"] < x_hi and abs(t["cy"] - row_tok["cy"]) <= 6.0
            ]
            return " ".join(parts).strip()

        raw_type = read_header_cell(vv_tok)
        raw_cls = read_header_cell(kr_tok)
        raw_cal = read_header_cell(ks_tok)

        has_soko_logo = any(
            ix0 <= col["cx"] <= ix1 or (x_lo <= (ix0 + ix1) / 2.0 < x_hi)
            for ix0, ix1 in soko_img_xs
        )

        col["type"] = normalize_train_type(raw_type) or "Re"
        col["classes"] = normalize_classes(raw_cls)
        col["raw_cal"] = raw_cal
        col["brand"] = "Soko" if has_soko_logo else None
        col["reservation"] = "mandatory" if has_soko_logo else None

    # Собираем строки станций и ячейки со всех страниц этой логической таблицы
    all_page_objs = [p for p, _, _ in pages_spec]
    # Для каждой колонки накапливаем сырые остановки по страницам (сверху вниз)
    col_raw_stops: dict[int, list[dict[str, str]]] = {i: [] for i in range(len(columns))}
    typo_fixes: list[dict[str, Any]] = []
    last_station_y_on_last_page = 0.0

    for p_idx, (page, y_top, y_bot) in enumerate(pages_spec):
        p_tokens = [
            t for t in extract_page_tokens(page)
            if y_top <= t["cy"] <= y_bot
        ]
        # На первой странице тело таблицы начинается ниже шапки
        body_y_start = (header_y_end + 1.5) if p_idx == 0 else (y_top + 10.0)

        # Собираем токены колонки станций
        st_tokens = [
            t for t in p_tokens
            if t["cy"] >= body_y_start
            and st_x_min - 2.0 <= t["cx"] <= st_x_max + 2.0
            # Для normal дополнительно проверяем, что это действительно левая колонка станций
            and (is_butterfly or t["x0"] < st_x_max - 10.0)
        ]
        st_tokens.sort(key=lambda t: (t["cy"], t["x0"]))

        # Группируем в строки станций по Y (допуск 4.0 pt)
        st_rows: list[list[dict[str, Any]]] = []
        for tok in st_tokens:
            if st_rows and abs(st_rows[-1][0]["cy"] - tok["cy"]) < 4.0:
                st_rows[-1].append(tok)
            else:
                st_rows.append([tok])

        # Фильтруем служебные строки (iz/za/легенды/даты)
        valid_rows: list[dict[str, Any]] = []
        for grp in st_rows:
            grp.sort(key=lambda t: t["x0"])
            st_name = clean_raw_station(" ".join(t["text"] for t in grp))
            if is_auxiliary_row(st_name):
                continue
            # Отсекаем строки-примечания, которые начинаются левее станций в butterfly
            if is_butterfly and grp[0]["x0"] < st_x_min - 15.0:
                continue
            # Отсекаем чисто числовые строки
            if re.fullmatch(r"[\d\s.,:│|\-–—]+", st_name):
                continue
            cy = sum(t["cy"] for t in grp) / len(grp)
            valid_rows.append({"cy": cy, "y0": min(t["y0"] for t in grp), "y1": max(t["y1"] for t in grp), "name": st_name})

        if not valid_rows:
            continue

        if p_idx == len(pages_spec) - 1:
            last_station_y_on_last_page = valid_rows[-1]["y1"]

        # Вычисляем Y-границы для каждой строки станций
        row_bounds: list[tuple[float, float, str]] = []
        for r_i, row in enumerate(valid_rows):
            ry = row["cy"]
            half_up = min(6.5, (ry - valid_rows[r_i - 1]["cy"]) / 2.0) if r_i > 0 else 5.5
            half_down = min(6.5, (valid_rows[r_i + 1]["cy"] - ry) / 2.0) if r_i + 1 < len(valid_rows) else 5.5
            row_bounds.append((ry - half_up, ry + half_down, row["name"]))

        # Токены времени в теле таблицы (вне колонки станций)
        body_y_lo = row_bounds[0][0]
        body_y_hi = row_bounds[-1][1]
        time_tokens = [
            t for t in p_tokens
            if body_y_lo <= t["cy"] <= body_y_hi
            and not (st_x_min <= t["cx"] <= st_x_max)
        ]

        # Заполняем остановки для каждой колонки
        for col_i, col in enumerate(columns):
            x_lo, x_hi = col["x_lo"], col["x_hi"]
            col_toks = [t for t in time_tokens if x_lo <= t["cx"] < x_hi]
            if not col_toks:
                continue

            for y_lo, y_hi, st_name in row_bounds:
                cell_toks = [t for t in col_toks if y_lo <= t["cy"] < y_hi]
                if not cell_toks:
                    continue
                cell_toks.sort(key=lambda t: (round(t["cy"], 0), t["x0"]))
                cell_raw = " ".join(t["text"] for t in cell_toks).strip()
                norm_t, was_typo = normalize_time(cell_raw)
                if norm_t is None:
                    continue
                if was_typo:
                    typo_fixes.append({
                        "file": pdf_name,
                        "train": col["num"],
                        "station": st_name,
                        "raw": cell_raw,
                        "fixed": norm_t,
                    })
                col_raw_stops[col_i].append({"station": st_name, "time": norm_t})

    # Парсим легенды сносок локально для этой логической таблицы
    legends, table_notes = extract_legends_and_notes(pages_spec)

    # Собираем итоговые записи поездов
    trains_out: list[dict[str, Any]] = []
    for col_i, col in enumerate(columns):
        raw_stops = col_raw_stops[col_i]
        if col["direction"] == "up":
            raw_stops = list(reversed(raw_stops))

        stops = collapse_stops_with_arr_dep(raw_stops)
        if len(stops) < 2:
            continue

        days_compat, calendar_obj, cal_notes, has_cal_res = parse_calendar_codes(
            col["raw_cal"],
            legends,
            unrecognized_footnotes,
            f"{pdf_name} [табл.{table_idx}] поезд {col['num']}",
        )

        reservation = col["reservation"] or ("mandatory" if has_cal_res else None)

        notes: list[str] = []
        if col["brand"] == "Soko":
            notes.append('U vozovima "Soko" rezervacija mesta je obavezna')
        notes.extend(table_notes)
        notes.extend(cal_notes)
        # Убираем дубли с сохранением порядка
        notes = list(dict.fromkeys(notes))

        trains_out.append({
            "number": col["num"],
            "type": col["type"],
            "brand": col["brand"],
            "classes": col["classes"],
            "reservation": reservation,
            "days": days_compat,
            "calendar": calendar_obj,
            "notes": notes,
            "stops": stops,
            "source_table": table_idx,
            "direction": col["direction"],
        })

    return layout_type, trains_out, typo_fixes


def check_pdf_validity(pdf_path: Path, doc: Any) -> tuple[bool, str]:
    """
    Проверяет, нужно ли обрабатывать PDF:
      - пропускает БГ:ВОЗ и международный сборник;
      - проверяет период действия графика (13. XII 2026 - 11. XII 2027) и наличие таблиц.
    """
    low_name = pdf_path.name.lower()
    if "bg_voz" in low_name or "bgvoz" in low_name:
        return False, "файл БГ:ВОЗ (обрабатывается отдельным парсером parse_bgvoz_pdf.py)"
    if "međunarodni" in low_name or "medjunarodni" in low_name:
        return False, "международный сборник (пропущен по спецификации)"

    full_text = "\n".join(page.get_text("text") for page in doc)
    has_tables = "broj voza" in full_text.lower() or "број воза" in full_text.lower()
    if not has_tables:
        return False, "нет таблиц поездов (пустой бланк без рейсов)"

    # Проверяем, не указан ли старый график 2025/2026 без 2026/2027
    has_2026_2027 = bool(
        re.search(r"13\.\s*XII\s*2026", full_text, flags=re.IGNORECASE)
        or (re.search(r"2026", full_text) and re.search(r"2027", full_text))
    )
    has_old_2025 = bool(re.search(r"14\.\s*XII\s*2025|2025\.\s*-\s*12\.\s*XII\s*2026", full_text, flags=re.IGNORECASE))
    if has_old_2025 and not has_2026_2027:
        return False, "устаревший график 2025/2026 в футере"
    if not has_2026_2027:
        return False, "в футере не найдено подтверждение графика 2026/2027"

    return True, "OK"


def parse_single_pdf(
    pdf_path: Path,
    unrecognized_footnotes: list[dict[str, str]],
) -> dict[str, Any]:
    """Обрабатывает один PDF-файл и возвращает структуру исходника для sources/<slug>.json."""
    doc = fitz.open(pdf_path)
    valid, reason = check_pdf_validity(pdf_path, doc)
    if not valid:
        return {
            "skipped": True,
            "reason": reason,
            "file": pdf_path.name,
            "slug": make_slug(pdf_path.name),
            "pages": len(doc),
        }

    # Группируем страницы в логические таблицы (с поддержкой переноса на 2-ю страницу и 2 таблиц на 1 странице)
    logical_tables: list[list[tuple[Any, float, float]]] = []
    for page in doc:
        blocks = detect_table_blocks_on_page(page)
        if not blocks:
            # Страница-продолжение предыдущей таблицы!
            if logical_tables:
                logical_tables[-1].append((page, 0.0, page.rect.height))
            continue
        for blk in blocks:
            logical_tables.append([(page, blk["y_top"], blk["y_bot"])])

    layouts: list[str] = []
    all_trains: list[dict[str, Any]] = []
    all_typos: list[dict[str, Any]] = []

    for tbl_i, pages_spec in enumerate(logical_tables, start=1):
        layout, trains, typos = parse_logical_table(
            pages_spec, pdf_path.name, tbl_i, unrecognized_footnotes
        )
        if layout != "empty":
            layouts.append(layout)
        all_trains.extend(trains)
        all_typos.extend(typos)

    layout_summary = "+".join(sorted(set(layouts))) if layouts else "unknown"
    return {
        "skipped": False,
        "file": pdf_path.name,
        "slug": make_slug(pdf_path.name),
        "pages": len(doc),
        "layout": layout_summary,
        "logical_tables": len(logical_tables),
        "parsed_at": datetime.now().isoformat(timespec="seconds"),
        "typo_fixes": all_typos,
        "trains": all_trains,
    }


def atomic_write_json(target: Path, payload: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Парсер официальных PDF «Србијавоз» 2026/2027")
    parser.add_argument("--pdf-dir", type=Path, default=DEFAULT_PDF_DIR, help="Папка с PDF")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_SOURCES_DIR, help="Папка для sources/*.json")
    args = parser.parse_args()

    if not args.pdf_dir.exists():
        print(f"Ошибка: папка {args.pdf_dir} не найдена.", file=sys.stderr)
        return 1

    # Очищаем старые sources/*.json перед полным пересбором, чтобы не оставались устаревшие файлы
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for old_json in args.out_dir.glob("*.json"):
        old_json.unlink()

    pdfs = sorted(args.pdf_dir.glob("*.pdf"))
    print(f"Найдено PDF-файлов в {args.pdf_dir}: {len(pdfs)}\n")

    unrecognized_footnotes: list[dict[str, str]] = []
    manifest_files: list[dict[str, Any]] = []
    total_trains = 0

    for pdf_path in pdfs:
        res = parse_single_pdf(pdf_path, unrecognized_footnotes)
        if res["skipped"]:
            print(f"  [SKIP] {pdf_path.name} -> {res['reason']}")
            manifest_files.append({
                "file": res["file"],
                "slug": res["slug"],
                "pages": res["pages"],
                "status": "skipped",
                "reason": res["reason"],
                "layout": "-",
                "trains": 0,
            })
            continue

        out_path = args.out_dir / f"{res['slug']}.json"
        atomic_write_json(out_path, res)
        cnt = len(res["trains"])
        total_trains += cnt
        print(
            f"  [OK]   {pdf_path.name} -> {out_path.name} | "
            f"стр.={res['pages']}, шаблон={res['layout']}, табл.={res['logical_tables']}, "
            f"поездов={cnt}, правок_времени={len(res['typo_fixes'])}"
        )
        manifest_files.append({
            "file": res["file"],
            "slug": res["slug"],
            "pages": res["pages"],
            "status": "ok",
            "reason": "",
            "layout": res["layout"],
            "logical_tables": res["logical_tables"],
            "trains": cnt,
            "typo_fixes": len(res["typo_fixes"]),
        })

    # Сохраняем манифест разбора в _staging/parse_manifest.json для отчёта и сборщика
    manifest = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "pdf_count": len(pdfs),
        "parsed_count": sum(1 for f in manifest_files if f["status"] == "ok"),
        "skipped_count": sum(1 for f in manifest_files if f["status"] == "skipped"),
        "total_train_fragments": total_trains,
        "unrecognized_footnotes": unrecognized_footnotes,
        "files": manifest_files,
    }
    atomic_write_json(ROOT_DIR / "data" / "schedule" / "_staging" / "parse_manifest.json", manifest)

    print(f"\nИтого обработано: {manifest['parsed_count']} из {len(pdfs)} PDF, "
          f"фрагментов поездов: {total_trains}, нераспознанных сносок: {len(unrecognized_footnotes)}")
    if unrecognized_footnotes:
        print("Нераспознанные сноски:")
        for uf in unrecognized_footnotes:
            print(f"  - {uf}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
