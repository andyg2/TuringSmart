"""One GitHub repository at a glance: stars, open issues and pull requests, CI.

Works without a token for a public repository, which is what most people will
point it at. What the token changes is the allowance: GitHub gives an address
without one 60 requests an hour, and this asks three times per look, so at the
default cache of five minutes one repository uses 36 of them. A token raises
the allowance to 5000 and is also what a private repository needs.

The repository itself is the one request that has to work. The workflow runs
and the pull request count are asked for separately, and either failing - the
Actions tab switched off, a token without the scope - only costs its own
readings, never the stars and issues that did come back.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime

from .base import Probe, Sensor, open_url

ENDPOINT = "https://api.github.com"
TIMEOUT = 6.0

_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
RUNNING = {"queued", "in_progress", "waiting", "requested", "pending"}
# A run that was skipped or came out neutral did not fail anything, so it
# reads as passing rather than painting the panel red.
PASSED = {"success", "neutral", "skipped"}


class _Refused(Exception):
    """A request GitHub turned down, already put into words for the page."""


def _age_minutes(stamp: str) -> float | None:
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return max(0.0, (time.time() - when.timestamp()) / 60.0)


def _ago(minutes: float) -> str:
    """Minutes as a person would say them: 5 min ago, 3 h ago, 12 d ago."""
    if minutes < 1:
        return "just now"
    if minutes < 90:
        return f"{round(minutes)} min ago"
    if minutes < 36 * 60:
        return f"{round(minutes / 60)} h ago"
    return f"{round(minutes / 1440)} d ago"


@dataclass
class GitHubConnector:
    """`base` is "owner/repo", or the repository's address on github.com."""

    base: str = ""
    token: str = ""
    endpoint: str = ENDPOINT
    timeout: float = TIMEOUT

    def _repo(self) -> tuple[str, str] | None:
        raw = (self.base or "").strip()
        # People paste whatever is in the address bar, which may be a page
        # deep inside the repository, so only the first two parts count.
        raw = re.sub(r"^(https?://)?(www\.)?github\.com/", "", raw, flags=re.I)
        parts = [p for p in raw.split("/") if p]
        if len(parts) < 2:
            return None
        owner, repo = parts[0], parts[1]
        if repo.lower().endswith(".git"):
            repo = repo[:-4]
        if not (_NAME.match(owner) and _NAME.match(repo)):
            return None
        return owner, repo

    def _get(self, path: str) -> dict:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "TuringSmart"}
        if self.token.strip():
            headers["Authorization"] = f"Bearer {self.token.strip()}"
        req = urllib.request.Request(f"{self.endpoint.rstrip('/')}{path}", headers=headers)
        try:
            with open_url(req, timeout=self.timeout) as r:
                doc = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise _Refused(self._explain(e)) from None
        if not isinstance(doc, dict):
            raise _Refused("GitHub answered with something other than a JSON object.")
        return doc

    def _explain(self, e: urllib.error.HTTPError) -> str:
        headers = e.headers or {}
        if e.code in (403, 429) and str(headers.get("X-RateLimit-Remaining", "")) == "0":
            if self.token.strip():
                return ("GitHub's hourly request limit for this token was reached. "
                        "Give this source a longer cache seconds setting.")
            return ("GitHub's hourly limit of 60 requests without a token was reached. "
                    "Add a token, or give this source a longer cache seconds setting.")
        if e.code == 404:
            return ("No such repository, or it is private and needs a token. Check "
                    "the owner/repo spelling.")
        if e.code == 401:
            return "GitHub refused the token. It may have expired or been revoked."
        if e.code in (301, 302, 307, 308):
            # A renamed repository redirects, and with a token the redirect is
            # deliberately not followed, so the new name has to be given.
            where = headers.get("Location", "")
            return f"That repository has moved. Give its new name. {where}".strip()
        if e.code == 403:
            return "GitHub refused the request (403). A token may lack the access it needs."
        return f"GitHub answered {e.code}."

    def probe(self) -> Probe:
        repo = self._repo()
        if repo is None:
            return Probe(detail="Give a repository as owner/repo, for example "
                                "python/cpython, or paste its github.com address.")
        owner, name = repo
        quoted = f"{urllib.parse.quote(owner)}/{urllib.parse.quote(name)}"

        try:
            info = self._get(f"/repos/{quoted}")
        except _Refused as e:
            return Probe(detail=str(e), permission="refused the token" in str(e))
        except Exception as e:
            return Probe(detail=f"Could not reach GitHub: {e}")

        full = str(info.get("full_name") or f"{owner}/{name}")
        sensors = [
            Sensor(id="/github/repo", name="Repository", kind="Repository",
                   value=0.0, where=full, text=full),
            Sensor(id="/github/stars", name="Stars", kind="Count",
                   value=float(info.get("stargazers_count") or 0), where=full),
            Sensor(id="/github/forks", name="Forks", kind="Count",
                   value=float(info.get("forks_count") or 0), where=full),
            # "watchers_count" is the star count under an old name; the people
            # actually watching are subscribers_count.
            Sensor(id="/github/watchers", name="Watchers", kind="Count",
                   value=float(info.get("subscribers_count")
                               or info.get("watchers_count") or 0), where=full),
        ]
        missing: list[str] = []
        sensors.extend(self._about(info, full))

        try:
            sensors.extend(self._release(self._get(f"/repos/{quoted}/releases/latest"), full))
        except _Refused:
            # A repository that has never published a release answers 404,
            # which is not a fault: it simply has no release readings.
            pass
        except Exception as e:
            missing.append(f"the latest release ({e})")

        branch = str(info.get("default_branch") or "")
        query = {"per_page": "1"}
        if branch:
            query["branch"] = branch
        try:
            runs = self._get(f"/repos/{quoted}/actions/runs?" + urllib.parse.urlencode(query))
            sensors.extend(self._ci(runs, full))
        except Exception as e:
            missing.append(f"the CI status ({e})")

        # open_issues_count counts pull requests too, which is GitHub's quirk,
        # so the issue count is only right once the pull requests are known.
        try:
            q = urllib.parse.urlencode({"q": f"repo:{owner}/{name} is:pr is:open",
                                        "per_page": "1"})
            prs = int(self._get(f"/search/issues?{q}").get("total_count") or 0)
            issues = max(0, int(info.get("open_issues_count") or 0) - prs)
            sensors.append(Sensor(id="/github/open_prs", name="Open pull requests",
                                  kind="Count", value=float(prs), where=full))
            sensors.append(Sensor(id="/github/open_issues", name="Open issues",
                                  kind="Count", value=float(issues), where=full))
        except Exception as e:
            missing.append(f"the pull request and issue counts ({e})")

        detail = f"{full}: {len(sensors)} readings."
        if missing:
            detail += " Could not read " + "; ".join(missing)
        elif not self.token.strip():
            detail += " No token, so GitHub allows 60 requests an hour."
        return Probe(ok=True, sensors=sensors, detail=detail.strip())

    @staticmethod
    def _about(info: dict, full: str) -> list[Sensor]:
        """What the repository says about itself, from the answer already in hand."""
        out: list[Sensor] = []

        def word(key, name, kind, text):
            if text:
                out.append(Sensor(id=f"/github/{key}", name=name, kind=kind,
                                  value=0.0, where=full, text=str(text)))

        word("description", "Description", "Description", info.get("description"))
        word("language", "Main language", "Language", info.get("language"))
        word("branch", "Default branch", "Branch", info.get("default_branch"))
        licence = info.get("license")
        word("licence", "Licence", "Licence",
             licence.get("spdx_id") if isinstance(licence, dict)
             and licence.get("spdx_id") != "NOASSERTION" else None)
        word("owner", "Owner", "Owner", (info.get("owner") or {}).get("login")
             if isinstance(info.get("owner"), dict) else None)
        age = _age_minutes(str(info.get("pushed_at") or ""))
        if age is not None:
            out.append(Sensor(id="/github/pushed_age_hours", name="Hours since the last push",
                              kind="Age", value=round(age / 60.0, 1), unit=" h", where=full))
            out.append(Sensor(id="/github/pushed", name="Last push", kind="Age",
                              value=round(age, 1), where=full, text=_ago(age)))
        size = info.get("size")
        if isinstance(size, (int, float)) and not isinstance(size, bool):
            out.append(Sensor(id="/github/size_mb", name="Size", kind="Size",
                              value=round(size / 1024.0, 1), unit=" MB", where=full))
        if info.get("archived"):
            word("state", "State", "Status", "archived")
        else:
            word("state", "State", "Status", "private" if info.get("private") else "public")
        return out

    @staticmethod
    def _release(doc: dict, full: str) -> list[Sensor]:
        tag = str(doc.get("tag_name") or "")
        if not tag:
            return []
        out = [Sensor(id="/github/release", name="Latest release", kind="Release",
                      value=0.0, where=full, text=tag)]
        title = str(doc.get("name") or "")
        if title:
            out.append(Sensor(id="/github/release_name", name="Latest release title",
                              kind="Release", value=0.0, where=full, text=title))
        age = _age_minutes(str(doc.get("published_at") or ""))
        if age is not None:
            out.append(Sensor(id="/github/release_age_days", name="Days since the latest release",
                              kind="Age", value=round(age / 1440.0, 1), unit=" d", where=full))
            out.append(Sensor(id="/github/release_when", name="Latest release, how long ago",
                              kind="Age", value=round(age, 1), where=full, text=_ago(age)))
        assets = doc.get("assets")
        if isinstance(assets, list):
            got = sum(int(a.get("download_count") or 0) for a in assets if isinstance(a, dict))
            out.append(Sensor(id="/github/release_downloads", name="Downloads of the latest release",
                              kind="Count", value=float(got), where=full))
        return out

    @staticmethod
    def _ci(runs: dict, full: str) -> list[Sensor]:
        latest = (runs.get("workflow_runs") or [None])[0]
        if not isinstance(latest, dict):
            # No runs at all. Not 0, which is what failing reads as: a
            # repository with no CI has not failed anything.
            return [Sensor(id="/github/ci", name="CI", kind="Status", value=-1.0,
                           where=full, text="none")]
        status = str(latest.get("status") or "")
        conclusion = str(latest.get("conclusion") or "")
        if status in RUNNING or (status != "completed" and not conclusion):
            text, value = "running", 0.5
        elif conclusion in PASSED:
            text, value = "passing", 1.0
        else:
            text, value = "failing", 0.0
        out = [Sensor(id="/github/ci", name="CI", kind="Status", value=value,
                      where=full, text=text),
               Sensor(id="/github/ci_branch", name="CI branch", kind="Status", value=value,
                      where=full, text=str(latest.get("head_branch") or "")),
               Sensor(id="/github/ci_commit", name="CI commit", kind="Status", value=value,
                      where=full, text=str((latest.get("head_commit") or {}).get("message")
                                           or "").splitlines()[0][:120]
                      if (latest.get("head_commit") or {}).get("message") else ""),
               Sensor(id="/github/ci_by", name="CI started by", kind="Status", value=value,
                      where=full, text=str((latest.get("actor") or {}).get("login") or "")),
               Sensor(id="/github/ci_name", name="CI workflow", kind="Status",
                      value=value, where=full, text=str(latest.get("name") or ""))]
        age = _age_minutes(str(latest.get("updated_at") or latest.get("created_at") or ""))
        if age is not None:
            out.append(Sensor(id="/github/ci_age_minutes", name="Minutes since the last run",
                              kind="Age", value=round(age, 1), unit=" min", where=full))
        return out
