"""
Сборщик единых файлов расписания из промежуточных исходников data/schedule/sources/*.json:
  - склеивает сквозные поезда, разорванные между 2-3 PDF (в т.ч. без общей станции, как 820-827);
  - нормализует названия станций (кириллица, чистая латиница, search_key, ru, aliases, popular);
  - разделяет внутренние поезда Сербии (_staging/serbia.json) и международные (_staging/international_draft.json);
  - формирует единый справочник станций (_staging/stations.json);
  - создаёт пустой шаблон data/schedule/international.json ({}), если его ещё нет,
    не трогая боевые bg_voz.json и soko_regio.json.

Запуск (из корня репозитория):
    .venv\\Scripts\\python.exe scripts/build_schedules.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SOURCES_DIR = ROOT_DIR / "data" / "schedule" / "sources"
DEFAULT_STAGING_DIR = ROOT_DIR / "data" / "schedule" / "_staging"
INTERNATIONAL_STUB_PATH = ROOT_DIR / "data" / "schedule" / "international.json"

TYPE_PRIORITY = {"IC": 5, "IR": 4, "REx": 3, "Re": 2, "B": 1}

# Временно закрытые станции (на ремонте) — исключаются из итогового расписания и stations.json
CLOSED_STATIONS: set[str] = {"Нови Београд"}

# Иностранные станции: ключ (нижний регистр без диакритики) -> (cyr, lat, country, ru, aliases)
FOREIGN_STATIONS: dict[str, tuple[str, str, str, str, list[str]]] = {
    "zvornik novi": ("Зворник Нови (ЖРС)", "Zvornik Novi (ŽRS)", "BA", "Зворник Нови (БиГ)", ["Zvornik Novi", "Зворник Нови"]),
    "zvornik novi (zrs)": ("Зворник Нови (ЖРС)", "Zvornik Novi (ŽRS)", "BA", "Зворник Нови (БиГ)", ["Zvornik Novi", "Зворник Нови"]),
    "bijelo polje": ("Бијело Поље", "Bijelo Polje", "ME", "Биело-Поле", ["Бијело Поље", "Bijelo Polje"]),
    "bar": ("Бар", "Bar", "ME", "Бар", ["Bar", "Бар"]),
    "szeged": ("Сегед", "Szeged", "HU", "Сегед", ["Segedin", "Сегедин", "Szeged"]),
    "segedin": ("Сегед", "Szeged", "HU", "Сегед", ["Segedin", "Сегедин", "Szeged"]),
}

# Канонический словарь ключевых и нестандартных станций Сербии:
# ключ (нижний регистр без диакритики) -> (cyr, lat)
CANONICAL_RS_STATIONS: dict[str, tuple[str, str]] = {
    # Совместимость с bg_voz.json
    "beograd centar": ("Београд Центар", "Beograd Centar"),
    "novi beograd": ("Нови Београд", "Novi Beograd"),
    "tosin bunar": ("Тошин бунар", "Tošin bunar"),
    "zemun": ("Земун", "Zemun"),
    "zemunsko polje": ("Земун Поље", "Zemun Polje"),
    "zemun polje": ("Земун Поље", "Zemun Polje"),
    "altina": ("Алтина", "Altina"),
    "kamendin": ("Камендин", "Kamendin"),
    "batajnica": ("Батајница", "Batajnica"),
    "karadjordjev park": ("Карађорђев парк", "Karađorđev park"),
    "vukov spomenik": ("Вуков споменик", "Vukov spomenik"),
    "pancevacki most": ("Панчевачки мост", "Pančevački most"),
    "krnjaca most": ("Крњача мост", "Krnjača most"),
    "krnjaca": ("Крњача", "Krnjača"),
    "sebes": ("Себеш", "Sebeš"),
    "ovca": ("Овча", "Ovča"),
    "rakovica": ("Раковица", "Rakovica"),
    "knezevac": ("Кнежевац", "Kneževac"),
    "kijevo": ("Кијево", "Kijevo"),
    "resnik": ("Ресник", "Resnik"),
    "bela reka": ("Бела Река", "Bela Reka"),
    "barajevo": ("Барајево", "Barajevo"),
    "barajevo centar": ("Барајево Центар", "Barajevo Centar"),
    "veliki borak": ("Велики Борак", "Veliki Borak"),
    "leskovac kolubarski": ("Лесковац Колубарски", "Leskovac Kolubarski"),
    "stepojevac": ("Степојевац", "Stepojevac"),
    "vreoci": ("Вреоци", "Vreoci"),
    "lazarevac": ("Лазаревац", "Lazarevac"),
    "ripanj": ("Рипањ", "Ripanj"),
    "klenje": ("Клење", "Klenje"),
    "ralja": ("Раља", "Ralja"),
    "sopot kosmajski": ("Сопот Космајски", "Sopot Kosmajski"),
    "vlasko polje": ("Влашко Поље", "Vlaško Polje"),
    "mladenovac": ("Младеновац", "Mladenovac"),
    # Объединение сокращений Панчево и ключевые узлы Нови Сада
    "pancevo gl. st.": ("Панчево Главна", "Pančevo Glavna"),
    "pancevo glavna st.": ("Панчево Главна", "Pančevo Glavna"),
    "pancevo glavna stanica": ("Панчево Главна", "Pančevo Glavna"),
    "pancevo glavna": ("Панчево Главна", "Pančevo Glavna"),
    "pancevo varos": ("Панчево Варош", "Pančevo Varoš"),
    "pancevo streliste": ("Панчево Стрелиште", "Pančevo Strelište"),
    "pancevo vojlovica": ("Панчево Војловица", "Pančevo Vojlovica"),
    "tps novi sad": ("ТПС Нови Сад", "TPS Novi Sad"),
    "petrovaradin": ("Петроварадин", "Petrovaradin"),
    "novi sad (ranzirna)": ("Нови Сад (Ранжирна)", "Novi Sad (Ranžirna)"),
    "novi sad ranzirna": ("Нови Сад (Ранжирна)", "Novi Sad (Ranžirna)"),
    # Исправление опечаток диакритики и регистра из PDF
    "indjija": ("Инђија", "Inđija"),
    "indija": ("Инђија", "Inđija"),
    "sid": ("Шид", "Šid"),
    "ljutovo": ("Љутово", "Ljutovo"),
    "donji ljubes": ("Доњи Љубеш", "Donji Ljubeš"),
    "gornji ljubes": ("Горњи Љубеш", "Gornji Ljubeš"),
    "subotica predgradje": ("Суботица предграђе", "Subotica predgrađe"),
    "subotica predgrade": ("Суботица предграђе", "Subotica predgrađe"),
    "odzaci kalvarija": ("Оџаци Калварија", "Odžaci Kalvarija"),
    "banatsko novo selo": ("Банатско Ново Село", "Banatsko Novo Selo"),
    "prijepolje teretna": ("Пријепоље Теретна", "Prijepolje Teretna"),
    "uzice teretna": ("Ужице Теретна", "Užice Teretna"),
    "bor teretna": ("Бор Теретна", "Bor Teretna"),
    "lapovo varos": ("Лапово Варош", "Lapovo Varoš"),
    "lapovo ranzirna": ("Лапово Ранжирна", "Lapovo Ranžirna"),
    "prahovo pristaniste": ("Прахово Пристаниште", "Prahovo Pristanište"),
    "vrbas nova": ("Врбас Нова", "Vrbas Nova"),
    "orlovat stajaliste": ("Орловат стајалиште", "Orlovat stajalište"),
    "gilje stajaliste": ("Гиље", "Gilje"),
    "gilje": ("Гиље", "Gilje"),
    "resnik kragujevacki": ("Ресник Крагујевачки", "Resnik Kragujevački"),
    "lovcenac-mali idjos": ("Ловћенац-Мали Иђош", "Lovćenac-Mali Iđoš"),
    "kukujevci-erdevik": ("Кукујевци-Ердевик", "Kukujevci-Erdevik"),
    "petrovac-glozan": ("Петровац-Гложан", "Petrovac-Gložan"),
    "cerovo-razanj": ("Церово-Ражањ", "Cerovo-Ražanj"),
    "sikirica-ratari": ("Сикирица-Ратари", "Sikirica-Ratari"),
}

# Русские названия, синонимы и флаг popular для основных станций Сербии
# Ключ — каноническое кириллическое название (cyr)
STATION_ENRICHMENT: dict[str, dict[str, Any]] = {
    "Београд Центар": {
        "ru": "Белград Центр",
        "aliases": ["Прокоп", "Prokop", "Beograd", "Белград", "Београд"],
        "popular": True,
    },
    "ТПС Нови Сад": {
        "ru": "Нови-Сад (ТПС)",
        "aliases": ["Нови Сад", "Novi Sad", "Нови-Сад", "NS", "ТПС"],
        "popular": True,
    },
    "Петроварадин": {
        "ru": "Петроварадин (Нови-Сад)",
        "aliases": ["Нови Сад", "Novi Sad", "Нови-Сад", "Petrovaradin"],
        "popular": True,
    },
    "Нови Сад (Ранжирна)": {
        "ru": "Нови-Сад (Ранжирна)",
        "aliases": ["Нови Сад", "Novi Sad", "Ранжирна", "Ranžirna"],
        "popular": False,
    },
    "Суботица": {
        "ru": "Суботица",
        "aliases": ["Subotica"],
        "popular": True,
    },
    "Ниш": {
        "ru": "Ниш",
        "aliases": ["Nis", "Niš"],
        "popular": True,
    },
    "Ужице": {
        "ru": "Ужице",
        "aliases": ["Uzice", "Užice"],
        "popular": True,
    },
    "Ваљево": {
        "ru": "Валево",
        "aliases": ["Valjevo", "Ваљево"],
        "popular": True,
    },
    "Шид": {
        "ru": "Шид",
        "aliases": ["Sid", "Šid"],
        "popular": True,
    },
    "Сремска Митровица": {
        "ru": "Сремска-Митровица",
        "aliases": ["S.Mitrovica", "Sremska Mitrovica", "Митровица"],
        "popular": True,
    },
    "Вршац": {
        "ru": "Вршац",
        "aliases": ["Vrsac", "Vršac"],
        "popular": True,
    },
    "Панчево Главна": {
        "ru": "Панчево Главная",
        "aliases": ["Панчево", "Pancevo", "Pančevo"],
        "popular": True,
    },
    "Зрењанин": {
        "ru": "Зренянин",
        "aliases": ["Zrenjanin"],
        "popular": True,
    },
    "Краљево": {
        "ru": "Кралево",
        "aliases": ["Kraljevo", "Краљево"],
        "popular": True,
    },
    "Чачак": {
        "ru": "Чачак",
        "aliases": ["Cacak", "Čačak"],
        "popular": True,
    },
    "Зворник": {
        "ru": "Зворник",
        "aliases": ["Zvornik"],
        "popular": True,
    },
    "Земун": {"ru": "Земун", "aliases": ["Zemun"], "popular": False},
    "Батајница": {"ru": "Батайница", "aliases": ["Batajnica"], "popular": False},
    "Тошин бунар": {"ru": "Тошин Бунар", "aliases": ["Tosin bunar"], "popular": False},
    "Нови Београд": {"ru": "Нови-Београд", "aliases": ["Novi Beograd", "НБГ"], "popular": False},
    "Стара Пазова": {"ru": "Стара-Пазова", "aliases": ["Stara Pazova"], "popular": False},
    "Нова Пазова": {"ru": "Нова-Пазова", "aliases": ["Nova Pazova"], "popular": False},
    "Инђија": {"ru": "Инджия", "aliases": ["Indjija", "Inđija"], "popular": False},
    "Сремски Карловци": {"ru": "Сремски-Карловци", "aliases": ["Sremski Karlovci", "Карловци"], "popular": False},
    "Врбас Нова": {"ru": "Врбас", "aliases": ["Vrbas", "Врбас"], "popular": False},
    "Бачка Топола": {"ru": "Бачка-Топола", "aliases": ["Backa Topola"], "popular": False},
    "Сомбор": {"ru": "Сомбор", "aliases": ["Sombor"], "popular": False},
    "Кикинда": {"ru": "Кикинда", "aliases": ["Kikinda"], "popular": False},
    "Сента": {"ru": "Сента", "aliases": ["Senta"], "popular": False},
    "Рума": {"ru": "Рума", "aliases": ["Ruma"], "popular": False},
    "Шабац": {"ru": "Шабац", "aliases": ["Sabac", "Šabac"], "popular": False},
    "Лозница": {"ru": "Лозница", "aliases": ["Loznica"], "popular": False},
    "Лазаревац": {"ru": "Лазаревац", "aliases": ["Lazarevac"], "popular": False},
    "Младеновац": {"ru": "Младеновац", "aliases": ["Mladenovac"], "popular": False},
    "Пожега": {"ru": "Пожега", "aliases": ["Pozega", "Požega"], "popular": False},
    "Златибор": {"ru": "Златибор", "aliases": ["Zlatibor"], "popular": False},
    "Прибој": {"ru": "Прибой", "aliases": ["Priboj"], "popular": False},
    "Пријепоље Теретна": {"ru": "Приеполе", "aliases": ["Prijepolje", "Пријепоље"], "popular": False},
    "Пријепоље": {"ru": "Приеполе (город)", "aliases": ["Prijepolje"], "popular": False},
    "Велика Плана": {"ru": "Велика-Плана", "aliases": ["Velika Plana"], "popular": False},
    "Смедерево": {"ru": "Смедерево", "aliases": ["Smederevo"], "popular": False},
    "Пожаревац": {"ru": "Пожаревац", "aliases": ["Pozarevac", "Požarevac"], "popular": False},
    "Лапово": {"ru": "Лапово", "aliases": ["Lapovo"], "popular": False},
    "Јагодина": {"ru": "Ягодина", "aliases": ["Jagodina"], "popular": False},
    "Ћуприја": {"ru": "Чуприя", "aliases": ["Cuprija", "Ćuprija"], "popular": False},
    "Параћин": {"ru": "Парачин", "aliases": ["Paracin", "Paraćin"], "popular": False},
    "Сталаћ": {"ru": "Сталач", "aliases": ["Stalac", "Stalać"], "popular": False},
    "Крушевац": {"ru": "Крушевац", "aliases": ["Krusevac", "Kruševac"], "popular": False},
    "Крагујевац": {"ru": "Крагуевац", "aliases": ["Kragujevac"], "popular": False},
    "Врњачка Бања": {"ru": "Врнячка-Баня", "aliases": ["Vrnjacka Banja"], "popular": False},
    "Алексинац": {"ru": "Алексинац", "aliases": ["Aleksinac"], "popular": False},
    "Лесковац": {"ru": "Лесковац", "aliases": ["Leskovac"], "popular": False},
    "Зајечар": {"ru": "Заечар", "aliases": ["Zajecar", "Zaječar"], "popular": False},
    "Књажевац": {"ru": "Княжевац", "aliases": ["Knjazevac", "Knjaževac"], "popular": False},
    "Бор": {"ru": "Бор", "aliases": ["Bor"], "popular": False},
    "Мајданпек": {"ru": "Майданпек", "aliases": ["Majdanpek"], "popular": False},
    "Неготин": {"ru": "Неготин", "aliases": ["Negotin"], "popular": False},
    "Прахово Пристаниште": {"ru": "Прахово", "aliases": ["Prahovo"], "popular": False},
    "Рашка": {"ru": "Рашка", "aliases": ["Raska", "Raška"], "popular": False},
    "Рудница": {"ru": "Рудница", "aliases": ["Rudnica"], "popular": False},
    "Овча": {"ru": "Овча", "aliases": ["Ovca", "Ovča"], "popular": False},
    "Раковица": {"ru": "Раковица", "aliases": ["Rakovica"], "popular": False},
    "Ресник": {"ru": "Ресник", "aliases": ["Resnik"], "popular": False},
}


def make_search_key(text: str) -> str:
    """Строит ключ поиска в нижнем регистре латиницей без диакритики."""
    s = re.sub(r"\s+", " ", text).strip()
    s = s.replace("\u00d0", "Đ").replace("\u00f0", "đ")
    # На случай кириллицы
    cyr_map = {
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
    }
    s = "".join(cyr_map.get(ch, ch) for ch in s)
    s = s.replace("Đ", "dj").replace("đ", "dj")
    s = s.translate(str.maketrans({
        "Č": "c", "č": "c", "Ć": "c", "ć": "c",
        "Š": "s", "š": "s", "Ž": "z", "ž": "z",
    }))
    return s.lower()


def sr_lat_to_cyr(lat_text: str) -> str:
    """Точная сербская транслитерация Латиница -> Кириллица с сохранением регистра и диграфов."""
    s = lat_text.replace("\u00d0", "Đ").replace("\u00f0", "đ")
    # Исправляем сбойный регистр диграфов в PDF (LJutovo -> Ljutovo, Donji LJubeš -> Donji Ljubeš)
    s = re.sub(r"\bLJ([a-zčćđšž])", r"Lj\1", s)
    s = re.sub(r"\bNJ([a-zčćđšž])", r"Nj\1", s)
    s = re.sub(r"\bDŽ([a-zčćđšž])", r"Dž\1", s)

    # Сначала диграфы
    for src, dst in (
        ("DŽ", "Џ"), ("Dž", "Џ"), ("dž", "џ"),
        ("LJ", "Љ"), ("Lj", "Љ"), ("lj", "љ"),
        ("NJ", "Њ"), ("Nj", "Њ"), ("nj", "њ"),
    ):
        s = s.replace(src, dst)

    single = str.maketrans(
        "ABCČĆDĐEFGHIJKLMNOPRSTUVZŠŽabcčćdđefghijklmnoprstuvzšž",
        "АБЦЧЋДЂЕФГХИЈКЛМНОПРСТУВЗШЖабцчћдђефгхијклмнопрстувзшж",
    )
    return s.translate(single)


def sr_cyr_to_ru_fallback(cyr_text: str) -> str:
    """Базовая адаптация сербской кириллицы для русского поиска (если нет ручной записи в STATION_ENRICHMENT)."""
    s = cyr_text
    repl = {
        "Ј": "Й", "ј": "й",
        "Љ": "Ль", "љ": "ль",
        "Њ": "Нь", "њ": "нь",
        "Ђ": "Дж", "ђ": "дж",
        "Ћ": "Ч", "ћ": "ч",
        "Џ": "Дж", "џ": "дж",
    }
    return "".join(repl.get(ch, ch) for ch in s)


def resolve_station(raw_name: str) -> dict[str, Any]:
    """Нормализует сырое название станции и возвращает её полный мета-объект."""
    cleaned = re.sub(r"\s+", " ", raw_name).strip().replace("\u00d0", "Đ").replace("\u00f0", "đ")
    # Чистим артефактный регистр диграфов
    cleaned = re.sub(r"\bLJ([a-zčćđšž])", r"Lj\1", cleaned)
    cleaned = re.sub(r"\bNJ([a-zčćđšž])", r"Nj\1", cleaned)
    cleaned = re.sub(r"\bDŽ([a-zčćđšž])", r"Dž\1", cleaned)

    skey = make_search_key(cleaned)

    if skey in FOREIGN_STATIONS:
        cyr, lat, country, ru, aliases = FOREIGN_STATIONS[skey]
        return {
            "cyr": cyr,
            "lat": lat,
            "search_key": make_search_key(lat),
            "ru": ru,
            "aliases": aliases,
            "popular": False,
            "country": country,
        }

    if skey in CANONICAL_RS_STATIONS:
        cyr, lat = CANONICAL_RS_STATIONS[skey]
    else:
        lat = cleaned
        # Если первая буква строчная (как inđija) — поднимаем
        if lat and lat[0].islower():
            lat = lat[0].upper() + lat[1:]
        cyr = sr_lat_to_cyr(lat)

    enrich = STATION_ENRICHMENT.get(cyr, {})
    ru = enrich.get("ru") or sr_cyr_to_ru_fallback(cyr)
    aliases = list(enrich.get("aliases") or [])
    popular = bool(enrich.get("popular", False))

    return {
        "cyr": cyr,
        "lat": lat,
        "search_key": make_search_key(lat),
        "ru": ru,
        "aliases": aliases,
        "popular": popular,
        "country": "RS",
    }


def hhmm_to_minutes(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def merge_calendars(frags: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Объединяет объекты calendar из нескольких фрагментов одного поезда."""
    weekdays = set(range(7))
    exclude_holidays = False
    exclude_holiday_eve = False
    suspended = False
    active_ranges: list[dict[str, str]] = []
    seen_ranges: set[tuple[str, str]] = set()
    notes: list[str] = []

    for fr in frags:
        cal = fr.get("calendar") or {}
        wd = cal.get("weekdays")
        if wd:
            weekdays &= set(wd)
        exclude_holidays = exclude_holidays or bool(cal.get("exclude_holidays"))
        exclude_holiday_eve = exclude_holiday_eve or bool(cal.get("exclude_holiday_eve"))
        suspended = suspended or bool(cal.get("suspended"))
        for rng in cal.get("active_ranges") or []:
            key = (rng.get("from", ""), rng.get("to", ""))
            if key not in seen_ranges:
                seen_ranges.add(key)
                active_ranges.append({"from": key[0], "to": key[1]})
        note = (cal.get("note") or "").strip()
        if note and note not in notes:
            notes.append(note)

    wd_list = sorted(weekdays) if weekdays else [0, 1, 2, 3, 4, 5, 6]
    if wd_list == [0, 1, 2, 3, 4]:
        days_compat = "workdays"
    elif wd_list == [5, 6]:
        days_compat = "weekends"
    else:
        days_compat = "daily"

    return days_compat, {
        "weekdays": wd_list,
        "exclude_holidays": exclude_holidays,
        "exclude_holiday_eve": exclude_holiday_eve,
        "active_ranges": active_ranges,
        "suspended": suspended,
        "note": "; ".join(notes),
    }


def merge_train_fragments(
    train_num: str,
    raw_frags: list[tuple[str, dict[str, Any]]],
    station_registry: dict[str, dict[str, Any]],
    warnings_log: list[str],
) -> tuple[dict[str, Any], list[str], bool]:
    """
    Склеивает 1..N фрагментов одного номера поезда в единый маршрут.
    Возвращает (train_record, source_slugs, was_merged_across_files).
    """
    source_slugs = list(dict.fromkeys(slug for slug, _ in raw_frags))

    # 1. Нормализуем названия станций во всех фрагментах (пропуская временно закрытые станции)
    norm_frags: list[dict[str, Any]] = []
    for slug, tr in raw_frags:
        norm_stops = []
        for st in tr["stops"]:
            st_meta = resolve_station(st["station"])
            if st_meta["cyr"] in CLOSED_STATIONS:
                continue
            station_registry[st_meta["cyr"]] = st_meta
            norm_stops.append({
                "station": st_meta["cyr"],
                "arr": st["arr"],
                "dep": st["dep"],
                "time": st["time"],
                "day_offset": int(st.get("day_offset", 0)),
                "country": st_meta["country"],
            })
        if norm_stops:
            norm_frags.append({**tr, "slug": slug, "stops": norm_stops})

    # 2. Вычисляем базовое стартовое время каждого фрагмента и корректируем суточный сдвиг,
    #    если один фрагмент заканчивается поздно вечером (~21..23ч), а следующий начинается ~00..04ч
    def frag_start_min(fr: dict[str, Any]) -> int:
        s0 = fr["stops"][0]
        return hhmm_to_minutes(s0["arr"]) + s0["day_offset"] * 1440

    def frag_end_min(fr: dict[str, Any]) -> int:
        sl = fr["stops"][-1]
        return hhmm_to_minutes(sl["dep"]) + sl["day_offset"] * 1440

    # Проверка ночной склейки между фрагментами (например, 23:xx -> 00:xx)
    if len(norm_frags) > 1:
        starts = [frag_start_min(f) for f in norm_frags]
        has_late = any(m >= 20 * 60 for m in starts)
        has_early = any(m <= 4 * 60 for m in starts)
        if has_late and has_early:
            for fr in norm_frags:
                if frag_start_min(fr) <= 4 * 60:
                    for st in fr["stops"]:
                        st["day_offset"] += 1

    # 3. Собираем все остановки с абсолютным временем и объединяем совпадения одной станции
    merged_by_station: list[dict[str, Any]] = []

    all_stop_events: list[dict[str, Any]] = []
    for fr in norm_frags:
        for st in fr["stops"]:
            arr_abs = hhmm_to_minutes(st["arr"]) + st["day_offset"] * 1440
            dep_abs = hhmm_to_minutes(st["dep"]) + st["day_offset"] * 1440
            if dep_abs < arr_abs:
                dep_abs += 1440
            all_stop_events.append({
                "station": st["station"],
                "arr": st["arr"],
                "dep": st["dep"],
                "arr_abs": arr_abs,
                "dep_abs": dep_abs,
                "country": st["country"],
            })

    all_stop_events.sort(key=lambda e: (e["arr_abs"], e["dep_abs"]))

    for ev in all_stop_events:
        # Ищем уже добавленную такую же станцию в пределах 60 минут (стыковая или дублирующаяся остановка)
        matched = None
        for existing in merged_by_station:
            if existing["station"] == ev["station"] and abs(existing["arr_abs"] - ev["arr_abs"]) <= 60:
                matched = existing
                break
        if matched is None:
            merged_by_station.append(dict(ev))
        else:
            # Берём более раннее прибытие (из первого фрагмента) и более позднее отправление (из второго)
            if ev["arr_abs"] < matched["arr_abs"]:
                matched["arr_abs"] = ev["arr_abs"]
                matched["arr"] = ev["arr"]
            if ev["dep_abs"] > matched["dep_abs"]:
                matched["dep_abs"] = ev["dep_abs"]
                matched["dep"] = ev["dep"]

    # Упорядочиваем итоговые остановки хронологически
    merged_by_station.sort(key=lambda e: (e["arr_abs"], e["dep_abs"]))

    # Если при склейке из разных PDF две разные соседние станции попали на одну и ту же минуту
    # (опечатка сдвига строки в одном из PDF, например 727: Земун 20:55 vs Земун Поље 20:55),
    # оставляем более крупную/каноническую станцию и пишем предупреждение в отчёт
    if len(source_slugs) > 1:
        cleaned_stops: list[dict[str, Any]] = []
        for st in merged_by_station:
            if (
                cleaned_stops
                and st["arr_abs"] == cleaned_stops[-1]["dep_abs"]
                and st["station"] != cleaned_stops[-1]["station"]
            ):
                prev_st = cleaned_stops[-1]
                # Приоритет: крупный узел (Земун предпочтительнее Земун Поље)
                if prev_st["station"] == "Земун" and st["station"] == "Земун Поље":
                    warnings_log.append(
                        f"Поезд {train_num}: конфликт нулевого перегона ({prev_st['station']} {prev_st['dep']} == "
                        f"{st['station']} {st['arr']}); отброшена ошибочная строка «{st['station']}» из PDF"
                    )
                    continue
                if st["station"] == "Земун" and prev_st["station"] == "Земун Поље":
                    warnings_log.append(
                        f"Поезд {train_num}: конфликт нулевого перегона ({prev_st['station']} {prev_st['dep']} == "
                        f"{st['station']} {st['arr']}); отброшена ошибочная строка «{prev_st['station']}» из PDF"
                    )
                    cleaned_stops[-1] = st
                    continue
                warnings_log.append(
                    f"Поезд {train_num}: нулевой перегон между «{prev_st['station']}» ({prev_st['dep']}) "
                    f"и «{st['station']}» ({st['arr']})"
                )
            cleaned_stops.append(st)
        merged_by_station = cleaned_stops

    # Нормализуем day_offset относительно старта объединённого поезда (первая остановка всегда day_offset=0)
    base_day = merged_by_station[0]["arr_abs"] // 1440
    final_stops: list[dict[str, Any]] = []
    countries_set: set[str] = set()

    for idx, st in enumerate(merged_by_station):
        is_last = idx == len(merged_by_station) - 1
        compat_time = st["arr"] if is_last else st["dep"]
        time_abs = st["arr_abs"] if is_last else st["dep_abs"]
        day_offset = max(0, (time_abs // 1440) - base_day)
        countries_set.add(st["country"])
        final_stops.append({
            "station": st["station"],
            "arr": st["arr"],
            "dep": st["dep"],
            "time": compat_time,
            "day_offset": day_offset,
        })

    # 4. Объединяем метаданные поезда
    best_type = max(
        (fr.get("type", "Re") for fr in norm_frags),
        key=lambda t: TYPE_PRIORITY.get(t, 0),
    )
    brand = next((fr["brand"] for fr in norm_frags if fr.get("brand")), None)
    reservation = next((fr["reservation"] for fr in norm_frags if fr.get("reservation")), None)
    classes_set = set()
    for fr in norm_frags:
        classes_set.update(fr.get("classes") or ["2"])
    classes = sorted(classes_set)

    days_compat, calendar_obj = merge_calendars(norm_frags)

    notes: list[str] = []
    for fr in norm_frags:
        for n in fr.get("notes") or []:
            if n not in notes:
                notes.append(n)

    is_international = any(c != "RS" for c in countries_set)
    countries = sorted(countries_set, key=lambda c: (0 if c == "RS" else 1, c))

    line_str = f"{final_stops[0]['station']} — {final_stops[-1]['station']}"
    record: dict[str, Any] = {
        "line": line_str,
        "type": best_type,
        "brand": brand,
        "classes": classes,
        "reservation": reservation,
        "days": days_compat,
        "calendar": calendar_obj,
        "notes": notes,
        "scope": "international" if is_international else "serbia",
        "countries": countries,
        "transfer": None,
        "stops": final_stops,
    }

    was_merged = len(source_slugs) > 1 or len(raw_frags) > 1
    return record, source_slugs, was_merged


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

    parser = argparse.ArgumentParser(description="Сборщик _staging/serbia.json, international_draft.json и stations.json")
    parser.add_argument("--sources-dir", type=Path, default=DEFAULT_SOURCES_DIR)
    parser.add_argument("--staging-dir", type=Path, default=DEFAULT_STAGING_DIR)
    args = parser.parse_args()

    source_files = sorted(args.sources_dir.glob("*.json"))
    if not source_files:
        print(f"Ошибка: в {args.sources_dir} нет JSON-файлов. Сначала запустите scripts/parse_serbia_pdfs.py", file=sys.stderr)
        return 1

    # Группируем все фрагменты по номеру поезда
    fragments_by_train: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for src_path in source_files:
        data = json.loads(src_path.read_text(encoding="utf-8"))
        slug = data.get("slug") or src_path.stem
        for tr in data.get("trains") or []:
            fragments_by_train[tr["number"]].append((slug, tr))

    serbia: dict[str, dict[str, Any]] = {}
    international_draft: dict[str, dict[str, Any]] = {}
    station_registry: dict[str, dict[str, Any]] = {}
    merged_trains_report: list[dict[str, Any]] = []
    warnings_log: list[str] = []

    for train_num in sorted(fragments_by_train.keys(), key=lambda x: (int(x), x)):
        raw_frags = fragments_by_train[train_num]
        record, source_slugs, was_merged = merge_train_fragments(
            train_num, raw_frags, station_registry, warnings_log
        )

        if record["scope"] == "international":
            international_draft[train_num] = record
        else:
            serbia[train_num] = record

        if was_merged:
            merged_trains_report.append({
                "train": train_num,
                "scope": record["scope"],
                "type": record["type"],
                "sources": source_slugs,
                "line": record["line"],
                "stops": len(record["stops"]),
            })

    # Формируем единый справочник станций для _staging/stations.json (только станции из serbia.json)
    serbia_station_names = {
        st["station"]
        for tr in serbia.values()
        for st in tr["stops"]
    }
    stations_out: dict[str, dict[str, Any]] = {
        cyr: station_registry[cyr]
        for cyr in sorted(serbia_station_names)
    }

    # Создаём пустой шаблон data/schedule/international.json ({}), если его ещё нет
    if not INTERNATIONAL_STUB_PATH.exists():
        atomic_write_json(INTERNATIONAL_STUB_PATH, {})
        print(f"Создан пустой шаблон: {INTERNATIONAL_STUB_PATH}")

    atomic_write_json(args.staging_dir / "serbia.json", serbia)
    atomic_write_json(args.staging_dir / "international_draft.json", international_draft)
    atomic_write_json(args.staging_dir / "stations.json", stations_out)

    # Сохраняем отчёт сборки для анализа
    by_type = defaultdict(int)
    soko_count = 0
    suspended_count = 0
    for tr in serbia.values():
        by_type[tr["type"]] += 1
        if tr["brand"] == "Soko":
            soko_count += 1
        if tr["calendar"]["suspended"]:
            suspended_count += 1

    build_report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_files_count": len(source_files),
        "serbia_count": len(serbia),
        "serbia_by_type": dict(sorted(by_type.items())),
        "soko_count": soko_count,
        "suspended_count": suspended_count,
        "international_draft_count": len(international_draft),
        "international_trains": {k: v["line"] for k, v in international_draft.items()},
        "stations_count": len(stations_out),
        "popular_stations": [k for k, v in stations_out.items() if v["popular"]],
        "merged_trains_count": len(merged_trains_report),
        "merged_trains": merged_trains_report,
        "warnings": warnings_log,
    }
    atomic_write_json(args.staging_dir / "build_report.json", build_report)

    print(f"Собрано в {args.staging_dir}:")
    print(f"  - serbia.json:              {len(serbia)} поездов (по типам: {dict(by_type)}, из них Soko: {soko_count}, приостановлено '*': {suspended_count})")
    print(f"  - international_draft.json: {len(international_draft)} поездов -> {list(international_draft.keys())}")
    print(f"  - stations.json:            {len(stations_out)} уникальных станций (popular: {len(build_report['popular_stations'])})")
    print(f"  - Склеено сквозных поездов: {len(merged_trains_report)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
