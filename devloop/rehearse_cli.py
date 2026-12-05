#!/usr/bin/env python3
"""The stand-in that `actl doctor --rehearse` puts first on PATH as agy, claude and codex (#216).

An adapter starts it instead of the real CLI, so it runs with the environment the adapter gives
that CLI. It ignores its arguments and stdin, takes its folder off PATH, runs the plan named by
$KEEPDAG_REHEARSE_PLAN (devloop/core/rehearse.py) and records the results and the HOME its tests saw.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import rehearse  # noqa: E402

if __name__ == "__main__":
    sys.exit(rehearse.stand_in(os.environ))
