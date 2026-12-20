"""Time and profile the guard on an exported state, in process.

  python planprof.py <stage dir> <export.json> <slots> [planner]   (planner: none|candidate|reference)
"""
from __future__ import annotations

import cProfile
import json
import pstats
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from app import planning  # noqa: E402  pylint: disable=wrong-import-position
from app.formats import upgrade_state  # noqa: E402  pylint: disable=wrong-import-position
from app.model import State  # noqa: E402  pylint: disable=wrong-import-position

doc = json.loads(Path(sys.argv[2]).read_bytes())
state = State.load(upgrade_state(doc["version"], doc["state"]))
planning.warm_caches(state)
slots = int(sys.argv[3])
which = sys.argv[4] if len(sys.argv) > 4 else "none"
planner = None if which == "none" else planning.load_planner()
policy = "candidate" if which == "none" else which
day = state.highest_day
for _ in range(2):
    started = time.perf_counter()
    upgrades = planning.make_plan(state, day, slots, planner, policy)
    print(f"plan day {day} slots {slots} planner {which}: {time.perf_counter() - started:.3f}s, "
          f"{len(upgrades)} upgrades, open {state.open_count}")
profile = cProfile.Profile()
profile.enable()
planning.make_plan(state, day, slots, planner, policy)
profile.disable()
pstats.Stats(profile).sort_stats("cumulative").print_stats(18)
