// node --test test_logic.js
const test = require("node:test");
const assert = require("node:assert");
const L = require("./static/logic.js");

test("даты: арифметика без сдвигов, переход года, високосный год", () => {
  assert.equal(L.addDays("2026-12-31", 1), "2027-01-01");
  assert.equal(L.addDays("2028-02-28", 1), "2028-02-29");
  assert.equal(L.addDays("2027-03-28", 1), "2027-03-29"); // переход на летнее время в Европе
  assert.equal(L.diffDays("2027-01-01", "2026-12-31"), 1);
  assert.equal(L.weekday("2026-12-07"), 0); // понедельник
  assert.equal(L.weekday("2026-12-06"), 6); // воскресенье
  assert.equal(L.daysInMonth(2028, 2), 29);
  assert.equal(L.addMonths("2026-12-15", 1), "2027-01-01");
  assert.equal(L.addMonths("2027-01-31", -1), "2026-12-01");
});

test("сетка месяца с понедельника, только нужные недели", () => {
  const g = L.monthGrid("2026-12-10");
  assert.equal(g[0], "2026-11-30");
  assert.equal(g.length, 35);
  assert.equal(g[g.length - 1], "2027-01-03");
  assert.equal(L.monthGrid("2027-02-01").length, 28); // февраль 2027 с понедельника — ровно 4 недели
  assert.equal(L.monthGrid("2026-08-01").length, 42); // август 2026 — 6 недель
  assert.deepEqual(L.weekOf("2026-12-02").slice(0, 2), ["2026-11-30", "2026-12-01"]);
  assert.equal(L.monthTitle("2026-12-02"), "Декабрь 2026");
});

test("сегодня и полночь в часовом поясе", () => {
  const now = new Date(Date.UTC(2026, 11, 2, 23, 30)); // 23:30 UTC
  assert.equal(L.todayIn("UTC", now), "2026-12-02");
  assert.equal(L.todayIn("Europe/Berlin", now), "2026-12-03");
  assert.equal(L.todayIn("America/New_York", now), "2026-12-02");
  assert.equal(L.dayStartMs("Europe/Berlin", now), Date.UTC(2026, 11, 2, 23, 0));
  assert.equal(L.dayStartMs("UTC", now), Date.UTC(2026, 11, 2));
});

test("подписи дней", () => {
  assert.equal(L.dayLabel("2026-12-02", "2026-12-02"), "Сегодня");
  assert.equal(L.dayLabel("2026-12-01", "2026-12-02"), "Вчера");
  assert.equal(L.dayLabel("2026-11-30", "2026-12-02"), "30 ноября");
  assert.equal(L.dayLabel("2025-01-05", "2026-12-02"), "5 января 2025");
  assert.equal(L.plural(1, "задача", "задачи", "задач"), "задача");
  assert.equal(L.plural(3, "задача", "задачи", "задач"), "задачи");
  assert.equal(L.plural(11, "задача", "задачи", "задач"), "задач");
  assert.equal(L.plural(22, "задача", "задачи", "задач"), "задачи");
});

test("описание правила по-русски", () => {
  const d = (r, s = "2026-12-10") => L.describeRule(r, s);
  assert.equal(d(null), "Не повторять");
  assert.equal(d({ freq: "day", interval: 1 }), "Каждый день");
  assert.equal(d({ freq: "day", interval: 2 }), "Каждые 2 дня");
  assert.equal(d({ freq: "day", interval: 5 }), "Каждые 5 дней");
  assert.equal(d({ freq: "week", interval: 1, days: [0, 1, 2, 3, 4] }), "Каждый рабочий день");
  assert.equal(d({ freq: "week", interval: 1, days: [0, 2, 4] }), "Каждую неделю по понедельникам, средам и пятницам");
  assert.equal(d({ freq: "week", interval: 3, days: [5] }), "Каждые 3 недели по субботам");
  assert.equal(d({ freq: "month", interval: 1, monthly: "day" }), "10-го числа каждого месяца");
  assert.equal(d({ freq: "month", interval: 2, monthly: "day" }), "Каждые 2 месяца, 10-го числа");
  assert.equal(d({ freq: "month", interval: 1, monthly: "nth", nth: 1, wd: 0 }), "В первый понедельник каждого месяца");
  assert.equal(d({ freq: "month", interval: 1, monthly: "nth", nth: -1, wd: 4 }), "В последнюю пятницу каждого месяца");
  assert.equal(d({ freq: "month", interval: 1, monthly: "nth", nth: 2, wd: 6 }), "Во второе воскресенье каждого месяца");
  assert.equal(d({ freq: "month", interval: 1, monthly: "last" }), "В последний день каждого месяца");
  assert.equal(d({ freq: "year", interval: 1 }, "2026-09-15"), "Каждый год 15 сентября");
  assert.equal(d({ freq: "day", interval: 1, until: "2026-12-31" }), "Каждый день, до 31 декабря 2026");
  assert.equal(d({ freq: "day", interval: 1, count: 3 }), "Каждый день, 3 раза");
});

test("пресеты туда и обратно", () => {
  const s = "2026-12-02"; // среда
  for (const [p] of L.PRESETS.slice(0, -1)) assert.equal(L.presetOf(L.presetRule(p, s), s), p);
  assert.deepEqual(L.presetRule("week", s).days, [2]);
  assert.equal(L.presetOf({ freq: "week", interval: 1, days: [0, 2] }, s), "custom");
  assert.equal(L.presetOf({ freq: "day", interval: 1, count: 5 }, s), "custom");
  assert.equal(L.presetOf({ freq: "month", interval: 1, monthly: "last" }, s), "custom");
});

test("позиция между соседями", () => {
  assert.equal(L.positionBetween(10, 20), 15);
  assert.ok(L.positionBetween(null, 20) < 20);
  assert.ok(L.positionBetween(10, null) > 10);
});
