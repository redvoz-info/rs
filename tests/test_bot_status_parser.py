import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

# Задаём фиктивные переменные окружения только в памяти процесса теста, чтобы импортировать bot.py без .env
os.environ.setdefault("TG_BOT_TOKEN", "test-dummy-token")
os.environ.setdefault("TG_CHAT_ID", "0")
os.environ.setdefault("GEMINI_API_KEY", "test-dummy-key")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import bot  # noqa: E402


class TestBotStatusParser(unittest.TestCase):
    def test_extract_from_ru_text_3_and_4_digit_ignoring_dates_and_minutes(self) -> None:
        """Извлечение 3- и 4-значных номеров из ru_text без захвата дат, лет и минут задержки."""
        ru_text = (
            "❌ ОТМЕНА (14.12.2026)\n"
            "- № 540 (06:01) Белград Центр — Суботица\n"
            "- № 611 (15:35) Белград Центр — Ужице\n"
            "- № 8025 (14:15) Батайница — Овча\n"
            "- № 3402 (05:25) Белград Центр — ТПС Нови Сад (+25 мин, тел. 011 360 28 99)\n"
            "График 2026/2027, задержка 25 мин."
        )
        nums = bot.extract_train_numbers_from_text(ru_text=ru_text)
        self.assertEqual(nums, ["540", "611", "8025", "3402"])

    def test_extract_fallback_from_serbian_text(self) -> None:
        """Fallback по сербскому тексту ловит только контекстные voz br. / voza br. / br."""
        sr_text = (
            "Dana 14.12.2026. godine voz br. 540 i voza br. 611 kasne 25 min, "
            "a vozova br. 720 i br. 25420 ne saobraćaju u 2027. godini. "
            "Kontakt telefon: 011 360 28 99."
        )
        nums = bot.extract_train_numbers_from_text(ru_text="", serbian_text=sr_text)
        self.assertEqual(nums, ["540", "611", "720", "25420"])

    def test_load_schedules_includes_serbia_3_digit_trains(self) -> None:
        """load_schedules() подхватывает и БГ:ВОЗ, и 3-значные поезда из serbia.json."""
        schedules = bot.load_schedules()
        self.assertIn("540", schedules)
        self.assertIn("611", schedules)
        self.assertIn("720", schedules)
        self.assertIn("8025", schedules)
        self.assertIn("25420", schedules)

    def test_update_train_statuses_records_3_digit_and_fallback(self) -> None:
        """update_train_statuses записывает 3- и 4-значные номера и не ломает формат файлов статусов."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_status_files = {
                "cancel": os.path.join(tmp_dir, "cancellations.json"),
                "delay": os.path.join(tmp_dir, "delays.json"),
                "bus": os.path.join(tmp_dir, "replacements.json"),
                "change": os.path.join(tmp_dir, "changes.json"),
            }
            now = datetime(2026, 12, 14, 10, 0, tzinfo=bot.TIMEZONE)

            with mock.patch.object(bot, "STATUS_FILES", tmp_status_files):
                # 1) Структурированный случай с 3- и 4-значными номерами
                analysis = {
                    "date_keys": ["2026-12-14"],
                    "trains": [
                        {"number": "540", "status": "delay", "note_ru": "+25 мин"},
                        {"number": "611", "status": "cancel", "note_ru": ""},
                        {"number": "8025", "status": "cancel", "note_ru": ""},
                    ],
                    "general_status": "change",
                }
                bot.update_train_statuses(analysis, now=now)

                # 2) Fallback-случай, когда trains пуст, но в ru_text есть № 3402 и дата 14.12.2026
                fallback_analysis = {
                    "date_keys": ["2026-12-14"],
                    "trains": [],
                    "general_status": "delay",
                }
                bot.update_train_statuses(
                    fallback_analysis,
                    now=now,
                    ru_text="⏳ ОПОЗДАНИЕ (14.12.2026)\n- № 3402 (+25 мин)",
                )

            delays = json.loads(Path(tmp_status_files["delay"]).read_text(encoding="utf-8"))
            cancels = json.loads(Path(tmp_status_files["cancel"]).read_text(encoding="utf-8"))

            self.assertEqual(delays["2026-12-14"], {"540": "+25 мин", "3402": ""})
            self.assertEqual(cancels["2026-12-14"], {"611": "", "8025": ""})

    def test_station_closure_and_reopen_vukov_spomenik(self) -> None:
        """Закрытие и последующее открытие станции «Вуков споменик» (кириллица, латиница, падежи)."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            closures_path = os.path.join(tmp_dir, "station_closures.json")
            now = datetime(2026, 12, 25, 13, 0, tzinfo=bot.TIMEZONE)

            with mock.patch.object(bot, "STATION_CLOSURES_FILE", closures_path):
                closed = bot.update_station_closures(
                    ru_text=(
                        "🚫 СТАНЦИЯ ЗАКРЫТА: Вуков споменик — Станция временно закрыта "
                        "для посадки и высадки пассажиров (не работают эскалаторы)"
                    ),
                    sr_text=(
                        "🚫 STANICA ZATVORENA: Vukov spomenik — Stanica je privremeno zatvorena "
                        "za prijem i otpremu putnika (kvar eskalatora)"
                    ),
                    raw_serbian_text=(
                        "Zbog kvara eskalatora, vozovi BG:VOZA na relaciji Batajnica — Ovča "
                        "prolaze bez zaustavljanja kroz stajalište Vukov spomenik do daljeg."
                    ),
                    now=now,
                )
                self.assertEqual(closed, ["Вуков споменик"])

                saved = json.loads(Path(closures_path).read_text(encoding="utf-8"))
                self.assertIn("Вуков споменик", saved)
                self.assertEqual(saved["Вуков споменик"]["status"], "closed")
                self.assertEqual(saved["Вуков споменик"]["since"], "2026-12-25")
                self.assertIsNone(saved["Вуков споменик"]["until"])
                # Убеждаемся, что станции маршрута (Батайница/Овча) не попали в закрытия
                self.assertEqual(list(saved.keys()), ["Вуков споменик"])

                # 2-дневная ротация через 10 дней НЕ удаляет бессрочное закрытие (until=None)
                later = datetime(2027, 1, 5, 10, 0, tzinfo=bot.TIMEZONE)
                bot.cleanup_expired_station_closures(now=later)
                still_closed = json.loads(Path(closures_path).read_text(encoding="utf-8"))
                self.assertIn("Вуков споменик", still_closed)

                # Открытие станции с упоминанием в косвенном падеже
                reopened = bot.update_station_closures(
                    ru_text="✅ СТАНЦИЯ ОТКРЫТА: на станции Вуковог споменика снова работают эскалаторы",
                    sr_text="✅ STANICA OTVORENA: u stajalištu Vukovom spomeniku ponovo staju vozovi",
                    raw_serbian_text="Vozovi ponovo staju u stajalištu Vukov spomenik.",
                    now=later,
                )
                self.assertEqual(reopened, ["Вуков споменик"])
                after_open = json.loads(Path(closures_path).read_text(encoding="utf-8"))
                self.assertEqual(after_open, {})

    def test_station_closure_until_and_aliases_and_bgvoz_stations(self) -> None:
        """Проверка конечной даты until, автоудаления при until < today, алиасов и станций bg_voz.json."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            closures_path = os.path.join(tmp_dir, "station_closures.json")
            day1 = datetime(2026, 12, 25, 10, 0, tzinfo=bot.TIMEZONE)

            with mock.patch.object(bot, "STATION_CLOSURES_FILE", closures_path):
                # Алиас «Прокоп» -> «Београд Центар» с датой окончания
                closed_prokop = bot.update_station_closures(
                    ru_text="🚫 СТАНЦИЯ ЗАКРЫТА: Прокоп — ремонт платформы до 28.12.2026",
                    sr_text="🚫 STANICA ZATVORENA: Prokop — radovi na peronu do 28.12.2026.",
                    raw_serbian_text="Radovi u stanici Prokop do 28.12.2026.",
                    now=day1,
                )
                self.assertEqual(closed_prokop, ["Београд Центар"])

                # Станция из bg_voz.json, которой нет в stations.json («Крњача мост»)
                closed_bg = bot.update_station_closures(
                    ru_text="🚫 СТАНЦИЯ ЗАКРЫТА: Крняча мост — технические работы",
                    sr_text="🚫 STANICA ZATVORENA: Krnjača most — tehnički radovi",
                    raw_serbian_text="Stajalište Krnjača most je privremeno zatvoreno.",
                    now=day1,
                )
                self.assertEqual(closed_bg, ["Крњача мост"])

                data = json.loads(Path(closures_path).read_text(encoding="utf-8"))
                self.assertEqual(data["Београд Центар"]["until"], "2026-12-28")
                self.assertIsNone(data["Крњача мост"]["until"])

                # В день until (2026-12-28) запись ещё активна
                bot.cleanup_expired_station_closures(now=datetime(2026, 12, 28, 12, 0, tzinfo=bot.TIMEZONE))
                data_on_day = json.loads(Path(closures_path).read_text(encoding="utf-8"))
                self.assertIn("Београд Центар", data_on_day)

                # На следующий день (2026-12-29 > 2026-12-28) запись с until удаляется, а бессрочная остаётся
                bot.cleanup_expired_station_closures(now=datetime(2026, 12, 29, 8, 0, tzinfo=bot.TIMEZONE))
                data_after = json.loads(Path(closures_path).read_text(encoding="utf-8"))
                self.assertNotIn("Београд Центар", data_after)
                self.assertIn("Крњача мост", data_after)

    def test_format_messages_station_closure_and_reopen_prefixes(self) -> None:
        """format_messages формирует строгие префиксы для закрытия и открытия станций."""
        closed_analysis = bot.normalize_analysis(
            {
                "date_start": "2026-12-25",
                "date_end": "2026-12-25",
                "trains": [],
                "general_status": "station_closed",
                "general_ru": "🚫 СТАНЦИЯ ЗАКРЫТА: Вуков споменик — не работают эскалаторы",
                "general_sr": "🚫 STANICA ZATVORENA: Vukov spomenik — kvar eskalatora",
            },
            "2026-12-25",
            [],
            {},
        )
        ru_c, sr_c = bot.format_messages(closed_analysis)
        self.assertTrue(ru_c.startswith("🚫 СТАНЦИЯ ЗАКРЫТА:"))
        self.assertTrue(sr_c.startswith("🚫 STANICA ZATVORENA:"))

        opened_analysis = bot.normalize_analysis(
            {
                "date_start": "2026-12-26",
                "date_end": "2026-12-26",
                "trains": [],
                "general_status": "station_opened",
                "general_ru": "✅ СТАНЦИЯ ОТКРЫТА: Вуков споменик — работа эскалаторов восстановлена",
                "general_sr": "✅ STANICA OTVORENA: Vukov spomenik — eskalatori ponovo rade",
            },
            "2026-12-26",
            [],
            {},
        )
        ru_o, sr_o = bot.format_messages(opened_analysis)
        self.assertTrue(ru_o.startswith("✅ СТАНЦИЯ ОТКРЫТА:"))
        self.assertTrue(sr_o.startswith("✅ STANICA OTVORENA:"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
