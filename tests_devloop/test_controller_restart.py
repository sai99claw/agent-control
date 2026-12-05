"""#227: a controller records KeepDAG's commit and, when that checkout's HEAD moves, starts
nothing new, waits for its own jobs and replaces itself with the new code. Run against a copy of
KeepDAG (devloop/, scripts/, bin/ in a fresh git repo), so the tree under test is never
committed to. Expected texts from the ticket, not the code."""

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HOME, LoopCase, git  # noqa: E402
from core import home_version, osx  # noqa: E402

MOVED = "ticket_controller: KeepDAG moved from %s to %s"


class T227Acceptance(LoopCase):

    def setUp(self):
        super().setUp()
        self.keepdag = os.path.join(self.tmp, "keepdag")
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for sub in ("devloop", "scripts", "bin"):
            shutil.copytree(os.path.join(HOME, sub), os.path.join(self.keepdag, sub), ignore=ignore)
        git(self.keepdag, "init", "-q", "-b", "main")
        git(self.keepdag, "add", "-A")
        git(self.keepdag, "commit", "-q", "-m", "copy")
        self.lock = os.path.join(self.tmp, "wt", "controller.lock")
        self.err_path = os.path.join(self.tmp, "controller.err")
        self.proc = None

    def start(self):
        self.err = open(self.err_path, "w")
        self.addCleanup(self.err.close)
        self.proc = subprocess.Popen(
            ["python3", os.path.join(self.keepdag, "devloop", "ticket_controller.py"), "--forever"],
            cwd=self.proj, env=self.env, stdout=subprocess.DEVNULL, stderr=self.err)
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                pass

    def stamp(self):
        try:
            with open(self.lock) as fh:
                text = fh.read()
        except OSError:
            return {}
        if not text.strip():
            return {}                      # emptied for a moment at the restart
        try:
            return json.loads(text)
        except ValueError:
            return {}

    def stderr_lines(self):
        with open(self.err_path) as fh:
            return fh.read().splitlines()

    def wait_for(self, cond, seconds, what):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if cond():
                return
            time.sleep(0.1)
        self.fail("%s not within %d s; stderr:\n%s" % (what, seconds, "\n".join(self.stderr_lines())))

    def head(self):
        return git(self.keepdag, "rev-parse", "HEAD")

    def moved_lines(self, old, new):
        return [ln for ln in self.stderr_lines() if ln.startswith(MOVED % (old[:12], new[:12]))]

    def test_stamp_has_keepdag_sha(self):
        """Item 1: right after start the lock's stamp holds keepdag_sha beside pid, host, boot, started."""
        self.start()
        self.wait_for(lambda: self.stamp().get("pid") == self.proc.pid, 20, "the stamp")
        st = self.stamp()
        self.assertEqual(st.get("keepdag_sha"), self.head())
        self.assertTrue({"pid", "host", "boot", "started"} <= set(st), st)
        self.proc.terminate()
        self.assertEqual(self.proc.wait(timeout=60), 0)

    def test_records_sha_and_restarts_when_idle(self):
        """Items 2, 4 (acceptance 7): the stamp's keepdag_sha, then the idle restart in the same pid."""
        old = self.head()
        self.start()
        self.wait_for(lambda: self.stamp().get("keepdag_sha") == old and self.stamp().get("pid") == self.proc.pid,
                      20, "stamp with keepdag_sha %s" % old)
        git(self.keepdag, "commit", "-q", "--allow-empty", "-m", "moved")
        new = self.head()
        self.wait_for(lambda: self.stamp().get("keepdag_sha") == new and self.stamp().get("pid") == self.proc.pid,
                      20, "stamp with keepdag_sha %s" % new)
        self.assertIsNone(self.proc.poll())
        self.assertEqual(len(self.moved_lines(old, new)), 1, self.stderr_lines())
        self.proc.terminate()
        self.assertEqual(self.proc.wait(timeout=60), 0)

    def test_holds_dispatch_until_own_jobs_end(self):
        """Item 3 (acceptance 8): no dispatch while the restart waits; both land after the gate."""
        gate = os.path.join(self.tmp, "gate")
        self.env["FAKE_GATE"] = gate
        self.plan(worker={"1": ["gated"]})
        self.add(1)
        old = self.head()
        self.start()
        self.wait_for(lambda: self.state(1) == "running" and self.stamp().get("keepdag_sha") == old,
                      60, "ticket 1 running")
        git(self.keepdag, "commit", "-q", "--allow-empty", "-m", "moved")
        new = self.head()
        self.wait_for(lambda: self.moved_lines(old, new), 20, "the moved line")
        self.add(2)
        until = time.time() + 2.0
        while time.time() < until:
            self.assertEqual(self.state(1), "running")
            self.assertEqual(self.state(2), "ready")
            time.sleep(0.1)
        open(gate, "w").close()
        self.wait_for(lambda: self.state(1) == "landed" and self.state(2) == "landed", 120, "both landed")
        st = self.stamp()
        self.assertEqual((st.get("keepdag_sha"), st.get("pid")), (new, self.proc.pid))
        self.assertEqual(len(self.moved_lines(old, new)), 1, self.stderr_lines())



class RestartWithLostChildren(LoopCase):
    """Review 18: a child whose group job was cleared elsewhere does not hold a restart forever."""

    def test_run_restarts_once_only_unreferenced_exited_children_are_left(self):
        from unittest import mock
        import ticket_controller
        from core.config import Config
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "branch": "int/g1", "state": "stuck",
                                                  "members": [], "fix_round": 0, "job": None}), "test: g1")
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.restart_to = "0" * 40
        c.children["regression:g1"] = mock.Mock(pid=4252, returncode=0, poll=mock.Mock(return_value=0))
        with mock.patch.object(c, "check_home"), \
                mock.patch.object(c, "remind", side_effect=[None, AssertionError("a second loop: no restart")]):
            self.assertEqual(c.run(forever=True), ticket_controller.RESTART)
        self.assertEqual(c.children, {})


OLD, NEW = "a" * 40, "b" * 40


class Child:
    """A stand-in Popen: running until `ended` is set."""

    def __init__(self, ended=False):
        self.ended, self.returncode, self.pid = ended, 0 if ended else None, 0

    def poll(self):
        return 0 if self.ended else None


class PidLockExtra(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lock-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def read(self, path):
        with open(path) as fh:
            return json.load(fh)

    def test_without_extra_writes_the_plain_stamp(self):
        path = os.path.join(self.tmp, "a.lock")
        lock = osx.PidLock(path).acquire()
        self.addCleanup(lock.release)
        self.assertEqual(set(self.read(path)), {"pid", "host", "boot", "started"})

    def test_extra_fields_beside_the_stamp(self):
        path = os.path.join(self.tmp, "b.lock")
        lock = osx.PidLock(path).acquire(extra={"keepdag_sha": None})
        st = self.read(path)
        self.assertEqual(set(st), {"pid", "host", "boot", "started", "keepdag_sha"})
        self.assertIsNone(st["keepdag_sha"])
        self.assertEqual(st["pid"], os.getpid())
        lock.release()
        self.assertEqual(os.path.getsize(path), 0)


class RestartUnits(LoopCase):

    def ctl(self, keepdag_sha=OLD, home=None):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool, keepdag_sha=keepdag_sha)
        if home is not None:
            c.cfg.home = home
        c.started = []
        c._start_job = lambda gid, kind, argv, out, **kw: c.started.append((gid, kind))
        return c

    def keepdag_repo(self):
        keepdag = os.path.join(self.tmp, "keepdag")
        os.makedirs(keepdag)
        git(keepdag, "init", "-q", "-b", "main")
        git(keepdag, "commit", "-q", "--allow-empty", "-m", "one")
        return keepdag, git(keepdag, "rev-parse", "HEAD")

    def group(self, gid="g1", **fields):
        git(self.proj, "branch", "int/" + gid, "main")
        g = {"id": gid, "branch": "int/" + gid, "state": "open", "alone": False, "members": ["1"],
             "fix_round": 0, "job": None}
        g.update(fields)

        def change(tx):
            tx.put_group(g)
        self.pool.update(change, "test: group %s" % gid)

    def check(self, c):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            c.check_home()
        return err.getvalue().splitlines()

    # ---------------------------------------------------- item 2

    def test_head_unreadable_never_begins_a_restart(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        c = self.ctl(home=plain)
        self.assertIsNone(home_version.head(plain))
        self.assertEqual(self.check(c), [])
        self.assertIsNone(c.restart_to)
        c = self.ctl(home=os.path.join(self.tmp, "missing"))
        self.assertEqual(self.check(c), [])
        self.assertIsNone(c.restart_to)

    def test_unknown_recorded_sha_never_begins_a_restart(self):
        keepdag, _ = self.keepdag_repo()
        c = self.ctl(keepdag_sha=None, home=keepdag)
        self.assertEqual(self.check(c), [])
        self.assertIsNone(c.restart_to)

    def test_subfolder_of_a_checkout_is_not_a_reading(self):
        keepdag, _ = self.keepdag_repo()
        sub = os.path.join(keepdag, "sub")
        os.makedirs(sub)
        self.assertIsNone(home_version.head(sub))

    def test_moved_head_begins_once_with_one_line(self):
        keepdag, old = self.keepdag_repo()
        c = self.ctl(keepdag_sha=old, home=keepdag)
        c.children = {"issuer:1": Child(), "regression:g1": Child(), "keeper": Child(ended=True)}
        self.assertEqual(self.check(c), [])
        git(keepdag, "commit", "-q", "--allow-empty", "-m", "two")
        new = git(keepdag, "rev-parse", "HEAD")
        lines = self.check(c)
        self.assertEqual(lines, [
            "ticket_controller: KeepDAG moved from %s to %s: no new issuer or job starts; restarting "
            "on the new code once the jobs this controller started have ended (2 running)" % (old[:12], new[:12])])
        self.assertEqual(c.restart_to, new)
        git(keepdag, "commit", "-q", "--allow-empty", "-m", "three")
        self.assertEqual(self.check(c), [])
        self.assertEqual(c.restart_to, new)
        self.assertEqual(self.snap().inbox, {})

    def test_git_runs_only_when_head_files_move_or_a_minute_passed(self):
        keepdag, old = self.keepdag_repo()
        c = self.ctl(keepdag_sha=old, home=keepdag)
        now = [1000.0]
        c.home_watch = home_version.HeadWatch(keepdag, clock=lambda: now[0])
        real = home_version.head
        with mock.patch.object(home_version, "head", side_effect=real) as head:
            self.assertEqual(self.check(c), [])
            self.assertEqual(self.check(c), [])
            now[0] += home_version.HEAD_RECHECK - 1
            self.assertEqual(self.check(c), [])
            self.assertEqual(head.call_count, 1)        # one git reading while nothing moved
            now[0] += 1
            self.assertEqual(self.check(c), [])
            self.assertEqual(head.call_count, 2)        # a minute on: git again
            git(keepdag, "commit", "-q", "--allow-empty", "-m", "two")
            new = git(keepdag, "rev-parse", "HEAD")
            lines = self.check(c)
            self.assertEqual(head.call_count, 3)        # the branch's ref moved: git at once
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(MOVED % (old[:12], new[:12])), lines)
        self.assertEqual(c.restart_to, new)

    def test_head_stamp_follows_a_worktree_and_a_branch_switch(self):
        keepdag, _ = self.keepdag_repo()
        wt = os.path.join(self.tmp, "keepdag-wt")
        git(keepdag, "worktree", "add", "-q", "-b", "side", wt)
        before = home_version.head_stamp(wt)
        self.assertIsNotNone(before)
        self.assertEqual(home_version.head_stamp(wt), before)
        git(wt, "commit", "-q", "--allow-empty", "-m", "side")
        moved = home_version.head_stamp(wt)
        self.assertNotEqual(moved, before)
        git(wt, "checkout", "-q", "--detach")
        self.assertNotEqual(home_version.head_stamp(wt), moved)
        self.assertIsNone(home_version.head_stamp(os.path.join(self.tmp, "missing")))

    # ---------------------------------------------------- item 3

    def test_fix_round_is_recorded_with_fix_retry(self):
        self.add(1)
        self.group(state="pr")
        report = os.path.join(self.tmp, "report.json")
        osx.write_json(report, {"status": "red"})
        c = self.ctl()
        c.restart_to = NEW
        c.start_fixer("g1", report, 2)
        g = self.snap().groups["g1"]
        self.assertEqual((g["state"], g.get("fix_retry"), g.get("fix_report"), g.get("fix_round"), g.get("job")),
                         ("pr", True, report, 1, None))
        self.assertEqual(c.started, [])
        c.advance_groups(self.snap())                # the fix_retry path waits too
        self.assertEqual(c.started, [])
        c.restart_to = None
        c.advance_groups(self.snap())
        self.assertEqual(c.started, [("g1", "fixer")])

    def test_no_regression_while_pending(self):
        self.add(1)
        self.group(state="pr")
        c = self.ctl()
        c.restart_to = NEW
        c.advance_groups(self.snap())
        self.assertEqual(c.started, [])

    def test_verified_stays_verified(self):
        self.add(1)
        main = git(self.proj, "rev-parse", "main")
        self.group(state="verified", verified_sha=main)
        c = self.ctl()
        c.restart_to = NEW
        c.advance_groups(self.snap())
        self.assertEqual(self.snap().groups["g1"]["state"], "verified")
        self.assertEqual(git(self.proj, "rev-parse", "main"), main)

    def test_no_dispatch_no_keeper_no_resumed_release(self):
        self.add(1)
        c = self.ctl()
        c.restart_to = NEW
        c.start_issuer = lambda *a: c.started.append(("issuer",) + a)
        c.start_release = lambda *a, **kw: c.started.append(("release",) + a)
        self.assertEqual(c.dispatch(self.snap()), 0)
        self.assertEqual(self.state(1), "ready")
        self.assertTrue(self.snap().ticket("1").get("group"))    # placed into a group as usual
        self.group("g9", state="landed", release="held", landed_sha=git(self.proj, "rev-parse", "main"))
        c.finish_jobs(self.snap())
        with mock.patch("ticket_controller.memory.due", return_value=[("role", "worker")]):
            self.assertFalse(c.consolidate(self.snap()))
        self.assertEqual(c.started, [])

    # ---------------------------------------------------- item 5

    def test_run_without_forever_restarts_instead_of_idle(self):
        import ticket_controller
        c = self.ctl()
        c.restart_to = NEW
        c.children = {"issuer:1": Child()}
        calls = []

        def tick():
            calls.append(1)
            if len(calls) == 3:
                c.children.clear()
            return False
        c.tick, c.remind, c.cfg.values["poll_seconds"] = tick, lambda: None, 0
        c.report_idle = lambda: self.fail("idle page while a restart is pending")
        with mock.patch.object(ticket_controller.time, "sleep"):
            self.assertEqual(c.run(forever=False), ticket_controller.RESTART)
        self.assertEqual(len(calls), 3)

    def test_sigterm_while_pending_ends_with_0(self):
        import ticket_controller
        c = self.ctl()
        c.restart_to = NEW

        def tick():
            c.stopping = True                       # what the SIGTERM handler sets
            return True
        c.tick, c.remind = tick, lambda: None
        self.assertEqual(c.run(forever=True), 0)

    def run_main(self, rc):
        import ticket_controller

        def run(ctl, forever=False):
            ctl.restart_to = NEW
            return rc
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        self.addCleanup(lambda: [signal.signal(s, h) for s, h in handlers.items()])
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj}), \
                mock.patch.object(ticket_controller.Controller, "run", run), \
                mock.patch.object(ticket_controller.home_version, "head", return_value=OLD), \
                mock.patch.object(ticket_controller.home_version, "check", return_value=("KeepDAG x", [])), \
                mock.patch.object(ticket_controller.os, "execv", side_effect=OSError("exec format error")) as ex, \
                contextlib.redirect_stderr(err):
            code = ticket_controller.main(["--forever"])
        return code, err.getvalue(), ex

    def test_sigterm_exit_does_not_exec(self):
        code, _, ex = self.run_main(0)
        self.assertEqual(code, 0)
        ex.assert_not_called()

    # ---------------------------------------------------- item 6

    def test_failed_replace_writes_the_page_and_exits_2(self):
        import ticket_controller
        code, err, ex = self.run_main(ticket_controller.RESTART)
        self.assertEqual(code, 2)
        args = ex.call_args[0]
        self.assertEqual(args[0], sys.executable)
        self.assertEqual(args[1][0], sys.executable)
        self.assertTrue(args[1][1].endswith(os.path.join("devloop", "ticket_controller.py")))
        self.assertEqual(args[1][2:], ["--forever"])
        why = "cannot restart on KeepDAG %s: exec format error" % NEW[:12]
        self.assertIn("ticket_controller: %s" % why, err.splitlines())
        pages = [p for p in self.snap().inbox.values() if p.get("kind") == "decision"]
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].get("ref"), "controller")
        self.assertEqual(pages[0].get("text"), "the controller stopped: %s" % why)
        self.assertEqual([o.get("action") for o in pages[0].get("options") or []], ["ack"])
        lock = os.path.join(self.tmp, "wt", "controller.lock")
        self.assertEqual(os.path.getsize(lock), 0)


if __name__ == "__main__":
    unittest.main()
