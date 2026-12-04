"""The Build your own list section of What's on: a visitor picks a span of
dates and which activities to include, sees them as plain text, and can
download them as a calendar file, copy them or print them. Everything is
built into the page; the script only filters what is already there, so
nothing is sent anywhere and no choice is kept after the page closes.

The span rules and the text are written twice, once here for the page as
built (which a visitor with no script sees) and once in PICK_CORE_JS for the
visitor's own day. test_pick.py runs both on the same cases so the two
cannot drift apart."""

import datetime, html, json

# The spans offered, in order. "month" takes a month from the list beside
# it; "custom" takes the two dates a visitor enters.
PRESETS = [("week", "This Week"), ("28", "Next 4 Weeks"), ("month", "A Month"), ("custom", "Other dates")]
DEFAULT_PRESET = "28"

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]


def longdate(d):
    return "%s %d %s" % (DAY_NAMES[d.weekday()], d.day, MONTH_NAMES[d.month - 1])


def span_bounds(preset, today, horizon, start=None, end=None, month=None):
    """(start, end, problem) for a span: problem is None, "missing", "order"
    or "range", and the dates are None whenever there is a problem. This
    week runs from today to the coming Sunday; a month starts no earlier than
    today; nothing runs past horizon, the last date the page holds. month is
    the first day of the month chosen."""
    if preset == "week":
        return today, min(today + datetime.timedelta(days=6 - today.weekday()), horizon), None
    if preset == "28":
        return today, min(today + datetime.timedelta(days=27), horizon), None
    if preset == "month":
        if not month:
            return None, None, "missing"
        following = datetime.date(month.year + month.month // 12, month.month % 12 + 1, 1)
        start, end = max(month, today), min(following - datetime.timedelta(days=1), horizon)
        return (start, end, None) if start <= end else (None, None, "range")
    if not start or not end:
        return None, None, "missing"
    if start > end:
        return None, None, "order"
    if start < today or end > horizon:
        return None, None, "range"
    return start, end, None


def span_heading(start, end):
    if start == end:
        return "What’s on, %s" % longdate(start)
    return "What’s on, %s to %s" % (longdate(start), longdate(end))


def span_text(site, start, end, events):
    """The plain text for the events (dicts with date and line, in date
    order) that fall from start to end, laid out as whats-on.txt is."""
    blocks, day, lines = [], None, []
    for e in events:
        if not start <= e["date"] <= end:
            continue
        if e["date"] != day:
            if lines:
                blocks.append("\n".join(lines))
            day, lines = e["date"], [longdate(e["date"])]
        lines.append(e["line"])
    if lines:
        blocks.append("\n".join(lines))
    body = "\n\n".join(blocks) if blocks else "Nothing is on for these dates."
    return "%s\n%s\n\n%s\n" % (site, span_heading(start, end), body)


def plain_where(venue, address, home):
    """Where an event is, for a plain text line: the place name, then its
    address unless it is home, the church's own address, which the name of
    any church building already implies."""
    venue, address = (venue or "").strip(), (address or "").strip()
    if not venue:
        return ""
    squash = lambda s: " ".join(s.replace(",", " ").lower().split())
    if address and squash(address) != squash(home or ""):
        return "%s, %s" % (venue, address)
    return venue


def span_status(count, start, end):
    noun = "event" if count == 1 else "events"
    if start == end:
        return "%d %s on %s" % (count, noun, longdate(start))
    return "%d %s, %s to %s" % (count, noun, longdate(start), longdate(end))


def ics_escape(s):
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics_fold(line):
    """Folds a property line to 75 octets or fewer, as RFC 5545 requires,
    breaking only on UTF-8 byte boundaries; each continuation line starts with
    a single space, which counts towards its own 75."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts, start, limit = [], 0, 75
    while start < len(data):
        end = min(start + limit, len(data))
        while end < len(data) and (data[end] & 0xC0) == 0x80:
            end -= 1
        parts.append(data[start:end].decode("utf-8"))
        start, limit = end, 74
    return "\r\n ".join(parts)


def ics_block(lines):
    """Property lines folded and each ended with CRLF, ready to join."""
    return "".join(ics_fold(l) + "\r\n" for l in lines)


def ics_head(site):
    return ics_block(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Kelty Kirk//What's on//EN",
                      "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:%s" % ics_escape(site),
                      "X-WR-TIMEZONE:Europe/London"])


ICS_FOOT = "END:VCALENDAR\r\n"


def ics_calendar(site, vevent_blocks):
    """A whole calendar file from VEVENT blocks already made by ics_block."""
    return ics_head(site) + "".join(vevent_blocks) + ICS_FOOT


# The chip shown when every activity of a kind is chosen.
KIND_ALL = {"worship": "All worship", "group": "All groups and clubs", "social": "All social events",
            "activity": "All sport and exercise", "special": "All special events"}


def _e(s):
    return html.escape(s or "", quote=True)


def months_between(today, horizon):
    y, m, out = today.year, today.month, []
    while datetime.date(y, m, 1) <= horizon:
        out.append(datetime.date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


CLOSE_ICON = ('<svg class="pick__x" viewBox="0 0 20 20" aria-hidden="true" focusable="false">'
              '<path d="M5 5l10 10M15 5L5 15" fill="none" stroke="currentColor" stroke-width="2" '
              'stroke-linecap="round"/></svg>')

# One question per step, in the order a visitor thinks about it.
STEPS = ["Pick the dates", "Pick the activities", "Check your list", "Download, copy or print"]


def step_open(n, title):
    """The start of step n: a section named by its heading, which carries the
    step count so a screen reader hears both when focus lands on it. Only the
    first step shows until the script moves on."""
    return ('<section class="pick__step" data-pick-step="%d" aria-labelledby="pick-step-%d"%s>'
            '<h3 class="pick__steph" id="pick-step-%d" tabindex="-1">'
            '<span class="pick__stepno">Step %d of %d</span> %s</h3>'
            % (n, n, "" if n == 1 else " hidden", n, n, len(STEPS), _e(title)))


def section_html(site, today, horizon, activities, events, kinds):
    """The section's markup. activities: dicts with key, kind, title and
    when, in the order to list them. events: dicts with date, key, line and
    ics, in date order. kinds: (kind, label, icon markup) in the order to
    show them. With no script the section is the default span as text in a
    closed disclosure; the script swaps that for a button that opens the
    steps in a dialog."""
    start, end, _ = span_bounds(DEFAULT_PRESET, today, horizon)
    shown = [e for e in events if start <= e["date"] <= end]
    used = [k for k in kinds if any(a["kind"] == k[0] for a in activities)]
    data = {"site": site, "horizon": horizon.isoformat(), "head": ics_head(site), "foot": ICS_FOOT,
            "events": [{"d": e["date"].isoformat(), "a": e["key"], "t": e["line"], "i": e["ics"]}
                       for e in events]}

    # The two fixed spans show their dates beside them, filled in by the
    # script for the visitor's own day.
    radios = "".join(
        '<label class="check"><input type="radio" name="span" id="pick-span-%s" value="%s"%s%s> '
        '<span class="check__text">%s%s</span></label>'
        % (v, v, " checked" if v == DEFAULT_PRESET else "",
           ' aria-describedby="pick-when-%s"' % v if v in ("week", "28") else "", _e(label),
           ' <span class="pick__when" id="pick-when-%s" data-pick-when="%s"></span>' % (v, v)
           if v in ("week", "28") else "")
        for v, label in PRESETS)
    months = "".join('<option value="%s">%s %d</option>' % (m.isoformat(), MONTH_NAMES[m.month - 1], m.year)
                     for m in months_between(today, horizon))
    month_box = ('<div class="pick__more" data-pick-for="month" hidden>'
                 '<label class="field">Month<select id="pick-month" name="month">%s</select></label></div>'
                 % months)
    dates_box = ('<div class="pick__more" data-pick-for="custom" hidden>'
                 '<p class="pick__hint" id="pick-range-hint">Between %s and %s</p>'
                 '<label class="field">From<input type="date" id="pick-from" name="from" min="%s" max="%s" '
                 'aria-describedby="pick-range-hint pick-error-1"></label>'
                 '<label class="field">To<input type="date" id="pick-to" name="to" min="%s" max="%s" '
                 'aria-describedby="pick-range-hint pick-error-1"></label></div>'
                 % (_e(longdate(today)), _e(longdate(horizon)), today.isoformat(), horizon.isoformat(),
                    today.isoformat(), horizon.isoformat()))

    groups = []
    for kind, label, icon in used:
        acts = [a for a in activities if a["kind"] == kind]
        boxes = "".join('<label class="check"><input type="checkbox" name="activity" id="pick-%s" value="%s" '
                        'data-kind="%s" checked aria-describedby="pick-error-2"> <span class="check__text">%s '
                        '<span class="pick__when">%s</span></span></label>'
                        % (a["key"], a["key"], kind, _e(a["title"]), _e(a["when"])) for a in acts)
        all_box = ('<label class="check pick__all"><input type="checkbox" id="pick-kind-%s" data-pick-kind="%s" '
                   'checked> <span class="check__text">%s</span></label>'
                   % (kind, kind, _e(KIND_ALL.get(kind, "All " + label.lower())))) if len(acts) > 1 else ""
        groups.append('<fieldset class="pick__kind cal__ev--%s" data-pick-group="%s"><legend>%s%s</legend>%s%s'
                      '</fieldset>' % (kind, kind, icon, _e(label), all_box, boxes))

    dialog = ((
        '<dialog class="pick__dialog" id="pick-dialog" aria-labelledby="pick-title">'
        '<div class="pick__top"><h2 id="pick-title">Build your own list</h2>'
        '<button type="button" class="pick__close" data-pick-close>%sClose</button></div>'
        '<form class="pick__body" id="pick-form" novalidate>'
        + step_open(1, STEPS[0]) +
        '<fieldset class="pick__group"><legend class="visually-hidden">Dates</legend>%s%s%s</fieldset>'
        '<p class="pick__error" id="pick-error-1" hidden></p></section>'
        + step_open(2, STEPS[1]) +
        '<p class="pick__hint" data-pick-range></p>'
        '<p class="pick__empty" data-pick-empty tabindex="-1" hidden>Nothing is on for these dates. '
        'Go back and choose other dates.</p>'
        '<p class="pick__error" id="pick-error-2" hidden></p>%s</section>'
        + step_open(3, STEPS[2]) +
        '<p class="pick__count" data-pick-count></p><pre class="pick__text" data-pick-text></pre></section>'
        + step_open(4, STEPS[3]) +
        '<p class="pick__count" data-pick-count></p>'
        '<p class="pick__buttons">'
        '<button type="button" class="button" data-pick-ics>Download calendar file</button>'
        '<button type="button" class="button button--ghost" data-pick-copy>Copy text</button>'
        '<button type="button" class="button button--ghost" data-pick-print>Print list</button></p>'
        '<p class="pick__hint">The calendar file adds these events once. They do not update if plans change.</p>'
        '</section>'
        '</form>'
        '<div class="pick__foot">'
        '<p class="pick__status" id="pick-status" role="status" data-pick-status></p>'
        '<p class="pick__nav">'
        '<button type="button" class="button button--ghost" data-pick-back hidden>Back</button>'
        '<button type="submit" class="button" form="pick-form" data-pick-next>Next</button></p>'
        '</div></dialog>')
        % (CLOSE_ICON, radios, month_box, dates_box, "".join(groups)))

    fallback = ('<details class="calendar__group pick__fold" data-pick-fallback>'
                '<summary>The next four weeks as text <span class="calendar__count">%s</span></summary>'
                '<pre class="pick__text">%s</pre>'
                '<p class="pick__lead">To keep these in your phone or computer calendar, use the '
                '<a href="whats-on.ics">calendar file for every activity</a>.</p></details>'
                % (_e("%d %s" % (len(shown), "event" if len(shown) == 1 else "events")),
                   html.escape(span_text(site, start, end, events), quote=False)))
    opener = ('<div data-pick-opener hidden><p class="pick__lead">Choose dates and activities, then download, '
              'copy or print them.</p><p><button type="button" class="button" data-pick-open '
              'aria-haspopup="dialog">Build a list</button></p></div>')
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return ('<section class="row calendar pick" aria-labelledby="pick-heading">'
            '<h2 id="pick-heading">Build your own list</h2><div class="row__body calendar__body">'
            '%s%s%s</div><script type="application/json" id="pick-data">%s</script></section>'
            % (opener, fallback, dialog, payload) + PICK_SCRIPT)


# Pure functions only, no page access, so test_pick.py can run them in Node.
# ES5 syntax, like the site's other scripts. Dates are ISO strings, which
# compare in date order as plain strings.
PICK_CORE_JS = r'''
var PICK_DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
var PICK_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
  "September", "October", "November", "December"];

function pickNoon(iso) {
  var p = iso.split("-");
  return new Date(Date.UTC(+p[0], +p[1] - 1, +p[2], 12));
}
function pickTwo(n) { return n < 10 ? "0" + n : "" + n; }
function pickIso(d) { return d.getUTCFullYear() + "-" + pickTwo(d.getUTCMonth() + 1) + "-" + pickTwo(d.getUTCDate()); }
function pickAddDays(iso, n) {
  var d = pickNoon(iso);
  d.setUTCDate(d.getUTCDate() + n);
  return pickIso(d);
}
function pickLongdate(iso) {
  var d = pickNoon(iso);
  return PICK_DAYS[d.getUTCDay()] + " " + d.getUTCDate() + " " + PICK_MONTHS[d.getUTCMonth()];
}
function pickMin(a, b) { return a < b ? a : b; }
function pickSpan(preset, today, horizon, start, end, month) {
  if (preset === "week") {
    var toSunday = (7 - pickNoon(today).getUTCDay()) % 7;
    return { start: today, end: pickMin(pickAddDays(today, toSunday), horizon), problem: null };
  }
  if (preset === "28") return { start: today, end: pickMin(pickAddDays(today, 27), horizon), problem: null };
  if (preset === "month") {
    if (!month) return { start: null, end: null, problem: "missing" };
    var next = pickNoon(month);
    next.setUTCMonth(next.getUTCMonth() + 1);
    var s = month > today ? month : today, e = pickMin(pickAddDays(pickIso(next), -1), horizon);
    return s <= e ? { start: s, end: e, problem: null } : { start: null, end: null, problem: "range" };
  }
  if (!start || !end) return { start: null, end: null, problem: "missing" };
  if (start > end) return { start: null, end: null, problem: "order" };
  if (start < today || end > horizon) return { start: null, end: null, problem: "range" };
  return { start: start, end: end, problem: null };
}
function pickInSpan(events, start, end, keep) {
  var out = [];
  for (var i = 0; i < events.length; i++) {
    var e = events[i];
    if (e.d >= start && e.d <= end && (!keep || keep[e.a])) out.push(e);
  }
  return out;
}
// The activities with at least one date in the span, as a set of keys.
function pickActsInSpan(events, start, end) {
  var on = {}, found = pickInSpan(events, start, end);
  for (var i = 0; i < found.length; i++) on[found[i].a] = true;
  return on;
}
function pickRange(start, end) {
  return start === end ? pickLongdate(start) : pickLongdate(start) + " to " + pickLongdate(end);
}
function pickHeading(start, end) { return "What’s on, " + pickRange(start, end); }
function pickText(site, start, end, events) {
  var blocks = [], day = null, lines = [];
  for (var i = 0; i < events.length; i++) {
    var e = events[i];
    if (e.d < start || e.d > end) continue;
    if (e.d !== day) {
      if (lines.length) blocks.push(lines.join("\n"));
      day = e.d; lines = [pickLongdate(e.d)];
    }
    lines.push(e.t);
  }
  if (lines.length) blocks.push(lines.join("\n"));
  var body = blocks.length ? blocks.join("\n\n") : "Nothing is on for these dates.";
  return site + "\n" + pickHeading(start, end) + "\n\n" + body + "\n";
}
function pickStatus(count, start, end) {
  var noun = count === 1 ? "event" : "events";
  return start === end ? count + " " + noun + " on " + pickLongdate(start)
    : count + " " + noun + ", " + pickLongdate(start) + " to " + pickLongdate(end);
}
function pickIcs(head, foot, events) {
  var out = head;
  for (var i = 0; i < events.length; i++) out += events[i].i;
  return out + foot;
}
// What stops a visitor leaving a step, or "" when nothing does. live is
// the set from pickActsInSpan; count is how many events are chosen.
function pickProblem(step, span, live, count) {
  if (step === 1) return span.problem || "";
  if (step === 2) {
    for (var k in live) { if (live.hasOwnProperty(k)) return count ? "" : "none"; }
    return "empty";
  }
  return "";
}
function pickNextLabel(step, total) { return step === total ? "Finish" : "Next"; }
'''

PICK_PROBLEMS = {
    "missing": "Enter both dates",
    "order": "Choose an end date on or after the start date",
    "none": "Choose at least one activity",
}

# Wires the steps to the functions above. The dialog is a native modal: the
# page behind it is inert, Escape closes it, and focus goes back to the
# button that opened it. Each move between steps puts focus on the step's
# heading, which a screen reader reads out, so the status line below stays
# quiet then and speaks only when a choice changes the count or an action
# finishes. Choices stay in the form until the page closes.
PICK_UI_JS = r'''
(function () {
  var dialog = document.getElementById("pick-dialog");
  var dataEl = document.getElementById("pick-data");
  if (!dialog || !dataEl || typeof dialog.showModal !== "function" || !window.Blob || !window.URL) return;
  function all(root, sel) { return Array.prototype.slice.call(root.querySelectorAll(sel)); }
  var data = JSON.parse(dataEl.textContent);
  var form = document.getElementById("pick-form");
  var opener = document.querySelector("[data-pick-open]");
  var steps = all(dialog, "[data-pick-step]");
  var backBtn = dialog.querySelector("[data-pick-back]");
  var nextBtn = dialog.querySelector("[data-pick-next]");
  var statusEl = dialog.querySelector("[data-pick-status]");
  var textEl = dialog.querySelector("[data-pick-text]");
  var rangeEl = dialog.querySelector("[data-pick-range]");
  var emptyEl = dialog.querySelector("[data-pick-empty]");
  var counts = all(dialog, "[data-pick-count]");
  var whens = all(dialog, "[data-pick-when]");
  var fromEl = document.getElementById("pick-from");
  var toEl = document.getElementById("pick-to");
  var monthEl = document.getElementById("pick-month");
  var icsBtn = dialog.querySelector("[data-pick-ics]");
  var copyBtn = dialog.querySelector("[data-pick-copy]");
  var printBtn = dialog.querySelector("[data-pick-print]");
  var boxes = all(form, 'input[name="activity"]');
  var groups = all(form, "[data-pick-group]");
  var mores = all(form, "[data-pick-for]");
  var errors = { 1: document.getElementById("pick-error-1"), 2: document.getElementById("pick-error-2") };
  var at = 1, timer = null, said = "", current = null;

  function ukToday() {
    var parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Europe/London", year: "numeric", month: "2-digit", day: "2-digit"
    }).formatToParts(new Date());
    var v = {};
    for (var i = 0; i < parts.length; i++) { v[parts[i].type] = parts[i].value; }
    return v.year + "-" + v.month + "-" + v.day;
  }
  function ofKind(kind) { return boxes.filter(function (b) { return b.getAttribute("data-kind") === kind; }); }
  function preset() { return form.querySelector('input[name="span"]:checked').value; }

  function work() {
    var today = ukToday();
    var span = pickSpan(preset(), today, data.horizon, fromEl.value, toEl.value, monthEl.value);
    var keep = {};
    boxes.forEach(function (b) { keep[b.value] = b.checked; });
    var live = span.problem ? {} : pickActsInSpan(data.events, span.start, span.end);
    var chosen = span.problem ? [] : pickInSpan(data.events, span.start, span.end, keep);
    return { today: today, span: span, live: live, chosen: chosen,
             text: span.problem ? "" : pickText(data.site, span.start, span.end, chosen) };
  }

  // Activities with no date in the span are hidden, not unticked, so they
  // come back as they were if the visitor goes back and widens the dates.
  function draw() {
    current = work();
    var span = current.span;
    fromEl.min = toEl.min = current.today;
    whens.forEach(function (el) {
      var s = pickSpan(el.getAttribute("data-pick-when"), current.today, data.horizon);
      el.textContent = pickRange(s.start, s.end);
    });
    mores.forEach(function (m) { m.hidden = m.getAttribute("data-pick-for") !== preset(); });
    var any = false;
    groups.forEach(function (g) {
      var shown = 0, on = 0;
      ofKind(g.getAttribute("data-pick-group")).forEach(function (b) {
        var live = !!current.live[b.value];
        b.parentNode.hidden = !live;
        if (live) { shown++; if (b.checked) on++; }
      });
      g.hidden = !shown;
      any = any || shown > 0;
      var kindBox = g.querySelector("[data-pick-kind]");
      if (kindBox) {
        kindBox.parentNode.hidden = shown < 2;
        kindBox.checked = shown > 0 && on === shown;
        kindBox.indeterminate = on > 0 && on < shown;
      }
    });
    emptyEl.hidden = any || !!span.problem;
    rangeEl.textContent = span.problem ? "" : pickRange(span.start, span.end);
    textEl.textContent = current.text;
    var line = span.problem ? "" : pickStatus(current.chosen.length, span.start, span.end);
    counts.forEach(function (c) { c.textContent = line; });
    icsBtn.disabled = current.chosen.length === 0;
  }

  function footLine() {
    return at <= 2 && !current.span.problem ? pickStatus(current.chosen.length, current.span.start, current.span.end) : "";
  }
  function speak(message) {
    clearTimeout(timer);
    said = message;
    statusEl.setAttribute("aria-live", "polite");
    statusEl.textContent = "";
    statusEl.textContent = message;
  }
  // Shown at once, read out once the visitor pauses.
  function speakSoon(message) {
    clearTimeout(timer);
    statusEl.setAttribute("aria-live", "off");
    statusEl.textContent = message;
    timer = setTimeout(function () { if (message !== said) speak(message); }, 700);
  }
  function quiet(message) {
    clearTimeout(timer);
    said = message;
    statusEl.setAttribute("aria-live", "off");
    statusEl.textContent = message;
  }

  function problemText(key) {
    if (key === "range") return "Choose dates from " + pickLongdate(current.today) + " to " + pickLongdate(data.horizon);
    return PROBLEMS[key] || "";
  }
  function showError(step, message) {
    var el = errors[step];
    if (!el) return;
    el.textContent = message;
    el.hidden = !message;
    var invalid = message ? "true" : "false";
    if (step === 1) { fromEl.setAttribute("aria-invalid", invalid); toEl.setAttribute("aria-invalid", invalid); }
  }
  function firstShown(list) {
    for (var i = 0; i < list.length; i++) { if (list[i].offsetParent !== null) return list[i]; }
    return null;
  }
  function focusProblem(key) {
    if (key === "empty") { emptyEl.focus(); return; }
    if (at === 2) { (firstShown(all(form, "[data-pick-kind], input[name=activity]")) || nextBtn).focus(); return; }
    if (preset() === "month") { monthEl.focus(); return; }
    (key === "missing" && fromEl.value ? toEl : fromEl).focus();
  }

  function go(n) {
    at = n;
    steps.forEach(function (s) { s.hidden = +s.getAttribute("data-pick-step") !== n; });
    backBtn.hidden = n === 1;
    nextBtn.textContent = pickNextLabel(n, steps.length);
    form.scrollTop = 0;
    quiet(footLine());
    document.getElementById("pick-step-" + n).focus();
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    draw();
    var key = pickProblem(at, current.span, current.live, current.chosen.length);
    if (key) {
      showError(at, key === "empty" ? "" : problemText(key));
      focusProblem(key);
      return;
    }
    showError(at, "");
    if (at === steps.length) { dialog.close(); return; }
    go(at + 1);
  });
  backBtn.addEventListener("click", function () { if (at > 1) go(at - 1); });

  form.addEventListener("change", function (e) {
    var el = e.target;
    if (el.hasAttribute("data-pick-kind")) {
      ofKind(el.getAttribute("data-pick-kind")).forEach(function (b) { b.checked = el.checked; });
    }
    if (el.name === "span" && el.value === "custom" && !fromEl.value && !toEl.value) {
      fromEl.value = ukToday();
      toEl.value = pickMin(pickAddDays(fromEl.value, 6), data.horizon);
    }
    draw();
    if (errors[at] && !errors[at].hidden) {
      var key = pickProblem(at, current.span, current.live, current.chosen.length);
      showError(at, key && key !== "empty" ? problemText(key) : "");
    }
    speakSoon(footLine());
  });

  icsBtn.addEventListener("click", function () {
    var url = URL.createObjectURL(new Blob([pickIcs(data.head, data.foot, current.chosen)],
                                           { type: "text/calendar;charset=utf-8" }));
    var a = document.createElement("a");
    a.href = url; a.download = "kelty-kirk-whats-on.ics";
    dialog.appendChild(a); a.click(); dialog.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    speak("Calendar file downloaded");
  });

  copyBtn.addEventListener("click", function () {
    function fallback() {
      var range = document.createRange();
      range.selectNodeContents(textEl);
      var sel = window.getSelection();
      sel.removeAllRanges(); sel.addRange(range);
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
      sel.removeAllRanges();
      speak(ok ? "Text copied" : "Go back a step, select the text and copy it");
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(current.text).then(function () { speak("Text copied"); }, fallback);
    } else { fallback(); }
  });

  // Prints the list alone from a frame of its own, so the page behind the
  // dialog stays out of the printout. The frame is built node by node, so no
  // tag text sits in this script's strings: a closing script tag there would
  // end the script early and show the rest of it on the page.
  printBtn.addEventListener("click", function () {
    var frame = document.createElement("iframe");
    frame.className = "visually-hidden";
    frame.setAttribute("aria-hidden", "true");
    frame.tabIndex = -1;
    dialog.appendChild(frame);
    var doc = frame.contentWindow.document;
    var root = doc.documentElement;
    var head = doc.head || root.insertBefore(doc.createElement("head"), root.firstChild);
    var body = doc.body || root.appendChild(doc.createElement("body"));
    root.lang = "en-GB";
    doc.title = data.site;
    var style = doc.createElement("style");
    style.textContent = "body{font:14pt/1.4 sans-serif;margin:2cm}pre{white-space:pre-wrap;font:inherit;margin:0}";
    head.appendChild(style);
    var pre = doc.createElement("pre");
    pre.textContent = current.text;
    body.appendChild(pre);
    frame.contentWindow.focus();
    frame.contentWindow.print();
    setTimeout(function () { dialog.removeChild(frame); printBtn.focus(); }, 1000);
  });

  // Tab from the last control goes back to the first, and Shift+Tab the
  // other way, rather than out to the browser's own toolbar.
  dialog.addEventListener("keydown", function (e) {
    if (e.key !== "Tab") return;
    var list = all(dialog, 'button, input, select, [tabindex]:not([tabindex="-1"])').filter(function (el) {
      return !el.disabled && el.offsetParent !== null;
    });
    if (!list.length) return;
    var first = list[0], last = list[list.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  dialog.querySelector("[data-pick-close]").addEventListener("click", function () { dialog.close(); });
  dialog.addEventListener("click", function (e) { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("close", function () {
    clearTimeout(timer);
    document.documentElement.classList.remove("pick-open");
    opener.focus();
  });
  opener.addEventListener("click", function () {
    draw();
    showError(1, ""); showError(2, "");
    dialog.showModal();
    document.documentElement.classList.add("pick-open");
    go(1);
  });

  document.querySelector("[data-pick-fallback]").hidden = true;
  document.querySelector("[data-pick-opener]").hidden = false;
})();
'''

PICK_SCRIPT = ("<script>\n(function () {\n" + PICK_CORE_JS + "var PROBLEMS = " + json.dumps(PICK_PROBLEMS)
               + ";\n" + PICK_UI_JS + "})();\n</script>")
