// Чистая логика: даты, сетка календаря, тексты правил повторения. Работает в браузере и в node (тесты).
// Даты задач — строки "YYYY-MM-DD" (календарные, без часового пояса). Арифметика — в UTC,
// чтобы переход на летнее время не сдвигал дни.

const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];
const MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
const WD = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]; // 0 = понедельник, как в recur.py
const WD_FULL = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"];
const WD_ACC = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"];
const WD_DAT_PL = ["понедельникам", "вторникам", "средам", "четвергам", "пятницам", "субботам", "воскресеньям"];
const WD_GENDER = ["m", "m", "f", "m", "f", "f", "n"];

const pad = n => String(n).padStart(2, "0");
const parts = s => s.split("-").map(Number);
const toUTC = s => { const [y, m, d] = parts(s); return Date.UTC(y, m - 1, d); };
const fromUTC = t => { const d = new Date(t); return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`; };
const addDays = (s, n) => fromUTC(toUTC(s) + n * 864e5);
const diffDays = (a, b) => Math.round((toUTC(a) - toUTC(b)) / 864e5); // a - b
const weekday = s => (new Date(toUTC(s)).getUTCDay() + 6) % 7; // 0 = пн
const daysInMonth = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate(); // m: 1..12
const monthStart = s => s.slice(0, 8) + "01";
function addMonths(s, n) {
  const [y, m] = parts(s), t = y * 12 + (m - 1) + n;
  return `${Math.floor(t / 12)}-${pad(t % 12 + 1)}-01`;
}

// Сегодня и полночь в часовом поясе tz ("" — системный).
function nowParts(tz, now = new Date()) {
  const f = new Intl.DateTimeFormat("en-CA", { timeZone: tz || undefined, year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
  const p = Object.fromEntries(f.formatToParts(now).map(x => [x.type, x.value]));
  return { date: `${p.year}-${p.month}-${p.day}`, ms: Date.UTC(+p.year, p.month - 1, +p.day, +p.hour, +p.minute, +p.second) };
}
const todayIn = (tz, now) => nowParts(tz, now).date;
function dayStartMs(tz, now = new Date()) { // epoch ms полуночи текущего дня в tz
  const p = nowParts(tz, now), offset = p.ms - Math.floor(now.getTime() / 1000) * 1000;
  return toUTC(p.date) - offset;
}

// Сетка месяца: с понедельника, только нужные недели (4–6).
function monthGrid(s) {
  const first = monthStart(s), [y, m] = parts(first);
  const start = addDays(first, -weekday(first));
  const last = `${y}-${pad(m)}-${pad(daysInMonth(y, m))}`;
  const weeks = Math.ceil((diffDays(last, start) + 1) / 7);
  return Array.from({ length: weeks * 7 }, (_, i) => addDays(start, i));
}
const weekOf = s => { const mon = addDays(s, -weekday(s)); return Array.from({ length: 7 }, (_, i) => addDays(mon, i)); };
const monthTitle = s => { const [y, m] = parts(s); return `${MONTHS[m - 1]} ${y}`; };

function dayLabel(s, today) { // «Сегодня», «Вчера», «30 ноября», «5 января 2025»
  const d = diffDays(s, today);
  if (d === 0) return "Сегодня";
  if (d === -1) return "Вчера";
  if (d === 1) return "Завтра";
  const [y, m, dd] = parts(s);
  return `${dd} ${MONTHS_GEN[m - 1]}` + (y !== parts(today)[0] ? ` ${y}` : "");
}
const shortDate = s => { const [, m, d] = parts(s); return `${d} ${MONTHS_GEN[m - 1].slice(0, 3)}`; };

function plural(n, one, few, many) {
  const a = Math.abs(n) % 100, b = a % 10;
  if (a > 10 && a < 20) return many;
  if (b === 1) return one;
  if (b >= 2 && b <= 4) return few;
  return many;
}

function joinRu(list) {
  return list.length < 2 ? list.join("") : list.slice(0, -1).join(", ") + " и " + list[list.length - 1];
}

// Человекочитаемое правило: «Каждую неделю по понедельникам, средам и пятницам».
function describeRule(r, start) {
  if (!r) return "Не повторять";
  const n = r.interval || 1, [, sm, sd] = parts(start);
  let t;
  if (r.freq === "day") t = n === 1 ? "Каждый день" : `Каждые ${n} ${plural(n, "день", "дня", "дней")}`;
  else if (r.freq === "week") {
    const days = r.days && r.days.length ? r.days : [weekday(start)];
    if (n === 1 && days.join() === "0,1,2,3,4") t = "Каждый рабочий день";
    else {
      const on = "по " + joinRu(days.map(d => WD_DAT_PL[d]));
      t = n === 1 ? `Каждую неделю ${on}` : `Каждые ${n} ${plural(n, "неделю", "недели", "недель")} ${on}`;
    }
  } else if (r.freq === "month") {
    let when;
    if (r.monthly === "last") when = "в последний день";
    else if (r.monthly === "nth") {
      const ord = { m: ["первый", "второй", "третий", "четвёртый", "последний"], f: ["первую", "вторую", "третью", "четвёртую", "последнюю"],
        n: ["первое", "второе", "третье", "четвёртое", "последнее"] }[WD_GENDER[r.wd]][r.nth === -1 ? 4 : r.nth - 1];
      when = `${ord.startsWith("втор") ? "во" : "в"} ${ord} ${WD_ACC[r.wd]}`;
    } else when = `${sd}-го числа`;
    t = n === 1 ? `${when[0].toUpperCase() + when.slice(1)} каждого месяца`
                : `Каждые ${n} ${plural(n, "месяц", "месяца", "месяцев")}, ${when}`;
  } else {
    const when = `${sd} ${MONTHS_GEN[sm - 1]}`;
    t = n === 1 ? `Каждый год ${when}` : `Каждые ${n} ${plural(n, "год", "года", "лет")}, ${when}`;
  }
  if (r.until) { const [y, m, d] = parts(r.until); t += `, до ${d} ${MONTHS_GEN[m - 1]} ${y}`; }
  if (r.count) t += `, ${r.count} ${plural(r.count, "раз", "раза", "раз")}`;
  return t;
}

// Пресеты из меню «Повторение».
const PRESETS = [
  ["none", "Не повторять"], ["day", "Каждый день"], ["day2", "Через день"], ["workdays", "Каждый рабочий день"],
  ["week", "Каждую неделю"], ["month", "Каждый месяц"], ["year", "Каждый год"], ["custom", "Настроить…"],
];
function presetRule(p, start) {
  switch (p) {
    case "none": return null;
    case "day": return { freq: "day", interval: 1 };
    case "day2": return { freq: "day", interval: 2 };
    case "workdays": return { freq: "week", interval: 1, days: [0, 1, 2, 3, 4] };
    case "week": return { freq: "week", interval: 1, days: [weekday(start)] };
    case "month": return { freq: "month", interval: 1, monthly: "day" };
    case "year": return { freq: "year", interval: 1 };
  }
  return null;
}
function presetOf(r, start) {
  if (!r) return "none";
  if (r.until || r.count) return "custom";
  for (const [p] of PRESETS.slice(1, -1)) {
    const x = presetRule(p, start);
    if (x.freq === r.freq && x.interval === (r.interval || 1) && (x.days || []).join() === (r.freq === "week" ? (r.days || []).join() : "")
        && (r.freq !== "month" || (r.monthly || "day") === "day")) return p;
  }
  return "custom";
}

// Позиция для вставки между соседями при ручной сортировке.
function positionBetween(before, after) {
  if (before == null && after == null) return Date.now();
  if (before == null) return after - 1024;
  if (after == null) return before + 1024;
  return (before + after) / 2;
}

const LOGIC = { MONTHS, MONTHS_GEN, WD, WD_FULL, pad, addDays, diffDays, weekday, daysInMonth, monthStart, addMonths,
  todayIn, dayStartMs, monthGrid, weekOf, monthTitle, dayLabel, shortDate, plural, describeRule, PRESETS, presetRule,
  presetOf, positionBetween };
if (typeof module !== "undefined") module.exports = LOGIC;
