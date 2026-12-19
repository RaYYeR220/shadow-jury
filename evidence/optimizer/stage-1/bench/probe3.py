"""Loss composition and slot slack per family (lab, candidate h7new_g2)."""
import sys
fam, seed = sys.argv[1], int(sys.argv[2]); sys.argv = [sys.argv[0]]
import lab, policy as P, world_1
s = lab.FAMILIES[fam]
q = world_1.make_quarter(seed, **{k: s[k] for k in ("deployments", "teams", "packages", "advisories")}, days=s["days"])
base = P.POLICIES["h7new_g2"]
acc = {"noclose": 0, "closable_win": 0, "closable_nowin": 0, "chosen": 0}
slack = []
def dec(view):
    plan = base(view)
    slack.append(view.slots - len(plan))
    chosen = {(d, p) for d, p, v in plan}
    for (d, a), e in view.open.items():
        dep = view.deployments[d]; adv = view.advisories[a]
        w = P.weight(dep["criticality"], adv["severity"], adv["exploited_day"], e["fix_by"], view.day)
        r = dep["packages"].get(e["package"])
        if not any(not P.inside(v, adv["ranges"]) for v in P.newer(view, e["package"], r)):
            acc["noclose"] += w
        elif (d, e["package"]) in chosen: acc["chosen"] += w
        elif P.windowed(dep, view.day): acc["closable_win"] += w
        else: acc["closable_nowin"] += w
    return plan
f = lab.Fake(dec); w = world_1.World(q, f); w.play()
print(fam, seed, w.result.loss, acc, "days with spare slots", sum(1 for x in slack if x > 0), "/", len(slack), "spare total", sum(slack))
