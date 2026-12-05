"""Acceptance cases for ticket #222: the cooldown file's default lies under the home from the
user database, never $HOME."""
import os
import pwd
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LOOP = os.path.join(os.path.dirname(HERE), "devloop")
if LOOP not in sys.path:
    sys.path.insert(0, LOOP)

from core import cooldown, userdir  # noqa: E402


class T222Acceptance(unittest.TestCase):
    def setUp(self):
        self._saved_env = dict(os.environ)
        self._tmp = tempfile.mkdtemp(prefix="t222-home-")
        os.environ.pop("KEEPDAG_COOLDOWN_FILE", None)
        os.environ["HOME"] = self._tmp
        stay = mock.patch.object(userdir, "migrate", lambda home: None)   # never move the real home's folder
        stay.start()
        self.addCleanup(stay.stop)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved_env)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_default_path_uses_user_database_home(self):
        self.assertTrue(hasattr(cooldown, "path"), "core.cooldown.path missing")
        want = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".keepdag", "cooldown.json")
        self.assertNotEqual(os.path.realpath(self._tmp), os.path.realpath(os.path.dirname(os.path.dirname(want))),
                            "fixture: temp HOME must differ from the user-database home")
        existed = os.path.exists(want)
        got = cooldown.path()
        self.assertEqual(got, want, "path() must ignore $HOME and use the user-database home")
        # Computing the path creates and writes nothing.
        self.assertEqual(os.listdir(self._tmp), [], "path() wrote into the temp HOME")
        self.assertEqual(os.path.exists(want), existed, "path() created the cooldown file")


if __name__ == "__main__":
    unittest.main()
