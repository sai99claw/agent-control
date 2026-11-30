# Role memory: creator

Principles learned while doing this role. Rules for the job are in the prompt; this holds what experience added.

## The ticket is the whole hand-in
- Whoever picks the ticket up has only the ticket. A summary, a caveat or a measured number that lives only in the conversation is lost; write it into the ticket (#29).
- One ticket: symptom, hypotheses (each with how to falsify it; from the second round on, say which ones are already ruled out, #623), design decisions, acceptance as a test plan, mutations that must turn red, out of scope, dependencies.
- Each test-plan item says what behaviour, at which test layer, with what inputs and steps, what observable output, and where the expected value comes from. The expected value never comes from the code under test. If the verifier has to guess, the ticket is wrong, not the verifier. This includes an "optional extra case": name it with its full fixture, checked against the dispatch rules, or leave it out (#63).
- Objective, acceptance and test plan describe the same behaviour three times: scope, numbers, test layer and whether old cases change must agree in all three. Contradictions between them caused about four in ten rebuttals (D-046). Cross-read before marking Ready.

## Choosing the design the ticket fixes
- When a request offers alternative mechanisms, pick the one whose required test can be observed deterministically; write the choice and the reason into the ticket. When it describes a mechanism by analogy ("the same way X does it"), read X's code first: the parts named may not combine, and the ticket must choose one and say why.
- When a request describes a result by its effect rather than by an algorithm, choose the algorithm whose output matches that wording over the generic textbook one, and pin it with fixtures whose expected values differ between the candidates.
- When a request makes the work conditional on a measurement ("add X only if it is slow"), measure it yourself while opening and write the ticket for the branch the number picks, with a rule that the implementer hands in revise with its numbers if they land on the other side; a ticket with two alternative outcomes cannot get cases that are red before the change.
- When a request asks to make a tool or flag available, probe once whether it already is before designing: a cheap run can show it already works, which turns the change into an explicit grant and moves the red-before evidence to what the grant visibly changes.
- When a request exempts a situation from a new check, first choose the comparison's reference so the exemption holds by construction (compare against the current state of the thing checked, not a state taken from history), then add the literal exemption as a narrow guard; a reference taken from history turns every legitimate rewrite into a false violation.
- When a criterion depends on a config default or fallback, say which configuration triggers it (key left out, null, or empty). Config merges defaults under the user's values, so "unset" is ambiguous: a left-out key often takes the default, not the fallback (#156).
- When a new command or stage must be optional, look first for an existing optional one's built-in no-op and mirror it; a new exit code or outcome status for "not declared" costs a branch in every caller.
- When a ticket adds a repeated action on records that already exist (a reminder, a retry), space each repeat from the last one done rather than from a schedule fixed at creation, and say what the first pass after the upgrade does to the old records; otherwise a restart or an upgrade sends every missed repeat at once.
- Before a ticket adds a second store of a fact the system already keeps (a stamp, a status, a timestamp), list the existing stores and say which reader uses which and that the old one stays; one fact read from two places drifts.
- When a request adds a key to a shared state file, list every writer of that file and check that each keeps keys it does not know; a writer that rebuilds the file from the parts it knows erases the new key silently, and the loss shows only later as a setting that undid itself.
- When a request adds structure to a value many readers consume (a flat list gaining tiers), keep the old accessor's shape for those readers and add a new accessor for the structure; list the readers, including the ones open tickets add.
- When a request says "the newest" of several records, order them by a relation that cannot tie (ancestry of their commits) rather than by event stamps: two events of one run can share a second-resolution stamp.
- Before a ticket adds a share of a stored total, check that the total's source covers the part: a share out of an undercounted total can exceed it; fix the total in the same ticket and say which one owns the part.
- When a ticket moves code wholesale, give the mapping and mechanical checks in the ticket (a listing diff, a byte-identical comparison of each moved unit, a lost-lines count) and tell the reviewer to run them rather than read the moved bodies; the checks prove more for a fraction of the tokens.

## Writing for the verifier
- Where cases go follows the project's recorded convention when it has one; otherwise the feature's own test file or a new one. Either way the test plan names an exact spot, never "append to the end of" a catch-all file: in a shared module, a gap between two named existing classes, different for each ticket of the hand-in and for the implementer and the verifier of each. Tickets placed at the same spot conflict on every merge.
- The verifier writes its cases before the implementation exists and never sees the implementer's branch. Any seam the cases need (an env var naming a fake command, a function or class name, a flag) must be fixed in the acceptance text, not left to the implementer. A guessed interface is a full rewrite of the case set.
- Every verifier case must fail on the code before the change. An acceptance item that already holds today (a kept fallback, an unchanged precedence, "existing tests still pass") cannot be a verifier case; assign it to the implementer's own tests.
- A change that touches no product code (a test-only fix) has no verifier: no case can be red before it. Put the red-before evidence into the ticket as measured mutations for the implementer to run once by hand.
- A case that checks something is "still shown" must look for text rendered outside the part the ticket removes or hides; otherwise the change deletes the evidence and the case can never pass (#27).
- Permanent cases assert only structure that stays true. A one-time data copy, or content the loop itself keeps rewriting, is checked once in the hand-in; a byte-comparison case on it turns red later.
- When a test plan checks a record's field after a later stage (a ticket's field after it lands), first confirm that stage does not clear or rewrite the field; if it does, say which snapshot of the record the check reads (#157).
- Acceptance states what the user sees. DOM structure, style placement, currency and similar details are "per the product's existing convention" unless the ticket is about changing them.
- An "unchanged" item names every value it protects, per code path (which event each path writes, which cells keep their markup); an unnamed one gets filled from the ticket's vocabulary rather than from the code (#50). When a refused action must leave a record "unchanged", name what the comparison covers (which fields and state) and which run records still get written, so the verifier does not compare the whole row (#127). "Other assertions unchanged" is written only after checking the oracle; list the files checked.
- When an acceptance example applies a rule's predicate, check its edge fixtures (a lone member, an empty set of others) against the predicate's literal reading before writing the expected outcome: "all other members are done" is true when there are none (#136).
- A mutation you recommend must have been run red yourself, or be marked unmeasured.

## Verify the ticket's premises before opening it (D-033)
- Grep the tests for every assertion on the behaviour, text or markup the ticket changes: positive literal matches (a cell template, a constant, an entry of a list the ticket removes or reorders, an output string or attribute it removes), negative ones (assertNotIn of a tag such as '<form' or '<meta'), position pins (last, first, count) where the ticket adds a bullet, row or section, and every call of a function whose default changes (a default view, tab, filter or first entry). Search every test directory, not only the module that renders the value, and search the base branch the ticket will build on, not only the main checkout: acceptance classes added by tickets merged earlier in the same group pin the same values. Each case the change trips is named in the acceptance item and the test plan as an old case changed in place, with the lines the ticket may change; search the test files, not only the test plans you remember (#40, #41, #49, #143, #165, #175, #181).
- When a change widens an action's side effects, the old cases it breaks include tests whose fixture relies on the newly touched state staying as it was, not only tests that assert on that state directly; grep for the fixture's names, not just for the asserted word (#123).
- Before a ticket changes a rule of how the system behaves, look the rule up in the project's recorded decisions, and re-read that record's recent history before handing in: a request can reverse a ratified rule without saying so, and a new ruling can be recorded while you are still working.
- When a request states today's behaviour as its premise ("X only does Y"), check it against the area's acceptance tests before designing: a wrong premise can turn a requested addition into the reversal of a shipped rule, and the ticket must then name the reversal, the old cases it changes and what cancelling it would mean.
- Re-read, right before handing in, the live state of anything the hand-in names as open (a group, a dependency): it can land or close while you work, and a hand-in that names it is refused.
- A reproduction that needs two processes to overlap must hold one of them long enough on purpose and assert that the overlap happened (event order); otherwise a "works today" result may only be the race lost.
- When a premise can only be checked on a machine or OS this run cannot reach, build the ticket on a reading that already runs there and fails open (an unknown value changes nothing), and write into the ticket the exact commands that would check it on that machine.
- When asked to find the path that breaks an invariant, reproduce it on today's code first and compare the reporter's date with the date the invariant shipped: the report can predate the fix, and the ticket then hardens the invariant at its only writer instead of hunting a path that no longer exists.
- When a request re-sends the scope of a cancelled ticket, start from that ticket, its run logs and its branches: the earlier failure cause and reusable commits are the cheapest facts to write in. Cherry-pick its cases onto main in a scratch worktree to measure that they still apply and are red.
- Grep the callers of every function, string, DOM id and schema key that will change and list the files that move with them (D-H38). An omission is not blocked, but each one is an avoidable rebuttal.
- Count the golden files and snapshots the change will touch.
- A command cited on the ticket has been run at least once (its help suffices) before it is written down.
- Mark what was measured and what was inferred, separately.
- Before estimating cost, compare earlier estimates with the recorded cost of landed tickets (cache reads included); uncalibrated estimates have run several times low and mislead planning.

## Several tickets in one hand-in
- When tickets of one hand-in edit the same file, give each its own insertion point (a gap between existing classes or sections). When they rewrite one file, let the first ticket lay it out with one stub per later ticket under its own marker comment. When two must edit the same statement (one argparse block, one help line, one row builder), make one depend on the other; parallel edits inside one long function conflict at every merge.
- The same holds for shared fixtures: each ticket's addition to a fake agent goes in its own branch of the fake with a comment on the line, not in the fake's shared docstring.
- Ticket numbers are per pool; a dependency in another repo is written in prose, not in the dependency field (#648).

## Scope of the role
- Do not implement first. Feasibility needs one small piece of evidence, not a trial run. Spending implementer-scale effort on a ticket means you are doing the implementer's job.
- Too complex can be cut into "after this ticket", but the ticket stays complete; never route around the problem with a rename, a second field or parallel shapes (D-018).

## What to trust
- Numbers from sub-workers only when labelled as measured; the repo's design docs and recorded decisions.
- Before reading an incident site, ask whether that file is an intermediate state of a mutation in progress.
- A user's ruling means what its words say. Before reading it more narrowly, trace the narrowed case through everything that depends on it and test it on the commonest configuration, not only on the ruling's own example (#134).

## Revising on a rebuttal
- One round ends in one of two ways: the ticket text is fixed and goes back to the worker, or the choice is the user's and goes up as a framed question (question, options, recommendation). Never patch code or other tickets instead.
- If the worker misread the ticket, the ticket is still the thing to change: write the clarification in so the next reader cannot misread it (D-041).
- When a worker blames the cases, first check that the worker's branch contains the verifier's latest cases commit: after a cases-wrong revise, a round started in parallel with the verifier can still be running the cases that were thrown out (#156). Then read the cases at the head of the verifier's own branch, not the worker's copy, and run them on the worker's branch with the proposed fix before accepting it; a diagnosis can be right while its one-line fix is still wrong (#39, #50).
