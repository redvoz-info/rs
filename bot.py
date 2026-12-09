import html
import os
import re
import json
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
STATUS_DIR = "data/status"
STATUS_FILES = {
    "cancellations": os.path.join(STATUS_DIR, "cancellations.json"),
    "delays": os.path.join(STATUS_DIR, "delays.json"),
    "replacements": os.path.join(STATUS_DIR, "replacements.json"),
    "changes": os.path.join(STATUS_DIR, "changes.json"),
}

START_HOUR = 6             # Начало отправки: 06:00
END_HOUR = 22              # Конец отправки: 22:00 (ночной режим)
REQUEST_DELAY = 5          # Пауза 5 секунд при задержке ответа сервера
MAX_RETRIES = 3
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-2.5-flash-lite")  # Основная и резервная модели
GEMINI_RETRY_DELAYS = (10, 15)  # Паузы между повторными попытками при 503/сбое API
TIMEZONE = ZoneInfo("Europe/Belgrade")

client = genai.Client(api_key=GEMINI_API_KEY)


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


def format_post_date(iso_date: str) -> str:
    try:
        return datetime.fromisoformat(iso_date).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return datetime.now(TIMEZONE).strftime("%d.%m.%Y")


def translate_and_shorten(serbian_text: str, fallback_date: str = "") -> dict:
    date_hint = fallback_date or datetime.now(TIMEZONE).strftime("%d.%m.%Y")
    prompt = f"""Extract the alert type, date, and train list from this Srbijavoz news into ultra-concise Russian ("ru") and Serbian Latin ("sr") texts. Strip all boilerplate ("Srbijavoz obaveštava...", "Zahvaljujemo se..."). No HTML tags.

CRITICAL CLASSIFICATION RULE (CLASSIFY BY BODY CONTENT, NOT HEADLINE):
Srbijavoz titles almost ALL alerts as "Izmena saobraćaja..." ("Traffic change...") even when trains are actually cancelled!
IGNORE the generic word "Izmena" in the headline and choose the status tag STRICTLY by what actually happens in the body, using this priority:
1. "❌ ОТМЕНА (DD.MM.YYYY)" / "❌ OTKAZANO (DD.MM.YYYY)" — if ANY train will not run / is cancelled fully or on part of its route (e.g. "neće saobraćati", "izostaje", "otkazan", "otkazuje se", "ne saobraća", "obustavljen") WITHOUT a replacement bus.
2. "🚌 ЗАМЕНА (DD.MM.YYYY)" / "🚌 ZAMENA AUTOBUSOM (DD.MM.YYYY)" — if a replacement bus ("autobuski prevoz", "organizovan autobus", "prevoz autobusima") is organized on all or part of the route.
3. "⏳ ОПОЗДАНИЕ (DD.MM.YYYY)" / "⏳ KAŠNJENJE (DD.MM.YYYY)" — if trains are delayed ("kasni", "kašnjenje", "zakašnjenje").
4. "⚠️ ИЗМЕНЕНИЕ (DD.MM.YYYY)" / "⚠️ IZMENA (DD.MM.YYYY)" — ONLY if no train is cancelled, replaced by bus, or delayed (e.g. schedule/stop shift, single-track works, or restored normal traffic).

STRICT OUTPUT FORMAT FOR BOTH LANGUAGES:
- Line 1: ONLY the status tag + event date in (DD.MM.YYYY) or (DD.MM.YYYY–DD.MM.YYYY); fallback date if not stated: {date_hint}. NO colon, NO extra text on Line 1.
- Following lines: List EVERY mentioned train on its own line starting with "- " as: `- № <number> (<time>) <Origin> — <Destination>`.
  - Add a brief note in parentheses ONLY when essential (e.g. partial cancellation section `(отменён на участке Ресник — Караджорджев парк)`, bus section `(автобус ...)`, or delay `(+25 мин)`).
  - Do NOT add redundant notes like `(отменён)` or `(не будет курсировать)` when Line 1 is already `❌ ОТМЕНА`.
- DO NOT write any summary, reason, or description paragraph after the train list! The message already includes a link to the official news, so do NOT repeat the news text or reason ("по техническим причинам...", "системы BG:VOZ...", etc.).
- ONLY if the news mentions NO specific train numbers at all, write 1 very short line stating the affected route/station so the message is not empty.

Example 1 (headline says "Izmena saobraćaja", body says trains won't run):
{{"ru": "❌ ОТМЕНА (09.12.2026)\\n- № 8323 (14:20) Ресник — Овча\\n- № 8320 (14:20) Овча — Ресник", "sr": "❌ OTKAZANO (09.12.2026)\\n- № 8323 (14:20) Resnik — Ovča\\n- № 8320 (14:20) Ovča — Resnik"}}

Example 2 (partial cancellation):
{{"ru": "❌ ОТМЕНА (09.12.2026)\\n- № 8325 (15:00) Ресник — Овча (отменён на участке Ресник — Караджорджев парк)", "sr": "❌ OTKAZANO (09.12.2026)\\n- № 8325 (15:00) Resnik — Ovča (otkazan na relaciji Resnik — Karađorđev park)"}}

News:
{serbian_text}"""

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
                if isinstance(parsed, dict) and str(parsed.get("ru", "")).strip():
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


def send_to_telegram(text: str) -> bool:
    if not TG_CHAT_IDS:
        print("Telegram: список TG_CHAT_ID пуст, пропуск.")
        return True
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


def send_to_viber(text: str):
    if not VIBER_TOKEN or not VIBER_USER_ID:
        print("Viber: не заданы VIBER_TOKEN или VIBER_USER_ID, пропуск.")
        return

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
        else:
            print(f"Viber ошибка API: {res_json}")
    except Exception as e:
        print(f"Viber ошибка запроса: {e}")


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


def _detect_status_file(first_line: str) -> str | None:
    # Определяем целевой файл статусов по префиксу первой строки
    line = first_line.strip()
    if line.startswith("❌ ОТМЕНА"):
        return STATUS_FILES["cancellations"]
    if line.startswith("⏳ ОПОЗДАНИЕ"):
        return STATUS_FILES["delays"]
    if line.startswith("🚌 ЗАМЕНА"):
        return STATUS_FILES["replacements"]
    if line.startswith("⚠️ ИЗМЕНЕНИЕ") or line.startswith("⚠ ИЗМЕНЕНИЕ"):
        return STATUS_FILES["changes"]
    return None


def _extract_event_dates(ru_text: str, now: datetime | None = None) -> list[str]:
    # Извлекаем дату (ДД.ММ.ГГГГ) или диапазон дат (ДД.ММ.ГГГГ–ДД.ММ.ГГГГ) из скобок
    today = (now or datetime.now(TIMEZONE)).date()
    first_line = ru_text.strip().splitlines()[0] if ru_text.strip() else ""

    # Сначала проверяем диапазон дат в скобках
    range_match = re.search(
        r"\(\s*(\d{1,2}\.\d{1,2}\.\d{4})\s*[–—-]\s*(\d{1,2}\.\d{1,2}\.\d{4})\s*\)",
        first_line,
    ) or re.search(
        r"\(\s*(\d{1,2}\.\d{1,2}\.\d{4})\s*[–—-]\s*(\d{1,2}\.\d{1,2}\.\d{4})\s*\)",
        ru_text,
    )
    if range_match:
        try:
            start_d = datetime.strptime(range_match.group(1), "%d.%m.%Y").date()
            end_d = datetime.strptime(range_match.group(2), "%d.%m.%Y").date()
            if start_d > end_d:
                start_d, end_d = end_d, start_d
            # Ограничиваем диапазон 60 днями на случай опечатки в новости
            span = min((end_d - start_d).days, 60)
            return [(start_d + timedelta(days=i)).isoformat() for i in range(span + 1)]
        except ValueError:
            pass

    # Иначе ищем одиночную дату в скобках
    single_match = re.search(r"\(\s*(\d{1,2}\.\d{1,2}\.\d{4})\s*\)", first_line) or re.search(
        r"\(\s*(\d{1,2}\.\d{1,2}\.\d{4})\s*\)", ru_text
    )
    if single_match:
        try:
            parsed = datetime.strptime(single_match.group(1), "%d.%m.%Y").date()
            return [parsed.isoformat()]
        except ValueError:
            pass

    return [today.isoformat()]


def _strip_dates_and_years(text: str) -> str:
    # Убираем даты (Д.М.ГГГГ) и упоминания года («2026 года», «на 2026», «2026. godine»), чтобы год не принимался за номер поезда
    cleaned = re.sub(r"\b\d{1,2}\.\d{1,2}\.\d{4}\.?", "", text)
    cleaned = re.sub(r"\b20\d{2}\.?\s*(?:г\.?|год\w*|god\w*)", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\b(?:в|с|до|на|за|от|по|u|od|do|za)\s+20\d{2}\b", "", cleaned, flags=re.IGNORECASE
    )
    return cleaned


def _extract_train_numbers_from_text(text: str) -> list[str]:
    # Сначала извлекаем номера, явно помеченные знаком № или словом «поезд» / «воз»
    clean_text = _strip_dates_and_years(text)
    nums: list[str] = []
    for grp in re.findall(r"№\s*(\d{3,5}(?:\s*[,и&/–—-]\s*\d{3,5})*)", clean_text):
        nums.extend(re.findall(r"\d{3,5}", grp))
    if not nums:
        nums = re.findall(
            r"(?:поезд\w*|br\.|broj\w*|voz\w*)\s*(\d{3,5})\b",
            clean_text,
            flags=re.IGNORECASE,
        )
    if not nums:
        # В резервном поиске без явного маркера отсекаем календарные годы (2020–2039)
        nums = [
            n for n in re.findall(r"\b\d{4,5}\b", clean_text)
            if not (2020 <= int(n) <= 2039)
        ]
    return nums


def _extract_trains_and_descriptions(ru_text: str, raw_serbian_text: str) -> dict[str, str]:
    # Извлекаем номера поездов и описание статуса из переведённого русского текста
    lines = [line.strip() for line in ru_text.strip().splitlines() if line.strip()]
    if not lines:
        return {}

    body_lines = lines[1:]
    bullet_lines = [line for line in body_lines if line.startswith(("-", "•"))]
    non_bullet_lines = [line for line in body_lines if not line.startswith(("-", "•"))]
    base_description = non_bullet_lines[-1] if non_bullet_lines else ""

    trains_map: dict[str, str] = {}

    # Обрабатываем строки-списки поездов
    for bline in bullet_lines:
        nums = _extract_train_numbers_from_text(bline)

        # Проверяем, есть ли в конце строки индивидуальное примечание в скобках (не время)
        extra_note = ""
        tail_match = re.search(r"\(([^()]+)\)\s*$", bline)
        if tail_match:
            candidate = tail_match.group(1).strip()
            if not re.fullmatch(r"[\d:,\s–—-]+", candidate):
                extra_note = candidate

        if base_description and extra_note and extra_note.lower() not in base_description.lower():
            desc = f"{base_description} ({extra_note})"
        elif base_description:
            desc = base_description
        elif extra_note:
            desc = extra_note
        else:
            # Если описания нет — сохраняем пустую строку, чтобы кнопочный бот показал чистый тег статуса
            desc = ""

        for num in nums:
            trains_map[num] = desc

    # Если поездов не нашлось в строках со списком — ищем по всему телу ru_text
    if not trains_map:
        nums = _extract_train_numbers_from_text("\n".join(body_lines))
        desc = base_description or ""
        for num in nums:
            trains_map[num] = desc

    # Резервный поиск номеров поездов в исходном сербском тексте, если в ru_text их не оказалось
    if not trains_map and raw_serbian_text:
        sr_no_dates = _strip_dates_and_years(raw_serbian_text)
        nums = re.findall(r"(?:br\.|broj\w*|voz\w*)\s*(\d{3,5})\b", sr_no_dates, flags=re.IGNORECASE)
        desc = base_description or ""
        for num in nums:
            trains_map[num] = desc

    return trains_map


def update_train_statuses(ru_text: str, raw_serbian_text: str):
    # Сохраняем распарсенный статус поездов в соответствующий JSON-файл в data/status/
    if not ru_text or not ru_text.strip():
        return

    first_line = ru_text.strip().splitlines()[0]
    target_file = _detect_status_file(first_line)
    if not target_file:
        print(f"Статус не распознан для строки: {first_line}")
        return

    now = datetime.now(TIMEZONE)
    cutoff_date = now.date() - timedelta(days=1)
    date_keys = _extract_event_dates(ru_text, now=now)
    trains_map = _extract_trains_and_descriptions(ru_text, raw_serbian_text)
    if not trains_map:
        print(f"Номера поездов не найдены, пропуск записи статуса ({target_file})")
        return

    data = _load_status_file(target_file)
    written_dates = []
    for date_key in date_keys:
        parsed_date = datetime.strptime(date_key, "%Y-%m-%d").date()
        if parsed_date < cutoff_date:
            continue
        day_bucket = data.setdefault(date_key, {})
        day_bucket.update(trains_map)
        written_dates.append(date_key)

    if written_dates:
        _save_status_file(target_file, data)
        print(
            f"Статусы обновлены в {target_file}: даты {written_dates}, "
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

    seen = load_seen()
    news_list = get_latest_news()
    new_items = [item for item in news_list if item["id"] not in seen]
    print(f"Всего получено: {len(news_list)}, из них новых: {len(new_items)}")

    for item in new_items:
        post_date = format_post_date(item.get("date", ""))
        try:
            summaries = translate_and_shorten(item["text"], fallback_date=post_date)
        except Exception as exc:
            # Не добавляем ID в seen_news.json, чтобы новость обработалась при следующем запуске
            print(f"Пропуск новости ID {item['id']} из-за сбоя Gemini API: {exc}")
            continue

        ru_text = str(summaries.get("ru", "")).strip()
        sr_text = str(summaries.get("sr", "")).strip()

        update_train_statuses(ru_text, item["text"])

        safe_ru = html.escape(ru_text)
        safe_link = html.escape(str(item["link"]), quote=True)
        tg_message = (
            f"{safe_ru}\n\n"
            f"<a href='{safe_link}'>Подробнее</a> | <a href='{SITE_URL}'>Расписание</a>"
        )
        tg_ok = send_to_telegram(tg_message)

        if sr_text:
            viber_message = (
                f"{sr_text}\n\n"
                f"Detaljnije: https://www.srbvoz.rs/?p={item['id']}"
            )
            send_to_viber(viber_message)
        else:
            print(f"Viber: пустой сербский текст для ID {item['id']}, пропуск.")

        if tg_ok:
            seen.add(item["id"])
            save_seen(seen)
            print(f"Обработано (ID {item['id']})")
        else:
            print(
                f"Новость ID {item['id']} не отмечена как обработанная из-за сбоя отправки в Telegram"
            )
        time.sleep(2)


if __name__ == "__main__":
    main()