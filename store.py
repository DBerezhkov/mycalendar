"""Данные: разовые задачи, повторяющиеся серии и их экземпляры. Только stdlib + SQLite.

tasks   — разовые задачи. due = NULL → «Без даты».
series  — повторяющаяся задача: правило (recur.py) + дата начала. Экземпляры не хранятся.
occ     — то, что отличает конкретный экземпляр серии от правила: перенос (date),
          свои название/заметка/напоминание (ov), выполнение (done_at), исключение
          из серии (cancelled), порядок в дне (position). Ключ — (series_id, orig).
«Просроченные», «Без даты», «Выполненные» — выборки, а не отдельные записи.
cal     — чей календарь у задачи/серии: shared (общий), dima, katya. Выборки — по набору календарей.
author  — кто поставил задачу (dima / katya; NULL — старые, считаются Димиными). Только для отображения.
films   — общий список фильмов; who — кто записал (dima / katya), watched_at — когда отмечен просмотренным.
Даты — строки YYYY-MM-DD (календарные, без часового пояса); моменты — epoch ms.
"""
import calendar
import json
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import date, timedelta

from recur import clean_rule, dates

D = date.fromisoformat
DEFAULT_SETTINGS = {
    "theme": "system", "tz": "", "view": "month", "show_done": False, "show_missed": True,
    "morning_on": False, "morning_time": "10:00", "evening_on": False, "evening_time": "21:00",
    "collapsed": {"overdue": False, "nodate": False, "done": True}, "side_width": 25,
}
EXPORT_FORMAT, EXPORT_VERSION = "kanban-export", 1
CALS = ("shared", "dima", "katya")
DEFAULT_CAL = "dima"


class Bad(ValueError):
    """Ошибка во входных данных — отдаётся клиенту как 400."""


def now_ms():
    return time.time() * 1000


def valid_date(s):
    if not (isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s, re.ASCII)):
        return False
    try:
        D(s)
        return True
    except ValueError:
        return False


def valid_time(s):
    return isinstance(s, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s, re.ASCII) is not None


def is_num(v):
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:  # целое больше float
        return False


def cal_sql(cals, col="cal"):
    """Условие «календарь из набора» и его параметры."""
    if not cals or any(c not in CALS for c in cals):
        raise Bad("cal")
    return f"{col} IN ({', '.join('?' * len(cals))})", tuple(cals)


def connect(path):
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


# --- схема и миграция ---

def init(path, today=None):
    with closing(connect(path)) as con, con:
        con.execute("""CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, place TEXT NOT NULL DEFAULT '', due TEXT,
            urgent INTEGER NOT NULL DEFAULT 0, done_at REAL, created REAL NOT NULL)""")
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        for name, ddl in (("started_at", "REAL"), ("steps", "TEXT NOT NULL DEFAULT '[]'"),  # от старой доски
                          ("note", "TEXT NOT NULL DEFAULT ''"), ("remind", "TEXT"), ("position", "REAL"),
                          ("updated", "REAL"), ("uid", "TEXT"), ("legacy", "TEXT"),
                          ("cal", "TEXT NOT NULL DEFAULT 'dima'"), ("author", "TEXT")):
            if name not in cols:
                con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {ddl}")
        con.execute("""CREATE TABLE IF NOT EXISTS series (
            id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE, title TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            start TEXT NOT NULL, rule TEXT NOT NULL, remind TEXT, missed TEXT NOT NULL DEFAULT 'skip',
            position REAL NOT NULL, created REAL NOT NULL, updated REAL NOT NULL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS occ (
            series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE, orig TEXT NOT NULL,
            date TEXT, ov TEXT NOT NULL DEFAULT '{}', done_at REAL, cancelled INTEGER NOT NULL DEFAULT 0,
            position REAL, updated REAL NOT NULL, PRIMARY KEY (series_id, orig))""")
        scols = {r[1] for r in con.execute("PRAGMA table_info(series)")}
        if "cal" not in scols:
            con.execute("ALTER TABLE series ADD COLUMN cal TEXT NOT NULL DEFAULT 'dima'")
        if "author" not in scols:
            con.execute("ALTER TABLE series ADD COLUMN author TEXT")
        con.execute("""CREATE TABLE IF NOT EXISTS films (
            id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE, title TEXT NOT NULL, who TEXT NOT NULL,
            created REAL NOT NULL)""")
        if "watched_at" not in {r[1] for r in con.execute("PRAGMA table_info(films)")}:
            con.execute("ALTER TABLE films ADD COLUMN watched_at REAL")
        con.execute("CREATE TABLE IF NOT EXISTS notif (key TEXT PRIMARY KEY, sent_at REAL, snooze_until REAL)")
        con.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        con.execute("CREATE INDEX IF NOT EXISTS tasks_due ON tasks(due)")
        con.execute("CREATE INDEX IF NOT EXISTS tasks_done ON tasks(done_at)")
        con.execute("CREATE INDEX IF NOT EXISTS occ_date ON occ(date)")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS tasks_uid ON tasks(uid)")
        if get_meta(con, "schema") is None:
            migrate_kanban(con, today or date.today())
            set_meta(con, "schema", "2")


def migrate_kanban(con, today):
    """Задачи старой канбан-доски → новая модель. Ничего не удаляет: старые поля остаются в
    колонках и копией в legacy, поэтому миграцию можно откатить. Выполняется один раз (meta.schema)."""
    t = today.isoformat()
    week_end = today + timedelta(days=7 if today.weekday() == 6 else 6 - today.weekday())
    for r in con.execute("SELECT * FROM tasks WHERE legacy IS NULL").fetchall():
        if r["done_at"]:
            col = "done"
        elif r["urgent"]:
            col = "urgent"
        elif not r["due"]:
            col = "small"
        elif r["due"] <= t:
            col = "today"
        else:
            col = "week" if r["due"] <= week_end.isoformat() else "month"
        due = r["due"]
        if col == "urgent" and not due:
            due = t  # «Срочно» → сегодня
        elif col in ("week", "month"):
            due = None  # примерный срок → «Без даты», точную дату не придумываем (старая — в legacy)
        steps = json.loads(r["steps"] or "[]")
        note = "\n".join(("☑ " if s.get("d") else "☐ ") + s.get("t", "") for s in steps)
        legacy = {"column": col, "due": r["due"], "urgent": r["urgent"], "place": r["place"],
                  "steps": steps, "started_at": r["started_at"]}
        con.execute("UPDATE tasks SET due = ?, note = ?, position = COALESCE(position, created), updated = ?, "
                    "uid = COALESCE(uid, ?), legacy = ? WHERE id = ?",
                    (due, note, now_ms(), uuid.uuid4().hex, json.dumps(legacy, ensure_ascii=False), r["id"]))


def get_meta(con, k):
    r = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return r[0] if r else None


def set_meta(con, k, v):
    con.execute("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, str(v)))


def bump(con):
    """Счётчик изменений: открытые окна видят, что надо перечитать данные."""
    set_meta(con, "version", int(get_meta(con, "version") or 0) + 1)


def version(con):
    return int(get_meta(con, "version") or 0)


# --- проверка входных данных ---

def clean_fields(data, partial):
    if not isinstance(data, dict):
        raise Bad("expected object")
    out = {}
    if "title" in data or not partial:
        t = data.get("title")
        if not isinstance(t, str) or not t.strip() or len(t) > 500:
            raise Bad("title")
        out["title"] = t.strip()
    if "note" in data:
        if not isinstance(data["note"], str) or len(data["note"]) > 10_000:
            raise Bad("note")
        out["note"] = data["note"].strip()
    for k, ok in (("due", valid_date), ("date", valid_date), ("remind", valid_time)):
        if k in data:
            if data[k] is not None and not ok(data[k]):
                raise Bad(k)
            out[k] = data[k]
    for k in ("done_at", "position"):
        if k in data:
            if data[k] is not None and not is_num(data[k]):
                raise Bad(k)
            out[k] = data[k]
    if "missed" in data:
        if data["missed"] not in ("skip", "overdue"):
            raise Bad("missed")
        out["missed"] = data["missed"]
    if "rule" in data:
        out["rule"] = data["rule"]  # проверяется вместе с датой начала
    if "author" in data:
        if data["author"] not in (None, "dima", "katya"):
            raise Bad("author")
        out["author"] = data["author"]
    return out


# --- представление для клиента ---

def task_item(r, today):
    done = r["done_at"] is not None
    state = "done" if done else "overdue" if r["due"] and r["due"] < today else "open"
    return {"key": f"t{r['id']}", "kind": "task", "id": r["id"], "title": r["title"], "note": r["note"],
            "date": r["due"], "remind": r["remind"] if r["due"] else None, "done_at": r["done_at"],
            "position": r["position"] if r["position"] is not None else r["created"], "state": state,
            "author": r["author"]}


def series_dict(s):
    return {"id": s["id"], "uid": s["uid"], "title": s["title"], "note": s["note"], "start": s["start"],
            "rule": json.loads(s["rule"]), "remind": s["remind"], "missed": s["missed"]}


def occ_item(s, orig, ex, today):
    ov = json.loads(ex["ov"]) if ex else {}
    d = (ex["date"] if ex else None) or orig
    done_at = ex["done_at"] if ex else None
    state = ("done" if done_at is not None else
             ("overdue" if s["missed"] == "overdue" else "missed") if d < today else "open")
    pos = ex["position"] if ex and ex["position"] is not None else s["position"]
    return {"key": f"s{s['id']}:{orig}", "kind": "occ", "id": s["id"], "orig": orig,
            "title": ov.get("title", s["title"]), "note": ov.get("note", s["note"]), "date": d,
            "remind": ov.get("remind", s["remind"]), "done_at": done_at, "position": pos, "state": state,
            "author": s["author"]}


def _rule(s):
    return json.loads(s["rule"])


def is_occurrence(s, orig):
    d = D(orig)
    return bool(dates(_rule(s), D(s["start"]), d, d))


def series_items(con, s, lo, hi, today):
    """Экземпляры серии s, которые показываются на датах [lo, hi]: по правилу, с учётом
    переносов (в окно и из окна), исключений и выполненных экземпляров, которых правило
    уже не порождает (история не теряется при смене правила)."""
    exs = {e["orig"]: e for e in con.execute(
        "SELECT * FROM occ WHERE series_id = ? AND ((orig BETWEEN ? AND ?) OR (date BETWEEN ? AND ?))",
        (s["id"], lo, hi, lo, hi))}
    out, seen = [], set()
    for d in dates(_rule(s), D(s["start"]), D(lo), D(hi)):
        o = d.isoformat()
        seen.add(o)
        e = exs.get(o)
        if e and (e["cancelled"] or (e["date"] and not lo <= e["date"] <= hi)):
            continue  # исключён или перенесён за пределы окна
        out.append(occ_item(s, o, e, today))
    for o, e in exs.items():
        if o in seen or e["cancelled"]:
            continue
        shown = e["date"] or o
        if not lo <= shown <= hi:
            continue
        if e["done_at"] is not None or (e["date"] and is_occurrence(s, o)):
            out.append(occ_item(s, o, e, today))
    return out


def view(con, lo, hi, today, day0=None, cals=(DEFAULT_CAL,)):
    """Всё для экрана: задачи в окне дат календаря + «Просроченные» + «Без даты» (календари cals)."""
    c, cp = cal_sql(cals)
    items = [task_item(r, today) for r in con.execute(
        f"SELECT * FROM tasks WHERE due BETWEEN ? AND ? AND {c}", (lo, hi) + cp)]
    overdue = [task_item(r, today) for r in con.execute(
        f"SELECT * FROM tasks WHERE done_at IS NULL AND due < ? AND {c} ORDER BY due, position", (today,) + cp)]
    # выполненные сегодня (done_at >= day0 — начало дня у клиента) остаются на месте, зелёными, до завтра
    nodate = [task_item(r, today) for r in con.execute(
        f"SELECT * FROM tasks WHERE due IS NULL AND (done_at IS NULL OR done_at >= ?) AND {c} ORDER BY position, id",
        (day0 if day0 is not None else float("inf"),) + cp)]
    series = {}
    for s in con.execute(f"SELECT * FROM series WHERE {c}", cp).fetchall():
        series[s["id"]] = series_dict(s)
        items += series_items(con, s, lo, hi, today)
        if s["missed"] == "overdue" and s["start"] < today:
            first = min([s["start"]] + [r[0] for r in con.execute(
                "SELECT date FROM occ WHERE series_id = ? AND date IS NOT NULL", (s["id"],))])
            yesterday = (D(today) - timedelta(days=1)).isoformat()
            overdue += [i for i in series_items(con, s, first, yesterday, today) if i["state"] == "overdue"]
    overdue.sort(key=lambda i: (i["date"], i["position"]))
    return {"items": items, "overdue": overdue, "nodate": nodate, "series": series, "version": version(con)}


def done_list(con, before, limit, today, cals=(DEFAULT_CAL,)):
    """История выполненного, новые сверху, частями: before — done_at последнего показанного."""
    c, cp = cal_sql(cals)
    sc, _ = cal_sql(cals, "series.cal")
    tasks = [task_item(r, today) for r in con.execute(
        f"SELECT * FROM tasks WHERE done_at IS NOT NULL AND done_at < ? AND {c} ORDER BY done_at DESC LIMIT ?",
        (before,) + cp + (limit,))]
    occs = []
    for e in con.execute("SELECT occ.*, series.id AS sid FROM occ JOIN series ON series.id = occ.series_id "
                         f"WHERE occ.done_at IS NOT NULL AND occ.done_at < ? AND occ.cancelled = 0 AND {sc} "
                         "ORDER BY occ.done_at DESC LIMIT ?", (before,) + cp + (limit,)).fetchall():
        s = con.execute("SELECT * FROM series WHERE id = ?", (e["sid"],)).fetchone()
        occs.append(occ_item(s, e["orig"], e, today) | {"rec": True})
    out = sorted(tasks + occs, key=lambda i: -i["done_at"])[:limit]
    return {"items": out, "more": len(tasks) + len(occs) > limit or len(out) == limit}


def count_done_since(con, since, cals=(DEFAULT_CAL,)):
    c, cp = cal_sql(cals)
    sc, _ = cal_sql(cals, "series.cal")
    a = con.execute(f"SELECT COUNT(*) FROM tasks WHERE done_at >= ? AND {c}", (since,) + cp).fetchone()[0]
    b = con.execute("SELECT COUNT(*) FROM occ JOIN series ON series.id = occ.series_id "
                    f"WHERE occ.done_at >= ? AND occ.cancelled = 0 AND {sc}", (since,) + cp).fetchone()[0]
    return a + b


def search(con, q, today, limit=100, cals=(DEFAULT_CAL,)):
    """Поиск по названию и заметке без учёта регистра (в том числе кириллицы).
    Серия показывается один раз — с ближайшим экземпляром, а не каждой датой."""
    q = q.casefold().strip()
    if not q:
        return []
    hit = lambda *xs: any(q in (x or "").casefold() for x in xs)
    c, cp = cal_sql(cals)
    out = [task_item(r, today) for r in con.execute(f"SELECT * FROM tasks WHERE {c}", cp) if hit(r["title"], r["note"])]
    for s in con.execute(f"SELECT * FROM series WHERE {c}", cp).fetchall():
        if hit(s["title"], s["note"]):
            r = _rule(s)
            horizon = D(max(today, s["start"])) + timedelta(days=800 * r.get("interval", 1))
            nxt = next(iter(dates(r, D(s["start"]), D(max(today, s["start"])), horizon)), None)
            item = occ_item(s, nxt.isoformat(), None, today) if nxt else occ_item(s, s["start"], None, today)
            out.append(item | {"rec": True, "series_hit": True, "ended": nxt is None})
        for e in con.execute("SELECT * FROM occ WHERE series_id = ? AND ov != '{}' AND cancelled = 0", (s["id"],)):
            ov = json.loads(e["ov"])
            if hit(ov.get("title"), ov.get("note")) and not hit(s["title"], s["note"]):
                out.append(occ_item(s, e["orig"], e, today) | {"rec": True})
    out.sort(key=lambda i: (i["done_at"] is not None, i["date"] or "9999", i["title"].casefold()))
    return out[:limit]


# --- изменения: разовые задачи ---

def get_task(con, tid):
    r = con.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
    if not r:
        raise LookupError
    return r


def create(con, data, today, cal=DEFAULT_CAL):
    cal_sql((cal,))  # проверка
    f = clean_fields(data, partial=False)
    if f.get("rule") is not None:
        return create_series(con, f, today, cal=cal)
    f.pop("rule", None)
    t = now_ms()
    due = f.get("due")
    row = {"title": f["title"], "note": f.get("note", ""), "due": due, "remind": f.get("remind") if due else None,
           "done_at": f.get("done_at"), "position": f.get("position", t), "created": t, "updated": t,
           "uid": uuid.uuid4().hex, "cal": cal, "author": f.get("author")}
    cur = con.execute(f"INSERT INTO tasks ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    bump(con)
    return task_item(get_task(con, cur.lastrowid), today)


def update_task(con, tid, data, today):
    r = get_task(con, tid)
    f = clean_fields(data, partial=True)
    if f.get("rule") is not None:  # разовая → повторяющаяся
        start = f.get("due", r["due"])
        if not start:
            raise Bad("rule needs date")
        base = {"title": r["title"], "note": r["note"], "remind": r["remind"], "position": r["position"],
                "author": r["author"]}
        item = create_series(con, base | {k: v for k, v in f.items() if k in ("title", "note", "remind", "missed", "rule")}
                             | {"due": start}, today, cal=r["cal"])
        if r["done_at"] is not None:
            upsert_occ(con, item["id"], start, {"done_at": r["done_at"]})
        con.execute("DELETE FROM tasks WHERE id = ?", (tid,))
        return item
    f.pop("rule", None)
    f.pop("missed", None)
    f.pop("date", None)
    f.pop("author", None)  # автор не меняется
    if "due" in f and f["due"] is None:
        f["remind"] = None  # без даты напоминать не о чем
    if f:
        f["updated"] = now_ms()
        con.execute(f"UPDATE tasks SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), tid))
        bump(con)
    return task_item(get_task(con, tid), today)


def delete_task(con, tid):
    if not con.execute("DELETE FROM tasks WHERE id = ?", (tid,)).rowcount:
        raise LookupError
    bump(con)


# --- изменения: серии ---

def get_series(con, sid):
    s = con.execute("SELECT * FROM series WHERE id = ?", (sid,)).fetchone()
    if not s:
        raise LookupError
    return s


def create_series(con, f, today, uid=None, cal=DEFAULT_CAL):
    start = f.get("due") or f.get("start")
    if not valid_date(start):
        raise Bad("rule needs date")
    rule = clean_rule(f["rule"], D(start))
    if not rule:
        raise Bad("rule")
    t = now_ms()
    row = {"uid": uid or uuid.uuid4().hex, "title": f["title"], "note": f.get("note") or "", "start": start,
           "rule": json.dumps(rule), "remind": f.get("remind"), "missed": f.get("missed", "skip"),
           "position": f.get("position") if f.get("position") is not None else t, "created": t, "updated": t,
           "cal": cal, "author": f.get("author")}
    cur = con.execute(f"INSERT INTO series ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    bump(con)
    s = get_series(con, cur.lastrowid)
    first = next(iter(dates(rule, D(start), D(start), D(start) + timedelta(days=3700))), D(start))
    return occ_item(s, first.isoformat(), None, today) | {"series": series_dict(s)}


def upsert_occ(con, sid, orig, changes):
    """Записать отличие экземпляра от правила. changes: date, done_at, position, cancelled, ov (dict-слияние)."""
    e = con.execute("SELECT * FROM occ WHERE series_id = ? AND orig = ?", (sid, orig)).fetchone()
    ov = json.loads(e["ov"]) if e else {}
    ov.update(changes.pop("ov", {}))
    row = {"date": e["date"] if e else None, "done_at": e["done_at"] if e else None,
           "cancelled": e["cancelled"] if e else 0, "position": e["position"] if e else None} | changes
    if row["date"] == orig:
        row["date"] = None
    con.execute("INSERT INTO occ (series_id, orig, date, ov, done_at, cancelled, position, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(series_id, orig) DO UPDATE SET date = excluded.date, "
                "ov = excluded.ov, done_at = excluded.done_at, cancelled = excluded.cancelled, "
                "position = excluded.position, updated = excluded.updated",
                (sid, orig, row["date"], json.dumps(ov, ensure_ascii=False), row["done_at"], row["cancelled"],
                 row["position"], now_ms()))
    bump(con)


def _check_orig(con, s, orig):
    if not valid_date(orig):
        raise Bad("orig")
    e = con.execute("SELECT 1 FROM occ WHERE series_id = ? AND orig = ?", (s["id"], orig)).fetchone()
    if not e and not is_occurrence(s, orig):
        raise Bad("orig")


def _count_before(s, d):
    return len(dates(_rule(s), D(s["start"]), D(s["start"]), d - timedelta(days=1)))


def _end_before(con, s, orig):
    """Закончить серию перед orig: прошлое и его отметки остаются как были."""
    rule = _rule(s)
    if rule.get("count") is not None:
        rule["count"] = _count_before(s, D(orig))
        if rule["count"] == 0:
            raise Bad("empty")
    else:
        end = (D(orig) - timedelta(days=1)).isoformat()
        rule["until"] = min(rule["until"], end) if rule.get("until") else end
    con.execute("UPDATE series SET rule = ?, updated = ? WHERE id = ?", (json.dumps(rule), now_ms(), s["id"]))


def _shift_rule(rule, delta, new_start):
    """Перенос всей серии на delta дней: дни недели и «N-й день недели» сдвигаются вместе с ней."""
    r = dict(rule)
    if r["freq"] == "week":
        r["days"] = sorted({(d + delta) % 7 for d in r["days"]})
    if r["freq"] == "month" and r.get("monthly") == "last" and delta:
        r["monthly"] = "day"  # сдвинутый «последний день» — уже не последний: повторять в то же число
    if r["freq"] == "month" and r.get("monthly") == "nth":
        r["wd"] = new_start.weekday()
        last = new_start.day + 7 > calendar.monthrange(new_start.year, new_start.month)[1]
        r["nth"] = -1 if last else (new_start.day - 1) // 7 + 1
    if r.get("until") and delta:
        r["until"] = (D(r["until"]) + timedelta(days=delta)).isoformat()
    return r


def update_series(con, sid, orig, scope, data, today):
    """Изменить экземпляр orig серии sid: scope one — только его, following — его и дальше
    (серия разрезается, история до него остаётся в старой), all — всю серию."""
    s = get_series(con, sid)
    _check_orig(con, s, orig)
    f = clean_fields(data, partial=True)
    if scope == "one" or set(f) <= {"done_at", "position"}:  # выполнение и порядок — всегда только экземпляр
        if "rule" in f or "missed" in f:
            raise Bad("scope")
        ch = {k: f[k] for k in ("done_at", "position") if k in f}
        if "date" in f or "due" in f:
            nd = f.get("date", f.get("due"))
            if nd is None:
                raise Bad("date")  # убрать дату у экземпляра — через detach
            ch["date"] = nd
        ov = {k: f[k] for k in ("title", "note", "remind") if k in f}
        if ov:
            ch["ov"] = ov
        upsert_occ(con, sid, orig, ch)
        e = con.execute("SELECT * FROM occ WHERE series_id = ? AND orig = ?", (sid, orig)).fetchone()
        return occ_item(get_series(con, sid), orig, e, today)
    if scope not in ("all", "following"):
        raise Bad("scope")

    nd = f.get("date", f.get("due"))
    if "rule" in f and f["rule"] is None or ("date" in f or "due" in f) and nd is None:
        # «Не повторять» / «Без даты»: серия заканчивается, этот экземпляр становится разовой задачей
        e = con.execute("SELECT * FROM occ WHERE series_id = ? AND orig = ?", (sid, orig)).fetchone()
        cur = occ_item(s, orig, e, today)
        whole = orig == s["start"] or (_rule(s).get("count") is not None and _count_before(s, D(orig)) == 0)
        later = "" if whole else "AND orig > ?"
        # выполненные экземпляры, которые иначе исчезли бы вместе с серией, становятся разовыми задачами
        for x in con.execute(f"SELECT * FROM occ WHERE series_id = ? AND orig != ? AND done_at IS NOT NULL "
                             f"AND cancelled = 0 {later}", (sid, orig) + (() if whole else (orig,))).fetchall():
            xi = occ_item(s, x["orig"], x, today)
            create(con, {"title": xi["title"], "note": xi["note"], "due": xi["date"], "done_at": xi["done_at"],
                         "author": s["author"]}, today, s["cal"])
        if whole:
            con.execute("DELETE FROM series WHERE id = ?", (sid,))
        else:
            _end_before(con, s, orig)
            con.execute("DELETE FROM occ WHERE series_id = ? AND orig >= ?", (sid, orig))
        return create(con, {"title": f.get("title", cur["title"]), "note": f.get("note", cur["note"]),
                            "due": nd if ("date" in f or "due" in f) else cur["date"],
                            "remind": f.get("remind", cur["remind"]), "done_at": cur["done_at"], "author": s["author"]},
                      today, s["cal"])

    delta = (D(nd) - D(orig)).days if nd else 0
    split = scope == "following" and orig > s["start"]
    new_start = D(orig if split else s["start"]) + timedelta(days=delta)
    rule = f["rule"] if "rule" in f else _shift_rule(_rule(s), delta, new_start)
    rule = clean_rule(rule, new_start)
    if not rule:
        raise Bad("rule")
    fields = {k: f[k] for k in ("title", "note", "remind", "missed") if k in f}
    if not split:
        con.execute(f"UPDATE series SET start = ?, rule = ?, updated = ?{''.join(f', {k} = ?' for k in fields)} "
                    "WHERE id = ?", (new_start.isoformat(), json.dumps(rule), now_ms(), *fields.values(), sid))
        if delta:  # экземпляры переезжают вместе с серией
            order = "DESC" if delta > 0 else "ASC"  # чтобы новые ключи не столкнулись со старыми
            for e in con.execute(f"SELECT orig FROM occ WHERE series_id = ? ORDER BY orig {order}", (sid,)).fetchall():
                o2 = (D(e["orig"]) + timedelta(days=delta)).isoformat()
                con.execute("UPDATE occ SET orig = ? WHERE series_id = ? AND orig = ?", (o2, sid, e["orig"]))
        _drop_overrides(con, sid, (D(orig) + timedelta(days=delta)).isoformat(), fields)
        bump(con)
        e = con.execute("SELECT * FROM occ WHERE series_id = ? AND orig = ?",
                        (sid, (D(orig) + timedelta(days=delta)).isoformat())).fetchone()
        s2 = get_series(con, sid)
        return occ_item(s2, (D(orig) + timedelta(days=delta)).isoformat(), e, today) | {"series": series_dict(s2)}

    # following: старая серия заканчивается перед orig, новая начинается с orig (+ сдвиг)
    old_rule = _rule(s)
    if "rule" not in f and old_rule.get("count") is not None:
        rule["count"] = old_rule["count"] - _count_before(s, D(orig))
    _end_before(con, s, orig)
    base = {"title": s["title"], "note": s["note"], "remind": s["remind"], "missed": s["missed"],
            "position": s["position"], "author": s["author"]} | fields
    item = create_series(con, base | {"due": new_start.isoformat(), "rule": rule}, today, cal=s["cal"])
    con.execute("UPDATE occ SET series_id = ?, orig = date(orig, ?) WHERE series_id = ? AND orig >= ?",
                (item["id"], f"{delta:+d} days", sid, orig))
    if not delta:  # те же даты под новой серией — уже показанные напоминания не повторяются
        pre = f"s{sid}:"
        for (k,) in con.execute("SELECT key FROM notif WHERE key LIKE ?", (pre + "%",)).fetchall():
            if k[len(pre):len(pre) + 10] >= orig:
                con.execute("UPDATE OR IGNORE notif SET key = ? WHERE key = ?", (f"s{item['id']}:" + k[len(pre):], k))
    _drop_overrides(con, item["id"], new_start.isoformat(), fields)
    bump(con)
    return item


def _drop_overrides(con, sid, orig, fields):
    """Правка «все»/«эта и последующие» задаёт значения серии; у самого редактируемого экземпляра
    его прежние собственные значения этих полей больше не должны их перекрывать."""
    e = con.execute("SELECT ov FROM occ WHERE series_id = ? AND orig = ?", (sid, orig)).fetchone()
    if not e:
        return
    ov = json.loads(e["ov"])
    if any(k in ov for k in fields):
        ov = {k: v for k, v in ov.items() if k not in fields}
        con.execute("UPDATE occ SET ov = ? WHERE series_id = ? AND orig = ?", (json.dumps(ov, ensure_ascii=False), sid, orig))


def delete_series(con, sid, orig, scope):
    s = get_series(con, sid)
    if scope == "all":
        con.execute("DELETE FROM series WHERE id = ?", (sid,))
    elif scope == "one":
        _check_orig(con, s, orig)
        upsert_occ(con, sid, orig, {"cancelled": 1})
    elif scope == "following":
        _check_orig(con, s, orig)
        if orig <= s["start"] or (_rule(s).get("count") is not None and _count_before(s, D(orig)) == 0):
            con.execute("DELETE FROM series WHERE id = ?", (sid,))
        else:
            _end_before(con, s, orig)
            con.execute("DELETE FROM occ WHERE series_id = ? AND orig >= ? AND done_at IS NULL", (sid, orig))
    else:
        raise Bad("scope")
    bump(con)


def detach(con, sid, orig, today, position=None):
    """Экземпляр → самостоятельная задача без даты; в серии он исключается."""
    s = get_series(con, sid)
    _check_orig(con, s, orig)
    e = con.execute("SELECT * FROM occ WHERE series_id = ? AND orig = ?", (sid, orig)).fetchone()
    cur = occ_item(s, orig, e, today)
    upsert_occ(con, sid, orig, {"cancelled": 1})
    data = {"title": cur["title"], "note": cur["note"], "done_at": cur["done_at"], "author": s["author"]}
    if position is not None:
        data["position"] = position
    return create(con, data, today, s["cal"])


# --- фильмы ---

def clean_film(data):
    if not isinstance(data, dict):
        raise Bad("expected object")
    t = data.get("title")
    if not isinstance(t, str) or not t.strip() or len(t) > 300:
        raise Bad("title")
    if data.get("who") not in ("dima", "katya"):
        raise Bad("who")
    if "uid" in data and not (isinstance(data["uid"], str) and re.fullmatch(r"[0-9a-f]{32}", data["uid"])):
        raise Bad("uid")
    return t.strip(), data["who"]


FILM_COLS = "id, title, who, created, watched_at"


def films(con):
    return [dict(r) for r in con.execute(f"SELECT {FILM_COLS} FROM films ORDER BY created, id")]


def add_film(con, data):
    title, who = clean_film(data)
    cur = con.execute("INSERT INTO films (uid, title, who, created) VALUES (?, ?, ?, ?)",
                      (uuid.uuid4().hex, title, who, now_ms()))
    bump(con)
    return dict(con.execute(f"SELECT {FILM_COLS} FROM films WHERE id = ?", (cur.lastrowid,)).fetchone())


def set_watched(con, fid, data):
    if not (isinstance(data, dict) and isinstance(data.get("watched"), bool)):
        raise Bad("watched")
    if not con.execute("UPDATE films SET watched_at = ? WHERE id = ?",
                       (now_ms() if data["watched"] else None, fid)).rowcount:
        raise LookupError
    bump(con)
    return dict(con.execute(f"SELECT {FILM_COLS} FROM films WHERE id = ?", (fid,)).fetchone())


def delete_film(con, fid):
    if not con.execute("DELETE FROM films WHERE id = ?", (fid,)).rowcount:
        raise LookupError
    bump(con)


# --- настройки ---

def get_settings(con):
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    for r in con.execute("SELECT k, v FROM settings"):
        if r["k"] in out:
            out[r["k"]] = json.loads(r["v"])
    out["theme"] = {"light": "bitrix", "dark": "darcula"}.get(out["theme"], out["theme"])  # прежние темы убраны
    return out


def put_settings(con, data):
    if not isinstance(data, dict):
        raise Bad("expected object")
    for k, v in data.items():
        d = DEFAULT_SETTINGS.get(k)
        if d is None or type(v) is not type(d):
            raise Bad(k)
        if k.endswith("_time") and not valid_time(v):
            raise Bad(k)
        if k == "theme" and v not in ("system", "bitrix", "darcula") or k == "view" and v not in ("month", "week", "day"):
            raise Bad(k)
        if k == "collapsed" and not all(isinstance(x, bool) for x in v.values()):
            raise Bad(k)
        if k == "side_width" and not 15 <= v <= 50:
            raise Bad(k)
        if k == "tz" and len(v) > 64:
            raise Bad(k)
        con.execute("INSERT INTO settings (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (k, json.dumps(v, ensure_ascii=False)))
    bump(con)
    return get_settings(con)


# --- напоминания ---

def reminders(con, lo, hi, today, cals=(DEFAULT_CAL, "shared")):
    """Невыполненные задачи и экземпляры с напоминанием на датах [lo, hi] + что по ним уже отправлено."""
    v = view(con, lo, hi, today, cals=cals)
    out = []
    for i in v["items"]:
        if i["remind"] and i["done_at"] is None and i["date"]:
            key = f"{i['key']}@{i['date']}T{i['remind']}"  # другое время — другой ключ: старое не сработает
            n = con.execute("SELECT * FROM notif WHERE key = ?", (key,)).fetchone()
            out.append({k: i[k] for k in ("key", "kind", "id", "title", "date", "remind")} | {
                "orig": i.get("orig"), "nkey": key, "sent_at": n["sent_at"] if n else None,
                "snooze_until": n["snooze_until"] if n else None})
    return out


def mark_notified(con, key, sent_at=None, snooze_until=None):
    if not isinstance(key, str) or not 0 < len(key) <= 200:
        raise Bad("key")
    for v in (sent_at, snooze_until):
        if v is not None and not is_num(v):
            raise Bad("time")
    con.execute("INSERT INTO notif (key, sent_at, snooze_until) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                "sent_at = COALESCE(excluded.sent_at, notif.sent_at), snooze_until = excluded.snooze_until",
                (key, sent_at, snooze_until))


def sent_keys(con, keys):
    """Какие из служебных ключей (утренняя/вечерняя сводка за день) уже отправлены."""
    q = f"SELECT key FROM notif WHERE sent_at IS NOT NULL AND key IN ({', '.join('?' * len(keys))})"
    return [r[0] for r in con.execute(q, keys)]


def summary(con, today, cals=(DEFAULT_CAL, "shared")):
    v = view(con, today, today, today, cals=cals)
    mine = [i for i in v["items"] if i["date"] == today]
    return {"planned": len(mine), "done": sum(i["done_at"] is not None for i in mine), "overdue": len(v["overdue"])}


# --- экспорт / импорт / резервные копии ---

def export(con):
    rows = lambda sql: [dict(r) for r in con.execute(sql)]
    tasks = rows("SELECT uid, title, note, due, remind, done_at, position, created, updated, legacy, cal, author FROM tasks")
    series = rows("SELECT uid, title, note, start, rule, remind, missed, position, created, updated, cal, author FROM series")
    for s in series:
        s["rule"] = json.loads(s["rule"])
    occ = rows("SELECT series.uid AS series_uid, occ.orig, occ.date, occ.ov, occ.done_at, occ.cancelled, occ.position, occ.updated "
               "FROM occ JOIN series ON series.id = occ.series_id")
    for o in occ:
        o["ov"] = json.loads(o["ov"])
    return {"format": EXPORT_FORMAT, "version": EXPORT_VERSION, "exported_at": now_ms(),
            "tasks": tasks, "series": series, "occ": occ, "settings": get_settings(con),
            "films": rows("SELECT uid, title, who, created, watched_at FROM films")}


def _check_export(data):
    if not (isinstance(data, dict) and data.get("format") == EXPORT_FORMAT):
        raise Bad("not an export file")
    if data.get("version") != EXPORT_VERSION:
        raise Bad("unsupported version")
    for k in ("tasks", "series", "occ"):
        if not isinstance(data.get(k), list):
            raise Bad(k)
    if not isinstance(data.get("films", []), list):
        raise Bad("films")
    for x in data["tasks"] + data["series"]:
        if x.get("cal", DEFAULT_CAL) not in CALS:
            raise Bad("cal")
        if x.get("author") not in (None, "dima", "katya"):
            raise Bad("author")
    for fm in data.get("films", []):
        clean_film(fm)
    uid_ok = lambda u: isinstance(u, str) and re.fullmatch(r"[0-9a-f]{32}", u)
    for t in data["tasks"]:
        clean_fields({k: t.get(k) for k in ("title", "note", "due", "remind", "done_at", "position")}, partial=False)
        if not uid_ok(t.get("uid")):
            raise Bad("uid")
    for s in data["series"]:
        clean_fields({k: s.get(k) for k in ("title", "note", "remind", "missed", "position")}, partial=False)
        if not (uid_ok(s.get("uid")) and valid_date(s.get("start")) and clean_rule(s.get("rule"), D(s["start"]))):
            raise Bad("series")
    uids = {s["uid"] for s in data["series"]}
    for o in data["occ"]:
        if not (o.get("series_uid") in uids and valid_date(o.get("orig")) and (o.get("date") is None or valid_date(o["date"]))
                and isinstance(o.get("ov"), dict) and (o.get("done_at") is None or is_num(o["done_at"]))):
            raise Bad("occ")


def import_data(con, data, mode):
    """mode merge — добавить то, чего нет (по uid); replace — заменить всё. Сначала полная проверка,
    потом запись в одной транзакции: кривой файл ничего не портит."""
    if mode not in ("merge", "replace"):
        raise Bad("mode")
    _check_export(data)
    if mode == "replace":
        con.execute("DELETE FROM occ")
        con.execute("DELETE FROM series")
        con.execute("DELETE FROM tasks")
        con.execute("DELETE FROM notif")
        con.execute("DELETE FROM films")
    added = 0
    for t in data["tasks"]:
        if con.execute("SELECT 1 FROM tasks WHERE uid = ?", (t["uid"],)).fetchone():
            continue
        con.execute("INSERT INTO tasks (uid, title, note, due, remind, done_at, position, created, updated, legacy, cal, author) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (t["uid"], t["title"].strip(), t.get("note") or "", t.get("due"), t.get("remind"), t.get("done_at"),
                     t.get("position") or now_ms(), t.get("created") or now_ms(), t.get("updated") or now_ms(),
                     t.get("legacy") if isinstance(t.get("legacy"), str) else None, t.get("cal", DEFAULT_CAL),
                     t.get("author")))
        added += 1
    sid = {}
    for s in data["series"]:
        r = con.execute("SELECT id FROM series WHERE uid = ?", (s["uid"],)).fetchone()
        if r:
            sid[s["uid"]] = r[0]
            continue
        con.execute("INSERT INTO series (uid, title, note, start, rule, remind, missed, position, created, updated, cal, author) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (s["uid"], s["title"].strip(), s.get("note") or "", s["start"],
                     json.dumps(clean_rule(s["rule"], D(s["start"]))), s.get("remind"), s.get("missed") or "skip",
                     s.get("position") or now_ms(), s.get("created") or now_ms(), s.get("updated") or now_ms(),
                     s.get("cal", DEFAULT_CAL), s.get("author")))
        sid[s["uid"]] = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        added += 1
    for o in data["occ"]:
        con.execute("INSERT OR IGNORE INTO occ (series_id, orig, date, ov, done_at, cancelled, position, updated) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (sid[o["series_uid"]], o["orig"], o.get("date"), json.dumps(o["ov"], ensure_ascii=False),
                     o.get("done_at"), 1 if o.get("cancelled") else 0, o.get("position"), o.get("updated") or now_ms()))
    for fm in data.get("films", []):
        if not con.execute("SELECT 1 FROM films WHERE uid = ?", (fm["uid"],)).fetchone():
            w = fm.get("watched_at")
            con.execute("INSERT INTO films (uid, title, who, created, watched_at) VALUES (?, ?, ?, ?, ?)",
                        (fm["uid"], fm["title"].strip(), fm["who"], fm.get("created") or now_ms(), w if is_num(w) else None))
            added += 1
    if isinstance(data.get("settings"), dict):
        try:
            put_settings(con, {k: v for k, v in data["settings"].items() if k in DEFAULT_SETTINGS})
        except Bad:
            pass  # настройки — не повод отказать в импорте задач
    bump(con)
    return {"added": added}


def backup(db_path, dest):
    """Копия базы; оборванная на середине не выдаёт себя за готовую (сначала .part, потом переименование)."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    with closing(sqlite3.connect(db_path, timeout=10)) as src, closing(sqlite3.connect(part)) as dst:
        src.backup(dst)
    os.replace(part, dest)


def daily_backup(db_path, folder, today, keep=7):
    """Раз в день копия базы; хранится keep последних."""
    dest = os.path.join(folder, f"daily-{today}.db")
    if not os.path.exists(dest):
        backup(db_path, dest)
    old = sorted(f for f in os.listdir(folder) if re.fullmatch(r"daily-\d{4}-\d{2}-\d{2}\.db", f))
    for f in old[:-keep]:
        os.remove(os.path.join(folder, f))
    return dest
