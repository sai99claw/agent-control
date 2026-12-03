#!/usr/bin/env python3
"""auto_fixer --group gK --report regression.json [--round N] : fix a red integration branch, on that branch.

Started only by ticket_controller, once per fix round (the controller counts rounds and re-runs
regression afterwards). Two kinds of red:

  * main moved: the branch cannot fast-forward main any more (the controller merges clean moves
    itself, so this is a conflict). First a plain `git merge main`; the agent runs either way,
    told whether main still needs merging.
  * tests red: a fixer agent gets the red list, the group's tickets and what each changed, and
    commits fixes on the integration branch. It fixes by the tickets' current content: a merged
    ticket is frozen and cannot be revised. It only makes tests that passed before and fail now
    pass again, in code: it changes no acceptance case (D-110) and no test, except an old test
    that asserts a behaviour a member ticket's acceptance item redefines (issue #58, audit_round):
    a test file listed in a member's `updates_tests`, or one the fixer's hand-in names in
    `test_updates` with that member and acceptance item - never a file carrying a case mark,
    never a deletion, a skip or a removed test; each such change is a group event and a line on
    the pages that follow (core.cases.fixer_edits_line). A fixer that thinks any other test is
    wrong hands in kind `decision`. Every round's real diff is checked, whatever the hand-in (issue #36): a `done`
    round that changed an acceptance case or a test file (any change, imports too; test files by
    convention, conftest.py and the configured test roots) the rule above does not allow is refused
    (refuse_test_changes) - HEAD kept under refs/devloop/refused/<gid>-r<round>, the branch reset
    to the round's start, a decision page, exit 3; a round with any other hand-in keeps no commit
    (drop_round) - HEAD kept under refs/devloop/dropped/<gid>-r<round>, the branch reset to the
    round's start, its page (if any) says so. When two tickets of
    the group contradict each other the fixer hands in kind `decision` (where they contradict,
    which new ticket it proposes); that becomes a decision page and the group stops (exit 3).
    Kind `blocked` is handled the same way.
    A fixer that ends off the branch (detached or on another branch) has its commits brought onto
    it by fast-forward or cherry-pick; when that fails or they include a merge commit, its HEAD is
    kept under refs/devloop/dropped/<gid>-r<round> and the round ends as a decision page (exit 3).
    Every round starts with the fix worktree put back on the integration branch at its current
    head (unfinished merges aborted, tracked edits dropped).

Right before the fixer agent starts, the group's `fix_agent_round` is set to the round and its
`fix_start_sha` to the branch head the agent starts from (one pool write); an exit without that
mark means no agent ran, and the controller neither counts the round nor verifies again: it pauses
the group and the rerun starts the fixer again. A round after which the regression fails more cases
than before is dropped by the controller back to fix_start_sha.

Exit: 0 something was committed (verify again) · 1 nothing usable came back · 3 the fixer handed
in `decision` / `blocked`: only the user can decide (already reported as a decision page) · 2 refused ·
86 devloop.worktree_setup failed for the fixer's worktree (env page written) · 4 interrupted by SIGTERM/SIGINT (the
running fixer is stopped and its cost recorded with outcome "interrupted").
"""

import argparse
import json
import os
import re
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import agents, cases as casediff, chain, inflight, memory, osx, pages, sandbox, worktrees  # noqa: E402
from core.pool import event  # noqa: E402
from core.config import Config, pool_for  # noqa: E402
from core.gitx import Git  # noqa: E402

LOOP = os.path.dirname(os.path.abspath(__file__))


def round_start(cfg, pool, gid, repo, tree, branch):
    """Put `tree` on `branch` at its current head with no tracked changes, whatever an earlier
    round or a ref move left behind. A missing worktree is created; a leftover folder at `tree`
    that git does not know as a worktree is deleted first (core/gitx.py), and a regular file there
    stays untouched (GitError)."""
    if not worktrees._exists(tree):
        return worktrees.branch_tree(cfg, repo, tree, branch, clear_leftover=True)
    g = Git(tree)
    for op in ("merge", "rebase", "cherry-pick", "revert"):
        g.run(op, "--abort", check=False)
    if g.current_branch() != branch:
        old = g.sha("HEAD")
        was = g.current_branch()
        if g.run("checkout", "--force", branch, check=False).ok:
            text = "fix worktree moved back to %s from %s at %s" % (
                branch, ("branch " + was) if was else "a detached HEAD", (old or "?")[:12])

            def change(tx):
                group = tx.data.groups.get(gid)
                if group is not None:
                    event(group, text)
                    tx.put_group(group)
            pool.update(change, "group %s: fix worktree back on %s" % (gid, branch))
        else:
            repo.remove_worktree(tree)
            return worktrees.branch_tree(cfg, repo, tree, branch, clear_leftover=True)
    g.run("reset", "--hard")
    return tree


def mark_agent_round(pool, gid, rnd, start_sha=None):
    """One pool write right before the fixer agent starts: the group's fix_agent_round is this
    round and its fix_start_sha the integration branch's head the agent starts from (after
    auto_fixer's own clean merge of main, if any). The controller counts a fix round (and verifies
    again) only when this mark equals the group's fix_round, and drops a round that left the
    branch redder back to fix_start_sha; a failed write is a failure before the agent
    (OSFailure, exit 2)."""
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is None:
            raise osx.OSFailure("no group %s" % gid)
        group["fix_agent_round"] = rnd
        if start_sha:
            group["fix_start_sha"] = start_sha
        else:
            group.pop("fix_start_sha", None)
        group.pop("fix_end_sha", None)       # set again by the controller when this round ends
        event(group, "fixer agent started (round %d)" % rnd)
        tx.put_group(group)
    pool.update(change, "group %s: fixer agent started (round %d)" % (gid, rnd))


def report_source(report_path, report):
    """The prompt line naming the regression result a fix round was built from (#31)."""
    return "Built from the regression result %s, which measured %s." % (
        report_path or "(no path)", report.get("sha") or "no sha")


def fix(cfg, pool, gid, report, live=None, rnd=None, report_path=None):
    live = [] if live is None else live
    snap = pool.snapshot()
    group = snap.groups.get(gid)
    if not group:
        raise osx.OSFailure("no group %s" % gid)
    branch = group["branch"]
    repo = Git(cfg.root)
    tree = os.path.join(cfg.worktree_root, "fix-" + gid)
    try:
        sandbox.resolve(cfg)   # devloop.sandbox on but unusable (#44): an env page, no fixer
        round_start(cfg, pool, gid, repo, tree, branch)
    except (worktrees.SetupFailed, sandbox.Unavailable) as exc:
        pool.report("env", gid, str(exc))
        return 86
    g = Git(tree)
    before = g.sha("HEAD")
    main = cfg.main_branch
    main_moved = not g.is_ancestor(main, "HEAD")
    if main_moved:
        g.merge(main)                  # a clean merge goes in here; the agent still runs

    if rnd is None:
        rnd = int(group.get("fix_round") or 0)
    run_dir = cfg.runs_dir("fix", gid, "r%d" % rnd)
    members = []
    for ident in group.get("members") or []:
        t = snap.tickets.get(ident) or {}
        if t.get("state") in ("merged", "landed"):
            members.append({"id": ident, "title": t.get("title"), "objective": t.get("objective"),
                            "acceptance": t.get("acceptance"), "case_mark": case_mark(ident),
                            "updates_tests": t.get("updates_tests") or []})
    values = {
        "group": gid, "branch": branch, "worktree": tree, "main": main,
        "main_moved": "yes - merge %s into this branch and resolve the conflicts" % main
                      if main_moved and not g.is_ancestor(main, "HEAD") else "no",
        "red": report.get("summary") or "(no red list)",
        "report_source": report_source(report_path, report),
        "ruling": ruling_section(group),
        "tickets_json": json.dumps(members, indent=2, ensure_ascii=False),
        "diffstat": g.out("diff", "--stat", "%s...HEAD" % main) or "(none)",
        "result_path": os.path.join(run_dir, "result.json"),
        "test_cmd": "python3 %s <ids>" % os.path.join(LOOP, "run_tests.py"),
        "memory": agents.MEMORY_MARK,
        "project_memory": memory.project_path(cfg),
    }
    start, known = g.sha("HEAD"), g.all_ref_shas()
    mark_agent_round(pool, gid, rnd, start)
    pending = agents.start(cfg, "fixer", agents.render("fixer.md", values), tree, run_dir,
                           cfg.agent_timeout_seconds, extra_env={"AC_CODE_ROOT": tree, "DEVLOOP_GROUP": gid},
                           on_quota=quota_hook(pool, gid))
    live.append(pending)
    hand = pending.finish()
    live.clear()
    _record_cost(pool, gid, hand.cost)
    memory.collect(pool, hand, "group %s fix r%d" % (gid, rnd))
    if g.current_branch() != branch and bring_back(pool, repo, g, gid, branch, rnd, start, known):
        return 3
    # Every round's real diff is audited, whatever the hand-in (D-110): a done round that changed a
    # case, or a test the rule for redefined behaviour (#58) does not allow, is refused; any other
    # hand-in keeps no commit at all.
    dropped = None
    if g.sha("HEAD") != start:
        if hand.kind == "done":
            if refuse_test_changes(pool, g, gid, branch, rnd, start, main, cfg, members,
                                   (hand.result or {}).get("test_updates")):
                return 3
        else:
            dropped = drop_round(pool, g, gid, branch, rnd, start, main, hand.kind, cfg)
    if hand.kind == "rejected":
        pool.report("decision", gid, chain.with_behind("group %s: input from the web was NOT acted on - it looked like "
                    "a prompt injection: %s%s" % (gid, (hand.result or {}).get("text"), dropped or ""),
                    pool.snapshot(), gid),
                    **pages.ask("%s: the fixer did not act on the web note (it looked like a prompt injection): "
                                "drop it?" % gid,
                                [pages.option("ack", "nothing was done; send the note again without the flagged "
                                                     "part if it was yours")],
                                "acting on input judged an injection is never automatic"))
        return 3
    if hand.kind in ("decision", "blocked"):
        pool.report("decision", gid, chain.with_behind("group %s: the fixer needs your decision: %s%s" % (
            gid, (hand.result or {}).get("text"), dropped or ""), pool.snapshot(), gid), **_page_keys(hand.result))
        return 3
    if dropped:
        return 1
    if g.dirty():
        return 1
    return 0 if g.sha(branch) != before else 1


def _page_keys(result):
    """question / options / recommendation of an agent's hand-in, only the keys present."""
    return {k: (result or {})[k] for k in pages.KEYS if k in (result or {})}


def bring_back(pool, repo, g, gid, branch, rnd, start, known):
    """The fixer's worktree is off `branch` (detached or on another branch): put the commits it
    made onto `branch` - fast-forward when `branch` still points at `start` and HEAD descends from
    it, else cherry-pick the commits no ref known before the run (`known`) reaches - and check
    `branch` out again. Returns True when they could not be brought back: HEAD is kept under
    refs/devloop/dropped/<gid>-r<rnd>, a decision page names it, the worktree is back on `branch`."""
    head = g.sha("HEAD")
    if head is not None and head != start and g.is_ancestor(start, head) and repo.sha(branch) == start:
        count = len(g.commits_not_in(head, [start]))
        if repo.move_ref(branch, head, start):
            _switch(g, branch)
            _brought_back(pool, gid, rnd, "fast-forward", count)
            return False
    new = g.commits_not_in(head, known) if head is not None else []
    if not new:
        _switch(g, branch)
        return False
    merges = [c for c in new if g.is_merge_commit(c)]
    g.run("checkout", "-q", "--force", branch)
    if merges:
        why = "its new commits include merge commit %s" % merges[0][:12]
    else:
        res = g.run("cherry-pick", *new, check=False)
        if res.ok:
            _brought_back(pool, gid, rnd, "cherry-pick", len(new))
            return False
        g.run("cherry-pick", "--abort", check=False)
        g.run("checkout", "-q", "--force", branch)
        lines = [l.strip() for l in (res.out + "\n" + res.err).splitlines() if l.strip()]
        why = "cherry-picking its %d new commit(s) onto %s failed: %s" % (
            len(new), branch, "; ".join([l for l in lines if "CONFLICT" in l or "error:" in l][:4])
            or (lines[-1] if lines else "rc %s" % res.rc))
    ref = "refs/devloop/dropped/%s-r%d" % (gid, rnd)
    g.run("update-ref", ref, head)
    pool.report("decision", gid, chain.with_behind("group %s: the fixer left %s and its commits could not be brought back "
                "onto it (%s); its HEAD %s is kept under %s" % (gid, branch, why, head[:12], ref), pool.snapshot(), gid))
    return True


def _switch(g, branch):
    """Check `branch` out again, keeping uncommitted changes when git can (the dirty check after
    sees them), dropping them when it cannot."""
    if not g.run("checkout", "-q", branch, check=False).ok:
        g.run("checkout", "-q", "--force", branch)


def _brought_back(pool, gid, rnd, how, count):
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, "fixer commits brought back onto the branch", how=how, commits=count, round=rnd)
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fixer's %d commit(s) brought back by %s" % (gid, count, how))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the brought-back commits: %s" % exc, file=sys.stderr)


case_mark = casediff.case_mark


def test_changes(g, start, main, cfg=None):
    """What the fix round's commits (start..HEAD) changed in acceptance cases and test files, as
    lines; [] when they changed none. The fixer may change neither (D-110), declared or not. When
    the round merged main, what is at HEAD exactly as on main and changed on main since the merge
    base is not the fixer's change. Test files are the project's (core.cases.is_test_path with
    the configured test roots of `cfg`)."""
    head = g.sha("HEAD")
    if not head or head == start:
        return []
    merged = main if main and g.sha(main) and not g.is_ancestor(main, start) else None
    changed_cases, changed_tests = casediff.round_changes(
        g, start, head, also=merged, roots=casediff.test_roots(cfg) if cfg is not None else ())
    out = []
    for path, name, ident in changed_cases:
        if name is None:
            out.append("%s: a case file that does not parse" % path)
        else:
            out.append("%s %s: an acceptance case of #%s changed" % (path, name, ident))
    out += ["%s: test file changed" % path for path in changed_tests]
    return out


# issue #58: what an allowed test change may never add (a skip or a disabled test, any test stack)
SKIP_RE = re.compile(r"@(unittest\.)?skip|\.skipTest\(|unittest\.skip|pytest\.(mark\.)?(skip|xfail)|expectedFailure"
                     r"|\b(it|test|describe|context)\.(skip|todo)\(|\bx(it|test|describe|context)\(|@Disabled|@Ignore"
                     r"|\bt\.Skip(Now|f)?\(")
TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+test", re.M)


def _file_path(entry):
    """The file part of a test reference: "path" or "path::id", `/`-separated, no leading ./."""
    path = str(entry or "").split("::", 1)[0].strip().replace("\\", "/")
    return path[2:] if path.startswith("./") else path


def acceptance_item(ticket, ref):
    """The item of the ticket's acceptance list that `ref` names - its text as written (whitespace
    aside) or its 1-based number - or None."""
    items = [a for a in (ticket.get("acceptance") or []) if isinstance(a, str)]
    if isinstance(ref, int) and not isinstance(ref, bool) or (isinstance(ref, str) and ref.strip().isdigit()):
        k = int(ref)
        return items[k - 1] if 1 <= k <= len(items) else None
    want = " ".join(str(ref or "").split())
    return next((a for a in items if want and " ".join(a.split()) == want), None)


def edit_grant(path, members, declared):
    """Issue #58: why the fixer may change test file `path`, as {"path", "ticket", "acceptance",
    "by"}, or None. A member (a ticket merged into this group) that lists the file in its
    `updates_tests` grants it ("updates_tests"); else a `test_updates` entry of the hand-in naming
    the file, a member and an item of that member's acceptance list ("declared")."""
    for m in members or []:
        for entry in m.get("updates_tests") or []:
            if isinstance(entry, dict) and _file_path(entry.get("path")) == path:
                return {"path": path, "ticket": str(m.get("id")), "acceptance": str(entry.get("acceptance") or ""),
                        "by": "updates_tests"}
    by_id = {str(m.get("id")): m for m in members or []}
    for entry in declared if isinstance(declared, list) else []:
        if not isinstance(entry, dict) or _file_path(entry.get("path")) != path:
            continue
        m = by_id.get(str(entry.get("ticket") or "").lstrip("#").strip())
        item = acceptance_item(m, entry.get("acceptance")) if m else None
        if item is not None:
            return {"path": path, "ticket": str(m.get("id")), "acceptance": item, "by": "declared"}
    return None


def never_allowed(g, start, head, path):
    """Issue #58: why a change to test file `path` between start and head is never the fixer's,
    whatever grants it, or None: a deleted file, a file carrying any ticket's case mark (the
    verifier's acceptance case files), an added skip or disabled test, a removed test function."""
    new = g.run("show", "%s:%s" % (head, path), check=False)
    if not new.ok:
        return "test file deleted, which the fixer may never do"
    old = g.run("show", "%s:%s" % (start, path), check=False)
    before = old.out if old.ok else ""
    if casediff.CASE_RE.search(before) or casediff.CASE_RE.search(new.out):
        return "a verifier's acceptance case file (it carries a case mark), which the fixer may never change"
    added = [l[1:] for l in g.out("diff", start, head, "--", path).splitlines()
             if l.startswith("+") and not l.startswith("+++")]
    hit = next((l.strip() for l in added if SKIP_RE.search(l)), None)
    if hit:
        return "skips or disables a test (%s), which the fixer may never do" % hit[:80]
    if len(TEST_DEF_RE.findall(new.out)) < len(TEST_DEF_RE.findall(before)):
        return "removes a test, which the fixer may never do"
    return None


def audit_round(g, start, main, cfg=None, members=(), declared=None):
    """A done round's commits (start..HEAD) checked against D-110 and issue #58: (refused, allowed).
    refused: lines naming each changed acceptance case and each changed test file the fixer may not
    change; allowed: edit_grant of each changed test file the rule allows (never_allowed is
    None and a member or the declaration grants it). What came from main is left out (round_changes):
    a path a merge commit took from one side counts only where the merge resolved it differently
    from both sides, or a commit of its own changed it (issue #61)."""
    head = g.sha("HEAD")
    if not head or head == start:
        return [], []
    merged = main if main and g.sha(main) and not g.is_ancestor(main, start) else None
    changed_cases, changed_tests = casediff.round_changes(
        g, start, head, also=merged, roots=casediff.test_roots(cfg) if cfg is not None else ())
    refused, allowed = [], []
    for path, name, ident in changed_cases:
        if name is None:
            refused.append("%s: a case file that does not parse" % path)
        else:
            refused.append("%s %s: an acceptance case of #%s changed" % (path, name, ident))
    for path in changed_tests:
        why = never_allowed(g, start, head, path)
        grant = None if why else edit_grant(path, members, declared)
        if why:
            refused.append("%s: %s" % (path, why))
        elif grant is None:
            refused.append("%s: test file changed, and no member ticket lists it in updates_tests or is "
                           "named for it in test_updates with one of its acceptance items" % path)
        else:
            allowed.append(grant)
    return refused, allowed


TEST_EDIT_EVENT = casediff.TEST_EDIT_EVENT


def record_test_edits(pool, gid, rnd, allowed):
    """One group event naming every test file a fix round changed under issue #58."""
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, TEST_EDIT_EVENT, round=rnd, tests=allowed)
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fix round %d changed %d test file(s) under #58" % (gid, rnd, len(allowed)))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the fixer's test changes: %s" % exc, file=sys.stderr)


def drop_round(pool, g, gid, branch, rnd, start, main, kind, cfg=None):
    """A round whose hand-in is not `done` (decision, blocked, rejected, none) but whose branch moved
    past `start`: none of its commits stay. HEAD is kept under refs/devloop/dropped/<gid>-r<rnd>,
    `branch` goes back to `start` (uncommitted changes dropped too), one group event records it.
    Returns the sentence the round's page carries (it names what the commits changed in cases
    or tests, test_changes)."""
    head = g.sha("HEAD")
    found = test_changes(g, start, main, cfg)
    ref = "refs/devloop/dropped/%s-r%d" % (gid, rnd)
    g.run("update-ref", ref, head)
    g.run("reset", "-q", "--hard", start)
    count = len(g.commits_not_in(head, [start]))

    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, "fixer commits dropped", round=rnd, kind=kind, commits=count, ref=ref,
                  **({"tests": found[:10]} if found else {}))
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fixer's %d commit(s) dropped (hand-in %s)" % (gid, count, kind))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the dropped commits: %s" % exc, file=sys.stderr)
    return ("\nthe fixer's %d commit(s) of round %d were not kept (a %s hand-in keeps none): %s is back "
            "on %s, their HEAD %s is kept under %s%s" % (
                count, rnd, kind or "missing", branch, start[:12], head[:12], ref,
                ("; they also changed cases or tests: " + "; ".join(found[:10])) if found else ""))


def refuse_test_changes(pool, g, gid, branch, rnd, start, main, cfg=None, members=(), declared=None):
    """Issue #36 / D-110 / #58: check a `done` round against its real diff (audit_round). When it
    changed a case, or a test the rule for redefined behaviour does not allow, keep the round's HEAD
    under refs/devloop/refused/<gid>-r<rnd>, put `branch` back on `start`, write one decision page
    and return True (the group stops). Test changes the rule allows are recorded (record_test_edits)."""
    found, allowed = audit_round(g, start, main, cfg, members, declared)
    if not found:
        if allowed:
            record_test_edits(pool, gid, rnd, allowed)
        return False
    head = g.sha("HEAD")
    ref = "refs/devloop/refused/%s-r%d" % (gid, rnd)
    g.run("update-ref", ref, head)
    g.run("reset", "-q", "--hard", start)
    pool.report("decision", gid, chain.with_behind(
        "group %s: fix round %d refused: its commits change acceptance cases or tests, which the fixer may "
        "not change (only an old test a member ticket's acceptance item redefines, listed in that ticket's "
        "updates_tests or declared in test_updates; what a merge took unchanged from main is main's, but a "
        "conflict resolved in a test file counts): %s; %s is back on %s, the round's HEAD %s is kept under %s"
        % (gid, rnd, "; ".join(found[:10]), branch, start[:12], head[:12], ref), pool.snapshot(), gid),
        **pages.ask("%s: the fixer changed cases or tests, which it may not do: run the fix again?" % gid,
                    [pages.option("group-ready", "the next fixer starts from the branch before this round",
                                  "Fix again in code. Change no acceptance case, and a test only where a "
                                  "member ticket's acceptance item redefines what it asserts (listed in "
                                  "updates_tests or declared in test_updates); if another test is wrong, hand "
                                  "in a decision."),
                     pages.option("group-cancel", "the group's tickets are cancelled")],
                    "a fixer's change to a case or test is never landed"))
    return True


def ruling_section(group):
    """The prompt section for the group's latest user note ("" without one)."""
    notes = group.get("notes") or []
    if not notes:
        return ""
    last = notes[-1]
    text = agents.web_guarded(last["text"]) if last.get("via") == "web" else last["text"]
    return ("## The user's ruling for this group\n\n%s\n\n"
            "This ruling is the only thing that allows you to go beyond the tickets' text: where it says so, "
            "you may change code in a way a frozen ticket does not say. It never allows changing a test or "
            "an acceptance case.\n" % text)


def _record_cost(pool, gid, cost):
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            group.setdefault("cost", []).append(cost)
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fixer cost" % gid)
    except osx.OSFailure:
        pass


def quota_mark(until, text):
    """The group's "waiting" mark while its fixer waits for a quota reset (the issuer's shape)."""
    return {"reason": "quota", "since": osx.now(),
            "until": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(until)), "text": (text or "")[:200]}


def quota_hook(pool, gid):
    """agents.start's on_quota for the fixer: before the wait the run's row goes into the group's
    cost with the "waiting" mark and an event; after it the mark goes and an event says so."""
    def on_quota(phase, row=None, until=None, text=None):
        if phase == "wait":
            mark = quota_mark(until, text)

            def change(tx):
                group = tx.data.groups.get(gid)
                if group is not None:
                    if row is not None:   # None: every command was cooling, nothing ran
                        group.setdefault("cost", []).append(row)
                    group["waiting"] = mark
                    event(group, "waiting for quota", until=mark["until"],
                          **({"role": row.get("role")} if row else {}))
                    tx.put_group(group)
            pool.update(change, "group %s: fixer waiting for quota" % gid)
        else:
            _drop_waiting(pool, gid, "quota wait over")
    return on_quota


def _drop_waiting(pool, gid, what=None):
    """Remove the group's "waiting" mark (with event `what` when given); no-op without one."""
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None and ("waiting" in group or what):
            group.pop("waiting", None)
            if what:
                event(group, what)
            tx.put_group(group)
    pool.update(change, "group %s: %s" % (gid, what or "quota wait dropped"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--group", required=True)
    ap.add_argument("--report", required=True, help="regression.py --out file")
    ap.add_argument("--round", type=int, help="the fix round (default: the group's fix_round)")
    args = ap.parse_args(argv)
    def on_signal(signum, frame):
        raise agents.Interrupted("signal %d" % signum)
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    live = []
    pool = None
    cfg = fixer_name = None
    try:
        cfg = Config()
        report = osx.read_json(args.report, {}) or {}
        pool = pool_for(cfg)
        fixer_name = "fixer-" + args.group
        grp = pool.snapshot().groups.get(args.group) or {}
        inflight.put(cfg, fixer_name, {
            "kind": "fixer", "stamp": osx.stamp(), "group": args.group,
            "round": args.round if args.round is not None else grp.get("fix_round") or 0, "max_rounds": cfg.max_rounds, "result": None})
        return fix(cfg, pool, args.group, report, live, args.round, report_path=args.report)
    except agents.Interrupted:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for p in list(live):
            try:
                row = p.stop()
                if row is not None and pool is not None:
                    _record_cost(pool, args.group, row)
            except Exception as exc:
                print("auto_fixer: could not record the fixer's cost: %s" % exc, file=sys.stderr)
        if pool is not None:
            try:
                _drop_waiting(pool, args.group)
            except Exception as exc:
                print("auto_fixer: could not clear the group's quota wait: %s" % exc, file=sys.stderr)
        return 4
    except osx.OSFailure as exc:
        print("auto_fixer: %s" % exc, file=sys.stderr)
        return 2
    finally:
        if fixer_name is not None:
            inflight.drop(cfg, fixer_name)


if __name__ == "__main__":
    sys.exit(main())
