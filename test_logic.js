// node --test test_logic.js
const test = require("node:test");
const assert = require("node:assert");
const L = require("./static/logic.js");

const WED = new Date(2026, 10, 25); // среда, 25 ноября 2026
const SUN = new Date(2026, 10, 29);

test("конец недели и месяца", () => {
  assert.equal(L.ymd(L.endOfWeek(WED)), "2026-11-29");
  assert.equal(L.ymd(L.endOfWeek(SUN)), "2026-12-06"); // в воскресенье «неделя» — следующая
  assert.equal(L.ymd(L.endOfMonth(WED)), "2026-11-30");
});

test("колонка из срока", () => {
  const c = t => L.columnOf(t, WED);
  assert.equal(c({}), "small");
  assert.equal(c({ due: "2026-11-20" }), "today"); // просрочено — в «Сегодня»
  assert.equal(c({ due: "2026-11-25" }), "today");
  assert.equal(c({ due: "2026-11-29" }), "week");
  assert.equal(c({ due: "2026-11-30" }), "month");
  assert.equal(c({ due: "2027-01-10" }), "month");
  assert.equal(c({ due: "2026-11-30", urgent: 1 }), "urgent");
  assert.equal(c({ urgent: 1, done_at: 1 }), "done");
});

test("перетаскивание кладёт задачу ровно в ту колонку — в любой день года", () => {
  for (let d = new Date(2026, 0, 1); d.getFullYear() === 2026; d.setDate(d.getDate() + 1)) {
    for (const col of ["urgent", "today", "week", "month", "small", "done"]) {
      const t = { due: "2026-11-01", urgent: 1, done_at: 5, ...L.patchFor(col, d) };
      assert.equal(L.columnOf(t, d), col, col + " " + L.ymd(d));
    }
  }
});

test("«в месяце» в конце месяца не проваливается в неделю", () => {
  assert.equal(L.patchFor("month", new Date(2026, 9, 30)).due, "2026-11-02"); // пт 30 окт
  assert.equal(L.columnOf({ due: "2026-11-30" }, SUN), "week");
});

test("неделя через неделю становится просрочкой в «Сегодня»", () => {
  const t = { ...L.patchFor("week", WED) };
  assert.equal(L.columnOf(t, new Date(2026, 10, 30)), "today");
});

test("разбор быстрого ввода", () => {
  assert.deepEqual(L.parseCapture("!позвонить в банк #комп"), { title: "позвонить в банк", urgent: 1, place: "pc" });
  assert.deepEqual(L.parseCapture("батарейки #Вне"), { title: "батарейки", urgent: 0, place: "out" });
  assert.deepEqual(L.parseCapture("тег #работа остаётся"), { title: "тег #работа остаётся", urgent: 0, place: "" });
});

test("тройка на сегодня: стабильна, меняется по дням и по «другие»", () => {
  const old = Array.from({ length: 20 }, (_, i) => ({ id: i + 1, created: 0 }));
  const ids = (list, day = WED, salt = 0) => L.dailyPicks(list, day, 3, salt).map(t => t.id).join();
  assert.equal(L.dailyPicks(old, WED).length, 3);
  assert.equal(ids(old), ids(old.slice().reverse())); // порядок входа не важен
  const fresh = { id: 99, created: WED.getTime() + 3600e3 };
  assert.equal(ids([...old, fresh]), ids(old)); // новая мелочь не сбивает тройку
  assert.notEqual(ids(old), ids(old, SUN));
  assert.notEqual(ids(old), ids(old, WED, 1));
  assert.equal(L.dailyPicks([fresh], WED).length, 1); // старых не хватает — берём новые
});

test("мелочь, сделанная как мелочь", () => {
  assert.equal(L.isSmallDone({ done_at: 1 }), true);
  assert.equal(L.isSmallDone({ done_at: 1, due: "2026-11-25" }), false);
  assert.equal(L.isSmallDone({ done_at: null }), false);
});

test("«Срочно» не больше 3", () => {
  const u = { urgent: 1 };
  assert.equal(L.urgentFull([u, u, { due: "2026-11-25" }], WED), false);
  assert.equal(L.urgentFull([u, u, u], WED), true);
  assert.equal(L.urgentFull([u, u, { urgent: 1, done_at: 1 }], WED), false); // сделанное не считается
});

test("«готово» снимает фокус", () => {
  assert.equal(L.patchFor("done", WED).started_at, null);
});

test("быстрое добавление: колонка, «!» и лимит срочного", () => {
  const q = (text, col, tasks = []) => L.quickTask(text, col, tasks, WED);
  assert.deepEqual(q("почта #комп", "small"), { task: { urgent: 0, due: null, title: "почта", place: "pc" }, full: false });
  assert.equal(q("x", "today").task.due, "2026-11-25");
  assert.equal(q("x", "week").task.due, "2026-11-29");
  assert.equal(q("x", "month").task.due, "2026-11-30");
  assert.deepEqual(q("x", "urgent").task, { urgent: 1, due: null, title: "x", place: "" });
  assert.equal(q("!x", "small").task.urgent, 1); // «!» сильнее выбранной колонки
  const u = { urgent: 1 };
  assert.deepEqual(q("!x", "small", [u, u, u]), { task: { urgent: 0, due: "2026-11-25", title: "x", place: "" }, full: true });
  for (const col of ["urgent", "today", "week", "month", "small"])
    assert.equal(L.columnOf(q("x", col).task, WED), col); // задача попадает ровно туда, куда выбрали
});
