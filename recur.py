"""Повторяющиеся задачи: подмножество RRULE (RFC 5545) без зависимостей.

Правило — dict:
  freq      "day" | "week" | "month" | "year"
  interval  каждые N периодов (>= 1)
  days      для week: дни недели 0=пн … 6=вс
  monthly   для month: "day" (число даты начала; в коротких месяцах пропуск),
            "last" (последний день месяца), "nth" (nth-й wd месяца, nth=-1 — последний)
  until     "YYYY-MM-DD" включительно, или count — сколько раз всего (от начала серии)
Экземпляры не хранятся: даты считаются для нужного окна.
"""
import calendar
import re
from datetime import date, timedelta

FREQS = ("day", "week", "month", "year")
MAX_STEPS = 200_000  # страховка от бесконечного цикла


def _valid_date(s):
    if not (isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s, re.ASCII)):
        return False
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _pos_int(v, hi):
    return _int(v, 1, hi)


def clean_rule(r, start):
    """Проверить правило и дополнить умолчаниями от даты начала. None — правило негодное."""
    if not isinstance(r, dict) or r.get("freq") not in FREQS:
        return None
    out = {"freq": r["freq"], "interval": r.get("interval", 1)}
    if not _pos_int(out["interval"], 999):
        return None
    if out["freq"] == "week":
        days = r.get("days", [start.weekday()])
        if not (isinstance(days, list) and days and all(_int(d, 0, 6) for d in days)):
            return None
        out["days"] = sorted(set(days))
    if out["freq"] == "month":
        mode = r.get("monthly", "day")
        if mode not in ("day", "last", "nth"):
            return None
        out["monthly"] = mode
        if mode == "nth":
            last = start.day + 7 > calendar.monthrange(start.year, start.month)[1]
            nth, wd = r.get("nth", -1 if last else (start.day - 1) // 7 + 1), r.get("wd", start.weekday())
            if not ((_int(nth, -1, -1) or _pos_int(nth, 4)) and _int(wd, 0, 6)):
                return None
            out["nth"], out["wd"] = nth, wd
    until, count = r.get("until"), r.get("count")
    if until is not None and not _valid_date(until):
        return None
    if count is not None and not _pos_int(count, 10_000):
        return None
    if until is not None and count is not None:
        return None
    out["until"], out["count"] = until, count
    return out


def _add_months(y, m, k):
    t = y * 12 + (m - 1) + k
    return t // 12, t % 12 + 1


def _nth_weekday(y, m, nth, wd):
    if nth == -1:
        last = calendar.monthrange(y, m)[1]
        d = date(y, m, last)
        return d - timedelta(days=(d.weekday() - wd) % 7)
    first = date(y, m, 1)
    d = first + timedelta(days=(wd - first.weekday()) % 7 + 7 * (nth - 1))
    return d if d.month == m else None


def _period(rule, start, p):
    """Даты-кандидаты p-го периода от начала серии (по возрастанию) и первый день периода."""
    f = rule["freq"]
    if f == "day":
        d = start + timedelta(days=p)
        return [d], d
    if f == "week":
        mon = start - timedelta(days=start.weekday()) + timedelta(weeks=p)
        return [mon + timedelta(days=d) for d in rule["days"]], mon
    if f == "month":
        y, m = _add_months(start.year, start.month, p)
        mode = rule["monthly"]
        if mode == "last":
            d = date(y, m, calendar.monthrange(y, m)[1])
        elif mode == "nth":
            d = _nth_weekday(y, m, rule["nth"], rule["wd"])
        else:
            d = date(y, m, start.day) if start.day <= calendar.monthrange(y, m)[1] else None
        return ([d] if d else []), date(y, m, 1)
    y = start.year + p  # year: 29 февраля — только в високосные годы
    ok = not (start.month == 2 and start.day == 29) or calendar.isleap(y)
    return ([date(y, start.month, start.day)] if ok else []), date(y, 1, 1)


def _periods_between(rule, start, d):
    f = rule["freq"]
    if f == "day":
        return (d - start).days
    if f == "week":
        return ((d - timedelta(days=d.weekday())) - (start - timedelta(days=start.weekday()))).days // 7
    if f == "month":
        return (d.year - start.year) * 12 + d.month - start.month
    return d.year - start.year


def dates(rule, start, lo, hi):
    """Даты экземпляров в окне [lo, hi] включительно."""
    until = date.fromisoformat(rule["until"]) if rule.get("until") else None
    count, step = rule.get("count"), rule.get("interval", 1)
    p = 0
    if count is None and lo > start:  # без count можно прыгнуть сразу к окну
        p = max(0, _periods_between(rule, start, lo) // step * step - step)
    n, out = 0, []
    for _ in range(MAX_STEPS):
        cands, first = _period(rule, start, p)
        if first > hi or (until and first > until):
            break
        for d in cands:
            if d < start:
                continue
            if (until and d > until) or d > hi:
                return out
            n += 1
            if count is not None and n > count:
                return out
            if d >= lo:
                out.append(d)
        p += step
    return out
