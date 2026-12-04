# why-test: logic – the span a visitor picks decides which dates they are told about, and a
# calendar file that breaks RFC 5545 fails to import with no sign on the site; the page script
# and the build each carry a copy of the rules, so these also check that the two agree.
import datetime
import json
import os
import re
import shutil
import subprocess
import unittest

import pick

D = datetime.date
TODAY, HORIZON = D(2026, 11, 28), D(2027, 1, 31)
NODE = shutil.which("node")
GROUPS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "groups.html")


def run_js(expr):
    """The value of a JS expression, evaluated after the page script's pure functions."""
    script = pick.PICK_CORE_JS + "\nprocess.stdout.write(JSON.stringify(%s));" % expr
    out = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def unfold(ics):
    """The logical lines of a calendar file, checking each physical line on the way."""
    assert ics.endswith("\r\n"), "file must end with CRLF"
    physical = ics[:-2].split("\r\n")
    for line in physical:
        assert len(line.encode("utf-8")) <= 75, "line over 75 octets: %r" % line
        assert "\n" not in line and "\r" not in line, "bare line break in %r" % line
    logical = []
    for line in physical:
        if line.startswith(" "):
            logical[-1] += line[1:]
        else:
            logical.append(line)
    return logical


def check_calendar(test, ics, expect_events):
    lines = unfold(ics)
    test.assertEqual(lines[0], "BEGIN:VCALENDAR")
    test.assertEqual(lines[-1], "END:VCALENDAR")
    test.assertIn("VERSION:2.0", lines)
    events, current = [], None
    for line in lines[1:-1]:
        if line == "BEGIN:VEVENT":
            test.assertIsNone(current, "nested VEVENT")
            current = []
        elif line == "END:VEVENT":
            events.append(current)
            current = None
        elif current is not None:
            current.append(line)
    test.assertIsNone(current, "VEVENT left open")
    test.assertEqual(len(events), expect_events)
    for ev in events:
        names = [l.split(":", 1)[0].split(";", 1)[0] for l in ev]
        for required in ("UID", "DTSTAMP", "DTSTART", "SUMMARY"):
            test.assertEqual(names.count(required), 1, "%s once in %r" % (required, ev))
        start = next(l for l in ev if l.startswith("DTSTART"))
        test.assertRegex(start, r"^DTSTART(:\d{8}T\d{6}|;VALUE=DATE:\d{8})$")
        stamp = next(l for l in ev if l.startswith("DTSTAMP"))
        test.assertRegex(stamp, r"^DTSTAMP:\d{8}T\d{6}Z$")
    return events


def event(d, key, title, extra=()):
    lines = ["BEGIN:VEVENT", "UID:%s-%s@keltykirk" % (key, d.strftime("%Y%m%d")),
             "DTSTAMP:20261128T031500Z", "DTSTART:%sT110000" % d.strftime("%Y%m%d"),
             "SUMMARY:%s" % pick.ics_escape(title)] + list(extra) + ["END:VEVENT"]
    return {"date": d, "key": key, "line": "  11am: %s" % title, "ics": pick.ics_block(lines)}


EVENTS = [
    event(D(2026, 11, 29), "a0", "Sunday worship"),
    event(D(2026, 12, 2), "a1", "Coffee and chat",
          ["DESCRIPTION:" + pick.ics_escape("They meet in the church hall, by the side door; "
                                            "bring a friend. Teas, coffees and home baking – all welcome.")]),
    event(D(2026, 12, 6), "a0", "Sunday worship"),
    event(D(2026, 12, 25), "a2", "Christmas Day service"),
    event(D(2027, 1, 31), "a0", "Sunday worship"),
]


class Spans(unittest.TestCase):
    CASES = [
        ("this week runs from Saturday to Sunday", ("week", TODAY, HORIZON, None, None, None),
         (TODAY, D(2026, 11, 29), None)),
        ("this week on a Sunday is that day", ("week", D(2026, 11, 29), HORIZON, None, None, None),
         (D(2026, 11, 29), D(2026, 11, 29), None)),
        ("this week from a Monday runs to Sunday", ("week", D(2026, 11, 30), HORIZON, None, None, None),
         (D(2026, 11, 30), D(2026, 12, 6), None)),
        ("next 4 weeks is 28 days", ("28", TODAY, HORIZON, None, None, None), (TODAY, D(2026, 12, 25), None)),
        ("a preset stops at the last date held", ("28", D(2027, 1, 20), HORIZON, None, None, None),
         (D(2027, 1, 20), HORIZON, None)),
        ("the current month starts today", ("month", TODAY, HORIZON, None, None, D(2026, 11, 1)),
         (TODAY, D(2026, 11, 30), None)),
        ("a later month runs in full, across the new year", ("month", TODAY, HORIZON, None, None, D(2027, 1, 1)),
         (D(2027, 1, 1), D(2027, 1, 31), None)),
        ("december ends on the 31st", ("month", TODAY, HORIZON, None, None, D(2026, 12, 1)),
         (D(2026, 12, 1), D(2026, 12, 31), None)),
        ("a month past the last date held", ("month", TODAY, HORIZON, None, None, D(2027, 2, 1)),
         (None, None, "range")),
        ("chosen dates as given", ("custom", TODAY, HORIZON, D(2026, 12, 1), D(2026, 12, 1), None),
         (D(2026, 12, 1), D(2026, 12, 1), None)),
        ("chosen dates need both ends", ("custom", TODAY, HORIZON, D(2026, 12, 1), None, None),
         (None, None, "missing")),
        ("chosen dates the wrong way round", ("custom", TODAY, HORIZON, D(2026, 12, 9), D(2026, 12, 1), None),
         (None, None, "order")),
        ("chosen dates before today", ("custom", TODAY, HORIZON, D(2026, 11, 1), D(2026, 12, 1), None),
         (None, None, "range")),
        ("chosen dates past the last date held", ("custom", TODAY, HORIZON, D(2027, 1, 1), D(2027, 2, 1), None),
         (None, None, "range")),
    ]

    def test_build_spans(self):
        for name, args, expected in self.CASES:
            with self.subTest(name):
                self.assertEqual(pick.span_bounds(*args), expected)

    @unittest.skipUnless(NODE, "Node is not installed")
    def test_page_script_agrees(self):
        iso = lambda d: d.isoformat() if d else ""
        calls = ", ".join("pickSpan(%s)" % ", ".join(json.dumps(v if isinstance(v, str) else iso(v)) for v in args)
                          for _, args, _ in self.CASES)
        got = run_js("[%s]" % calls)
        for (name, _, (start, end, problem)), js in zip(self.CASES, got):
            with self.subTest(name):
                self.assertEqual((js["start"], js["end"], js["problem"]),
                                 (start.isoformat() if start else None, end.isoformat() if end else None, problem))

    @unittest.skipUnless(NODE, "Node is not installed")
    def test_page_script_dates_cross_the_clock_change_and_new_year(self):
        self.assertEqual(run_js('[pickAddDays("2027-03-27", 2), pickAddDays("2026-12-30", 6), '
                                'pickLongdate("2027-01-01")]'),
                         ["2027-03-29", "2027-01-05", "Friday 1 January"])


class Text(unittest.TestCase):
    def test_only_the_span_and_laid_out_by_day(self):
        got = pick.span_text("Kelty Kirk", D(2026, 11, 29), D(2026, 12, 6), EVENTS)
        self.assertEqual(got, "Kelty Kirk\nWhat’s on, Sunday 29 November to Sunday 6 December\n\n"
                              "Sunday 29 November\n  11am: Sunday worship\n\n"
                              "Wednesday 2 December\n  11am: Coffee and chat\n\n"
                              "Sunday 6 December\n  11am: Sunday worship\n")

    def test_empty_span_says_so(self):
        got = pick.span_text("Kelty Kirk", D(2026, 12, 10), D(2026, 12, 10), EVENTS)
        self.assertIn("What’s on, Thursday 10 December\n\nNothing is on for these dates.", got)

    def test_status_counts(self):
        self.assertEqual(pick.span_status(1, TODAY, TODAY), "1 event on Saturday 28 November")
        self.assertEqual(pick.span_status(3, TODAY, D(2026, 12, 4)),
                         "3 events, Saturday 28 November to Friday 4 December")

    @unittest.skipUnless(NODE, "Node is not installed")
    def test_page_script_writes_the_same_text(self):
        js_events = [{"d": e["date"].isoformat(), "a": e["key"], "t": e["line"]} for e in EVENTS]
        for start, end in ((D(2026, 11, 29), D(2026, 12, 6)), (D(2026, 12, 10), D(2026, 12, 10)), (TODAY, HORIZON)):
            with self.subTest(start=start, end=end):
                got = run_js("[pickText('Kelty Kirk', %r, %r, %s), pickStatus(4, %r, %r)]"
                             % (start.isoformat(), end.isoformat(), json.dumps(js_events),
                                start.isoformat(), end.isoformat()))
                self.assertEqual(got, [pick.span_text("Kelty Kirk", start, end, EVENTS),
                                       pick.span_status(4, start, end)])


class CalendarSubset(unittest.TestCase):
    def test_fold_keeps_lines_short_and_utf8_whole(self):
        line = "DESCRIPTION:" + "Teas – coffees – " * 10
        folded = pick.ics_fold(line)
        for part in folded.split("\r\n"):
            self.assertLessEqual(len(part.encode("utf-8")), 75)
        self.assertEqual(folded.replace("\r\n ", ""), line)

    def test_build_subset_is_valid(self):
        chosen = [e["ics"] for e in EVENTS if e["key"] == "a1"]
        events = check_calendar(self, pick.ics_calendar("Kelty Kirk", chosen), 1)
        desc = next(l for l in events[0] if l.startswith("DESCRIPTION:"))
        self.assertIn("by the side door\\; bring a friend", desc)

    @unittest.skipUnless(NODE, "Node is not installed")
    def test_page_script_subset_is_valid(self):
        js_events = [{"d": e["date"].isoformat(), "a": e["key"], "t": e["line"], "i": e["ics"]} for e in EVENTS]
        ics = run_js("pickIcs(%s, %s, pickInSpan(%s, '2026-11-28', '2026-12-31', {a0: true, a1: true, a2: false}))"
                     % (json.dumps(pick.ics_head("Kelty Kirk")), json.dumps(pick.ICS_FOOT), json.dumps(js_events)))
        check_calendar(self, ics, 3)

    @unittest.skipUnless(NODE and os.path.exists(GROUPS), "needs Node and a built groups.html")
    def test_built_page_data_makes_a_valid_file(self):
        with open(GROUPS, encoding="utf-8") as f:
            page = f.read()
        found = re.search(r'<script type="application/json" id="pick-data">(.*?)</script>', page, re.S)
        self.assertIsNotNone(found)
        data = json.loads(found.group(1))
        first = data["events"][0]["a"] if data["events"] else ""
        keep = json.dumps({first: True})
        ics = run_js("(function (data) { return pickIcs(data.head, data.foot, pickInSpan(data.events, "
                     "data.events.length ? data.events[0].d : '', data.horizon, %s)); })(%s)"
                     % (keep, json.dumps(data)))
        check_calendar(self, ics, sum(1 for e in data["events"] if e["a"] == first))


# why-test: logic – the steps decide when a visitor may move on and which activities they are
# offered; a slip strands them on a step or lets them reach Download with nothing chosen.
class Steps(unittest.TestCase):
    @unittest.skipUnless(NODE, "Node is not installed")
    def test_what_stops_each_step(self):
        ok, bad = {"start": "2026-12-01", "end": "2026-12-07", "problem": None}, {"problem": "order"}
        got = run_js('[pickProblem(1, %s, {}, 0), pickProblem(1, %s, {}, 0), pickProblem(2, %s, {}, 0), '
                     'pickProblem(2, %s, {a1: true}, 0), pickProblem(2, %s, {a1: true}, 2), pickProblem(3, %s, {}, 0)]'
                     % ((json.dumps(ok), json.dumps(bad)) + (json.dumps(ok),) * 4))
        self.assertEqual(got, ["", "order", "empty", "none", "", ""])

    @unittest.skipUnless(NODE, "Node is not installed")
    def test_only_activities_with_a_date_in_the_span(self):
        js_events = [{"d": e["date"].isoformat(), "a": e["key"]} for e in EVENTS]
        self.assertEqual(run_js("pickActsInSpan(%s, '2026-12-01', '2026-12-24')" % json.dumps(js_events)),
                         {"a1": True, "a0": True})
        self.assertEqual(run_js("pickActsInSpan(%s, '2026-12-26', '2027-01-30')" % json.dumps(js_events)), {})

    @unittest.skipUnless(NODE, "Node is not installed")
    def test_last_step_finishes(self):
        self.assertEqual(run_js("[pickNextLabel(1, 4), pickNextLabel(3, 4), pickNextLabel(4, 4)]"),
                         ["Next", "Next", "Finish"])


# why-test: logic – the plain text list is read aloud and printed, so the church's own
# address after every church room doubles each line for no new fact.
class Where(unittest.TestCase):
    HOME = "Oakfield Street, Kelty, Fife KY4 0DA"

    def test_home_address_is_implied(self):
        self.assertEqual(pick.plain_where("Kelty Kirk: church hall", "Oakfield Street, Kelty, Fife KY4 0DA",
                                          self.HOME), "Kelty Kirk: church hall")

    def test_other_address_kept(self):
        self.assertEqual(pick.plain_where("Kelty Kirk Charity Shop", "Main Street, Kelty, KY4 0AA", self.HOME),
                         "Kelty Kirk Charity Shop, Main Street, Kelty, KY4 0AA")

    def test_no_venue_no_text(self):
        self.assertEqual(pick.plain_where("", "Main Street", self.HOME), "")


ACTS = [{"key": "a0", "kind": "worship", "title": "Sunday worship", "when": "Sundays"},
        {"key": "a1", "kind": "social", "title": "Coffee and chat", "when": "Wednesdays"},
        {"key": "a2", "kind": "worship", "title": "Christmas Day service", "when": "Friday 25 December"}]
KINDS = [("worship", "Worship", "<svg></svg>"), ("social", "Social", "<svg></svg>")]


# why-test: contract – the section must stay closed until asked, keep its no-script text and
# give every step a real heading; duplicate ids break labels and the step headings' focus.
class Markup(unittest.TestCase):
    def setUp(self):
        self.page = pick.section_html("Kelty Kirk", TODAY, HORIZON, ACTS, EVENTS, KINDS)

    def test_ids_unique(self):
        ids = re.findall(r'\sid="([^"]+)"', self.page)
        self.assertEqual(len(ids), len(set(ids)), sorted(i for i in ids if ids.count(i) > 1))

    def test_closed_with_text_fallback(self):
        fold = re.search(r'<details[^>]*data-pick-fallback[^>]*>', self.page)
        self.assertIsNotNone(fold)
        self.assertNotIn("open", fold.group(0))
        self.assertIn('href="whats-on.ics"', self.page)
        self.assertIn("Sunday 29 November\n  11am: Sunday worship", self.page)

    def test_four_step_headings(self):
        heads = re.findall(r'<h3 class="pick__steph" id="pick-step-(\d)"[^>]*>'
                           r'<span class="pick__stepno">Step (\d) of 4</span> ([^<]+)</h3>', self.page)
        self.assertEqual([(a, b) for a, b, _ in heads], [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4")])

    def test_controls_labelled(self):
        for tag in re.findall(r'<(?:input|select)\b[^>]*>', self.page):
            with self.subTest(tag):
                self.assertTrue(re.search(r'<label[^>]*>(?:(?!</label>).)*' + re.escape(tag), self.page, re.S))


# why-test: logic – a tag such as a closing script tag inside a script's text ends the script
# early, and the rest of the code shows on the page as text.
class InlineScripts(unittest.TestCase):
    def test_no_tags_inside_the_page_script(self):
        body = pick.PICK_SCRIPT[len("<script>"):-len("</script>")]
        for bad in ("</", "<!--", "<script"):
            self.assertNotIn(bad, body.lower())

    @unittest.skipUnless(os.path.exists(GROUPS), "needs a built site")
    def test_no_tags_inside_any_built_script(self):
        root = os.path.dirname(GROUPS)
        for name in sorted(n for n in os.listdir(root) if n.endswith(".html")):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                page = f.read()
            for body in re.findall(r'<script\b[^>]*>(.*?)</script>', page, re.S | re.I):
                with self.subTest(name):
                    self.assertNotIn("<!--", body)
                    self.assertNotIn("<script", body.lower())


if __name__ == "__main__":
    unittest.main()
