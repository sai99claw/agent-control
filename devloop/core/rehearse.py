"""`actl doctor --rehearse` (#216): before the first ticket, run the project's preflight and one test
run per layer in a fresh devloop worktree under each environment devloop's agents run in.

Steps, in order (rehearse()): take one test run of the machine (slots.take_test_run, waiting at most
devloop.slot_wait_seconds, else exit 1 naming the holders); make <worktrees>/rehearse detached at devloop.main_branch and run devloop.worktree_setup in it;
name the gitignored files of the main checkout the worktree lacks (devloop.rehearse_ignored_files, #217);
rehearse each environment; run each layer in two worktrees at once (#218); print the last line;
remove the worktrees whatever happened.

Environments: `plain` (a chain holds a command that is not an adapter command) runs the steps
through core/testrun here, with the environment devloop gives an agent. An account runs its
adapter command with a stand-in folder first on PATH: the stand-in programs agy, claude and codex
exec devloop/rehearse_cli.py, which runs the same steps with the environment the adapter gave it
and records them in the environment's result file. No real CLI starts. Nothing goes into the pool;
the logs are under <worktrees>/runs/rehearse/.
"""

import fnmatch
import json
import os
import shlex
import shutil
import threading
import time

from . import accounts, osx, slots, testrun, worktrees
from .config import DEFAULT_AGENTS, Config
from .gitx import Git

PLAN_ENV = "AC_REHEARSE_PLAN"
STAND_IN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rehearse_cli.py")
NOTHING = "  run: nothing to run (set devloop.rehearse_ids)"


class CannotStart(osx.OSFailure):
    """The rehearsal cannot start (exit 2)."""


def layers(cfg):
    """[(layer name, [ids])]: devloop.rehearse_ids in order, else one layer `base` holding the base
    ids; [] when there is nothing to run."""
    given = cfg.values.get("rehearse_ids")
    if given is not None:
        return [(name, [tid]) for name, tid in given.items()]
    base = cfg.base_test_ids
    return [("base", base)] if base else []


def steps(cfg):
    """The steps every environment runs: [(label, command, ids, log folder name)]."""
    out = [("preflight", "preflight", [], "preflight")]
    for i, (name, ids) in enumerate(layers(cfg), 1):
        out.append(("run %s (%s)" % (name, " ".join(ids)), "run", ids, "run-%d" % i))
    return out


def environments(cfg):
    """[(name, adapter argv or None)]: `plain` first when a role's chain (a chain that does not load
    left out) holds a command that is not an adapter command, then each account id among the
    adapter commands with its first command, in order of first appearance."""
    plain, found = False, {}
    for role in DEFAULT_AGENTS:
        try:
            chain = cfg.agent_chain(role)
        except osx.OSFailure:
            continue
        for argv in chain:
            aid = accounts.account_of(argv)
            if aid is None:
                plain = True
            elif aid not in found:
                found[aid] = list(argv)
    return ([("plain", None)] if plain else []) + list(found.items())


def run_steps(cfg, tree, plan_steps):
    """Run `plan_steps` ([label, command, ids, log folder]) on `tree`, each whatever the earlier
    ones gave: {"home": the HOME the tests see, "steps": [{"label", "ok", "text", "log"}]}."""
    out = []
    for label, command, ids, log in plan_steps:
        res = testrun.run(cfg, tree, command, ids, keep_dir=log)
        ok = res.status == testrun.GREEN
        first = (res.summary().splitlines() or [res.status])[0]
        out.append({"label": label, "ok": ok, "text": "" if ok else first, "log": res.log_dir})
    return {"home": cfg.env(AC_CODE_ROOT=tree).get("HOME", ""), "steps": out}


def without_folder(path, folder):
    """PATH string `path` without the entries that are `folder`."""
    real = os.path.realpath(folder)
    return os.pathsep.join(p for p in path.split(os.pathsep) if not p or os.path.realpath(p) != real)


def write_stand_ins(folder):
    """The folder holding the stand-in programs agy, claude and codex (each execs the stand-in)."""
    osx.makedirs(folder)
    for cli in accounts.CLIS:
        path = os.path.join(folder, cli)
        with open(path, "w") as fh:
            fh.write('#!/bin/sh\nexec python3 %s "$@"\n' % shlex.quote(STAND_IN))
        os.chmod(path, 0o755)
    return folder


def first_line(path):
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                if line.strip():
                    return line.strip()
    except OSError:
        pass
    return None


def account_run(cfg, tree, name, argv, plan_steps, folder, bin_dir):
    """Start the adapter command `argv` with the stand-ins first on PATH: its recorded result, or
    (None, why it cannot run)."""
    plan_path, result_path = os.path.join(folder, "plan.json"), os.path.join(folder, "result.json")
    osx.write_json(plan_path, {"tree": tree, "bin": bin_dir, "steps": plan_steps, "result": result_path})
    env = cfg.env(AC_CODE_ROOT=tree, DEVLOOP_RUN_DIR=folder, **{PLAN_ENV: plan_path})
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    log = os.path.join(folder, "adapter.log")
    proc = osx.spawn(argv, cwd=tree, env=env, log_path=log, stdin_text="")
    osx.wait(proc, cfg.agent_timeout_seconds)
    try:
        result = osx.read_json(result_path, None)
    except osx.OSFailure:
        result = None
    if not isinstance(result, dict):
        return None, first_line(log) or "no result"
    return result, None


def report(name, result, why, nothing):
    """The lines of one environment and whether it passed; `nothing`: no layer to run."""
    if result is None:
        return ["environment %s: cannot run: %s" % (name, why)], False
    ok = all(s["ok"] for s in result["steps"])
    lines = ["environment %s (HOME=%s): %s" % (name, result["home"], "ok" if ok else "failed")]
    for s in result["steps"]:
        lines.append("  %s: %s" % (s["label"], "ok" if s["ok"] else "%s (log %s)" % (s["text"], s["log"])))
    if nothing:
        lines.insert(2, NOTHING)
    return lines, ok


def missing_ignored(cfg, repo, tree):
    """#217: the gitignored files of the main checkout that match devloop.rehearse_ignored_files and
    are not at the same path in the rehearsal worktree, in the order git lists them."""
    patterns = cfg.values.get("rehearse_ignored_files")
    if not patterns:
        return []
    listed = repo.out("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    found = []
    for path in listed.split("\0"):
        if not path or path.endswith("/"):
            continue
        if any(fnmatch.fnmatch(path if "/" in pat else os.path.basename(path), pat) for pat in patterns) \
                and not os.path.exists(os.path.join(tree, path)):
            found.append(path)
    return found


def ignored_rows(paths):
    return [("warning", "%s is gitignored and in the main checkout but not in devloop's worktrees after "
             "devloop.worktree_setup: builds and tests in agent worktrees run without it" % path,
             "copy it in devloop.worktree_setup, or commit a default the tests can use") for path in paths]


PAIR = "two worktrees at once: "


def pair_skip(cfg, first):
    """#218: why the two-worktree step is not rehearsed, or None to run it. `first`: the first
    environment's result (None when it could not run or there was none)."""
    if cfg.machine_slots is not None and cfg.machine_slots < 2:
        return "devloop.machine_slots is 1, so devloop never runs two test runs at once"
    if not layers(cfg):
        return "no layer to run"
    if first is None or not all(s["ok"] for s in first["steps"] if s["label"].startswith("run ")):
        return "a layer failed alone"
    return None


def run_pair(cfg, trees, folder):
    """#218: for each layer in order, start its `run` in every tree of `trees` before waiting for any;
    the lines for the runs that were not green, in layer then tree order."""
    failed = []
    for i, (name, ids) in enumerate(layers(cfg), 1):
        results = [None] * len(trees)

        def one(k, tree):
            keep = os.path.join(folder, os.path.basename(tree), "run-%d" % i)
            results[k] = testrun.run(cfg, tree, "run", ids, keep_dir=keep)

        threads = [threading.Thread(target=one, args=(k, t)) for k, t in enumerate(trees)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for tree, res in zip(trees, results):
            if res.status != testrun.GREEN:
                first = (res.summary().splitlines() or [res.status])[0]
                failed.append("  run %s (%s) in %s: %s (log %s)" % (name, " ".join(ids), tree, first, res.log_dir))
    return failed


def pair_lines(cfg, repo, trees, sha, folder):
    """#218: the two-worktree step's lines and whether it failed; makes trees[1] (the caller removes it)."""
    try:
        worktrees.detached_tree(cfg, repo, trees[1], sha)
    except worktrees.SetupFailed as exc:
        return [PAIR + "cannot run: devloop.worktree_setup failed in %s: %s" % (trees[1], exc)], True
    failed = run_pair(cfg, trees, folder)
    if not failed:
        return [PAIR + "ok"], False
    return [PAIR + "failed: a layer that passes alone failed while another worktree ran it (fixed ports, "
            "or a file outside the worktree that both use)"] + failed, True


def rehearse(cfg):
    """Print the rehearsal; return its exit code (1 when an environment failed or cannot run, the
    setup failed or the two-worktree step failed, else 0). Raises CannotStart before anything is made."""
    repo = Git(cfg.root)
    sha = repo.sha(cfg.main_branch)
    if sha is None:
        raise CannotStart("no main branch %s in %s (devloop.main_branch)" % (cfg.main_branch, cfg.root))
    tree = os.path.join(cfg.worktree_root, "rehearse")
    tree2 = os.path.join(cfg.worktree_root, "rehearse-2")
    out = os.path.join(cfg.worktree_root, "runs", "rehearse")
    began = time.time()
    slot = slots.take_test_run(cfg, slots.wait_deadline(cfg, began), "actl doctor --rehearse")
    if slot is None:
        print("actl doctor --rehearse: did not start: %s" % slots.wait_busy(
            cfg, time.time() - began))
        return 1
    before = os.environ.get(slots.ENV)
    try:
        if slot.path:
            os.environ[slots.ENV] = slot.path
        shutil.rmtree(out, ignore_errors=True)
        bin_dir = write_stand_ins(os.path.join(out, "bin"))
        # 1. the worktree, set up as any new devloop worktree
        try:
            worktrees.detached_tree(cfg, repo, tree, sha)
        except worktrees.SetupFailed as exc:
            print("rehearse: devloop.worktree_setup failed: %s" % exc)
            return 1
        print("rehearse: worktree %s at %s %s" % (tree, cfg.main_branch, sha[:12]))
        rows = ignored_rows(missing_ignored(cfg, repo, tree))
        if rows:
            from project_config import print_rows
            print_rows(rows)
        # 2. each environment
        failed, envs, first = 0, environments(cfg), None
        for name, argv in envs:
            folder = osx.makedirs(os.path.join(out, name))
            plan_steps = [[label, command, ids, os.path.join(folder, log)]
                          for label, command, ids, log in steps(cfg)]
            if argv is None:
                result, why = run_steps(cfg, tree, plan_steps), None
            else:
                result, why = account_run(cfg, tree, name, argv, plan_steps, folder, bin_dir)
            lines, ok = report(name, result, why, not layers(cfg))
            print("\n".join(lines), flush=True)
            failed += 0 if ok else 1
            if name == envs[0][0]:
                first = result
        # 3. two worktrees at once (#218)
        why = pair_skip(cfg, first)
        if why:
            pair, pair_failed = [PAIR + "not rehearsed (%s)" % why], False
        else:
            pair, pair_failed = pair_lines(cfg, repo, [tree, tree2], sha, os.path.join(out, "pair"))
        print("\n".join(pair), flush=True)
        # 4. the last line
        tail = "; two worktrees at once failed" if pair_failed else ""
        if failed:
            print("actl doctor --rehearse: %d of %d environments failed%s" % (failed, len(envs), tail))
        else:
            print("actl doctor --rehearse: %d environments passed%s" % (len(envs), tail))
        return 1 if failed or pair_failed else 0
    finally:
        try:
            try:
                repo.remove_worktree(tree)
            finally:
                repo.remove_worktree(tree2)
        finally:
            if before is None:
                os.environ.pop(slots.ENV, None)
            else:
                os.environ[slots.ENV] = before
            slot.release()


def main(root):
    """`actl doctor --rehearse`'s part after doctor's rows: its exit code (2 when it cannot start)."""
    try:
        return rehearse(Config(root))
    except osx.OSFailure as exc:
        print("actl doctor --rehearse: cannot start: %s" % exc)
        return 2


def stand_in(environ):
    """The stand-in's body (devloop/rehearse_cli.py): drop its folder from PATH, run the plan's
    steps and record them. Returns the exit code."""
    try:
        plan = osx.read_json(environ[PLAN_ENV], None)
        environ["PATH"] = without_folder(environ.get("PATH", ""), plan["bin"])
        result = run_steps(Config(), plan["tree"], plan["steps"])
        osx.write_json(plan["result"], result)
    except (osx.OSFailure, KeyError, TypeError) as exc:
        print("rehearse stand-in: %s" % exc, flush=True)
        return 1
    return 0
