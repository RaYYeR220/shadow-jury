"""Time reads of every past day on an exported state, in process, with GC as in the service.

  python pastprof.py <stage dir> <export.json>
"""
from __future__ import annotations

import gc
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from app import history  # noqa: E402  pylint: disable=wrong-import-position
from app.formats import upgrade_state  # noqa: E402  pylint: disable=wrong-import-position
from app.model import State  # noqa: E402  pylint: disable=wrong-import-position

doc = json.loads(Path(sys.argv[2]).read_bytes())
state = State.load(upgrade_state(doc["version"], doc["state"]))
gcs = []
gc.callbacks.append(lambda phase, info: gcs.append((phase, info["generation"], time.perf_counter())))
ids = sorted(state.deployments)
worst = []
for day in range(state.history_from, state.highest_day + 1):
    t = time.perf_counter()
    rows, more = history.list_exposures(state, ids, None, 500, None, day)
    a = time.perf_counter() - t
    t = time.perf_counter()
    history.summary(state, day)
    b = time.perf_counter() - t
    worst.append((a, b, day, len(rows)))
worst.sort(reverse=True)
print("slowest exposures reads (s, summary s, day, rows):", [(round(a, 4), round(b, 4), d, n) for a, b, d, n in worst[:5]])
gen2 = [(gcs[i + 1][2] - gcs[i][2]) for i in range(0, len(gcs) - 1, 2) if gcs[i][1] == 2]
print("gc runs", len(gcs) // 2, "gen2", len(gen2), "longest gen2", round(max(gen2, default=0), 3))
t = time.perf_counter(); gc.collect(); print("full collect", round(time.perf_counter() - t, 3), "objects", len(gc.get_objects()))
