(() => {
  "use strict";

  // Базовые пути к JSON-данным (относительно docs/ и fallback на raw.githubusercontent.com)
  const RAW_BASE = "https://raw.githubusercontent.com/srbvozinfo/srbvoz_bot/main/data";
  const LOCAL_BASE = "../data";

  const DATA_PATHS = {
    bg_voz: "schedule/bg_voz.json",
    soko_regio: "schedule/soko_regio.json",
    cancellations: "status/cancellations.json",
    delays: "status/delays.json",
    replacements: "status/replacements.json",
    changes: "status/changes.json",
  };

  // Приоритетный порядок станций БГ:ВОЗ по ходу веток (главная ветка, затем Лазаревац)
  const PREFERRED_BG_VOZ_ORDER = [
    "Батајница",
    "Камендин",
    "Земунско поље",
    "Алтина",
    "Земун",
    "Тошин бунар",
    "Нови Београд",
    "Београд Центар",
    "Карађорђев парк",
    "Вуков споменик",
    "Панчевачки мост",
    "Крњача мост",
    "Крњача укрсница",
    "Себеш",
    "Овча",
    "Раковица",
    "Кнежевац",
    "Кијево",
    "Ресник",
    "Бела река",
    "Барајево укрсница",
    "Барајево Центар",
    "Велики Борак",
    "Лесковац Колубарски",
    "Степојевац",
    "Вреоци",
    "Лазаревац",
  ];

  // Фиксированные государственные праздники Сербии (MM-DD)
  const SERBIAN_FIXED_HOLIDAYS = new Set([
    "01-01",
    "01-02",
    "01-07",
    "02-15",
    "02-16",
    "05-01",
    "05-02",
    "11-11",
  ]);

  // Переходящие и перенесённые праздники Сербии (YYYY-MM-DD)
  const SERBIAN_EXTRA_HOLIDAYS = new Set([
    "2026-02-17",
    "2026-04-10",
    "2026-04-12",
    "2026-04-13",
    "2027-04-30",
    "2027-05-02",
    "2027-05-03",
  ]);

  // Порядок отображения статусов
  const STATUS_DEFS = [
    { key: "cancellations", css: "cancel", label: "❌ OTKAZANO" },
    { key: "replacements", css: "bus", label: "🚌 ZAMENA AUTOBUSOM" },
    { key: "delays", css: "delay", label: "⏳ KAŠNJENJE" },
    { key: "changes", css: "change", label: "⚠️ IZMENA" },
  ];

  const STORAGE_ROUTE_KEY = "srbvoz_red_voznje_route_v1";
  const STORAGE_THEME_KEY = "srbvoz_red_voznje_theme_v1";
  const MAX_TRAINS = 6;

  // Таблица точной транслитерации сербской кириллицы в сербскую латиницу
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
    mode: "bg",
    from: "",
    to: "",
    schedules: {
      bg: {},
      sr: {},
    },
    statuses: {
      cancellations: {},
      delays: {},
      replacements: {},
      changes: {},
    },
  };

  // Ссылки на DOM-элементы
  const els = {
    themeToggle: document.getElementById("themeToggle"),
    themeIcon: document.getElementById("themeIcon"),
    clockText: document.getElementById("clockText"),
    dayTypeBadge: document.getElementById("dayTypeBadge"),
    modeTabs: document.getElementById("modeTabs"),
    fromSelect: document.getElementById("fromSelect"),
    toSelect: document.getElementById("toSelect"),
    swapBtn: document.getElementById("swapBtn"),
    routeHeading: document.getElementById("routeHeading"),
    resultsCount: document.getElementById("resultsCount"),
    statusBanner: document.getElementById("statusBanner"),
    trainsList: document.getElementById("trainsList"),
    refreshBtn: document.getElementById("refreshBtn"),
    refreshLabel: document.getElementById("refreshLabel"),
    lastUpdated: document.getElementById("lastUpdated"),
  };

  /**
   * Точная транслитерация сербской кириллицы в сербскую латиницу.
   * Для слов целиком в верхнем регистре диграфы Љ/Њ/Џ переводятся в LJ/NJ/DŽ.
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
   * Форматирование текста причины из JSON статусов:
   * сербскую кириллицу переводим в латиницу, русский текст оставляем читаемым.
   */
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
   * Загрузка JSON с параметром ?t= для обхода кэша браузера Viber и автоматическим fallback.
   */
  async function fetchJsonWithFallback(relPath) {
    const bust = `t=${Date.now()}`;
    const isGitHubPages = window.location.hostname.endsWith(".github.io");

    // На GitHub Pages первым пробуем raw.githubusercontent.com (мгновенные обновления и нет 404 для ../data)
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
   * Возвращает текущую дату и время в часовом поясе Europe/Belgrade через Intl.DateTimeFormat.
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

    const year = Number(map.year);
    const month = Number(map.month);
    const day = Number(map.day);
    const hour = Number(map.hour);
    const minute = Number(map.minute);
    const second = Number(map.second);

    const dateStr = `${map.year}-${map.month}-${map.day}`;
    const displayDate = `${map.day}.${map.month}.${map.year}`;
    const displayTime = `${map.hour}:${map.minute}`;
    const displayTimeSec = `${map.hour}:${map.minute}:${map.second}`;
    const minutesOfDay = hour * 60 + minute;

    return {
      year,
      month,
      day,
      hour,
      minute,
      second,
      dateStr,
      displayDate,
      displayTime,
      displayTimeSec,
      minutesOfDay,
    };
  }

  /**
   * Сдвигает календарную дату YYYY-MM-DD на deltaDays дней без искажений часовых поясов.
   */
  function shiftIsoDate(isoDate, deltaDays) {
    const [y, m, d] = isoDate.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
    const yy = dt.getUTCFullYear();
    const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
    const dd = String(dt.getUTCDate()).padStart(2, "0");
    return `${yy}-${mm}-${dd}`;
  }

  /**
   * День недели для YYYY-MM-DD: 0 = Вс, 1 = Пн, ..., 6 = Сб.
   */
  function getWeekday(isoDate) {
    const [y, m, d] = isoDate.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
  }

  function isSerbianHoliday(isoDate) {
    const mmdd = isoDate.slice(5);
    return SERBIAN_FIXED_HOLIDAYS.has(mmdd) || SERBIAN_EXTRA_HOLIDAYS.has(isoDate);
  }

  function getDayTypeLabel(isoDate) {
    if (isSerbianHoliday(isoDate)) return "Državni praznik";
    const wd = getWeekday(isoDate);
    if (wd === 0 || wd === 6) return "Vikend";
    return "Radni dan";
  }

  function trainRunsOnDate(daysRule, isoDate) {
    const rule = String(daysRule || "daily").trim().toLowerCase();
    if (rule === "daily") return true;
    const wd = getWeekday(isoDate);
    const isWeekend = wd === 0 || wd === 6;
    const isHoliday = isSerbianHoliday(isoDate);
    if (rule === "workdays") return !isWeekend && !isHoliday;
    if (rule === "weekends") return isWeekend || isHoliday;
    return true;
  }

  function timeToMinutes(hhmm) {
    const [h, m] = String(hhmm).split(":").map(Number);
    return h * 60 + m;
  }

  function getActiveSchedule() {
    return state.schedules[state.mode] || {};
  }

  function getOrderedStations(schedule, mode) {
    const present = new Set();
    for (const train of Object.values(schedule)) {
      const stops = Array.isArray(train.stops) ? train.stops : [];
      for (const stop of stops) {
        if (stop && stop.station) {
          present.add(stop.station);
        }
      }
    }

    if (mode === "bg") {
      const ordered = PREFERRED_BG_VOZ_ORDER.filter((st) => present.has(st));
      const extras = Array.from(present)
        .filter((st) => !ordered.includes(st))
        .sort((a, b) => cyrToLat(a).localeCompare(cyrToLat(b), "sr"));
      return ordered.concat(extras);
    }

    return Array.from(present).sort((a, b) => cyrToLat(a).localeCompare(cyrToLat(b), "sr"));
  }

  /**
   * Станции, до которых можно доехать без пересадки (индекс посадки строго меньше индекса высадки).
   */
  function getReachableDestinations(schedule, fromStation) {
    const reachable = new Set();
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
   * Поиск 6 ближайших прямых рейсов (с окном -5 минут и добором утренних рейсов на завтра).
   */
  function findUpcomingTrains(schedule, fromStation, toStation, nowInfo, limit = MAX_TRAINS) {
    const candidates = [];

    for (const [trainNum, info] of Object.entries(schedule)) {
      const stops = Array.isArray(info.stops) ? info.stops : [];
      let fromStop = null;
      let toStop = null;

      for (const stop of stops) {
        if (!stop) continue;
        if (!fromStop) {
          if (stop.station === fromStation) {
            fromStop = stop;
          }
        } else if (stop.station === toStation) {
          toStop = stop;
          break;
        }
      }

      if (fromStop && toStop) {
        const depMin = timeToMinutes(fromStop.time);
        const arrMin = timeToMinutes(toStop.time);
        let duration = arrMin - depMin;
        if (duration < 0) duration += 24 * 60;

        candidates.push({
          trainNum: String(trainNum),
          line: info.line || `${fromStation} — ${toStation}`,
          days: info.days || "daily",
          depTime: fromStop.time,
          arrTime: toStop.time,
          depMin,
          duration,
        });
      }
    }

    if (candidates.length === 0) return [];

    const todayStr = nowInfo.dateStr;
    const tomorrowStr = shiftIsoDate(todayStr, 1);
    const minToday = Math.max(0, nowInfo.minutesOfDay - 5);

    const compareTrains = (a, b) =>
      a.depMin - b.depMin || a.duration - b.duration || a.trainNum.localeCompare(b.trainNum);

    const todayTrains = candidates
      .filter((c) => trainRunsOnDate(c.days, todayStr) && c.depMin >= minToday)
      .sort(compareTrains)
      .map((c) => ({ ...c, serviceDate: todayStr, isTomorrow: false }));

    const result = todayTrains.slice(0, limit);

    if (result.length < limit) {
      const tomorrowTrains = candidates
        .filter((c) => trainRunsOnDate(c.days, tomorrowStr))
        .sort(compareTrains)
        .map((c) => ({ ...c, serviceDate: tomorrowStr, isTomorrow: true }));
      result.push(...tomorrowTrains.slice(0, limit - result.length));
    }

    return result;
  }

  /**
   * Проверка 4 файлов статусов по дате рейса (и дополнительно за вчера для ночного окна 00:00–03:30).
   */
  function getTrainStatuses(trainNum, serviceDate, depMin) {
    const datesToCheck = [serviceDate];
    if (depMin <= 3 * 60 + 30) {
      datesToCheck.push(shiftIsoDate(serviceDate, -1));
    }

    const matched = [];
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

  // Сохранение и загрузка выбранного маршрута в localStorage
  function saveRouteToStorage() {
    try {
      localStorage.setItem(
        STORAGE_ROUTE_KEY,
        JSON.stringify({ mode: state.mode, from: state.from, to: state.to })
      );
    } catch (_err) {
      // Игнорируем ограничения приватного режима браузера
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

  // Переключение и сохранение светлой/тёмной темы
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
        // Игнорируем ошибку записи
      }
      applyTheme(nextTheme);
    });
  }

  function updateClock() {
    const nowInfo = getBelgradeNow();
    els.clockText.textContent = `Beograd: ${nowInfo.displayTime} • ${nowInfo.displayDate}`;
    els.dayTypeBadge.textContent = getDayTypeLabel(nowInfo.dateStr);
  }

  function renderModeTabs() {
    const hasSoko = Object.keys(state.schedules.sr || {}).length > 0;
    els.modeTabs.hidden = !hasSoko;
    if (!hasSoko) {
      state.mode = "bg";
    }
    const tabs = els.modeTabs.querySelectorAll(".mode-tab");
    tabs.forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.mode === state.mode);
    });
  }

  function populateFromSelect(preferredFrom) {
    const schedule = getActiveSchedule();
    const stations = getOrderedStations(schedule, state.mode);
    els.fromSelect.innerHTML = "";

    for (const station of stations) {
      const opt = document.createElement("option");
      opt.value = station;
      opt.textContent = cyrToLat(station);
      els.fromSelect.appendChild(opt);
    }

    if (preferredFrom && stations.includes(preferredFrom)) {
      state.from = preferredFrom;
    } else if (stations.includes("Београд Центар")) {
      state.from = "Београд Центар";
    } else {
      state.from = stations[0] || "";
    }
    els.fromSelect.value = state.from;
  }

  function populateToSelect(preferredTo) {
    const schedule = getActiveSchedule();
    const allOrdered = getOrderedStations(schedule, state.mode);
    const reachable = getReachableDestinations(schedule, state.from);
    const destStations = allOrdered.filter((st) => reachable.has(st));

    els.toSelect.innerHTML = "";
    for (const station of destStations) {
      const opt = document.createElement("option");
      opt.value = station;
      opt.textContent = cyrToLat(station);
      els.toSelect.appendChild(opt);
    }

    if (preferredTo && destStations.includes(preferredTo)) {
      state.to = preferredTo;
    } else if (destStations.includes("Вуков споменик")) {
      state.to = "Вуков споменик";
    } else if (destStations.includes("Београд Центар")) {
      state.to = "Београд Центар";
    } else {
      state.to = destStations[0] || "";
    }
    els.toSelect.value = state.to;
  }

  function renderTrains() {
    const nowInfo = getBelgradeNow();
    updateClock();

    const schedule = getActiveSchedule();
    if (!state.from || !state.to) {
      els.routeHeading.textContent = "Naredni polasci";
      els.resultsCount.textContent = "";
      els.trainsList.innerHTML =
        '<div class="empty-card">Izaberite stanicu polaska i dolaska.</div>';
      return;
    }

    els.routeHeading.textContent = `${cyrToLat(state.from)} → ${cyrToLat(state.to)}`;
    const upcoming = findUpcomingTrains(schedule, state.from, state.to, nowInfo, MAX_TRAINS);

    els.trainsList.innerHTML = "";
    if (upcoming.length === 0) {
      els.resultsCount.textContent = "0 polazaka";
      const empty = document.createElement("div");
      empty.className = "empty-card";
      empty.textContent = "Nema direktnih polazaka za izabranu relaciju.";
      els.trainsList.appendChild(empty);
      return;
    }

    els.resultsCount.textContent = `Prikazano: ${upcoming.length}`;

    for (const train of upcoming) {
      const statuses = getTrainStatuses(train.trainNum, train.serviceDate, train.depMin);
      const primaryCss = statuses[0].css;

      const card = document.createElement("article");
      card.className = `train-card status-${primaryCss}`;

      // Верхняя строка: время отправления → время прибытия, длительность и бейдж Sutra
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

      const pills = document.createElement("div");
      pills.className = "train-pills";

      const durEl = document.createElement("span");
      durEl.className = "duration-pill";
      durEl.textContent = `${train.duration} min`;
      pills.appendChild(durEl);

      if (train.isTomorrow) {
        const tomEl = document.createElement("span");
        tomEl.className = "tomorrow-pill";
        tomEl.textContent = "Sutra";
        pills.appendChild(tomEl);
      }

      topRow.append(times, pills);

      // Средняя строка: номер поезда и линия
      const metaRow = document.createElement("div");
      metaRow.className = "train-meta";

      const numEl = document.createElement("span");
      numEl.className = "train-num";
      numEl.textContent = `Voz br. ${train.trainNum}`;

      const lineEl = document.createElement("span");
      lineEl.className = "train-line";
      lineEl.textContent = cyrToLat(train.line);

      metaRow.append(numEl, lineEl);

      // Нижняя строка: цветные плашки статусов
      const statusList = document.createElement("div");
      statusList.className = "status-list";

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
      els.trainsList.appendChild(card);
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

  /**
   * Загрузка расписаний и всех 4 файлов статусов.
   */
  async function loadAllData(isInitial = false) {
    els.refreshBtn.disabled = true;
    els.refreshBtn.classList.add("loading");
    els.refreshLabel.textContent = "Osvežavanje…";

    try {
      const [bgVoz, sokoRegio, cancellations, delays, replacements, changes] = await Promise.all([
        fetchJsonWithFallback(DATA_PATHS.bg_voz),
        fetchJsonWithFallback(DATA_PATHS.soko_regio).catch(() => ({})),
        fetchJsonWithFallback(DATA_PATHS.cancellations).catch(() => ({})),
        fetchJsonWithFallback(DATA_PATHS.delays).catch(() => ({})),
        fetchJsonWithFallback(DATA_PATHS.replacements).catch(() => ({})),
        fetchJsonWithFallback(DATA_PATHS.changes).catch(() => ({})),
      ]);

      state.schedules.bg = bgVoz;
      state.schedules.sr = sokoRegio;
      state.statuses.cancellations = cancellations;
      state.statuses.delays = delays;
      state.statuses.replacements = replacements;
      state.statuses.changes = changes;

      showBanner("");

      if (isInitial) {
        const saved = loadRouteFromStorage();
        const hasSoko = Object.keys(sokoRegio).length > 0;
        state.mode = saved && saved.mode === "sr" && hasSoko ? "sr" : "bg";
        renderModeTabs();
        populateFromSelect(saved ? saved.from : "");
        populateToSelect(saved ? saved.to : "");
        saveRouteToStorage();
      } else {
        renderModeTabs();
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

  function bindEvents() {
    els.fromSelect.addEventListener("change", () => {
      state.from = els.fromSelect.value;
      populateToSelect(state.to);
      saveRouteToStorage();
      renderTrains();
    });

    els.toSelect.addEventListener("change", () => {
      state.to = els.toSelect.value;
      saveRouteToStorage();
      renderTrains();
    });

    els.swapBtn.addEventListener("click", () => {
      if (!state.from || !state.to) return;
      const oldFrom = state.from;
      const oldTo = state.to;
      populateFromSelect(oldTo);
      populateToSelect(oldFrom);
      saveRouteToStorage();
      renderTrains();
    });

    els.modeTabs.addEventListener("click", (event) => {
      const btn = event.target.closest(".mode-tab");
      if (!btn || !btn.dataset.mode) return;
      if (btn.dataset.mode === state.mode) return;
      state.mode = btn.dataset.mode;
      renderModeTabs();
      populateFromSelect("");
      populateToSelect("");
      saveRouteToStorage();
      renderTrains();
    });

    els.refreshBtn.addEventListener("click", () => {
      loadAllData(false);
    });
  }

  function init() {
    initTheme();
    updateClock();
    bindEvents();
    loadAllData(true);

    // Каждые 30 секунд обновляем часы и пересчитываем ближайшие рейсы
    window.setInterval(() => {
      updateClock();
      if (Object.keys(getActiveSchedule()).length > 0) {
        renderTrains();
      }
    }, 30000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
