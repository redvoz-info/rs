import html
import json
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from google import genai

TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
TG_CHAT_IDS = [chat.strip() for chat in os.environ["TG_CHAT_ID"].split(",") if chat.strip()]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

VIBER_TOKEN = os.environ.get("VIBER_TOKEN", "").strip()
VIBER_USER_ID = os.environ.get("VIBER_USER_ID", "").strip()

API_URL = "https://www.srbvoz.rs/wp-json/wp/v2/info_post?per_page=10"
SITE_URL = "https://w3.srbvoz.rs/redvoznje"
STATE_FILE = "seen_news.json"

SCHEDULE_FILES = (
    os.path.join("data", "schedule", "bg_voz.json"),
    os.path.join("data", "schedule", "serbia.json"),
    os.path.join("data", "schedule", "soko_regio.json"),
)
STATIONS_FILE = os.path.join("data", "schedule", "stations.json")
BG_VOZ_FILE = os.path.join("data", "schedule", "bg_voz.json")

# Контекстные регулярки для безопасного извлечения 3-5-значных номеров поездов
TRAIN_NUM_RU_RE = re.compile(r"№\s*(\d{3,5})\b")
TRAIN_NUM_SR_RE = re.compile(r"(?:voz(?:a|ova)?\s*br\.?|br\.)\s*(\d{3,5})\b", re.IGNORECASE)

STATUS_DIR = os.path.join("data", "status")
STATUS_FILES = {
    "cancel": os.path.join(STATUS_DIR, "cancellations.json"),
    "delay": os.path.join(STATUS_DIR, "delays.json"),
    "bus": os.path.join(STATUS_DIR, "replacements.json"),
    "change": os.path.join(STATUS_DIR, "changes.json"),
}
# Отдельный файл закрытий станций (исключён из 2-дневной автоочистки STATUS_FILES)
STATION_CLOSURES_FILE = os.path.join(STATUS_DIR, "station_closures.json")

STATION_CLOSED_PREFIX_RU = "🚫 СТАНЦИЯ ЗАКРЫТА:"
STATION_CLOSED_PREFIX_SR = "🚫 STANICA ZATVORENA:"
STATION_OPENED_PREFIX_RU = "✅ СТАНЦИЯ ОТКРЫТА:"
STATION_OPENED_PREFIX_SR = "✅ STANICA OTVORENA:"
STATION_EVENT_STATUSES = ("station_closed", "station_opened")

# Таблица нормализации сербской и русской кириллицы + латинской диакритики для сопоставления станций
STATION_MATCH_CHAR_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "z", "з": "z", "и": "i", "й": "j", "ј": "j", "к": "k", "л": "l",
    "љ": "lj", "м": "m", "н": "n", "њ": "nj", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "c",
    "ћ": "c", "ш": "s", "щ": "sc", "ъ": "", "ы": "i", "ь": "", "э": "e",
    "ю": "ju", "я": "ja", "ђ": "dj", "џ": "dz",
    "đ": "dj", "č": "c", "ć": "c", "š": "s", "ž": "z",
}
STATION_CASE_SUFFIX_LONG = (
    r"(?:a|e|i|o|u|om|em|im|og|eg|oj|ej|ih|ov|ev|ij|ju|ja|je|ji|ah|ama|ima|ogo|ego|omu|emu)?"
)
STATION_CASE_SUFFIX_SHORT = r"(?:a|e|i|u|o|om|em)?"
STATUS_ORDER = ("cancel", "bus", "delay", "change")
STATUS_HEADERS_RU = {
    "cancel": "❌ ОТМЕНА",
    "bus": "🚌 ЗАМЕНА",
    "delay": "⏳ ОПОЗДАНИЕ",
    "change": "⚠️ ИЗМЕНЕНИЕ",
}
STATUS_HEADERS_SR = {
    "cancel": "❌ OTKAZANO",
    "bus": "🚌 ZAMENA AUTOBUSOM",
    "delay": "⏳ KAŠNJENJE",
    "change": "⚠️ IZMENA",
}

# Лишние формулировки в примечаниях к полной отмене, которые дублируют заголовок
REDUNDANT_CANCEL_NOTES = {
    "отмена",
    "отменен",
    "отменён",
    "отменена",
    "отменено",
    "отменены",
    "не будет курсировать",
    "не курсирует",
    "не пойдет",
    "не пойдёт",
    "не пойдут",
    "otkazano",
    "otkazan",
    "otkazani",
    "neće saobraćati",
    "ne saobraća",
    "izostaje",
}

# Таблица транслитерации сербской кириллицы в сербскую латиницу (для Viber)
SERBIAN_CYR_TO_LAT = {
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Ђ": "Đ", "Е": "E", "Ж": "Ž", "З": "Z", "И": "I",
    "Ј": "J", "К": "K", "Л": "L", "Љ": "Lj", "М": "M", "Н": "N", "Њ": "Nj", "О": "O", "П": "P", "Р": "R",
    "С": "S", "Т": "T", "Ћ": "Ć", "У": "U", "Ф": "F", "Х": "H", "Ц": "C", "Ч": "Č", "Џ": "Dž", "Ш": "Š",
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ђ": "đ", "е": "e", "ж": "ž", "з": "z", "и": "i",
    "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m", "н": "n", "њ": "nj", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "ћ": "ć", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "č", "џ": "dž", "ш": "š",
}

START_HOUR = 6             # Начало отправки: 06:00
END_HOUR = 22              # Конец отправки: 22:00 (ночной режим)
REQUEST_DELAY = 5          # Пауза 5 секунд при задержке ответа сервера
MAX_RETRIES = 3
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-2.5-flash-lite")  # Основная и резервная модели
GEMINI_RETRY_DELAYS = (10, 15)  # Паузы между повторными попытками при 503/сбое API
TIMEZONE = ZoneInfo("Europe/Belgrade")

client = genai.Client(api_key=GEMINI_API_KEY)


def load_schedules() -> dict[str, dict[str, str]]:
    # Загружаем локальные справочники расписаний (БГ:ВОЗ и Соко/Регио) без фильтрации по участкам
    schedules: dict[str, dict[str, str]] = {}
    for path in SCHEDULE_FILES:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                continue
            for train_num, info in raw.items():
                if not isinstance(info, dict):
                    continue
                stops = info.get("stops")
                dep_time = ""
                if isinstance(stops, list) and stops and isinstance(stops[0], dict):
                    dep_time = str(stops[0].get("time", "")).strip()
                schedules[str(train_num).strip()] = {
                    "line": str(info.get("line", "")).strip(),
                    "dep_time": dep_time,
                }
        except Exception as exc:
            print(f"Ошибка чтения справочника {path}: {exc}")
    return schedules


def load_seen():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_seen(seen_set):
    recent_ids = sorted(list(seen_set))[-200:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(recent_ids, f, ensure_ascii=False, indent=2)


def clean_html(html_text: str) -> str:
    soup = BeautifulSoup(html_text, "html.parser")
    return soup.get_text(" ", strip=True)


def get_latest_news():
    headers = {"User-Agent": "Mozilla/5.0"}
    posts = []

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(API_URL, headers=headers, timeout=30)
            response.raise_for_status()
            data = response.json()

            if isinstance(data, list) and len(data) > 0:
                posts = data
                break
            else:
                print(f"Попытка {attempt}: пустой ответ, ждём {REQUEST_DELAY} сек...")
        except Exception as e:
            print(f"Попытка {attempt}: ошибка ({e}), ждём {REQUEST_DELAY} сек...")

        if attempt < MAX_RETRIES:
            time.sleep(REQUEST_DELAY)

    items = []
    for post in posts:
        title = clean_html(post["title"]["rendered"])
        content = clean_html(post["content"]["rendered"])
        link = post.get("link", SITE_URL)
        items.append({
            "id": post["id"],
            "date": post["date"],
            "text": f"{title}. {content}",
            "link": link
        })

    # Возвращаем от старых к новым
    return list(reversed(items))


def format_post_date_iso(iso_date: str) -> str:
    # Преобразуем дату публикации WordPress в YYYY-MM-DD
    try:
        return datetime.fromisoformat(iso_date).date().isoformat()
    except (TypeError, ValueError):
        return datetime.now(TIMEZONE).date().isoformat()


def normalize_route_ru(route: str) -> str:
    # Приводим сербскую кириллицу в названии маршрута к естественному русскому виду
    out = route or ""
    phrase_replacements = (
        ("Београд Центар", "Белград Центр"),
        ("Београд", "Белград"),
        ("Кијево", "Киево"),
        ("Степојевац", "Степоевац"),
        ("Барајево", "Бараево"),
    )
    for src, dst in phrase_replacements:
        out = out.replace(src, dst)

    char_replacements = (
        ("Љ", "Ль"), ("љ", "ль"),
        ("Њ", "Нь"), ("њ", "нь"),
        ("Ђ", "Дж"), ("ђ", "дж"),
        ("Ћ", "Ч"), ("ћ", "ч"),
        ("Џ", "Дж"), ("џ", "дж"),
        ("Ј", "Й"), ("ј", "й"),
    )
    for src, dst in char_replacements:
        out = out.replace(src, dst)
    return out


def cyr_to_lat(text: str) -> str:
    # Точная транслитерация сербской кириллицы в сербскую латиницу
    if not text:
        return ""
    chars = list(str(text))
    out = []
    for i, ch in enumerate(chars):
        mapped = SERBIAN_CYR_TO_LAT.get(ch)
        if not mapped:
            out.append(ch)
            continue
        if ch in ("Љ", "Њ", "Џ"):
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            prv = chars[i - 1] if i > 0 else ""
            if nxt.isupper() or (not nxt.islower() and prv.isupper()):
                out.append(mapped.upper())
            else:
                out.append(mapped)
        else:
            out.append(mapped)
    return "".join(out)


def _strip_dates_and_times(text: str) -> str:
    # Убираем даты (Д.М.ГГ / Д.М.ГГГГ), время (ЧЧ:ММ), годы и минуты задержки, чтобы не путать их с номерами поездов
    cleaned = re.sub(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\.?", " ", text)
    cleaned = re.sub(r"\b\d{1,2}:\d{2}\b", " ", cleaned)
    cleaned = re.sub(r"\b20\d{2}\.?\s*(?:god\w*|г\.?|год\w*)", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d{1,3}\s*(?:min\w*|мин\w*|sat\w*|час\w*)", " ", cleaned, flags=re.IGNORECASE)
    return cleaned


def extract_train_numbers_from_text(ru_text: str = "", serbian_text: str = "") -> list[str]:
    # Извлекаем 3-5-значные номера поездов строго по контексту (сначала из ru_text, затем fallback по сербскому тексту)
    found: list[str] = []
    seen_nums: set[str] = set()

    if ru_text:
        cleaned_ru = _strip_dates_and_times(ru_text)
        for num in TRAIN_NUM_RU_RE.findall(cleaned_ru):
            if 2020 <= int(num) <= 2039:
                continue
            if num not in seen_nums:
                found.append(num)
                seen_nums.add(num)

    if not found and serbian_text:
        cleaned_sr = _strip_dates_and_times(serbian_text)
        for num in TRAIN_NUM_SR_RE.findall(cleaned_sr):
            if 2020 <= int(num) <= 2039:
                continue
            if num not in seen_nums:
                found.append(num)
                seen_nums.add(num)

    return found


def extract_matched_trains(serbian_text: str, schedule_data: dict[str, dict[str, str]]) -> list[str]:
    # Детерминированно находим 3-5-значные номера поездов из локального справочника расписаний
    if not schedule_data:
        return []
    cleaned = _strip_dates_and_times(serbian_text)
    matched: list[str] = []
    seen_nums: set[str] = set()
    # Сначала контекстные совпадения (voz br. / br.), затем остальные 3-5-значные числа из справочника
    candidates = TRAIN_NUM_SR_RE.findall(cleaned) + re.findall(r"\b\d{3,5}\b", cleaned)
    for num in candidates:
        if 2020 <= int(num) <= 2039 and num not in schedule_data:
            continue
        if num in schedule_data and num not in seen_nums:
            matched.append(num)
            seen_nums.add(num)
    return matched


def _call_gemini_json(prompt: str) -> dict:
    # Запрашиваем структурированный JSON у Gemini с повторами и переключением на резервную модель
    last_error = None
    for model_name in GEMINI_MODELS:
        total_attempts = len(GEMINI_RETRY_DELAYS) + 1
        for attempt in range(1, total_attempts + 1):
            try:
                res = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config={"response_mime_type": "application/json"},
                )
                raw_text = (res.text or "").strip()
                if not raw_text:
                    raise ValueError(f"Пустой ответ модели {model_name}")
                parsed = json.loads(raw_text)
                if isinstance(parsed, dict):
                    return parsed
                raise ValueError(f"Некорректный JSON-ответ модели {model_name}: {parsed}")
            except Exception as exc:
                last_error = exc
                print(
                    f"Gemini ошибка ({model_name}, попытка {attempt}/{total_attempts}): {exc}"
                )
                if attempt <= len(GEMINI_RETRY_DELAYS):
                    delay = GEMINI_RETRY_DELAYS[attempt - 1]
                    print(f"Ждём {delay} сек перед повтором...")
                    time.sleep(delay)
        if model_name != GEMINI_MODELS[-1]:
            print(f"Переключение с модели {model_name} на резервную...")

    raise last_error


def _parse_iso_date(value: str) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _build_date_range(date_start_raw: str, date_end_raw: str, fallback_iso: str) -> tuple[list[str], str]:
    # Формируем список дат YYYY-MM-DD (до 60 дней) и человекочитаемую метку для заголовка
    start_dt = _parse_iso_date(date_start_raw) or _parse_iso_date(fallback_iso) or datetime.now(TIMEZONE)
    end_dt = _parse_iso_date(date_end_raw) or start_dt

    start_d = start_dt.date()
    end_d = end_dt.date()
    if start_d > end_d:
        start_d, end_d = end_d, start_d

    span = min((end_d - start_d).days, 60)
    effective_end = start_d + timedelta(days=span)
    date_keys = [(start_d + timedelta(days=i)).isoformat() for i in range(span + 1)]

    if start_d == effective_end:
        date_label = start_d.strftime("%d.%m.%Y")
    else:
        date_label = f"{start_d.strftime('%d.%m.%Y')}–{effective_end.strftime('%d.%m.%Y')}"

    return date_keys, date_label


def _clean_note(note: str, status: str) -> str:
    cleaned = str(note or "").strip().strip("()")
    if not cleaned:
        return ""
    if status == "cancel" and cleaned.lower() in REDUNDANT_CANCEL_NOTES:
        return ""
    return cleaned


def _clean_train_time(value: str) -> str:
    raw = str(value or "").strip().replace(",", ":")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", raw)
    if not m:
        return ""
    h, mn = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mn <= 59:
        return f"{h:02d}:{mn:02d}"
    return ""


def _build_schedule_train_entry(
    train_num: str,
    status: str,
    schedule_data: dict[str, dict[str, str]],
    note_ru: str = "",
    note_sr: str = "",
) -> dict[str, str]:
    info = schedule_data[train_num]
    line = info.get("line", "")
    return {
        "number": train_num,
        "status": status,
        "time": _clean_train_time(info.get("dep_time", "")),
        "route_ru": normalize_route_ru(line),
        "route_sr": cyr_to_lat(line),
        "note_ru": _clean_note(note_ru, status),
        "note_sr": _clean_note(note_sr, status),
    }


def analyze_news(
    serbian_text: str,
    fallback_date_iso: str,
    schedule_data: dict[str, dict[str, str]],
) -> dict:
    # Детерминированно находим поезда из локальных справочников и передаём их в промпт как контроль полноты
    matched_trains = extract_matched_trains(serbian_text, schedule_data)
    matched_hint = ""
    if matched_trains:
        matched_hint = (
            f"\nKnown schedule train numbers found in the text (MUST include every one of them): "
            f"{', '.join(matched_trains)}\n"
        )

    prompt = f"""Analyze this Srbijavoz news alert and extract structured JSON data for ALL trains across Serbia (BG:VOZ, Soko, Regio, InterCity).

CRITICAL CLASSIFICATION RULE (CLASSIFY BY BODY CONTENT, NOT HEADLINE):
Srbijavoz titles almost ALL posts as "Izmena saobraćaja..." even when trains are actually cancelled!
IGNORE the word "Izmena" in the headline and classify EACH train strictly by what actually happens to it in the body:
- "cancel": train will NOT run / is cancelled fully or on part of its route ("neće saobraćati", "izostaje", "otkazan", "otkazuje se", "ne saobraća", "obustavljen") WITHOUT a replacement bus.
- "bus": replacement bus ("autobuski prevoz", "organizovan autobus", "prevoz autobusima") is organized on all or part of the route.
- "delay": train is delayed ("kasni", "kašnjenje", "zakašnjenje").
- "change": ONLY if the train is NOT cancelled, NOT replaced by bus, and NOT delayed (e.g. time/stop/platform change, single-track works, or restored normal traffic).

SPECIAL STATION CLOSURE / REOPENING NEWS TYPES (when a station/stop itself is temporarily closed or reopened):
- "station_closed": a railway station or stop is temporarily closed for boarding/alighting (e.g. broken escalators, repairs, trains passing without stopping, "stanica/stajalište zatvoreno", "ne vrši prijem i otpremu putnika", "bez zaustavljanja", "kvar eskalatora"):
  * Set "general_status": "station_closed" (and keep "trains": [] unless specific individual train numbers are separately cancelled/delayed/replaced by bus).
  * "general_ru" MUST start strictly with "🚫 СТАНЦИЯ ЗАКРЫТА:" followed by the station name and reason (e.g. "🚫 СТАНЦИЯ ЗАКРЫТА: Вуков споменик — станция временно закрыта для посадки и высадки пассажиров (не работают эскалаторы)").
  * "general_sr" MUST start strictly with "🚫 STANICA ZATVORENA:" followed by the station name and reason in Serbian Latin (e.g. "🚫 STANICA ZATVORENA: Vukov spomenik — stanica je privremeno zatvorena za prijem i otpremu putnika (kvar eskalatora)").
- "station_opened": a previously closed station/stop is reopened ("stanica/stajalište ponovo otvoreno", "ponovo uspostavljen prijem i otprema putnika", "vozovi ponovo staju u stanici", "eskalatori ponovo rade"):
  * Set "general_status": "station_opened" and "trains": [].
  * "general_ru" MUST start strictly with "✅ СТАНЦИЯ ОТКРЫТА:" followed by the station name and brief note.
  * "general_sr" MUST start strictly with "✅ STANICA OTVORENA:" followed by the station name and brief note in Serbian Latin.

RULES:
- Extract EVERY train number mentioned in the news (never skip any train; never confuse years like 2026 with train numbers).{matched_hint}
- Different trains in the same news can have DIFFERENT statuses (e.g., one "cancel", another "bus").
- Dates: extract event date_start and date_end in YYYY-MM-DD. If single day, set date_end equal to date_start. If not stated, use {fallback_date_iso}.
- For each train provide:
  - "number": digits only (e.g. "8323", "540")
  - "status": "cancel" | "bus" | "delay" | "change"
  - "time": departure time in HH:MM (or "" if not mentioned)
  - "route_ru": origin and destination in Russian with em-dash (e.g. "Ресник — Овча")
  - "route_sr": origin and destination in Serbian Latin with em-dash (e.g. "Resnik — Ovča")
  - "note_ru" / "note_sr": leave EMPTY "" for full cancellations! Fill ONLY when essential to understand an exception: partial cancellation section (e.g. "отменён на участке Шид — Сремска Митровица" / "otkazan na relaciji Šid — Sremska Mitrovica"), bus section, or delay ("+25 мин" / "+25 min"). NEVER write reasons like "по техническим причинам" or "системы BG:VOZ".
- If the news is about station closure/reopening, fill "general_status" ("station_closed" or "station_opened"), "general_ru" and "general_sr" using the exact required prefixes above.
- Otherwise, if the news has NO specific train numbers at all, leave "trains": [] and fill "general_status", "general_ru" (1 ultra-short Russian phrase, max 12 words), "general_sr" (1 ultra-short Serbian Latin phrase, max 12 words). Otherwise leave general_ru and general_sr empty "".

Return JSON ONLY:
{{
  "date_start": "2026-12-11",
  "date_end": "2026-12-11",
  "trains": [
    {{
      "number": "8323",
      "status": "cancel",
      "time": "14:20",
      "route_ru": "Ресник — Овча",
      "route_sr": "Resnik — Ovča",
      "note_ru": "",
      "note_sr": ""
    }}
  ],
  "general_status": "change",
  "general_ru": "",
  "general_sr": ""
}}

News:
{serbian_text}"""

    parsed = _call_gemini_json(prompt)
    return normalize_analysis(parsed, fallback_date_iso, matched_trains, schedule_data)


def _ensure_station_prefix(text: str, prefix: str) -> str:
    # Гарантируем, что текст уведомления о закрытии/открытии станции начинается строго с нужного префикса
    cleaned = str(text or "").strip()
    if not cleaned:
        return prefix
    if cleaned.startswith(prefix):
        return cleaned
    # Если модель указала префикс без двоеточия или с лишним пробелом — аккуратно выравниваем
    base = prefix.rstrip(":")
    if cleaned.startswith(base):
        rest = cleaned[len(base):].lstrip(": ").strip()
        return f"{prefix} {rest}" if rest else prefix
    return f"{prefix} {cleaned}"


def normalize_analysis(
    parsed: dict,
    fallback_date_iso: str,
    matched_trains: list[str],
    schedule_data: dict[str, dict[str, str]],
) -> dict:
    # Валидируем и нормализуем JSON-ответ Gemini, страхуя поезда из локальных справочников
    date_keys, date_label = _build_date_range(
        parsed.get("date_start", ""),
        parsed.get("date_end", ""),
        fallback_date_iso,
    )

    valid_statuses = set(STATUS_ORDER)
    valid_general_statuses = valid_statuses | set(STATION_EVENT_STATUSES)
    raw_general_status = str(parsed.get("general_status", "change")).strip().lower()
    general_status = raw_general_status if raw_general_status in valid_general_statuses else "change"
    general_ru = str(parsed.get("general_ru", "")).strip()
    general_sr = str(parsed.get("general_sr", "")).strip()

    # Подстраховка по префиксам на случай, если модель забыла выставить general_status
    if "🚫 СТАНЦИЯ ЗАКРЫТА" in general_ru.upper() or "🚫 STANICA ZATVORENA" in general_sr.upper():
        general_status = "station_closed"
    elif "✅ СТАНЦИЯ ОТКРЫТА" in general_ru.upper() or "✅ STANICA OTVORENA" in general_sr.upper():
        general_status = "station_opened"

    if general_status == "station_closed":
        general_ru = _ensure_station_prefix(general_ru, STATION_CLOSED_PREFIX_RU)
        general_sr = _ensure_station_prefix(general_sr, STATION_CLOSED_PREFIX_SR)
    elif general_status == "station_opened":
        general_ru = _ensure_station_prefix(general_ru, STATION_OPENED_PREFIX_RU)
        general_sr = _ensure_station_prefix(general_sr, STATION_OPENED_PREFIX_SR)

    raw_trains = parsed.get("trains")
    if not isinstance(raw_trains, list):
        raw_trains = []

    trains: list[dict[str, str]] = []
    seen_train_nums: set[str] = set()
    default_train_status = general_status if general_status in valid_statuses else "change"

    for entry in raw_trains:
        if not isinstance(entry, dict):
            continue
        num_match = re.search(r"\b\d{3,5}\b", str(entry.get("number", "")))
        if not num_match:
            continue
        num = num_match.group(0)
        # Отсекаем календарный год (2020–2039), если такого поезда нет в справочнике
        if num not in schedule_data and 2020 <= int(num) <= 2039:
            continue
        if num in seen_train_nums:
            continue

        raw_st = str(entry.get("status", "")).strip().lower()
        status = raw_st if raw_st in valid_statuses else default_train_status
        note_ru = _clean_note(entry.get("note_ru", ""), status)
        note_sr = _clean_note(entry.get("note_sr", ""), status)

        if num in schedule_data:
            # Для известных поездов берём точные время и маршрут из локального справочника
            item = _build_schedule_train_entry(num, status, schedule_data, note_ru, note_sr)
            # Если в справочнике не было времени отправления, оставляем время из ответа модели
            if not item["time"]:
                item["time"] = _clean_train_time(entry.get("time", ""))
        else:
            route_ru = str(entry.get("route_ru", "")).strip()
            route_sr = str(entry.get("route_sr", "")).strip() or cyr_to_lat(route_ru)
            item = {
                "number": num,
                "status": status,
                "time": _clean_train_time(entry.get("time", "")),
                "route_ru": route_ru,
                "route_sr": route_sr,
                "note_ru": note_ru,
                "note_sr": note_sr,
            }

        trains.append(item)
        seen_train_nums.add(num)

    # Защита от пропуска: дозаполняем известные поезда, найденные в тексте, если модель их упустила
    if matched_trains:
        fallback_status = trains[0]["status"] if trains else default_train_status
        for num in matched_trains:
            if num not in seen_train_nums and num in schedule_data:
                trains.append(_build_schedule_train_entry(num, fallback_status, schedule_data))
                seen_train_nums.add(num)

    return {
        "date_keys": date_keys,
        "date_label": date_label,
        "trains": trains,
        "general_status": general_status,
        "general_ru": general_ru,
        "general_sr": general_sr,
    }


def _format_train_line(train: dict[str, str], lang: str) -> str:
    num = train["number"]
    t_str = train["time"]
    route = train["route_ru"] if lang == "ru" else train["route_sr"]
    note = train["note_ru"] if lang == "ru" else train["note_sr"]

    parts = [f"- № {num}"]
    if t_str:
        parts.append(f"({t_str})")
    if route:
        parts.append(route)
    if note:
        parts.append(f"({note})")
    return " ".join(parts)


def format_messages(analysis: dict) -> tuple[str, str]:
    # Детерминированно собираем сообщения для Telegram (ru) и Viber (sr) с группировкой по статусам
    date_label = analysis["date_label"]
    trains = analysis["trains"]
    general_status = analysis.get("general_status", "change")

    ru_blocks = []
    sr_blocks = []

    if general_status in STATION_EVENT_STATUSES:
        gen_ru = analysis.get("general_ru", "").strip()
        gen_sr = analysis.get("general_sr", "").strip()
        if general_status == "station_closed":
            gen_ru = _ensure_station_prefix(gen_ru, STATION_CLOSED_PREFIX_RU)
            gen_sr = _ensure_station_prefix(gen_sr, STATION_CLOSED_PREFIX_SR)
        else:
            gen_ru = _ensure_station_prefix(gen_ru, STATION_OPENED_PREFIX_RU)
            gen_sr = _ensure_station_prefix(gen_sr, STATION_OPENED_PREFIX_SR)
        ru_blocks.append(gen_ru)
        sr_blocks.append(gen_sr)

    if trains:
        grouped: dict[str, list[dict[str, str]]] = {st: [] for st in STATUS_ORDER}
        for train in trains:
            st = train["status"]
            if st in grouped:
                grouped[st].append(train)

        for st in STATUS_ORDER:
            items = grouped[st]
            if not items:
                continue
            ru_header = f"{STATUS_HEADERS_RU[st]} ({date_label})"
            sr_header = f"{STATUS_HEADERS_SR[st]} ({date_label})"
            ru_lines = [_format_train_line(t, "ru") for t in items]
            sr_lines = [_format_train_line(t, "sr") for t in items]
            ru_blocks.append(ru_header + "\n" + "\n".join(ru_lines))
            sr_blocks.append(sr_header + "\n" + "\n".join(sr_lines))

        return "\n\n".join(ru_blocks), "\n\n".join(sr_blocks)

    if ru_blocks or sr_blocks:
        return "\n\n".join(ru_blocks), "\n\n".join(sr_blocks)

    # Общая новость без конкретных номеров поездов
    ru_header = f"{STATUS_HEADERS_RU.get(general_status, STATUS_HEADERS_RU['change'])} ({date_label})"
    sr_header = f"{STATUS_HEADERS_SR.get(general_status, STATUS_HEADERS_SR['change'])} ({date_label})"
    gen_ru = analysis.get("general_ru", "").strip()
    gen_sr = analysis.get("general_sr", "").strip()

    ru_text = f"{ru_header}\n{gen_ru}" if gen_ru else ru_header
    sr_text = f"{sr_header}\n{gen_sr}" if gen_sr else sr_header
    return ru_text, sr_text


def send_to_telegram(text: str) -> bool:
    if not TG_CHAT_IDS:
        print("Telegram: список TG_CHAT_ID пуст, пропуск.")
        return False
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    any_sent = False
    for chat_id in TG_CHAT_IDS:
        try:
            data = {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            }
            resp = requests.post(url, json=data, timeout=15)
            resp.raise_for_status()
            any_sent = True
            print(f"Telegram: отправлено в {chat_id}")
        except Exception as e:
            print(f"Telegram ошибка ({chat_id}): {e}")
    return any_sent


def send_to_viber(text: str) -> bool:
    if not VIBER_TOKEN or not VIBER_USER_ID:
        print("Viber: не заданы VIBER_TOKEN или VIBER_USER_ID, пропуск.")
        return False

    url = "https://chatapi.viber.com/pa/post"
    headers = {"X-Viber-Auth-Token": VIBER_TOKEN}
    payload = {
        "from": VIBER_USER_ID,
        "type": "text",
        "text": text
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=15)
        res_json = resp.json()
        if res_json.get("status") == 0:
            print("Viber: пост успешно опубликован в канал")
            return True
        print(f"Viber ошибка API: {res_json}")
        return False
    except Exception as e:
        print(f"Viber ошибка запроса: {e}")
        return False


def _load_status_file(filepath: str) -> dict:
    # Загружаем JSON-файл статусов; при отсутствии возвращаем пустой словарь
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    return {}


def _save_status_file(filepath: str, data: dict):
    # Сохраняем JSON-файл статусов с отсортированными ключами
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def _save_station_closures_file(filepath: str, data: dict):
    # Сохраняем закрытия станций, сортируя только названия станций и сохраняя порядок полей записи
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    ordered = {key: data[key] for key in sorted(data.keys())}
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(ordered, f, ensure_ascii=False, indent=2)
        f.write("\n")


def cleanup_expired_station_closures(now: datetime | None = None):
    # Удаляем запись о закрытии станции ТОЛЬКО если указан until (не null) и until < today (Europe/Belgrade)
    if not os.path.exists(STATION_CLOSURES_FILE):
        return
    data = _load_status_file(STATION_CLOSURES_FILE)
    today_date = (now or datetime.now(TIMEZONE)).date()
    filtered = {}
    changed = False

    for station_key, entry in data.items():
        if not isinstance(entry, dict):
            changed = True
            continue
        until_raw = entry.get("until")
        if until_raw:
            try:
                until_date = datetime.strptime(str(until_raw).strip(), "%Y-%m-%d").date()
                if until_date < today_date:
                    changed = True
                    continue
            except ValueError:
                pass
        filtered[station_key] = entry

    if changed:
        _save_station_closures_file(STATION_CLOSURES_FILE, filtered)
        print(f"Очистка истёкших закрытий станций: обновлён {STATION_CLOSURES_FILE}")


def _normalize_for_station_match(text: str) -> str:
    # Приводим кириллицу (сербскую и русскую) и сербскую латиницу к единому нижнему регистру ASCII
    if not text:
        return ""
    out_chars = []
    for ch in str(text).lower():
        mapped = STATION_MATCH_CHAR_MAP.get(ch)
        if mapped is not None:
            out_chars.append(mapped)
        elif "a" <= ch <= "z" or "0" <= ch <= "9":
            out_chars.append(ch)
        else:
            out_chars.append(" ")
    return re.sub(r"\s+", " ", "".join(out_chars)).strip()


def _build_station_word_regex(word: str) -> str:
    # Строим регулярное выражение для одного нормализованного слова с учётом падежей и беглой гласной
    if len(word) <= 2:
        return re.escape(word)
    if len(word) == 3:
        stem = word[:-1] if word[-1] in "aeiou" and len(word) >= 3 else word
        return re.escape(stem) + STATION_CASE_SUFFIX_SHORT

    # Беглая гласная в сербских названиях на -ar/-ac/-ak/-an (centar -> centra, lazarevac -> lazarevca)
    if len(word) >= 5 and word[-2:] in ("ar", "ac", "ak", "an"):
        prefix = re.escape(word[:-2])
        last = re.escape(word[-1])
        return f"{prefix}a?{last}{STATION_CASE_SUFFIX_LONG}"

    # Прилагательные на -ki/-gi/-hi (pancevacki -> pancevackog/pancevackom/pancevackij)
    if len(word) >= 5 and word[-2:] in ("ki", "gi", "hi"):
        return re.escape(word[:-1]) + STATION_CASE_SUFFIX_LONG

    # Окончания на гласную (batajnica -> batajnici/batajnice, ovca -> ovci, novi -> novom)
    if word[-1] in "aeiou" and len(word) >= 4:
        stem = word[:-1]
        if stem.endswith("k") and len(stem) >= 4:
            return re.escape(stem[:-1]) + "[kc]" + STATION_CASE_SUFFIX_LONG
        return re.escape(stem) + STATION_CASE_SUFFIX_LONG

    return re.escape(word) + STATION_CASE_SUFFIX_LONG


def _compile_station_variant_regex(norm_variant: str) -> re.Pattern | None:
    words = [w for w in norm_variant.split() if w]
    if not words:
        return None
    parts = [_build_station_word_regex(w) for w in words]
    pattern = r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)"
    return re.compile(pattern)


def load_station_catalog() -> list[dict]:
    # Загружаем канонические станции (сербская кириллица) из stations.json и bg_voz.json с вариантами и алиасами
    station_entries: dict[str, dict[str, set[str]]] = {}

    if os.path.exists(STATIONS_FILE):
        try:
            with open(STATIONS_FILE, "r", encoding="utf-8") as f:
                raw_stations = json.load(f)
            if isinstance(raw_stations, dict):
                for key, meta in raw_stations.items():
                    if not isinstance(meta, dict):
                        continue
                    canonical = str(meta.get("cyr") or key).strip()
                    if not canonical:
                        continue
                    bucket = station_entries.setdefault(
                        canonical, {"primary": set(), "aliases": set()}
                    )
                    for field in ("cyr", "lat", "search_key", "ru"):
                        val = str(meta.get(field) or "").strip()
                        if val:
                            bucket["primary"].add(val)
                    bucket["primary"].add(normalize_route_ru(canonical))
                    for alias in meta.get("aliases") or []:
                        alias_str = str(alias or "").strip()
                        if alias_str:
                            bucket["aliases"].add(alias_str)
        except Exception as exc:
            print(f"Ошибка чтения справочника станций {STATIONS_FILE}: {exc}")

    if os.path.exists(BG_VOZ_FILE):
        try:
            with open(BG_VOZ_FILE, "r", encoding="utf-8") as f:
                bg_data = json.load(f)
            if isinstance(bg_data, dict):
                for train in bg_data.values():
                    if not isinstance(train, dict):
                        continue
                    for stop in train.get("stops") or []:
                        if not isinstance(stop, dict):
                            continue
                        canonical = str(stop.get("station") or "").strip()
                        if not canonical:
                            continue
                        bucket = station_entries.setdefault(
                            canonical, {"primary": set(), "aliases": set()}
                        )
                        bucket["primary"].add(canonical)
                        bucket["primary"].add(cyr_to_lat(canonical))
                        bucket["primary"].add(normalize_route_ru(canonical))
        except Exception as exc:
            print(f"Ошибка чтения станций из {BG_VOZ_FILE}: {exc}")

    catalog: list[dict] = []
    for canonical, groups in station_entries.items():
        compiled_variants: list[tuple[re.Pattern, int, int]] = []
        seen_norm: set[str] = set()

        for is_primary, raw_set in ((1, groups["primary"]), (0, groups["aliases"])):
            for raw_val in raw_set:
                norm = _normalize_for_station_match(raw_val)
                if not norm or norm in seen_norm:
                    continue
                seen_norm.add(norm)
                regex = _compile_station_variant_regex(norm)
                if regex:
                    compiled_variants.append((regex, is_primary, len(norm)))

        if compiled_variants:
            catalog.append({"canonical": canonical, "variants": compiled_variants})

    return catalog


def _match_stations_in_fragment(fragment: str, catalog: list[dict], take_all_non_overlapping: bool) -> list[str]:
    norm_text = _normalize_for_station_match(fragment)
    if not norm_text:
        return []

    hits: list[dict] = []
    for item in catalog:
        best_for_station = None
        for regex, is_primary, norm_len in item["variants"]:
            m = regex.search(norm_text)
            if not m:
                continue
            cand = {
                "canonical": item["canonical"],
                "start": m.start(),
                "end": m.end(),
                "span_len": m.end() - m.start(),
                "is_primary": is_primary,
                "norm_len": norm_len,
            }
            if best_for_station is None or (
                cand["is_primary"],
                cand["span_len"],
                -cand["start"],
            ) > (
                best_for_station["is_primary"],
                best_for_station["span_len"],
                -best_for_station["start"],
            ):
                best_for_station = cand
        if best_for_station is not None:
            hits.append(best_for_station)

    if not hits:
        return []

    if take_all_non_overlapping:
        # Выбираем неперекрывающиеся совпадения с приоритетом длины и основного имени
        hits.sort(key=lambda h: (-h["span_len"], -h["is_primary"], h["start"]))
        accepted: list[dict] = []
        for hit in hits:
            overlaps = any(
                not (hit["end"] <= prev["start"] or hit["start"] >= prev["end"])
                for prev in accepted
            )
            if not overlaps:
                accepted.append(hit)
        accepted.sort(key=lambda h: h["start"])
        return [h["canonical"] for h in accepted]

    # В большом тексте берём наиболее надёжное и раннее совпадение
    hits.sort(key=lambda h: (-h["is_primary"], h["start"], -h["span_len"]))
    return [hits[0]["canonical"]]


def _extract_station_event_body(text: str, marker: str) -> str:
    if not text:
        return ""
    idx = text.upper().find(marker.upper())
    if idx == -1:
        return ""
    body = text[idx + len(marker):].lstrip(": ").strip()
    # Берём первую строку/абзац уведомления о станции
    return body.splitlines()[0].strip() if body else ""


def _extract_station_event_head(body: str) -> str:
    if not body:
        return ""
    # Название станции обычно идёт до тире, открывающей скобки или конца предложения
    head = re.split(r"\s+[—–-]\s+|\(|\.\s+", body, maxsplit=1)[0].strip()
    return head or body


def _extract_station_reason(body: str) -> str:
    if not body:
        return ""
    parts = re.split(r"\s+[—–-]\s+", body, maxsplit=1)
    reason = parts[1].strip() if len(parts) > 1 and len(parts[1].strip()) >= 4 else body.strip()
    if reason:
        reason = reason[0].upper() + reason[1:]
    return reason


def _extract_closure_until(texts: list[str], today_date) -> str | None:
    # Ищем конечную дату закрытия («до DD.MM.YYYY», «do DD.MM.YYYY», «zaključno sa ...», ISO YYYY-MM-DD)
    combined = "\n".join(t for t in texts if t)
    if not combined:
        return None

    iso_m = re.search(r"(?:do|до|по|until)\s+(20\d{2}-\d{2}-\d{2})\b", combined, re.IGNORECASE)
    if iso_m:
        try:
            return datetime.strptime(iso_m.group(1), "%Y-%m-%d").date().isoformat()
        except ValueError:
            pass

    full_m = re.search(
        r"(?:do|zaključno\s+sa|zakljucno\s+sa|до|по)\s+(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})\.?",
        combined,
        re.IGNORECASE,
    )
    if full_m:
        d, m, y = int(full_m.group(1)), int(full_m.group(2)), int(full_m.group(3))
        try:
            return datetime(y, m, d).date().isoformat()
        except ValueError:
            pass

    short_m = re.search(
        r"(?:do|zaključno\s+sa|zakljucno\s+sa|до|по)\s+(\d{1,2})\.\s*(\d{1,2})\.?(?!\d)(?!\s*(?:čas|cas|sat|h\b|ч\b|час))",
        combined,
        re.IGNORECASE,
    )
    if short_m:
        d, m = int(short_m.group(1)), int(short_m.group(2))
        y = today_date.year
        try:
            cand = datetime(y, m, d).date()
            if cand < today_date:
                cand = datetime(y + 1, m, d).date()
            return cand.isoformat()
        except ValueError:
            pass

    return None


def _resolve_stations_from_texts(
    ru_body: str,
    sr_body: str,
    raw_serbian_text: str,
    catalog: list[dict],
) -> list[str]:
    # 1) Приоритет: заголовочная часть сводки (название станции до тире/описания)
    for head in (_extract_station_event_head(ru_body), _extract_station_event_head(sr_body)):
        found = _match_stations_in_fragment(head, catalog, take_all_non_overlapping=True)
        if found:
            return found

    # 2) Полная строка сводки RU / SR
    for body in (ru_body, sr_body):
        found = _match_stations_in_fragment(body, catalog, take_all_non_overlapping=False)
        if found:
            return found

    # 3) Сырой сербский текст: сначала фрагменты рядом со словами stanica / stajalište
    if raw_serbian_text:
        ctx_matches = re.findall(
            r"(?:stanic\w*|stajališt\w*|stajalist\w*|станиц\w*|стајалишт\w*)\s+[^.,;\n]{2,60}",
            raw_serbian_text,
            flags=re.IGNORECASE,
        )
        for ctx in ctx_matches:
            found = _match_stations_in_fragment(ctx, catalog, take_all_non_overlapping=False)
            if found:
                return found

        found = _match_stations_in_fragment(raw_serbian_text, catalog, take_all_non_overlapping=False)
        if found:
            return found

    return []


def update_station_closures(
    ru_text: str,
    sr_text: str,
    raw_serbian_text: str = "",
    now: datetime | None = None,
) -> list[str]:
    # Обновляем data/status/station_closures.json при новостях о закрытии или открытии станции
    ru_upper = (ru_text or "").upper()
    sr_upper = (sr_text or "").upper()

    is_closed_event = (
        "🚫 СТАНЦИЯ ЗАКРЫТА" in ru_upper or "🚫 STANICA ZATVORENA" in sr_upper
    )
    is_opened_event = (
        "✅ СТАНЦИЯ ОТКРЫТА" in ru_upper or "✅ STANICA OTVORENA" in sr_upper
    )

    if not is_closed_event and not is_opened_event:
        return []

    catalog = load_station_catalog()
    today_date = (now or datetime.now(TIMEZONE)).date()

    if is_closed_event:
        ru_body = _extract_station_event_body(ru_text, "🚫 СТАНЦИЯ ЗАКРЫТА")
        sr_body = _extract_station_event_body(sr_text, "🚫 STANICA ZATVORENA")
        stations = _resolve_stations_from_texts(ru_body, sr_body, raw_serbian_text, catalog)
        if not stations:
            print("Закрытие станции: не удалось сопоставить название станции со справочником.")
            return []

        reason_ru = _extract_station_reason(ru_body) or "Станция временно закрыта"
        reason_sr = _extract_station_reason(sr_body) or "Stanica je privremeno zatvorena"
        until_iso = _extract_closure_until([raw_serbian_text, sr_text, ru_text], today_date)

        closures = _load_status_file(STATION_CLOSURES_FILE)
        for st in stations:
            closures[st] = {
                "status": "closed",
                "reason_ru": reason_ru,
                "reason_sr": reason_sr,
                "since": today_date.isoformat(),
                "until": until_iso,
            }
        _save_station_closures_file(STATION_CLOSURES_FILE, closures)
        print(f"Закрытие станций обновлено в {STATION_CLOSURES_FILE}: {stations}")
        return stations

    # Событие открытия ранее закрытой станции
    ru_body = _extract_station_event_body(ru_text, "✅ СТАНЦИЯ ОТКРЫТА")
    sr_body = _extract_station_event_body(sr_text, "✅ STANICA OTVORENA")
    stations = _resolve_stations_from_texts(ru_body, sr_body, raw_serbian_text, catalog)
    if not stations:
        print("Открытие станции: не удалось сопоставить название станции со справочником.")
        return []

    closures = _load_status_file(STATION_CLOSURES_FILE)
    removed: list[str] = []
    for st in stations:
        if st in closures:
            del closures[st]
            removed.append(st)

    if removed:
        _save_station_closures_file(STATION_CLOSURES_FILE, closures)
        print(f"Станции открыты и удалены из {STATION_CLOSURES_FILE}: {removed}")
    return removed


def rotate_status_files(now: datetime | None = None):
    # Удаляем записи старше вчерашнего дня по времени Europe/Belgrade (только для STATUS_FILES, не для station_closures.json)
    current_date = (now or datetime.now(TIMEZONE)).date()
    cutoff_date = current_date - timedelta(days=1)

    for filepath in STATUS_FILES.values():
        if not os.path.exists(filepath):
            continue
        data = _load_status_file(filepath)
        filtered = {}
        changed = False
        for date_key, trains in data.items():
            try:
                parsed_date = datetime.strptime(date_key, "%Y-%m-%d").date()
            except ValueError:
                changed = True
                continue
            if parsed_date >= cutoff_date:
                filtered[date_key] = trains
            else:
                changed = True

        if changed:
            _save_status_file(filepath, filtered)
            print(f"Ротация статусов: обновлён {filepath}")

    # Для station_closures.json автоудаление выполняется только при истёкшем until < today
    cleanup_expired_station_closures(now)


def update_train_statuses(
    analysis: dict,
    now: datetime | None = None,
    ru_text: str = "",
    serbian_text: str = "",
):
    # Записываем статусы поездов из структурированного JSON с безопасным контекстным fallback для 3-5-значных номеров
    trains = list(analysis.get("trains") or [])
    if not trains and (ru_text or serbian_text):
        fallback_status = analysis.get("general_status", "change")
        if fallback_status in STATUS_FILES:
            for num in extract_train_numbers_from_text(ru_text=ru_text, serbian_text=serbian_text):
                trains.append({"number": num, "status": fallback_status, "note_ru": ""})

    if not trains:
        print("Номера поездов не найдены, пропуск записи статуса.")
        return

    current_dt = now or datetime.now(TIMEZONE)
    cutoff_date = current_dt.date() - timedelta(days=1)
    valid_dates = []
    for date_key in analysis.get("date_keys", []):
        try:
            parsed_date = datetime.strptime(date_key, "%Y-%m-%d").date()
            if parsed_date >= cutoff_date:
                valid_dates.append(date_key)
        except ValueError:
            continue

    if not valid_dates:
        return

    # Группируем поезда по целевому файлу статуса (принимаем только валидные 3-5-значные номера)
    per_status: dict[str, dict[str, str]] = {}
    for train in trains:
        st = train.get("status")
        num = str(train.get("number", "")).strip()
        if st not in STATUS_FILES or not re.fullmatch(r"\d{3,5}", num):
            continue
        per_status.setdefault(st, {})[num] = train.get("note_ru", "")

    for st, trains_map in per_status.items():
        target_file = STATUS_FILES[st]
        data = _load_status_file(target_file)
        for date_key in valid_dates:
            day_bucket = data.setdefault(date_key, {})
            day_bucket.update(trains_map)
        _save_status_file(target_file, data)
        print(
            f"Статусы обновлены в {target_file}: даты {valid_dates}, "
            f"поезда {list(trains_map.keys())}"
        )


def main():
    now = datetime.now(TIMEZONE)
    print(f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] Запуск проверки...")

    # Ротация файлов статусов выполняется при каждом запуске
    rotate_status_files(now)

    if not (START_HOUR <= now.hour < END_HOUR):
        print(f"Ночной режим (рабочие часы {START_HOUR}:00 - {END_HOUR}:00). Выход.")
        return

    schedule_data = load_schedules()
    print(f"Загружено поездов из локальных справочников: {len(schedule_data)}")

    seen = load_seen()
    news_list = get_latest_news()
    new_items = [item for item in news_list if item["id"] not in seen]
    print(f"Всего получено: {len(news_list)}, из них новых: {len(new_items)}")

    for item in new_items:
        post_date_iso = format_post_date_iso(item.get("date", ""))
        try:
            analysis = analyze_news(item["text"], post_date_iso, schedule_data)
        except Exception as exc:
            # Не добавляем ID в seen_news.json, чтобы новость обработалась при следующем запуске
            print(f"Пропуск новости ID {item['id']} из-за сбоя Gemini API: {exc}")
            continue

        ru_text, sr_text = format_messages(analysis)
        update_train_statuses(analysis, now=now, ru_text=ru_text, serbian_text=item["text"])
        update_station_closures(ru_text, sr_text, item["text"], now=now)

        tg_ok = False
        if ru_text:
            safe_ru = html.escape(ru_text)
            safe_link = html.escape(str(item["link"]), quote=True)
            tg_message = (
                f"{safe_ru}\n\n"
                f"<a href='{safe_link}'>Подробнее</a> | <a href='{SITE_URL}'>Расписание</a>"
            )
            tg_ok = send_to_telegram(tg_message)

        viber_ok = False
        if sr_text:
            viber_message = (
                f"{sr_text}\n\n"
                f"Detaljnije: https://www.srbvoz.rs/?p={item['id']}"
            )
            viber_ok = send_to_viber(viber_message)
        else:
            print(f"Viber: пустой сербский текст для ID {item['id']}, пропуск.")

        if tg_ok or viber_ok:
            seen.add(item["id"])
            save_seen(seen)
            print(f"Обработано (ID {item['id']})")
        else:
            print(
                f"Новость ID {item['id']} не отмечена как обработанная из-за сбоя доставки"
            )
        time.sleep(2)


if __name__ == "__main__":
    main()
