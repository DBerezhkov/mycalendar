#!/usr/bin/env python3
"""Системные уведомления о задачах (Linux Mint / любой рабочий стол с notify-send).

Работает отдельно от браузера: user systemd-сервис kanban-notify. Раз в 30 секунд спрашивает
сервер, какие напоминания на вчера–завтра, и показывает те, чьё время пришло. Что уже отправлено,
хранится на сервере (таблица notif), поэтому перезапуск не даёт дублей. После сна показывает
пропущенное за последние 12 часов; если таких много — одним уведомлением.

Адрес сервера — ~/.config/kanban-quick/url (как у значка), пароль, если есть, — ~/.config/kanban-quick/password.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

CONF = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "kanban-quick")
APP = "Задачи"
CATCH_UP = 12 * 3600 * 1000  # пропущенное во сне показываем, если прошло не больше 12 ч
BATCH = 3                    # столько и больше пропущенных — одним уведомлением
POLL = 30


def read_conf(name, default=""):
    try:
        with open(os.path.join(CONF, name)) as f:
            return f.readline().strip().rstrip("/") or default
    except OSError:
        return default


def zone(tz):
    try:
        return ZoneInfo(tz) if tz else None
    except Exception:
        return None


def at_ms(day, hhmm, tz):
    """Момент «day hh:mm» в поясе tz (None — системный) в epoch ms; летнее время учитывает zoneinfo."""
    h, m = map(int, hhmm.split(":"))
    d = date.fromisoformat(day)
    dt = datetime(d.year, d.month, d.day, h, m, tzinfo=tz) if tz else datetime(d.year, d.month, d.day, h, m).astimezone()
    return dt.timestamp() * 1000


def due(items, now, tz):
    """Напоминания, которые пора показать: время (или конец отсрочки) наступило, ещё не показаны
    после него, и не старее CATCH_UP."""
    out = []
    for i in items:
        when = i["snooze_until"] or at_ms(i["date"], i["remind"], tz)
        shown = i["sent_at"] is not None and (i["snooze_until"] is None or i["sent_at"] >= i["snooze_until"])
        if not shown and when <= now and now - when <= CATCH_UP:
            out.append(i)
    return out


def summaries(r, today, now, tz):
    """Утренняя/вечерняя сводка, если включена, время пришло (не позже 12 ч) и сегодня ещё не было."""
    s, sm, out = r["settings"], r["summary"], []
    for kind in ("morning", "evening"):
        key = f"{kind}:{today}"
        if not s[f"{kind}_on"] or key in r.get("sent", []):
            continue
        t = at_ms(today, s[f"{kind}_time"], tz)
        if not (t <= now <= t + CATCH_UP):
            continue
        if kind == "morning":
            text = f"На сегодня запланировано {sm['planned']} {plural(sm['planned'], 'задача', 'задачи', 'задач')}."
            if sm["overdue"]:
                text += f" Просроченных задач: {sm['overdue']}."
        else:
            left = sm["planned"] - sm["done"]
            text = None if not sm["planned"] or not left else (  # всё сделано — не беспокоим
                f"Сегодня выполнено {sm['done']} из {sm['planned']} {plural(sm['planned'], 'задачи', 'задач', 'задач')}. "
                f"Осталось {left} {plural(left, 'задача', 'задачи', 'задач')}.")
        out.append((key, text))
    return out


def plural(n, one, few, many):
    a, b = abs(n) % 100, abs(n) % 10
    return many if 10 < a < 20 else one if b == 1 else few if 2 <= b <= 4 else many


class Client:
    def __init__(self, url, password):
        self.url, self.password, self.cookie = url, password, ""

    def call(self, method, path, body=None, retry=True):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode())
        req.add_header("Content-Type", "application/json")
        if self.cookie:
            req.add_header("Cookie", self.cookie)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry and self.password:
                self.login()
                return self.call(method, path, body, retry=False)
            raise

    def login(self):
        req = urllib.request.Request(self.url + "/api/login", method="POST",
                                     data=json.dumps({"password": self.password}).encode())
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=15) as r:
            self.cookie = (r.headers.get("Set-Cookie") or "").split(";")[0]


def show(title, body, actions=(), on_action=None):
    """notify-send с кнопками; ответ (нажатая кнопка) ждём в отдельном потоке."""
    cmd = ["notify-send", "-a", APP, "-i", "x-office-calendar"]
    if actions:
        cmd += [f"--action={k}={v}" for k, v in actions] + ["--wait"]
    cmd += [title, body]

    def run():
        try:
            p = subprocess.run(cmd, capture_output=True, text=True)
            choice = p.stdout.strip()
            if choice and on_action:
                on_action(choice)
        except Exception as e:
            print("notify failed:", e, file=sys.stderr, flush=True)
    threading.Thread(target=run, daemon=True).start()


def handle(client, url, item, choice):
    try:
        now = time.time() * 1000
        if choice == "done":
            if item["kind"] == "task":
                client.call("PATCH", f"/api/tasks/{item['id']}", {"done_at": now})
            else:
                client.call("PATCH", f"/api/series/{item['id']}?orig={item['orig']}&scope=one", {"done_at": now})
        elif choice in ("s15", "s60"):  # отложить: дата задачи не меняется
            mins = 15 if choice == "s15" else 60
            client.call("POST", "/api/notified", {"key": item["nkey"], "snooze_until": now + mins * 60_000})
        elif choice == "open":
            subprocess.Popen(["xdg-open", f"{url}/#date={item['date']}&open={item['key']}"])
    except Exception as e:
        print("action failed:", e, file=sys.stderr, flush=True)


def tick(client, url):
    s = client.call("GET", "/api/settings")
    tz = zone(s.get("tz"))
    now = time.time() * 1000
    today = (datetime.now(tz) if tz else datetime.now()).date()
    lo, hi = (today - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat()
    r = client.call("GET", f"/api/reminders?from={lo}&to={hi}&today={today.isoformat()}")
    if r.get("test"):
        client.call("POST", "/api/notified", {"key": "test"})
        show(APP, "Уведомления работают.")
    items = due(r["items"], now, tz)
    for i in items:  # сначала отметка, потом показ: упавший процесс не покажет то же самое дважды
        client.call("POST", "/api/notified", {"key": i["nkey"], "sent_at": now})
    if len(items) >= BATCH:
        lines = "\n".join(f"• {i['title']} ({i['remind']})" for i in items[:8]) + ("\n…" if len(items) > 8 else "")
        show(f"{APP}: пропущено напоминаний — {len(items)}", lines, [("open", "Открыть")],
             lambda c: subprocess.Popen(["xdg-open", f"{url}/#date={today.isoformat()}"]))
    else:
        for i in items:
            when = "" if i["date"] == today.isoformat() else f"{i['date']}, "
            show(f"{APP}: {i['title']}", f"{when}{i['remind']}",
                 [("done", "Выполнено"), ("s15", "Через 15 минут"), ("s60", "Через час"), ("open", "Открыть задачу")],
                 lambda c, i=i: handle(client, url, i, c))
    for key, text in summaries(r, today.isoformat(), now, tz):
        client.call("POST", "/api/notified", {"key": key, "sent_at": now})
        if text:
            show(f"{APP}: {'утро' if key.startswith('morning') else 'вечер'}", text, [("open", "Открыть")],
                 lambda c: subprocess.Popen(["xdg-open", f"{url}/#date={today.isoformat()}"]))


def main():
    url = os.environ.get("KANBAN_URL") or read_conf("url", "http://localhost:8766")
    client = Client(url, os.environ.get("KANBAN_PASSWORD") or read_conf("password"))
    print(f"Уведомления: {url}", flush=True)
    while True:
        try:
            tick(client, url)
        except Exception as e:  # сервер недоступен, сеть, сон — просто попробуем позже
            print("tick failed:", e, file=sys.stderr, flush=True)
        time.sleep(POLL)


if __name__ == "__main__":
    main()
