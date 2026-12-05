#!/usr/bin/env python3
"""A's built-in junit adapter: `tests.adapter: "junit"` (devloop/README.md "Built-in adapters").

    KEEPDAG_TEST_OUT=<dir> python3 scripts/adapter-junit.py run 'test/tree.test.mjs.Tree.adds a node'
    KEEPDAG_TEST_OUT=<dir> python3 scripts/adapter-junit.py full

Config: `tests.junit` of `KEEPDAG_ROOT/board/config.json`:
`files` (glob patterns relative to `KEEPDAG_CODE_ROOT`, `**` recursive), `command` (a shell string run
once per test file with `KEEPDAG_JUNIT_FILE` and `KEEPDAG_JUNIT_XML` set) and `report` (null = the command
writes `$KEEPDAG_JUNIT_XML` under `KEEPDAG_TEST_OUT/junit/`; a path = the fixed file the runner writes).

The command runs once per file because node:test's junit report does not say which file a test
came from (measured on node 22.23.5). No name filter is passed: `run` runs whole files and keeps
only the rows of the asked ids. A row id is `<file>.<suite>...<name>`.

Exit codes: 0 no fail/error row · 1 a fail/error row · 2 could not run (bad config, no
`KEEPDAG_TEST_OUT`, no ids, no file, a missing or broken report, no row at all; no result.json).
"""

import glob
import json
import math
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import status  # noqa: E402  event (config / roots)

event = status.event

SCHEMA = 1
SKIP_WITHOUT_REASON = "skip without reason"
PRIORITY = ("error", "fail", "pass", "skip")   # A9: the first of these any duplicate has


class Refused(Exception):
    """Exit 2 with this text, no result.json."""


def fail(rc, text):
    sys.stderr.write("adapter-junit: %s\n" % text)
    return rc


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def code_root():
    override = os.environ.get("KEEPDAG_CODE_ROOT")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    try:
        done = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True)
    except OSError:
        return None
    top = done.stdout.strip()
    return top if done.returncode == 0 and top else None


def settings():
    """`(tests.junit as {files, command, report}, error text or "")`."""
    tests = event.config(event.repo_root()).get("tests") or {}
    junit = tests.get("junit") if isinstance(tests, dict) else None
    junit = junit if isinstance(junit, dict) else {}
    command, files, report = junit.get("command"), junit.get("files"), junit.get("report")
    if not isinstance(command, str) or not command.strip():
        return None, "tests.junit.command is not set"
    if not isinstance(files, list) or not files or not all(
            isinstance(one, str) and one for one in files):
        return None, "tests.junit.files must be a non-empty list of glob patterns"
    if report is not None and (not isinstance(report, str) or not report.strip()):
        return None, "tests.junit.report must be a path or null"
    return {"files": files, "command": command, "report": report}, ""


def glob_under(pattern, code):
    """`glob.glob(pattern, root_dir=code, recursive=True)` without `root_dir` (Python 3.10+):
    the matches of a relative pattern as paths relative to `code`, spelled as the pattern has them."""
    if os.path.isabs(pattern):
        return glob.glob(pattern, recursive=True)
    base = os.path.join(code, "")
    return [path[len(base):] for path in glob.glob(glob.escape(base) + pattern, recursive=True)]


def test_files(patterns, code):
    """A4: the regular files the patterns match under `code`, deduplicated and sorted."""
    found = set()
    for pattern in patterns:
        for path in glob_under(pattern, code):
            if os.path.isfile(os.path.join(code, path)):
                found.add(path)
    return sorted(found)


def owner(test_id, files):
    """A10: the longest file the id equals or continues with `.`, else None."""
    hits = [f for f in files if test_id == f or test_id.startswith(f + ".")]
    return max(hits, key=len) if hits else None


def run_file(conf, code, out, log_path, path, k):
    """A5/A6: run the command for one file; return the parsed report's root element."""
    if conf["report"] is None:
        xml = os.path.join(out, "junit", "%d.xml" % k)
        os.makedirs(os.path.dirname(xml), exist_ok=True)
    else:
        xml = os.path.join(code, conf["report"])
        if os.path.lexists(xml):
            os.remove(xml)
    env = dict(os.environ, KEEPDAG_JUNIT_FILE=path, KEEPDAG_JUNIT_XML=xml)
    with open(log_path, "a", encoding="utf-8") as log:
        log.write("==== %s\n" % path)
        log.flush()
        done = subprocess.run(["sh", "-c", conf["command"]], cwd=code, env=env,
                              stdout=log, stderr=log)
    if not os.path.isfile(xml):
        raise Refused("%s: the command wrote no junit report at %s (rc %d)"
                      % (path, xml, done.returncode))
    try:
        root = ET.parse(xml).getroot()
    except ET.ParseError as exc:
        raise Refused("%s: %s is not junit XML (%s)" % (path, xml, exc))
    return root


def first_line(text):
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return None


def number(text, whole):
    if text is None:
        return None
    if whole:
        text = text.strip()
        return int(text) if text.isdigit() else None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def case_row(test_id, path, case):
    """A8: one row from a `<testcase>`."""
    state, child = "pass", None
    for tag, name in (("error", "error"), ("failure", "fail"), ("skipped", "skip")):
        child = case.find(tag)
        if child is not None:
            state = name
            break
    message = exception = traceback = None
    if child is not None:
        message = first_line(child.get("message")) or first_line(child.text)
        traceback = (child.text or "").strip() or None
        if state in ("error", "fail"):
            exception = child.get("type")
        elif message is None:
            state, message = "error", SKIP_WITHOUT_REASON
    return {"id": test_id, "status": state, "message": message, "exception": exception,
            "file": path, "line": number(case.get("line"), True),
            "seconds": number(case.get("time"), False), "traceback": traceback}


def rows_of(path, root):
    """A7/A9: the rows of one report, one per id, in report order."""
    found = []

    def visit(element, suites, top):
        for child in element:
            if child.tag == "testsuite":
                name = child.get("name") or ""
                silent = name == path or path.endswith("/" + name)
                visit(child, suites if silent else suites + [name], False)
            elif child.tag == "testcase":
                name = child.get("name") or ""
                test_id = path if top and name == path else ".".join([path] + suites + [name])
                found.append(case_row(test_id, path, child))

    visit(root, [], True)
    groups = {}
    for row in found:
        groups.setdefault(row["id"], []).append(row)
    rows = []
    for same in groups.values():
        best = next(state for state in PRIORITY if any(r["status"] == state for r in same))
        rows.append(next(r for r in same if r["status"] == best))
    return rows


def error_row(test_id, path, message, exception=None, traceback=None):
    return {"id": test_id, "status": "error", "message": message, "exception": exception,
            "file": path, "line": None, "seconds": None, "traceback": traceback}


def nested(row_id, passed):
    return any(row_id == one or row_id.startswith(one + ".") for one in passed)


def run_ids(conf, code, out, log_path, passed):
    """A10: the rows of the asked ids."""
    files = test_files(conf["files"], code)
    order, orphans = [], []
    for one in passed:
        path = owner(one, files)
        if path is None:
            orphans.append(error_row(one, None, "no file of tests.junit.files starts this id"))
        elif path not in order:
            order.append(path)
    rows, missing = [], []
    for k, path in enumerate(order, 1):
        report = rows_of(path, run_file(conf, code, out, log_path, path, k))
        kept = [row for row in report if nested(row["id"], passed)]
        rows.extend(kept)
        file_row = next((row for row in report if row["id"] == path), None)
        for one in passed:
            if owner(one, files) != path or any(nested(row["id"], [one]) for row in kept):
                continue
            if file_row is not None and file_row["status"] in ("fail", "error"):
                missing.append(error_row(one, path, "%s did not run: %s" % (path, file_row["message"]),
                                         file_row["exception"], file_row["traceback"]))
            else:
                missing.append(error_row(one, path, "not in the junit report of %s" % path))
    return rows + missing + orphans


def run_full(conf, code, out, log_path):
    """A11: every row of every file's report."""
    files = test_files(conf["files"], code)
    if not files:
        raise Refused("tests.junit.files matched no file")
    rows = []
    for k, path in enumerate(files, 1):
        rows.extend(rows_of(path, run_file(conf, code, out, log_path, path, k)))
    if not rows:
        raise Refused("no testcase in any junit report")
    return rows


def write_result(path, doc):
    tmp = path + ".tmp%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, path)


def main(argv):
    if not argv or argv[0] not in ("run", "full"):
        return fail(2, "usage: adapter-junit.py run <id>... | full")
    command, passed = argv[0], []
    for one in argv[1:]:
        if one not in passed:
            passed.append(one)
    out = os.environ.get("KEEPDAG_TEST_OUT")
    if not out:
        return fail(2, "KEEPDAG_TEST_OUT is not set")
    if command == "run" and not passed:
        return fail(2, "run: no ids given")
    conf, why = settings()
    if conf is None:
        return fail(2, why)
    code = code_root()
    if not code:
        return fail(2, "no code root: set KEEPDAG_CODE_ROOT or run inside the tree under test")
    out = os.path.abspath(os.path.expanduser(out))
    os.makedirs(out, exist_ok=True)
    log_name = "%s.log" % command
    log_path = os.path.join(out, log_name)
    open(log_path, "a", encoding="utf-8").close()
    started, clock = now(), time.monotonic()
    try:
        if command == "run":
            rows = run_ids(conf, code, out, log_path, passed)
        else:
            rows = run_full(conf, code, out, log_path)
    except Refused as exc:
        return fail(2, str(exc))
    write_result(os.path.join(out, "result.json"), {
        "schema": SCHEMA, "command": command,
        "keepdag_test_mode": os.environ.get("KEEPDAG_TEST_MODE") or None,
        "started": started, "seconds": round(time.monotonic() - clock, 3), "ids": rows,
        "environment_suspect": [], "log": log_name})
    return 1 if any(row["status"] in ("fail", "error") for row in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
