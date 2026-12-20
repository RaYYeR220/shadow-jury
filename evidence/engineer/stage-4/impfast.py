"""Phases of the as-exported import path, in process, over a state of the same size.
Usage: impfast.py <export.json> [repeats]   (APPDIR: where `app` lives)"""
import gc
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.environ.get("APPDIR") or str(Path(__file__).resolve().parents[3] / "stage-4"))
import orjson  # noqa: E402
from app import service as s  # noqa: E402
from app.journal import Journal  # noqa: E402
from app.jsonio import paused_gc  # noqa: E402
from app.model import State  # noqa: E402
from app.planning import load_planner, policy_from_env  # noqa: E402

raw = Path(sys.argv[1]).read_bytes()
reps = int(sys.argv[2]) if len(sys.argv) > 2 else 3
with tempfile.TemporaryDirectory() as d:
    svc = s.Service(Journal(d), load_planner(), policy_from_env())
    svc.import_(raw)
    for _ in range(reps):
        t0 = time.perf_counter()
        svc.import_(raw)
        t1 = time.perf_counter()
        sig, lo, hi = s._framed(raw); enc = memoryview(raw)[lo:hi]
        t = time.perf_counter(); s._sign(4, enc); t_sign = time.perf_counter() - t
        t = time.perf_counter(); st = svc.journal.stage(enc); t_stage = time.perf_counter() - t
        with paused_gc():
            t = time.perf_counter(); body = orjson.loads(enc); t_parse = time.perf_counter() - t
            t = time.perf_counter(); state = State.load(body); t_load = time.perf_counter() - t
        t = time.perf_counter(); old, svc.state = svc.state, state; del old; t_free = time.perf_counter() - t
        t = time.perf_counter(); svc.journal.compact(state, staged=st); t_compact = time.perf_counter() - t
        t = time.perf_counter(); svc._rehearse(); t_reh = time.perf_counter() - t
        gc.freeze()
        print(f"import_ {t1-t0:.3f} | alone: sign {t_sign:.3f} stage {t_stage:.3f} parse {t_parse:.3f} "
              f"load {t_load:.3f} free-old {t_free:.3f} compact {t_compact:.3f} rehearse {t_reh:.3f}", flush=True)
    svc.journal.close()
