"""python3 -m unittest test_store — модель данных: задачи, серии, экземпляры, миграция, экспорт."""
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing

import store
from store import Bad

TODAY = "2026-12-02"  # среда


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "t.db")
        store.init(self.path, store.D(TODAY))
        self.con = store.connect(self.path)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def do(self, fn, *a):
        with self.con:
            return fn(self.con, *a)

    def view(self, lo="2026-11-23", hi="2027-01-03", today=TODAY):
        return store.view(self.con, lo, hi, today)

    def on(self, day, v=None):
        v = v or self.view()
        return sorted(i["title"] + ("✓" if i["done_at"] else "") for i in v["items"] if i["date"] == day)

    def series(self, title, start, rule, **kw):
        return self.do(store.create, {"title": title, "due": start, "rule": rule, **kw}, TODAY)


class Tasks(Base):
    def test_sections(self):
        self.do(store.create, {"title": "лампочка"}, TODAY)
        self.do(store.create, {"title": "вчера", "due": "2026-12-01"}, TODAY)
        self.do(store.create, {"title": "сегодня", "due": TODAY}, TODAY)
        v = self.view()
        self.assertEqual([i["title"] for i in v["nodate"]], ["лампочка"])
        self.assertEqual([(i["title"], i["date"]) for i in v["overdue"]], [("вчера", "2026-12-01")])
        self.assertEqual(self.on("2026-12-01"), ["вчера"])  # просроченная остаётся на своей дате
        self.assertEqual(self.on(TODAY), ["сегодня"])

    def test_done_leaves_overdue_but_stays_in_calendar(self):
        t = self.do(store.create, {"title": "вчера", "due": "2026-12-01"}, TODAY)
        self.do(store.update_task, t["id"], {"done_at": 1}, TODAY)
        v = self.view()
        self.assertEqual(v["overdue"], [])
        self.assertEqual(self.on("2026-12-01", v), ["вчера✓"])

    def test_remove_date_drops_reminder(self):
        t = self.do(store.create, {"title": "x", "due": TODAY, "remind": "09:00"}, TODAY)
        self.assertEqual(t["remind"], "09:00")
        t = self.do(store.update_task, t["id"], {"due": None}, TODAY)
        self.assertEqual((t["date"], t["remind"]), (None, None))

    def test_new_tasks_go_to_end_and_order_kept(self):
        a = self.do(store.create, {"title": "a"}, TODAY)
        b = self.do(store.create, {"title": "b"}, TODAY)
        self.assertEqual([i["title"] for i in self.view()["nodate"]], ["a", "b"])
        self.do(store.update_task, b["id"], {"position": a["position"] - 1}, TODAY)
        self.assertEqual([i["title"] for i in self.view()["nodate"]], ["b", "a"])

    def test_validation(self):
        for bad in ({"title": "  "}, {"title": "x", "due": "2026-02-30"}, {"title": "x", "remind": "25:00"},
                    {"title": "x", "done_at": float("inf")}, {"title": "x", "due": TODAY, "rule": {"freq": "hour"}},
                    {"title": "x", "rule": {"freq": "day"}}):
            with self.assertRaises(Bad, msg=bad):
                self.do(store.create, bad, TODAY)


class Series(Base):
    def test_daily_shows_every_day_and_done_is_per_instance(self):
        s = self.series("английский", "2026-12-01", {"freq": "day"})
        self.do(store.update_series, s["id"], TODAY, "one", {"done_at": 5}, TODAY)
        v = self.view()
        self.assertEqual(self.on(TODAY, v), ["английский✓"])
        self.assertEqual(self.on("2026-12-03", v), ["английский"])
        self.do(store.update_series, s["id"], TODAY, "one", {"done_at": None}, TODAY)
        self.assertEqual(self.on(TODAY), ["английский"])

    def test_missed_skip_vs_overdue(self):
        self.series("тренировка", "2026-11-28", {"freq": "day"})
        self.series("интернет", "2026-11-10", {"freq": "month"}, missed="overdue")
        v = self.view()
        states = {(i["title"], i["date"]): i["state"] for i in v["items"]}
        self.assertEqual(states[("тренировка", "2026-12-01")], "missed")
        self.assertEqual([(i["title"], i["date"]) for i in v["overdue"]], [("интернет", "2026-11-10")])

    def test_overdue_series_found_far_back(self):
        self.series("аренда", "2025-01-05", {"freq": "month"}, missed="overdue")
        dates = [i["date"] for i in self.view()["overdue"]]
        self.assertEqual(len(dates), 23)  # янв 2025 … ноя 2026
        self.assertEqual(dates[0], "2025-01-05")

    def test_edit_one(self):
        s = self.series("x", "2026-12-01", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-12-03", "one", {"title": "особый"}, TODAY)
        self.assertEqual(self.on("2026-12-03"), ["особый"])
        self.assertEqual(self.on("2026-12-04"), ["x"])

    def test_move_one(self):
        s = self.series("x", "2026-12-01", {"freq": "week"})  # по вторникам
        self.do(store.update_series, s["id"], "2026-12-08", "one", {"date": "2026-12-10"}, TODAY)
        v = self.view()
        self.assertEqual(self.on("2026-12-08", v), [])
        self.assertEqual(self.on("2026-12-10", v), ["x"])
        # перенос в окно из-за его пределов: смотрим только 10-е
        v = self.view("2026-12-10", "2026-12-10")
        self.assertEqual([i["orig"] for i in v["items"]], ["2026-12-08"])

    def test_edit_following_keeps_history(self):
        s = self.series("x", "2026-11-25", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-11-26", "one", {"done_at": 1}, TODAY)
        self.do(store.update_series, s["id"], "2026-11-30", "one", {"done_at": 2}, TODAY)
        n = self.do(store.update_series, s["id"], "2026-11-30", "following", {"title": "y"}, TODAY)
        v = self.view()
        self.assertEqual(self.on("2026-11-26", v), ["x✓"])
        self.assertEqual(self.on("2026-11-29", v), ["x"])
        self.assertEqual(self.on("2026-11-30", v), ["y✓"])  # отметка уехала с экземпляром в новую серию
        self.assertEqual(self.on("2026-12-05", v), ["y"])
        self.assertNotEqual(n["id"], s["id"])

    def test_edit_following_with_count(self):
        s = self.series("x", "2026-12-01", {"freq": "day", "count": 5})
        self.do(store.update_series, s["id"], "2026-12-03", "following", {"title": "y"}, TODAY)
        v = self.view()
        self.assertEqual([self.on(f"2026-12-0{d}", v) for d in range(1, 7)],
                         [["x"], ["x"], ["y"], ["y"], ["y"], []])  # всего так и осталось 5

    def test_edit_all_keeps_done(self):
        s = self.series("x", "2026-11-30", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-12-01", "one", {"done_at": 1}, TODAY)
        self.do(store.update_series, s["id"], "2026-12-05", "all", {"title": "z", "remind": "09:00"}, TODAY)
        v = self.view()
        self.assertEqual(self.on("2026-12-01", v), ["z✓"])
        self.assertTrue(all(i["remind"] == "09:00" for i in v["items"]))

    def test_rule_change_keeps_done_history(self):
        s = self.series("x", "2026-11-30", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-12-01", "one", {"done_at": 1}, TODAY)
        self.do(store.update_series, s["id"], "2026-11-30", "all", {"rule": {"freq": "week", "days": [0]}}, TODAY)
        v = self.view()
        self.assertEqual(self.on("2026-12-01", v), ["x✓"])  # вторник: правилом больше не порождается, но был сделан
        self.assertEqual(self.on("2026-12-02", v), [])
        self.assertEqual(self.on("2026-12-07", v), ["x"])

    def test_move_whole_series_by_drag(self):
        s = self.series("x", "2026-11-30", {"freq": "week", "days": [0, 2]})  # пн, ср
        self.do(store.update_series, s["id"], "2026-12-02", "all", {"date": "2026-12-03"}, TODAY)
        v = self.view()
        self.assertEqual(self.on("2026-12-01", v), ["x"])  # пн→вт
        self.assertEqual(self.on("2026-12-03", v), ["x"])  # ср→чт
        self.assertEqual(self.on("2026-12-02", v), [])

    def test_delete_one_following_all(self):
        s = self.series("x", "2026-11-30", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-11-30", "one", {"done_at": 1}, TODAY)
        self.do(store.delete_series, s["id"], "2026-12-01", "one")
        self.assertEqual(self.on("2026-12-01"), [])
        self.assertEqual(self.on("2026-12-02"), ["x"])
        self.do(store.delete_series, s["id"], "2026-12-03", "following")
        v = self.view()
        self.assertEqual(self.on("2026-11-30", v), ["x✓"])
        self.assertEqual(self.on("2026-12-02", v), ["x"])
        self.assertEqual(self.on("2026-12-03", v), [])
        self.do(store.delete_series, s["id"], "2026-12-02", "all")
        self.assertEqual(self.view()["items"], [])

    def test_detach_to_no_date(self):
        s = self.series("x", "2026-12-01", {"freq": "day"})
        t = self.do(store.detach, s["id"], "2026-12-04", TODAY)
        v = self.view()
        self.assertEqual([i["title"] for i in v["nodate"]], ["x"])
        self.assertEqual(self.on("2026-12-04", v), [])
        self.assertEqual(self.on("2026-12-05", v), ["x"])
        self.assertEqual(t["kind"], "task")

    def test_edit_all_overrides_own_title_of_that_instance(self):
        s = self.series("x", "2026-12-01", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-12-03", "one", {"title": "особый"}, TODAY)
        self.do(store.update_series, s["id"], "2026-12-03", "all", {"title": "z"}, TODAY)
        self.assertEqual(self.on("2026-12-03"), ["z"])
        self.do(store.update_series, s["id"], "2026-12-04", "one", {"title": "особый"}, TODAY)
        self.do(store.update_series, s["id"], "2026-12-04", "following", {"title": "w"}, TODAY)
        self.assertEqual(self.on("2026-12-04"), ["w"])

    def test_detach_done_keeps_done(self):
        s = self.series("x", "2026-12-01", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-12-02", "one", {"done_at": 5}, TODAY)
        self.do(store.detach, s["id"], "2026-12-02", TODAY)
        self.assertEqual(self.do(store.count_done_since, 0), 1)

    def test_split_keeps_sent_reminders(self):
        s = self.series("x", "2026-12-01", {"freq": "day"}, remind="09:00")
        r = [i for i in store.reminders(self.con, TODAY, TODAY, TODAY)][0]
        with self.con:
            store.mark_notified(self.con, r["nkey"], sent_at=1)
        self.do(store.update_series, s["id"], TODAY, "following", {"title": "y"}, TODAY)
        r = store.reminders(self.con, TODAY, TODAY, TODAY)
        self.assertEqual([(i["title"], i["sent_at"]) for i in r], [("y", 1)])  # не повторится

    def test_stop_repeating_keeps_later_done(self):
        s = self.series("x", "2026-12-01", {"freq": "day"})
        self.do(store.update_series, s["id"], "2026-12-05", "one", {"done_at": 7}, TODAY)
        self.do(store.update_series, s["id"], "2026-12-03", "following", {"rule": None}, TODAY)
        v = self.view()
        self.assertEqual(self.on("2026-12-05", v), ["x✓"])
        self.assertEqual(self.on("2026-12-06", v), [])

    def test_split_does_not_extend_ended_series(self):
        s = self.series("x", "2026-12-01", {"freq": "day", "until": "2026-12-03"})
        self.do(store.update_series, s["id"], "2026-12-03", "one", {"done_at": 1}, TODAY)
        self.do(store.update_series, s["id"], "2026-12-01", "all", {"rule": {"freq": "day", "until": "2026-12-02"}}, TODAY)
        self.do(store.update_series, s["id"], "2026-12-03", "following", {"title": "y"}, TODAY)
        self.assertEqual(self.on("2026-12-02"), ["x"])
        self.assertEqual(self.on("2026-12-04"), [])

    def test_move_last_day_series(self):
        s = self.series("x", "2026-11-30", {"freq": "month", "monthly": "last"})
        self.do(store.update_series, s["id"], "2026-12-31", "all", {"date": "2027-01-01"}, TODAY)
        v = self.view("2026-11-01", "2027-03-31")
        self.assertIn("x", self.on("2027-01-01", v))  # перетащенный экземпляр не пропал

    def test_nodate_keeps_done_today(self):
        a = self.do(store.create, {"title": "сегодня"}, TODAY)
        b = self.do(store.create, {"title": "вчера"}, TODAY)
        self.do(store.update_task, a["id"], {"done_at": 2000}, TODAY)
        self.do(store.update_task, b["id"], {"done_at": 500}, TODAY)
        nd = store.view(self.con, TODAY, TODAY, TODAY, 1000)["nodate"]
        self.assertEqual([(i["title"], i["done_at"]) for i in nd], [("сегодня", 2000)])
        self.assertEqual(store.view(self.con, TODAY, TODAY, TODAY)["nodate"], [])  # без day0 — только несделанные

    def test_task_to_series_and_back(self):
        t = self.do(store.create, {"title": "x", "due": "2026-12-01"}, TODAY)
        s = self.do(store.update_task, t["id"], {"rule": {"freq": "day"}}, TODAY)
        self.assertEqual(s["kind"], "occ")
        self.assertEqual(self.on("2026-12-03"), ["x"])
        self.do(store.update_series, s["id"], "2026-12-03", "following", {"rule": None}, TODAY)
        v = self.view()
        self.assertEqual(self.on("2026-12-02", v), ["x"])
        self.assertEqual(self.on("2026-12-03", v), ["x"])
        self.assertEqual(self.on("2026-12-04", v), [])
        self.assertEqual([i["kind"] for i in v["items"] if i["date"] == "2026-12-03"], ["task"])

    def test_bad_orig_rejected(self):
        s = self.series("x", "2026-12-01", {"freq": "week"})
        with self.assertRaises(Bad):
            self.do(store.update_series, s["id"], "2026-12-02", "one", {"done_at": 1}, TODAY)


class Other(Base):
    def test_search_cyrillic_case_and_series_once(self):
        self.do(store.create, {"title": "Купить Лампочку"}, TODAY)
        self.do(store.create, {"title": "x", "note": "про лампочку"}, TODAY)
        self.series("Лампочки проверить", "2026-11-01", {"freq": "day"})
        r = store.search(self.con, "ЛАМПОЧ", TODAY)
        self.assertEqual(len(r), 3)
        self.assertEqual([i["date"] for i in r if i.get("series_hit")], [TODAY])  # ближайший экземпляр

    def test_reminders_and_notified(self):
        self.do(store.create, {"title": "x", "due": TODAY, "remind": "09:00"}, TODAY)
        self.series("y", "2026-12-01", {"freq": "day"}, remind="10:30")
        r = store.reminders(self.con, TODAY, TODAY, TODAY)
        self.assertEqual(sorted(i["remind"] for i in r), ["09:00", "10:30"])
        with self.con:
            store.mark_notified(self.con, r[0]["nkey"], sent_at=1)
        r2 = {i["nkey"]: i["sent_at"] for i in store.reminders(self.con, TODAY, TODAY, TODAY)}
        self.assertEqual(r2[r[0]["nkey"]], 1)

    def test_settings(self):
        s = self.do(store.put_settings, {"theme": "darcula", "morning_on": True})
        self.assertEqual((s["theme"], s["morning_on"], s["view"]), ("darcula", True, "month"))
        for bad in ({"theme": "pink"}, {"morning_time": "9:00"}, {"nope": 1}, {"show_done": 1}):
            with self.assertRaises(Bad):
                self.do(store.put_settings, bad)

    def test_export_import_roundtrip(self):
        self.do(store.create, {"title": "a"}, TODAY)
        s = self.series("b", "2026-12-01", {"freq": "day"})
        self.do(store.update_series, s["id"], TODAY, "one", {"done_at": 7}, TODAY)
        data = json.loads(json.dumps(store.export(self.con)))
        self.assertEqual(self.do(store.import_data, data, "merge"), {"added": 0})  # дублей нет
        self.do(store.import_data, data, "replace")
        self.assertEqual(self.on(TODAY), ["b✓"])
        self.assertEqual([i["title"] for i in self.view()["nodate"]], ["a"])

    def test_bad_import_changes_nothing(self):
        self.do(store.create, {"title": "a"}, TODAY)
        data = store.export(self.con)
        data["tasks"].append({"uid": "x", "title": ""})
        for bad in (data, {"format": "kanban-export", "version": 99}, {"x": 1}, []):
            with self.assertRaises(Bad):
                self.do(store.import_data, bad, "replace")
        self.assertEqual([i["title"] for i in self.view()["nodate"]], ["a"])

    def test_daily_backup_keeps_7(self):
        folder = os.path.join(self.tmp.name, "b")
        for d in range(1, 11):
            store.daily_backup(self.path, folder, f"2026-12-{d:02d}")
        self.assertEqual(sorted(os.listdir(folder))[0], "daily-2026-12-04.db")
        self.assertEqual(len(os.listdir(folder)), 7)

    def test_done_list_paged(self):
        for i in range(5):
            t = self.do(store.create, {"title": f"t{i}"}, TODAY)
            self.do(store.update_task, t["id"], {"done_at": 1000 + i}, TODAY)
        p1 = store.done_list(self.con, 1e15, 3, TODAY)
        self.assertEqual([i["title"] for i in p1["items"]], ["t4", "t3", "t2"])
        p2 = store.done_list(self.con, p1["items"][-1]["done_at"], 3, TODAY)
        self.assertEqual([i["title"] for i in p2["items"]], ["t1", "t0"])


class Migration(unittest.TestCase):
    def test_kanban_board_tasks(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            with closing(sqlite3.connect(path)) as con, con:  # схема старой доски
                con.execute("""CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, place TEXT NOT NULL DEFAULT '',
                    due TEXT, urgent INTEGER NOT NULL DEFAULT 0, done_at REAL, created REAL NOT NULL,
                    started_at REAL, steps TEXT NOT NULL DEFAULT '[]')""")
                rows = [("срочно", None, 1, None, "[]"), ("сегодня", TODAY, 0, None, "[]"), ("просрочено", "2026-11-20", 0, None, "[]"),
                        ("неделя", "2026-12-06", 0, None, '[{"t": "шаг", "d": true}]'), ("месяц", "2026-12-31", 0, None, "[]"),
                        ("мелочь", None, 0, None, "[]"), ("сделано", "2026-11-30", 0, 123.0, "[]")]
                for i, (t, due, urg, done, steps) in enumerate(rows):
                    con.execute("INSERT INTO tasks (title, due, urgent, done_at, created, steps) VALUES (?, ?, ?, ?, ?, ?)",
                                (t, due, urg, done, i, steps))
            store.init(path, store.D(TODAY))
            store.init(path, store.D("2027-01-01"))  # повторный запуск ничего не меняет
            with closing(store.connect(path)) as con:
                got = {r["title"]: (r["due"], r["done_at"]) for r in con.execute("SELECT * FROM tasks")}
                note = con.execute("SELECT note, legacy FROM tasks WHERE title = 'неделя'").fetchone()
            self.assertEqual(got, {"срочно": (TODAY, None), "сегодня": (TODAY, None), "просрочено": ("2026-11-20", None),
                                   "неделя": (None, None), "месяц": (None, None), "мелочь": (None, None),
                                   "сделано": ("2026-11-30", 123.0)})
            self.assertEqual(note["note"], "☑ шаг")
            self.assertEqual(json.loads(note["legacy"])["due"], "2026-12-06")  # старая дата не потеряна


class Calendars(Base):
    def test_calendars_are_separate(self):
        self.do(store.create, {"title": "мое"}, TODAY)
        self.do(store.create, {"title": "катино", "due": TODAY}, TODAY, "katya")
        self.do(store.create, {"title": "общее", "due": TODAY, "rule": {"freq": "day"}}, TODAY, "shared")
        titles = lambda cals: sorted(i["title"] for v in [store.view(self.con, TODAY, TODAY, TODAY, cals=cals)]
                                     for i in v["items"] + v["nodate"])
        self.assertEqual(titles(("dima",)), ["мое"])
        self.assertEqual(titles(("katya",)), ["катино"])
        self.assertEqual(titles(("shared",)), ["общее"])
        self.assertEqual([i["title"] for i in store.search(self.con, "о", TODAY, cals=("katya",))], ["катино"])
        self.assertRaises(Bad, store.view, self.con, TODAY, TODAY, TODAY, None, ("чужой",))

    def test_series_split_keeps_calendar(self):
        it = self.do(store.create, {"title": "йога", "due": TODAY, "rule": {"freq": "day"}}, TODAY, "katya")
        self.do(store.update_series, it["id"], "2026-12-04", "following", {"title": "йога 2"}, TODAY)
        self.do(store.detach, it["id"], TODAY, TODAY)
        self.assertEqual({r[0] for r in self.con.execute("SELECT cal FROM series UNION SELECT cal FROM tasks")}, {"katya"})

    def test_reminders_default_dima_and_shared(self):
        for cal in ("dima", "katya", "shared"):
            self.do(store.create, {"title": cal, "due": TODAY, "remind": "10:00"}, TODAY, cal)
        self.assertEqual(sorted(i["title"] for i in store.reminders(self.con, TODAY, TODAY, TODAY)), ["dima", "shared"])

    def test_films_and_export(self):
        self.do(store.add_film, {"title": "Брат", "who": "katya"})
        self.assertRaises(Bad, store.add_film, self.con, {"title": "x", "who": "кто-то"})
        self.do(store.create, {"title": "катино"}, TODAY, "katya")
        data = store.export(self.con)
        self.do(store.import_data, data, "replace")
        self.assertEqual([(f["title"], f["who"]) for f in store.films(self.con)], [("Брат", "katya")])
        self.assertEqual(self.con.execute("SELECT cal FROM tasks").fetchone()[0], "katya")
        fid = store.films(self.con)[0]["id"]
        self.do(store.delete_film, fid)
        self.assertEqual(store.films(self.con), [])


class Authors(Base):
    def test_author_kept_and_immutable(self):
        t = self.do(store.create, {"title": "от Кати", "author": "katya"}, TODAY)
        self.assertEqual(t["author"], "katya")
        self.assertEqual(self.do(store.update_task, t["id"], {"title": "x", "author": "dima"}, TODAY)["author"], "katya")
        s = self.do(store.update_task, t["id"], {"due": TODAY, "rule": {"freq": "day"}}, TODAY)  # → серия
        self.assertEqual(s["author"], "katya")
        self.do(store.update_series, s["id"], "2026-12-04", "following", {"title": "y"}, TODAY)
        self.assertEqual(self.do(store.detach, s["id"], TODAY, TODAY)["author"], "katya")
        self.assertEqual({i["author"] for i in self.view()["items"]}, {"katya"})
        self.assertIsNone(self.do(store.create, {"title": "моё"}, TODAY)["author"])
        self.assertRaises(Bad, store.create, self.con, {"title": "z", "author": "вася"}, TODAY)
        data = store.export(self.con)
        self.do(store.import_data, data, "replace")
        self.assertEqual({r[0] for r in self.con.execute("SELECT author FROM series")}, {"katya"})


if __name__ == "__main__":
    unittest.main()
