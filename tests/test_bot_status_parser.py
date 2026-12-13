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


if __name__ == "__main__":
    unittest.main(verbosity=2)
