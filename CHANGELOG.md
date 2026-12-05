# Changelog

All notable changes to KeepDAG are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). How a release is cut:
[docs/RELEASING.md](docs/RELEASING.md).

## [Unreleased]

## [0.1.0] - 2026-12-04

First versioned release. KeepDAG turns requests into a persistent, git-backed DAG of tickets and
drives them to `main` with independent agents (Claude Code, Codex CLI, agy) behind one CLI,
`bin/actl`. Python 3.8 or newer (standard library only) and git; Linux and macOS.

### Added

- **One CLI, `actl`**: `init`, `new`, `run`, `tickets`, `dag`, `phase`, `release`, `board`,
  `accounts`, `doctor` (with `--rehearse`), `migrate`, `check`, `test` and `version`. `actl
  version` prints `version=<VERSION>` first, then the clone, its commit and the project it resolves.
- **Opener** (`actl new --request "…"`): an agent reads the repository and writes tickets (objective,
  acceptance) and their dependency DAG into a git-backed ticket pool; revisions and the user's
  answers (`--revise N --decision revise|retry|cancel`) go through the same path.
- **Controller** (`actl run`, `--forever` to keep watching): no LLM; schedules ready tickets into
  groups, one integration branch `int/gK` each, under a parallelism limit; groups form one chain
  ordered by the DAG.
- **Per ticket, in isolated worktrees**: a worker implements the change and its unit tests (up to
  3 rounds); a blind verifier writes acceptance cases from the ticket alone in its own clone and
  must show them red on the code before the change; a read-only reviewer for complex tickets; a
  merge gate runs the cases and the worker's tests before merging into the group branch. Workers
  and verifiers can hand a ticket back for revision; a running ticket can be handed off to another
  agent chain (`actl tickets handoff N [--fresh]`).
- **Group regression**: preflight, quick and the full suite; 1–5 failing ids are re-run once and
  the ones that pass are reported as flaky. Red → `auto_fixer` fixes code on the integration branch
  (up to 3 rounds) and is refused if it changes tests. Green → `main` fast-forwards (only the
  controller moves `main`) and the project's `devloop.release` command runs, with a documented
  exit-code and stage-line contract; `actl release pause|resume` and `actl tickets release gN`.
- **Pages instead of polling**: `created`, `landed`, `decision`, `env`, `idle`, `cancelled`,
  `phase`; `actl tickets inbox`, `ack` and `wait` (blocks until a new page arrives).
- **Protected paths (`hard_block`)**: a change that touches them stops before merge; `actl tickets
  approve N --page P` approves exactly that diff (fingerprint-bound).
- **DAG editing by the main session**: `actl dag dep`, `actl dag move`, `actl dag after`.
- **Project phases** (`actl phase set explore|iterate|stable`): `explore` skips verifier,
  regression, fixer, memory consolidation and automatic releases; `iterate` is the full loop;
  `stable` adds a reviewer on every ticket.
- **Accounts**: a machine-wide registry (`actl accounts list|add`, login or API key per account)
  shared by all projects, with priority rotation, cooldowns, fallback across CLIs and models, an
  optional availability probe before dispatch, and `actl tickets login-ok` after a re-login.
- **Machine slots** (`machine_slots`) cap heavy runs across projects on one machine.
- **Optional write sandbox** (`devloop.sandbox`): agents may write only to their worktree, run
  directory, temp dir, account folder and listed paths.
- **Memory**: lessons consolidated by a background memory keeper into a per-project three-layer
  memory repository (role / model / project), kept out of the project's own branch.
- **Code map**: each agent run gets a fresh one-line-per-file map of its tree.
- **Dashboard** (`actl board serve`, bound to 127.0.0.1, optional key file): live DAG and group
  status, running agents and log tails, the decision inbox, cost and quota per account, role and
  model, and a read-only JSON API (`api/status`, `api/inbox`, `api/accounts`, `api/usage`). Text
  sent from the board passes a prompt-injection check before an agent sees it.
- **Test interface** (`tests.*` in `board/config.json`): built-in `unittest` and `junit` adapters
  with one `result.json` row per test id, parallel `full` runs sharded per module, stall and time
  limits with stack dumps, and environment-suspect detection.
- **Doctor**: `actl doctor` checks the project config and every configured agent command;
  `--rehearse` also runs preflight and one test run per layer under each agent environment.
- **Versioning**: a `VERSION` file, this changelog, GitHub Actions CI (the full suite on
  Python 3.8, the oldest supported, and on 3.13) and a tag-driven release workflow.

### Fixed

- Python 3.8 support, which the README claimed but nothing checked: replaced
  `os.waitstatus_to_exitcode` (3.9+), `glob.glob(root_dir=)` (3.10+) and
  `sys.stdlib_module_names` (3.10+, in a test); devloop scripts line-buffer stderr on 3.8 as 3.9+
  does, so stderr logs no longer lag; the statistical fail-fast now stops a wave of failing
  subTests inside one test method on Python before 3.11 too.

### Known limitations

- No type annotations anywhere in the code base.
- One maintainer.
- The `stable` phase only adds the reviewer on every ticket. Its other gates — a manual landing
  gate, a staged release with health check and rollback, flaky tests blocking landing, a daily
  spend cap and the sandbox on by default — are planned
  ([#48](https://github.com/sai99claw/keepdag/issues/48)), not implemented.
- The write sandbox is off by default, and the agent adapters turn the CLIs' own sandboxes off.
- No Windows support. CI runs on Linux only; macOS is supported but not tested in CI.
- Not packaged: install by cloning the repository and putting `bin/` on `PATH`.
- The full test suite takes about 15 minutes on a 4-core machine.
- Many code comments, design documents and the decision log (`docs/DECISIONS.md`,
  `docs/HANDOFF.md`) are written in Traditional Chinese.

[Unreleased]: https://github.com/sai99claw/keepdag/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/sai99claw/keepdag/releases/tag/v0.1.0
