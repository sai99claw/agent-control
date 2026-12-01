"""Run the project's tests through the existing test interface (`scripts/testiface.py`).

The interface owns how a project runs tests (board/config.json `tests.*`); this module only
calls it on a given tree and reads its one result file. Exit codes of the interface:
0 green · 1 red · 86 environment not usable · 2 could not measure · 3 nothing selected.
"""

import os
import shutil
import tempfile

from . import osx

GREEN, RED, ENV, UNMEASURED = "green", "red", "env", "unmeasured"


class Outcome:
    def __init__(self, status, failures=None, env_rows=None, detail="", log_dir=None, rows=None):
        self.status, self.failures, self.env_rows = status, failures or [], env_rows or []
        self.rows = rows or []
        self.detail, self.log_dir = detail, log_dir

    def summary(self, limit=30):
        if self.status == GREEN:
            return "green"
        if self.status == ENV:
            return "environment not usable: " + "; ".join(
                str(r.get("why") or r) for r in self.env_rows[:5]) if self.env_rows else self.detail
        if self.status == UNMEASURED:
            return "could not measure: " + self.detail
        lines = ["%d failing:" % len(self.failures)]
        for row in self.failures[:limit]:
            lines.append("- %s %s %s" % (row.get("id"), row.get("exception") or "",
                                         (row.get("excerpt") or "").strip().splitlines()[-1:] or ""))
        return "\n".join(lines)


def run(cfg, code_root, command, ids=(), timeout=None, keep_dir=None, limit=None):
    """Run `preflight`, `quick`, `run <ids>` or `full` on `code_root` (quick maps rc 0/1/86/2 as full does).
    `limit`: what set `timeout`; an unmeasured run whose testiface line blames the caller's
    AC_TEST_TIMEOUT gets its value and this name appended to the detail."""
    out = keep_dir or tempfile.mkdtemp(prefix="devloop-test-")
    if keep_dir:
        shutil.rmtree(out, ignore_errors=True)
    osx.makedirs(os.path.dirname(out) if keep_dir else out)
    iface = os.path.join(cfg.home, "scripts", "testiface.py")
    env = cfg.env(AC_CODE_ROOT=code_root, AC_TEST_OUT=out,
                  AC_TEST_TIMEOUT=int(timeout) if timeout else None)
    res = osx.run(["python3", iface, command] + list(ids), cwd=code_root, env=env,
                  timeout=(timeout + 120) if timeout else None, what="tests " + command)
    if res.timed_out:
        return Outcome(UNMEASURED, detail="%s timed out" % command, log_dir=out)
    result = None
    try:
        result = osx.read_json(os.path.join(out, "result.json"), None)
    except osx.OSFailure:
        result = None
    rows = (result or {}).get("ids") or []
    failures = [r for r in rows if isinstance(r, dict) and r.get("status") in ("fail", "error")]
    if res.rc == 0:
        return Outcome(GREEN, log_dir=out, rows=rows)
    if res.rc == 1:
        return Outcome(RED, failures=failures, log_dir=out, rows=rows)
    if res.rc == 86:
        env_rows = (result or {}).get("environment_suspect") or []
        if not env_rows:
            try:
                env_rows = osx.read_json(os.path.join(out, "environment_suspect.json"), []) or []
            except osx.OSFailure:
                env_rows = []
        return Outcome(ENV, env_rows=env_rows, detail=_tail(res), log_dir=out)
    detail = _tail(res) or "rc %s" % res.rc
    if limit and timeout and "the caller's AC_TEST_TIMEOUT" in detail:
        detail += "; the caller's AC_TEST_TIMEOUT was %d s: %s" % (int(timeout), limit)
    return Outcome(UNMEASURED, detail=detail, log_dir=out)


def select(cfg, code_root, paths, timeout=None):
    """The ids the project's `select --mode branch` gives for the changed files `paths` on
    `code_root`: (ids, unmapped paths, why). `why` is None when select answered (rc 0, or rc 3
    nothing to select: no ids), else the reason it could not map the files (no ids)."""
    out = tempfile.mkdtemp(prefix="devloop-select-")
    try:
        iface = os.path.join(cfg.home, "scripts", "testiface.py")
        env = cfg.env(AC_CODE_ROOT=code_root, AC_TEST_OUT=out,
                      AC_TEST_TIMEOUT=int(timeout) if timeout else None)
        res = osx.run(["python3", iface, "select", "--mode", "branch"], cwd=code_root, env=env,
                      stdin_text="".join(p + "\n" for p in paths),
                      timeout=(timeout + 120) if timeout else None, what="tests select")
    finally:
        shutil.rmtree(out, ignore_errors=True)
    if res.timed_out:
        return [], [], "select timed out"
    if res.rc == 3:
        return [], [], None
    if res.rc != 0:
        return [], [], _tail(res) or "select rc %s" % res.rc
    ids, unmapped = [], []
    for line in res.out.splitlines():
        line = line.strip()
        if line.startswith("unmapped "):
            unmapped.append(line[len("unmapped "):])
        elif line and line not in ids:
            ids.append(line)
    return ids, unmapped, None


def _tail(res):
    lines = (res.err or res.out or "").strip().splitlines()
    return lines[-1] if lines else ""
