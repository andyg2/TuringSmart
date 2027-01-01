"""A calendar, read from its iCalendar (.ics) address.

Google Calendar calls this the "Secret address in iCal format" and Outlook
calls it a published calendar's ICS link. Either is a plain file over HTTPS,
which is the whole reason for choosing it: no account to sign in to from here,
no OAuth dance, no client id to register. The cost is that the address is a
secret. Anyone holding it can read the calendar, so it is never repeated in a
probe's detail, where it would end up on screen and in logs.

Nothing here leaves the machine apart from the request for the file itself.
The file is parsed here, recurring events are worked out here, and only the
next few events are turned into readings.

The parser is deliberately small. iCalendar is a large standard and most of it
never appears in a real feed: what Google and Outlook actually write is
VEVENT blocks with a start, an end or duration, perhaps a weekly or monthly
rule, some exceptions and a few moved or cancelled instances. That is what is
handled, carefully, and everything else is skipped rather than guessed at.
"""
from __future__ import annotations

import math
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone, tzinfo
from typing import Callable

from .base import Probe, Sensor, open_url

TIMEOUT = 10.0
# How long a downloaded feed is reused. The readings are worked out again on
# every probe, so "in 25 min" stays right to the minute, but the file itself is
# only fetched this often: a calendar changes a few times a day at most, and
# Google rate-limits secret addresses that are polled hard.
FEED_FOR = 300.0
# A feed that could not be refreshed is still used for this long. The events in
# it do not stop being true because the network blinked, and a calendar panel
# that empties every time the Wi-Fi drops is worse than one a few minutes stale.
KEEP_STALE = 86400.0
# Only occurrences in this window are worked out. A day behind catches an event
# that started yesterday and is still running; a month ahead is more than any
# panel shows.
BEHIND = timedelta(days=1)
AHEAD = timedelta(days=31)
# Hard caps, so a malformed or hostile rule cannot spin. A daily rule with a
# COUNT has to be walked from its first occurrence, which is why the period cap
# is generous; anything without a COUNT skips straight to the window instead.
MAX_PERIODS = 10000
MAX_OCCURRENCES = 2000
MAX_EVENTS = 20000

# Outlook writes Windows zone names rather than IANA ones. These are the ones a
# published calendar is most likely to carry. An unknown name falls back to
# this machine's local time, which is right for most people most of the time
# and never worse than dropping the event.
WINDOWS_ZONES = {
    "Pacific Standard Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Central Standard Time": "America/Chicago",
    "Eastern Standard Time": "America/New_York",
    "Atlantic Standard Time": "America/Halifax",
    "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "E. South America Standard Time": "America/Sao_Paulo",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "E. Europe Standard Time": "Europe/Chisinau",
    "FLE Standard Time": "Europe/Helsinki",
    "GTB Standard Time": "Europe/Bucharest",
    "Russian Standard Time": "Europe/Moscow",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Arabian Standard Time": "Asia/Dubai",
    "India Standard Time": "Asia/Kolkata",
    "SE Asia Standard Time": "Asia/Bangkok",
    "Singapore Standard Time": "Asia/Singapore",
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "W. Australia Standard Time": "Australia/Perth",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "E. Australia Standard Time": "Australia/Brisbane",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "New Zealand Standard Time": "Pacific/Auckland",
    "UTC": "UTC",
    "Coordinated Universal Time": "UTC",
}

# Fixed English names rather than strftime("%a"), which follows the machine's
# locale and can hand back a word the panel's font has no glyphs for.
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
WEEKDAY = {code: i for i, code in enumerate(("MO", "TU", "WE", "TH", "FR", "SA", "SU"))}


# --------------------------------------------------------------- the file

@dataclass(slots=True)
class When:
    """A time as the file wrote it, before it is placed on the timeline.

    Kept as wall-clock time plus a zone rather than converted at once, because
    a recurring 09:00 meeting has to stay at 09:00 across a daylight saving
    change, and that only works if the rule is stepped in wall-clock time.
    """

    wall: datetime          # naive
    zone: tzinfo | None     # None means floating: whatever local time is
    all_day: bool = False


@dataclass
class Event:
    uid: str = ""
    summary: str = ""
    location: str = ""
    start: When | None = None
    end: When | None = None
    duration: timedelta | None = None
    rrule: dict[str, str] = field(default_factory=dict)
    exdates: list[When] = field(default_factory=list)
    recurrence_id: When | None = None
    cancelled: bool = False


@dataclass(slots=True)
class Occurrence:
    """One event at one time, placed on the timeline."""

    start: datetime         # aware
    end: datetime           # aware
    title: str
    location: str
    all_day: bool


def unfold(text: str) -> list[str]:
    """Join continuation lines back onto the line they continue.

    The format wraps long lines at 75 octets by breaking the line and starting
    the next with a space or a tab. Some servers write bare LF instead of CRLF,
    so both are accepted.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n[ \t]", "", text)
    return [line for line in text.split("\n") if line.strip()]


def _split_unquoted(text: str, sep: str) -> list[str]:
    parts, quoted, start = [], False, 0
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
        elif ch == sep and not quoted:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def split_line(line: str) -> tuple[str, dict[str, str], str] | None:
    """NAME;PARAM=x;PARAM="y:z":value into its three parts.

    The value starts at the first colon outside quotes, not the first colon:
    a quoted parameter such as a TZID or an Outlook organiser can contain one.
    """
    quoted = False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            head, value = line[:i], line[i + 1:]
            break
    else:
        return None
    parts = _split_unquoted(head, ";")
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, _, val = part.partition("=")
        params[key.strip().upper()] = val.strip().strip('"')
    return parts[0].strip().upper(), params, value


_ESCAPE = re.compile(r"\\([\\,;nN])")


def unescape(value: str) -> str:
    """Undo the format's text escapes: \\n, \\, \\; and \\\\."""
    return _ESCAPE.sub(lambda m: "\n" if m.group(1) in "nN" else m.group(1), value)


_ZONES: dict[str, tzinfo | None] = {}
_OFFSET = re.compile(r"\(UTC([+-])(\d{1,2}):(\d{2})\)")


def zone_for(tzid: str) -> tzinfo | None:
    """The zone a TZID names, or None to fall back to local time."""
    tzid = tzid.strip().strip('"')
    if tzid in _ZONES:
        return _ZONES[tzid]
    from zoneinfo import ZoneInfo

    found: tzinfo | None = None
    # Some writers prefix the IANA name with a path of their own, such as
    # /mozilla.org/20050126_1/America/New_York, so the tail is tried too.
    bits = [b for b in tzid.split("/") if b]
    candidates = [WINDOWS_ZONES.get(tzid, tzid)]
    if len(bits) >= 2:
        candidates += ["/".join(bits[-3:]), "/".join(bits[-2:])]
    for name in candidates:
        try:
            found = ZoneInfo(name)
            break
        except Exception:
            continue
    if found is None:
        # Office 365 sometimes writes a display name such as "(UTC+08:00) Kuala
        # Lumpur, Singapore". Its offset is better than local time, even though
        # it cannot say when daylight saving starts.
        m = _OFFSET.search(tzid)
        if m:
            sign = -1 if m.group(1) == "-" else 1
            found = timezone(sign * timedelta(hours=int(m.group(2)),
                                              minutes=int(m.group(3))))
    _ZONES[tzid] = found
    return found


_DT = re.compile(r"^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?$")


def parse_when(value: str, params: dict[str, str]) -> When | None:
    """One date or date-time value, in any of the three time forms."""
    m = _DT.match(value.strip().upper())
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if m.group(4) is None or params.get("VALUE", "").upper() == "DATE":
            return When(datetime(y, mo, d), None, all_day=True)
        wall = datetime(y, mo, d, int(m.group(4)), int(m.group(5)), int(m.group(6) or 0))
    except ValueError:
        return None
    if m.group(7):
        return When(wall, timezone.utc)
    if "TZID" in params:
        return When(wall, zone_for(params["TZID"]))
    return When(wall, None)


_DURATION = re.compile(
    r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def parse_duration(value: str) -> timedelta | None:
    m = _DURATION.match(value.strip().upper())
    if not m or value.strip().upper() in ("P", "PT"):
        return None
    w, d, h, mi, s = (int(g or 0) for g in m.groups()[1:])
    span = timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=s)
    return -span if m.group(1) == "-" else span


def parse_events(text: str) -> list[Event]:
    """Every VEVENT in a file, with the properties a panel needs.

    Properties are only read while the innermost open block is the VEVENT
    itself. A VALARM inside an event has its own SUMMARY and DESCRIPTION, and
    reading those would retitle the event after its reminder.
    """
    events: list[Event] = []
    stack: list[str] = []
    current: Event | None = None
    for line in unfold(text):
        parsed = split_line(line)
        if parsed is None:
            continue
        name, params, value = parsed
        if name == "BEGIN":
            stack.append(value.strip().upper())
            if stack[-1] == "VEVENT":
                current = Event()
            continue
        if name == "END":
            block = value.strip().upper()
            if stack and stack[-1] == block:
                stack.pop()
            if block == "VEVENT" and current is not None:
                if current.start is not None:
                    events.append(current)
                current = None
                if len(events) >= MAX_EVENTS:
                    break
            continue
        if current is None or not stack or stack[-1] != "VEVENT":
            continue
        if name == "UID":
            current.uid = value.strip()
        elif name == "SUMMARY":
            current.summary = unescape(value)
        elif name == "LOCATION":
            current.location = unescape(value)
        elif name == "DTSTART":
            current.start = parse_when(value, params)
        elif name == "DTEND":
            current.end = parse_when(value, params)
        elif name == "DURATION":
            current.duration = parse_duration(value)
        elif name == "RRULE":
            rule = {}
            for part in value.split(";"):
                key, _, val = part.partition("=")
                if key:
                    rule[key.strip().upper()] = val.strip().upper()
            current.rrule = rule
        elif name == "EXDATE":
            for item in value.split(","):
                when = parse_when(item, params)
                if when is not None:
                    current.exdates.append(when)
        elif name == "RECURRENCE-ID":
            current.recurrence_id = parse_when(value, params)
        elif name == "STATUS":
            current.cancelled = value.strip().upper() == "CANCELLED"
    return events


# ------------------------------------------------------- placing them in time

def _place(wall: datetime, zone: tzinfo | None, floating: tzinfo | None) -> datetime:
    """Wall-clock time in a zone, as an aware moment."""
    if zone is not None:
        return wall.replace(tzinfo=zone)
    if floating is not None:
        return wall.replace(tzinfo=floating)
    try:
        # A naive datetime's astimezone() uses the machine's own rules for that
        # date, daylight saving included.
        return wall.astimezone()
    except (OSError, OverflowError, ValueError):
        # Windows cannot do that before 1970, which a birthday series can
        # reach. Today's offset is close enough for a date that old.
        return wall.replace(tzinfo=datetime.now().astimezone().tzinfo)


def _wall_in(moment: datetime, zone: tzinfo | None, floating: tzinfo | None) -> datetime:
    """An aware moment as wall-clock time in a zone, the reverse of _place."""
    target = zone or floating
    return (moment.astimezone(target) if target else moment.astimezone()).replace(tzinfo=None)


def _last_day(y: int, m: int) -> int:
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return (nxt - timedelta(days=1)).day


_BYDAY = re.compile(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")


def _bydays(rule: dict[str, str]) -> list[tuple[int, int]]:
    """BYDAY=MO,2TU,-1FR as (ordinal, weekday) pairs, ordinal 0 for none."""
    out = []
    for token in filter(None, rule.get("BYDAY", "").split(",")):
        m = _BYDAY.match(token.strip())
        if m:
            out.append((int(m.group(1) or 0), WEEKDAY[m.group(2)]))
    return out


def _ints(rule: dict[str, str], key: str) -> list[int]:
    out = []
    for token in filter(None, rule.get(key, "").split(",")):
        try:
            out.append(int(token))
        except ValueError:
            pass
    return out


def _nth_weekday(y: int, m: int, n: int, wd: int) -> int | None:
    """The day of the month that is the nth (or nth from last) weekday."""
    last = _last_day(y, m)
    if n > 0:
        day = 1 + (wd - date(y, m, 1).weekday()) % 7 + (n - 1) * 7
    else:
        day = last - (date(y, m, last).weekday() - wd) % 7 + (n + 1) * 7
    return day if 1 <= day <= last else None


def _month_days(y: int, m: int, rule: dict[str, str], first: date) -> list[int]:
    """The days of one month a MONTHLY or YEARLY rule lands on."""
    last = _last_day(y, m)
    monthdays = _ints(rule, "BYMONTHDAY")
    bydays = _bydays(rule)
    if monthdays:
        days = sorted({d if d > 0 else last + 1 + d for d in monthdays
                       if d != 0 and 1 <= (d if d > 0 else last + 1 + d) <= last})
        if bydays:
            # Both given means the weekday narrows the dates, as in Friday 13th.
            wanted = {wd for _, wd in bydays}
            days = [d for d in days if date(y, m, d).weekday() in wanted]
    elif bydays:
        found: set[int] = set()
        for n, wd in bydays:
            if n:
                day = _nth_weekday(y, m, n, wd)
                if day:
                    found.add(day)
            else:
                day = 1 + (wd - date(y, m, 1).weekday()) % 7
                found.update(range(day, last + 1, 7))
        days = sorted(found)
    else:
        # A rule on the 31st skips the months that have no 31st, as the
        # standard says, rather than landing on the 30th.
        days = [first.day] if first.day <= last else []
    positions = _ints(rule, "BYSETPOS")
    if positions and days:
        picked = set()
        for p in positions:
            if 0 < p <= len(days):
                picked.add(days[p - 1])
            elif 0 < -p <= len(days):
                picked.add(days[p])
        days = sorted(picked)
    return days


def _period(freq: str, k: int, interval: int, first: date,
            rule: dict[str, str]) -> tuple[date, list[date]] | None:
    """The k-th period of a rule: where it begins, and the dates it lands on."""
    months = _ints(rule, "BYMONTH")
    if freq == "DAILY":
        day = first + timedelta(days=k * interval)
        keep = True
        if rule.get("BYDAY"):
            keep = day.weekday() in {wd for _, wd in _bydays(rule)}
        if keep and rule.get("BYMONTHDAY"):
            last = _last_day(day.year, day.month)
            keep = any(day.day == (d if d > 0 else last + 1 + d)
                       for d in _ints(rule, "BYMONTHDAY"))
        if keep and months:
            keep = day.month in months
        return day, [day] if keep else []
    if freq == "WEEKLY":
        week = first - timedelta(days=first.weekday()) + timedelta(weeks=k * interval)
        wds = sorted({wd for _, wd in _bydays(rule)}) or [first.weekday()]
        days = [week + timedelta(days=wd) for wd in wds]
        if months:
            days = [d for d in days if d.month in months]
        return week, days
    if freq == "MONTHLY":
        index = first.year * 12 + first.month - 1 + k * interval
        y, m = divmod(index, 12)
        m += 1
        if y > 9999:
            return None
        if months and m not in months:
            return date(y, m, 1), []
        return date(y, m, 1), [date(y, m, d) for d in _month_days(y, m, rule, first)]
    if freq == "YEARLY":
        y = first.year + k * interval
        if y > 9999:
            return None
        days = []
        for m in (months or [first.month]):
            if not (1 <= m <= 12):
                continue
            if rule.get("BYMONTHDAY") or (months and rule.get("BYDAY")):
                days += [date(y, m, d) for d in _month_days(y, m, rule, first)]
            elif first.day <= _last_day(y, m):
                # Only the plain "same date every year" form. A birthday on
                # 29 February is then a leap year event, which is what the
                # standard says and what calendars do.
                days.append(date(y, m, first.day))
        return date(y, 1, 1), sorted(days)
    return None


def _skip_to(freq: str, interval: int, first: date, near: date) -> int:
    """How many whole periods can be skipped to get near a date."""
    if freq == "DAILY":
        k = (near - first).days // interval
    elif freq == "WEEKLY":
        week = first - timedelta(days=first.weekday())
        k = (near - week).days // 7 // interval
    elif freq == "MONTHLY":
        k = ((near.year - first.year) * 12 + near.month - first.month) // interval
    else:
        k = (near.year - first.year) // interval
    return max(0, k - 1)


def _key(moment: datetime) -> int:
    return int(moment.timestamp())


def occurrences(events: list[Event], lo: datetime, hi: datetime,
                floating: tzinfo | None = None) -> list[Occurrence]:
    """Every occurrence of every event overlapping lo to hi, sorted by start."""
    # A moved or cancelled instance is its own VEVENT, sharing the series' UID
    # and naming in RECURRENCE-ID which instance it replaces.
    replaced: dict[str, list[When]] = {}
    for ev in events:
        if ev.recurrence_id is not None and ev.uid:
            replaced.setdefault(ev.uid, []).append(ev.recurrence_id)

    out: list[Occurrence] = []
    for ev in events:
        if ev.cancelled:
            continue
        if ev.recurrence_id is not None:
            out += _expand(ev, [], lo, hi, floating, single=True)
        else:
            skip = ev.exdates + replaced.get(ev.uid, [])
            out += _expand(ev, skip, lo, hi, floating, single=not ev.rrule)
        if len(out) >= MAX_OCCURRENCES:
            break
    out.sort(key=lambda o: (o.start, o.title))
    return out


def _overlaps(start: datetime, end: datetime, lo: datetime, hi: datetime) -> bool:
    # A zero-length event (a reminder-style entry) still counts at its moment.
    return start < hi and (end > lo or start >= lo)


def _expand(ev: Event, skip: list[When], lo: datetime, hi: datetime,
            floating: tzinfo | None, single: bool) -> list[Occurrence]:
    start = ev.start
    assert start is not None
    title = " ".join((ev.summary or "").split()) or "(no title)"
    location = " ".join((ev.location or "").split())

    if start.all_day:
        if ev.end is not None:
            days = (ev.end.wall.date() - start.wall.date()).days
        elif ev.duration is not None:
            days = ev.duration.days
        else:
            days = 1
        days = max(1, days)

        def make(wall: datetime) -> Occurrence:
            return Occurrence(_place(wall, None, floating),
                              _place(wall + timedelta(days=days), None, floating),
                              title, location, True)
    else:
        if ev.end is not None:
            span = (_place(ev.end.wall, ev.end.zone, floating)
                    - _place(start.wall, start.zone, floating))
        else:
            span = ev.duration or timedelta(0)
        span = max(span, timedelta(0))

        def make(wall: datetime) -> Occurrence:
            s = _place(wall, start.zone, floating)
            return Occurrence(s, s + span, title, location, False)

    if single:
        occ = make(start.wall)
        return [occ] if _overlaps(occ.start, occ.end, lo, hi) else []

    rule = ev.rrule
    freq = rule.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        # HOURLY and the rest are not in real feeds; show the first instance
        # rather than nothing, since it is certainly a real one.
        occ = make(start.wall)
        return [occ] if _overlaps(occ.start, occ.end, lo, hi) else []
    try:
        interval = max(1, int(rule.get("INTERVAL", "1")))
        count = int(rule["COUNT"]) if "COUNT" in rule else 0
    except ValueError:
        return []

    until: datetime | None = None
    if "UNTIL" in rule:
        u = parse_when(rule["UNTIL"], {})
        if u is not None:
            if u.all_day:
                # A date means the whole of that day is still in the series.
                until = _place(datetime.combine(u.wall.date(), dtime(23, 59, 59)),
                               start.zone, floating)
            else:
                until = _place(u.wall, u.zone or start.zone, floating)

    skip_moments = {_key(_place(w.wall, w.zone or start.zone, floating))
                    for w in skip if not w.all_day}
    skip_days = {w.wall.date() for w in skip if w.all_day}

    first = start.wall.date()
    at = start.wall.time()
    k0 = 0
    if not count:
        # Without a COUNT nothing before the window matters, so whole periods
        # are skipped. With one, every earlier occurrence has to be counted.
        near = _wall_in(lo - BEHIND, start.zone, floating).date()
        k0 = _skip_to(freq, interval, first, near)
    horizon = _wall_in(hi, start.zone, floating).date() + timedelta(days=1)

    out: list[Occurrence] = []
    seen = 0
    for k in range(k0, k0 + MAX_PERIODS):
        period = _period(freq, k, interval, first, rule)
        if period is None:
            break
        anchor, dates = period
        if anchor > horizon:
            break
        for day in dates:
            wall = datetime.combine(day, at)
            if wall < start.wall:
                continue
            occ = make(wall)
            if until is not None and occ.start > until:
                return out
            seen += 1
            if count and seen > count:
                return out
            if occ.start >= hi:
                return out
            if day in skip_days or (not start.all_day and _key(occ.start) in skip_moments):
                continue
            if _overlaps(occ.start, occ.end, lo, hi):
                out.append(occ)
                if len(out) >= MAX_OCCURRENCES:
                    return out
    return out


# ------------------------------------------------------- what a panel shows

def day_label(day: date, today: date) -> str:
    if day == today:
        return "Today"
    if day == today + timedelta(days=1):
        return "Tomorrow"
    if timedelta(0) < day - today < timedelta(days=7):
        return DAYS[day.weekday()]
    return f"{day.day} {MONTHS[day.month - 1]}"


def until_text(minutes: int) -> str:
    """ "in 25 min", "in 3 h 10 min", "in 2 days"."""
    if minutes < 60:
        return f"in {minutes} min"
    if minutes < 1440:
        h, m = divmod(minutes, 60)
        return f"in {h} h {m} min" if m else f"in {h} h"
    days = minutes // 1440
    return "in 1 day" if days == 1 else f"in {days} days"


def _minutes(seconds: float) -> int:
    # Rounded up, so an event 30 seconds away reads "in 1 min", not "in 0 min".
    return max(0, math.ceil(seconds / 60))


class NotACalendar(Exception):
    """The address answered with something that is not an iCalendar file."""


@dataclass
class CalendarConnector:
    """The next few events from one calendar. `base` is its .ics address."""

    base: str = ""
    timeout: float = TIMEOUT
    feed_for: float = FEED_FOR
    # "Now", for tests. Must return an aware datetime.
    now: Callable[[], datetime] | None = None
    # The zone times are shown in and floating times are read in. None means
    # this machine's own, which is what a panel on the desk wants.
    tz: tzinfo | None = None
    _feed: tuple[float, list[Event]] | None = field(default=None, repr=False)

    def _url(self) -> str:
        url = (self.base or "").strip()
        low = url.lower()
        # webcal:// is what a calendar's "subscribe" link says. It is plain
        # HTTPS with a different name, so a browser can hand it to a calendar
        # app instead of downloading it.
        if low.startswith("webcals://"):
            return "https://" + url[len("webcals://"):]
        if low.startswith("webcal://"):
            return "https://" + url[len("webcal://"):]
        return url

    def _fetch(self) -> list[Event]:
        req = urllib.request.Request(self._url(), headers={
            "User-Agent": "TuringSmart", "Accept": "text/calendar, */*"})
        with open_url(req, timeout=self.timeout) as r:
            text = r.read().decode("utf-8", "replace").lstrip("\ufeff")
        if "BEGIN:VCALENDAR" not in text.upper():
            raise NotACalendar()
        return parse_events(text)

    def _events(self) -> tuple[list[Event], str]:
        """The parsed feed, fetched again only when it is older than feed_for.

        Returns the events and a note to add to the detail, which is empty
        unless an old copy is standing in for one that could not be fetched.
        """
        clock = time.monotonic()
        if self._feed is not None and clock - self._feed[0] < self.feed_for:
            return self._feed[1], ""
        try:
            events = self._fetch()
        except Exception:
            if self._feed is not None and clock - self._feed[0] < KEEP_STALE:
                age = int((clock - self._feed[0]) // 60)
                return self._feed[1], (f" Could not refresh it, so this is the "
                                       f"copy from {age} min ago.")
            raise
        self._feed = (clock, events)
        return events, ""

    def probe(self) -> Probe:
        if not self._url():
            return Probe(detail="Give the calendar's iCal address. In Google "
                                "Calendar it is Settings, the calendar's name, "
                                "Integrate calendar, Secret address in iCal format.")
        try:
            events, note = self._events()
        except NotACalendar:
            return Probe(detail="That address answered, but not with a calendar. "
                                "Use the address ending in .ics: in Google Calendar "
                                "the Secret address in iCal format, not the public "
                                "web page.")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                return Probe(detail=f"The calendar server answered {e.code}. The "
                                    f"address may have been reset or mistyped: copy "
                                    f"it again from the calendar's settings.")
            return Probe(detail=f"The calendar server answered {e.code}. Try again "
                                f"in a few minutes.")
        except ValueError as e:
            return Probe(detail=f"That address cannot be used: {e}.")
        except Exception as e:
            # The reason only, never the address: it is a secret.
            reason = getattr(e, "reason", None) or e
            return Probe(detail=f"Could not reach the calendar: {reason}. Check "
                                f"this machine is online.")

        now = self.now() if self.now else datetime.now(timezone.utc)
        sensors, upcoming = self._readings(events, now)
        if upcoming:
            detail = f"{upcoming} events in the next 31 days."
        else:
            detail = "The calendar was read, and has nothing in the next 31 days."
        return Probe(ok=True, sensors=sensors, detail=detail + note)

    def _local(self, moment: datetime) -> datetime:
        return moment.astimezone(self.tz) if self.tz else moment.astimezone()

    def _start_text(self, occ: Occurrence, today: date) -> str:
        local = self._local(occ.start)
        label = day_label(local.date(), today)
        if occ.all_day:
            return "All day" if label == "Today" else f"{label}, all day"
        return f"{label} {local:%H:%M}"

    def readings(self, events: list[Event], now: datetime) -> list[Sensor]:
        """The readings for a parsed calendar at a given moment.

        Every reading is always present, empty when there is nothing to say,
        so a panel bound to next3_title does not lose its binding on a quiet
        week.
        """
        return self._readings(events, now)[0]

    def _readings(self, events: list[Event], now: datetime) -> tuple[list[Sensor], int]:
        occs = occurrences(events, now - BEHIND, now + AHEAD, self.tz)
        today = self._local(now).date()

        running = [o for o in occs if o.start <= now < o.end]
        # A meeting in progress says more than the all-day "Holiday" it sits in.
        running.sort(key=lambda o: (o.all_day, -o.start.timestamp()))
        timed = [o for o in occs if o.start > now and not o.all_day]
        # All-day events are not "next" while anything timed is coming: an
        # all-day entry tomorrow would otherwise hide this afternoon's meeting
        # for the rest of today.
        nexts = timed or [o for o in occs if o.start > now and o.all_day]
        today_count = sum(1 for o in timed if self._local(o.start).date() == today)

        def sensor(key: str, name: str, value: float = 0.0, text: str | None = None,
                   unit: str = "") -> Sensor:
            return Sensor(id=f"/calendar/{key}", name=name, kind="Calendar",
                          value=value, unit=unit, where="calendar", text=text)

        out: list[Sensor] = []
        first = nexts[0] if nexts else None
        # A title's number says whether there is one, so a layer can be hidden
        # or dimmed on an empty calendar.
        out.append(sensor("next_title", "Next event", float(first is not None),
                          first.title if first else ""))
        out.append(sensor("next_start", "Next event starts",
                          first.start.timestamp() if first else 0.0,
                          self._start_text(first, today) if first else ""))
        mins = _minutes((first.start - now).total_seconds()) if first else 0
        out.append(sensor("next_in_minutes", "Minutes to the next event",
                          float(mins), until_text(mins) if first else "", " min"))
        out.append(sensor("next_location", "Next event location",
                          float(bool(first and first.location)),
                          first.location if first else ""))

        cur = running[0] if running else None
        out.append(sensor("now_title", "Event in progress", float(cur is not None),
                          cur.title if cur else ""))
        out.append(sensor("now_ends_in_minutes", "Minutes until it ends",
                          float(_minutes((cur.end - now).total_seconds())) if cur else 0.0,
                          unit=" min"))
        out.append(sensor("today_count", "Events still to come today",
                          float(today_count)))
        for n in (2, 3):
            occ = nexts[n - 1] if len(nexts) >= n else None
            out.append(sensor(f"next{n}_title", f"Event {n}", float(occ is not None),
                              occ.title if occ else ""))
            out.append(sensor(f"next{n}_start", f"Event {n} starts",
                              occ.start.timestamp() if occ else 0.0,
                              self._start_text(occ, today) if occ else ""))
        # Not a reading: how many there are to come, for the detail line.
        return out, sum(1 for o in occs if o.end > now)
