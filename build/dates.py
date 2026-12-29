"""The What's on date rules: which dates each weekly, fortnightly, monthly
or one-off activity falls on, after its breaks, changes and end date. Kept
apart from build.py, which runs the whole site build on import, so the rules
can be tested on their own (test_dates.py)."""

import calendar, datetime, os, re


def as_date(v):
    if isinstance(v, datetime.date):
        return v
    return datetime.date.fromisoformat(str(v))


# Sunday first, so "sorted Sunday to Saturday" (the order the Regular activities list
# uses) is just this list's order.
WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

# The choices for a monthly activity's week of the month; "Last" counts back
# from the end, which is how "last Sunday of the month" is meant regardless
# of whether the month has four or five of that weekday.
WEEK_ORDINALS = ["First", "Second", "Third", "Fourth", "Last"]


def month_weekdays(year, month, day_name):
    """Every date in year-month that falls on day_name, in order."""
    n = calendar.monthrange(year, month)[1]
    return [datetime.date(year, month, day) for day in range(1, n + 1)
            if datetime.date(year, month, day).strftime("%A") == day_name]


def monthly_occurrence(year, month, day_name, week):
    """The one date a monthly activity falls on in year-month, or None if that
    week does not exist there (a "Fourth" Tuesday when the month only has
    three)."""
    dates = month_weekdays(year, month, day_name)
    if week == "Last":
        return dates[-1] if dates else None
    i = WEEK_ORDINALS.index(week)
    return dates[i] if i < len(dates) else None


# Every activity has a kind, shown as a small icon so the calendar reads at a
# glance without a coloured badge on each entry; a one-off defaults to
# "special" (worth flagging), anything else to "group". Order here fixes the
# order of the key under the month grid and of the CMS's own list, which
# mirrors it.
KIND_LABELS = {
    "worship": "Worship", "group": "Group or club", "social": "Social",
    "activity": "Sport and exercise", "special": "Special event",
}


def resolve_kind(a):
    """The activity's kind, editors' own choice if it is one of the five, else
    the default: special for a one-off, group for anything that repeats."""
    k = a.get("kind")
    return k if k in KIND_LABELS else ("special" if a.get("_block") == "one-off" else "group")


def add_months(year, month, n):
    total = month - 1 + n
    return year + total // 12, total % 12 + 1


TIME_RE = re.compile(r"^(\d{1,2})(?:[.:](\d{2}))?\s*(am|pm)$")


def parse_time(s):
    """Parses "2pm", "2.30pm", "2:30pm", "11am", "11.00am"; returns (hour,
    minute), or None for anything else, including blank or a vague word like
    "evening", which then sorts after timed events on the same day."""
    m = TIME_RE.match((s or "").strip().lower())
    if not m:
        return None
    hour, minute, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if hour == 12:
        hour = 0
    if ap == "pm":
        hour += 12
    return (hour, minute) if hour < 24 and minute < 60 else None


def minutes_of(t):
    return t[0] * 60 + t[1] if t else None


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "event"


def paused(a, d):
    for p in a.get("pauses") or []:
        if isinstance(p, dict) and p.get("from") and p.get("to") \
                and as_date(p["from"]) <= d <= as_date(p["to"]):
            return True
    return False


def change_for(a, d):
    for c in a.get("changes") or []:
        if isinstance(c, dict) and c.get("date") and as_date(c["date"]) == d:
            return c
    return None


# What one date can carry beyond the entry's usual details: a note, and the
# topic, the words before the presenter's name (With, Led by, Music from),
# the presenter, a few words on who they are and an optional longer
# paragraph about them, for a talk.
DATED_FIELDS = ("note", "topic", "presenter_intro", "presenter", "presenter_role", "presenter_about")

# The fuller details an entry can have for its card on the month grid, the
# same on every date: a longer description, cost, what to bring, access,
# who to ask, a map link for somewhere other than the church, and sheets to
# download. All optional.
DETAIL_FIELDS = ("description", "cost", "bring", "access", "contact", "map_link")

# What a series (content/series/*.yml) gives each of its events. An event's
# own value, when it has one, wins, so one date can start at another time.
SERIES_FIELDS = ("title", "kind", "time", "ends_at", "location", "venue", "address", "hide_place", "about") \
    + DETAIL_FIELDS + ("attachments", "other_details")
PLACE_FIELDS = ("location", "venue", "address", "map_link")


# A map link has to be a full web address or the church's own Access and
# parking page; anything else, such as "www.maps.com" or a typo, would be a
# link to a page on this site that does not exist.
MAP_LINK_RE = re.compile(r"^(https://\S+|access-and-parking\.html)$")


def map_link_ok(link):
    """Whether a map link can be linked to as it stands. Blank counts as fine:
    it just means no map."""
    link = str(link or "").strip()
    return not link or bool(MAP_LINK_RE.match(link))


def drop_bad_map_link(item):
    """The event, series or place without its map link if that link fails
    map_link_ok, and the link dropped (empty when nothing was)."""
    if not isinstance(item, dict) or map_link_ok(item.get("map_link")):
        return item, ""
    out = dict(item)
    return out, str(out.pop("map_link")).strip()


# What the More about this view can show besides its sheets.
MORE_FIELDS = ("description", "cost", "bring", "access", "contact")


def has_more(details, sheets):
    """Whether an entry has anything for the More about this view: one of
    MORE_FIELDS, or a sheet whose file exists (sheets, as found_sheets gives
    them). A sheet listed but missing does not count, so the button never
    opens on nothing."""
    return bool(sheets) or bool(details.get("other_details")) or any(details.get(k) for k in MORE_FIELDS)


def other_details(items):
    """An entry's Other details rows, each a heading the editor chose (Age,
    Booking, Dress) and its text, as (heading, text); rows missing either
    are dropped."""
    out = []
    for i in items or []:
        if isinstance(i, dict):
            label, value = str(i.get("label") or "").strip(), str(i.get("text") or "").strip()
            if label and value:
                out.append((label, value))
    return out


def sheet_rel(f):
    """A sheet's file as a path from the repository root."""
    return str((f or {}).get("file") or "").strip().lstrip("/")


def found_sheets(attachments, root):
    """The sheets whose files exist under root, as (path from root, full
    path, label), and the paths of those that are missing."""
    found, missing = [], []
    for f in attachments or []:
        rel = sheet_rel(f)
        if not rel:
            continue
        path = os.path.join(root, *rel.split("/"))
        if os.path.isfile(path):
            found.append((rel, path, str(f.get("label") or "").strip() or os.path.basename(rel)))
        else:
            missing.append(rel)
    return found, missing


def series_key(ref):
    """The series or location an event points at, as its file name without
    the folder or .yml: Pages CMS may save "advent-bible-study.yml" or the
    whole path."""
    name = str(ref or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"\.ya?ml$", "", name)


def apply_series(a, series):
    """The entry with its series' fields filled in where it has none of its
    own, plus "series" set to the series' key. An entry with no series, or
    one whose series file is missing, comes back unchanged."""
    key = series_key(a.get("series"))
    s = series.get(key) if key else None
    if not isinstance(s, dict):
        return a
    out = {k: s[k] for k in SERIES_FIELDS if s.get(k)}
    # A date held somewhere else takes none of the series' own place.
    if a.get("location") or a.get("venue"):
        for k in PLACE_FIELDS:
            out.pop(k, None)
    out.update({k: v for k, v in a.items() if v not in (None, "", [])})
    out["series"] = key
    return out


def apply_location(a, locations):
    """The entry with its chosen place (content/locations/*.yml, picked by
    file name in "location") filled in as its venue, address and map link.
    An entry that types its own venue keeps it, with its own address and map
    link; one with no location, or whose file is missing, comes back
    unchanged."""
    place = locations.get(series_key(a.get("location"))) if a.get("location") else None
    if not isinstance(place, dict) or not place.get("name") or a.get("venue"):
        return a
    return dict(a, venue=place["name"], address=place.get("address") or "",
                map_link=place.get("map_link") or "")


def confirmation(a, d, change):
    """Whether a repeating activity's date has been checked: "confirmed" when
    the date is on or before its "confirmed_until" or its change for that date
    is ticked "confirmed", "unconfirmed" otherwise. Empty for an activity not
    set to "confirm_each_date", and for a one-off, whose date was entered by
    hand, so nothing is marked until editors choose to confirm dates."""
    if a.get("_block") == "one-off" or not a.get("confirm_each_date"):
        return ""
    until = as_date(a["confirmed_until"]) if a.get("confirmed_until") else None
    if (until and d <= until) or (change and change.get("confirmed")):
        return "confirmed"
    return "unconfirmed"


def occurrences(activities, start, end):
    """Expands activities into dated occurrences within [start, end] inclusive,
    dropping any date past the activity's "ends", inside a pause, or cancelled
    by a change; a change not cancelled adds its DATED_FIELDS to that date. Sorted
    by date, then time (unparseable or blank last), then title."""
    out, day = [], datetime.timedelta(days=1)
    for a in activities:
        block, title = a.get("_block"), a.get("title") or ""
        kind = resolve_kind(a)
        dates = []
        if block == "weekly" and a.get("day") in WEEKDAYS:
            d = start
            while d.strftime("%A") != a["day"]:
                d += day
            while d <= end:
                dates.append(d)
                d += datetime.timedelta(days=7)
        elif block == "fortnightly" and a.get("first_date"):
            fd = as_date(a["first_date"])
            if fd <= end:
                if fd >= start:
                    d = fd
                else:
                    d = fd + datetime.timedelta(days=14 * -(-(start - fd).days // 14))
                while d <= end:
                    dates.append(d)
                    d += datetime.timedelta(days=14)
        elif block == "monthly" and a.get("day") in WEEKDAYS and a.get("week") in WEEK_ORDINALS:
            first = as_date(a["first_date"]) if a.get("first_date") else None
            y, m = start.year, start.month
            while datetime.date(y, m, 1) <= end:
                d = monthly_occurrence(y, m, a["day"], a["week"])
                if d and start <= d <= end and (not first or d >= first):
                    dates.append(d)
                y, m = add_months(y, m, 1)
        elif block == "one-off" and a.get("date"):
            d = as_date(a["date"])
            if start <= d <= end:
                dates.append(d)

        ends = as_date(a["ends"]) if a.get("ends") else None
        for d in dates:
            if ends and d > ends:
                continue
            if paused(a, d):
                continue
            change = change_for(a, d)
            if change and change.get("cancelled"):
                continue
            # A change's note, topic or presenter wins over the entry's own,
            # so one date can have a speaker without touching the rest.
            per_date = {k: str((change.get(k) if change else None) or a.get(k) or "").strip()
                        for k in DATED_FIELDS}
            time_s = a.get("time") or ""
            details = {k: str(a.get(k) or "").strip() for k in DETAIL_FIELDS}
            details["attachments"] = [f for f in (a.get("attachments") or [])
                                      if isinstance(f, dict) and f.get("file")]
            details["other_details"] = other_details(a.get("other_details"))
            out.append(dict(per_date, details=details, date=d, time=time_s, minutes=minutes_of(parse_time(time_s)),
                            title=title, venue=a.get("venue") or "", address=a.get("address") or "",
                            hide_place=a.get("hide_place") is True,
                            kind=kind, ends_at=a.get("ends_at") or "",
                            about=a.get("about") or "", slug=slugify(title), series=a.get("series") or "",
                            status=confirmation(a, d, change)))
    out.sort(key=lambda o: (o["date"], o["minutes"] is None, o["minutes"] or 0, o["title"]))
    return out


def runs_on(a, d):
    """Whether a weekly, fortnightly or monthly activity actually falls on date
    d, so a change entered against the wrong weekday, or the wrong week of a
    fortnightly or monthly one, can be caught rather than silently never
    showing."""
    if a.get("_block") == "weekly":
        return d.strftime("%A") == a.get("day")
    if a.get("_block") == "fortnightly" and a.get("first_date"):
        fd = as_date(a["first_date"])
        return d >= fd and (d - fd).days % 14 == 0
    if a.get("_block") == "monthly" and a.get("day") in WEEKDAYS and a.get("week") in WEEK_ORDINALS:
        first = as_date(a["first_date"]) if a.get("first_date") else None
        return monthly_occurrence(d.year, d.month, a["day"], a["week"]) == d and (not first or d >= first)
    return False


def with_this_week(activities, week, home_venue=""):
    """The activities with the This week entry (this-week.yml) in the calendar
    as the service for its date, so the home page box and the calendar always
    agree and an editor changes it in one place. On that date it takes the
    place of every activity ticked "Show in the This week box": a weekly or
    monthly one gets that date called off, a one-off is left out. The church's own
    name as the venue counts as no venue, so the calendar shows the church
    as it does for any other service there. Nothing changes
    when the entry has no date."""
    if not (isinstance(week, dict) and week.get("date")):
        return list(activities)
    d = as_date(week["date"])
    out, replaced = [], []
    for a in activities:
        if a.get("this_week") and occurrences([a], d, d):
            replaced.append(a)
            if a.get("_block") == "one-off":
                continue
            a = dict(a, changes=list(a.get("changes") or []) + [{"date": d.isoformat(), "cancelled": True}])
        out.append(a)
    venue = str(week.get("venue") or "").strip()
    address = str(week.get("address") or "").strip()
    norm = lambda s: re.sub(r"[\s,]+", " ", s).strip().lower()
    if norm(venue) in ("", norm(home_venue)):
        venue = address = ""
    headline = str(week.get("headline") or "").strip()
    if not headline and week.get("joint_with"):
        headline = "Joint service with %s" % str(week["joint_with"]).strip()
    # A one-off (a carol service, say) names the day better than the usual
    # weekly service does.
    replaced.sort(key=lambda a: a.get("_block") != "one-off")
    title = headline or (replaced[0].get("title") if replaced else "") or "Sunday worship"
    out.append({"_block": "one-off", "title": title, "kind": "worship", "this_week": True,
                "date": d.isoformat(), "time": week.get("time") or "",
                "venue": venue, "address": address,
                "note": re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", str(week.get("note") or "").strip())})
    return out
