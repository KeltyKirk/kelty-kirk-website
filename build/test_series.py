# why-test: logic – an event in a series takes its time, description and sheets from the
# series file, and a slip (the series overriding a date's own time, or a missing series
# file blanking an event) would show visitors the wrong time without failing the build.
import datetime
import unittest

from dates import apply_location, apply_series, occurrences, series_key

D = datetime.date

SERIES = {"advent-bible-study": {
    "title": "Advent Bible Study", "kind": "group", "time": "10.30am",
    "description": "Four studies.", "attachments": [{"label": "Sheet", "file": "content/files/a.pdf"}],
}}


class Series(unittest.TestCase):
    def test_key_from_any_saved_form(self):
        for ref in ("advent-bible-study", "advent-bible-study.yml", "content/series/advent-bible-study.yml"):
            self.assertEqual(series_key(ref), "advent-bible-study")

    def test_event_takes_series_fields(self):
        o = occurrences([apply_series({"_block": "one-off", "series": "advent-bible-study.yml",
                                       "date": "2026-11-20"}, SERIES)], D(2026, 11, 1), D(2026, 12, 31))[0]
        self.assertEqual((o["title"], o["time"], o["kind"], o["series"]),
                         ("Advent Bible Study", "10.30am", "group", "advent-bible-study"))
        self.assertEqual(o["details"]["description"], "Four studies.")
        self.assertEqual(len(o["details"]["attachments"]), 1)

    def test_hidden_place_reaches_every_date(self):
        series = {"s": {"title": "Study", "time": "10am", "hide_place": True}}
        o = occurrences([apply_series({"_block": "one-off", "series": "s", "date": "2026-12-04"}, series)],
                        D(2026, 12, 1), D(2026, 12, 31))[0]
        self.assertTrue(o["hide_place"])
        plain = occurrences([{"_block": "one-off", "title": "X", "date": "2026-12-04"}],
                            D(2026, 12, 1), D(2026, 12, 31))[0]
        self.assertFalse(plain["hide_place"])

    def test_own_time_wins(self):
        a = apply_series({"_block": "one-off", "series": "advent-bible-study", "date": "2026-12-11",
                          "time": "12pm"}, SERIES)
        self.assertEqual(a["time"], "12pm")

    def test_without_series_unchanged(self):
        a = {"_block": "one-off", "title": "Carol service", "date": "2026-12-27", "time": ""}
        self.assertIs(apply_series(a, SERIES), a)

    def test_missing_series_unchanged(self):
        a = {"_block": "one-off", "title": "X", "series": "gone", "date": "2026-12-27"}
        self.assertIs(apply_series(a, SERIES), a)


LOCATIONS = {"kelty-kirk-sanctuary": {"name": "Kelty Kirk: sanctuary", "address": "Oakfield Street",
                                      "map_link": "access-and-parking.html"}}


class Locations(unittest.TestCase):
    def test_location_fills_venue(self):
        a = apply_location({"title": "X", "location": "kelty-kirk-sanctuary.yml"}, LOCATIONS)
        self.assertEqual((a["venue"], a["address"], a["map_link"]),
                         ("Kelty Kirk: sanctuary", "Oakfield Street", "access-and-parking.html"))

    def test_typed_venue_wins(self):
        a = {"title": "X", "location": "kelty-kirk-sanctuary", "venue": "Benarty View"}
        self.assertIs(apply_location(a, LOCATIONS), a)

    def test_series_location_reaches_event(self):
        series = {"s": {"location": "kelty-kirk-sanctuary"}}
        a = apply_location(apply_series({"title": "X", "series": "s"}, series), LOCATIONS)
        self.assertEqual(a["venue"], "Kelty Kirk: sanctuary")

    def test_event_venue_beats_series_location(self):
        series = {"s": {"location": "kelty-kirk-sanctuary", "address": "Oakfield Street"}}
        a = apply_location(apply_series({"title": "X", "series": "s", "venue": "Benarty View"}, series),
                           LOCATIONS)
        self.assertEqual((a["venue"], a.get("address")), ("Benarty View", None))

    def test_no_location_unchanged(self):
        a = {"title": "X", "venue": "Benarty View"}
        self.assertIs(apply_location(a, LOCATIONS), a)


if __name__ == "__main__":
    unittest.main()
