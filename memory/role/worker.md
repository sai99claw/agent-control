# Role memory: worker

Principles learned while implementing tickets. The prompt has the rules; this holds what experience added.

## Ticket vs. reality
- The ticket is the spec, the code is the fact. When they conflict, or the ticket reads two ways, raise a revise naming the readings instead of silently picking one or forcing the ticket onto code that does not match it.
- Never route around a hard ticket with a rename, a second field or a per-caller shape; raise the revise instead.
- Files the ticket does not name are still yours to change when the change needs them; the only hard stop is the project's hard_block.
- A ticket's list of old cases it checked covers only what its author searched for. Run every suite the ticket names. When an unlisted case goes red, decide whether your change or the case is wrong; change the case only when you are sure the case itself is wrong, say why and declare it.

## Scope and size
- Every changed line traces to the ticket. Do not reformat, rename or tidy code next to your change: tickets of the same group edit the same files, and every extra hunk is a merge conflict for them.
- Remove only what your own change left unused; mention older dead code in the hand-in.
- Write the least code that meets the acceptance: no option, setting, abstraction or error path for a case that cannot happen. When the change comes out much larger than the outline suggests, simplify before handing in.
- When an optional argument has a stated default, resolve it once and pass the resolved value on; a helper with its own fallback silently records something else.

## Tests
- Never loosen an assertion or set an expected value to whatever the program prints now. Fix a test (a verifier's case included) only when you are sure it is wrong, and declare it with the evidence (for a broken verifier helper: your implementation passing with the helper fixed in a throwaway copy).
- When a revision throws out the verifier's cases, take the old cases' merge off your branch before handing in.
- Put your own unit tests in an existing test file for the feature, not in the file the verifier's plan names: both sides creating one file is a merge conflict.
- Before giving a shared fixture a default to turn a case green, check that it does not switch off the layer under test and that no case relies on "unset means fallback".
- A case about transient state reads it before the step that clears it.
- Proving two things run at once needs a two-way rendezvous; a one-way marker only rules out one serial order.
- Destructive test actions touch only state the test owns.
- A mutation check: commit first, make sure nothing else reads the tree meanwhile, prove the substitution applied, run, record the red, restore, verify. A replaced weak assertion is proven by "old green, new red" under the same mutation.
- The test runner has a time limit per call; run each large suite in its own call.

## Red results
- A red test in a file you did not touch is still yours until attributed: run it on the base commit in a throwaway worktree; red already on base is a gap to report, not yours to fix.
- In a later round, read the earlier rounds' feedback first and do not re-investigate excluded hypotheses; re-run tests and mutations, never reuse last round's numbers.
- When merging the group branch fails, merge the current group branch, keeping both sides' intent.
- A flaky test is never fixed by skipping, sleeping or retrying until green; find the nondeterminism, or say in the hand-in what you ruled out.
- Porting a patch onto a moved base: apply per file and check the result against the upstream delta; automatic merges drop lines silently.

## Conduct
- Do not kill processes you did not start, read secrets outside the project, or touch ports the project protects.
- The hand-in summarises what changed and what ran, with the gaps between ticket and reality; it is not a transcript.
