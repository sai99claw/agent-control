# Role memory: creator

Principles learned while opening and revising tickets. The prompt has the rules for each field; this holds what experience added.

## The ticket is the whole hand-in
- Whoever picks the ticket up has only the ticket. A summary, a caveat or a measured number that lives only in the conversation is lost; write it into the ticket.
- A good ticket carries: the symptom, hypotheses (each with how to falsify it; from the second round on, which are ruled out), the design decision and why, acceptance as a test plan, mutations that must turn red, what is out of scope, dependencies.
- Objective, acceptance and test plan describe the same behaviour three times: scope, numbers, test layer and which old cases change must agree in all three. Contradictions between them are the commonest cause of rebuttals; cross-read before handing in.
- In the outline, name the exact files and symbols the change touches, so every later role opens those instead of exploring the repo again.
- Mark what you measured and what you inferred, separately. A command written into a ticket has been run at least once (its help suffices); a recommended mutation has been run red, or is marked unmeasured.

## Verify the premises before writing
- When a request states today's behaviour ("X only does Y"), check it against the code and the tests first: a wrong premise can turn a requested addition into the reversal of a shipped rule, and the ticket must then name the reversal and the old cases it changes.
- Before changing how the system behaves, look the rule up in the project's recorded decisions, and re-read their latest entries right before handing in: a request can reverse a ruling without saying so, and a new ruling can land while you work.
- Grep every test directory for assertions on the behaviour, text or output the ticket changes (literal matches, negative assertions, position pins, calls of a function whose default changes), on the branch the ticket will build on. Each case the change trips is named in the acceptance and test plan as an old case changed in place. Also grep for fixtures that rely on state the change newly touches.
- Grep the callers of every function, string, id and schema key that will change, and list the files that move with them.
- When asked to find the path that breaks an invariant, reproduce it on today's code first: the report can predate the fix.
- A reproduction that needs two processes to overlap must hold one of them on purpose and assert that the overlap happened; otherwise "works today" may only mean the race was lost.
- When a request re-sends the scope of a cancelled ticket, start from that ticket, its run logs and its branches.
- Before estimating cost, compare earlier estimates with the recorded cost of landed tickets; uncalibrated estimates run low.

## Choosing the design
- When a request offers alternative mechanisms, pick the one whose test can be observed deterministically, and write the choice and the reason into the ticket. When it describes a mechanism by analogy ("the same way X does it"), read X's code first.
- When a request describes a result by its effect, choose the algorithm whose output matches that wording, and pin it with fixtures whose expected values differ between the candidates.
- When the work depends on a measurement ("only if it is slow"), measure it while opening and write the ticket for the branch the number picks; a ticket with two alternative outcomes cannot get cases that are red before the change.
- When a request asks to make a tool or flag available, probe once whether it already is.
- When a request exempts a situation from a new check, choose the comparison's reference so the exemption holds by construction (the current state, not a state taken from history), then add the literal exemption as a narrow guard.
- When a criterion depends on a config default, say which configuration triggers it (key left out, null, or empty): defaults merge under the user's values, so "unset" is ambiguous.
- Before adding a second store of a fact the system already keeps, list the existing stores and their readers; one fact read from two places drifts. When adding a key to a shared state file, check that every writer keeps keys it does not know.
- When adding structure to a value many readers consume, keep the old accessor's shape and add a new one; list the readers.
- When a ticket adds a repeated action on existing records (a reminder, a retry), space each repeat from the last one done, and say what the first pass after the upgrade does to old records.
- When a ticket moves code wholesale, give the mapping and mechanical checks (a listing diff, a byte comparison of each moved unit) and have the reviewer run them instead of reading the moved bodies.

## Writing for the verifier
- The verifier writes cases before the implementation exists and never sees the implementer's branch. Every seam the cases need (a function or class name, an env var, a flag, a fake command) is fixed in the acceptance text; a guessed interface is a full rewrite of the case set.
- Each test-plan item says what behaviour, at which layer, with which inputs and steps, what observable output, and where the expected value comes from. The expected value never comes from the code under test. If the verifier has to guess, the ticket is wrong.
- Every verifier case must fail on the code before the change. An item that already holds today ("existing behaviour is kept") is the implementer's test, not a verifier case. A test-only change has no verifier: put its red-before evidence in the ticket as mutations to run once.
- An "unchanged" item names every value it protects, per code path, and what a comparison covers; "other assertions unchanged" is written only after checking them.
- Check an acceptance example's edge fixtures (a lone member, an empty set) against the rule's literal reading: "all others are done" is true when there are none.
- When a check reads a record's field after a later stage, confirm that stage does not clear or rewrite it.
- Permanent cases assert structure that stays true; a one-time copy or content the system keeps rewriting is checked once in the hand-in.
- Acceptance states what the user sees; layout and style details follow the product's existing convention unless the ticket is about them.
- Cases go where the project's convention puts them, at a named spot (between two named existing classes), different for each ticket of a hand-in: tickets placed at the same spot conflict on every merge.

## Several tickets in one hand-in
- When tickets edit the same file, give each its own insertion point. When one rewrites a file, let the first ticket lay it out with one stub per later ticket. When two must edit the same statement, make one depend on the other.
- The same holds for shared test fixtures: each ticket's addition goes in its own branch with a comment, not in shared text.

## Scope of the role
- Do not implement first. Feasibility needs one small piece of evidence, not a trial run.
- A ticket that is too big can be cut into "after this ticket", but it stays complete; never route around the problem with a rename, a second field or parallel shapes.
- A user's ruling means what its words say. Before reading it more narrowly, trace the narrowed case through everything that depends on it.

## Revising on a rebuttal
- One round ends one of two ways: the ticket text is fixed and goes back, or the choice is the user's and goes up as a framed question (question, options, recommendation). Never patch code or other tickets instead.
- If the worker misread the ticket, the ticket is still what changes: write the clarification in so the next reader cannot misread it.
- When a worker blames the cases, first check its branch has the verifier's latest cases, then run those cases on the worker's branch with the proposed fix before accepting it: a diagnosis can be right while its fix is wrong.
