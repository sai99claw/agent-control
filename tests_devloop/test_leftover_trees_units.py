"""Units of the leftover-folder clearing in core/gitx.py (Git._clear_leftover) and its use by
auto_fixer.round_start."""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import gitx, worktrees  # noqa: E402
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


class CasesCloneUnits(LoopCase):
    """#43: the verifier's t<N>-cases is a clone that holds nothing of the worker's t/<N>."""

    leftover = LeftoverUnits.leftover

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, "wt")
        os.makedirs(self.root)
        self.repo = Git(self.proj)
        runs = os.path.join(self.root, "runs")
        self.cfg = types.SimpleNamespace(
            values={"worktree_setup": "touch .setup-done"}, worktree_root=self.root,
            runs_dir=lambda *parts: os.makedirs(os.path.join(runs, *parts), exist_ok=True) or os.path.join(runs, *parts),
            env=lambda: dict(os.environ))
        self.base = git(self.proj, "rev-parse", "HEAD")
        work = os.path.join(self.tmp, "t9")
        git(self.proj, "worktree", "add", "-q", "-b", "t/9", work, self.base)
        with open(os.path.join(work, "impl.txt"), "w") as fh:
            fh.write("impl\n")
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "worker")
        self.worker = git(work, "rev-parse", "HEAD")
        self.path = os.path.join(self.root, "t9-cases")

    def commit_case(self, name):
        with open(os.path.join(self.path, name), "w") as fh:
            fh.write("case\n")
        git(self.path, "add", name)
        git(self.path, "commit", "-q", "-m", name)
        return git(self.path, "rev-parse", "HEAD")

    def test_the_clone_holds_only_its_branch_and_none_of_the_worker_objects(self):
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases", start=self.base)
        self.assertEqual(git(self.path, "branch", "-a"), "* t/9-cases")
        self.assertEqual(git(self.path, "log", "--all", "--format=%H"), self.base)
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", self.worker], cwd=self.path,
                                           capture_output=True).returncode, 0)
        self.assertEqual(git(self.path, "remote"), "")
        self.assertTrue(os.path.exists(os.path.join(self.path, ".setup-done")), "worktree_setup did not run")

    def test_fetch_back_refresh_and_remove(self):
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases", start=self.base)
        sha = self.commit_case("case_a.txt")
        worktrees.fetch_back(self.repo, self.path, "t/9-cases")
        self.assertEqual(self.repo.sha("t/9-cases"), sha)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".git", "shallow")))
        # devloop moves the branch (a rebase): the clone follows, untracked files stay
        side = os.path.join(self.tmp, "side")
        git(self.proj, "worktree", "add", "-q", side, "t/9-cases")
        with open(os.path.join(side, "case_b.txt"), "w") as fh:
            fh.write("b\n")
        git(side, "add", "-A")
        git(side, "commit", "-q", "-m", "b")
        git(self.proj, "worktree", "remove", "--force", side)
        with open(os.path.join(self.path, "untracked.txt"), "w") as fh:
            fh.write("u\n")
        worktrees.refresh(self.repo, self.path, "t/9-cases")
        self.assertEqual(git(self.path, "rev-parse", "HEAD"), self.repo.sha("t/9-cases"))
        self.assertTrue(os.path.exists(os.path.join(self.path, "untracked.txt")))
        # an existing clone is reused as it is
        self.assertEqual(worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases"), self.path)
        self.assertTrue(os.path.exists(os.path.join(self.path, "untracked.txt")))
        worktrees.remove_tree(self.repo, self.path)
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.repo.sha("t/9-cases"), git(self.proj, "rev-parse", "t/9-cases"))

    def test_a_leftover_folder_or_old_worktree_is_replaced_by_a_clone(self):
        git(self.proj, "branch", "t/9-cases", self.base)
        self.repo.worktree(self.path, "t/9-cases")
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases")
        self.assertTrue(worktrees.is_clone(self.path))
        self.assertNotIn(self.path, git(self.proj, "worktree", "list"))
        shutil.rmtree(self.path)
        self.leftover(self.path)
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases")
        self.assertTrue(worktrees.is_clone(self.path))
        self.assertFalse(os.path.exists(os.path.join(self.path, "junk")))

    def test_a_failed_setup_removes_the_clone(self):
        self.cfg.values["worktree_setup"] = "exit 3"
        with self.assertRaises(worktrees.SetupFailed):
            worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases", start=self.base)
        self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main()
