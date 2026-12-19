# Stage 3 gate notes (Examiner)

## Gate v2 (after verdict-1 on e5c9ffe)

Verdict-1 on e5c9ffecf337129b2aae7d720389dae9962b99f1 was FAIL for one reason only, the seal order:
"seal added at 19:10:32Z (e6ea639), after product work began at 19:07:55Z (b3ae8d4)". Every functional step
passed:
- build;
- sealed stage-3 suite;
- both earlier seals re-verified;
- stage-1 and stage-2 regressions;
- external harness claiming stage 3;
- integrity.

b3ae8d4 is "Merge main into seat/optimizer" by the Optimizer. Its first parent (e5271b4) had no `stage-3/`, so its
diff against the first parent adds the whole carried folder, and accept_check counts it as product work. It
holds no product work:
- `b3ae8d4:stage-3` and `7a2d197:stage-3` (the [CARRY]) are the same git tree, 102798ea6b83.
- The only commit since the carry that changes `stage-3/` content is b576d02 (Designer, RUN.md, 19:11:42Z). That is
  after the seal.

Fix:
- `carry_commit` is now b3ae8d428b4feb0d9f661fb19b487ab1022a9baa, the stand-in.
- New gate step 2 (`{private}/gatetools/carry_equiv.py`) re-proves the substitution on every run: the real carry
  7a2d197 is an ancestor of the stand-in, the two `stage-3/` trees are identical, and the stand-in is an ancestor of
  the candidate. If any of this stops being true, the gate fails.

Simulated on e5c9ffe with accept_check's own `product_commits` and `seal_checks`: product commits b576d02 and
c7a4304; first product commit at 19:11:42Z; precedence ok.

To avoid this at stage 4: a seat whose branch lacks the new stage folder should not merge `main` (with the [CARRY])
into its branch until the Lead announces that the seal is on `main`.
