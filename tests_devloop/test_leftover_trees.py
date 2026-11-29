"""#197: a leftover folder that git does not know as a worktree, at one of devloop's throwaway
paths under <worktrees>, is deleted right before devloop adds a worktree there."""

import contextlib
import inspect
import io
import os
import re
from unittest import mock

from loop_harness import LOOP, LoopCase, git

from core import gitx, worktrees  # noqa: E402
from core.gitx import Git  # noqa: E402


class T197Acceptance(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        self.sides = 0

    # ------------------------------------------------------------ helpers

    def assert_keywords(self):
        self.assertIn("root", inspect.signature(gitx.Git.detached).parameters)
        self.assertIn("root", inspect.signature(gitx.Git.worktree).parameters)
        self.assertIn("clear_leftover", inspect.signature(worktrees.branch_tree).parameters)

    @staticmethod
    def leftover(path):
        os.makedirs(os.path.join(path, "junk"))
        with open(os.path.join(path, "junk", "x"), "w") as fh:
            fh.write("x\n")

    @staticmethod
    def line(path):
        return "gitx: removed leftover folder %s (not a git worktree)\n" % path

    def side(self, branch, start, path, text, subject):
        self.sides += 1
        where = os.path.join(self.tmp, "side-%d" % self.sides)
        new = ["-b", branch] if start else []
        git(self.proj, "worktree", "add", "-q", *new, where, start or branch)
        full = os.path.join(where, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        git(where, "add", "-A")
        git(where, "commit", "-q", "-m", subject)
        git(self.proj, "worktree", "remove", "--force", where)
        return git(self.proj, "rev-parse", branch)

    def issuer(self, cfg):
        import ticket_issuer
        self.add(1, state="running", target="int/g1", group="g1")
        issuer = ticket_issuer.Issuer(cfg, self.pool, "1", "int/g1")
        issuer.claim()
        return issuer

    def bare_controller(self):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller.__new__(ticket_controller.Controller)
        c.cfg, c.repo = Config(self.proj), Git(self.proj)
        c.set_group = lambda *a, **k: None
        return c

    def commit_main(self, rel, text):
        full = os.path.join(self.proj, rel)
        os.makedirs(os.path.dirname(full) or self.proj, exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main " + rel)
        return git(self.proj, "rev-parse", "main")

    def wt(self):
        return os.path.join(self.tmp, "wt")

    # ------------------------------------------------------------ (a) acceptance 1

    def test_1_detached_and_worktree_clear_a_leftover(self):
        self.assert_keywords()
        root = self.wt()
        os.makedirs(root)
        path = os.path.join(root, "red-t9")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            out = Git(self.proj).detached(path, "HEAD", root=root)
        self.assertEqual(out, path)
        self.assertEqual(git(path, "rev-parse", "HEAD"), git(self.proj, "rev-parse", "HEAD"))
        self.assertFalse(os.path.exists(os.path.join(path, "junk")))
        self.assertEqual(err.getvalue(), self.line(path))

        git(self.proj, "branch", "side")
        path = os.path.join(root, "rebase-t9-cases")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            out = Git(self.proj).worktree(path, "side", root=root)
        self.assertEqual(out, path)
        self.assertEqual(git(path, "symbolic-ref", "--short", "HEAD"), "side")
        self.assertFalse(os.path.exists(os.path.join(path, "junk")))
        self.assertEqual(err.getvalue(), self.line(path))

    # ------------------------------------------------------------ (b) acceptance 2

    def test_2_outside_root_or_a_regular_file_is_left_alone(self):
        self.assert_keywords()
        root = self.wt()
        os.makedirs(root)
        path = os.path.join(self.tmp, "outside", "red-t9")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(gitx.GitError) as cm:
                Git(self.proj).detached(path, "HEAD", root=root)
        self.assertTrue(str(cm.exception).rstrip().rstrip("'\"").endswith("already exists"), str(cm.exception))
        self.assertTrue(os.path.isfile(os.path.join(path, "junk", "x")))
        self.assertEqual(err.getvalue(), "")

        path = os.path.join(root, "red-t8")
        with open(path, "w") as fh:
            fh.write("not a worktree")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(gitx.GitError):
                Git(self.proj).detached(path, "HEAD", root=root)
        with open(path) as fh:
            self.assertEqual(fh.read(), "not a worktree")
        self.assertEqual(err.getvalue(), "")

    # ------------------------------------------------------------ (c) acceptance 4

    def landed_with(self, name, **plan):
        self.assert_keywords()
        self.plan(**plan)
        self.add(1)
        self.leftover(os.path.join(self.wt(), name))
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual(snap.ticket("1").get("state"), "landed", snap.ticket("1"))
        g = snap.groups["g1"]
        self.assertEqual(g.get("state"), "landed", g)
        self.assertEqual(g.get("release"), "ok", g)
        with open(self.released) as fh:
            self.assertEqual(fh.read(), "g1 1\n")
        trailer = git(self.proj, "log", "-1", "--format=%(trailers:key=Release,valueonly)", "main")
        self.assertTrue(trailer.endswith("-g1"), trailer)

    def test_4_red_t1(self):
        self.landed_with("red-t1")
        with open(os.path.join(self.wt(), "runs", "1", "issuer.log")) as fh:
            lines = fh.read().splitlines()
        self.assertIn(self.line(os.path.join(self.wt(), "red-t1")).rstrip("\n"), lines)

    def test_4_regression_int_g1(self):
        self.landed_with("regression-int-g1")

    def test_4_release_g1(self):
        self.landed_with("release-g1")

    def test_4_index_g1(self):
        self.landed_with("index-g1")

    def test_4_fix_g1(self):
        self.landed_with("fix-g1", worker={"1": ["red", "ok"]})

    # ------------------------------------------------------------ (d) acceptance 5

    def test_5_merge_main_clears_main_g1(self):
        self.assert_keywords()
        head = self.side("int/g1", "main", "group.txt", "g\n", "group work")
        main_sha = self.commit_main("other.txt", "o\n")
        self.leftover(os.path.join(self.wt(), "main-g1"))
        c = self.bare_controller()
        out = c.merge_main({"id": "g1", "branch": "int/g1"}, head, main_sha)
        self.assertEqual(out[0], "merged", out)
        self.assertEqual(git(self.proj, "rev-parse", "int/g1"), out[1])

    def test_5_merge_no_reverify_clears_nrv_g1(self):
        self.assert_keywords()
        verified = self.side("int/g1", "main", "group.txt", "g\n", "group work")
        main_sha = self.commit_main(os.path.join("memory", "note.md"), "note\n")
        self.leftover(os.path.join(self.wt(), "nrv-g1"))
        c = self.bare_controller()
        out = c.merge_no_reverify({"id": "g1", "branch": "int/g1"}, verified, main_sha)
        self.assertIsInstance(out, str, out)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{40}", out), out)
        self.assertEqual(git(self.proj, "rev-parse", "int/g1"), out)

    # ------------------------------------------------------------ (e) acceptance 6

    def test_6_rebase_round_clears_rebase_t1_cases(self):
        self.assert_keywords()
        from core.config import Config
        self.side("int/g1", "main", "README.md", "group\n", "g")
        self.side("t/1", "int/g1", "mine.txt", "m\n", "mine")
        self.side("t/1-cases", "int/g1", "cases.txt", "c\n", "cases")
        cfg = Config(self.proj)
        path = os.path.join(cfg.worktree_root, "rebase-t1-cases")
        self.leftover(path)
        t, conflicts = self.issuer(cfg).rebase_round(self.snap().ticket("1"), 1)
        self.assertEqual(conflicts, [])
        self.assertFalse(os.path.exists(path))

    # ------------------------------------------------------------ (f) acceptance 7

    @staticmethod
    def sections():
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        return {s.split("\n", 1)[0].strip(): s for s in text.split("\n## ")}

    def test_7_readme(self):
        secs = self.sections()
        sec = secs.get("Porting from project wrappers")
        self.assertIsNotNone(sec)
        bullets = sec.split("\n- ")
        at = [i for i, b in enumerate(bullets) if b.startswith("Long waits:")]
        self.assertEqual(len(at), 1)
        self.assertTrue(at[0] + 1 < len(bullets))
        self.assertTrue(bullets[at[0] + 1].startswith("Leftover worktree folders:"), bullets[at[0] + 1][:80])
        self.assertTrue(at[0] + 2 < len(bullets))
        self.assertTrue(bullets[at[0] + 2].startswith("Rotating accounts:"), bullets[at[0] + 2][:80])

        sec = secs.get("Project settings (`board/config.json`, key `devloop`)")
        self.assertIsNotNone(sec)
        paras = [p.strip() for p in re.split(r"\n\s*\n", sec)]
        at = [i for i, p in enumerate(paras) if p.startswith("Right before each command of an issuer agent's chain starts")]
        self.assertEqual(len(at), 1)
        self.assertTrue(at[0] + 1 < len(paras))
        p = paras[at[0] + 1]
        self.assertTrue(p.startswith("A leftover folder at one of devloop's throwaway paths"), p[:80])
        for s in ("red-t<id>", "rebase-t<id>-cases", "regression-<branch>", "fix-<group>", "release-<group>",
                  "main-<group>", "nrv-<group>", "index-<group>",
                  "`gitx: removed leftover folder <path> (not a git worktree)`"):
            self.assertIn(s, p, s)
        self.assertTrue(p.endswith("No `devloop.*` key."), p[-80:])
