# Shadow Jury: a dark factory judged before the judges

Five Claude Code seats and a clock in one Band Desktop room built the **Exposure** service, all four stages,
from one human message. A sealed jury the builders could not see decided every stage: an acceptance suite
registered by hash before the first line of product code, a sealed set of simulated quarters scored with the
event's own formula, and a gate program that has to exit 0 on one exact commit.

| | |
|---|---|
| Video | https://youtu.be/psXI0iGand0 (4:33: the room, a handoff, the result) |
| Team | Shadow Jury (solo) |
| Track | `exposure`, stages 1–4 |
| Stages | **4 / 4**, each closed on the gate's PASS; a fresh clone claims stages 1–4 in `--mode isolated` |
| Human input | **1 message** (the dispatch); 221 seat messages; 0 operator steering, 0 Timekeeper wake-ups |
| Escapes | **0**: the event's shipped checks found nothing the sealed jury had not already found |
| Objective (sealed fresh seeds, event formula) | **43.2 / 55.7 / 50.3 / 49.3**, 0 broken quarters, slowest answer 0.23 s |
| Jury size | 434 / 657 / 725 / 850 sealed tests; response-fault calibration 13/13, 8/9, 11/16, 11/14 caught |
| Time | 12 h 03 min, dispatch to `[FINAL]` |
| Spend | about $204 list-price equivalent, 2.36 M output tokens (`usage.json`, FACTORY.md §7) |

## Read this repository

| Path | What it is |
|---|---|
| `FACTORY.md` | the factory: seats, the sealed jury, how to stand it up, how it caught bad work, time and cost, limits |
| `mandates/` | one mandate per seat (`lead`, `engineer`, `optimizer`, `designer`, `examiner`, `timekeeper`), each opening with its `Harness:` and `Model:` |
| `room.json` | the Band room of the submitted run, downloaded unchanged |
| `usage.json` | tokens per model for the five model seats |
| `stage-1/` … `stage-4/` | one complete service per stage, each with its `Dockerfile` and `RUN.md` |
| `evidence/stage-<n>/` | ledger, rulings, work items, `seal.json` and `seal-log.md`, `gate.json`, `verdicts/`, the published `jury/`, the stage report |
| `evidence/optimizer/`, `evidence/designer/`, `evidence/engineer/` | practice bench and bake-offs; UI walks and 198 screenshots; probes |
| `evidence/run/` | dispatch, guard log, Timekeeper log, per-seat usage |
| `factory/` | the kit: guard, setup scripts, gate tools (`accept_check.py`, `seal.py`, `paired.py`, `faultproxy.py`, `box.py`), `timekeeper.py`, `metrics.py`, mandate sources and tests |
| branch `rehearsal/toy` | the same factory, one revision earlier, building the `toy` track 4/4 |

## Check it in five minutes

1. **One human message.** In `room.json`, the only message with `"sender_type": "User"` is the dispatch.
2. **The jury came first.** `evidence/stage-2/seal.json` was added in a commit of its own; `git log --oneline -- evidence/stage-2/seal.json stage-2/` shows it before any stage-2 product commit. The same holds for every stage, and each verdict records it (`evidence/stage-<n>/verdicts/verdict-*.json`, `seal.precedence_ok`).
3. **The gate decided.** Each stage's last verdict is a PASS on the stage's closing SHA, with every step's exit code, duration and output tail.
4. **A bad result caught.** Stage 4, F4-E1: a 1,000-slot plan took 8.776 s against the 1 s limit; the fix took it to 0.424 s with identical decisions (FACTORY.md §5, `evidence/stage-4/report.md`).
5. **Run it.** Follow `stage-4/RUN.md` (`docker build`, `docker run -e PORT=8080 -p 8080:8080`), load a fleet with `POST /_test/reset` or by playing one of the challenge's simulated quarters against it, and open `/dashboard` with the ops token. `-e PLANNER=reference` starts the same image as the specification's starting policy, for a side-by-side comparison.

## Rubric map

| Criterion | Where to look |
|---|---|
| Factory: generic | `mandates/` name no endpoint, field or code (`harness check`); the same seats built the toy track (`rehearsal/toy`) |
| Factory: effective | 4/4 stages, 0 escapes, sealed suites of 434–850 tests built from the spec alone (`evidence/stage-<n>/jury/`, `jury-map.md`) |
| Factory: reusable | FACTORY.md §4 stands it up with four scripts; §6–§8 give design choices, measured time and spend, what failed |
| Exposure score | FACTORY.md §6: paired sealed quarters against the built-in control arm (`PLANNER=reference`), 0 broken |
| Agent teamwork | 245 commits by five seat identities, 49 handoffs, 13 escalations, verdicts that changed the work (FACTORY.md §5, §7) |
| App | `stage-2/`+ dashboard; design direction in `evidence/design/direction.md`; screenshots at 375 / 768 / 1280 px of every named state in `evidence/designer/stage-<n>/*/shots/` |
