#!/usr/bin/env python3
"""Личный канбан. Только stdlib + SQLite.

Локально:   python3 server.py                    -> http://localhost:8766 (без пароля, только localhost)
На сервере: KANBAN_PASSWORD=... KANBAN_HOST=0.0.0.0 python3 server.py
"""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import closing
from datetime import date
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")
DB = os.environ.get("KANBAN_DB", os.path.join(ROOT, "kanban.db"))
HOST = os.environ.get("KANBAN_HOST", "127.0.0.1")
PORT = int(os.environ.get("KANBAN_PORT", "8766"))
PASSWORD = os.environ.get("KANBAN_PASSWORD", "")
FILES = {"/": ("index.html", "text/html"), "/quick": ("quick.html", "text/html"),
         "/logic.js": ("logic.js", "text/javascript"), "/theme.css": ("theme.css", "text/css"),
         "/fonts/inter-cyrillic.woff2": ("fonts/inter-cyrillic.woff2", "font/woff2"),
         "/fonts/inter-latin.woff2": ("fonts/inter-latin.woff2", "font/woff2")}
PLACES = ("", "home", "pc", "out")
COOKIE = "kanban"
MAX_BODY = 64 * 1024
LOGIN_FAILS, LOGIN_WINDOW = 5, 60  # не больше 5 неверных паролей в минуту — на всех
fails = []
fails_lock = threading.Lock()


SECRET = b""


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


def db():
    con = sqlite3.connect(DB, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with closing(db()) as con, con:
        con.execute("""CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            place TEXT NOT NULL DEFAULT '',
            due TEXT,              -- YYYY-MM-DD; NULL = «мелочь» без срока
            urgent INTEGER NOT NULL DEFAULT 0,
            done_at REAL,          -- ms; NULL = не сделано
            created REAL NOT NULL
        )""")
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        if "started_at" not in cols:  # ms; не NULL = «сейчас делаю» (такая задача одна)
            con.execute("ALTER TABLE tasks ADD COLUMN started_at REAL")
        if "steps" not in cols:  # JSON: [{"t": "шаг", "d": false}, ...]
            con.execute("ALTER TABLE tasks ADD COLUMN steps TEXT NOT NULL DEFAULT '[]'")


def row(r):
    d = dict(r)
    d["steps"] = json.loads(d["steps"])
    return d


def valid_date(d):
    if not (isinstance(d, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d, re.ASCII)):
        return False
    try:
        date.fromisoformat(d)
        return True
    except ValueError:
        return False


def clean(data, partial):
    """Проверить поля задачи. Возвращает (dict, ошибка)."""
    if not isinstance(data, dict):
        return None, "expected object"
    out = {}
    if "title" in data or not partial:
        t = data.get("title")
        if not isinstance(t, str) or not t.strip() or len(t) > 500:
            return None, "title"
        out["title"] = t.strip()
    if "place" in data:
        if data["place"] not in PLACES:
            return None, "place"
        out["place"] = data["place"]
    if "due" in data:
        d = data["due"]
        if d is not None and not valid_date(d):
            return None, "due"
        out["due"] = d
    if "urgent" in data:
        out["urgent"] = 1 if data["urgent"] else 0
    for k in ("done_at", "started_at"):
        if k in data:
            d = data[k]
            if d is not None and (isinstance(d, bool) or not isinstance(d, (int, float)) or not math.isfinite(d)):
                return None, k
            out[k] = d
    if out.get("done_at") is not None:
        out["started_at"] = None  # сделанное перестаёт быть в фокусе
    if "steps" in data:
        st = data["steps"]
        if not (isinstance(st, list) and len(st) <= 50 and all(
                isinstance(x, dict) and isinstance(x.get("t"), str) and 0 < len(x["t"].strip()) <= 200
                and isinstance(x.get("d"), bool) for x in st)):
            return None, "steps"
        out["steps"] = json.dumps([{"t": x["t"].strip(), "d": x["d"]} for x in st], ensure_ascii=False)
    return out, None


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

    def body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 <= n <= MAX_BODY:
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

    def route(self, method):
        path = self.path.split("?", 1)[0]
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
        if path == "/api/tasks" and method == "GET":
            return self.list_tasks()
        if path == "/api/tasks" and method == "POST":
            return self.create()
        m = re.fullmatch(r"/api/tasks/(\d+)", path)
        if m and method == "PATCH":
            return self.update(int(m[1]))
        if m and method == "DELETE":
            return self.delete(int(m[1]))
        return self.send(404, {"error": "not found"})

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

    def list_tasks(self):
        # Несделанные + сделанные после since (фронт передаёт начало недели — для «Готово» и счётчиков).
        m = re.search(r"since=(\d+)", self.path)
        since = min(int(m[1]), 2 ** 53) if m else 0
        with closing(db()) as con:
            rows = con.execute("SELECT * FROM tasks WHERE done_at IS NULL OR done_at >= ? ORDER BY id", (since,)).fetchall()
        self.send(200, [row(r) for r in rows])

    def create(self):
        data, err = clean(self.body(), partial=False)
        if err:
            return self.send(400, {"error": err})
        data["created"] = time.time() * 1000
        with closing(db()) as con, con:  # имена колонок только из clean(), значения — параметрами
            cur = con.execute(f"INSERT INTO tasks ({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                              tuple(data.values()))
            r = con.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send(201, row(r))

    def update(self, tid):
        data, err = clean(self.body(), partial=True)
        if err:
            return self.send(400, {"error": err})
        with closing(db()) as con, con:
            if data.get("started_at") is not None:  # в фокусе только одна задача
                con.execute("UPDATE tasks SET started_at = NULL WHERE id != ?", (tid,))
            if data:
                con.execute(f"UPDATE tasks SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?", (*data.values(), tid))
            r = con.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        self.send(200, row(r)) if r else self.send(404, {"error": "not found"})

    def delete(self, tid):
        with closing(db()) as con, con:
            n = con.execute("DELETE FROM tasks WHERE id = ?", (tid,)).rowcount
        self.send(200, {"ok": True}) if n else self.send(404, {"error": "not found"})

    def do_GET(self): self.route("GET")
    def do_POST(self): self.route("POST")
    def do_PATCH(self): self.route("PATCH")
    def do_DELETE(self): self.route("DELETE")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if HOST not in ("127.0.0.1", "localhost", "::1") and not PASSWORD:
        sys.exit("Отказываюсь слушать внешний адрес без KANBAN_PASSWORD")
    init_db()
    load_secret()
    print(f"Канбан: http://{HOST}:{PORT}" + (" (с паролем)" if PASSWORD else " (без пароля)"), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
