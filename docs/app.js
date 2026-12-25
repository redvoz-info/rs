(() => {
  "use strict";

  // Базовые пути к JSON-данным (относительно docs/ с fallback на raw.githubusercontent.com)
  const RAW_BASE = "https://raw.githubusercontent.com/redvoz-info/rs/main/data";
  const LOCAL_BASE = "../data";

  const DATA_PATHS = {
    bg_voz: "schedule/bg_voz.json",
    serbia: "schedule/serbia.json",
    stations: "schedule/stations.json",
    international: "schedule/international.json",
    holidays: "schedule/holidays.json",
    cancellations: "status/cancellations.json",
    delays: "status/delays.json",
    replacements: "status/replacements.json",
    changes: "status/changes.json",
    station_closures: "status/station_closures.json",
  };

  // Приоритетный порядок станций БГ:ВОЗ по ходу веток (график 2026/2027)
  const PREFERRED_BG_VOZ_ORDER = [
    "Батајница",
    "Камендин",
    "Земун Поље",
    "Алтина",
    "Земун",
    "Тошин бунар",
    "Београд Центар",
    "Карађорђев парк",
    "Вуков споменик",
    "Панчевачки мост",
    "Крњача мост",
    "Крњача",
    "Себеш",
    "Овча",
    "Раковица",
    "Кнежевац",
    "Кијево",
    "Ресник",
    "Бела Река",
    "Барајево",
    "Барајево Центар",
    "Велики Борак",
    "Лесковац Колубарски",
    "Степојевац",
    "Вреоци",
    "Лазаревац",
  ];

  // 8 главных узлов Сербии для быстрых чипов под полем «Polazak»
  const POPULAR_CHIP_ORDER = [
    "Београд Центар",
    "ТПС Нови Сад",
    "Петроварадин",
    "Суботица",
    "Ниш",
    "Ужице",
    "Панчево Главна",
    "Шид",
  ];

  // Fallback-календарь праздников 2026/2027 на случай недоступности holidays.json
  const FALLBACK_HOLIDAYS = [
    "2027-01-01", "2027-01-02", "2027-01-07",
    "2027-02-15", "2027-02-16",
    "2027-04-30", "2027-05-01", "2027-05-02", "2027-05-03", "2027-05-04",
    "2027-11-11",
  ];
  const FALLBACK_HOLIDAY_EVES = [
    "2026-12-31", "2027-01-01", "2027-01-06",
    "2027-02-14", "2027-02-15",
    "2027-04-29", "2027-04-30", "2027-05-01", "2027-05-02", "2027-05-03",
    "2027-11-10",
  ];

  // Порядок отображения оперативных статусов
  const STATUS_DEFS = [
    { key: "cancellations", css: "cancel", label: "❌ OTKAZANO" },
    { key: "replacements", css: "bus", label: "🚌 ZAMENA AUTOBUSOM" },
    { key: "delays", css: "delay", label: "⏳ KAŠNJENJE" },
    { key: "changes", css: "change", label: "⚠️ IZMENA" },
  ];

  const STORAGE_ROUTE_KEY = "redvoz_route_v1";
  const STORAGE_RECENT_SR_KEY = "redvoz_sr_recent_v1";
  const STORAGE_THEME_KEY = "redvoz_theme_v1";
  const MAX_BG_TRAINS_TODAY = 6;
  const MAX_RECENT_ROUTES = 3;

  // Таблица транслитерации сербской кириллицы в сербскую латиницу
  const SERBIAN_CYR_TO_LAT = {
    А: "A", Б: "B", В: "V", Г: "G", Д: "D", Ђ: "Đ", Е: "E", Ж: "Ž", З: "Z", И: "I",
    Ј: "J", К: "K", Л: "L", Љ: "Lj", М: "M", Н: "N", Њ: "Nj", О: "O", П: "P", Р: "R",
    С: "S", Т: "T", Ћ: "Ć", У: "U", Ф: "F", Х: "H", Ц: "C", Ч: "Č", Џ: "Dž", Ш: "Š",
    а: "a", б: "b", в: "v", г: "g", д: "d", ђ: "đ", е: "e", ж: "ž", з: "z", и: "i",
    ј: "j", к: "k", л: "l", љ: "lj", м: "m", н: "n", њ: "nj", о: "o", п: "p", р: "r",
    с: "s", т: "t", ћ: "ć", у: "u", ф: "f", х: "h", ц: "c", ч: "č", џ: "dž", ш: "š",
  };

  // Признаки русского текста, который не следует ломать сербской транслитерацией
  const RUSSIAN_ONLY_RE = /[ыэёйщъьюяЫЭЁЙЩЪЬЮЯ]/;

  const state = {
    mode: "bg", // "bg" | "sr" | "intl"
    dateMode: "today", // "today" | "tomorrow" | "custom"
    selectedDate: "", // YYYY-MM-DD
    showAllTodaySr: false,
    bg: {
      from: "",
      to: "",
    },
    sr: {
      from: "",
      to: "",
    },
    intl: {
      from: "",
      to: "",
    },
    schedules: {
      bg: {},
      sr: {},
      intl: {},
    },
    stations: {},
    stationIndex: [], // Предварительно индексированные станции для мгновенного поиска
    loaded: {
      bg: false,
      sr: false,
      intl: false,
    },
    loadingSrPromise: null,
    holidays: new Set(FALLBACK_HOLIDAYS),
    holidayEves: new Set(FALLBACK_HOLIDAY_EVES),
    statuses: {
      cancellations: {},
      delays: {},
      replacements: {},
      changes: {},
      station_closures: {},
    },
    recentSrRoutes: [],
    autocompleteHighlight: {
      from: -1,
      to: -1,
    },
  };

  // Ссылки на DOM-элементы
  const els = {
    themeToggle: document.getElementById("themeToggle"),
    themeIcon: document.getElementById("themeIcon"),
    clockText: document.getElementById("clockText"),
    dayTypeBadge: document.getElementById("dayTypeBadge"),
    modeTabs: document.getElementById("modeTabs"),
    intlTab: document.getElementById("intlTab"),
    bgRoutePanel: document.getElementById("bgRoutePanel"),
    srRoutePanel: document.getElementById("srRoutePanel"),
    fromSelect: document.getElementById("fromSelect"),
    toSelect: document.getElementById("toSelect"),
    swapBtn: document.getElementById("swapBtn"),
    srFromBox: document.getElementById("srFromBox"),
    srFromInput: document.getElementById("srFromInput"),
    srFromClear: document.getElementById("srFromClear"),
    srFromDropdown: document.getElementById("srFromDropdown"),
    popularChips: document.getElementById("popularChips"),
    srSwapBtn: document.getElementById("srSwapBtn"),
    srToBox: document.getElementById("srToBox"),
    srToInput: document.getElementById("srToInput"),
    srToClear: document.getElementById("srToClear"),
    srToDropdown: document.getElementById("srToDropdown"),
    recentRoutesWrap: document.getElementById("recentRoutesWrap"),
    recentRoutes: document.getElementById("recentRoutes"),
    dateBar: document.getElementById("dateBar"),
    datePicker: document.getElementById("datePicker"),
    datePickerLabel: document.getElementById("datePickerLabel"),
    routeHeading: document.getElementById("routeHeading"),
    resultsCount: document.getElementById("resultsCount"),
    statusBanner: document.getElementById("statusBanner"),
    stationClosureBanner: document.getElementById("stationClosureBanner"),
    trainsList: document.getElementById("trainsList"),
    refreshBtn: document.getElementById("refreshBtn"),
    refreshLabel: document.getElementById("refreshLabel"),
    lastUpdated: document.getElementById("lastUpdated"),
  };

  /**
   * Точная транслитерация сербской кириллицы в сербскую латиницу.
   */
  function cyrToLat(text) {
    if (!text) return "";
    const chars = Array.from(String(text));
    let out = "";

    for (let i = 0; i < chars.length; i += 1) {
      const ch = chars[i];
      const mapped = SERBIAN_CYR_TO_LAT[ch];
      if (!mapped) {
        out += ch;
        continue;
      }

      if (ch === "Љ" || ch === "Њ" || ch === "Џ") {
        const next = chars[i + 1] || "";
        const prev = chars[i - 1] || "";
        const isUpperLetter = (c) => /[А-ЯЂЈЉЊЋЏA-ZČĆĐŠŽ]/.test(c);
        const isLowerLetter = (c) => /[а-яђјљњћџa-zčćđšž]/.test(c);
        if (isUpperLetter(next) || (!isLowerLetter(next) && isUpperLetter(prev))) {
          out += mapped.toUpperCase();
        } else {
          out += mapped;
        }
      } else {
        out += mapped;
      }
    }
    return out;
  }

  /**
   * Нормализация строки для поиска без учёта регистра, кириллицы и сербской диакритики.
   */
  function normalizeSearchText(text) {
    if (!text) return "";
    const lat = cyrToLat(String(text));
    return lat
      .replace(/Đ/g, "dj")
      .replace(/đ/g, "dj")
      .replace(/[ČĆčć]/g, "c")
      .replace(/[Šš]/g, "s")
      .replace(/[Žž]/g, "z")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();
  }

  /**
   * Возвращает отображаемое название станции строго на сербской латинице.
   */
  function getStationLat(cyrKey) {
    if (!cyrKey) return "";
    const meta = state.stations[cyrKey];
    if (meta && meta.lat) return meta.lat;
    return cyrToLat(cyrKey);
  }

  /**
   * Возвращает объект временного закрытия станции на дату dateStr или null, если станция открыта.
   */
  function getStationClosure(stationCyr, dateStr) {
    if (!stationCyr) return null;
    const closures = state.statuses.station_closures || {};
    const info = closures[stationCyr];
    if (!info || typeof info !== "object" || info.status !== "closed") {
      return null;
    }
    const targetDate = dateStr || getEffectiveDate(getBelgradeNow());
    if (info.since && targetDate < String(info.since)) {
      return null;
    }
    if (info.until && targetDate > String(info.until)) {
      return null;
    }
    return info;
  }

  /**
   * Форматирует отображаемое название станции в списках/чипах: префикс «🚫 » только для закрытых.
   */
  function formatStationLabel(stationCyr, labelText, dateStr) {
    return getStationClosure(stationCyr, dateStr) ? `🚫 ${labelText}` : labelText;
  }

  function formatStatusReason(rawText) {
    if (!rawText) return "";
    const text = String(rawText).trim();
    if (!text) return "";
    if (RUSSIAN_ONLY_RE.test(text)) {
      return text;
    }
    return cyrToLat(text);
  }

  /**
   * Загрузка JSON с параметром ?t= для обхода кэша и fallback между ../data и raw.githubusercontent.com.
   */
  async function fetchJsonWithFallback(relPath) {
    const bust = `t=${Date.now()}`;
    const isGitHubPages = window.location.hostname.endsWith(".github.io");

    const urls = isGitHubPages
      ? [`${RAW_BASE}/${relPath}?${bust}`, `${LOCAL_BASE}/${relPath}?${bust}`]
      : [`${LOCAL_BASE}/${relPath}?${bust}`, `${RAW_BASE}/${relPath}?${bust}`];

    let lastError = null;
    for (const url of urls) {
      try {
        const resp = await fetch(url, { cache: "no-store" });
        if (!resp.ok) {
          throw new Error(`HTTP ${resp.status}`);
        }
        const json = await resp.json();
        return json && typeof json === "object" ? json : {};
      } catch (err) {
        lastError = err;
      }
    }
    throw lastError || new Error(`Neuspešno učitavanje: ${relPath}`);
  }

  /**
   * Текущие дата и время в часовом поясе Europe/Belgrade.
   */
  function getBelgradeNow() {
    const now = new Date();
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Europe/Belgrade",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    }).formatToParts(now);

    const map = {};
    for (const part of parts) {
      map[part.type] = part.value;
    }

    const hour = Number(map.hour);
    const minute = Number(map.minute);

    return {
      dateStr: `${map.year}-${map.month}-${map.day}`,
      displayDate: `${map.day}.${map.month}.${map.year}`,
      displayTime: `${map.hour}:${map.minute}`,
      displayTimeSec: `${map.hour}:${map.minute}:${map.second}`,
      minutesOfDay: hour * 60 + minute,
    };
  }

  function shiftIsoDate(isoDate, deltaDays) {
    const [y, m, d] = isoDate.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
    const yy = dt.getUTCFullYear();
    const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
    const dd = String(dt.getUTCDate()).padStart(2, "0");
    return `${yy}-${mm}-${dd}`;
  }

  function formatIsoDisplay(isoDate) {
    if (!isoDate || isoDate.length < 10) return "";
    const [y, m, d] = isoDate.split("-");
    return `${d}.${m}.${y}`;
  }

  /**
   * День недели по ISO: 0 = Понедельник, ..., 5 = Суббота, 6 = Воскресенье.
   * Совпадает с нумерацией calendar.weekdays в serbia.json.
   */
  function getIsoWeekday(isoDate) {
    const [y, m, d] = isoDate.split("-").map(Number);
    const jsDay = new Date(Date.UTC(y, m - 1, d)).getUTCDay(); // 0=Вс..6=Сб
    return (jsDay + 6) % 7;
  }

  function isSerbianHoliday(isoDate) {
    return state.holidays.has(isoDate);
  }

  function isSerbianHolidayEve(isoDate) {
    return state.holidayEves.has(isoDate);
  }

  function getDayTypeLabel(isoDate) {
    if (isSerbianHoliday(isoDate)) return "Državni praznik";
    const isoWd = getIsoWeekday(isoDate);
    if (isoWd === 5 || isoWd === 6) return "Vikend";
    return "Radni dan";
  }

  function getEffectiveDate(nowInfo) {
    if (state.dateMode === "tomorrow") {
      return shiftIsoDate(nowInfo.dateStr, 1);
    }
    if (state.dateMode === "custom" && state.selectedDate) {
      return state.selectedDate;
    }
    return nowInfo.dateStr;
  }

  /**
   * Единая проверка календаря: ходит ли поезд в выбранную дату isoDate.
   * Для BG:VOZ использует days + holidays.json.
   * Для Srbija использует calendar (weekdays, exclude_holidays, exclude_holiday_eve, active_ranges, suspended).
   * Возвращает { runs: boolean, suspended: boolean }.
   */
  function evaluateTrainCalendar(trainInfo, isoDate) {
    const cal = trainInfo && typeof trainInfo.calendar === "object" ? trainInfo.calendar : null;
    if (cal) {
      if (cal.suspended) {
        return { runs: true, suspended: true };
      }

      const isoWd = getIsoWeekday(isoDate);
      if (Array.isArray(cal.weekdays) && cal.weekdays.length > 0 && !cal.weekdays.includes(isoWd)) {
        return { runs: false, suspended: false };
      }

      if (cal.exclude_holidays && isSerbianHoliday(isoDate)) {
        return { runs: false, suspended: false };
      }

      if (cal.exclude_holiday_eve && isSerbianHolidayEve(isoDate)) {
        return { runs: false, suspended: false };
      }

      if (Array.isArray(cal.active_ranges) && cal.active_ranges.length > 0) {
        const inRange = cal.active_ranges.some((rng) => {
          const from = rng && rng.from ? String(rng.from) : "0000-01-01";
          const to = rng && rng.to ? String(rng.to) : "9999-12-31";
          return isoDate >= from && isoDate <= to;
        });
        if (!inRange) {
          return { runs: false, suspended: false };
        }
      }

      return { runs: true, suspended: false };
    }

    // БГ:ВОЗ — проверка по полю days + holidays.json
    const rule = String((trainInfo && trainInfo.days) || "daily").trim().toLowerCase();
    if (rule === "daily") return { runs: true, suspended: false };
    const isoWd = getIsoWeekday(isoDate);
    const isWeekend = isoWd === 5 || isoWd === 6;
    const isHoliday = isSerbianHoliday(isoDate);
    if (rule === "workdays") return { runs: !isWeekend && !isHoliday, suspended: false };
    if (rule === "weekends") return { runs: isWeekend || isHoliday, suspended: false };
    return { runs: true, suspended: false };
  }

  function timeToMinutes(hhmm) {
    const [h, m] = String(hhmm).split(":").map(Number);
    return h * 60 + m;
  }

  function formatDuration(totalMin) {
    if (totalMin < 60) {
      return `${totalMin} min`;
    }
    const h = Math.floor(totalMin / 60);
    const m = totalMin % 60;
    return m > 0 ? `${h}h ${m}m` : `${h}h`;
  }

  function getActiveSchedule() {
    return state.schedules[state.mode] || {};
  }

  function getModeRoute() {
    return state[state.mode] || state.bg;
  }

  function getOrderedBgStations(schedule) {
    const present = new Set();
    for (const train of Object.values(schedule)) {
      const stops = Array.isArray(train.stops) ? train.stops : [];
      for (const stop of stops) {
        if (stop && stop.station) {
          present.add(stop.station);
        }
      }
    }
    const ordered = PREFERRED_BG_VOZ_ORDER.filter((st) => present.has(st));
    const extras = Array.from(present)
      .filter((st) => !ordered.includes(st))
      .sort((a, b) => cyrToLat(a).localeCompare(cyrToLat(b), "sr"));
    return ordered.concat(extras);
  }

  /**
   * Станции, до которых можно доехать прямым поездом от fromStation.
   */
  function getReachableDestinations(schedule, fromStation) {
    const reachable = new Set();
    if (!fromStation) return reachable;
    for (const train of Object.values(schedule)) {
      const stops = Array.isArray(train.stops) ? train.stops : [];
      const fromIdx = stops.findIndex((s) => s && s.station === fromStation);
      if (fromIdx === -1) continue;
      for (let i = fromIdx + 1; i < stops.length; i += 1) {
        if (stops[i] && stops[i].station) {
          reachable.add(stops[i].station);
        }
      }
    }
    return reachable;
  }

  /**
   * Индексация stations.json + всех станций активного расписания для быстрого поиска.
   */
  function rebuildStationIndex() {
    const keys = new Set(Object.keys(state.stations || {}));
    for (const sched of [state.schedules.sr, state.schedules.intl]) {
      for (const tr of Object.values(sched || {})) {
        for (const st of tr.stops || []) {
          if (st && st.station) keys.add(st.station);
        }
      }
    }

    const list = [];
    for (const cyr of keys) {
      const meta = state.stations[cyr] || {};
      const lat = meta.lat || cyrToLat(cyr);
      const searchKey = meta.search_key || normalizeSearchText(lat);
      const aliases = Array.isArray(meta.aliases) ? meta.aliases : [];
      const normAliases = aliases.map((a) => normalizeSearchText(a)).filter(Boolean);
      const normRu = meta.ru ? normalizeSearchText(meta.ru) : "";
      const normCyr = normalizeSearchText(cyr);
      const normLat = normalizeSearchText(lat);

      list.push({
        cyr,
        lat,
        searchKey,
        normLat,
        normCyr,
        normRu,
        normAliases,
        popular: Boolean(meta.popular),
      });
    }

    list.sort((a, b) => {
      if (a.popular !== b.popular) return a.popular ? -1 : 1;
      return a.lat.localeCompare(b.lat, "sr");
    });

    state.stationIndex = list;
  }

  /**
   * Поиск станций для автодополнения (allowedSet ограничивает выдачу прямыми направлениями для Dolazak).
   */
  function searchStations(query, allowedSet = null, limit = 30) {
    const q = normalizeSearchText(query);
    const pool = allowedSet
      ? state.stationIndex.filter((item) => allowedSet.has(item.cyr))
      : state.stationIndex;

    if (!q) {
      return pool.slice(0, limit);
    }

    const scored = [];
    for (const item of pool) {
      let rank = 99;
      if (item.searchKey === q || item.normLat === q) {
        rank = 0;
      } else if (item.searchKey.startsWith(q) || item.normLat.startsWith(q)) {
        rank = 1;
      } else if (item.normAliases.some((al) => al === q || al.startsWith(q))) {
        rank = 2;
      } else if (
        item.searchKey.includes(q) ||
        item.normLat.includes(q) ||
        item.normCyr.includes(q) ||
        item.normRu.includes(q) ||
        item.normAliases.some((al) => al.includes(q))
      ) {
        rank = 3;
      }

      if (rank < 99) {
        scored.push({ item, rank });
      }
    }

    scored.sort((a, b) => {
      if (a.rank !== b.rank) return a.rank - b.rank;
      if (a.item.popular !== b.item.popular) return a.item.popular ? -1 : 1;
      return a.item.lat.localeCompare(b.item.lat, "sr");
    });

    return scored.slice(0, limit).map((s) => s.item);
  }

  /**
   * Поиск прямых рейсов между fromStation и toStation на выбранную дату.
   */
  function findTrainsForRoute(schedule, fromStation, toStation, nowInfo, targetDate, isTodayMode, mode) {
    const candidates = [];

    for (const [trainNum, info] of Object.entries(schedule)) {
      const stops = Array.isArray(info.stops) ? info.stops : [];
      let fromIdx = -1;
      let toIdx = -1;

      for (let i = 0; i < stops.length; i += 1) {
        const stop = stops[i];
        if (!stop) continue;
        if (fromIdx === -1) {
          if (stop.station === fromStation) {
            fromIdx = i;
          }
        } else if (stop.station === toStation) {
          toIdx = i;
          break;
        }
      }

      if (fromIdx === -1 || toIdx === -1) continue;

      const fromStop = stops[fromIdx];
      const toStop = stops[toIdx];
      const depTime = fromStop.dep || fromStop.time;
      const arrTime = toStop.arr || toStop.time;
      const depMin = timeToMinutes(depTime);
      const arrMin = timeToMinutes(arrTime);
      const fromOffset = Number(fromStop.day_offset || 0);
      const toOffset = Number(toStop.day_offset || 0);
      let dayDelta = toOffset - fromOffset;
      let duration = arrMin - depMin + dayDelta * 1440;
      if (duration < 0) {
        duration += 1440;
        dayDelta += 1;
      }

      candidates.push({
        trainNum: String(trainNum),
        info,
        line: info.line || `${fromStation} — ${toStation}`,
        type: info.type || "",
        brand: info.brand || null,
        classes: Array.isArray(info.classes) ? info.classes : [],
        reservation: info.reservation || null,
        notes: Array.isArray(info.notes) ? info.notes : [],
        stops,
        fromIdx,
        toIdx,
        depTime,
        arrTime,
        depMin,
        duration,
        dayDelta,
      });
    }

    if (candidates.length === 0) {
      return { trains: [], hiddenEarlierCount: 0 };
    }

    const compareTrains = (a, b) =>
      a.depMin - b.depMin || a.duration - b.duration || a.trainNum.localeCompare(b.trainNum);

    const forDate = (isoDate, isTomorrowTag) => {
      const matched = [];
      for (const cand of candidates) {
        const calRes = evaluateTrainCalendar(cand.info, isoDate);
        if (!calRes.runs) continue;
        matched.push({
          ...cand,
          serviceDate: isoDate,
          isTomorrow: isTomorrowTag,
          suspended: calRes.suspended,
        });
      }
      matched.sort(compareTrains);
      return matched;
    };

    const minToday = Math.max(0, nowInfo.minutesOfDay - 5);

    if (mode === "bg") {
      if (isTodayMode) {
        const allToday = forDate(targetDate, false);
        const upcomingToday = allToday.filter((c) => c.depMin >= minToday);
        const result = upcomingToday.slice(0, MAX_BG_TRAINS_TODAY);

        if (result.length < MAX_BG_TRAINS_TODAY) {
          const tomorrowStr = shiftIsoDate(targetDate, 1);
          const tomorrowTrains = forDate(tomorrowStr, true);
          result.push(...tomorrowTrains.slice(0, MAX_BG_TRAINS_TODAY - result.length));
        }
        return { trains: result, hiddenEarlierCount: 0 };
      }

      const dayTrains = forDate(targetDate, state.dateMode === "tomorrow");
      return { trains: dayTrains, hiddenEarlierCount: 0 };
    }

    // Режим Srbija / Međunarodni
    const allDay = forDate(targetDate, state.dateMode === "tomorrow");
    if (isTodayMode && !state.showAllTodaySr) {
      const upcoming = allDay.filter((c) => c.depMin >= minToday);
      const hiddenEarlierCount = allDay.length - upcoming.length;
      return { trains: upcoming, hiddenEarlierCount };
    }

    return { trains: allDay, hiddenEarlierCount: 0 };
  }

  /**
   * Проверка оперативных статусов (data/status/*.json) для поезда на дату serviceDate
   * (с проверкой вчерашнего дня для ночных рейсов 00:00–03:30).
   */
  function getTrainStatuses(trainNum, serviceDate, depMin, isSuspended) {
    const matched = [];

    if (isSuspended) {
      matched.push({
        css: "suspended",
        label: "⛔ Privremeno ne saobraća",
        detail: "",
      });
    }

    const datesToCheck = [serviceDate];
    if (depMin <= 3 * 60 + 30) {
      datesToCheck.push(shiftIsoDate(serviceDate, -1));
    }

    for (const def of STATUS_DEFS) {
      const bucket = state.statuses[def.key] || {};
      let foundReason = null;

      for (const dateKey of datesToCheck) {
        const dayObj = bucket[dateKey];
        if (dayObj && typeof dayObj === "object" && Object.prototype.hasOwnProperty.call(dayObj, trainNum)) {
          foundReason = dayObj[trainNum];
          break;
        }
      }

      if (foundReason !== null) {
        matched.push({
          css: def.css,
          label: def.label,
          detail: formatStatusReason(foundReason),
        });
      }
    }

    if (matched.length === 0) {
      return [{ css: "ok", label: "✅ Po redu vožnje", detail: "" }];
    }
    return matched;
  }

  // === ХРАНЕНИЕ В LOCALSTORAGE ===
  function saveRouteToStorage() {
    try {
      localStorage.setItem(
        STORAGE_ROUTE_KEY,
        JSON.stringify({
          mode: state.mode,
          from: state.bg.from,
          to: state.bg.to,
          srFrom: state.sr.from,
          srTo: state.sr.to,
        })
      );
    } catch (_err) {
      // Игнорируем ограничения приватного режима
    }
  }

  function loadRouteFromStorage() {
    try {
      const raw = localStorage.getItem(STORAGE_ROUTE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch (_err) {
      return null;
    }
  }

  function loadRecentSrRoutes() {
    try {
      const raw = localStorage.getItem(STORAGE_RECENT_SR_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      return parsed
        .filter((r) => r && typeof r.from === "string" && typeof r.to === "string" && r.from && r.to)
        .slice(0, MAX_RECENT_ROUTES);
    } catch (_err) {
      return [];
    }
  }

  function recordRecentSrRoute(from, to) {
    if (!from || !to || from === to || state.mode !== "sr") return;
    const filtered = state.recentSrRoutes.filter((r) => !(r.from === from && r.to === to));
    state.recentSrRoutes = [{ from, to }, ...filtered].slice(0, MAX_RECENT_ROUTES);
    try {
      localStorage.setItem(STORAGE_RECENT_SR_KEY, JSON.stringify(state.recentSrRoutes));
    } catch (_err) {
      // Игнорируем ошибку записи
    }
    renderRecentRoutes();
  }

  // === ТЕМА ===
  function applyTheme(theme) {
    const root = document.documentElement;
    if (theme === "dark" || theme === "light") {
      root.setAttribute("data-theme", theme);
    } else {
      root.removeAttribute("data-theme");
    }

    const effectiveDark =
      theme === "dark" ||
      (!theme && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
    els.themeIcon.textContent = effectiveDark ? "☀️" : "🌙";
  }

  function initTheme() {
    let saved = null;
    try {
      saved = localStorage.getItem(STORAGE_THEME_KEY);
    } catch (_err) {
      saved = null;
    }
    applyTheme(saved);

    els.themeToggle.addEventListener("click", () => {
      const curAttr = document.documentElement.getAttribute("data-theme");
      const isCurrentlyDark =
        curAttr === "dark" ||
        (!curAttr && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
      const nextTheme = isCurrentlyDark ? "light" : "dark";
      try {
        localStorage.setItem(STORAGE_THEME_KEY, nextTheme);
      } catch (_err) {
        // Игнорируем
      }
      applyTheme(nextTheme);
    });
  }

  // === ШАПКА, ВКЛАДКИ, ДАТА ===
  function updateClock() {
    const nowInfo = getBelgradeNow();
    const targetDate = getEffectiveDate(nowInfo);
    els.clockText.textContent = `Beograd: ${nowInfo.displayTime} • ${nowInfo.displayDate}`;
    els.dayTypeBadge.textContent = getDayTypeLabel(targetDate);
  }

  function renderModeTabs() {
    const hasIntl = Object.keys(state.schedules.intl || {}).length > 0;
    els.intlTab.hidden = !hasIntl;
    if (!hasIntl && state.mode === "intl") {
      state.mode = "bg";
    }

    const tabs = els.modeTabs.querySelectorAll(".mode-tab");
    tabs.forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.mode === state.mode);
    });

    const isBg = state.mode === "bg";
    els.bgRoutePanel.hidden = !isBg;
    els.srRoutePanel.hidden = isBg;
  }

  function renderDateBar() {
    const nowInfo = getBelgradeNow();
    const tabs = els.dateBar.querySelectorAll(".date-tab");
    tabs.forEach((tab) => {
      const mode = tab.dataset.dateMode;
      if (mode) {
        tab.classList.toggle("active", state.dateMode === mode);
      } else {
        tab.classList.toggle("active", state.dateMode === "custom");
      }
    });

    if (state.dateMode === "custom" && state.selectedDate) {
      els.datePickerLabel.textContent = `📅 ${formatIsoDisplay(state.selectedDate)}`;
      els.datePicker.value = state.selectedDate;
    } else {
      els.datePickerLabel.textContent = "📅 Datum";
      els.datePicker.value = getEffectiveDate(nowInfo);
    }
  }

  // === ПАНЕЛЬ BG:VOZ (2-кликовый select) ===
  function populateBgFromSelect(preferredFrom) {
    const stations = getOrderedBgStations(state.schedules.bg);
    const targetDate = getEffectiveDate(getBelgradeNow());
    els.fromSelect.innerHTML = "";

    for (const station of stations) {
      const opt = document.createElement("option");
      opt.value = station;
      opt.textContent = formatStationLabel(station, cyrToLat(station), targetDate);
      els.fromSelect.appendChild(opt);
    }

    if (preferredFrom && stations.includes(preferredFrom)) {
      state.bg.from = preferredFrom;
    } else if (stations.includes("Београд Центар")) {
      state.bg.from = "Београд Центар";
    } else {
      state.bg.from = stations[0] || "";
    }
    els.fromSelect.value = state.bg.from;
  }

  function populateBgToSelect(preferredTo) {
    const allOrdered = getOrderedBgStations(state.schedules.bg);
    const reachable = getReachableDestinations(state.schedules.bg, state.bg.from);
    const destStations = allOrdered.filter((st) => reachable.has(st));
    const targetDate = getEffectiveDate(getBelgradeNow());

    els.toSelect.innerHTML = "";
    for (const station of destStations) {
      const opt = document.createElement("option");
      opt.value = station;
      opt.textContent = formatStationLabel(station, cyrToLat(station), targetDate);
      els.toSelect.appendChild(opt);
    }

    if (preferredTo && destStations.includes(preferredTo)) {
      state.bg.to = preferredTo;
    } else if (destStations.includes("Вуков споменик")) {
      state.bg.to = "Вуков споменик";
    } else if (destStations.includes("Београд Центар")) {
      state.bg.to = "Београд Центар";
    } else {
      state.bg.to = destStations[0] || "";
    }
    els.toSelect.value = state.bg.to;
  }

  /**
   * Обновляет подписи станций в селектах/чипах (нужно при смене даты или обновлении статусов).
   */
  function refreshStationLabels() {
    const targetDate = getEffectiveDate(getBelgradeNow());
    for (const selectEl of [els.fromSelect, els.toSelect]) {
      for (const opt of selectEl.options) {
        opt.textContent = formatStationLabel(opt.value, cyrToLat(opt.value), targetDate);
      }
    }
    if (state.loaded.sr || state.loaded.intl) {
      renderPopularChips();
      renderRecentRoutes();
    }
  }

  // === ПАНЕЛЬ SRBIJA (автодополнение + популярные чипы + недавние маршруты) ===
  function renderPopularChips() {
    els.popularChips.innerHTML = "";
    const route = getModeRoute();
    const targetDate = getEffectiveDate(getBelgradeNow());
    const availableKeys = new Set(state.stationIndex.map((s) => s.cyr));
    const chipsList = POPULAR_CHIP_ORDER.filter((cyr) => availableKeys.has(cyr));

    for (const cyr of chipsList) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "station-chip";
      if (route.from === cyr) btn.classList.add("active");
      const lat = getStationLat(cyr);
      const shortLabel = lat === "Pančevo Glavna" ? "Pančevo" : lat;
      btn.textContent = formatStationLabel(cyr, shortLabel, targetDate);
      btn.title = lat;
      btn.addEventListener("click", () => {
        selectSrFrom(cyr);
      });
      els.popularChips.appendChild(btn);
    }
  }

  function renderRecentRoutes() {
    if (state.mode !== "sr" || state.recentSrRoutes.length === 0) {
      els.recentRoutesWrap.hidden = true;
      els.recentRoutes.innerHTML = "";
      return;
    }

    els.recentRoutesWrap.hidden = false;
    els.recentRoutes.innerHTML = "";
    const targetDate = getEffectiveDate(getBelgradeNow());

    for (const item of state.recentSrRoutes) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "recent-chip";
      const fromText = formatStationLabel(item.from, getStationLat(item.from), targetDate);
      const toText = formatStationLabel(item.to, getStationLat(item.to), targetDate);
      btn.textContent = `${fromText} → ${toText}`;
      btn.addEventListener("click", () => {
        state.sr.from = item.from;
        state.sr.to = item.to;
        state.showAllTodaySr = false;
        syncSrInputs();
        saveRouteToStorage();
        renderTrains();
      });
      els.recentRoutes.appendChild(btn);
    }
  }

  function syncSrInputs() {
    const route = getModeRoute();
    els.srFromInput.value = route.from ? getStationLat(route.from) : "";
    els.srFromClear.hidden = !els.srFromInput.value;
    els.srToInput.value = route.to ? getStationLat(route.to) : "";
    els.srToClear.hidden = !els.srToInput.value;
    renderPopularChips();
  }

  function closeDropdown(kind) {
    const dd = kind === "from" ? els.srFromDropdown : els.srToDropdown;
    const inp = kind === "from" ? els.srFromInput : els.srToInput;
    dd.hidden = true;
    inp.setAttribute("aria-expanded", "false");
    state.autocompleteHighlight[kind] = -1;
  }

  function openDropdown(kind, queryText) {
    const dd = kind === "from" ? els.srFromDropdown : els.srToDropdown;
    const inp = kind === "from" ? els.srFromInput : els.srToInput;
    const schedule = getActiveSchedule();
    const route = getModeRoute();

    let allowedSet = null;
    if (kind === "to") {
      if (!route.from) {
        dd.innerHTML = '<div class="autocomplete-empty">Prvo izaberite stanicu polaska.</div>';
        dd.hidden = false;
        inp.setAttribute("aria-expanded", "true");
        return;
      }
      allowedSet = getReachableDestinations(schedule, route.from);
    }

    const matches = searchStations(queryText, allowedSet, 35);
    dd.innerHTML = "";
    state.autocompleteHighlight[kind] = -1;

    if (matches.length === 0) {
      const empty = document.createElement("div");
      empty.className = "autocomplete-empty";
      empty.textContent =
        kind === "to"
          ? "Nema direktnih linija za ovaj upit."
          : "Stanica nije pronađena.";
      dd.appendChild(empty);
    } else {
      const targetDate = getEffectiveDate(getBelgradeNow());
      for (let i = 0; i < matches.length; i += 1) {
        const st = matches[i];
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "autocomplete-item";
        btn.setAttribute("role", "option");
        btn.dataset.cyr = st.cyr;

        const nameSpan = document.createElement("span");
        nameSpan.textContent = formatStationLabel(st.cyr, st.lat, targetDate);
        btn.appendChild(nameSpan);

        if (st.popular) {
          const tag = document.createElement("span");
          tag.className = "autocomplete-tag";
          tag.textContent = "★";
          btn.appendChild(tag);
        }

        // mousedown срабатывает до blur поля ввода
        btn.addEventListener("mousedown", (e) => {
          e.preventDefault();
          if (kind === "from") {
            selectSrFrom(st.cyr);
          } else {
            selectSrTo(st.cyr);
          }
        });
        dd.appendChild(btn);
      }
    }

    dd.hidden = false;
    inp.setAttribute("aria-expanded", "true");
  }

  function selectSrFrom(cyrStation) {
    const route = getModeRoute();
    const schedule = getActiveSchedule();
    route.from = cyrStation;
    state.showAllTodaySr = false;

    const reachable = getReachableDestinations(schedule, cyrStation);
    if (!route.to || !reachable.has(route.to)) {
      // Если текущая станция назначения недостижима — подбираем популярную прямую или сбрасываем
      if (reachable.has("ТПС Нови Сад")) {
        route.to = "ТПС Нови Сад";
      } else if (reachable.has("Београд Центар")) {
        route.to = "Београд Центар";
      } else {
        route.to = "";
      }
    }

    closeDropdown("from");
    syncSrInputs();
    saveRouteToStorage();

    if (route.from && route.to) {
      recordRecentSrRoute(route.from, route.to);
      renderTrains();
    } else {
      renderTrains();
      els.srToInput.focus();
      openDropdown("to", "");
    }
  }

  function selectSrTo(cyrStation) {
    const route = getModeRoute();
    route.to = cyrStation;
    state.showAllTodaySr = false;
    closeDropdown("to");
    syncSrInputs();
    saveRouteToStorage();
    recordRecentSrRoute(route.from, route.to);
    renderTrains();
  }

  function handleAutocompleteKeydown(kind, event) {
    const dd = kind === "from" ? els.srFromDropdown : els.srToDropdown;
    if (dd.hidden) return;
    const items = Array.from(dd.querySelectorAll(".autocomplete-item"));
    if (items.length === 0) return;

    if (event.key === "ArrowDown") {
      event.preventDefault();
      state.autocompleteHighlight[kind] = (state.autocompleteHighlight[kind] + 1) % items.length;
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      state.autocompleteHighlight[kind] =
        (state.autocompleteHighlight[kind] - 1 + items.length) % items.length;
    } else if (event.key === "Enter") {
      event.preventDefault();
      const idx = state.autocompleteHighlight[kind] >= 0 ? state.autocompleteHighlight[kind] : 0;
      const chosen = items[idx];
      if (chosen && chosen.dataset.cyr) {
        if (kind === "from") selectSrFrom(chosen.dataset.cyr);
        else selectSrTo(chosen.dataset.cyr);
      }
      return;
    } else if (event.key === "Escape") {
      closeDropdown(kind);
      return;
    } else {
      return;
    }

    items.forEach((el, i) => {
      const isActive = i === state.autocompleteHighlight[kind];
      el.classList.toggle("highlighted", isActive);
      if (isActive) el.scrollIntoView({ block: "nearest" });
    });
  }

  // === ОТРИСОВКА КАРТОЧЕК РЕЙСОВ ===
  function buildTypeBadge(train) {
    const badge = document.createElement("span");
    if (train.brand === "Soko") {
      badge.className = "type-badge soko";
      badge.textContent = "⚡ SOKO";
      return badge;
    }
    const t = String(train.type || "").trim();
    if (!t) return null;
    const low = t.toLowerCase();
    const css = ["ic", "ir", "rex", "re"].includes(low) ? low : "re";
    badge.className = `type-badge ${css}`;
    badge.textContent = t;
    return badge;
  }

  function buildStopsSpoiler(train) {
    const details = document.createElement("details");
    details.className = "stops-spoiler";

    const summary = document.createElement("summary");
    summary.textContent = `Stanice (${train.stops.length})`;
    details.appendChild(summary);

    const ul = document.createElement("ul");
    ul.className = "stops-timeline";

    for (let i = 0; i < train.stops.length; i += 1) {
      const st = train.stops[i];
      const li = document.createElement("li");
      li.className = "stop-row";
      if (i >= train.fromIdx && i <= train.toIdx) {
        li.classList.add("in-trip");
      }
      if (i === train.fromIdx || i === train.toIdx) {
        li.classList.add("endpoint");
      }

      const dot = document.createElement("span");
      dot.className = "stop-dot";

      const name = document.createElement("span");
      const stopClosure = getStationClosure(st.station, train.serviceDate);
      if (stopClosure) {
        li.classList.add("stop-closed");
        name.textContent = `🚫 ${getStationLat(st.station)}`;
      } else {
        name.textContent = getStationLat(st.station);
      }

      const tm = document.createElement("span");
      tm.className = "stop-time";
      const arr = st.arr || st.time;
      const dep = st.dep || st.time;
      tm.textContent = arr && dep && arr !== dep ? `${arr} / ${dep}` : dep || arr;

      li.append(dot, name, tm);
      ul.appendChild(li);
    }

    details.appendChild(ul);
    return details;
  }

  function renderStationClosureBanner(route, targetDate) {
    const items = [];
    const seenStations = new Set();

    for (const stationCyr of [route.from, route.to]) {
      if (!stationCyr || seenStations.has(stationCyr)) continue;
      seenStations.add(stationCyr);
      const closure = getStationClosure(stationCyr, targetDate);
      if (!closure) continue;
      const stationName = getStationLat(stationCyr);
      const reasonSr = String(closure.reason_sr || "").trim();
      const text = reasonSr
        ? `🚫 Stanica ${stationName} je privremeno zatvorena — ${reasonSr}`
        : `🚫 Stanica ${stationName} je privremeno zatvorena`;
      items.push(text);
    }

    if (items.length === 0) {
      els.stationClosureBanner.hidden = true;
      els.stationClosureBanner.innerHTML = "";
      return;
    }

    els.stationClosureBanner.innerHTML = "";
    for (const line of items) {
      const div = document.createElement("div");
      div.textContent = line;
      els.stationClosureBanner.appendChild(div);
    }
    els.stationClosureBanner.hidden = false;
  }

  function renderTrainCard(train, isRichMode, route) {
    const statuses = getTrainStatuses(train.trainNum, train.serviceDate, train.depMin, train.suspended);
    const primaryCss = statuses[0].css;
    const hasClosedEndpoint = Boolean(
      getStationClosure(route.from, train.serviceDate) ||
        getStationClosure(route.to, train.serviceDate)
    );

    const card = document.createElement("article");
    card.className = hasClosedEndpoint
      ? `train-card status-${primaryCss} has-station-closed`
      : `train-card status-${primaryCss}`;

    // Для Srbija / Međunarodni: шапка с бейджами типа, классов, номера и брони
    if (isRichMode) {
      const badgesRow = document.createElement("div");
      badgesRow.className = "train-badges";

      const typeBadge = buildTypeBadge(train);
      if (typeBadge) badgesRow.appendChild(typeBadge);

      const numSpan = document.createElement("span");
      numSpan.className = "train-num";
      numSpan.textContent = `Voz br. ${train.trainNum}`;
      badgesRow.appendChild(numSpan);

      if (train.classes.length > 0) {
        const clsBadge = document.createElement("span");
        clsBadge.className = "class-badge";
        clsBadge.textContent = train.classes.includes("1") ? "1/2 kl." : "2 kl.";
        badgesRow.appendChild(clsBadge);
      }

      if (train.reservation === "mandatory") {
        const resBadge = document.createElement("span");
        resBadge.className = "res-badge";
        resBadge.textContent = "🎫 Obavezna rezervacija";
        badgesRow.appendChild(resBadge);
      }

      card.appendChild(badgesRow);
    }

    // Строка времени: отправление → прибытие (+1 dan), длительность и Sutra
    const topRow = document.createElement("div");
    topRow.className = "train-top";

    const times = document.createElement("div");
    times.className = "train-times";

    const depEl = document.createElement("span");
    depEl.className = "time-dep";
    depEl.textContent = train.depTime;

    const arrowEl = document.createElement("span");
    arrowEl.className = "time-arrow";
    arrowEl.textContent = "→";

    const arrEl = document.createElement("span");
    arrEl.className = "time-arr";
    arrEl.textContent = train.arrTime;

    times.append(depEl, arrowEl, arrEl);

    if (train.dayDelta > 0) {
      const offsetEl = document.createElement("span");
      offsetEl.className = "day-offset-pill";
      offsetEl.textContent = `+${train.dayDelta} dan`;
      times.appendChild(offsetEl);
    }

    const pills = document.createElement("div");
    pills.className = "train-pills";

    const durEl = document.createElement("span");
    durEl.className = "duration-pill";
    durEl.textContent = formatDuration(train.duration);
    pills.appendChild(durEl);

    if (train.isTomorrow && state.dateMode === "today") {
      const tomEl = document.createElement("span");
      tomEl.className = "tomorrow-pill";
      tomEl.textContent = "Sutra";
      pills.appendChild(tomEl);
    }

    topRow.append(times, pills);

    // Строка номера (для BG:VOZ) и полной линии маршрута
    const metaRow = document.createElement("div");
    metaRow.className = "train-meta";

    if (!isRichMode) {
      const numEl = document.createElement("span");
      numEl.className = "train-num";
      numEl.textContent = `Voz br. ${train.trainNum}`;
      metaRow.appendChild(numEl);
    }

    const lineEl = document.createElement("span");
    lineEl.className = "train-line";
    lineEl.textContent = cyrToLat(train.line);
    metaRow.appendChild(lineEl);

    // Плашки статусов
    const statusList = document.createElement("div");
    statusList.className = "status-list";

    if (hasClosedEndpoint) {
      const closedBadge = document.createElement("div");
      closedBadge.className = "status-badge station-closed";
      const closedLabel = document.createElement("span");
      closedLabel.textContent = "🚫 STANICA ZATVORENA";
      closedBadge.appendChild(closedLabel);
      statusList.appendChild(closedBadge);
    }

    for (const st of statuses) {
      const badge = document.createElement("div");
      badge.className = `status-badge ${st.css}`;

      const labelSpan = document.createElement("span");
      labelSpan.textContent = st.label;
      badge.appendChild(labelSpan);

      if (st.detail) {
        const detailSpan = document.createElement("span");
        detailSpan.className = "status-detail";
        detailSpan.textContent = st.detail;
        badge.appendChild(detailSpan);
      }
      statusList.appendChild(badge);
    }

    card.append(topRow, metaRow, statusList);

    // Заметки поезда (автобусный подвоз, Rudnica, и т.д. — без дублирования брони Soko)
    if (isRichMode && train.notes.length > 0) {
      const filteredNotes = train.notes.filter((note) => {
        if (train.reservation === "mandatory" && /rezervacija mesta je obavezna/i.test(note)) {
          return false;
        }
        return true;
      });
      if (filteredNotes.length > 0) {
        const notesBox = document.createElement("div");
        notesBox.className = "train-notes-box";
        for (const note of filteredNotes) {
          const p = document.createElement("div");
          p.textContent = `ℹ️ ${cyrToLat(note)}`;
          notesBox.appendChild(p);
        }
        card.appendChild(notesBox);
      }
    }

    // Спойлер всех остановок маршрута
    if (isRichMode) {
      card.appendChild(buildStopsSpoiler(train));
    }

    return card;
  }

  function renderTrains() {
    const nowInfo = getBelgradeNow();
    updateClock();
    renderDateBar();

    const route = getModeRoute();
    const schedule = getActiveSchedule();
    const isRichMode = state.mode !== "bg";

    if (state.mode === "sr" && !state.loaded.sr) {
      els.stationClosureBanner.hidden = true;
      els.stationClosureBanner.innerHTML = "";
      els.routeHeading.textContent = "Srbija — učitavanje";
      els.resultsCount.textContent = "";
      els.trainsList.innerHTML = '<div class="empty-card">Učitavanje reda vožnje za Srbiju…</div>';
      return;
    }

    if (!route.from || !route.to) {
      els.stationClosureBanner.hidden = true;
      els.stationClosureBanner.innerHTML = "";
      els.routeHeading.textContent = "Naredni polasci";
      els.resultsCount.textContent = "";
      els.trainsList.innerHTML =
        '<div class="empty-card">Izaberite stanicu polaska i dolaska.</div>';
      return;
    }

    const targetDate = getEffectiveDate(nowInfo);
    const isTodayMode = state.dateMode === "today";

    renderStationClosureBanner(route, targetDate);
    els.routeHeading.textContent = `${getStationLat(route.from)} → ${getStationLat(route.to)}`;
    const { trains, hiddenEarlierCount } = findTrainsForRoute(
      schedule,
      route.from,
      route.to,
      nowInfo,
      targetDate,
      isTodayMode,
      state.mode
    );

    els.trainsList.innerHTML = "";

    if (trains.length === 0) {
      els.resultsCount.textContent = "0 polazaka";
      const empty = document.createElement("div");
      empty.className = "empty-card";
      if (isTodayMode && hiddenEarlierCount > 0) {
        empty.textContent = "Za danas više nema polazaka na ovoj relaciji.";
        els.trainsList.appendChild(empty);

        const tomBtn = document.createElement("button");
        tomBtn.type = "button";
        tomBtn.className = "show-all-btn";
        tomBtn.textContent = "Pogledaj polaske za sutra →";
        tomBtn.addEventListener("click", () => {
          state.dateMode = "tomorrow";
          state.showAllTodaySr = false;
          refreshStationLabels();
          renderTrains();
        });
        els.trainsList.appendChild(tomBtn);

        const allBtn = document.createElement("button");
        allBtn.type = "button";
        allBtn.className = "show-all-btn";
        allBtn.textContent = `Prikaži prethodne polaske danas (${hiddenEarlierCount})`;
        allBtn.addEventListener("click", () => {
          state.showAllTodaySr = true;
          renderTrains();
        });
        els.trainsList.appendChild(allBtn);
      } else {
        empty.textContent = `Nema direktnih polazaka za ${formatIsoDisplay(targetDate)}.`;
        els.trainsList.appendChild(empty);
      }
      return;
    }

    els.resultsCount.textContent = `Prikazano: ${trains.length}`;

    if (isRichMode && isTodayMode && hiddenEarlierCount > 0) {
      const earlierBtn = document.createElement("button");
      earlierBtn.type = "button";
      earlierBtn.className = "show-all-btn";
      earlierBtn.textContent = `Prikaži i prethodne polaske danas (+${hiddenEarlierCount})`;
      earlierBtn.addEventListener("click", () => {
        state.showAllTodaySr = true;
        renderTrains();
      });
      els.trainsList.appendChild(earlierBtn);
    }

    for (const train of trains) {
      els.trainsList.appendChild(renderTrainCard(train, isRichMode, route));
    }
  }

  function showBanner(message) {
    if (!message) {
      els.statusBanner.hidden = true;
      els.statusBanner.textContent = "";
      return;
    }
    els.statusBanner.hidden = false;
    els.statusBanner.textContent = message;
  }

  // === ЗАГРУЗКА ДАННЫХ (LAZY LOADING) ===
  function applyHolidaysPayload(payload) {
    if (!payload || typeof payload !== "object") return;
    if (Array.isArray(payload.holidays) && payload.holidays.length > 0) {
      state.holidays = new Set(payload.holidays);
    }
    if (Array.isArray(payload.holiday_eves) && payload.holiday_eves.length > 0) {
      state.holidayEves = new Set(payload.holiday_eves);
    }
  }

  /**
   * Тихая фоновая проверка international.json: пока {}, вкладка скрыта.
   */
  async function checkInternationalAvailability() {
    try {
      const intlData = await fetchJsonWithFallback(DATA_PATHS.international);
      state.schedules.intl = intlData || {};
      state.loaded.intl = true;
      if (Object.keys(state.schedules.intl).length > 0) {
        rebuildStationIndex();
        renderModeTabs();
      }
    } catch (_err) {
      // Тихо игнорируем, вкладка остаётся скрытой
    }
  }

  /**
   * Ленивая загрузка serbia.json и stations.json один раз при первом переходе на вкладку Srbija.
   */
  async function ensureSerbiaLoaded(forceReload = false) {
    if (state.loaded.sr && !forceReload) {
      return;
    }
    if (state.loadingSrPromise && !forceReload) {
      return state.loadingSrPromise;
    }

    state.loadingSrPromise = (async () => {
      const [serbiaData, stationsData] = await Promise.all([
        fetchJsonWithFallback(DATA_PATHS.serbia),
        fetchJsonWithFallback(DATA_PATHS.stations),
      ]);
      state.schedules.sr = serbiaData || {};
      state.stations = stationsData || {};
      state.loaded.sr = true;
      rebuildStationIndex();
    })();

    try {
      await state.loadingSrPromise;
    } finally {
      state.loadingSrPromise = null;
    }
  }

  async function initSerbiaSelection(savedRoute) {
    const schedule = state.schedules.sr;
    const savedFrom = savedRoute && savedRoute.srFrom ? savedRoute.srFrom : "";
    const savedTo = savedRoute && savedRoute.srTo ? savedRoute.srTo : "";
    const available = new Set(state.stationIndex.map((s) => s.cyr));

    if (!state.sr.from) {
      if (savedFrom && available.has(savedFrom)) {
        state.sr.from = savedFrom;
      } else if (available.has("Београд Центар")) {
        state.sr.from = "Београд Центар";
      } else {
        state.sr.from = state.stationIndex[0] ? state.stationIndex[0].cyr : "";
      }
    }

    const reachable = getReachableDestinations(schedule, state.sr.from);
    if (!state.sr.to || !reachable.has(state.sr.to)) {
      if (savedTo && reachable.has(savedTo)) {
        state.sr.to = savedTo;
      } else if (reachable.has("ТПС Нови Сад")) {
        state.sr.to = "ТПС Нови Сад";
      } else if (reachable.has("Петроварадин")) {
        state.sr.to = "Петроварадин";
      } else if (reachable.has("Београд Центар")) {
        state.sr.to = "Београд Центар";
      } else {
        state.sr.to = Array.from(reachable)[0] || "";
      }
    }

    syncSrInputs();
    renderRecentRoutes();
  }

  /**
   * Первичная загрузка: только BG:VOZ + holidays + 4 статуса (мгновенный старт).
   * При ручном «Osveži podatke» также обновляет уже загруженные вкладки.
   */
  async function loadData(isInitial = false) {
    els.refreshBtn.disabled = true;
    els.refreshBtn.classList.add("loading");
    els.refreshLabel.textContent = "Osvežavanje…";

    try {
      const [bgVoz, holidays, cancellations, delays, replacements, changes, stationClosures] =
        await Promise.all([
          fetchJsonWithFallback(DATA_PATHS.bg_voz),
          fetchJsonWithFallback(DATA_PATHS.holidays).catch(() => null),
          fetchJsonWithFallback(DATA_PATHS.cancellations).catch(() => ({})),
          fetchJsonWithFallback(DATA_PATHS.delays).catch(() => ({})),
          fetchJsonWithFallback(DATA_PATHS.replacements).catch(() => ({})),
          fetchJsonWithFallback(DATA_PATHS.changes).catch(() => ({})),
          fetchJsonWithFallback(DATA_PATHS.station_closures).catch(() => ({})),
        ]);

      state.schedules.bg = bgVoz;
      state.loaded.bg = true;
      applyHolidaysPayload(holidays);
      state.statuses.cancellations = cancellations;
      state.statuses.delays = delays;
      state.statuses.replacements = replacements;
      state.statuses.changes = changes;
      state.statuses.station_closures = stationClosures;

      if (!isInitial && state.loaded.sr) {
        await ensureSerbiaLoaded(true);
      }

      showBanner("");

      if (isInitial) {
        state.recentSrRoutes = loadRecentSrRoutes();
        const saved = loadRouteFromStorage();
        populateBgFromSelect(saved ? saved.from : "");
        populateBgToSelect(saved ? saved.to : "");

        if (saved && saved.mode === "sr") {
          state.mode = "sr";
          renderModeTabs();
          renderTrains();
          try {
            await ensureSerbiaLoaded(false);
            await initSerbiaSelection(saved);
          } catch (srErr) {
            console.error("Greška pri učitavanju reda vožnje za Srbiju:", srErr);
            showBanner("Nije moguće učitati red vožnje za Srbiju. Pokušajte ponovo.");
          }
        } else {
          state.mode = "bg";
          renderModeTabs();
        }
        saveRouteToStorage();

        // Тихая фоновая проверка international.json без блокировки старта
        checkInternationalAvailability();
      } else {
        renderModeTabs();
        refreshStationLabels();
      }

      renderTrains();
      const nowInfo = getBelgradeNow();
      els.lastUpdated.textContent = `Osveženo: ${nowInfo.displayTimeSec} (Beograd)`;
    } catch (err) {
      console.error("Greška pri učitavanju podataka:", err);
      showBanner("Nije moguće učitati sve podatke. Proverite internet vezu i pokušajte ponovo.");
      if (isInitial && Object.keys(state.schedules.bg).length === 0) {
        els.trainsList.innerHTML =
          '<div class="empty-card">Greška pri učitavanju reda vožnje. Kliknite „Osveži podatke“.</div>';
      }
    } finally {
      els.refreshBtn.disabled = false;
      els.refreshBtn.classList.remove("loading");
      els.refreshLabel.textContent = "Osveži podatke";
    }
  }

  // === ОБРАБОТЧИКИ СОБЫТИЙ ===
  async function switchMode(nextMode) {
    if (nextMode === state.mode) return;
    state.mode = nextMode;
    state.showAllTodaySr = false;
    closeDropdown("from");
    closeDropdown("to");
    renderModeTabs();
    saveRouteToStorage();

    if (nextMode === "sr") {
      if (!state.loaded.sr) {
        renderTrains(); // Показывает индикатор загрузки
        try {
          await ensureSerbiaLoaded(false);
          const saved = loadRouteFromStorage();
          await initSerbiaSelection(saved);
          showBanner("");
        } catch (err) {
          console.error("Greška pri učitavanju Srbije:", err);
          showBanner("Nije moguće učitati red vožnje za Srbiju. Pokušajte ponovo.");
          els.trainsList.innerHTML =
            '<div class="empty-card">Greška pri učitavanju reda vožnje za Srbiju.</div>';
          return;
        }
      } else {
        syncSrInputs();
        renderRecentRoutes();
      }
    } else if (nextMode === "intl") {
      syncSrInputs();
      renderRecentRoutes();
    }

    renderTrains();
  }

  function bindEvents() {
    // Переключатель вкладок (BG:VOZ | Srbija | Međunarodni)
    els.modeTabs.addEventListener("click", (event) => {
      const btn = event.target.closest(".mode-tab");
      if (!btn || !btn.dataset.mode) return;
      switchMode(btn.dataset.mode);
    });

    // BG:VOZ select-ы
    els.fromSelect.addEventListener("change", () => {
      state.bg.from = els.fromSelect.value;
      populateBgToSelect(state.bg.to);
      saveRouteToStorage();
      renderTrains();
    });

    els.toSelect.addEventListener("change", () => {
      state.bg.to = els.toSelect.value;
      saveRouteToStorage();
      renderTrains();
    });

    els.swapBtn.addEventListener("click", () => {
      if (!state.bg.from || !state.bg.to) return;
      const oldFrom = state.bg.from;
      const oldTo = state.bg.to;
      populateBgFromSelect(oldTo);
      populateBgToSelect(oldFrom);
      saveRouteToStorage();
      renderTrains();
    });

    // Srbija автодополнение Polazak
    els.srFromInput.addEventListener("focus", () => {
      els.srFromInput.select();
      openDropdown("from", "");
    });

    els.srFromInput.addEventListener("input", () => {
      els.srFromClear.hidden = !els.srFromInput.value;
      openDropdown("from", els.srFromInput.value);
    });

    els.srFromInput.addEventListener("keydown", (e) => {
      handleAutocompleteKeydown("from", e);
    });

    els.srFromInput.addEventListener("blur", () => {
      setTimeout(() => {
        closeDropdown("from");
        const route = getModeRoute();
        els.srFromInput.value = route.from ? getStationLat(route.from) : "";
        els.srFromClear.hidden = !els.srFromInput.value;
      }, 120);
    });

    els.srFromClear.addEventListener("click", () => {
      const route = getModeRoute();
      route.from = "";
      route.to = "";
      syncSrInputs();
      saveRouteToStorage();
      renderTrains();
      els.srFromInput.focus();
      openDropdown("from", "");
    });

    // Srbija автодополнение Dolazak
    els.srToInput.addEventListener("focus", () => {
      els.srToInput.select();
      openDropdown("to", "");
    });

    els.srToInput.addEventListener("input", () => {
      els.srToClear.hidden = !els.srToInput.value;
      openDropdown("to", els.srToInput.value);
    });

    els.srToInput.addEventListener("keydown", (e) => {
      handleAutocompleteKeydown("to", e);
    });

    els.srToInput.addEventListener("blur", () => {
      setTimeout(() => {
        closeDropdown("to");
        const route = getModeRoute();
        els.srToInput.value = route.to ? getStationLat(route.to) : "";
        els.srToClear.hidden = !els.srToInput.value;
      }, 120);
    });

    els.srToClear.addEventListener("click", () => {
      const route = getModeRoute();
      route.to = "";
      syncSrInputs();
      saveRouteToStorage();
      renderTrains();
      els.srToInput.focus();
      openDropdown("to", "");
    });

    // Кнопка Obrni smer для Srbija
    els.srSwapBtn.addEventListener("click", () => {
      const route = getModeRoute();
      if (!route.from || !route.to) return;
      const oldFrom = route.from;
      const oldTo = route.to;
      route.from = oldTo;
      route.to = oldFrom;
      state.showAllTodaySr = false;
      syncSrInputs();
      saveRouteToStorage();
      recordRecentSrRoute(route.from, route.to);
      renderTrains();
    });

    // Закрытие списков автодополнения при клике вне них
    document.addEventListener("click", (event) => {
      if (!els.srFromBox.contains(event.target)) closeDropdown("from");
      if (!els.srToBox.contains(event.target)) closeDropdown("to");
    });

    // Переключатель даты (Danas | Sutra | Datum)
    els.dateBar.addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-date-mode]");
      if (!btn) return;
      state.dateMode = btn.dataset.dateMode;
      state.showAllTodaySr = false;
      refreshStationLabels();
      renderTrains();
    });

    els.datePicker.addEventListener("change", () => {
      if (!els.datePicker.value) return;
      state.selectedDate = els.datePicker.value;
      const nowInfo = getBelgradeNow();
      if (state.selectedDate === nowInfo.dateStr) {
        state.dateMode = "today";
      } else if (state.selectedDate === shiftIsoDate(nowInfo.dateStr, 1)) {
        state.dateMode = "tomorrow";
      } else {
        state.dateMode = "custom";
      }
      state.showAllTodaySr = false;
      refreshStationLabels();
      renderTrains();
    });

    // Кнопка ручного обновления
    els.refreshBtn.addEventListener("click", () => {
      loadData(false);
    });
  }

  function init() {
    initTheme();
    updateClock();
    renderDateBar();
    bindEvents();
    loadData(true);

    // Обновляем часы каждую минуту
    setInterval(() => {
      updateClock();
      if (state.dateMode === "today") {
        renderTrains();
      }
    }, 60 * 1000);
  }

  init();
})();
