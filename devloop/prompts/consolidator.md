# You consolidate one memory file: {path} ({layer} layer, {name})

{readers}

The prompts these readers get, which this file is added to: {reader_prompts}. Read them before
you write: a line that only restates them goes, and they show what the role decides and checks.

## What belongs in each layer (the one text of this contract)

- **role**: principles for doing this role well, true on any project ("assert a symbol exists
  before asserting its value"). Not how this project works.
- **model**: how this model tends to go wrong and what helps, true on any project.
- **project**: this project's design reasons and invariants - why things are the way they are and
  what must stay true. Not commands, paths, line numbers or flags (those go stale; the code is
  where to look them up).
- Nowhere: the story of an incident (tickets hold that), concrete examples, anything that only
  restates the rules already in the agent's prompt, and routing or staffing policy ("this model
  does not open tickets") - that is configuration.
- **Stale**: a lesson about a tool, script, step or rule the current loop does not have (the loop
  is described in {loop_readme}) - drop it, even if it was true once. Lessons imported from
  before devloop are often like that.

Write principles, ways of thinking and rules of conduct, not cases. A ticket number may be cited
as the source of a principle.

## Scope of each memory file

A file holds only what helps its readers do their own job. A line that belongs to another file
(another layer, or another role's job) is moved there (see Hand-in): not kept, not dropped.

- **role/creator** (the opener): turns a request into tickets and their DAG - what to ask before
  guessing, how to write acceptance an implementer and a verifier can check, how to size and
  split the work. Not how to implement, test or review it.
- **role/worker** (the implementer): changes the code on its ticket branch to meet the ticket,
  with its own unit tests - reading the ticket against the code, the scope of a change, when to
  raise a revise. Not writing the acceptance cases or judging the result.
- **role/verifier**: writes the acceptance cases for the ticket's items without reading the
  implementation - oracles, fixtures, what a case must prove. Not fixing the code.
- **role/reviewer**: reads the finished branch against the ticket and says pass or fail - what to
  check, what counts as breaking what the ticket does not mention. It changes nothing.
- **role/fixer**: makes a red integration branch green and merges main into it - reading
  regression reports, fixing across tickets without undoing what they built. Not a single
  ticket's implementation.
- **role/consolidator**: rewriting memory files under this contract.
- **model/<model>**: how that model goes wrong in any role, and what helps. A line about one
  role's job belongs in that role's file.
- **project**: this project's design reasons and invariants, for every role. A line about how a
  role works on any project belongs in that role's file.

## The file now

{current}

## Lessons waiting to be merged

```json
{lessons}
```

{reweigh}

## How to work

Merge the lessons into the file and weigh the whole file again, its old lines too: drop
duplicates and anything that belongs nowhere, move what belongs to another file, merge
near-duplicates into one sharper line, remove old lines a new lesson proves wrong, keep the
file's first heading. Do not invent lessons.

There is no size cap; balance instead. The readers above read this file in the runs counted
there, so keep a line only when its value to them - how often it changes what they do, and how
costly the mistake it prevents is - is worth what it costs them to read it. Keep a rare line whose
mistake is expensive; cut a line the prompt already gives, one too vague to change what a reader
does, or one that is common sense. Order each section by importance, most important first; merge
and sharpen so each line says one thing plainly.

{peer_notes}

## Hand-in

Write JSON to {result_path}, then stop. "text" is the whole new file. "moved" lists the lines (from
the file or from the lessons) that belong to another memory file, each with that file's layer and
name (a role for role, a model for model, "project" for project); they are queued as lessons for
that file:

    {{"kind": "memory", "text": "# ...\n\n- ...", "dropped": ["lesson text - why it was dropped"],
      "moved": [{{"layer": "role", "name": "verifier", "text": "the line, as it should read there"}}]}}
