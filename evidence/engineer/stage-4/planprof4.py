"""Where a large plan's time goes: play a largest world_4 quarter in process (or load a saved
export), then time plans with many slots, the planner's share and the guard's, with the
service's log on.

  python planprof4.py play <seed> <profile> <export_out>
  python planprof4.py time <export> <slots> [days]
"""
from __future__ import annotations

import logging
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[3] / "stage-4"))

import inproc  # noqa: E402  pylint: disable=wrong-import-position
import world_4  # noqa: E402  pylint: disable=wrong-import-position
from app import planning  # noqa: E402  pylint: disable=wrong-import-position


def play(seed: int, profile: str, out: Path) -> None:
    quarter = world_4.make_quarter(seed, **world_4.largest(profile), profile=profile)
    with tempfile.TemporaryDirectory() as tmp:
        service = inproc.InProcess(Path(tmp))
        world_4.World(quarter, service, 4).play()
        out.write_bytes(service.service.export()[1])
        service.close()
    print("saved", out)


def timing(export: Path, slots: int, days: int) -> None:
    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s")
    with tempfile.TemporaryDirectory() as tmp:
        service = inproc.InProcess(Path(tmp))
        assert service.service.import_(export.read_bytes())[0] == 204
        state = service.service.state
        planner = service.service.planner
        for day in range(state.highest_day + 1, state.highest_day + 1 + days):
            started = time.perf_counter()
            got = planning.make_plan(state, day, slots, planner, "candidate")
            total = time.perf_counter() - started
            began = time.perf_counter()
            planner(day, slots, policy="candidate", **planning.planner_input(state, day))
            alone = time.perf_counter() - began
            print(f"day {day} slots {slots}: plan {total:.3f}s ({len(got)} upgrades); "
                  f"planner alone {alone:.3f}s")
        service.close()


if __name__ == "__main__":
    if sys.argv[1] == "play":
        play(int(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
    else:
        timing(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 5)
