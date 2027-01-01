"""Is my stuff up: a wall of green and red for the machines and sites that matter.

Each target is either a web address, which is asked for a page, or a host and
port, which is simply connected to. Nothing is pinged: ICMP needs a raw socket,
and a raw socket needs elevation, which this project does not ask for. A TCP
connect answers the question people actually mean by "is the NAS up" anyway,
because a machine that answers pings with its file service stopped is not up
in any sense that helps.

A target that is down is a reading, not a failure. A status wall whose red
squares vanished whenever something went down would be useless exactly when it
was needed, so a probe where everything is down still succeeds.
"""
from __future__ import annotations

import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass

from .base import Probe, Sensor, open_url

TIMEOUT = 3.0
MAX_TARGETS = 24
DEFAULT_PORT = 443
USER_AGENT = "TuringSmart status check"

# "NAS=192.168.1.10:445". The name may not hold a slash or a colon, so an "="
# inside a web address's query string is never mistaken for a name.
_NAMED = re.compile(r"^\s*([^=/:]+?)\s*=\s*(.+)$")


@dataclass(slots=True)
class Target:
    name: str            # the id part, lowercase: "nas"
    label: str           # what the person typed or the host: "NAS"
    url: str = ""        # set for a web address
    host: str = ""       # set for a host and port
    port: int = 0


@dataclass(slots=True)
class Result:
    up: bool
    ms: float
    code: int = 0        # the HTTP status, when there was one
    error: str = ""      # "timeout", "refused", ... when down without a code


def slug(text: str) -> str:
    """A name fit for a binding path: lowercase, with anything else as "_"."""
    out = re.sub(r"[^a-z0-9_]", "_", text.strip().lower()).strip("_")
    return out or "target"


def _host_port(text: str) -> tuple[str, int] | None:
    raw = text.strip()
    if raw.lower().startswith("tcp://"):
        raw = raw[6:]
    raw = raw.rstrip("/")
    if not raw:
        return None
    if raw.startswith("["):
        # An IPv6 address has to be bracketed to carry a port: [::1]:22.
        host, _, rest = raw[1:].partition("]")
        if not rest:
            return (host, DEFAULT_PORT) if host else None
        port = rest.lstrip(":")
    elif raw.count(":") == 1:
        host, _, port = raw.partition(":")
    else:
        # No colon, or a bare IPv6 address with several: either way no port.
        return raw, DEFAULT_PORT
    try:
        number = int(port)
    except ValueError:
        return None
    if not host or not 0 < number < 65536:
        return None
    return host, number


def parse_targets(base: str) -> list[Target]:
    """Read the list the person typed. Anything unreadable is left out."""
    targets: list[Target] = []
    taken: set[str] = set()
    for part in re.split(r"[,\n]", base or ""):
        part = part.strip()
        if not part or part.startswith("#"):
            continue
        label = ""
        m = _NAMED.match(part)
        if m and not part.lower().startswith(("http://", "https://")):
            label, part = m.group(1), m.group(2).strip()
        target: Target | None = None
        if part.lower().startswith(("http://", "https://")):
            host = urllib.parse.urlsplit(part).hostname or ""
            if host:
                target = Target(name="", label=label or host, url=part)
        else:
            hp = _host_port(part)
            if hp:
                target = Target(name="", label=label or hp[0], host=hp[0], port=hp[1])
        if target is None:
            continue
        # Two targets on one host would otherwise share every reading, and the
        # second would silently overwrite the first.
        name = slug(target.label)
        candidate, n = name, 2
        while candidate in taken:
            candidate, n = f"{name}_{n}", n + 1
        target.name = candidate
        taken.add(candidate)
        targets.append(target)
    return targets


def _error_kind(exc: BaseException) -> str:
    """What went wrong, in the fewest words that tell someone where to look."""
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, BaseException):
        exc = exc.reason
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    if isinstance(exc, socket.gaierror):
        return "no such host"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "bad certificate"
    if isinstance(exc, ssl.SSLError):
        return "tls error"
    if isinstance(exc, ConnectionResetError):
        return "reset"
    if "timed out" in str(exc).lower():
        return "timeout"
    return "unreachable"


def _check_http(url: str, timeout: float) -> Result:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    started = time.perf_counter()
    try:
        # The status line is the answer. The body is never read: a status
        # check has no business downloading somebody's home page every minute.
        with open_url(request, timeout=timeout) as r:
            code = int(getattr(r, "status", 0) or r.getcode() or 0)
    except urllib.error.HTTPError as e:
        ms = (time.perf_counter() - started) * 1000
        return Result(up=e.code < 400, ms=ms if e.code < 400 else 0.0, code=e.code)
    except Exception as e:
        return Result(up=False, ms=0.0, error=_error_kind(e))
    ms = (time.perf_counter() - started) * 1000
    return Result(up=code < 400, ms=ms if code < 400 else 0.0, code=code)


def _check_tcp(host: str, port: int, timeout: float) -> Result:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except Exception as e:
        return Result(up=False, ms=0.0, error=_error_kind(e))
    return Result(up=True, ms=(time.perf_counter() - started) * 1000)


def _check(target: Target, timeout: float) -> Result:
    if target.url:
        return _check_http(target.url, timeout)
    return _check_tcp(target.host, target.port, timeout)


def summary(down: list[str], total: int) -> str:
    """ "all 5 up", or "2 of 5 down: nas, printer"."""
    if not down:
        return "up" if total == 1 else f"all {total} up"
    if total == 1:
        return f"down: {down[0]}"
    return f"{len(down)} of {total} down: {', '.join(down)}"


@dataclass
class CheckConnector:
    """Up or down, and how quickly, for a list of addresses."""

    base: str = ""
    timeout: float = TIMEOUT

    def probe(self) -> Probe:
        try:
            return self._probe()
        except Exception as e:     # a status wall must never take the runtime down
            return Probe(detail=f"The status checks could not run: {e}")

    def _probe(self) -> Probe:
        targets = parse_targets(self.base)
        if not targets:
            return Probe(detail="Give one or more addresses, separated by commas, "
                                "for example: https://example.com, NAS=192.168.1.10:445, "
                                "router.local:80")
        dropped = max(0, len(targets) - MAX_TARGETS)
        targets = targets[:MAX_TARGETS]

        # All at once, so ten targets that are down cost one timeout, not ten.
        # Looking a name up is not covered by a socket's timeout, so the whole
        # batch is bounded as well, and anything still going is called a timeout.
        results: dict[str, Result] = {}
        pool = ThreadPoolExecutor(max_workers=len(targets),
                                  thread_name_prefix="status-check")
        try:
            futures = {pool.submit(_check, t, self.timeout): t for t in targets}
            wait(futures, timeout=self.timeout + 1.0)
            for future, target in futures.items():
                if future.done() and future.exception() is None:
                    results[target.name] = future.result()
                else:
                    results[target.name] = Result(up=False, ms=0.0, error="timeout")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        sensors: list[Sensor] = []
        down: list[str] = []
        for t in targets:
            r = results[t.name]
            where = t.url or f"{t.host}:{t.port}"
            if not r.up:
                down.append(t.name)
            sensors.append(Sensor(id=f"/check/{t.name}/up", name=f"{t.label} up",
                                  kind="Status", value=1.0 if r.up else 0.0,
                                  where=where, text="up" if r.up else "down"))
            sensors.append(Sensor(id=f"/check/{t.name}/ms", name=f"{t.label} response",
                                  kind="Latency", value=round(r.ms, 1), unit=" ms",
                                  where=where))
            if r.code:
                status = Sensor(id=f"/check/{t.name}/status", name=f"{t.label} status",
                                kind="Status", value=float(r.code), where=where)
            else:
                status = Sensor(id=f"/check/{t.name}/status", name=f"{t.label} status",
                                kind="Status", value=0.0, where=where,
                                text="open" if r.up else r.error)
            sensors.append(status)

        total = len(targets)
        up = total - len(down)
        sensors += [
            Sensor(id="/check/up_count", name="Targets up", kind="Count",
                   value=float(up), where="checks"),
            Sensor(id="/check/down_count", name="Targets down", kind="Count",
                   value=float(len(down)), where="checks"),
            Sensor(id="/check/total", name="Targets", kind="Count",
                   value=float(total), where="checks"),
            Sensor(id="/check/summary", name="Summary", kind="Status",
                   value=float(len(down)), where="checks", text=summary(down, total)),
        ]
        detail = f"{up} of {total} up."
        if dropped:
            detail += (f" Only the first {MAX_TARGETS} are checked; "
                       f"{dropped} more were left out.")
        return Probe(ok=True, sensors=sensors, detail=detail)
