"""Headlines from a news feed: RSS 2.0, RSS 1.0 or Atom.

Nearly every news site, blog, forum and status page still publishes a feed,
and a feed needs no account and no key. So one connector puts the headlines of
almost anything on the panel, as a ticker or as a list of five.

The feed is parsed with the standard library's XML parser, which is fine for
a feed but would expand entities if a document declared them. A feed has no
reason to declare a DOCTYPE or an entity, so a document that does is refused
before it reaches the parser, which rules out the billion-laughs family of
tricks without having to trust the parser's defences.
"""
from __future__ import annotations

import html
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

from .base import Probe, Sensor, open_url

TIMEOUT = 8.0
SHOWN = 5
JOIN = "  |  "
MAX_TITLE = 300

_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"\s+")
_REFUSED = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.I)


def _local(tag: object) -> str:
    """The tag without its namespace: {http://www.w3.org/2005/Atom}entry -> entry.

    Atom, RSS 1.0 and the Dublin Core dates all live in namespaces, and which
    prefix a feed picked for them is its own business.
    """
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(node: ET.Element, *names: str) -> ET.Element | None:
    for name in names:
        for kid in node:
            if _local(kid.tag) == name:
                return kid
    return None


def clean(text: str, limit: int | None = None) -> str:
    """A title as a panel should show it: no markup, no entities, one line.

    Titles arrive with HTML in them more often than not, sometimes escaped
    twice over, so tags are stripped and entities decoded until neither is left.
    """
    out = text or ""
    for _ in range(3):
        before = out
        out = html.unescape(_TAG.sub(" ", out))
        if out == before:
            break
    out = _TAG.sub(" ", out)
    return _SPACE.sub(" ", out).strip()[:limit or MAX_TITLE]


def _text(node: ET.Element | None, limit: int | None = None) -> str:
    # itertext, because an Atom title of type xhtml holds its words in child
    # elements rather than in the title's own text.
    return clean("".join(node.itertext()), limit) if node is not None else ""


# The opening of a story, which is long enough for a few lines on a panel.
MAX_SUMMARY = 320


def _author(item: ET.Element) -> str:
    """Who wrote it. Atom nests the name; RSS gives it outright or as dc:creator."""
    node = _child(item, "author", "creator")
    if node is None:
        return ""
    name = _child(node, "name")
    return _text(name if name is not None else node)


def parse_time(raw: str) -> float | None:
    """Unix time from an RSS date (RFC 822) or an Atom one (ISO 8601)."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        when = None
    if when is None:
        try:
            when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if when.tzinfo is None:
        # A date with no zone is read as this machine's local time, which is
        # what the feed's author most likely meant and the least surprising.
        return time.mktime(when.timetuple())
    return when.timestamp()


@dataclass
class RssConnector:
    """The newest headlines of one feed. `base` is the feed's address."""

    base: str = ""
    timeout: float = TIMEOUT

    def probe(self) -> Probe:
        url = (self.base or "").strip()
        if not url:
            return Probe(detail="Give the address of a news feed, for example "
                                "https://feeds.bbci.co.uk/news/rss.xml")
        if not url.lower().startswith(("http://", "https://")):
            url = f"https://{url}"

        # Some sites refuse Python's default agent outright, so say who is asking.
        req = urllib.request.Request(url, headers={
            "User-Agent": "TuringSmart",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
        })
        try:
            with open_url(req, timeout=self.timeout) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            return Probe(detail=f"The feed answered {e.code} at {url}. Check the address.")
        except Exception as e:
            return Probe(detail=f"Could not reach {url}: {e}")

        if _REFUSED.search(body):
            return Probe(detail="That feed declares a DOCTYPE or an entity, which no "
                                "ordinary feed needs, so it was not read.")
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return Probe(detail="That address did not answer with a feed: what came "
                                "back is not XML. Check it is the feed's address and "
                                "not the web page's; look for an RSS link on the page.")

        kind = _local(root.tag)
        if kind == "feed":                          # Atom
            title = _text(_child(root, "title"))
            items = [n for n in root if _local(n.tag) == "entry"]
        elif kind in ("rss", "RDF"):                # RSS 2.0, RSS 1.0
            channel = _child(root, "channel")
            title = _text(_child(channel, "title")) if channel is not None else ""
            # RSS 2.0 keeps its items inside the channel, RSS 1.0 beside it.
            items = [n for n in root.iter() if _local(n.tag) == "item"]
        else:
            return Probe(detail="That address answered with XML, but not an RSS or "
                                "Atom feed.")

        heads: list[tuple[str, float | None]] = []
        more: list[tuple[str, str, str]] = []
        for item in items:
            head = _text(_child(item, "title"))
            when = parse_time(_text(_child(item, "pubDate", "published", "updated", "date")))
            heads.append((head, when))
            if len(more) < SHOWN:
                more.append((_text(_child(item, "description", "summary", "content"), MAX_SUMMARY),
                             _author(item), _text(_child(item, "category"))))

        sensors = [Sensor(id="/rss/feed_title", name="Feed title", kind="Feed",
                          value=float(len(heads)), where="rss", text=title)]
        for n in range(1, SHOWN + 1):
            head, when = heads[n - 1] if len(heads) >= n else ("", None)
            sensors.append(Sensor(id=f"/rss/item{n}_title", name=f"Headline {n}",
                                  kind="Headline", value=float(when or 0),
                                  where="rss", text=head))
            sensors.append(Sensor(id=f"/rss/item{n}_time", name=f"Headline {n} time",
                                  kind="Time", value=float(when or 0), where="rss",
                                  text=time.strftime("%a %H:%M", time.localtime(when))
                                  if when else ""))
            summary, author, topic = more[n - 1] if len(more) >= n else ("", "", "")
            sensors.append(Sensor(id=f"/rss/item{n}_summary", name=f"Headline {n} summary",
                                  kind="Summary", value=float(when or 0), where="rss",
                                  text=summary))
            sensors.append(Sensor(id=f"/rss/item{n}_author", name=f"Headline {n} author",
                                  kind="Author", value=float(when or 0), where="rss",
                                  text=author))
            sensors.append(Sensor(id=f"/rss/item{n}_topic", name=f"Headline {n} topic",
                                  kind="Topic", value=float(when or 0), where="rss",
                                  text=topic))
            sensors.append(Sensor(id=f"/rss/item{n}_age_minutes",
                                  name=f"Headline {n} minutes old", kind="Age",
                                  value=round(max(0.0, time.time() - when) / 60.0) if when
                                  else 0.0, unit=" min", where="rss"))
        sensors.append(Sensor(id="/rss/headlines", name="Headlines", kind="Headline",
                              value=float(len(heads)), where="rss",
                              text=JOIN.join(h for h, _ in heads[:SHOWN] if h)))
        sensors.append(Sensor(id="/rss/count", name="Items in the feed", kind="Count",
                              value=float(len(heads)), where="rss"))
        name = title or url
        return Probe(ok=True, sensors=sensors,
                     detail=f"{name}: {len(heads)} items. No account needed.")
