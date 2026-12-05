# Migrating a project to the KeepDAG names

KeepDAG used to have another name. D-128 removed it everywhere: the environment variables that
carried its two-letter prefix are now `KEEPDAG_*`, the per-user folder is `~/.keepdag/`, and the
clone is `../keepdag` in every template. **There is no fallback**: a variable under its old name is
not read at all, so a project that still sets one runs as if it were unset.

The one exception is the per-user folder: the first KeepDAG command that needs it moves the old
folder to `~/.keepdag` (one rename, one line on stderr). If both folders exist, `~/.keepdag` is used
and every process prints one warning naming the old folder until you delete it.

## What was renamed

### Environment variables

| Old | New | What it is |
| --- | --- | --- |
| `AC_HOME` | `KEEPDAG_HOME` | the KeepDAG clone `actl` runs from (set by `actl`) |
| `AC_ROOT` | `KEEPDAG_ROOT` | the project root (set by `actl`; also read to pick the project) |
| `AC_CONTROL_DIR` | `KEEPDAG_CONTROL_DIR` | the clone's `scripts/` folder (set by `actl`) |
| `AC_CODE_ROOT` | `KEEPDAG_CODE_ROOT` | the tree a test command runs on |
| `AC_TEST_OUT` | `KEEPDAG_TEST_OUT` | the folder a test command writes `result.json` into |
| `AC_TEST_MODE` | `KEEPDAG_TEST_MODE` | why the tests run: `branch`, `base`, `full`, `rerun`, `release`, ... |
| `AC_TEST_TIMEOUT` | `KEEPDAG_TEST_TIMEOUT` | the test command's time limit in seconds |
| `AC_TEST_SHARD` | `KEEPDAG_TEST_SHARD` | set in one shard of a sharded `full` run |
| `AC_TICKET` | `KEEPDAG_TICKET` | the ticket under test, when there is one |
| `AC_RUN_ID` | `KEEPDAG_RUN_ID` | the id of this test run |
| `AC_JUNIT_FILE` | `KEEPDAG_JUNIT_FILE` | the junit adapter's per-file report path |
| `AC_JUNIT_XML` | `KEEPDAG_JUNIT_XML` | the junit adapter's report path |
| `AC_ACCOUNTS_DIR` | `KEEPDAG_ACCOUNTS_DIR` | the accounts registry |
| `AC_COOLDOWN_FILE` | `KEEPDAG_COOLDOWN_FILE` | the machine-wide quota cooldown file |
| `AC_MACHINE_DIR` | `KEEPDAG_MACHINE_DIR` | the machine folder (machine slots) |
| `AC_REPORTS_DIR` | `KEEPDAG_REPORTS_DIR` | where `scripts/status.py` writes reports |
| `AC_TICKETS_DIR` | `KEEPDAG_TICKETS_DIR` | the ticket folder `scripts/event.py` uses |
| `AC_WORKTREE_DIR` | `KEEPDAG_WORKTREE_DIR` | the worktree folder `scripts/wtbase.sh` uses |
| `AC_SESSION_HOOK` | `KEEPDAG_SESSION_HOOK` | `0` turns the session-start hook off |
| `AC_REHEARSE_PLAN` | `KEEPDAG_REHEARSE_PLAN` | the plan `actl doctor --rehearse` hands to its child |
| `AC_CGROUP_ROOT` | `KEEPDAG_CGROUP_ROOT` | host probe override (cgroup root) |
| `AC_MEMINFO` | `KEEPDAG_MEMINFO` | host probe override (`/proc/meminfo`) |
| `AC_PROC_ROOT` | `KEEPDAG_PROC_ROOT` | host probe override (`/proc`) |
| `AC_PS` | `KEEPDAG_PS` | host probe override (`ps`) |
| `AC_SYSCTL` | `KEEPDAG_SYSCTL` | host probe override (`sysctl`) |
| `AC_VM_STAT` | `KEEPDAG_VM_STAT` | host probe override (`vm_stat`) |
| `AC_NOT_IN_PROJECT` | `KEEPDAG_NOT_IN_PROJECT` | shell variable in `scripts/wtbase.sh` (the "not inside a project" message) |
| `AC_GATE_LOG`, `AC_GATE_RUN_ID`, `AC_GATE_TICKET`, `AC_NO_INBOX`, `AC_ROUND` | `KEEPDAG_GATE_LOG`, `KEEPDAG_GATE_RUN_ID`, `KEEPDAG_GATE_TICKET`, `KEEPDAG_NO_INBOX`, `KEEPDAG_ROUND` | KeepDAG's own test harness only |
| `AC_TEST_BOARD`, `AC_TEST_CALLS`, `AC_TEST_FIXTURE`, `AC_TEST_LOG`, `AC_TEST_SCRIPTS`, `AC_TEST_TRIPWIRE` | `KEEPDAG_TEST_BOARD`, `KEEPDAG_TEST_CALLS`, `KEEPDAG_TEST_FIXTURE`, `KEEPDAG_TEST_LOG`, `KEEPDAG_TEST_SCRIPTS`, `KEEPDAG_TEST_TRIPWIRE` | KeepDAG's own test harness only |
| `AC_TEST_FAKE_PREFLIGHT`, `AC_TEST_FAKE_REGRESSION`, `AC_TEST_FAKE_RUN`, `AC_TEST_FAKE_SELECT` | `KEEPDAG_TEST_FAKE_PREFLIGHT`, `KEEPDAG_TEST_FAKE_REGRESSION`, `KEEPDAG_TEST_FAKE_RUN`, `KEEPDAG_TEST_FAKE_SELECT` | KeepDAG's own test fixture only |

### Folders, files and names

| Old | New |
| --- | --- |
| `~/.agent-control/` (accounts registry, `cooldown.json`, `machine/`) | `~/.keepdag/` (moved automatically, see above) |
| `<account folder>/.agent-control-chrome-shim` | `<account folder>/.keepdag-chrome-shim` (written again on the next agy run; delete the old file) |
| `<git dir>/agent-control-fetched` (doctor's fetch stamp) | `<git dir>/keepdag-fetched` (the next `actl doctor` fetches once) |
| `actl version` line `ac_sha=` | `keepdag_sha=` |
| `controller.lock` key `ac_sha` | `keepdag_sha` |
| `result.json` key `ac_test_mode` (written by the shipped adapters) | `keepdag_test_mode` |
| `actl doctor` first line `agent-control <sha> at <clone>` | `KeepDAG <sha> at <clone>` |
| launchd labels `com.agent-control.<name>.controller` / `.board` | `com.keepdag.<name>.controller` / `.board` |
| launchd logs `~/Library/Logs/agent-control/` | `~/Library/Logs/keepdag/` |
| systemd units `agent-control-<name>-controller.service` / `-board.service` | `keepdag-<name>-controller.service` / `-board.service` |
| the clone next to the project, `../agent-control` | `../keepdag` |
| template test adapter `scripts/ac-tests.sh`, argv[0] `ac-test` | `scripts/keepdag-tests.sh`, argv[0] `keepdag-test` (your own file name may stay) |

## Checklist for an existing project

Do this with the controller and the board stopped, from the project root. Review every diff
before you commit it; the commands only print or rewrite text, they run nothing else.

1. Find what still uses the old names (`docs/DECISIONS.md` and other records of what was said may
   keep them):

   ```sh
   git grep -nE 'agent-control|(^|[^A-Za-z0-9_])AC_[A-Z0-9_]|ac_test_mode|ac_sha'
   ```

   The usual places: the project's test adapter (it reads `AC_TEST_OUT`, `AC_CODE_ROOT`,
   `AC_TEST_MODE`, ... and may write `ac_test_mode` into `result.json`), `board/config.json` command
   strings (`tests.*`, `devloop.release`, `devloop.agents`, `devloop.pool`), `CLAUDE.md` and
   `AGENTS.md` (paths `../agent-control/...`), `.claude/settings.json` hooks
   (`../agent-control/scripts/session-hook.sh`), CI files and shell profiles that export `AC_*`.

2. Rewrite them (perl, because the `sed` of macOS has no word boundaries):

   ```sh
   git grep -lzE 'agent-control|(^|[^A-Za-z0-9_])AC_[A-Z0-9_]|ac_test_mode' -- . ':!docs/DECISIONS.md' \
     | xargs -0 perl -pi -e 's/(?<![A-Za-z0-9_])AC_(?=[A-Z0-9_])/KEEPDAG_/g;
                            s/\bac_test_mode\b/keepdag_test_mode/g;
                            s/\bac_sha\b/keepdag_sha/g;
                            s#\.agent-control#.keepdag#g;
                            s#agent-control#keepdag#g'
   git diff
   ```

   The last substitution turns every remaining `agent-control` into `keepdag`; where it was the
   product's name in prose, write `KeepDAG` instead.

3. Rename the clone, then check that `actl` runs from it:

   ```sh
   mv ../agent-control ../keepdag
   ../keepdag/bin/actl version          # prints keepdag_sha=...
   ../keepdag/bin/actl doctor
   ```

   The default ticket pool lives inside the clone (`<clone>/pools/<project>`) and moves with it.
   A `devloop.pool` set to a path under the old clone must be edited (step 2 does it).

4. User services. launchd: unload the old jobs (`launchctl bootout gui/$(id -u)/com.agent-control.<name>.controller`
   and `.board`), delete the old plists, write new ones from `devloop/README.md` (labels
   `com.keepdag.<name>.*`, logs under `~/Library/Logs/keepdag/`) and load them. systemd:
   `systemctl --user disable --now agent-control-<name>-controller.service agent-control-<name>-board.service`,
   write `keepdag-<name>-*.service` from `devloop/README.md`, then
   `systemctl --user daemon-reload && systemctl --user enable --now keepdag-<name>-controller.service keepdag-<name>-board.service`.

5. Start the controller again. Its first command moves `~/.agent-control` to `~/.keepdag` and says
   so on stderr; nothing else needs to be done for the accounts registry, the cooldown file or the
   machine folder. A project that set `devloop.accounts_dir` keeps that folder.
