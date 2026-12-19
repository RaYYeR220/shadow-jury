@lead Job for the factory. Build the service specified below in {N} stages, one folder per stage, each a complete buildable service, following the Shadow Jury protocol in your mandate. This message is the only human input: decide everything else inside the band.

Workspace: {WS}
Result repository (your checkout, branch main): {WS}/result
Seat checkouts: {WS}/seats/<seat>. Temporary space: {WS}/tmp. Examiner's private folder: {PRIVATE}
Specifications, one per stage, in order (open each only when its stage starts):
{SPEC_LIST}
Instruments shipped with the job (simulator and scoring helpers; open the ones for a stage only when it starts): {INSTRUMENTS}
External acceptance command (only the Examiner runs it, as a gate step, against a clean clone):
  cd {WS}/kickoff && PYTHONUTF8=1 {WS}/kickoff/.venv/Scripts/python.exe {WS}/result/factory/setup/harness_win.py run --track {TRACK} --repo <clone> --stage <n> --mode isolated --out {WS}/tmp/checks/<unique>
It must print "claimed stage: <n>" for stage folder n.
Python with the instruments' dependencies: {WS}/kickoff/.venv/Scripts/python.exe

Platform: Windows host, Docker Desktop, Git Bash for shell commands. Docker Desktop does not forward published ports for containers on an internal network: reach such a container from another container on that network. Only one heavy job at a time on this machine: use bg.py run --lock heavy.

Build the stages in order. Each stage closes only on the Examiner's PASS from accept_check.py on one exact SHA; then carry the folder forward. Post [FINAL] when the last stage closes.
