"""Cross-check app/versions.py against the instrument's own version rules (world_2.order).

For each ecosystem, random texts over the ecosystem's alphabet (most invalid, many valid):
  - validity must agree: versions.is_version == (world_2.order does not raise);
  - for every pair of valid texts, the sign of key comparison must agree.

Usage (from the repo root):
    python evidence/designer/stage-2/crosscheck_versions.py [--texts 3000] [--seed 7]
"""
import argparse
import itertools
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "stage-2"))
sys.path.insert(0, "C:/ws/instruments")

from app import versions  # noqa: E402
import world_2  # noqa: E402

PIECES = {
    "plain": ["0", "1", "2", "9", "10", "01", "999999999", "1000000000", ".", ".", "-", "a"],
    "wren": ["0", "1", "2", "10", "01", ".", ".", "-", "+", "alpha", "beta", "rc", "a", "A", "-1", "x"],
    "heron": ["0", "1", "2", "10", "01", ".", ".", "!", "a", "b", "rc", ".post", ".dev", "post", "c"],
    "crane": ["0", "1", "2", "10", "01", "0000000001", ".", "~", "+", "-", ":", "a", "Z", "rc", "_"],
}
SEEDED = {
    "plain": lambda r: ".".join(str(r.choice([0, 1, 2, 10])) for _ in range(3)),
    "wren": lambda r: ".".join(str(r.choice([0, 1, 2])) for _ in range(3))
    + (("-" + ".".join(r.choice(["alpha", "1", "0", "beta", "a-b", "10", "B"]) for _ in range(r.randint(1, 3))))
       if r.random() < 0.7 else "")
    + (("+" + r.choice(["b1", "x.y"])) if r.random() < 0.2 else ""),
    "crane": lambda r: (f"{r.choice([0, 1])}:" if r.random() < 0.2 else "")
    + r.choice("0123456789") + "".join(r.choice("0019.+~aZ") for _ in range(r.randint(0, 5)))
    + (("-" + "".join(r.choice("0019.+~aZ") for _ in range(r.randint(1, 4)))) if r.random() < 0.5 else ""),
}


def heron_seeded(r):
    text = (f"{r.choice([0, 1])}!" if r.random() < 0.2 else "")
    text += ".".join(str(r.choice([0, 0, 1, 2])) for _ in range(r.randint(1, 5)))
    suffix = r.choice(["", "", "a", "b", "rc", ".post", ".dev"])
    return text + (suffix + str(r.choice([0, 1, 10])) if suffix else "")


SEEDED["heron"] = heron_seeded


def instrument_valid(eco, text):
    try:
        world_2.order(eco, text)
        return True
    except ValueError:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--texts", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    r = random.Random(args.seed)
    report = {}
    failures = []
    for eco in versions.ECOSYSTEMS:
        texts = set()
        while len(texts) < args.texts:
            if r.random() < 0.5:
                texts.add("".join(r.choice(PIECES[eco]) for _ in range(r.randint(1, 8))))
            else:
                texts.add(SEEDED[eco](r))
        texts.add("1" * 64)
        texts.add("1" * 65)
        valid = []
        for text in sorted(texts):
            mine, theirs = versions.is_version(eco, text), instrument_valid(eco, text)
            if mine != theirs:
                failures.append({"eco": eco, "text": text, "mine": mine, "instrument": theirs})
            if mine and theirs:
                valid.append(text)
        valid = valid[:900]
        pairs = 0
        for a, b in itertools.product(valid, repeat=2):
            ka, kb = versions.key(eco, a), versions.key(eco, b)
            oa, ob = world_2.order(eco, a), world_2.order(eco, b)
            if ((ka > kb) - (ka < kb)) != ((oa > ob) - (oa < ob)):
                failures.append({"eco": eco, "a": a, "b": b})
            pairs += 1
        report[eco] = {"texts": len(texts), "valid": len(valid), "pairs": pairs}
    print(json.dumps({"report": report, "failures": failures[:20], "failure_count": len(failures)}, indent=1))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
