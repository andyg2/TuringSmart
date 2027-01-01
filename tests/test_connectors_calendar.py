"""The calendar connector: an iCalendar parser, a recurrence expander, and the
readings a panel shows.

Every test fixes "now" and the display zone, so a result never depends on when
or where it is run. The feeds are written inline, in the shapes Google and
Outlook actually produce, rather than fetched: a calendar test that needs
somebody's real calendar tells nobody anything.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from zoneinfo import ZoneInfo

import pytest

from app.backend.sensors.connectors.calendar import (
    CalendarConnector, occurrences, parse_events, split_line, unescape, unfold,
    until_text, zone_for)

UTC = timezone.utc
# Wednesday 6 January 2027, 10:00 UTC.
NOW = datetime(2027, 1, 6, 10, 0, tzinfo=UTC)


def ics(*events: str) -> str:
    body = "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN",
                        *events, "END:VCALENDAR", ""])
    return body


def vevent(*lines: str) -> str:
    return "\r\n".join(["BEGIN:VEVENT", *lines, "END:VEVENT"])


def starts(events, lo=NOW - timedelta(days=1), hi=NOW + timedelta(days=31), tz=UTC):
    return [(o.start.astimezone(UTC).strftime("%m-%d %H:%M"), o.title)
            for o in occurrences(events, lo, hi, tz)]


def by_id(sensors):
    return {s.id: s for s in sensors}


def connector(**kw) -> CalendarConnector:
    return CalendarConnector(now=lambda: NOW, tz=UTC, **kw)


# ----------------------------------------------------------------- the file

def test_folded_lines_are_joined_with_crlf_or_lf():
    text = "SUMMARY:A very long\r\n  title\r\nLOCATION:Room\n\t12\nUID:x"
    assert unfold(text) == ["SUMMARY:A very long title", "LOCATION:Room12", "UID:x"]


def test_escapes_are_undone():
    assert unescape(r"Lunch\, then tea\; maybe\nlater \\ok") == \
        "Lunch, then tea; maybe\nlater \\ok"


def test_a_quoted_parameter_may_hold_a_colon():
    name, params, value = split_line('DTSTART;TZID="Odd:Zone":20270106T090000')
    assert name == "DTSTART"
    assert params["TZID"] == "Odd:Zone"
    assert value == "20270106T090000"


def test_a_reminder_inside_an_event_does_not_retitle_it():
    events = parse_events(ics(vevent(
        "UID:a", "SUMMARY:Dentist", "DTSTART:20270106T120000Z",
        "BEGIN:VALARM", "ACTION:DISPLAY", "SUMMARY:Reminder", "TRIGGER:-PT15M",
        "END:VALARM")))
    assert [e.summary for e in events] == ["Dentist"]


# ------------------------------------------------------------ the time forms

def test_utc_tzid_floating_and_all_day_are_all_placed_correctly():
    events = parse_events(ics(
        vevent("UID:1", "SUMMARY:UTC", "DTSTART:20270106T103000Z",
               "DTEND:20270106T104500Z"),
        vevent("UID:2", "SUMMARY:New York", "DTSTART;TZID=America/New_York:20270106T090000",
               "DURATION:PT1H"),
        vevent("UID:3", "SUMMARY:Floating", "DTSTART:20270106T160000"),
        vevent("UID:4", "SUMMARY:Holiday", "DTSTART;VALUE=DATE:20270107",
               "DTEND;VALUE=DATE:20270108"),
    ))
    got = starts(events)
    assert ("01-06 10:30", "UTC") in got
    assert ("01-06 14:00", "New York") in got       # EST is UTC-5
    assert ("01-06 16:00", "Floating") in got       # read in the display zone
    assert ("01-07 00:00", "Holiday") in got


def test_floating_time_follows_the_display_zone():
    events = parse_events(ics(vevent("UID:3", "SUMMARY:F", "DTSTART:20270106T160000")))
    manila = ZoneInfo("Asia/Manila")
    occ = occurrences(events, NOW - timedelta(days=1), NOW + timedelta(days=2), manila)
    assert occ[0].start.astimezone(UTC).hour == 8


@pytest.mark.parametrize("tzid, utc_hour", [
    ("Pacific Standard Time", 16),
    ("GMT Standard Time", 8),
    ("Singapore Standard Time", 0),
    ("AUS Eastern Standard Time", 21),   # summer in Sydney, UTC+11
    ("W. Europe Standard Time", 7),
    ("/mozilla.org/20050126_1/America/New_York", 13),
    ("(UTC+08:00) Kuala Lumpur, Singapore", 0),
])
def test_windows_and_odd_zone_names_are_understood(tzid, utc_hour):
    events = parse_events(ics(vevent(
        "UID:w", "SUMMARY:W", f'DTSTART;TZID="{tzid}":20270107T080000')))
    occ = occurrences(events, NOW - timedelta(days=1), NOW + timedelta(days=3), UTC)
    assert occ[0].start.astimezone(UTC).hour == utc_hour


def test_an_unknown_zone_falls_back_to_local_time():
    assert zone_for("Customized Time Zone") is None
    events = parse_events(ics(vevent(
        "UID:u", "SUMMARY:U", "DTSTART;TZID=Customized Time Zone:20270106T150000")))
    occ = occurrences(events, NOW - timedelta(days=1), NOW + timedelta(days=3), UTC)
    assert occ[0].start.astimezone(UTC).hour == 15


# ------------------------------------------------------------------ repeating

WEEKLY = ics(
    vevent("UID:series", "SUMMARY:Team sync",
           "DTSTART;TZID=Europe/London:20270104T090000",
           "DTEND;TZID=Europe/London:20270104T093000",
           "RRULE:FREQ=WEEKLY;BYDAY=MO,WE",
           "EXDATE;TZID=Europe/London:20270111T090000"),
    vevent("UID:series", "SUMMARY:Team sync (moved)",
           "RECURRENCE-ID;TZID=Europe/London:20270113T090000",
           "DTSTART;TZID=Europe/London:20270113T150000",
           "DTEND;TZID=Europe/London:20270113T153000"),
    vevent("UID:series", "SUMMARY:Team sync", "STATUS:CANCELLED",
           "RECURRENCE-ID;TZID=Europe/London:20270118T090000",
           "DTSTART;TZID=Europe/London:20270118T090000"),
)


def test_a_weekly_series_with_an_exception_an_override_and_a_cancellation():
    got = starts(parse_events(WEEKLY), hi=datetime(2027, 1, 21, tzinfo=UTC))
    assert got == [
        ("01-06 09:00", "Team sync"),
        # Monday 11th was excluded.
        ("01-13 15:00", "Team sync (moved)"),
        # Monday 18th was cancelled on its own.
        ("01-20 09:00", "Team sync"),
    ]


def test_count_and_until_both_end_a_series():
    events = parse_events(ics(
        vevent("UID:c", "SUMMARY:Counted", "DTSTART:20270105T080000Z",
               "RRULE:FREQ=DAILY;COUNT=3"),
        vevent("UID:u", "SUMMARY:Until", "DTSTART:20270105T070000Z",
               "RRULE:FREQ=DAILY;UNTIL=20270108T070000Z"),
    ))
    got = starts(events)
    assert [s for s, t in got if t == "Counted"] == ["01-06 08:00", "01-07 08:00"]
    assert [s for s, t in got if t == "Until"] == ["01-06 07:00", "01-07 07:00",
                                                   "01-08 07:00"]


def test_count_is_counted_from_the_first_occurrence_not_the_window():
    """A series of five that started two years ago has finished."""
    events = parse_events(ics(vevent(
        "UID:old", "SUMMARY:Old", "DTSTART:20250101T080000Z",
        "RRULE:FREQ=WEEKLY;COUNT=5")))
    assert starts(events) == []


def test_a_series_from_years_ago_still_reaches_today():
    events = parse_events(ics(vevent(
        "UID:long", "SUMMARY:Bins", "DTSTART:20100107T070000Z",
        "RRULE:FREQ=WEEKLY;INTERVAL=2")))
    got = [s for s, _ in starts(events)]
    assert got[0] == "01-07 07:00" or got[0] == "01-14 07:00"
    assert all(s.endswith("07:00") for s in got)
    assert len(got) in (2, 3)


def test_monthly_second_tuesday_and_last_friday():
    events = parse_events(ics(
        vevent("UID:m1", "SUMMARY:Second Tuesday", "DTSTART:20261208T180000Z",
               "RRULE:FREQ=MONTHLY;BYDAY=2TU"),
        vevent("UID:m2", "SUMMARY:Last Friday", "DTSTART:20261225T170000Z",
               "RRULE:FREQ=MONTHLY;BYDAY=-1FR"),
        vevent("UID:m3", "SUMMARY:Rent", "DTSTART:20261201T090000Z",
               "RRULE:FREQ=MONTHLY;BYMONTHDAY=1,-1"),
    ))
    got = starts(events, hi=datetime(2027, 3, 1, tzinfo=UTC))
    assert [s for s, t in got if t == "Second Tuesday"] == ["01-12 18:00", "02-09 18:00"]
    assert [s for s, t in got if t == "Last Friday"] == ["01-29 17:00", "02-26 17:00"]
    assert [s for s, t in got if t == "Rent"] == ["01-31 09:00", "02-01 09:00",
                                                  "02-28 09:00"]


def test_yearly_birthday_as_an_all_day_event():
    events = parse_events(ics(vevent(
        "UID:b", "SUMMARY:Birthday", "DTSTART;VALUE=DATE:19850110",
        "RRULE:FREQ=YEARLY")))
    assert starts(events) == [("01-10 00:00", "Birthday")]


def test_a_series_keeps_its_wall_clock_time_across_daylight_saving():
    """09:00 in New York is 14:00 UTC in winter and 13:00 after 14 March."""
    events = parse_events(ics(vevent(
        "UID:d", "SUMMARY:Call", "DTSTART;TZID=America/New_York:20270308T090000",
        "RRULE:FREQ=WEEKLY")))
    lo = datetime(2027, 3, 7, tzinfo=UTC)
    got = starts(events, lo=lo, hi=lo + timedelta(days=14))
    assert [s for s, _ in got] == ["03-08 14:00", "03-15 13:00"]


def test_a_cancelled_event_is_skipped():
    events = parse_events(ics(vevent(
        "UID:x", "SUMMARY:Off", "STATUS:CANCELLED", "DTSTART:20270106T120000Z")))
    assert starts(events) == []


# ------------------------------------------------------------- the readings

DAY = ics(
    vevent("UID:1", "SUMMARY:Workshop", "DTSTART:20270106T093000Z",
           "DTEND:20270106T110000Z", "LOCATION:Room 4"),
    vevent("UID:2", "SUMMARY:Lunch with Sam\\, Alex", "DTSTART:20270106T103000Z",
           "DTEND:20270106T113000Z", "LOCATION:Cafe\\nHigh Street"),
    vevent("UID:3", "SUMMARY:Review", "DTSTART:20270106T133000Z",
           "DURATION:PT1H"),
    vevent("UID:4", "SUMMARY:Early start", "DTSTART:20270107T083000Z"),
    vevent("UID:5", "SUMMARY:Holiday", "DTSTART;VALUE=DATE:20270106"),
    vevent("UID:6", "SUMMARY:Dropped", "STATUS:CANCELLED",
           "DTSTART:20270106T101500Z"),
)


def test_the_readings_for_a_busy_day():
    got = by_id(connector().readings(parse_events(DAY), NOW))
    assert got["/calendar/next_title"].text == "Lunch with Sam, Alex"
    assert got["/calendar/next_start"].text == "Today 10:30"
    assert got["/calendar/next_start"].value == datetime(2027, 1, 6, 10, 30, tzinfo=UTC).timestamp()
    assert got["/calendar/next_in_minutes"].value == 30
    assert got["/calendar/next_in_minutes"].text == "in 30 min"
    assert got["/calendar/next_location"].text == "Cafe High Street"
    # The meeting in progress wins over the all-day entry it sits inside.
    assert got["/calendar/now_title"].text == "Workshop"
    assert got["/calendar/now_ends_in_minutes"].value == 60
    assert got["/calendar/today_count"].value == 2
    assert got["/calendar/next2_title"].text == "Review"
    assert got["/calendar/next2_start"].text == "Today 13:30"
    assert got["/calendar/next3_title"].text == "Early start"
    assert got["/calendar/next3_start"].text == "Tomorrow 08:30"


def test_an_all_day_event_is_in_progress_but_not_next():
    events = parse_events(ics(
        vevent("UID:5", "SUMMARY:Holiday", "DTSTART;VALUE=DATE:20270106"),
        vevent("UID:6", "SUMMARY:Trip", "DTSTART;VALUE=DATE:20270108",
               "DTEND;VALUE=DATE:20270110"),
        vevent("UID:7", "SUMMARY:Call", "DTSTART:20270111T090000Z"),
    ))
    got = by_id(connector().readings(events, NOW))
    assert got["/calendar/now_title"].text == "Holiday"
    assert got["/calendar/next_title"].text == "Call"
    assert got["/calendar/next_start"].text == "Mon 09:00"
    assert got["/calendar/next_in_minutes"].text == "in 4 days"


def test_all_day_events_are_next_when_nothing_else_is_coming():
    events = parse_events(ics(
        vevent("UID:6", "SUMMARY:Trip", "DTSTART;VALUE=DATE:20270108",
               "DTEND;VALUE=DATE:20270110")))
    got = by_id(connector().readings(events, NOW))
    assert got["/calendar/next_title"].text == "Trip"
    assert got["/calendar/next_start"].text == "Fri, all day"
    assert got["/calendar/now_title"].text == ""


def test_an_empty_calendar_keeps_every_reading():
    got = by_id(connector().readings([], NOW))
    assert len(got) == 11
    assert got["/calendar/next_title"].text == ""
    assert got["/calendar/next_title"].value == 0
    assert got["/calendar/today_count"].value == 0


@pytest.mark.parametrize("minutes, text", [
    (1, "in 1 min"), (59, "in 59 min"), (60, "in 1 h"), (190, "in 3 h 10 min"),
    (1440, "in 1 day"), (3000, "in 2 days"),
])
def test_time_until_reads_naturally(minutes, text):
    assert until_text(minutes) == text


# --------------------------------------------------------------- the network

class _Stand:
    """Serves one body with one status, and counts the requests."""

    def __init__(self, status: int, body: str, ctype: str = "text/calendar"):
        self.status, self.body, self.ctype, self.hits = status, body, ctype, 0
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stand.hits += 1
                payload = stand.body.encode()
                self.send_response(stand.status)
                self.send_header("Content-Type", stand.ctype)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/basic.ics"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stand():
    made = []

    def make(*a, **kw):
        s = _Stand(*a, **kw)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def test_a_round_trip_through_a_server(stand):
    s = stand(200, DAY)
    probe = connector(base=s.url).probe()
    assert probe.ok, probe.detail
    assert by_id(probe.sensors)["/calendar/next_title"].text == "Lunch with Sam, Alex"
    assert s.url not in probe.detail


def test_the_feed_is_reused_while_readings_are_worked_out_again(stand):
    s = stand(200, DAY)
    clock = [NOW]
    c = CalendarConnector(base=s.url, now=lambda: clock[0], tz=UTC)
    c.probe()
    clock[0] = NOW + timedelta(minutes=20)
    again = by_id(c.probe().sensors)
    assert s.hits == 1
    assert again["/calendar/next_in_minutes"].value == 10


def test_a_feed_that_cannot_be_refreshed_is_still_used(stand):
    s = stand(200, DAY)
    c = connector(base=s.url, feed_for=0)
    assert c.probe().ok
    s.status = 500
    probe = c.probe()
    assert probe.ok
    assert "could not refresh" in probe.detail.lower()


def test_not_a_calendar_is_answered_plainly(stand):
    s = stand(200, "<html><body>Sign in</body></html>", "text/html")
    probe = connector(base=s.url).probe()
    assert not probe.ok
    assert "not with a calendar" in probe.detail


def test_a_reset_address_says_so(stand):
    s = stand(404, "Not Found", "text/plain")
    probe = connector(base=s.url).probe()
    assert not probe.ok
    assert "404" in probe.detail and "reset" in probe.detail


def test_nothing_reachable_is_a_plain_detail_not_a_crash():
    probe = connector(base="http://127.0.0.1:9/none.ics", timeout=1).probe()
    assert not probe.ok
    assert "127.0.0.1" not in probe.detail


def test_an_empty_address_asks_for_one():
    probe = connector().probe()
    assert not probe.ok
    assert "iCal" in probe.detail


def test_webcal_is_read_as_https():
    assert connector(base="webcal://example.com/a.ics")._url() == "https://example.com/a.ics"
    assert connector(base="WEBCALS://example.com/a.ics")._url() == "https://example.com/a.ics"


def test_a_file_address_is_refused():
    probe = connector(base="file:///C:/Windows/win.ini").probe()
    assert not probe.ok
