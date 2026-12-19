import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from factory.tools import accept_check as ac
from factory.tools import seal

AC = Path(ac.__file__)
T0 = 1_780_000_000

CHECK = '''
import json, sys
from pathlib import Path
clone, out, rate = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
app = (clone / "stage-2" / "app.py").read_text()
out.write_text(json.dumps({"passed": "VERSION = 2" in app, "rate": rate, "rows": [{"score": rate * 100}]}))
'''


class Repo:
    """A throwaway result repository with controlled commit times."""

    def __init__(self, root: Path):
        self.root = root
        self.clock = T0
        root.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args, check=True):
        env = {**os.environ, "GIT_AUTHOR_DATE": f"@{self.clock} +0000", "GIT_COMMITTER_DATE": f"@{self.clock} +0000"}
        r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                            "-c", "core.autocrlf=false", *args], cwd=self.root, capture_output=True, text=True,
                           env=env, timeout=60)
        if check and r.returncode != 0:
            raise AssertionError(r.stderr)
        return r.stdout.strip()

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def commit(self, message, at=None) -> str:
        self.clock = at if at is not None else self.clock + 60
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


def gate_doc(carry, rate_floor=0.9, steps=None, **extra):
    doc = {
        "stage": 2,
        "product_paths": ["stage-2/"],
        "product_exclude": ["stage-2/verify/"],
        "carry_commit": carry,
        "seal": {"file": "evidence/stage-2/seal.json", "dir": "{private}/stage-2"},
        "steps": steps if steps is not None else [
            {"name": "build", "kind": "build", "cmd": ["{python}", "-c", "print('built')"]},
            {"name": "suite", "kind": "suite",
             "cmd": ["{python}", "{private}/stage-2/check.py", "{clone}", "{work}/result-{sha}.json", "{rate}"],
             "result_json": "{work}/result-{sha}.json",
             "require": [{"path": "passed", "op": "==", "value": True},
                         {"path": "rate", "op": ">=", "value": rate_floor},
                         {"path": "rows.0.score", "op": ">", "value": 0}]},
        ],
    }
    doc.update(extra)
    return doc


@pytest.fixture
def world(tmp_path):
    """carry -> seal -> product: the normal, passing order."""
    repo = Repo(tmp_path / "repo")
    repo.write("stage-1/Dockerfile", "FROM scratch\n")
    repo.write("stage-1/RUN.md", "run it\n")
    repo.write("stage-1/app.py", "VERSION = 1\n")
    repo.commit("stage 1")
    shutil.copytree(repo.root / "stage-1", repo.root / "stage-2")
    carry = repo.commit("carry stage-1 into stage-2")
    private = tmp_path / "private"
    (private / "stage-2").mkdir(parents=True)
    (private / "stage-2" / "check.py").write_text(CHECK)
    seal.make(private / "stage-2", repo.root / "evidence" / "stage-2" / "seal.json", 2)
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(carry), indent=2))
    sealed = repo.commit("seal stage 2")
    repo.write("stage-2/app.py", "VERSION = 2\n")
    product = repo.commit("stage 2 work")
    return {"repo": repo, "carry": carry, "sealed": sealed, "product": product, "private": private,
            "work": tmp_path / "work", "tmp": tmp_path}


def judge(w, sha=None, rate="0.95", **kw):
    return ac.run_gate(w["repo"].root.as_posix(), sha or w["repo"].git("rev-parse", "HEAD"), 2, w["work"],
                       user_vars={"private": w["private"].as_posix(), "rate": rate}, **kw)


def cli(w, sha, out, *extra, rate="0.95"):
    return subprocess.run([sys.executable, str(AC), "--repo", str(w["repo"].root), "--sha", sha, "--stage", "2",
                           "--work", str(w["work"]), "--out", str(out), "--var", f"private={w['private']}",
                           "--var", f"rate={rate}", *extra], capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL)


# --- end to end ---------------------------------------------------------------------------

def test_passing_commit(world):
    out = world["tmp"] / "verdict.json"
    r = cli(world, world["product"], out)
    assert r.returncode == 0, r.stdout + r.stderr
    v = json.loads(out.read_text())
    assert v["result"] == "PASS" and v["failures"] == []
    assert v["sha"] == world["product"]
    assert v["seal"]["added_commit"] == world["sealed"] and v["seal"]["first_product_commit"] == world["product"]
    assert v["seal"]["precedence_ok"] is True and v["seal"]["verify"]["ok"] is True
    assert v["hygiene"]["ok"] is True
    assert [s["status"] for s in v["steps"]] == ["pass", "pass"]
    assert v["steps"][1]["require"][1] == {"path": "rate", "op": ">=", "value": 0.9, "actual": 0.95, "ok": True}
    gate_bytes = (world["repo"].root / "evidence" / "stage-2" / "gate.json").read_bytes()
    assert v["gate_digest"] == hashlib.sha256(gate_bytes).hexdigest()
    assert Path(v["clone"]).is_dir()                       # kept for the caller
    assert "PASS" in r.stdout.splitlines()[0] and len(r.stdout.splitlines()) <= 40


def test_steps_run_against_the_clone_not_the_work_tree(world):
    world["repo"].write("stage-2/app.py", "uncommitted edit\n")    # VERSION = 2 gone from the work tree
    v, code = judge(world, world["product"])
    assert code == 0, v["failures"]


def test_seal_after_product_work_fails(tmp_path):
    repo = Repo(tmp_path / "repo")
    repo.write("stage-1/app.py", "VERSION = 1\n")
    repo.commit("stage 1")
    shutil.copytree(repo.root / "stage-1", repo.root / "stage-2")
    for name in ("Dockerfile", "RUN.md"):
        repo.write(f"stage-2/{name}", "x\n")
    carry = repo.commit("carry")
    repo.write("stage-2/app.py", "VERSION = 2\n")
    early = repo.commit("product work before the seal")
    private = tmp_path / "private"
    (private / "stage-2").mkdir(parents=True)
    (private / "stage-2" / "check.py").write_text(CHECK)
    seal.make(private / "stage-2", repo.root / "evidence" / "stage-2" / "seal.json", 2)
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(carry)))
    late_seal = repo.commit("seal, too late")
    w = {"repo": repo, "private": private, "work": tmp_path / "work"}
    v, code = judge(w)
    assert code == 1 and v["result"] == "FAIL"
    assert v["seal"]["added_commit"] == late_seal and v["seal"]["first_product_commit"] == early
    assert v["seal"]["precedence_ok"] is False
    assert any("after product work began" in f for f in v["failures"])
    assert any("comes before it in history" in f for f in v["failures"])
    assert [s["status"] for s in v["steps"]] == ["pass", "pass"]        # steps still ran, verdict still FAIL


def test_side_branch_product_work_older_than_the_seal_fails(world):
    repo = world["repo"]
    repo.git("checkout", "-q", "-b", "side", world["carry"])
    repo.write("stage-2/other.py", "x = 1\n")
    side = repo.commit("side-branch product work", at=T0 + 90)   # before the seal commit's time
    repo.git("checkout", "-q", "main")
    repo.clock += 600
    repo.git("merge", "-q", "--no-ff", "-m", "merge side", side)
    v, code = judge(world)
    assert code == 1
    assert v["seal"]["first_product_commit"] == side
    assert any("after product work began" in f for f in v["failures"])


def test_seal_and_product_in_one_commit_fails(tmp_path):
    repo = Repo(tmp_path / "repo")
    for name in ("Dockerfile", "RUN.md", "app.py"):
        repo.write(f"stage-2/{name}", "VERSION = 1\n")
    carry = repo.commit("carry")
    private = tmp_path / "private"
    (private / "stage-2").mkdir(parents=True)
    (private / "stage-2" / "check.py").write_text(CHECK)
    seal.make(private / "stage-2", repo.root / "evidence" / "stage-2" / "seal.json", 2)
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(carry)))
    repo.write("stage-2/app.py", "VERSION = 2\n")
    repo.commit("seal and work together")
    v, code = judge({"repo": repo, "private": private, "work": tmp_path / "work"})
    assert code == 1 and any("is the seal commit or comes before it" in f for f in v["failures"])


def test_no_product_work_fails(world):
    v, code = judge(world, world["sealed"])
    assert code == 1 and any("no product work" in f for f in v["failures"])


def test_excluded_paths_are_not_product_work(world):
    repo = world["repo"]
    repo.git("checkout", "-q", "-b", "only-verify", world["sealed"])
    repo.write("stage-2/verify/notes.md", "checks\n")
    repo.commit("verification notes only")
    v, code = judge(world)
    assert code == 1 and any("no product work" in f for f in v["failures"])


def test_require_threshold_failure(world):
    v, code = judge(world, world["product"], rate="0.8")
    assert code == 1
    suite = v["steps"][1]
    assert suite["status"] == "fail" and suite["exit_code"] == 0
    assert "require rate >= 0.9 failed (actual 0.8)" in suite["reason"]
    assert [r["ok"] for r in suite["require"]] == [True, False, True]


def test_build_failure_skips_the_rest(world):
    repo = world["repo"]
    steps = [{"name": "build", "kind": "build", "cmd": ["{python}", "-c", "import sys; print('nope'); sys.exit(4)"]},
             {"name": "suite", "kind": "suite", "cmd": ["{python}", "-c", "print(1)"]},
             {"name": "extra", "kind": "other", "cmd": "echo hi"}]
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(world["carry"], steps=steps)))
    repo.commit("gate whose build fails")
    v, code = judge(world)
    assert code == 1
    assert [s["status"] for s in v["steps"]] == ["fail", "skipped", "skipped"]
    assert v["steps"][0]["exit_code"] == 4 and "nope" in v["steps"][0]["output_tail"]
    assert v["steps"][1]["reason"] == "skipped: build failed"
    assert any("step build (build): exit 4 (expected 0)" in f for f in v["failures"])


def test_non_build_failures_do_not_stop_later_steps(world):
    repo = world["repo"]
    steps = [{"name": "build", "kind": "build", "cmd": "echo built"},
             {"name": "suite", "kind": "suite", "cmd": ["{python}", "-c", "import sys; sys.exit(1)"]},
             {"name": "expected-red", "kind": "regression", "cmd": ["{python}", "-c", "import sys; sys.exit(3)"],
              "expect_exit": 3},
             {"name": "env", "kind": "other", "cmd": ["{python}", "-c", "import os, sys; sys.exit(os.environ['K'] != 'v-{stage}')"],
              "env": {"K": "v-{stage}"}}]
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(world["carry"], steps=steps)))
    repo.commit("gate with a red suite")
    v, code = judge(world)
    assert code == 1
    assert [s["status"] for s in v["steps"]] == ["pass", "fail", "pass", "pass"]


def test_timeout_kills_the_step(world):
    repo = world["repo"]
    steps = [{"name": "build", "kind": "build", "cmd": "echo built"},
             {"name": "suite", "kind": "suite", "timeout_s": 2,
              "cmd": ["{python}", "-c", "import time; print('started', flush=True); time.sleep(60)"]}]
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(world["carry"], steps=steps)))
    repo.commit("slow gate")
    t0 = time.monotonic()
    v, code = judge(world)
    assert code == 1 and time.monotonic() - t0 < 60
    st = v["steps"][1]
    assert st["timed_out"] is True and "timed out" in st["reason"] and "started" in st["output_tail"]


def test_drifted_private_suite_fails(world):
    (world["private"] / "stage-2" / "extra.py").write_text("x = 1\n")
    v, code = judge(world, world["product"])
    assert code == 1 and any("does not match seal version 1" in f for f in v["failures"])


# --- gate validation ----------------------------------------------------------------------

def test_gate_needs_build_and_suite(world):
    steps = [{"name": "build", "kind": "build", "cmd": "echo built"}]
    world["repo"].write("evidence/stage-2/gate.json", json.dumps(gate_doc(world["carry"], steps=steps)))
    world["repo"].commit("gate without a suite")
    v, code = judge(world)
    assert code == 1 and "gate: no step of kind 'suite'" in v["failures"]


@pytest.mark.parametrize("mutate, message", [
    (lambda g: g.update(extra=1), "unknown key(s) ['extra']"),
    (lambda g: g["steps"][0].update(retries=2), "unknown key(s) ['retries']"),
    (lambda g: g["steps"][0].update(kind="lint"), "kind must be one of"),
    (lambda g: g["steps"][0].update(cmd=["{nosuch}"]), "unknown placeholder {nosuch}; pass --var nosuch=..."),
    (lambda g: g.update(stage=3), "expected 2"),
    (lambda g: g.update(product_paths=["../outside/"]), "relative path inside the repository"),
    (lambda g: g["steps"][1].pop("result_json"), "require needs result_json"),
    (lambda g: g["steps"][1]["require"][0].update(op="~"), "op must be one of"),
    (lambda g: g["steps"][0].update(env={"PATH": "/tmp"}), "env may not set ['PATH']"),
    (lambda g: g["steps"][0].update(env={"Path": "x", "pythonpath": "y"}), "env may not set ['Path', 'pythonpath']"),
    (lambda g: g["steps"][0].update(env={"GIT_DIR": "x"}), "env may not set ['GIT_DIR']"),
    (lambda g: g["steps"][0].update(env={"DYLD_INSERT_LIBRARIES": "x", "LD_PRELOAD": "y"}),
     "env may not set ['DYLD_INSERT_LIBRARIES', 'LD_PRELOAD']"),
    (lambda g: g["steps"][0].update(env={"PYTHONHOME": "x"}), "env may not set ['PYTHONHOME']"),
    (lambda g: g["steps"][0].update(cwd="../.."), "cwd '../..' leaves the clone and the work dir"),
    (lambda g: g["steps"][1].update(result_json="{clone}/../../outside.json"),
     "leaves the clone and the work dir"),
])
def test_bad_gates_are_config_errors(world, tmp_path, mutate, message):
    g = gate_doc(world["carry"])
    mutate(g)
    world["repo"].write("evidence/stage-2/gate.json", json.dumps(g))
    sha = world["repo"].commit("bad gate")
    out = tmp_path / "v.json"
    r = cli(world, sha, out)
    assert r.returncode == 2, r.stdout
    v = json.loads(out.read_text())
    assert v["result"] == "FAIL" and message in v["failures"][0]


def test_unknown_sha_and_bad_arguments(world, tmp_path):
    v, code = judge(world, "0" * 40)
    assert code == 1 and v["failures"][0].startswith("clone: cannot check out")
    r = cli(world, "abc123", tmp_path / "v.json")
    assert r.returncode == 2 and "40-hex" in r.stderr


# --- hygiene ------------------------------------------------------------------------------

def test_hygiene_problems(world):
    repo = world["repo"]
    (repo.root / "stage-2" / "RUN.md").unlink()
    target = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo.root, input="../stage-1/app.py",
                            capture_output=True, text=True, timeout=30).stdout.strip()
    repo.git("add", "-A")
    repo.git("update-index", "--add", "--cacheinfo", f"120000,{target},stage-2/link.py")
    repo.git("update-index", "--add", "--cacheinfo", f"160000,{world['carry']},stage-2/vendored")
    repo.clock += 60
    repo.git("commit", "-q", "-m", "messy")
    v, code = judge(world)
    assert code == 1
    problems = v["hygiene"]["problems"]
    assert "stage-2/ has no RUN.md" in problems
    assert "symlink under product paths: stage-2/link.py" in problems
    assert "gitlink (submodule or nested repository) at stage-2/vendored" in problems
    assert v["hygiene"]["stage_folders"] == [{"path": "stage-2/", "dockerfile": True, "run_md": False}]


def test_gitmodules_is_refused(world):
    world["repo"].write(".gitmodules", "[submodule \"x\"]\n")
    world["repo"].commit("submodule file")
    v, code = judge(world)
    assert code == 1 and any(".gitmodules present" in f for f in v["failures"])


# --- units --------------------------------------------------------------------------------

def test_expand_placeholders_and_escapes():
    vars_ = {"clone": "C:/c", "x": "1"}
    assert ac.expand("{clone}/a {{x}} {x}", vars_, "w") == "C:/c/a {x} 1"
    assert ac.expand("awk '{ print }'", vars_, "w") == "awk '{ print }'"
    with pytest.raises(ac.GateError, match="unknown placeholder"):
        ac.expand("{private}", vars_, "w")


def test_require_operators():
    assert ac.holds(3, "<", 4) and ac.holds(4, "<=", 4) and ac.holds(5, ">", 4) and ac.holds(4, ">=", 4)
    assert ac.holds("a", "in", ["a", "b"]) and ac.holds("a", "!=", "b") and ac.holds([1], "==", [1])
    with pytest.raises(TypeError):
        ac.holds("3", ">", 2)
    with pytest.raises(TypeError):
        ac.holds(True, ">", 0)
    assert ac.lookup({"a": [{"b": 7}]}, "a.0.b") == 7
    assert ac.lookup({"a": [1, 2]}, "a.-1") == 2
    with pytest.raises(KeyError):
        ac.lookup({"a": 1}, "a.b")


def test_product_path_matching():
    assert ac.is_product("stage-2/app.py", ["stage-2/"], [])
    assert not ac.is_product("stage-20/app.py", ["stage-2/"], [])
    assert not ac.is_product("stage-2/verify/t.py", ["stage-2/"], ["stage-2/verify/"])
    assert ac.is_product("top.txt", ["top.txt"], [])


@pytest.mark.parametrize("rel, what", [("evidence/stage-2/gate.json", "gate"),
                                       ("evidence/stage-2/seal.json", "seal file")])
def test_symlinked_gate_or_seal_is_a_config_error(world, rel, what):
    repo = world["repo"]
    outside = world["tmp"] / "outside.json"
    outside.write_bytes((repo.root / rel).read_bytes())
    target = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo.root, input=outside.as_posix(),
                            capture_output=True, text=True, timeout=30).stdout.strip()
    repo.git("rm", "-q", "--cached", rel)
    repo.git("update-index", "--add", "--cacheinfo", f"120000,{target},{rel}")
    repo.clock += 60
    repo.git("commit", "-q", "-m", f"{what} becomes a symlink")
    v, code = judge(world)
    assert code == 2 and v["result"] == "FAIL"
    assert v["failures"][0].startswith(f"gate: {what} {rel} is a symlink")


def test_work_dir_is_an_allowed_cwd(world):
    steps = [{"name": "build", "kind": "build", "cmd": "echo built", "cwd": "{work}"},
             {"name": "suite", "kind": "suite", "cmd": "echo ok", "cwd": "stage-2"}]
    world["repo"].write("evidence/stage-2/gate.json", json.dumps(gate_doc(world["carry"], steps=steps)))
    world["repo"].commit("gate using the work dir")
    v, code = judge(world)
    assert code == 0, v["failures"]


def test_trusted_authors_pass(world, tmp_path):
    out = tmp_path / "v.json"
    r = cli(world, world["product"], out, "--trusted-author", "T@Example.Invalid")
    assert r.returncode == 0, r.stdout
    v = json.loads(out.read_text())
    assert v["integrity"]["ok"] is True and v["integrity"]["offending"] == []
    assert {c["sha"] for c in v["integrity"]["commits"]} == {world["sealed"]}
    assert "- integrity: ok" in r.stdout


def test_untrusted_change_to_gate_or_seal_fails(world, tmp_path):
    repo = world["repo"]
    g = json.loads((repo.root / "evidence" / "stage-2" / "gate.json").read_text())
    g["steps"][1]["require"] = []
    repo.write("evidence/stage-2/gate.json", json.dumps(g))
    repo.clock += 60
    repo.git("add", "-A")
    repo.git("-c", "user.email=someone@example.invalid", "commit", "-q", "-m", "loosen the gate")
    bad = repo.git("rev-parse", "HEAD")
    v, code = judge(world, trusted_authors=["t@example.invalid"])
    assert code == 1
    assert v["integrity"]["offending"] == [bad]
    assert any(f"commit {bad[:12]} by someone@example.invalid changes the gate" in f for f in v["failures"])
    v, code = judge(world)                                   # without the flag nothing is checked
    assert code == 0 and v["integrity"] is None


def test_a_seat_merging_the_main_line_before_the_seal_is_not_product_work(tmp_path):
    repo = Repo(tmp_path / "repo")
    for name in ("Dockerfile", "RUN.md", "app.py"):
        repo.write(f"stage-1/{name}", "VERSION = 1\n")
    base = repo.commit("stage 1")
    shutil.copytree(repo.root / "stage-1", repo.root / "stage-2")
    carry = repo.commit("carry stage-1 into stage-2")
    repo.git("checkout", "-q", "-b", "seat", base)
    repo.clock += 30
    repo.git("merge", "-q", "--no-ff", "-m", "seat picks up the main line", "main")   # before the seal
    repo.git("checkout", "-q", "main")
    private = tmp_path / "private"
    (private / "stage-2").mkdir(parents=True)
    (private / "stage-2" / "check.py").write_text(CHECK)
    seal.make(private / "stage-2", repo.root / "evidence" / "stage-2" / "seal.json", 2)
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(carry), indent=2))
    sealed = repo.commit("seal stage 2")
    repo.git("checkout", "-q", "seat")
    repo.clock += 30
    repo.git("merge", "-q", "--no-ff", "-m", "seat picks up the seal", "main")
    repo.write("stage-2/app.py", "VERSION = 2\n")
    product = repo.commit("stage 2 work")
    repo.git("checkout", "-q", "main")
    repo.clock += 30
    repo.git("merge", "-q", "--no-ff", "-m", "merge seat", "seat")
    v, code = judge({"repo": repo, "private": private, "work": tmp_path / "work"})
    assert v["seal"]["added_commit"] == sealed
    assert v["seal"]["first_product_commit"] == product
    assert v["seal"]["precedence_ok"] is True, v["failures"]


def test_an_evil_merge_that_adds_product_content_counts(tmp_path):
    repo = Repo(tmp_path / "repo")
    for name in ("Dockerfile", "RUN.md", "app.py"):
        repo.write(f"stage-2/{name}", "VERSION = 1\n")
    carry = repo.commit("carry")
    repo.git("checkout", "-q", "-b", "seat")
    repo.write("notes.txt", "x\n")
    repo.commit("seat notes")
    repo.git("checkout", "-q", "main")
    repo.write("other.txt", "y\n")
    repo.commit("main moves on")
    repo.clock += 30
    repo.git("merge", "-q", "--no-ff", "--no-commit", "seat")
    repo.write("stage-2/app.py", "VERSION = 99\n")           # new product content inside the merge
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "evil merge")
    evil = repo.git("rev-parse", "HEAD")
    private = tmp_path / "private"
    (private / "stage-2").mkdir(parents=True)
    (private / "stage-2" / "check.py").write_text(CHECK)
    seal.make(private / "stage-2", repo.root / "evidence" / "stage-2" / "seal.json", 2)
    repo.write("evidence/stage-2/gate.json", json.dumps(gate_doc(carry), indent=2))
    repo.commit("seal, after the merge")
    v, code = judge({"repo": repo, "private": private, "work": tmp_path / "work"})
    assert v["seal"]["first_product_commit"] == evil
    assert v["seal"]["precedence_ok"] is False
