"""#230: `tests.shard_stall_seconds` - a shard of the parallel `full` whose run.log stops growing is
stopped with its stacks and becomes one error row, while the other shards go on.

Expected values are built from the ticket's text (the row, the message, the header, the stderr line)
and the fixture text below, never read back from an adapter run. The class is the test plan's
`ShardStall`, named `T230Acceptance` for the mark."""

import json
import os
import re
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_harness import ROOT  # noqa: E402
from test_adapter_unittest import ParallelFixture, TWO_GREEN, clean_env, load_adapter  # noqa: E402,F401


class T230Acceptance(ParallelFixture):
    """Items 1-6 and 9 of #230 (items 5's second half, 7 and 8 are the implementer's)."""

    STALL_HANG = '''import time, unittest


class T(unittest.TestCase):
    def test_a_ok(self):
        pass

    def test_b_hang(self):
        time.sleep(600)
'''
    STALL_SETUP = '''import time, unittest


def setUpModule():
    time.sleep(600)


class T(unittest.TestCase):
    def test_pass(self):
        pass
'''
    # The declared line lives only here; compare with assertTrue(a == b, label) so a failure
    # never prints it at the start of a line of the outer run's log.
    DECLARED_LINE = "ENVIRONMENT-" + "SUSPECT: emulator did not boot"
    STALL_DECLARED = '''import time, unittest


class T(unittest.TestCase):
    def test_declares_then_hangs(self):
        print(%r)
        time.sleep(600)
''' % DECLARED_LINE
    STACK_MARK = "most recent call first"
    LIMIT = 5
    REFUSAL = "tests.shard_stall_seconds must be null or an integer >= 1, got %r"

    def _read(self, *parts):
        with open(os.path.join(*parts), encoding="utf-8", errors="replace") as handle:
            return handle.read()

    def _console(self, k):
        return os.path.join(self.out, "shard-%d" % k, "console.txt")

    def _message(self, last, k):
        return ("stalled: run.log did not grow for %ds (tests.shard_stall_seconds); "
                "last test started: %s; stacks in %s" % (self.LIMIT, last, self._console(k)))

    def _stall_env(self):
        return self.env(AC_TEST_TIMEOUT="30", **self.cgroup)

    def test_stalled_shards_are_error_rows_and_the_others_merge(self):
        """Items 1-3, 6: S 5, limit 30. shard-2 (test_hang) stalls in test_b_hang after test_a_ok
        passed, shard-3 (test_hangmod) in setUpModule; shard-1 (test_a) passes. On the base both
        are stopped at 27 s as a time-limit problem (exit 2, no result.json)."""
        self.put("test_a.py", TWO_GREEN)
        self.put("test_hang.py", self.STALL_HANG)
        self.put("test_hangmod.py", self.STALL_SETUP)
        self.config(shard_stall_seconds=self.LIMIT)
        done, wall = self.full(env=self._stall_env())
        self.assertEqual(done.returncode, 1, done.stdout[-3000:] + done.stderr[-3000:])
        self.assertTrue(self.has_result(), "no merged result.json")
        data = self.result()
        self.assertEqual(len(data["ids"]), 4, [row["id"] for row in data["ids"]])
        self.assertEqual(self.rows(), {"test_a.T.test_one": "pass", "test_a.T.test_two": "pass",
                                       "test_hang": "error", "test_hangmod": "error"})
        self.assertEqual(data["environment_suspect"], [])
        rows = {row["id"]: row for row in data["ids"]}

        cases = {2: ("test_hang", "test_hang.T.test_b_hang", "in test_b_hang"),
                 3: ("test_hangmod", "none", "in setUpModule")}
        log_lines = self.merged_log().splitlines()
        out_lines = done.stdout.splitlines()
        for k, (module, last, frame) in cases.items():
            with self.subTest(shard=k):
                row = rows[module]
                console = self._read(self._console(k))
                expected = {"id": module, "status": "error", "message": self._message(last, k),
                            "exception": None, "file": None, "line": None}
                self.assertEqual({key: row.get(key) for key in expected}, expected)
                self.assertEqual(sorted(row), sorted(list(expected) + ["seconds", "traceback"]))
                self.assertIsInstance(row["seconds"], (int, float))
                self.assertGreaterEqual(row["seconds"], self.LIMIT)
                self.assertLess(row["seconds"], 20, "stopped at the time limit, not the stall")
                self.assertEqual(row["traceback"], console[-20000:],
                                 "traceback is not the shard's console.txt text")
                self.assertIn(self.STACK_MARK, row["traceback"])
                self.assertTrue(any(line.rstrip().endswith(frame)
                                    for line in row["traceback"].splitlines()),
                                "no line ending %r in the traceback" % frame)

                line = "adapter-unittest: shard %s (shard-%d): %s" % (module, k,
                                                                     self._message(last, k))
                self.assertEqual(out_lines.count(line), 1, "stdout lacks the line of shard-%d" % k)
                header = [i for i, text in enumerate(log_lines) if re.match(
                    r"^==== shard %d/3 %s: stalled, ([\d.]+) s, peak \S+ MiB ====$"
                    % (k, re.escape(module)), text)]
                self.assertEqual(len(header), 1, "no `stalled,` header for shard-%d" % k)
                header_s = float(re.search(r"stalled, ([\d.]+) s", log_lines[header[0]]).group(1))
                self.assertLess(abs(header_s - row["seconds"]), 0.01, "row seconds != shard's")
                nxt = [i for i, text in enumerate(log_lines)
                       if i > header[0] and text.startswith("==== shard ")]
                end = nxt[0] if nxt else len(log_lines)
                at = [i for i in range(header[0], end) if log_lines[i] == line]
                self.assertEqual(len(at), 1, "full.log lacks the line under shard-%d's header" % k)
                stacks = [i for i in range(at[0], end) if self.STACK_MARK in log_lines[i]]
                self.assertTrue(stacks, "shard-%d's console text does not follow its line" % k)
                run_log_path = os.path.join(self.out, "shard-%d" % k, "run.log")
                run_log = self._read(run_log_path) if os.path.exists(run_log_path) else ""
                if run_log.strip():
                    first = run_log.strip().splitlines()[0]
                    self.assertTrue([i for i in range(header[0], at[0]) if log_lines[i] == first],
                                    "shard-%d's run.log text does not come before its line" % k)

    def test_declared_line_printed_before_a_stall_makes_rc_86(self):
        """Items 4, 5: the case prints the declared line without flush and hangs; LogStream's
        flush puts it in run.log, so the stalled shard's suspects hold it and the run exits 86."""
        self.put("test_a.py", TWO_GREEN)
        self.put("test_env.py", self.STALL_DECLARED)
        self.config(shard_stall_seconds=self.LIMIT)
        done, _ = self.full(env=self._stall_env())
        self.assertEqual(done.returncode, 86, "exit %d, not 86" % done.returncode)
        data = self.result()
        self.assertEqual(self.rows(), {"test_a.T.test_one": "pass", "test_a.T.test_two": "pass",
                                       "test_env": "error"})
        suspects = data["environment_suspect"]
        self.assertEqual(len(suspects), 1, "expected one suspect row, got %d" % len(suspects))
        self.assertEqual(suspects[0].get("source"), "declared")
        self.assertTrue(suspects[0].get("line") == self.DECLARED_LINE,
                        "the suspect's line is not the declared line")
        self.assertEqual(suspects[0].get("log"), os.path.join(self.out, "shard-2", "run.log"))

    def test_bad_values_are_refused_before_any_test(self):
        """Item 1 refusals, anchored on a valid value (7) on the same setup that runs green."""
        self.put("test_a.py", TWO_GREEN)
        self.put("test_b.py", TWO_GREEN)
        self.config(shard_stall_seconds=7)
        done, _ = self.full(env=self.env(**self.cgroup))
        self.assertEqual(done.returncode, 0, done.stdout[-3000:] + done.stderr[-3000:])
        self.assertTrue(self.has_result(), "a valid value must run")
        for value in ("x", 0, -3, True, 1.5):
            with self.subTest(value=value):
                shutil.rmtree(self.out, True)
                self.config(shard_stall_seconds=value)
                done, _ = self.full(env=self.env(**self.cgroup))
                self.assertEqual(done.returncode, 2, done.stdout[-2000:] + done.stderr[-2000:])
                self.assertFalse(self.has_result(), "a refused value wrote result.json")
                shards = os.listdir(self.out) if os.path.isdir(self.out) else []
                self.assertEqual([n for n in shards if n.startswith("shard-")], [],
                                 "a shard ran before the refusal")
                self.assertIn("adapter-unittest: " + self.REFUSAL % (value,),
                              done.stderr.splitlines())

    def test_stall_limit_reads_the_config_at_call_time(self):
        """Item 1 values through stall_limit(), one module instance across the three configs."""
        with mock.patch.dict(os.environ, {"AC_ROOT": self.code}):
            module = load_adapter()
            self.assertTrue(hasattr(module, "stall_limit"), "the adapter has no stall_limit()")
            self.assertEqual(module.stall_limit(), (600, ""))
            self.config(shard_stall_seconds=None)
            self.assertEqual(module.stall_limit(), (None, ""))
            self.config(shard_stall_seconds=7)
            self.assertEqual(module.stall_limit(), (7, ""))
            self.config(shard_stall_seconds="x")
            seconds, why = module.stall_limit()
            self.assertIsNone(seconds)
            self.assertIn("tests.shard_stall_seconds", why)

    def test_readme_and_docstring_document_the_stall_limit(self):
        """Item 9, located by headings and the bullet's first words."""
        text = self._read(ROOT, "devloop", "README.md")
        head = text.index("\n### Timeouts and stopping\n")
        ids = text.index("\n### Ids\n", head)
        section = text[head:ids]
        prev = "The built-in unittest adapter leaves the Python stacks of a run it stops for time:"
        self.assertIn(prev, section, "the #229 paragraph is gone")
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", section[section.index(prev):])
                      if p.strip()]
        self.assertEqual(len(paragraphs), 2, "not exactly one paragraph after #229's")
        mine = paragraphs[1]
        self.assertTrue(mine.startswith(
            "`tests.shard_stall_seconds` (default 600, null turns it off)"),
            "the last paragraph does not start with the key")
        flat = " ".join(mine.split())
        for word in ("run.log", "error row", "last test started:", "second look", "flaky",
                     "rc 86", "junit"):
            with self.subTest(word=word):
                self.assertIn(word, flat)

        port = text.index("\n## Porting from project wrappers\n")
        nxt = text.find("\n## ", port + 1)
        porting = text[port:nxt if nxt != -1 else len(text)]
        begin = porting.index("\n- Stopping test servers:")
        after = porting.find("\n- ", begin + 1)
        bullet = " ".join(porting[begin:after if after != -1 else len(porting)].split())
        self.assertIn("tests.timeout_grace_seconds", bullet)
        self.assertIn("faulthandler", bullet, "#229's sentence is gone")
        self.assertIn("tests.shard_stall_seconds", bullet, "the bullet does not name the key")
        self.assertLess(bullet.index("faulthandler"), bullet.index("tests.shard_stall_seconds"),
                        "the key's sentence does not come after #229's")

        source = self._read(ROOT, "scripts", "adapter-unittest.py")
        doc = source[:source.index('"""', source.index('"""') + 3)]
        start = doc.index("## `full` in parallel")
        stop = doc.find("\n## ", start + 1)
        part = " ".join(doc[start:stop if stop != -1 else len(doc)].split())
        self.assertIn("stalled", part, "the docstring's parallel section has no stalled shard")
        self.assertIn("error row", part, "the docstring does not say a stalled shard is an error row")


if __name__ == "__main__":
    unittest.main()
