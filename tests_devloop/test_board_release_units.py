"""Unit tests for the board's release pause line and release labels."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "devloop"))
import board  # noqa: E402


def snap(release):
    return types.SimpleNamespace(raw={"release": release} if release is not None else {})


class ReleaseUnits(unittest.TestCase):
    def test_no_line_without_pause(self):
        for rel in (None, {}, {"paused": None}):
            self.assertEqual(board.render_release_pause(snap(rel)), "")

    def test_line_escapes_and_dashes(self):
        out = board.render_release_pause(snap({"paused": {"id": 2, "at": "T", "by": None, "reason": "<b>x</b>"}}))
        self.assertEqual(out.count('id="release-paused"'), 1)
        self.assertIn("由 -,原因:&lt;b&gt;x&lt;/b&gt;", out)
        self.assertNotIn("<b>", out)

    def test_labels(self):
        self.assertEqual([board.RELEASE_TEXT[k] for k in ("ok", "failed", "pending", "held", "superseded")],
                         ["成功", "失敗", "發版中", "暫緩", "被取代"])


if __name__ == "__main__":
    unittest.main()
