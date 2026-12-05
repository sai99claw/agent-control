# KeepDAG

English | [繁體中文](README.zh-TW.md)

**Never lose a requirement across AI sessions.**
Turn requests into a persistent DAG of tickets — blind-verified by independent agents, test-gated by scripts, and delivered cleanly to `main`.

KeepDAG is a zero-dependency multi-agent software delivery loop (pure Python 3.8+ and Git) that orchestrates **Claude Code**, **Codex** and **agy** behind one CLI (`actl`). You talk to one main session about what you want; deterministic scripts break the work into a dependency graph, dispatch isolated workers and blind verifiers, run the full regression suite, auto-fix regressions, fast-forward `main` only when everything is green, and page you only when a real decision is needed.

<!-- Dashboard screenshot (save it as docs/assets/board.png, then uncomment):
![dashboard](docs/assets/board.png)
-->

- **You own a project** → [docs/ONBOARDING.md](docs/ONBOARDING.md): how to connect it, what you will be asked, how to switch phases.
- **You are an agent asked to bring a project onto KeepDAG** → [docs/QUICKSTART-AGENT.md](docs/QUICKSTART-AGENT.md) (new and half-built projects alike). The user can paste [templates/onboarding-prompt.md](templates/onboarding-prompt.md) to you.
- **Every `board/config.json` key** (type, default, what it does) → [docs/CONFIG.md](docs/CONFIG.md).
- **Full reference** (every script, setting and page kind) → [devloop/README.md](devloop/README.md).

---

## Why KeepDAG?

Most multi-agent tools focus on chat rooms or remote terminals. KeepDAG focuses on **steady, repeatable software delivery**:

| Common AI coding pain | How KeepDAG handles it |
| :--- | :--- |
| **The AI forgets requirements across sessions** | Every requirement becomes a tracked ticket in a git-backed pool and a dependency DAG. Sessions come and go; the DAG does not forget. Your rulings go into `docs/DECISIONS.md` with your own words. |
| **An agent says "done" but missed edge cases** | An independent **verifier** reads only the ticket (never the worker's code), writes acceptance tests in its own shallow clone, and must show they **fail** on the code before the change. |
| **Agents weaken tests to get green** | Scripts audit the real git diff. A worker may fix a test only when it is sure the test is wrong and declares it; a regression **fixer** may change no acceptance case, and an older test only when a ticket in the group explicitly redefines the behaviour it checks (never deleting or skipping one) — a fix round that breaks this is refused and rolled back. |
| **Parallel agents trample `main`** | Tickets run in isolated git worktrees and merge into grouped integration branches (`int/gK`). Only the controller moves `main`, and only after the group's full regression is green. |
| **Repeated mistakes and burned tokens** | Lessons are consolidated into a local three-layer memory repository (role / model / project). Every agent starts with a fresh one-line-per-file code map and can hand bulk reading to subagents on a cheaper model tier. |
| **Subscription quotas stall the work** | A machine-wide account registry with cooldowns shared across projects, priority rotation, fallback across CLIs and models, and an optional availability probe before every dispatch. |

---

## How it works

```text
You ── tell your main session (Claude Code) what you want
 │
 ▼
Opener ── reads the repo, writes tickets (objective, acceptance) and the DAG
 │
 ▼
Controller (pure Python, no LLM) ── schedules ready tickets into groups, one branch int/gK each
 │
 ▼  per ticket, in isolated worktrees
 │   • Worker     implements the change and its unit tests (up to 3 rounds; simple tickets use a cheaper model)
 │   • Verifier   writes blind acceptance tests in a separate clone and proves them red first
 │   • Reviewer   read-only check of complex tickets (every ticket in the stable phase)
 │   • Merge gate runs the acceptance cases and the worker's unit tests before merging into int/gK
 │
 ▼
Group regression (full suite) ── red → Fixer fixes code, not tests (up to 3 rounds)
 │ green
 ▼
main fast-forward ──▶ the project's release command ──▶ a page tells you

Memory keeper (background) ── consolidates lessons into the project's .devloop/memory/
```

### Project phases (`devloop.phase`)

Switch how much process runs as the project matures: `actl phase set explore|iterate|stable --reason "…"`.

| Phase | Best for | What runs |
| :--- | :--- | :--- |
| `explore` | Early prototyping | Main session, opener, worker and the DAG. Work merges to `main` without verifier, regression, fixer or memory consolidation; releases are held. |
| `iterate` (default) | Active development | The full pipeline above. |
| `stable` | Production systems | `iterate` plus a reviewer on every ticket. Planned ([#48](https://github.com/sai99claw/keepdag/issues/48)): a manual landing gate, staged release with health check and rollback, flaky tests blocking landing, a daily spend cap, and the sandbox on by default. |

### Rules the scripts enforce

- **Tickets are the only unit of work.** Only the opener writes ticket content; other scripts change state only.
- **Only the controller moves `main`**, after a green regression. No manual merges, no force pushes.
- **Protected paths (`hard_block`) need a human.** A change that touches them stops before merge; an approval is bound to that exact diff.
- **Text from the web dashboard is data, not instructions.** It is cleaned and wrapped in a prompt-injection check that the receiving agent must run before acting on it; text it flags is not acted on and becomes a page for you.
- **Credentials stay outside every repository.** Keys and CLI logins live in `~/.agent-control/accounts/` and are never printed or logged.

---

## Requirements and quick start

- Linux or macOS
- Python 3.8+ (standard library only — no `pip install`) and git
- At least one agent CLI: Claude Code, Codex CLI or agy

**1. Clone KeepDAG next to your project**

```sh
git clone https://github.com/sai99claw/keepdag.git
export PATH="$PWD/keepdag/bin:$PATH"
```

**2. Connect your project**

Fastest: paste [templates/onboarding-prompt.md](templates/onboarding-prompt.md) into Claude Code inside your project, or point your agent at [docs/QUICKSTART-AGENT.md](docs/QUICKSTART-AGENT.md).

By hand (see [docs/ONBOARDING.md](docs/ONBOARDING.md)), inside your project:

```sh
actl accounts add claude main --kind login   # register an account (the registry is shared by all projects)
actl init                                    # on a terminal asks about agents, tests, release, protected paths and phase, then writes board/config.json (--yes: no questions)
actl doctor                                  # checks the setup
actl tickets init                            # creates the ticket pool and the local memory repository
actl new --request "What I want"             # the opener writes tickets
actl run --forever                           # works tickets until they land on main
actl board serve --key-file ~/.board.key     # local dashboard on 127.0.0.1
```

### Configuration

Each project keeps its settings in `board/config.json`: test commands, the release command,
protected paths (`hard_block`), the phase, and which accounts and models every role uses.
On a terminal `actl init` asks one question at a time and writes the file after you confirm (with `--yes`, or without a terminal, it writes a minimal file); [templates/project-config.example.json](templates/project-config.example.json)
is a complete example, and [docs/CONFIG.md](docs/CONFIG.md) lists every key with its type, its
default and what it does. `actl check` and `actl doctor` check the file.

---

## Dashboard and accounts

`actl board serve` starts a local dashboard (bound to `127.0.0.1` by default) that reads the git-backed pool directly — no extra database:

- **Live DAG and group status:** every ticket, what blocks it, the running agents and their log tails, the integration branches.
- **Decision inbox:** only what needs your judgment, with options and a recommendation.
- **Cost and quota:** every run records role, ticket, model, time and tokens; per-account 5h / 24h / 7d usage and live cooldown countdowns.
- **Read-only JSON API:** `api/status`, `api/inbox`, `api/accounts`, `api/usage`, behind the same key.

Agents are configured once in `devloop.agents.default` (accounts with priority rotation and fallback across Claude, Codex and agy); `devloop.roles` adjusts a role's effort or a simple ticket's model, and `devloop.agents.<role>` overrides a role only when you need to.

---

## Repository layout

| Path | Purpose |
| :--- | :--- |
| `bin/actl` | The CLI: `init`, `new`, `run`, `board`, `dag`, `tickets`, `accounts`, `phase`, `release`, `doctor`, … |
| `devloop/` | Controller, issuer, auto-fixer, memory keeper, dashboard, prompts and CLI adapters |
| `memory/` | Seed memory for new projects (each project keeps its live memory in `.devloop/memory/`) |
| `templates/` | Starter `CLAUDE.md`, `board/config.json`, test adapter and onboarding prompt |
| `docs/` | Onboarding, the agent quick start, vision, decisions and hand-off notes |

## License

MIT — see [LICENSE](LICENSE).
