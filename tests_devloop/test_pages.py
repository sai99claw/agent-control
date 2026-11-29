"""pages and the inbox: page names, questions and options, answers, wait"""

import calendar
import glob
import html
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, HERE, HOME, LOOP, ROLES, TESTS, GitIsolatedCase, LoopCase, git, own_origin  # noqa: E402,F401
from core import dag as dagmod  # noqa: E402
from core import osx, pages  # noqa: E402
from core import pool as pool_mod  # noqa: E402
from core.pool import Pool, shown_state, TICKET_STATES  # noqa: E402


class ReportNameUnit(unittest.TestCase):
    def test_two_pages_of_one_kind_and_ref_in_one_second_both_stay(self):
        path = tempfile.mkdtemp(prefix="pool-report-")
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        pool = Pool(os.path.join(path, "pool"), remote=None).init()
        with mock.patch("core.osx.now", return_value="2026-01-01T00:00:00Z"):
            first = pool.report("decision", "g1", "one")
            second = pool.report("decision", "g1", "two")
        self.assertNotEqual(first, second)
        inbox = pool.snapshot().inbox
        self.assertEqual(sorted(r["text"] for r in inbox.values()), ["one", "two"])
        self.assertEqual(inbox[second]["text"], "two")


class PageLinesAndWait(LoopCase):
    def _tickets(self):
        sys.path.insert(0, LOOP)
        import tickets
        return tickets

    def test_page_lines_is_the_header_and_at_most_eight_text_lines(self):
        t = self._tickets()
        row = {"kind": "decision", "ref": "4", "text": "\n".join("l%d" % i for i in range(12))}
        lines = t.page_lines("p1", row)
        self.assertEqual(lines[0], "* decision 4          p1")
        self.assertEqual(lines[1:], ["    l%d" % i for i in range(8)])
        row["acked"] = True
        self.assertTrue(t.page_lines("p1", row)[0].startswith(". "))

    def test_inbox_prints_what_page_lines_returns(self):
        t = self._tickets()
        row = {"kind": "env", "ref": "g1", "text": "a\nb"}
        self.pool.update(lambda tx: tx.write("inbox/pw1.json", row), "test")
        res = self.run_py("tickets.py", "inbox")
        self.assertEqual(res.stdout, "\n".join(t.page_lines("pw1", row)) + "\n")

    def test_wait_rejects_a_bad_kind_and_times_out_quietly(self):
        res = self.run_py("tickets.py", "wait", "--kind", "nosuch")
        self.assertEqual((res.returncode, res.stdout), (2, ""))
        self.assertTrue(res.stderr.startswith("tickets:"))
        res = self.run_py("tickets.py", "wait", "--timeout", "0")
        self.assertEqual((res.returncode, res.stdout), (2, ""))
        res = self.run_py("tickets.py", "wait", "--timeout", "0.5")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stderr, "")
        self.assertTrue(res.stdout.startswith("wait: no new page"))


class T50Acceptance(LoopCase):
    """#50: a user's answer names who gave it (--by) and closes the page it answered (--page)."""

    NAME = "a@x.com"

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)

    def page(self, name, ref, kind="decision"):
        def change(tx):
            tx.write("inbox/%s.json" % name, {"kind": kind, "ref": str(ref), "text": "stuck",
                                              "at": osx.now(), "acked": False})
        self.pool.update(change, "test: page %s" % name)

    def stuck(self, ident, page=None):
        self.add(ident)

        def change(tx):
            t = tx.ticket(str(ident))
            t.update(state="stuck", round=3, stuck={"reason": "rounds", "text": "x"})
            tx.put_ticket(t)
        self.pool.update(change, "test: stuck")
        if page:
            self.page(page, ident)

    def stuck_group(self, gid="g1", members=("7",)):
        for m in members:
            self.add(m, state="merged", group=gid)
        git(self.proj, "branch", "int/%s" % gid)
        self.pool.update(lambda tx: tx.put_group({"id": gid, "branch": "int/%s" % gid, "state": "stuck",
                                                  "members": list(members), "fix_round": 3, "job": None}),
                         "test: stuck group")

    def commits(self):
        return int(git(self.pool_path, "rev-list", "--count", "HEAD"))

    def new_events(self, before, row):
        hist = row.get("history") or []
        self.assertEqual(hist[:len(before)], before, "earlier history was changed")
        return hist[len(before):]

    def answer_event(self, events, decision, text, by, page=None):
        names = [e.get("event") for e in events]
        self.assertIn("user answer", names, events)
        self.assertEqual(names.count("user answer"), 1, events)
        ev = events[names.index("user answer")]
        self.assertEqual(ev.get("decision"), decision, ev)
        self.assertEqual(ev.get("text"), text, ev)
        self.assertEqual(ev.get("by"), by, ev)
        if page is None:
            self.assertNotIn("page", ev)
        else:
            self.assertEqual(ev.get("page"), page, ev)
        return names.index("user answer")

    def assert_acked(self, row, by, t0, t1):
        self.assertTrue(row.get("acked"), row)
        self.assertEqual(row.get("acked_by"), by, row)
        self.assertRegex(row.get("acked_at") or "", r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertTrue(t0 <= row["acked_at"] <= t1, (t0, row["acked_at"], t1))

    # ------------------------------------------------ item 1 and 3: ticket_creator --from user

    def test_item1_3_retry_and_cancel_record_a_user_answer(self):
        self.stuck(1, page="p1")
        self.stuck(2, page="p2")
        self.stuck(3)
        reason = "r" * 1500 + "s" * 1000
        rfile = os.path.join(self.tmp, "reason.txt")
        with open(rfile, "w") as fh:
            fh.write(reason)
        before = [self.snap().ticket(i).get("history") or [] for i in ("1", "2", "3")]
        t0 = osx.now()
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "retry",
                          "--reason-file", rfile, "--page", "p1", "--by", self.NAME)
        t1 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        res = self.run_py("ticket_creator.py", "--revise", "2", "--from", "user", "--decision", "cancel",
                          "--reason", "not needed", "--page", "p2")
        t2 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        res = self.run_py("ticket_creator.py", "--revise", "3", "--from", "user", "--decision", "cancel",
                          "--by", self.NAME)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "wt", "runs", "1")), "no agent ran")
        # ticket 1: retry, reason cut to 2000 characters, by NAME, page p1
        t = snap.ticket("1")
        self.assertEqual(t["state"], "ready")
        ev = self.new_events(before[0], t)
        i = self.answer_event(ev, "retry", reason[:2000], self.NAME, "p1")
        names = [e.get("event") for e in ev]
        self.assertIn("user decision: ready", names)
        self.assertLess(i, names.index("user decision: ready"), names)
        self.assertEqual(ev[names.index("user decision: ready")].get("by"), self.NAME)
        self.assert_acked(snap.inbox["p1"], self.NAME, t0, t1)
        # ticket 2: cancel without --by: by 'user', acked_by 'answer'
        t = snap.ticket("2")
        self.assertEqual(t["state"], "cancelled")
        ev = self.new_events(before[1], t)
        i = self.answer_event(ev, "cancel", "not needed", "user", "p2")
        names = [e.get("event") for e in ev]
        self.assertLess(i, names.index("user decision: cancelled"), names)
        self.assert_acked(snap.inbox["p2"], "answer", t1, t2)
        # ticket 3: cancel without reason and without --page: text '', no page field
        t = snap.ticket("3")
        self.assertEqual(t["state"], "cancelled")
        ev = self.new_events(before[2], t)
        i = self.answer_event(ev, "cancel", "", self.NAME)
        names = [e.get("event") for e in ev]
        self.assertLess(i, names.index("user decision: cancelled"), names)

    def test_item1_3_revise_records_a_user_answer_before_the_opener(self):
        self.stuck(1, page="p1")
        self.plan(creator={"1": ["revised"]})
        before = self.snap().ticket("1").get("history") or []
        t0 = osx.now()
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "revise",
                          "--reason", "drop the second item", "--page", "p1", "--by", self.NAME)
        t1 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        t = snap.ticket("1")
        self.assertEqual(t["state"], "ready")
        ev = self.new_events(before, t)
        i = self.answer_event(ev, "revise", "drop the second item", self.NAME, "p1")
        names = [e.get("event") for e in ev]
        # a user revise goes through user_reset: 'user decision: ready' (by NAME), never 'revised'
        self.assertIn("user decision: ready", names, ev)
        self.assertNotIn("revised", names, ev)
        self.assertLess(i, names.index("user decision: ready"), names)
        self.assertEqual(ev[names.index("user decision: ready")].get("by"), self.NAME, ev)
        self.assert_acked(snap.inbox["p1"], self.NAME, t0, t1)

    def test_item1_unusable_opener_answer_still_leaves_the_user_answer(self):
        self.stuck(1, page="p1")
        self.plan(creator={"1": ["tickets"]})       # not a revise outcome
        before = self.snap().ticket("1").get("history") or []
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "revise",
                          "--reason", "do it differently", "--page", "p1", "--by", self.NAME)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        snap = self.snap()
        t = snap.ticket("1")
        self.assertEqual(t["state"], "stuck")
        self.answer_event(self.new_events(before, t), "revise", "do it differently", self.NAME, "p1")
        self.assertFalse(snap.inbox["p1"]["acked"], "the decision was not handled: the page stays")

    # ------------------------------------------------ item 2: a running ticket

    def test_item2_running_ticket_refused_before_anything(self):
        self.add(1, state="running")
        self.page("p1", 1)
        self.plan(creator={"1": ["revised"]})
        before = self.snap().ticket("1")
        n = self.commits()
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "revise",
                          "--reason", "x", "--page", "p1", "--by", self.NAME)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "1")),
                         "the opener ran for a running ticket")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertIn("#1", lines[0])
        self.assertIn("running", lines[0])
        snap = self.snap()
        self.assertEqual(snap.ticket("1"), before)
        self.assertFalse(snap.inbox["p1"]["acked"])
        self.assertEqual(self.commits(), n, "a refused answer wrote to the pool")

    # ------------------------------------------------ item 4: ready gN --by --page

    def test_item4_ready_group_by_and_page_in_one_commit(self):
        self.stuck_group()
        self.page("p1", "g1")
        self.page("p2", "g1")
        n = self.commits()
        t0 = osx.now()
        res = self.run_py("tickets.py", "ready", "g1", "--note", "keep the newer output",
                          "--by", self.NAME, "--page", "p1")
        t1 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.commits(), n + 1, "the group change and the page are not one pool commit")
        snap = self.snap()
        g = snap.groups["g1"]
        self.assertEqual(g["state"], "pr", g)
        ev = g["history"][-1]
        self.assertEqual(ev.get("event"), "ready again by the user", ev)
        self.assertEqual(ev.get("by"), self.NAME, ev)
        self.assertEqual(g["notes"][-1]["by"], self.NAME, g["notes"])
        self.assertEqual(g["notes"][-1]["text"], "keep the newer output")
        self.assert_acked(snap.inbox["p1"], self.NAME, t0, t1)
        self.assert_acked(snap.inbox["p2"], "tickets ready", t0, t1)
        p2 = snap.inbox["p2"]
        # without --by and --page: by 'user', no page touched
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], state="stuck", fix_round=3)),
                         "test: stuck again")
        res = self.run_py("tickets.py", "ready", "g1", "--note", "again")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        g = snap.groups["g1"]
        self.assertEqual(g["history"][-1].get("by"), "user", g["history"][-1])
        self.assertEqual(g["notes"][-1]["by"], "user", g["notes"])
        self.assertEqual(snap.inbox["p2"], p2, "an acked page changed")

    # ------------------------------------------------ item 5: cancel gN --by --page

    def test_item5_cancel_group_by_and_page(self):
        self.stuck_group("g1", ("7", "8"))
        self.page("p1", "g1")
        t0 = osx.now()
        res = self.run_py("tickets.py", "cancel", "g1", "--why", "obsolete", "--by", self.NAME, "--page", "p1")
        t1 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        g = snap.groups["g1"]
        self.assertEqual(g["state"], "cancelled")
        ev = g["history"][-1]
        self.assertEqual((ev.get("event"), ev.get("by"), ev.get("why")),
                         ("cancelled by the user", self.NAME, "obsolete"), ev)
        for m in ("7", "8"):
            t = snap.ticket(m)
            self.assertEqual(t["state"], "cancelled")
            ev = t["history"][-1]
            self.assertEqual((ev.get("event"), ev.get("by"), ev.get("why")),
                             ("cancelled with group g1", self.NAME, "obsolete"), ev)
        texts = [r["text"] for r in snap.inbox.values() if r.get("kind") == "cancelled" and r.get("ref") == "g1"]
        self.assertEqual(texts, ["group g1 cancelled by %s (obsolete); cancelled tickets: #7, #8" % self.NAME])
        self.assert_acked(snap.inbox["p1"], self.NAME, t0, t1)
        # p1 is acked in the commit that cancels the group
        last = git(self.pool_path, "log", "-1", "--format=%H", "--", "inbox/p1.json")
        changed = git(self.pool_path, "show", "--name-only", "--format=", last).split()
        self.assertIn("groups/g1.json", changed)
        self.assertIn("tickets/7.json", changed)
        # without --by: today's text
        self.stuck_group("g2", ("9",))
        res = self.run_py("tickets.py", "cancel", "g2", "--why", "w")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        texts = [r["text"] for r in snap.inbox.values() if r.get("kind") == "cancelled" and r.get("ref") == "g2"]
        self.assertEqual(texts, ["group g2 cancelled by the user (w); cancelled tickets: #9"])
        self.assertEqual(snap.groups["g2"]["history"][-1].get("by"), "user")

    # ------------------------------------------------ item 7: ack --by

    def test_item7_ack_by_writes_on_the_subject(self):
        self.add(1, state="stuck")
        self.stuck_group()
        self.page("p1", "1")
        self.page("p2", "g1")
        self.page("p3", "request", kind="created")
        before_t = self.snap().ticket("1").get("history") or []
        before_g = self.snap().groups["g1"].get("history") or []
        before_7 = self.snap().ticket("7").get("history") or []
        for page, subject in (("p1", "ticket"), ("p2", "group"), ("p3", None)):
            n = self.commits()
            t0 = osx.now()
            res = self.run_py("tickets.py", "ack", page, "--by", self.NAME)
            t1 = osx.now()
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(self.commits(), n + 1, "ack %s is not one pool commit" % page)
            self.assert_acked(self.snap().inbox[page], self.NAME, t0, t1)
        snap = self.snap()
        ev = self.new_events(before_t, snap.ticket("1"))
        self.assertEqual([(e.get("event"), e.get("page"), e.get("by")) for e in ev],
                         [("page acknowledged", "p1", self.NAME)])
        ev = self.new_events(before_g, snap.groups["g1"])
        self.assertEqual([(e.get("event"), e.get("page"), e.get("by")) for e in ev],
                         [("page acknowledged", "p2", self.NAME)])
        self.assertEqual(snap.ticket("7").get("history") or [], before_7)

    def test_item7_ack_all_by_and_ack_without_by(self):
        self.add(1, state="stuck")
        self.page("p1", "1")
        self.page("p2", "1")
        self.page("p3", "1")
        res = self.run_py("tickets.py", "ack", "p3")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertTrue(snap.inbox["p3"]["acked"])
        self.assertNotIn("acked_by", snap.inbox["p3"])
        before = snap.ticket("1").get("history") or []
        self.assertEqual(before, [e for e in before if e.get("event") != "page acknowledged"])
        p3 = dict(snap.inbox["p3"])
        t0 = osx.now()
        res = self.run_py("tickets.py", "ack", "--all", "--by", self.NAME)
        t1 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        for page in ("p1", "p2"):
            self.assert_acked(snap.inbox[page], self.NAME, t0, t1)
        self.assertEqual(snap.inbox["p3"], p3, "an already acked page was changed")
        self.assertEqual(snap.ticket("1").get("history") or [], before, "ack --all wrote an event")


class AnswerNaming(LoopCase):
    """ack_in, ack --by and the user answer event (the implementer's unit cases)."""

    def page(self, name, ref):
        self.pool.update(lambda tx: tx.write("inbox/%s.json" % name, {
            "kind": "decision", "ref": ref, "text": "t", "at": osx.now(), "acked": False}), "test: page")

    def test_ack_in_marks_a_page_and_returns_none_for_a_missing_one(self):
        import tickets
        self.page("p1", "1")
        got = []

        def change(tx):
            got.append(tickets.ack_in(tx, "p1", "a@x.com"))
            got.append(tickets.ack_in(tx, "nope", "a@x.com"))
        self.pool.update(change, "test")
        self.assertIsNone(got[1])
        row = self.snap().inbox["p1"]
        self.assertTrue(row["acked"])
        self.assertEqual(row["acked_by"], "a@x.com")

    def test_ack_by_writes_an_event_on_the_subject_and_all_writes_none(self):
        self.add(1)
        self.page("p1", "1")
        self.page("p2", "1")
        res = self.run_py("tickets.py", "ack", "p1", "--by", "a@x.com")
        self.assertEqual(res.returncode, 0, res.stderr)
        hist = self.snap().tickets["1"]["history"]
        self.assertEqual([(h["event"], h["page"], h["by"]) for h in hist if h["event"] == "page acknowledged"],
                         [("page acknowledged", "p1", "a@x.com")])
        res = self.run_py("tickets.py", "ack", "--all", "--by", "b@x.com")
        self.assertEqual(res.returncode, 0, res.stderr)
        snap = self.snap()
        self.assertEqual(snap.inbox["p2"]["acked_by"], "b@x.com")
        self.assertEqual(len([h for h in snap.tickets["1"]["history"] if h["event"] == "page acknowledged"]), 1)

    def test_cancel_ticket_by_name_acks_its_page(self):
        self.add(1)
        self.page("p1", "1")
        res = self.run_py("tickets.py", "cancel", "1", "--why", "w", "--by", "a@x.com", "--page", "p1")
        self.assertEqual(res.returncode, 0, res.stderr)
        snap = self.snap()
        self.assertEqual(snap.tickets["1"]["history"][-1]["by"], "a@x.com")
        self.assertEqual(snap.inbox["p1"]["acked_by"], "a@x.com")


class T123Acceptance(LoopCase):
    """#123 (GitHub issue #10): a decision or env page closes when its ticket or group is handled
    from any path. The test_plan's PagesCloseAcceptance, named with the ticket mark."""

    BY = "alice"

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)

    # ------------------------------------------------------------ fixtures

    def page(self, name, ref, kind="decision", acked=False):
        row = {"kind": kind, "ref": str(ref), "text": "t", "at": osx.now(), "acked": acked}
        if acked:
            row.update(acked_at=osx.now(), acked_by="earlier")
        self.pool.update(lambda tx: tx.write("inbox/%s.json" % name, row), "test: page %s" % name)

    def stuck(self, ident, **extra):
        self.add(ident, **extra)

        def change(tx):
            t = tx.ticket(str(ident))
            t.update(state="stuck", round=3, stuck={"reason": "rounds", "text": "x"})
            tx.put_ticket(t)
        self.pool.update(change, "test: stuck #%s" % ident)

    def stuck_group(self, gid="g1", members=("7",), **extra):
        for m in members:
            self.add(m, state="merged", group=gid)
        git(self.proj, "branch", "int/%s" % gid)
        g = {"id": gid, "branch": "int/%s" % gid, "state": "stuck", "members": list(members),
             "fix_round": 3, "job": None}
        g.update(extra)
        self.pool.update(lambda tx: tx.put_group(g), "test: group %s" % gid)

    def commits(self):
        return int(git(self.pool_path, "rev-list", "--count", "HEAD"))

    def inbox(self):
        return self.snap().inbox

    def assert_acked(self, row, by, t0, t1):
        self.assertTrue(row.get("acked") is True, row)
        self.assertEqual(row.get("acked_by"), by, row)
        self.assertRegex(row.get("acked_at") or "", r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertTrue(t0 <= row["acked_at"] <= t1, (t0, row["acked_at"], t1))

    def assert_unread(self, row):
        self.assertFalse(row.get("acked"), row)
        self.assertNotIn("acked_by", row)

    def run_ok(self, script, *args, rc=0):
        res = self.run_py(script, *args)
        self.assertEqual(res.returncode, rc, res.stdout + res.stderr)
        return res

    # ------------------------------------------------------------ item 2: ready N

    def test_item2_ready_ticket_acks_its_other_pages_in_one_commit(self):
        self.stuck(1)
        self.stuck(2)
        self.page("p1", "1")
        self.page("p2", "1")
        self.page("p3", "1", kind="env")
        self.page("p4", "2")
        self.page("c1", "1", kind="created")
        self.page("old", "1", acked=True)
        old = dict(self.inbox()["old"])
        n = self.commits()
        t0 = osx.now()
        self.run_ok("tickets.py", "ready", "1", "--page", "p1", "--by", self.BY)
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().ticket("1")["state"], "ready")
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        self.assert_acked(inbox["p2"], "tickets ready", t0, t1)
        self.assert_acked(inbox["p3"], "tickets ready", t0, t1)
        self.assert_unread(inbox["p4"])
        self.assert_unread(inbox["c1"])
        self.assertEqual(inbox["old"], old, "an already acked page was changed")
        self.assertEqual(self.commits(), n + 1, "ready 1 and its page acks are not one pool commit")

    def test_item2_ready_without_page_acks_every_page_and_answer_default(self):
        self.stuck(1)
        self.page("p1", "1")
        self.page("p2", "1", kind="env")
        t0 = osx.now()
        self.run_ok("tickets.py", "ready", "1")
        t1 = osx.now()
        inbox = self.inbox()
        self.assert_acked(inbox["p1"], "tickets ready", t0, t1)
        self.assert_acked(inbox["p2"], "tickets ready", t0, t1)
        # --page without --by keeps today's 'answer'
        self.stuck(3)
        self.page("q1", "3")
        self.page("q2", "3")
        t0 = osx.now()
        self.run_ok("tickets.py", "ready", "3", "--page", "q1")
        t1 = osx.now()
        inbox = self.inbox()
        self.assert_acked(inbox["q1"], "answer", t0, t1)
        self.assert_acked(inbox["q2"], "tickets ready", t0, t1)

    # ------------------------------------------------------------ item 3: cancel N

    def test_item3_cancel_ticket_acks_its_other_pages(self):
        self.add(1)                      # a ready ticket
        self.stuck(2)                    # a stuck ticket
        self.page("p1", "1")
        self.page("p2", "1", kind="env")
        self.page("p3", "2")
        self.page("p4", "2")
        self.page("p5", "9")
        n = self.commits()
        t0 = osx.now()
        self.run_ok("tickets.py", "cancel", "1", "--why", "w", "--page", "p1", "--by", self.BY)
        self.assertEqual(self.commits(), n + 1, "cancel 1 and its page acks are not one pool commit")
        self.run_ok("tickets.py", "cancel", "2", "--why", "w")
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().ticket("1")["state"], "cancelled")
        self.assertEqual(self.snap().ticket("2")["state"], "cancelled")
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        for p in ("p2", "p3", "p4"):
            self.assert_acked(inbox[p], "tickets cancel", t0, t1)
        self.assert_unread(inbox["p5"])

    # ------------------------------------------------------------ item 4: group actions

    def test_item4_ready_group_acks_the_group_pages_only(self):
        self.stuck_group("g1", ("7",))
        self.page("p1", "g1")
        self.page("p2", "g1")
        self.page("p3", "g1", kind="env")
        self.page("p7", "7")
        self.page("pl", "g1", kind="landed")
        n = self.commits()
        t0 = osx.now()
        self.run_ok("tickets.py", "ready", "g1", "--page", "p1", "--by", self.BY)
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().groups["g1"]["state"], "pr")
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        self.assert_acked(inbox["p2"], "tickets ready", t0, t1)
        self.assert_acked(inbox["p3"], "tickets ready", t0, t1)
        self.assert_unread(inbox["p7"])
        self.assert_unread(inbox["pl"])
        self.assertEqual(self.commits(), n + 1, "ready g1 and its page acks are not one pool commit")

    def test_item4_rerun_group_acks_the_group_pages(self):
        self.stuck_group("g1", ("7",), state="pr", fix_round=0,
                         paused={"reason": "regression", "at": osx.now(), "text": "env"})
        self.page("p1", "g1", kind="env")
        self.page("p2", "g1", kind="env")
        self.page("p3", "g1")
        self.page("p4", "g2", kind="env")
        n = self.commits()
        t0 = osx.now()
        self.run_ok("tickets.py", "rerun", "g1", "--page", "p1", "--by", self.BY)
        t1 = osx.now()
        inbox = self.inbox()
        self.assertNotIn("paused", self.snap().groups["g1"])
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        self.assert_acked(inbox["p2"], "tickets rerun", t0, t1)
        self.assert_acked(inbox["p3"], "tickets rerun", t0, t1)
        self.assert_unread(inbox["p4"])
        self.assertEqual(self.commits(), n + 1, "rerun g1 and its page acks are not one pool commit")

    def test_item4_cancel_group_acks_group_and_cancelled_member_pages(self):
        self.stuck_group("g1", ("7", "8", "9"))
        self.pool.update(lambda tx: tx.put_ticket(dict(tx.ticket("9"), state="stuck")), "test: #9 stuck")
        self.page("p1", "g1")
        self.page("p2", "g1", kind="env")
        self.page("p7", "7")
        self.page("p8", "8", kind="env")
        self.page("p9", "9")             # #9 is stuck: cancel g1 does not cancel it
        self.page("q", "5")
        t0 = osx.now()
        self.run_ok("tickets.py", "cancel", "g1", "--why", "w", "--page", "p1", "--by", self.BY)
        t1 = osx.now()
        snap = self.snap()
        self.assertEqual(snap.groups["g1"]["state"], "cancelled")
        self.assertEqual([snap.ticket(i)["state"] for i in ("7", "8", "9")], ["cancelled", "cancelled", "stuck"])
        inbox = snap.inbox
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        for p in ("p2", "p7", "p8"):
            self.assert_acked(inbox[p], "tickets cancel", t0, t1)
        self.assert_unread(inbox["p9"])
        self.assert_unread(inbox["q"])
        # the 'cancelled' page the command writes is never acked
        cancelled = [r for r in inbox.values() if r.get("kind") == "cancelled" and r.get("ref") == "g1"]
        self.assertEqual(len(cancelled), 1, cancelled)
        self.assertFalse(cancelled[0].get("acked"))

    # ------------------------------------------------------------ item 5: release gN

    def landed_failed(self):
        sha = git(self.proj, "rev-parse", "main")
        self.add(1, state="landed", group="g1", landed_sha=sha)
        git(self.proj, "branch", "int/g1")
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "branch": "int/g1", "state": "landed", "members": ["1"], "landed_sha": sha,
            "release": "failed", "job": None}), "test: g1 landed, release failed")
        self.page("p1", "g1")
        self.page("p2", "g1")
        self.page("p3", "g1", kind="env")
        self.page("p4", "1")

    def test_item5_release_passing_acks_the_group_pages(self):
        self.landed_failed()
        t0 = osx.now()
        self.run_ok("tickets.py", "release", "g1", "--page", "p1", "--by", self.BY)
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().groups["g1"]["release"], "ok")
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        self.assert_acked(inbox["p2"], "tickets release", t0, t1)
        self.assert_acked(inbox["p3"], "tickets release", t0, t1)
        self.assert_unread(inbox["p4"])

    def test_item5_release_failing_acks_old_pages_and_keeps_its_new_page(self):
        self.config(release="exit 7")
        self.landed_failed()
        before = set(self.inbox())
        t0 = osx.now()
        self.run_ok("tickets.py", "release", "g1", rc=1)
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().groups["g1"]["release"], "failed")
        for p in ("p1", "p2", "p3"):
            self.assert_acked(inbox[p], "tickets release", t0, t1)
        self.assert_unread(inbox["p4"])
        new = [k for k in inbox if k not in before]
        self.assertEqual([inbox[k]["kind"] for k in new], ["decision"], new)
        self.assert_unread(inbox[new[0]])

    # ------------------------------------------------------------ item 6: ticket_creator --decision

    def creator_setup(self):
        self.stuck(1)
        self.stuck(2)
        self.page("p1", "1")
        self.page("p2", "1")
        self.page("p3", "1", kind="env")
        self.page("p4", "2")
        self.page("c1", "1", kind="created")

    def test_item6_retry_and_cancel_ack_every_page_of_the_ticket(self):
        self.creator_setup()
        t0 = osx.now()
        self.run_ok("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "retry",
                    "--reason", "again", "--page", "p1", "--by", self.BY)
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().ticket("1")["state"], "ready")
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        self.assert_acked(inbox["p2"], "new --revise", t0, t1)
        self.assert_acked(inbox["p3"], "new --revise", t0, t1)
        self.assert_unread(inbox["p4"])
        self.assert_unread(inbox["c1"])
        # --from main, cancel, no --page: every page of #2 as 'new --revise'
        self.page("p5", "2", kind="env")
        t0 = osx.now()
        self.run_ok("ticket_creator.py", "--revise", "2", "--from", "main", "--decision", "cancel",
                    "--reason", "not needed")
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().ticket("2")["state"], "cancelled")
        self.assert_acked(inbox["p4"], "new --revise", t0, t1)
        self.assert_acked(inbox["p5"], "new --revise", t0, t1)

    def test_item6_revise_ready_acks_every_page(self):
        self.creator_setup()
        self.plan(creator={"1": ["revised"]})
        t0 = osx.now()
        self.run_ok("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "revise",
                    "--reason", "drop item 2", "--page", "p1")
        t1 = osx.now()
        inbox = self.inbox()
        self.assertEqual(self.snap().ticket("1")["state"], "ready")
        self.assert_acked(inbox["p1"], "answer", t0, t1)
        self.assert_acked(inbox["p2"], "new --revise", t0, t1)
        self.assert_acked(inbox["p3"], "new --revise", t0, t1)
        self.assert_unread(inbox["p4"])

    def test_item6_revise_escalated_acks_old_pages_and_keeps_the_question(self):
        self.creator_setup()
        self.plan(creator={"1": ["question"]})
        before = set(self.inbox())
        t0 = osx.now()
        self.run_ok("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "revise",
                    "--reason", "which way", "--page", "p1", "--by", self.BY, rc=3)
        t1 = osx.now()
        inbox = self.inbox()
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        self.assert_acked(inbox["p2"], "new --revise", t0, t1)
        self.assert_acked(inbox["p3"], "new --revise", t0, t1)
        self.assert_unread(inbox["p4"])
        new = [k for k in inbox if k not in before]
        self.assertEqual([(inbox[k]["kind"], inbox[k]["ref"]) for k in new], [("decision", "1")], new)
        self.assert_unread(inbox[new[0]])

    def test_item6_unusable_answer_and_refusal_ack_nothing_then_retry_does(self):
        self.creator_setup()
        self.plan(creator={"1": ["tickets"]})       # not a revise outcome: exit 1
        self.run_ok("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "revise",
                    "--reason", "x", "--page", "p1", "--by", self.BY, rc=1)
        for p in ("p1", "p2", "p3"):
            self.assert_unread(self.inbox()[p])
        # a refusal (a running ticket) writes nothing
        self.add(3, state="running")
        self.page("r1", "3")
        self.page("r2", "3")
        n = self.commits()
        self.run_ok("ticket_creator.py", "--revise", "3", "--from", "user", "--decision", "cancel",
                    "--page", "r1", rc=2)
        self.assertEqual(self.commits(), n)
        self.assert_unread(self.inbox()["r1"])
        self.assert_unread(self.inbox()["r2"])
        # the same setup: a retry now closes the pages
        t0 = osx.now()
        self.run_ok("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "retry",
                    "--page", "p1", "--by", self.BY)
        t1 = osx.now()
        inbox = self.inbox()
        self.assert_acked(inbox["p1"], self.BY, t0, t1)
        self.assert_acked(inbox["p2"], "new --revise", t0, t1)

    # ------------------------------------------------------------ item 8 and 9: controller (a), (b)

    def test_item8_env_page_is_superseded_by_the_next_regression(self):
        self.add(1)
        bad = os.path.join(self.proj, ".env-bad")
        open(bad, "w").close()
        res = self.controller()
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        envs = [k for k, r in self.inbox().items() if r["kind"] == "env"]
        self.assertEqual(len(envs), 1, self.inbox())
        self.assertEqual(self.inbox()[envs[0]]["ref"], "g1")
        self.assert_unread(self.inbox()[envs[0]])
        os.unlink(bad)
        t0 = osx.now()
        res = self.controller()
        t1 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assert_acked(self.inbox()[envs[0]], "superseded", t0, t1)

    def test_item9_dispatch_supersedes_the_ticket_pages(self):
        self.stuck(1)
        self.page("p1", "1")

        def back(tx):
            t = tx.ticket("1")
            t.update(state="ready", stuck=None, round=0)
            tx.put_ticket(t)
        self.pool.update(back, "test: #1 ready again directly")
        self.assert_unread(self.inbox()["p1"])
        t0 = osx.now()
        res = self.controller()
        t1 = osx.now()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assert_acked(self.inbox()["p1"], "superseded", t0, t1)

    # ------------------------------------------------------------ item 10: landing (c), in process

    def verified_g1(self):
        sha = git(self.proj, "rev-parse", "main")
        git(self.proj, "branch", "int/g1", sha)
        self.add(1, state="merged", group="g1")
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "verified", "verified_sha": sha, "branch": "int/g1", "members": ["1"],
            "job": None, "fix_round": 0}), "test: g1 verified")
        self.page("pg", "g1")
        self.page("pt", "1")
        self.page("px", "2")
        return sha

    def land(self, collect=False):
        import ticket_controller
        from core.config import Config
        ctl = ticket_controller.Controller(Config(self.proj), self.pool)
        ctl.land(self.pool.snapshot().groups["g1"])
        if collect:                         # the release runs as a job: wait for it and collect it
            ctl.children["release:g1"].wait(timeout=60)
            ctl.finish_jobs(self.pool.snapshot())

    def test_item10_landing_supersedes_group_and_ticket_pages(self):
        self.verified_g1()
        t0 = osx.now()
        self.land()
        t1 = osx.now()
        snap = self.snap()
        self.assertEqual(snap.groups["g1"]["state"], "landed")
        self.assertEqual(snap.ticket("1")["state"], "landed")
        self.assert_acked(snap.inbox["pg"], "superseded", t0, t1)
        self.assert_acked(snap.inbox["pt"], "superseded", t0, t1)
        self.assert_unread(snap.inbox["px"])

    def test_item10_push_failed_and_release_failed_pages_stay_unread(self):
        git(self.proj, "remote", "add", "nowhere", os.path.join(self.tmp, "no-such-remote.git"))
        self.config(remote="nowhere", release="exit 7")
        self.verified_g1()
        before = set(self.inbox())
        t0 = osx.now()
        self.land(collect=True)
        t1 = osx.now()
        snap = self.snap()
        self.assertEqual(snap.groups["g1"]["state"], "landed")
        self.assertEqual(snap.groups["g1"]["release"], "failed")
        self.assert_acked(snap.inbox["pg"], "superseded", t0, t1)
        self.assert_acked(snap.inbox["pt"], "superseded", t0, t1)
        new = {k: r for k, r in snap.inbox.items() if k not in before}
        push = [k for k, r in new.items() if r["kind"] == "decision" and "push" in r["text"]]
        self.assertEqual(len(push), 1, new)
        rel = [k for k, r in new.items() if r["kind"] == "decision" and k not in push]
        self.assertTrue(rel, "a release-failed decision page: %s" % new)
        for k, r in new.items():
            if r["kind"] in ("decision", "env"):
                self.assert_unread(r)

    # ------------------------------------------------------------ item 11: unchanged paths

    def test_item11_ack_inbox_wait_and_refusals_after_a_close(self):
        self.stuck(1)
        self.add(2, state="running")
        self.page("p1", "1")
        self.page("p2", "1")
        self.page("p4", "4")
        self.page("p5", "5")
        self.page("r1", "2")
        self.page("c1", "1", kind="created")
        self.run_ok("tickets.py", "ready", "1", "--page", "p1")
        self.assertEqual(self.inbox()["p2"].get("acked_by"), "tickets ready", self.inbox()["p2"])
        # inbox lists every unread page, created ones included
        out = self.run_ok("tickets.py", "inbox").stdout
        shown = sorted(ln.split()[-1] for ln in out.splitlines() if ln[:1] in "*.")
        self.assertEqual(shown, ["c1", "p4", "p5", "r1"], out)
        # a refused action writes nothing
        n = self.commits()
        res = self.run_py("tickets.py", "cancel", "2", "--why", "w", "--page", "r1")
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.commits(), n, "a refused cancel wrote to the pool")
        self.assert_unread(self.inbox()["r1"])
        # ack of one page and ack --all as today
        t0 = osx.now()
        self.run_ok("tickets.py", "ack", "p4", "--by", self.BY)
        self.assert_acked(self.inbox()["p4"], self.BY, t0, osx.now())
        self.assert_unread(self.inbox()["p5"])
        self.run_ok("tickets.py", "ack", "--all")
        self.assertTrue(all(r.get("acked") for r in self.inbox().values()), self.inbox())
        # wait prints a new created page
        import argparse
        import tickets
        real_sleep = time.sleep
        wrote = []

        def sleep(s):
            if not wrote:
                wrote.append(1)
                self.page("c2", "request", kind="created")
            real_sleep(s)
        clock = types.SimpleNamespace(**vars(time))
        clock.sleep = sleep
        buf, got = io.StringIO(), []
        with mock.patch.object(tickets, "time", clock), mock.patch("sys.stdout", buf):
            waiter = threading.Thread(target=lambda: got.append(
                tickets.cmd_wait(self.pool, argparse.Namespace(kind=None, timeout=10), 0.01)), daemon=True)
            waiter.start()
            waiter.join(20)
        self.assertFalse(waiter.is_alive(), "tickets.cmd_wait did not return within 20 s")
        self.assertEqual(got, [0])
        self.assertIn("c2", buf.getvalue())


class PageQuestionPieces(LoopCase):
    """core/pages.py, Pool.report with a question, inbox lines and release --by/--page (#78, the
    implementer's unit cases)."""

    def setUp(self):
        super().setUp()
        for key in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(key, None)

    def opts3(self):
        from core import pages
        return [pages.option("retry", "try again"), pages.option("revise", "rewrite"),
                pages.option("cancel", "drop it")]

    def test_one_line_and_ask(self):
        from core import pages
        got = pages.ask(" q\nx ", [], "r" * 300)
        self.assertEqual(got["question"], "q x")
        self.assertEqual(len(got["recommendation"]), 200)
        self.assertEqual(pages.option("ack", "a\nb"), {"action": "ack", "note": "", "consequence": "a b"})

    def test_problems_accepts_the_valid_sets_and_no_keys(self):
        from core import pages
        self.assertEqual(pages.problems("7", {"text": "x"}), [])
        self.assertEqual(pages.problems("7", pages.ask("q", self.opts3(), "r")), [])
        self.assertEqual(pages.problems("controller", pages.ask("q", [pages.option("ack", "ok")], "r")), [])

    def test_problems_each_rule(self):
        from core import pages
        good = pages.ask("q", self.opts3(), "r")
        bad = {
            "missing": {"question": "q"},
            "question newline": dict(good, question="a\nb"),
            "empty recommendation": dict(good, recommendation="  "),
            "long question": dict(good, question="q" * 201),
            "one non-ack": dict(good, options=[pages.option("retry", "c")]),
            "five": dict(good, options=self.opts3() + self.opts3()[:2]),
            "not dicts": dict(good, options=["retry", "cancel"]),
            "unknown action": dict(good, options=[pages.option("push", "c"), pages.option("ack", "c")]),
            "consequence newline": dict(good, options=[{"action": "retry", "consequence": "a\nb"},
                                                       pages.option("ack", "c")]),
            "note type": dict(good, options=[pages.option("retry", "c", note=3), pages.option("ack", "c")]),
            "note long": dict(good, options=[pages.option("retry", "c", note="n" * 8001),
                                             pages.option("ack", "c")]),
        }
        for name, row in bad.items():
            with self.subTest(name):
                self.assertTrue(pages.problems("7", row))
        with self.subTest("group action on a ticket"):
            self.assertTrue(pages.problems("7", dict(good, options=[pages.option("release", "c"),
                                                                    pages.option("ack", "c")])))
        with self.subTest("ticket action on a group"):
            self.assertTrue(pages.problems("g3", good))
        self.assertEqual(pages.problems("7", dict(good, options=[pages.option("retry", "c", note="a\nb"),
                                                                 pages.option("ack", "c")])), [])

    def test_command_strings(self):
        from core import pages
        self.assertEqual(pages.command("group-ready", "g15", "p1", "follow #67"),
                         "actl tickets ready g15 --note 'follow #67' --page p1")
        self.assertEqual(pages.command("retry", "7", "p2", ""), "actl new --revise 7 --from user --decision retry --page p2")
        self.assertEqual(pages.command("revise", "7", "p2", ""),
                         "actl new --revise 7 --from user --decision revise --reason '<your words>' --page p2")
        self.assertEqual(pages.command("group-cancel", "g3", "p3", ""), "actl tickets cancel g3 --why '' --page p3")
        self.assertEqual(pages.command("ack", "g3", "p3", "x"), "actl tickets ack p3")
        self.assertEqual(pages.command("release", "g3", "p3", "x"), "actl tickets release g3 --page p3")

    def test_pages_does_not_import_pool(self):
        with open(os.path.join(LOOP, "core", "pages.py")) as fh:
            self.assertNotIn("pool", "".join(l for l in fh if l.startswith(("import", "from"))))

    def test_report_stores_a_valid_set_and_drops_a_bad_one(self):
        from core import pages
        name = self.pool.report("decision", "7", "stuck", **pages.ask("q?", self.opts3()[:2], "because"))
        row = self.snap().inbox[name]
        self.assertEqual(row["options"][0], {"action": "retry", "note": "", "consequence": "try again"})
        self.assertEqual((row["question"], row["recommendation"]), ("q?", "because"))
        name = self.pool.report("decision", "8", "stuck", question="q?")
        row = self.snap().inbox[name]
        self.assertFalse(set(pages.KEYS) & set(row))
        self.assertTrue(row["text"].startswith("stuck\n(options dropped: "), row["text"])
        name = self.pool.report("decision", "9", "plain")
        self.assertEqual(self.snap().inbox[name]["text"], "plain")

    def test_inbox_prints_options_and_old_pages_unchanged(self):
        import tickets
        from core import pages
        row = {"kind": "decision", "ref": "7", "text": "t1\nt2", "at": osx.now(), "acked": False}
        old = tickets.page_lines("p0", row)
        self.assertEqual(old, ["* decision 7          p0", "    t1", "    t2"])
        with_q = dict(row, **pages.ask("q?", self.opts3()[:2], "because"))
        self.assertEqual(tickets.page_lines("p0", with_q), old + [
            "    question: q?",
            "    1. retry (recommended): try again",
            "       $ actl new --revise 7 --from user --decision retry --page p0",
            "    2. revise: rewrite",
            "       $ actl new --revise 7 --from user --decision revise --reason '<your words>' --page p0",
            "    recommendation: because"])
        # stored keys that fail problems() (ticket actions on a group) print as a page without them
        self.assertEqual(tickets.page_lines("p0", dict(with_q, ref="g1")), tickets.page_lines("p0", dict(row, ref="g1")))
        self.pool.update(lambda tx: tx.write("inbox/p0.json", with_q), "test: page")
        res = self.run_py("tickets.py", "inbox")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), tickets.page_lines("p0", with_q))

    def test_release_by_and_page(self):
        self.config(release="exit 7")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.pool.update(lambda tx: tx.write("inbox/pp.json", {"kind": "decision", "ref": "g1", "text": "t",
                                                               "at": osx.now(), "acked": False}), "test")
        res = self.run_py("tickets.py", "release", "g1", "--by", "a@x.com", "--page", "pp")
        self.assertEqual(res.returncode, 1, res.stderr)
        snap = self.snap()
        self.assertEqual(snap.inbox["pp"]["acked_by"], "a@x.com")
        ev = [h for h in snap.groups["g1"]["history"] if h["event"].startswith("release re-run")]
        self.assertEqual(ev[-1].get("by"), "a@x.com")
        self.pool.update(lambda tx: tx.write("inbox/pq.json", {"kind": "decision", "ref": "g1", "text": "t",
                                                               "at": osx.now(), "acked": False}), "test")
        self.config(release="true")
        res = self.run_py("tickets.py", "release", "g1", "--page", "pq")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.snap().inbox["pq"]["acked_by"], "answer")
        self.pool.update(lambda tx: tx.write("inbox/pr.json", {"kind": "decision", "ref": "g1", "text": "t",
                                                               "at": osx.now(), "acked": False}), "test")
        res = self.run_py("tickets.py", "release", "g1", "--page", "pr")
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertFalse(self.snap().inbox["pr"]["acked"])


class T165Acceptance(LoopCase):
    """#165 (D-103): a hard_block stop's decision page offers approve with its `actl tickets approve`
    command (first when the opener set hard_block_approval); the board shows it without a button.
    Expected values come from the ticket's text."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key, None)

    ROW = {"question": "q", "options": [{"action": "approve", "consequence": "c"},
                                        {"action": "ack", "consequence": "d"}], "recommendation": "r"}

    def test_c1_pages_action_command_and_lines(self):
        self.assertIn("approve", pages.ACTIONS)
        self.assertIn("approve", pages.TICKET_ACTIONS)
        self.assertEqual(pages.ACTIONS, ("revise", "retry", "cancel", "approve", "group-ready", "group-cancel",
                                         "rerun", "release", "ack"))
        self.assertEqual(pages.TICKET_ACTIONS, ("revise", "retry", "cancel", "approve"))
        row = dict(self.ROW)
        self.assertEqual(pages.problems("7", row), [])
        self.assertEqual(pages.problems("g3", row), ["option 1: approve is for a ticket, not 'g3'"])
        self.assertEqual(pages.command("approve", "7", "p2", ""),
                         "actl tickets approve 7 --page p2 --reason '<your words>'")
        self.assertEqual(pages.command("approve", "7", "p2", "ok it"),
                         "actl tickets approve 7 --page p2 --reason 'ok it'")
        self.assertIn("       $ actl tickets approve 7 --page p2 --reason '<your words>'",
                      pages.lines("p2", dict(row, ref="7")))

    def test_c2_issuer_stuck_ask_hard_block(self):
        import inspect
        import ticket_issuer
        from core.config import Config
        self.assertIn("t", inspect.signature(ticket_issuer.Issuer.stuck_ask).parameters)
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "5", "int/g1")
        keep = {"revise": "the opener changes #5 per your words so its change avoids hard_block; it goes back to ready at round 0",
                "cancel": "#5 is cancelled; tickets that depend on it keep waiting",
                "retry": "#5 runs again as written and stops at the same place unless hard_block changed",
                "approve": "#5 goes back to ready and merges only while its change is exactly the one listed; "
                           "any other change stops again for your approval"}

        def check(row, actions, recommendation):
            self.assertEqual([o["action"] for o in row["options"]], actions, row)
            self.assertEqual(row["question"], "#5's change touches hard_block: approve this exact change, "
                                              "change the ticket, or cancel it?")
            self.assertEqual(row["recommendation"], recommendation)
            self.assertEqual(pages.problems("5", row), [], row)
            for o in row["options"]:
                self.assertEqual(o["consequence"], keep[o["action"]], o)

        plain = ("approve only when every listed path and line is what the ticket must do; "
                 "otherwise revise it so its change avoids hard_block")
        for args in (("hard_block",), ("hard_block", {"id": "5"}),
                     ("hard_block", {"id": "5", "hard_block_approval": "   "})):
            check(issuer.stuck_ask(*args), ["revise", "approve", "cancel", "retry"], plain)
        check(issuer.stuck_ask("hard_block", {"id": "5", "hard_block_approval": "it must signal its child"}),
              ["approve", "revise", "cancel", "retry"],
              "the opener opened #5 knowing it needs your approval at merge: it must signal its child")
        long = "x" * 300
        check(issuer.stuck_ask("hard_block", {"id": "5", "hard_block_approval": long}),
              ["approve", "revise", "cancel", "retry"],
              pages.one_line("the opener opened #5 knowing it needs your approval at merge: " + long))

    def test_c3_issuer_page_passes_the_ticket_end_to_end(self):
        self.add(1, hard_block_approval="it must touch the decisions file")
        self.plan(worker={"1": ["touch_decisions"]})
        self.controller()
        got = [(n, r) for n, r in self.snap().inbox.items()
               if r.get("kind") == "decision" and str(r.get("ref")) == "1"]
        self.assertEqual(len(got), 1, "decision pages about #1: %r" % got)
        name, row = got[0]
        self.assertEqual([o.get("action") for o in row.get("options") or []],
                         ["approve", "revise", "cancel", "retry"], row)
        self.assertEqual(row.get("recommendation"),
                         "the opener opened #1 knowing it needs your approval at merge: it must touch the decisions file")
        self.assertEqual(pages.problems("1", row), [])
        res = self.run_py("tickets.py", "inbox", timeout=60)
        self.assertIn("       $ actl tickets approve 1 --page %s --reason '<your words>'" % name,
                      res.stdout.splitlines(), res.stdout + res.stderr)

    CARD = {"subject": "5", "page": "p5", "question": "q",
            "options": [{"action": "revise", "note": "", "consequence": "c1"},
                        {"action": "approve", "note": "", "consequence": "c2 <b>"},
                        {"action": "cancel", "note": "", "consequence": "c3"},
                        {"action": "retry", "note": "", "consequence": "c4"}], "recommendation": "r"}

    def approve_div(self, out, opening):
        start = out.find(opening)
        self.assertGreaterEqual(start, 0, out)
        self.assertEqual(out.count('data-action="approve"'), 1, out)
        end = out.find("</div>", start)
        self.assertGreater(end, start, out)
        body = out[start:end]
        for bad in ("<form", "<button", "<textarea"):
            self.assertNotIn(bad, body)
        self.assertIn("<p class=\"consequence\">c2 &lt;b&gt;</p>", body)
        self.assertIn("actl tickets approve 5 --page p5 --reason ", body)
        return body

    def test_c4_board_shows_approve_without_a_button(self):
        import board
        self.assertIn("approve", board.ACT_LABELS)
        self.assertEqual(board.ACT_LABELS["approve"], "核准(只在主線 CLI)")
        form = '<form method="post" action="act" class="option"'
        out = board.render_options(self.CARD, True)
        self.assertEqual(out.count(form), 3, out)
        self.assertEqual(re.findall(form + r' data-action="([^"]+)"', out), ["revise", "cancel", "retry"])
        body = self.approve_div(out, '<div class="option" data-action="approve">')
        self.assertIn("核准(只在主線 CLI)", body)
        self.assertNotIn("(建議)", body)
        first = dict(self.CARD, options=[self.CARD["options"][1], self.CARD["options"][0]] + self.CARD["options"][2:])
        out = board.render_options(first, True)
        body = self.approve_div(out, '<div class="option" data-action="approve" data-recommended="1">')
        self.assertIn("核准(只在主線 CLI)(建議)", body)
        out = board.render_options(self.CARD, False)
        self.assertEqual(out.count('<div class="option"'), 4, out)
        self.assertNotIn("<form", out)
        self.approve_div(out, '<div class="option" data-action="approve">')


class T78Acceptance(LoopCase):
    """#78: pages.py (ACTIONS, option, ask, problems, command), Pool.report storing or dropping the
    question/options/recommendation, inbox/wait printing them, release --by/--page, and the docs."""
    release = "exit 7"

    def setUp(self):
        super().setUp()
        for key in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(key, None)

    def pages(self):
        path = os.path.join(LOOP, "core", "pages.py")
        self.assertTrue(os.path.isfile(path), "devloop/core/pages.py does not exist")
        import importlib
        return importlib.import_module("core.pages")

    @staticmethod
    def opt(action, consequence="c", **more):
        o = {"action": action, "consequence": consequence}
        o.update(more)
        return o

    def valid(self):
        return {"question": "what now?", "recommendation": "retry first",
                "options": [self.opt("retry"), self.opt("revise"), self.opt("cancel")]}

    # ------------------------------------------------------------ item 1

    def test_module_is_stdlib_only_and_does_not_import_pool(self):
        import ast
        self.pages()
        with open(os.path.join(LOOP, "core", "pages.py")) as fh:
            tree = ast.parse(fh.read())
        names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "relative import in pages.py")
                names.append(node.module or "")
        for n in names:
            self.assertNotIn("pool", n)
            self.assertIn(n.split(".")[0], sys.stdlib_module_names, "non-stdlib import %r" % n)

    def test_actions_option_and_ask(self):
        pages = self.pages()
        self.assertEqual(pages.ACTIONS, ('revise', 'retry', 'cancel', 'approve', 'group-ready', 'group-cancel',
                                         'rerun', 'release', 'ack'))
        self.assertEqual(pages.option("retry", "runs again"),
                         {"action": "retry", "note": "", "consequence": "runs again"})
        self.assertEqual(pages.option("group-ready", "back to regression", note="follow #67"),
                         {"action": "group-ready", "note": "follow #67", "consequence": "back to regression"})
        opts = [pages.option("retry", "  one\ntwo  "), pages.option("cancel", "y" * 300)]
        got = pages.ask("  is it\nok?  ", opts, "x" * 300)
        self.assertEqual(set(got), {"question", "options", "recommendation"})
        self.assertEqual(got["question"], "is it ok?")
        self.assertEqual(got["recommendation"], "x" * 200)
        self.assertEqual([o["consequence"] for o in got["options"]], ["one two", "y" * 200])
        self.assertEqual([o["action"] for o in got["options"]], ["retry", "cancel"])
        got = pages.ask("q" * 250, [pages.option("ack", "fine")], "r")
        self.assertEqual(got["question"], "q" * 200)

    # ------------------------------------------------------------ item 2

    def test_problems_rules(self):
        pages = self.pages()
        ok = self.valid()
        self.assertEqual(pages.problems("7", ok), [])
        self.assertEqual(pages.problems("7", {}), [])
        self.assertEqual(pages.problems("7", {"kind": "decision", "text": "t"}), [])
        self.assertEqual(pages.problems("g3", {"question": "q", "recommendation": "r", "options": [
            self.opt("group-ready", note="x"), self.opt("group-cancel"), self.opt("ack")]}), [])
        self.assertEqual(pages.problems("controller", {"question": "q", "recommendation": "r",
                                                       "options": [self.opt("ack")]}), [])
        # a note may have newlines; 8000 is allowed
        self.assertEqual(pages.problems("7", dict(ok, options=[self.opt("retry", note="a\nb"),
                                                               self.opt("cancel", note="n" * 8000)])), [])

        def with_options(*opts):
            return dict(ok, options=list(opts))

        broken = {
            "a: question alone": ("7", {"question": "q"}),
            "a: options alone": ("7", {"options": ok["options"]}),
            "a: recommendation alone": ("7", {"recommendation": "r"}),
            "a: no recommendation": ("7", {"question": "q", "options": ok["options"]}),
            "a: no question": ("7", {"recommendation": "r", "options": ok["options"]}),
            "a: no options": ("7", {"question": "q", "recommendation": "r"}),
            "b: question not str": ("7", dict(ok, question=5)),
            "b: question empty": ("7", dict(ok, question="   ")),
            "b: question newline": ("7", dict(ok, question="a\nb")),
            "b: question 201": ("7", dict(ok, question="q" * 201)),
            "b: recommendation not str": ("7", dict(ok, recommendation=["r"])),
            "b: recommendation empty": ("7", dict(ok, recommendation="")),
            "b: recommendation newline": ("7", dict(ok, recommendation="a\nb")),
            "b: recommendation 201": ("7", dict(ok, recommendation="r" * 201)),
            "c: options not list": ("7", dict(ok, options={"action": "retry", "consequence": "c"})),
            "c: options empty": ("7", with_options()),
            "c: one non-ack": ("7", with_options(self.opt("retry"))),
            "c: five": ("7", with_options(*[self.opt("retry")] * 5)),
            "c: not a dict": ("7", with_options(self.opt("retry"), "cancel")),
            "d: unknown action": ("7", with_options(self.opt("retry"), self.opt("nosuch"))),
            "d: consequence not str": ("7", with_options(self.opt("retry"), self.opt("cancel", 5))),
            "d: consequence empty": ("7", with_options(self.opt("retry"), self.opt("cancel", ""))),
            "d: consequence newline": ("7", with_options(self.opt("retry"), self.opt("cancel", "a\nb"))),
            "d: consequence 201": ("7", with_options(self.opt("retry"), self.opt("cancel", "c" * 201))),
            "d: note not str": ("7", with_options(self.opt("retry"), self.opt("cancel", note=3))),
            "d: note 8001": ("7", with_options(self.opt("retry"), self.opt("cancel", note="n" * 8001))),
            "e: retry on g3": ("g3", with_options(self.opt("retry"), self.opt("ack"))),
            "e: revise on 7a": ("7a", with_options(self.opt("revise"), self.opt("ack"))),
            "e: cancel on controller": ("controller", with_options(self.opt("cancel"), self.opt("ack"))),
            "e: group-ready on 7": ("7", with_options(self.opt("group-ready"), self.opt("ack"))),
            "e: group-cancel on controller": ("controller", with_options(self.opt("group-cancel"), self.opt("ack"))),
            "e: rerun on g": ("g", with_options(self.opt("rerun"), self.opt("ack"))),
            "e: release on 7": ("7", with_options(self.opt("release"), self.opt("ack"))),
        }
        for label, (ref, row) in broken.items():
            with self.subTest(label):
                got = pages.problems(ref, row)
                self.assertIsInstance(got, list)
                self.assertTrue(got, "%s gave no problem" % label)
                self.assertTrue(all(isinstance(p, str) for p in got), got)

    # ------------------------------------------------------------ item 4

    def test_command_strings(self):
        pages = self.pages()
        c = pages.command
        self.assertEqual(c('group-ready', 'g15', 'p1', 'follow #67'), "actl tickets ready g15 --note 'follow #67' --page p1")
        self.assertEqual(c('group-ready', 'g15', 'p1', ''), "actl tickets ready g15 --page p1")
        self.assertEqual(c('retry', '7', 'p2', ''), 'actl new --revise 7 --from user --decision retry --page p2')
        self.assertEqual(c('retry', '7', 'p2', 'go on'),
                         "actl new --revise 7 --from user --decision retry --reason 'go on' --page p2")
        self.assertEqual(c('cancel', '7', 'p2', ''), 'actl new --revise 7 --from user --decision cancel --page p2')
        self.assertEqual(c('cancel', '7', 'p2', 'not needed'),
                         "actl new --revise 7 --from user --decision cancel --reason 'not needed' --page p2")
        self.assertEqual(c('revise', '7', 'p2', ''),
                         "actl new --revise 7 --from user --decision revise --reason '<your words>' --page p2")
        self.assertEqual(c('revise', '7', 'p2', 'split it'),
                         "actl new --revise 7 --from user --decision revise --reason 'split it' --page p2")
        self.assertEqual(c('group-cancel', 'g3', 'p3', ''), "actl tickets cancel g3 --why '' --page p3")
        self.assertEqual(c('group-cancel', 'g3', 'p3', 'drop it'), "actl tickets cancel g3 --why 'drop it' --page p3")
        self.assertEqual(c('rerun', 'g3', 'p3', 'env ok'), "actl tickets rerun g3 --why 'env ok' --page p3")
        self.assertEqual(c('release', 'g3', 'p3', ''), 'actl tickets release g3 --page p3')
        self.assertEqual(c('ack', 'g3', 'p3', 'x'), 'actl tickets ack p3')

    # ------------------------------------------------------------ item 3

    def test_report_stores_valid_options_and_drops_bad_ones(self):
        self.pages()
        self.assertIn("idle", Pool.report.__doc__)
        for key in ("question", "options", "recommendation"):
            self.assertIn(key, Pool.report.__doc__)
        name = self.pool.report("decision", "7", "line one\nline two", question="what now?",
                                recommendation="retry first",
                                options=[{"action": "retry", "consequence": "runs again"},
                                         {"action": "revise", "note": "split it", "consequence": "rewrites"}])
        row = self.snap().inbox[name]
        self.assertEqual(row["question"], "what now?")
        self.assertEqual(row["recommendation"], "retry first")
        self.assertEqual(row["options"], [{"action": "retry", "note": "", "consequence": "runs again"},
                                          {"action": "revise", "note": "split it", "consequence": "rewrites"}])
        self.assertEqual(row["text"], "line one\nline two")

        from core import pages
        bad = {"question": "q", "recommendation": "r", "options": [{"action": "retry", "consequence": "c"}]}
        first = pages.problems("8", bad)[0]
        name = self.pool.report("decision", "8", "line one\nline two", **bad)
        row = self.snap().inbox[name]
        for key in ("question", "options", "recommendation"):
            self.assertNotIn(key, row)
        self.assertEqual(row["text"].splitlines(), ["line one", "line two", "(options dropped: %s)" % first])

        alone = {"question": "q"}
        first = pages.problems("9", alone)[0]
        name = self.pool.report("env", "9", "env text", **alone)
        row = self.snap().inbox[name]
        self.assertNotIn("question", row)
        self.assertEqual(row["text"].splitlines(), ["env text", "(options dropped: %s)" % first])

        name = self.pool.report("decision", "10", "plain")
        row = self.snap().inbox[name]
        self.assertEqual(set(row), {"kind", "ref", "text", "at", "acked"})
        self.assertEqual((row["kind"], row["ref"], row["text"], row["acked"]), ("decision", "10", "plain", False))

    # ------------------------------------------------------------ item 5

    PAGE = "20261108T100000-decision-g3"

    def write_page(self, name, ref, text, **extra):
        row = {"kind": "decision", "ref": ref, "text": text, "at": "2026-11-08T00:00:00Z", "acked": False}
        row.update(extra)
        self.pool.update(lambda tx: tx.write("inbox/%s.json" % name, row), "test: page %s" % name)

    def options_page(self):
        return {"question": "what to do with g3?", "recommendation": "the fix follows #67",
                "options": [{"action": "group-ready", "note": "follow #67", "consequence": "back to the regression"},
                            {"action": "group-cancel", "note": "", "consequence": "its tickets are cancelled"},
                            {"action": "ack", "note": "", "consequence": "nothing changes"}]}

    def expected_lines(self, name):
        return ["* decision g3         " + name,
                "    first line",
                "    second line",
                "    question: what to do with g3?",
                "    1. group-ready (recommended): back to the regression",
                "       $ actl tickets ready g3 --note 'follow #67' --page " + name,
                "    2. group-cancel: its tickets are cancelled",
                "       $ actl tickets cancel g3 --why '' --page " + name,
                "    3. ack: nothing changes",
                "       $ actl tickets ack " + name,
                "    recommendation: the fix follows #67"]

    def test_inbox_prints_question_options_commands_and_recommendation(self):
        self.write_page(self.PAGE, "g3", "first line\nsecond line", **self.options_page())
        plain = "20261108T100001-decision-g4"
        self.write_page(plain, "g4", "plain text")
        badname = "20261108T100002-decision-g5"
        bad = self.options_page()
        bad["options"] = bad["options"][:1]  # one option that is not ack: fails problems()
        self.write_page(badname, "g5", "bad text", **bad)
        res = self.run_py("tickets.py", "inbox", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(),
                         self.expected_lines(self.PAGE)
                         + ["* decision g4         " + plain, "    plain text",
                            "* decision g5         " + badname, "    bad text"])

    def test_wait_prints_the_same_lines(self):
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "tickets.py"), "wait", "--timeout", "20"],
                                cwd=self.proj, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        self.addCleanup(T77Acceptance.stop, proc)
        time.sleep(1.5)
        self.write_page(self.PAGE, "g3", "first line\nsecond line", **self.options_page())
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, out + err)
        self.assertEqual(out.splitlines(), self.expected_lines(self.PAGE))

    # ------------------------------------------------------------ item 6

    def land_failed(self):
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.snap().groups["g1"]["release"], "failed")
        pages = sorted(n for n, r in self.snap().inbox.items() if r["kind"] == "decision" and r["ref"] == "g1")
        self.assertTrue(pages)
        return pages[-1]

    def outcome_commit_files(self):
        sha = git(self.pool_path, "log", "-1", "--format=%H", "--", "groups/g1.json")
        return git(self.pool_path, "show", "--name-only", "--format=", sha).splitlines()

    def test_release_ok_with_by_and_page(self):
        page = self.land_failed()
        self.config(release="true")
        res = self.run_py("tickets.py", "release", "g1", "--by", "alice", "--page", page)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual(snap.groups["g1"]["release"], "ok")
        self.assertTrue(snap.inbox[page]["acked"])
        self.assertEqual(snap.inbox[page]["acked_by"], "alice")
        ev = [h for h in snap.groups["g1"]["history"] if h["event"] == "release re-run: ok"]
        self.assertEqual(len(ev), 1, ev)
        self.assertEqual(ev[0].get("by"), "alice")
        self.assertIn("inbox/%s.json" % page, self.outcome_commit_files())

    def test_release_failed_with_page_acks_as_answer(self):
        page = self.land_failed()
        res = self.run_py("tickets.py", "release", "g1", "--page", page)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        snap = self.snap()
        self.assertTrue(snap.inbox[page]["acked"])
        self.assertEqual(snap.inbox[page]["acked_by"], "answer")
        self.assertIn("release re-run: failed", [h["event"] for h in snap.groups["g1"]["history"]])
        self.assertIn("inbox/%s.json" % page, self.outcome_commit_files())

    def test_refused_release_leaves_the_page_unread(self):
        page = self.land_failed()
        # not landed: an open group g2, page on it
        self.pool.update(lambda tx: tx.put_group({"id": "g2", "state": "pr", "members": ["1"],
                                                  "branch": "int/g2"}), "test: open group")
        self.write_page("20261108T100000-decision-g2", "g2", "about g2")
        head = git(self.pool_path, "rev-parse", "HEAD")
        res = self.run_py("tickets.py", "release", "g2", "--by", "alice", "--page", "20261108T100000-decision-g2")
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertNotIn("unrecognized arguments", res.stderr)
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), head)
        self.assertFalse(self.snap().inbox["20261108T100000-decision-g2"]["acked"])
        # the same flags are accepted when the release may run
        self.config(release="true")
        res = self.run_py("tickets.py", "release", "g1", "--page", page)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(self.snap().inbox[page]["acked"])
        # already released, no --again: refused, page left unread
        self.write_page("20261108T100001-decision-g1", "g1", "again?")
        head = git(self.pool_path, "rev-parse", "HEAD")
        res = self.run_py("tickets.py", "release", "g1", "--by", "bob", "--page", "20261108T100001-decision-g1")
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertNotIn("unrecognized arguments", res.stderr)
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), head)
        self.assertFalse(self.snap().inbox["20261108T100001-decision-g1"]["acked"])

    # ------------------------------------------------------------ item 7

    def test_readme_words(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            readme = fh.read().splitlines()
        inbox = [ln for ln in readme if ln.startswith("| `python3 devloop/tickets.py inbox")]
        self.assertEqual(len(inbox), 1)
        for word in ("idle", "cancelled", "question", "option", "command", "recommendation"):
            self.assertIn(word, inbox[0])
        rel = [i for i, ln in enumerate(readme) if ln.startswith("| `python3 devloop/tickets.py release gN")]
        self.assertEqual(len(rel), 1)
        self.assertIn("[--by NAME] [--page P]", readme[rel[0]])
        self.assertTrue(readme[rel[0] - 1].startswith("| `python3 devloop/tickets.py cancel N"))
        self.assertTrue(readme[rel[0] + 1].startswith("| `python3 devloop/tickets.py cancel gN"))
        start = readme.index("## Contracts")
        end = next(i for i in range(start + 1, len(readme)) if readme[i].startswith("## "))
        section = readme[start:end]
        heads = [i for i, ln in enumerate(section) if ln.startswith("- **Pages**")]
        self.assertEqual(len(heads), 1, "no '**Pages**' bullet in ## Contracts")
        body = [section[heads[0]]]
        for ln in section[heads[0] + 1:]:
            if not ln.startswith(" ") or not ln.strip():
                break
            body.append(ln)
        bullet = " ".join(body)
        for word in ("question", "options", "recommendation", "action", "note", "consequence", "ack",
                     "first", "(options dropped:") + ACTIONS78:
            self.assertIn(word, bullet)
        self.assertRegex(bullet, r"2\s*-\s*4|2\s*–\s*4|2 to 4|two to four")


ACTIONS78 = ('revise', 'retry', 'cancel', 'group-ready', 'group-cancel', 'rerun', 'release')


class T77Acceptance(LoopCase):
    """#77: tickets.py wait blocks until a page that was not in the inbox at its start arrives;
    `tickets.py inbox` (run after the wait) is the oracle for what it prints."""

    def setUp(self):
        super().setUp()
        for key in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(key, None)

    def start_wait(self, *args):
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "tickets.py"), "wait"] + list(args),
                                cwd=self.proj, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        self.addCleanup(self.stop, proc)
        return proc

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()

    def finish(self, proc, timeout=30):
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err

    def write_pages(self, *pages):
        """pages: (name, kind, ref, text[, acked]) - all in one pool change."""
        def change(tx):
            for p in pages:
                name, kind, ref, text = p[:4]
                tx.write("inbox/%s.json" % name, {"kind": kind, "ref": ref, "text": text,
                                                  "at": "2026-11-08T00:00:00Z",
                                                  "acked": bool(p[4]) if len(p) > 4 else False})
        self.pool.update(change, "test: pages %s" % ",".join(p[0] for p in pages))

    def inbox_blocks(self):
        """{page name: its lines in `tickets.py inbox` output}, the oracle."""
        res = self.run_py("tickets.py", "inbox", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        blocks, cur = {}, None
        for line in res.stdout.splitlines():
            if line.startswith("    ") and cur is not None:
                blocks[cur].append(line)
            elif line[:2] in ("* ", ". "):
                cur = line.split()[-1]
                blocks[cur] = [line]
            else:
                cur = None
        return blocks

    def test_one_new_page_ends_the_wait_and_prints_its_inbox_block(self):
        t0 = time.monotonic()
        proc = self.start_wait("--timeout", "20")
        time.sleep(1.5)
        self.write_pages(("20261108T100000-decision-g1", "decision", "g1", "first line\nsecond line\nthird"))
        rc, out, err = self.finish(proc)
        elapsed = time.monotonic() - t0
        self.assertEqual(rc, 0, out + err)
        self.assertLess(elapsed, 10)
        block = self.inbox_blocks()["20261108T100000-decision-g1"]
        self.assertEqual(len(block), 4, block)
        self.assertEqual(out.splitlines(), block)

    def test_pages_in_the_inbox_at_start_are_never_printed(self):
        self.write_pages(("20261108T090000-landed-g1", "landed", "g1", "old unread"),
                         ("20261108T090001-env-g2", "env", "g2", "old read", True))
        proc = self.start_wait("--timeout", "20")
        time.sleep(1.5)
        self.write_pages(("20261108T100000-decision-g3", "decision", "g3", "new one"))
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("20261108T100000-decision-g3", out)
        self.assertNotIn("20261108T090000-landed-g1", out)
        self.assertNotIn("20261108T090001-env-g2", out)
        self.assertEqual(out.splitlines(), self.inbox_blocks()["20261108T100000-decision-g3"])

    def check_kind_filter(self, kinds):
        proc = self.start_wait("--timeout", "20", "--kind", kinds)
        time.sleep(1.5)
        self.write_pages(("20261108T100000-landed-g1", "landed", "g1", "landed text"))
        time.sleep(1.5)
        if proc.poll() is not None:
            out, err = proc.communicate()
            self.fail("the wait ended on a landed page with --kind %r: rc %s %s%s"
                      % (kinds, proc.returncode, out, err))
        self.write_pages(("20261108T100001-decision-g2", "decision", "g2", "decide this"))
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("20261108T100001-decision-g2", out)
        self.assertNotIn("20261108T100000-landed-g1", out)
        self.assertEqual(out.splitlines(), self.inbox_blocks()["20261108T100001-decision-g2"])

    def test_kind_filter_skips_other_kinds(self):
        self.check_kind_filter("decision,env")

    def test_kind_names_are_trimmed(self):
        self.check_kind_filter(" decision , env")

    def test_two_pages_in_one_change_are_both_printed_in_name_order(self):
        proc = self.start_wait("--timeout", "20")
        time.sleep(1.5)
        # written in reverse order; printed in name order
        self.write_pages(("20261108T100002-landed-g2", "landed", "g2", "b text"),
                         ("20261108T100001-env-g1", "env", "g1", "a text\nmore"))
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 0, out + err)
        blocks = self.inbox_blocks()
        self.assertEqual(out.splitlines(),
                         blocks["20261108T100001-env-g1"] + blocks["20261108T100002-landed-g2"])

    def test_timeout_without_new_page_exits_one(self):
        self.write_pages(("20261108T090000-decision-g1", "decision", "g1", "already here"))
        t0 = time.monotonic()
        proc = self.start_wait("--timeout", "1")
        rc, out, err = self.finish(proc, timeout=30)
        elapsed = time.monotonic() - t0
        self.assertEqual(rc, 1, out + err)
        self.assertLess(elapsed, 6)
        self.assertGreaterEqual(elapsed, 0.9, "exited before the timeout")
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertTrue(out.startswith("wait: no new page"), out)
        self.assertEqual(err, "")

    def assert_refused(self, *args):
        res = self.run_py("tickets.py", "wait", *args, timeout=30)
        self.assertEqual(res.returncode, 2, (args, res.stdout, res.stderr))
        self.assertEqual(res.stdout, "", args)
        lines = res.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, (args, res.stderr))
        self.assertTrue(lines[0].startswith("tickets:"), (args, res.stderr))

    def test_bad_arguments_and_missing_pool_exit_two(self):
        # each refused call carries a short timeout so a wrong implementation ends instead of blocking
        self.assert_refused("--timeout", "3", "--kind", "nosuch")
        self.assert_refused("--timeout", "3", "--kind", ",")
        self.assert_refused("--timeout", "0")
        self.assert_refused("--timeout", "-3")
        res = self.run_py("tickets.py", "wait", "--timeout", "abc", timeout=30)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.config(pool=os.path.join(self.tmp, "no-such-pool"))
        self.assert_refused("--timeout", "3")

    def test_every_known_kind_is_accepted(self):
        # pairs the refusal above: a valid kind list is not refused (ends by timeout instead)
        proc = self.start_wait("--timeout", "1", "--kind", "created,landed,decision,env,cancelled,idle")
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(err, "")

    def test_docs_list_the_command(self):
        def read(*parts):
            with open(os.path.join(HOME, *parts)) as fh:
                return fh.read()
        readme = read("devloop", "README.md").splitlines()
        inbox = [i for i, ln in enumerate(readme) if ln.startswith("| `python3 devloop/tickets.py inbox")]
        self.assertEqual(len(inbox), 1)
        self.assertIn("idle", readme[inbox[0]])
        self.assertIn("cancelled", readme[inbox[0]])
        row = readme[inbox[0] + 1]
        self.assertTrue(row.startswith("| `python3 devloop/tickets.py wait"), row)
        self.assertIn("--kind", row)
        self.assertIn("start", row)
        for code in ("0", "1", "2"):
            self.assertRegex(row, r"(?<![0-9.])%s(?![0-9.])" % code)
        cancel = [i for i, ln in enumerate(readme) if ln.startswith("| `python3 devloop/tickets.py cancel")][0]
        self.assertIn("tickets.py release", readme[cancel + 1])
        doc = read("devloop", "tickets.py").split('"""')[1]
        self.assertIn("tickets.py wait", doc)
        actl = [ln for ln in read("bin", "actl").splitlines() if ln.startswith("  tickets ")]
        self.assertEqual(len(actl), 1)
        self.assertIn("|release", actl[0])
        self.assertIn("wait", re.split(r"[\s|]+", actl[0]))
        claude = read("CLAUDE.md").splitlines()
        poll = [ln for ln in claude if "不輪詢" in ln]
        self.assertEqual(len(poll), 1, poll)
        self.assertIn("`actl tickets wait", poll[0])
        self.assertIn("背景", poll[0])
        self.assertEqual(len([ln for ln in claude if "頁的種類" in ln]), 1)


class PagesCloseUnit(LoopCase):
    """#123 (implementer's cases): core.pool.close_pages and the controller's 'superseded' moments."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)

    def page(self, name, ref, kind="decision", **extra):
        row = dict({"kind": kind, "ref": ref, "text": "t", "at": osx.now(), "acked": False}, **extra)
        self.pool.update(lambda tx: tx.write("inbox/%s.json" % name, row), "test: page %s" % name)

    def group(self, gid, members, state="open", **fields):
        g = {"id": gid, "branch": "int/" + gid, "state": state, "members": list(members), "fix_round": 0,
             "job": None}
        g.update(fields)
        self.pool.update(lambda tx: tx.put_group(g), "test: group %s" % gid)

    def ctl(self):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = False
        return c

    def acked_by(self, name):
        row = self.snap().inbox[name]
        return row.get("acked_by") if row.get("acked") else None

    # ------------------------------------------------ acceptance 1: the terms

    def test_close_pages_acks_only_unread_decision_and_env_pages_of_ref(self):
        self.add(1)
        for kind in ("decision", "env", "created", "landed", "cancelled", "idle"):
            self.page("k-" + kind, "1", kind)
        self.page("int-ref", 1)                         # str(ref) matches
        self.page("other", "2")
        self.page("old", "1", acked=True, acked_at="2026-01-01T00:00:00Z", acked_by="someone")
        self.page("not-named", "1")
        before_ticket = self.snap().tickets["1"]
        names = {"k-decision", "k-env", "k-created", "int-ref", "old", "other"}
        t0 = osx.now()
        done = self.pool.update(lambda tx: pool_mod.close_pages(tx, "1", "X", names), "test: close")
        t1 = osx.now()
        self.assertEqual(sorted(done), ["int-ref", "k-decision", "k-env"])
        inbox = self.snap().inbox
        for name in done:
            row = inbox[name]
            self.assertEqual((row["acked"], row["acked_by"]), (True, "X"), row)
            self.assertRegex(row["acked_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertTrue(t0 <= row["acked_at"] <= t1)
        for name in ("k-created", "k-landed", "k-cancelled", "k-idle", "other", "not-named"):
            self.assertFalse(inbox[name]["acked"], name)
        self.assertEqual(inbox["old"]["acked_by"], "someone")
        self.assertEqual(inbox["old"]["acked_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(self.snap().tickets["1"], before_ticket, "close_pages wrote an event")
        # without names: every page of the ref
        done = self.pool.update(lambda tx: pool_mod.close_pages(tx, "1", "Y"), "test: close all")
        self.assertEqual(done, ["not-named"])

    # ------------------------------------------------ acceptance 7: superseded moments

    def test_dispatch_acks_the_tickets_pages(self):
        import ticket_controller
        self.add(1)
        self.group("g1", [])
        self.page("p1", "1")
        self.page("p2", "2")
        self.page("pg", "g1")
        c = self.ctl()
        with mock.patch.object(ticket_controller.osx, "spawn", return_value=mock.Mock(pid=1)):
            c.start_issuer("1", "g1")
        self.assertEqual(self.state(1), "running")
        self.assertEqual(self.acked_by("p1"), "superseded")
        self.assertIsNone(self.acked_by("p2"))
        self.assertIsNone(self.acked_by("pg"))

    def test_regression_and_fixer_start_ack_the_groups_pages(self):
        import ticket_controller
        self.add(1, state="merged", group="g1")
        self.group("g1", ["1"], state="pr")
        self.group("g2", [], state="pr")
        self.page("e1", "g1", "env")
        self.page("pt", "1")
        self.page("o", "g2")
        c = self.ctl()
        with mock.patch.object(ticket_controller.osx, "spawn", return_value=mock.Mock(pid=1)):
            c.start_regression(self.snap().groups["g1"])
            self.assertEqual(self.acked_by("e1"), "superseded")
            self.page("d1", "g1")
            c.set_group("g1", None, "test: no job", job=None)
            self.assertIsNone(self.acked_by("d1"), "a plain set_group acked a page")
            c.start_fixer("g1", os.path.join(self.tmp, "report.json"), 1)
        self.assertEqual(self.acked_by("d1"), "superseded")
        self.assertIsNone(self.acked_by("pt"))
        self.assertIsNone(self.acked_by("o"))

    def test_group_cancelled_acks_the_groups_pages(self):
        self.group("g1", [], state="stuck")
        self.group("g2", [])
        self.page("a", "g1")
        self.page("b", "g2", "env")
        c = self.ctl()
        c.set_group("g1", "cancelled", "no tickets left: group closed")
        self.assertEqual(self.acked_by("a"), "superseded")
        self.assertIsNone(self.acked_by("b"))
        self.assertEqual(c.close_open("g2"), "cancelled")
        self.assertEqual(self.acked_by("b"), "superseded")

    def land_case(self):
        sha = git(self.proj, "rev-parse", "HEAD")
        git(self.proj, "branch", "int/g1", sha)
        self.add(1, state="merged", group="g1", target="int/g1")
        self.group("g1", ["1"], state="verified", verified_sha=sha)
        self.page("pg", "g1")
        self.page("pt", "1")
        self.page("pc", "g1", "created")

    def test_landing_acks_pages_that_existed_when_it_began(self):
        self.land_case()
        self.ctl().land(self.snap().groups["g1"])
        snap = self.snap()
        self.assertEqual((snap.groups["g1"]["state"], snap.tickets["1"]["state"]), ("landed", "landed"))
        self.assertEqual(self.acked_by("pg"), "superseded")
        self.assertEqual(self.acked_by("pt"), "superseded")
        self.assertIsNone(self.acked_by("pc"))

    def test_landing_leaves_its_own_push_failed_page_unread(self):
        git(self.proj, "remote", "add", "nowhere", os.path.join(self.tmp, "no-such-remote.git"))
        self.config(remote="nowhere")
        self.land_case()
        self.ctl().land(self.snap().groups["g1"])
        self.assertEqual(self.snap().groups["g1"]["state"], "landed")
        self.assertEqual(self.acked_by("pg"), "superseded")
        pushed = [n for n, r in self.snap().inbox.items()
                  if r.get("kind") == "decision" and r.get("ref") == "g1" and "push" in r.get("text", "")]
        self.assertEqual(len(pushed), 1, self.snap().inbox)
        self.assertIsNone(self.acked_by(pushed[0]))

    def test_landing_leaves_its_release_failed_page_unread(self):
        self.config(release="exit 2")
        self.land_case()
        ctl = self.ctl()
        ctl.land(self.snap().groups["g1"])
        ctl.children["release:g1"].wait(timeout=60)
        ctl.finish_jobs(self.pool.snapshot())
        self.assertEqual(self.snap().groups["g1"]["release"], "failed")
        fresh = [n for n, r in self.snap().inbox.items()
                 if r.get("kind") == "decision" and n not in ("pg", "pt")]
        self.assertEqual(len(fresh), 1, self.snap().inbox)
        self.assertIsNone(self.acked_by(fresh[0]))
        self.assertEqual(self.acked_by("pg"), "superseded")

    # ------------------------------------------------ acceptance 12: unchanged

    def test_ack_inbox_wait_and_refusals_unchanged(self):
        self.add(1, state="running")
        self.page("p1", "1")
        self.page("c1", "1", "created")
        res = self.run_py("tickets.py", "inbox")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("p1", res.stdout)
        self.assertIn("c1", res.stdout)
        n = git(self.pool_path, "rev-list", "--count", "HEAD")
        res = self.run_py("tickets.py", "ready", "1", "--page", "p1")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(git(self.pool_path, "rev-list", "--count", "HEAD"), n, "a refused action wrote")
        self.assertIsNone(self.acked_by("p1"))
        res = self.run_py("tickets.py", "ack", "p1")
        self.assertEqual((res.returncode, res.stdout.strip()), (0, "acked 1"), res.stderr)
        self.assertTrue(self.snap().inbox["p1"]["acked"])
        self.assertFalse(self.snap().inbox["c1"]["acked"])
        res = self.run_py("tickets.py", "ack", "--all")
        self.assertEqual((res.returncode, res.stdout.strip()), (0, "acked 1"), res.stderr)
        self.assertTrue(self.snap().inbox["c1"]["acked"])

    # ------------------------------------------------ acceptance 13: README

    def test_readme_bullet_follows_pages(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        section = text.split("\n## Contracts\n", 1)[1].split("\n## ", 1)[0]
        bullets = re.split(r"\n(?=- )", section.strip())
        heads = [b.split(":", 1)[0] for b in bullets]
        i = heads.index("- **Pages**")
        bullet = bullets[i + 1]
        self.assertTrue(bullet.startswith("- **Pages close with their subject**:"), bullet)
        flat = " ".join(bullet.split())
        for word in ("tickets.py ready", "cancel", "rerun", "release", "ticket_creator.py --revise",
                     "`tickets ready`", "`tickets cancel`", "`tickets rerun`", "`tickets release`",
                     "`new --revise`", "`superseded`", "`answer`", "dispatches", "regression or fixer",
                     "lands a group", "cancelled"):
            self.assertIn(word, flat)


class T101Acceptance(LoopCase):
    """#101: devloop.notify runs a shell command, detached, for every new decision, env or idle page."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    # ------------------------------------------------------------ helpers

    def cfg(self):
        from core.config import Config
        return Config(self.proj)

    def notify_pool(self):
        from core.config import pool_for
        return pool_for(self.cfg())

    def log_path(self):
        return os.path.join(self.tmp, "wt", "runs", "notify.log")

    def recording_spawn(self, calls):
        def fake(argv, cwd=None, env=None, log_path=None, stdin_text=None):
            page = (env or {}).get("DEVLOOP_PAGE")
            calls.append({"argv": argv, "cwd": cwd, "env": dict(env or {}), "log_path": log_path,
                          "page_exists": bool(page) and os.path.isfile(page)})
            return mock.Mock(pid=0)
        return fake

    def report_with_spy(self, kind, ref="5", text="first line\nsecond line"):
        calls = []
        pool = self.notify_pool()
        with mock.patch.object(osx, "spawn", side_effect=self.recording_spawn(calls)):
            name = pool.report(kind, ref, text)
        return name, calls

    def wait_for(self, cond, seconds=10.0):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return cond()

    def log_text(self):
        try:
            with open(self.log_path()) as fh:
                return fh.read()
        except OSError:
            return ""

    # ------------------------------------------------------------ 1: config

    def test_1_default_and_type_check(self):
        from core import config as config_mod
        self.assertIn("notify", config_mod.DEFAULTS)
        self.assertIsNone(config_mod.DEFAULTS["notify"])
        for bad in (5, "", ["x"]):
            self.config(notify=bad)
            with self.assertRaises(osx.OSFailure, msg="notify=%r accepted" % (bad,)) as ctx:
                config_mod.Config(self.proj)
            self.assertIn("devloop.notify", str(ctx.exception))
        for good in (None, "echo hi"):
            self.config(notify=good)
            self.assertEqual(config_mod.Config(self.proj).values["notify"], good)

    # ------------------------------------------------------------ 2, 3: the spawn call

    def test_2_3_each_asking_kind_spawns_once_with_page_env(self):
        self.config(notify="echo notified")
        runs = os.path.join(self.tmp, "wt", "runs")
        self.assertFalse(os.path.exists(runs))
        for kind in ("decision", "env", "idle"):
            name, calls = self.report_with_spy(kind)
            self.assertEqual(len(calls), 1, "%s: spawn calls %r" % (kind, calls))
            call = calls[0]
            self.assertEqual(call["argv"], ["sh", "-c", "echo notified"])
            self.assertEqual(os.path.realpath(call["cwd"]), os.path.realpath(self.proj))
            self.assertEqual(call["log_path"], self.log_path())
            self.assertTrue(os.path.isdir(runs), "runs folder not created")
            env = call["env"]
            for key, value in os.environ.items():
                self.assertEqual(env.get(key), value, "os.environ %s not passed" % key)
            self.assertEqual(env["DEVLOOP_PAGE_KIND"], kind)
            self.assertEqual(env["DEVLOOP_PAGE_SUBJECT"], "5")
            self.assertEqual(env["DEVLOOP_PAGE_TEXT"], "first line")
            page = os.path.join(self.pool_path, "inbox", name + ".json")
            self.assertTrue(os.path.isabs(env["DEVLOOP_PAGE"]))
            self.assertEqual(os.path.realpath(env["DEVLOOP_PAGE"]), os.path.realpath(page))
            self.assertTrue(call["page_exists"], "page file missing when spawn was called")

    def test_3_subject_is_ref_as_text(self):
        self.config(notify="true")
        _, calls = self.report_with_spy("decision", ref=7)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["env"]["DEVLOOP_PAGE_SUBJECT"], "7")

    # ------------------------------------------------------------ 4: no spawn

    def test_4_quiet_kinds_and_unset_notify_spawn_nothing(self):
        self.config(notify="echo notified")
        for kind in ("created", "landed", "cancelled"):
            _, calls = self.report_with_spy(kind)
            self.assertEqual(calls, [], kind)
        self.config(notify=None)
        for kind in ("decision", "env", "idle"):
            _, calls = self.report_with_spy(kind)
            self.assertEqual(calls, [], kind)
        # positive control on the same setup: the asking kinds do spawn once notify is set
        self.config(notify="echo notified")
        _, calls = self.report_with_spy("decision")
        self.assertEqual(len(calls), 1)

    # ------------------------------------------------------------ 5: failures never fail the caller

    def test_5_spawn_failure_is_ignored(self):
        self.config(notify="echo notified")
        pool = self.notify_pool()
        with mock.patch.object(osx, "spawn", side_effect=osx.OSFailure("boom")) as spy:
            name = pool.report("decision", "5", "first line\nsecond line")
        self.assertEqual(spy.call_count, 1)
        self.assertIn(name, self.snap().inbox)

    def test_5_slow_or_failing_command_does_not_hold_report(self):
        marker = os.path.join(self.tmp, "slow-started")
        self.config(notify="touch '%s'; sleep 30" % marker)
        pool = self.notify_pool()
        start = time.time()
        name = pool.report("env", "5", "first line")
        self.assertLess(time.time() - start, 15)
        self.assertIn(name, self.snap().inbox)
        self.assertTrue(self.wait_for(lambda: os.path.exists(marker)), "notify command never ran")
        self.config(notify="echo failing; exit 4")
        name = self.notify_pool().report("idle", "controller", "first line")
        self.assertIn(name, self.snap().inbox)
        self.assertTrue(self.wait_for(lambda: "failing" in self.log_text()), self.log_text())

    # ------------------------------------------------------------ 6: the log

    def test_6_output_of_both_pages_appended_to_notify_log(self):
        self.config(notify="echo one")
        self.notify_pool().report("decision", "5", "first line")
        self.assertTrue(self.wait_for(lambda: "one" in self.log_text()), "log: %r" % self.log_text())
        self.config(notify="echo two >&2; exit 3")
        self.notify_pool().report("env", "5", "first line")
        self.assertTrue(self.wait_for(lambda: "two" in self.log_text()), "log: %r" % self.log_text())
        text = self.log_text()
        self.assertIn("one", text)
        self.assertIn("two", text)

    # ------------------------------------------------------------ 7: end to end

    def test_7_controller_stuck_ticket_notifies_decision_and_idle(self):
        out = os.path.join(self.tmp, "notified.txt")
        self.config(max_rounds=1, notify='printf "%%s\\n" "$DEVLOOP_PAGE_KIND|$DEVLOOP_PAGE_SUBJECT|'
                                          '$DEVLOOP_PAGE_TEXT" >> \'%s\'' % out)
        self.add(1)
        self.plan(worker={"1": ["wrong"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "stuck")

        def lines():
            try:
                with open(out) as fh:
                    return fh.read().splitlines()
            except OSError:
                return []

        def both():
            got = lines()
            return (any(l.startswith("decision|1|#1 is stuck (rounds)") for l in got)
                    and any(l.startswith("idle|controller|") for l in got))
        if not self.wait_for(both):
            self.fail("notify lines: %r; inbox kinds %r" % (lines(), self.inbox_kinds()))

    # ------------------------------------------------------------ 9: README

    def test_9_readme_documents_notify(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        for part in ("devloop.notify", "DEVLOOP_PAGE_KIND", "DEVLOOP_PAGE_SUBJECT", "DEVLOOP_PAGE_TEXT",
                     "DEVLOOP_PAGE", "notify.log", "osascript", "ntfy"):
            self.assertIn(part, text)
        self.assertRegex(text, r'"\$DEVLOOP_PAGE(_\w+)?"|"\$\{DEVLOOP_PAGE')


class T161Acceptance(LoopCase):
    """#161: an unread decision or env page is pushed again through devloop.notify every
    notify_remind_hours (default 2), at most notify_remind_max (default 3) times. Expected values
    come from the ticket text (format, defaults 2 and 3), not from the code."""

    STAMP = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"
    TEXT = "first line\nsecond line"

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        self.out = os.path.join(self.tmp, "notified.txt")

    # ------------------------------------------------------------ helpers

    def cfg(self):
        from core.config import Config
        return Config(self.proj)

    def notify_pool(self):
        from core.config import pool_for
        return pool_for(self.cfg())

    def wait_for(self, cond, seconds=10.0):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return cond()

    def recording(self, **extra):
        self.config(notify='printf "%%s\\n" "$DEVLOOP_PAGE_KIND|$DEVLOOP_PAGE_SUBJECT|'
                           '$DEVLOOP_PAGE_TEXT" >> \'%s\'' % self.out, **extra)

    def lines(self):
        try:
            with open(self.out) as fh:
                return fh.read().splitlines()
        except OSError:
            return []

    @staticmethod
    def ago(seconds):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))

    def page(self, kind, ref, **extra):
        """A page through Pool.report (its first push goes to the file when notify is set)."""
        return self.notify_pool().report(kind, ref, self.TEXT, **extra)

    def age(self, ages):
        """ages: {name: (at_seconds_ago or None to delete `at`, [reminded seconds ago] or None, extra)}"""
        def change(tx):
            for name, spec in ages.items():
                at, reminded = spec[0], spec[1]
                extra = spec[2] if len(spec) > 2 else {}
                row = dict(tx.data.inbox[name])
                if at is None:
                    row.pop("at", None)
                else:
                    row["at"] = self.ago(at)
                if reminded is not None:
                    row["reminded"] = [self.ago(s) for s in reminded]
                row.update(extra)
                tx.write("inbox/%s.json" % name, row)
        self.pool.update(change, "test: age pages")

    def row(self, name):
        return self.snap().inbox[name]

    def run_ok(self):
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def pool_writes(self):
        return int(git(self.pool_path, "rev-list", "--count", "HEAD"))

    def quiet_lines(self, before, prefix=""):
        """For a case that expects no new line: wait 2 s, then return the new lines."""
        time.sleep(2)
        return [l for l in self.lines()[before:] if l.startswith(prefix)]

    # ------------------------------------------------------------ item 1: config

    def test_item1_defaults_and_type_checks(self):
        from core import config as config_mod
        self.assertIn("notify_remind_hours", config_mod.DEFAULTS)
        self.assertIn("notify_remind_max", config_mod.DEFAULTS)
        self.assertEqual(config_mod.DEFAULTS["notify_remind_hours"], 2)
        self.assertEqual(config_mod.DEFAULTS["notify_remind_max"], 3)
        for bad in (0, -1, True, "2", [2]):
            self.config(notify_remind_hours=bad)
            with self.assertRaises(osx.OSFailure, msg="notify_remind_hours=%r accepted" % (bad,)) as ctx:
                config_mod.Config(self.proj)
            self.assertIn("devloop.notify_remind_hours", str(ctx.exception))
        for good in (None, 2, 0.5):
            self.config(notify_remind_hours=good)
            value = config_mod.Config(self.proj).values["notify_remind_hours"]
            self.assertEqual(value, good)
            self.assertIs(type(value), type(good))
        self.config(notify_remind_hours=2)
        for bad in (0, -1, True, 1.5, "3", None):
            self.config(notify_remind_max=bad)
            with self.assertRaises(osx.OSFailure, msg="notify_remind_max=%r accepted" % (bad,)) as ctx:
                config_mod.Config(self.proj)
            self.assertIn("devloop.notify_remind_max", str(ctx.exception))
        for good in (1, 3):
            self.config(notify_remind_max=good)
            self.assertEqual(config_mod.Config(self.proj).values["notify_remind_max"], good)

    # ------------------------------------------------------------ items 2, 3: one reminder each

    def test_item2_3_decision_and_env_get_one_reminder_each(self):
        self.recording()
        d = self.page("decision", "5")
        e = self.page("env", "g1")
        self.assertTrue(self.wait_for(lambda: len(self.lines()) >= 2), self.lines())
        before = len(self.lines())
        self.age({d: (2.5 * 3600, None), e: (2.5 * 3600, None)})
        self.run_ok()
        want_d = r"^decision\|5\|waiting 2h 3[0-2]m \(reminder 1 of 3\): first line$"
        want_e = r"^env\|g1\|waiting 2h 3[0-2]m \(reminder 1 of 3\): first line$"

        def both():
            new = self.lines()[before:]
            return any(re.match(want_d, l) for l in new) and any(re.match(want_e, l) for l in new)
        if not self.wait_for(both):
            self.fail("new notify lines: %r" % self.lines()[before:])
        time.sleep(1)
        new = self.lines()[before:]
        self.assertEqual(len([l for l in new if l.startswith("decision|5|")]), 1, new)
        self.assertEqual(len([l for l in new if l.startswith("env|g1|")]), 1, new)
        for name in (d, e):
            reminded = self.row(name).get("reminded")
            self.assertIsInstance(reminded, list, name)
            self.assertEqual(len(reminded), 1, reminded)
            self.assertRegex(reminded[0], self.STAMP)

    def test_item2_half_hour_interval(self):
        self.recording(notify_remind_hours=0.5)
        d = self.page("decision", "5")
        self.assertTrue(self.wait_for(lambda: len(self.lines()) >= 1), self.lines())
        before = len(self.lines())
        self.age({d: (40 * 60, None)})
        self.run_ok()
        want = r"^decision\|5\|waiting 0h 4[0-2]m \(reminder 1 of 3\): first line$"
        if not self.wait_for(lambda: any(re.match(want, l) for l in self.lines()[before:])):
            self.fail("new notify lines: %r" % self.lines()[before:])

    def test_item2_forever_controller_reminds_while_it_runs(self):
        self.recording()
        d = self.page("decision", "5")
        self.assertTrue(self.wait_for(lambda: len(self.lines()) >= 1), self.lines())
        before = len(self.lines())
        self.age({d: (2.5 * 3600, None)})
        log = open(os.path.join(self.tmp, "forever.log"), "w")
        self.addCleanup(log.close)
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_controller.py"), "--forever"],
                                cwd=self.proj, env=self.env, stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(proc.wait, 30)
        self.addCleanup(proc.terminate)
        want = r"^decision\|5\|waiting 2h 3[0-2]m \(reminder 1 of 3\): first line$"
        got = self.wait_for(lambda: any(re.match(want, l) for l in self.lines()[before:]))
        running = proc.poll() is None
        proc.send_signal(signal.SIGTERM)
        proc.wait(30)
        if not got:
            with open(os.path.join(self.tmp, "forever.log")) as fh:
                tail = fh.read()[-2000:]
            self.fail("no reminder line from --forever (still running: %s): %r\n%s"
                      % (running, self.lines()[before:], tail))
        self.assertTrue(running, "the --forever controller had exited")

    # ------------------------------------------------------------ item 4: pages that get none

    def test_item4_pages_that_get_no_reminder(self):
        self.recording()
        h = 3600
        names = {}
        for kind, ref in (("idle", "i1"), ("created", "c1"), ("landed", "l1"), ("cancelled", "x1")):
            names[ref] = (self.page(kind, ref), (3 * h, None))
        names["acked"] = (self.page("decision", "a1"), (3 * h, None, {"acked": True}))
        names["noat"] = (self.page("decision", "n1"), (None, None))
        names["full"] = (self.page("decision", "f1"), (9 * h, [7 * h, 5 * h, 3 * h]))
        names["young"] = (self.page("decision", "y1"), (3 * h, [1 * h]))
        # positive control in the same run: a due decision page is reminded
        due = self.page("decision", "d1")
        self.assertTrue(self.wait_for(lambda: len(self.lines()) >= 6), self.lines())
        spec = {n: s for n, s in names.values()}
        spec[due] = (3 * h, None)
        self.age(spec)
        rows = {n: self.row(n) for n in spec}
        before = len(self.lines())
        self.run_ok()
        if not self.wait_for(lambda: any(l.startswith("decision|d1|waiting 3h")
                                         for l in self.lines()[before:])):
            self.fail("the due page got no reminder: %r" % self.lines()[before:])
        time.sleep(2)
        new = self.lines()[before:]
        for ref in ("i1", "c1", "l1", "x1", "a1", "n1", "f1", "y1"):
            self.assertEqual([l for l in new if l.split("|")[1:2] == [ref]], [], "%s: %r" % (ref, new))
        for key, (name, _) in names.items():
            self.assertEqual(self.row(name).get("reminded"), rows[name].get("reminded"), key)

    def _no_step(self, **cfg):
        """With this config, a due decision page gets nothing and the run makes no pool commit;
        then with the defaults and notify set, the same page is reminded (positive control)."""
        self.recording()
        d = self.page("decision", "5")
        self.assertTrue(self.wait_for(lambda: len(self.lines()) >= 1), self.lines())
        self.age({d: (3 * 3600, None)})
        self.config(**cfg)
        self.run_ok()  # a first run settles whatever else a run writes
        self.age({d: (3 * 3600, None)})
        before_lines = len(self.lines())
        commits = self.pool_writes()
        self.run_ok()
        self.assertEqual(self.pool_writes(), commits, "the run made a pool commit")
        self.assertNotIn("reminded", self.row(d))
        self.assertEqual(self.quiet_lines(before_lines, "decision|5|"), [])
        self.recording(notify_remind_hours=2)
        self.run_ok()
        if not self.wait_for(lambda: any(l.startswith("decision|5|waiting 3h")
                                         for l in self.lines()[before_lines:])):
            self.fail("positive control: no reminder with notify set: %r" % self.lines()[before_lines:])
        self.assertEqual(len(self.row(d).get("reminded") or []), 1)

    def test_item4_notify_null_does_nothing(self):
        self._no_step(notify=None)

    def test_item4_remind_hours_null_does_nothing(self):
        self._no_step(notify_remind_hours=None)

    # ------------------------------------------------------------ item 5: once per pass, spaced, capped

    def test_item5_one_per_run_spaced_from_the_last_and_capped(self):
        self.recording()
        d = self.page("decision", "5")
        self.assertTrue(self.wait_for(lambda: len(self.lines()) >= 1), self.lines())
        self.age({d: (10 * 3600, None)})
        before = len(self.lines())
        self.run_ok()
        want = r"^decision\|5\|waiting 10h [0-2]m \(reminder 1 of 3\): first line$"
        if not self.wait_for(lambda: any(re.match(want, l) for l in self.lines()[before:])):
            self.fail("new notify lines: %r" % self.lines()[before:])
        self.run_ok()
        new = self.quiet_lines(before, "decision|5|")
        self.assertEqual(len(new), 1, new)
        self.assertEqual(len(self.row(d)["reminded"]), 1)
        # two earlier reminders, the last 4 h ago: the third one
        self.age({d: (10 * 3600, [6 * 3600, 4 * 3600])})
        before = len(self.lines())
        self.run_ok()
        if not self.wait_for(lambda: any("(reminder 3 of 3)" in l and l.startswith("decision|5|")
                                         for l in self.lines()[before:])):
            self.fail("no third reminder: %r" % self.lines()[before:])
        self.assertEqual(len(self.row(d)["reminded"]), 3)
        # three entries, the last 5 h ago: no more
        def last_older(tx):
            row = dict(tx.data.inbox[d])
            row["reminded"] = row["reminded"][:2] + [self.ago(5 * 3600)]
            tx.write("inbox/%s.json" % d, row)
        self.pool.update(last_older, "test: last reminder 5 h ago")
        before = len(self.lines())
        self.run_ok()
        self.assertEqual(self.quiet_lines(before, "decision|5|"), [])
        self.assertEqual(len(self.row(d)["reminded"]), 3)

    # ------------------------------------------------------------ item 6: nothing on the page is done

    def test_item6_reminder_changes_only_reminded(self):
        self.recording()
        self.add(1, state="stuck", stuck={"reason": "rounds", "text": "x", "at": osx.now()})
        d = self.page("decision", "1", **pages.ask("q?", [pages.option("retry", "runs it again"),
                                                          pages.option("cancel", "drops it")], "why"))
        self.assertTrue(self.wait_for(lambda: len(self.lines()) >= 1), self.lines())
        self.age({d: (2.5 * 3600, None)})
        page_before = dict(self.row(d))
        self.assertIn("options", page_before, "the page's options were dropped by report")
        ticket_before = self.snap().ticket("1")
        before = len(self.lines())
        self.run_ok()
        if not self.wait_for(lambda: any(l.startswith("decision|1|waiting 2h")
                                         for l in self.lines()[before:])):
            self.fail("no reminder for #1's page: %r" % self.lines()[before:])
        self.assertEqual(self.snap().ticket("1"), ticket_before)
        page_after = dict(self.row(d))
        self.assertEqual(len(page_after.pop("reminded", [])), 1)
        self.assertEqual(page_after, page_before)
        self.assertIs(page_after.get("acked"), False)
        self.assertEqual(self.state(1), "stuck")

    # ------------------------------------------------------------ item 9: README

    def test_item9_readme_documents_reminders(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        start = text.index('as in `curl -s -d "$DEVLOOP_PAGE_TEXT" ntfy.sh/my-topic`.')
        end = text.index("The controller follows main itself (#72)")
        self.assertLess(start, end)
        between = text[start:end]
        for part in ("devloop.notify_remind_hours", "devloop.notify_remind_max", "reminded",
                     "(reminder ", "--forever"):
            self.assertIn(part, between)


if __name__ == "__main__":
    unittest.main()
