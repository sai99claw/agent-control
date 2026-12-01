"""codemap.build: one line per file (path, module doc, top-level classes); test files by path only;
test roots folded (D-115)"""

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
        self.assertTrue(self.text.endswith("\ntests/test_a.py\n"))
        self.assertIn("\npkg/test_b.py\n", self.text)
        for gone in ("Alpha", "check", "run_it", "Beta", "tests/test_a.py -"):
            self.assertNotIn(gone, self.text)

    def test_one_line_per_file_with_module_doc_and_class_names_only(self):
        self.assertIn("\ntests/helper.py - Helps. [classes: Help]\n", self.text)
        self.assertIn("\npkg/mod.py - Mod.\n", self.text)
        for gone in ("Helper class", "go(", "Goes", "util", "Utility", "public", "Shown", "_private", "##"):
            self.assertNotIn(gone, self.text)
        body = self.text[len(codemap.HEADER):].strip().splitlines()
        self.assertEqual(body, ["pkg/mod.py - Mod.", "pkg/run.sh - Runs it.", "pkg/test_b.py",
                                "tests/helper.py - Helps. [classes: Help]", "tests/test_a.py"])

    def test_long_docstrings_are_cut_short(self):
        path = os.path.join(self.tree, "pkg/long.py")
        with open(path, "w") as fh:
            fh.write('"""%s"""\n' % ("word " * 60))
        subprocess.run(["git", "add", "-A"], cwd=self.tree, check=True)
        line = next(x for x in codemap.build(self.tree).splitlines() if x.startswith("pkg/long.py"))
        self.assertLessEqual(len(line), len("pkg/long.py - ") + 100)
        self.assertTrue(line.endswith("..."), line)

    def test_header_names_how_to_use_the_map(self):
        self.assertTrue(self.text.startswith(codemap.HEADER))
        self.assertIn("pick which files to open, then Grep/Read", codemap.HEADER)

    def test_agent_controls_own_map_stays_small(self):
        """The map of this repository, with its configured test roots, stays well under 15 KB (it was
        89 KB with every function's parameters)."""
        home = os.path.dirname(LOOP)
        cfg = mock.Mock(raw={"tests": {"unittest": {"roots": ["tests", "tests_devloop"]}}})
        text = codemap.build(home, roots=codemap.test_roots(cfg))
        self.assertLess(len(text.encode()), 15 * 1024, "%d bytes" % len(text.encode()))
        self.assertIn("\ndevloop/core/codemap.py - ", text)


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
        self.assertIn("\ncases/ - test root: 1 file, not listed\n", text)
        self.assertIn("\ntests/ - test root: 3 files, not listed\n", text)
        for gone in ("tests/test_a.py", "tests/helper.py", "Utility", "cases/test_c.py", "data.json"):
            self.assertNotIn(gone, text)
        self.assertIn("\npkg/mod.py - Mod.\n", text)

    def test_harness_and_test_named_files_are_listed_by_path_only(self):
        text = codemap.build(self.tree, roots=("tests", "cases"))
        self.assertIn("\npkg/loop_harness.py\n", text)
        self.assertIn("\npkg/thing_test.go\n", text)
        self.assertIn("\nweb/app.test.js\n", text)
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
            self.assertIn("\ntests/ - test root: 3 files, not listed\n", fh.read())

    def test_for_run_on_a_tree_that_is_not_a_checkout_names_why(self):
        run_dir = tempfile.mkdtemp(prefix="codemap-run-")
        self.addCleanup(shutil.rmtree, run_dir, True)
        line = codemap.for_run(mock.Mock(raw={}, code_map=True), os.path.join(run_dir, "gone"), run_dir)
        self.assertTrue(line.startswith("unavailable (it could not be built: "), line)
        self.assertFalse(os.path.exists(os.path.join(run_dir, "code-map.md")))
        self.assertIn("devloop.code_map is false", codemap.for_run(mock.Mock(code_map=False), self.tree, run_dir))
