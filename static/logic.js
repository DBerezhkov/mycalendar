// Чистая логика доски: работает и в браузере, и в node (для тестов).
// Колонка задачи не хранится — она вычисляется из срока (due), поэтому
// задачи сами «съезжают» ближе по мере приближения даты.

const PLACES = { home: "дом", pc: "комп", out: "вне" };
const PLACE_TAGS = { "дом": "home", "комп": "pc", "вне": "out", "улица": "out" };

const pad = n => String(n).padStart(2, "0");
const ymd = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

function endOfWeek(today) { // ближайшее воскресенье; в само воскресенье «неделя» — уже следующая
  const d = new Date(today);
  d.setDate(d.getDate() + (d.getDay() === 0 ? 7 : 7 - d.getDay()));
  return d;
}
function endOfMonth(today) { return new Date(today.getFullYear(), today.getMonth() + 1, 0); }

function columnOf(t, today) {
  if (t.done_at) return "done";
  if (t.urgent) return "urgent";
  if (!t.due) return "small";
  if (t.due <= ymd(today)) return "today";
  if (t.due <= ymd(endOfWeek(today))) return "week";
  return "month";
}

// Что поменять в задаче, чтобы она оказалась в колонке col.
function patchFor(col, today) {
  const back = { done_at: null };
  switch (col) {
    case "urgent": return { ...back, urgent: 1 };
    case "today": return { ...back, urgent: 0, due: ymd(today) };
    case "week": return { ...back, urgent: 0, due: ymd(endOfWeek(today)) };
    case "month": { // конец месяца, но строго позже конца недели — иначе задача попала бы в «Неделю»
      const e = endOfMonth(today), w = endOfWeek(today);
      if (e <= w) { e.setTime(w.getTime()); e.setDate(e.getDate() + 1); }
      return { ...back, urgent: 0, due: ymd(e) };
    }
    case "small": return { ...back, urgent: 0, due: null };
    case "done": return { done_at: Date.now(), started_at: null };
  }
  throw new Error("unknown column " + col);
}

// «Срочно» — не больше 3: четвёртую туда не положить, сначала закрой одно.
const URGENT_LIMIT = 3;
const urgentFull = (tasks, today) => tasks.filter(t => columnOf(t, today) === "urgent").length >= URGENT_LIMIT;

// «!позвонить в банк #комп» → срочно, место «комп».
function parseCapture(text) {
  let place = "";
  let title = text.replace(/(^|\s)#(\S+)/g, (m, sp, tag) => {
    const p = PLACE_TAGS[tag.toLowerCase()];
    if (!p) return m;
    place = p;
    return "";
  });
  const urgent = /^\s*!/.test(title) ? 1 : 0;
  title = title.replace(/^\s*!+/, "").replace(/\s+/g, " ").trim();
  return { title, urgent, place };
}

// Быстрое добавление (/quick): текст + выбранная колонка → тело POST /api/tasks.
// «!» в тексте = «Срочно»; при полном срочном задача ложится в «Сегодня» (full = true).
function quickTask(text, col, tasks, today) {
  const { title, urgent, place } = parseCapture(text);
  const want = urgent ? "urgent" : col;
  const full = want === "urgent" && urgentFull(tasks, today);
  const { done_at, ...p } = patchFor(full ? "today" : want, today);
  return { task: { urgent: 0, due: null, ...p, title, place }, full };
}

// Мелочь, сделанная как мелочь (без срока и не срочная).
const isSmallDone = t => !!t.done_at && !t.due && !t.urgent;

function hash(s) { // FNV-1a: детерминированный «случай» без хранения состояния
  let h = 2166136261;
  for (const c of s) h = Math.imul(h ^ c.codePointAt(0), 16777619) >>> 0;
  return h;
}

// «Тройка на сегодня»: одинакова на всех устройствах и стабильна в течение дня.
// tasks — открытые мелочи + мелочи, сделанные сегодня (чтобы сделанная не заменялась новой).
// Записанные сегодня в выбор не попадают, иначе каждая новая мелочь сбивала бы тройку
// (но если старых не хватает — берём и их).
function dailyPicks(tasks, today, n = 3, salt = 0) {
  const start = new Date(today); start.setHours(0, 0, 0, 0);
  const key = t => hash(`${ymd(start)}:${salt}:${t.id}`);
  const old = tasks.filter(t => t.created < start.getTime());
  const pool = old.length >= n ? old : tasks;
  return pool.slice().sort((a, b) => key(a) - key(b) || a.id - b.id).slice(0, n);
}

if (typeof module !== "undefined") module.exports = { PLACES, URGENT_LIMIT, urgentFull, ymd, endOfWeek, endOfMonth, columnOf, patchFor, parseCapture, quickTask, isSmallDone, dailyPicks };
