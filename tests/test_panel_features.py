"""Thresholds, pages, wrapped and scrolling text, QR codes, pictures from a
reading, timers and the brightness schedule.

Each is checked through the compositor the runtime uses, by rendering and
looking at pixels where that is the honest test, because the point of all of
them is what reaches the glass.
"""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pytest
from PIL import Image

from app.backend.model.panel import Brightness, Panel
from app.backend.render.compositor import Compositor, is_dynamic, qr_matrix, wrap_lines
from app.backend.render import paint as P
from app.backend.sensors import timers
from app.backend.sensors.base import Reading, Snapshot

FONT = "jetbrains-mono/JetBrainsMono-Bold.ttf"


def panel(layers, **extra) -> Panel:
    return Panel.model_validate({"canvas": {"width": 200, "height": 200,
                                            "background": "#000000"},
                                 "layers": layers, **extra})


def snap(at: float = 0.0, **values) -> Snapshot:
    s = Snapshot(at=at)
    for path, v in values.items():
        path = path.replace("__", ".")
        s.readings[path] = Reading(text=v) if isinstance(v, str) else Reading(value=v)
    return s


def pixel(img: Image.Image, x: int, y: int) -> tuple[int, int, int]:
    return img.getpixel((x, y))[:3]


BAR = {"type": "bar", "id": "b", "at": {"x": 0, "y": 0}, "size": {"w": 200, "h": 20},
       "bind": "cpu.percent", "fill": "#00ff00"}


# ------------------------------------------------------------- style rules

def test_a_rule_recolours_the_layer_while_it_holds():
    p = panel([{**BAR, "rules": [{"above": 80, "fill": "#ff0000"}]}])
    c = Compositor(p)
    assert pixel(c.frame(snap(cpu__percent=50)), 10, 10) == (0, 255, 0)
    assert pixel(c.frame(snap(cpu__percent=90)), 10, 10) == (255, 0, 0)


def test_the_first_rule_that_holds_wins():
    rules = [{"above": 90, "fill": "#ff0000"}, {"above": 60, "fill": "#ffff00"}]
    c = Compositor(panel([{**BAR, "rules": rules}]))
    assert pixel(c.frame(snap(cpu__percent=70)), 10, 10) == (255, 255, 0)
    assert pixel(c.frame(snap(cpu__percent=95)), 10, 10) == (255, 0, 0)


def test_a_rule_does_not_change_the_saved_panel():
    p = panel([{**BAR, "rules": [{"above": 10, "fill": "#ff0000"}]}])
    Compositor(p).frame(snap(cpu__percent=90))
    assert p.layers[0].fill.color == "#00ff00"


def test_a_rule_can_watch_another_reading_and_match_a_word():
    rules = [{"bind": "/check1/nas/up", "equals": "down", "fill": "#ff0000"}]
    c = Compositor(panel([{**BAR, "rules": rules}]))
    s = snap(cpu__percent=100)
    s.readings["/check1/nas/up"] = Reading(value=0, text="DOWN")
    assert pixel(c.frame(s), 10, 10) == (255, 0, 0)


def test_show_when_hides_a_layer_the_rest_of_the_time():
    banner = {"type": "rect", "id": "r", "at": {"x": 0, "y": 0}, "size": {"w": 50, "h": 50},
              "fill": "#ffffff", "show_when": {"bind": "cpu.percent", "above": 90}}
    p = panel([banner])
    assert is_dynamic(p.layers[0]), "a conditional layer cannot be baked into the base"
    c = Compositor(p)
    assert pixel(c.frame(snap(cpu__percent=50)), 5, 5) == (0, 0, 0)
    assert pixel(c.frame(snap(cpu__percent=95)), 5, 5) == (255, 255, 255)


def test_a_condition_with_no_test_never_holds():
    banner = {"type": "rect", "id": "r", "at": {"x": 0, "y": 0}, "size": {"w": 50, "h": 50},
              "fill": "#ffffff", "show_when": {"bind": "cpu.percent"}}
    assert pixel(Compositor(panel([banner])).frame(snap(cpu__percent=95)), 5, 5) == (0, 0, 0)


def test_a_rule_reading_is_one_the_built_app_reads():
    """bound_paths decides which sources a built panel reads, so a reading only
    a rule watches must be in it or the rule never fires on the glass."""
    p = panel([{**BAR, "rules": [{"bind": "/check1/nas/up", "below": 1, "fill": "#f00"}]}])
    assert "/check1/nas/up" in p.bound_paths()


# ------------------------------------------------------------------- pages

def _two_pages(**pages):
    white = {"type": "rect", "id": "a", "at": {"x": 0, "y": 0}, "size": {"w": 50, "h": 50},
             "fill": "#ffffff", "page": 1}
    red = {**white, "id": "b", "fill": "#ff0000", "page": 2}
    return panel([white, red], pages=pages)


def test_pages_take_turns():
    c = Compositor(_two_pages(seconds=10))
    assert pixel(c.frame(snap(at=1)), 5, 5) == (255, 255, 255)
    assert pixel(c.frame(snap(at=11)), 5, 5) == (255, 0, 0)
    assert pixel(c.frame(snap(at=21)), 5, 5) == (255, 255, 255)


def test_a_reading_picks_the_page_and_a_page_that_does_not_exist_is_ignored():
    c = Compositor(_two_pages(bind="/telegram1/cmd/page"))
    s = snap()
    s.readings["/telegram1/cmd/page"] = Reading(value=2)
    assert pixel(c.frame(s), 5, 5) == (255, 0, 0)
    s.readings["/telegram1/cmd/page"] = Reading(value=7)
    assert pixel(c.frame(s), 5, 5) == (255, 255, 255)


def test_page_zero_is_on_every_page():
    p = _two_pages(seconds=10)
    p.layers.append(p.layers[0].model_copy(update={"id": "all", "page": 0,
                                                   "at": p.layers[0].at.model_copy(update={"x": 100})}))
    c = Compositor(p)
    for at in (1, 11):
        assert pixel(c.frame(snap(at=at)), 105, 5) == (255, 255, 255)


# -------------------------------------------------------------------- text

def test_wrapping_breaks_on_words_and_ends_in_an_ellipsis():
    fnt = P.font(FONT, 20)
    lines = wrap_lines("one two three four five six seven eight nine ten", 120, fnt, 2)
    assert len(lines) == 2
    assert lines[-1].endswith("...")
    assert all(fnt.measureText(line) <= 120 for line in lines)


def test_a_word_longer_than_the_box_is_cut():
    fnt = P.font(FONT, 20)
    lines = wrap_lines("x" * 60, 100, fnt)
    assert len(lines) > 1 and all(fnt.measureText(line) <= 100 for line in lines)


def test_a_wrapped_layer_reports_its_whole_box():
    p = panel([{"type": "text", "id": "t", "at": {"x": 0, "y": 0}, "width": 150,
                "size": 20, "text": "one two three four five six seven eight"}])
    box = Compositor(p).bounds(Snapshot())[0]
    assert box["w"] == 150 and box["h"] > 40


def test_scrolling_text_moves_with_time_and_stays_in_its_box():
    t = {"type": "text", "id": "t", "at": {"x": 20, "y": 20}, "width": 100, "scroll": 30,
         "size": 20, "text": "a headline far too long to fit in a hundred pixels"}
    p = panel([t])
    assert is_dynamic(p.layers[0])
    c = Compositor(p)
    a = np.asarray(c.frame(snap(at=0)))
    b = np.asarray(c.frame(snap(at=1)))
    assert (a != b).any()
    # Nothing drawn outside the box.
    assert not a[:, :20, :3].any() and not a[:, 121:, :3].any()


def test_short_scrolling_text_stands_still():
    t = {"type": "text", "id": "t", "at": {"x": 0, "y": 0}, "width": 180, "scroll": 30,
         "size": 20, "text": "short"}
    c = Compositor(panel([t]))
    assert np.array_equal(np.asarray(c.frame(snap(at=0))), np.asarray(c.frame(snap(at=3))))


# ---------------------------------------------------------------------- QR

def test_a_qr_code_is_drawn_sharp_and_square():
    q = {"type": "qr", "id": "q", "at": {"x": 0, "y": 0}, "size": 100, "text": "hello"}
    img = Compositor(panel([q])).frame(Snapshot())
    arr = np.asarray(img)[:100, :100, :3]
    # Only black and white: whole-pixel modules, no blurred edges.
    assert set(np.unique(arr)) <= {0, 255}
    rows = qr_matrix("hello")
    assert len(rows) == len(rows[0]) >= 21


def test_a_qr_code_follows_its_reading():
    q = {"type": "qr", "id": "q", "at": {"x": 0, "y": 0}, "size": 100, "bind": "/x1/url"}
    c = Compositor(panel([q]))
    a = np.asarray(c.frame(snap(**{"/x1/url": "https://example.com/a"})))
    b = np.asarray(c.frame(snap(**{"/x1/url": "https://example.com/b"})))
    assert (a != b).any()


# ------------------------------------------------------ picture from a reading

def _pic(path: str) -> Snapshot:
    return snap(**{"/media1/art": path})


def test_an_image_can_come_from_a_reading(tmp_path):
    f = tmp_path / "art.png"
    Image.new("RGB", (10, 10), (0, 0, 255)).save(f)
    layer = {"type": "image", "id": "i", "at": {"x": 0, "y": 0},
             "size": {"w": 40, "h": 40}, "bind": "/media1/art"}
    img = Compositor(panel([layer])).frame(_pic(str(f)))
    assert pixel(img, 20, 20) == (0, 0, 255)


@pytest.mark.parametrize("named", [r"\\host\share\a.png", "//host/share/a.png",
                                   "http://example.com/a.png", "relative.png",
                                   "C:/no/such/file.png"])
def test_a_reading_cannot_point_an_image_off_this_machine(named):
    """A source can say anything. A share would be contacted, and Windows
    offers it the login's password hash, just for being drawn."""
    layer = {"type": "image", "id": "i", "at": {"x": 0, "y": 0},
             "size": {"w": 40, "h": 40}, "bind": "/media1/art"}
    img = Compositor(panel([layer])).frame(_pic(named))
    # The placeholder, not a picture.
    assert pixel(img, 1, 1) != (0, 0, 0)


# ------------------------------------------------------------------ timers

NOON_UTC = datetime(2027, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


def test_a_zone_timer_tells_the_time_there():
    p = panel([], timers=[{"id": "ny", "kind": "zone", "zone": "America/New_York"},
                          {"id": "mnl", "kind": "zone", "zone": "Asia/Manila"}])
    s = timers.apply(Snapshot(), p.timers, NOON_UTC)
    assert s.reading("timer.ny.time").text == "07:00"
    assert s.reading("timer.mnl.time").text == "20:00"
    assert s.reading("timer.ny.offset").text == "UTC-05:00"


def test_a_countdown_counts_down_then_up():
    p = panel([], timers=[{"id": "go", "kind": "countdown",
                           "until": "2027-01-15T12:01:30+00:00"}])
    s = timers.apply(Snapshot(), p.timers, NOON_UTC)
    assert s.reading("timer.go.remaining").text == "01:30"
    assert s.reading("timer.go.done").value == 0
    later = timers.apply(Snapshot(), p.timers, NOON_UTC.replace(minute=5))
    assert later.reading("timer.go.done").value == 1
    assert later.reading("timer.go.elapsed").text == "03:30"


def test_a_cycle_alternates_focus_and_break():
    p = panel([], timers=[{"id": "f", "kind": "cycle", "work": 25, "rest": 5, "start": "09:00"}])
    local = datetime(2027, 1, 15, 9, 10).astimezone()
    s = timers.apply(Snapshot(), p.timers, local)
    assert s.reading("timer.f.phase").text == "focus"
    assert s.reading("timer.f.remaining").text == "15:00"
    s = timers.apply(Snapshot(), p.timers, local.replace(minute=27))
    assert s.reading("timer.f.phase").text == "break"
    assert s.reading("timer.f.remaining").text == "03:00"
    assert s.reading("timer.f.round").text == "1"


@pytest.mark.parametrize("bad", [
    {"id": "x", "kind": "zone", "zone": "Nowhere/Atlantis"},
    {"id": "x", "kind": "zone"},
    {"id": "x", "kind": "countdown", "until": "next tuesday"},
    {"id": "Bad Id", "kind": "zone", "zone": "UTC"},
])
def test_a_timer_that_cannot_work_is_refused_on_load(bad):
    with pytest.raises(ValueError):
        panel([], timers=[bad])


def test_two_timers_cannot_share_an_id():
    with pytest.raises(ValueError):
        panel([], timers=[{"id": "a", "kind": "zone", "zone": "UTC"},
                          {"id": "a", "kind": "zone", "zone": "UTC"}])


def test_the_preview_draws_timers_from_the_real_arithmetic():
    """Not an invented value: the preview clock is fixed, so the figure is known."""
    from app.backend.api.render import _preview

    p = panel([{"type": "text", "id": "t", "at": {"x": 0, "y": 0}, "bind": "timer.utc.time"}],
              timers=[{"id": "utc", "kind": "zone", "zone": "UTC"}])
    s = _preview(p, 0.0, live_clock=False)
    from app.backend.sensors.stub import FIXED_CLOCK

    assert s.reading("timer.utc.time").text == \
        FIXED_CLOCK.astimezone(timezone.utc).strftime("%H:%M")


# -------------------------------------------------------------- brightness

@pytest.mark.parametrize("minute, idle, wanted", [
    (12 * 60, None, 60),          # midday
    (23 * 60, None, 5),           # late evening, across midnight
    (3 * 60, None, 5),            # small hours
    (7 * 60, None, 60),           # the night ends on the minute
    (12 * 60, 600.0, 2),          # idle for ten minutes
    (12 * 60, 60.0, 60),          # idle for one
])
def test_the_brightness_schedule(minute, idle, wanted):
    b = Brightness(day=60, night=5, night_from="22:00", night_to="07:00",
                   idle_minutes=5, idle=2)
    assert b.level(minute, idle) == wanted


def test_the_runtime_dims_only_when_the_level_changes():
    from runtime.loop import PanelRunner

    class Fake:
        brightness = 50
        sent: list[int] = []

        def set_brightness(self, v):
            self.sent.append(v)
            self.brightness = v

    p = panel([], brightness={"day": 30, "night": 30})
    runner = PanelRunner(p, asset_dir=None)
    t = Fake()
    runner._apply_brightness(t)
    runner._apply_brightness(t)
    assert t.sent == [30]


def test_a_fixed_label_stays_on_top_of_a_tile_that_changes():
    """A label baked into the base was drawn under a tile painted each frame,
    so a status tile with a colour rule hid its own name."""
    tile = {**BAR, "id": "tile", "rules": [{"above": 80, "fill": "#ff0000"}]}
    label = {"type": "rect", "id": "label", "at": {"x": 0, "y": 0},
             "size": {"w": 10, "h": 10}, "fill": "#0000ff"}
    c = Compositor(panel([tile, label]))
    for value in (50, 90):
        assert pixel(c.frame(snap(cpu__percent=value)), 5, 5) == (0, 0, 255)
    assert pixel(c.frame(snap(cpu__percent=90)), 50, 10) == (255, 0, 0)


# ------------------------------------------- comparing readings, and / or

def _banner(when):
    return {"type": "rect", "id": "r", "at": {"x": 0, "y": 0}, "size": {"w": 50, "h": 50},
            "fill": "#ffffff", "show_when": when}


def _shows(when, **readings):
    s = snap()
    for key, value in readings.items():
        path = key.replace("__", ".")
        s.readings[path] = value if isinstance(value, Reading) else Reading(value=value)
    return pixel(Compositor(panel([_banner(when)])).frame(s), 5, 5) == (255, 255, 255)


@pytest.mark.parametrize("how, a, b, shown", [
    ("above", 5, 3, True), ("above", 3, 3, False), ("below", 2, 3, True),
    ("at_least", 3, 3, True), ("at_least", 2, 3, False), ("at_most", 3, 3, True),
    ("at_most", 4, 3, False), ("equal", 3, 3, True), ("equal", 4, 3, False),
    ("not_equal", 4, 3, True), ("not_equal", 3, 3, False),
])
def test_a_reading_can_be_compared_with_another(how, a, b, shown):
    when = {"bind": "cpu.percent", "compare": how, "than": "gpu.percent"}
    assert _shows(when, cpu__percent=a, gpu__percent=b) is shown


def test_words_are_compared_as_words():
    when = {"bind": "/a1/state", "compare": "equal", "than": "/b1/state"}
    up, also_up, down = Reading(value=1, text="Up"), Reading(value=7, text=" up "), Reading(value=1, text="down")
    assert _shows(when, **{"/a1/state": up, "/b1/state": also_up})
    assert not _shows(when, **{"/a1/state": up, "/b1/state": down})


def test_a_comparison_with_nothing_to_compare_with_never_holds():
    assert not _shows({"bind": "cpu.percent", "compare": "above"}, cpu__percent=99)


def test_tests_join_with_and_and_or_in_the_order_written():
    hot_and_busy = {"bind": "cpu.percent", "above": 80,
                    "also": [{"bind": "gpu.percent", "above": 80}]}
    assert _shows(hot_and_busy, cpu__percent=90, gpu__percent=90)
    assert not _shows(hot_and_busy, cpu__percent=90, gpu__percent=10)
    either = {"bind": "cpu.percent", "above": 80,
              "also": [{"join": "or", "bind": "gpu.percent", "above": 80}]}
    assert _shows(either, cpu__percent=10, gpu__percent=90)
    assert not _shows(either, cpu__percent=10, gpu__percent=10)
    # a and b, or c: taken left to right.
    three = {"bind": "cpu.percent", "above": 80,
             "also": [{"bind": "gpu.percent", "above": 80},
                      {"join": "or", "bind": "memory.virtual.percent", "above": 95}]}
    assert _shows(three, cpu__percent=10, gpu__percent=10, memory__virtual__percent=99)
    assert not _shows(three, cpu__percent=90, gpu__percent=10, memory__virtual__percent=50)


def test_a_further_test_with_no_reading_watches_the_layers_own():
    bar = {**BAR, "rules": [{"above": 20, "also": [{"below": 40}], "fill": "#ff0000"}]}
    c = Compositor(panel([bar]))
    assert pixel(c.frame(snap(cpu__percent=30)), 10, 10) == (255, 0, 0)
    assert pixel(c.frame(snap(cpu__percent=100)), 10, 10) != (255, 0, 0)


def test_every_reading_a_condition_names_is_one_the_built_app_reads():
    p = panel([_banner({"bind": "/a1/x", "compare": "above", "than": "/b1/y",
                        "also": [{"join": "or", "bind": "/c1/z", "compare": "equal",
                                  "than": "/d1/w"}]})])
    assert {"/a1/x", "/b1/y", "/c1/z", "/d1/w"} <= p.bound_paths()
    assert set(p.layers[0].show_when.paths()) == {"/a1/x", "/b1/y", "/c1/z", "/d1/w"}


def test_a_condition_can_hold_while_a_reading_says_anything_else():
    when = {"bind": "/a1/state", "not_equals": "up"}
    assert _shows(when, **{"/a1/state": Reading(value=0, text="Down")})
    assert not _shows(when, **{"/a1/state": Reading(value=1, text=" UP ")})
