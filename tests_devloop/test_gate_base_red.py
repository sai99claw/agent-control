"""#64 and #65: what a pre-merge gate may hold against a ticket.

#64: a worker's unit test that is red on the ticket's base (the target head the round started from)
in the same way is not the ticket's red: the ticket is not sent back for it, and the group gets one
page naming those tests. A test the base does not have, or that fails there in another way, still
counts.

#65: rows a project runner wrote for work its own deadline kept out ("not started", "stopped at the
deadline"), in a run that ended at or just before its limit, are not red; the round is a free
`unfinished` round and its feedback says it was a timeout. The run's limit is the one the test
interface enforced (tests.timeout_seconds.<command> when smaller than the caller's).
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402

sys.path.insert(0, LOOP)
from core import testrun  # noqa: E402

HOME = os.path.dirname(LOOP)
FIXTURE = os.path.join(HOME, "tests", "fixtures", "project")


def out(status, rows=(), **kw):
    rows = list(rows)
    return testrun.Outcome(status, failures=[r for r in rows if r["status"] in ("fail", "error")],
                           rows=rows, **kw)


class DeadlineRowsAreNotRed(unittest.TestCase):
    """#65: the rows of a runner that stopped at its own deadline."""

    # the rows a project runner that stops at its own deadline wrote (issue #65), with no `finished: false`
    LAYERS = [{"id": "test_browsers_log", "status": "error", "message": "not started", "exception": None},
              {"id": "test_browsers_report", "status": "error", "exception": None,
               "message": "layer test_browsers_report: rc None, 0 row(s), 0.0 s, stopped at the deadline"},
              {"id": "test_scenarios_browser", "status": "error", "exception": None,
               "message": "phase 20 (test_scenarios_browser): not started"}]

    def test_not_started_and_stopped_at_the_deadline_say_the_run_did_not_finish(self):
        for row in self.LAYERS:
            self.assertTrue(testrun.row_unfinished(row, cut=True), row)
            self.assertTrue(testrun.row_unfinished(row, advisory=True), row)
            self.assertFalse(testrun.row_unfinished(row), row)   # a run that finished in time: red
        for row in ({"id": "a", "status": "fail", "exception": "AssertionError",
                     "message": "AssertionError: the job was not started"},
                    {"id": "a", "status": "error", "message": "ValueError: deadline must be a date",
                     "exception": "ValueError"}):
            self.assertFalse(testrun.row_unfinished(row, cut=True), row)

    def test_a_run_that_stopped_itself_just_before_its_limit_was_cut(self):
        passed = [{"id": "test_browsers_loading", "status": "pass"}]
        v = testrun.classify(out(testrun.RED, passed + self.LAYERS, elapsed=1690.0, timeout=1800))
        self.assertEqual((v.kind, v.red, v.ids(v.unfinished)),
                         (testrun.NOT_FINISHED, [], [r["id"] for r in self.LAYERS]))
        # a real failure in the same run still counts; the layers are named apart
        bad = {"id": "test_x.C.test_y", "status": "fail", "exception": "AssertionError", "message": "x"}
        v = testrun.classify(out(testrun.RED, passed + self.LAYERS + [bad], elapsed=1690.0, timeout=1800))
        self.assertEqual((v.kind, v.ids(v.red), len(v.unfinished)), (testrun.RED, ["test_x.C.test_y"], 3))

    def test_a_run_that_ended_well_before_its_limit_is_red(self):
        v = testrun.classify(out(testrun.RED, self.LAYERS, elapsed=600.0, timeout=1800))
        self.assertEqual((v.kind, len(v.red)), (testrun.RED, 3))

    def test_the_margin_is_a_tenth_of_the_limit_at_most_three_minutes(self):
        self.assertEqual([testrun.cut_margin(x) for x in (5, 60, 1800, 3600, 7200)], [0, 6, 180, 180, 180])
        row = dict(self.LAYERS[0])
        for elapsed, cut in ((53.9, False), (54.0, True)):
            v = testrun.classify(out(testrun.RED, [row], elapsed=elapsed, timeout=60))
            self.assertEqual(v.kind, testrun.NOT_FINISHED if cut else testrun.RED, elapsed)

    def test_the_limit_is_the_one_the_test_interface_enforced(self):
        # tests.timeout_seconds.run (600) is under the caller's 1000 s: testiface runs it for 600 s
        cfg = mock.Mock(home=HOME, raw={"tests": {"timeout_seconds": {"run": 600}}}, env=lambda **kw: {})
        with mock.patch.object(testrun.osx, "run", lambda *a, **kw: testrun.osx.Result(1, "", "")):
            got = testrun.run(cfg, "/nowhere", "run", ["a"], timeout=1000, limit="the caller's")
        self.assertEqual((got.timeout, got.limit), (600, "tests.timeout_seconds.run"))
        cfg.raw = {}
        with mock.patch.object(testrun.osx, "run", lambda *a, **kw: testrun.osx.Result(1, "", "")):
            got = testrun.run(cfg, "/nowhere", "run", ["a"], timeout=1000, limit="the caller's")
        self.assertEqual((got.timeout, got.limit), (1000, "the caller's"))


class FixtureRunnerDeadline(unittest.TestCase):
    """#65: the shipped fixture runner's `deadline` arm writes the shape a project runner that stops
    at its own deadline must write (`finished: false`); through the real test interface the run is
    not finished, not red, however early it ended."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deadline-fixture-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.proj = os.path.join(self.tmp, "proj")
        shutil.copytree(FIXTURE, self.proj)

    def test_rows_kept_out_by_the_runners_deadline_are_not_red(self):
        proj = self.proj
        cfg = mock.Mock(home=HOME, raw={}, env=lambda **kw: dict(
            os.environ, KEEPDAG_HOME=HOME, KEEPDAG_ROOT=proj, KEEPDAG_TEST_FAKE_RUN="deadline",
            **{k: str(v) for k, v in kw.items() if v is not None}))
        got = testrun.run(cfg, proj, "run", ["browser:safari:a", "browser:safari:b", "browser:safari:c"],
                          timeout=300, keep_dir=os.path.join(self.tmp, "out"))
        self.assertEqual(got.status, testrun.RED, got.detail)
        self.assertEqual([r.get("finished") for r in got.rows], [None, False, False], got.rows)
        v = testrun.classify(got)
        self.assertEqual((v.kind, v.red, v.ids(v.unfinished)),
                         (testrun.NOT_FINISHED, [], ["browser:safari:b", "browser:safari:c"]))


class StrictTimeoutText(unittest.TestCase):
    """#65: a case or unit run that did not finish is fed back as a timeout, free, not as red."""

    def issuer(self):
        import ticket_issuer
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        iss.id, iss._free = "638", None
        return iss

    def test_the_feedback_says_timeout_and_names_the_rows(self):
        iss = self.issuer()
        v = testrun.classify(out(testrun.RED, DeadlineRowsAreNotRed.LAYERS, elapsed=1690.0, timeout=1800))
        v.budget = (1800, "tests.timeout_seconds.run")
        text = iss.strict("unit tests (test_browsers)", v)
        self.assertEqual(iss._free, "unfinished")
        self.assertIn("timeout", text)
        self.assertIn("1800 s, tests.timeout_seconds.run", text)
        self.assertIn("test_browsers_log", text)
        self.assertIn("not counted as red", text)
        self.assertNotIn("failing", text)


class BaseRedVerdicts(unittest.TestCase):
    """#64: testrun.red_before, the one rule for 'this failure was there before the ticket'."""

    def test_the_same_failure_on_the_base(self):
        mine = {"id": "test_s.A.test_x", "status": "fail", "exception": "AssertionError", "message": "1 != 2"}
        base = [{"id": "test_s.A.test_x", "status": "fail", "exception": "AssertionError", "message": "1 != 3"}]
        self.assertTrue(testrun.red_before(mine, base, same=True))
        self.assertTrue(testrun.red_before(mine, [dict(base[0], id="test_s")], same=True))
        self.assertFalse(testrun.red_before(mine, [dict(base[0], id="test_s.B")], same=True))

    def test_a_test_the_base_lacks_or_that_fails_there_otherwise_counts(self):
        mine = {"id": "test_s.A.test_new", "status": "fail", "exception": "AssertionError", "message": "x"}
        missing = {"id": "test_s.A.test_new", "status": "error", "exception": "AttributeError",
                   "message": "AttributeError: type object 'A' has no attribute 'test_new'"}
        self.assertFalse(testrun.red_before(mine, [missing], same=True))
        self.assertTrue(testrun.red_before(mine, [missing]))          # the affected run: any red there
        err = {"id": "t.A.test_e", "status": "error", "exception": "AttributeError",
               "message": "AttributeError: module 'pad' has no attribute 'total'"}
        self.assertFalse(testrun.red_before(err, [missing], same=True))
        self.assertTrue(testrun.red_before(err, [dict(err, message="AttributeError: module 'pad' has no "
                                                                   "attribute 'total'")], same=True))
        # numbers in an error's message (addresses, counts, times) do not make it another error
        self.assertTrue(testrun.red_before(dict(err, message="OSError: port 18960 at 0x7f3a busy"),
                                           [dict(err, message="OSError: port 18961 at 0x7f9c busy")],
                                           same=True))


class BaseRedUnitTests(LoopCase):
    """#64 end to end: the worker's unit tests through the issuer and the fake project tests."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids

    def existing(self, files):
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.proj, rel)), exist_ok=True)
            with open(os.path.join(self.proj, rel), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "an old test that is red already")

    def run_one(self, files, rounds=1):
        self.config(max_rounds=rounds)
        self.add(1, needs_verifier=False)
        self.env["FAKE_WORKER_FILES"] = json.dumps(files)
        self.plan(worker={"1": ["write_files"] * rounds})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def base_pages(self):
        return [row for row in self.snap().inbox.values() if "base_red" in row]

    def test_a_unit_test_red_on_the_base_too_does_not_send_the_worker_back(self):
        self.existing({"tests/test_old_1.py": "FAIL\n"})
        t = self.run_one({"tests/test_old_1.py": "FAIL\n# the worker touched this file\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t.get("feedback"))
        self.assertEqual(self.runs(), [["test_old_1"], ["test_old_1"]])   # the branch, then the base
        ev = [h for h in t["history"] if h["event"] == "unit tests red on the base too"]
        self.assertEqual(ev[0]["ids"], ["test_old_1"], t["history"])
        pages = self.base_pages()
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertEqual((pages[0]["kind"], pages[0]["ref"], pages[0]["base_red"]),
                         ("decision", "g1", ["test_old_1"]))
        self.assertIn("red on int/g1 before #1", pages[0]["text"])

    def test_a_new_unit_test_the_base_lacks_still_counts(self):
        t = self.run_one({"tests/test_unit_1.py": "FAIL\n"})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t.get("feedback"))
        self.assertIn("1 failing", t["feedback"][-1])
        self.assertEqual(self.runs(), [["test_unit_1"], ["test_unit_1"]])
        self.assertEqual(self.base_pages(), [])

    def test_a_test_that_skips_on_the_base_is_not_red_there(self):
        # the base run's rows are read as every gate reads a run (classify): in a red base run a
        # skip is no red there (test_old_more fails on both and is not the ticket's)
        self.existing({"src/pad.py": 'LABEL = "Total amount"\n',
                       "tests/test_old_pad.py": '# skips while ["src/pad.py", "Total amount"]\n'
                                                '# expects ["src/pad.py", "Total amount"]\n',
                       "tests/test_old_more.py": '# about "Total amount"\nFAIL\n'})
        t = self.run_one({"src/pad.py": 'LABEL = "Sum"\n'})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t["history"])
        fb = t["feedback"][-1]
        self.assertIn("- test_old_pad: AssertionError", fb)
        self.assertNotIn("- test_old_more", fb)
        self.assertEqual([sorted(r) for r in self.runs()], [["test_old_more", "test_old_pad"]] * 2)
        ev = [h for h in t["history"] if h["event"] == "affected tests red on the base too"]
        self.assertEqual(ev[0]["ids"], ["test_old_more"], t["history"])


class BaseRedPageOncePerGroup(LoopCase):
    """#64: one page per group for the tests red on its integration branch, not one per ticket."""

    def issuer(self, ident):
        import ticket_issuer
        from core.config import Config
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        iss.cfg, iss.pool, iss.id, iss.target = Config(self.proj), self.pool, str(ident), "int/g7"
        iss.run_stamp = None
        return iss

    def test_two_members_with_the_same_base_red_give_one_page(self):
        for n in (1, 2):
            self.add(n, group="g7", state="running")
        self.issuer(1).note_base_red(["test_s.A.test_x", "test_i.G.test_y"], "a" * 40)
        self.issuer(2).note_base_red(["test_i.G.test_y", "test_s.A.test_x"], "b" * 40)
        pages = [row for row in self.snap().inbox.values() if "base_red" in row]
        self.assertEqual(len(pages), 1, pages)
        self.assertEqual((pages[0]["ref"], pages[0]["kind"]), ("g7", "decision"))
        self.assertIn("red on int/g7 before #1", pages[0]["text"])
        self.assertIn("test_s.A.test_x", pages[0]["text"])
        # a test that turns red later is paged on its own, the known ones not again
        self.issuer(2).note_base_red(["test_s.A.test_x", "test_n.N.test_z"], "c" * 40)
        pages = [row for _, row in sorted(self.snap().inbox.items()) if "base_red" in row]
        self.assertEqual([p["base_red"] for p in pages], [["test_i.G.test_y", "test_s.A.test_x"],
                                                          ["test_n.N.test_z"]])
        for n in ("1", "2"):
            ev = [h for h in self.snap().ticket(n)["history"] if h["event"] == "unit tests red on the base too"]
            self.assertTrue(ev, n)


if __name__ == "__main__":
    unittest.main()
