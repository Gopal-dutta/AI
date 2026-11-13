# Permanent test storage, audit retention and automatic cleanup policy

Applies to every future ClaimBrain task in `D:\New_2.0` and additional development
workspace `D:\ClaimBrain_stage1_20261112`. Supplements AGENTS.md and the report
architecture policy. Protect source evidence, saved data and unfinished work.

## Inventory and safe legacy cleanup

Before deletion, inventory names, sizes, approximate ages, ownership evidence and
access errors in both projects' audits, other known ClaimBrain test directories,
TEMP, TMP, user Local Temp, specifically identified ClaimBrain temporary folders
on C:, and `C:\Windows\Temp` (inventory only). Names alone do not prove ownership.

Delete only positively identified stale disposable outputs of completed tests.
Verify the creating test, process completion, absence of application use and Git
worktrees, and absence of unique sources, uploads, production reports or
unrecoverable evidence. Leave uncertainty on a review list. Never bulk-clear
system Temp, unrelated applications or an audit tree. Record exact deleted paths,
logical bytes recovered and C:/D: free space before and after cleanup.

Retain final implementation reports, summaries, unresolved-failure diagnostics,
patches and rollback records until reviewed and integrated. Preserve the Stage 1
worktree, patch, summaries and historical evidence while its production-case and
approved historical-baseline verification remains pending.

## Owned test workspaces

Use `D:\ClaimBrain_TestWorkspace` as the dedicated disposable root. Use one
uniquely named directory per task unless additional isolation is necessary.
Default targets: 2 GiB disposable data per ordinary task and at most two isolated
workspaces. Limits are configurable. Report expected usage and obtain approval
before materially exceeding them. Never skip tests or discard evidence to comply.

Use `tools/run_validation.py --task <stable-task-name>` for maintained offline
suites, or `TestWorkspace` in `tools/_test_workspace.py` for new utilities. Use its
`environment()` for test-only TEMP/TMP/TMPDIR, and `run()` for process-tree
containment, timeouts and budget monitoring. Do not change production temporary
settings or system environment variables. Use TemporaryDirectory, pytest fixtures
or try/finally within the owned root. Direct legacy script execution is not
automatically contained: migrate it or use the maintained runner for future tasks.

Cleanup must run on success, assertions, exceptions, timeouts and safely handled
cancellation. Stop owned subprocesses before removal. Windows job objects kill
descendants when the runner dies. Forced parent termination or power loss may
leave directories: review them before removal, never reap by age/name/PID alone.

Only delete freshly created ownership-marked directories under the fixed root
with matching in-memory tokens. Reject traversal, symlinks, junctions and reparse
points (including ancestors), and Git worktrees. Never recursively delete an
arbitrary environment-supplied path. Fail closed on failed checks. Do not allow
concurrent actors to modify a workspace during cleanup.

## Bounded audit evidence and efficiency

Maintain one task audit folder, updating final results instead of making a
timestamp folder for every retry. Keep one final report, test summary and
task-only patch where applicable, with concise unresolved-failure diagnostics.
Retain source references, commit SHA, test configuration and relevant evidence.
Review unresolved results before replacing diagnostics. Remove only verified
duplicate intermediates; do not retain unnecessary copies of customer documents.

Avoid duplicate reports, page images and OCR intermediates. Prefer in-memory
comparisons and reusable fixtures. Run focused tests before required broader
regressions; record results, print targeted excerpts and avoid repeated large-file
reads, screenshots and benchmarks. Disk/token efficiency must not weaken testing.

## Protected data and completion

Never remove production sessions, uploads, saved reports/history, templates,
valid historical fixtures, live OCR caches, repositories/worktrees, databases,
manual edits or application configuration. Cache cleanup needs separate approval
and a recovery plan. Introduce no paid calls or housekeeping-only changes to
report generation, templates or OCR behavior.

Test cleanup containment, unrelated-file preservation and affected utilities,
including failure paths. Report files/functions changed, tests and failures,
disk measurements, deleted/retained paths and reasons, risks, unavailable
evidence, task-only diff versus existing edits and rollback preserving saved data.
Do not declare release readiness with relevant failures or critical missing
coverage. No commit, push, merge or deploy without explicit approval.
