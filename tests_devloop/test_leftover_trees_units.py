"""Units of the leftover-folder clearing in core/gitx.py (Git._clear_leftover) and its use by
auto_fixer.round_start."""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import gitx  # noqa: E402
from core.gitx import Git, GitError  # noqa: E402


class LeftoverUnits(LoopCase):
    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        self.root = os.path.join(self.tmp, "wt")
        os.makedirs(self.root)
        self.repo = Git(self.proj)

    def leftover(self, path):
        os.makedirs(os.path.join(path, "junk"))
        with open(os.path.join(path, "junk", "x"), "w") as fh:
            fh.write("x\n")

    def test_no_root_leaves_the_folder_and_add_fails(self):
        path = os.path.join(self.root, "red-t9")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(GitError) as cm:
                self.repo.detached(path, "HEAD")
        self.assertTrue(str(cm.exception).endswith("already exists"), str(cm.exception))
        self.assertTrue(os.path.isfile(os.path.join(path, "junk", "x")))
        self.assertEqual(err.getvalue(), "")

    def test_registered_worktree_is_replaced_without_a_line(self):
        path = os.path.join(self.root, "red-t9")
        self.repo.detached(path, "HEAD", root=self.root)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.repo.detached(path, "HEAD", root=self.root), path)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(git(path, "rev-parse", "HEAD"), git(self.proj, "rev-parse", "HEAD"))

    def test_registered_worktree_is_not_deleted_by_worktree(self):
        path = os.path.join(self.root, "rebase-t9-cases")
        git(self.proj, "branch", "side")
        self.repo.worktree(path, "side", root=self.root)
        with open(os.path.join(path, "mine.txt"), "w") as fh:
            fh.write("kept\n")
        deleted = []
        with mock.patch.object(gitx, "delete_leftover", deleted.append):
            self.repo._clear_leftover(path, self.root)
        self.assertEqual(deleted, [])
        self.assertTrue(os.path.isfile(os.path.join(path, "mine.txt")))

    def test_empty_leftover_folder(self):
        path = os.path.join(self.root, "release-g1")
        os.makedirs(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.repo.detached(path, "HEAD", root=self.root), path)
        self.assertEqual(err.getvalue(), "gitx: removed leftover folder %s (not a git worktree)\n" % path)
        self.assertEqual(git(path, "rev-parse", "HEAD"), git(self.proj, "rev-parse", "HEAD"))

    def test_folder_still_there_after_delete_gives_git_error(self):
        path = os.path.join(self.root, "red-t9")
        self.leftover(path)
        with mock.patch.object(gitx, "delete_leftover", lambda p: None):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(GitError) as cm:
                    self.repo.detached(path, "HEAD", root=self.root)
        self.assertTrue(str(cm.exception).startswith("cannot clear %s: " % path), str(cm.exception))
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(os.path.isfile(os.path.join(path, "junk", "x")))

    def test_symlink_is_left_alone(self):
        target = os.path.join(self.tmp, "elsewhere")
        self.leftover(target)
        path = os.path.join(self.root, "red-t9")
        os.symlink(target, path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(GitError):
                self.repo.detached(path, "HEAD", root=self.root)
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(os.path.islink(path))
        self.assertTrue(os.path.isfile(os.path.join(target, "junk", "x")))

    def test_round_start_deletes_a_leftover_fix_folder(self):
        import auto_fixer
        from core.config import Config
        git(self.proj, "branch", "int/g1")
        with mock.patch.dict(os.environ, {"AC_ROOT": self.proj}):
            cfg = Config(self.proj)
        tree = os.path.join(cfg.worktree_root, "fix-g1")
        self.leftover(tree)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(auto_fixer.round_start(cfg, self.pool, "g1", Git(cfg.root), tree, "int/g1"), tree)
        self.assertEqual(git(tree, "symbolic-ref", "--short", "HEAD"), "int/g1")
        self.assertFalse(os.path.exists(os.path.join(tree, "junk")))
        self.assertIn("gitx: removed leftover folder %s (not a git worktree)\n" % tree, err.getvalue())


if __name__ == "__main__":
    unittest.main()
