"""Telegram, news feeds, GitHub and pictures fetched from an address.

Each is served by a stand-in, so the tests say what the code does with a given
answer rather than whether a service is up today. The feed and the GitHub
connector are also reached for real once each, marked so they can be skipped,
and they skip rather than fail when the service cannot be reached. Telegram
and the picture are not: a real bot needs a real token, and there is no
picture address that will stay put.
"""
from __future__ import annotations

import io
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from app.backend.sensors.connectors.github import GitHubConnector
from app.backend.sensors.connectors.picture import PictureConnector
from app.backend.sensors.connectors.rss import RssConnector
from app.backend.sensors.connectors.telegram import TelegramConnector

NETWORK = pytest.mark.skipif(
    os.environ.get("NO_NETWORK") == "1",
    reason="needs the internet; set NO_NETWORK=1 to skip")


class _Stand:
    """A tiny HTTP server. A route answers (status, body, headers) or is a
    function of the request path returning the same, so a test can change what
    the next request gets."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.seen: list[tuple[str, dict]] = []
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stand.seen.append((self.path, dict(self.headers)))
                for prefix, answer in stand.routes.items():
                    if self.path.startswith(prefix):
                        if callable(answer):
                            answer = answer(self.path)
                        status, body, headers = (tuple(answer) + ({},))[:3]
                        if not isinstance(body, bytes):
                            body = json.dumps(body).encode()
                        self.send_response(status)
                        for k, v in headers.items():
                            self.send_header(k, v)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                self.send_error(404)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stand():
    made = []

    def make(routes):
        s = _Stand(routes)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def _by_id(probe):
    return {s.id: s for s in probe.sensors}


# ------------------------------------------------------------------ telegram

TOKEN = "123456:not-a-real-token"


class _Bot:
    """Telegram's getUpdates, holding updates until a later offset confirms them."""

    def __init__(self):
        self.updates: list[dict] = []
        self.offsets: list[int | None] = []
        self.status = 200

    def add(self, update_id: int, chat: int, text: str, name: str = "Sam",
            channel: bool = False):
        body = {"message_id": update_id, "date": int(time.time()) - 60,
                "chat": {"id": chat, "type": "private"}, "text": text}
        if channel:
            body["chat"] = {"id": chat, "type": "channel", "title": name}
            self.updates.append({"update_id": update_id, "channel_post": body})
        else:
            body["from"] = {"id": chat, "first_name": name}
            self.updates.append({"update_id": update_id, "message": body})

    def __call__(self, path: str):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
        assert q["timeout"] == ["0"], "must never long-poll"
        assert json.loads(q["allowed_updates"][0]) == ["message", "channel_post"]
        offset = int(q["offset"][0]) if "offset" in q else None
        self.offsets.append(offset)
        if self.status != 200:
            return (self.status, {"ok": False, "description": "nope"})
        if offset is not None:
            self.updates = [u for u in self.updates if u["update_id"] >= offset]
        return (200, {"ok": True, "result": list(self.updates)})


@pytest.fixture
def bot(stand):
    b = _Bot()
    s = stand({f"/bot{TOKEN}/getUpdates": b})
    return b, s


def _tg(s, tmp_path: Path, base: str = "") -> TelegramConnector:
    return TelegramConnector(base=base, token=TOKEN, endpoint=s.url, state_dir=tmp_path)


def test_telegram_without_a_token_says_where_to_get_one(tmp_path):
    probe = TelegramConnector(state_dir=tmp_path).probe()
    assert not probe.ok
    assert "BotFather" in probe.detail


def test_telegram_messages_arrive_newest_first(bot, tmp_path):
    b, s = bot
    b.add(10, 111, "first")
    b.add(11, 111, "second")
    b.add(12, 111, "third", name="Alex")
    probe = _tg(s, tmp_path).probe()
    assert probe.ok, probe.detail
    r = _by_id(probe)
    assert r["/telegram/last_text"].text == "third"
    assert r["/telegram/last_from"].text == "Alex"
    assert r["/telegram/message2_text"].text == "second"
    assert r["/telegram/message3_text"].text == "first"
    assert r["/telegram/message5_text"].text == ""
    assert r["/telegram/count"].value == 3
    assert len(r["/telegram/last_time"].text) == 5
    assert 0.5 < r["/telegram/last_age_minutes"].value < 5


def test_telegram_accepting_anyone_says_so_and_shows_the_chat_ids(bot, tmp_path):
    b, s = bot
    b.add(1, 4242, "hello")
    probe = _tg(s, tmp_path).probe()
    assert "anyone" in probe.detail
    assert "4242" in probe.detail


def test_telegram_drops_chats_not_on_the_list(bot, tmp_path):
    b, s = bot
    b.add(1, 111, "mine")
    b.add(2, 999, "a stranger")
    b.add(3, 222, "channel post", name="News", channel=True)
    probe = _tg(s, tmp_path, base="111, 222").probe()
    texts = {x.text for x in probe.sensors}
    assert "mine" in texts and "channel post" in texts
    assert "a stranger" not in texts
    assert _by_id(probe)["/telegram/last_from"].text == "News"


def test_telegram_offsets_advance(bot, tmp_path):
    b, s = bot
    b.add(50, 111, "one")
    b.add(51, 111, "two")
    c = _tg(s, tmp_path)
    c.probe()
    c.probe()
    assert b.offsets[0] is None
    assert b.offsets[1] == 52


def test_telegram_dropped_messages_still_advance_the_offset(bot, tmp_path):
    """Or Telegram offers the stranger's message again on every poll."""
    b, s = bot
    b.add(70, 999, "a stranger")
    c = _tg(s, tmp_path, base="111")
    c.probe()
    c.probe()
    assert b.offsets[1] == 71


def test_telegram_commands_are_parsed(bot, tmp_path):
    b, s = bot
    b.add(1, 111, "/page 2")
    b.add(2, 111, "/note@MyPanelBot buy milk")
    b.add(3, 111, "/page 3")
    b.add(4, 111, "an ordinary message")
    r = _by_id(_tg(s, tmp_path).probe())
    assert r["/telegram/cmd/page"].value == 3
    assert r["/telegram/cmd/page"].text == "3"
    assert r["/telegram/cmd/note"].text == "buy milk"
    assert r["/telegram/cmd/note"].value == 0
    # A command is an order, not a note to show.
    assert r["/telegram/last_text"].text == "an ordinary message"


def test_telegram_commands_survive_in_the_file(bot, tmp_path):
    b, s = bot
    b.add(1, 111, "/note buy milk")
    _tg(s, tmp_path).probe()
    r = _by_id(_tg(s, tmp_path).probe())
    assert r["/telegram/cmd/note"].text == "buy milk"


def test_telegram_a_second_reader_sees_what_the_first_consumed(bot, tmp_path):
    """The editor and an exported app read one bot; whichever asks first gets
    the message, and both must still show it."""
    b, s = bot
    b.add(5, 111, "from the phone")
    _tg(s, tmp_path).probe()
    b.updates.clear()                   # consumed: Telegram will not resend it
    other = _tg(s, tmp_path).probe()
    assert _by_id(other)["/telegram/last_text"].text == "from the phone"
    files = list(tmp_path.glob("telegram-*.json"))
    assert len(files) == 1
    assert TOKEN not in files[0].read_text(encoding="utf-8")
    assert TOKEN.split(":")[1] not in files[0].name


def test_telegram_keeps_only_the_last_ten(bot, tmp_path):
    b, s = bot
    for n in range(1, 16):
        b.add(n, 111, f"message {n}")
    r = _by_id(_tg(s, tmp_path).probe())
    assert r["/telegram/count"].value == 10
    assert r["/telegram/last_text"].text == "message 15"


def test_telegram_another_reader_is_not_a_failure(bot, tmp_path):
    b, s = bot
    b.add(1, 111, "kept")
    _tg(s, tmp_path).probe()
    b.status = 409
    probe = _tg(s, tmp_path).probe()
    assert probe.ok
    assert "another copy" in probe.detail.lower()
    assert _by_id(probe)["/telegram/last_text"].text == "kept"


@pytest.mark.parametrize("code", [401, 404])
def test_telegram_a_wrong_token_says_so(bot, tmp_path, code):
    b, s = bot
    b.status = code
    probe = _tg(s, tmp_path).probe()
    assert not probe.ok
    assert "token" in probe.detail
    assert TOKEN not in probe.detail


def test_telegram_unreachable_does_not_show_the_token(tmp_path):
    c = TelegramConnector(token=TOKEN, endpoint="http://127.0.0.1:9", state_dir=tmp_path,
                          timeout=1.0)
    probe = c.probe()
    assert not probe.ok
    assert TOKEN not in probe.detail


# ---------------------------------------------------------------------- rss

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel>
  <title>Example News</title>
  <item><title>First &lt;b&gt;bold&lt;/b&gt; &amp;amp; story</title>
        <pubDate>Mon, 05 Jan 2026 14:05:00 +0000</pubDate></item>
  <item><title><![CDATA[Second <i>story</i>
        over   two lines]]></title>
        <pubDate>Sun, 04 Jan 2026 09:00:00 GMT</pubDate></item>
  <item><title>Third</title></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title type="text">Atom Blog</title>
  <entry><title type="html">Hello &lt;em&gt;world&lt;/em&gt;</title>
         <updated>2026-01-05T14:05:00Z</updated></entry>
  <entry><title>Older</title><published>2026-01-01T00:00:00+02:00</published></entry>
</feed>"""


def _feed(body: bytes):
    return (200, body, {"Content-Type": "application/xml"})


def test_rss_reads_titles_and_times(stand):
    s = stand({"/feed": _feed(RSS)})
    probe = RssConnector(base=f"{s.url}/feed").probe()
    assert probe.ok, probe.detail
    r = _by_id(probe)
    assert r["/rss/feed_title"].text == "Example News"
    assert r["/rss/item1_title"].text == "First bold & story"
    assert r["/rss/item2_title"].text == "Second story over two lines"
    assert r["/rss/item1_time"].value == 1767621900
    assert r["/rss/item1_time"].text == time.strftime("%a %H:%M", time.localtime(1767621900))
    assert r["/rss/item3_time"].text == ""
    assert r["/rss/item5_title"].text == ""
    assert r["/rss/count"].value == 3
    assert r["/rss/headlines"].text == "First bold & story  |  Second story over two lines  |  Third"


def test_atom_is_read_too(stand):
    s = stand({"/atom": _feed(ATOM)})
    r = _by_id(RssConnector(base=f"{s.url}/atom").probe())
    assert r["/rss/feed_title"].text == "Atom Blog"
    assert r["/rss/item1_title"].text == "Hello world"
    assert r["/rss/item1_time"].value == 1767621900
    assert r["/rss/item2_time"].value == 1767218400
    assert r["/rss/count"].value == 2


def test_rss_one_point_oh_items_sit_beside_the_channel(stand):
    rdf = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel><title>RDF feed</title></channel>
  <item><title>Only item</title><dc:date>2026-01-05T14:05:00Z</dc:date></item>
</rdf:RDF>"""
    s = stand({"/rdf": _feed(rdf)})
    r = _by_id(RssConnector(base=f"{s.url}/rdf").probe())
    assert r["/rss/feed_title"].text == "RDF feed"
    assert r["/rss/item1_title"].text == "Only item"
    assert r["/rss/item1_time"].value == 1767621900


def test_a_feed_declaring_entities_is_refused(stand):
    evil = (b'<?xml version="1.0"?><!DOCTYPE lol [<!ENTITY a "aaaa">]>'
            b'<rss><channel><title>&a;</title></channel></rss>')
    s = stand({"/evil": _feed(evil)})
    probe = RssConnector(base=f"{s.url}/evil").probe()
    assert not probe.ok
    assert "DOCTYPE" in probe.detail


def test_a_web_page_is_not_a_feed(stand):
    s = stand({"/page": (200, b"<html><body><p>Hello<br></body></html>",
                         {"Content-Type": "text/html"})})
    probe = RssConnector(base=f"{s.url}/page").probe()
    assert not probe.ok
    assert "not XML" in probe.detail


def test_xml_that_is_not_a_feed_says_so(stand):
    s = stand({"/x": _feed(b"<config><a>1</a></config>")})
    probe = RssConnector(base=f"{s.url}/x").probe()
    assert not probe.ok
    assert "not an RSS or Atom feed" in probe.detail


@NETWORK
def test_a_real_feed_is_read():
    probe = RssConnector(base="https://github.blog/feed/").probe()
    if not probe.ok:
        pytest.skip(f"feed unreachable: {probe.detail}")
    assert _by_id(probe)["/rss/item1_title"].text


# ------------------------------------------------------------------- github

REPO = {"full_name": "octo/widgets", "stargazers_count": 120, "forks_count": 7,
        "subscribers_count": 9, "watchers_count": 120, "open_issues_count": 15,
        "default_branch": "trunk"}


def _runs(status: str, conclusion: str | None):
    return {"total_count": 1, "workflow_runs": [{
        "name": "Tests", "status": status, "conclusion": conclusion,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))}]}


def _gh_routes(runs=None, prs=(200, {"total_count": 4})):
    return {"/repos/octo/widgets/actions/runs": runs or (200, _runs("completed", "success")),
            "/repos/octo/widgets": (200, REPO),
            "/search/issues": prs}


def test_github_reads_a_repository(stand):
    s = stand(_gh_routes())
    probe = GitHubConnector(base="octo/widgets", endpoint=s.url).probe()
    assert probe.ok, probe.detail
    r = _by_id(probe)
    assert r["/github/repo"].text == "octo/widgets"
    assert r["/github/stars"].value == 120
    assert r["/github/forks"].value == 7
    assert r["/github/watchers"].value == 9
    assert r["/github/open_prs"].value == 4
    assert r["/github/open_issues"].value == 11
    assert r["/github/ci"].text == "passing" and r["/github/ci"].value == 1
    assert r["/github/ci_name"].text == "Tests"
    assert 9 < r["/github/ci_age_minutes"].value < 11


def test_github_asks_the_right_questions_without_a_token(stand):
    s = stand(_gh_routes())
    GitHubConnector(base="https://github.com/octo/widgets/tree/trunk/src",
                    endpoint=s.url).probe()
    paths = [p for p, _ in s.seen]
    runs = next(p for p in paths if "/actions/runs" in p)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(runs).query)
    assert q == {"per_page": ["1"], "branch": ["trunk"]}
    search = next(p for p in paths if p.startswith("/search/issues"))
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(search).query)
    assert q["q"] == ["repo:octo/widgets is:pr is:open"]
    for _, headers in s.seen:
        assert "Authorization" not in headers
        assert headers["User-Agent"] == "TuringSmart"
        assert headers["Accept"] == "application/vnd.github+json"


def test_github_sends_a_token_when_given(stand):
    s = stand(_gh_routes())
    GitHubConnector(base="octo/widgets", token="placeholder", endpoint=s.url).probe()
    assert all(h.get("Authorization") == "Bearer placeholder" for _, h in s.seen)


@pytest.mark.parametrize("status, conclusion, text, value", [
    ("completed", "failure", "failing", 0.0),
    ("in_progress", None, "running", 0.5),
    ("queued", None, "running", 0.5),
    ("completed", "skipped", "passing", 1.0),
])
def test_github_ci_states(stand, status, conclusion, text, value):
    s = stand(_gh_routes(runs=(200, _runs(status, conclusion))))
    r = _by_id(GitHubConnector(base="octo/widgets", endpoint=s.url).probe())
    assert (r["/github/ci"].text, r["/github/ci"].value) == (text, value)


def test_github_with_no_runs_is_none(stand):
    s = stand(_gh_routes(runs=(200, {"total_count": 0, "workflow_runs": []})))
    r = _by_id(GitHubConnector(base="octo/widgets", endpoint=s.url).probe())
    assert r["/github/ci"].text == "none"


def test_github_a_failing_side_request_keeps_the_rest(stand):
    s = stand(_gh_routes(runs=(403, {"message": "Forbidden"}),
                         prs=(500, {"message": "oops"})))
    probe = GitHubConnector(base="octo/widgets", endpoint=s.url).probe()
    assert probe.ok
    r = _by_id(probe)
    assert r["/github/stars"].value == 120
    assert "/github/ci" not in r
    # Without the pull request count the issue count would include them.
    assert "/github/open_issues" not in r
    assert "CI" in probe.detail


def test_github_no_such_repository(stand):
    s = stand({"/repos/": (404, {"message": "Not Found"})})
    probe = GitHubConnector(base="octo/missing", endpoint=s.url).probe()
    assert not probe.ok
    assert "private" in probe.detail and "token" in probe.detail


def test_github_rate_limit(stand):
    s = stand({"/repos/": (403, {"message": "API rate limit exceeded"},
                           {"X-RateLimit-Remaining": "0"})})
    probe = GitHubConnector(base="octo/widgets", endpoint=s.url).probe()
    assert not probe.ok
    assert "60" in probe.detail
    assert "token" in probe.detail and "cache" in probe.detail


@pytest.mark.parametrize("base", ["", "octo", "not a repo/x y"])
def test_github_needs_an_owner_and_a_repo(base):
    probe = GitHubConnector(base=base).probe()
    assert not probe.ok
    assert "owner/repo" in probe.detail


@NETWORK
def test_a_real_repository_is_read():
    probe = GitHubConnector(base="python/cpython").probe()
    if not probe.ok:
        pytest.skip(f"GitHub unreachable: {probe.detail}")
    assert _by_id(probe)["/github/stars"].value > 1000


# ------------------------------------------------------------------ picture

def _image(fmt: str, colour=(200, 30, 30), size=(40, 30)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, format=fmt)
    return buf.getvalue()


class _Camera:
    def __init__(self, body: bytes):
        self.body = body
        self.status = 200

    def __call__(self, path: str):
        return (self.status, self.body, {"Content-Type": "image/png"})


def test_picture_from_a_png(stand, tmp_path):
    s = stand({"/snap": _Camera(_image("PNG"))})
    probe = PictureConnector(base=f"{s.url}/snap", cache_dir=tmp_path).probe()
    assert probe.ok, probe.detail
    r = _by_id(probe)
    path = Path(r["/picture/image"].text)
    assert path.is_absolute() and path.exists() and path.parent == tmp_path
    assert path.name.startswith("picture-") and path.suffix == ".png"
    assert r["/picture/image"].value == path.stat().st_mtime
    assert (r["/picture/width"].value, r["/picture/height"].value) == (40, 30)
    assert r["/picture/age_minutes"].value < 1


def test_picture_from_a_jpeg_is_kept_as_png(stand, tmp_path):
    from PIL import Image

    s = stand({"/snap.jpg": _Camera(_image("JPEG", size=(64, 48)))})
    r = _by_id(PictureConnector(base=f"{s.url}/snap.jpg", cache_dir=tmp_path).probe())
    with Image.open(r["/picture/image"].text) as im:
        assert im.format == "PNG" and im.size == (64, 48)


def test_not_a_picture_is_refused(stand, tmp_path):
    s = stand({"/snap": _Camera(b"<html>login page</html>")})
    probe = PictureConnector(base=f"{s.url}/snap", cache_dir=tmp_path).probe()
    assert not probe.ok
    assert "not a picture" in probe.detail
    assert not list(tmp_path.glob("*.png"))


def test_an_enormous_picture_is_refused(stand, tmp_path):
    s = stand({"/snap": _Camera(_image("PNG", size=(5000, 10)))})
    probe = PictureConnector(base=f"{s.url}/snap", cache_dir=tmp_path).probe()
    assert not probe.ok
    assert "4096" in probe.detail


def test_an_unchanged_picture_is_not_rewritten(stand, tmp_path):
    cam = _Camera(_image("PNG"))
    s = stand({"/snap": cam})
    c = PictureConnector(base=f"{s.url}/snap", cache_dir=tmp_path)
    first = _by_id(c.probe())
    path = Path(first["/picture/image"].text)
    before = path.stat().st_mtime_ns
    time.sleep(0.05)
    second = _by_id(c.probe())
    assert path.stat().st_mtime_ns == before
    assert second["/picture/image"].value == first["/picture/image"].value
    # A fresh instance, as after a restart, recognises the file it left.
    _by_id(PictureConnector(base=f"{s.url}/snap", cache_dir=tmp_path).probe())
    assert path.stat().st_mtime_ns == before
    cam.body = _image("PNG", colour=(0, 0, 255))
    time.sleep(0.05)
    c.probe()
    assert path.stat().st_mtime_ns != before


def test_a_failure_after_success_keeps_the_last_picture(stand, tmp_path):
    cam = _Camera(_image("PNG"))
    s = stand({"/snap": cam})
    c = PictureConnector(base=f"{s.url}/snap", cache_dir=tmp_path)
    first = _by_id(c.probe())
    cam.status = 503
    probe = c.probe()
    assert probe.ok
    assert "last picture" in probe.detail
    r = _by_id(probe)
    assert r["/picture/image"].text == first["/picture/image"].text
    assert r["/picture/width"].value == 40


def test_picture_needs_an_http_address(tmp_path):
    assert not PictureConnector(base="", cache_dir=tmp_path).probe().ok
    probe = PictureConnector(base="file:///C:/Windows/win.ini", cache_dir=tmp_path).probe()
    assert not probe.ok
