"""Ruling R-13: integrity of the jury's files at a candidate, run as a gate step on the gate's clone.

    python integrity_check.py --clone DIR --sha SHA --stage N --examiner EMAIL --out RESULT.json

(i)  Every commit not authored by the Examiner that `git log --full-history` lists for
     evidence/stage-<n>/gate.json or seal.json is a merge commit, and its blob of that file equals
     the blob in one of its parents (it introduced no content).
(ii) gate.json and seal.json at SHA are byte-identical to the Examiner's latest commit of each
     (the newest commit authored by the Examiner that touches the file).
"""
import argparse
import json
import subprocess
import sys


def git(clone, *args):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=clone, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    return r.returncode, r.stdout.strip()


def blob(clone, commit, path):
    code, out = git(clone, "rev-parse", "--verify", "--quiet", f"{commit}:{path}")
    return out if code == 0 and out else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clone", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--stage", type=int, required=True)
    ap.add_argument("--examiner", default="examiner@shadowjury.local")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    me = a.examiner.lower()
    res = {"sha": a.sha, "files": {}, "problems": []}
    for name in ("gate.json", "seal.json"):
        path = f"evidence/stage-{a.stage}/{name}"
        entry = {"path": path, "commits": []}
        _, out = git(a.clone, "--literal-pathspecs", "log", "--full-history", "--format=%H %P|%ae", a.sha, "--", path)
        examiner_commits = []
        for line in out.splitlines():
            ids, _, email = line.partition("|")
            parts = ids.split()
            commit, parents = parts[0], parts[1:]
            row = {"commit": commit, "author": email, "parents": parents}
            if email.strip().lower() == me:
                examiner_commits.append(commit)
                row["check"] = "examiner"
            else:
                mine = blob(a.clone, commit, path)
                parent_blobs = [blob(a.clone, p, path) for p in parents]
                if len(parents) < 2:
                    row["check"] = "FAIL: not a merge"
                    res["problems"].append(f"(i) {commit[:12]} by {email} changes {path} and is not a merge")
                elif mine not in parent_blobs:
                    row["check"] = "FAIL: merge introduced content"
                    res["problems"].append(f"(i) merge {commit[:12]} by {email} has a {path} matching no parent")
                else:
                    row["check"] = "ok: merge carries a parent's blob"
            entry["commits"].append(row)
        # (ii) the newest examiner commit in the listing order (git log lists newest first)
        if not examiner_commits:
            res["problems"].append(f"(ii) no Examiner commit of {path} in the history of {a.sha[:12]}")
        else:
            latest = examiner_commits[0]
            at_sha, at_mine = blob(a.clone, a.sha, path), blob(a.clone, latest, path)
            entry["examiner_latest"] = latest
            entry["identical"] = at_sha is not None and at_sha == at_mine
            if not entry["identical"]:
                res["problems"].append(f"(ii) {path} at {a.sha[:12]} differs from the Examiner's latest commit "
                                       f"{latest[:12]}")
        res["files"][name] = entry
    res["ok"] = not res["problems"]
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2)
    for p in res["problems"]:
        print("FAIL", p)
    print(json.dumps({"ok": res["ok"], "problems": len(res["problems"]),
                      "listed": {k: len(v["commits"]) for k, v in res["files"].items()}}))
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
