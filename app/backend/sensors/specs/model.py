"""What a spec file may say. The JSON Schema in docs/ is generated from this.

A spec is data: settings, requests, readings, samples, and names of
mechanisms. Every field is checked here, and an unknown one is refused rather
than ignored, so a typo in a spec is reported instead of silently doing
nothing.
"""
from __future__ import annotations

import re
from typing import Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FORMAT = "turingsmart-source/1"
_ID = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Setting(_Strict):
    """One box in the settings form."""

    key: str
    label: str
    hint: str = ""
    placeholder: str = ""
    default: str = ""
    required: bool = False
    # Locked to the Windows account when saved, never shown back in full, and
    # only ever sent to the host the person typed in.
    secret: bool = False
    type: Literal["text", "number", "select"] = "text"
    options: list[str] = Field(default_factory=list)

    @field_validator("key")
    @classmethod
    def _key(cls, v: str) -> str:
        if not _KEY.match(v):
            raise ValueError("a setting key is lowercase letters, digits and _, "
                             "starting with a letter")
        return v


class Send(_Strict):
    """Where a credential goes on each request."""

    header: str | None = None
    query: str | None = None
    cookie: str | None = None
    # Written before the value, such as "Bearer " or "Token ".
    prefix: str = ""


class Sign(_Strict):
    """A value worked out from the request itself, sent with it."""

    header: str | None = None
    query: str | None = None
    value: str


class Request(_Strict):
    method: Literal["GET", "POST", "PUT", "PATCH"] = "GET"
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    query: dict[str, str] = Field(default_factory=dict)
    json_body: Any = Field(default=None, alias="json")
    form: dict[str, str] | None = None
    body: str | None = None
    content_type: str | None = None
    # How to read the answer. auto goes by its content type.
    parse: Literal["auto", "json", "xml", "text"] = "auto"
    sign: list[Sign] = Field(default_factory=list)
    # Other requests whose answers this one's template refers to.
    after: list[str] = Field(default_factory=list)
    # False accepts the certificate a device made for itself. Allowed only
    # for an address the person types in.
    verify: bool = True
    # True when this request can only be made some of the time: it refers to
    # part of an earlier answer that is not always there, such as the film a
    # media server is playing. When it cannot be made or is refused, its
    # readings are simply absent and the rest of the source carries on.
    optional: bool = False

    @field_validator("sign", mode="before")
    @classmethod
    def _one_or_many(cls, v):
        return [v] if isinstance(v, dict) else v


class Auth(_Strict):
    """One way of signing in. Which fields matter depends on the type."""

    type: str = "none"
    id: str = ""
    label: str = ""
    # Which settings this method uses; the form shows only those for it.
    settings: list[str] | None = None
    send: Send | None = None
    # key, bearer: the value sent. basic, digest: who signs in.
    value: str | None = None
    username: str | None = None
    password: str | None = None
    # login: the request that signs in, and where its answer keeps the token.
    request: Request | None = None
    # Asked first, for a value the login request then uses as {challenge...}:
    # a one-off number the password is hashed with, so it never travels.
    challenge: Request | None = None
    token: str | None = None
    # Values worked out in order before the login request, each a template
    # that may use the ones before it: {hashed: "{challenge.x}-{password}|md5"}.
    compute: dict[str, str] = Field(default_factory=dict)
    # Token values that mean signing in failed, such as a SID of zeros.
    refuse: list[str] = Field(default_factory=list)
    cookie: str | None = None
    expires: int = Field(default=3000, ge=30, le=31 * 86400)
    # oauth2 (refresh, password or client credentials; no browser needed).
    grant: Literal["refresh_token", "password", "client_credentials"] | None = None
    token_url: str | None = None
    fields: dict[str, str] = Field(default_factory=dict)
    # A named type's own parameters, fixed by the spec.
    params: dict[str, Any] = Field(default_factory=dict)
    # Per method, where local and cloud routes differ.
    requests: dict[str, Request] | None = None
    readings: list["Reading"] | None = None


class AuthChoice(_Strict):
    choose: Literal["ask", "try"] = "ask"
    methods: list[Auth]

    @model_validator(mode="after")
    def _ids(self):
        if not self.methods:
            raise ValueError("a choice needs at least one method")
        seen = set()
        for i, m in enumerate(self.methods):
            if not m.id:
                raise ValueError(f"method {i + 1} needs an id")
            if m.id in seen:
                raise ValueError(f"two methods are called {m.id}")
            seen.add(m.id)
            if not m.label:
                raise ValueError(f"method {m.id} needs a label, shown in the form")
        return self


class Poll(_Strict):
    every: int = Field(default=30, ge=1, le=86400)
    # The vendor's floor: a person may not ask more often than this.
    at_least: int = Field(default=1, ge=1, le=86400)


# The date and time letters that mean the same on every system.
_SHOW = "aAbBdHIjmMpSyY%"
_CALC_CALLS = ("min", "max", "abs", "km")


def calc_names(expr: str) -> set[str]:
    """The readings a calc names, after checking it is only arithmetic."""
    import ast
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as e:
        raise ValueError(f"calc is not a sum that can be read: {e.msg}") from e
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in _CALC_CALLS and node.id != "now":
                names.add(node.id)
        elif isinstance(node, ast.Call):
            if not (isinstance(node.func, ast.Name) and node.func.id in _CALC_CALLS) \
                    or node.keywords:
                raise ValueError("calc may only call min, max, abs and km")
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError("calc may only hold numbers and reading ids")
        elif not isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Load,
                                   ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd)):
            raise ValueError("calc may only use + - * / and brackets")
    return names


class Reading(_Strict):
    """One reading, or one per item of a list with `each`."""

    id: str
    name: str = ""
    from_: str | None = Field(default=None, alias="from")
    path: str = ""
    # One reading per item of the list (or object) at this path. `id`, `name`
    # and `path` may then use {key}, {index} and {item.field}.
    each: str | None = None
    kind: Literal["number", "word", "picture"] = "number"
    category: str = ""
    unit: str = ""
    scale: float = 1.0
    offset: float = 0.0
    round: int | None = Field(default=None, ge=0, le=8)
    # A code to a word, or a word to a word: {0: "off", 1: "on"}.
    map: dict[str, str] = Field(default_factory=dict)
    # A pattern whose first group is the value, for text answers.
    match: str | None = None
    format: str = ""
    sample: float | str | None = None
    moves: bool = False
    # For a picture: where to fetch it, with {value} standing for what `path`
    # found, such as "http://{host}/Items/{value}/Images/Primary". It is
    # fetched without any password or token, and only from a host the person
    # typed in or one the spec's requests already name. Without `url`, the
    # value itself must already be a file on this machine.
    url: str | None = None
    # The value is a moment: seconds or milliseconds since 1970, or an ISO
    # date and time. `show` says how to write it, in this machine's own time
    # zone: a pattern such as "%H:%M" or "%d %b", or "relative" for "in 3 h"
    # and "5 min ago". The reading is then a word.
    time: Literal["unix", "unix_ms", "iso"] | None = None
    show: str = "%Y-%m-%d %H:%M"
    # The device reports its own wall clock with no zone: read it as this
    # machine's time rather than as Greenwich.
    local: bool = False
    # A sum worked out from other readings of this source, by their ids:
    # "position_min / length_min * 100". + - * / and brackets, and min, max,
    # abs. It has no path. Absent when any reading it names is absent.
    calc: str | None = None
    # Values a device sends to mean "nothing here", such as 65535 or -32768
    # for a sensor that is not fitted. A reading holding one is left out.
    absent: list[float | str] = Field(default_factory=list)
    # For an `each` reading, which has no single sample: one per item it is
    # likely to make, by the id it would get. {USD: 1.09, GBP: 0.86}.
    samples: dict[str, float | str] = Field(default_factory=dict)
    # Words for ranges of a number: [[20, good], [40, fair], [null, poor]] is
    # good up to and including 20, fair up to 40, poor beyond. The reading
    # keeps its number and shows the word.
    bands: list[tuple[float | None, str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _url_is_for_pictures(self):
        if self.url is not None and self.kind != "picture":
            raise ValueError("url is only for a reading whose kind is picture")
        if self.time is not None:
            if self.kind == "picture":
                raise ValueError("a picture cannot be a time")
            bad = [c for c in re.findall(r"%(.?)", self.show) if c not in _SHOW]
            if self.show != "relative" and bad:
                raise ValueError(f"show uses %{bad[0]}, which is not one of "
                                 f"{' '.join('%' + c for c in _SHOW)}")
        if self.bands:
            tops = [t for t, _ in self.bands if t is not None]
            if tops != sorted(tops) or any(t is None for t, _ in self.bands[:-1]):
                raise ValueError("bands go from the lowest top to the highest, and only "
                                 "the last may have no top")
            if self.kind == "picture" or self.time is not None:
                raise ValueError("bands are for a number")
        if self.calc is not None:
            if self.path or self.each or self.kind == "picture":
                raise ValueError("a calc reading has no path and no each")
            calc_names(self.calc)
        return self

    @field_validator("map", mode="before")
    @classmethod
    def _keys_as_text(cls, v):
        if isinstance(v, dict):
            return {str(k).lower() if isinstance(k, bool) else str(k): str(x)
                    for k, x in v.items()}
        return v

    @field_validator("match")
    @classmethod
    def _pattern(cls, v):
        if v is not None:
            try:
                if re.compile(v).groups < 1:
                    raise ValueError("match needs a group in brackets: the value")
            except re.error as e:
                raise ValueError(f"match is not a valid pattern: {e}") from e
        return v


Auth.model_rebuild()


class Spec(_Strict):
    spec: str
    id: str
    name: str
    category: str = "Other"
    brand: str = ""
    aliases: list[str] = Field(default_factory=list)
    region: str = "any"
    hint: str = ""
    needs: str = ""
    # What a panel binds it by: /<prefix><n>/<reading>. Letters only.
    prefix: str = ""
    protocol: str = "http"
    # A named protocol's own parameters, fixed by the spec.
    params: dict[str, Any] = Field(default_factory=dict)
    settings: list[Setting] = Field(default_factory=list)
    auth: Union[AuthChoice, Auth] = Field(default_factory=Auth)
    poll: Poll = Field(default_factory=Poll)
    requests: dict[str, Request] = Field(default_factory=dict)
    probe: str | None = None
    readings: list[Reading] = Field(default_factory=list)
    # Example answers, by request id, for the checker and the preview.
    recorded: dict[str, Any] = Field(default_factory=dict)
    # Where this source's pictures may also come from: a vendor's image host
    # that is not the one its requests go to. "cdn.example.com", or
    # "*.example.com" for any host under it. Nothing secret is ever sent there.
    picture_hosts: list[str] = Field(default_factory=list)

    @field_validator("picture_hosts")
    @classmethod
    def _hosts(cls, v: list[str]) -> list[str]:
        for h in v:
            if not re.fullmatch(r"(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)+", h):
                raise ValueError(f"{h!r} is not a host name: write cdn.example.com "
                                 f"or *.example.com")
        return v

    @field_validator("spec")
    @classmethod
    def _version(cls, v: str) -> str:
        if v != FORMAT:
            raise ValueError(f"this editor reads {FORMAT}, not {v}")
        return v

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _ID.match(v):
            raise ValueError("an id is lowercase letters, digits and -, 2 to 40 long")
        return v

    @field_validator("prefix")
    @classmethod
    def _prefix(cls, v: str) -> str:
        if v and not re.fullmatch(r"[a-z]{2,24}", v):
            raise ValueError("a prefix is 2 to 24 lowercase letters")
        return v

    @model_validator(mode="after")
    def _consistent(self):
        keys = [s.key for s in self.settings]
        if len(keys) != len(set(keys)):
            raise ValueError("two settings share a key")
        for m in self.methods():
            for k in m.settings or []:
                if k not in keys:
                    raise ValueError(f"method {m.id or m.type} uses a setting "
                                     f"{k!r} the spec does not have")
        if self.protocol == "http":
            for m in self.methods():
                reqs = {**self.requests, **(m.requests or {})}
                if not reqs:
                    raise ValueError("an http spec needs at least one request")
                for r in m.readings or self.readings:
                    src = r.from_ or next(iter(reqs))
                    if src not in reqs:
                        raise ValueError(f"reading {r.id} is from {src!r}, which "
                                         f"is not a request")
                ids = {r.id for r in m.readings or self.readings if not r.each} | set(keys)
                for r in m.readings or self.readings:
                    if r.calc is not None:
                        for n in calc_names(r.calc) - ids:
                            raise ValueError(f"reading {r.id} works from {n!r}, "
                                             f"which is not a reading")
                if self.probe and self.probe not in reqs:
                    raise ValueError(f"probe {self.probe!r} is not a request")
        if not any(m.readings for m in self.methods()) and not self.readings:
            raise ValueError("a spec needs at least one reading")
        return self

    def methods(self) -> list[Auth]:
        return self.auth.methods if isinstance(self.auth, AuthChoice) else [self.auth]

    def method(self, chosen: str | None) -> Auth:
        ms = self.methods()
        return next((m for m in ms if chosen and m.id == chosen), ms[0])

    @property
    def source(self) -> str:
        return self.prefix or re.sub(r"[^a-z]", "", self.id) or "source"

    def secret_keys(self) -> set[str]:
        return {s.key for s in self.settings if s.secret}
