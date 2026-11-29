"""#42: ticket_controller.py split into devloop/controller/; the entry point keeps its names."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LOOP = os.path.join(os.path.dirname(HERE), "devloop")
sys.path.insert(0, LOOP)

import ticket_controller  # noqa: E402
from controller import common, dispatch, groups, idle, landing, regression, release  # noqa: E402

NAMES = ("Controller", "Stop", "main", "stopped_page", "idle_lines", "ready_waits", "held_part", "flaky_entries",
         "flaky_line", "with_flaky", "red_stage", "release_ask", "under_paths", "only_no_reverify",
         "memory_folder_in", "LOOP", "LOST", "FIX_GROUP_LINE", "HOLD", "RESTART", "GIB", "PREVIEW_TIMEOUT",
         "PREVIEW_MAX", "MANUAL_STAT_LINES", "osx", "time", "os", "home_version", "memory")
METHODS = ("run", "tick", "finish_jobs", "advance_groups", "follow_main", "main_wait", "close_open", "set_group",
           "start_regression", "after_regression", "drop_redder_round", "after_fixer", "land", "manual_wait",
           "preview", "start_release", "after_release", "flaky_fix", "open_fix", "merge_no_reverify",
           "refresh_index", "consolidate", "dispatch", "adopt", "can_start_now", "held", "chains_now",
           "start_issuer")


class Layout(unittest.TestCase):
    def test_entry_point_keeps_its_names(self):
        missing = [n for n in NAMES if not hasattr(ticket_controller, n)]
        self.assertEqual(missing, [])
        missing = [n for n in METHODS if not hasattr(ticket_controller.Controller, n)]
        self.assertEqual(missing, [])

    def test_one_definition_each(self):
        self.assertIs(ticket_controller.Stop, common.Stop)
        self.assertIs(ticket_controller.LOOP, common.LOOP)
        self.assertIs(ticket_controller.idle_lines, idle.idle_lines)
        mixins = (groups.GroupsMixin, regression.RegressionMixin, landing.LandingMixin, release.ReleaseMixin,
                  dispatch.DispatchMixin)
        self.assertTrue(all(issubclass(ticket_controller.Controller, m) for m in mixins))
        seen = {}
        for m in mixins + (ticket_controller.Controller,):
            for name in vars(m):
                if not name.startswith("__"):
                    seen.setdefault(name, []).append(m.__name__)
        self.assertEqual({k: v for k, v in seen.items() if len(v) > 1}, {})

    def test_no_part_is_large(self):
        for mod in (ticket_controller, common, dispatch, groups, idle, landing, regression, release):
            with open(mod.__file__, encoding="utf-8") as fh:
                self.assertLess(len(fh.read().splitlines()), 600, mod.__file__)


if __name__ == "__main__":
    unittest.main()
