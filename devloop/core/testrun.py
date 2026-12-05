"""Run the project's tests through the existing test interface (`scripts/testiface.py`).

The interface owns how a project runs tests (board/config.json `tests.*`); this module only
calls it on a given tree and reads its one result file. Exit codes of the interface:
0 green · 1 red · 86 environment not usable · 2 could not measure · 3 nothing selected.

`classify` is the one reading of an Outcome every pre-merge gate shares (cases, unit tests,
affected tests, their rerun on the base); `ids_overlap` (scripts/testids.py) and `is_case_id` are
the one "id covers id" rule and the one acceptance-case test.
"""

import importlib.util
import json
import os
import re
import shutil
import tempfile
import time

from . import osx
from .cases import CASE_RE

GREEN, RED, ENV, UNMEASURED = "green", "red", "env", "unmeasured"
NOT_FINISHED = "not_finished"   # a classify kind: rows that did not run or finish, or a run its limit cut

_spec = importlib.util.spec_from_file_location("devloop_testids", os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scripts", "testids.py"))
_testids = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_testids)
ids_overlap, nested = _testids.ids_overlap, _testids.nested

# a failing row with no exception whose message only says the test did not run or finish (an adapter
# that does not mark such rows `finished: false`): not finished only in a run its limit cut, or in an
# advisory run (classify)
NOT_FINISHED_RE = re.compile(r"\s*(did not (run|finish|complete|start)|not run|never ran|timed out|timeout|"
                             r"killed|stalled|stopped|interrupted)\b", re.I)
# a row's exception that a run cut by its own limit raises in the test it stopped
TIMEOUT_EXC = re.compile(r"(^|\.)(Timeout|TimeoutError|TimeoutExpired|Killed|DidNotRun|NotRun)$")


class Outcome:
    def __init__(self, status, failures=None, env_rows=None, detail="", log_dir=None, rows=None,
                 timed_out=False, elapsed=None, timeout=None):
        self.status, self.failures, self.env_rows = status, failures or [], env_rows or []
        self.rows = rows or []
        self.detail, self.log_dir = detail, log_dir
        self.timed_out, self.elapsed, self.timeout = timed_out, elapsed, timeout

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


class Verdict:
    """classify's answer: `kind` GREEN | RED | NOT_FINISHED | ENV | UNMEASURED, `red` the failing
    rows that count, `unfinished` the failing rows that only did not run or finish."""

    def __init__(self, kind, out, red=(), unfinished=()):
        self.kind, self.out, self.red, self.unfinished = kind, out, list(red), list(unfinished)

    def ids(self, rows):
        return [str(r.get("id")) for r in rows]


def is_case_id(ident, ticket=None):
    """True when the test id names an acceptance case (`T<n>Acceptance`, core.cases.CASE_RE), of
    ticket `ticket` when given."""
    found = CASE_RE.findall(str(ident))
    return bool(found) if ticket is None else str(ticket) in found


def row_unfinished(row, cut=False, advisory=False):
    """True when a failing row only says its test did not run or did not finish because of the
    run's limit: marked `finished: false` by the adapter (its proof that the time limit kept the
    test out), or, with `cut` (the run reached its own limit), a timeout exception or (no
    exception) a message saying so. A run that finished in time proves nothing of the kind: a name
    that loads no tests or a run stopped for another reason is red, as is a test that raised
    TimeoutError itself. `advisory` (the affected run and its base rerun, #59: only a test that ran
    and failed counts there) also takes such a message from a run that finished in time."""
    if row.get("finished") is False:
        return True
    exc = str(row.get("exception") or "")
    if not exc and (cut or advisory) and NOT_FINISHED_RE.match(
            str(row.get("message") or row.get("excerpt") or "")):
        return True
    return bool(cut and TIMEOUT_EXC.search(exc))


def classify(out, advisory=False):
    """The Verdict of a run: GREEN; ENV; NOT_FINISHED when the run's own limit cut it (or only
    unfinished rows failed, row_unfinished); RED when a failing row counts (unfinished rows listed
    apart); UNMEASURED when the interface could not measure, or red came with no failing row."""
    if out.status in (GREEN, ENV):
        return Verdict(out.status, out)
    if out.status == UNMEASURED:
        return Verdict(NOT_FINISHED if out.timed_out else UNMEASURED, out)
    cut = bool(out.timeout and out.elapsed is not None and out.elapsed >= out.timeout)
    failing = [r for r in out.failures if r.get("id")]
    unfinished = [r for r in failing if row_unfinished(r, cut, advisory)]
    red = [r for r in failing if not row_unfinished(r, cut, advisory)]
    kind = RED if red else NOT_FINISHED if unfinished else UNMEASURED
    return Verdict(kind, out, red, unfinished)


def run(cfg, code_root, command, ids=(), timeout=None, keep_dir=None, limit=None):
    """Run `preflight`, `quick`, `run <ids>` or `full` on `code_root` (quick maps rc 0/1/86/2 as full does).
    `limit`: what set `timeout`; an unmeasured run whose testiface line blames the caller's
    KEEPDAG_TEST_TIMEOUT gets its value and this name appended to the detail."""
    out = keep_dir or tempfile.mkdtemp(prefix="devloop-test-")
    if keep_dir:
        shutil.rmtree(out, ignore_errors=True)
    osx.makedirs(os.path.dirname(out) if keep_dir else out)
    iface = os.path.join(cfg.home, "scripts", "testiface.py")
    env = cfg.env(KEEPDAG_CODE_ROOT=code_root, KEEPDAG_TEST_OUT=out,
                  KEEPDAG_TEST_TIMEOUT=int(timeout) if timeout else None)
    began = time.time()
    res = osx.run(["python3", iface, command] + list(ids), cwd=code_root, env=env,
                  timeout=(timeout + 120) if timeout else None, what="tests " + command)
    took = dict(elapsed=time.time() - began, timeout=int(timeout) if timeout else None)
    if res.timed_out:
        return Outcome(UNMEASURED, detail="%s timed out" % command, log_dir=out, timed_out=True, **took)
    result = None
    try:
        result = osx.read_json(os.path.join(out, "result.json"), None)
    except osx.OSFailure:
        result = None
    rows = (result or {}).get("ids") or []
    failures = [r for r in rows if isinstance(r, dict) and r.get("status") in ("fail", "error")]
    if res.rc == 0:
        return Outcome(GREEN, log_dir=out, rows=rows, **took)
    if res.rc == 1:
        return Outcome(RED, failures=failures, log_dir=out, rows=rows, **took)
    if res.rc == 86:
        env_rows = (result or {}).get("environment_suspect") or []
        if not env_rows:
            try:
                env_rows = osx.read_json(os.path.join(out, "environment_suspect.json"), []) or []
            except osx.OSFailure:
                env_rows = []
        return Outcome(ENV, env_rows=env_rows, detail=_tail(res), log_dir=out, **took)
    detail = _tail(res) or "rc %s" % res.rc
    if limit and timeout and "the caller's KEEPDAG_TEST_TIMEOUT" in detail:
        detail += "; the caller's KEEPDAG_TEST_TIMEOUT was %d s: %s" % (int(timeout), limit)
    return Outcome(UNMEASURED, detail=detail, log_dir=out,
                   timed_out="unmeasured: timeout" in detail, **took)


def select(cfg, code_root, paths, timeout=None):
    """The ids the project's `select --mode branch` gives for the changed files `paths` on
    `code_root`: (ids, unmapped paths, why). `why` is None when select answered (rc 0, or rc 3
    nothing to select: no ids), else the reason it could not map the files (no ids)."""
    out = tempfile.mkdtemp(prefix="devloop-select-")
    try:
        iface = os.path.join(cfg.home, "scripts", "testiface.py")
        env = cfg.env(KEEPDAG_CODE_ROOT=code_root, KEEPDAG_TEST_OUT=out,
                      KEEPDAG_TEST_TIMEOUT=int(timeout) if timeout else None)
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


def loadable(cfg, code_root, paths, timeout=None, problems=None):
    """{path: [test ids that load]} the project's `loadable` gives for the test files `paths` on
    `code_root` (#57); {} when it is not provided or gives no answer (a path left out: no answer).
    A path whose answer is not a list of non-empty strings is no answer either. `problems` (a
    list, when given) gets one line per answer that was refused: the interface could not answer
    (other than rc 3, not provided), or a path's answer is no list of ids."""
    out = tempfile.mkdtemp(prefix="devloop-loadable-")
    try:
        iface = os.path.join(cfg.home, "scripts", "testiface.py")
        env = cfg.env(KEEPDAG_CODE_ROOT=code_root, KEEPDAG_TEST_OUT=out,
                      KEEPDAG_TEST_TIMEOUT=int(timeout) if timeout else None)
        res = osx.run(["python3", iface, "loadable"], cwd=code_root, env=env,
                      stdin_text="".join(p + "\n" for p in paths),
                      timeout=(timeout + 120) if timeout else None, what="tests loadable")
    finally:
        shutil.rmtree(out, ignore_errors=True)
    problems = [] if problems is None else problems
    if res.timed_out or res.rc not in (0, 3):
        problems.append("loadable %s" % ("timed out" if res.timed_out else
                                         "rc %s: %s" % (res.rc, _tail(res) or "no output")))
        return {}
    try:
        answer = json.loads(res.out) if res.rc == 0 else {}
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        problems.append("loadable gave no JSON object")
        return {}
    found = {}
    for p, v in answer.items():
        if p not in paths:
            continue
        if isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v):
            found[p] = list(v)
        else:
            problems.append("%s: the answer is no list of test ids" % p)
    return found


def _tail(res):
    lines = (res.err or res.out or "").strip().splitlines()
    return lines[-1] if lines else ""
