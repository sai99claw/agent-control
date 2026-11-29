"""#227 units: PidLock's extra field, when a restart begins, what it holds, how run() ends while one
is pending, and a failed replace. Stand-in children instead of real jobs."""

import contextlib
import io
import json
import os
import signal
import sys
import tempfile
import shutil
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import home_version, osx  # noqa: E402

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
        lock = osx.PidLock(path).acquire(extra={"ac_sha": None})
        st = self.read(path)
        self.assertEqual(set(st), {"pid", "host", "boot", "started", "ac_sha"})
        self.assertIsNone(st["ac_sha"])
        self.assertEqual(st["pid"], os.getpid())
        lock.release()
        self.assertEqual(os.path.getsize(path), 0)


class RestartUnits(LoopCase):

    def ctl(self, ac_sha=OLD, home=None):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool, ac_sha=ac_sha)
        if home is not None:
            c.cfg.home = home
        c.started = []
        c._start_job = lambda gid, kind, argv, out, **kw: c.started.append((gid, kind))
        return c

    def ac_repo(self):
        ac = os.path.join(self.tmp, "ac")
        os.makedirs(ac)
        git(ac, "init", "-q", "-b", "main")
        git(ac, "commit", "-q", "--allow-empty", "-m", "one")
        return ac, git(ac, "rev-parse", "HEAD")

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
        ac, _ = self.ac_repo()
        c = self.ctl(ac_sha=None, home=ac)
        self.assertEqual(self.check(c), [])
        self.assertIsNone(c.restart_to)

    def test_subfolder_of_a_checkout_is_not_a_reading(self):
        ac, _ = self.ac_repo()
        sub = os.path.join(ac, "sub")
        os.makedirs(sub)
        self.assertIsNone(home_version.head(sub))

    def test_moved_head_begins_once_with_one_line(self):
        ac, old = self.ac_repo()
        c = self.ctl(ac_sha=old, home=ac)
        c.children = {"issuer:1": Child(), "regression:g1": Child(), "keeper": Child(ended=True)}
        self.assertEqual(self.check(c), [])
        git(ac, "commit", "-q", "--allow-empty", "-m", "two")
        new = git(ac, "rev-parse", "HEAD")
        lines = self.check(c)
        self.assertEqual(lines, [
            "ticket_controller: agent-control moved from %s to %s: no new issuer or job starts; restarting "
            "on the new code once the jobs this controller started have ended (2 running)" % (old[:12], new[:12])])
        self.assertEqual(c.restart_to, new)
        git(ac, "commit", "-q", "--allow-empty", "-m", "three")
        self.assertEqual(self.check(c), [])
        self.assertEqual(c.restart_to, new)
        self.assertEqual(self.snap().inbox, {})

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
        with mock.patch.dict(os.environ, {"AC_ROOT": self.proj}), \
                mock.patch.object(ticket_controller.Controller, "run", run), \
                mock.patch.object(ticket_controller.home_version, "head", return_value=OLD), \
                mock.patch.object(ticket_controller.home_version, "check", return_value=("agent-control x", [])), \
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
        why = "cannot restart on agent-control %s: exec format error" % NEW[:12]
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
