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
- If the news has NO specific train numbers at all, leave "trains": [] and fill "general_status", "general_ru" (1 ultra-short Russian phrase, max 12 words), "general_sr" (1 ultra-short Serbian Latin phrase, max 12 words). Otherwise leave general_ru and general_sr empty "".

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
    raw_general_status = str(parsed.get("general_status", "change")).strip().lower()
    general_status = raw_general_status if raw_general_status in valid_statuses else "change"
    general_ru = str(parsed.get("general_ru", "")).strip()
    general_sr = str(parsed.get("general_sr", "")).strip()

    raw_trains = parsed.get("trains")
    if not isinstance(raw_trains, list):
        raw_trains = []

    trains: list[dict[str, str]] = []
    seen_train_nums: set[str] = set()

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
        status = raw_st if raw_st in valid_statuses else general_status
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
        fallback_status = trains[0]["status"] if trains else general_status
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

    if trains:
        grouped: dict[str, list[dict[str, str]]] = {st: [] for st in STATUS_ORDER}
        for train in trains:
            st = train["status"]
            if st in grouped:
                grouped[st].append(train)

        ru_blocks = []
        sr_blocks = []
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

    # Общая новость без конкретных номеров поездов
    st = analysis["general_status"]
    ru_header = f"{STATUS_HEADERS_RU.get(st, STATUS_HEADERS_RU['change'])} ({date_label})"
    sr_header = f"{STATUS_HEADERS_SR.get(st, STATUS_HEADERS_SR['change'])} ({date_label})"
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


def rotate_status_files(now: datetime | None = None):
    # Удаляем записи старше вчерашнего дня по времени Europe/Belgrade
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
