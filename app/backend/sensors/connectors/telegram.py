"""Messages sent to a Telegram bot, for a panel that shows a note or takes orders.

Anyone can make a bot in a minute by talking to @BotFather, and a bot can be
messaged from any phone. That makes it the cheapest way to put a line of text
on the panel from across the house: "/note buy milk" shows a note, "/page 2"
can switch a panel page, and a plain message shows as the last message.

Three things shape how it reads:

Short polls, never long ones. Telegram answers 409 to a second getUpdates
while one is still waiting, and the editor and an exported app may both be
reading the same bot. A long poll holds the request open for its whole timeout,
so two readers would collide constantly; a poll that returns at once collides
only when two land in the same instant, which is rare.

Whichever reader asks first consumes a message, and Telegram does not hand it
out again. So what has been received is kept in a small file both processes
share, and each one shows what is in the file rather than only what it was
given itself. Otherwise the editor and the panel would disagree about what the
last message was, depending on which of them happened to be asked.

Anyone who finds a bot can message it. The address box takes a list of chat
ids allowed to post, and until one is given the detail says that anything is
accepted and shows the chat ids seen so far, so the right one can be pasted in.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .base import Probe, Sensor, open_url, parse_number

ENDPOINT = "https://api.telegram.org"
TIMEOUT = 6.0
KEEP = 10               # messages kept in the shared file
SHOWN = 5               # of those, how many have a reading of their own
MAX_TEXT = 500          # far more than a panel can show, but a note may scroll
MAX_COMMANDS = 50       # a stranger could otherwise grow the file without end
MAX_CHATS = 10

# Telegram's own rule for a command name: letters, digits and underscores, up
# to 32. Holding to it also keeps the name safe to put in a binding path.
_COMMAND = re.compile(r"^/([A-Za-z0-9_]{1,32})(?:@[A-Za-z0-9_]+)?(?:\s+(.*))?$", re.S)


def _as_int(raw: object) -> int:
    try:
        return int(raw)             # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _default_state_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "TuringSmart"


@dataclass
class TelegramConnector:
    """Reads what has been sent to one bot. `token` is the one BotFather gave."""

    base: str = ""
    token: str = ""
    endpoint: str = ENDPOINT
    timeout: float = TIMEOUT
    state_dir: Path = field(default_factory=_default_state_dir)

    # ----------------------------------------------------------- the file

    def _state_path(self) -> Path:
        # Named by a hash of the token, so two bots keep two files and the
        # token itself is never written anywhere it could be read back.
        digest = hashlib.sha256(self.token.strip().encode()).hexdigest()[:12]
        return Path(self.state_dir) / f"telegram-{digest}.json"

    def _load(self) -> dict:
        try:
            doc = json.loads(self._state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        # A file from a build that spelled things differently, or one cut
        # short, must not stop the bot being read: start from empty instead.
        return {
            "offset": _as_int(doc.get("offset")),
            "messages": [m for m in doc.get("messages") or [] if isinstance(m, dict)],
            "commands": {k: v for k, v in (doc.get("commands") or {}).items()
                         if isinstance(v, dict)},
            "chats": {str(k): str(v) for k, v in (doc.get("chats") or {}).items()},
        }

    def _save(self, doc: dict) -> None:
        path = self._state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the real file and swapped in, so the other process
        # never reads a half-written file. The pid keeps two writers' temporary
        # files apart.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                # Windows refuses to replace a file another process has open
                # for that instant. It is only ever open for a moment.
                time.sleep(0.05 * (attempt + 1))
        try:
            tmp.unlink()
        except OSError:
            pass

    @staticmethod
    def _merge(doc: dict, offset: int, messages: list[dict],
               commands: dict[str, dict], chats: dict[str, str]) -> dict:
        """Fold what this poll received into what the file already held.

        The file is read again just before writing, so anything the other
        process added in the meantime is kept rather than overwritten.
        """
        by_id = {m.get("update_id"): m for m in doc["messages"]}
        for m in messages:
            by_id[m["update_id"]] = m
        kept = sorted(by_id.values(), key=lambda m: (m.get("date", 0), m.get("update_id", 0)))
        merged_commands = dict(doc["commands"])
        for name, cmd in commands.items():
            old = merged_commands.get(name)
            if old is None or cmd["update_id"] >= _as_int(old.get("update_id")):
                merged_commands[name] = cmd
        if len(merged_commands) > MAX_COMMANDS:
            newest = sorted(merged_commands.items(),
                            key=lambda kv: _as_int(kv[1].get("update_id")))[-MAX_COMMANDS:]
            merged_commands = dict(newest)
        merged_chats = {**doc["chats"], **chats}
        if len(merged_chats) > MAX_CHATS:
            merged_chats = dict(list(merged_chats.items())[-MAX_CHATS:])
        return {"offset": max(doc["offset"], offset), "messages": kept[-KEEP:],
                "commands": merged_commands, "chats": merged_chats}

    # ------------------------------------------------------------ reading

    def _allowed(self) -> set[str]:
        return {p.strip() for p in (self.base or "").replace(";", ",").split(",")
                if p.strip()}

    def _poll(self, offset: int) -> list[dict]:
        fields = {"timeout": "0",
                  "allowed_updates": json.dumps(["message", "channel_post"])}
        if offset:
            fields["offset"] = str(offset)
        url = (f"{self.endpoint.rstrip('/')}/bot{self.token.strip()}/getUpdates?"
               + urllib.parse.urlencode(fields))
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with open_url(req, timeout=self.timeout) as r:
            doc = json.loads(r.read().decode("utf-8", "replace"))
        if not isinstance(doc, dict) or not doc.get("ok"):
            raise ValueError(str((doc or {}).get("description") or "an answer that was not ok"))
        return [u for u in doc.get("result") or [] if isinstance(u, dict)]

    def _scrub(self, text: str) -> str:
        """Take the token out of anything that is about to be shown.

        It is part of every address this connector asks for, so any error that
        quotes the address would otherwise put it on the settings page.
        """
        token = self.token.strip()
        return text.replace(token, "<token>") if token else text

    def probe(self) -> Probe:
        if not self.token.strip():
            return Probe(detail="Needs a bot token. In Telegram, message @BotFather, "
                                "send /newbot, and paste the token it gives you here.")

        doc = self._load()
        note = ""
        try:
            updates = self._poll(doc["offset"])
        except urllib.error.HTTPError as e:
            if e.code in (401, 404):
                return Probe(permission=True,
                             detail="Telegram did not recognise that bot token. Copy it "
                                    "again from @BotFather: it looks like 123456:ABC-xyz.")
            if e.code == 409:
                # Not a failure. The other copy consumed whatever was waiting
                # and wrote it into the shared file, which is read below.
                note = ("Another copy of TuringSmart is reading this bot at the "
                        "same moment; both share what arrives, so nothing is lost.")
                updates = []
            else:
                return Probe(detail=f"Telegram answered {e.code}.")
        except Exception as e:
            return Probe(detail=self._scrub(f"Could not reach Telegram: {e}. "
                                            f"This connector needs the internet."))

        allowed = self._allowed()
        offset = doc["offset"]
        messages: list[dict] = []
        commands: dict[str, dict] = {}
        chats: dict[str, str] = {}
        dropped: set[str] = set()
        for update in updates:
            try:
                update_id = int(update.get("update_id"))
            except (TypeError, ValueError):
                continue
            # Every update advances the offset, the ones dropped included:
            # Telegram keeps offering an update until a later offset is sent.
            offset = max(offset, update_id + 1)
            msg = update.get("message") or update.get("channel_post")
            if not isinstance(msg, dict):
                continue
            chat = msg.get("chat") or {}
            chat_id = str(chat.get("id", ""))
            sender = ((msg.get("from") or {}).get("first_name")
                      or chat.get("title") or chat.get("first_name") or "")
            chats[chat_id] = str(sender)
            if allowed and chat_id not in allowed:
                dropped.add(chat_id)
                continue
            text = msg.get("text") or msg.get("caption") or ""
            if not isinstance(text, str) or not text.strip():
                continue        # a sticker or a photo with no caption
            date = int(msg.get("date") or time.time())
            found = _COMMAND.match(text.strip())
            if found:
                # A command is an order, not a message: "/page 2" changing the
                # page should not also replace the note on the panel.
                name = found.group(1).lower()
                rest = (found.group(2) or "").strip()[:MAX_TEXT]
                old = commands.get(name)
                if old is None or update_id >= old["update_id"]:
                    commands[name] = {"text": rest, "date": date, "update_id": update_id}
                continue
            messages.append({"update_id": update_id, "date": date, "chat": chat_id,
                             "from": str(sender), "text": text[:MAX_TEXT]})

        if updates or offset != doc["offset"]:
            try:
                doc = self._merge(self._load(), offset, messages, commands, chats)
                self._save(doc)
            except OSError as e:
                # Still shown this time; the other process just will not see it.
                doc = self._merge(doc, offset, messages, commands, chats)
                note = (note + f" Could not save what arrived: {e}.").strip()

        sensors = self._sensors(doc)
        if allowed:
            detail = f"{len(doc['messages'])} messages kept from chat {', '.join(sorted(allowed))}."
            if dropped:
                detail += f" Ignored messages from chat {', '.join(sorted(dropped))}."
        else:
            seen = ", ".join(f"{cid} ({name})" if name else cid
                             for cid, name in doc["chats"].items() if cid)
            detail = ("Accepting messages from anyone who finds this bot. To accept "
                      "only yours, put your chat id in the address box. ")
            detail += (f"Seen so far: {seen}." if seen
                       else "Send the bot a message and its chat id will show here.")
        return Probe(ok=True, sensors=sensors, detail=f"{detail} {note}".strip())

    @staticmethod
    def _sensors(doc: dict) -> list[Sensor]:
        kept = list(reversed(doc["messages"]))       # newest first
        last = kept[0] if kept else {}
        when = float(last.get("date") or 0)
        age = max(0.0, (time.time() - when) / 60.0) if when else 0.0
        out = [
            Sensor(id="/telegram/last_text", name="Last message", kind="Message",
                   value=when, where="telegram",
                   text=str(last.get("text", ""))[:MAX_TEXT]),
            Sensor(id="/telegram/last_from", name="Last message from", kind="Message",
                   value=0.0, where="telegram", text=str(last.get("from", ""))),
            Sensor(id="/telegram/last_time", name="Last message at", kind="Time",
                   value=when, where="telegram",
                   text=time.strftime("%H:%M", time.localtime(when)) if when else ""),
            Sensor(id="/telegram/last_age_minutes", name="Minutes since last message",
                   kind="Age", value=round(age, 1), unit=" min", where="telegram"),
            Sensor(id="/telegram/count", name="Messages kept", kind="Count",
                   value=float(len(kept)), where="telegram"),
        ]
        for n in range(2, SHOWN + 1):
            m = kept[n - 1] if len(kept) >= n else {}
            out.append(Sensor(id=f"/telegram/message{n}_text", name=f"Message {n} back",
                              kind="Message", value=float(m.get("date") or 0),
                              where="telegram", text=str(m.get("text", ""))[:MAX_TEXT]))
        for name, cmd in sorted(doc["commands"].items()):
            rest = str(cmd.get("text", ""))
            out.append(Sensor(id=f"/telegram/cmd/{name}", name=f"/{name}", kind="Command",
                              value=parse_number(rest) or 0.0, where="telegram", text=rest))
        return out
