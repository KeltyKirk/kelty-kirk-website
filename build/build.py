"""Generates the static pages from the files in content/ and one shared shell, so
the header, footer and navigation cannot drift apart across files.

Page text lives in content/ and is edited through Pages CMS or by hand. What
stays here is structure: which pages exist, how they are grouped, and the
navigation. Output goes to the repo root and images/ and is never committed;
the GitHub workflow in .github/workflows/build.yml reruns this on every push to
main and publishes the result."""

import calendar, datetime, html, itertools, json, os, re, subprocess, zoneinfo

import markdown
import xml.etree.ElementTree as etree
from markdown.inlinepatterns import InlineProcessor
import yaml
from PIL import Image, ImageOps

from dates import has_more as has_more_with
from dates import (KIND_LABELS, WEEK_ORDINALS, WEEKDAYS, add_months, apply_location, apply_series, as_date,
                   drop_bad_map_link, found_sheets, minutes_of, monthly_occurrence, occurrences, parse_time,
                   resolve_kind, runs_on, series_key, slugify, with_this_week)
import pick
from pick import ics_block, ics_calendar, ics_escape

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CONTENT = os.path.join(ROOT, "content")
IMAGES = os.path.join(ROOT, "images")

# Uploads straight from a phone are several megabytes; nothing on the site is
# shown wider than this.
MAX_IMAGE_WIDTH = 1600

# Gallery photos show in a grid of up to three, each opening the whole photo
# at MAX_IMAGE_WIDTH in the viewer when tapped.
GALLERY_THUMB_WIDTH = 800

# The church building as OpenStreetMap has it (way 644482341). Used for the
# map pin and the "open in OpenStreetMap" link, so the two cannot disagree.
LAT, LON = 56.1326856, -3.3787940

# Where GitHub Pages serves this site, needed to turn a page's own address into
# the absolute URL a search engine or a chat app's link preview requires. The
# workflow passes the address Pages reports, so a new custom domain takes
# effect on the next build; the fallback is only for local previews.
BASE_URL = os.environ.get("SITE_URL") or "https://keltykirk.org.uk/"
if not BASE_URL.endswith("/"):
    BASE_URL += "/"

# Set by the publishing workflow only: see the end of this file.
CLEAN_URLS = os.environ.get("CLEAN_URLS") == "1"

NAV = [
    ("about.html", "About us"),
    ("access-and-parking.html", "Access and parking"),
    ("photo-gallery.html", "Photo gallery"),
    ("community.html", "Community"),
    ("weddings-baptisms-funerals.html", "Weddings, baptisms, funerals"),
    ("contact.html", "Contact"),
]

# Pages in the main menu. Their place is fixed here, whatever their own
# "listed_under" says, so the menu stays at these six items after Home.
MENU_PAGES = ["about", "community", "weddings-baptisms-funerals", "contact"]

# Section landing pages list their children as cards, unless the page has its
# own Links to pages block to group them. Every other page is listed under one
# of these or in the footer, by its own "listed_under". A section page can
# itself sit under another, as What we believe does under About us.
SECTION_PAGES = ["about", "community", "what-we-believe"]

# File names a new page cannot take, because the build writes these itself.
RESERVED = {"index", "access-and-parking", "photo-gallery"}

TODO = '<span class="todo">To confirm</span>'

# Collected as the pages are built, for the editors' checklist page.
# CURRENT_PAGE is set to the (title, href) of whichever page is being
# rendered, just before its blocks are built, so row(), questions() and
# foot() know where a marker they add belongs.
CURRENT_PAGE = ("", "")
TO_CONFIRM = []       # (page title, page href, section heading)
NOTICES_ENDING = []   # (page title, page href, its "Show until" date)
GALLERY_SKIPPED = []  # description (or filename) of each photo left off
CHARITY_WARNED = False
CHAPTER_ENTRIES = []  # (heading id, heading text) of the current page's text
                       # blocks, for its chapter list; cleared on every blocks() call
ABOUT_THIS_TEXT = "About this text"
ABOUT_ID = []         # the id of the current page's About this text heading, if any
EDITOR_NOTES = []     # the editor's bracketed words found on the current page
SET_ASIDE = []        # the note on each passage on the current page the Church has
                      # distanced itself from, in order, for the page's Notes

# Notices come off the day after their "Show until" date as the congregation
# reckons it, not as the build server's clock does.
TODAY = datetime.datetime.now(zoneinfo.ZoneInfo("Europe/London")).date()


CONTACT_TOKEN = re.compile(r"\{\{(email|contact\.[a-z-]+)\}\}")


def contact_addresses():
    """Every contact address, set once in site.yml: the main one as {{email}},
    and each entry under its contacts: list as {{contact.<name>}}. Pages write
    the token and the build puts the address in, so an address that changes
    is changed in one place."""
    with open(os.path.join(CONTENT, "site.yml"), encoding="utf-8") as f:
        site_raw = yaml.safe_load(f) or {}
    found = {"email": site_raw.get("email") or ""}
    for entry in site_raw.get("contacts") or []:
        if isinstance(entry, dict) and entry.get("name") and entry.get("address"):
            found["contact." + entry["name"]] = entry["address"]
    return found


def expand_contacts(value, found):
    if isinstance(value, str):
        def swap(m):
            if m.group(1) not in found or not found[m.group(1)]:
                raise SystemExit("content uses %s, which site.yml does not set" % m.group(0))
            return found[m.group(1)]
        return CONTACT_TOKEN.sub(swap, value)
    if isinstance(value, list):
        return [expand_contacts(v, found) for v in value]
    if isinstance(value, dict):
        return {k: expand_contacts(v, found) for k, v in value.items()}
    return value


_CONTACTS = None


def load(path):
    global _CONTACTS
    with open(os.path.join(CONTENT, path), encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if path == "site.yml":
        return data
    if _CONTACTS is None:
        _CONTACTS = contact_addresses()
    return expand_contacts(data, _CONTACTS)


def load_if_exists(path):
    """As load(), but a missing file counts as empty: content/whats-on.yml need
    not exist for the site to build."""
    return load(path) if os.path.exists(os.path.join(CONTENT, path)) else {}


def text(s):
    return html.escape(s or "", quote=False)


def attr(s):
    return html.escape(s or "", quote=True)


# An old edition marks the words its editor added in square brackets: a
# plainer word after an old one, "sparseth [spreadeth]", or another source's
# wording, "[condemn, *stat. b.*]". On the page they are greyed so a reader
# can tell them from the text. A Markdown link, [text](url), is left alone.
# The editor's several short forms for one source are written out the same
# way each time.
EDITOR_SOURCES = {"statute book": "statute book", "stat. b.": "statute book",
                  "s. b.": "statute book", "s. c.": "statute book"}


class EditorNote(InlineProcessor):
    def handleMatch(self, m, data):
        words, source = m.group(1).strip(), (m.group(2) or "").strip()
        source = EDITOR_SOURCES.get(source.lower(), source)
        el = etree.Element("span")
        el.set("class", "ed")
        if source:
            el.set("title", "The wording in the %s" % source)
            el.text = "[%s, " % words
            src = etree.SubElement(el, "span")
            src.set("class", "ed__src")
            src.text = source
            src.tail = "]"
        else:
            el.set("title", "Added by the editor")
            el.text = "[%s]" % words
        EDITOR_NOTES.append(el.text + (source + "]" if source else ""))
        return el, m.start(0), m.end(0)


# A passage the Church of Scotland has since distanced itself from, such as
# the Westminster Confession calling the Pope Antichrist, is typed in curly
# brackets with its note after a bar: {the passage|why the Church no longer
# holds it}. The Church's Book of Confessions prints the same passages in
# square brackets with a numbered note, and so does this site, shading them
# too so a reader sees at a glance which words the Church no longer holds.
# Each number links to its note under Notes, and the note links back. A
# passage may hold other Markdown, so the brackets become markers Markdown
# leaves alone and are swapped for the HTML afterwards.
SET_ASIDE_OPEN, SET_ASIDE_CLOSE = "\u2063\u2064", "\u2064\u2063"
SET_ASIDE_PASSAGE = re.compile(r"\{([^{}|]+)(?:\|([^{}]+))?\}")
SET_ASIDE_NOTE = "The Church of Scotland has distanced itself from this passage."
NOTES_HEADING = "Notes"


def set_aside_markers(s):
    def mark(m):
        SET_ASIDE.append((m.group(2) or SET_ASIDE_NOTE).strip())
        return "%s%s%s%d%s" % (SET_ASIDE_OPEN, m.group(1), SET_ASIDE_CLOSE, len(SET_ASIDE), SET_ASIDE_OPEN)
    return SET_ASIDE_PASSAGE.sub(mark, s)


def set_aside_html(out):
    return re.sub(SET_ASIDE_OPEN + "(.*?)" + SET_ASIDE_CLOSE + r"(\d+)" + SET_ASIDE_OPEN,
                  lambda m: ('<span class="set-aside"><span class="visually-hidden">Passage the Church '
                             'of Scotland has distanced itself from: </span><span class="set-aside__mark">'
                             '[</span>%s<span class="set-aside__mark">]</span><span class="visually-hidden">'
                             ' End of passage.</span></span><sup class="set-aside__note" id="ref-%s">'
                             '<a href="#note-%s" aria-label="Note %s">%s</a></sup>'
                             % (m.group(1), m.group(2), m.group(2), m.group(2), m.group(2))),
                  out, flags=re.S)


def notes_row(hid):
    """The notes on a page's bracketed passages, numbered as in the text,
    each with a link back to where it was read."""
    items = "".join('<li id="note-%d">%s <a class="notes__back" href="#ref-%d">Back to the text'
                    '<span class="visually-hidden"> of note %d</span></a></li>'
                    % (i, md_inline(n), i, i) for i, n in enumerate(SET_ASIDE, 1))
    return ('<section class="row"><h2 id="%s" tabindex="-1">%s</h2><div class="row__body">'
            '<ol class="notes">%s</ol></div></section>' % (hid, NOTES_HEADING, items))


def md(s):
    # Raw HTML is shown as typed rather than passed through, so text pasted
    # from a web page or email cannot break the layout or run a script. A
    # single line break is kept, so a creed keeps its lines without the two
    # trailing spaces Markdown needs, which editors and the CMS strip.
    m = markdown.Markdown(extensions=["nl2br"])
    m.preprocessors.deregister("html_block")
    m.inlinePatterns.deregister("html")
    m.inlinePatterns.register(
        EditorNote(r"\[([^\[\]*]+?)(?:,\s*\*([^*\]]+)\*)?\](?![(\[])", m), "editor_note", 175)
    return set_aside_html(m.convert(set_aside_markers(s or "")))


def longdate(d):
    return "%s %d %s" % (d.strftime("%A"), d.day, d.strftime("%B"))


def last_changed(path):
    """The date the values in a content file last changed, so the "Updated"
    line cannot be forgotten or claim a later date than the edit. Commits that
    only reformat the file, or touch it while moving other things around, do
    not count. Values that differ from the last commit count as changed today."""
    rel = os.path.relpath(os.path.join(CONTENT, path), ROOT)

    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout

    def plain(v):
        # A date saved with or without quotes is the same date.
        if isinstance(v, dict):
            return {k: plain(x) for k, x in v.items()}
        if isinstance(v, list):
            return [plain(x) for x in v]
        return str(v) if isinstance(v, (datetime.date, int, float)) else v

    try:
        history = [line.split() for line in
                   git("log", "--format=%H %cs", "--", rel).splitlines()]
        if not history:
            return TODAY
        values = [plain(yaml.safe_load(git("show", "%s:%s" % (sha, rel)))) for sha, _ in history]
        if plain(load(path)) != values[0]:
            return TODAY
        for (sha, day), newer, older in zip(history, values, values[1:]):
            if newer != older:
                return datetime.date.fromisoformat(day)
        return datetime.date.fromisoformat(history[-1][1])
    except (OSError, subprocess.CalledProcessError):
        return TODAY


# ---------------------------------------------------------------- images

published_images = set()


def publish_image(src):
    """Copies a media file into images/ at web size, upright, with the camera
    metadata removed: phone photos record where they were taken. Returns the
    public path, width and height."""
    name = os.path.basename(src)
    source = os.path.join(CONTENT, "media", name)
    target = os.path.join(IMAGES, name)
    os.makedirs(IMAGES, exist_ok=True)
    with Image.open(source) as im:
        needs_work = (im.width > MAX_IMAGE_WIDTH or im.info.get("exif")
                      or im.getexif().get(0x0112) not in (None, 1))
        if needs_work:
            im = ImageOps.exif_transpose(im)
            if im.width > MAX_IMAGE_WIDTH:
                im = im.resize((MAX_IMAGE_WIDTH, round(im.height * MAX_IMAGE_WIDTH / im.width)),
                               Image.LANCZOS)
            if im.format == "JPEG" or name.lower().endswith((".jpg", ".jpeg")):
                im.convert("RGB").save(target, "JPEG", quality=82, optimize=True, progressive=True)
            else:
                im.save(target)
        else:
            with open(source, "rb") as a, open(target, "wb") as b:
                b.write(a.read())
        size = (im.width, im.height)
    published_images.add(name)
    return "images/" + name, size[0], size[1]


def publish_formats(src, width, formats):
    """Encodes a media file at up to `width` pixels wide in each of `formats`,
    upright and without camera metadata. Returns the public paths in the same
    order, then the width and height. A file already newer than its source is
    kept, so local rebuilds do not re-encode every photo."""
    source = os.path.join(CONTENT, "media", os.path.basename(src))
    stem = os.path.splitext(os.path.basename(src))[0]
    os.makedirs(IMAGES, exist_ok=True)
    with Image.open(source) as im:
        im = ImageOps.exif_transpose(im)
        if im.width > width:
            im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        # Only the colour profile is carried over; EXIF and XMP can hold where
        # and when the photo was taken.
        icc = im.info.get("icc_profile")
        im.info = {"icc_profile": icc} if icc else {}
        paths = []
        for fmt in formats:
            name = "%s-%d.%s" % (stem, width, fmt.lower())
            target = os.path.join(IMAGES, name)
            if not (os.path.exists(target) and os.path.getmtime(target) >= os.path.getmtime(source)):
                im.save(target, fmt, quality=60 if fmt == "AVIF" else 80)
            published_images.add(name)
            paths.append("images/" + name)
        return paths, im.width, im.height


# The home page's collage, the only photo set showing the building both
# outside and in. Shared whole on the site's pale wash rather than cropped to
# its outside pane, which at this source's size would have to be enlarged
# until it blurred. Used as the default social-share image.
SHARE_SOURCE = "Kelty-kirk.webp"
SHARE_SIZE = (1200, 630)
SHARE_BACKGROUND = (0xE7, 0xEC, 0xF2)
SHARE_ALT = ("Kelty Kirk outside and in: the stone church with its round window "
             "and small spire, the pulpit and cross, rows of chairs set out for "
             "worship, and the Kelty Kirk logo.")


def publish_share_image():
    """The default og:image: SHARE_SOURCE fitted whole inside SHARE_SIZE with
    a margin, on SHARE_BACKGROUND, which also fills the collage's transparent
    gaps. Kept if newer than its source, as publish_formats' derivatives
    are."""
    source = os.path.join(CONTENT, "media", SHARE_SOURCE)
    target = os.path.join(IMAGES, "share.jpg")
    os.makedirs(IMAGES, exist_ok=True)
    if not (os.path.exists(target) and os.path.getmtime(target) >= os.path.getmtime(source)):
        with Image.open(source) as full:
            art = ImageOps.exif_transpose(full).convert("RGBA")
        w, h = SHARE_SIZE
        margin = 30
        art = ImageOps.contain(art, (w - 2 * margin, h - 2 * margin), Image.LANCZOS)
        bg = Image.new("RGB", (w, h), SHARE_BACKGROUND)
        bg.paste(art, ((w - art.width) // 2, (h - art.height) // 2), art)
        bg.save(target, "JPEG", quality=85, optimize=True, progressive=True)
    published_images.add("share.jpg")
    return "images/share.jpg"


# ---------------------------------------------------------------- what's on
# Which dates each activity falls on is decided in dates.py.

def monthly_wording(week, day):
    return "%s %s of the month" % (week, day)

def load_folder(folder):
    """Every .yml file in content/<folder>, by file name without .yml: the
    key an event uses to pick it."""
    path = os.path.join(CONTENT, folder)
    out = {}
    for name in sorted(os.listdir(path)) if os.path.isdir(path) else []:
        if name.endswith((".yml", ".yaml")):
            data = load(os.path.join(folder, name))
            if isinstance(data, dict):
                out[series_key(name)] = data
    return out


# A series holds what its events share: a description, sheets, a place, a
# usual time. Each event in whats-on.yml names its series and keeps its own
# date. A location is a place an event or series can pick instead of typing
# a venue and address.
# Every warning is also kept here, for the What's on section of the editors'
# checklist page, so a volunteer can see what needs fixing without reading
# the build log.
WHATS_ON_WARNINGS = []


def warn(msg):
    WHATS_ON_WARNINGS.append(msg)
    print(msg)


def without_bad_map_links(items, noun, name_field):
    """The items with any map link that would go nowhere taken off, each
    one warned about."""
    out = []
    for item in items:
        item, bad = drop_bad_map_link(item)
        if bad:
            warn('what\'s on: the %s “%s” has the map link “%s”, which does not start with https:// '
                 'and is not access-and-parking.html, so it shows without a map link'
                 % (noun, (item.get(name_field) or "(untitled)"), bad))
        out.append(item)
    return out


SERIES = load_folder("series")
LOCATIONS = load_folder("locations")
SERIES = dict(zip(SERIES, without_bad_map_links(SERIES.values(), "series", "title")))
LOCATIONS = dict(zip(LOCATIONS, without_bad_map_links(LOCATIONS.values(), "place", "name")))
_RAW_ACTIVITIES = without_bad_map_links([a for a in (load_if_exists("whats-on.yml").get("activities") or [])
                                         if isinstance(a, dict)], "event", "title")
ACTIVITIES = [apply_location(apply_series(a, SERIES), LOCATIONS) for a in _RAW_ACTIVITIES]
# The This week entry is the service on its date in the calendar too, in
# place of the ones ticked for the box, so the two can never disagree.
_SITE = load("site.yml")
ACTIVITIES = with_this_week(ACTIVITIES, load_if_exists("this-week.yml"), _SITE.get("name") or "Kelty Kirk")

# Every dated event in each series, for the list of all its dates in the
# fuller view: (date, time, finishing time), in date order.
SERIES_DATES = {}
for _a in ACTIVITIES:
    if _a.get("series") and _a.get("_block") == "one-off" and _a.get("date"):
        SERIES_DATES.setdefault(_a["series"], []).append(
            (as_date(_a["date"]), _a.get("time") or "", _a.get("ends_at") or ""))
for _dates in SERIES_DATES.values():
    _dates.sort()

# One-off activities are looked for this far ahead for "Further ahead" and the
# calendar file; weekly and fortnightly ones are expanded only for the windows
# that need them, so a distant end date cannot make the build slow.
FAR = TODAY + datetime.timedelta(days=3650)

# One simple line-icon per kind, 20x20, drawn in currentColor, muted rather
# than coloured per kind so an event entry reads as text with a small mark
# beside it, not a coloured chip.
KIND_ICONS = {
    "worship": '<path d="M10 3v14M4 8h12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    "group": ('<circle cx="7" cy="6" r="2.3" fill="none" stroke="currentColor" stroke-width="1.6"/>'
             '<circle cx="14" cy="7.3" r="2" fill="none" stroke="currentColor" stroke-width="1.6"/>'
             '<path d="M2.6 17c0-3.3 2-5.3 4.5-5.3s4.4 2 4.5 5.2M11.7 17c.2-2.6 1.7-4.2 3.7-4.2 1.6 0 2.9.8 3.4 2.1" '
             'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'),
    "social": ('<path d="M4 6h9v6a4.5 4.5 0 0 1-4.5 4.5A4.5 4.5 0 0 1 4 12V6Z" fill="none" stroke="currentColor" stroke-width="1.6"/>'
              '<path d="M13 7.6h1.4a2 2 0 1 1 0 4H13" fill="none" stroke="currentColor" stroke-width="1.6"/>'),
    "activity": ('<circle cx="12.5" cy="4" r="1.7" fill="currentColor"/>'
                '<path d="M8 17.5l2.3-4-1-2.8 2.8-1.9 1.9 2.4 2.8.9M9.3 10.2l-3.8 1.4-2 3.6" '
                'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    "special": '<path d="M10 2.6l2.1 4.5 4.9.7-3.6 3.5.9 4.9-4.3-2.3-4.3 2.3.9-4.9-3.6-3.5 4.9-.7Z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>',
}


def kind_icon_html(kind, labelled=False):
    """The kind's icon: aria-hidden when the kind is already given in words
    next to it (the key), or carrying the kind as its own accessible name
    when it is the only place that entry's kind is conveyed, so it is
    announced exactly once either way."""
    attrs = ('role="img" aria-label="%s"' % attr(KIND_LABELS.get(kind, KIND_LABELS["special"]))
             if labelled else 'aria-hidden="true"')
    kind = kind if kind in KIND_ICONS else "special"
    return ('<svg class="kind__icon kind--%s" viewBox="0 0 20 20" %s focusable="false">%s</svg>'
            % (kind, attrs, KIND_ICONS[kind]))


# The month view shows the month containing today, then the next two, so a
# visitor always lands on "now" rather than having to press Previous.
CAL_MONTHS = [add_months(TODAY.year, TODAY.month, i) for i in range(3)]
_cal_last_year, _cal_last_month = CAL_MONTHS[-1]
CAL_END = datetime.date(_cal_last_year, _cal_last_month,
                        calendar.monthrange(_cal_last_year, _cal_last_month)[1])


def time_label(s):
    """The time as shown to a visitor: the time itself when it parses, "Time
    to be confirmed" when blank, or a vague word such as "evening" capitalised."""
    s = (s or "").strip()
    if not s:
        return "Time to be confirmed"
    return s if parse_time(s) else s[:1].upper() + s[1:]


# Cutoffs for the vague words occurrences can carry instead of a time, used
# only to decide when the home page's live preview list can stop showing
# them: morning ends at noon, afternoon at 5pm, evening at 10pm.
VAGUE_UNTIL = {"morning": (12, 0), "afternoon": (17, 0), "evening": (22, 0)}


def preview_until(time_s, ends_s):
    """The (hour, minute) after which an occurrence has finished, for the home
    page preview script: the end time when it parses, else the start time
    when that parses, else the vague-word cutoff, else None when nothing in
    the occurrence can be turned into a time, in which case it is shown for
    the whole day."""
    return parse_time(ends_s) or parse_time(time_s) or VAGUE_UNTIL.get((time_s or "").strip().lower())


def time_range_label(time_s, ends_s):
    """As time_label(), but "2pm to 4pm" (GOV.UK/NHS style: "to", no dash) when
    both the start and finish parse as times."""
    if parse_time(time_s) and parse_time(ends_s):
        return "%s to %s" % (time_s.strip(), ends_s.strip())
    return time_label(time_s)


def unique_id(prefix, s, used):
    """A slug of s, prefixed and de-duplicated against ids already given out
    on the same page, for a heading that needs a stable, linkable id."""
    base = "%s-%s" % (prefix, slugify(s))
    hid, n = base, 2
    while hid in used:
        hid = "%s-%d" % (base, n)
        n += 1
    used.add(hid)
    return hid


CHAPTER_HEADING_RE = re.compile(r"^(\d+)\.\s*(.+)$")


def chapter_number_and_title(heading):
    """Splits a heading like "1. Of the Holy Scripture" into its number and
    title, for the muted number column in a chapter list; a heading with no
    leading number (a preface, or a closing note) gets no number."""
    m = CHAPTER_HEADING_RE.match(heading)
    return (m.group(1) + ".", m.group(2)) if m else ("", heading)


def ended(a):
    return bool(a.get("ends")) and as_date(a["ends"]) < TODAY


def week_fallback():
    """The earliest occurrence from today of an activity ticked "Show in the
    This week box" ("this_week"), used on the home page when this-week.yml's
    own date has passed. None if nothing qualifies. Activities are usually
    just the main Sunday service, so expanding out to FAR costs nothing;
    cancelled dates are already excluded by occurrences()."""
    flagged = [a for a in ACTIVITIES if a.get("this_week")]
    occs = occurrences(flagged, TODAY, FAR)
    return occs[0] if occs else None


# ------------------------------------------------------------ what's on warnings

VAGUE_TIMES = {"morning", "afternoon", "evening"}


def warn_time(title, label, s):
    s = (s or "").strip()
    if s and not parse_time(s) and s.lower() not in VAGUE_TIMES:
        warn('what\'s on: “%s” %s “%s” does not look like a time' % (title, label, s))


def check_activity(a):
    """Warns about things that would otherwise just quietly look wrong on the
    live calendar; never raises, so one bad entry cannot fail the whole build."""
    title = a.get("title") or "(untitled)"
    warn_time(title, "start time", a.get("time"))
    warn_time(title, "finishing time", a.get("ends_at"))
    start, finish = parse_time(a.get("time")), parse_time(a.get("ends_at"))
    if start and finish and minutes_of(finish) < minutes_of(start):
        warn('what\'s on: “%s” finishes (%s) before it starts (%s)' % (title, a["ends_at"], a["time"]))
    if a.get("_block") == "fortnightly" and not a.get("first_date"):
        warn('what\'s on: “%s” is Every two weeks but has no first date, so it will not appear' % title)
    if a.get("_block") == "monthly" and not (a.get("day") in WEEKDAYS and a.get("week") in WEEK_ORDINALS):
        warn('what\'s on: “%s” is Every month but has no week and day set, so it will not appear' % title)
    for c in a.get("changes") or []:
        if isinstance(c, dict) and c.get("date") and not runs_on(a, as_date(c["date"])):
            warn('what\'s on: “%s” has a change dated %s, which is not a date it runs on'
                 % (title, longdate(as_date(c["date"]))))


for _activity in ACTIVITIES:
    check_activity(_activity)
for _activity in _RAW_ACTIVITIES:
    if _activity.get("series") and series_key(_activity["series"]) not in SERIES:
        warn('what\'s on: “%s” belongs to a series that no longer exists, so it shows without the series details'
             % (_activity.get("title") or "(untitled)"))
for _activity in ACTIVITIES:
    if _activity.get("location") and series_key(_activity["location"]) not in LOCATIONS:
        warn('what\'s on: “%s” has a location that no longer exists, so it shows the church instead'
             % (_activity.get("title") or "(untitled)"))
# A sheet listed on an event or its series but missing from content/files is
# left off the calendar; warned about once per file, naming the first event.
_SHEETS_WARNED = set()
for _activity in ACTIVITIES:
    for _rel in found_sheets(_activity.get("attachments"), ROOT)[1]:
        if _rel not in _SHEETS_WARNED:
            _SHEETS_WARNED.add(_rel)
            warn('what\'s on: “%s” lists the sheet %s, which is missing, so it is left off the calendar'
                 % (_activity.get("title") or "(untitled)", _rel))


def day_prefix(d):
    """The "Today, "/"Tomorrow, " that leads a day heading, kept apart from the
    weekday and date after it so a script can correct it after midnight
    without touching text that never changes."""
    if d == TODAY:
        return "Today, "
    if d == TODAY + datetime.timedelta(days=1):
        return "Tomorrow, "
    return ""


def day_heading(d):
    return day_prefix(d) + longdate(d)


def weekly_rows():
    """Weekly, fortnightly and monthly activities still running, sorted Sunday
    to Saturday then time, for the Regular activities section."""
    rows = []
    for a in ACTIVITIES:
        if ended(a):
            continue
        if a.get("_block") == "weekly" and a.get("day") in WEEKDAYS:
            rows.append((WEEKDAYS.index(a["day"]), minutes_of(parse_time(a.get("time"))), a))
        elif a.get("_block") == "fortnightly" and a.get("first_date"):
            fd = as_date(a["first_date"])
            rows.append((WEEKDAYS.index(fd.strftime("%A")), minutes_of(parse_time(a.get("time"))), a))
        elif a.get("_block") == "monthly" and a.get("day") in WEEKDAYS and a.get("week") in WEEK_ORDINALS:
            rows.append((WEEKDAYS.index(a["day"]), minutes_of(parse_time(a.get("time"))), a))
    rows.sort(key=lambda r: (r[0], r[1] is None, r[1] or 0))
    return [a for _, _, a in rows]


def shown_venue(title, venue):
    """The venue to add after a title, unless the title already names it, as
    in Service at Benarty View."""
    venue = (venue or "").strip()
    return "" if venue.lower() in (title or "").lower() else venue


def weekly_line(a, html_out=True):
    """One line for the Regular activities section, either as HTML or as plain
    text for whats-on.txt."""
    time_s = (a.get("time") or "").strip()
    ends_s = (a.get("ends_at") or "").strip()
    shown_time = "%s to %s" % (time_s, ends_s) if parse_time(time_s) and parse_time(ends_s) else time_s
    time_part = ", %s" % shown_time if time_s else ", time to be confirmed"
    venue = shown_venue(a.get("title"), a.get("venue"))
    venue_part = ", at %s" % venue if venue else ""
    if a["_block"] == "weekly":
        subject = "%ss" % (a.get("day") or "")
    elif a["_block"] == "fortnightly":
        subject = "Every other %s" % as_date(a["first_date"]).strftime("%A")
    else:
        subject = monthly_wording(a.get("week"), a.get("day"))
    title = a.get("title") or ""
    if html_out:
        kind = resolve_kind(a)
        line = '%s<span class="calendar__time">%s%s</span>: <strong>%s</strong>%s' % (
            kind_icon_html(kind, labelled=True), text(subject), text(time_part), text(title),
            ", at %s" % text(venue) if venue else "")
    else:
        line = "%s%s: %s%s" % (subject, time_part, title, venue_part)
    if a["_block"] in ("fortnightly", "monthly"):
        nxt = next((o["date"] for o in occurrences([a], TODAY, TODAY + datetime.timedelta(days=365))), None)
        if nxt:
            line += ". Next on %s." % (text(longdate(nxt)) if html_out else longdate(nxt))
    return line


def time_span_html(o, dated=False):
    """The time (or range) for one occurrence, as a <span> carrying a machine
    date/time when the start parses, for calendar apps and screen readers.
    With dated, the date leads it, "Friday 4 December, 10.30am", for a card
    opened away from the day's own heading."""
    t = parse_time(o["time"])
    label = time_range_label(o["time"], o["ends_at"])
    if dated:
        label = "%s, %s" % (longdate(o["date"]), label if t else label[:1].lower() + label[1:])
        inner = '<time datetime="%s%s">%s</time>' % (o["date"].isoformat(), "T%02d:%02d" % t if t else "",
                                                     text(label))
    else:
        inner = ('<time datetime="%sT%02d:%02d">%s</time>' % (o["date"].isoformat(), t[0], t[1], text(label))
                 if t else text(label))
    return '<span class="calendar__time">%s</span>' % inner


def presenter_line(o):
    """The presenter's name and, if given, the few words on who they are,
    joined by a comma: "Jane Smith, local artist"."""
    presenter, role = o.get("presenter") or "", o.get("presenter_role") or ""
    if presenter and role:
        return "%s, %s" % (presenter, role)
    return presenter


def presenter_intro(o):
    """The words before the presenter's name, as the editor wrote them (Led
    by, Music from, Preacher:), or With when left empty."""
    return (o.get("presenter_intro") or "").strip() or "With"


def with_presenter(o):
    """The presenter's line with its opening words: "Led by Jane Smith,
    local artist". Empty with no presenter."""
    presenter = presenter_line(o)
    return "%s %s" % (presenter_intro(o), presenter) if presenter else ""


def talk_line(o):
    """A date's topic and presenter as one short line, such as "Christmas
    Crafts, with Jane Smith, local artist", or just one of them; empty
    if it has neither. Every place that lists a talk uses this line."""
    topic, presenter = o.get("topic") or "", with_presenter(o)
    if topic and presenter:
        # Mid-sentence, so "Led by" reads "led by"; a capital that is part
        # of a word in capitals (BB, Rev) is left alone.
        if presenter[1:2].islower():
            presenter = presenter[:1].lower() + presenter[1:]
        return "%s, %s" % (topic, presenter)
    return topic or presenter


def presenter_bio(o):
    """The longer paragraph about the presenter, or empty when it only says
    again what the short line says, such as "Jane Smith is a local artist."
    beside "Jane Smith, local artist"."""
    bio = (o.get("presenter_about") or "").strip()
    presenter, role = o.get("presenter") or "", o.get("presenter_role") or ""
    if bio and presenter and role:
        said = " ".join(bio.rstrip(".").lower().split())
        restated = ["%s is %s" % (presenter, role)]
        restated += ["%s is %s %s" % (presenter, a, role) for a in ("a", "an", "the")]
        if said in (" ".join(r.lower().split()) for r in restated):
            return ""
    return bio


def occ_line(o, html_out=True):
    """One occurrence, either as HTML for an <li> or as plain text: icon,
    time (or range), title, venue, note, topic and presenter, a line about
    the presenter, then about. The kind has no visible
    label of its own here, so the icon carries it as its accessible name."""
    venue, address = shown_venue(o["title"], o["venue"]), (o["address"] or "").strip()
    label = time_range_label(o["time"], o["ends_at"])
    if not html_out:
        where = pick.plain_where(venue, address, ADDR_ONE)
        line = "%s: %s%s" % (label, o["title"], ", at %s" % where if where else "")
        for part in (o["note"], talk_line(o), presenter_bio(o), o["about"]):
            if part:
                line += "\n  %s" % part
        return line
    # Two columns on a wide screen, the time and its status on the left and
    # what and where on the right, each on its own line rather than run
    # together with separators; the kind's colour runs down the left edge,
    # the same edge each event has on the month grid.
    kind = o["kind"] if o["kind"] in KIND_ICONS else "special"
    status = o.get("status") or ""
    details = o.get("details") or {}
    where = text(venue) + (", %s" % text(address) if address else "") if venue else ""
    # The place's map link goes on this line too, as the card's place tag is
    # not shown here and a phone visitor may only ever open this view.
    link = details.get("map_link") or ""
    if where and link:
        where += ('<a class="calendar__map" href="%s">Map<span class="visually-hidden"> of %s</span></a>'
                  % (attr(link), text(venue)))
    where_html = ('<span class="calendar__where">%s<span class="visually-hidden">Location: </span>%s</span>'
                  % (PIN_ICON.replace('class="cal__cardpin"', 'class="where-pin"'), where)) if where else ""
    note_html = "".join('<span class="calendar__note">%s</span>' % text(p)
                        for p in (o["note"], talk_line(o)) if p)
    about_html = "".join('<p class="calendar__about">%s</p>' % text(p)
                         for p in (presenter_bio(o), o["about"]) if p)
    # The same fuller view as the card on the month grid, as a native
    # disclosure, so it needs no script here.
    if has_more(details):
        about_html += ('<details class="cal__listmore"><summary class="cal__cardmorebtn">%s</summary>'
                       '<div class="cal__cardmore">%s</div></details>'
                       % (more_label_html(o, details), card_more_html(o, details, "h4")))
    return ('<li class="calendar__entry cal__ev--%s%s"><span class="calendar__when">%s%s%s</span>'
            '<div class="calendar__what"><strong class="calendar__title">%s</strong>%s%s%s</div></li>'
            % (kind, " cal__ev--unconfirmed" if status == "unconfirmed" else "",
               kind_icon_html(o["kind"], labelled=True), time_span_html(o), status_html(status, words=True),
               text(o["title"]), where_html, note_html, about_html))


def day_groups(occs):
    """The occurrences for section 1 or 3, as one <h3> and <ul> per date,
    wrapped in a div carrying the date so a script can hide one that has
    slipped into the past since the build, and correct its Today/Tomorrow
    prefix, without touching the weekday and date after it. The <h3> carries
    a stable id so a day's dots on the month grid, or another page, can link
    straight to it."""
    out = []
    for d, group in itertools.groupby(occs, key=lambda o: o["date"]):
        lis = "".join(occ_line(o) for o in group)
        prefix = day_prefix(d)
        prefix_html = '<span data-day-prefix>%s</span>' % text(prefix) if prefix else '<span data-day-prefix></span>'
        out.append('<div class="calendar__day" data-cal-daygroup data-date="%s">'
                   '<h3 id="day-%s">%s<time datetime="%s">%s</time></h3>'
                   '<ul class="calendar__list">%s</ul></div>'
                   % (d.isoformat(), d.isoformat(), prefix_html, d.isoformat(), text(longdate(d)), lis))
    return "".join(out)


CAL_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# A confirmed date (see dates.confirmation) carries a tick, so the mark is a
# shape and a word as well as a colour; an unconfirmed one has no tick and,
# on the grid, a dashed edge. A date with no status shows neither, so
# nothing changes for an activity whose dates are not being confirmed.
STATUS_TICK = ('<svg class="status__icon" viewBox="0 0 20 20" aria-hidden="true" focusable="false">'
               '<path d="M4.5 10.5l3.5 3.5 7.5-8" fill="none" stroke="currentColor" stroke-width="2.2" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
# The ids given to About it cards on the page being built, so two cards on
# one date never share one; month_view_html empties it for each page.
CARD_IDS = set()


def status_html(status, words=False):
    """The status beside a time: on the grid (words=False) a tick with the
    word for screen readers only, or the words alone, also hidden; in the
    List view (words=True) the same in plain sight."""
    if not status:
        return ""
    word = "Confirmed" if status == "confirmed" else "Not yet confirmed"
    if words:
        return ('<span class="status status--%s">%s%s</span>'
                % (status, STATUS_TICK if status == "confirmed" else "", word))
    return ('<span class="status status--%s">%s<span class="visually-hidden">, %s</span></span>'
            % (status, STATUS_TICK if status == "confirmed" else "", word.lower()))


def cal_event_li(o):
    """One occurrence inside a month grid cell: icon, short time (or range),
    title and, for a single date changed from usual (a speaker's name, say),
    that note too, so it does not take opening the day to find. The icon
    carries the kind as its accessible name, since nothing else here spells
    it out. The title, the note and the talk are separate lines rather than
    one string joined by a separator. The kind also goes on the <li> as a
    class, for the coloured edge that groups a month's events by kind."""
    kind = o["kind"] if o["kind"] in KIND_ICONS else "special"
    status = o.get("status") or ""
    classes = "cal__ev cal__ev--%s%s" % (kind, " cal__ev--unconfirmed" if status == "unconfirmed" else "")
    extra = "".join('<span class="cal__evnote">%s</span>' % text(p)
                    for p in (o["note"], talk_line(o)) if p)
    head = ('<li class="%s"><span class="cal__evtime">%s%s%s</span>'
            % (classes, kind_icon_html(o["kind"], labelled=True),
               text(time_range_label(o["time"], o["ends_at"])), status_html(status)))
    details = o.get("details") or {}
    # A note or talk line goes into the card rather than the grid, so the grid
    # shows just the time, icon and title, and the detail is one hover or tap
    # away. The List view still shows it in full.
    if not o["about"] and not has_more(details) and not extra:
        return '%s <span class="cal__evtitle">%s</span></li>' % (head, text(o["title"]))
    # With an About it line or fuller details, the title is a disclosure
    # button for a card that sits beside the event. The card is hidden until
    # opened, so a screen reader meets its text once, right after the button,
    # and only when asked for; the List view says the same for anyone who
    # cannot use the grid. The script adds aria-expanded, since without it
    # the button does nothing.
    card_id = unique_id("card-%s" % o["date"].isoformat(), o["slug"] or o["title"], CARD_IDS)
    notes = "".join('<p class="cal__cardnote">%s</p>' % text(p) for p in (o["note"], talk_line(o)) if p)
    body = '<p class="cal__cardtime">%s</p>' % time_span_html(o, dated=True)
    body += card_place_html(o, details)
    body += '<p class="cal__cardabout">%s</p>' % text(o["about"]) if o["about"] else ""
    body += '<p class="cal__cardstatus">%s</p>' % status_html(status, words=True) if status else ""
    if has_more(details):
        body += ('<button type="button" class="cal__cardmorebtn" aria-expanded="false" aria-controls="%s-more" '
                 'data-card-more>%s</button>'
                 '<div class="cal__cardmore" id="%s-more" hidden>%s</div>'
                 % (card_id, more_label_html(o, details), card_id, card_more_html(o, details, "h3")))
    card = ('<div class="cal__card" id="%s" role="dialog" aria-labelledby="%s-title" tabindex="-1" hidden>'
            '<div class="cal__cardinner"><div class="cal__cardhead"><p class="cal__cardkind">%s%s</p>'
            '<p class="cal__cardtitle" id="%s-title">%s</p>%s'
            '<button type="button" class="cal__cardclose" aria-label="Close" data-card-close>'
            '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path d="M5 5l10 10M15 5 5 15" '
            'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button></div>'
            '<div class="cal__cardbody">%s</div></div></div>'
            % (card_id, card_id, kind_icon_html(kind), text(KIND_LABELS.get(kind, KIND_LABELS["special"])),
               card_id, text(o["title"]), notes, body))
    return ('%s <button type="button" class="cal__evbtn" aria-controls="%s">'
            '<span class="cal__evtitle">%s</span></button>%s</li>'
            % (head, card_id, text(o["title"]), card))


PIN_ICON = ('<svg class="cal__cardpin" viewBox="0 0 20 20" aria-hidden="true" focusable="false">'
            '<path d="M10 17.5s5.5-5.2 5.5-9.3a5.5 5.5 0 0 0-11 0c0 4.1 5.5 9.3 5.5 9.3Z" fill="none" '
            'stroke="currentColor" stroke-width="1.6"/><circle cx="10" cy="8.2" r="1.9" fill="currentColor"/></svg>')
CHEVRON = ('<svg class="cal__cardchev" viewBox="0 0 20 20" aria-hidden="true" focusable="false">'
           '<path d="M5.5 7.5 10 12l4.5-4.5" fill="none" stroke="currentColor" stroke-width="2" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
DOC_ICON = ('<svg class="cal__carddoc" viewBox="0 0 20 20" aria-hidden="true" focusable="false">'
            '<path d="M5 2.5h6.5L15 6v11.5H5Z M11.5 2.5V6H15" fill="none" stroke="currentColor" '
            'stroke-width="1.5" stroke-linejoin="round"/></svg>')


def card_place_html(o, details):
    """The card's location tag: the venue's name, and its address when it is
    not the church, with a link to a map. The church's map is the one on the
    Access and parking page; somewhere else has a map only if the entry gives
    a link to one. Nothing at all when the entry asks for its place not to
    be shown."""
    if o.get("hide_place"):
        return ""
    venue = (o["venue"] or "").strip()
    if venue:
        address = (o["address"] or "").strip()
        place = '<strong>%s</strong>%s' % (text(venue), '<span>%s</span>' % text(address) if address else "")
        link = details.get("map_link") or ""
        if link == CHURCH_MAP:
            map_html = '<a href="%s">Map and parking</a>' % CHURCH_MAP
        else:
            map_html = ('<a href="%s">Map<span class="visually-hidden"> of %s</span></a>' % (attr(link), text(venue))
                        if link else "")
    else:
        place = '<strong>%s</strong><span>%s</span>' % (text(SITE_NAME), text(ADDR_ONE))
        map_html = '<a href="access-and-parking.html">Map and parking</a>'
    return ('<p class="cal__cardplace">%s<span class="cal__cardplacetext">%s</span>%s</p>'
            % (PIN_ICON, place, map_html))


# The church's own map, with parking and step-free access. A location in the
# church building gives this as its map link.
CHURCH_MAP = "access-and-parking.html"


def file_size_label(n):
    """A file's size the way a download link gives it: 85 KB, 1.2 MB."""
    if n < 1000 * 1000:
        return "%d KB" % max(1, round(n / 1000))
    return "%.1f MB" % (n / 1000 / 1000)


def has_more(details):
    """Whether an entry has anything for the fuller view beyond its time, place
    and About it line; a sheet counts only if its file exists."""
    return has_more_with(details, sheets(details))


def sheets(details):
    """The entry's sheets to download that exist in the repository, as
    (path, label, type, size label). A sheet whose file is missing is left
    out; the editors' checklist lists it (see the what's on warnings)."""
    out = []
    for rel, path, label in found_sheets(details.get("attachments"), ROOT)[0]:
        kind = os.path.splitext(rel)[1].lstrip(".").upper() or "File"
        out.append((publish_sheet(rel, path), label, kind, file_size_label(os.path.getsize(path))))
    return out


def publish_sheet(rel, path):
    """Copies a sheet into files/, which the workflow publishes with the
    pages (content/ itself is never published), and returns its address
    there: content/files/a.pdf becomes files/a.pdf."""
    pub = "files/" + (rel[len("content/files/"):] if rel.startswith("content/files/") else rel)
    dest = os.path.join(ROOT, *pub.split("/"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(path, "rb") as src, open(dest, "wb") as out:
        out.write(src.read())
    return pub


def more_label_html(o, details):
    """The More about this button: its name, then a line saying what is
    inside, such as "What it is, 2 sheets (PDF), Location: Kelty Kirk",
    so a visitor knows what opening it gives them: the first three things
    and then the place, to keep it to a line or two."""
    bits = []
    if details.get("description"):
        bits.append("What it is")
    files = sheets(details)
    if files:
        types = sorted({f[2] for f in files})
        bits.append("%d %s (%s)" % (len(files), "sheet" if len(files) == 1 else "sheets", ", ".join(types)))
    cost = details.get("cost") or ""
    if cost:
        bits.append("Cost: %s" % cost if len(cost) <= 16 else "Cost")
    for k, label in (("bring", "What to bring"), ("access", "Access"), ("contact", "Who to ask")):
        if details.get(k):
            bits.append(label)
    bits += [label for label, _ in details.get("other_details") or []]
    bits = bits[:3]
    return ('<span class="cal__cardmorename">More about this%s</span>'
            '<span class="cal__cardmorepeek">%s</span>' % (CHEVRON, ", ".join(text(b) for b in bits)))


def series_dates_html(o, level):
    """Every date of the series this event belongs to, with its time, this
    date marked and any already gone marked as past; empty for an event on
    its own or a series of one date."""
    dates = SERIES_DATES.get(o.get("series") or "") or []
    if len(dates) < 2:
        return ""
    items = []
    for d, time_s, ends_s in dates:
        when = longdate(d) + (", %s" % time_range_label(time_s, ends_s) if time_s else "")
        tag = ("This date" if d == o["date"] else "Past" if d < TODAY else "")
        items.append('<li%s><time datetime="%s">%s</time>%s</li>'
                     % (' class="cal__fulldate--this"' if d == o["date"] else "", d.isoformat(), text(when),
                        ' <span class="cal__fulltag">%s</span>' % tag if tag else ""))
    return ('<%s class="cal__fullhead">All %d dates</%s><ul class="cal__fulldates">%s</ul>'
            % (level, len(dates), level, "".join(items)))


def card_more_html(o, details, level):
    """The fuller view behind More about this, in the card and in the List
    view alike: the general description, the series' dates, cost, what to
    bring, access and who to ask, then the sheets to download with their type
    and size. Blank fields are left out. The date and time are not repeated
    here: the card's time line and the List view's day heading give them.
    level is the heading tag for its parts, one below the headings around it."""
    parts = []
    for para in [p.strip() for p in (details.get("description") or "").split("\n\n") if p.strip()]:
        parts.append('<p class="cal__fulldesc">%s</p>' % text(para))
    parts.append(series_dates_html(o, level))
    facts = [(label, details.get(k)) for k, label in (("cost", "Cost"), ("bring", "What to bring"),
                                                       ("access", "Access"), ("contact", "Who to ask"))]
    facts += list(details.get("other_details") or [])
    rows = "".join('<div><dt>%s</dt><dd>%s</dd></div>' % (text(label), text(v)) for label, v in facts if v)
    if rows:
        parts.append('<dl class="cal__fullfacts">%s</dl>' % rows)
    files = sheets(details)
    if files:
        items = "".join('<li><a href="%s">%s<span class="cal__filename">%s</span>'
                        '<span class="cal__filesize">%s, %s</span></a></li>'
                        % (attr(rel), DOC_ICON, text(label), kind, size) for rel, label, kind, size in files)
        parts.append('<%s class="cal__fullhead">Sheets</%s><ul class="cal__fullfiles">%s</ul>'
                     % (level, level, items))
    # The place is shown once, in the card's location tag above this view, so
    # it is not repeated here.
    return "".join(parts)


def cal_day_cell(d, occs, list_dates):
    """One <td> in a month grid: the day number, marked as today by a highlight
    on the cell (cal__today) rather than a written label, since the highlight
    alone is enough for a sighted visitor and a screen reader is told "Today"
    through the day's own label instead (that note is present only for today,
    so a script correcting the highlight after midnight can move it by simply
    toggling which one is hidden). Every occurrence shows in the cell itself
    on a wide screen, with no click needed; a narrow phone collapses the
    titles to a dot count, which links to that day in the List view when the
    list holds a page for it (list_dates), so the full list is not repeated
    for a screen reader as well as offered as a link. A day the list has no
    page for, such as a regular activity beyond the next two weeks, keeps the
    plain unlinked dots, with the full list still there for a screen reader.
    A day before today never has occurrences, as occurrences() only expands
    from today."""
    classes = ["cal__today"] if d == TODAY else (["cal__past"] if d < TODAY else [])
    today_note = '<span class="visually-hidden" data-today-note%s> (today)</span>' % ("" if d == TODAY else " hidden")
    inner = '<span class="cal__daynum">%d</span>%s' % (d.day, today_note)
    if occs:
        dots = "•" * min(len(occs), 3) + ("+" if len(occs) > 3 else "")
        events_class = "cal__events"
        if d in list_dates:
            noun = "event" if len(occs) == 1 else "events"
            label = "%s, %d %s, show in list" % (longdate(d), len(occs), noun)
            widget = ('<a class="cal__daylink" href="#day-%s" data-cal-daylink aria-label="%s">'
                     '<span class="cal__count" aria-hidden="true">%s</span></a>'
                     % (d.isoformat(), attr(label), dots))
            events_class += " cal__events--linked"
        else:
            widget = '<span class="cal__count" aria-hidden="true">%s</span>' % dots
        inner += widget + '<ul class="%s">%s</ul>' % (events_class, "".join(cal_event_li(o) for o in occs))
    cls = ' class="%s"' % " ".join(classes) if classes else ""
    return '<td%s data-date="%s">%s</td>' % (cls, d.isoformat(), inner)


def cal_month_section(year, month, occs_by_date, list_dates):
    """One month's <table> of Monday-to-Sunday weeks, days outside the month
    left as empty cal__pad cells. calendar.monthcalendar already gives
    Monday-first weeks padded with 0, which is exactly this shape."""
    name, mid = datetime.date(year, month, 1).strftime("%B %Y"), "cal-%d-%02d" % (year, month)
    head = "".join('<th scope="col"><abbr title="%s">%s</abbr></th>' % (w, w[:3]) for w in CAL_WEEKDAYS)
    weeks = calendar.monthcalendar(year, month)
    if (year, month) == CAL_MONTHS[0]:
        # The first month opens on the week holding today, not several rows
        # already past; later months need no such trim, as they are wholly
        # ahead of today by construction.
        weeks = [w for w in weeks if max(w) >= TODAY.day]
    rows = []
    for week in weeks:
        cells = []
        for day in week:
            if day == 0:
                cells.append('<td class="cal__pad"></td>')
            else:
                d = datetime.date(year, month, day)
                cells.append(cal_day_cell(d, occs_by_date.get(d) or [], list_dates))
        rows.append("<tr>%s</tr>" % "".join(cells))
    return ('<section class="cal__month" aria-labelledby="%s"><h2 id="%s">%s</h2>'
            '<table class="cal__grid"><caption class="visually-hidden">What’s on in %s</caption>'
            '<thead><tr>%s</tr></thead><tbody>%s</tbody></table></section>'
            % (mid, mid, text(name), text(name), head, "".join(rows)))


def kind_key_html(occs_by_date):
    """A key under the grids, shown once, naming only the kinds that actually
    appear in the months on display, in the fixed worship/group/social/
    activity/special order. The icon is decorative here, as the word beside
    it already names the kind."""
    present = {o["kind"] for occs in occs_by_date.values() for o in occs}
    kinds = [k for k in KIND_LABELS if k in present]
    if not kinds:
        return ""
    lis = "".join('<li>%s%s</li>' % (kind_icon_html(k), text(KIND_LABELS[k])) for k in kinds)
    # The two status marks join the key only when some date on show has one.
    statuses = {o.get("status") for occs in occs_by_date.values() for o in occs}
    if "confirmed" in statuses:
        lis += '<li class="cal__keystatus">%sConfirmed for that date</li>' % STATUS_TICK
    if "unconfirmed" in statuses:
        lis += ('<li class="cal__keystatus"><span class="cal__keydash" aria-hidden="true"></span>'
                'Usual time, not yet confirmed</li>')
    return '<ul class="cal__key" aria-label="Key to the icons above">%s</ul>' % lis


def month_view_html(occs_by_date, list_dates):
    CARD_IDS.clear()
    sections = "".join(cal_month_section(y, m, occs_by_date, list_dates) for y, m in CAL_MONTHS)
    return '<div class="cal" data-cal>%s%s</div>' % (sections, kind_key_html(occs_by_date))


CAL_SWITCH = ('<div class="cal__switch" data-cal-switch hidden>'
             '<button type="button" class="cal__switchbtn" data-view="month" aria-pressed="true">Calendar</button>'
             '<button type="button" class="cal__switchbtn" data-view="list" aria-pressed="false">List</button>'
             '</div>')

# Shared by the calendar page's own script below and the home page's Calendar
# preview (PREVIEW_SCRIPT): the UK "today" a device's own clock and timezone
# cannot be trusted for, since a visitor may be elsewhere or simply wrong.
JS_UK_DATE_HELPERS = '''
  function pad(n) { return n < 10 ? "0" + n : "" + n; }

  function ukNow() {
    var parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Europe/London", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hour12: false
    }).formatToParts(new Date());
    var v = {};
    for (var i = 0; i < parts.length; i++) { v[parts[i].type] = parts[i].value; }
    var hour = v.hour === "24" ? 0 : +v.hour;
    return { date: v.year + "-" + v.month + "-" + v.day, minutes: hour * 60 + +v.minute };
  }

  function addDaysIso(iso, n) {
    var p = iso.split("-");
    var d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2] + n, 12));
    return d.getUTCFullYear() + "-" + pad(d.getUTCMonth() + 1) + "-" + pad(d.getUTCDate());
  }
'''

# Progressive enhancement only: adds a Calendar/List switch, a per-month view,
# day-dot links from the grid into the List, and the same after-midnight
# correction as the home page's preview, on top of the server-rendered list
# and grids, which work with no JS at all. ES5 syntax throughout, like the
# map script, so no build step is needed for it.
CAL_SCRIPT = '''<script>
(function () {
  var cal = document.querySelector("[data-cal]");
  var switchBox = document.querySelector("[data-cal-switch]");
  var listBox = document.querySelector("[data-cal-list]");
  if (!cal || !switchBox || !listBox) return;
  cal.className += " cal--paged";
''' + JS_UK_DATE_HELPERS + '''
  var months = Array.prototype.slice.call(cal.querySelectorAll(".cal__month"));
  var current = 0;

  var nav = document.createElement("div");
  nav.className = "cal__nav";
  var prev = document.createElement("button");
  prev.type = "button"; prev.className = "cal__navbtn"; prev.textContent = "Previous month";
  var next = document.createElement("button");
  next.type = "button"; next.className = "cal__navbtn"; next.textContent = "Next month";
  var label = document.createElement("p");
  label.className = "cal__navlabel"; label.tabIndex = -1;
  nav.appendChild(prev); nav.appendChild(label); nav.appendChild(next);
  cal.insertBefore(nav, months[0]);

  function showMonth(i) {
    for (var j = 0; j < months.length; j++) { months[j].hidden = (j !== i); }
    current = i;
    var h2 = months[i].querySelector("h2");
    label.textContent = h2 ? h2.textContent : "";
    prev.disabled = (i === 0);
    next.disabled = (i === months.length - 1);
  }

  function afterMove(btn) { if (btn.disabled) { label.focus(); } else { btn.focus(); } }
  prev.addEventListener("click", function () { if (current > 0) showMonth(current - 1); afterMove(prev); });
  next.addEventListener("click", function () { if (current < months.length - 1) showMonth(current + 1); afterMove(next); });

  var monthBtn = switchBox.querySelector('[data-view="month"]');
  var listBtn = switchBox.querySelector('[data-view="list"]');
  function setView(view) {
    var isMonth = view === "month";
    cal.hidden = !isMonth;
    listBox.hidden = isMonth;
    monthBtn.setAttribute("aria-pressed", isMonth ? "true" : "false");
    listBtn.setAttribute("aria-pressed", isMonth ? "false" : "true");
  }
  monthBtn.addEventListener("click", function () { setView("month"); monthBtn.focus(); });
  listBtn.addEventListener("click", function () { setView("list"); listBtn.focus(); });

  switchBox.hidden = false;
  setView("month");
  showMonth(0);

  // A day's dots on the grid: switch to the List view, open the <details>
  // group holding that day, and move focus to its heading, rather than
  // leaving a visitor on a hidden month view after the jump a plain
  // fragment link would otherwise make.
  var dayLinks = Array.prototype.slice.call(cal.querySelectorAll("[data-cal-daylink]"));
  for (var k = 0; k < dayLinks.length; k++) {
    dayLinks[k].addEventListener("click", function (e) {
      var heading = document.getElementById(this.getAttribute("href").slice(1));
      if (!heading) return;
      e.preventDefault();
      setView("list");
      var details = heading.parentNode;
      while (details && details.tagName !== "DETAILS") { details = details.parentNode; }
      if (details) { details.open = true; }
      heading.setAttribute("tabindex", "-1");
      heading.scrollIntoView({ block: "start" });
      heading.focus();
    });
  }

  // An event's About it card. A mouse opens it on hover, and it stays open
  // while the pointer crosses the gap into it; a click, tap or Enter pins it
  // open. Opened from the keyboard, focus moves into the card and comes back
  // to the button when it closes. Escape, the Close button, a second click,
  // or a tap or focus elsewhere closes it. One card is open at a time.
  var fineHover = window.matchMedia("(hover: hover) and (pointer: fine)");
  var sheet = window.matchMedia("(max-width: 39.9375rem)");
  var openBtn = null, openCard = null, pinned = false, closeTimer = null;
  var evBtns = cal.querySelectorAll(".cal__evbtn");
  for (var b = 0; b < evBtns.length; b++) { evBtns[b].setAttribute("aria-expanded", "false"); }

  function cardFor(btn) { return document.getElementById(btn.getAttribute("aria-controls")); }

  // Beside the event on a wide screen: to its right, or its left when the
  // month grid has no room there, or under it when neither side fits. The
  // card is kept inside the grid and the window, and its tail points at the
  // event. On a narrow phone the style sheet makes it a bottom sheet instead.
  function place() {
    if (!openCard) return;
    var card = openCard, ev = openBtn.parentNode;
    card.style.left = card.style.top = card.style.right = "";
    card.removeAttribute("data-side");
    card.removeAttribute("data-tail-on");
    if (sheet.matches) return;
    var gap = 12, edge = 8;
    var e = ev.getBoundingClientRect(), g = ev.closest("table").getBoundingClientRect();
    var minX = Math.max(g.left, edge), maxX = Math.min(g.right, document.documentElement.clientWidth - edge);
    var w = card.offsetWidth, h = card.offsetHeight, x, y, side;
    if (e.right + gap + w <= maxX) { side = "right"; x = e.right + gap; }
    else if (e.left - gap - w >= minX) { side = "left"; x = e.left - gap - w; }
    else { side = "below"; x = Math.min(Math.max(e.left - 3, minX), maxX - w); }
    if (side === "below") {
      y = e.bottom + gap;
      if (y + h > window.innerHeight - edge && e.top - gap - h >= edge) { side = "above"; y = e.top - gap - h; }
      card.style.setProperty("--tail", Math.min(Math.max(e.left + Math.min(e.width / 2, 28) - x, 16), w - 16) + "px");
    } else {
      y = Math.min(Math.max(e.top - 6, edge), Math.max(window.innerHeight - edge - h, edge));
      card.style.setProperty("--tail", Math.min(Math.max(e.top + 14 - y, 16), h - 16) + "px");
    }
    card.setAttribute("data-side", side);
    var headH = card.querySelector(".cal__cardhead").offsetHeight;
    card.setAttribute("data-tail-on", side === "above" || (side !== "below" && parseFloat(card.style.getPropertyValue("--tail")) > headH - 8) ? "body" : "head");
    card.style.left = (x - e.left - ev.clientLeft) + "px";
    card.style.top = (y - e.top - ev.clientTop) + "px";
    card.style.right = "auto";
  }

  function closeCard(returnFocus) {
    clearTimeout(closeTimer);
    if (!openCard) return;
    var btn = openBtn, hadFocus = openCard.contains(document.activeElement);
    openCard.hidden = true;
    openCard.classList.remove("cal__card--full");
    var more = openCard.querySelector("[data-card-more]");
    if (more) {
      more.setAttribute("aria-expanded", "false");
      document.getElementById(more.getAttribute("aria-controls")).hidden = true;
    }
    btn.setAttribute("aria-expanded", "false");
    btn.parentNode.classList.remove("cal__ev--open");
    openBtn = openCard = null;
    pinned = false;
    if (returnFocus || hadFocus) { btn.focus(); }
  }

  function openCardFor(btn, fromKeyboard) {
    clearTimeout(closeTimer);
    if (openBtn !== btn) {
      closeCard(false);
      openBtn = btn;
      openCard = cardFor(btn);
      if (!openCard) { openBtn = null; return; }
      openCard.hidden = false;
      btn.setAttribute("aria-expanded", "true");
      btn.parentNode.classList.add("cal__ev--open");
      place();
    }
    if (fromKeyboard) { openCard.focus(); }
  }

  cal.addEventListener("click", function (e) {
    var close = e.target.closest("[data-card-close]");
    if (close) { closeCard(true); return; }
    // More about this: the fuller view opens inside the card, which on a
    // narrow phone grows from a sheet to the whole screen.
    var more = e.target.closest("[data-card-more]");
    if (more) {
      var panel = document.getElementById(more.getAttribute("aria-controls"));
      var opening = more.getAttribute("aria-expanded") !== "true";
      more.setAttribute("aria-expanded", opening ? "true" : "false");
      panel.hidden = !opening;
      openCard.classList.toggle("cal__card--full", opening);
      pinned = true;
      place();
      return;
    }
    var btn = e.target.closest(".cal__evbtn");
    if (!btn) {
      if (openCard && !openCard.contains(e.target)) { closeCard(false); }
      return;
    }
    // A click with no pointer position (detail 0) came from Enter or Space.
    var fromKeyboard = e.detail === 0;
    if (openBtn === btn && pinned && !fromKeyboard) { closeCard(false); return; }
    openCardFor(btn, fromKeyboard);
    pinned = true;
  });
  document.addEventListener("click", function (e) {
    if (openCard && !cal.contains(e.target)) { closeCard(false); }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && openCard) { closeCard(true); }
  });
  cal.addEventListener("focusout", function (e) {
    if (!openCard || !e.relatedTarget) return;
    if (!openBtn.parentNode.contains(e.relatedTarget)) { closeCard(false); }
  });

  // Hover, for a mouse only: a short delay before closing lets the pointer
  // move from the event to its card.
  cal.addEventListener("pointerover", function (e) {
    if (e.pointerType !== "mouse" || !fineHover.matches) return;
    var btn = e.target.closest(".cal__evbtn");
    if (btn && !pinned) { openCardFor(btn, false); return; }
    if (openBtn && openBtn.parentNode.contains(e.target)) { clearTimeout(closeTimer); }
  });
  cal.addEventListener("pointerout", function (e) {
    if (e.pointerType !== "mouse" || !openBtn || pinned) return;
    var ev = openBtn.parentNode;
    if (ev.contains(e.relatedTarget)) return;
    clearTimeout(closeTimer);
    closeTimer = setTimeout(function () { if (!pinned) { closeCard(false); } }, 300);
  });
  window.addEventListener("resize", place);

  // Keeps the grid's highlight, the past days, and the list headings' Today/
  // Tomorrow wording correct through midnight without a rebuild, the same
  // way the home page's Calendar preview does.
  function correctToday() {
    var now = ukNow();
    var todayIso = now.date, tomorrowIso = addDaysIso(todayIso, 1);

    var cells = Array.prototype.slice.call(cal.querySelectorAll("td[data-date]"));
    for (var c = 0; c < cells.length; c++) {
      var cell = cells[c], d = cell.getAttribute("data-date");
      cell.classList.toggle("cal__today", d === todayIso);
      cell.classList.toggle("cal__past", d < todayIso);
      var note = cell.querySelector("[data-today-note]");
      if (note) { note.hidden = (d !== todayIso); }
    }

    var prefixes = Array.prototype.slice.call(document.querySelectorAll("[data-day-prefix]"));
    for (var p = 0; p < prefixes.length; p++) {
      var group = prefixes[p].parentNode.parentNode;
      var gd = group.getAttribute("data-date");
      prefixes[p].textContent = gd === todayIso ? "Today, " : (gd === tomorrowIso ? "Tomorrow, " : "");
    }

    var dayGroups = Array.prototype.slice.call(document.querySelectorAll("[data-cal-daygroup]"));
    for (var g = 0; g < dayGroups.length; g++) {
      dayGroups[g].hidden = dayGroups[g].getAttribute("data-date") < todayIso;
    }
  }

  correctToday();
  setInterval(correctToday, 7 * 60 * 1000);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") { correctToday(); }
  });
  window.addEventListener("pageshow", correctToday);
})();
</script>'''


NOUN_PLURALS = {"event": "events", "activity": "activities"}


def group_details(name, count, noun, body, open_=False):
    """One collapsible group in the List view: a native <details>, so
    expanding and collapsing it works with no JS and needs no extra markup to
    be keyboard- or screen-reader-friendly. Its <summary> names the group and
    how many entries it holds; only the first group built this way opens by
    default, so a visitor meets one manageable list at a time."""
    label = "%d %s" % (count, noun if count == 1 else NOUN_PLURALS[noun])
    return ('<details class="calendar__group"%s><summary>%s <span class="calendar__count">%s</span></summary>%s</details>'
            % (" open" if open_ else "", text(name), label, body))


def calendar_html():
    """The What's on block: a Calendar grid (the default once JS runs) and a
    collapsible List, either of which works alone with no JS, plus the plain
    text and calendar-file links, which both views share."""
    near = occurrences(ACTIVITIES, TODAY, TODAY + datetime.timedelta(days=13))
    far = occurrences([a for a in ACTIVITIES if a.get("_block") == "one-off"],
                      TODAY + datetime.timedelta(days=14), FAR)
    weekly = weekly_rows()
    if not near and not far and not weekly:
        return '<p class="calendar__empty">Nothing is listed here yet.</p>'

    def section(heading, body):
        return ('<section class="row calendar"><h2>%s</h2><div class="row__body calendar__body">%s</div></section>'
                % (heading, body))

    groups = [group_details("The next two weeks", len(near), "event",
                            day_groups(near) if near else
                            '<p class="calendar__empty">Nothing in the next two weeks.</p>', open_=True),
             group_details("Regular activities", len(weekly), "activity",
                           '<ul class="calendar__weekly">%s</ul>' % "".join('<li>%s</li>' % weekly_line(a) for a in weekly)
                           if weekly else '<p class="calendar__empty">Nothing runs regularly at the moment.</p>')]
    # One-off events further ahead can span many months once regular
    # activities are excluded, so each calendar month gets its own group
    # rather than one long undifferentiated list.
    for (y, m), occs in itertools.groupby(far, key=lambda o: (o["date"].year, o["date"].month)):
        occs = list(occs)
        name = datetime.date(y, m, 1).strftime("%B %Y")
        groups.append(group_details(name, len(occs), "event", day_groups(occs)))

    cal_occs = occurrences(ACTIVITIES, TODAY, CAL_END)
    occs_by_date = {}
    for o in cal_occs:
        occs_by_date.setdefault(o["date"], []).append(o)
    # A day's dots on the grid link to the list only when the list actually
    # has a page for that date: near covers the next two weeks in full, far
    # only the one-off events further out, so a day with nothing but a
    # regular activity beyond the next two weeks has no page of its own.
    list_dates = {o["date"] for o in near} | {o["date"] for o in far}

    other_ways = section("Other ways to see it",
                         '<p class="calendar__links"><a href="whats-on.txt">Activities as a plain text list</a>, '
                         'for printing or reading aloud.</p>'
                         '<p class="calendar__links"><a href="whats-on.ics">Add these activities to your phone or '
                         'computer calendar</a>. It stays up to date automatically. On an iPhone, tap the link and '
                         'choose Subscribe; on Android or a computer, copy the link into Google Calendar or Outlook '
                         'as “From URL”.</p>')
    list_view = ('<section class="row calendar"><h2>What’s on, as a list</h2>'
                '<div class="row__body calendar__body">%s</div></section>' % "".join(groups))
    return (CAL_SWITCH + month_view_html(occs_by_date, list_dates)
            + '<div class="cal__list" data-cal-list>%s</div>' % list_view
            + other_ways + pick_section() + CAL_SCRIPT)


def whats_on_txt():
    """The plain-text version of the calendar, for whats-on.txt."""
    near = occurrences(ACTIVITIES, TODAY, TODAY + datetime.timedelta(days=13))
    far = occurrences([a for a in ACTIVITIES if a.get("_block") == "one-off"],
                      TODAY + datetime.timedelta(days=14), FAR)
    weekly = weekly_rows()

    def groups(occs):
        blocks = []
        for d, group in itertools.groupby(occs, key=lambda o: o["date"]):
            lines = [day_heading(d)] + ["  " + occ_line(o, html_out=False).replace("\n", "\n  ")
                                        for o in group]
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    out = [SITE_NAME, "Updated %s" % longdate(last_changed("whats-on.yml")), "",
          "THE NEXT TWO WEEKS", "",
          groups(near) if near else "Nothing in the next two weeks.", "",
          "REGULAR ACTIVITIES", "",
          "\n".join(weekly_line(a, html_out=False) for a in weekly) if weekly
          else "Nothing runs regularly at the moment."]
    if far:
        out += ["", "FURTHER AHEAD", "", groups(far)]
    write("whats-on.txt", "\n".join(out) + "\n")


def vevent(o, now_str):
    d = o["date"]
    lines = ["BEGIN:VEVENT", "UID:%s-%s@keltykirk" % (o["slug"], d.strftime("%Y%m%d")),
             "DTSTAMP:%s" % now_str]
    t, e = parse_time(o["time"]), parse_time(o["ends_at"])
    desc = "\n\n".join(p for p in (o["note"], talk_line(o), presenter_bio(o), o["about"]) if p)
    if t:
        lines.append("DTSTART:%sT%02d%02d00" % (d.strftime("%Y%m%d"), t[0], t[1]))
        # A floating local end time, not UTC: subscribers see the same wall-clock
        # finish wherever they are, matching DTSTART's own floating time.
        if e:
            lines.append("DTEND:%sT%02d%02d00" % (d.strftime("%Y%m%d"), e[0], e[1]))
    else:
        lines.append("DTSTART;VALUE=DATE:%s" % d.strftime("%Y%m%d"))
        lines.append("DTEND;VALUE=DATE:%s" % (d + datetime.timedelta(days=1)).strftime("%Y%m%d"))
        label = time_label(o["time"])
        desc = "%s. %s" % (label, desc) if desc else label
    lines.append("SUMMARY:%s" % ics_escape(o["title"]))
    venue = o["venue"]
    location = (venue + (", " + o["address"] if o["address"] else "")) if venue else ADDR_ONE
    if not o.get("hide_place"):
        lines.append("LOCATION:%s" % ics_escape(location))
    lines.append("CATEGORIES:%s" % ics_escape(KIND_LABELS.get(o["kind"], KIND_LABELS["special"])))
    if desc:
        lines.append("DESCRIPTION:%s" % ics_escape(desc))
    lines.append("END:VEVENT")
    return lines


def whats_on_ics():
    """The subscribable calendar file, for whats-on.ics. Only what falls
    within the next eight weeks is expanded for weekly and fortnightly
    activities; one-off events further out are included however far ahead."""
    now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    soon = occurrences(ACTIVITIES, TODAY, TODAY + datetime.timedelta(days=55))
    later = occurrences([a for a in ACTIVITIES if a.get("_block") == "one-off"],
                        TODAY + datetime.timedelta(days=56), FAR)
    ics = ics_calendar(SITE_NAME, [ics_block(vevent(o, now_str)) for o in soon + later])
    with open(os.path.join(ROOT, "whats-on.ics"), "wb") as f:
        f.write(ics.encode("utf-8"))


def activity_when(a, first):
    """When an activity runs, in a few words beside its name in the picker:
    "Sundays", "Every other Friday", or a one-off's own date."""
    block = a.get("_block")
    if block == "weekly":
        return "%ss" % a.get("day")
    if block == "fortnightly":
        return "Every other %s" % as_date(a["first_date"]).strftime("%A")
    if block == "monthly":
        return monthly_wording(a.get("week"), a.get("day"))
    return longdate(first)


def pick_section():
    """The "What's on, as plain text" section, with every occurrence up to
    the end of the month grid's last month for the picker to choose from."""
    now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    acts, events = [], []
    for n, a in enumerate(ACTIVITIES):
        occs = occurrences([a], TODAY, CAL_END)
        if not occs:
            continue
        key, kind = "a%d" % n, occs[0]["kind"] if occs[0]["kind"] in KIND_LABELS else "special"
        acts.append({"key": key, "kind": kind, "title": a.get("title") or "",
                     "when": activity_when(a, occs[0]["date"]), "first": occs[0]["date"]})
        events += [{"date": o["date"], "key": key, "o": o,
                    "line": "  " + occ_line(o, html_out=False).replace("\n", "\n  "),
                    "ics": ics_block(vevent(o, now_str))} for o in occs]
    events.sort(key=lambda e: (e["date"], e["o"]["minutes"] is None, e["o"]["minutes"] or 0, e["o"]["title"]))
    acts.sort(key=lambda a: (a["first"], a["title"]))
    kinds = [(k, label, kind_icon_html(k)) for k, label in KIND_LABELS.items()]
    return pick.section_html(SITE_NAME, TODAY, CAL_END, acts, events, kinds)


# Five keeps the panel beside the This week box short; the full list is one
# click away on the calendar page. The extra four beyond that are rendered hidden and
# only exist so the preview script has same-day occurrences in reserve to
# reveal as earlier ones pass, rather than the list shrinking sharply as the
# day goes on; a visitor with no JS never sees more than five.
PREVIEW_SHOWN = 5
PREVIEW_BUFFER = 4


def week_preview(shown_date, shown_time):
    """Up to PREVIEW_SHOWN + PREVIEW_BUFFER occurrences in the next week for
    the home page, leaving out whichever occurrence the This week box is
    itself showing (shown_time already parsed, as parse_time() gives it)."""
    occs = occurrences(ACTIVITIES, TODAY, TODAY + datetime.timedelta(days=6))
    kept = [o for o in occs if not (o["date"] == shown_date and parse_time(o["time"]) == shown_time)]
    return kept[:PREVIEW_SHOWN + PREVIEW_BUFFER]


def preview_line(o, extra=False):
    """One "Calendar preview" entry. Carries data-date and, when the occurrence's
    time can be turned into one, data-until (both UK local, ISO-ish), so the
    home page's preview script can drop it once it is over and relabel its
    day word (kept in its own span for that) without a rebuild. extra=True is
    for the reserve items beyond PREVIEW_SHOWN: hidden so a visitor with no
    JS never sees them, kept only for the script to reveal as room allows.
    The place is left off to keep each line short; the calendar page has it."""
    day = {TODAY: "Today", TODAY + datetime.timedelta(days=1): "Tomorrow"}.get(o["date"], o["date"].strftime("%A"))
    note = "".join(" · %s" % text(p) for p in (o["note"], talk_line(o)) if p)
    until = preview_until(o["time"], o["ends_at"])
    until_attr = ' data-until="%02d:%02d"' % until if until else ""
    return '<li class="kind--%s" data-date="%s"%s%s>%s<span data-day>%s</span>, %s: <strong>%s</strong>%s</li>' % (
        o["kind"], o["date"].isoformat(), until_attr, " hidden" if extra else "",
        kind_icon_html(o["kind"]), text(day), text(time_range_label(o["time"], o["ends_at"])),
        text(o["title"]), note)


# Progressive enhancement only: the server-rendered list already reads
# correctly at build time; this keeps it correct between builds by hiding
# occurrences as they pass and relabelling Today/Tomorrow after midnight, all
# in Europe/London time regardless of the visitor's own device timezone. ES5
# syntax throughout, like the map and calendar scripts, so no build step is
# needed for it.
PREVIEW_SCRIPT = '''<script>
(function () {
  var panel = document.querySelector("[data-preview]");
  if (!panel) return;
  var SHOWN = ''' + str(PREVIEW_SHOWN) + ''';
''' + JS_UK_DATE_HELPERS + '''
  function dayWord(iso, todayIso, tomorrowIso) {
    if (iso === todayIso) return "Today";
    if (iso === tomorrowIso) return "Tomorrow";
    var p = iso.split("-");
    var noon = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2], 12));
    return new Intl.DateTimeFormat("en-GB", { weekday: "long", timeZone: "Europe/London" }).format(noon);
  }

  function isCurrent(li, todayIso, minutesNow) {
    var d = li.getAttribute("data-date");
    if (d < todayIso) return false;
    if (d > todayIso) return true;
    var until = li.getAttribute("data-until");
    if (!until) return true;
    var hm = until.split(":");
    return (+hm[0] * 60 + +hm[1]) > minutesNow;
  }

  function tick() {
    var list = panel.querySelector("[data-preview-list]");
    if (!list) return;
    var now = ukNow();
    var tomorrowIso = addDaysIso(now.date, 1);
    var lis = Array.prototype.slice.call(list.querySelectorAll("li"));
    var shown = 0;
    for (var i = 0; i < lis.length; i++) {
      var li = lis[i];
      if (isCurrent(li, now.date, now.minutes) && shown < SHOWN) {
        li.hidden = false;
        shown++;
        var span = li.querySelector("[data-day]");
        if (span) span.textContent = dayWord(li.getAttribute("data-date"), now.date, tomorrowIso);
      } else {
        li.hidden = true;
      }
    }
    // Removed outright, not just hidden: .week:has(.week__coming) in
    // styles.css keys off the element's presence, so a hidden-but-present
    // panel would still claim its grid column and leave an empty gap, and
    // the "See all activities" link would be left standing on its own.
    if (shown === 0 && panel.parentNode) { panel.parentNode.removeChild(panel); }
  }

  tick();
  setInterval(tick, 7 * 60 * 1000);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") { tick(); }
  });
  window.addEventListener("pageshow", tick);
})();
</script>'''


def this_week_source(week):
    """What the This week box shows: this-week.yml's own details when its date
    has not passed, else the earliest occurrence flagged this_week under
    What's on, tagged so the home page knows which shape it has, else None
    when neither gives anything to show."""
    if week.get("date") and as_date(week["date"]) >= TODAY:
        # A file saved before the headline could be written in full has only
        # the other church's name, under joint_with.
        joint = (week.get("joint_with") or "").strip()
        headline = (week.get("headline") or "").strip() or ("Joint service with %s" % joint if joint else "")
        return {"source": "file", "date": as_date(week["date"]), "time": week.get("time"),
               "venue": week.get("venue"), "address": week.get("address"),
               "headline": headline, "note": (week.get("note") or "").strip()}
    occ = week_fallback()
    if not occ:
        return None
    venue = (occ.get("venue") or "").strip()
    return {"source": "whats-on", "date": occ["date"], "time": occ["time"],
           "venue": venue or SITE_NAME, "address": occ.get("address") or (ADDR_ONE if not venue else ""),
           "note": " · ".join(p for p in (occ.get("note"), talk_line(occ)) if p)}


# ---------------------------------------------------------------- shell

site = load("site.yml")
SITE_NAME = site.get("name") or "Kelty Kirk"
ADDR_LINES = site.get("address") or []
ADDR_ONE = ", ".join(ADDR_LINES)
EMAIL = site.get("email") or ""
# The public repository the site is built from, for the footer's About this
# website and the editors' checklist. Left out until one is set.
REPO_URL = str(site.get("repository") or "").strip().rstrip("/")
if REPO_URL and not re.match(r"^https://github\.com/[\w.-]+/[\w.-]+$", REPO_URL):
    raise SystemExit("site.yml: repository should look like https://github.com/owner/name, not %r" % REPO_URL)

# The fallback for a page with no "Search engine summary" of its own, and for
# every page's og:description, which has no separate field of its own.
SITE_DESCRIPTION = "%s, a Church of Scotland congregation at %s." % (SITE_NAME, ADDR_ONE)

SHARE_IMAGE_URL = BASE_URL + publish_share_image()

POSTCODE_RE = re.compile(r"^(.*?)\s*([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})$")


def church_json_ld():
    """schema.org Church data for the home page, drawn only from site.yml so it
    cannot disagree with what the site shows. A Church is a place, so its
    address is the building's, with the map pin's coordinates (the one
    thing not from site.yml); the postal
    address is only the fallback. A field with no source is left out rather than guessed.
    The result is made safe to sit inside a script element: "</" would end it
    early, and U+2028/2029 are not valid in older JavaScript parsers."""
    address = {"@type": "PostalAddress", "addressCountry": "GB"}
    lines = list(ADDR_LINES or site.get("postal_address") or [])
    m = POSTCODE_RE.match(lines[-1]) if lines else None
    if m:
        lines[-1] = m.group(1)
        address["postalCode"] = m.group(2)
    keys = ["streetAddress", "addressLocality", "addressRegion"]
    if len(lines) > 3:
        lines[0:len(lines) - 2] = [", ".join(lines[0:len(lines) - 2])]
    for key, line in zip(keys, [l for l in lines if l]):
        address[key] = line
    data = {
        "@context": "https://schema.org",
        # Both a place and the congregation: Church carries the address and map
        # pin, Organization the legal name, email and logo, which Google can
        # show beside the church's name in search results.
        "@type": ["Church", "Organization"],
        "name": SITE_NAME,
        "url": BASE_URL,
        "logo": BASE_URL + "logo.png",
        "image": SHARE_IMAGE_URL,
        "address": address,
        "geo": {"@type": "GeoCoordinates", "latitude": LAT, "longitude": LON},
    }
    if site.get("legal_name"):
        data["legalName"] = site["legal_name"]
    if EMAIL:
        data["email"] = EMAIL
    out = json.dumps(data, ensure_ascii=False, indent=2)
    return (out.replace("</", "<\\/").replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))

pages = {}
for fn in sorted(os.listdir(os.path.join(CONTENT, "pages"))):
    stem, ext = os.path.splitext(fn)
    if ext == ".yml":
        page = load("pages/" + fn)
        # A parked page is kept in content/ but not built, listed or linked:
        # set "parked: true" in its file to take it off the site, and remove
        # the flag to bring it back.
        if page.get("parked") is True:
            continue
        pages[stem] = page

# Pages CMS names a new page's file from its title. A title such as "Index"
# would otherwise overwrite the home page.
OUTPUT = {slug: slug + "-page" if slug in RESERVED else slug for slug in pages}


def href(slug):
    return "%s.html" % OUTPUT[slug]


# The page whose blocks include a calendar, if any, so the home page's preview
# can link to it. Editors add the block to whichever page they choose.
CALENDAR_SLUG = next((s for s in pages if any(
    isinstance(b, dict) and b.get("_block") == "calendar" for b in pages[s].get("blocks") or [])), None)


def title_of(slug):
    return pages[slug].get("title") or slug


def listed_under(slug):
    if slug in MENU_PAGES:
        return None
    place = pages[slug].get("listed_under")
    return place if place in SECTION_PAGES else "footer"


def listed(place):
    """The pages listed in one place, in the order editors set."""
    found = [s for s in pages if listed_under(s) == place]
    return sorted(found, key=lambda s: (
        pages[s].get("position") if isinstance(pages[s].get("position"), (int, float)) else float("inf"),
        title_of(s).lower()))


SECTIONS = {parent: listed(parent) for parent in SECTION_PAGES}
FOOTER_PAGES = listed("footer")


def parent_of(slug):
    place = listed_under(slug)
    return place if place in SECTION_PAGES else None


# The stylesheet goes inside every page rather than being fetched: on a slow
# phone connection a separate request left the page blank until it arrived.
# Compressed it is a few kilobytes, less than the round trip it saves.
with open(os.path.join(ROOT, "styles.css"), encoding="utf-8") as f:
    CSS = f.read()

# The tab icon is the church's K emblem, design/kelty-kirk-logo.svg, traced
# from the enamel badge: black K, purple top, red left, white right, green
# below. A simplified drawing of it sits beside it. The icon has the emblem
# on white, small enough to sit whole inside the circle Google crops
# search-result icons to, as favicon.ico at 16 to 64px and
# apple-touch-icon.png at 180px.

# The same emblem leads the name at the top of every page, drawn inline so it
# costs no extra request. It is hidden from screen readers: the name beside
# it already says where the link goes.
with open(os.path.join(ROOT, "design", "kelty-kirk-logo.svg"), encoding="utf-8") as f:
    EMBLEM = f.read().strip().replace(
        "<svg ", '<svg class="wordmark__emblem" aria-hidden="true" focusable="false" ', 1)

# A visitor's own choice of light or dark, set from the footer, is applied
# before anything is drawn, so a dark page never flashes light first. With
# no choice saved, the stylesheet follows the device's setting.
THEME_SCRIPT = ('<script>try{var t=localStorage.getItem("theme");'
                'if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}</script>')

# The footer's Appearance choice. Hidden until its script runs, as without
# JavaScript it could not do anything; the device's setting still applies.
THEME_SWITCH = '''<div class="theme" data-theme-switch hidden>
      <span class="theme__label" id="theme-label">Appearance:</span>
      <div class="theme__options" role="group" aria-labelledby="theme-label">
        <button type="button" data-theme-choice="">Match device</button>
        <button type="button" data-theme-choice="light">Light</button>
        <button type="button" data-theme-choice="dark">Dark</button>
      </div>
    </div>
<script>
(function () {
  var root = document.documentElement;
  var box = document.querySelector("[data-theme-switch]");
  if (!box) { return; }
  var buttons = box.querySelectorAll("[data-theme-choice]");
  function show() {
    var now = root.dataset.theme || "";
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].setAttribute("aria-pressed", buttons[i].getAttribute("data-theme-choice") === now ? "true" : "false");
    }
  }
  for (var i = 0; i < buttons.length; i++) {
    buttons[i].addEventListener("click", function () {
      var choice = this.getAttribute("data-theme-choice");
      if (choice) { root.dataset.theme = choice; } else { delete root.dataset.theme; }
      try {
        if (choice) { localStorage.setItem("theme", choice); } else { localStorage.removeItem("theme"); }
      } catch (e) {}
      show();
    });
  }
  show();
  box.hidden = false;
})();
</script>'''


# On a phone the main menu folds behind a Menu button. The button stays
# hidden until this script runs, so without JavaScript the menu is simply
# shown in full. It runs straight after the header, before the page is
# drawn, so the menu never shows open and then snaps shut.
MENU_SCRIPT = '''<script>
(function () {
  var head = document.querySelector(".masthead");
  var button = head && head.querySelector(".menu-button");
  if (!button) { return; }
  function set(open) {
    head.classList.toggle("masthead--open", open);
    button.setAttribute("aria-expanded", open ? "true" : "false");
  }
  button.addEventListener("click", function () {
    set(button.getAttribute("aria-expanded") !== "true");
  });
  head.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && button.getAttribute("aria-expanded") === "true") {
      set(false);
      button.focus();
    }
  });
  head.classList.add("masthead--js");
  button.hidden = false;
})();
</script>'''


# Every click otherwise waits on a fresh round trip to the host before the
# next page can even start drawing. Chrome and Edge render a page in the
# background once a pointer rests on its link (or a finger goes down), so
# the click just swaps it in. Prerendering is skipped in some conditions
# (battery saver, low memory, automated browsers), so the same links are
# also prefetched, which still saves the round trip. The main menu's pages
# are fetched as soon as the page is idle, since they are the likeliest
# next step and each is only a few kilobytes compressed. Other browsers
# ignore all of this.
SPECULATION = ('<script type="speculationrules">'
               '{"prerender": [{"where": %s, "eagerness": "moderate"}],'
               ' "prefetch": [{"where": %s, "eagerness": "moderate"},'
               ' {"where": {"selector_matches": ".masthead a"}, "eagerness": "eager"}]}'
               '</script>')
# Which links count as this site's pages: those ending .html, or on the live
# site any address here with no "." in it, so files such as the calendar
# download are never fetched in advance.
PAGE_LINKS = ('{"and": [{"href_matches": "*"}, {"not": {"href_matches": "*.*"}}]}'
              if CLEAN_URLS else '{"href_matches": "*.html"}')
SPECULATION %= (PAGE_LINKS, PAGE_LINKS)


# Every page head() writes without noindex, with its title, for sitemap.xml.
INDEXED = []


def head(title, desc, active, path, noindex=False, base=False):
    """path is the page's own address (e.g. "index.html"), for its canonical
    URL and og:url: not always the same as active, which is the NAV item to
    highlight and is None off the main menu. base is only for 404.html, which
    GitHub Pages can serve at any missing address, at any depth under the
    site: a <base> makes this page's own relative links, and its stylesheet's
    and preloaded font's relative paths, resolve against the site root
    regardless of where the request that produced the 404 was made."""
    if title == SITE_NAME:
        full = "%s | Church of Scotland in Kelty, Fife" % SITE_NAME
    elif SITE_NAME in title:
        full = title
    else:
        full = "%s | %s" % (title, SITE_NAME)
    # Home leads the menu on every page, the home page included, where it is
    # marked as the current page like any other. Not everyone knows the name
    # at the top goes home, and a menu that changes from page to page is
    # harder to learn than one that never moves.
    nav = "".join(
        '<li><a href="%s"%s>%s</a></li>'
        % (href, ' aria-current="page"' if href == active else "", label)
        for href, label in [("index.html", "Home")] + NAV)
    robots = '<meta name="robots" content="noindex, nofollow">\n' if noindex else ""
    page_url = BASE_URL if path == "index.html" else BASE_URL + path
    if not noindex:
        INDEXED.append((page_url, "Home page" if title == SITE_NAME else title))
    social = desc or SITE_DESCRIPTION
    # Kept on a noindex page too: a link to it shared in a chat still deserves
    # a proper preview, and a canonical URL is never wrong to state.
    social_tags = (
        '<link rel="canonical" href="{url}">\n'
        '<meta property="og:type" content="website">\n'
        '<meta property="og:locale" content="en_GB">\n'
        '<meta property="og:site_name" content="{site}">\n'
        '<meta property="og:title" content="{title}">\n'
        '<meta property="og:description" content="{desc}">\n'
        '<meta property="og:url" content="{url}">\n'
        '<meta property="og:image" content="{image}">\n'
        '<meta property="og:image:type" content="image/jpeg">\n'
        '<meta property="og:image:width" content="{imagew}">\n'
        '<meta property="og:image:height" content="{imageh}">\n'
        '<meta property="og:image:alt" content="{imagealt}">\n'
        '<meta name="twitter:card" content="summary_large_image">\n'
    ).format(url=attr(page_url), site=attr(SITE_NAME), title=attr(full), desc=attr(social),
             image=attr(SHARE_IMAGE_URL), imagealt=attr(SHARE_ALT),
             imagew=SHARE_SIZE[0], imageh=SHARE_SIZE[1])
    base_tag = '<base href="%s">\n' % attr(BASE_URL) if base else ""
    json_ld = ('<script type="application/ld+json">\n%s\n</script>\n' % church_json_ld()
               if path == "index.html" else "")
    return f'''<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{base_tag}<title>{attr(full)}</title>
<meta name="description" content="{attr(desc or SITE_DESCRIPTION)}">
{robots}{social_tags}<link rel="preload" href="fonts/space-grotesk-latin.woff2" as="font" type="font/woff2" crossorigin>
<link rel="icon" href="favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="apple-touch-icon.png">
<meta name="color-scheme" content="light dark">
<meta name="format-detection" content="telephone=no">
{THEME_SCRIPT}
<style>{CSS}</style>
{SPECULATION}
{json_ld}</head>
<body>
<a class="skip" href="#main">Skip to the main content</a>
<header class="masthead">
  <a class="wordmark" href="index.html">{EMBLEM}<span>{text(SITE_NAME)}</span></a>
  <button class="menu-button" type="button" aria-expanded="false" aria-controls="menu" hidden><span class="menu-button__icon" aria-hidden="true"></span>Menu</button>
  <nav id="menu" aria-label="Main"><ul>{nav}</ul></nav>
</header>
{MENU_SCRIPT}
<main id="main" tabindex="-1">
'''


def foot():
    global CHARITY_WARNED
    addr = "<br>".join(text(l) for l in ADDR_LINES)
    charity = text(site.get("charity_number")) or TODO
    if not site.get("charity_number") and not CHARITY_WARNED:
        CHARITY_WARNED = True
        TO_CONFIRM.append((CURRENT_PAGE[0], CURRENT_PAGE[1], "Scottish charity number"))
    # Two short columns, each in alphabetical order: the editors' footer
    # pages, then the pages about the site itself.
    links = "".join('<li><a href="%s">%s</a></li>' % (href(s), text(title_of(s)))
                    for s in sorted(FOOTER_PAGES, key=lambda s: title_of(s).lower()))
    about = '<li><a href="%s">About this website</a></li>' % attr(REPO_URL) if REPO_URL else ""
    about += '<li><a href="sitemap.html">Site map</a></li>'
    return f'''</main>
<footer class="footer">
  <div class="footer__top">
    <nav class="footer__nav" aria-label="More pages"><ul class="footer__links">{links}</ul><ul class="footer__links">{about}</ul></nav>
    <address class="footer__contact">{addr}<br><a href="mailto:{attr(EMAIL)}">{text(EMAIL)}</a></address>
  </div>
  <div class="footer__base">
    {THEME_SWITCH}
    <p class="footer__legal"><span>{text(site.get("legal_name"))}</span>
      <span>Scottish charity number {charity}</span></p>
  </div>
</footer>
</body>
</html>
'''


def row(s, hid=None):
    """hid, when set, gives the heading a stable id and makes it a jump
    target: focusable but off the tab order, and clear of anything sticky
    once scrolled to, for a page with a chapter list linking to it."""
    confirm = bool(s.get("to_confirm"))
    if confirm:
        TO_CONFIRM.append((CURRENT_PAGE[0], CURRENT_PAGE[1], s.get("heading")))
    return ('<section class="%s"><h2%s>%s</h2><div class="row__body">%s%s</div></section>'
            % ("row row--todo" if confirm else "row",
               ' id="%s" tabindex="-1"' % hid if hid else "",
               text(s.get("heading")),
               TODO if confirm else "", md(s.get("body"))))


def cards(children):
    out = ['<ul class="cards">']
    for slug in children:
        blurb = (pages[slug].get("card") or "").strip()
        # A card with no blurb keeps its box and gains an arrow, so it still
        # reads as a link beside cards that have words in them. The arrow is
        # hidden from screen readers so the link's name stays the page title.
        cls = "" if blurb else ' class="cards__bare"'
        arrow = "" if blurb else ' <span class="cards__arrow" aria-hidden="true">&rarr;</span>'
        out.append('<li><a href="%s"%s><span class="cards__title">%s%s</span>%s</a></li>'
                   % (href(slug), cls, text(title_of(slug)), arrow,
                      '<span class="cards__blurb">%s</span>' % text(blurb) if blurb else ""))
    out.append("</ul>")
    return "".join(out)


def questions(q, home=False):
    """A wash band of questions answered in full. On the home page it is where
    a first-time visitor learns what a Sunday service is like."""
    items = q.get("items") or []
    for i in items:
        if i.get("to_confirm"):
            TO_CONFIRM.append((CURRENT_PAGE[0], CURRENT_PAGE[1], i.get("heading")))
    lis = "".join(
        '<li><h3>%s</h3>%s%s</li>'
        % (text(i.get("heading")), TODO if i.get("to_confirm") else "",
           md(i.get("body")).replace("<ul>", '<ul class="expect__bullets">'))
        for i in items)
    lede = q.get("lede")
    return ('<section class="expect%s">'
            '<div class="expect__inner">'
            '<h2 class="expect__h">%s</h2>'
            '%s'
            '<ul class="expect__list">%s</ul>'
            '</div></section>'
            % (" expect--home" if home else "", text(q.get("heading")),
               '<p class="expect__lede">%s</p>' % text(lede) if lede else "", lis))


def page_slug(ref):
    """A page chosen in the editor is stored as its file's path."""
    slug = os.path.splitext(os.path.basename(str(ref or "")))[0]
    return slug if slug in pages else None


def link_target(b):
    slug = page_slug(b.get("page"))
    if slug:
        return href(slug)
    url = (b.get("url") or "").strip()
    if "@" in url and ":" not in url:
        return "mailto:" + url
    return url


def notice(b):
    label = (b.get("label") or "").strip() or "Notice"
    return ('<aside class="notice" data-show-until="%s"><p class="notice__label">%s</p>'
            '<h2>%s</h2><div class="notice__body">%s</div></aside>'
            % (as_date(b["until"]).isoformat(), text(label), text(b.get("heading")), md(b.get("body"))))


# The daily build takes a notice off once its date passes, but GitHub stops
# scheduled runs on a repository nobody has changed for 60 days. This hides
# a lapsed notice in the browser as well, so it never outlives its date.
NOTICE_SCRIPT = ('<script>\n(function () {\n' + JS_UK_DATE_HELPERS + '''
  var today = ukNow().date;
  var notices = document.querySelectorAll("[data-show-until]");
  for (var i = 0; i < notices.length; i++) {
    if (notices[i].getAttribute("data-show-until") < today) notices[i].hidden = true;
  }
})();
</script>''')


def photo_block(b):
    src, w, h = publish_image(b["image"])
    cap = b.get("caption")
    return ('<figure class="row row--photo"><img src="%s" alt="%s" width="%d" height="%d">%s</figure>'
            % (src, attr(b.get("alt")), w, h,
               '<figcaption>%s</figcaption>' % text(cap) if cap else ""))


def links_block(b):
    chosen = [s for s in map(page_slug, b.get("pages") or []) if s]
    if not chosen:
        return ""
    h = b.get("heading")
    return '<section class="links">%s%s</section>' % (
        "<h2>%s</h2>" % text(h) if h else "", cards(chosen))


def blocks(items, solid_used=False, home=False, chapter_list=False, wrap_class="stack"):
    """Renders a page's blocks in the order editors set, with rules the editor
    cannot see: a notice past its date is dropped and any others move to the
    top, only the first map is shown, only the first calendar is shown, and
    only the first button is solid. Blocks that sit in the page's text column
    share one .stack (or wrap_class, for a page with its own outer grid);
    a questions band spans the full width, so it closes the stack and starts
    a new one. With chapter_list, every text block's heading gets a stable id
    for the page's chapter list to link to, collected into CHAPTER_ENTRIES."""
    CHAPTER_ENTRIES.clear()
    ABOUT_ID.clear()
    EDITOR_NOTES.clear()
    SET_ASIDE.clear()
    chapter_ids = set()
    items = [b for b in items or [] if isinstance(b, dict)]
    live = [b for b in items if b.get("_block") == "notice" and b.get("until")
            and as_date(b["until"]) >= TODAY]
    for b in live:
        if (as_date(b["until"]) - TODAY).days <= 7:
            NOTICES_ENDING.append((CURRENT_PAGE[0], CURRENT_PAGE[1], as_date(b["until"])))
    rest = [b for b in items if b.get("_block") != "notice"]
    out, stack = [], []

    def flush():
        if stack:
            out.append('<div class="%s">%s</div>' % (wrap_class, "".join(stack)))
            stack.clear()

    map_done = calendar_done = False
    for b in live + rest:
        kind = b.get("_block")
        if kind == "notice":
            stack.append(notice(b))
            if b is live[-1]:
                stack.append(NOTICE_SCRIPT)
        elif kind == "text":
            heading = (b.get("heading") or "").strip()
            hid = unique_id("chapter", heading, chapter_ids) if chapter_list and heading else None
            if hid:
                CHAPTER_ENTRIES.append((hid, heading))
            if heading.lower() == ABOUT_THIS_TEXT.lower() and SET_ASIDE and not ABOUT_ID:
                nid = unique_id("chapter", NOTES_HEADING, chapter_ids) if chapter_list else "notes"
                if chapter_list:
                    CHAPTER_ENTRIES.insert(len(CHAPTER_ENTRIES) - (1 if hid else 0), (nid, NOTES_HEADING))
                stack.append(notes_row(nid))
            if heading.lower() == ABOUT_THIS_TEXT.lower() and not ABOUT_ID:
                hid = hid or "about-this-text"
                ABOUT_ID.append(hid)
            stack.append(row(b, hid))
        elif kind == "photo" and b.get("image"):
            stack.append(photo_block(b))
        elif kind == "button" and link_target(b):
            stack.append('<p class="button-row"><a class="button%s" href="%s">%s</a></p>'
                         % (" button--ghost" if solid_used else "", attr(link_target(b)),
                            text(b.get("label"))))
            solid_used = True
        elif kind == "links":
            stack.append(links_block(b))
        elif kind == "map" and not map_done:
            stack.append('<section class="row"><h2>%s</h2><div class="row__body">%s</div></section>'
                         % (text(b.get("heading")), osm_map(b.get("caption"))))
            map_done = True
        elif kind == "next" and next_meeting_html(b):
            stack.append(next_meeting_html(b))
        elif kind == "calendar" and not calendar_done:
            intro = (b.get("intro") or "").strip()
            stack.append(('<p class="calendar__intro">%s</p>' % text(intro) if intro else "") + calendar_html())
            calendar_done = True
        elif kind == "questions":
            flush()
            out.append(questions(b, home))
    flush()
    return "".join(out)


def chapter_list_html(entries):
    """The sticky list of chapter headings beside a long page's text, and its
    phone drop-down equivalent: the same .index markup, styling and script as
    the photo gallery's album list. A heading with no leading number in it,
    such as a preface before chapter 1 or a note after the last chapter,
    keeps none; a heading missing one in the middle of the numbered run
    (there is none in the site's own content) takes the number after the one
    before it, so the list still reads in order."""
    if len(entries) < 2:
        return ""
    rows = [[hid, heading] + list(chapter_number_and_title(heading)) for hid, heading in entries]
    numbered = [i for i, r in enumerate(rows) if r[2]]
    if numbered:
        prev = None
        for i in range(numbered[0], numbered[-1] + 1):
            if rows[i][2]:
                prev = int(rows[i][2].rstrip("."))
            elif prev is not None:
                prev += 1
                rows[i][2] = "%d." % prev
    items = "".join(
        '<li><a href="#%s"><span class="index__num">%s</span> <span class="index__title">%s</span></a></li>'
        % (hid, text(num), text(title))
        for hid, _, num, title in rows)
    options = "".join(
        '<option value="%s">%s</option>' % (hid, text(("%s %s" % (num, title)).strip()))
        for hid, _, num, title in rows)
    return ('<nav class="index" aria-label="Chapters" data-observe><h2>Chapters</h2><ul>%s</ul>'
            '<label class="index__pick" hidden>Go to chapter<select>%s</select></label></nav>'
            % (items, options))


def osm_map(caption):
    """A pin on OpenStreetMap, loaded only when the visitor asks for it.

    The embed is a third-party frame: showing it on page load would hand a
    visitor's IP address to OpenStreetMap before they had asked for a map,
    which is the same thing the self-hosted fonts exist to avoid. So the
    frame is built by the button below rather than shipped in the markup,
    the button is revealed by that script, and a visitor with no JavaScript
    is left with the address and the plain link, which is the whole answer
    anyway."""
    bbox = "%.4f,%.4f,%.4f,%.4f" % (LON - 0.0040, LAT - 0.0018,
                                    LON + 0.0040, LAT + 0.0018)
    embed = ("https://www.openstreetmap.org/export/embed.html"
             "?bbox=%s&amp;layer=mapnik&amp;marker=%s,%s" % (bbox, LAT, LON))
    full = ("https://www.openstreetmap.org/?mlat=%s&amp;mlon=%s"
            "#map=17/%s/%s" % (LAT, LON, LAT, LON))
    return f'''<div class="map" data-embed="{embed}">
      <p class="map__caption">{text(caption)}</p>
      <button class="map__load" type="button" hidden>Show the map</button>
      <p class="map__note">The map comes from OpenStreetMap. Nothing is
      requested from them until you press the button.</p>
      <p class="map__link"><a href="{full}">Open this location in OpenStreetMap</a></p>
    </div>
<script>
/* Reveals the button only where it can work, then swaps it for the frame. */
(function () {{
  var box = document.querySelector(".map");
  if (!box) return;
  var btn = box.querySelector(".map__load");
  btn.hidden = false;
  btn.addEventListener("click", function () {{
    var frame = document.createElement("iframe");
    frame.className = "map__frame";
    frame.src = box.dataset.embed;
    frame.title = "Map showing Kelty Kirk on Oakfield Street";
    frame.loading = "lazy";
    frame.setAttribute("referrerpolicy", "no-referrer");
    box.replaceChild(frame, btn);
    box.querySelector(".map__note").remove();
    var full = document.createElement("button");
    full.type = "button";
    full.className = "map__load map__full";
    full.textContent = "Full screen";
    full.setAttribute("aria-pressed", "false");
    frame.after(full);
    /* A class rather than the Fullscreen API, which iPhones only allow
       for video. Escape or the same button closes it. */
    function setFull(on) {{
      box.classList.toggle("map--full", on);
      document.documentElement.classList.toggle("map-open", on);
      full.textContent = on ? "Close full screen" : "Full screen";
      full.setAttribute("aria-pressed", on ? "true" : "false");
    }}
    full.addEventListener("click", function () {{
      setFull(!box.classList.contains("map--full"));
    }});
    document.addEventListener("keydown", function (e) {{
      if (e.key === "Escape" && box.classList.contains("map--full")) {{
        setFull(false);
        full.focus();
      }}
    }});
    frame.focus();
  }});
}})();
</script>'''

def md_inline(s):
    """A Markdown string rendered without its wrapping <p>, for one line of
    text that needs a link but sits in a tag the caller supplies itself."""
    return md(s).removeprefix("<p>").removesuffix("</p>")


def breadcrumbs(slug):
    """Home, then each section above the page, then the page itself, for a
    page that sits under a section. A page on the main menu or in the footer
    has none: the menu or footer already says where it is."""
    trail = []
    up = parent_of(slug)
    while up:
        trail.insert(0, up)
        up = parent_of(up)
    if not trail:
        return ""
    links = [("index.html", "Home")] + [(href(s), title_of(s)) for s in trail]
    items = "".join('<li><a href="%s">%s</a></li>' % (attr(h), text(t)) for h, t in links)
    items += '<li aria-current="page">%s</li>' % text(title_of(slug))
    return '<nav class="crumbs" aria-label="Breadcrumb"><ol>%s</ol></nav>' % items


def next_meeting_html(b):
    """A "Next meeting" line for a page, worked out from the What's on entry
    whose title is given, so it moves on by itself after each meeting. Empty
    if no entry has that title or none is still to come."""
    title = (b.get("title") or "").strip()
    # Every entry with this title counts, so a one-off meeting slotted in
    # between a repeating run is found too.
    entries = [a for a in ACTIVITIES if (a.get("title") or "").strip() == title]
    if not entries:
        return ""
    occs = occurrences(entries, TODAY, TODAY + datetime.timedelta(days=366))
    if not occs:
        return ""
    o = occs[0]
    d = o["date"]
    when = '<time datetime="%s">%s</time>' % (d.isoformat(), text(longdate(d)))
    if o["time"]:
        when += ", %s" % text(o["time"])
    # The tile repeats the date in the sentence beside it, so screen readers
    # skip it and read the sentence once.
    tile = ('<div class="next-meeting__tile" aria-hidden="true">'
            '<span class="next-meeting__weekday">%s</span>'
            '<span class="next-meeting__day">%d</span>'
            '<span class="next-meeting__month">%s</span></div>'
            % (d.strftime("%A"), d.day, d.strftime("%B")))
    # The words around the date are the editor's, with the old fixed wording
    # kept for a block saved before they could be changed. An emptied
    # "Text underneath" means none.
    lead = (b.get("lead") or "").strip() or "The next %s meeting is on" % title
    more = b.get("more")
    if more is None:
        more = NEXT_MEETING_MORE
    more = str(more).strip()
    return ('<section class="row next-meeting"><h2>%s</h2><div class="row__body">'
            '<div class="next-meeting__card">%s<div class="next-meeting__text">'
            '<p class="next-meeting__when">%s <strong>%s</strong>.</p>'
            '%s%s'
            '</div></div></div></section>'
            % (text(b.get("heading") or "Next meeting"), tile, text(lead), when,
               next_meeting_talk(o),
               '<p class="next-meeting__more">%s</p>' % md_inline(more) if more else ""))


NEXT_MEETING_MORE = "Future meetings are listed on [Groups and activities (calendar)](groups.html)."


def next_meeting_talk(o):
    """The lines under a Next meeting date: any note for that date, then the
    topic, the presenter with the few words on who they are, and any longer
    paragraph about them, each only if given."""
    out = []
    if o["note"]:
        out.append('<p class="next-meeting__topic">%s</p>' % text(o["note"]))
    if o["topic"]:
        out.append('<p class="next-meeting__topic">Topic: <strong>%s</strong></p>' % text(o["topic"]))
    if o["presenter"]:
        out.append('<p class="next-meeting__presenter">%s</p>' % text(with_presenter(o)))
    if presenter_bio(o):
        out.append('<p class="next-meeting__bio">%s</p>' % text(presenter_bio(o)))
    return "".join(out)


def band(title, lede, eyebrow=None, note="", crumbs=""):
    e = crumbs or ('<p class="eyebrow">%s</p>' % text(eyebrow) if eyebrow else "")
    l = '<p class="lede">%s</p>' % md_inline(lede) if lede else ""
    return '<div class="band"><div class="band__inner">%s<h1>%s</h1>%s%s</div></div>' % (e, text(title), l, note)


def about_note():
    """On a creed or confession, the About this text section sits after the
    whole text, so a reader starting at the top would not know it is there.
    This line under the introduction points to it."""
    if not ABOUT_ID:
        return ""
    keys = []
    if SET_ASIDE:
        keys.append('Passages in square brackets with a number after them, '
                    '<span class="set-aside" aria-hidden="true"><span class="set-aside__mark">[</span>'
                    'like this<span class="set-aside__mark">]</span></span><sup class="set-aside__note" '
                    'aria-hidden="true">1</sup>, are ones the Church of Scotland has since distanced '
                    'itself from, marked as in its Book of Confessions. The number links to a note.')
    if EDITOR_NOTES:
        # A one-word gloss shows what it looks like; a longer note would
        # crowd the key.
        example = next((n for n in EDITOR_NOTES if "," not in n and len(n.split()) <= 3), None)
        keys.append('Words in square brackets with no number%s were added by the editor of this edition.'
                    % (', such as <span class="ed">%s</span>,' % html.escape(example) if example else ""))
    key = "".join('<p class="band__note band__note--key">%s</p>' % k for k in keys)
    return ('<p class="band__note">Where this text comes from, how it has been edited and its '
            'copyright are explained at the foot of the page. '
            '<a href="#%s">Read about this text</a></p>%s' % (ABOUT_ID[0], key))


# A postcode, and "Fife" before it, is kept on one line so a narrow screen
# never leaves "KY4" at the end of one line and "0DA" on the next. Only the
# words a reader sees change, never a tag, script or style.
POSTCODE = re.compile(r"\b(?:(Fife) )?([A-Z]{1,2}\d[A-Z\d]?) (\d[A-Z]{2})\b")
HTML_SKIP = re.compile(r"(<script\b.*?</script>|<style\b.*?</style>|<[^>]*>)", re.S | re.I)


def keep_postcodes_together(body):
    def bind(m):
        return ("%s&nbsp;" % m.group(1) if m.group(1) else "") + "%s&nbsp;%s" % (m.group(2), m.group(3))
    return "".join(p if i % 2 else POSTCODE.sub(bind, p) for i, p in enumerate(HTML_SKIP.split(body)))


def write(filename, body):
    if filename.endswith(".html"):
        body = keep_postcodes_together(body)
    with open(os.path.join(ROOT, filename), "w", encoding="utf-8") as f:
        f.write(body)


# ---------------------------------------------------------------- home

CURRENT_PAGE = ("Home page", "index.html")

home = load("home.yml")
week = load("this-week.yml")
photo, pw, ph = publish_image(home["photo"])

# What the This week box actually shows: this-week.yml's own date if it has
# not passed, else the next What's on occurrence flagged for it, else
# nothing. week_preview()'s de-duplication has to agree with whichever one
# that is, so both use box below.
box = this_week_source(week)
box_time = parse_time(box["time"]) if box else None
preview = week_preview(box["date"] if box else None, box_time)

# A link to the Watch online page when the service is at Kelty Kirk, the
# only place it is livestreamed from. Left off when that page is parked.
WATCH_SLUG = "watch-online" if "watch-online" in pages else None


def watch_line(b):
    venue = (b["venue"] or "").strip().lower()
    if not WATCH_SLUG or venue not in ("", SITE_NAME.lower()):
        return ""
    return ('<p class="week__watch">Can’t be there? <a href="%s">Watch online</a></p>'
            % attr(href(WATCH_SLUG)))


if box is None:
    week_box = '<p class="week__where">%s</p>' % text(
        (home.get("week_empty") or "").strip() or "The next service will be listed here soon.")
elif box["source"] == "file":
    week_box = (
        f'<p class="week__date">{longdate(box["date"])} <span class="week__time">{text(box["time"])}</span></p>'
        + ('<p class="week__joint">%s</p>' % text(box["headline"]) if box["headline"] else "")
        + f'<p class="week__where"><strong>{text(box["venue"])}</strong>{text(box["address"])}</p>'
        + ('<p class="week__note">%s</p>' % md_inline(box["note"]) if box["note"] else "")
        + watch_line(box)
        + f'<p class="week__updated">Updated {longdate(last_changed("this-week.yml"))}</p>')
else:  # "whats-on": the fallback occurrence from What's on
    note = box["note"]
    week_box = (
        f'<p class="week__date">{longdate(box["date"])} <span class="week__time">{text(time_label(box["time"]))}</span></p>'
        + ('<p class="week__joint">%s</p>' % text(note) if note else "")
        + f'<p class="week__where"><strong>{text(box["venue"])}</strong>{text(box["address"])}</p>'
        + watch_line(box)
        + '<p class="week__updated">From What’s on</p>')

# A short look-ahead below the Sunday service, linking to the full calendar
# page when one exists. Left out entirely when there is nothing to show.
coming_up = ""
if preview:
    lis = "".join(preview_line(o, extra=(i >= PREVIEW_SHOWN)) for i, o in enumerate(preview))
    coming_up = ('<h2 class="week__sub">Calendar preview</h2>'
                '<ul class="week__list" data-preview-list>%s</ul>'
                % lis)
    if CALENDAR_SLUG:
        coming_up += '<p class="week__more"><a href="%s">See all activities</a></p>' % href(CALENDAR_SLUG)
    # Its own column on wide screens, so it needs a wrapper of its own; see
    # .week:has(.week__coming) in styles.css.
    coming_up = '<div class="week__coming" data-preview>%s</div>' % coming_up + PREVIEW_SCRIPT

# The buttons under the welcome, first solid and the rest outlined. A
# home.yml saved before they could be edited has none, and gets the two the
# page always had.
HERO_BUTTONS = [{"label": "Who we are", "url": "about.html"},
                {"label": "Get in touch", "url": "contact.html"}]
_hero = [b for b in (home.get("buttons") if "buttons" in home else HERO_BUTTONS) or []
         if isinstance(b, dict) and (b.get("label") or "").strip() and link_target(b)]
hero_buttons = ('<div class="hero__actions">%s</div>' % "".join(
    '<a class="button%s" href="%s">%s</a>' % (" button--ghost" if i else "", attr(link_target(b)), text(b["label"]))
    for i, b in enumerate(_hero))) if _hero else ""

body = head(SITE_NAME, home.get("description"), "index.html", "index.html")
body += f'''<div class="hero">
  <div class="hero__text">
    <h1 class="hero__name">{text(SITE_NAME)}</h1>
    <p class="hero__addr">{text(ADDR_ONE)}</p>
    <p class="welcome">{text(home.get("welcome"))}</p>
    {hero_buttons}
  </div>
  <img class="hero__img" fetchpriority="high" src="{photo}" alt="{attr(home.get("photo_description"))}" width="{pw}" height="{ph}">
</div>
<div class="split">
  <aside class="week" aria-labelledby="week-h">
    <div class="week__main">
      <p class="week__label" id="week-h">{text((home.get("week_label") or "").strip() or "This week")}</p>
      {week_box}
    </div>
    {coming_up}
  </aside>
</div>
'''
# The hero already carries the page's solid button.
body += blocks(home.get("blocks"), solid_used=bool(_hero), home=True)
body += foot()
write("index.html", body)

# ---------------------------------------------------------------- access and parking

# Kept apart from the other pages because it sits in the main menu without
# being one of the editable pages, and its introduction is always the
# church's address from site.yml.
access = load("access.yml")
CURRENT_PAGE = (access.get("title"), "access-and-parking.html")
b = head(access.get("title"), access.get("description"), "access-and-parking.html",
        "access-and-parking.html")
b += band(access.get("title"), ADDR_ONE + ".")
b += blocks(access.get("blocks"))
b += foot()
write("access-and-parking.html", b)

# ---------------------------------------------------------------- photo gallery


def same_words(a, b):
    squash = lambda s: " ".join("".join(c for c in s.casefold() if c.isalnum() or c.isspace()).split())
    return squash(a) == squash(b)


def gallery_item(p, album_id):
    """One photo in an album's grid, linking to the whole photo, which the
    viewer steps through album by album. Returns "" for a photo the build must
    not show: one with no description, or one showing people who can be
    recognised without the tick to say they agreed."""
    image, alt = p.get("image"), (p.get("alt") or "").strip()
    if not image:
        return ""
    if not alt:
        print("gallery: left out %s, as it has no description" % image)
        GALLERY_SKIPPED.append("%s (no description)" % os.path.basename(image))
        return ""
    if p.get("people") and not p.get("consent"):
        print("gallery: left out %s, as the people in it are not ticked as agreeing" % image)
        GALLERY_SKIPPED.append(alt)
        return ""
    (avif, thumb), w, h = publish_formats(image, GALLERY_THUMB_WIDTH, ["AVIF", "WEBP"])
    (full,), _, _ = publish_formats(image, MAX_IMAGE_WIDTH, ["WEBP"])
    cap = (p.get("caption") or "").strip()
    # A caption that only repeats the description would be read out twice.
    if cap and same_words(cap, alt):
        cap = ""
    return ('<li><figure><a href="%s" data-album="%s" data-caption="%s"><picture>'
            '<source type="image/avif" srcset="%s">'
            '<img src="%s" alt="%s" width="%d" height="%d" loading="lazy" decoding="async">'
            '</picture><span class="visually-hidden"> (opens the larger photo)</span></a>%s</figure></li>'
            % (full, album_id, attr(cap), avif, thumb, attr(alt), w, h,
               '<figcaption>%s</figcaption>' % text(cap) if cap else ""))


def photo_count(n):
    return "%d photo%s" % (n, "" if n == 1 else "s")


# Turns a page's plain list of links (an album list, a chapter list) into a
# drop-down that jumps on choosing an option, once this runs; until then, or
# without it, the full list of links is what shows. Shared by every .index on
# the page, so it also covers a jump to a chapter heading: scrollIntoView
# alone would leave a screen reader reading from wherever focus last was, so
# focus follows the jump onto the heading (a link's own default browser
# behaviour already does this, but a script-driven jump from a <select> does
# not). Where the target has no tabindex, as an album section does not,
# .focus() is silently a no-op.
INDEX_SCRIPT = """
  // A jump within the page replaces the address rather than adding to the
  // history, so Back leaves the page instead of stepping through every
  // chapter or album visited on it. The address still names the section, so
  // a copied link or a reload lands in the same place. Focus moves to the
  // target as a followed link's would; a target that cannot take focus is
  // given tabindex -1 so the next Tab continues from it.
  document.querySelectorAll('.index a[href^="#"]').forEach(function (a) {
    a.addEventListener('click', function (e) {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      var target = document.getElementById(decodeURIComponent(a.getAttribute('href').slice(1)));
      if (!target) return;
      e.preventDefault();
      history.replaceState(history.state, '', a.getAttribute('href'));
      target.scrollIntoView();
      if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
      target.focus({preventScroll: true});
    });
  });
  document.querySelectorAll('.index').forEach(function (nav) {
    var pick = nav.querySelector('.index__pick');
    if (!pick) return;
    pick.hidden = false;
    nav.classList.add('index--js');
    pick.querySelector('select').addEventListener('change', function () {
      var target = document.getElementById(this.value);
      if (!target) return;
      target.scrollIntoView();
      if (typeof target.focus === 'function') target.focus({preventScroll: true});
    });
  });
  // Marks the chapter currently in view, on the pages that ask for it
  // (data-observe): a light progressive enhancement, so its absence changes
  // nothing for a visitor without JavaScript or without IntersectionObserver.
  document.querySelectorAll('.index[data-observe]').forEach(function (nav) {
    var links = {};
    nav.querySelectorAll('a[href^="#"]').forEach(function (a) {
      links[a.getAttribute('href').slice(1)] = a;
    });
    var ids = Object.keys(links);
    if (!ids.length || !window.IntersectionObserver) return;
    var current = null;
    var obs = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        var a = links[entry.target.id];
        if (!a || a === current) return;
        if (current) current.removeAttribute('aria-current');
        a.setAttribute('aria-current', 'location');
        current = a;
        // Keeps the marked chapter visible inside the list's own scroll box
        // without moving the page, which scrollIntoView would also do.
        var r = a.getBoundingClientRect(), box = nav.getBoundingClientRect();
        if (r.top < box.top) nav.scrollTop += r.top - box.top - 8;
        else if (r.bottom > box.bottom) nav.scrollTop += r.bottom - box.bottom + 8;
      });
    }, {rootMargin: '0px 0px -70% 0px'});
    ids.forEach(function (id) { obs.observe(document.getElementById(id)); });
  });
"""

# The viewer only takes over once the script runs; until then, or without it,
# each photo link opens the photo file itself.
GALLERY_SCRIPT = """<dialog class="viewer" aria-label="Photo">
<figure><img alt=""><figcaption></figcaption></figure>
<p class="viewer__bar"><button type="button" data-step="-1">Previous</button>
<span class="viewer__pos"></span><button type="button" data-step="1">Next</button>
<button type="button" data-close>Close</button></p>
</dialog>
<script>
(function () {
""" + INDEX_SCRIPT + """
  var dlg = document.querySelector('.viewer');
  if (!dlg || !dlg.showModal) return;
  var img = dlg.querySelector('img'), cap = dlg.querySelector('figcaption'),
      pos = dlg.querySelector('.viewer__pos'), set = [], at = 0;
  function show() {
    var a = set[at];
    img.src = a.href;
    img.alt = a.querySelector('img').alt;
    cap.textContent = a.dataset.caption;
    pos.textContent = (at + 1) + ' of ' + set.length;
    dlg.querySelectorAll('[data-step]').forEach(function (b) { b.hidden = set.length < 2; });
  }
  function step(d) { at = (at + d + set.length) % set.length; show(); }
  document.addEventListener('click', function (ev) {
    var a = ev.target.closest('a[data-album]');
    if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
    ev.preventDefault();
    set = Array.prototype.slice.call(document.querySelectorAll('a[data-album="' + a.dataset.album + '"]'));
    at = set.indexOf(a);
    show();
    dlg.showModal();
  });
  dlg.addEventListener('click', function (ev) {
    var b = ev.target.closest('button');
    if (!b) { if (ev.target === dlg) dlg.close(); return; }
    if (b.hasAttribute('data-close')) dlg.close(); else step(+b.dataset.step);
  });
  dlg.addEventListener('keydown', function (ev) {
    if (ev.key === 'ArrowRight') step(1);
    if (ev.key === 'ArrowLeft') step(-1);
  });
  dlg.addEventListener('close', function () { img.removeAttribute('src'); });
})();
</script>
"""

# For a page with a chapter list but no photo viewer to go with it.
CHAPTERS_SCRIPT = "<script>\n(function () {\n" + INDEX_SCRIPT + "})();\n</script>\n"


gallery = load("gallery.yml")
CURRENT_PAGE = ("Photo gallery", "photo-gallery.html")
albums, used_ids = [], set()
for a in gallery.get("albums") or []:
    if not isinstance(a, dict):
        continue
    album_id = "album-" + slugify(a.get("title"))
    while album_id in used_ids:
        album_id += "-2"
    used_ids.add(album_id)
    photos = [x for x in (gallery_item(p, album_id) for p in a.get("photos") or []
                          if isinstance(p, dict)) if x]
    # An album whose photos are all held back is left out, not shown empty.
    if photos:
        albums.append((album_id, (a.get("title") or "").strip() or "Photos",
                       (a.get("intro") or "").strip(), photos))

b = head("Photo gallery", gallery.get("description"), "photo-gallery.html", "photo-gallery.html")
b += band("Photo gallery", gallery.get("intro"))
if not albums:
    b += '<div class="stack"><p class="gallery__empty">There are no photos here yet.</p></div>'
else:
    sections = "".join(
        '<section class="album" id="%s" aria-labelledby="%s-h"><h2 id="%s-h">%s</h2>%s'
        '<ul class="gallery">%s</ul></section>'
        % (i, i, i, text(t), '<p class="album__intro">%s</p>' % md_inline(intro) if intro else "",
           "".join(ps))
        for i, t, intro, ps in albums)
    index = ""
    # With one album there is nothing to choose between, so the photos take
    # the full width.
    if len(albums) > 1:
        index = ('<nav class="index" aria-label="Albums"><h2>Albums</h2><ul>%s</ul>'
                 '<label class="index__pick" hidden>Album <select>%s</select></label></nav>'
                 % ("".join('<li><a href="#%s">%s</a><span class="index__meta">%s</span></li>'
                            % (i, text(t), photo_count(len(ps))) for i, t, _, ps in albums),
                    "".join('<option value="%s">%s</option>' % (i, text(t))
                            for i, t, _, _ in albums)))
    b += ('<div class="stack"><div class="albums%s">%s<div class="albums__body">%s</div></div></div>'
          % ("" if index else " albums--single", index, sections))
    b += GALLERY_SCRIPT
b += foot()
write("photo-gallery.html", b)

# ---------------------------------------------------------------- content pages

for slug in pages:
    p = pages[slug]
    # A page deeper down highlights the menu item its section sits under.
    top = slug
    while parent_of(top):
        top = parent_of(top)
    active = "%s.html" % top
    if active not in dict(NAV):
        active = None
    CURRENT_PAGE = (title_of(slug), href(slug))
    b = head(title_of(slug), p.get("description"), active, href(slug))
    wants_chapter_list = bool(p.get("chapter_list"))
    if wants_chapter_list:
        body = blocks(p.get("blocks"), chapter_list=True, wrap_class="index__body")
        nav = chapter_list_html(CHAPTER_ENTRIES)
    else:
        body = blocks(p.get("blocks"))
        nav = ""
    b += band(title_of(slug), p.get("intro"), note=about_note(), crumbs=breadcrumbs(slug))
    # With fewer than two chapters there is nothing to jump between, so the
    # text takes the full width, as a single album's photos do.
    if nav:
        b += '<div class="stack"><div class="chapters">%s%s</div></div>' % (nav, body)
        b += CHAPTERS_SCRIPT
    else:
        b += body
    has_links = any(isinstance(x, dict) and x.get("_block") == "links" for x in p.get("blocks") or [])
    if slug in SECTIONS and SECTIONS[slug] and not has_links:
        # A child marked "strip" is a single link bar above the cards, for
        # something worth finding first without a full card of its own.
        strips = [s for s in SECTIONS[slug] if pages[s].get("strip")]
        rest = [s for s in SECTIONS[slug] if s not in strips]
        for s in strips:
            b += ('<div class="stack"><p class="strip"><a href="%s">%s <span aria-hidden="true">&rarr;</span></a></p></div>'
                  % (href(s), text(title_of(s))))
        if rest:
            b += '<div class="stack">%s</div>' % cards(rest)
    b += foot()
    write(href(slug), b)

# ---------------------------------------------------------------- 404

# GitHub Pages serves this for any address under the site that matches
# nothing built above, at whatever depth the visitor followed a broken or
# outdated link to.
CURRENT_PAGE = ("Page not found", "404.html")
b = head("Page not found", "The page you were looking for could not be found.",
        None, "404.html", noindex=True, base=True)
b += band("Page not found",
         "The page you were looking for could not be found. It may have moved, "
         "or the link to it may be out of date.")
# The main menu pages have no "card" blurb of their own, that being for a
# page listed as another's child; a one-off line for each suits a page shown
# only here.
NOT_FOUND_BLURBS = {
    "about.html": "Who we are and what to expect on a Sunday.",
    "access-and-parking.html": "Getting here, parking, step-free access and buses.",
    "photo-gallery.html": "Photos of the building, the congregation and our events.",
    "community.html": "Groups, activities and how the church serves the wider community.",
    "weddings-baptisms-funerals.html": "Marking life’s milestones with the church.",
    "contact.html": "How to reach us.",
}
not_found_links = [("index.html", "Home", "Back to the start.")] + [
    (nav_href, label, NOT_FOUND_BLURBS.get(nav_href, "")) for nav_href, label in NAV]
b += '<div class="stack"><ul class="cards">%s</ul></div>' % "".join(
    '<li><a href="%s"><span class="cards__title">%s</span>'
    '<span class="cards__blurb">%s</span></a></li>' % (nav_href, text(label), text(blurb))
    for nav_href, label, blurb in not_found_links)
b += foot()
write("404.html", b)

# ---------------------------------------------------------------- editors' checklist


def checklist_section(heading, entries, empty, li):
    body = ('<ul>%s</ul>' % "".join(li(e) for e in entries) if entries
           else '<p class="calendar__empty">%s</p>' % text(empty))
    return '<section class="row"><h2>%s</h2><div class="row__body">%s</div></section>' % (text(heading), body)


def to_confirm_li(e):
    page_title, page_href, heading = e
    return '<li><a href="%s">%s: %s</a></li>' % (attr(page_href), text(page_title), text(heading or ""))


def warning_li(msg):
    # The "what's on: " prefix is only needed to tell these apart in the build
    # log; here they already sit under their own heading.
    prefix = "what's on: "
    return '<li>%s</li>' % text(msg[len(prefix):] if msg.startswith(prefix) else msg)


def photo_li(desc):
    return '<li>%s</li>' % text(desc)


def date_to_confirm_li(o):
    return '<li>%s: %s, %s</li>' % (text(o["title"]), text(longdate(o["date"])),
                                    text(time_label(o["time"]).lower() if not parse_time(o["time"]) else o["time"]))


# Dates of activities set to "confirm_each_date" that fall in the coming week
# and are still unconfirmed, so whoever checks them each week has the list.
DATES_TO_CONFIRM = [o for o in occurrences(ACTIVITIES, TODAY, TODAY + datetime.timedelta(days=6))
                    if o.get("status") == "unconfirmed"]


def ending_li(e):
    page_title, page_href, until = e
    return '<li><a href="%s">%s</a>: %s</li>' % (attr(page_href), text(page_title), text(longdate(until)))


CURRENT_PAGE = ("Editors’ checklist", "editors-checklist.html")
b = head("Editors’ checklist", "A working list of what still needs doing on the site.",
        None, "editors-checklist.html", noindex=True)
b += band("Editors’ checklist",
         "This lists what still needs doing on the site. It rebuilds itself every "
         "time the site does, including the nightly automatic build, so it should "
         "always be up to date. It is not linked from any page, so keep this "
         "address for your own use.")
EDITOR_LINKS = [("https://app.pagescms.org", "Edit the website", "in Pages CMS")]
if REPO_URL:
    EDITOR_LINKS += [(REPO_URL + "/actions", "Recent updates",
                      "whether each save has gone live, or why one failed"),
                     (REPO_URL, "The website’s files on GitHub", "and the guide to how it works")]
b += '<div class="stack">%s</div>' % "".join([
    '<section class="row"><h2>Links for editors</h2><div class="row__body"><ul>%s</ul></div></section>'
    % "".join('<li><a href="%s">%s</a>, %s</li>' % (attr(u), text(t), text(d)) for u, t, d in EDITOR_LINKS),
    checklist_section("Still to confirm", TO_CONFIRM, "Nothing to confirm.", to_confirm_li),
    checklist_section("What’s on", WHATS_ON_WARNINGS, "Nothing to fix.", warning_li),
    checklist_section("Dates to confirm this week", DATES_TO_CONFIRM, "Nothing waiting.", date_to_confirm_li),
    checklist_section("Photos waiting for agreement", GALLERY_SKIPPED, "None.", photo_li),
    checklist_section("Coming off soon", NOTICES_ENDING, "Nothing coming off in the next week.", ending_li),
])
b += foot()
write("editors-checklist.html", b)
print("editors' checklist: %d to confirm, %d calendar warnings, %d photos waiting"
     % (len(TO_CONFIRM), len(WHATS_ON_WARNINGS), len(GALLERY_SKIPPED)))

# Old addresses of pages renamed in the repository, so links and bookmarks to
# them still arrive.
MOVED = {"weddings-funerals-baptisms.html": "weddings-baptisms-funerals.html",
         "building.html": "about.html",
         "outreach.html": "community.html"}
for old, new in MOVED.items():
    write(old, '<!doctype html>\n<html lang="en-GB">\n<meta charset="utf-8">\n<title>Moved</title>\n'
          '<meta http-equiv="refresh" content="0; url=%s">\n'
          '<link rel="canonical" href="%s">\n'
          '<p>This page has moved to <a href="%s">%s</a>.</p>\n' % (new, attr(BASE_URL + new), new, new))

# Only the pages built above stay public, so a page whose file was removed or
# renamed by hand is not left reachable with out-of-date text.
built = ({"index.html", "access-and-parking.html", "photo-gallery.html",
          "editors-checklist.html", "404.html", "sitemap.html"}
        | set(MOVED) | {href(s) for s in pages})
for name in os.listdir(ROOT):
    if name.endswith(".html") and name not in built:
        os.remove(os.path.join(ROOT, name))

# images/ holds only what the pages use, so a photo replaced in the editor does
# not stay public at its old address.
for name in os.listdir(IMAGES):
    if name not in published_images:
        os.remove(os.path.join(IMAGES, name))

# The calendar files stand alongside the HTML whether or not any page has a
# calendar block, so the plain text and subscription links always work.
whats_on_txt()
whats_on_ics()

# The site map for people: every public page by name, linked from the
# footer. It lists itself too, as head() adds it to INDEXED.
CURRENT_PAGE = ("Site map", "sitemap.html")
b = head("Site map", "Every page on the Kelty Kirk website.", None, "sitemap.html")
b += band("Site map", "Every page on the Kelty Kirk website.")
b += '<div class="stack"><ul class="cards">%s</ul></div>' % "".join(
    '<li><a href="%s"><span class="cards__title">%s</span></a></li>'
    % (attr(u[len(BASE_URL):] or "index.html"), text(t))
    for u, t in sorted(set(INDEXED), key=lambda e: (e[0] != BASE_URL, e[1].lower())))
b += foot()
write("sitemap.html", b)

# For search engines: every page that is not noindex, and where to find that
# list. robots.txt only counts at the root of a domain, so it takes effect
# once the site has its own address. Search engines reject any tag the
# sitemap standard does not define, so this holds addresses only.
with open(os.path.join(ROOT, "sitemap.xml"), "w", encoding="utf-8", newline="\n") as f:
    f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "".join("  <url><loc>%s</loc></url>\n" % attr(u)
                      for u in sorted({u for u, _ in INDEXED}, key=lambda u: (u != BASE_URL, u)))
            + "</urlset>\n")
with open(os.path.join(ROOT, "robots.txt"), "w", encoding="utf-8", newline="\n") as f:
    f.write("User-agent: *\nAllow: /\n\nSitemap: %ssitemap.xml\n" % BASE_URL)

# On the live site, links leave off ".html": GitHub Pages serves about.html
# at /about, and the old .html addresses still work, so links shared before
# keep arriving. The workflow that publishes the site turns this on. The
# download copy is opened straight from a computer, with no web server to
# add the ".html" back, so it keeps the full file names.
if CLEAN_URLS:
    names = sorted((n[:-len(".html")] for n in os.listdir(ROOT) if n.endswith(".html")),
                   key=len, reverse=True)
    # A page's name, as a whole link or the start of one: just after a quote,
    # an "=" (as in a redirect's url=), the site's own address or a tag (the
    # moved-page notice), and ending at a quote, "#", "?" or "<". Other
    # sites' .html links are left alone.
    page_link = re.compile(r"""(["'=>]|%s)(%s)\.html(?=["'#?<])"""
                           % (re.escape(BASE_URL), "|".join(map(re.escape, names))))

    def clean(m):
        if m.group(2) != "index":
            return m.group(1) + m.group(2)
        return m.group(1) if m.group(1) == BASE_URL else m.group(1) + "./"

    for name in os.listdir(ROOT):
        if name.endswith(".html") or name == "sitemap.xml":
            path = os.path.join(ROOT, name)
            with open(path, encoding="utf-8") as f:
                body = f.read()
            with open(path, "w", encoding="utf-8",
                      newline="\n" if name == "sitemap.xml" else None) as f:
                f.write(page_link.sub(clean, body))

print("built %d pages" % (len(pages) + 6))
