"""#179 units: the held-line parts, devloop.handoff_wait_minutes, agents.LongWait and the issuer's
automatic handoff."""

import calendar
import json
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HERE, LOOP, LoopCase, git  # noqa: E402,F401
from core import agents, cooldown, osx  # noqa: E402
from core.config import Config  # noqa: E402

FMT = "%Y-%m-%dT%H:%M:%SZ"


def stamp(at):
    return time.strftime(FMT, time.gmtime(at))


class HeldParts(LoopCase):
    def test_record_key_and_part(self):
        argv = ["/x/claude", "--model", "opus"]
        self.assertEqual(cooldown.record_key(argv, {"state": "needs_login"}), "claude")
        self.assertEqual(cooldown.record_key(argv, {"state": "quota"}), "claude opus")
        self.assertEqual(cooldown.record_key(argv, {"state": "no_credit"}), "/x/claude --model opus")
        self.assertEqual(cooldown.held_part(argv, {"state": "quota", "until": "2026-01-01T00:00:00Z"}),
                         "claude opus until 2026-01-01T00:00:00Z")
        self.assertEqual(cooldown.held_part(argv, {"state": "needs_login"}),
                         "claude needs a login (actl tickets login-ok claude)")
        self.assertEqual(cooldown.held_part(argv, {"state": "no_credit", "until": "2026-01-01T00:00:00Z"}),
                         "/x/claude --model opus has no credit, re-checked after 2026-01-01T00:00:00Z "
                         "(actl tickets login-ok '/x/claude --model opus')")


class HandoffWaitConfig(LoopCase):
    def test_default_null_and_bad_values(self):
        self.assertEqual(Config(self.proj).handoff_wait_minutes, 30)
        self.config(handoff_wait_minutes=None)
        self.assertIsNone(Config(self.proj).handoff_wait_minutes)
        self.config(handoff_wait_minutes=0.5)
        self.assertEqual(Config(self.proj).handoff_wait_minutes, 0.5)
        for bad in (0, -1, "30", True):
            self.config(handoff_wait_minutes=bad)
            with self.assertRaises(osx.OSFailure) as ctx:
                Config(self.proj)
            self.assertIn("devloop.handoff_wait_minutes", str(ctx.exception))


class LongWaitUnits(LoopCase):
    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(k, None)
            os.environ.pop(k, None)
        os.environ["AC_ROOT"] = self.proj
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        self.agy = os.path.join(bindir, "agy.sh")
        with open(self.agy, "w") as fh:
            fh.write("#!/bin/sh\ncat >/dev/null\necho '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\"\n")
        os.chmod(self.agy, 0o755)
        self.cool = os.environ["AC_COOLDOWN_FILE"]
        self.addCleanup(lambda: osx.write_json(self.cool, {"version": 1, "commands": {}}))

    def write(self, commands):
        osx.write_json(self.cool, {"version": 1, "commands": commands})

    def start(self, handoff_after, calls, commands=None):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=[[self.agy, "--model", "m"]]), poll_seconds=1)
        if commands is not None:
            self.write(commands)
        return agents.start(Config(self.proj), "worker", "p", self.proj, os.path.join(self.tmp, "run"), 60,
                            on_quota=lambda phase, **kw: calls.append(phase), handoff_after=handoff_after)

    def test_login_park_raises_and_stop_returns_none(self):
        self.write({"agy.sh": {"state": "needs_login", "since": stamp(time.time()), "text": "x"}})
        calls = []
        p = self.start(60, calls)
        with self.assertRaises(agents.LongWait) as ctx:
            p.finish()
        e = ctx.exception
        self.assertEqual((e.row, e.until, e.role), (None, None, "worker"))
        self.assertEqual(e.parked, [{"command": "agy.sh", "state": "needs_login", "until": None}])
        self.assertEqual(calls, [])
        self.assertIsNone(p.stop())

    def test_far_quota_raises_with_its_until(self):
        until = stamp(time.time() + 600)
        self.write({"agy.sh m": {"state": "quota", "until": until, "since": stamp(time.time()), "text": "q"}})
        p = self.start(60, [])
        with self.assertRaises(agents.LongWait) as ctx:
            p.finish()
        self.assertEqual(ctx.exception.until, calendar.timegm(time.strptime(until, FMT)))
        self.assertEqual(ctx.exception.parked[0]["until"], until)

    def test_near_quota_and_no_threshold_wait(self):
        for after in (60, None):
            calls = []
            p = self.start(after, calls, {"agy.sh m": {"state": "quota", "until": stamp(time.time() + 8),
                                                     "since": stamp(time.time()), "text": "q"}})
            hand = p.finish()
            self.assertEqual(calls[:1], ["wait"])
            self.assertEqual(hand.kind, "done")


class IssuerAutoHandoff(LoopCase):
    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(k, None)
            os.environ.pop(k, None)
        os.environ["AC_ROOT"] = self.proj
        self.cool = os.environ["AC_COOLDOWN_FILE"]
        self.addCleanup(lambda: osx.write_json(self.cool, {"version": 1, "commands": {}}))
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        agy = os.path.join(bindir, "agy.sh")
        with open(agy, "w") as fh:
            fh.write("#!/bin/sh\nexec python3 %s\n" % os.path.join(HERE, "fake_agent.py"))
        os.chmod(agy, 0o755)
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=[[agy, "--model", "m"]], worker_simple=[[agy, "--model", "m"]]), poll_seconds=1)
        self.add(1, state="running", target="int/g1", group="g1", needs_verifier=False)

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "base": git(self.proj, "rev-parse", "main"),
                          "state": "open", "alone": False, "members": ["1"], "fix_round": 0, "job": None})
        self.pool.update(change, "test: group")
        git(self.proj, "branch", "int/g1", "main")

    def issuer(self):
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.send_signal(signal.SIGTERM))
        try:
            out, err = proc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            self.fail("the issuer did not hand off within 60 s")
        return proc.returncode, err

    def test_login_park_hands_off_with_mark_and_page(self):
        osx.write_json(self.cool, {"version": 1, "commands": {
            "agy.sh": {"state": "needs_login", "since": stamp(time.time()), "text": "x"}}})
        rc, err = self.issuer()
        self.assertEqual(rc, 4, err[-2000:])
        t = self.snap().ticket("1")
        reason = ("every worker_simple command is parked: agy.sh needs a login "
                  "(actl tickets login-ok agy.sh)")
        self.assertEqual(t["state"], "ready")
        self.assertNotIn("waiting", t)
        self.assertEqual({k: t["parked"][k] for k in ("role", "until", "text")},
                         {"role": "worker_simple", "until": None, "text": reason})
        ev = [h for h in t["history"] if h["event"] == "handed off"][-1]
        self.assertEqual((ev.get("auto"), ev.get("reason"), "by" in ev), (True, reason, False))
        pages = [v for v in self.snap().inbox.values() if v.get("ref") == "1" and v.get("kind") == "env"]
        self.assertEqual([p["text"] for p in pages],
                         ["#1 was handed off: %s\nit starts again by itself when one of them is free" % reason])

    def test_far_quota_hands_off_without_a_page(self):
        until = stamp(time.time() + 7200)
        osx.write_json(self.cool, {"version": 1, "commands": {
            "agy.sh m": {"state": "quota", "until": until, "since": stamp(time.time()), "text": "q"}}})
        rc, err = self.issuer()
        self.assertEqual(rc, 4, err[-2000:])
        t = self.snap().ticket("1")
        self.assertEqual(t["parked"]["until"], until)
        self.assertEqual(t["parked"]["text"], "every worker_simple command is parked: agy.sh m until %s" % until)
        self.assertFalse([v for v in self.snap().inbox.values() if v.get("ref") == "1" and v.get("kind") == "env"])

