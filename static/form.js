// Общее для главной страницы и окна быстрого добавления (/quick):
// запросы к серверу, синхронизация окон, тема, иконки и универсальная форма задачи.
/* global LOGIC */
const L = LOGIC;
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// --- иконки: один набор, линейные 24×24 ---
const ICONS = {
  left: '<path d="M15 18l-6-6 6-6"/>', right: '<path d="M9 18l6-6-6-6"/>', down: '<path d="M6 9l6 6 6-6"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>', plus: '<path d="M12 5v14M5 12h14"/>',
  settings: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  repeat: '<path d="M17 2l3 3-3 3"/><path d="M4 11V9a4 4 0 0 1 4-4h12"/><path d="M7 22l-3-3 3-3"/><path d="M20 13v2a4 4 0 0 1-4 4H4"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
  grip: '<circle cx="9" cy="6" r=".6"/><circle cx="15" cy="6" r=".6"/><circle cx="9" cy="12" r=".6"/><circle cx="15" cy="12" r=".6"/><circle cx="9" cy="18" r=".6"/><circle cx="15" cy="18" r=".6"/>',
  more: '<circle cx="5" cy="12" r=".6"/><circle cx="12" cy="12" r=".6"/><circle cx="19" cy="12" r=".6"/>',
  check: '<path d="M20 6L9 17l-5-5"/>', x: '<path d="M18 6L6 18M6 6l12 12"/>',
  calendar: '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  note: '<path d="M4 6h16M4 12h16M4 18h10"/>',
};
const icon = (name, cls = "") => `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;

// --- время и часовой пояс из настроек ---
let TZ = "";
const today = () => L.todayIn(TZ);
const setTZ = tz => { try { L.todayIn(tz); TZ = tz; } catch (e) { TZ = ""; } };

// --- сервер ---
let onLogin = () => {};
let CAL = ""; // чей календарь открыт (shared / dima / katya); пусто — сервер берёт Димин
// Кто за этим браузером (переключатель «Я: Дима / Катя»); новые задачи подписываются им.
const ME = () => localStorage.getItem("kanban-who") === "katya" ? "katya" : "dima";
async function api(method, path, body) {
  if (method === "POST" && path.split("?")[0] === "/api/tasks" && body && body.author === undefined) body = { ...body, author: ME() };
  const url = path + (path.includes("?") ? "&" : "?") + "today=" + today() + (CAL ? "&cal=" + CAL : "");
  let r;
  try {
    r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) { throw new Error("сервер не отвечает"); }
  if (r.status === 401) { onLogin(); throw new Error("login"); }
  if (!r.ok) {
    let msg = r.status;
    try { msg = (await r.json()).error || msg; } catch (e) {}
    throw new Error(String(msg));
  }
  return r.json();
}
async function login(password) {
  const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password }) });
  return r.status === 429 ? "Слишком много попыток, подожди минуту" : r.ok ? "" : "Неверный пароль";
}

// Окна одного браузера узнают об изменениях сразу (окно быстрого добавления → главное).
const sync = "BroadcastChannel" in window ? new BroadcastChannel("kanban-sync") : null;
const announce = () => sync && sync.postMessage("changed");

function applyTheme(theme) {
  theme = { light: "bitrix", dark: "darcula" }[theme] || theme; // старые светлая/тёмная
  if (theme === "bitrix" || theme === "darcula") document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
}

// --- универсальная форма задачи ---
// Одна и та же для «Новая задача», клика по дню, окна быстрого добавления и редактирования.
// value: {title, note, date, remind, rule, missed}. onSubmit(value) → Promise; ошибка — текст остаётся.
function TaskForm(root, { onSubmit, onCancel, onDelete }) {
  const units = [["day", "дн."], ["week", "нед."], ["month", "мес."], ["year", "г."]];
  root.classList.add("tf");
  root.innerHTML = `
    <input class="tf-title" maxlength="500" placeholder="Что нужно сделать?" autocomplete="off">
    <div class="tf-dates seg">
      <button type="button" data-d="none">Без даты</button><button type="button" data-d="today">Сегодня</button>
      <button type="button" data-d="tomorrow">Завтра</button><button type="button" data-d="pick">${icon("calendar")} <span>Выбрать дату</span></button>
    </div>
    <input type="date" class="tf-pick" tabindex="-1" aria-hidden="true">
    <div class="tf-dated">
      <div class="tf-row">${icon("repeat")}<select class="tf-preset">${L.PRESETS.map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
        <span class="tf-desc"></span></div>
      <div class="tf-custom">
        <div class="tf-row">Каждые <input type="number" class="tf-n" min="1" max="999" value="1">
          <select class="tf-unit">${units.map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></div>
        <div class="tf-row tf-days seg">${L.WD.map((d, i) => `<button type="button" data-wd="${i}">${d}</button>`).join("")}</div>
        <div class="tf-row tf-monthly"><select class="tf-mode"></select></div>
        <div class="tf-row">Окончание <select class="tf-end"><option value="never">никогда</option>
          <option value="until">до даты</option><option value="count">после N раз</option></select>
          <input type="date" class="tf-until"><input type="number" class="tf-count" min="1" max="10000" value="10"></div>
      </div>
      <label class="tf-row tf-missed"><input type="checkbox" class="tf-missed-cb"> Если не сделано вовремя — держать в «Просроченных»</label>
      <div class="tf-row">${icon("bell")}<label><input type="checkbox" class="tf-remind-on"> Напомнить</label>
        <input type="time" class="tf-remind" value="09:00"></div>
    </div>
    <button type="button" class="tf-note-btn link">${icon("note")} Заметка</button>
    <textarea class="tf-note" maxlength="10000" placeholder="Заметка"></textarea>
    <div class="tf-err" role="alert"></div>
    <footer><button type="button" class="tf-del danger">Удалить</button><span class="tf-gap"></span>
      <button type="button" class="tf-cancel">Отмена</button><button type="button" class="tf-ok primary">Добавить задачу</button></footer>`;
  const el = s => $(s, root);
  let v = {}, busy = false, customOpen = false, editing = false;

  function render() {
    const t = today(), tm = L.addDays(t, 1), d = v.date;
    const mode = !d ? "none" : d === t ? "today" : d === tm ? "tomorrow" : "pick";
    $$(".tf-dates button", root).forEach(b => b.classList.toggle("on", b.dataset.d === mode));
    el("[data-d=pick] span").textContent = mode === "pick" ? L.dayLabel(d, t) : "Выбрать дату";
    el(".tf-dated").hidden = !d;
    const preset = customOpen ? "custom" : L.presetOf(v.rule, d || t);
    el(".tf-preset").value = preset;
    el(".tf-desc").textContent = v.rule && preset === "custom" ? L.describeRule(v.rule, d || t) : "";
    el(".tf-custom").hidden = preset !== "custom";
    el(".tf-missed").hidden = !v.rule;
    el(".tf-missed-cb").checked = v.missed === "overdue";
    el(".tf-remind-on").checked = !!v.remind;
    el(".tf-remind").disabled = !v.remind;
    if (v.remind) el(".tf-remind").value = v.remind;
    if (preset === "custom" && v.rule) renderCustom(d || t);
    el(".tf-note").hidden = !v.noteOpen;
    el(".tf-note-btn").hidden = !!v.noteOpen;
  }
  function renderCustom(start) {
    const r = v.rule;
    el(".tf-n").value = r.interval || 1;
    el(".tf-unit").value = r.freq;
    el(".tf-days").hidden = r.freq !== "week";
    $$(".tf-days button", root).forEach(b => b.classList.toggle("on", (r.days || []).includes(+b.dataset.wd)));
    el(".tf-monthly").hidden = r.freq !== "month";
    const wd = L.weekday(start), [, , sd] = start.split("-").map(Number), last = sd + 7 > L.daysInMonth(+start.slice(0, 4), +start.slice(5, 7));
    const nth = last ? -1 : Math.floor((sd - 1) / 7) + 1;
    const opts = [["day", `${sd}-го числа`], ["nth", L.describeRule({ freq: "month", monthly: "nth", nth, wd }, start).replace(" каждого месяца", "")],
                  ["last", "В последний день месяца"]];
    el(".tf-mode").innerHTML = opts.map(([k, t]) => `<option value="${k}">${t}</option>`).join("");
    el(".tf-mode").value = r.monthly || "day";
    el(".tf-end").value = r.until ? "until" : r.count ? "count" : "never";
    el(".tf-until").hidden = !r.until;
    el(".tf-count").hidden = !r.count;
    if (r.until) el(".tf-until").value = r.until;
    if (r.count) el(".tf-count").value = r.count;
  }
  // Правило из полей «Настроить…».
  function readCustom() {
    const start = v.date || today(), freq = el(".tf-unit").value;
    const r = { freq, interval: Math.min(Math.max(parseInt(el(".tf-n").value, 10) || 1, 1), 999) };
    if (freq === "week") {
      r.days = $$(".tf-days button.on", root).map(b => +b.dataset.wd); // пустой — пока выбирают; при сохранении — день начала
    }
    if (freq === "month") {
      r.monthly = el(".tf-mode").value || "day";
      if (r.monthly === "nth") {
        const [, , sd] = start.split("-").map(Number);
        r.wd = L.weekday(start);
        r.nth = sd + 7 > L.daysInMonth(+start.slice(0, 4), +start.slice(5, 7)) ? -1 : Math.floor((sd - 1) / 7) + 1;
      }
    }
    const end = el(".tf-end").value;
    if (end === "until") r.until = el(".tf-until").value || L.addDays(start, 30);
    if (end === "count") r.count = Math.min(Math.max(parseInt(el(".tf-count").value, 10) || 1, 1), 10000);
    v.rule = r;
    render();
  }

  el(".tf-dates").addEventListener("click", e => {
    const b = e.target.closest("[data-d]"); if (!b) return;
    const t = today();
    if (b.dataset.d === "pick") {
      const p = el(".tf-pick");
      p.value = v.date || t;
      try { p.showPicker(); } catch (err) { p.focus(); p.click(); }
      return;
    }
    setDate({ none: null, today: t, tomorrow: L.addDays(t, 1) }[b.dataset.d]);
  });
  el(".tf-pick").addEventListener("change", e => { if (e.target.value) setDate(e.target.value); });
  function setDate(d) {
    const oldStart = v.date;
    v.date = d;
    if (!d) { v.rule = null; v.remind = null; customOpen = false; } // без даты нет повторения и напоминания
    else if (v.rule && oldStart && oldStart !== d && !editing) { // новая задача: пресет «от даты» пересчитать от новой даты
      const p = L.presetOf(v.rule, oldStart);
      if (p !== "custom") v.rule = L.presetRule(p, d);
    }
    render();
  }
  el(".tf-preset").addEventListener("change", e => {
    const p = e.target.value, start = v.date || today();
    customOpen = p === "custom";
    v.rule = p === "custom" ? (v.rule || L.presetRule("week", start)) : L.presetRule(p, start);
    render();
  });
  for (const s of [".tf-n", ".tf-unit", ".tf-mode", ".tf-end", ".tf-until", ".tf-count"])
    el(s).addEventListener("change", readCustom);
  el(".tf-days").addEventListener("click", e => {
    const b = e.target.closest("[data-wd]"); if (!b) return;
    b.classList.toggle("on");
    readCustom();
  });
  el(".tf-missed-cb").addEventListener("change", e => { v.missed = e.target.checked ? "overdue" : "skip"; });
  el(".tf-remind-on").addEventListener("change", e => { v.remind = e.target.checked ? (el(".tf-remind").value || "09:00") : null; render(); });
  el(".tf-remind").addEventListener("change", e => { if (v.remind) v.remind = e.target.value || "09:00"; });
  el(".tf-note-btn").addEventListener("click", () => { v.noteOpen = true; render(); el(".tf-note").focus(); });
  el(".tf-cancel").addEventListener("click", () => onCancel && onCancel());
  el(".tf-del").addEventListener("click", () => onDelete && onDelete());
  el(".tf-ok").addEventListener("click", submit);
  root.addEventListener("keydown", e => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); return onCancel && onCancel(); }
    if (e.key === "Enter" && !e.shiftKey && !e.target.matches("textarea, select, button")) { e.preventDefault(); submit(); }
  });

  async function submit() {
    if (busy) return; // несколько быстрых Enter — одна задача
    const title = el(".tf-title").value.trim();
    if (!title) { el(".tf-title").focus(); return; }
    let rule = v.date ? v.rule : null;
    if (rule && rule.freq === "week" && !(rule.days || []).length) rule = { ...rule, days: [L.weekday(v.date)] };
    const out = { title, note: el(".tf-note").value.trim(), date: v.date || null, remind: v.date ? v.remind : null,
                  rule, missed: v.missed || "skip" };
    busy = true; el(".tf-ok").disabled = true; el(".tf-err").textContent = "";
    try { await onSubmit(out); }
    catch (e) { if (e.message !== "login") el(".tf-err").textContent = "Не сохранилось: " + e.message; } // текст остаётся в форме
    finally { busy = false; el(".tf-ok").disabled = false; }
  }

  return {
    // edit: true — правка существующей (кнопки «Сохранить», «Удалить»)
    open(value = {}, { edit = false, focus = "title" } = {}) {
      v = { title: "", note: "", date: null, remind: null, rule: null, missed: "skip", ...value };
      editing = edit; // у существующей серии перенос одной даты не меняет правило
      v.noteOpen = !!v.note;
      customOpen = !!(v.rule && L.presetOf(v.rule, v.date || today()) === "custom");
      el(".tf-title").value = v.title;
      el(".tf-note").value = v.note;
      el(".tf-err").textContent = "";
      el(".tf-ok").textContent = edit ? "Сохранить" : "Добавить задачу";
      el(".tf-del").hidden = !edit || !onDelete;
      render();
      const f = focus === "repeat" ? el(".tf-preset") : focus === "remind" ? el(".tf-remind-on") : el(".tf-title");
      setTimeout(() => f.focus(), 0);
    },
    get value() { return v; },
  };
}

if (typeof module !== "undefined") module.exports = { TaskForm };
