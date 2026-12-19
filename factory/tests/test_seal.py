import json
import subprocess
import sys
from pathlib import Path

import pytest

from factory.tools import seal

SEAL = Path(seal.__file__)


def cli(*args):
    return subprocess.run([sys.executable, str(SEAL), *map(str, args)], capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)


@pytest.fixture
def suite(tmp_path):
    d = tmp_path / "private" / "suite"
    (d / "cases").mkdir(parents=True)
    (d / "test_a.py").write_text("def test_a():\n    assert True\n")
    (d / "cases" / "one.json").write_text('{"x": 1}\n')
    (d / "__pycache__").mkdir()
    (d / "__pycache__" / "test_a.cpython-312.pyc").write_bytes(b"\0junk")
    (d / ".pytest_cache").mkdir()
    (d / ".pytest_cache" / "README.md").write_text("cache")
    (d / "stray.pyc").write_bytes(b"\0junk")
    return d


def test_make_writes_version_one(suite, tmp_path):
    out = tmp_path / "repo" / "evidence" / "stage-2" / "seal.json"
    r = cli("make", "--dir", suite, "--out", out, "--stage", 2, "--note", "first cut")
    assert r.returncode == 0, r.stdout + r.stderr
    info = json.loads(r.stdout)
    assert info["changed"] is True and info["version"] == 1 and info["files"] == 2
    data = json.loads(out.read_text())
    assert data["stage"] == 2
    v = data["versions"][0]
    assert v["version"] == 1 and v["note"] == "first cut" and v["created_utc"].endswith("Z")
    assert [f["path"] for f in v["files"]] == ["cases/one.json", "test_a.py"]
    assert v["digest"] == seal.digest(v["files"])
    assert b"\r\n" not in out.read_bytes()


def test_make_is_noop_when_unchanged_and_bumps_on_change(suite, tmp_path):
    out = tmp_path / "seal.json"
    assert seal.make(suite, out, 1)["version"] == 1
    again = seal.make(suite, out, 1)
    assert again["changed"] is False and again["version"] == 1
    assert len(json.loads(out.read_text())["versions"]) == 1
    (suite / "test_b.py").write_text("def test_b():\n    pass\n")
    bumped = seal.make(suite, out, 1, note="added b")
    assert bumped["changed"] is True and bumped["version"] == 2
    versions = json.loads(out.read_text())["versions"]
    assert [v["version"] for v in versions] == [1, 2]
    assert versions[0]["digest"] != versions[1]["digest"]


def test_make_refuses_other_stage_and_empty_dir(suite, tmp_path):
    out = tmp_path / "seal.json"
    seal.make(suite, out, 1)
    r = cli("make", "--dir", suite, "--out", out, "--stage", 3)
    assert r.returncode == 2 and "stage 1" in r.stdout
    empty = tmp_path / "empty"
    empty.mkdir()
    r = cli("make", "--dir", empty, "--out", tmp_path / "other.json", "--stage", 1)
    assert r.returncode == 2 and "empty" in r.stdout


def test_make_refuses_suite_inside_the_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=30)
    inside = repo / "suite"
    inside.mkdir()
    (inside / "t.py").write_text("x = 1\n")
    r = cli("make", "--dir", inside, "--out", repo / "evidence" / "seal.json", "--stage", 1)
    assert r.returncode == 2 and "private" in r.stdout


def test_verify_reports_missing_extra_changed(suite, tmp_path):
    out = tmp_path / "seal.json"
    seal.make(suite, out, 1)
    r = cli("verify", "--dir", suite, "--seal", out)
    assert r.returncode == 0, r.stdout
    assert json.loads(r.stdout)["ok"] is True
    (suite / "cases" / "one.json").unlink()
    (suite / "test_a.py").write_text("def test_a():\n    assert False\n")
    (suite / "new.txt").write_text("new\n")
    r = cli("verify", "--dir", suite, "--seal", out)
    assert r.returncode == 1
    res = json.loads(r.stdout)
    assert res["ok"] is False
    assert res["missing"] == ["cases/one.json"]
    assert res["extra"] == ["new.txt"]
    assert res["changed"] == ["test_a.py"]


def test_verify_checks_latest_version_only(suite, tmp_path):
    out = tmp_path / "seal.json"
    seal.make(suite, out, 1)
    original = (suite / "test_a.py").read_text()
    (suite / "test_a.py").write_text(original + "# v2\n")
    seal.make(suite, out, 1)
    assert seal.compare(suite, out)["ok"] is True
    (suite / "test_a.py").write_text(original)
    res = seal.compare(suite, out)
    assert res["ok"] is False and res["version"] == 2 and res["changed"] == ["test_a.py"]


def test_line_endings_do_not_break_the_seal(suite, tmp_path):
    out = tmp_path / "seal.json"
    (suite / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    (suite / "blob.bin").write_bytes(b"\0\r\n")
    seal.make(suite, out, 1)
    (suite / "crlf.txt").write_bytes(b"a\nb\n")
    assert seal.compare(suite, out)["ok"] is True
    (suite / "blob.bin").write_bytes(b"\0\n")
    assert seal.compare(suite, out)["changed"] == ["blob.bin"]


def test_verify_usage_errors(tmp_path):
    r = cli("verify", "--dir", tmp_path, "--seal", tmp_path / "absent.json")
    assert r.returncode == 2 and "not found" in r.stdout


def test_publish_copies_and_reverifies(suite, tmp_path):
    out = tmp_path / "repo" / "evidence" / "stage-1" / "seal.json"
    seal.make(suite, out, 1)
    dest = out.parent / "suite"
    r = cli("publish", "--dir", suite, "--dest", dest)       # seal defaults to <dest>/../seal.json
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.loads(r.stdout)
    assert res["ok"] is True and res["copied"] == 2
    assert (dest / "cases" / "one.json").exists() and not (dest / "stray.pyc").exists()
    assert cli("verify", "--dir", dest, "--seal", out).returncode == 0


def test_publish_refuses_a_drifted_suite_and_cleans_on_request(suite, tmp_path):
    out = tmp_path / "seal.json"
    seal.make(suite, out, 1)
    dest = tmp_path / "published"
    dest.mkdir()
    (dest / "old.txt").write_text("left over\n")
    r = cli("publish", "--dir", suite, "--dest", dest, "--seal", out)
    assert r.returncode == 1 and json.loads(r.stdout)["check"]["extra"] == ["old.txt"]
    r = cli("publish", "--dir", suite, "--dest", dest, "--seal", out, "--clean")
    assert r.returncode == 0 and json.loads(r.stdout)["removed"] == ["old.txt"]
    (suite / "test_a.py").write_text("changed\n")
    r = cli("publish", "--dir", suite, "--dest", tmp_path / "again", "--seal", out)
    assert r.returncode == 1 and "nothing copied" in r.stdout
    assert not (tmp_path / "again").exists()


def _symlink_or_skip(link: Path, target: Path, is_dir: bool = False):
    import os
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"cannot create symlinks here: {e}")


def test_walk_refuses_symlinks_in_the_suite(suite, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n")
    _symlink_or_skip(suite / "link.txt", outside)
    r = cli("make", "--dir", suite, "--out", tmp_path / "seal.json", "--stage", 1)
    assert r.returncode == 2 and "symlink not allowed: link.txt" in r.stdout


def test_publish_never_writes_through_a_file_symlink(suite, tmp_path):
    out = tmp_path / "seal.json"
    seal.make(suite, out, 1)
    outside = tmp_path / "victim.py"
    outside.write_text("untouched\n")
    dest = tmp_path / "published"
    dest.mkdir()
    _symlink_or_skip(dest / "test_a.py", outside)
    res = seal.publish(suite, dest, out)
    assert res["ok"] is True
    assert outside.read_text() == "untouched\n"
    assert not (dest / "test_a.py").is_symlink()
    assert (dest / "test_a.py").read_text() == (suite / "test_a.py").read_text()


def test_publish_refuses_directory_symlinks(suite, tmp_path):
    out = tmp_path / "seal.json"
    seal.make(suite, out, 1)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    dest = tmp_path / "published"
    dest.mkdir()
    _symlink_or_skip(dest / "cases", elsewhere, is_dir=True)
    r = cli("publish", "--dir", suite, "--dest", dest, "--seal", out)
    assert r.returncode == 2 and "directory symlink: cases" in r.stdout
    assert list(elsewhere.iterdir()) == []
    linked_dest = tmp_path / "linked"
    _symlink_or_skip(linked_dest, elsewhere, is_dir=True)
    r = cli("publish", "--dir", suite, "--dest", linked_dest, "--seal", out)
    assert r.returncode == 2 and "destination is a symlink" in r.stdout
    assert list(elsewhere.iterdir()) == []


def test_publish_replaces_hard_links_instead_of_writing_through(suite, tmp_path):
    import os
    out = tmp_path / "seal.json"
    seal.make(suite, out, 1)
    outside = tmp_path / "shared.py"
    outside.write_text("untouched\n")
    dest = tmp_path / "published"
    dest.mkdir()
    try:
        os.link(outside, dest / "test_a.py")
    except OSError as e:
        pytest.skip(f"cannot create hard links here: {e}")
    assert seal.publish(suite, dest, out)["ok"] is True
    assert outside.read_text() == "untouched\n"
    assert (dest / "test_a.py").read_text() == (suite / "test_a.py").read_text()
    assert not [p for p in dest.iterdir() if p.name.startswith(".seal-")]


def test_publish_writes_the_hashed_bytes(suite, tmp_path):
    out = tmp_path / "seal.json"
    (suite / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    seal.make(suite, out, 1)
    dest = tmp_path / "published"
    assert seal.publish(suite, dest, out)["ok"] is True
    assert (dest / "crlf.txt").read_bytes() == b"a\nb\n"
