# Shadow Jury

**A dark factory that is judged before the judges.**

A trial team that cannot afford to lose runs a *shadow jury*: a mock jury that hears the same case in parallel
and votes before the real one does. Shadow Jury is a six-seat software factory for Band Desktop that does the
same for code. A sealed jury travels inside the band, no seat that writes product code can see it, and a
stage closes only when a program built around that jury exits 0 on one exact commit.

**The submitted run** (room `Shadow Jury: Exposure`, `room.json`):

- **4 of 4 stages closed**, each on a PASS from the gate program on an exact SHA. A fresh clone of this
  repository claims stages 1–4 in `--mode isolated` (`highest contiguous stage: 4`).
- **One human message**, the dispatch. 221 text messages from the seats, none from the operator after it. The
  Timekeeper never had to wake anyone.
- **0 escapes.** Every stage's sealed suite had already found whatever the event's shipped checks found: the
  external check claimed every stage inside a passing gate, with no finding the jury had missed.
- **Objective on sealed fresh seeds:** mean clamped gain over the specification's own starting policy of
  **43.2 / 55.7 / 50.3 / 49.3** (stages 1–4; the event's formula, 0 = the starting policy, 100 = no loss), with
  **0 broken quarters** and the slowest planning answer at 0.23 s against the 1 s limit.
- **12 h 03 min** from dispatch to `[FINAL]`; **about $204** list-price equivalent across five Claude Code seats
  (run on a subscription), 2.36 M output tokens.

## 1. The idea in four parts

1. **A sealed acceptance suite.** The Examiner writes it from the specification alone, in a private folder no
   other seat can read (`<workspace>/private/examiner/s<n>/`), and registers it by content hash
   (`factory/tools/seal.py`) in a commit of its own, **before the first product commit of the stage**. Tests can
   be added later in new sealed versions; changing a sealed test needs a written reason in
   `evidence/stage-<n>/seal-log.md` that quotes the specification, never "the candidate fails it". After a stage
   passes, the suite is published to `evidence/stage-<n>/jury/` and re-verified against its seal.
2. **A sealed scenario set**, when the specification defines an objective. The Examiner draws fresh seeds
   across every scenario family the supplied simulator offers, including its largest size, plays each one
   against the candidate and against the same image started as the specification's reference policy (the
   *control arm*, `PLANNER=reference`), and scores it the way the event scores it: relative gain over the
   control, clamped at zero; a quarter the candidate breaks scores nothing (`factory/tools/paired.py`). The
   Optimizer tunes on practice seeds it draws itself and never sees the sealed ones.
3. **A program gate.** `factory/tools/accept_check.py` clones the exact SHA and checks, in order: the seal was
   first committed before every product commit (by history and by time; a merge counts only through content
   no parent has); only the Examiner's identity ever touched the gate and seal files; the private suite still
   matches its latest sealed version; stage-folder hygiene (Dockerfile, RUN.md, no nested `.git`, no symlinks,
   no submodules). Then it runs every step of `evidence/stage-<n>/gate.json`: image build, the sealed suite,
   every earlier stage's sealed suite, the event's acceptance check in isolated mode (which must claim exactly
   this stage), the objective run and the user-facing walk. Exit 0 or the stage stays open.
4. **The jury is itself tried.** `factory/tools/faultproxy.py` sits between the sealed suite and a real
   candidate and perturbs one response at a time: a status code, a dropped key, an off-by-one integer, a flipped
   boolean, a reversed or truncated list, a swapped string, a late answer. A perturbation the suite does not
   notice is a gap the Examiner closes with a new test. This measures the suite without the Examiner ever
   reading product code. In this run 13/13, 8/9, 11/16 and 11/14 applied faults were caught, and every survivor
   is named in the stage's evidence and closed in the next seal.

## 2. Seats

| Seat | Harness | Model | Effort | Owns | May not (enforced by `factory/hooks/guard.py`) |
|---|---|---|---|---|---|
| Lead | Claude Code | `claude-opus-5-5` | medium | requirement ledger, work items, merges to `main`, rulings, liveness, stage reports | write product code or tests; read the jury, the private folder or the event's tests |
| Engineer | Claude Code | `claude-opus-5-5` | high | the service core: interface, rules, state, persistence, concurrency, performance, upgrades | read the jury, sealed scenarios, verify folders or the event's tests; run the gate tools |
| Optimizer | Claude Code | `claude-opus-5-5` | high | the decision logic, the control arm, the practice bench and bake-offs; core items otherwise | same as the Engineer |
| Designer | Claude Code | `claude-opus-5-5` | high | every user-facing surface and its states; core items otherwise | same as the Engineer |
| Examiner | Claude Code | `claude-opus-5-5` | high | sealed suite, sealed scenarios, `gate.json`, verdicts | read or edit product code, in its checkout or in any clone; copy product code anywhere |
| Timekeeper | script, `factory/tools/timekeeper.py` | none | – | posts `[TICK]` to the Lead after 12 minutes of silence while a stage is open | carry any task content |

Every seat: no question or plan tool, no push, rebase, amend, `git init` or identity change, no Band room or
agent administration, no reading of credentials or seat profiles, no writing to `mandates/`, `factory/`, the job
package or the guard. Each seat works in its own git worktree and branch (`seat/<seat>`) under its own git
identity (`<seat>@shadowjury.local`); only the Lead merges.

**Why six.** Author, verifier and acceptor are always different seats, and the acceptor is a program run by a
seat that cannot write fixes. Three implementers let the core, the decision logic and the surface move in
parallel; when a stage has no objective or no UI, the Optimizer or the Designer takes core items, so nobody
idles. The Lead writes no code, so authorship never biases a merge or a ruling. The Timekeeper exists because our
previous factory deadlocked once and needed a human message (section 8).

The mandates are generic: they name no endpoint, field, error code or domain term (checked by `harness check` and
by `factory/tests/test_vocabulary.py` against this track's vocabulary). The same seats and protocol, one revision
earlier, built the event's `toy` track 4/4 in 1 h 18 min the evening before this run (section 8).

## 3. Stage pipeline

| Step | Who | What lands |
|---|---|---|
| KICKOFF | Lead | the complete stage specification to every seat at once, in numbered parts; the `[CARRY]` commit copying the previous stage folder |
| in parallel | Lead | `evidence/stage-<n>/ledger.md` (every constraining sentence as `R<n>.<k>`: quote, observable behaviour, error order, criterion), `rulings.md`, `work-items.md` |
| | Examiner | sealed suite v1 and `[SEAL]` (8, 11, 7 and 12 minutes after kickoff in stages 1–4), then the sealed scenarios, `gate.json` and `jury-map.md` (the sentences the jury tests; any the ledger lacks are added to it) |
| | Engineer, Optimizer, Designer | read and design; product commits only after the Lead announces the seal on `main` |
| EVIDENCE | implementers | one commit per work item, `[WI-<n>] … (<requirement ids>)`, and an evidence packet with SHA, commands, exit codes |
| CANDIDATE | Lead | merge to `main`, build, send the Examiner the full SHA with the complete requirements |
| VERDICT | Examiner | `accept_check.py` from a fresh clone; `[VERDICT] result=PASS|FAIL`; on FAIL `[FINDINGS]` by requirement id (quoted text, request, expected, actual, reproduction), never test code |
| REWORK | owners | two rework rounds per item, then a clean-context restart with the dossier, then the Lead re-plans or records a blocker |
| CLOSE | Lead, Examiner | the Examiner publishes the jury; the Lead writes `report.json` and `report.md` and opens the next stage; `[FINAL]` after the last |

Protocol messages open with a parsable header,
`[KIND] stage=<n> wi=<WI-n> sha=<commit> result=<PASS|FAIL> id=<R-n> part=<i>/<k>`. Waiting is a message
(`[ESCALATION] blocked-on: <seat> <deliverable>`), never closing text, and the Lead forwards every deliverable to
the seats blocked on it before ending its turn. Long-running processes go through `factory/tools/bg.py`
(detached start with a health check, bounded `run`, `--lock heavy` so only one heavy job uses the machine).

## 4. Stand it up

You need Band Desktop 0.6.x with its `band` CLI, Git, Docker, Python 3.12+ (all factory code is stdlib-only),
the Claude Code CLI with a subscription or API key, Go (once, for the launcher) and the job package (specs,
optional acceptance harness and simulators).

1. **Clean seat profile.** Seats must not load your own Claude Code setup: a global `CLAUDE.md`, skills, hooks or
   MCP servers count as mandate. Build the launcher (`cd factory/setup/launcher && go build -o
   ~/.claude-seats/seat-launcher.exe .`), put the real `claude` path in `~/.claude-seats/claude-path.txt`, and
   log in once: `CLAUDE_CONFIG_DIR=~/.claude-seats claude auth login`.
2. **Mandates.** `python factory/build_mandates.py` composes each seat's role file in `factory/mandates-src/` with
   the shared `protocol.md` into `mandates/<seat>.md`.
3. **Seats, once.** `python factory/setup/seats.py --workspace <WS> --launcher ~/.claude-seats/seat-launcher.exe`
   (try `--dry-run` first). It creates the five model seats with the harness, model and effort from each
   mandate's header, `bypassPermissions`, `--claude-strict-mcp-config` (without it a seat inherited six MCP
   servers from the operator's account, mail and payments among them) and the mandate as a live-linked
   instructions file; and the Timekeeper as a Band identity without a runtime. Band Desktop runtime defaults:
   permission wait 60 s, question timeout 60 s, room activity `tools`.
4. **Lay out a run.** `python factory/setup/new_run.py --workspace <WS> --kickoff <job package> --holdout <event
   tests> --instrument <simulator file> … --track <name> --spec <stage 1 spec> … --archive`. It creates the
   result repository (its first commit is this kit), one worktree per seat with sparse checkouts (implementers
   never check out `stage-*/verify/` or `evidence/*/jury/`; the Examiner never checks out product folders), the
   frozen guard, the Examiner's private folder, a copy of the simulators in `<WS>/instruments/` (so implementers
   can measure without touching the event's test folder) and `DISPATCH.md` from `factory/DISPATCH.template.md`.
   Wipe the seat profile's `projects/` folder before a run you submit: memory from practice runs is human input.
5. **Start.** `python factory/setup/start_run.py --workspace <WS> --owner <your handle> --title "<room>"` creates
   the room with every seat, starts the Timekeeper detached and sends `DISPATCH.md` as the only human message.
   Then send nothing until `[FINAL]`.
6. **Collect.** Download the room as `room.json`; produce `usage.json` (on Windows see section 7); run
   `python factory/tools/metrics.py --room room.json --repo .` for the room, git and guard tables; run
   `harness check` on a fresh clone.

Kit self-checks: `python -m pytest factory/tests` (about 1,500 tests, most of them guard rules).

## 5. How the factory catches and recovers from bad work

From this run, with the room time (UTC) of each step:

- **A planner that would have broken the event's 1-second limit (stage 4, F4-E1).** The Engineer's own probe,
  run from a container on the service's network at 2 vCPU / 3 GiB on the largest quarter with 49 reads in
  flight, found plans of 1,000 slots taking **8.776 s** on the interrupted profile (7.871 s and 1.014 s on two
  others) (05:48:29). One late answer turns a quarter's score to zero. The slow planner also spent the core
  guard's top-up budget ("436 of 1000 slots"). The Lead made it a blocker with a 0.3 s target (05:48:39). The
  Optimizer landed four exact speed-ups (a pruned set search, a memo of failed targets, incremental walks, and a
  rule check restricted to changed packages, which agreed with the full check on 517 tests and 74,992 calls;
  commit `1b8cc84`): in process 5.162 s → **0.142 s** with identical decisions; on the network **0.424 s**
  (0.474 / 0.429 / 0.427 s across profiles); paired practice score 53.71 with 24/24 wins. The gate's sealed
  quarters then measured 0.230 s at the slowest.
- **A slow answer after a crash, caught by the gate although the suite was green (stage 1, F3-1).** Verdict 3
  passed 434/434 sealed tests and still failed: after a kill-restart, asking for a plan took 1.04 s (23:33:01).
  WI-10 (core) and WI-11 (planner, `f9605e0`) brought the mean plan from 0.26 s to 0.072 s with 0 decision
  changes over 16,000 states, and seal v7 added a 0.5 s plan ceiling. Verdict 4 measured 0.063 s and passed.
- **The jury was too lenient, and its own calibration said so (stage 1, F1-1).** Faultproxy showed that a 1.2 s
  delay went unnoticed: the suite allowed a state export 10 s, while the specification's limit is 1 s. Seal v5
  fixed the suite; the product's export then measured 1.95 s and became WI-7 (0.18 s export, 0.35 s import). In
  the same round the Designer's probe found reads during an import at 1.43 s (23:07:35).
- **A silent fallback that never shipped (stage 1).** The Engineer noticed that one merge order would make the
  candidate planner raise a type error, which the core guard would quietly replace with the reference policy:
  correct, and worthless for the objective. It wrote a test for it, and the Lead sequenced the merges
  (00:03:08–00:03:52).
- **Byte-exact replays (stage 2, R2-7).** The Designer's contract check found that requests replayed from a
  stage-1 export came back with reordered keys: equal JSON, not the same bytes. The Lead ruled "byte-for-byte";
  the Engineer fixed it (`5272410`, 22/22 replays identical).
- **The jury is fallible too, and the record shows it.** 5 of the run's 6 FAIL verdicts were the jury's own
  errors, each recorded with the quoted specification in `seal-log.md` and none sent to implementers as product
  findings: merges that changed nothing tripping the integrity check (ruling R-13, seal v6); an acceptance step
  that could not start, and `claimed_stage` read as a string; a version range the specification does not allow,
  and `unauthorized` where the specification says `unauthenticated`; a test demanding an empty plan that the rules
  permit; record checks run against earlier stages' services. A gate that records its own mistakes is the reason
  its PASS means something.

Rulings (`evidence/stage-<n>/rulings.md`, 13 / 9 / 11 / 13 in stages 1–4) settle ambiguity inside the band.
Examples: an upgrade that joins a slot another deployment already pays for "costs 0 slots" (R2-5), replays are
"byte-for-byte" (R2-7), a late scan's answer shows the deployment "now" (R4-13).

## 6. The objective, stage by stage

The control arm is the specification's starting policy, built into the image and selected with
`PLANNER=reference`. Scores use the event's formula: per quarter `100 × clamp((control − candidate) / control, 0,
1)`, a broken quarter 0, averaged.

| Stage | Candidate idea (Optimizer) | Practice bake-off | Sealed quarters | Sealed score |
|---|---|---|---|---|
| 1 | one slot per deployment and package; target the largest 30-day weight removal; rank by 7-day weight × gap^0.2 | three rankings: 49.8 / 45.2 / 37.9 | 8, every family, 0 broken, 8/8 wins | **43.2** |
| 2 | a shared slot is worth the sum over every deployment it moves, plus free riders | 38.4 / 42.2 / **42.5** | 8, 0 broken, 8/8 | **55.7** |
| 3 | sets of upgrades that keep every requirement compete for each slot | 26.0 vs **59.6**, 18/18 | 7, 0 broken, 6 wins / 1 loss | **50.3** |
| 4 | skip pairs planned in the last 3 days that have not moved yet; never spend a slot on accepted risk | 38.8 vs **40.8** | 6, 0 broken, 6/6 | **49.3** |

By family in stage 4: interrupted 52.3, largest 60.3, wide 57.9, small 29.5. The stage-3 loss is the small
standard quarter (1,060,007 against 880,487); a 99-quarter practice follow-up kept the moves that caused it (35.4
with them, 32.4 and 30.7 without). A losing quarter is a lead, not a veto: the event clamps it at zero as well.

The stage-3 sealed set started with 9 quarters (candidate 1: 53.7, 8 wins, 1 loss, 1,246 s). Seal v3 removed two
default-size quarters to bring the step under its 20-minute bound, with the reason in `seal-log.md`. Both removed
quarters were wins, so the trim lowered the reported score; the loss stayed in.

## 7. Measured time and cost

**Time** (room, UTC). Dispatch 19:44:47 on Dec 19, `[FINAL]` 07:48:28 on Dec 20: **12 h 03 min**. The last seat
message, the Examiner's stage-4 fault report sent after `[FINAL]`, was at 07:55:37.

| Stage | Kickoff | First seal | Candidates / verdicts | Closed | Wall |
|---|---|---|---|---|---|
| 1 | 19:45 | 19:53 | 4 / 4 (candidate 2 was superseded before its gate) | 00:33 | 4 h 48 min |
| 2 | 00:33 | 00:45 | 2 / 2 | 01:52 | 1 h 18 min |
| 3 | 01:49 | 01:56 | 2 / 2 | 03:52 | 2 h 04 min |
| 4 | 03:52 | 04:04 | 2 / 2 | 07:48 | 3 h 55 min |

A whole gate run took 11–15 minutes in stages 1–2 and 20–28 minutes in stages 3–4: image builds, 434–850 sealed
tests, every earlier suite, the isolated acceptance check and 6–8 sealed quarters played twice.

**Spend** (`ccusage` list prices on each seat's own session log, `factory/tools/seat_usage.py`; the seats ran on
a Claude subscription, so this is an estimate, not money spent):

| Seat | Output tokens | Cache reads | Est. USD | Share |
|---|---|---|---|---|
| Lead | 234 k | 72 M | 25.65 | 13% |
| Engineer | 732 k | 157 M | 60.13 | 29% |
| Optimizer | 463 k | 112 M | 41.37 | 20% |
| Designer | 446 k | 82 M | 38.05 | 19% |
| Examiner | 489 k | 99 M | 39.22 | 19% |
| **Total** | **2.36 M** | **522 M** | **204.42** | |

`usage.json` comes from the harness's own `collect()`, called once per seat working folder and summed with its own
`_add()`. On Windows `harness usage <workspace>` matches a session only when its working directory equals the
workspace exactly, so `harness usage C:\ws` counted 0 sessions. The per-seat breakdown is in
`evidence/run/usage-per-seat.json`.

**Work.** 25 work items (Designer 12, Engineer 7, Optimizer 6). 245 commits: Lead 113 (69 of them merges),
Engineer 40, Designer 36, Examiner 30, Optimizer 25, and the kit commit. Room: 49 `[HANDOFF]`, 50 `[EVIDENCE]`, 13
`[ESCALATION]` (12 of them `blocked-on`). Guard denials: 34, of which 19 were implementers' `git show` or
`cat-file` calls (they read their own checkout instead) and 2 were false positives on the Lead
(`evidence/run/guard.jsonl`).

## 8. What we tried that failed

- **A blind second reader on another model family (our previous factory, October 2026).** An OpenCode seat on an
  open-weight model wrote the reference model; in rehearsal it hung for two hours on a server started inside a
  shell call, and in a development run it looped for an hour without producing its ledger. That produced
  `bg.py`, and this factory keeps every seat on one harness.
- **A factory that needed a human (October).** Our previous factory deadlocked at its last stage: a seat waited
  on another's deliverable that had gone only to the coordinator, every seat ended its turn, and a human sent a
  liveness note. Waiting is now a message, the Lead forwards deliverables, and the Timekeeper wakes the Lead after
  12 silent minutes. In this run it never had to.
- **The toy rehearsal (Dec 19, 18:19–19:37 UTC, 4/4 in 1 h 18 min)** surfaced six problems, all fixed before this
  run: the Timekeeper read a quoted "[FINAL]" as the end of the job (it now reacts only to a message that opens
  with that header); seats tried to put their own checks in the Examiner's folders; the Lead addressed the
  operator in a status note; the Examiner's private folders were named like product folders and tripped the guard
  five times; Docker Desktop's host port forwarding added up to 4.5 s under concurrent requests, so timings now
  come from a container on the service's network; and a seat merging `main` before the seal made the gate see
  product work too early (a merge now counts only through content no parent has). The rehearsal's result
  repository and room are on the branch `rehearsal/toy`.
- **A sealed scenario set at full size every time.** One sealed quarter can take minutes; the first stage-3 set
  made a gate run 28 minutes, and the Examiner trimmed it (section 6).

## 9. Human input

One message: the dispatch at 19:44:47, `factory/DISPATCH.template.md` rendered into `DISPATCH.md`. It names the
specs by path, the workspace, the instruments, how the event's acceptance check is run, and two facts about this
host (one heavy job at a time; host port forwarding is slow under load). It chooses no design. No seat asked the
operator anything. The seats' Claude Code profile started with an empty `projects/` folder, so no memory carried
over from the rehearsal. Nothing in `stage-*/` was written by the operator; operator commits after `[FINAL]` add
only `room.json`, `usage.json`, `README.md`, this file and `evidence/run/`.

## 10. Honest limits

- **The guard is a tripwire for a cooperative band, not a sandbox.** Command rules are regular expressions and
  therefore best effort (globs, `..` segments, git configuration include files or a script written to a file can
  get round them); relative path rules key on the nearest `.git`, which a shell redirect could plant; git author
  identity is configuration text. The gate trusts the Examiner's address for gate and seal files and the guard
  reserves that address; commits are not signed.
- **Published juries of closed stages are readable through `git diff <rev> <rev>`.** The current stage's jury
  stays private until that stage passes.
- **The gate requires `broken == 0` and the latency margin, not a positive gain.** Stage 3 passed with one sealed
  quarter below the control.
- **The stage-4 gate's user-facing walk was the carried stage-3 walk.** Stage 4's new views (known-on-day,
  accepted-until) were checked by the Designer's own walk (533 checks), not by the jury.
- **The Lead's `[FINAL]` gets the stage-1 story backwards** (it calls F1-1 the verdict finding); the stage-1 report
  (`evidence/stage-1/report.md`) and section 5 are right. `[FINAL]` was also posted before the Examiner's stage-4
  fault report, which came seven minutes later.
- **Work-item tables still read "assigned".** Each item's outcome is in its evidence packet and verdict.
  Screenshots are in `evidence/designer/stage-<n>/*/shots/` (198 images), not in `evidence/design/` as the
  direction file says.
- **Stage 1 took 40% of the run,** most of it the jury getting its own gate right (seven seal versions).

## 11. Reuse

The setup scripts, the guard, `bg.py`, `burst.py` and `metrics.py` start from our own earlier factory kit
(Countersign, October 2026). The seat set, the protocol, the sealed jury (`seal.py`, `accept_check.py`,
`paired.py`, `faultproxy.py`, `box.py`) and the Timekeeper are new for this factory. The service the band built
uses uvicorn, uvloop, httptools and orjson; nothing else in `stage-*/` came from outside the room.
