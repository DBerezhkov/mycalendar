"""python3 -m unittest test_recur — правила повторения."""
import unittest
from datetime import date as D

from recur import dates, clean_rule


def ds(rule, start, lo, hi):
    s = D.fromisoformat(start)
    r = clean_rule(rule, s)
    assert r, rule
    return [d.isoformat() for d in dates(r, s, D.fromisoformat(lo), D.fromisoformat(hi))]


class Dates(unittest.TestCase):
    def test_daily_and_every_other_day(self):
        self.assertEqual(ds({"freq": "day"}, "2026-12-30", "2026-12-29", "2027-01-02"),
                         ["2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02"])  # переход года
        self.assertEqual(ds({"freq": "day", "interval": 2}, "2026-12-01", "2026-12-04", "2026-12-10"),
                         ["2026-12-05", "2026-12-07", "2026-12-09"])  # окно не с начала серии

    def test_weekdays_and_several_days(self):
        wd = {"freq": "week", "days": [0, 1, 2, 3, 4]}
        self.assertEqual(ds(wd, "2026-12-03", "2026-12-01", "2026-12-08"),  # старт в чт
                         ["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"])
        self.assertEqual(ds({"freq": "week", "days": [0, 2, 4]}, "2026-11-30", "2026-11-30", "2026-12-06"),
                         ["2026-11-30", "2026-12-02", "2026-12-04"])

    def test_every_two_weeks_mon_fri(self):
        r = {"freq": "week", "interval": 2, "days": [0, 4]}
        self.assertEqual(ds(r, "2026-11-30", "2026-11-30", "2026-12-31"),
                         ["2026-11-30", "2026-12-04", "2026-12-14", "2026-12-18", "2026-12-28"])
        # окно далеко от старта — те же недели по чётности
        self.assertEqual(ds(r, "2026-11-30", "2027-01-01", "2027-01-15"), ["2027-01-01", "2027-01-11", "2027-01-15"])

    def test_monthly_31st_skips_short_months(self):
        self.assertEqual(ds({"freq": "month"}, "2027-01-31", "2027-01-01", "2027-06-30"),
                         ["2027-01-31", "2027-03-31", "2027-05-31"])

    def test_monthly_last_day(self):
        self.assertEqual(ds({"freq": "month", "monthly": "last"}, "2027-01-31", "2027-01-01", "2028-03-31")[:3],
                         ["2027-01-31", "2027-02-28", "2027-03-31"])
        self.assertIn("2028-02-29", ds({"freq": "month", "monthly": "last"}, "2027-01-31", "2028-02-01", "2028-02-29"))

    def test_monthly_nth_weekday(self):
        first_mon = {"freq": "month", "monthly": "nth", "nth": 1, "wd": 0}
        self.assertEqual(ds(first_mon, "2026-12-07", "2026-12-01", "2027-02-28"), ["2026-12-07", "2027-01-04", "2027-02-01"])
        last_fri = {"freq": "month", "monthly": "nth", "nth": -1, "wd": 4}
        self.assertEqual(ds(last_fri, "2026-12-25", "2026-12-01", "2027-02-28"), ["2026-12-25", "2027-01-29", "2027-02-26"])

    def test_yearly_and_feb_29(self):
        self.assertEqual(ds({"freq": "year"}, "2026-09-15", "2026-01-01", "2028-12-31"), ["2026-09-15", "2027-09-15", "2028-09-15"])
        self.assertEqual(ds({"freq": "year"}, "2024-02-29", "2024-01-01", "2032-12-31"), ["2024-02-29", "2028-02-29", "2032-02-29"])

    def test_until_inclusive_and_count(self):
        self.assertEqual(ds({"freq": "day", "until": "2026-12-03"}, "2026-12-01", "2026-12-01", "2026-12-31"),
                         ["2026-12-01", "2026-12-02", "2026-12-03"])
        # count считается от начала серии, даже если окно позже
        self.assertEqual(ds({"freq": "week", "days": [0, 3], "count": 3}, "2026-11-30", "2026-12-03", "2026-12-31"),
                         ["2026-12-03", "2026-12-07"])

    def test_before_start_empty(self):
        self.assertEqual(ds({"freq": "day"}, "2026-12-10", "2026-12-01", "2026-12-09"), [])

    def test_jump_to_window_matches_full_scan(self):
        import random
        from datetime import timedelta
        rnd = random.Random(7)
        for _ in range(400):
            start = D(2020, 1, 1) + timedelta(days=rnd.randrange(3000))
            raw = {"freq": rnd.choice(["day", "week", "month", "year"]), "interval": rnd.randint(1, 5)}
            if raw["freq"] == "week":
                raw["days"] = rnd.sample(range(7), rnd.randint(1, 7))
            if raw["freq"] == "month":
                raw["monthly"] = rnd.choice(["day", "last", "nth"])
            r = clean_rule(raw, start)
            lo = start + timedelta(days=rnd.randrange(-50, 4000))
            hi = lo + timedelta(days=rnd.randrange(0, 60))
            full = [d for d in dates(r, start, start, hi) if d >= lo]
            self.assertEqual(dates(r, start, lo, hi), full, (r, start, lo, hi))


class Clean(unittest.TestCase):
    def test_valid_filled_with_defaults(self):
        self.assertEqual(clean_rule({"freq": "week"}, D(2026, 12, 2)),
                         {"freq": "week", "interval": 1, "days": [2], "until": None, "count": None})
        self.assertEqual(clean_rule({"freq": "month", "monthly": "nth"}, D(2026, 12, 25)),
                         {"freq": "month", "interval": 1, "monthly": "nth", "nth": -1, "wd": 4, "until": None, "count": None})
        self.assertEqual(clean_rule({"freq": "month", "monthly": "nth"}, D(2026, 12, 7))["nth"], 1)

    def test_invalid(self):
        for bad in ({"freq": "hour"}, {"freq": "day", "interval": 0}, {"freq": "day", "interval": "2"},
                    {"freq": "week", "days": [7]}, {"freq": "week", "days": []}, {"freq": "day", "until": "2026-13-01"},
                    {"freq": "day", "count": 0}, {"freq": "day", "count": True}, {"freq": "month", "monthly": "x"},
                    {"freq": "day", "until": "2026-12-01", "count": 2}, "daily", None):
            self.assertIsNone(clean_rule(bad, D(2026, 12, 2)), bad)


if __name__ == "__main__":
    unittest.main()
