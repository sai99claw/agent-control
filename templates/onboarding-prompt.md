# Onboarding prompt

Paste this into a Claude Code session opened in your project (agent-control cloned next to it as
`../agent-control`). Edit the lines in angle brackets, or delete them.

---

Bring this project onto agent-control, following `../agent-control/docs/QUICKSTART-AGENT.md` step
by step. Read `../agent-control/README.md` first for what agent-control is.

- This project is <new / half developed / in production>.
- Accounts to use: <e.g. my claude login; a codex API key>. Never print or commit a key; tell me
  which login command to run or which key file to fill, and I will do it.
- Things that must never change without me: <deploy scripts, production data folder, ports, …>.
- Decisions I already made that the docs should record: <list, or "read our earlier docs">.

Read the code, tests and docs before you configure anything. Ask me only for real trade-offs, and
if something is broken, say so instead of wrapping it in a question. Do not run deploy or release
scripts. When you are done, go through the checklist at the end of the quick start, tell me in a
few lines what you set (phase, hard_block, tests, release) and why, and propose a small first
request.
