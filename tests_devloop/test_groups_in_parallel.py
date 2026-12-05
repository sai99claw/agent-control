"""Issue #66: devloop.groups_in_parallel. True (the default) is the behaviour before it: tickets of
every open group start at once and share devloop.max_parallel. False: a group's tickets start only
once every group before it in the chain (core/chain.sequence) is landed or cancelled, so its
integration branch is made from a main that already holds them. Read again at every scheduling
pass; tickets already running in a later group when it is turned off keep running."""

import contextlib
import io
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import chain, config, osx, phase  # noqa: E402
from core.config import Config  # noqa: E402
from core.pool import Snapshot  # noqa: E402

FLAG = "devloop.groups_in_parallel is false"


def hand_snap(groups, tickets=None, after=None):
    """A snapshot built by hand: groups {gid: (state, created)}; tickets {id: (state, gid)}."""
    gs = {gid: {"id": gid, "state": state, "created": created, "members": []}
          for gid, (state, created) in groups.items()}
    ts = {}
    for ident, (state, gid) in (tickets or {}).items():
        ts[ident] = {"id": ident, "state": state, "group": gid}
        gs[gid]["members"].append(ident)
    dag = {"tickets": {}}
    if after:
        dag["group_after"] = after
    return Snapshot({"dag": dag, "tickets": ts, "groups": gs, "inbox": {}, "lessons": {}, "memory_state": {}})


class StartWait(unittest.TestCase):
    """core.chain.start_wait(snap, gid): the nearest earlier group in the chain that is not landed
    or cancelled, or None when gid's tickets may start with groups not in parallel."""

    def test_head_group_and_group_with_no_predecessor(self):
        snap = hand_snap({"g1": ("open", "1"), "g2": ("open", "2")})
        self.assertIsNone(chain.start_wait(snap, "g1"))
        self.assertEqual(chain.start_wait(snap, "g2"), "g1")
        self.assertIsNone(chain.start_wait(hand_snap({"g2": ("open", "2")}), "g2"))

    def test_landed_or_cancelled_earlier_groups_do_not_count(self):
        for done in ("landed", "cancelled"):
            snap = hand_snap({"g1": (done, "1"), "g2": ("open", "2")})
            self.assertIsNone(chain.start_wait(snap, "g2"), done)

    def test_the_nearest_unfinished_group_is_named(self):
        snap = hand_snap({"g1": ("pr", "1"), "g2": ("fixing", "2"), "g3": ("open", "3")})
        self.assertEqual(chain.start_wait(snap, "g3"), "g2")

    def test_a_stuck_group_with_no_merged_ticket_still_counts(self):
        """chain.holds lets a stuck group with nothing merged hold no regression, but its tickets may
        still merge after a decision: with groups not in parallel the later group waits for it."""
        snap = hand_snap({"g1": ("stuck", "1"), "g2": ("open", "2")}, {"1": ("stuck", "g1")})
        self.assertIsNone(chain.waits_for(snap, "g2"))
        self.assertEqual(chain.start_wait(snap, "g2"), "g1")

    def test_group_after_orders_it(self):
        snap = hand_snap({"g1": ("open", "1"), "g2": ("open", "2")}, after={"g1": ["g2"]})
        self.assertEqual(chain.start_wait(snap, "g1"), "g2")
        self.assertIsNone(chain.start_wait(snap, "g2"))

    def test_a_group_outside_the_chain_waits_for_nothing(self):
        snap = hand_snap({"g1": ("open", "1"), "g2": ("landed", "2")})
        self.assertIsNone(chain.start_wait(snap, "g2"))
        self.assertIsNone(chain.start_wait(snap, "g9"))


class ConfigKey(LoopCase):

    def test_default_true_and_validation(self):
        self.assertIn(("groups_in_parallel", "bool", True), config.KEYS)
        self.assertIs(Config(self.proj).groups_in_parallel, True)
        self.config(groups_in_parallel=False)
        self.assertIs(Config(self.proj).groups_in_parallel, False)
        for bad in ("false", 0, None):
            self.config(groups_in_parallel=bad)
            with self.assertRaises(osx.OSFailure) as cm:
                Config(self.proj)
            self.assertIn("devloop.groups_in_parallel", str(cm.exception))

    def test_read_now_follows_the_file(self):
        cfg = Config(self.proj)
        self.assertIs(config.groups_in_parallel_now(cfg), True)
        self.config(groups_in_parallel=False)
        self.assertIs(config.groups_in_parallel_now(cfg), False, "read from the file, not the start value")
        self.config(groups_in_parallel="no")
        self.assertIs(config.groups_in_parallel_now(cfg), True, "a bad value keeps the value cfg was built with")
        stub = types.SimpleNamespace(values={"groups_in_parallel": False})
        self.assertIs(config.groups_in_parallel_now(stub), False, "no root: the stub's own value")

    def test_no_phase_changes_it(self):
        """The key is not a phase switch (core/phase.py): every phase keeps the value of the file."""
        self.assertNotIn("groups_in_parallel", phase.Rules._fields)
        for name in phase.PHASES:
            self.config(phase=name)
            self.assertIs(config.groups_in_parallel_now(Config(self.proj)), True, name)


class Dispatch(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    def group(self, gid, members, state="open", created="2026-11-21T00:00:00Z", **fields):
        g = {"id": gid, "branch": "int/" + gid, "state": state, "members": list(members),
             "fix_round": 0, "job": None, "created": created, "history": []}
        g.update(fields)
        self.pool.update(lambda tx: tx.put_group(g), "test: group %s" % gid)

    def ctl(self):
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = True
        c.issued = []
        c._start_job = lambda gid, kind, argv, out, **kw: None
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def two_groups(self, g1_state="open", t1_state="ready"):
        """g1 (#1, #3) before g2 (#2, #4); no ticket depends on another."""
        self.add(1, group="g1", state=t1_state)
        self.add(3, group="g1", state="ready" if t1_state == "ready" else t1_state)
        self.add(2, group="g2")
        self.add(4, group="g2")
        self.group("g1", ["1", "3"], state=g1_state, created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "4"], created="2026-11-21T00:00:00Z")

    def branch(self, name):
        try:
            return git(self.proj, "rev-parse", "--verify", "-q", "refs/heads/" + name)
        except Exception:
            return None

    # ------------------------------------------------------------ cases

    def test_default_starts_tickets_of_every_open_group(self):
        self.config(max_parallel=4)
        self.two_groups()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("1", "g1"), ("2", "g2"), ("3", "g1"), ("4", "g2")])

    def test_off_gives_every_place_to_the_head_group(self):
        self.config(max_parallel=4, groups_in_parallel=False)
        self.two_groups()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("1", "g1"), ("3", "g1")])
        self.assertIsNone(self.branch("int/g2"), "no branch is made for a group that waits")

    def test_off_g2_waits_while_g1_is_in_regression(self):
        self.config(groups_in_parallel=False)
        self.two_groups(g1_state="pr", t1_state="merged")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [])
        self.assertFalse(c.open_has_work(self.snap(), self.snap().groups["g2"]),
                         "a group that only waits for its turn is no work for a run without --forever")
        c.advance_groups(self.snap())
        g2 = self.snap().groups["g2"]
        self.assertEqual((g2["state"], g2["members"]), ("open", ["2", "4"]), "g2 stays open with its members")

    def test_off_g2_starts_once_g1_landed_from_a_main_with_g1(self):
        self.config(groups_in_parallel=False)
        self.two_groups(g1_state="landed", t1_state="landed")
        main = git(self.proj, "rev-parse", "main")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])
        self.assertEqual(self.branch("int/g2"), main)
        self.assertEqual(self.snap().groups["g2"].get("base"), main)

    def test_off_g2_starts_once_g1_is_cancelled(self):
        self.config(groups_in_parallel=False)
        self.two_groups(g1_state="cancelled", t1_state="cancelled")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])

    def test_off_a_group_with_no_predecessor_starts(self):
        self.config(groups_in_parallel=False)
        self.add(2, group="g2")
        self.group("g2", ["2"])
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("2", "g2")])

    def test_switch_is_read_at_every_pass(self):
        self.config(max_parallel=4)
        self.two_groups(g1_state="pr", t1_state="merged")
        c = self.ctl()                                    # started with the default (true)
        self.config(max_parallel=4, groups_in_parallel=False)
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [], "turned off after the start: the next pass follows it")
        self.config(max_parallel=4, groups_in_parallel=True)
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])

    def test_running_tickets_of_a_later_group_keep_running(self):
        self.config(max_parallel=4)
        self.add(1, group="g1")
        self.add(2, group="g2", state="running", target="int/g2", claimed_at=osx.now())
        self.add(4, group="g2")
        self.group("g1", ["1"], created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "4"], created="2026-11-21T00:00:00Z")
        git(self.proj, "branch", "int/g2", "main")
        c = self.ctl()
        self.config(max_parallel=4, groups_in_parallel=False)
        c.dispatch(self.snap())
        c.advance_groups(self.snap())
        s = self.snap()
        self.assertEqual(c.issued, [("1", "g1")], "#4 waits; #2 is not touched")
        self.assertEqual(s.tickets["2"]["state"], "running")
        self.assertEqual(s.groups["g2"]["state"], "open")
        self.assertTrue(c.open_has_work(s, s.groups["g2"]), "a running member is still work")

    def test_idle_lines_name_the_group_it_waits_for(self):
        import ticket_controller
        self.two_groups(g1_state="pr", t1_state="merged")
        lines = ticket_controller.idle_lines(self.snap(), parallel=False)
        for ident in ("2", "4"):
            self.assertIn("#%s ready, waits for g1 to land before g2 starts its tickets (%s)" % (ident, FLAG), lines)
        lines = ticket_controller.idle_lines(self.snap(), parallel=True)
        self.assertFalse([line for line in lines if FLAG in line], lines)
        self.assertIn("#2 ready, waits for: nothing found", lines)

    def test_idle_line_keeps_the_other_waits(self):
        import ticket_controller
        self.add(1, group="g1", state="stuck", stuck={"reason": "env", "text": "x"})
        self.add(2, deps=[5], group="g2")
        self.add(5, group="g2", state="running")
        self.group("g1", ["1"], state="stuck", created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "5"], created="2026-11-21T00:00:00Z")
        lines = ticket_controller.idle_lines(self.snap(), parallel=False)
        self.assertIn("#2 ready, waits for g1 to land before g2 starts its tickets (%s); also waits for: #5 running"
                      % FLAG, lines)

    def test_report_idle_reads_the_file(self):
        self.two_groups(g1_state="stuck", t1_state="stuck")
        c = self.ctl()
        c.forever = False
        self.config(groups_in_parallel=False)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(c.tick(), "only waiting work: the run without --forever ends")
            c.report_idle()
        self.assertEqual(c.issued, [])
        idle = [p for p in self.snap().inbox.values() if p.get("kind") == "idle"]
        self.assertEqual(len(idle), 1, idle)
        self.assertIn("#2 ready, waits for g1 to land before g2 starts its tickets (%s)" % FLAG,
                      idle[0]["text"].splitlines())


class Shown(LoopCase):
    """actl doctor and the board show the setting."""

    def test_doctor_row(self):
        import doctor
        rows = doctor.groups_rows(self.proj)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "info")
        self.assertTrue(rows[0][1].startswith("devloop.groups_in_parallel: true"), rows)
        self.config(groups_in_parallel=False)
        self.assertTrue(doctor.groups_rows(self.proj)[0][1].startswith("devloop.groups_in_parallel: false"))

    def test_board(self):
        import board_data
        import board_render
        cfg = Config(self.proj)
        self.assertIs(board_data.status_summary(cfg, self.snap(), 0)["groups_in_parallel"], True)
        self.assertIn('id="groups-parallel"', board_render.render(cfg, self.snap()))
        self.assertIn('data-parallel="true"', board_render.render_groups_mode(cfg))
        self.config(groups_in_parallel=False)
        self.assertIs(board_data.status_summary(cfg, self.snap(), 0)["groups_in_parallel"], False)
        self.assertIn('data-parallel="false"', board_render.render_groups_mode(cfg))


if __name__ == "__main__":
    unittest.main()
