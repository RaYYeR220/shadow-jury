import sys
seed=int(sys.argv[1]); sys.argv=[sys.argv[0]]
import lab, policy as P, world_1
q = world_1.make_quarter(seed)
base = P.POLICIES["h7new_g2"]
acc={"noclose":0,"closable_win":0,"closable_nowin":0,"chosen":0}
def dec(view):
    plan = base(view)
    chosen={(d,p) for d,p,v in plan}
    for (d,a),e in view.open.items():
        dep=view.deployments[d]; adv=view.advisories[a]
        w=P.weight(dep["criticality"],adv["severity"],adv["exploited_day"],e["fix_by"],view.day)
        r=dep["packages"].get(e["package"])
        if not any(not P.inside(v,adv["ranges"]) for v in P.newer(view,e["package"],r)):
            acc["noclose"]+=w
        elif (d,e["package"]) in chosen: acc["chosen"]+=w
        elif P.windowed(dep,view.day): acc["closable_win"]+=w
        else: acc["closable_nowin"]+=w
    return plan
f=lab.Fake(dec); w=world_1.World(q,f); w.play()
print(w.result.loss, acc)
