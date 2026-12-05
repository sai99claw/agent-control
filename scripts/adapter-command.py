#!/usr/bin/env python3
"""A whole-suite test adapter: one shell command, one test id (`all`).

    KEEPDAG_TEST_OUT=<dir> python3 scripts/adapter-command.py --command 'go test ./...' full
    KEEPDAG_TEST_OUT=<dir> python3 scripts/adapter-command.py --command 'go test ./...' run all

For a project whose runner has no built-in adapter (go test, cargo test, make test, an npm test
script without a junit reporter): `actl init` writes `tests.run` and `tests.full` as this script
with the project's own command, so testiface gets a valid `result.json` (schema 1) instead of an
unmeasured run. The whole suite is one id, `all`: `full` reports it, `run all` runs the command
again; any other id gets an `error` row (`run` reports every passed id). It is coarse on purpose —
a project that wants one id per test writes its own `tests.run` / `tests.full` (or uses the
unittest or junit adapter).

The command runs with `sh -c` in the cwd testiface gives (the code root); its output goes to
`$KEEPDAG_TEST_OUT/<run|full>.log`. Exit codes: 0 the command exited 0 · 1 it did not (or an id other
than `all` was asked) · 2 could not run (usage, no `KEEPDAG_TEST_OUT`, no ids for `run`).
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime

SCHEMA = 1
ALL = "all"
TAIL = 40
USAGE = "usage: adapter-command.py --command <shell command> run <id>... | full"


def fail(text):
    sys.stderr.write("adapter-command: %s\n" % text)
    return 2


def row(test_id, status, message=None, seconds=None, traceback=None):
    return {"id": test_id, "status": status, "message": message, "exception": None, "file": None,
            "line": None, "seconds": seconds, "traceback": traceback}


def run_command(command, log_path):
    """(status, message, seconds, tail of the output or None) of one run of `command`."""
    clock = time.monotonic()
    with open(log_path, "a", encoding="utf-8") as log:
        log.write("==== %s\n" % command)
        log.flush()
        done = subprocess.run(["sh", "-c", command], stdout=log, stderr=log)
    seconds = round(time.monotonic() - clock, 3)
    if done.returncode == 0:
        return "pass", None, seconds, None
    try:
        with open(log_path, encoding="utf-8", errors="replace") as log:
            tail = "".join(log.readlines()[-TAIL:]).strip() or None
    except OSError:
        tail = None
    return "fail", "%s exited %d (output in %s)" % (command, done.returncode,
                                                    os.path.basename(log_path)), seconds, tail


def main(argv):
    if len(argv) < 3 or argv[0] != "--command" or not argv[1].strip() or argv[2] not in ("run", "full"):
        return fail(USAGE)
    command, mode, passed = argv[1], argv[2], []
    for one in argv[3:]:
        if one not in passed:
            passed.append(one)
    if mode == "full" and passed:
        return fail(USAGE)
    if mode == "run" and not passed:
        return fail("run: no ids given")
    out = os.environ.get("KEEPDAG_TEST_OUT")
    if not out:
        return fail("KEEPDAG_TEST_OUT is not set")
    out = os.path.abspath(os.path.expanduser(out))
    os.makedirs(out, exist_ok=True)
    log_name = "%s.log" % mode
    log_path = os.path.join(out, log_name)
    open(log_path, "a", encoding="utf-8").close()
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    clock = time.monotonic()
    rows = []
    if mode == "full" or ALL in passed:
        status, message, seconds, tail = run_command(command, log_path)
        rows.append(row(ALL, status, message, seconds, tail))
    for one in passed:
        if one != ALL:
            rows.append(row(one, "error", "this project's tests run as one id, %s (tests.run is "
                            "adapter-command.py): run %s instead" % (ALL, ALL)))
    doc = {"schema": SCHEMA, "command": mode, "keepdag_test_mode": os.environ.get("KEEPDAG_TEST_MODE") or None,
           "started": started, "seconds": round(time.monotonic() - clock, 3), "ids": rows,
           "environment_suspect": [], "log": log_name}
    path = os.path.join(out, "result.json")
    tmp = path + ".tmp%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, path)
    return 1 if any(r["status"] in ("fail", "error") for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
