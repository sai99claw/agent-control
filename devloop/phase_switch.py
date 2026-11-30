#!/usr/bin/env python3
"""phase_switch : show or set the project phase (D-114; the pool's phase.json, core/phase.py).

    python3 devloop/phase_switch.py [show]                                   # the phase in force
    python3 devloop/phase_switch.py set explore|iterate|stable --reason R [--by NAME]

set: one pool write (commit 'phase: Y') to phase.json with the change in its history, then
one page of kind "phase" (ref "phase"): "phase changed from X to Y: <reason>". The controller
takes the new phase at its next tick (no restart, no edit of board/config.json). Tickets merged
before the switch are not given cases afterwards. The last stdout line is the line the main
session records in docs/DECISIONS.md (this command never writes that file). Unknown phase, no
--reason, or the phase already in force: one stderr line, exit 2, nothing written.
CLI: `actl phase` / `actl phase set ...`.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import osx, phase  # noqa: E402
from core.config import Config, pool_for  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("show")
    p = sub.add_parser("set")
    p.add_argument("phase")
    p.add_argument("--reason", default=None)
    p.add_argument("--by", default=None)
    args = ap.parse_args(argv)
    try:
        cfg = Config()
        pool = pool_for(cfg)
        if not pool.exists():
            raise osx.OSFailure("no ticket pool at %s" % pool.path)
        if args.cmd != "set":
            print("phase: " + phase.describe(cfg, pool.snapshot()))
            return 0
        old, new, at = pool.update(lambda tx: phase.set_phase(tx, cfg, args.phase, args.reason, args.by),
                                   "phase: %s" % args.phase)
        reason = args.reason.strip()
        pool.report("phase", "phase", "phase changed from %s to %s: %s" % (old, new, reason),
                    **({"by": args.by} if args.by else {}))
    except osx.OSFailure as exc:
        print("phase_switch: %s" % exc, file=sys.stderr)
        return 2
    print("phase changed from %s to %s; the controller follows it at its next tick" % (old, new))
    print("record in docs/DECISIONS.md: %s phase %s -> %s (actl phase set): %s" % (at[:10], old, new, reason))
    return 0


if __name__ == "__main__":
    sys.exit(main())
