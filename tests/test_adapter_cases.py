"""Built-in unittest adapter (`scripts/adapter-unittest.py`): result.json schema 1 cases.

Oracle: docs/design/project-runnable-entries.md section 4 ("The five commands" table,
"result.json (schema 1)" field table, "Built-in unittest adapter") and ticket #161's
objective. Expected values are computed from fixture sources written here (marker
comments locate the line numbers), never from a previous adapter run.

Each case builds a throwaway project under a tempdir (AC_ROOT == AC_CODE_ROOT) and runs
the adapter as a child process with `subprocess.run(timeout=...)`.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_harness import AC_HOME, SCRIPTS  # noqa: E402


class AdapterResultCases(unittest.TestCase):
    """Two roots (T's shape), helper-frame file/line, and ids set == ids passed."""

    TIMEOUT = 120
    ROW_KEYS = {"id", "status", "message", "exception", "file", "line", "seconds", "traceback"}

    FX = textwrap.dedent('''\
        import os
        import sys
        import unittest

        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
        import fxhelp


        def check_local(x):
            assert x == 2, "local helper"  # MARK-LOCAL-ASSERT


        class T(unittest.TestCase):
            def test_pass(self):
                self.assertTrue(True)

            def test_local_helper(self):
                check_local(1)  # MARK-LOCAL-CALL

            def test_lib_helper(self):
                fxhelp.check(1)  # MARK-LIB-CALL

            def test_multiline(self):
                self.fail("line one\\nline two")
        ''')

    LIB = textwrap.dedent('''\
        def check(x):
            assert x == 2, "lib helper"  # MARK-LIB-ASSERT
        ''')

    DEMO = textwrap.dedent('''\
        import unittest


        class T(unittest.TestCase):
            def test_x(self):
                self.assertEqual(1, 1)
        ''')

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="adapter-cases-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self._write("board/config.json", json.dumps(
            {"tests": {"adapter": "unittest",
                       "unittest": {"roots": ["tests", "demo/tests"]}}}))
        self._write("tests/test_fx.py", self.FX)
        self._write("lib/fxhelp.py", self.LIB)
        self._write("demo/tests/test_demo.py", self.DEMO)
        # Same content, name outside the pattern: reachable by `run <id>`, not by `full`.
        self._write("demo/tests/demo_mod.py", self.DEMO)

    def _write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def _line(self, source, marker):
        hits = [n for n, text in enumerate(source.splitlines(), 1) if marker in text]
        self.assertEqual(len(hits), 1, marker)
        return hits[0]

    def _script(self):
        script = os.path.join(SCRIPTS, "adapter-unittest.py")
        # python3 on a missing file exits 2 too: without this, the rc-2 cases are green on nothing
        self.assertTrue(os.path.isfile(script), script)
        return script

    def _adapter(self, *argv, out="out"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AC_")}
        out_dir = os.path.join(self.root, out)
        os.makedirs(out_dir, exist_ok=True)
        env.update({"AC_HOME": AC_HOME, "AC_ROOT": self.root, "AC_CODE_ROOT": self.root,
                    "AC_TEST_OUT": out_dir, "AC_TEST_MODE": "branch",
                    "AC_TICKET": "", "AC_RUN_ID": "", "AC_TEST_TIMEOUT": "100"})
        proc = subprocess.run(
            [sys.executable, self._script()] + list(argv),
            cwd=self.root, env=env, capture_output=True, text=True, timeout=self.TIMEOUT)
        path = os.path.join(out_dir, "result.json")
        result = None
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                result = json.load(handle)
        return proc, result, out_dir

    def _rows(self, proc, result):
        detail = "rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
        self.assertIsNotNone(result, "no result.json\n" + detail)
        self.assertEqual(result.get("schema"), 1, detail)
        rows = {}
        for row in result["ids"]:
            self.assertEqual(set(row) & self.ROW_KEYS, self.ROW_KEYS, row)
            self.assertNotIn(row["id"], rows, "duplicate id row")
            rows[row["id"]] = row
        return rows

    def test_full_discovers_both_roots(self):
        proc, result, out_dir = self._adapter("full")
        rows = self._rows(proc, result)
        self.assertEqual(result["command"], "full")
        expected = {"test_fx.T.test_pass", "test_fx.T.test_local_helper",
                    "test_fx.T.test_lib_helper", "test_fx.T.test_multiline",
                    "test_demo.T.test_x"}
        self.assertEqual(set(rows), expected)
        self.assertEqual(rows["test_demo.T.test_x"]["status"], "pass")
        self.assertEqual(proc.returncode, 1)  # fixture has fails
        self.assertEqual(result["environment_suspect"], [])
        self.assertIsInstance(result["log"], str)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, result["log"])), result["log"])

    def test_run_id_in_second_root(self):
        proc, result, _ = self._adapter("run", "demo_mod.T.test_x")
        rows = self._rows(proc, result)
        self.assertEqual(result["command"], "run")
        self.assertEqual(set(rows), {"demo_mod.T.test_x"})
        self.assertEqual(rows["demo_mod.T.test_x"]["status"], "pass")
        self.assertEqual(proc.returncode, 0)

    def test_fail_in_helper_reports_test_file_frame(self):
        ids = ["test_fx.T.test_local_helper", "test_fx.T.test_lib_helper"]
        proc, result, _ = self._adapter("run", *ids)
        rows = self._rows(proc, result)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(set(rows), set(ids))
        local = rows["test_fx.T.test_local_helper"]
        self.assertEqual(local["status"], "fail")
        self.assertEqual(local["exception"], "AssertionError")
        self.assertEqual(local["file"], "tests/test_fx.py")
        # innermost frame inside the test file: the helper's assert, not the call site
        self.assertEqual(local["line"], self._line(self.FX, "MARK-LOCAL-ASSERT"))
        self.assertTrue(local["traceback"])
        lib = rows["test_fx.T.test_lib_helper"]
        self.assertEqual(lib["status"], "fail")
        # lib/ is outside the roots: the innermost test-file frame is the call in the test
        self.assertEqual(lib["file"], "tests/test_fx.py")
        self.assertEqual(lib["line"], self._line(self.FX, "MARK-LIB-CALL"))
        self.assertIn("lib/fxhelp.py", lib["traceback"])

    def test_message_is_first_line_only(self):
        proc, result, _ = self._adapter("run", "test_fx.T.test_multiline")
        row = self._rows(proc, result)["test_fx.T.test_multiline"]
        self.assertEqual(row["status"], "fail")
        self.assertNotIn("\n", row["message"])
        self.assertIn("line one", row["message"])
        self.assertNotIn("line two", row["message"])
        self.assertIn("line two", row["traceback"])

    def test_unknown_ids_get_error_rows(self):
        ids = ["test_fx.T.test_pass", "test_fx.T.test_does_not_exist", "test_nomod_zzz.T.test_x"]
        proc, result, _ = self._adapter("run", *ids)
        rows = self._rows(proc, result)
        self.assertEqual(set(rows), set(ids), "result ids must equal the ids passed")
        self.assertEqual(rows["test_fx.T.test_pass"]["status"], "pass")
        for bad in ids[1:]:
            self.assertEqual(rows[bad]["status"], "error", bad)
            self.assertTrue(rows[bad]["message"], bad)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(result["environment_suspect"], [])


class T206Acceptance(unittest.TestCase):
    """#206 test plan V1-V14: `tests.adapter: "junit"` and scripts/adapter-junit.py.

    Expected values come from the ticket's acceptance items and the fixture reports below
    (node 22.23.5 junit shapes, measured and trimmed; SUITEFILE and ROOTSUITE synthetic),
    never from an adapter run. The fake runner writes reports[$AC_JUNIT_FILE] to $AC_JUNIT_XML.
    """

    TIMEOUT = 120
    ROW_KEYS = {"id", "status", "message", "exception", "file", "line", "seconds", "traceback"}
    RESULT_KEYS = {"schema", "command", "ac_test_mode", "started", "seconds", "ids",
                   "environment_suspect", "log"}

    TREE = (
        '<testsuites><testsuite name="Tree" time="0.002771" tests="3">'
        '<testcase name="adds a node" time="0.000504" classname="test"/>'
        '<testcase name="returns 1.5 for x" time="0.000591" classname="test" failure="one is not two">'
        '<failure type="testCodeFailure" message="one is not two">AssertionError [ERR_ASSERTION]: one is not two\n'
        '    at TestContext (test/tree.test.mjs:5:44)</failure></testcase>'
        '<testsuite name="inner" time="0.001055"><testcase name="deep" time="0.000909" classname="test">'
        '<skipped type="skipped" message="no engine"/></testcase></testsuite></testsuite>'
        '<testcase name="top level" time="0.000077" classname="test"/>'
        '<testcase name="later" time="0.000108" classname="test"><skipped type="todo" message="true"/></testcase>'
        '</testsuites>')
    B = ('<testsuites><testcase name="top level" time="0.000443" classname="test">'
         '<failure type="testCodeFailure" message="boom">Error: boom</failure></testcase></testsuites>')
    NOMATCH = ('<testsuites><testcase name="test/tree.test.mjs" time="0.034955" classname="test"/>'
               '</testsuites>')
    BROKEN = ('<testsuites><testcase name="test/broken.test.mjs" time="0.029909" classname="test">'
              '<failure type="testCodeFailure" message="test failed">[Error: test failed] '
              "{ code: 'ERR_TEST_FAILURE' }</failure></testcase></testsuites>")
    SUITEFILE = (
        '<testsuites><testsuite name="login.spec.ts"><testcase name="logs in" classname="login.spec.ts" time="1.5"/>'
        '</testsuite><testsuite name="login.spec.ts"><testcase name="logs in" classname="login.spec.ts" time="1.7">'
        '<failure message="timeout 5000ms">TimeoutError: timeout 5000ms</failure></testcase></testsuite>'
        '<testsuite name="e2e/login.spec.ts"><testcase name="logs out" time="0.2"/></testsuite>'
        '<testsuite name="in.spec.ts"><testcase name="x"/></testsuite></testsuites>')
    ROOTSUITE = (
        '<testsuite name="pytest"><testcase classname="tests.test_x" name="test_one" time="0.1" line="7"/>'
        '<testcase classname="tests.test_x" name="test_err" line="x">'
        '<error type="ValueError" message="boom&#10;second line">Traceback text</error></testcase>'
        '<testcase name="bare"><skipped/></testcase>'
        '<testcase name="both"><error message="e"/><failure message="f"/></testcase>'
        '<testcase name="textonly"><failure>first line&#10;second</failure></testcase></testsuite>')

    FAKE = textwrap.dedent('''\
        import json
        import os
        import sys

        here = os.path.dirname(os.path.abspath(__file__))
        name, xml = os.environ.get("AC_JUNIT_FILE", ""), os.environ.get("AC_JUNIT_XML", "")
        with open(os.path.join(here, "calls.txt"), "a", encoding="utf-8") as handle:
            handle.write(name + "\\n")
        with open(os.path.join(here, "env.txt"), "a", encoding="utf-8") as handle:
            handle.write(xml + "\\n")
        with open(os.path.join(here, "reports.json"), encoding="utf-8") as handle:
            reports = json.load(handle)
        if name in reports:
            with open(xml, "w", encoding="utf-8") as handle:
                handle.write(reports[name])
        sys.exit(1)
        ''')

    NODE_SRC = (
        "import { test, describe } from 'node:test';\n"
        "import assert from 'node:assert';\n"
        "describe('Tree', () => {\n"
        "  test('adds a node', () => { assert.equal(1, 1); });\n"
        "  test('returns 1.5 for x', () => { assert.equal(1, 2, 'one is not two'); });\n"
        "  describe('inner', () => { test('deep', (t) => { t.skip('no engine'); }); });\n"
        "});\n"
        "test('top level', () => {});\n"
        "test.todo('later');\n")

    TREE_IDS = ["test/tree.test.mjs.Tree.adds a node", "test/tree.test.mjs.Tree.returns 1.5 for x",
                "test/tree.test.mjs.Tree.inner.deep", "test/tree.test.mjs.top level",
                "test/tree.test.mjs.later"]
    ADDS = "test/tree.test.mjs.Tree.adds a node"

    # ---------------------------------------------------------------- helpers

    def _project(self, files, junit=None, reports=None, test_files=(), config=None):
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="t206-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        code, fake = os.path.join(tmp, "code"), os.path.join(tmp, "fake")
        os.makedirs(os.path.join(code, "board"))
        os.makedirs(fake)
        with open(os.path.join(fake, "fake_junit.py"), "w", encoding="utf-8") as handle:
            handle.write(self.FAKE)
        self._reports(tmp, reports or {})
        if config is None:
            conf = {"files": files, "command": "python3 %s" % os.path.join(fake, "fake_junit.py")}
            conf.update(junit or {})
            config = {"tests": {"adapter": "junit", "junit": conf}}
        with open(os.path.join(code, "board", "config.json"), "w", encoding="utf-8") as handle:
            json.dump(config, handle)
        for rel in test_files:
            path = os.path.join(code, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("// fixture %s\n" % rel)
        return tmp

    def _reports(self, tmp, reports):
        with open(os.path.join(tmp, "fake", "reports.json"), "w", encoding="utf-8") as handle:
            json.dump(reports, handle)

    def _script(self, name):
        script = os.path.join(SCRIPTS, name)
        # python3 on a missing file exits 2 too: without this the rc-2 cases are green on nothing
        self.assertTrue(os.path.isfile(script), script)
        return script

    def _call(self, tmp, script, *argv, out="out"):
        code = os.path.join(tmp, "code")
        out_dir = os.path.join(tmp, out)
        os.makedirs(out_dir, exist_ok=True)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("AC_") and not k.startswith("DEVLOOP_")}
        env.update({"AC_ROOT": code, "AC_CODE_ROOT": code, "AC_TEST_OUT": out_dir,
                    "AC_TEST_MODE": "branch"})
        proc = subprocess.run(["python3", self._script(script)] + list(argv), cwd=code, env=env,
                              capture_output=True, text=True, timeout=self.TIMEOUT)
        path = os.path.join(out_dir, "result.json")
        result = None
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                result = json.load(handle)
        return proc, result, out_dir

    def _adapter(self, tmp, *argv, out="out"):
        return self._call(tmp, "adapter-junit.py", *argv, out=out)

    def _testiface(self, tmp, *argv, out="out"):
        return self._call(tmp, "testiface.py", *argv, out=out)

    def _detail(self, proc):
        return "rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])

    def _rows(self, proc, result, rc):
        detail = self._detail(proc)
        self.assertEqual(proc.returncode, rc, detail)
        self.assertIsNotNone(result, "no result.json\n" + detail)
        self.assertEqual(result.get("schema"), 1, detail)
        rows = {}
        for row in result["ids"]:
            self.assertNotIn(row["id"], rows, "duplicate id row %r" % row["id"])
            rows[row["id"]] = row
        return rows

    def _refused(self, proc, result, needle):
        detail = self._detail(proc)
        self.assertIn(needle, proc.stderr, detail)
        self.assertEqual(proc.returncode, 2, detail)
        self.assertIsNone(result, "result.json written on a refusal\n" + detail)

    def _lines(self, tmp, name):
        path = os.path.join(tmp, "fake", name)
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as handle:
            return handle.read().splitlines()

    def _tree_project(self, **kw):
        return self._project(["test/*.test.mjs"],
                             reports={"test/tree.test.mjs": self.TREE, "test/b.test.mjs": self.B},
                             test_files=["test/tree.test.mjs", "test/b.test.mjs"], **kw)

    def _check(self, row, **fields):
        for key, want in fields.items():
            self.assertEqual(row[key], want, "%s.%s" % (row["id"], key))

    # ---------------------------------------------------------------- cases

    def test_v1_testiface_junit_builtin_run_and_full(self):
        tmp = self._tree_project()
        proc, result, _ = self._testiface(tmp, "run", self.ADDS)
        rows = self._rows(proc, result, 0)
        self.assertEqual([r["id"] for r in result["ids"]], [self.ADDS])
        self.assertEqual(rows[self.ADDS]["status"], "pass")
        self.assertEqual(self._lines(tmp, "calls.txt"), ["test/tree.test.mjs"])
        proc, result, _ = self._testiface(tmp, "full", out="out-full")
        rows = self._rows(proc, result, 1)
        self.assertEqual(set(rows), set(self.TREE_IDS) | {"test/b.test.mjs.top level"})

    def test_v2_unknown_adapter_refused(self):
        tmp = self._project(None, config={"tests": {"adapter": "pytest"}})
        proc, result, _ = self._testiface(tmp, "run", "x")
        self._refused(proc, result, 'testiface: tests.adapter "pytest" has no built-in run '
                                   '(built-ins: unittest, junit); declare tests.run')
        proc, result, _ = self._testiface(tmp, "full", out="out-full")
        self._refused(proc, result, 'testiface: tests.adapter "pytest" has no built-in full '
                                   '(built-ins: unittest, junit); declare tests.full')

    def test_v3_files_sorted_deduplicated_env_and_log(self):
        tmp = self._project(["test/*.test.mjs", "test/tree.*"],
                            reports={"test/tree.test.mjs": self.TREE, "test/b.test.mjs": self.B},
                            test_files=["test/tree.test.mjs", "test/b.test.mjs"])
        proc, result, out = self._adapter(tmp, "full")
        self._rows(proc, result, 1)
        self.assertEqual(self._lines(tmp, "calls.txt"), ["test/b.test.mjs", "test/tree.test.mjs"])
        self.assertEqual(self._lines(tmp, "env.txt"),
                         [os.path.join(out, "junit", "1.xml"), os.path.join(out, "junit", "2.xml")])
        with open(os.path.join(out, "full.log"), encoding="utf-8") as handle:
            log = handle.read().splitlines()
        self.assertIn("==== test/b.test.mjs", log)
        self.assertIn("==== test/tree.test.mjs", log)

    def test_v4_fixed_report_path_removed_before_run(self):
        tmp = self._project(["test/*.test.mjs"], junit={"report": "out/junit.xml"},
                            reports={"test/b.test.mjs": self.B},
                            test_files=["test/tree.test.mjs", "test/b.test.mjs"])
        code = os.path.join(tmp, "code")
        report = os.path.join(code, "out", "junit.xml")
        os.makedirs(os.path.dirname(report))
        with open(report, "w", encoding="utf-8") as handle:
            handle.write('<testsuites><testcase name="stale"/></testsuites>')
        proc, result, _ = self._adapter(tmp, "run", "test/tree.test.mjs")
        self._refused(proc, result, "adapter-junit: test/tree.test.mjs: the command wrote no junit "
                                   "report at %s (rc 1)" % report)
        self.assertEqual(self._lines(tmp, "env.txt"), [report])
        self._reports(tmp, {"test/tree.test.mjs": self.TREE})
        proc, result, _ = self._adapter(tmp, "run", self.ADDS, out="out2")
        rows = self._rows(proc, result, 0)
        self.assertEqual(set(rows), {self.ADDS})

    def test_v5_missing_or_broken_report_exits_2(self):
        tmp = self._project(["test/*.test.mjs"], reports={"test/tree.test.mjs": self.TREE},
                            test_files=["test/c.test.mjs", "test/tree.test.mjs"])
        proc, result, out = self._adapter(tmp, "full")
        self._refused(proc, result, "adapter-junit: test/c.test.mjs: the command wrote no junit "
                                   "report at %s (rc 1)" % os.path.join(out, "junit", "1.xml"))
        self.assertEqual(self._lines(tmp, "calls.txt"), ["test/c.test.mjs"])
        tmp = self._project(["test/*.test.mjs"], reports={"test/tree.test.mjs": "<testsuites><testcase"},
                            test_files=["test/tree.test.mjs"])
        proc, result, _ = self._adapter(tmp, "full")
        self._refused(proc, result, "adapter-junit: test/tree.test.mjs: ")
        hits = [line for line in proc.stderr.splitlines()
                if line.startswith("adapter-junit: test/tree.test.mjs: ") and " is not junit XML" in line]
        self.assertTrue(hits, proc.stderr)

    def test_v6_node_shapes_rows(self):
        tmp = self._project(["test/tree.test.mjs"], reports={"test/tree.test.mjs": self.TREE},
                            test_files=["test/tree.test.mjs"])
        proc, result, _ = self._adapter(tmp, "full")
        rows = self._rows(proc, result, 1)
        self.assertEqual(set(rows), set(self.TREE_IDS))
        f = "test/tree.test.mjs"
        self._check(rows[self.ADDS], status="pass", message=None, exception=None, traceback=None,
                   file=f, line=None, seconds=0.000504)
        fail = rows["test/tree.test.mjs.Tree.returns 1.5 for x"]
        self._check(fail, status="fail", message="one is not two", exception="testCodeFailure",
                   file=f, seconds=0.000591)
        self.assertTrue(fail["traceback"].startswith("AssertionError [ERR_ASSERTION]: one is not two"),
                        fail["traceback"])
        self._check(rows["test/tree.test.mjs.Tree.inner.deep"], status="skip", message="no engine",
                   exception=None)
        self._check(rows["test/tree.test.mjs.top level"], status="pass")
        self._check(rows["test/tree.test.mjs.later"], status="skip", message="true")

    def test_v7_suite_names_merge_and_root_suite(self):
        tmp = self._project(["e2e/login.spec.ts"], reports={"e2e/login.spec.ts": self.SUITEFILE},
                            test_files=["e2e/login.spec.ts"])
        proc, result, _ = self._adapter(tmp, "full")
        rows = self._rows(proc, result, 1)
        self.assertEqual(set(rows), {"e2e/login.spec.ts.logs in", "e2e/login.spec.ts.logs out",
                                     "e2e/login.spec.ts.in.spec.ts.x"})
        self._check(rows["e2e/login.spec.ts.logs in"], status="fail", message="timeout 5000ms",
                   exception=None, seconds=1.7)
        self._check(rows["e2e/login.spec.ts.logs out"], status="pass")
        self._check(rows["e2e/login.spec.ts.in.spec.ts.x"], status="pass")

        tmp = self._project(["tests/test_x.py"], reports={"tests/test_x.py": self.ROOTSUITE},
                            test_files=["tests/test_x.py"])
        proc, result, _ = self._adapter(tmp, "full")
        rows = self._rows(proc, result, 1)
        p = "tests/test_x.py."
        self.assertEqual(set(rows), {p + n for n in ("test_one", "test_err", "bare", "both", "textonly")})
        self._check(rows[p + "test_one"], status="pass", line=7, seconds=0.1)
        self._check(rows[p + "test_err"], status="error", message="boom", exception="ValueError",
                   traceback="Traceback text", line=None, seconds=None)
        self._check(rows[p + "bare"], status="error", message="skip without reason")
        self._check(rows[p + "both"], status="error", message="e")
        self._check(rows[p + "textonly"], status="fail", message="first line",
                   traceback="first line\nsecond")

    def test_v8_run_keeps_only_asked_rows(self):
        tmp = self._tree_project()
        proc, result, _ = self._adapter(tmp, "run", self.ADDS)
        self.assertEqual(set(self._rows(proc, result, 0)), {self.ADDS})
        proc, result, _ = self._adapter(tmp, "run", "test/tree.test.mjs.Tree", out="out2")
        self.assertEqual(set(self._rows(proc, result, 1)), set(self.TREE_IDS[:3]))

    def test_v9_asked_id_not_in_report(self):
        tmp = self._project(["test/*.test.mjs"], reports={"test/tree.test.mjs": self.NOMATCH},
                            test_files=["test/tree.test.mjs"])
        for name, call in (("adapter", self._adapter), ("testiface", self._testiface)):
            with self.subTest(via=name):
                proc, result, _ = call(tmp, "run", self.ADDS, out="out-" + name)
                rows = self._rows(proc, result, 1)
                self.assertEqual(set(rows), {self.ADDS})
                self.assertNotIn("test/tree.test.mjs", rows)
                self._check(rows[self.ADDS], status="error",
                           message="not in the junit report of test/tree.test.mjs")

    def test_v10_file_did_not_load(self):
        tmp = self._project(["test/broken.test.mjs"], reports={"test/broken.test.mjs": self.BROKEN},
                            test_files=["test/broken.test.mjs"])
        proc, result, _ = self._adapter(tmp, "run", "test/broken.test.mjs.Suite.case")
        rows = self._rows(proc, result, 1)
        self.assertEqual(set(rows), {"test/broken.test.mjs.Suite.case"})
        self._check(rows["test/broken.test.mjs.Suite.case"], status="error",
                   message="test/broken.test.mjs did not run: test failed", exception="testCodeFailure")
        proc, result, _ = self._adapter(tmp, "run", "test/broken.test.mjs", out="out2")
        rows = self._rows(proc, result, 1)
        self.assertEqual(set(rows), {"test/broken.test.mjs"})
        self._check(rows["test/broken.test.mjs"], status="fail", message="test failed")

    def test_v11_longest_file_and_no_file(self):
        inner = "test/a.test.mjs.d/b.test.mjs"
        tmp = self._project(["test/**/*.test.mjs"],
                            reports={inner: '<testsuites><testcase name="x"/></testsuites>'},
                            test_files=["test/a.test.mjs", inner])
        proc, result, _ = self._adapter(tmp, "run", inner + ".x")
        rows = self._rows(proc, result, 0)
        self.assertEqual(set(rows), {inner + ".x"})
        self._check(rows[inner + ".x"], status="pass")
        self.assertEqual(self._lines(tmp, "calls.txt"), [inner])
        tmp = self._project(["test/**/*.test.mjs"],
                            reports={inner: '<testsuites><testcase name="x"/></testsuites>'},
                            test_files=["test/a.test.mjs", inner])
        proc, result, _ = self._adapter(tmp, "run", "lib/x.mjs.case")
        rows = self._rows(proc, result, 1)
        self.assertEqual(set(rows), {"lib/x.mjs.case"})
        self._check(rows["lib/x.mjs.case"], status="error",
                   message="no file of tests.junit.files starts this id", file=None)
        self.assertIsNone(self._lines(tmp, "calls.txt"))

    def test_v12_files_run_in_id_order(self):
        tmp = self._tree_project()
        proc, result, _ = self._adapter(tmp, "run", "test/tree.test.mjs.top level", "test/b.test.mjs.top level")
        rows = self._rows(proc, result, 1)
        self.assertEqual(self._lines(tmp, "calls.txt"), ["test/tree.test.mjs", "test/b.test.mjs"])
        self.assertEqual(set(rows), {"test/tree.test.mjs.top level", "test/b.test.mjs.top level"})
        self._check(rows["test/tree.test.mjs.top level"], status="pass")
        self._check(rows["test/b.test.mjs.top level"], status="fail")

    def test_v13_result_shape(self):
        tmp = self._tree_project()
        proc, result, _ = self._adapter(tmp, "run", self.ADDS)
        rows = self._rows(proc, result, 0)
        self.assertEqual(set(result), self.RESULT_KEYS)
        for row in rows.values():
            self.assertEqual(set(row), self.ROW_KEYS)
        self.assertEqual(result["schema"], 1)
        self.assertEqual(result["command"], "run")
        self.assertEqual(result["ac_test_mode"], "branch")
        self.assertEqual(result["environment_suspect"], [])
        self.assertEqual(result["log"], "run.log")

    @unittest.skipUnless(shutil.which("node"), "node not on PATH")
    def test_v14_node_test_end_to_end(self):
        command = ('node --test --test-reporter=junit --test-reporter-destination="$AC_JUNIT_XML" '
                   '"$AC_JUNIT_FILE"')
        tmp = self._project(None, config={"tests": {"adapter": "junit", "junit": {
            "files": ["test/**/*.test.mjs"], "command": command}}})
        path = os.path.join(tmp, "code", "test", "tree.test.mjs")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(self.NODE_SRC)
        proc, result, _ = self._testiface(tmp, "run", self.ADDS)
        rows = self._rows(proc, result, 0)
        self.assertEqual([r["id"] for r in result["ids"]], [self.ADDS])
        self._check(rows[self.ADDS], status="pass")
        proc, result, _ = self._testiface(tmp, "full", out="out-full")
        rows = self._rows(proc, result, 1)
        self.assertEqual(set(rows), set(self.TREE_IDS))
        self._check(rows[self.ADDS], status="pass")
        self._check(rows["test/tree.test.mjs.Tree.returns 1.5 for x"], status="fail", message="one is not two")
        self._check(rows["test/tree.test.mjs.Tree.inner.deep"], status="skip", message="no engine")
        self._check(rows["test/tree.test.mjs.top level"], status="pass")
        self._check(rows["test/tree.test.mjs.later"], status="skip")


class AdapterParallelCases(unittest.TestCase):
    """#169 test-plan arms the worker's tests/test_adapter_unittest.py does not cover.

    The A1-A4 arms live once, in the worker's Parallel / ProcessCount cases. Fixture modules
    are written under the tempdir; a fake cgroup v2 dir and meminfo there (AC_CGROUP_ROOT /
    AC_MEMINFO) keep memory from limiting N. Nothing under /sys is written.
    """

    TIMEOUT = 120
    MIB = 1024 * 1024

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="adapter-par-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.stamps = os.path.join(self.root, "stamps.txt")

    # ---------------------------------------------------------------- helpers

    def _write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def _peak(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "adapter_unittest_t169", os.path.join(SCRIPTS, "adapter-unittest.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(hasattr(module, "PER_PROCESS_PEAK_MIB"),
                        "adapter-unittest.py has no PER_PROCESS_PEAK_MIB")
        peak = module.PER_PROCESS_PEAK_MIB
        self.assertTrue(isinstance(peak, int) and peak > 0, peak)
        return peak

    def _config(self, parallel=None, serial=None):
        tests = {"adapter": "unittest", "unittest": {"roots": ["tests"]}}
        if parallel is not None:
            tests["parallel"] = parallel
        if serial is not None:
            tests["unittest"]["serial"] = serial
        self._write("board/config.json", json.dumps({"tests": tests}))

    def _cgroup(self, cpu="400000 100000", free_mib=None, mem_max=None, avail_kb=None):
        """Fake cgroup v2 dir + meminfo. `free_mib` -> memory.max - memory.current == free_mib MiB."""
        cg = os.path.join(self.root, "cg")
        os.makedirs(cg, exist_ok=True)
        if cpu is not None:
            self._write("cg/cpu.max", cpu + "\n")
        if free_mib is not None:
            current = 64 * self.MIB
            self._write("cg/memory.current", "%d\n" % current)
            self._write("cg/memory.max", "%d\n" % (current + int(free_mib * self.MIB)))
        elif mem_max is not None:
            self._write("cg/memory.max", mem_max + "\n")
            self._write("cg/memory.current", "%d\n" % (64 * self.MIB))
        if avail_kb is None:
            avail_kb = 1000 * 1024 * 1024        # 1000 GiB: never the limiter unless asked
        self._write("meminfo", "MemTotal:       %d kB\nMemFree:        %d kB\n"
                    "MemAvailable:   %d kB\n" % (avail_kb + 1024, avail_kb, avail_kb))
        return cg

    def _full(self, cg=None):
        import time
        env = {k: v for k, v in os.environ.items() if not k.startswith("AC_")}
        out_dir = os.path.join(self.root, "out")
        shutil.rmtree(out_dir, True)
        os.makedirs(out_dir)
        if os.path.exists(self.stamps):
            os.remove(self.stamps)
        env.update({"AC_HOME": AC_HOME, "AC_ROOT": self.root, "AC_CODE_ROOT": self.root,
                    "AC_TEST_OUT": out_dir, "AC_TEST_MODE": "full",
                    "AC_TICKET": "", "AC_RUN_ID": "", "AC_TEST_TIMEOUT": "100",
                    "AC_CGROUP_ROOT": cg or self._cgroup(free_mib=100 * self._peak()),
                    "AC_MEMINFO": os.path.join(self.root, "meminfo")})
        script = os.path.join(SCRIPTS, "adapter-unittest.py")
        self.assertTrue(os.path.isfile(script), script)
        clock = time.monotonic()
        proc = subprocess.run([sys.executable, script, "full"], cwd=self.root, env=env,
                              capture_output=True, text=True, timeout=self.TIMEOUT)
        wall = time.monotonic() - clock
        result = None
        path = os.path.join(out_dir, "result.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                result = json.load(handle)
        return proc, result, out_dir, wall

    def _detail(self, proc):
        return "rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout[-3000:],
                                                proc.stderr[-3000:])

    def _rows(self, proc, result):
        self.assertIsNotNone(result, "no result.json\n" + self._detail(proc))
        self.assertEqual(result.get("schema"), 1)
        rows = {}
        for row in result["ids"]:
            self.assertNotIn(row["id"], rows, "duplicate id row %s" % row["id"])
            rows[row["id"]] = row
        return rows

    def _log(self, out_dir, result):
        self.assertIsInstance(result.get("log"), str)
        path = os.path.join(out_dir, result["log"])
        self.assertTrue(os.path.isfile(path), path)
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()

    # ---------------------------------------------------------------- test plan: shared state

    def test_shared_state_red_is_not_hidden_under_parallel(self):
        """Two modules write one fixed path under the temp root; parallel=2 must show the clash."""
        self._config(parallel=2)
        shared = os.path.join(self.root, "shared.txt")
        for name in ("test_s1", "test_s2"):
            self._write("tests/%s.py" % name, textwrap.dedent('''\
                import time
                import unittest


                class T(unittest.TestCase):
                    def test_clash(self):
                        with open(%r, "w", encoding="utf-8") as handle:
                            handle.write(%r)
                        time.sleep(1.5)
                        with open(%r, encoding="utf-8") as handle:
                            self.assertEqual(handle.read(), %r)
                ''') % (shared, name, shared, name))
        proc, result, out_dir, _ = self._full()
        rows = self._rows(proc, result)
        self.assertEqual(set(rows), {"test_s1.T.test_clash", "test_s2.T.test_clash"})
        self.assertTrue({r["status"] for r in rows.values()} & {"fail", "error"},
                        "shared-state red hidden: %s" % rows)
        self.assertEqual(proc.returncode, 1, self._detail(proc))
        log = self._log(out_dir, result)
        self.assertEqual(len([l for l in log.splitlines() if l.startswith("Ran ")]), 2, log[-3000:])


class TestInterfaceReadme(unittest.TestCase):
    """The README's test interface section keeps its place and its id rules."""

    HEAD = "## Test interface (`tests.*`)"

    def _section(self):
        from control_harness import ROOT
        with open(os.path.join(ROOT, "devloop", "README.md"), encoding="utf-8") as f:
            lines = f.read().split("\n")
        self.assertEqual(lines.count(self.HEAD), 1)
        i = lines.index(self.HEAD)
        proj = lines.index("## Project settings (`board/config.json`, key `devloop`)")
        self.assertLess(proj, i)
        nxt = next(j for j in range(i + 1, len(lines)) if lines[j].startswith("## "))
        self.assertEqual(lines[nxt], "## Machine slots")
        return lines[i + 1:nxt]

    def test_first_paragraph_names_the_pieces(self):
        sec = self._section()
        while sec and not sec[0].strip():
            sec = sec[1:]
        para = []
        for line in sec:
            if not line.strip():
                break
            para.append(line)
        text = " ".join(para)
        for word in ("scripts/testiface.py", "tests.run", "tests.full", "result.json"):
            self.assertIn(word, text)

    def test_ids_text_states_the_rules(self):
        sec = self._section()
        self.assertIn("### Ids", sec)
        body = []
        for line in sec[sec.index("### Ids") + 1:]:
            if line.startswith("### ") or line.startswith("<!--"):
                break
            body.append(line)
        text = "\n".join(body)
        for word in ("tree.test.ts", "longest", "--test-name-pattern", "parent", "error"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
