"""`tickets.py handoff N`: the main session hands a running ticket to a fresh issuer with its work kept (#177)"""

import io
import json
import os
import re
import signal
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, BARE_AGENT, GitIsolatedCase, HOME, LOOP, LoopCase, git  # noqa: E402
from core import osx  # noqa: E402


class T177Acceptance(LoopCase):
    """#177 acceptance items 1-8. Expected values come from the ticket's acceptance text."""

    NOTE_HEAD = "round 1: handed off: "

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            os.environ.pop(name, None)
            self.env.pop(name, None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.cool = os.environ["KEEPDAG_COOLDOWN_FILE"]

    # ---------------------------------------------------------------- helpers

    def running_ticket(self, **extra):
        self.add(1, state="running", target="int/g1", group="g1", needs_verifier=False, **extra)

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "base": git(self.proj, "rev-parse", "main"),
                          "state": "open", "alone": False, "members": ["1"], "fix_round": 0, "job": None,
                          "created": osx.now()})
        self.pool.update(change, "test: group")
        git(self.proj, "branch", "int/g1", "main")

    def tickets(self, *args):
        return self.run_py("tickets.py", *args, timeout=60)

    def start_issuer(self, env=None):
        out = open(os.path.join(self.tmp, "issuer.out"), "w")
        err = open(os.path.join(self.tmp, "issuer.err"), "w")
        self.addCleanup(out.close)
        self.addCleanup(err.close)
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=env or self.env,
                                stdout=out, stderr=err, text=True)

        def stop():
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(60)
                except subprocess.TimeoutExpired:
                    pass
        self.addCleanup(stop)
        return proc

    def issuer_err(self):
        with open(os.path.join(self.tmp, "issuer.err")) as fh:
            return fh.read()[-2000:]

    def wait_exit(self, proc, seconds):
        try:
            return proc.wait(seconds)
        except subprocess.TimeoutExpired:
            self.fail("the issuer did not exit within %d s" % seconds)

    def wait_until(self, cond, seconds, proc=None):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            if proc is not None and proc.poll() is not None:
                return bool(cond())
            time.sleep(0.2)
        return False

    def pool_files(self):
        out = {}
        for sub in ("tickets", "inbox"):
            base = os.path.join(self.pool_path, sub)
            for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
                with open(os.path.join(base, name), "rb") as fh:
                    out["%s/%s" % (sub, name)] = fh.read()
        return out

    def pool_commits(self):
        return int(git(self.pool_path, "rev-list", "--count", "HEAD"))

    def events(self, t, name):
        return [h for h in t.get("history") or [] if h.get("event") == name]

    def worker_rows(self, t):
        return [c for c in t.get("cost") or [] if c.get("role") == "worker"]

    def handed_note(self, t):
        fb = t.get("feedback") or []
        self.assertTrue(fb, "no feedback entry after the handoff")
        self.assertTrue(fb[-1].startswith(self.NOTE_HEAD), fb[-1])
        return fb[-1]

    def agents_cfg(self):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            return json.load(fh)["devloop"]["agents"]

    def chain(self, cmd):
        self.config(agents=dict(self.agents_cfg(), worker=cmd, worker_simple=cmd))

    def request(self):
        res = self.tickets("handoff", "1", "--reason", "switch accounts", "--by", "tester")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def assert_released(self, t):
        self.assertEqual((t["state"], t.get("run"), int(t.get("round") or 0)), ("ready", None, 0), t)
        self.assertEqual((t.get("group"), t.get("target")), ("g1", "int/g1"))
        self.assertNotIn("waiting", t)
        self.assertNotIn("handoff", t)

    # ---------------------------------------------------------------- item 1

    def test_item1_request_written_once_with_reason_and_by(self):
        self.running_ticket()
        before = self.pool_commits()
        began = osx.now()
        res = self.tickets("handoff", "1", "--reason", "switch accounts", "--by", "tester")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(res.stdout.startswith("#1: handoff requested"), res.stdout)
        self.assertEqual(self.pool_commits(), before + 1, "not one pool write")
        t = self.snap().ticket("1")
        h = t.get("handoff")
        self.assertIsInstance(h, dict, t)
        self.assertEqual(set(h), {"at", "reason", "by"})
        self.assertEqual((h["reason"], h["by"]), ("switch accounts", "tester"))
        self.assertTrue(began <= h["at"] <= osx.now(), h["at"])
        ev = self.events(t, "handoff requested")
        self.assertEqual(len(ev), 1, t.get("history"))
        self.assertEqual((ev[0].get("reason"), ev[0].get("by")), ("switch accounts", "tester"))
        self.assertEqual(t["state"], "running")

    def test_item1_without_reason_or_by_and_through_actl(self):
        self.running_ticket()
        env = dict(self.env)
        res = subprocess.run([os.path.join(HOME, "bin", "actl"), "tickets", "handoff", "1"], cwd=self.proj,
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(res.stdout.startswith("#1: handoff requested"), res.stdout)
        t = self.snap().ticket("1")
        self.assertEqual(set(t.get("handoff") or {}), {"at", "reason"}, t.get("handoff"))
        self.assertEqual(t["handoff"]["reason"], "")
        ev = self.events(t, "handoff requested")
        self.assertEqual(len(ev), 1)
        self.assertNotIn("by", ev[0])

    def test_item1_refusals_write_nothing(self):
        self.running_ticket()
        for ident, state in ((2, "ready"), (3, "stuck"), (4, "merged"), (5, "landed"), (6, "cancelled")):
            self.add(ident, state=state)

        def refused(ident, why):
            before, commits = self.pool_files(), self.pool_commits()
            res = self.tickets("handoff", ident, "--reason", "r")
            self.assertEqual(res.returncode, 2, "%s: %s" % (why, res.stdout + res.stderr))
            lines = res.stderr.splitlines()
            self.assertEqual(len(lines), 1, "%s: %r" % (why, res.stderr))
            self.assertTrue(lines[0].startswith("tickets: "), "%s: %r" % (why, res.stderr))
            self.assertEqual(self.pool_files(), before, "%s: the pool changed" % why)
            self.assertEqual(self.pool_commits(), commits, "%s: a pool write" % why)

        refused("g3", "a group id")
        refused("g1", "a group id that exists")
        refused("99", "not in the pool")
        for ident, state in ((2, "ready"), (3, "stuck"), (4, "merged"), (5, "landed"), (6, "cancelled")):
            refused(str(ident), state)
        # the same setup lets the running ticket through once, then refuses the second request
        res = self.tickets("handoff", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        refused("1", "already carries a handoff request")
        self.assertEqual(len(self.events(self.snap().ticket("1"), "handoff requested")), 1)

    # ---------------------------------------------------------------- items 2(c), 3, 4, 5

    def test_items3_5_a_running_worker_is_stopped_and_its_work_committed(self):
        old = ["round 0: old %d" % i for i in range(5)]
        self.running_ticket(feedback=old)
        self.plan(worker={"1": ["handoff_work", "ok"]})
        proc = self.start_issuer()
        log = os.path.join(self.tmp, "wt", "runs", "1", "r1-worker", "agent-1.log")

        def working():
            try:
                with open(log) as fh:
                    return "fake: handoff work in progress" in fh.read()
            except OSError:
                return False
        if not self.wait_until(working, 60, proc):
            self.fail("the worker never printed its line; issuer: %s" % self.issuer_err())
        self.request()
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        t = self.snap().ticket("1")
        self.assert_released(t)
        rows = self.worker_rows(t)
        self.assertEqual([c.get("outcome") for c in rows], ["interrupted"], rows)
        ev = self.events(t, "handed off")
        self.assertEqual(len(ev), 1, t.get("history"))
        self.assertEqual((ev[0].get("round"), ev[0].get("reason"), ev[0].get("by")),
                         (1, "switch accounts", "tester"))
        sha = git(self.proj, "rev-parse", "t/1")
        wip = ev[0].get("wip")
        self.assertIsInstance(wip, dict, ev[0])
        self.assertEqual(set(wip), {"t/1"}, wip)
        self.assertTrue(len(wip["t/1"]) >= 12 and sha.startswith(wip["t/1"]), (wip, sha))
        who = git(self.proj, "log", "-1", "--format=%an|%ae|%cn|%ce|%s", "t/1")
        self.assertEqual(who, "devloop|devloop@localhost|devloop|devloop@localhost|"
                              "devloop: handoff of #1 in round 1 (work in progress)")
        files = git(self.proj, "show", "--name-only", "--format=", "t/1").split()
        self.assertIn("handoff-wip.txt", files)
        self.assertIn("README.md", files)
        wt = os.path.join(self.tmp, "wt", "t1")
        if os.path.isdir(wt):
            self.assertEqual(git(wt, "status", "--porcelain"), "")
        fb = t["feedback"]
        self.assertEqual(len(fb), 5, fb)
        self.assertEqual(fb[:4], old[1:])
        note = self.handed_note(t)
        for part in ("switch accounts", "worker", "python3", "running", "fake: handoff work in progress",
                     sha[:12]):
            self.assertIn(part, note)

    # ---------------------------------------------------------------- item 2(a)

    def test_item2a_a_request_before_the_round_stops_it_before_any_agent(self):
        self.running_ticket(handoff={"at": osx.now(), "reason": "early"})
        proc = self.start_issuer()
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        t = self.snap().ticket("1")
        self.assert_released(t)
        self.assertEqual(t.get("cost") or [], [])
        self.assertTrue(self.events(t, "round start"), "the round did not start")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "1", "r1-worker", "agent-1.log")),
                         "an agent ran")
        ev = self.events(t, "handed off")
        self.assertEqual(len(ev), 1)
        self.assertEqual((ev[0].get("round"), ev[0].get("reason"), ev[0].get("wip")), (1, "early", {}))
        self.assertNotIn("by", ev[0])
        note = self.handed_note(t)
        self.assertIn("early", note)
        self.assertIn("no agent ran in round 1", note)
        if os.path.isdir(os.path.join(self.tmp, "wt", "t1")):
            self.assertIn("nothing uncommitted", note)

    # ---------------------------------------------------------------- item 2(d)

    def wait_marked(self, proc):
        if not self.wait_until(lambda: bool(self.snap().ticket("1").get("waiting")), 60, proc):
            self.fail("the ticket never got its waiting mark; issuer: %s" % self.issuer_err())

    def test_item2d_a_plain_quota_sleep_is_cut_by_the_request(self):
        self.config(quota_retry_seconds=600)
        self.running_ticket()
        self.plan(worker={"1": ["quota"]})
        proc = self.start_issuer(dict(self.env, FAKE_QUOTA_TEXT="Error: usage limit reached"))
        self.wait_marked(proc)
        self.request()
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        t = self.snap().ticket("1")
        self.assert_released(t)
        self.assertEqual([c.get("outcome") for c in self.worker_rows(t)], ["quota"], t.get("cost"))
        self.assertNotIn("interrupted", [c.get("outcome") for c in t.get("cost") or []])
        self.assertEqual(len(self.events(t, "handed off")), 1)
        note = self.handed_note(t)
        self.assertIn("waiting", note)
        self.assertIn("quota until", note)

    def test_item2d_a_parked_chain_is_cut_by_the_request(self):
        self.addCleanup(lambda: osx.write_json(self.cool, {"version": 1, "commands": {}}))
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        osx.write_json(self.cool, {"version": 1, "commands": {"python3 w": {
            "state": "quota", "until": time.strftime(fmt, time.gmtime(time.time() + 1200)),
            "since": time.strftime(fmt, time.gmtime()), "text": "usage limit reached",
            "project": "other", "role": "worker"}}})
        self.chain(BARE_AGENT + ["--model", "w"])
        self.running_ticket()
        proc = self.start_issuer()
        self.wait_marked(proc)
        self.request()
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        t = self.snap().ticket("1")
        self.assert_released(t)
        self.assertEqual(self.worker_rows(t), [], t.get("cost"))
        self.assertNotIn("interrupted", [c.get("outcome") for c in t.get("cost") or []])
        self.assertEqual(len(self.events(t, "handed off")), 1)

    # ---------------------------------------------------------------- item 6

    def test_item6_the_next_dispatch_uses_the_new_chain_and_shows_the_note(self):
        self.running_ticket(handoff={"at": osx.now(), "reason": "new chain"})
        proc = self.start_issuer()
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        self.assertEqual(self.state(1), "ready")
        self.chain(BARE_AGENT + ["--model", "next"])
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed", t.get("history"))
        done = [c for c in self.worker_rows(t) if c.get("outcome") == "done"]
        self.assertTrue(done, t.get("cost"))
        self.assertEqual(done[-1].get("model"), "next")
        with open(os.path.join(self.tmp, "wt", "runs", "1", "r1-worker", "prompt.md")) as fh:
            self.assertIn("round 1: handed off", fh.read())

    # ---------------------------------------------------------------- item 7

    def test_item7_merged_stuck_interrupted_and_orphan_release_drop_the_request(self):
        import ticket_controller
        import ticket_issuer
        from core.config import Config
        mark = {"at": osx.now(), "reason": "r"}
        for ident in (1, 2, 3):
            self.add(ident, state="running", target="int/g1", handoff=dict(mark))
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        t = {"id": "1", "state": "running", "handoff": dict(mark), "feedback": [], "history": []}
        issuer._merged(t, [])
        self.assertNotIn("handoff", t, "the merged write keeps the request")
        issuer.stuck("timeout", "x")
        self.assertNotIn("handoff", self.snap().ticket("1"), "the stuck write keeps the request")
        ticket_issuer.Issuer(Config(self.proj), self.pool, "2", "int/g1").release("interrupted by SIGTERM", [])
        t2 = self.snap().ticket("2")
        self.assertEqual(t2["state"], "ready")
        self.assertNotIn("handoff", t2, "the interrupted write keeps the request")
        ctl = ticket_controller.Controller.__new__(ticket_controller.Controller)
        ctl.pool = self.pool
        from core.gitx import Git
        ctl.repo = Git(self.proj)          # a real Controller has it (F2 checks t/N against the target)
        ctl._release_orphan("3")
        t3 = self.snap().ticket("3")
        self.assertEqual(t3["state"], "ready")
        self.assertTrue(self.events(t3, "issuer ended without an outcome; dispatch again"))
        self.assertNotIn("handoff", t3, "the orphan release keeps the request")

    # ---------------------------------------------------------------- item 8

    def read(self, *rel):
        with open(os.path.join(HOME, *rel)) as fh:
            return fh.read()

    def test_item8_help_and_docstrings(self):
        doc = self.read("devloop", "tickets.py").split('"""')[1]
        self.assertIn("tickets.py handoff", doc)
        actl = [ln for ln in self.read("bin", "actl").splitlines() if ln.startswith("  tickets ")]
        self.assertEqual(len(actl), 1)
        words = actl[0].split()[1].split("|")
        self.assertIn("handoff", words)
        self.assertEqual(words[words.index("approve") + 1], "handoff", words)
        self.assertEqual(words[words.index("release") + 1], "login-ok", words)
        issuer_doc = self.read("devloop", "ticket_issuer.py").split('"""')[1]
        exit_part = issuer_doc[issuer_doc.index("Exit:"):]
        self.assertRegex(exit_part, r"4[^0-9]*hand(ed)?[ -]?off|hand(ed)?[ -]?off[^0-9]*4")


class T211Acceptance(LoopCase):
    """#211 acceptance items 1, 3-7 and 9 (items 2 and 8 are the implementer's unit tests).
    Expected values come from the ticket's acceptance text."""

    OLD = ["round 0: old a", "round 0: old b", "round 0: old c"]
    WIP_SUBJECT = "devloop: fresh restart of #1 in round 1 (work in progress)"

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            os.environ.pop(name, None)
            self.env.pop(name, None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.wt = os.path.join(self.tmp, "wt")

    # ---------------------------------------------------------------- helpers (copied from T177Acceptance)

    def _running_ticket(self, **extra):
        extra.setdefault("needs_verifier", False)
        self.add(1, state="running", target="int/g1", group="g1", **extra)

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "base": git(self.proj, "rev-parse", "main"),
                          "state": "open", "alone": False, "members": ["1"], "fix_round": 0, "job": None,
                          "created": osx.now()})
        self.pool.update(change, "test: group")
        git(self.proj, "branch", "int/g1", "main")

    def _tickets(self, *args):
        return self.run_py("tickets.py", *args, timeout=60)

    def _start_issuer(self):
        out = open(os.path.join(self.tmp, "issuer.out"), "w")
        err = open(os.path.join(self.tmp, "issuer.err"), "w")
        self.addCleanup(out.close)
        self.addCleanup(err.close)
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=self.env,
                                stdout=out, stderr=err, text=True)

        def stop():
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(60)
                except subprocess.TimeoutExpired:
                    pass
        self.addCleanup(stop)
        return proc

    def _issuer_err(self):
        with open(os.path.join(self.tmp, "issuer.err")) as fh:
            return fh.read()[-2000:]

    def _wait_exit(self, proc, seconds):
        try:
            return proc.wait(seconds)
        except subprocess.TimeoutExpired:
            self.fail("the issuer did not exit within %d s" % seconds)

    def _wait_until(self, cond, seconds, proc=None):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            if proc is not None and proc.poll() is not None:
                return bool(cond())
            time.sleep(0.2)
        return False

    def _pool_files(self):
        out = {}
        for sub in ("tickets", "inbox"):
            base = os.path.join(self.pool_path, sub)
            for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
                with open(os.path.join(base, name), "rb") as fh:
                    out["%s/%s" % (sub, name)] = fh.read()
        return out

    def _pool_commits(self):
        return int(git(self.pool_path, "rev-list", "--count", "HEAD"))

    def _events(self, t, name):
        return [h for h in t.get("history") or [] if h.get("event") == name]

    def _ref(self, name):
        res = subprocess.run(["git", "rev-parse", "--verify", "--quiet", name], cwd=self.proj,
                             capture_output=True, text=True)
        return res.stdout.strip() if res.returncode == 0 else None

    def _read(self, *rel):
        with open(os.path.join(HOME, *rel)) as fh:
            return fh.read()

    # ---------------------------------------------------------------- item 1

    def _assert_fresh_request(self, res, by):
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(res.stdout.startswith("#1: fresh restart requested"), res.stdout)
        t = self.snap().ticket("1")
        h = t.get("handoff")
        self.assertIsInstance(h, dict, t)
        self.assertEqual(set(h), {"at", "reason", "fresh", "by"} if by else {"at", "reason", "fresh"})
        self.assertIs(h["fresh"], True)
        ev = self._events(t, "handoff requested")
        self.assertEqual(len(ev), 1, t.get("history"))
        self.assertIs(ev[0].get("fresh"), True, ev[0])
        self.assertEqual(t["state"], "running")
        return t, h, ev[0]

    def test_item1_fresh_request_through_tickets_py(self):
        self._running_ticket()
        before = self._pool_commits()
        began = osx.now()
        res = self._tickets("handoff", "1", "--fresh", "--reason", "start over", "--by", "tester")
        t, h, ev = self._assert_fresh_request(res, by=True)
        self.assertEqual(self._pool_commits(), before + 1, "not one pool write")
        self.assertEqual((h["reason"], h["by"]), ("start over", "tester"))
        self.assertTrue(began <= h["at"] <= osx.now(), h["at"])
        self.assertEqual((ev.get("reason"), ev.get("by")), ("start over", "tester"))

    def test_item1_fresh_request_through_actl(self):
        self._running_ticket()
        before = self._pool_commits()
        res = subprocess.run([os.path.join(HOME, "bin", "actl"), "tickets", "handoff", "1", "--fresh"],
                             cwd=self.proj, env=dict(self.env), capture_output=True, text=True, timeout=60)
        t, h, ev = self._assert_fresh_request(res, by=False)
        self.assertEqual(self._pool_commits(), before + 1, "not one pool write")
        self.assertEqual(h["reason"], "")
        self.assertNotIn("by", ev)

    def test_item1_fresh_refusals_write_nothing(self):
        self._running_ticket()
        for ident, state in ((2, "ready"), (3, "stuck"), (4, "merged"), (5, "landed"), (6, "cancelled")):
            self.add(ident, state=state)
        self.add(7, state="running", target="int/g1", group="g1", handoff={"at": osx.now(), "reason": "plain"})

        def refused(ident, why):
            before, commits = self._pool_files(), self._pool_commits()
            res = self._tickets("handoff", ident, "--fresh", "--reason", "r")
            self.assertEqual(res.returncode, 2, "%s: %s" % (why, res.stdout + res.stderr))
            lines = res.stderr.splitlines()
            self.assertEqual(len(lines), 1, "%s: %r" % (why, res.stderr))
            self.assertTrue(lines[0].startswith("tickets: "), "%s: %r" % (why, res.stderr))
            self.assertEqual(self._pool_files(), before, "%s: the pool changed" % why)
            self.assertEqual(self._pool_commits(), commits, "%s: a pool write" % why)

        refused("g3", "a group id")
        refused("g1", "a group id that exists")
        refused("99", "not in the pool")
        for ident, state in ((2, "ready"), (3, "stuck"), (4, "merged"), (5, "landed"), (6, "cancelled")):
            refused(str(ident), state)
        refused("7", "a running ticket with a pending plain request")
        # the same setup lets the running ticket through once with --fresh, then refuses a second one
        res = self._tickets("handoff", "1", "--fresh")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIs((self.snap().ticket("1").get("handoff") or {}).get("fresh"), True)
        refused("1", "already carries a fresh request")
        self.assertEqual(len(self._events(self.snap().ticket("1"), "handoff requested")), 1)

    # ---------------------------------------------------------------- items 3-7, one issuer run

    def test_items3_7_fresh_restart_drops_the_branches_and_the_next_dispatch_starts_from_the_target(self):
        self._running_ticket(needs_verifier=True, cases={"run": ["case_1"]}, feedback=list(self.OLD))
        # t/1-cases made from main with one commit of its own
        git(self.proj, "branch", "t/1-cases", "main")
        side = os.path.join(self.tmp, "side")
        git(self.proj, "worktree", "add", "-q", side, "t/1-cases")
        with open(os.path.join(side, "dropped-case.txt"), "w") as fh:
            fh.write("case only on the dropped cases branch\n")
        git(side, "add", "-A")
        git(side, "commit", "-q", "-m", "cases of the first start")
        git(self.proj, "worktree", "remove", "--force", side)
        # item 4's suffix rule: refs/devloop/dropped/t1-cases-r1 and -r1-2 are taken, so -r1-3 is next
        main = git(self.proj, "rev-parse", "main")
        git(self.proj, "update-ref", "refs/devloop/dropped/t1-cases-r1", main)
        git(self.proj, "update-ref", "refs/devloop/dropped/t1-cases-r1-2", main)

        self.plan(worker={"1": ["handoff_work", "ok"]})
        proc = self._start_issuer()
        log = os.path.join(self.wt, "runs", "1", "r1-worker", "agent-1.log")

        def working():
            try:
                with open(log) as fh:
                    return "fake: handoff work in progress" in fh.read()
            except OSError:
                return False
        if not self._wait_until(working, 60, proc):
            self.fail("the worker never printed its line; issuer: %s" % self._issuer_err())
        t1_head = git(self.proj, "rev-parse", "t/1")
        cases_head = git(self.proj, "rev-parse", "t/1-cases")
        # a t1-cases worktree with uncommitted work, and leftover folders at red-t1 and rebase-t1-cases
        cases_wt = os.path.join(self.wt, "t1-cases")
        if not os.path.isdir(cases_wt):
            git(self.proj, "worktree", "add", "-q", cases_wt, "t/1-cases")
        cases_head = git(self.proj, "rev-parse", "t/1-cases")
        with open(os.path.join(cases_wt, "cases-wip.txt"), "w") as fh:
            fh.write("uncommitted case\n")
        for name in ("red-t1", "rebase-t1-cases"):
            os.makedirs(os.path.join(self.wt, name), exist_ok=True)
            with open(os.path.join(self.wt, name, "left.txt"), "w") as fh:
                fh.write("left\n")
        before = self.snap().ticket("1")
        fb_before = list(before.get("feedback") or [])

        res = self._tickets("handoff", "1", "--fresh", "--reason", "r", "--by", "me")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self._wait_exit(proc, 60), 4, self._issuer_err())

        # items 3 and 4: the refs and the WIP commits
        r1 = "refs/devloop/dropped/t1-r1"
        rc = "refs/devloop/dropped/t1-cases-r1-3"
        self.assertIsNotNone(self._ref(r1), "no %s" % r1)
        self.assertIsNotNone(self._ref(rc), "no %s" % rc)
        self.assertEqual(self._ref("refs/devloop/dropped/t1-cases-r1"), main, "a taken ref was moved")
        self.assertEqual(self._ref("refs/devloop/dropped/t1-cases-r1-2"), main, "a taken ref was moved")
        self.assertIsNone(self._ref("refs/devloop/dropped/t1-r1-2"), "a suffix on a free name")
        for ref, parent, wip in ((r1, t1_head, "handoff-wip.txt"), (rc, cases_head, "cases-wip.txt")):
            who = git(self.proj, "log", "-1", "--format=%an|%cn|%s|%P", ref)
            self.assertEqual(who, "devloop|devloop|%s|%s" % (self.WIP_SUBJECT, parent), ref)
            files = git(self.proj, "show", "--name-only", "--format=", ref).split()
            self.assertIn(wip, files, ref)
        self.assertIn("README.md", git(self.proj, "show", "--name-only", "--format=", r1).split())

        # item 5: branches, worktrees and folders gone
        self.assertEqual(git(self.proj, "branch", "--list", "t/1", "t/1-cases"), "")
        for name in ("t1", "t1-cases", "red-t1", "rebase-t1-cases"):
            self.assertFalse(os.path.lexists(os.path.join(self.wt, name)), "%s is left" % name)
        listed = git(self.proj, "worktree", "list", "--porcelain")
        for name in ("t1", "t1-cases"):
            self.assertNotIn("worktree %s\n" % os.path.join(self.wt, name), listed + "\n")

        # item 6: the ticket and its event
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t.get("run"), int(t.get("round") or 0), t.get("cases")),
                         ("ready", None, 0, None), {k: t.get(k) for k in ("state", "run", "round", "cases")})
        for key in ("branch_base", "handoff", "waiting"):
            self.assertNotIn(key, t)
        workers = [c for c in t.get("cost") or [] if c.get("role") == "worker"]
        self.assertEqual([c.get("outcome") for c in workers], ["interrupted"], t.get("cost"))
        fb = t.get("feedback")
        self.assertIsInstance(fb, list)
        self.assertEqual(len(fb), 1, fb)
        self.assertTrue(fb[0].startswith("restarted fresh from int/g1: "), fb[0])
        self.assertIn(r1, fb[0])
        self.assertIn(rc, fb[0])
        ev = self._events(t, "restarted fresh")
        self.assertEqual(len(ev), 1, t.get("history"))
        self.assertEqual((ev[0].get("round"), ev[0].get("reason"), ev[0].get("by")), (1, "r", "me"))
        self.assertEqual(ev[0].get("kept"), {"t/1": r1, "t/1-cases": rc})
        self.assertEqual(ev[0].get("feedback"), fb_before)
        self.assertEqual(fb_before, self.OLD)
        verifier_rows = len([c for c in t.get("cost") or [] if c.get("role") == "verifier"])

        # item 7: a commit on the target after the first start; the next dispatch starts from it
        side2 = os.path.join(self.tmp, "side2")
        git(self.proj, "worktree", "add", "-q", side2, "int/g1")
        with open(os.path.join(side2, "other.txt"), "w") as fh:
            fh.write("added to the target after the first start\n")
        git(side2, "add", "-A")
        git(side2, "commit", "-q", "-m", "other")
        git(self.proj, "worktree", "remove", "--force", side2)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed", t.get("history"))
        self.assertTrue(self.main_has("other.txt"), "the target's later commit is not in what landed")
        for name in ("handoff-wip.txt", "cases-wip.txt", "dropped-case.txt"):
            self.assertFalse(self.main_has(name), "%s from a dropped branch landed" % name)
        self.assertNotIn("handoff line", git(self.proj, "show", "main:README.md"))
        self.assertEqual(len([c for c in t.get("cost") or [] if c.get("role") == "verifier"]),
                         verifier_rows + 1, t.get("cost"))

    # ---------------------------------------------------------------- item 9

    def test_item9_docstrings(self):
        doc = self._read("devloop", "tickets.py").split('"""')[1]
        self.assertRegex(doc, r"python3 devloop/tickets.py handoff \S+ --fresh")
        issuer_doc = self._read("devloop", "ticket_issuer.py").split('"""')[1]
        ip = [p.strip() for p in re.split(r"\n\s*\n", issuer_doc)]
        ho = [k for k, p in enumerate(ip) if p.startswith("A handoff request")]
        self.assertEqual(len(ho), 1)
        self.assertIn("--fresh", "\n".join(ip[ho[0] + 1:]))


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
        os.environ["KEEPDAG_ROOT"] = self.proj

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
