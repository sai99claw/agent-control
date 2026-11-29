"""Units of TreeInUse / holders in core/gitx.py and its handling in ticket_issuer._outcome."""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402
from core import gitx, osx  # noqa: E402
from core.gitx import Git, GitError  # noqa: E402


class TreeInUseUnits(LoopCase):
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

    def test_plain_git_error_keeps_reason_error(self):
        import ticket_issuer
        issuer = mock.Mock()
        issuer.id = "7"
        issuer.go.side_effect = GitError("git worktree add failed")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(ticket_issuer._outcome(issuer), 1)
        self.assertEqual(issuer.stuck.call_args[0][:2], ("error", "git worktree add failed"))
        self.assertIn("ticket_issuer: #7 stuck (error): git worktree add failed", err.getvalue())

    def test_no_proc_and_no_lsof_gives_none(self):
        real_isdir = os.path.isdir

        def no_proc(p):
            return False if p == "/proc" else real_isdir(p)

        def missing(argv, **kw):
            raise osx.OSFailure("cannot start lsof: not found")
        with mock.patch.object(gitx.os.path, "isdir", no_proc), mock.patch.object(gitx, "run", missing):
            self.assertIsNone(gitx.holders(self.root))

    def test_lsof_output_is_read_whatever_its_exit_code(self):
        real_isdir = os.path.isdir
        seen = []

        def no_proc(p):
            return False if p == "/proc" else real_isdir(p)

        def lsof(argv, **kw):
            seen.append((argv, kw.get("timeout")))
            return osx.Result(1, "812\n35\n812\n", "lsof: WARNING: something\n")
        with mock.patch.object(gitx.os.path, "isdir", no_proc), mock.patch.object(gitx, "run", lsof):
            self.assertEqual(gitx.holders(self.root), [35, 812])
        self.assertEqual(seen, [(["lsof", "-t", "+D", self.root], gitx.HOLDERS_TIMEOUT)])

    def test_lsof_past_the_time_limit_gives_none(self):
        real_isdir = os.path.isdir

        def no_proc(p):
            return False if p == "/proc" else real_isdir(p)
        with mock.patch.object(gitx.os.path, "isdir", no_proc), \
                mock.patch.object(gitx, "run", lambda argv, **kw: osx.Result(-9, "12\n", "", timed_out=True)):
            self.assertIsNone(gitx.holders(self.root))

    def test_holders_runs_after_the_lock_is_released(self):
        path = os.path.join(self.root, "red-t9")
        os.makedirs(os.path.join(path, "sub"))
        repo = Git(self.proj)
        locked = []
        real_lock = repo._worktree_lock

        @contextlib.contextmanager
        def lock():
            with real_lock():
                locked.append(True)
                try:
                    yield
                finally:
                    locked.pop()
        seen = []

        def spy(p):
            seen.append((p, list(locked)))
            return []
        with mock.patch.object(repo, "_worktree_lock", lock), \
                mock.patch.object(gitx, "delete_leftover", lambda p: None), \
                mock.patch.object(gitx, "holders", spy):
            with self.assertRaises(gitx.TreeInUse):
                repo.detached(path, "HEAD", root=self.root)
        self.assertEqual(seen, [(path, [])])


if __name__ == "__main__":
    unittest.main()
