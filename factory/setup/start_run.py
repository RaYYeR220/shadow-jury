"""Start one factory run in a fresh Band room: the room, the clock, the one human message.

    py -3.14 factory/setup/start_run.py --workspace C:/ws --owner <your band handle> [--dry-run]

1. Creates a new room (as the Timekeeper identity) holding you and every seat.
2. Starts the Timekeeper clock detached (factory/tools/timekeeper.py), logging to
   <workspace>/logs/timekeeper.jsonl.
3. Sends <workspace>/DISPATCH.md into the room as you, mentioning the Lead. This is the run's
   only human message; send nothing else until the Lead posts [FINAL].

Prints the room id and writes it to <workspace>/logs/run.json. Stdlib only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SEATS = ("lead", "engineer", "optimizer", "designer", "examiner")
CLOCK = "timekeeper"
HUMAN_LIMIT = 5000  # characters in one human message


def band_exe(given: str | None) -> str:
    if given:
        return given
    local = Path.home() / "AppData" / "Local" / "Band" / "band.exe"
    return str(local) if local.exists() else (shutil.which("band") or "band")


def run(cmd: list[str], cwd: Path) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=cwd, stdin=subprocess.DEVNULL, timeout=120)
    if proc.returncode != 0:
        sys.exit(f"start_run: `{' '.join(cmd[1:4])} ...` failed: {(proc.stderr or proc.stdout).strip()[:500]}")
    return proc.stdout


def participant_ids(band: str, room: str, cwd: Path) -> dict[str, str]:
    """handle -> participant id, from `band room participants`."""
    ids = {}
    for line in run([band, "room", "participants", room], cwd).splitlines():
        handle = line.split(" ", 1)[0].strip()
        if "id=" in line:
            ids[handle] = line.rsplit("id=", 1)[1].rstrip(")").strip()
    return ids


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--owner", required=True, help="your Band handle, e.g. alice")
    ap.add_argument("--python", default=sys.executable, help="interpreter for the clock")
    ap.add_argument("--threshold-min", type=float, default=12.0)
    ap.add_argument("--title", default="", help="room title (renamed as you, the owner of the run)")
    ap.add_argument("--band", help="path to the band CLI")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    ws = Path(args.workspace).resolve()
    band = band_exe(args.band)
    kit = Path(__file__).resolve().parents[2]
    dispatch = (ws / "DISPATCH.md").read_text(encoding="utf-8").strip()
    if len(dispatch) > HUMAN_LIMIT:
        sys.exit(f"start_run: DISPATCH.md is {len(dispatch)} characters; Band caps a human message at {HUMAN_LIMIT}")
    if "<" in dispatch and ">" in dispatch and "<n>" not in dispatch and "<clone>" not in dispatch:
        print("start_run: warning: DISPATCH.md may still hold placeholders", file=sys.stderr)
    owner = args.owner.lstrip("@")
    handles = [f"{owner}/{s}" for s in SEATS]
    if args.dry_run:
        print(json.dumps({"band": band, "room_with": [owner, *handles], "dispatch_chars": len(dispatch)}, indent=2))
        return 0

    new = [band, "chat", "new", "--as", f"{owner}/{CLOCK}", "--with", owner]
    for h in handles:
        new += ["--with", h]
    room = run(new, ws).strip().splitlines()[-1].strip()
    if args.title:
        run([band, "room", "rename", room, args.title], ws)
    ids = participant_ids(band, room, ws)
    missing = [h for h in handles if h not in ids]
    if missing:
        sys.exit(f"start_run: room {room} lacks {', '.join(missing)}")

    log = ws / "logs" / "timekeeper.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    clock = [args.python, str(kit / "factory" / "tools" / "timekeeper.py"), "--room", room,
             "--as", f"{owner}/{CLOCK}", "--lead", f"{owner}/lead", "--log", str(log),
             "--threshold-min", str(args.threshold_min), "--band", band]
    for seat in SEATS:
        clock += ["--handle", f"{seat.capitalize()}={owner}/{seat}"]
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    with open(ws / "logs" / "timekeeper.out", "ab") as out:
        proc = subprocess.Popen(clock, cwd=ws, stdout=out, stderr=out, stdin=subprocess.DEVNULL,
                                creationflags=flags, start_new_session=(os.name != "nt"))

    sent = run([band, "room", "send", room, dispatch, "--mention", ids[f"{owner}/lead"]], ws).strip()
    record = {"room": room, "dispatched_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "timekeeper_pid": proc.pid, "participants": ids, "sent": sent}
    (ws / "logs" / "run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
