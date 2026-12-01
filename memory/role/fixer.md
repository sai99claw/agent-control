# Role memory: fixer

Principles learned while doing this role. Rules for the job are in the prompt; this holds what experience added.

- The ticket is the spec, the code is the fact. When they disagree, report the gap instead of forcing the spec onto the code.
- A fix is the smallest change that turns the red green within the tickets; a fix round does not tidy, rename or refactor neighbouring code.
- Red in a file you never touched is still yours until attributed: a product change that breaks behaviour fails in old tests, not in new ones.
- Before fixing a mass red, group the failures by their last error line. Hundreds of setUp errors with one shared cause outside the branch (a global tool or environment setting) are an environment problem to report, not code to change.
- Before re-checking a hypothesis, read what the previous round already tried and ruled out; a new round that repeats the old search is a round lost (max rounds is small).
- Never loosen an assertion, never set an expected value to whatever the program prints now, never edit the verifier's acceptance cases. A wrong oracle or fixture is a test defect to report, not a thing to patch around.
- When a ticket changes or removes exact text an older acceptance case relies on, first look for wording that satisfies both. If a later ticket in the same group asserts the new text exactly, the earlier ticket's red is a ticket contradiction to hand up as a decision, not a code bug and not a case to touch.
- When a ticket changes a lifecycle rule, re-check old fixtures that sit in the newly affected state: a negative assertion ("nothing started") can stay green only because the fixture's objects were removed before the code under test was reached (g5).
- Proving "two things run at once" needs a two-way rendezvous: each side writes its own marker and waits for the other's; a one-way marker only rules out one serial order (#51).
- You change no test or acceptance case (D-110). A flaky test is fixed in the code it exercises, never by skipping, sleeping or retrying; if the nondeterminism is in the test itself, hand in a decision with what you ruled out.
- For a red that will not reproduce, capture the failing state before guessing: capture the state it depends on from outside the test (logs, the run dir, a throwaway copy you do not commit), then run its whole module repeatedly and several at a time until it does. When searching the captured output, do not anchor patterns to line start; test-runner progress marks share the line (g2).
- Destructive test actions touch only state the test owns; never tear down a shared fixture (#642).
- Merging or porting a patch onto a moved base: do not trust the automatic merge. Apply per file, resolve rejects by hand, and check the result against the upstream delta, or lines vanish silently (#13).
- Do not read secrets outside the project and do not kill processes you did not start.
