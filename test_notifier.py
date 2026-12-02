"""python3 -m unittest test_notifier — что и когда показывать (без запуска notify-send)."""
import unittest
from zoneinfo import ZoneInfo

from notifier import at_ms, due, summaries

TZ = ZoneInfo("Europe/Berlin")
H = 3600 * 1000


def item(remind="09:00", sent_at=None, snooze_until=None, date="2026-12-02"):
    return {"key": "t1", "nkey": f"t1@{date}T{remind}", "kind": "task", "id": 1, "title": "x", "date": date,
            "remind": remind, "sent_at": sent_at, "snooze_until": snooze_until}


class Due(unittest.TestCase):
    def test_time_in_zone_and_dst(self):
        self.assertEqual(at_ms("2026-12-02", "09:00", TZ), 1796198400000)  # 08:00 UTC зимой
        self.assertEqual(at_ms("2026-07-01", "09:00", TZ) % (24 * H), 7 * H)  # летом 07:00 UTC

    def test_before_at_after(self):
        t = at_ms("2026-12-02", "09:00", TZ)
        self.assertEqual(due([item()], t - 1, TZ), [])
        self.assertEqual(len(due([item()], t, TZ)), 1)
        self.assertEqual(len(due([item()], t + 11 * H, TZ)), 1)  # проснулись через 11 ч — ещё актуально
        self.assertEqual(due([item()], t + 13 * H, TZ), [])      # слишком старое — не шлём

    def test_sent_once(self):
        t = at_ms("2026-12-02", "09:00", TZ)
        self.assertEqual(due([item(sent_at=t)], t + 60_000, TZ), [])

    def test_snooze(self):
        t = at_ms("2026-12-02", "09:00", TZ)
        snoozed = item(sent_at=t, snooze_until=t + 15 * 60_000)
        self.assertEqual(due([snoozed], t + 10 * 60_000, TZ), [])
        self.assertEqual(len(due([snoozed], t + 15 * 60_000, TZ)), 1)
        again = item(sent_at=t + 15 * 60_000, snooze_until=t + 15 * 60_000)  # отложенное уже показали
        self.assertEqual(due([again], t + 20 * 60_000, TZ), [])


class Summaries(unittest.TestCase):
    def r(self, planned=5, done=2, overdue=1, sent=(), on=True):
        return {"settings": {"morning_on": on, "morning_time": "10:00", "evening_on": on, "evening_time": "21:00"},
                "summary": {"planned": planned, "done": done, "overdue": overdue}, "sent": list(sent)}

    def test_morning_and_evening(self):
        d = "2026-12-02"
        m, e = at_ms(d, "10:00", TZ), at_ms(d, "21:00", TZ)
        self.assertEqual(summaries(self.r(), d, m - 1, TZ), [])
        self.assertEqual(summaries(self.r(), d, m, TZ),
                         [("morning:2026-12-02", "На сегодня запланировано 5 задач. Просроченных задач: 1.")])
        out = dict(summaries(self.r(sent=["morning:2026-12-02"]), d, e, TZ))
        self.assertEqual(out, {"evening:2026-12-02": "Сегодня выполнено 2 из 5 задач. Осталось 3 задачи."})

    def test_off_sent_or_all_done(self):
        d = "2026-12-02"
        e = at_ms(d, "21:00", TZ)
        self.assertEqual(summaries(self.r(on=False), d, e, TZ), [])
        self.assertEqual(summaries(self.r(sent=["morning:2026-12-02", "evening:2026-12-02"]), d, e, TZ), [])
        # всё сделано — вечером молчим, но отмечаем, чтобы не проверять снова
        self.assertEqual(dict(summaries(self.r(done=5, sent=["morning:2026-12-02"]), d, e, TZ)), {"evening:2026-12-02": None})


if __name__ == "__main__":
    unittest.main()
