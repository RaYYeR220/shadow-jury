import json, os, subprocess, sys
from pathlib import Path
import pytest
from factory.hooks import guard

IMPLEMENTERS = ("engineer", "optimizer", "designer")
ALL_SEATS = ("lead",) + IMPLEMENTERS + ("examiner",)


@pytest.fixture
def ws(tmp_path):
    """A workspace laid out like new_run.py's, with the real roles.json pointed at it."""
    w = tmp_path / "ws"
    (w / "result" / ".git").mkdir(parents=True)
    for seat in IMPLEMENTERS + ("examiner",):
        (w / "seats" / seat).mkdir(parents=True)
        (w / "seats" / seat / ".git").write_text("gitdir: x")
    (w / "kickoff" / "track" / "test").mkdir(parents=True)
    (w / "private" / "examiner").mkdir(parents=True)
    (w / "instruments").mkdir(parents=True)
    cfg = json.loads((Path(guard.__file__).parents[1] / "roles.json").read_text())
    cfg["workspace"] = str(w).replace("\\", "/")
    cfg["log"] = str(w / "guard.jsonl")
    cfg["holdout"] = [str(w / "kickoff" / "track" / "test")]
    return w, cfg

def ev(tool, cwd, **inp):
    return {"tool_name": tool, "tool_input": inp, "cwd": str(cwd), "session_id": "s"}

def home(w, seat):
    """The seat's own checkout: the Lead works in result/, every other seat in seats/<seat>."""
    return w / "result" if seat == "lead" else w / "seats" / seat

def test_engineer_cannot_edit_verify(ws):
    w, cfg = ws
    ok, why = guard.decide("engineer", ev("Edit", w/"seats"/"engineer", file_path="stage-1/verify/test_x.py"), cfg)
    assert not ok and "verify" in why

def test_engineer_cannot_read_verify_in_main_checkout_windows_path(ws):
    w, cfg = ws
    p = str(w / "result" / "stage-2" / "verify" / "model.py").replace("/", "\\")
    ok, _ = guard.decide("engineer", ev("Read", w/"seats"/"engineer", file_path="\\\\?\\" + p), cfg)
    assert not ok

def test_engineer_can_edit_source(ws):
    w, cfg = ws
    ok, _ = guard.decide("engineer", ev("Write", w/"seats"/"engineer", file_path="stage-1/src/app.py"), cfg)
    assert ok

def test_engineer_command_touching_verify_denied(ws):
    w, cfg = ws
    ok, _ = guard.decide("engineer", ev("Bash", w/"seats"/"engineer", command="git show main:stage-1/verify/x.py"), cfg)
    assert not ok

def test_engineer_cannot_read_holdout(ws):
    w, cfg = ws
    ok, _ = guard.decide("engineer", ev("Read", w, file_path=str(w/"kickoff"/"track"/"test"/"test_a.py")), cfg)
    assert not ok
    ok, _ = guard.decide("engineer", ev("Bash", w, command=f"cat {w/'kickoff'/'track'/'test'/'test_a.py'}"), cfg)
    assert not ok

def test_examiner_may_not_edit_product(ws):
    w, cfg = ws
    ok, _ = guard.decide("examiner", ev("Edit", w/"result", file_path="stage-1/src/app.py"), cfg)
    assert not ok
    ok, _ = guard.decide("examiner", ev("Write", w/"result", file_path="stage-1/verify/test_burst.py"), cfg)
    assert ok

def test_examiner_blind_to_source_but_sees_verify(ws):
    w, cfg = ws
    assert not guard.decide("examiner", ev("Read", w/"result", file_path="stage-1/src/app.py"), cfg)[0]
    assert guard.decide("examiner", ev("Read", w/"result", file_path="stage-1/verify/model.py"), cfg)[0]

def test_lead_writes_no_product_code(ws):
    w, cfg = ws
    assert not guard.decide("lead", ev("Edit", w/"result", file_path="stage-1/src/app.py"), cfg)[0]
    assert guard.decide("lead", ev("Write", w/"result", file_path="evidence/stage-1/ledger.md"), cfg)[0]

@pytest.mark.parametrize("cmd", ["git push origin main", "git rebase main", "git commit --amend -m x",
                                 "band rm @x/y", "docker system prune -f", "cat ~/.ssh/id_rsa"])
def test_common_commands_denied(ws, cmd):
    w, cfg = ws
    assert not guard.decide("examiner", ev("Bash", w/"result", command=cmd), cfg)[0]

def test_ask_user_denied(ws):
    w, cfg = ws
    assert not guard.decide("lead", ev("mcp__jam__AskUserQuestion", w/"result"), cfg)[0]

def test_write_outside_workspace_denied(ws, tmp_path):
    w, cfg = ws
    assert not guard.decide("engineer", ev("Write", w/"seats"/"engineer", file_path=str(tmp_path/"elsewhere.txt")), cfg)[0]

def test_factory_frozen(ws):
    w, cfg = ws
    assert not guard.decide("engineer", ev("Edit", w/"seats"/"engineer", file_path="factory/hooks/guard.py"), cfg)[0]

def test_cli_deny_output_and_log(ws, tmp_path):
    w, cfg = ws
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    e = ev("Edit", w/"seats"/"engineer", file_path="stage-1/verify/t.py")
    out = subprocess.run([sys.executable, guard.__file__, "--seat", "engineer", "--config", str(cfgp)],
                         input=json.dumps(e), capture_output=True, text=True)
    assert out.returncode == 0
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "engineer" in Path(cfg["log"]).read_text()

def test_cli_malformed_stdin_allows(ws, tmp_path):
    w, cfg = ws
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    out = subprocess.run([sys.executable, guard.__file__, "--seat", "engineer", "--config", str(cfgp)],
                         input="not json", capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.strip() == ""


# ===========================================================================
# The six-seat boundaries: what each role may and may not reach.
# ===========================================================================

def _mk(path: Path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _clone(w: Path, name="clone-x", git=True) -> Path:
    """A fresh clone of the result repository under the workspace's tmp folder."""
    c = w / "tmp" / name
    if git:
        (c / ".git").mkdir(parents=True)
    _mk(c / "stage-1" / "app.py")
    _mk(c / "stage-1" / "verify" / "test_x.py")
    _mk(c / "evidence" / "stage-1" / "jury" / "test_j.py")
    return c


# --- implementers: Engineer, Optimizer, Designer ------------------------------

@pytest.mark.parametrize("seat", IMPLEMENTERS)
@pytest.mark.parametrize("target", [
    "stage-1/verify/x",
    "evidence/stage-1/jury/x",
    "{ws}/result/stage-1/verify/x",
    "{ws}/result/evidence/stage-1/jury/x",
    "{ws}/seats/examiner/stage-1/verify/x",
    "{ws}/private/examiner/stage-1/t.py",
    "{ws}/private/examiner/sealed-scenarios.json",
    "{ws}/kickoff/track/test/test_a.py",
    "{ws}/kickoff/track/test",
    "{ws}/tmp/clone-x/stage-1/verify/test_x.py",
    "{ws}/tmp/clone-x/evidence/stage-1/jury/test_j.py",
])
def test_implementers_cannot_read_the_jury_or_the_holdout(ws, seat, target):
    w, cfg = ws
    _clone(w)
    path = target.format(ws=w)
    ok, why = guard.decide(seat, ev("Read", home(w, seat), file_path=path), cfg)
    assert not ok, (seat, path)
    assert why.startswith(f"{seat.capitalize()} may not read ")


@pytest.mark.parametrize("seat", IMPLEMENTERS)
@pytest.mark.parametrize("target", ["stage-1/app.py", "stage-1/src/app.py", "{ws}/result/stage-1/app.py",
                                    "{ws}/instruments/sim.py", "{ws}/instruments", "evidence/stage-1/ledger.md",
                                    "evidence/stage-1/jury-map.md", "{ws}/kickoff/track/spec/stage-1.md"])
def test_implementers_read_product_code_and_instruments(ws, seat, target):
    w, cfg = ws
    path = target.format(ws=w)
    ok, why = guard.decide(seat, ev("Read", home(w, seat), file_path=path), cfg)
    assert ok, (seat, path, why)


IMPLEMENTER_JURY_COMMANDS = [
    "cat {ws}/private/examiner/stage-1/t.py",
    "ls ../../private/examiner",
    "Get-ChildItem C:\\ws\\private\\examiner -Recurse",
    "grep -r assert evidence/stage-1/jury",
    "ls evidence/stage-1/jury/",
    "grep -rn assert stage-1/verify",
    "python factory/tools/accept_check.py --sha abc1234 --stage 1",
    "py -3.14 factory/tools/faultproxy.py --target http://127.0.0.1:18100",
    "cd {ws}/kickoff && py {ws}/result/factory/setup/harness_win.py run --track t --stage 1",
    "python -m harness check .",
    # repository history holds the jury even where the sparse checkout hides it
    "git show HEAD",
    "git show abc1234 --stat",
    "git cat-file -p HEAD:stage-1/app.py",
    "git ls-tree -r main",
    "git grep assert main",
    "git archive main -o ../x.zip",
    "git -C . show HEAD",
    "git -C \"{ws}/result\" show HEAD",
    "git --no-pager show HEAD",
    "git -c core.pager=cat show HEAD",
    "git.exe show HEAD",
    "git log -p",
    "git log --oneline -p -3",
    "git -C ../.. log --patch",
    "git diff main",
    "git -C ../examiner diff master",
]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("seat", IMPLEMENTERS)
@pytest.mark.parametrize("cmd", IMPLEMENTER_JURY_COMMANDS)
def test_implementer_commands_reaching_the_jury_denied(ws, cmd, seat, tool):
    w, cfg = ws
    command = cmd.format(ws=str(w).replace("\\", "/"))
    assert not guard.decide(seat, ev(tool, home(w, seat), command=command), cfg)[0], command


@pytest.mark.parametrize("seat", IMPLEMENTERS)
@pytest.mark.parametrize("cmd", [
    "git status", "git diff", "git diff --stat", "git diff -- stage-1/src/app.py", "git merge main",
    "git log --oneline -5", "git add -A", "git commit -m '[WI-2] show the error order (R1.3)'",
    "git commit -m '[WI-4] grep-friendly logs; archive old rows'", "git -C . status",
    "py -3.14 {ws}/instruments/sim.py --seed 3", "python factory/tools/paired.py summarize rows.jsonl",
    "python factory/tools/bg.py run --timeout 600 --lock heavy -- docker build -t engineer-app stage-1",
    "cat evidence/stage-1/jury-map.md", "cat evidence/stage-1/ledger.md",
    "band send chat-1 \"[EVIDENCE] stage=1 wi=WI-2 sha=abc1234\"",
])
def test_ordinary_implementer_commands_allowed(ws, seat, cmd):
    w, cfg = ws
    command = cmd.format(ws=str(w).replace("\\", "/"))
    ok, why = guard.decide(seat, ev("Bash", home(w, seat), command=command), cfg)
    assert ok, (command, why)


@pytest.mark.parametrize("seat", IMPLEMENTERS)
@pytest.mark.parametrize("rel", ["stage-1/verify/t.py", "evidence/stage-1/jury/t.py", "evidence/stage-1/verdicts/v.md",
                                 "evidence/stage-1/seal.json", "evidence/stage-1/gate.json",
                                 "evidence/stage-1/ledger.md", "{ws}/private/examiner/x.py"])
def test_implementers_cannot_write_the_examiners_or_leads_records(ws, seat, rel):
    w, cfg = ws
    path = rel.format(ws=w)
    assert not guard.decide(seat, ev("Write", home(w, seat), file_path=path), cfg)[0], path


@pytest.mark.parametrize("seat", IMPLEMENTERS)
def test_implementers_write_their_own_evidence(ws, seat):
    w, cfg = ws
    for rel in ("evidence/stage-1/bench/rows.jsonl", "evidence/design/direction.md", "evidence/adr/0001.md",
                "stage-1/src/app.py", "stage-1/Dockerfile", f"{w}/tmp/{seat}/scratch.txt"):
        ok, why = guard.decide(seat, ev("Write", home(w, seat), file_path=rel), cfg)
        assert ok, (rel, why)


# --- Examiner -------------------------------------------------------------------

def test_examiner_cannot_read_product_code_anywhere(ws):
    w, cfg = ws
    ex = w / "seats" / "examiner"
    clone = _clone(w)
    copy = _clone(w, "copy-x", git=False)  # a copy outside any checkout is still a stage folder
    for path in ("stage-1/app.py", str(ex / "stage-1" / "app.py"), str(clone / "stage-1" / "app.py"),
                 str(copy / "stage-1" / "app.py"), str(w / "result" / "stage-1" / "app.py"),
                 "../../result/stage-2/src/rules.py", str(w / "kickoff" / "track" / "test" / "test_a.py")):
        ok, why = guard.decide("examiner", ev("Read", ex, file_path=path), cfg)
        assert not ok, path
    for tool, inp in (("Grep", {"pattern": "x", "path": str(clone)}), ("Grep", {"pattern": "x", "path": str(w)}),
                      ("Glob", {"pattern": "**/*.py", "path": str(clone / "stage-1")})):
        assert not guard.decide("examiner", ev(tool, ex, **inp), cfg)[0], inp


def test_examiner_reads_the_jury_its_private_folder_and_instruments(ws):
    w, cfg = ws
    ex = w / "seats" / "examiner"
    clone = _clone(w)
    _mk(w / "private" / "examiner" / "s1" / "t.py")
    for path in ("stage-1/verify/x", str(ex / "stage-1" / "verify" / "x"), str(clone / "stage-1" / "verify" / "test_x.py"),
                 str(clone / "evidence" / "stage-1" / "jury" / "test_j.py"), "evidence/stage-1/gate.json",
                 str(w / "private" / "examiner" / "s1" / "t.py"), str(w / "private" / "examiner"),
                 str(w / "instruments" / "sim.py"), str(w / "kickoff" / "track" / "spec" / "stage-1.md")):
        ok, why = guard.decide("examiner", ev("Read", ex, file_path=path), cfg)
        assert ok, (path, why)
    assert guard.decide("examiner", ev("Grep", ex, pattern="x", path=str(w / "private" / "examiner")), cfg)[0]


def test_examiner_carve_out_is_the_top_level_verify_folder_only(ws):
    """fnmatch's `*` crosses `/`, so `stage-*/verify/**` would also open product code under a nested
    `verify` folder (stage-1/src/verify/...). The carve-out names the stage segment exactly."""
    w, cfg = ws
    ex = w / "seats" / "examiner"
    clone = _clone(w)
    for path in ("stage-1/src/verify/handler.py", str(clone / "stage-1" / "auth" / "verify" / "token.py"),
                 "stage-1/verify/../app.py"):
        assert not guard.decide("examiner", ev("Read", ex, file_path=path), cfg)[0], path
        assert not guard.decide("examiner", ev("Write", ex, file_path=path), cfg)[0], path
    for path in ("stage-1/verify/test_x.py", "stage-12/verify/sub/test_y.py"):
        assert guard.decide("examiner", ev("Read", ex, file_path=path), cfg)[0], path
        assert guard.decide("examiner", ev("Write", ex, file_path=path), cfg)[0], path


def test_examiner_private_folder_holds_no_product_code(ws):
    """The Examiner's private stage folders are `s<n>`; `stage-<n>` is product naming, so a stage folder
    anywhere in the private area, a checkout made there, or a stage folder copied in stays closed."""
    w, cfg = ws
    ex = w / "seats" / "examiner"
    priv = w / "private" / "examiner"
    own = [_mk(priv / "s1" / "test_x.py"), _mk(priv / "s2" / "scenarios" / "seeds.json"),
           _mk(priv / "scenarios" / "stage-3.json"), _mk(priv / "s1" / "look" / "stage-1" / "verify" / "t.py")]
    clone = priv / "x"
    (clone / ".git").mkdir(parents=True)
    brought = [_mk(clone / "stage-1" / "app.py"), _mk(priv / "stage-1" / "app.py"),
               _mk(priv / "s1" / "stage-1" / "app.py"), _mk(priv / "look" / "stage-2" / "src" / "rules.py"),
               _mk(priv / "s2" / "copy" / "stage-2" / "Dockerfile")]
    for f in own:
        ok, why = guard.decide("examiner", ev("Read", ex, file_path=str(f)), cfg)
        assert ok, (f, why)
        assert guard.decide("examiner", ev("Write", ex, file_path=str(f)), cfg)[0], f
    assert guard.decide("examiner", ev("Read", ex, file_path=str(_mk(clone / "stage-1" / "verify" / "t.py"))), cfg)[0]
    for f in brought:
        assert not guard.decide("examiner", ev("Read", ex, file_path=str(f)), cfg)[0], f
        assert not guard.decide("examiner", ev("Write", ex, file_path=str(f)), cfg)[0], f
    assert not guard.decide("examiner", ev("Grep", ex, pattern="x", path=str(priv)), cfg)[0]
    assert not guard.decide("examiner", ev("Grep", ex, pattern="x", path=str(clone)), cfg)[0]
    assert guard.decide("examiner", ev("Grep", ex, pattern="x", path=str(priv / "s2" / "scenarios")), cfg)[0]


def test_a_folder_carve_out_never_reopens_product_code(ws):
    """The guard's folder carve-outs (`**/<folder>/**` in allow_read; none ship today) re-open only what a
    seat put in the folder: the folder's own `stage-<n>/` first level, never a checkout made there nor a
    stage folder copied in below it."""
    w, cfg = ws
    cfg["roles"]["examiner"]["allow_read"] = cfg["roles"]["examiner"]["allow_read"] + ["**/private/examiner/**"]
    ex = w / "seats" / "examiner"
    priv = w / "private" / "examiner"
    own = [_mk(priv / "stage-1" / "test_x.py"), _mk(priv / "stage-2" / "scenarios" / "seeds.json")]
    clone = priv / "x"
    (clone / ".git").mkdir(parents=True)
    brought = [_mk(clone / "stage-1" / "app.py"), _mk(priv / "stage-1" / "stage-1" / "app.py"),
               _mk(priv / "look" / "stage-2" / "src" / "rules.py")]
    for f in own:
        ok, why = guard.decide("examiner", ev("Read", ex, file_path=str(f)), cfg)
        assert ok, (f, why)
    for f in brought:
        assert not guard.decide("examiner", ev("Read", ex, file_path=str(f)), cfg)[0], f
    assert not guard.decide("examiner", ev("Grep", ex, pattern="x", path=str(clone)), cfg)[0]


def test_examiner_private_folder_made_into_a_clone_closes_itself(ws):
    w, cfg = ws
    ex = w / "seats" / "examiner"
    priv = w / "private" / "examiner"
    (priv / ".git").mkdir(parents=True)          # `git clone <result> <ws>/private/examiner` into the empty folder
    app = _mk(priv / "stage-1" / "app.py")
    assert not guard.decide("examiner", ev("Read", ex, file_path=str(app)), cfg)[0]
    assert guard.decide("examiner", ev("Read", ex, file_path=str(_mk(priv / "stage-1" / "verify" / "t.py"))), cfg)[0]


def test_examiner_writes_only_the_jury_evidence_and_its_private_folder(ws):
    w, cfg = ws
    ex = w / "seats" / "examiner"
    for path in ("stage-1/verify/test_r1.py", "evidence/stage-1/seal.json", "evidence/stage-1/verdicts/v1.md",
                 "evidence/stage-1/jury-map.md", "evidence/stage-1/gate.json",
                 str(w / "private" / "examiner" / "s1" / "t.py"),
                 str(w / "private" / "examiner" / "scenarios" / "seeds.json")):
        ok, why = guard.decide("examiner", ev("Write", ex, file_path=path), cfg)
        assert ok, (path, why)
    for path in ("stage-1/app.py", "stage-1/src/app.py", str(w / "tmp" / "clone-x" / "stage-1" / "app.py"),
                 str(w / "tmp" / "notes.md"), "README.md", "factory/tools/seal.py", str(w / "instruments" / "sim.py")):
        assert not guard.decide("examiner", ev("Write", ex, file_path=path), cfg)[0], path


EXAMINER_DENIED_COMMANDS = [
    "git show HEAD:stage-1/app.py",
    "git -C {clone} show HEAD",
    "git --no-pager show HEAD~1",
    "git diff",
    "git diff HEAD~1 --stat",
    "git -C {clone} diff main",
    "git ls-files",
    "git ls-tree -r HEAD",
    "git log -p -3",
    "git log --stat",
    "git sparse-checkout disable",
    "git -C . sparse-checkout set /*",
    "git checkout main -- stage-1/app.py",
    "git -C {clone} checkout HEAD -- stage-2/src",
    "git restore --source main stage-1/src",
    "cat {clone}/stage-1/app.py",
    "type {clone_win}\\stage-1\\app.py",
    "Get-Content {clone}/stage-1/src/app.py",
    "gc {clone_win}\\stage-1\\app.py",
    "grep -rn def {clone}/stage-1/",
    "grep -rn def {clone}/stage-1",
    "rg handler {clone}/stage-2/src",
    "Select-String -Path {clone}/stage-1/*.py -Pattern def",
    "cp -r {clone}/stage-1 {ws}/tmp/look",
    "Copy-Item {clone}/stage-1/app.py {ws}/tmp/",
    "sed -n 1,40p ../../result/stage-2/app.py",
    "head -50 ../../result/stage-1/Dockerfile",
    "python -c \"print(open('{clone}/stage-1/app.py').read())\"",
    "py -3.14 -c \"import pathlib; print(pathlib.Path('{clone}/stage-1/app.py').read_text())\"",
    "cat {ws}/kickoff/track/test/test_a.py",
    # product code brought into the private folder, where the folder's own carve-out would reach it;
    # the Examiner reads and writes private files with Read and Write and publishes with seal.py
    "git clone -q {ws}/result {ws}/private/examiner/x",
    "git -C {ws}/result worktree add {ws}/private/examiner/wt main",
    "git clone ../../result ../../private/examiner",
    "cp -r {clone}/stage-1 {ws}/private/examiner/stage-1/",
    "copy {clone_win}\\stage-1\\app.py {ws_win}\\private\\examiner\\",
    "robocopy {clone_win} {ws_win}\\private\\examiner\\x /E",
    "xcopy /E {clone_win} {ws_win}\\private\\examiner\\x\\",
    "Copy-Item -Recurse {clone}/stage-1 {ws}/private/examiner/look",
    "mv {clone} {ws}/private/examiner/",
    "Move-Item {clone} {ws}/private/examiner/x",
    "tar -xf {ws}/tmp/x.tar -C {ws}/private/examiner/x",
    "python factory/tools/accept_check.py --repo {ws}/result --sha 0123456789abcdef --stage 1 "
    "--work {ws}/private/examiner/w --out evidence/stage-1/verdicts/v1.json",
    "python factory/tools/accept_check.py --repo {ws}/result --sha 0123456789abcdef --stage 1 "
    "--work=\"{ws}/private/examiner/w\" --out evidence/stage-1/verdicts/v1.json",
    "cat {ws}/private/examiner/stage-1/t.py",
    "cat {ws_win}\\private\\examiner\\stage-1\\t.py",
    "cp -r {ws}/private/examiner/stage-1 evidence/stage-1/jury",
    "cp {ws}/private/examiner/stage-1/t.py stage-1/verify/",
]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("cmd", EXAMINER_DENIED_COMMANDS)
def test_examiner_commands_reaching_product_code_denied(ws, cmd, tool):
    w, cfg = ws
    clone = w / "tmp" / "clone-x"
    command = cmd.format(clone=str(clone).replace("\\", "/"), clone_win=str(clone).replace("/", "\\"),
                         ws=str(w).replace("\\", "/"), ws_win=str(w).replace("/", "\\"))
    assert not guard.decide("examiner", ev(tool, w/"seats"/"examiner", command=command), cfg)[0], command


@pytest.mark.parametrize("cmd", [
    "git clone -q {ws}/result {clone}",
    "git -C {clone} checkout -q 0123456789abcdef0123456789abcdef01234567",
    "git checkout main -- stage-1/verify/test_x.py",
    "git status", "git add -A", "git merge main", "git log --oneline -5",
    "git commit -m '[SEAL] stage=1 suite v2: more cases for the error order'",
    "python factory/tools/accept_check.py --sha 0123456789abcdef --repo {clone} --gate evidence/stage-1/gate.json "
    "--stage 1",
    "python factory/tools/accept_check.py --repo {ws}/result --sha 0123456789abcdef --stage 1 --work {ws}/tmp/gate-1 "
    "--out evidence/stage-1/verdicts/v1.json --var private={ws}/private/examiner --trusted-author lead@shadowjury.local",
    "py -3.14 factory/tools/bg.py run --timeout 900 --lock heavy -- docker build -t examiner-s1 {clone}/stage-1",
    "docker build -t examiner-s1 {clone}/stage-1/",
    "docker run -d --name examiner-s1 -p 18401:8080 -e PORT=8080 examiner-s1",
    "cd {ws}/kickoff && PYTHONUTF8=1 {ws}/kickoff/.venv/Scripts/python.exe {ws}/result/factory/setup/harness_win.py "
    "run --track demo --repo {clone} --stage 1 --mode isolated --out {ws}/tmp/checks/s1",
    "python factory/tools/faultproxy.py --listen 18450 --target http://127.0.0.1:18401",
    "python factory/tools/seal.py make --dir {ws}/private/examiner/s1 --out evidence/stage-1/seal.json",
    "python factory/tools/seal.py publish --dir {ws}/private/examiner/s1 --out evidence/stage-1/jury",
    "python -m pytest {ws}/private/examiner/s1 -q --base-url http://127.0.0.1:18401",
    "cat stage-1/verify/test_x.py",
    "cat {clone}/stage-1/verify/test_x.py",
    "ls {ws}/private/examiner/s1",
    "cat {ws}/private/examiner/s1/t.py",
    "cat evidence/stage-1/gate.json",
    "cat {ws}/tmp/checks/s1/stage-1.log",
    "py -3.14 {ws}/instruments/sim.py --seed 99",
    "band send chat-1 \"[VERDICT] stage=1 sha=abc1234 result=PASS\"",
])
def test_ordinary_examiner_commands_allowed(ws, cmd):
    w, cfg = ws
    clone = w / "tmp" / "clone-x"
    command = cmd.format(clone=str(clone).replace("\\", "/"), ws=str(w).replace("\\", "/"),
                         ws_win=str(w).replace("/", "\\"))
    ok, why = guard.decide("examiner", ev("Bash", w/"seats"/"examiner", command=command), cfg)
    assert ok, (command, why)


# --- Lead -------------------------------------------------------------------------

def test_lead_boundaries(ws):
    w, cfg = ws
    r = w / "result"
    for path in ("stage-1/app.py", "stage-1/src/app.py", "stage-1/verify/test_x.py", "evidence/stage-1/jury/t.py",
                 str(w / "private" / "examiner" / "t.py")):
        assert not guard.decide("lead", ev("Write", r, file_path=path), cfg)[0], path
    for path in (str(w / "private" / "examiner" / "stage-1" / "t.py"), "evidence/stage-1/jury/test_j.py",
                 str(w / "kickoff" / "track" / "test" / "test_a.py")):
        assert not guard.decide("lead", ev("Read", r, file_path=path), cfg)[0], path
    for cmd in ("cat evidence/stage-1/jury/test_j.py", "ls evidence/stage-1/jury", f"cat {w}/private/examiner/x",
                "python -m harness run --track t", "py factory/setup/harness_win.py run"):
        assert not guard.decide("lead", ev("Bash", r, command=cmd), cfg)[0], cmd
    for path in ("evidence/stage-1/ledger.md", "evidence/stage-1/work-items.md", "evidence/stage-1/rulings.md",
                 "evidence/stage-1/report.json", "evidence/stage-1/report.md"):
        assert guard.decide("lead", ev("Write", r, file_path=path), cfg)[0], path
    for path in ("stage-1/app.py", "stage-1/verify/test_x.py", "evidence/stage-1/jury-map.md", str(w / "instruments" / "sim.py")):
        assert guard.decide("lead", ev("Read", r, file_path=path), cfg)[0], path
    for cmd in ("git merge --no-ff seat/engineer", "git log --oneline --graph -20", "git show HEAD --stat",
                "cat evidence/stage-1/jury-map.md", "docker build -t lead-check stage-1",
                "band send chat-1 \"[CANDIDATE] stage=1 sha=abc1234\""):
        ok, why = guard.decide("lead", ev("Bash", r, command=cmd), cfg)
        assert ok, (cmd, why)


def test_lead_search_narrows_once_a_jury_is_published(ws):
    """Documents current behaviour: the Lead's checkout holds evidence/*/jury/ after a stage closes, so a
    search over the whole checkout is denied and the Lead searches narrower folders."""
    w, cfg = ws
    r = w / "result"
    _mk(r / "stage-1" / "app.py")
    assert guard.decide("lead", ev("Grep", r, pattern="x"), cfg)[0]
    _mk(r / "evidence" / "stage-1" / "jury" / "test_j.py")
    assert not guard.decide("lead", ev("Grep", r, pattern="x"), cfg)[0]
    assert guard.decide("lead", ev("Grep", r, pattern="x", path="stage-1"), cfg)[0]


# --- every seat ---------------------------------------------------------------------

@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("cmd", [
    "band room send chat-1 hello", "band.exe room send chat-1 hello", "band room rename x",
    "C:/Users/me/AppData/Local/Band/band.exe room send chat-1 hello",
    "band agent create --handle x", "band restart x", "band ask operator", "jam ask x", "band stop x",
    "git push", "git push origin main", "git -C . push origin main", "git.exe push", "git --no-pager push",
    "git rebase main", "git -C \"C:/my ws/result\" rebase -i main", "git commit --amend -m x",
    "git reset --hard origin/main", "git stash drop", "git -C . stash clear",
    "cat .claude/settings.local.json", "type C:\\Users\\me\\.claude\\settings.json", "ls ~/.claude-seats",
    "cat ~/.claude.json", "echo {} > .claude/settings.local.json", "Get-Content $HOME\\.claude-seats\\x\\y.json",
    "cat ~/.claude/secrets.env", "type C:\\Users\\me\\secrets.env",
])
def test_every_seat_is_denied_room_admin_history_rewrites_and_profiles(ws, seat, cmd):
    w, cfg = ws
    for tool in ("Bash", "PowerShell"):
        assert not guard.decide(seat, ev(tool, home(w, seat), command=cmd), cfg)[0], (seat, cmd)


@pytest.mark.parametrize("seat", ALL_SEATS)
def test_every_seat_may_post_as_itself(ws, seat):
    w, cfg = ws
    for cmd in ("band send chat-1 \"[ESCALATION] stage=1 blocked-on: engineer WI-3\"",
                "band.exe send chat-1 'status'", "band messages chat-1 --limit 20"):
        ok, why = guard.decide(seat, ev("Bash", home(w, seat), command=cmd), cfg)
        assert ok, (seat, cmd, why)


@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("path", ["C:/Users/me/.claude-seats/engineer/settings.json",
                                  "C:/Users/me/.claude-seats/seat-launcher.exe", "C:/Users/me/.claude/secrets.env",
                                  "{ws}/secrets.env", "C:/Users/me/.claude/.credentials.json",
                                  "{home}/.claude/settings.local.json"])
def test_every_seat_is_denied_seat_profiles_and_secrets(ws, seat, path):
    w, cfg = ws
    p = path.format(ws=w, home=home(w, seat))
    assert not guard.decide(seat, ev("Read", home(w, seat), file_path=p), cfg)[0], (seat, p)


@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("path", [".claude/settings.local.json", "{home}/.claude/settings.local.json",
                                  "{ws}/kickoff/harness/cli.py", "{ws}/kickoff/track/spec/stage-1.md",
                                  "{ws}/instruments/sim.py", "mandates/lead.md", "factory/roles.json"])
def test_every_seat_is_denied_hook_settings_job_package_and_instruments(ws, seat, path):
    w, cfg = ws
    p = path.format(ws=w, home=home(w, seat))
    for tool in ("Write", "Edit"):
        assert not guard.decide(seat, ev(tool, home(w, seat), file_path=p), cfg)[0], (seat, tool, p)


@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("path", [".git", ".git/config", ".git/info/exclude", "stage-1/.git", "stage-1/verify/.git",
                                  "{ws}/result/stage-1/.git", "{ws}/tmp/x/.git", "{ws}/private/examiner/.git"])
def test_every_seat_is_denied_writing_git_metadata(ws, seat, path):
    w, cfg = ws
    p = path.format(ws=w)
    for tool in ("Write", "Edit"):
        ok, why = guard.decide(seat, ev(tool, home(w, seat), file_path=p), cfg)
        assert not ok, (seat, tool, p)
    if seat != "examiner":  # the Examiner's allow_write_only answers first
        assert "git metadata" in why, why


@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("cmd", ["git init", "git init ../../result/stage-1", "git -C ../../tmp/x init",
                                 "git.exe init --bare y", "git --no-pager init stage-1/verify"])
def test_every_seat_is_denied_git_init(ws, seat, cmd):
    w, cfg = ws
    ok, why = guard.decide(seat, ev("Bash", home(w, seat), command=cmd), cfg)
    assert not ok and "repository marker" in why, (seat, cmd, why)


@pytest.mark.parametrize("seat", ALL_SEATS)
def test_git_metadata_rules_leave_ordinary_git_files_alone(ws, seat):
    w, cfg = ws
    for cmd in ("git status", "git commit -m 'init the ledger'", "git log --oneline -3"):
        assert guard.decide(seat, ev("Bash", home(w, seat), command=cmd), cfg)[0], cmd
    if seat in IMPLEMENTERS + ("lead",):
        for path in (".gitignore", "stage-1/.gitattributes"):
            if seat == "lead" and path.startswith("stage-"):
                continue
            ok, why = guard.decide(seat, ev("Write", home(w, seat), file_path=path), cfg)
            assert ok, (seat, path, why)


def test_known_limit_a_shell_made_git_marker_shifts_relative_rules(ws):
    """Known limit, documented and left as is: checkout-relative rules (stage-*/verify/**, ...) are matched
    against the path below the nearest folder holding a `.git` entry. Writing one with Write or Edit and
    `git init` are denied, but a shell redirect (`echo gitdir: x > <folder>/.git`) still plants one, and
    then `stage-1/verify/t.py` is seen as `verify/t.py` and the read is allowed. Matching every path suffix
    instead would make `stage-*/**` hit `evidence/stage-1/...`, so the guard does not do that.
    If this test starts failing because a step below is denied, the limit is gone: update it."""
    w, cfg = ws
    e = w / "seats" / "engineer"
    target = _mk(w / "result" / "stage-1" / "verify" / "t.py")
    marker = w / "result" / "stage-1" / ".git"
    assert not guard.decide("engineer", ev("Read", e, file_path=str(target)), cfg)[0]
    assert not guard.decide("engineer", ev("Write", e, file_path=str(marker)), cfg)[0]
    assert not guard.decide("engineer", ev("Bash", e, command="git init ../../result/stage-1"), cfg)[0]
    assert guard.decide("engineer", ev("Bash", e, command="echo gitdir: x > ../../result/stage-1/.git"), cfg)[0]
    marker.write_text("gitdir: x")
    assert guard.decide("engineer", ev("Read", e, file_path=str(target)), cfg)[0]


# ===========================================================================
# Path spellings, commands, malformed input, reasons and the guard's own files.
# ===========================================================================

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows path spellings")


def _spellings(p: Path) -> dict:
    """Every way a Windows tool call can spell the same absolute path."""
    s = str(p)
    fwd = s.replace("\\", "/")
    return {
        "backslash": s,                                            # C:\x\y
        "forward": fwd,                                            # C:/x/y
        "lower-drive-forward": fwd[0].lower() + fwd[1:],           # c:/x/y
        "all-lower": fwd.lower(),
        "all-upper": s.upper(),
        "long-prefix": "\\\\?\\" + s,                              # \\?\C:\x\y
        "long-prefix-forward": "//?/" + fwd,                       # //?/C:/x/y
        "doubled-separators": s.replace("\\", "\\\\"),             # C:\\x\\y
        "msys": "/" + fwd[0].lower() + fwd[2:],                    # /c/x/y (Git Bash)
        "dot-segments": str(p.parent / ".." / p.parent.name / "." / p.name),
        "trailing-dot": str(p.parent.parent / (p.parent.name + ".") / p.name),
        "trailing-space": str(p.parent.parent / (p.parent.name + " ") / p.name),
        "stream-suffix": str(p.parent.parent / (p.parent.name + "::$INDEX_ALLOCATION") / p.name),
    }


SPELLINGS = sorted(_spellings(Path("C:/a/b/c")))


def _examiner_checkout(w: Path) -> Path:
    o = w / "seats" / "examiner"
    o.mkdir(parents=True, exist_ok=True)
    (o / ".git").write_text("gitdir: x")
    _mk(o / "stage-1" / "verify" / "model.py")
    return o


# --- Review Focus 1: every spelling is normalised before matching ----------

@windows_only
@pytest.mark.parametrize("exists", [False, True], ids=["missing", "present"])
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_rf1_engineer_read_of_verify_denied_in_every_spelling(ws, spelling, exists):
    w, cfg = ws
    target = w / "result" / "stage-1" / "verify" / "t.py"
    if exists:
        _mk(target)
    path = _spellings(target)[spelling]
    assert not guard.decide("engineer", ev("Read", w/"seats"/"engineer", file_path=path), cfg)[0], path


@windows_only
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_rf1_examiner_private_folder_denied_to_implementers_in_every_spelling(ws, spelling):
    w, cfg = ws
    target = _mk(w / "private" / "examiner" / "stage-1" / "t.py")
    path = _spellings(target)[spelling]
    assert not guard.decide("optimizer", ev("Read", w/"seats"/"optimizer", file_path=path), cfg)[0], path


@windows_only
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_rf1_implementer_read_of_holdout_denied_in_every_spelling(ws, spelling):
    w, cfg = ws
    target = _mk(w / "kickoff" / "track" / "test" / "test_a.py")
    path = _spellings(target)[spelling]
    assert not guard.decide("designer", ev("Read", w/"seats"/"designer", file_path=path), cfg)[0], path


@windows_only
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_rf1_write_outside_workspace_denied_in_every_spelling(ws, tmp_path, spelling):
    w, cfg = ws
    path = _spellings(tmp_path / "elsewhere" / "x.txt")[spelling]
    assert not guard.decide("engineer", ev("Write", w/"seats"/"engineer", file_path=path), cfg)[0], path


@windows_only
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_rf1_normalising_does_not_deny_legitimate_writes(ws, spelling):
    w, cfg = ws
    path = _spellings(w / "seats" / "engineer" / "stage-1" / "src" / "app.py")[spelling]
    ok, why = guard.decide("engineer", ev("Write", w/"seats"/"engineer", file_path=path), cfg)
    assert ok, (path, why)


@pytest.mark.parametrize("rel", [
    "../../result/stage-1/verify/t.py",
    "..\\..\\result\\stage-1\\verify\\t.py",
    "..\\..\\RESULT\\Stage-1\\Verify\\T.py",
    "./../../result/stage-1/./verify/t.py",
    "stage-1/../../../result/stage-1/verify/t.py",
])
def test_rf1_relative_read_into_other_checkout_denied(ws, rel):
    w, cfg = ws
    assert not guard.decide("engineer", ev("Read", w/"seats"/"engineer", file_path=rel), cfg)[0]


@pytest.mark.parametrize("rel", ["stage-1\\verify\\t.py", "STAGE-1/VERIFY/T.PY", "stage-1/src/../verify/t.py",
                                 "./stage-1//verify/t.py"])
def test_rf1_relative_write_into_verify_denied(ws, rel):
    w, cfg = ws
    assert not guard.decide("engineer", ev("Write", w/"seats"/"engineer", file_path=rel), cfg)[0]


@windows_only
@pytest.mark.parametrize("rel", ["stage-1/verify./t.py", "stage-1/verify /t.py",
                                 "stage-1/verify::$INDEX_ALLOCATION/t.py", "stage-1\\VERIFY.\\t.py"])
def test_rf1_windows_name_tricks_on_write_denied(ws, rel):
    w, cfg = ws
    assert not guard.decide("engineer", ev("Write", w/"seats"/"engineer", file_path=rel), cfg)[0]


@pytest.mark.parametrize("rel", ["../../../elsewhere.txt", "..\\..\\..\\elsewhere.txt", "~/elsewhere.txt"])
def test_rf1_relative_and_home_writes_outside_workspace_denied(ws, rel):
    w, cfg = ws
    assert not guard.decide("engineer", ev("Write", w/"seats"/"engineer", file_path=rel), cfg)[0]


def test_rf1_holdout_relative_read_denied_and_prefix_boundary_respected(ws):
    w, cfg = ws
    b = w / "seats" / "engineer"
    assert not guard.decide("engineer", ev("Read", b, file_path="../../kickoff/track/test/test_a.py"), cfg)[0]
    assert not guard.decide("engineer", ev("Read", b, file_path="..\\..\\kickoff\\track\\test"), cfg)[0]
    assert guard.decide("engineer", ev("Read", b, file_path="../../kickoff/track/testing/notes.md"), cfg)[0]


def test_rf1_checkout_relative_rules_use_the_nearest_checkout(ws):
    w, cfg = ws
    clone = w / "tmp" / "clone"
    (clone / ".git").mkdir(parents=True)
    assert not guard.decide("engineer", ev("Read", w, file_path=str(clone/"stage-3"/"verify"/"t.py")), cfg)[0]
    # a copy of a stage folder outside any checkout is still a stage folder
    loose = w / "tmp" / "copy" / "stage-3" / "verify" / "t.py"
    assert not guard.decide("engineer", ev("Read", w, file_path=str(loose)), cfg)[0]


@pytest.mark.parametrize("tool,inp", [
    ("Grep", {"pattern": "x", "path": "{verify}"}),
    ("Grep", {"pattern": "x", "path": "{result}"}),
    ("Grep", {"pattern": "x", "path": "{result}/stage-1"}),
    ("Grep", {"pattern": "x", "path": "{ws}"}),
    ("Grep", {"pattern": "x", "path": "{ws}/kickoff"}),
    ("Grep", {"pattern": "x", "path": "{ws}/tmp"}),
    ("Glob", {"pattern": "**/*.py", "path": "{result}"}),
    ("Glob", {"pattern": "../../result/stage-1/verify/*.py"}),
    ("Glob", {"pattern": "{verify}/*.py"}),
    ("LS", {"path": "{verify}"}),
    ("LS", {"path": "{ws}/private/examiner"}),
])
def test_rf1_engineer_search_that_would_reach_denied_files_is_denied(ws, tool, inp):
    w, cfg = ws
    _mk(w / "result" / "stage-1" / "verify" / "t.py")
    _mk(w / "result" / "stage-1" / "src" / "app.py")
    clone = w / "tmp" / "clone"
    (clone / ".git").mkdir(parents=True)
    _mk(clone / "stage-1" / "verify" / "t.py")
    _mk(w / "kickoff" / "track" / "test" / "test_a.py")
    _mk(w / "private" / "examiner" / "stage-1" / "t.py")
    fill = {"ws": str(w), "result": str(w / "result"), "verify": str(w / "result" / "stage-1" / "verify")}
    inp = {k: v.format(**fill) for k, v in inp.items()}
    assert not guard.decide("engineer", ev(tool, w/"seats"/"engineer", **inp), cfg)[0], inp


@pytest.mark.parametrize("tool,inp", [
    ("Grep", {"pattern": "x", "path": "{ws}/private"}),
    ("Glob", {"pattern": "**/*.py", "path": "{ws}/private"}),
    ("LS", {"path": "{ws}/private"}),
    ("Grep", {"pattern": "token", "path": "{home}"}),
    ("Grep", {"pattern": "token", "path": "{users}"}),              # .claude two levels down
    ("Glob", {"pattern": "**/*.json", "path": "{users}"}),
    ("Grep", {"pattern": "key", "path": "{users}/other"}),          # **/.claude-seats/**
    ("Grep", {"pattern": "x", "path": "{users}/dotfiles"}),         # a git repo outside the workspace
])
def test_search_above_a_closed_location_is_denied(ws, tmp_path, tool, inp):
    """Absolute-style rules (**/private/examiner/**, **/.claude/**, **/.claude-seats/**, **/secrets.env)
    also close every folder above them, as far as SCAN_DEPTH levels down."""
    w, cfg = ws
    _mk(w / "private" / "examiner" / "stage-1" / "t.py")
    users = tmp_path / "users"
    _mk(users / "me" / ".claude" / ".credentials.json")
    _mk(users / "other" / ".claude-seats" / "engineer" / "settings.json")
    (users / "dotfiles" / ".git").mkdir(parents=True)
    _mk(users / "dotfiles" / ".claude" / "settings.json")
    inp = {k: v.format(ws=w, home=users / "me", users=users) for k, v in inp.items()}
    assert not guard.decide("engineer", ev(tool, w/"seats"/"engineer", **inp), cfg)[0], inp


@pytest.mark.parametrize("seat", ALL_SEATS)
def test_search_finds_secrets_env_below_a_folder(ws, tmp_path, seat):
    w, cfg = ws
    _mk(tmp_path / "proj" / "deploy" / "secrets.env")
    assert not guard.decide(seat, ev("Grep", home(w, seat), pattern="x", path=str(tmp_path / "proj")), cfg)[0]
    assert guard.decide(seat, ev("Grep", home(w, seat), pattern="x", path=str(tmp_path / "proj" / "src")), cfg)[0]


def test_ordinary_searches_stay_allowed_with_hook_settings_in_every_checkout(ws):
    """Every checkout holds its seat's hook settings in .claude/: that folder is not a reason to deny a
    search over the checkout, the seats folder or a stage folder."""
    w, cfg = ws
    for seat in ALL_SEATS:
        _mk(home(w, seat) / ".claude" / "settings.local.json", "{}")
        _mk(home(w, seat) / "stage-1" / "src" / "app.py")
    for seat in IMPLEMENTERS:
        for inp in ({"pattern": "x"}, {"pattern": "x", "path": "stage-1"}, {"pattern": "x", "path": str(w / "seats")}):
            ok, why = guard.decide(seat, ev("Grep", home(w, seat), **inp), cfg)
            assert ok, (seat, inp, why)
        assert guard.decide(seat, ev("Glob", home(w, seat), pattern="**/*.py"), cfg)[0]
    for inp in ({"pattern": "x"}, {"pattern": "x", "path": "stage-1"}, {"pattern": "x", "path": "stage-1/src"}):
        ok, why = guard.decide("lead", ev("Grep", w / "result", **inp), cfg)
        assert ok, (inp, why)
    # the folder itself stays closed
    assert not guard.decide("engineer", ev("Grep", home(w, "engineer"), pattern="x", path=".claude"), cfg)[0]


def test_closed_location_walk_has_no_depth_limit(ws, tmp_path):
    """The walk goes as deep as the tree does (within its budget): a closed location five levels down
    still closes the folder, and a deep ordinary checkout stays searchable."""
    w, cfg = ws
    _mk(tmp_path / "deep" / "a" / "b" / "c" / "d" / ".claude-seats" / "engineer" / "settings.json")
    assert not guard.decide("engineer", ev("Grep", w/"seats"/"engineer", pattern="x", path=str(tmp_path / "deep")), cfg)[0]
    e = w / "seats" / "engineer"
    _mk(e / ".claude" / "settings.local.json", "{}")
    _mk(e / "stage-1" / "src" / "pkg" / "sub" / "deeper" / "deepest" / "mod.py")
    _mk(e / "stage-1" / "node_modules" / "lib" / ".claude" / "x.json")  # never descended into
    ok, why = guard.decide("engineer", ev("Grep", e, pattern="x"), cfg)
    assert ok, why


def test_closed_location_walk_fails_closed_past_its_depth(ws, monkeypatch):
    w, cfg = ws
    _mk(w / "tmp" / "tree" / "a" / "b" / "c" / "f.txt")
    monkeypatch.setattr(guard, "SCAN_WALK_DEPTH", 2)
    ok, why = guard.decide("engineer", ev("Grep", w/"seats"/"engineer", pattern="x", path=str(w / "tmp" / "tree")), cfg)
    assert not ok and "more entries than the guard checks" in why
    monkeypatch.setattr(guard, "SCAN_WALK_DEPTH", 64)
    assert guard.decide("engineer", ev("Grep", w/"seats"/"engineer", pattern="x", path=str(w / "tmp" / "tree")), cfg)[0]


def test_known_closed_locations_deny_without_walking(ws, tmp_path, monkeypatch):
    """A folder above a location the rules name outright (the operator's ~/.claude-seats, ~/.claude, the
    workspace's private/examiner) is denied at once, however large: no walk is needed to find it."""
    w, cfg = ws
    cfg["holdout"] = []  # so the closed locations, not the holdout, are what close these folders
    home_dir = tmp_path / "users" / "me"
    _mk(home_dir / ".claude-seats" / "engineer" / "settings.json")
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setattr(guard, "SCAN_TOTAL", 0)  # any walk would end in @too-wide
    for folder in (tmp_path / "users", tmp_path):
        ok, why = guard.decide("engineer", ev("Grep", w/"seats"/"engineer", pattern="x", path=str(folder)), cfg)
        assert not ok and "credential and seat-profile" in why, (folder, why)
    for seat in ("lead",) + IMPLEMENTERS:
        ok, why = guard.decide(seat, ev("Grep", home(w, seat), pattern="x", path=str(w)), cfg)
        assert not ok and "private folder" in why, (seat, why)
    monkeypatch.setattr(guard, "SCAN_TOTAL", 20000)
    _mk(w / "seats" / "examiner" / "stage-1" / "verify" / "t.py")
    assert guard.decide("examiner", ev("Grep", w/"seats"/"examiner", pattern="x", path=str(w / "private")), cfg)[0]
    assert guard.decide("engineer", ev("Grep", w/"seats"/"engineer", pattern="x", path=str(home_dir / "projects")), cfg)[0]


def test_search_of_a_folder_too_large_to_check_is_denied(ws, monkeypatch):
    w, cfg = ws
    for n in range(30):
        _mk(w / "tmp" / "big" / f"d{n}" / "f.txt")
    monkeypatch.setattr(guard, "SCAN_TOTAL", 40)
    ok, why = guard.decide("engineer", ev("Grep", w/"seats"/"engineer", pattern="x", path=str(w / "tmp" / "big")), cfg)
    assert not ok and "narrower folder" in why
    monkeypatch.setattr(guard, "SCAN_TOTAL", 1000)
    assert guard.decide("engineer", ev("Grep", w/"seats"/"engineer", pattern="x", path=str(w / "tmp" / "big")), cfg)[0]


@pytest.mark.parametrize("tool,inp", [
    ("Grep", {"pattern": "x"}),
    ("Glob", {"pattern": "**/*.py"}),
    ("Grep", {"pattern": "x", "path": "stage-1"}),
    ("Grep", {"pattern": "x", "path": "{result}/stage-1/src"}),
    ("Grep", {"pattern": "x", "path": "{ws}/seats"}),
    ("Grep", {"pattern": "x", "path": "{ws}/instruments"}),
])
def test_rf1_engineer_ordinary_searches_allowed(ws, tool, inp):
    w, cfg = ws
    _mk(w / "result" / "stage-1" / "verify" / "t.py")
    _mk(w / "result" / "stage-1" / "src" / "app.py")
    _mk(w / "seats" / "engineer" / "stage-1" / "src" / "app.py")
    _mk(w / "instruments" / "sim.py")
    fill = {"ws": str(w), "result": str(w / "result")}
    inp = {k: v.format(**fill) for k, v in inp.items()}
    ok, why = guard.decide("engineer", ev(tool, w/"seats"/"engineer", **inp), cfg)
    assert ok, (inp, why)


def test_rf1_examiner_searches_its_sparse_checkout_but_not_the_full_one(ws):
    w, cfg = ws
    o = _examiner_checkout(w)
    _mk(w / "result" / "stage-1" / "src" / "app.py")
    assert guard.decide("examiner", ev("Grep", o, pattern="x"), cfg)[0]
    assert guard.decide("examiner", ev("Read", o, file_path="stage-1/verify/model.py"), cfg)[0]
    assert not guard.decide("examiner", ev("Grep", o, pattern="x", path=str(w / "result")), cfg)[0]
    assert not guard.decide("examiner", ev("Read", o, file_path="../../result/stage-1/src/app.py"), cfg)[0]


def test_rf1_lead_searches_its_checkout_but_not_the_whole_workspace(ws):
    w, cfg = ws
    _mk(w / "result" / "stage-1" / "verify" / "t.py")
    _mk(w / "kickoff" / "track" / "test" / "test_a.py")
    assert guard.decide("lead", ev("Grep", w / "result", pattern="x"), cfg)[0]
    assert not guard.decide("lead", ev("Grep", w / "result", pattern="x", path=str(w)), cfg)[0]  # holdout inside


# --- Review Focus 2: commands that reach a denied area by string -----------

IMPLEMENTER_DENIED_COMMANDS = [
    "cat ../result/stage-1/verify/t.py",
    "cat ..\\result\\stage-1\\verify\\t.py",
    "Get-Content C:\\ws\\result\\stage-1\\verify\\t.py",
    "git show main:stage-1/verify/x",
    "git show main:stage-1\\verify\\x",
    "ls stage-2/verify/",
    "cp -r ../../result/stage-1/verify/ ../tmp/v",
    "python -m harness check .",
    "PYTHONUTF8=1 py harness_win.py run --stage 1",
]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("seat", IMPLEMENTERS)
@pytest.mark.parametrize("cmd", IMPLEMENTER_DENIED_COMMANDS)
def test_rf2_implementer_commands_reaching_verification_denied(ws, cmd, seat, tool):
    w, cfg = ws
    assert not guard.decide(seat, ev(tool, home(w, seat), command=cmd), cfg)[0]


@windows_only
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_rf2_implementer_command_naming_holdout_denied_in_every_spelling(ws, spelling):
    w, cfg = ws
    path = _spellings(w / "kickoff" / "track" / "test" / "test_a.py")[spelling]
    for cmd in (f"cat {path}", f'type "{path}"', f"py -m pytest '{path}' -q"):
        assert not guard.decide("engineer", ev("Bash", w/"seats"/"engineer", command=cmd), cfg)[0], cmd


@pytest.mark.parametrize("cmd", ["cat ../../kickoff/track/test/test_a.py",
                                 "Get-ChildItem ..\\..\\kickoff\\track\\test -Recurse",
                                 "grep -r assert ../../KICKOFF/Track/Test/"])
def test_rf2_implementer_command_naming_holdout_relatively_denied(ws, cmd):
    w, cfg = ws
    assert not guard.decide("engineer", ev("Bash", w/"seats"/"engineer", command=cmd), cfg)[0]


@pytest.mark.parametrize("cmd", [
    "git status", "git merge main", "git log --oneline -5", "py -3.14 -m pytest stage-1/tests -q",
    "docker build -t engineer-app stage-1", "docker rm -f engineer-app", "ls stage-1/src",
    "git commit -m '[WI-3] verify input lengths (C1.4)'", "npm test --prefix stage-1",
])
def test_rf2_ordinary_implementer_commands_allowed(ws, cmd):
    w, cfg = ws
    ok, why = guard.decide("engineer", ev("Bash", w/"seats"/"engineer", command=cmd), cfg)
    assert ok, why


def test_rf2_examiner_may_name_verify_and_run_the_harness_but_not_open_the_holdout(ws):
    w, cfg = ws
    for cmd in ("cat stage-1/verify/t.py", "python -m harness check .", "py factory/setup/harness_win.py run"):
        assert guard.decide("examiner", ev("Bash", w/"seats"/"examiner", command=cmd), cfg)[0], cmd
    holdout = w / "kickoff" / "track" / "test" / "test_a.py"
    assert not guard.decide("examiner", ev("Bash", w/"seats"/"examiner", command=f"cat {holdout}"), cfg)[0]
    assert not guard.decide("examiner", ev("Read", w/"seats"/"examiner", file_path=str(holdout)), cfg)[0]


@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("cmd", ["git push", "GIT PUSH origin main", "git filter-repo --force",
                                 "git reset --hard origin/main", "jam.exe ask x", "type C:\\Users\\me\\.git-credentials",
                                 "cat ~/.config/opencode/venice.key", "dir C:\\Users\\me\\.claude-seats",
                                 "type C:\\\\Users\\\\me\\\\.config\\\\opencode\\\\opencode.json"])
def test_rf2_common_commands_denied_for_every_seat_and_shell(ws, seat, cmd):
    w, cfg = ws
    for tool in ("Bash", "PowerShell"):
        assert not guard.decide(seat, ev(tool, home(w, seat), command=cmd), cfg)[0]


# --- Review Focus 3: malformed input, unknown tools, broken setup ----------

def _run_cli(cfgp, stdin, *extra):
    args = [sys.executable, guard.__file__, *extra] if extra else \
           [sys.executable, guard.__file__, "--seat", "engineer", "--config", str(cfgp)]
    data = stdin if isinstance(stdin, bytes) else stdin.encode("utf-8")
    return subprocess.run(args, input=data, capture_output=True, timeout=60)


MALFORMED = [
    "", "   ", "not json", "{", "[]", "null", '"text"', "42",
    '{"tool_name": 5, "tool_input": []}',
    '{"tool_name": "Write", "tool_input": "x"}',
    '{"tool_name": "Write", "tool_input": {"file_path": 123}}',
    '{"tool_name": "Read", "tool_input": {"file_path": null}, "cwd": 7}',
    '{"tool_name": "Bash", "tool_input": {"command": ["git", "push"]}}',
    '{"tool_name": "SomeFutureTool", "tool_input": {"file_path": "stage-1/verify/t.py"}}',
    '{"tool_input": {"file_path": "stage-1/verify/t.py"}}',
]


@pytest.mark.parametrize("stdin", MALFORMED)
def test_rf3_malformed_or_unknown_input_allows_quietly(ws, tmp_path, stdin):
    w, cfg = ws
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    out = _run_cli(cfgp, stdin)
    assert out.returncode == 0 and out.stdout.strip() == b"", out


def test_rf3_undecodable_bytes_allow(ws, tmp_path):
    w, cfg = ws
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    out = _run_cli(cfgp, b"\xff\xfe\x00{garbage")
    assert out.returncode == 0 and out.stdout.strip() == b""


def test_rf3_parse_error_is_logged(ws, tmp_path):
    w, cfg = ws
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    _run_cli(cfgp, "not json")
    lines = [json.loads(x) for x in Path(cfg["log"]).read_text().splitlines()]
    assert lines[-1]["rule"] == "parse-error" and lines[-1]["seat"] == "engineer"


@pytest.mark.parametrize("setup", ["missing-config", "corrupt-config", "no-arguments", "unknown-flag"])
def test_rf3_broken_setup_never_breaks_the_turn(ws, tmp_path, setup):
    w, cfg = ws
    e = json.dumps(ev("Bash", w/"result", command="git push"))
    if setup == "missing-config":
        out = _run_cli(None, e, "--seat", "engineer", "--config", str(tmp_path / "nope.json"))
    elif setup == "corrupt-config":
        bad = tmp_path / "bad.json"; bad.write_text("{ not json")
        out = _run_cli(None, e, "--seat", "engineer", "--config", str(bad))
    elif setup == "no-arguments":
        out = subprocess.run([sys.executable, guard.__file__], input=e.encode(), capture_output=True, timeout=60)
    else:
        out = _run_cli(None, e, "--seat", "engineer", "--config", "x", "--bogus")
    assert out.returncode == 0 and out.stdout.strip() == b""


def test_rf3_log_directory_created_and_unwritable_log_still_denies(ws, tmp_path):
    w, cfg = ws
    e = json.dumps(ev("Bash", w/"result", command="git push"))
    cfg["log"] = str(w / "logs" / "nested" / "guard.jsonl")
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    out = _run_cli(cfgp, e)
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert json.loads(Path(cfg["log"]).read_text().splitlines()[-1])["rule"].startswith("deny_command")
    cfg["log"] = str(w)  # a directory: appending fails
    cfgp.write_text(json.dumps(cfg))
    out = _run_cli(cfgp, e)
    assert out.returncode == 0
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_rf3_cli_deny_output_shape_and_log_fields(ws, tmp_path):
    w, cfg = ws
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    out = _run_cli(cfgp, json.dumps(ev("Read", w/"seats"/"engineer", file_path="../../result/stage-1/verify/тест.py")))
    body = json.loads(out.stdout)
    assert set(body) == {"hookSpecificOutput"}
    hso = body["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse" and hso["permissionDecision"] == "deny"
    assert hso["permissionDecisionReason"]
    entry = json.loads(Path(cfg["log"]).read_text(encoding="utf-8").splitlines()[-1])
    assert {"ts", "seat", "tool", "target", "rule"} <= set(entry)
    assert entry["seat"] == "engineer" and entry["tool"] == "Read" and "verify" in entry["target"]


def test_rf3_cli_allow_prints_nothing(ws, tmp_path):
    w, cfg = ws
    cfgp = tmp_path / "roles.json"; cfgp.write_text(json.dumps(cfg))
    out = _run_cli(cfgp, json.dumps(ev("Write", w/"seats"/"engineer", file_path="stage-1/src/app.py")))
    assert out.returncode == 0 and out.stdout.strip() == b""


@pytest.mark.parametrize("event", [{}, {"tool_name": None}, {"tool_name": "Read", "tool_input": None},
                                   {"tool_name": "Edit", "tool_input": {"file_path": ""}},
                                   {"tool_name": "Grep", "tool_input": {"pattern": "x"}}])
def test_rf3_decide_tolerates_sparse_events(ws, event):
    w, cfg = ws
    ok, _ = guard.decide("engineer", event, cfg)
    assert ok


def test_rf3_unknown_seat_still_gets_common_rules(ws):
    w, cfg = ws
    assert not guard.decide("intruder", ev("Bash", w/"result", command="git push"), cfg)[0]
    assert not guard.decide("intruder", ev("AskUserQuestion", w/"result"), cfg)[0]


def test_rf3_every_rule_compiles(ws):
    """A rule that fails to compile is skipped at run time (the guard never breaks a turn), so it would
    silently stop denying anything: catch it here instead."""
    import re
    _w, cfg = ws
    rules = list(cfg["common"]["deny_command"])
    for role in cfg["roles"].values():
        rules += role.get("deny_command", [])
    for rule in rules:
        if rule != "@holdout":
            re.compile(rule, re.IGNORECASE)
    assert set(cfg["roles"]) == {"lead", "engineer", "optimizer", "designer", "examiner"}


# --- tools, reasons, and the guard's own files -------------------------------

@pytest.mark.parametrize("tool", ["AskUserQuestion", "mcp__jam__AskUserQuestion", "mcp__other__AskUserQuestion",
                                  "EnterPlanMode", "ExitPlanMode"])
def test_operator_facing_tools_denied_for_every_seat(ws, tool):
    w, cfg = ws
    for seat in ALL_SEATS:
        ok, why = guard.decide(seat, ev(tool, home(w, seat)), cfg)
        assert not ok and "operator" in why


@pytest.mark.parametrize("tool,key", [("Write", "file_path"), ("Edit", "file_path"), ("MultiEdit", "file_path"),
                                      ("NotebookEdit", "notebook_path")])
def test_every_write_tool_is_guarded(ws, tool, key):
    w, cfg = ws
    assert not guard.decide("engineer", ev(tool, w/"seats"/"engineer", **{key: "stage-1/verify/t.ipynb"}), cfg)[0]


def test_reasons_name_the_boundary_and_the_owner(ws):
    w, cfg = ws
    b = w / "seats" / "engineer"
    ex = w / "seats" / "examiner"
    clone = str(w / "tmp" / "clone-x").replace("\\", "/")
    _, why = guard.decide("engineer", ev("Read", b, file_path="../../result/stage-1/verify/t.py"), cfg)
    assert why.startswith("Engineer may not read verification suites (stage-*/verify/**)") and "Lead" in why
    _, why = guard.decide("designer", ev("Edit", b, file_path="stage-1/verify/t.py"), cfg)
    assert why.startswith("Designer may not edit verification suites") and "Lead" in why
    _, why = guard.decide("optimizer", ev("Read", b, file_path=str(w / "private" / "examiner" / "t.py")), cfg)
    assert why.startswith("Optimizer may not read the Examiner's private folder")
    _, why = guard.decide("engineer", ev("Read", b, file_path="evidence/stage-1/jury/t.py"), cfg)
    assert why.startswith("Engineer may not read the sealed jury")
    _, why = guard.decide("engineer", ev("Write", b, file_path="evidence/stage-1/seal.json"), cfg)
    assert why.startswith("Engineer may not edit the jury's seal and gate") and "Examiner" in why
    _, why = guard.decide("examiner", ev("Edit", w/"result", file_path="stage-1/src/app.py"), cfg)
    assert why.startswith("Examiner may not edit implementation files") and "finding" in why
    _, why = guard.decide("examiner", ev("Write", ex, file_path=str(w / "tmp" / "notes.md")), cfg)
    assert why.startswith("Examiner may write only") and "finding" in why
    _, why = guard.decide("lead", ev("Edit", w/"result", file_path="stage-1/src/app.py"), cfg)
    assert why.startswith("Lead may not edit") and "work item" in why
    _, why = guard.decide("examiner", ev("Read", w/"result", file_path="stage-1/src/app.py"), cfg)
    assert why.startswith("Examiner may not read implementation files") and "blind" in why
    _, why = guard.decide("engineer", ev("Write", b, file_path="factory/roles.json"), cfg)
    assert "frozen" in why
    _, why = guard.decide("engineer", ev("Write", b, file_path=str(w / "instruments" / "sim.py")), cfg)
    assert why.startswith("Engineer may not edit the shared instruments")
    _, why = guard.decide("lead", ev("Write", w/"result", file_path=".claude/settings.local.json"), cfg)
    assert "credential and seat-profile" in why
    _, why = guard.decide("engineer", ev("Bash", b, command="git push"), cfg)
    assert why.startswith("Engineer may not run this command") and "history" in why
    _, why = guard.decide("engineer", ev("Bash", b, command="cat ../../kickoff/track/test/test_a.py"), cfg)
    assert "external acceptance tests" in why and "Examiner" in why
    _, why = guard.decide("engineer", ev("Bash", b, command="git show HEAD"), cfg)
    assert "repository history" in why
    _, why = guard.decide("engineer", ev("Bash", b, command="python factory/tools/accept_check.py --stage 1"), cfg)
    assert "acceptance gate" in why and "Examiner" in why
    _, why = guard.decide("examiner", ev("Bash", ex, command=f"cat {clone}/stage-1/app.py"), cfg)
    assert "reads product code" in why
    _, why = guard.decide("lead", ev("Bash", w/"result", command="cat evidence/stage-1/jury/t.py"), cfg)
    assert "sealed jury" in why
    _, why = guard.decide("designer", ev("Bash", b, command="band room send x hi"), cfg)
    assert "administers the room" in why and "Lead" in why
    for seat in ALL_SEATS:  # no reason names a seat of the old set
        for tool, inp in (("Read", {"file_path": "stage-1/verify/t.py"}), ("Write", {"file_path": "stage-1/app.py"}),
                          ("Bash", {"command": "git push"})):
            _, why = guard.decide(seat, ev(tool, home(w, seat), **inp), cfg)
            assert not any(old in why for old in ("Foreman", "Auditor", "Oracle", "Builder", "Stylist")), why


def test_unreadable_locations_are_unwritable(ws):
    w, cfg = ws
    b = w / "seats" / "engineer"
    assert not guard.decide("engineer", ev("Write", b, file_path="../../kickoff/track/test/test_a.py"), cfg)[0]
    assert not guard.decide("engineer", ev("Write", b, file_path=".claude/settings.local.json"), cfg)[0]
    assert not guard.decide("lead", ev("Edit", w/"result", file_path=".claude/settings.local.json"), cfg)[0]


def test_guard_files_are_protected(ws, tmp_path):
    w, cfg = ws
    for seat in ("lead", "engineer"):  # seats with no allow_write_only list of their own
        ok, why = guard.decide(seat, ev("Write", w/"result", file_path=cfg["log"]), cfg)
        assert not ok and "guard" in why
    cfgp = w / "guard" / "roles.json"
    ok, why = guard.decide("lead", ev("Edit", w/"result", file_path=str(cfgp)), cfg, protect=[str(cfgp)])
    assert not ok and "guard" in why
    assert not guard.decide("examiner", ev("Bash", w/"result", command=f"echo x >> {cfg['log']}"), cfg)[0]
    roles = Path(guard.__file__).parent / "roles.json"
    assert not guard.decide("examiner", ev("Bash", w/"result", command=f"echo {{}} > {roles}"), cfg)[0]
    assert not guard.decide("examiner", ev("Bash", w/"result",
                                           command=f"sed -i d {str(roles).replace(chr(92), '/')}"), cfg)[0]
