#!/usr/bin/env python3
"""Личный календарь задач. Только stdlib + SQLite. Данные и их логика — в store.py.

Локально:   python3 server.py                    -> http://localhost:8766 (без пароля, только localhost)
На сервере: KANBAN_PASSWORD=... KANBAN_HOST=0.0.0.0 python3 server.py
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from contextlib import closing
from datetime import date, datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import store
from store import Bad

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")
DB = os.environ.get("KANBAN_DB", os.path.join(ROOT, "kanban.db"))
HOST = os.environ.get("KANBAN_HOST", "127.0.0.1")
PORT = int(os.environ.get("KANBAN_PORT") or os.environ.get("PORT") or "8766")  # PORT задаёт Railway
PASSWORD = os.environ.get("KANBAN_PASSWORD", "")
FILES = {"/": ("index.html", "text/html"), "/quick": ("quick.html", "text/html"),
         "/app.js": ("app.js", "text/javascript"), "/form.js": ("form.js", "text/javascript"),
         "/logic.js": ("logic.js", "text/javascript"), "/theme.css": ("theme.css", "text/css"),
         "/fonts/inter-cyrillic.woff2": ("fonts/inter-cyrillic.woff2", "font/woff2"),
         "/fonts/inter-latin.woff2": ("fonts/inter-latin.woff2", "font/woff2")}
COOKIE = "kanban"
MAX_BODY, MAX_IMPORT = 64 * 1024, 32 * 1024 * 1024
LOGIN_FAILS, LOGIN_WINDOW = 5, 60  # не больше 5 неверных паролей в минуту — на всех
fails = []
fails_lock = threading.Lock()
write_lock = threading.Lock()  # SQLite пишет один; так запросы не упираются в «database is locked»
SECRET = b""


def backups_dir():
    return os.path.join(os.path.dirname(os.path.abspath(DB)), "backups")


def load_secret():
    global SECRET
    if os.environ.get("KANBAN_SECRET"):
        SECRET = os.environ["KANBAN_SECRET"].encode()
        return
    path = os.path.join(os.path.dirname(DB), "secret.key")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    with open(path) as f:
        SECRET = f.read().strip().encode()


def session_token():
    # Смена пароля автоматически разлогинивает все старые сессии.
    return hmac.new(SECRET, PASSWORD.encode(), hashlib.sha256).hexdigest()


def init_db():
    store.init(DB)


class Handler(BaseHTTPRequestHandler):
    timeout = 15  # медленный клиент не держит поток вечно

    def send(self, code, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype if ctype.startswith("font/") else ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def body(self, limit=MAX_BODY):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 <= n <= limit:
                return None
            return json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            return None

    def authed(self):
        if not PASSWORD:
            # Без пароля — только с localhost; проверка Host защищает от DNS-rebinding.
            return self.headers.get("Host", "").rsplit(":", 1)[0] in ("localhost", "127.0.0.1", "[::1]")
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return COOKIE in c and hmac.compare_digest(c[COOKIE].value.encode(), session_token().encode())
        except Exception:
            return False

    # --- разбор запроса ---
    def q(self, name, default=None):
        v = self.query.get(name)
        return v[0] if v else default

    def qdate(self, name, default=None):
        v = self.q(name, default)
        if not store.valid_date(v):
            raise Bad(name)
        return v

    def qnum(self, name, default):
        try:
            v = float(self.q(name, default))
        except (TypeError, ValueError):
            raise Bad(name)
        if not store.is_num(v):
            raise Bad(name)
        return v

    def cals(self, default=(store.DEFAULT_CAL,)):
        """?cal=dima или ?cal=dima,shared — чьи календари; без параметра — default."""
        v = self.q("cal")
        out = tuple(v.split(",")) if v else default
        if not out or any(c not in store.CALS for c in out):
            raise Bad("cal")
        return out

    def route(self, method):
        path, _, qs = self.path.partition("?")
        self.query = parse_qs(qs)
        if method == "GET" and path in FILES:
            name, ctype = FILES[path]
            with open(os.path.join(STATIC, name), "rb") as f:
                return self.send(200, f.read(), ctype)
        if not path.startswith("/api/"):
            return self.send(404, {"error": "not found"})
        # Защита от запросов с чужих сайтов: JSON-тело требует CORS-preflight, а его мы не разрешаем.
        if method != "GET" and not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(415, {"error": "json only"})
        if path == "/api/login" and method == "POST":
            return self.login()
        if not self.authed():
            return self.send(401, {"error": "login"})
        try:
            today = self.qdate("today", date.today().isoformat())
            return self.api(method, path, today)
        except Bad as e:
            return self.send(400, {"error": str(e)})
        except LookupError:
            return self.send(404, {"error": "not found"})

    def api(self, method, path, today):
        m = re.fullmatch(r"/api/films/(\d+)", path)
        if m and method == "DELETE":
            return self.write(lambda con: store.delete_film(con, int(m[1])) or {"ok": True})
        if m and method == "PATCH":
            b = self.json()
            return self.write(lambda con: store.set_watched(con, int(m[1]), b))
        m = re.fullmatch(r"/api/(tasks|series)/(\d+)(/detach)?", path)
        if m:
            kind, oid, detach = m[1], int(m[2]), m[3]
            if kind == "tasks" and not detach and method == "DELETE":
                return self.write(lambda con: store.delete_task(con, oid) or {"ok": True})
            if kind == "tasks" and not detach and method == "PATCH":
                b = self.json()
                return self.write(lambda con: store.update_task(con, oid, b, today))
            if kind == "series":
                orig, scope = self.qdate("orig"), self.q("scope", "one")
                if detach and method == "POST":
                    b = self.json()
                    pos = b.get("position") if isinstance(b, dict) else None
                    return self.write(lambda con: store.detach(con, oid, orig, today,
                                                               pos if store.is_num(pos) else None))
                if not detach and method == "PATCH":
                    b = self.json()
                    return self.write(lambda con: store.update_series(con, oid, orig, scope, b, today))
                if not detach and method == "DELETE":
                    return self.write(lambda con: store.delete_series(con, oid, orig, scope) or {"ok": True})
            return self.send(404, {"error": "not found"})
        if method == "GET":
            with closing(store.connect(DB)) as con:
                if path == "/api/view":
                    cals = self.cals()
                    v = store.view(con, self.qdate("from"), self.qdate("to"), today, self.qnum("day0", 0) or None, cals)
                    v["done_today"] = store.count_done_since(con, self.qnum("day0", 0), cals)
                    return self.send(200, v)
                if path == "/api/version":
                    return self.send(200, {"version": store.version(con)})
                if path == "/api/done":
                    limit = int(min(max(self.qnum("limit", 50), 1), 200))
                    return self.send(200, store.done_list(con, self.qnum("before", 2 ** 53), limit, today, self.cals()))
                if path == "/api/search":
                    return self.send(200, store.search(con, self.q("q", "")[:200], today, cals=self.cals()))
                if path == "/api/settings":
                    return self.send(200, store.get_settings(con))
                if path == "/api/films":
                    return self.send(200, store.films(con))
                if path == "/api/reminders":
                    test = store.get_meta(con, "notify_test")
                    cals = self.cals((store.DEFAULT_CAL, "shared"))  # уведомления на этом компьютере — Димины и общие
                    return self.send(200, {"items": store.reminders(con, self.qdate("from"), self.qdate("to"), today, cals),
                                           "settings": store.get_settings(con), "test": float(test) if test else None,
                                           "summary": store.summary(con, today, cals),
                                           "sent": store.sent_keys(con, [f"morning:{today}", f"evening:{today}"])})
                if path == "/api/export":
                    name = f"kanban-{today}.json"
                    return self.send(200, store.export(con),
                                     headers=[("Content-Disposition", f'attachment; filename="{name}"')])
            return self.send(404, {"error": "not found"})
        if path == "/api/tasks" and method == "POST":
            b, cal = self.json(), self.cals()
            if len(cal) != 1:
                raise Bad("cal")
            return self.write(lambda con: store.create(con, b, today, cal[0]), 201)
        if path == "/api/films" and method == "POST":
            b = self.json()
            return self.write(lambda con: store.add_film(con, b), 201)
        if path == "/api/settings" and method == "PUT":
            b = self.json()
            return self.write(lambda con: store.put_settings(con, b))
        if path == "/api/notified" and method == "POST":
            b = self.json()
            if not isinstance(b, dict):
                raise Bad("expected object")

            def mark(con):
                if b.get("key") == "test":
                    con.execute("DELETE FROM meta WHERE k = 'notify_test'")
                else:
                    store.mark_notified(con, b.get("key"), b.get("sent_at"), b.get("snooze_until"))
                return {"ok": True}
            return self.write(mark)
        if path == "/api/notify-test" and method == "POST":
            return self.write(lambda con: store.set_meta(con, "notify_test", store.now_ms()) or {"ok": True})
        if path == "/api/import" and method == "POST":
            b = self.body(MAX_IMPORT)
            if not isinstance(b, dict):
                raise Bad("expected object")
            if b.get("mode") == "replace":  # перед полной заменой — копия текущих данных
                stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
                store.backup(DB, os.path.join(backups_dir(), f"before-import-{stamp}.db"))
            return self.write(lambda con: store.import_data(con, b.get("data"), b.get("mode")))
        return self.send(404, {"error": "not found"})

    def json(self):
        b = self.body()
        if b is None:
            raise Bad("bad json")
        return b

    def write(self, fn, code=200):
        with write_lock, closing(store.connect(DB)) as con, con:
            out = fn(con)
        return self.send(code, out)

    def login(self):
        now = time.time()
        with fails_lock:
            fails[:] = [t for t in fails if now - t < LOGIN_WINDOW]
            if len(fails) >= LOGIN_FAILS:
                return self.send(429, {"error": "too many attempts"})
        b = self.body()
        b = b if isinstance(b, dict) else {}
        if not PASSWORD or hmac.compare_digest(str(b.get("password", "")).encode(), PASSWORD.encode()):
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            cookie = f"{COOKIE}={session_token()}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Lax{secure}"
            return self.send(200, {"ok": True}, headers=[("Set-Cookie", cookie)])
        with fails_lock:
            fails.append(now)
        return self.send(403, {"error": "wrong password"})

    def do_GET(self): self.route("GET")
    def do_POST(self): self.route("POST")
    def do_PATCH(self): self.route("PATCH")
    def do_PUT(self): self.route("PUT")
    def do_DELETE(self): self.route("DELETE")

    def log_message(self, *a):
        pass


def backup_loop():
    """Ежедневная копия базы (хранится 7). Проверка раз в час — переживает сон и полночь."""
    while True:
        try:
            store.daily_backup(DB, backups_dir(), date.today().isoformat())
        except Exception as e:
            print("backup failed:", e, file=sys.stderr, flush=True)
        time.sleep(3600)


if __name__ == "__main__":
    if HOST not in ("127.0.0.1", "localhost", "::1") and not PASSWORD:
        sys.exit("Отказываюсь слушать внешний адрес без KANBAN_PASSWORD")
    init_db()
    load_secret()
    threading.Thread(target=backup_loop, daemon=True).start()
    print(f"Задачи: http://{HOST}:{PORT}" + (" (с паролем)" if PASSWORD else " (без пароля)"), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
