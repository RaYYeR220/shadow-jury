"""Timekeeper: wake the lead seat when a room falls silent while work is open.

A program, not a model. Every poll it reads the room's newest messages through the band CLI
(as the account owner), and when no seat has produced any message (text, tool call, tool
result or thought) for the threshold while the job is open, it posts one `[TICK]` to the
lead seat as its own Band identity. It never posts anything else and never carries task
content.

The job is open from the first human text message (the dispatch) until a seat's text message
that opens with the final header ([FINAL]). Ticks repeat only after another full threshold of silence; from
the third consecutive tick on, the seat that spoke last is mentioned as well.

    python factory/tools/timekeeper.py --room <chat id> --as <owner>/timekeeper \\
        --lead <owner>/lead --log logs/timekeeper.jsonl [--threshold-min 12] [--poll-s 60]

Stdlib only. Every tick and every error is one line in the log.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

UTC = dt.timezone.utc


def band_exe(given: str | None) -> str:
    if given:
        return given
    local = Path.home() / "AppData" / "Local" / "Band" / "band.exe"
    if local.exists():
        return str(local)
    return shutil.which("band") or "band"


def parse_time(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


MENTION = re.compile(r"^(?:\s*@(?:\[\[[^\]]*\]\]|\S+))+\s*")
HEADER = re.compile(r"^\[([A-Z]{2,12})\]")


def header_kind(content: str) -> str:
    """The `[KIND]` a message opens with, after its leading mentions, or '-'."""
    body = MENTION.sub("", content or "", count=1).lstrip()
    match = HEADER.match(body)
    return match.group(1) if match else "-"


class Room:
    """What the clock needs to know about a room, from one page of its newest messages."""

    def __init__(self, messages: list[dict], self_id: str | None, final_marker: str):
        msgs = sorted(messages, key=lambda m: m.get("inserted_at") or "")
        self.dispatched = any(m.get("sender_type") == "User" and m.get("message_type") == "text" for m in msgs)
        seat = [m for m in msgs if m.get("sender_type") == "Agent" and m.get("sender_id") != self_id
                and m.get("message_type") in ("text", "tool_call", "tool_result", "thought", "error")]
        self.finished = any(m.get("message_type") == "text" and header_kind(m.get("content") or "") == final_marker
                            for m in seat)
        self.last = seat[-1] if seat else None
        texts = [m for m in seat if m.get("message_type") == "text"]
        self.last_text = texts[-1] if texts else None

    def last_activity(self) -> dt.datetime | None:
        return parse_time(self.last["inserted_at"]) if self.last else None


class Clock:
    def __init__(self, args):
        self.args = args
        self.band = band_exe(args.band)
        self.log_path = Path(args.log)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.last_tick: dt.datetime | None = None
        self.ticks_in_row = 0
        self.self_id: str | None = None
        self.seen_activity: dt.datetime | None = None
        self.started = dt.datetime.now(UTC)

    def log(self, **entry) -> None:
        entry["utc"] = dt.datetime.now(UTC).isoformat(timespec="seconds")
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def run_band(self, *args: str) -> str:
        proc = subprocess.run([self.band, *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout).strip()[:500])
        return proc.stdout

    def read(self) -> Room:
        page = json.loads(self.run_band("room", "messages", self.args.room, "--json"))
        msgs = page.get("messages") or []
        if self.self_id is None:
            for m in msgs:
                if m.get("sender_type") == "Agent" and (m.get("sender_name") or "").lower() == "timekeeper":
                    self.self_id = m.get("sender_id")
        return Room(msgs, self.self_id, self.args.final_marker)

    def tick(self, room: Room, now: dt.datetime) -> None:
        since = room.last_activity()
        speaker = (room.last or {}).get("sender_name") or "-"
        kind = header_kind((room.last_text or {}).get("content") or "")
        mentions = [f"@{self.args.lead}"]
        self.ticks_in_row += 1
        last_handle = self.args.handles.get(speaker.lower())
        if self.ticks_in_row >= 3 and last_handle and last_handle != self.args.lead:
            mentions.append(f"@{last_handle}")
        stamp = since.strftime("%H:%M UTC") if since else "the start"
        body = f"{' '.join(mentions)} [TICK] silent since {stamp}; last speaker {speaker}; last header {kind}"
        out = self.run_band("send", self.args.room, body, "--as", self.args.as_handle)
        self.last_tick = now
        self.log(event="tick", body=body, sent=out.strip()[:200], ticks_in_row=self.ticks_in_row)

    def step(self, now: dt.datetime) -> bool:
        """One poll. Returns False once the job is finished."""
        room = self.read()
        if room.finished:
            self.log(event="finished")
            return False
        if not room.dispatched:
            return True
        last = room.last_activity()
        if last and (self.seen_activity is None or last > self.seen_activity):
            self.seen_activity = last
            if self.last_tick is None or last > self.last_tick:
                self.ticks_in_row = 0
        threshold = dt.timedelta(minutes=self.args.threshold_min)
        quiet_from = max(x for x in (last, self.last_tick, self.started) if x is not None)
        if now - quiet_from >= threshold:
            self.tick(room, now)
        return True

    def loop(self) -> int:
        self.log(event="start", room=self.args.room, threshold_min=self.args.threshold_min)
        while True:
            try:
                if not self.step(dt.datetime.now(UTC)):
                    return 0
            except Exception as error:  # a clock that dies helps nobody: log and keep ticking
                self.log(event="error", error=f"{type(error).__name__}: {error}"[:500])
            time.sleep(self.args.poll_s)


def parse(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--room", required=True, help="chat id of the room")
    ap.add_argument("--as", dest="as_handle", required=True, help="owner/handle the clock posts as")
    ap.add_argument("--lead", required=True, help="owner/handle of the lead seat")
    ap.add_argument("--handle", action="append", default=[], metavar="NAME=OWNER/HANDLE",
                    help="display name to handle, for the third-tick mention (repeatable)")
    ap.add_argument("--threshold-min", type=float, default=12.0)
    ap.add_argument("--poll-s", type=float, default=60.0)
    ap.add_argument("--final-marker", default="FINAL", help="header kind that ends the job")
    ap.add_argument("--log", default="logs/timekeeper.jsonl")
    ap.add_argument("--band", help="path to the band CLI")
    args = ap.parse_args(argv)
    args.handles = {}
    for item in args.handle:
        name, _, handle = item.partition("=")
        args.handles[name.strip().lower()] = handle.strip().lstrip("@")
    return args


def main(argv=None) -> int:
    return Clock(parse(argv)).loop()


if __name__ == "__main__":
    sys.exit(main())
