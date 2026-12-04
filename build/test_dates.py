# why-test: logic – the What's on date rules decide which day a visitor is told to turn up,
# and a slip there (a wrong "last Sunday", a fortnight off by a week) is silent in the build.
import datetime
import unittest

from dates import occurrences, parse_time, runs_on

D = datetime.date


def dates_of(activity, start, end):
    return [o["date"] for o in occurrences([activity], start, end)]


NOVEMBER = (D(2026, 11, 1), D(2026, 11, 30))


class Occurrences(unittest.TestCase):
    # November 2026 starts on a Sunday and has five Sundays (1, 8, 15, 22, 29).
    CASES = [
        ("last Sunday in a five-Sunday month",
         {"_block": "monthly", "day": "Sunday", "week": "Last"}, NOVEMBER, [D(2026, 11, 29)]),
        ("fourth Sunday is not the last one",
         {"_block": "monthly", "day": "Sunday", "week": "Fourth"}, NOVEMBER, [D(2026, 11, 22)]),
        ("monthly waits for its first date",
         {"_block": "monthly", "day": "Sunday", "week": "Last", "first_date": "2026-12-01"},
         (D(2026, 11, 1), D(2026, 12, 31)), [D(2026, 12, 27)]),
        ("fortnightly keeps to the weeks its first date fixes",
         {"_block": "fortnightly", "first_date": "2026-11-01"},
         (D(2026, 11, 10), D(2026, 11, 30)), [D(2026, 11, 15), D(2026, 11, 29)]),
        ("weekly skips a break and a called-off date",
         {"_block": "weekly", "day": "Wednesday",
          "pauses": [{"from": "2026-11-10", "to": "2026-11-12"}],
          "changes": [{"date": "2026-11-25", "cancelled": True}]},
         NOVEMBER, [D(2026, 11, 4), D(2026, 11, 18)]),
        ("weekly stops after its end date",
         {"_block": "weekly", "day": "Wednesday", "ends": "2026-11-15"},
         NOVEMBER, [D(2026, 11, 4), D(2026, 11, 11)]),
        ("one-off outside the window is left out",
         {"_block": "one-off", "date": "2026-12-05"}, NOVEMBER, []),
    ]

    def test_dates(self):
        for name, activity, (start, end), expected in self.CASES:
            with self.subTest(name):
                self.assertEqual(dates_of(activity, start, end), expected)

    def test_a_change_note_shows_on_its_date_only(self):
        a = {"_block": "weekly", "day": "Wednesday",
             "changes": [{"date": "2026-11-18", "note": "Guest speaker"}]}
        notes = {o["date"]: o["note"] for o in occurrences([a], *NOVEMBER)}
        self.assertEqual(notes[D(2026, 11, 18)], "Guest speaker")
        self.assertEqual(notes[D(2026, 11, 11)], "")

    def test_a_change_speaker_shows_on_its_date_only(self):
        a = {"_block": "fortnightly", "first_date": "2026-11-02",
             "changes": [{"date": "2026-11-16", "topic": "Christmas Crafts",
                          "presenter": "Jane Smith"}]}
        occs = {o["date"]: o for o in occurrences([a], *NOVEMBER)}
        self.assertEqual((occs[D(2026, 11, 16)]["topic"], occs[D(2026, 11, 16)]["presenter"]),
                         ("Christmas Crafts", "Jane Smith"))
        self.assertEqual((occs[D(2026, 11, 2)]["topic"], occs[D(2026, 11, 2)]["presenter_about"]), ("", ""))

    def test_a_one_off_carries_its_own_speaker(self):
        a = {"_block": "one-off", "date": "2026-11-30", "topic": "Christmas Crafts",
             "presenter": "Jane Smith", "presenter_about": "A local artist."}
        o = occurrences([a], *NOVEMBER)[0]
        self.assertEqual((o["topic"], o["presenter"], o["presenter_about"]),
                         ("Christmas Crafts", "Jane Smith", "A local artist."))

    def test_a_change_can_carry_the_speakers_role(self):
        a = {"_block": "fortnightly", "first_date": "2026-11-02",
             "changes": [{"date": "2026-11-16", "presenter": "Jane Smith", "presenter_role": "local artist"}]}
        occs = {o["date"]: o for o in occurrences([a], *NOVEMBER)}
        self.assertEqual(occs[D(2026, 11, 16)]["presenter_role"], "local artist")
        self.assertEqual(occs[D(2026, 11, 2)]["presenter_role"], "")

    def test_confirmed_until_and_a_ticked_change_confirm_dates(self):
        a = {"_block": "weekly", "day": "Sunday", "confirm_each_date": True,
             "confirmed_until": "2026-11-08",
             "changes": [{"date": "2026-11-22", "confirmed": True}]}
        status = {o["date"].day: o["status"] for o in occurrences([a], *NOVEMBER)}
        self.assertEqual(status, {1: "confirmed", 8: "confirmed", 15: "unconfirmed",
                                  22: "confirmed", 29: "unconfirmed"})

    def test_no_status_unless_the_activity_asks_for_it(self):
        acts = [{"_block": "weekly", "day": "Sunday", "confirmed_until": "2026-11-30"},
                {"_block": "one-off", "date": "2026-11-20", "confirm_each_date": True}]
        self.assertEqual({o["status"] for o in occurrences(acts, *NOVEMBER)}, {""})

    def test_same_day_sorts_by_time_with_untimed_last(self):
        acts = [{"_block": "one-off", "date": "2026-11-20", "title": t, "time": s}
                for t, s in [("Evening", "evening"), ("Late", "7pm"), ("Early", "10.30am")]]
        titles = [o["title"] for o in occurrences(acts, *NOVEMBER)]
        self.assertEqual(titles, ["Early", "Late", "Evening"])


class Times(unittest.TestCase):
    def test_parse_time(self):
        for s, expected in [("2pm", (14, 0)), ("2.30pm", (14, 30)), ("12pm", (12, 0)),
                            ("12am", (0, 0)), ("13pm", None), ("evening", None), ("", None)]:
            with self.subTest(s):
                self.assertEqual(parse_time(s), expected)


class RunsOn(unittest.TestCase):
    def test_change_dates_are_checked_against_the_rule(self):
        fortnightly = {"_block": "fortnightly", "first_date": "2026-11-01"}
        last_sunday = {"_block": "monthly", "day": "Sunday", "week": "Last"}
        for name, a, d, expected in [
            ("fortnightly on week", fortnightly, D(2026, 11, 15), True),
            ("fortnightly off week", fortnightly, D(2026, 11, 8), False),
            ("last Sunday", last_sunday, D(2026, 11, 29), True),
            ("another Sunday", last_sunday, D(2026, 11, 22), False),
        ]:
            with self.subTest(name):
                self.assertEqual(runs_on(a, d), expected)


if __name__ == "__main__":
    unittest.main()
