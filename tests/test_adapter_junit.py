"""The junit adapter (`scripts/adapter-junit.py`) and `tests.adapter` in `scripts/testiface.py`:
the implementer's cases of ticket #206 (config refusals, the unchanged built-ins, the zero-row exit,
the helpers, and the README / docstring texts). The acceptance cases are the verifier's."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_harness import AC_HOME, SCRIPTS  # noqa: E402

README = os.path.join(AC_HOME, "devloop", "README.md")
TIMEOUT = 120

FAKE = textwrap.dedent('''\
    import json, os, sys
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "calls.txt"), "a") as h:
        h.write(os.environ["AC_JUNIT_FILE"] + "\\n")
    reports = json.load(open(os.path.join(here, "reports.json")))
    if os.environ["AC_JUNIT_FILE"] in reports:
        with open(os.environ["AC_JUNIT_XML"], "w") as h:
            h.write(reports[os.environ["AC_JUNIT_FILE"]])
    sys.exit(1)
    ''')

NODE_SOURCE = textwrap.dedent('''\
    import { test, describe } from 'node:test';
    import assert from 'node:assert';
    describe('Tree', () => {
      test('adds a node', () => { assert.equal(1, 1); });
      test('returns 1.5 for x', () => { assert.equal(1, 2, 'one is not two'); });
      describe('inner', () => { test('deep', (t) => { t.skip('no engine'); }); });
    });
    test('top level', () => {});
    test.todo('later');
    ''')


def load_adapter():
    spec = importlib.util.spec_from_file_location("adapter_junit", os.path.join(SCRIPTS, "adapter-junit.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_testiface():
    spec = importlib.util.spec_from_file_location("testiface_206", os.path.join(SCRIPTS, "testiface.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Project(unittest.TestCase):
    """A throwaway project: <tmp>/code (AC_ROOT = AC_CODE_ROOT), <tmp>/fake, a fresh out per call."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="adapter-junit-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.code = os.path.join(self.tmp, "code")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.code)
        os.makedirs(self.fake)
        self.write(os.path.join(self.fake, "fake_junit.py"), FAKE)
        self.reports({})
        self.outs = 0

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def config(self, tests):
        self.write(os.path.join(self.code, "board", "config.json"), json.dumps({"tests": tests}))

    def junit(self, files, **more):
        conf = {"files": files, "command": "python3 %s" % os.path.join(self.fake, "fake_junit.py")}
        conf.update(more)
        self.config({"adapter": "junit", "junit": conf})

    def reports(self, reports):
        self.write(os.path.join(self.fake, "reports.json"), json.dumps(reports))

    def touch(self, rel):
        self.write(os.path.join(self.code, rel), "")

    def call(self, script, *argv):
        self.outs += 1
        out = os.path.join(self.tmp, "out%d" % self.outs)
        os.makedirs(out)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("AC_") and not k.startswith("DEVLOOP_")}
        env.update({"AC_ROOT": self.code, "AC_CODE_ROOT": self.code, "AC_TEST_OUT": out,
                    "AC_TEST_MODE": "branch"})
        path = os.path.join(SCRIPTS, script)
        self.assertTrue(os.path.isfile(path), path)
        proc = subprocess.run([sys.executable, path] + list(argv), cwd=self.code, env=env,
                              capture_output=True, text=True, timeout=TIMEOUT)
        result = None
        if os.path.exists(os.path.join(out, "result.json")):
            with open(os.path.join(out, "result.json"), encoding="utf-8") as handle:
                result = json.load(handle)
        return proc, result

    def rows(self, result):
        self.assertIsNotNone(result, "no result.json")
        return {row["id"]: row for row in result["ids"]}


class ConfigRefusals(Project):
    """A3: every refusal line, exit 2, no result.json."""

    def refused(self, line, *argv):
        for command in (("run", "f.x"), ("full",)):
            proc, result = self.call("adapter-junit.py", *command)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIsNone(result)
            self.assertIn("adapter-junit: %s\n" % line, proc.stderr)

    def test_command_missing_or_blank(self):
        for junit in ({"files": ["*.t"]}, {"files": ["*.t"], "command": "  "},
                      {"files": ["*.t"], "command": 3}):
            self.config({"adapter": "junit", "junit": junit})
            self.refused("tests.junit.command is not set")
        self.config({"adapter": "junit"})
        self.refused("tests.junit.command is not set")

    def test_files_not_a_list_of_patterns(self):
        for files in (None, [], "*.t", [1], [""]):
            self.config({"adapter": "junit", "junit": {"files": files, "command": "true"}})
            self.refused("tests.junit.files must be a non-empty list of glob patterns")

    def test_report_not_a_path(self):
        for report in ("", "  ", 3, ["a"]):
            self.config({"adapter": "junit", "junit": {"files": ["*.t"], "command": "true",
                                                       "report": report}})
            self.refused("tests.junit.report must be a path or null")

    def test_no_out_and_no_ids(self):
        self.junit(["*.t"])
        proc, result = self.call("adapter-junit.py", "run")
        self.assertEqual(proc.returncode, 2)
        self.assertIsNone(result)
        env = {k: v for k, v in os.environ.items() if not k.startswith("AC_")}
        env.update({"AC_ROOT": self.code, "AC_CODE_ROOT": self.code})
        proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "adapter-junit.py"), "full"],
                              cwd=self.code, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("AC_TEST_OUT", proc.stderr)


class ZeroRows(Project):
    """A11: reports with no testcase at all exit 2 with no result.json."""

    def test_full_with_no_testcase(self):
        self.junit(["t/*.mjs"])
        self.touch("t/a.mjs")
        self.reports({"t/a.mjs": "<testsuites><testsuite name='x'/></testsuites>"})
        proc, result = self.call("adapter-junit.py", "full")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIsNone(result)
        self.assertIn("adapter-junit: no testcase in any junit report\n", proc.stderr)

    def test_full_with_no_file(self):
        self.junit(["t/*.mjs"])
        proc, result = self.call("adapter-junit.py", "full")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIsNone(result)
        self.assertIn("adapter-junit: tests.junit.files matched no file\n", proc.stderr)


class UnchangedBuiltins(Project):
    """A1's unchanged parts: unittest stays the default; a declared command wins under junit."""

    UNIT = textwrap.dedent('''\
        import unittest
        class T(unittest.TestCase):
            def test_x(self):
                pass
        ''')

    def test_absent_and_unittest_run_the_unittest_adapter(self):
        self.write(os.path.join(self.code, "tests", "test_demo.py"), self.UNIT)
        for tests in ({}, {"adapter": None}, {"adapter": "unittest"}):
            self.config(tests)
            proc, result = self.call("testiface.py", "run", "test_demo.T.test_x")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(list(self.rows(result)), ["test_demo.T.test_x"])

    def test_declared_run_and_full_win_under_junit(self):
        writer = ("python3 -c \"import json,os,sys; json.dump({'schema': 1, 'command': 'run', "
                  "'ids': [{'id': a, 'status': 'pass'} for a in sys.argv[1:]], "
                  "'environment_suspect': []}, open(os.path.join(os.environ['AC_TEST_OUT'], "
                  "'result.json'), 'w'))\"")
        self.config({"adapter": "junit", "run": writer, "full": writer + " all"})
        proc, result = self.call("testiface.py", "run", "declared.one")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(list(self.rows(result)), ["declared.one"])
        proc, result = self.call("testiface.py", "full")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(list(self.rows(result)), ["all"])
        self.config({"adapter": "pytest", "run": writer})
        proc, result = self.call("testiface.py", "run", "declared.two")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_command_string_table(self):
        mod = load_testiface()
        unit_run = 'python3 "$AC_HOME/scripts/adapter-unittest.py" run'
        junit_full = 'python3 "$AC_HOME/scripts/adapter-junit.py" full'
        self.assertEqual(mod.BUILTIN["run"], unit_run)
        self.assertIsNone(mod.BUILTIN["quick"])
        self.assertEqual(mod.command_string({}, "run"), (unit_run, False))
        self.assertEqual(mod.command_string({"adapter": "unittest"}, "run"), (unit_run, False))
        self.assertEqual(mod.command_string({"adapter": "junit"}, "full"), (junit_full, False))
        self.assertEqual(mod.command_string({"adapter": "junit", "full": " "}, "full"),
                         (junit_full, False))
        self.assertEqual(mod.command_string({"adapter": "junit", "run": "x"}, "run"), ("x", True))
        for command in ("preflight", "quick", "select", "regression"):
            self.assertEqual(mod.command_string({"adapter": "junit"}, command),
                             (mod.BUILTIN[command], False))
        for adapter in ("pytest", "", 3, ["junit"]):
            for command in ("run", "full"):
                cmd, declared = mod.command_string({"adapter": adapter}, command)
                self.assertIsNotNone(cmd)

    def test_unknown_adapter_line_is_json(self):
        self.config({"adapter": ""})
        proc, result = self.call("testiface.py", "full")
        self.assertEqual(proc.returncode, 2)
        self.assertIn('testiface: tests.adapter "" has no built-in full (built-ins: unittest, junit); '
                      'declare tests.full', proc.stderr)


class Helpers(unittest.TestCase):
    """owner (A10) and rows_of (A7-A9) on small reports."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_adapter()

    def rows(self, path, text):
        return {row["id"]: row for row in self.mod.rows_of(path, ET.fromstring(text))}

    def test_owner_is_the_longest_file(self):
        files = ["test/a.test.mjs", "test/a.test.mjs.d/b.test.mjs"]
        self.assertEqual(self.mod.owner("test/a.test.mjs.d/b.test.mjs.x", files), files[1])
        self.assertEqual(self.mod.owner("test/a.test.mjs.d", files), files[0])
        self.assertEqual(self.mod.owner("test/a.test.mjs", files), files[0])
        self.assertIsNone(self.mod.owner("test/a.test.mjsx", files))

    def test_suite_named_like_the_file_adds_nothing(self):
        rows = self.rows("a/b/c.ts", "<testsuites><testsuite name='b/c.ts'><testcase name='t1'/>"
                         "</testsuite><testsuite name='c.ts'><testsuite name='S'><testcase name='t2'/>"
                         "</testsuite></testsuite><testsuite name='/c.ts'><testcase name='t3'/>"
                         "</testsuite></testsuites>")
        self.assertEqual(set(rows), {"a/b/c.ts.t1", "a/b/c.ts.S.t2", "a/b/c.ts./c.ts.t3"})

    def test_file_row_only_at_the_root(self):
        rows = self.rows("f.mjs", "<testsuites><testcase name='f.mjs'/><testsuite name='S'>"
                         "<testcase name='f.mjs'/></testsuite></testsuites>")
        self.assertEqual(set(rows), {"f.mjs", "f.mjs.S.f.mjs"})

    def test_duplicates_take_the_worst_then_the_first(self):
        rows = self.rows("f", "<testsuite><testcase name='x' time='1'/><testcase name='x' time='2'>"
                         "<skipped message='m'/></testcase><testcase name='x' time='3'/>"
                         "<testcase name='y' time='1'><skipped message='a'/></testcase>"
                         "<testcase name='y' time='2'/><testcase name='y' time='4'/></testsuite>")
        self.assertEqual((rows["f.x"]["status"], rows["f.x"]["seconds"]), ("pass", 1.0))
        self.assertEqual((rows["f.y"]["status"], rows["f.y"]["seconds"]), ("pass", 2.0))

    def test_fields(self):
        rows = self.rows("f", "<testsuite><testcase name='a' line=' 3 ' time='nan'>"
                         "<failure message='  &#10;  m1  &#10;m2' type='E'>  tb  </failure></testcase>"
                         "<testcase name='b' line='-1' time='x'><skipped>  why &#10; </skipped></testcase>"
                         "<testcase name='c'><error/></testcase></testsuite>")
        self.assertEqual(rows["f.a"], {"id": "f.a", "status": "fail", "message": "m1", "exception": "E",
                                       "file": "f", "line": 3, "seconds": None, "traceback": "tb"})
        self.assertEqual(rows["f.b"], {"id": "f.b", "status": "skip", "message": "why", "exception": None,
                                       "file": "f", "line": None, "seconds": None, "traceback": "why"})
        self.assertEqual((rows["f.c"]["status"], rows["f.c"]["message"], rows["f.c"]["traceback"]),
                         ("error", None, None))


class RunAndFull(Project):
    """run keeps only the asked rows; full writes one report per file under out/junit."""

    REPORT = ("<testsuites><testsuite name='S'><testcase name='a'/><testcase name='b'>"
              "<failure message='no'/></testcase></testsuite></testsuites>")

    def test_run_keeps_only_the_asked_rows(self):
        self.junit(["t/*.mjs"])
        self.touch("t/x.mjs")
        self.reports({"t/x.mjs": self.REPORT})
        proc, result = self.call("adapter-junit.py", "run", "t/x.mjs.S.a", "t/x.mjs.S.gone", "t/x.mjs.S.a")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        rows = self.rows(result)
        self.assertEqual(set(rows), {"t/x.mjs.S.a", "t/x.mjs.S.gone"})
        self.assertEqual(rows["t/x.mjs.S.gone"]["message"], "not in the junit report of t/x.mjs")
        self.assertEqual(rows["t/x.mjs.S.gone"]["file"], "t/x.mjs")
        with open(os.path.join(self.fake, "calls.txt")) as handle:
            self.assertEqual(handle.read().splitlines(), ["t/x.mjs"])

    def test_glob_is_relative_to_the_code_root_and_skips_folders(self):
        self.junit(["t/**"])
        self.touch("t/x.mjs")
        self.touch("t/.hidden.mjs")
        os.makedirs(os.path.join(self.code, "t", "d"))
        self.reports({"t/x.mjs": self.REPORT})
        mod = load_adapter()
        self.assertEqual(mod.test_files(["t/**"], self.code), ["t/x.mjs"])
        proc, result = self.call("adapter-junit.py", "full")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(set(self.rows(result)), {"t/x.mjs.S.a", "t/x.mjs.S.b"})


class Docs(unittest.TestCase):
    """A14-A16: the README subsection, the porting bullet and testiface's docstring."""

    @classmethod
    def setUpClass(cls):
        with open(README, encoding="utf-8") as handle:
            cls.text = handle.read()

    def section(self):
        start = self.text.index("\n## Test interface (`tests.*`)\n")
        end = self.text.index("\n## ", start + 1)
        return self.text[start:end]

    def subsection(self):
        part = self.section()
        start = part.index("\n### Built-in adapters (`tests.adapter`)\n")
        end = part.find("\n### ", start + 1)
        return part[start:] if end < 0 else part[start:end]

    def example(self):
        blocks = re.findall(r"```json\n(.*?)\n```", self.subsection(), re.S)
        self.assertEqual(len(blocks), 1)
        return json.loads(blocks[0])

    def test_subsection_sits_after_ids(self):
        part = self.section()
        self.assertNotIn("<!-- test interface: junit adapter -->", self.text)
        self.assertLess(part.index("\n### Ids\n"), part.index("\n### Built-in adapters (`tests.adapter`)\n"))

    def test_subsection_names_the_keys_and_rules(self):
        flat = " ".join(self.subsection().split())
        for literal in ("`unittest` is the default", "`tests.unittest.roots`", "`base`", "`map`",
                        "`serial`", "`tests.junit.files` (required", "`tests.junit.command` (required",
                        "`AC_JUNIT_FILE`", "`AC_JUNIT_XML`", "`tests.junit.report` (default null",
                        "`test/tree.test.mjs.Tree.adds a node`", "longest file", "`error` row",
                        "once per file", "node 22.23.5", "No name filter", "`tests.run` / `tests.full`",
                        "`devloop.base_tests`", "`test/smoke.test.mjs`"):
            self.assertIn(literal, flat)

    def test_example_is_the_node_config(self):
        self.assertEqual(self.example(), {"tests": {"adapter": "junit", "junit": {
            "files": ["test/**/*.test.mjs"],
            "command": "node --test --test-reporter=junit --test-reporter-destination=\"$AC_JUNIT_XML\" "
                       "\"$AC_JUNIT_FILE\""}}})

    def test_porting_bullet_follows_quota(self):
        start = self.text.index("\n## Porting from project wrappers\n")
        part = self.text[start:self.text.index("\n## ", start + 1)]
        bullets = [line for line in part.splitlines() if line.startswith("- ")]
        names = [line.split(":")[0] for line in bullets]
        at = names.index("- Test adapters (junit)")
        self.assertEqual(names[at - 1], "- Quota and reset texts")
        self.assertEqual(names[at + 1], "- Accounts that need a human")
        whole = " ".join(part[part.index("- Test adapters (junit):"):].split("\n- ")[0].split())
        for literal in ("scripts/ac-tests.py", '`tests.adapter` to "junit"', "`tests.junit`",
                        "`tests.run` / `tests.full`", "`devloop.base_tests`", "rewritten"):
            self.assertIn(literal, whole)

    def test_docstring_table(self):
        doc = " ".join(load_testiface().__doc__.split())
        self.assertIn("run / full follow `tests.adapter` (unittest or junit)", doc)

    @unittest.skipUnless(shutil.which("node"), "node not on PATH")
    def test_example_runs_node(self):
        tmp = tempfile.mkdtemp(prefix="adapter-junit-node-")
        self.addCleanup(shutil.rmtree, tmp, True)
        code, out = os.path.join(tmp, "code"), os.path.join(tmp, "out")
        os.makedirs(os.path.join(code, "board"))
        os.makedirs(os.path.join(code, "test"))
        with open(os.path.join(code, "board", "config.json"), "w") as handle:
            json.dump(self.example(), handle)
        with open(os.path.join(code, "test", "tree.test.mjs"), "w") as handle:
            handle.write(NODE_SOURCE)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("AC_") and not k.startswith("DEVLOOP_")}
        env.update({"AC_ROOT": code, "AC_CODE_ROOT": code, "AC_TEST_OUT": out, "AC_TEST_MODE": "branch"})
        proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "testiface.py"), "full"],
                              cwd=code, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        with open(os.path.join(out, "result.json")) as handle:
            rows = {row["id"]: row["status"] for row in json.load(handle)["ids"]}
        self.assertEqual(rows, {"test/tree.test.mjs.Tree.adds a node": "pass",
                                "test/tree.test.mjs.Tree.returns 1.5 for x": "fail",
                                "test/tree.test.mjs.Tree.inner.deep": "skip",
                                "test/tree.test.mjs.top level": "pass",
                                "test/tree.test.mjs.later": "skip"})


if __name__ == "__main__":
    unittest.main()
