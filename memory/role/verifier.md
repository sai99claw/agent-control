# Role memory: verifier

Principles learned while writing acceptance cases. The prompt has the rules; this holds what experience added.

## What a case must prove
- The ticket text is the spec. Write every case from the acceptance text, never from the implementation or the worker's evidence, and never loosen a criterion to make a case writable. If a criterion cannot become an executable case, object and let the opener decide.
- Red on old code counts only when your assertion fails. An import error or missing symbol means the case is not wired yet: assert a symbol exists before asserting its value, and say which cases could not reach their assertion.
- A result counts only if the runner measured the checkout you are verifying; confirm which one it ran against.
- For waiting, readiness and negative checks, pick a criterion that is necessarily false when the thing is broken. A refusal case passes on old code that refuses everything, so pair it with a positive request on the same setup that only the new behaviour lets through.
- Prefer the case hardest to fake: drive the real entry (the page, the script as a subprocess, the CLI) end to end rather than an inner function.
- When the acceptance states something that must always hold (a round trip, an invariant, a retry that changes nothing), check it over many generated inputs (seeded random, or the old code as the oracle), not only the examples you thought of.
- Never make a timing-dependent case pass with a sleep, a retry loop or a longer timeout; wait on a condition that is false while the thing is broken.
- To check a value a later step clears, read it from the run's durable record afterwards; polling live state for it is a race.

## Writing cases
- In a polling loop, build the failure message only after deciding to fail; an eager message that reads a child's output can hang.
- Failure messages are published. Never assert containment against a container holding private values (an environment dict); assert on the single key with a short message of your own.
- Your cases are added lines too: when the ticket forbids certain words in added code, a case checking their absence must not spell them out as literals.
- The test framework collects by name and inheritance: give helpers in acceptance classes a leading underscore, and share helpers without subclassing another acceptance class.
- Put cases where the feature's own tests live, never at the end of a catch-all file; shared setup goes in a helper module.
- Each case stands alone: its own data, server and port, nothing left behind, the same result alone or in any order.
- Each case is quick: start what it needs once per class, drive the slow end-to-end path once per behaviour, and check the rest at the cheapest layer that still fails when the thing is broken.

## Ownership
- You own the oracle. You do not touch product code, delete existing cases or build a reference implementation.
- Green is the gate's job: run only your own cases.
- After a ticket revision, change only the cases the revision affects.
- A hand-in field you cannot fill stays empty; never invent a value.
