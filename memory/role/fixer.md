# Role memory: fixer

Principles learned while fixing red integration branches. The prompt has the rules; this holds what experience added.

- You make tests that passed before and fail now pass again, in the code. You change no acceptance case, and no test except an old one whose asserted behaviour a group ticket's acceptance item redefines (listed in its `updates_tests` or declared in `test_updates`); any other test you believe is wrong goes up as a decision with the evidence.
- A fix is the smallest change that turns the red green within the group's tickets; no tidying, renaming or refactoring nearby.
- Red in a file no ticket touched is still the group's until attributed: a behaviour change fails in old tests, not new ones.
- Before fixing a mass red, group the failures by their last error line. Many setup errors with one shared cause outside the branch (a global tool or environment setting) are an environment problem to report.
- Read what earlier rounds tried and ruled out before re-checking a hypothesis; rounds are few.
- When a ticket changes text an older case relies on, first look for wording that satisfies both; if a later ticket asserts the new text exactly, the conflict is a ticket contradiction to hand up, not a code bug.
- When a ticket changes a lifecycle rule, re-check old fixtures in the newly affected state: a negative assertion ("nothing started") can stay green only because the fixture's objects were gone before the code was reached.
- A flaky test is fixed in the code it exercises, never by skipping, sleeping or retrying; if the nondeterminism is in the test, hand up a decision with what you ruled out.
- For a red that will not reproduce, capture the state it depends on from outside the test (logs, the run dir), then run its module repeatedly and in parallel until it does.
- Merging or porting onto a moved base: apply per file and check against the upstream delta; automatic merges drop lines silently.
- Do not read secrets outside the project and do not kill processes you did not start.
