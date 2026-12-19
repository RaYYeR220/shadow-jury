"""Play seeded world_1 quarters against a running service; print loss, calls, slowest answer.

usage: play.py <base_url> <seed> [largest]
"""
import sys
import time

sys.path.insert(0, "C:/ws/instruments")
import world_1  # noqa: E402

base, seed = sys.argv[1], int(sys.argv[2])
sizes = world_1.largest() if "largest" in sys.argv[3:] else {}
quarter = world_1.make_quarter(seed, **sizes)
service = world_1.Http(base)
started = time.monotonic()
world = world_1.World(quarter, service)
world.play()
world.audit(world) if hasattr(world, "audit") else world_1.audit(world)
print(f"seed={seed} sizes={sizes or 'default'} loss={world.result.loss} days={world.result.days} "
      f"calls={service.calls} slowest={service.slowest:.3f}s wall={time.monotonic() - started:.1f}s")
