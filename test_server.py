"""python3 -m unittest test_server — поднимает настоящий HTTP-сервер на временной БД."""
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

import server


def call(port, method, path, body=None, cookie=None, ctype="application/json"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode())
    if ctype:
        req.add_header("Content-Type", ctype)
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read()), r.headers.get("Set-Cookie")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), None


class Base(unittest.TestCase):
    password = ""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        server.DB = os.path.join(self.tmp.name, "t.db")
        server.PASSWORD = self.password
        server.init_db()
        server.load_secret()
        server.fails.clear()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def api(self, *a, **kw):
        return call(self.port, *a, **kw)


class Tasks(Base):
    def test_focus_only_one_and_cleared_by_done(self):
        a = self.api("POST", "/api/tasks", {"title": "a"})[1]
        b = self.api("POST", "/api/tasks", {"title": "b"})[1]
        self.assertEqual(self.api("PATCH", f"/api/tasks/{a['id']}", {"started_at": 1000})[1]["started_at"], 1000)
        self.api("PATCH", f"/api/tasks/{b['id']}", {"started_at": 2000})
        focus = {t["id"]: t["started_at"] for t in self.api("GET", "/api/tasks")[1]}
        self.assertEqual(focus, {a["id"]: None, b["id"]: 2000})
        self.assertEqual(self.api("PATCH", f"/api/tasks/{b['id']}", {"done_at": 3000})[1]["started_at"], None)
        self.assertEqual(self.api("PATCH", f"/api/tasks/{a['id']}", {"started_at": True})[0], 400)

    def test_steps(self):
        t = self.api("POST", "/api/tasks", {"title": "переезд"})[1]
        self.assertEqual(t["steps"], [])
        steps = [{"t": " коробки ", "d": True}, {"t": "грузчики", "d": False}]
        self.assertEqual(self.api("PATCH", f"/api/tasks/{t['id']}", {"steps": steps})[1]["steps"],
                         [{"t": "коробки", "d": True}, {"t": "грузчики", "d": False}])
        for bad in ("x", [{"t": "", "d": False}], [{"t": "a", "d": 1}], [{"t": "a"}], [{"t": "a", "d": False}] * 51):
            self.assertEqual(self.api("PATCH", f"/api/tasks/{t['id']}", {"steps": bad})[0], 400, bad)

    def test_crud(self):
        code, t, _ = self.api("POST", "/api/tasks", {"title": "  батарейки ", "place": "out"})
        self.assertEqual((code, t["title"], t["due"], t["urgent"]), (201, "батарейки", None, 0))
        code, t2, _ = self.api("PATCH", f"/api/tasks/{t['id']}", {"due": "2026-11-29", "urgent": True})
        self.assertEqual((code, t2["due"], t2["urgent"], t2["place"]), (200, "2026-11-29", 1, "out"))
        self.assertEqual(self.api("PATCH", f"/api/tasks/{t['id']}", {"due": None})[1]["due"], None)
        self.assertEqual(len(self.api("GET", "/api/tasks")[1]), 1)
        self.assertEqual(self.api("DELETE", f"/api/tasks/{t['id']}")[0], 200)
        self.assertEqual(self.api("DELETE", f"/api/tasks/{t['id']}")[0], 404)

    def test_done_filtered_by_since(self):
        a = self.api("POST", "/api/tasks", {"title": "старое", "done_at": 1000})[1]
        self.api("POST", "/api/tasks", {"title": "свежее", "done_at": 5000})
        self.api("POST", "/api/tasks", {"title": "не сделано"})
        titles = [t["title"] for t in self.api("GET", "/api/tasks?since=2000")[1]]
        self.assertEqual(titles, ["свежее", "не сделано"])
        self.api("PATCH", f"/api/tasks/{a['id']}", {"done_at": None})  # вернули из «Готово»
        self.assertEqual(len(self.api("GET", "/api/tasks?since=2000")[1]), 3)

    def test_validation(self):
        for bad in ({"title": ""}, {"title": "x", "place": "марс"}, {"title": "x", "due": "завтра"},
                    {"title": "x", "done_at": "вчера"}, {"title": "x", "due": "2026-99-99"},
                    {"title": "x", "due": "２０２６-11-01"}, [1, 2]):
            self.assertEqual(self.api("POST", "/api/tasks", bad)[0], 400, bad)
        self.assertEqual(self.api("PATCH", "/api/tasks/999", {"title": "x"})[0], 404)

    def test_sql_injection_in_field_names_ignored(self):
        t = self.api("POST", "/api/tasks", {"title": "x"})[1]
        code, t2, _ = self.api("PATCH", f"/api/tasks/{t['id']}", {"title = 'pwn', id": 1, "urgent": 1})
        self.assertEqual((code, t2["title"], t2["urgent"]), (200, "x", 1))

    def test_infinity_rejected(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/tasks", method="POST",
                                     data=b'{"title":"x","done_at":Infinity}', headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        self.assertEqual(e.exception.code, 400)

    def test_huge_since_ok(self):
        self.assertEqual(self.api("GET", "/api/tasks?since=" + "9" * 30)[0], 200)

    def test_requires_json_content_type(self):
        self.assertEqual(self.api("POST", "/api/tasks", {"title": "x"}, ctype="text/plain")[0], 415)

    def test_quick_page(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/quick") as r:
            self.assertEqual(r.status, 200)
            self.assertIn("text/html", r.headers["Content-Type"])
            self.assertIn(b'src="/logic.js"', r.read())

    def test_theme_and_fonts(self):
        for path, ctype in (("/theme.css", "text/css; charset=utf-8"), ("/fonts/inter-cyrillic.woff2", "font/woff2"),
                            ("/fonts/inter-latin.woff2", "font/woff2")):
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as r:
                self.assertEqual((r.status, r.headers["Content-Type"]), (200, ctype))


class Auth(Base):
    password = "секрет"

    def test_login_flow(self):
        self.assertEqual(self.api("GET", "/api/tasks")[0], 401)
        self.assertEqual(self.api("POST", "/api/login", {"password": "не тот"})[0], 403)
        code, _, cookie = self.api("POST", "/api/login", {"password": "секрет"})
        self.assertEqual(code, 200)
        self.assertIn("HttpOnly", cookie)
        c = cookie.split(";")[0]
        self.assertEqual(self.api("GET", "/api/tasks", cookie=c)[0], 200)
        self.assertEqual(self.api("GET", "/api/tasks", cookie="kanban=forged")[0], 401)
        self.assertEqual(self.api("GET", "/api/tasks", cookie="kanban=\u00e9".encode().decode("latin-1"))[0], 401)
        server.PASSWORD = "новый"  # смена пароля разлогинивает
        self.assertEqual(self.api("GET", "/api/tasks", cookie=c)[0], 401)

    def test_login_rate_limit(self):
        codes = [self.api("POST", "/api/login", {"password": "x"})[0] for _ in range(6)]
        self.assertEqual(codes, [403] * 5 + [429])
        self.assertEqual(self.api("POST", "/api/login", {"password": "секрет"})[0], 429)

    def test_secret_file_private(self):
        self.assertEqual(os.stat(os.path.join(self.tmp.name, "secret.key")).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
