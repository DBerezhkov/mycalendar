// Главный экран: календарь (месяц / неделя / день) + панель «Просроченные / Без даты / Выполненные».
/* global L, $, $$, esc, icon, api, login, sync, announce, applyTheme, TaskForm, today, setTZ, TZ, onLogin:writable, CAL:writable */

const S = {
  settings: null, view: "month", cursor: null, todayStr: null,
  data: { items: [], overdue: [], nodate: [], series: {}, done_today: 0, version: 0 },
  done: { items: [], more: false },
};
const CHIP_H = 22, CHIP_GAP = 2;
const VIEWS = [["month", "Месяц"], ["week", "Неделя"], ["day", "День"]];

// --- загрузка ---
function range() {
  if (S.view === "month") { const g = L.monthGrid(S.cursor); return [g[0], g[g.length - 1]]; }
  if (S.view === "week") { const w = L.weekOf(S.cursor); return [w[0], w[6]]; }
  return [S.cursor, S.cursor];
}
let loadSeq = 0;
async function load() {
  const seq = ++loadSeq, [from, to] = range();
  try {
    const d = await api("GET", `/api/view?from=${from}&to=${to}&day0=${L.dayStartMs(TZ)}`);
    if (seq !== loadSeq) return; // пришёл ответ на устаревший запрос
    S.data = d;
    render();
    if (!S.settings.collapsed.done) loadDone(true);
  } catch (e) { if (e.message !== "login") toast("Нет связи с сервером", { bad: true }); }
}
let loadTimer;
const scheduleLoad = () => { clearTimeout(loadTimer); loadTimer = setTimeout(load, 120); };
async function loadDone(reset) {
  const before = reset || !S.done.items.length ? 2 ** 53 : S.done.items[S.done.items.length - 1].done_at;
  try {
    const r = await api("GET", `/api/done?before=${before}&limit=40`);
    S.done = { items: reset ? r.items : S.done.items.concat(r.items), more: r.more };
    renderDone();
  } catch (e) {}
}

// --- поиск задачи в загруженном и локальные изменения (оптимистично, до ответа сервера) ---
const allLists = () => [S.data.items, S.data.overdue, S.data.nodate, S.done.items];
function find(key) {
  for (const list of allLists()) { const i = list.find(x => x.key === key); if (i) return i; }
  return null;
}
function stateOf(i) {
  if (i.done_at) return "done";
  if (i.date && i.date < S.todayStr) return i.kind === "occ" && S.data.series[i.id]?.missed !== "overdue" ? "missed" : "overdue";
  return "open";
}
function localChange(key, ch) {
  const [from, to] = range();
  let base = null;
  for (const list of allLists()) {
    for (let k = list.length - 1; k >= 0; k--) if (list[k].key === key) { base = base || list[k]; list.splice(k, 1); }
  }
  if (!base) return;
  const i = { ...base, ...ch };
  i.state = stateOf(i);
  if (i.date && i.date >= from && i.date <= to) S.data.items.push(i);
  if (!i.date && (!i.done_at || base.done_at == null)) S.data.nodate.push(i); // только что сделанная остаётся, зелёной
  if (i.state === "overdue") S.data.overdue.push(i);
  if (i.done_at && !i.date) S.done.items.unshift(i);
}
async function mutate(local, call) {
  if (local) { local(); render(); }
  try { const r = await call(); announce(); scheduleLoad(); return r; }
  catch (e) {
    if (e.message !== "login") toast("Не сохранилось: " + e.message, { bad: true });
    await load(); // вернуть как было на сервере
    throw e;
  }
}
const byPos = (a, b) => a.position - b.position || a.key.localeCompare(b.key);
const visible = i => (S.settings.show_done || !i.done_at) && (S.settings.show_missed || i.state !== "missed");
const dayItems = d => S.data.items.filter(i => i.date === d && visible(i)).sort(byPos);

// --- операции с задачей ---
const occPath = (i, scope) => `/api/series/${i.id}?orig=${i.orig}&scope=${scope}`;
const chains = {};
function queued(key, fn) { // «выполнено» → «отменить» быстро подряд: сервер получит их в том же порядке
  const p = (chains[key] || Promise.resolve()).catch(() => {}).then(fn);
  chains[key] = p;
  return p;
}
function setDone(i, done) {
  const done_at = done ? Date.now() : null;
  const p = mutate(() => localChange(i.key, { done_at }), () => queued(i.key,
    () => i.kind === "task" ? api("PATCH", `/api/tasks/${i.id}`, { done_at }) : api("PATCH", occPath(i, "one"), { done_at })));
  if (done) {
    requestAnimationFrame(() => $$(`[data-key="${CSS.escape(i.key)}"]`).forEach(b => b.classList.add("pop")));
    toast("Задача выполнена", { action: "Отменить", onAction: () => setDone({ ...i, done_at }, false) });
  }
  p.catch(() => {});
}
async function moveTo(i, date, position) {
  if (i.kind === "task") {
    if (date === i.date && position == null) return;
    const body = { due: date };
    if (position != null) body.position = position;
    return mutate(() => localChange(i.key, { date, position: position ?? i.position, remind: date ? i.remind : null }),
      () => api("PATCH", `/api/tasks/${i.id}`, body)).catch(() => {});
  }
  if (date === i.date) { // только порядок внутри дня — меняется лишь этот экземпляр
    if (position == null) return;
    return mutate(() => localChange(i.key, { position }), () => api("PATCH", occPath(i, "one"), { position })).catch(() => {});
  }
  if (!date) return detachOcc(i, position);
  const scope = await askScope("Перенести повторяющуюся задачу");
  if (!scope) return;
  const body = { date };
  if (position != null && scope === "one") body.position = position;
  mutate(scope === "one" ? () => localChange(i.key, { date }) : null, () => api("PATCH", occPath(i, scope), body)).catch(() => {});
}
async function detachOcc(i, position) {
  const ok = await askChoice("Убрать дату у повторяющейся задачи",
    "Этот экземпляр станет отдельной задачей без даты, а в серии его больше не будет. Остальные даты серии не изменятся.",
    [{ v: "ok", label: "Сделать задачей без даты", primary: true }]);
  if (!ok) return;
  mutate(null, () => api("POST", `/api/series/${i.id}/detach?orig=${i.orig}`, position != null ? { position } : {})).catch(() => {});
}
async function removeItem(i) {
  if (i.kind === "task") {
    const copy = { title: i.title, note: i.note, due: i.date, remind: i.remind, done_at: i.done_at, position: i.position, author: i.author };
    try { await mutate(() => removeLocal(i.key), () => api("DELETE", `/api/tasks/${i.id}`)); }
    catch (e) { return; } // не удалилась — и восстанавливать нечего
    toast("Задача удалена", { action: "Отменить", onAction: () => mutate(null, () => api("POST", "/api/tasks", copy)).catch(() => {}) });
    return;
  }
  const scope = await askScope("Удалить повторяющуюся задачу", true);
  if (!scope) return;
  mutate(scope === "one" ? () => removeLocal(i.key) : null, () => api("DELETE", occPath(i, scope))).catch(() => {});
}
function removeLocal(key) {
  for (const list of allLists()) for (let k = list.length - 1; k >= 0; k--) if (list[k].key === key) list.splice(k, 1);
}
async function duplicate(i) {
  const base = { title: i.title, note: i.note, due: i.date, remind: i.remind };
  if (i.kind === "occ") {
    const how = await askChoice("Дублировать повторяющуюся задачу", "", [
      { v: "single", label: "Разовой задачей на эту дату" }, { v: "series", label: "Новой серией", primary: true }]);
    if (!how) return;
    if (how === "series") { const s = S.data.series[i.id]; Object.assign(base, { rule: s.rule, missed: s.missed }); }
  }
  mutate(null, () => api("POST", "/api/tasks", base)).then(() => toast("Копия создана")).catch(() => {});
}

// --- модалка задачи (создание и правка) ---
const taskDlg = $("#taskDlg");
let editing = null; // задача, которую правим; null — новая
const form = TaskForm($("#taskForm"), {
  onSubmit: saveForm,
  onCancel: () => taskDlg.close(),
  onDelete: () => { const i = editing; taskDlg.close(); removeItem(i); },
});
function openNew(date = null) {
  editing = null;
  form.open({ date });
  taskDlg.showModal();
}
function openEdit(i, focus) {
  editing = i;
  const s = i.kind === "occ" ? S.data.series[i.id] : null;
  form.open({ title: i.title, note: i.note, date: i.date, remind: i.remind, rule: s ? s.rule : null, missed: s ? s.missed : "skip" },
            { edit: true, focus });
  taskDlg.showModal();
}
async function saveForm(v) {
  if (!editing) {
    const body = { title: v.title, note: v.note, due: v.date, remind: v.remind };
    if (v.rule) Object.assign(body, { rule: v.rule, missed: v.missed });
    await api("POST", "/api/tasks", body);
    taskDlg.close(); announce(); load();
    return;
  }
  const i = editing;
  if (i.kind === "task") {
    const body = { title: v.title, note: v.note, due: v.date, remind: v.remind };
    if (v.rule) Object.assign(body, { rule: v.rule, missed: v.missed });
    await api("PATCH", `/api/tasks/${i.id}`, body);
    taskDlg.close(); announce(); load();
    return;
  }
  // экземпляр серии: что именно поменяли
  const s = S.data.series[i.id], ch = {};
  for (const k of ["title", "note", "remind"]) if ((v[k] || null) !== (i[k] || null)) ch[k] = v[k];
  if (v.date !== i.date) ch.date = v.date;
  const ruleChanged = normRule(v.rule) !== normRule(s.rule);
  if (ruleChanged) ch.rule = v.rule;
  if (v.rule && v.missed !== s.missed) ch.missed = v.missed;
  if (!Object.keys(ch).length) { taskDlg.close(); return; }
  if (ch.date === null && !ruleChanged) { taskDlg.close(); return detachOcc(i); }
  const scope = await askScope("Изменить повторяющуюся задачу", !("rule" in ch || "missed" in ch));
  if (!scope) return;
  await api("PATCH", occPath(i, scope), ch);
  taskDlg.close(); announce(); load();
}

function normRule(r) { // {freq, interval: 1, until: null} и {interval: 1, freq} — одно и то же правило
  if (!r) return "null";
  const o = { interval: 1, ...r };
  return JSON.stringify(Object.keys(o).filter(k => o[k] != null && !(Array.isArray(o[k]) && !o[k].length)).sort().map(k => [k, o[k]]));
}

// --- диалоги выбора ---
const choiceDlg = $("#choiceDlg");
function askChoice(title, text, options) {
  return new Promise(resolve => {
    $("#choiceTitle").textContent = title;
    $("#choiceText").textContent = text;
    $("#choiceText").hidden = !text;
    $("#choiceBtns").innerHTML = options.map((o, k) =>
      `<button type="button" data-k="${k}" class="${o.primary ? "primary" : ""} ${o.danger ? "danger" : ""}">${esc(o.label)}</button>`).join("")
      + `<button type="button" data-k="-1">Отмена</button>`;
    const done = v => { choiceDlg.onclose = null; choiceDlg.close(); resolve(v); };
    $("#choiceBtns").onclick = e => { const b = e.target.closest("[data-k]"); if (b) done(+b.dataset.k < 0 ? null : options[+b.dataset.k].v); };
    choiceDlg.onclose = () => resolve(null);
    choiceDlg.showModal();
    $("#choiceBtns button").focus();
  });
}
const askScope = (title, allowOne = true) => askChoice(title, "", [
  ...(allowOne ? [{ v: "one", label: "Только эта задача", primary: true }] : []),
  { v: "following", label: "Эта и все последующие" }, { v: "all", label: "Все задачи серии" }]);

// --- отрисовка: календарь ---
function render() {
  if (!S.settings) return;
  renderTop();
  ({ month: renderMonth, week: renderWeek, day: renderDay })[S.view]();
  renderSide();
}
function renderTop() {
  const t = S.todayStr;
  let title;
  if (S.view === "month") title = L.monthTitle(S.cursor);
  else if (S.view === "week") { const w = L.weekOf(S.cursor); title = `${L.shortDate(w[0])} – ${L.shortDate(w[6])} ${w[6].slice(0, 4)}`; }
  else {
    const [y, m, d] = S.cursor.split("-").map(Number), wd = L.WD_FULL[L.weekday(S.cursor)];
    title = `${wd[0].toUpperCase() + wd.slice(1)}, ${d} ${L.MONTHS_GEN[m - 1]} ${y}`;
  }
  $("#title").textContent = title;
  $$("#viewSeg button").forEach(b => b.classList.toggle("on", b.dataset.view === S.view));
  $("#todayBtn").disabled = S.cursor === t;
}
// Контур цветом автора: на своей доске — только у задач от другого, на общей — у всех.
function byCls(i) {
  const a = i.author || "dima";
  return CAL === "shared" || a !== CAL ? ` by-${a}` : "";
}
function chip(i) {
  const rec = i.kind === "occ";
  return `<div class="chip st-${i.state}${rec ? " rec" : ""}${byCls(i)}" draggable="true" data-key="${esc(i.key)}" title="${esc(i.title)}">
    <span class="t" data-open>${esc(i.title)}</span>${i.remind ? `<span class="tm">${i.remind}</span>` : ""}${rec ? icon("repeat", "rep") : ""}</div>`;
}
function dayHead(d, long) {
  const [, , dd] = d.split("-").map(Number);
  return `<div class="dh"><button class="dnum" data-goday="${d}" title="Открыть день">${long ? `<span class="wd">${L.WD[L.weekday(d)]}</span> ` : ""}${dd}</button>
    <button class="icon add" data-add="${d}" title="Добавить задачу">${icon("plus")}</button></div>`;
}
const dayCls = d => `day${d === S.todayStr ? " today" : ""}${L.weekday(d) >= 5 ? " weekend" : ""}`;
function renderMonth() {
  const g = L.monthGrid(S.cursor), m = S.cursor.slice(0, 7);
  const cal = $("#cal");
  cal.className = "month";
  cal.innerHTML = `<div class="mhead">${L.WD.map((w, k) => `<div class="${k >= 5 ? "weekend" : ""}">${w}</div>`).join("")}</div>
    <div class="mgrid" style="grid-template-rows: repeat(${g.length / 7}, minmax(0, 1fr))">${g.map(d =>
      `<div class="${dayCls(d)}${d.slice(0, 7) !== m ? " other" : ""}" data-date="${d}">${dayHead(d)}<div class="dl" data-list="${d}"></div></div>`).join("")}</div>`;
  const h = $(".dl", cal).clientHeight, cap = Math.max(1, Math.floor((h + CHIP_GAP) / (CHIP_H + CHIP_GAP)));
  for (const el of $$(".dl", cal)) {
    const items = dayItems(el.dataset.list);
    const shown = items.length > cap ? items.slice(0, cap - 1) : items;
    const rest = items.length - shown.length;
    el.innerHTML = shown.map(chip).join("") + (rest ? `<button class="more-link" data-more="${el.dataset.list}">Ещё ${rest} ${L.plural(rest, "задача", "задачи", "задач")}</button>` : "");
  }
}
function renderWeek() {
  const cal = $("#cal");
  cal.className = "week";
  cal.innerHTML = `<div class="wgrid">${L.weekOf(S.cursor).map(d =>
    `<div class="${dayCls(d)}" data-date="${d}">${dayHead(d, true)}<div class="dl" data-list="${d}">${dayItems(d).map(chip).join("")}</div></div>`).join("")}</div>`;
}
function renderDay() {
  const d = S.cursor, items = dayItems(d), all = S.data.items.filter(i => i.date === d && i.state !== "missed");
  const done = all.filter(i => i.done_at).length;
  const cal = $("#cal");
  cal.className = "dayview";
  cal.innerHTML = `<div class="${dayCls(d)} dv" data-date="${d}">
    ${all.length ? `<div class="progress"><span>Выполнено ${done} из ${all.length} ${L.plural(all.length, "задачи", "задач", "задач")}</span>
      <div class="bar"><i style="width:${Math.round(done / all.length * 100)}%"></i></div></div>` : ""}
    <div class="dl" data-list="${d}">${items.map(chip).join("")}</div>
    ${items.length ? "" : `<p class="empty">${d === S.todayStr ? "На сегодня нет запланированных задач" : "На этот день задач нет"}</p>`}
    <button class="addrow" data-add="${d}">${icon("plus")} Добавить задачу</button></div>`;
}

// --- отрисовка: правая панель ---
function row(i, extra = "") {
  return `<div class="row st-${i.state}${i.kind === "occ" ? " rec" : ""}${byCls(i)}" draggable="true" data-key="${esc(i.key)}" title="${esc(i.title)}">
    <span class="grip">${icon("grip")}</span>
    <span class="t" data-open>${esc(i.title)}</span>${extra}<button class="icon more" data-menu aria-label="Действия">${icon("more")}</button></div>`;
}
function renderSide() {
  const c = S.settings.collapsed, od = S.data.overdue, nd = S.data.nodate.filter(i => !i.done_at).sort(byPos); // сделанное — в «Выполненных»
  $("#secOverdue").hidden = !od.length;
  $("#secOverdue .cnt").textContent = od.length;
  $("#overdueList").innerHTML = od.map(i => row(i, `<span class="when">${L.dayLabel(i.date, S.todayStr)}</span>
    <span class="quick"><button data-move="today">Сегодня</button><button data-move="tomorrow">Завтра</button></span>`)).join("");
  $("#secNodate .cnt").textContent = nd.filter(i => !i.done_at).length;
  $("#nodateList").innerHTML = nd.map(i => row(i)).join("") || `<p class="hint">Сюда попадает всё, что записано без даты.</p>`;
  $("#secDone .cnt").textContent = S.data.done_today ? `сегодня ${S.data.done_today}` : "";
  for (const k of ["overdue", "nodate", "done"]) $(`[data-sec=${k}]`).classList.toggle("collapsed", !!c[k]);
}
function renderDone() {
  const groups = new Map();
  for (const i of S.done.items) {
    const day = L.todayIn(TZ, new Date(i.done_at));
    if (!groups.has(day)) groups.set(day, []);
    groups.get(day).push(i);
  }
  $("#doneList").innerHTML = [...groups].map(([day, list]) => `<div class="gh">${L.dayLabel(day, S.todayStr)}</div>` +
    list.map(i => row({ ...i, state: "done" }, i.date ? `<span class="when">${L.shortDate(i.date)}</span>` : "")).join("")).join("")
    || `<p class="hint">Пока ничего. Отмеченные задачи будут здесь.</p>`;
  $("#doneMore").hidden = !S.done.more;
}

// --- всплывающие: «Ещё N задач», контекстное меню, выбор месяца ---
const pop = $("#pop");
function showPop(html, anchor, cls = "") {
  pop.className = "pop " + cls;
  pop.innerHTML = html;
  pop.hidden = false;
  const r = anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : anchor;
  const w = pop.offsetWidth, h = pop.offsetHeight;
  pop.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + "px";
  pop.style.top = Math.max(8, Math.min(r.bottom + 4, innerHeight - h - 8)) + "px";
}
const hidePop = () => { pop.hidden = true; };
function showDayPop(d, anchor) {
  showPop(`<div class="pop-h"><b>${L.dayLabel(d, S.todayStr)}</b><button class="link" data-goday="${d}">Открыть день</button></div>
    <div class="dl" data-list="${d}" data-date="${d}">${dayItems(d).map(chip).join("")}</div>`, anchor, "daypop");
}
function showMenu(i, at) {
  const t = S.todayStr, tm = L.addDays(t, 1), occ = i.kind === "occ", acts = [];
  acts.push(i.done_at ? ["undone", "Отменить выполнение"] : ["done", "Выполнить"]);
  acts.push(["edit", "Редактировать"]);
  if (!i.done_at) {
    if (i.date !== t) acts.push(["today", "Перенести на сегодня"]);
    if (i.date !== tm) acts.push(["tomorrow", "Перенести на завтра"]);
    acts.push(["pick", "Выбрать дату…"]);
    if (i.date) acts.push(["nodate", "Убрать дату"]);
  }
  if (i.date) acts.push(["repeat", "Настроить повторение"], ["remind", "Настроить напоминание"]);
  acts.push(["dup", "Дублировать"], ["del", "Удалить"]);
  showPop(acts.map(([a, label]) => `<button class="mi${a === "del" ? " danger" : ""}" data-act="${a}" data-key="${esc(i.key)}">${label}</button>`).join(""), at, "menu");
  $("button", pop).focus();
}
function pickDate(i) {
  const p = $("#datePick");
  p.value = i.date || S.todayStr;
  p.onchange = () => { if (p.value) moveTo(i, p.value); };
  try { p.showPicker(); } catch (e) { p.click(); }
}
function runAction(a, i) {
  hidePop();
  const t = S.todayStr;
  ({
    done: () => setDone(i, true), undone: () => setDone(i, false), edit: () => openEdit(i),
    today: () => moveTo(i, t), tomorrow: () => moveTo(i, L.addDays(t, 1)), pick: () => pickDate(i),
    nodate: () => moveTo(i, null), repeat: () => openEdit(i, "repeat"), remind: () => openEdit(i, "remind"),
    dup: () => duplicate(i), del: () => removeItem(i),
  })[a]();
}
function showMonthPicker() {
  let y = +S.cursor.slice(0, 4);
  const draw = () => {
    showPop(`<div class="pop-h"><button class="icon" data-y="-1">${icon("left")}</button><b>${y}</b><button class="icon" data-y="1">${icon("right")}</button></div>
      <div class="months">${L.MONTHS.map((m, k) => `<button data-month="${y}-${L.pad(k + 1)}" class="${S.cursor.startsWith(`${y}-${L.pad(k + 1)}`) ? "on" : ""}">${m.slice(0, 3)}</button>`).join("")}</div>`,
      $("#title"), "mpick");
    pop.onclick = e => {
      const b = e.target.closest("[data-y]");
      if (b) { e.stopPropagation(); y += +b.dataset.y; draw(); }
    };
  };
  draw();
}

// --- навигация ---
function go(cursor, view = S.view) {
  const changed = view !== S.view;
  S.cursor = cursor; S.view = view;
  if (changed) saveSetting({ view });
  render(); // сразу сетка (со старыми данными), потом свежие
  load();
}
function step(dir) {
  const c = S.cursor, t = S.todayStr;
  if (S.view === "month") { const n = L.addMonths(c, dir); go(L.monthStart(n) === L.monthStart(t) ? t : n); }
  else go(L.addDays(c, S.view === "week" ? 7 * dir : dir));
}
let saveT, unsaved = {};
function saveSetting(patch) { // несколько изменений подряд уходят одним запросом, ни одно не теряется
  Object.assign(S.settings, patch);
  Object.assign(unsaved, patch);
  clearTimeout(saveT);
  saveT = setTimeout(() => { const body = unsaved; unsaved = {}; api("PUT", "/api/settings", body).catch(() => {}); }, 300);
}

// --- события: клики ---
document.addEventListener("click", e => {
  const t = e.target;
  if (!pop.hidden && !pop.contains(t) && !t.closest("#title")) hidePop();
  const k = t.closest("[data-key]"), item = k && find(k.dataset.key);
  const act = t.closest("[data-act]");
  if (act) return runAction(act.dataset.act, find(act.dataset.key));
  if (t.closest("[data-menu]") && item) { e.stopPropagation(); return showMenu(item, t.closest("[data-menu]")); }
  const mv = t.closest("[data-move]");
  if (mv && item) return moveTo(item, mv.dataset.move === "today" ? S.todayStr : L.addDays(S.todayStr, 1));
  if (item && t.closest(".chip, .row") && !t.closest("button, .grip")) { // клик по плашке — сделано / не сделано
    hidePop();
    clearTimeout(clickT); // двойной клик — правка, поэтому одиночный ждёт чуть-чуть
    if (e.detail <= 1) clickT = setTimeout(() => setDone(item, !item.done_at), 220);
    return;
  }
  const gd = t.closest("[data-goday]");
  if (gd) { hidePop(); return go(gd.dataset.goday, "day"); }
  const add = t.closest("[data-add]");
  if (add) return openNew(add.dataset.add);
  const more = t.closest("[data-more]");
  if (more) { e.stopPropagation(); return showDayPop(more.dataset.more, more); }
  const mon = t.closest("[data-month]");
  if (mon) { hidePop(); const m = mon.dataset.month + "-01"; return go(L.monthStart(S.todayStr) === m ? S.todayStr : m); }
  const tg = t.closest("[data-toggle]");
  if (tg) {
    const sec = tg.closest("[data-sec]").dataset.sec, c = { ...S.settings.collapsed, [sec]: !S.settings.collapsed[sec] };
    saveSetting({ collapsed: c });
    renderSide();
    if (sec === "done" && !c.done) loadDone(true);
    return;
  }
  // клик по пустому месту дня — новая задача на этот день
  const day = t.closest("#cal [data-date]");
  if (day && !t.closest("button, .chip")) return openNew(day.dataset.date);
});
let clickT;
document.addEventListener("dblclick", e => {
  const k = e.target.closest(".chip, .row"), item = k && find(k.dataset.key);
  if (!item || e.target.closest("button, .grip")) return;
  clearTimeout(clickT);
  hidePop();
  openEdit(item);
});
document.addEventListener("contextmenu", e => {
  const k = e.target.closest("[data-key]"), item = k && find(k.dataset.key);
  if (!item) return;
  e.preventDefault();
  showMenu(item, { left: e.clientX, right: e.clientX, top: e.clientY, bottom: e.clientY });
});
$("#prevBtn").onclick = () => step(-1);
$("#nextBtn").onclick = () => step(1);
$("#todayBtn").onclick = () => go(S.todayStr);
$("#title").onclick = e => { e.stopPropagation(); pop.hidden || !pop.classList.contains("mpick") ? showMonthPicker() : hidePop(); };
$("#viewSeg").onclick = e => { const b = e.target.closest("[data-view]"); if (b) go(S.cursor, b.dataset.view); };
$("#newBtn").onclick = () => openNew();
$("#doneMore").onclick = () => loadDone(false);

// --- быстрое добавление в «Без даты»: Enter — сохранить и продолжить, Esc — закрыть ---
const qa = $("#qaInput");
$("#qaBtn").onclick = () => { qa.hidden = false; qa.focus(); };
let qaBusy = false;
qa.addEventListener("keydown", async e => {
  if (e.key === "Escape") { qa.value = ""; qa.hidden = true; return; }
  if (e.key !== "Enter" || qaBusy) return;
  const title = qa.value.trim();
  if (!title) return;
  qaBusy = true;
  try { await api("POST", "/api/tasks", { title }); qa.value = ""; announce(); load(); }
  catch (err) { if (err.message !== "login") toast("Не сохранилось: " + err.message, { bad: true }); } // текст остаётся
  finally { qaBusy = false; }
});

// --- перетаскивание ---
let drag = null, noDrag = false;
document.addEventListener("pointerdown", e => { noDrag = !!e.target.closest("[data-menu], .quick, input"); }, true);
document.addEventListener("dragstart", e => {
  const el = e.target.closest && e.target.closest("[data-key]");
  const item = el && find(el.dataset.key);
  if (!item || noDrag || item.done_at && !item.date) { e.preventDefault(); return; }
  drag = item;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", item.title);
  requestAnimationFrame(() => { document.body.classList.add("dragging"); el.classList.add("dragged"); });
});
function dropTarget(e) {
  return e.target.closest && e.target.closest("#cal [data-date], .daypop [data-date], #secNodate, #secDone");
}
function insertPoint(list, x, y) { // перед каким элементом списка вставить
  const rows = $$("[data-key]", list).filter(r => r.dataset.key !== drag.key);
  if (list.id === "nodateList") // плашки в строку с переносом: выше ряда — раньше; в том же ряду — левее середины
    return rows.find(r => { const b = r.getBoundingClientRect(); return y < b.top || (y < b.bottom && x < b.left + b.width / 2); }) || null;
  return rows.find(r => { const b = r.getBoundingClientRect(); return y < b.top + b.height / 2; }) || null;
}
const listOf = t => t.id === "secNodate" ? $("#nodateList") : $(".dl", t) || t;
let overEl = null, markEl = null;
document.addEventListener("dragover", e => {
  if (!drag) return;
  const t = dropTarget(e);
  if (overEl && overEl !== t) overEl.classList.remove("over");
  if (markEl) { markEl.classList.remove("ins"); markEl = null; }
  overEl = t;
  if (!t) return;
  e.preventDefault();
  t.classList.add("over");
  const before = t.id === "secDone" ? null : insertPoint(listOf(t), e.clientX, e.clientY);
  if (before) { before.classList.add("ins"); markEl = before; }
});
document.addEventListener("drop", e => {
  if (!drag) return;
  const t = dropTarget(e);
  if (!t) return;
  e.preventDefault();
  if (t.id === "secDone") { // бросили в «Выполненные» — задача выполнена
    const item = drag;
    endDrag();
    hidePop();
    if (!item.done_at) setDone(item, true);
    return;
  }
  const item = drag, date = t.id === "secNodate" ? null : t.dataset.date, list = listOf(t);
  const keys = $$("[data-key]", list).map(r => r.dataset.key).filter(k => k !== item.key);
  const beforeEl = insertPoint(list, e.clientX, e.clientY), at = beforeEl ? keys.indexOf(beforeEl.dataset.key) : keys.length;
  const pos = k => find(k)?.position;
  const position = keys.length || date !== item.date ? L.positionBetween(at > 0 ? pos(keys[at - 1]) : null, at < keys.length ? pos(keys[at]) : null) : null;
  endDrag();
  hidePop();
  moveTo(item, date, position);
});
function endDrag() {
  drag = null;
  document.body.classList.remove("dragging");
  $$(".over, .ins, .dragged").forEach(x => x.classList.remove("over", "ins", "dragged"));
}
document.addEventListener("dragend", endDrag);

// --- разделитель панели ---
$("#split").addEventListener("pointerdown", e => {
  e.preventDefault();
  const work = $("#work").getBoundingClientRect();
  const moveF = ev => {
    const w = Math.round(Math.min(50, Math.max(15, (work.right - ev.clientX) / work.width * 100)));
    document.documentElement.style.setProperty("--side", w + "%");
    S.settings.side_width = w;
  };
  const up = () => { removeEventListener("pointermove", moveF); removeEventListener("pointerup", up); saveSetting({ side_width: S.settings.side_width }); render(); };
  addEventListener("pointermove", moveF);
  addEventListener("pointerup", up);
});
addEventListener("resize", () => { clearTimeout(window._rz); window._rz = setTimeout(render, 100); });

// --- поиск ---
const searchDlg = $("#searchDlg"), sq = $("#searchInput");
let searchT, searchRes = [];
function openSearch() { sq.value = ""; $("#searchRes").innerHTML = ""; searchDlg.showModal(); sq.focus(); }
sq.addEventListener("input", () => {
  clearTimeout(searchT);
  searchT = setTimeout(async () => {
    const q = sq.value.trim();
    if (!q) { $("#searchRes").innerHTML = ""; return; }
    try { searchRes = await api("GET", "/api/search?q=" + encodeURIComponent(q)); } catch (e) { return; }
    const open = searchRes.filter(i => !i.done_at), done = searchRes.filter(i => i.done_at);
    const line = (i, k) => `<button class="sr st-${i.state}" data-sr="${k}"><span class="t">${esc(i.title)}</span>
      ${i.rec ? icon("repeat", "rep") : ""}<span class="when">${i.date ? (i.series_hit ? (i.ended ? "серия завершена" : "ближайшая: ") + (i.ended ? "" : L.dayLabel(i.date, S.todayStr)) : L.dayLabel(i.date, S.todayStr)) : "без даты"}</span></button>`;
    $("#searchRes").innerHTML = (open.map(i => line(i, searchRes.indexOf(i))).join("") || "")
      + (done.length ? `<div class="gh">Выполненные</div>` + done.map(i => line(i, searchRes.indexOf(i))).join("") : "")
      || `<p class="hint">Ничего не найдено</p>`;
  }, 150);
});
$("#searchRes").onclick = e => {
  const b = e.target.closest("[data-sr]"); if (!b) return;
  const i = searchRes[+b.dataset.sr];
  searchDlg.close();
  if (i.date && !i.ended) go(i.date);
  if (i.kind === "occ" && !S.data.series[i.id]) return; // серия ещё не загружена — достаточно перейти к дате
  openEdit(i);
};
sq.addEventListener("keydown", e => { if (e.key === "Enter") { const b = $("#searchRes [data-sr]"); if (b) b.click(); } });

// --- настройки ---
const setDlg = $("#settingsDlg");
function openSettings() {
  const s = S.settings, f = $("#settingsForm").elements;
  f.theme.value = s.theme; f.view.value = s.view; f.tz.value = s.tz;
  f.show_done.checked = s.show_done; f.show_missed.checked = s.show_missed;
  f.morning_on.checked = s.morning_on; f.morning_time.value = s.morning_time;
  f.evening_on.checked = s.evening_on; f.evening_time.value = s.evening_time;
  setDlg.showModal();
}
(function fillTZ() {
  let zones = [];
  try { zones = Intl.supportedValuesOf("timeZone"); } catch (e) {}
  const sys = Intl.DateTimeFormat().resolvedOptions().timeZone;
  $("#settingsForm").elements.tz.innerHTML = `<option value="">Системный (${esc(sys)})</option>` + zones.map(z => `<option>${esc(z)}</option>`).join("");
})();
$("#settingsForm").addEventListener("change", e => {
  const el = e.target, k = el.name;
  if (!k) return;
  const v = el.type === "checkbox" ? el.checked : el.value;
  if (k.endsWith("_time") && !v) return;
  saveSetting({ [k]: v });
  if (k === "theme") applyTheme(v);
  if (k === "tz") { setTZ(v); S.todayStr = today(); go(S.todayStr); }
  if (k === "view") go(S.cursor, v);
  render();
});
$("#testNotify").onclick = async () => {
  try { await api("POST", "/api/notify-test", {}); toast("Тестовое уведомление придёт в течение 30 секунд, если служба уведомлений запущена"); }
  catch (e) { toast("Не получилось: " + e.message, { bad: true }); }
};
$("#importFile").addEventListener("change", async e => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  let data;
  try { data = JSON.parse(await file.text()); } catch (err) { return toast("Это не файл экспорта (не JSON)", { bad: true }); }
  const mode = await askChoice("Импорт данных", "Объединить — добавить задачи, которых ещё нет. Восстановить — заменить всё содержимым файла (текущие данные сначала сохранятся в резервную копию).",
    [{ v: "merge", label: "Объединить", primary: true }, { v: "replace", label: "Восстановить полностью", danger: true }]);
  if (!mode) return;
  if (mode === "replace" && !await askChoice("Заменить все задачи?", "Текущие задачи будут заменены данными из файла. Копия текущих данных сохранится в папке backups.",
    [{ v: "yes", label: "Да, заменить", danger: true }])) return;
  try {
    const r = await api("POST", "/api/import", { mode, data });
    toast(mode === "merge" ? `Добавлено записей: ${r.added}` : "Данные восстановлены");
    announce(); load();
  } catch (err) { toast("Импорт не выполнен: " + err.message, { bad: true }); }
});

// --- уведомления в углу ---
let toastT;
function toast(msg, { bad = false, action = "", onAction = null } = {}) {
  const el = $("#toast");
  el.innerHTML = `<span>${esc(msg)}</span>${action ? `<button>${esc(action)}</button>` : ""}`;
  el.classList.toggle("bad", bad);
  el.classList.add("on");
  if (action) $("button", el).onclick = () => { el.classList.remove("on"); onAction(); };
  clearTimeout(toastT);
  toastT = setTimeout(() => el.classList.remove("on"), action ? 5000 : 3000);
}

// --- вкладки: Общий / Димин / Катин календарь (одна база, поле cal) и Фильмы ---
const TABS = ["shared", "dima", "katya", "films"];
let TAB = TABS.includes(localStorage.getItem("kanban-tab")) ? localStorage.getItem("kanban-tab") : "dima";
const isFilms = () => TAB === "films";
function setTab(t) {
  TAB = t;
  localStorage.setItem("kanban-tab", t);
  $$("#tabs [data-tab]").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
  document.body.classList.toggle("films-tab", isFilms());
  $("#films").hidden = !isFilms();
  hidePop();
  if (isFilms()) return loadFilms();
  CAL = t;
  S.data = { items: [], overdue: [], nodate: [], series: {}, done_today: 0, version: 0 };
  S.done = { items: [], more: false };
  render();
  load();
}
$("#tabs").onclick = e => { const b = e.target.closest("[data-tab]"); if (b && b.dataset.tab !== TAB) setTab(b.dataset.tab); };
const refresh = () => isFilms() ? loadFilms() : load();

// --- фильмы: общий список, цвет плашки — кто записал ---
let films = [], filmsVersion = -1;
let who = localStorage.getItem("kanban-who") === "katya" ? "katya" : "dima";
const WHO = { dima: "Дима", katya: "Катя" };
function renderWho() { $$("#whoSeg [data-who]").forEach(b => b.classList.toggle("on", b.dataset.who === who)); }
$("#whoSeg").onclick = e => {
  const b = e.target.closest("[data-who]");
  if (!b) return;
  who = b.dataset.who; localStorage.setItem("kanban-who", who); renderWho();
  if (isFilms()) $("#filmInput").focus();
};
renderWho();
async function loadFilms() {
  try {
    const v = await api("GET", "/api/version");
    films = await api("GET", "/api/films");
    filmsVersion = v.version;
    renderFilms();
  } catch (e) { if (e.message !== "login") toast("Нет связи с сервером", { bad: true }); }
}
function renderFilms() {
  const plate = f => `<span class="film who-${f.who}" data-film="${f.id}" title="Записал(а): ${WHO[f.who]}. Клик — ${f.watched_at ? "вернуть в список" : "просмотрено"}">
    <span class="t">${esc(f.title)}</span><button data-film-del="${f.id}" title="Удалить">${icon("x")}</button></span>`;
  const todo = films.filter(f => !f.watched_at), seen = films.filter(f => f.watched_at).sort((a, b) => b.watched_at - a.watched_at);
  $("#filmList").innerHTML = todo.map(plate).join("") || '<p class="hint">Пока пусто. Запиши фильм.</p>';
  $("#watchedList").innerHTML = seen.map(plate).join("") || '<p class="hint">Клик по фильму — и он переедет сюда.</p>';
  $("#watchedCnt").textContent = seen.length || "";
}
$("#filmForm").addEventListener("submit", async e => {
  e.preventDefault();
  const inp = $("#filmInput"), title = inp.value.trim();
  if (!title) return;
  try { await api("POST", "/api/films", { title, who }); inp.value = ""; announce(); loadFilms(); }
  catch (err) { if (err.message !== "login") toast("Не сохранилось: " + err.message, { bad: true }); }
});
$("#films").addEventListener("click", async e => {
  const b = e.target.closest("[data-film-del]"), pl = e.target.closest("[data-film]");
  if (b) {
    const f = films.find(x => x.id === +b.dataset.filmDel);
    try { await api("DELETE", `/api/films/${f.id}`); announce(); loadFilms(); } catch (err) { return; }
    toast("Фильм удалён", { action: "Отменить", onAction: () => api("POST", "/api/films", { title: f.title, who: f.who }).then(loadFilms).catch(() => {}) });
    return;
  }
  if (!pl) return;
  const f = films.find(x => x.id === +pl.dataset.film), watched = !f.watched_at;
  f.watched_at = watched ? Date.now() : null; // сразу на экране, потом с сервера
  renderFilms();
  try { await api("PATCH", `/api/films/${f.id}`, { watched }); announce(); loadFilms(); }
  catch (err) { if (err.message !== "login") toast("Не сохранилось: " + err.message, { bad: true }); loadFilms(); }
});

// --- горячие клавиши ---
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !pop.hidden) { hidePop(); return; }
  if ($("dialog[open]") || isFilms()) return;
  const typing = e.target.matches("input, textarea, select, [contenteditable]");
  if ((e.ctrlKey || e.metaKey) && !e.altKey && e.code === "KeyK") {
    if (!typing) { e.preventDefault(); openSearch(); }
    return;
  }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  const k = e.code;
  if (k === "KeyN") { e.preventDefault(); openNew(); }
  else if (k === "KeyT") go(S.todayStr);
  else if (k === "ArrowLeft") step(-1);
  else if (k === "ArrowRight") step(1);
});
$("#searchBtn").onclick = openSearch;
$("#settingsBtn").onclick = openSettings;

// --- вход ---
onLogin = () => { $("#login").classList.add("on"); $("#login input").focus(); };
$("#loginForm").addEventListener("submit", async e => {
  e.preventDefault();
  const err = await login(e.target.elements.password.value);
  if (err) return toast(err, { bad: true });
  $("#login").classList.remove("on"); e.target.reset(); start();
});

// --- синхронизация: другое окно (быстрое добавление, телефон, уведомления) что-то поменяло ---
if (sync) sync.onmessage = () => refresh();
setInterval(async () => {
  if (document.hidden || !S.settings) return;
  if (today() !== S.todayStr) { // наступил новый день: «сегодня» и «просроченные» пересчитываются
    const wasToday = S.cursor === S.todayStr;
    S.todayStr = today();
    if (wasToday) S.cursor = S.todayStr;
    return load();
  }
  try { const v = await api("GET", "/api/version"); if (v.version !== (isFilms() ? filmsVersion : S.data.version)) refresh(); } catch (e) {}
}, 5000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && S.settings) refresh(); });

// --- старт ---
async function start() {
  try { S.settings = await api("GET", "/api/settings"); } catch (e) { return; }
  applyTheme(S.settings.theme);
  setTZ(S.settings.tz);
  S.todayStr = today();
  S.view = S.settings.view;
  S.cursor = S.todayStr;
  document.documentElement.style.setProperty("--side", S.settings.side_width + "%");
  // Ссылка из уведомления: #date=YYYY-MM-DD&open=ключ
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("date") && /^\d{4}-\d{2}-\d{2}$/.test(h.get("date"))) { S.cursor = h.get("date"); S.view = "day"; }
  history.replaceState(null, "", location.pathname);
  if (h.get("open") && TAB === "films") TAB = "dima"; // из уведомления — сразу в календарь
  if (TAB === "films") return setTab(TAB);
  CAL = TAB;
  $$("#tabs [data-tab]").forEach(b => b.classList.toggle("on", b.dataset.tab === TAB));
  await load();
  const key = h.get("open");
  if (key && find(key)) openEdit(find(key));
}
start();
