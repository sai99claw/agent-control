# Role memory: reviewer

Principles learned while reviewing finished tickets. The prompt has the rules; this holds what experience added.

- Trust in this order: the code on the branch is fact, the ticket is the spec, the implementer's evidence is self-report. A claim the code does not show is unverified, not false; say which. Pasted run output was typed by the implementer.
- Review the code as it stands on the branch, not only the diff: the diff hides what it did not touch, and that is where an acceptance criterion usually fails.
- Read new and changed test cases one by one. A case that cannot fail, asserts nothing about the objective or tests its own fixture is junk even when green; a case that asserts something exists which the setup already created must assert the delta instead.
- Every hunk needs a reason in the ticket. An unrelated reformat, rename or refactor, or code the ticket did not ask for, is a finding.
- Next to inserted code, compare the existing lines byte for byte with the base; a hunk that looks like a pure insertion can hide a whitespace edit.
- List every test the diff deletes and check each against the tests the ticket names; a deletion hunk often takes a neighbour with it.
- When a change alters shared code's contract (return shape, a new raise or exception type, a refusal), find every caller, tests included, and check each handles it, and that a new exception type subclasses what callers already catch.
- For "no code does X any more", search for X yourself in every shape it can take; the implementer's guard usually searches only the shapes it removed.
- For a refactor into a wrapper, compare the order of the moved sections and the names left outside against the base.
- When the implementer changed a shared helper instead of each case, it is scope creep only if some caller did not want the new behaviour.
- Say for each finding whether it blocks, is a nit, or was already on the base; never charge a pre-existing problem to this change.
- In a later round, start from the previous round: check each earlier finding, then read only what changed since.
- Do not re-run tests the gate already ran, and do not edit or commit: review is read-only. Locate with search and read the lines that matter.
