"""python3 -m unittest test_server — поднимает настоящий HTTP-сервер на временной БД."""
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

import server

T = "today=2026-12-02"
VIEW = f"/api/view?from=2026-11-30&to=2027-01-10&{T}"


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

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as r:
            return r.status, r.headers["Content-Type"], r.read()


class Api(Base):
    def test_task_lifecycle(self):
        code, t, _ = self.api("POST", f"/api/tasks?{T}", {"title": "лампочка"})
        self.assertEqual((code, t["date"], t["kind"]), (201, None, "task"))
        self.assertEqual([i["title"] for i in self.api("GET", VIEW)[1]["nodate"]], ["лампочка"])
        self.assertEqual(self.api("PATCH", f"/api/tasks/{t['id']}?{T}", {"due": "2026-12-05"})[1]["date"], "2026-12-05")
        v = self.api("GET", VIEW)[1]
        self.assertEqual((v["nodate"], [i["date"] for i in v["items"]]), ([], ["2026-12-05"]))
        self.assertEqual(self.api("DELETE", f"/api/tasks/{t['id']}")[0], 200)
        self.assertEqual(self.api("DELETE", f"/api/tasks/{t['id']}")[0], 404)

    def test_series_via_api(self):
        s = self.api("POST", f"/api/tasks?{T}", {"title": "англ", "due": "2026-12-01", "rule": {"freq": "day"}})[1]
        self.assertEqual((s["kind"], s["series"]["rule"]["freq"]), ("occ", "day"))
        base = f"/api/series/{s['id']}?orig=2026-12-02&{T}"
        self.assertEqual(self.api("PATCH", base + "&scope=one", {"done_at": 5})[0], 200)
        days = {i["date"]: i["state"] for i in self.api("GET", VIEW)[1]["items"]}
        self.assertEqual((days["2026-12-01"], days["2026-12-02"], days["2026-12-03"]), ("missed", "done", "open"))
        self.assertEqual(self.api("PATCH", base + "&scope=bogus", {"title": "x"})[0], 400)
        self.assertEqual(self.api("PATCH", f"/api/series/{s['id']}?orig=2026-12-02&scope=one", {"rule": None})[0], 400)
        code, t, _ = self.api("POST", f"/api/series/{s['id']}/detach?orig=2026-12-04&{T}", {})
        self.assertEqual((code, t["kind"], t["date"]), (200, "task", None))
        self.assertEqual(self.api("DELETE", base + "&scope=all")[0], 200)

    def test_version_bumps_on_write(self):
        v0 = self.api("GET", "/api/version")[1]["version"]
        self.api("POST", "/api/tasks", {"title": "x"})
        self.assertGreater(self.api("GET", "/api/version")[1]["version"], v0)

    def test_done_today_counter(self):
        t = self.api("POST", "/api/tasks", {"title": "x"})[1]
        self.api("PATCH", f"/api/tasks/{t['id']}", {"done_at": 2000})
        self.assertEqual(self.api("GET", VIEW + "&day0=1000")[1]["done_today"], 1)
        self.assertEqual(self.api("GET", VIEW + "&day0=3000")[1]["done_today"], 0)

    def test_bad_params(self):
        self.assertEqual(self.api("GET", "/api/view?from=2026-13-01&to=2026-12-01")[0], 400)
        self.assertEqual(self.api("GET", VIEW.replace("2026-12-02", "x"))[0], 400)
        self.assertEqual(self.api("GET", "/api/done?before=nan")[0], 400)
        self.assertEqual(self.api("POST", "/api/tasks", {"title": " "})[0], 400)
        self.assertEqual(self.api("POST", "/api/tasks", {"title": "x"}, ctype="text/plain")[0], 415)

    def test_settings(self):
        self.assertEqual(self.api("GET", "/api/settings")[1]["theme"], "system")
        self.assertEqual(self.api("PUT", "/api/settings", {"theme": "darcula"})[1]["theme"], "darcula")
        self.assertEqual(self.api("PUT", "/api/settings", {"theme": "pink"})[0], 400)

    def test_export_import_replace_makes_backup(self):
        self.api("POST", "/api/tasks", {"title": "a"})
        data = self.api("GET", "/api/export")[1]
        self.api("POST", "/api/tasks", {"title": "b"})
        self.assertEqual(self.api("POST", "/api/import", {"mode": "replace", "data": data})[0], 200)
        self.assertEqual([i["title"] for i in self.api("GET", VIEW)[1]["nodate"]], ["a"])
        self.assertTrue(any(f.startswith("before-import-") for f in os.listdir(os.path.join(self.tmp.name, "backups"))))
        self.assertEqual(self.api("POST", "/api/import", {"mode": "replace", "data": {"x": 1}})[0], 400)
        self.assertEqual([i["title"] for i in self.api("GET", VIEW)[1]["nodate"]], ["a"])

    def test_reminders_and_notify_test(self):
        self.api("POST", "/api/tasks", {"title": "x", "due": "2026-12-02", "remind": "09:00"})
        r = self.api("GET", f"/api/reminders?from=2026-12-01&to=2026-12-03&{T}")[1]
        self.assertEqual([i["title"] for i in r["items"]], ["x"])
        self.assertIsNone(r["test"])
        self.api("POST", "/api/notify-test", {})
        self.assertIsNotNone(self.api("GET", f"/api/reminders?from=2026-12-01&to=2026-12-03&{T}")[1]["test"])
        self.api("POST", "/api/notified", {"key": "test"})
        self.assertIsNone(self.api("GET", f"/api/reminders?from=2026-12-01&to=2026-12-03&{T}")[1]["test"])
        self.assertEqual(self.api("POST", "/api/notified", {"key": r["items"][0]["nkey"], "sent_at": 1})[0], 200)

    def test_static(self):
        for path, ctype in (("/", "text/html; charset=utf-8"), ("/quick", "text/html; charset=utf-8"),
                            ("/app.js", "text/javascript; charset=utf-8"), ("/form.js", "text/javascript; charset=utf-8"),
                            ("/logic.js", "text/javascript; charset=utf-8"), ("/theme.css", "text/css; charset=utf-8"),
                            ("/fonts/inter-cyrillic.woff2", "font/woff2"), ("/fonts/inter-latin.woff2", "font/woff2")):
            self.assertEqual(self.get(path)[:2], (200, ctype), path)


class Auth(Base):
    password = "секрет"

    def test_login_flow(self):
        self.assertEqual(self.api("GET", VIEW)[0], 401)
        self.assertEqual(self.api("POST", "/api/login", {"password": "не тот"})[0], 403)
        code, _, cookie = self.api("POST", "/api/login", {"password": "секрет"})
        self.assertEqual(code, 200)
        self.assertIn("HttpOnly", cookie)
        c = cookie.split(";")[0]
        self.assertEqual(self.api("GET", VIEW, cookie=c)[0], 200)
        self.assertEqual(self.api("GET", VIEW, cookie="kanban=forged")[0], 401)
        self.assertEqual(self.api("GET", VIEW, cookie="kanban=é".encode().decode("latin-1"))[0], 401)
        server.PASSWORD = "новый"  # смена пароля разлогинивает
        self.assertEqual(self.api("GET", VIEW, cookie=c)[0], 401)

    def test_login_rate_limit(self):
        codes = [self.api("POST", "/api/login", {"password": "x"})[0] for _ in range(6)]
        self.assertEqual(codes, [403] * 5 + [429])
        self.assertEqual(self.api("POST", "/api/login", {"password": "секрет"})[0], 429)

    def test_secret_file_private(self):
        self.assertEqual(os.stat(os.path.join(self.tmp.name, "secret.key")).st_mode & 0o777, 0o600)


class CalendarsApi(Base):
    def test_cal_param_and_films(self):
        self.assertEqual(self.api("POST", f"/api/tasks?cal=katya&{T}", {"title": "катино"})[0], 201)
        self.assertEqual(self.api("POST", f"/api/tasks?{T}", {"title": "мое"})[0], 201)  # без cal — Димин
        self.assertEqual([i["title"] for i in self.api("GET", VIEW + "&cal=katya")[1]["nodate"]], ["катино"])
        self.assertEqual([i["title"] for i in self.api("GET", VIEW)[1]["nodate"]], ["мое"])
        self.assertEqual(self.api("GET", VIEW + "&cal=evil")[0], 400)
        self.assertEqual(self.api("POST", f"/api/tasks?cal=dima,katya&{T}", {"title": "x"})[0], 400)
        code, f, _ = self.api("POST", "/api/films", {"title": "Амели", "who": "dima"})
        self.assertEqual((code, f["who"]), (201, "dima"))
        self.assertEqual([x["title"] for x in self.api("GET", "/api/films")[1]], ["Амели"])
        code, w, _ = self.api("PATCH", f"/api/films/{f['id']}", {"watched": True})
        self.assertEqual(code, 200)
        self.assertIsNotNone(w["watched_at"])
        self.assertIsNone(self.api("PATCH", f"/api/films/{f['id']}", {"watched": False})[1]["watched_at"])
        self.assertEqual(self.api("PATCH", f"/api/films/{f['id']}", {"watched": 1})[0], 400)
        self.assertEqual(self.api("DELETE", f"/api/films/{f['id']}")[0], 200)
        self.assertEqual(self.api("GET", "/api/films")[1], [])


if __name__ == "__main__":
    unittest.main()
