"""#49: one memory_keeper per project; a consolidator chain parked only by no_credit / needs_login
records ends the keeper instead of waiting; one env page per command per record, not per attempt."""

import json
import os
import subprocess
import sys
import time
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402
from core import cooldown, osx, ticketlock  # noqa: E402
from core.config import Config  # noqa: E402

CREDIT = "Credit balance is too low"
M = ["--model", "m"]


def dead_stamp():
    """A stamp of a process that has exited (same host and boot)."""
    p = subprocess.Popen(["true"])
    p.wait()
    return {"pid": p.pid, "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()}


class KeeperCase(LoopCase):
    fill_models = False

    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP"):
            self.env.pop(k, None)

    def exe(self, name, lines):
        path = os.path.join(self.tmp, "bin", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        count = path + ".count"
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\ncat >/dev/null\nn=$(cat %s 2>/dev/null || echo 0); echo $((n+1)) > %s\n%s\n"
                     % (count, count, "\n".join(lines)))
        os.chmod(path, 0o755)
        return path

    def runs(self, path):
        try:
            with open(path + ".count") as fh:
                return int(fh.read())
        except FileNotFoundError:
            return 0

    def consolidator(self, *argvs):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            chains = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(chains, consolidator=[list(a) + M for a in argvs]))

    def lessons(self, n=5):
        def change(tx):
            for i in range(n):
                tx.write("memory/inbox/k49-%d.json" % i, {"layer": "role", "name": "creator",
                                                          "text": "lesson %d" % i, "source": "test",
                                                          "at": osx.now()})
        self.pool.update(change, "test: lessons")

    def keeper(self):
        return self.run_py("memory_keeper.py", "--layer", "role", "--name", "creator", timeout=60)

    def pages(self, ref):
        return [r for r in self.snap().inbox.values() if r.get("kind") == "env" and r.get("ref") == ref]

    def ctl(self):
        import ticket_controller
        return ticket_controller.Controller(Config(self.proj), self.pool)

    def set_job(self, job):
        def change(tx):
            state = dict(tx.data.memory_state or {})
            state["job"] = job
            tx.write("memory/state.json", state)
        self.pool.update(change, "test: keeper job")

    def consolidate(self, c):
        spawned = []
        with mock.patch("ticket_controller.memory.due", return_value=[("role", "creator")]), \
                mock.patch("ticket_controller.osx.spawn",
                           side_effect=lambda argv, **kw: spawned.append(argv) or types.SimpleNamespace(
                               pid=4242, poll=lambda: None)):
            busy = c.consolidate(self.snap())
        return busy, spawned


class OneKeeper(KeeperCase):
    def test_a_second_keeper_refuses_while_the_first_holds_the_lock(self):
        self.lessons()
        fd = ticketlock.take_keeper(Config(self.proj))
        self.assertIsNotNone(fd)
        self.addCleanup(os.close, fd)
        res = self.keeper()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("another memory_keeper holds", res.stderr)
        self.assertEqual(len(self.snap().lessons), 5)
        self.assertNotIn("runs", self.snap().memory_state)
        # nor does the controller start one beside it
        busy, spawned = self.consolidate(self.ctl())
        self.assertTrue(busy)
        self.assertEqual(spawned, [])

    def test_a_stale_record_whose_keeper_holds_the_lock_is_adopted(self):
        # the record's stamp reads dead (e.g. a hostname or boot id that changed), the lock is held
        self.set_job({"path": "memory/role/creator.md", "stamp": dead_stamp()})
        fd = ticketlock.take_keeper(Config(self.proj))
        busy, spawned = self.consolidate(self.ctl())
        self.assertTrue(busy)
        self.assertEqual(spawned, [])
        self.assertIsNotNone(self.snap().memory_state.get("job"))
        # the keeper ends (its lock is free): the record is cleared and exactly one keeper starts
        os.close(fd)
        busy, spawned = self.consolidate(self.ctl())
        self.assertTrue(busy)
        self.assertEqual(len(spawned), 1)
        self.assertEqual(self.snap().memory_state["job"]["stamp"]["pid"], 4242)

    def test_a_live_recorded_keeper_is_adopted_without_a_second(self):
        live = {"pid": os.getpid(), "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()}
        self.set_job({"path": "memory/role/creator.md", "stamp": live})
        busy, spawned = self.consolidate(self.ctl())
        self.assertTrue(busy)
        self.assertEqual(spawned, [])

    def test_a_dead_controllers_record_is_cleared_then_one_keeper_starts(self):
        self.set_job({"path": "memory/role/creator.md", "stamp": dead_stamp()})
        c = self.ctl()
        busy, spawned = self.consolidate(c)
        self.assertEqual(len(spawned), 1)
        # this controller's child still runs: the next tick starts none
        busy, spawned = self.consolidate(c)
        self.assertTrue(busy)
        self.assertEqual(spawned, [])

    def test_a_keeper_the_record_no_longer_names_exits_at_its_wait_step(self):
        import memory_keeper
        pool = self.pool
        check = memory_keeper.recorded_check(pool, began=time.time())
        check()                                      # no record yet: within the grace
        self.set_job({"path": "x", "stamp": {"pid": os.getpid()}})
        check()                                      # this process is the recorded keeper
        self.set_job({"path": "x", "stamp": {"pid": os.getpid() + 100000}})
        with self.assertRaises(memory_keeper.NotRecorded):
            check()
        self.set_job(None)
        with self.assertRaises(memory_keeper.NotRecorded):
            memory_keeper.recorded_check(pool, began=time.time() - 10 * memory_keeper.GRACE_SECONDS)()

    def test_a_waiting_keeper_that_is_no_longer_recorded_exits_5_and_writes_nothing(self):
        import memory_keeper
        self.lessons()
        api = self.exe("api", ["exit 1"])
        cooldown.record_quota([api] + M, time.time() + 3600, "usage limit", "p", "consolidator")
        self.consolidator([api])
        self.config(poll_seconds=0.05)
        self.set_job({"path": "memory/role/creator.md", "stamp": {"pid": os.getpid() + 100000}})
        os.environ["KEEPDAG_ROOT"] = self.proj
        cfg = Config(self.proj)
        rc = memory_keeper.keep(cfg, self.pool, "role", "creator",
                                check=memory_keeper.recorded_check(self.pool, began=0))
        self.assertEqual(rc, 5)
        self.assertEqual(self.runs(api), 0)
        self.assertNotIn("runs", self.snap().memory_state)
        self.assertEqual(len(self.snap().lessons), 5)


class ParkedChain(KeeperCase):
    def test_a_chain_parked_only_by_no_credit_ends_the_keeper_without_running(self):
        self.lessons()
        api = self.exe("api", ["echo '%s' >&2" % CREDIT, "exit 1"])
        self.consolidator([api])
        cooldown.record_credit([api] + M, CREDIT, "p", "consolidator", until=time.time() + 3600)
        res = self.keeper()
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertIn("has no credit", res.stderr)
        self.assertEqual(self.runs(api), 0)
        state = self.snap().memory_state
        run = state["runs"][-1]
        self.assertFalse(run["ok"])
        self.assertEqual(run["parked"][0]["state"], "no_credit")
        self.assertIn("memory/role/creator.md", state["last"])     # the 24-hour wait starts
        self.assertNotIn("waiting", state)
        self.assertEqual(len(self.snap().lessons), 5)
        self.assertEqual(self.pages("credit-api"), [])

    def test_a_failing_no_credit_run_pages_once_and_attempts_add_no_pages(self):
        self.lessons()
        api = self.exe("api", ["echo '%s' >&2" % CREDIT, "exit 1"])
        self.consolidator([api])
        res = self.keeper()
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertEqual(self.runs(api), 1)
        self.assertEqual(len(self.pages("credit-api")), 1)
        # the record disappears (an older devloop rewrote the file) and the keeper runs again
        osx.write_json(os.environ["KEEPDAG_COOLDOWN_FILE"], {"version": 1, "commands": {}})
        res = self.keeper()
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertEqual(self.runs(api), 2)
        self.assertEqual(len(self.pages("credit-api")), 1, "an unread page of that command exists")
        # and once more with the record in place: nothing runs, no page
        res = self.keeper()
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertEqual(self.runs(api), 2)
        self.assertEqual(len(self.pages("credit-api")), 1)

    def test_a_needs_login_park_ends_the_keeper_too(self):
        self.lessons()
        api = self.exe("api", ["exit 1"])
        self.consolidator([api])
        cooldown.record_login([api] + M, "Not logged in", "p", "consolidator")
        res = self.keeper()
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertEqual(self.runs(api), 0)
        self.assertEqual(self.snap().memory_state["runs"][-1]["parked"][0]["state"], "needs_login")


class ReportOnce(KeeperCase):
    def test_once_writes_no_second_unread_page_of_a_ref(self):
        a = self.pool.report("env", "credit-x", "one", once=True)
        b = self.pool.report("env", "credit-x", "two", once=True)
        self.assertEqual(a, b)
        self.assertEqual(len(self.pages("credit-x")), 1)

        def ack(tx):
            row = dict(tx.data.inbox[a], acked=True)
            tx.write("inbox/%s.json" % a, row)
        self.pool.update(ack, "test: ack")
        self.pool.report("env", "credit-x", "three", once=True)
        self.assertEqual(len(self.pages("credit-x")), 2)
