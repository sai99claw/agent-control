"""tickets.py handoff N and the issuer's hand_off pieces: WIP commits, the note, the request
mark, the wait check (implementer's tests of #177)"""

import io
import signal
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, GitIsolatedCase, LoopCase, git  # noqa: E402,F401


class WipCommitUnits(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        import tempfile
        self.repo = tempfile.mkdtemp()
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", self.repo]))
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "someone")
        git(self.repo, "config", "user.email", "someone@example.invalid")
        with open(os.path.join(self.repo, "a.txt"), "w") as fh:
            fh.write("one\n")
        with open(os.path.join(self.repo, ".gitignore"), "w") as fh:
            fh.write("*.log\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")

    def head(self, fmt="%H"):
        return git(self.repo, "log", "-1", "--format=" + fmt).strip()

    def test_nothing_uncommitted_makes_no_commit(self):
        import ticket_issuer
        before = self.head()
        self.assertIsNone(ticket_issuer.wip_commit(self.repo, "m"))
        self.assertEqual(self.head(), before)

    def test_ignored_file_alone_is_nothing(self):
        import ticket_issuer
        with open(os.path.join(self.repo, "x.log"), "w") as fh:
            fh.write("noise\n")
        self.assertIsNone(ticket_issuer.wip_commit(self.repo, "m"))

    def test_untracked_and_tracked_changes_are_committed_as_devloop(self):
        import ticket_issuer
        with open(os.path.join(self.repo, "new.txt"), "w") as fh:
            fh.write("new\n")
        with open(os.path.join(self.repo, "a.txt"), "a") as fh:
            fh.write("two\n")
        sha = ticket_issuer.wip_commit(self.repo, "devloop: handoff of #1 in round 1 (work in progress)")
        self.assertEqual(sha, self.head())
        self.assertEqual(self.head("%an <%ae>|%cn <%ce>|%s"),
                         "devloop <devloop@localhost>|devloop <devloop@localhost>|"
                         "devloop: handoff of #1 in round 1 (work in progress)")
        files = git(self.repo, "show", "--name-only", "--format=", "HEAD").split()
        self.assertEqual(sorted(files), ["a.txt", "new.txt"])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_a_merge_in_progress_is_aborted_first(self):
        import ticket_issuer
        git(self.repo, "checkout", "-q", "-b", "side")
        with open(os.path.join(self.repo, "a.txt"), "w") as fh:
            fh.write("side\n")
        git(self.repo, "commit", "-q", "-am", "side")
        git(self.repo, "checkout", "-q", "main")
        with open(os.path.join(self.repo, "a.txt"), "w") as fh:
            fh.write("main\n")
        git(self.repo, "commit", "-q", "-am", "main")
        before = self.head()
        subprocess.run(["git", "merge", "-q", "side"], cwd=self.repo, capture_output=True)
        self.assertTrue(os.path.exists(os.path.join(self.repo, ".git", "MERGE_HEAD")))
        self.assertIsNone(ticket_issuer.wip_commit(self.repo, "m"))
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".git", "MERGE_HEAD")))
        self.assertEqual(self.head(), before)


class HandoffNoteUnits(unittest.TestCase):
    def test_no_agent(self):
        import ticket_issuer
        note = ticket_issuer.handoff_note("", 3, [], [("t/1", None)])
        self.assertEqual(note, "reason: (none given)\nno agent ran in round 3\nt/1: nothing uncommitted")

    def test_runs_and_trees(self):
        import tempfile
        import ticket_issuer
        log = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        self.addCleanup(os.unlink, log.name)
        log.write("".join("line %d\n" % i for i in range(30)))
        log.close()
        note = ticket_issuer.handoff_note(
            "switch accounts", 1,
            [("worker", ["/usr/bin/python3", "fake.py", "--model", "w"], "w", "running", log.name),
             ("verifier", ["agy.sh"], "agy.sh", "waiting (for quota until 2026-01-01T00:00:00Z)", None)],
            [("t/1", "0123456789abcdef"), ("t/1-cases", None)])
        lines = note.splitlines()
        self.assertEqual(lines[0], "reason: switch accounts")
        self.assertEqual(lines[1], "worker: python3, model w, running; last 20 lines of its log:")
        self.assertEqual(lines[2:22], ["line %d" % i for i in range(10, 30)])
        self.assertEqual(lines[22], "verifier: agy.sh, model agy.sh, waiting (for quota until "
                                    "2026-01-01T00:00:00Z); last 20 lines of its log:")
        self.assertEqual(lines[23], "(no log)")
        self.assertEqual(lines[24:], ["t/1: WIP commit 0123456789ab", "t/1-cases: nothing uncommitted"])


class HandoffRequestUnits(LoopCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            os.environ.pop(k, None)
            self.env.pop(k, None)
        os.environ["AC_ROOT"] = self.proj

    def handoff(self, *argv):
        import tickets
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = tickets.main(["handoff"] + list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_cli_writes_the_request_once(self):
        self.add(1, state="running", target="int/g1")
        rc, out, _ = self.handoff("1", "--reason", "r", "--by", "me")
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("#1: handoff requested"))
        t = self.snap().ticket("1")
        self.assertEqual((t["handoff"]["reason"], t["handoff"]["by"]), ("r", "me"))
        self.assertEqual(t["history"][-1]["event"], "handoff requested")
        rc, _, err = self.handoff("1")
        self.assertEqual(rc, 2)
        self.assertTrue(err.startswith("tickets: "))

    def test_cli_without_by_and_refusals(self):
        self.add(2, state="ready")
        for ident in ("g3", "9", "2"):
            rc, _, err = self.handoff(ident)
            self.assertEqual(rc, 2, ident)
            self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertNotIn("handoff", self.snap().ticket("2"))
        self.add(3, state="running", target="int/g1")
        self.assertEqual(self.handoff("3")[0], 0)
        self.assertEqual(self.snap().ticket("3")["handoff"]["reason"], "")
        self.assertNotIn("by", self.snap().ticket("3")["handoff"])

    def test_issuer_check_and_endings_drop_the_request(self):
        import ticket_controller
        import ticket_issuer
        from core.config import Config
        req = {"at": "x", "reason": "r"}
        self.add(1, state="running", target="int/g1", handoff=req)
        self.add(2, state="running", target="int/g1", handoff=req)
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        with self.assertRaises(ticket_issuer.HandoffRequested) as cm:
            issuer.watch()
        self.assertEqual(cm.exception.request["reason"], "r")
        from core import osx
        self.assertNotIsInstance(cm.exception, osx.OSFailure)
        issuer.release("x")
        self.assertNotIn("handoff", self.snap().ticket("1"))
        ctl = ticket_controller.Controller.__new__(ticket_controller.Controller)
        ctl.pool = self.pool
        ctl._release_orphan("2")
        self.assertNotIn("handoff", self.snap().ticket("2"))


class WaitCheckUnits(LoopCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            os.environ.pop(k, None)
            self.env.pop(k, None)
        os.environ["AC_ROOT"] = self.proj

    def test_a_quota_sleep_calls_the_check_and_its_raise_leaves_finish(self):
        from core import agents
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        quota = ["sh", "-c", "cat >/dev/null; echo 'Error: usage limit reached'; exit 1"]
        self.config(agents=dict(agents_cfg, worker=quota), quota_retry_seconds=600, poll_seconds=0.2)
        calls = []

        class Stop(Exception):
            pass

        def check():
            calls.append(time.time())
            if len(calls) >= 3:
                raise Stop()
        p = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run"), 30,
                         round_no=1, on_quota=lambda *a, **k: None, wait_check=check)
        began = time.time()
        with self.assertRaises(Stop):
            p.finish()
        self.assertLess(time.time() - began, 10)
        self.assertTrue(p.sleeping)
        self.assertIsNotNone(p.until)
        self.assertIsNone(p.stop())          # the quota row went to on_quota: no second row


class HandOffCollectedUnits(unittest.TestCase):
    """hand_off() lists a run finish() already collected and does not say 'no agent ran'."""

    def test_collected_run_is_listed(self):
        import tempfile
        import types
        import ticket_issuer
        log = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        self.addCleanup(os.unlink, log.name)
        log.write("worker handed in\n")
        log.close()
        argv = ["/usr/bin/python3", "fake.py", "--model", "w"]
        hand = types.SimpleNamespace(argv=argv, log=log.name)
        p = types.SimpleNamespace(round_no=2, hand=hand, sleeping=False, until=None, role="worker",
                                  argv=argv, cooling_argv=None, log=log.name)
        old = types.SimpleNamespace(round_no=1, hand=None, sleeping=False, until=None, role="worker",
                                    argv=["old"], cooling_argv=None, log=None)
        t = {"state": "running", "run": "x", "round": 2, "handoff": {"reason": "r"}}
        me = types.SimpleNamespace(
            id="1", ticket=lambda: t, started_agents=[old, p],
            branch="t/1", wt="/nonexistent/t1", cases_branch="t/1-cases", cwt="/nonexistent/t1c",
            save=lambda mutate, msg: mutate(t))
        ticket_issuer.Issuer.hand_off(me, {"reason": "r"}, [])
        note = t["feedback"][-1]
        self.assertNotIn("no agent ran", note)
        self.assertIn("worker: python3, model w, finished; last 20 lines of its log:", note)
        self.assertIn("worker handed in", note)
        self.assertNotIn("old", note)
        self.assertEqual((t["state"], t["round"]), ("ready", 1))


class IssuerHandoffUnits(LoopCase):
    """One issuer subprocess handed off while its worker runs: exit 4, WIP commit, note, one row."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            os.environ.pop(k, None)
            self.env.pop(k, None)
        os.environ["AC_ROOT"] = self.proj

    def test_a_running_worker_is_handed_off(self):
        import tickets
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        work = ["sh", "-c", "cat >/dev/null; echo wip > wip.txt; echo more >> README.md; "
                            "echo 'unit: busy'; sleep 60"]
        self.config(agents=dict(agents_cfg, worker=[work], worker_simple=[work]), poll_seconds=0.5)
        self.add(1, state="running", target="int/g1", group="g1", needs_verifier=False)

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "base": git(self.proj, "rev-parse", "main"),
                          "state": "open", "alone": False, "members": ["1"], "fix_round": 0, "job": None})
        self.pool.update(change, "test: group")
        git(self.proj, "branch", "int/g1", "main")
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.send_signal(signal.SIGTERM))
        log = os.path.join(self.tmp, "wt", "runs", "1", "r1-worker", "agent-1.log")
        for _ in range(150):
            if os.path.exists(log) and "unit: busy" in open(log).read():
                break
            time.sleep(0.2)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(tickets.main(["handoff", "1", "--reason", "switch"]), 0)
        try:
            rc = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("the issuer did not hand off within 30 s")
        self.assertEqual(rc, 4, proc.stderr.read())
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["run"], t["round"], t["target"], t["group"]),
                         ("ready", None, 0, "int/g1", "g1"))
        self.assertNotIn("handoff", t)
        ev = t["history"][-1]
        self.assertEqual((ev["event"], ev["round"], ev["reason"]), ("handed off", 1, "switch"))
        sha = ev["wip"]["t/1"]
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), sha)
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", sha).split()),
                         ["README.md", "wip.txt"])
        note = t["feedback"][-1]
        self.assertTrue(note.startswith("round 1: handed off: reason: switch"))
        for part in ("worker: sh", "running", "unit: busy", "t/1: WIP commit " + sha[:12]):
            self.assertIn(part, note)
        self.assertEqual([c["outcome"] for c in t.get("cost") or []], ["interrupted"])


class FreshRestartUnits(LoopCase):
    """tickets.py handoff N --fresh and Issuer.fresh_restart run in-process (#211)."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for k in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(k, None)
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)
        os.environ["AC_ROOT"] = self.proj

    def handoff(self, *argv):
        import tickets
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = tickets.main(["handoff"] + list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_plain_handoff_has_no_fresh_key(self):
        self.add(1, state="running", target="int/g1")
        rc, out, _ = self.handoff("1", "--reason", "r")
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("#1: handoff requested"))
        t = self.snap().ticket("1")
        self.assertNotIn("fresh", t["handoff"])
        self.assertEqual(t["history"][-1]["event"], "handoff requested")
        self.assertNotIn("fresh", t["history"][-1])

    def test_fresh_request_and_refusals(self):
        self.add(1, state="running", target="int/g1")
        rc, out, _ = self.handoff("1", "--fresh", "--reason", "r", "--by", "me")
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("#1: fresh restart requested"))
        t = self.snap().ticket("1")
        self.assertEqual(sorted(t["handoff"]), ["at", "by", "fresh", "reason"])
        self.assertIs(t["handoff"]["fresh"], True)
        self.assertEqual((t["history"][-1]["event"], t["history"][-1]["fresh"]), ("handoff requested", True))
        self.assertEqual(self.handoff("1", "--fresh")[0], 2)
        self.add(2, state="ready")
        for ident in ("g3", "9", "2"):
            self.assertEqual(self.handoff(ident, "--fresh")[0], 2, ident)
        self.assertNotIn("handoff", self.snap().ticket("2"))

    def issuer_with_branches(self):
        import ticket_issuer
        from core.config import Config
        from core.gitx import Git
        git(self.proj, "branch", "int/g1", "main")
        self.add(1, state="running", target="int/g1", round=2, cases={"run": ["case_1"]},
                 branch_base={"t/1": "x"}, waiting={"x": 1}, feedback=["round 1: old"],
                 handoff={"at": "x", "reason": "r", "fresh": True, "by": "me"})
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        repo = Git(self.proj)
        root = issuer.cfg.worktree_root
        repo.worktree(issuer.wt, "t/1", start="main", root=root)
        with open(os.path.join(issuer.wt, "wip.txt"), "w") as fh:
            fh.write("wip\n")
        git(self.proj, "branch", "t/1-cases", "main")
        git(self.proj, "update-ref", "refs/devloop/dropped/t1-cases-r2", "main")   # taken: -2 next
        os.makedirs(os.path.join(root, "red-t1"))
        with open(os.path.join(root, "red-t1", "x"), "w") as fh:
            fh.write("x\n")
        return issuer, root

    def test_fresh_restart_in_process(self):
        issuer, root = self.issuer_with_branches()
        head = git(self.proj, "rev-parse", "t/1")
        with redirect_stderr(io.StringIO()):
            self.assertTrue(issuer.fresh_restart({"reason": "r", "by": "me", "fresh": True}, [{"outcome": "interrupted"}]))
        ref = git(self.proj, "rev-parse", "refs/devloop/dropped/t1-r2")
        self.assertEqual(git(self.proj, "log", "-1", "--format=%s", ref),
                         "devloop: fresh restart of #1 in round 2 (work in progress)")
        self.assertEqual(git(self.proj, "rev-parse", ref + "^"), head)
        self.assertEqual(git(self.proj, "rev-parse", "refs/devloop/dropped/t1-cases-r2-2"),
                         git(self.proj, "rev-parse", "main"))
        self.assertEqual(git(self.proj, "branch", "--list", "t/1", "t/1-cases"), "")
        for name in ("t1", "t1-cases", "red-t1", "rebase-t1-cases"):
            self.assertFalse(os.path.lexists(os.path.join(root, name)), name)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["run"], t["round"], t["cases"]), ("ready", None, 0, None))
        for key in ("branch_base", "handoff", "waiting"):
            self.assertNotIn(key, t)
        self.assertEqual(t["cost"], [{"outcome": "interrupted"}])
        self.assertEqual(len(t["feedback"]), 1)
        self.assertTrue(t["feedback"][0].startswith("restarted fresh from int/g1: "))
        kept = {"t/1": "refs/devloop/dropped/t1-r2", "t/1-cases": "refs/devloop/dropped/t1-cases-r2-2"}
        for r in kept.values():
            self.assertIn(r, t["feedback"][0])
        ev = t["history"][-1]
        self.assertEqual((ev["event"], ev["round"], ev["reason"], ev["by"], ev["kept"], ev["feedback"]),
                         ("restarted fresh", 2, "r", "me", kept, ["round 1: old"]))

    def test_a_folder_that_stays_leaves_it_stuck_env(self):
        from core import gitx
        issuer, root = self.issuer_with_branches()
        with mock.patch.object(gitx, "delete_leftover", lambda p: None):
            self.assertFalse(issuer.fresh_restart({"reason": "r", "fresh": True}, [{"outcome": "interrupted"}]))
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "env"))
        self.assertNotIn("handoff", t)
        self.assertEqual(t["cost"], [{"outcome": "interrupted"}])
        pages = [row for row in self.snap().inbox.values() if row["kind"] == "env"]
        self.assertEqual(len(pages), 1)
        text = pages[0]["text"]
        self.assertTrue(text.startswith("#1: fresh restart stopped: "), text)
        self.assertIn(os.path.join(root, "red-t1"), text)
        for r in ("refs/devloop/dropped/t1-r2", "refs/devloop/dropped/t1-cases-r2-2"):
            self.assertIn(r, text)
            self.assertTrue(git(self.proj, "rev-parse", r))
        self.assertTrue(os.path.isfile(os.path.join(root, "red-t1", "x")))


if __name__ == "__main__":
    unittest.main()
