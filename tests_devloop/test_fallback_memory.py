"""#37: a chain fall-through to another model sends that model's memory, not the first command's."""

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase  # noqa: E402


class FallbackMemory(LoopCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)

    def cfg(self, chain):
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(agents_cfg, worker=chain))
        cfg = Config(self.proj)
        for layer, name, text in (("role", "worker", "ROLE-LESSON"), ("model", "model-a", "A-LESSON"),
                                  ("model", "model-b", "B-LESSON")):
            folder = os.path.join(cfg.memory_dir, layer)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, name + ".md"), "w") as fh:
                fh.write("# %s\n\n- %s\n" % (name, text))
        return cfg

    def command(self, model, quota):
        """A command on `model` that saves its stdin to stdin-<model>.txt, then says quota and exits 1
        (`quota`) or hands in."""
        seen = os.path.join(self.tmp, "stdin-%s.txt" % model)
        tail = ('echo "Error: usage limit reached"; exit 1' if quota
                else 'echo \'{"kind": "done"}\' > "$DEVLOOP_RESULT"')
        return ["sh", "-c", "cat > %s; %s" % (seen, tail), "sh", "--model", model]

    def seen(self, model):
        with open(os.path.join(self.tmp, "stdin-%s.txt" % model)) as fh:
            return fh.read()

    def run_chain(self, chain, prompt):
        from core import agents
        run_dir = os.path.join(self.tmp, "run")
        hand = agents.start(self.cfg(chain), "worker", prompt, self.proj, run_dir, 30).finish()
        return hand, run_dir

    def read(self, run_dir, name):
        with open(os.path.join(run_dir, name)) as fh:
            return fh.read()

    def test_fall_through_sends_the_started_models_memory(self):
        from core import agents
        hand, run_dir = self.run_chain([self.command("model-a", True), self.command("model-b", False)],
                                       "head\n" + agents.MEMORY_MARK + "\ntail\n")
        self.assertEqual(hand.kind, "done")
        first, second = self.seen("model-a"), self.seen("model-b")
        self.assertIn("A-LESSON", first)
        self.assertIn("ROLE-LESSON", first)
        self.assertIn("B-LESSON", second)
        self.assertIn("ROLE-LESSON", second)
        self.assertNotIn("A-LESSON", second)
        for text in (first, second):
            self.assertNotIn(agents.MEMORY_MARK, text)
            self.assertTrue(text.startswith("head\n") and text.endswith("\ntail\n"))
        self.assertEqual(self.read(run_dir, "prompt-1.md"), first)
        self.assertEqual(self.read(run_dir, "prompt-2.md"), second)
        self.assertEqual(self.read(run_dir, "prompt.md"), second)

    def test_single_command_chain_is_unchanged(self):
        from core import agents, memory
        hand, run_dir = self.run_chain([self.command("model-a", False)], "go\n" + agents.MEMORY_MARK + "\n")
        self.assertEqual(hand.kind, "done")
        cfg = self.cfg([self.command("model-a", False)])
        want = "go\n" + memory.for_prompt(cfg, "worker", "model-a") + "\n"
        self.assertEqual(self.seen("model-a"), want)
        self.assertEqual(self.read(run_dir, "prompt.md"), want)
        self.assertEqual(self.read(run_dir, "prompt-1.md"), want)

    def test_a_prompt_without_the_mark_is_sent_as_given(self):
        # the memory keeper's consolidator prompts carry no mark
        hand, run_dir = self.run_chain([self.command("model-a", True), self.command("model-b", False)],
                                       "consolidate this\n")
        self.assertEqual(hand.kind, "done")
        self.assertEqual(self.seen("model-a"), "consolidate this\n")
        self.assertEqual(self.seen("model-b"), "consolidate this\n")
        self.assertEqual(self.read(run_dir, "prompt.md"), "consolidate this\n")

    def test_the_callers_leave_memory_to_the_mark(self):
        for name in ("ticket_issuer.py", "auto_fixer.py", "ticket_creator.py"):
            with open(os.path.join(LOOP, name)) as fh:
                text = fh.read()
            self.assertNotIn("memory.for_prompt", text, name)
            self.assertIn("agents.MEMORY_MARK", text, name)


if __name__ == "__main__":
    unittest.main()
