"""codemap.build: test files by path only, no private module functions; test roots folded (D-115)"""

import os
import subprocess
import sys
import tempfile
from unittest import mock
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, GitIsolatedCase  # noqa: E402

from core import codemap  # noqa: E402


class CodeMapBuild(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        self.tree = tempfile.mkdtemp(prefix="codemap-")
        self.addCleanup(shutil.rmtree, self.tree, True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.tree, check=True)
        files = {
            "tests/test_a.py": '"""Alpha tests."""\n\nclass Alpha:\n    """A class."""\n\n    def check(self):\n        """Checks."""\n\ndef run_it(x):\n    """Runs."""\n',
            "pkg/test_b.py": '"""Beta."""\n\ndef b():\n    pass\n',
            "tests/helper.py": '"""Helps."""\n\nclass Help:\n    """Helper class."""\n\n    def go(self, n):\n        """Goes."""\n\ndef util(y):\n    """Utility."""\n',
            "pkg/mod.py": '"""Mod."""\n\ndef _private(x):\n    """Hidden."""\n\ndef public(a, *r):\n    """Shown."""\n',
            "pkg/run.sh": "#!/bin/sh\n# Runs it.\necho hi\n",
        }
        for rel, text in files.items():
            path = os.path.join(self.tree, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        subprocess.run(["git", "add", "-A"], cwd=self.tree, check=True)
        self.text = codemap.build(self.tree)

    def test_test_files_are_listed_by_path_only(self):
        self.assertTrue(self.text.endswith("## tests/test_a.py\n"))
        self.assertIn("## pkg/test_b.py\n\n", self.text)
        for gone in ("Alpha", "check", "run_it", "Beta", "`b(", "tests/test_a.py -"):
            self.assertNotIn(gone, self.text)

    def test_other_files_under_a_test_root_are_listed_as_before(self):
        self.assertIn("## tests/helper.py - Helps.\n- class `Help` Helper class.\n"
                      "  - `go(n)` Goes.\n- `util(y)` Utility.\n\n", self.text)

    def test_private_module_functions_are_not_listed(self):
        self.assertIn("## pkg/mod.py - Mod.\n- `public(a, *r)` Shown.\n\n", self.text)
        self.assertNotIn("_private", self.text)

    def test_other_source_files_and_header_are_unchanged(self):
        self.assertIn("## pkg/run.sh - Runs it.\n", self.text)
        self.assertTrue(self.text.startswith(codemap.HEADER))


class CodeMapFolding(GitIsolatedCase):
    """D-115: each configured test root is one summary line; harnesses and *_test.* / *.test.*
    files are listed by path only."""

    FILES = {
        "tests/test_a.py": '"""A."""\n\ndef a():\n    """Hidden."""\n',
        "tests/helper.py": '"""Helps."""\n\ndef util(y):\n    """Utility."""\n',
        "tests/sub/data.json": "{}\n",
        "cases/test_c.py": '"""C."""\n',
        "pkg/loop_harness.py": '"""Harness."""\n\ndef make():\n    """Makes."""\n',
        "pkg/thing_test.go": "// Thing tests.\npackage pkg\n",
        "web/app.test.js": "// App tests.\n",
        "pkg/mod.py": '"""Mod."""\n\ndef public(a):\n    """Shown."""\n',
    }

    def setUp(self):
        super().setUp()
        self.tree = tempfile.mkdtemp(prefix="codemap-")
        self.addCleanup(shutil.rmtree, self.tree, True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.tree, check=True)
        for rel, text in self.FILES.items():
            path = os.path.join(self.tree, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        subprocess.run(["git", "add", "-A"], cwd=self.tree, check=True)

    def test_each_test_root_is_one_line(self):
        text = codemap.build(self.tree, roots=("tests", "cases"))
        self.assertIn("## cases/ - test root: 1 file, not listed\n", text)
        self.assertIn("## tests/ - test root: 3 files, not listed\n", text)
        for gone in ("tests/test_a.py", "tests/helper.py", "Utility", "cases/test_c.py", "data.json"):
            self.assertNotIn(gone, text)
        self.assertIn("## pkg/mod.py - Mod.\n- `public(a)` Shown.\n", text)

    def test_harness_and_test_named_files_are_listed_by_path_only(self):
        text = codemap.build(self.tree, roots=("tests", "cases"))
        self.assertIn("## pkg/loop_harness.py\n\n", text)
        self.assertIn("## pkg/thing_test.go\n\n", text)
        self.assertIn("## web/app.test.js\n", text)
        for gone in ("Harness", "make()", "Thing tests", "App tests"):
            self.assertNotIn(gone, text)

    def test_roots_come_from_tests_unittest_roots_folders_only(self):
        cfg = mock.Mock(raw={"tests": {"unittest": {"roots": ["tests/", "./", "src/**/test_*.py", "cases"]}}})
        self.assertEqual(codemap.test_roots(cfg), ("tests", "cases"))
        self.assertEqual(codemap.test_roots(mock.Mock(raw={})), ())

    def test_for_run_writes_the_map_into_the_run_dir_and_names_it(self):
        run_dir = tempfile.mkdtemp(prefix="codemap-run-")
        self.addCleanup(shutil.rmtree, run_dir, True)
        cfg = mock.Mock(raw={"tests": {"unittest": {"roots": ["tests"]}}}, code_map=True)
        line = codemap.for_run(cfg, self.tree, run_dir)
        self.assertEqual(line, os.path.join(run_dir, "code-map.md"))
        with open(line) as fh:
            self.assertIn("## tests/ - test root: 3 files, not listed", fh.read())

    def test_for_run_on_a_tree_that_is_not_a_checkout_names_why(self):
        run_dir = tempfile.mkdtemp(prefix="codemap-run-")
        self.addCleanup(shutil.rmtree, run_dir, True)
        line = codemap.for_run(mock.Mock(raw={}, code_map=True), os.path.join(run_dir, "gone"), run_dir)
        self.assertTrue(line.startswith("unavailable (it could not be built: "), line)
        self.assertFalse(os.path.exists(os.path.join(run_dir, "code-map.md")))
        self.assertIn("devloop.code_map is false", codemap.for_run(mock.Mock(code_map=False), self.tree, run_dir))
