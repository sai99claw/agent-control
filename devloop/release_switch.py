#!/usr/bin/env python3
"""release_switch : the main session pauses the project's releases (the pool's release.json).

    python3 devloop/release_switch.py pause [--reason R] [--by NAME]   # landings go on, releases are held

One pool write (commit 'release: paused'); while paused, every group that lands gets its release
recorded held instead of run, and the first held group of a pause gets one landed page. A release
already running is not stopped. Already paused: one stderr line, exit 2, nothing written.
CLI: `actl release pause`.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import osx, release_pause  # noqa: E402
from core.config import Config, pool_for  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pause")
    p.add_argument("--reason", default=None)
    p.add_argument("--by", default=None)
    args = ap.parse_args(argv)
    try:
        cfg = Config()
        pool = pool_for(cfg)
        if not pool.exists():
            raise osx.OSFailure("no ticket pool at %s" % pool.path)
        mark = pool.update(lambda tx: release_pause.pause(tx, args.by, args.reason), "release: paused")
    except osx.OSFailure as exc:
        print("release_switch: %s" % exc, file=sys.stderr)
        return 2
    print("releases paused (pause %d): landings go on and their releases are held until `actl release resume`"
          % mark["id"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
