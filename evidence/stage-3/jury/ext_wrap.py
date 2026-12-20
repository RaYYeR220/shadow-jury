"""Run the external acceptance command unchanged, after removing its --out directory when the gate
pre-created it empty (accept_check makes the parent of result_json before a step runs, and the
external harness refuses an existing --out directory).

    python ext_wrap.py -- <the external command, as given>
"""
import os
import subprocess
import sys

argv = sys.argv[1:]
if argv and argv[0] == "--":
    argv = argv[1:]
if "--out" in argv:
    out = argv[argv.index("--out") + 1]
    if os.path.isdir(out) and not os.listdir(out):
        os.rmdir(out)
    elif os.path.exists(out):
        print(f"ext_wrap: {out} exists and is not empty; refusing to touch it", flush=True)
        sys.exit(2)
sys.exit(subprocess.run(argv).returncode)
