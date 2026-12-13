import json
import os
import re
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TARGET_MODE = os.environ.get("TEST_TARGET", "staging")
BASE_DIR = (
    ROOT_DIR / "data" / "schedule" / "_staging"
    if TARGET_MODE == "staging"
    else ROOT_DIR / "data" / "schedule"
)

TIME_RE = re.compile(r"^\d{2}:\d{2}$")
FOREIGN_STATION_MARKERS = {"Зворник Нови (ЖРС)", "Бијело Поље", "Бар", "Сегед"}


def to_abs_minutes(hhmm: str, day_offset: int) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m + day_offset * 1440


class TestSerbiaSchedule(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.serbia_path = BASE_DIR / "serbia.json"
        cls.stations_path = BASE_DIR / "stations.json"
        cls.intl_draft_path = ROOT_DIR / "data" / "schedule" / "_staging" / "international_draft.json"
        cls.soko_live_path = ROOT_DIR / "data" / "schedule" / "soko_regio.json"
        cls.intl_live_path = ROOT_DIR / "data" / "schedule" / "international.json"

        if not cls.serbia_path.exists():
            raise FileNotFoundError(
                f"Файл {cls.serbia_path} не найден. Сначала запустите scripts/parse_serbia_pdfs.py и scripts/build_schedules.py"
            )
        if not cls.stations_path.exists():
            raise FileNotFoundError(f"Файл {cls.stations_path} не найден.")

        cls.serbia = json.loads(cls.serbia_path.read_text(encoding="utf-8"))
        cls.stations = json.loads(cls.stations_path.read_text(encoding="utf-8"))
        cls.intl_draft = (
            json.loads(cls.intl_draft_path.read_text(encoding="utf-8"))
            if cls.intl_draft_path.exists()
            else {}
        )

    def test_valid_schema_and_times(self) -> None:
        """Проверка базовой структуры serbia.json, формата времени HH:MM и >= 2 остановок."""
        self.assertGreaterEqual(len(self.serbia), 200, "Подозрительно мало поездов в serbia.json")
        allowed_days = {"daily", "workdays", "weekends"}
        allowed_types = {"IC", "IR", "REx", "Re", "B"}

        for num, train in self.serbia.items():
            self.assertEqual(num, num.strip(), f"Пробелы в номере поезда '{num}'")
            self.assertEqual(train.get("scope"), "serbia", f"Неверный scope у {num}")
            self.assertEqual(train.get("countries"), ["RS"], f"Неверные countries у {num}")
            self.assertIsNone(train.get("transfer"), f"Ожидается transfer=None у {num}")
            self.assertIn(train.get("type"), allowed_types, f"Неизвестный тип у {num}: {train.get('type')}")
            self.assertIn(train.get("days"), allowed_days, f"Неверный days у {num}: {train.get('days')}")
            self.assertIsInstance(train.get("classes"), list)
            self.assertIsInstance(train.get("calendar"), dict)
            self.assertIn("weekdays", train["calendar"])

            stops = train.get("stops") or []
            self.assertGreaterEqual(len(stops), 2, f"Поезд {num} имеет меньше 2 остановок")

            expected_line = f"{stops[0]['station']} — {stops[-1]['station']}"
            self.assertEqual(train.get("line"), expected_line, f"Неверное поле line у {num}")

            for st in stops:
                self.assertRegex(st.get("arr", ""), TIME_RE, f"Неверный arr у {num} на {st.get('station')}")
                self.assertRegex(st.get("dep", ""), TIME_RE, f"Неверный dep у {num} на {st.get('station')}")
                self.assertRegex(st.get("time", ""), TIME_RE, f"Неверный time у {num} на {st.get('station')}")
                self.assertIn(st.get("day_offset"), (0, 1, 2), f"Неверный day_offset у {num}")

    def test_monotonic_times_without_anomalies(self) -> None:
        """Монотонность времени по всему маршруту с учётом day_offset (0 < перегон <= 180 мин)."""
        for num, train in self.serbia.items():
            stops = train["stops"]
            seen_stations = set()
            for idx, st in enumerate(stops):
                self.assertNotIn(st["station"], seen_stations, f"Дубль станции {st['station']} у поезда {num}")
                seen_stations.add(st["station"])

                if idx == 0:
                    continue
                prev = stops[idx - 1]
                prev_dep = to_abs_minutes(prev["dep"], prev["day_offset"])
                curr_arr = to_abs_minutes(st["arr"], st["day_offset"])
                diff = curr_arr - prev_dep
                self.assertGreater(
                    diff,
                    0,
                    f"Неположительный перегон у поезда {num}: "
                    f"{prev['station']} ({prev['dep']} d={prev['day_offset']}) -> "
                    f"{st['station']} ({st['arr']} d={st['day_offset']}) = {diff} мин",
                )
                self.assertLessEqual(
                    diff,
                    180,
                    f"Слишком длинный перегон (>180 мин) у поезда {num}: "
                    f"{prev['station']} -> {st['station']} = {diff} мин",
                )

    def test_through_train_merging_controls(self) -> None:
        """Контрольная проверка склейки сквозных поездов (820, 621, 540, 615, 675, 2510, 4501)."""
        # 820: Шид -> Петроварадин (склейка Šid + Subotica без общей станции)
        t820 = self.serbia["820"]
        self.assertEqual(t820["stops"][0]["station"], "Шид")
        self.assertEqual(t820["stops"][-1]["station"], "Петроварадин")

        # 621: Београд Центар -> Зворник (склейка 3 PDF)
        t621 = self.serbia["621"]
        self.assertEqual(t621["stops"][0]["station"], "Београд Центар")
        self.assertEqual(t621["stops"][-1]["station"], "Зворник")

        # 540: Београд Центар -> Суботица, бренд Soko и обязательная бронь
        t540 = self.serbia["540"]
        self.assertEqual(t540["stops"][0]["station"], "Београд Центар")
        self.assertEqual(t540["stops"][-1]["station"], "Суботица")
        self.assertEqual(t540["brand"], "Soko")
        self.assertEqual(t540["reservation"], "mandatory")

        # 615: Петроварадин -> Ужице (склейка Subotica + Požega по Београд Центар)
        t615 = self.serbia["615"]
        self.assertEqual(t615["stops"][0]["station"], "Петроварадин")
        self.assertEqual(t615["stops"][-1]["station"], "Ужице")

        # 675: Алексинац -> Лесковац (склейка Niš + Niš-Leskovac)
        t675 = self.serbia["675"]
        self.assertEqual(t675["stops"][0]["station"], "Алексинац")
        self.assertEqual(t675["stops"][-1]["station"], "Лесковац")

        # 2510: Зрењанин -> Суботица (склейка Ovča-Kikinda + Subotica-Senta-Kikinda)
        t2510 = self.serbia["2510"]
        self.assertEqual(t2510["stops"][0]["station"], "Зрењанин")
        self.assertEqual(t2510["stops"][-1]["station"], "Суботица")

    def test_no_foreign_stations_in_serbia(self) -> None:
        """Иностранные конечные и поезда не попадают в serbia.json, а уходят в international_draft.json."""
        for num, train in self.serbia.items():
            for st in train["stops"]:
                self.assertNotIn(
                    st["station"],
                    FOREIGN_STATION_MARKERS,
                    f"Иностранная станция {st['station']} попала в serbia.json (поезд {num})",
                )
        for intl_num in ("420", "421", "432", "433", "1130", "1131"):
            self.assertNotIn(intl_num, self.serbia, f"Международный поезд {intl_num} не должен быть в serbia.json")
            self.assertIn(intl_num, self.intl_draft, f"Международный поезд {intl_num} должен быть в international_draft.json")

    def test_novi_beograd_absent_everywhere(self) -> None:
        """Станция «Нови Београд» (на ремонте) полностью отсутствует в serbia.json, international_draft.json и stations.json."""
        nbg_serbia = [
            num for num, tr in self.serbia.items()
            if any(st["station"] == "Нови Београд" for st in tr["stops"])
        ]
        nbg_intl = [
            num for num, tr in self.intl_draft.items()
            if any(st["station"] == "Нови Београд" for st in tr["stops"])
        ]
        self.assertEqual(nbg_serbia, [], f"Найдена закрытая станция Нови Београд в serbia.json: {nbg_serbia}")
        self.assertEqual(nbg_intl, [], f"Найдена закрытая станция Нови Београд в international_draft.json: {nbg_intl}")
        self.assertNotIn("Нови Београд", self.stations, "Закрытая станция Нови Београд не должна быть в stations.json")

    def test_stations_dictionary_consistency(self) -> None:
        """Все станции из serbia.json присутствуют в stations.json с валидной кириллицей и полями."""
        used_stations = {
            st["station"]
            for tr in self.serbia.values()
            for st in tr["stops"]
        }
        self.assertEqual(used_stations, set(self.stations.keys()), "Расхождение ключей stations.json и serbia.json")

        popular_count = 0
        for key, meta in self.stations.items():
            self.assertEqual(meta.get("cyr"), key)
            self.assertNotRegex(key, r"[A-Za-z\u00d0\u00f0]", f"Латиница или битый символ в cyr: {key!r}")
            self.assertTrue(meta.get("lat"))
            self.assertNotIn("\u00d0", meta["lat"])
            self.assertTrue(meta.get("search_key"))
            self.assertEqual(meta["search_key"], meta["search_key"].lower())
            self.assertTrue(meta.get("ru"))
            self.assertIsInstance(meta.get("aliases"), list)
            self.assertEqual(meta.get("country"), "RS")
            if meta.get("popular"):
                popular_count += 1

        self.assertGreaterEqual(popular_count, 12, "Слишком мало popular станций")
        self.assertLessEqual(popular_count, 18, "Слишком много popular станций")

    def test_live_placeholders_untouched(self) -> None:
        """Боевые soko_regio.json и international.json остаются пустыми {} до обновления UI."""
        self.assertEqual(json.loads(self.soko_live_path.read_text(encoding="utf-8")), {})
        self.assertEqual(json.loads(self.intl_live_path.read_text(encoding="utf-8")), {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
