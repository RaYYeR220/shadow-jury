"""Time the phases of POST /_test/import on an export file, in process, importing over a
state of the same size (as a real import does).
Usage: python impprof.py <export.json> [repeats]   (APPDIR: where `app` lives)"""
import gc
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("APPDIR") or str(Path(__file__).resolve().parents[3] / "stage-4"))
from app import service as s  # noqa: E402
from app.journal import Journal  # noqa: E402
from app.jsonio import paused_gc  # noqa: E402
from app.planning import load_planner, policy_from_env  # noqa: E402

raw = Path(sys.argv[1]).read_bytes()
reps = int(sys.argv[2]) if len(sys.argv) > 2 else 3
with tempfile.TemporaryDirectory() as d:
    svc = s.Service(Journal(d), load_planner(), policy_from_env())
    svc.import_(raw)
    for _ in range(reps):
        t0 = time.perf_counter()
        status, _ = svc.import_(raw)
        t1 = time.perf_counter()
        with paused_gc():
            state, encoded = s._verified(raw)
        t2 = time.perf_counter()
        old, svc.state = svc.state, state
        del old
        t3 = time.perf_counter()
        svc.journal.compact(state, encoded)
        t4 = time.perf_counter()
        svc._rehearse()
        t5 = time.perf_counter()
        gc.freeze()
        t6 = time.perf_counter()
        print(f"import_ {t1-t0:.3f} (status {status}) | verified {t2-t1:.3f} free-old {t3-t2:.3f} "
              f"compact {t4-t3:.3f} rehearse {t5-t4:.3f} freeze {t6-t5:.3f}", flush=True)
    svc.journal.close()
