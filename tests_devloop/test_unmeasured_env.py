"""#200: devloop.max_unmeasured_red_checks unmeasured red checks in a row stop a ticket as env."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase  # noqa: E402


class T200Acceptance(LoopCase):
    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        clean = {k: v for k, v in os.environ.items() if not k.startswith("DEVLOOP_")}
        patch = mock.patch.dict(os.environ, clean, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def _marker(self, letters):
        with open(os.path.join(self.proj, ".red-unmeasured"), "w") as fh:
            fh.write(letters)

    # ------------------------------------------------------------ acceptance 4: end to end, default N
    def test_a4_two_unmeasured_red_checks_stop_as_env(self):
        self.config(max_rounds=3)
        self._marker("uuuuuu")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck", (t["state"], t.get("history")))
        self.assertEqual((t["stuck"]["reason"], t["round"]), ("env", 2), t.get("stuck"))
        text = t["stuck"]["text"]
        self.assertTrue(text.startswith("the red check ended unmeasured in each of the last 2 round(s) "
                                        "(devloop.max_unmeasured_red_checks)"), text)
        log_line = "red-check log: " + os.path.join(self.tmp, "wt", "runs", "1", "red-check", "run.log")
        self.assertIn(log_line, text)
        self.assertIn("last 15 lines of the red-check log:", text)
        self.assertIn("fake: the red check cannot run here", text)
        rows = [r for r in self.snap().inbox.values() if r.get("ref") == "1"]
        env = [r for r in rows if r.get("kind") == "env"]
        self.assertEqual(len(env), 1, [(r.get("kind"), r.get("ref")) for r in rows])
        self.assertIn(log_line, env[0].get("text") or "")
        self.assertEqual([r for r in rows if r.get("kind") == "decision"], [])
        fed = [h for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual([(h.get("round"), h.get("free")) for h in fed], [(1, "unmeasured")])
        with open(os.path.join(self.tmp, "plan", "count-verifier-1")) as fh:
            self.assertEqual(fh.read().strip(), "2")

    # ------------------------------------------------------------ acceptance 5: end to end, N = 1
    def test_a5_one_unmeasured_red_check_stops_with_n_1(self):
        self.config(max_rounds=3, max_unmeasured_red_checks=1)
        self._marker("u")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck", (t["state"], t.get("history")))
        self.assertEqual((t["stuck"]["reason"], t["round"]), ("env", 1), t.get("stuck"))
        self.assertTrue(t["stuck"]["text"].startswith(
            "the red check ended unmeasured in each of the last 1 round(s)"), t["stuck"]["text"])
        self.assertEqual([h for h in t["history"] if h["event"] == "feedback"], [])

    # ------------------------------------------------------------ acceptance 1: config
    def _config_module(self):
        if LOOP not in sys.path:
            sys.path.insert(0, LOOP)
        from core import config, osx
        return config, osx

    def test_a1_default_is_2_and_3_gives_3(self):
        config, _ = self._config_module()
        self.assertEqual(config.Config(self.proj).values.get("max_unmeasured_red_checks"), 2)
        self.config(max_unmeasured_red_checks=3)
        self.assertEqual(config.Config(self.proj).values.get("max_unmeasured_red_checks"), 3)

    def test_a1_bad_values_are_refused(self):
        config, osx = self._config_module()
        for v in (0, -1, True, "2", 1.5, None):
            with self.subTest(v=v):
                self.config(max_unmeasured_red_checks=v)
                with self.assertRaises(osx.OSFailure) as ctx:
                    config.Config(self.proj)
                self.assertIn("board/config.json devloop.max_unmeasured_red_checks must be a whole "
                              "number >= 1, not %r" % (v,), str(ctx.exception))

    # ------------------------------------------------------------ acceptance 6: README
    def test_a6_readme_paragraph_and_porting_bullet(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        self.assertIn("## Project settings", text)
        section = text.split("## Project settings", 1)[1].split("\n## ", 1)[0]
        paras = [p.strip() for p in section.split("\n\n") if p.strip()]
        idx = [i for i, p in enumerate(paras) if p.startswith("`devloop.handoff_wait_minutes`")]
        self.assertEqual(len(idx), 1, "no single paragraph starting `devloop.handoff_wait_minutes`")
        self.assertLess(idx[0] + 1, len(paras))
        nxt = paras[idx[0] + 1]
        self.assertTrue(nxt.startswith("`devloop.max_unmeasured_red_checks` (default `2`, a whole number >= 1)"),
                        nxt[:120])
        self.assertIn("env", nxt)
        self.assertIn("runs/<id>/red-check/run.log", nxt)
        self.assertIn("15", nxt)
        self.assertIn("## Porting from project wrappers", text)
        porting = text.split("## Porting from project wrappers", 1)[1].split("\n## ", 1)[0]
        bullets = [b for b in porting.split("\n- ") if b.startswith("Unmeasured red checks:")]
        self.assertEqual(len(bullets), 1, "no single 'Unmeasured red checks:' bullet")
        self.assertIn("devloop.max_unmeasured_red_checks", bullets[0])


if __name__ == "__main__":
    unittest.main()
