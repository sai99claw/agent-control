"""idle line of a ready ticket whose open group's branch lacks main after a conflict (#194)"""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402


class T194Acceptance(LoopCase):
    """#194: Controller.main_wait(group) and the idle line '#N ready, waits for: int/gK to
    contain main <sha12> (main conflicts with it)'."""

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

    def commit_on(self, branch, files):
        if branch == "main":                 # main is checked out in the project; keep its config edits
            for rel, text in files.items():
                with open(os.path.join(self.proj, rel), "w") as fh:
                    fh.write(text)
            git(self.proj, "add", "--", *files)
            git(self.proj, "commit", "-q", "-m", "m")
            return git(self.proj, "rev-parse", "HEAD")
        tree = os.path.join(self.tmp, "side")
        git(self.proj, "worktree", "add", "-q", "--detach", tree, branch)
        for rel, text in files.items():
            with open(os.path.join(tree, rel), "w") as fh:
                fh.write(text)
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "c")
        sha = git(tree, "rev-parse", "HEAD")
        git(self.proj, "worktree", "remove", "--force", tree)
        git(self.proj, "update-ref", "refs/heads/" + branch, sha)
        return sha

    def group(self, gid, members, state="open", branch=False, created="2026-11-21T00:00:00Z", **fields):
        g = {"id": gid, "branch": "int/" + gid, "state": state, "members": list(members),
             "fix_round": 0, "job": None, "created": created, "history": []}
        g.update(fields)
        if branch:
            git(self.proj, "branch", "int/" + gid, "main")
        self.pool.update(lambda tx: tx.put_group(g), "test: group %s" % gid)

    def ctl(self):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = True
        c.started, c.issued = [], []
        c._start_job = lambda gid, kind, argv, out, **kw: c.started.append((gid, kind))
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def shape(self):
        self.add(1, state="landed", group="g1")
        self.add(3, deps=[1], group="g2")
        self.add(5, deps=[1, 3], group="g2")
        self.group("g1", ["1"], state="landed", created="2026-11-20T00:00:00Z")
        self.group("g2", ["3", "5"], branch=True)
        self.commit_on("int/g2", {"shared.txt": "group\n"})
        return self.commit_on("main", {"shared.txt": "main\n"})

    def conflicted(self):
        """The fixture after follow_main recorded the conflict; returns (controller, main12)."""
        main = self.shape()
        self.assertEqual(main, git(self.proj, "rev-parse", "main"))
        c = self.ctl()
        self.assertIs(c.follow_main(self.snap().groups["g2"]), True, "fixture premise: main conflicts")
        self.assertEqual(self.snap().groups["g2"].get("main_tried"), git(self.proj, "rev-parse", "main"),
                         "fixture premise: main_tried is main's sha")
        return c, git(self.proj, "rev-parse", "main")[:12]

    def assert_wired(self, c):
        import ticket_controller
        self.assertTrue(callable(getattr(c, "main_wait", None)), "Controller.main_wait is missing")
        self.assertTrue(callable(getattr(ticket_controller, "ready_waits", None)),
                        "ticket_controller.ready_waits is missing")

    def idle(self, c):
        import ticket_controller
        try:
            return ticket_controller.idle_lines(self.snap(), main_wait=c.main_wait)
        except TypeError as exc:
            self.fail("idle_lines takes no main_wait keyword: %s" % exc)

    # ------------------------------------------------------------ cases

    def test_a_main_wait_and_both_idle_lines(self):
        c, main12 = self.conflicted()
        self.assert_wired(c)
        self.assertEqual(c.main_wait(self.snap().groups["g2"]),
                         "int/g2 to contain main %s (main conflicts with it)" % main12)
        lines = self.idle(c)
        self.assertIn("#3 ready, waits for: int/g2 to contain main %s (main conflicts with it)" % main12, lines)
        self.assertIn("#5 ready, waits for: #3 ready, int/g2 to contain main %s (main conflicts with it)" % main12,
                      lines)

    def test_b_report_idle_writes_the_line(self):
        c, main12 = self.conflicted()
        self.assert_wired(c)
        with contextlib.redirect_stderr(io.StringIO()):
            c.report_idle()
        idle = [p for p in self.snap().inbox.values() if p.get("kind") == "idle"]
        self.assertEqual(len(idle), 1, idle)
        self.assertIn("#3 ready, waits for: int/g2 to contain main %s (main conflicts with it)" % main12,
                      idle[0]["text"].splitlines())

    def test_c_branch_with_main_gets_no_main_text(self):
        c, _ = self.conflicted()
        self.assert_wired(c)
        git(self.proj, "update-ref", "refs/heads/int/g2", "main")
        self.assertIsNone(c.main_wait(self.snap().groups["g2"]))
        self.assertIn("#3 ready, waits for: nothing found", self.idle(c))


if __name__ == "__main__":
    unittest.main()
