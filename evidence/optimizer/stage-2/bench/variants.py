"""Lab-only variants of the product planner: `lab2.py --policies reference cand=variants:candidate
pair=variants:pair ...`. Each policy name sets the planner's module switches, then plans."""
from app import planner

SETTINGS = {
    "candidate": {},
    "pair": {"GROUP_VALUE": False},                  # idea B: a slot is worth its best pair
    "rankpref": {"PREF": "rank"},
    "nofree": {"FREE_RIDE": False},
    "t14": {"TARGET_DAYS": 14},
    "t60": {"TARGET_DAYS": 60},
    "r5": {"RANK_DAYS": 5},
    "r10": {"RANK_DAYS": 10},
    "g0": {"GAP_POWER": 0.0},
    "g5": {"GAP_POWER": 0.5},
}
DEFAULTS = {k: getattr(planner, k) for k in
            ("GROUP_VALUE", "PREF", "FREE_RIDE", "RANK_DAYS", "GAP_POWER", "TARGET_DAYS")}


def set_order(order):
    planner.set_order(order)


def make_plan(day, slots, *, policy, **kw):
    for k, v in DEFAULTS.items():
        setattr(planner, k, v)
    for k, v in SETTINGS[policy].items():
        setattr(planner, k, v)
    out = planner.make_plan(day, slots, policy="candidate", **kw)
    for k, v in DEFAULTS.items():
        setattr(planner, k, v)
    return out
