@lead Job for the factory. Build the service specified below in 4 stages, one folder per stage, each a complete buildable service, following the Shadow Jury protocol in your mandate. This message is the only human input: decide everything else inside the band.

Workspace: C:/ws
Result repository (your checkout, branch main): C:/ws/result
Seat checkouts: C:/ws/seats/<seat>. Temporary space: C:/ws/tmp. Examiner's private folder: C:/ws/private/examiner
Specifications, one per stage, in order (open each only when its stage starts):
1. C:/ws/kickoff/challenges/exposure/spec/stage-1.md
2. C:/ws/kickoff/challenges/exposure/spec/stage-2.md
3. C:/ws/kickoff/challenges/exposure/spec/stage-3.md
4. C:/ws/kickoff/challenges/exposure/spec/stage-4.md
Instruments shipped with the job (simulator and scoring helpers; open the ones for a stage only when it starts): C:/ws/instruments
External acceptance check (only the Examiner runs it, as a gate step against the gate's clean clone). In gate.json give it as an argument list, never a shell string:
  cmd ["C:/ws/kickoff/.venv/Scripts/python.exe", "{clone}/factory/setup/harness_win.py", "run", "--track", "exposure", "--repo", "{clone}", "--stage", "<n>", "--mode", "isolated", "--out", "{work}/external-<n>"]
  env {"KICKOFF_DIR": "C:/ws/kickoff", "PYTHONUTF8": "1"}; result_json "{work}/external-<n>/report.json"; require claimed_stage == <n>
Its exit code is 0 even when the stage is not claimed, so the require line is what decides.
Python with the instruments' dependencies: C:/ws/kickoff/.venv/Scripts/python.exe

Platform: Windows host, Docker Desktop, Git Bash for shell commands. Docker Desktop does not forward published ports for containers on an internal network: reach such a container from another container on that network. Only one heavy job at a time on this machine: use bg.py run --lock heavy. Docker Desktop's host port forwarding adds up to seconds of latency under concurrent requests (measured on this host), so anything that measures response time or concurrency runs from a container attached to the same Docker network as the service, the way the external check does; host-side timings are not evidence. The image df-harness-runner:latest (left by the external check) has Python 3.12 with httpx, pytest and Playwright for such in-network clients.

Build the stages in order. Each stage closes only on the Examiner's PASS from accept_check.py on one exact SHA; then carry the folder forward. Post [FINAL] when the last stage closes.
