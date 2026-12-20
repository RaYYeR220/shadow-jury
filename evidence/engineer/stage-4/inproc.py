"""Play a world_4 quarter against the stage-4 service in this process (no HTTP), then audit it.

  python inproc.py <seed> <profile> [deployments] [days] [--restart-every N]

Fast checks for development; the in-network runs (`innet4.py`) are the evidence. The service's
answers go through the same `Service.handle_async` the HTTP layer calls, and every queued
mutation is put on disk before an answer is used, as the HTTP layer does.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3] / "stage-4"))
sys.path.insert(0, "C:/ws/instruments")

import httpx  # noqa: E402
import world_1  # noqa: E402
import world_4  # noqa: E402
from app.journal import Journal  # noqa: E402
from app.planning import load_planner  # noqa: E402
from app.service import Service  # noqa: E402


class InProcess(world_1.Http):  # pylint: disable=super-init-not-called
    def __init__(self, directory: Path, policy: str = "candidate"):
        self.directory, self.policy = directory, policy
        self.service = Service(Journal(directory), load_planner(), policy)
        self.limit, self.calls, self.slowest = 2.0, 0, 0.0
        self.busy, self.by_path, self.started, self.day = 0.0, {}, time.monotonic(), -1
        self.loop = asyncio.new_event_loop()     # one loop: a loop per call runs out of ports

    def restart(self) -> None:
        self.service.journal.close()
        self.service = Service(Journal(self.directory), load_planner(), self.policy)

    def reconnect(self) -> None:
        pass

    def close(self) -> None:
        self.service.journal.close()

    def _call(self, method, path, headers, body: bytes, query=""):
        started = time.monotonic()
        status, payload = self.loop.run_until_complete(
            self.service.handle_async(method, path, query, headers, body))
        journal = self.service.journal
        journal._write(journal.pending, journal.generation)  # pylint: disable=protected-access
        journal.pending = []
        self.calls += 1
        spent = time.monotonic() - started
        self.slowest = max(self.slowest, spent)
        self.busy += spent
        name = method + " " + ("/deployments/*/scans" if path.endswith("/scans") else path)
        self.by_path[name] = self.by_path.get(name, 0.0) + spent
        day = json.loads(body).get("day", -1) if body and body[:1] == b"{" else -1
        if isinstance(day, int) and day >= self.day + 10:
            self.day = day
            top = sorted(self.by_path.items(), key=lambda kv: -kv[1])[:4]
            print(f"day {day}: {time.monotonic() - self.started:.0f}s total, service "
                  f"{self.busy:.0f}s: " + ", ".join(f"{k} {v:.0f}s" for k, v in top), flush=True)
        if isinstance(payload, bytes):
            return status, payload
        from app.jsonio import encode  # pylint: disable=import-outside-toplevel
        return status, b"" if payload is None else encode(payload)

    def reset(self, body: dict) -> None:
        status, _ = self._call("POST", "/_test/reset", {}, json.dumps(body).encode())
        assert status == 204, status

    def _timed(self, method, path, **kwargs):
        headers = {k.lower(): v for k, v in kwargs.get("headers", {}).items()}
        body = json.dumps(kwargs["json"]).encode() if "json" in kwargs else b""
        query = urlencode(kwargs.get("params") or {})
        status, raw = self._call(method, path, headers, body, query)
        return httpx.Response(status, content=raw)


def _timed_past() -> None:
    """Print how long each read of the past takes in the audit, and the service's share."""
    import world_3  # pylint: disable=import-outside-toplevel
    past = world_3.past

    def timed(world, day, known=None):
        started, busy = time.monotonic(), world.service.busy
        past(world, day, known)
        print(f"  past as_of={day} known={known}: {time.monotonic() - started:.1f}s, service "
              f"{world.service.busy - busy:.1f}s", flush=True)
    world_3.past = timed


def main() -> None:
    _timed_past()
    seed, profile = int(sys.argv[1]), sys.argv[2]
    rest = [a for a in sys.argv[3:] if not a.startswith("--")]
    size = world_4.largest(profile)
    if rest:
        size["deployments"] = int(rest[0])
    if len(rest) > 1:
        size["days"] = int(rest[1])
    quarter = world_4.make_quarter(seed, **size, profile=profile)
    with tempfile.TemporaryDirectory() as tmp:
        service = InProcess(Path(tmp))
        started = time.monotonic()
        world = world_4.World(quarter, service, 4)
        world.play()
        played = time.monotonic() - started
        world_4.audit(world)
        print(f"seed={seed} {profile} {size}: loss={world.result.loss} days={world.result.days} "
              f"calls={service.calls} slowest={service.slowest:.3f}s play={played:.0f}s "
              f"audit={time.monotonic() - started - played:.0f}s known-reads={len(world.knew)}")
        before = service.service.export()[1]
        service.restart()
        assert service.service.export()[1] == before, "restart changed the export"
        print("restart: same export")
        service.close()


if __name__ == "__main__":
    main()
