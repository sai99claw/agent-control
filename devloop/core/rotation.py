"""Rotation counters of chain tiers (#180): which member a tier {"rotate": [command, ...]} begins with.

The file is <machine folder>/rotation.json (core/machine.py):
{"version": 1, "tiers": {"<members' key>": {"last": <member the latest chain start began that tier
with>}}}. The key is json.dumps of the members' cooldown keys in chain order (core/agents.py
chain_order), so a tier with the same members in the same order shares one counter across roles and
projects (#225). Every devloop process of every project on the machine shares it.

The lock is a separate file, <path>.lock (created when missing, never deleted or replaced), as in
core/cooldown.py: the data file is rewritten whole by replacing it (osx.write_json). LOCK_EX on it is
held only while the data file is read and rewritten, so concurrent starts get consecutive members.
A missing, unreadable or broken data file counts as no record; a failed write prints one line on
stderr and the start goes on.
"""

import fcntl
import os
import sys

from . import machine, osx


def path(cfg):
    return os.path.join(machine.folder(), "rotation.json")


def _tiers(target):
    """{key: record} from the file; {} when it is missing, unreadable or not of the file's shape."""
    try:
        data = osx.read_json(target, None)
    except osx.OSFailure:
        return {}
    tiers = data.get("tiers") if isinstance(data, dict) and data.get("version") == 1 else None
    return dict(tiers) if isinstance(tiers, dict) else {}


def step(cfg, key, size):
    """One step on the tier `key` of `size` members: the member index this chain start begins it
    with (0 without a usable record, else last + 1 modulo size), recorded as its new last."""
    target = path(cfg)
    s = 0
    try:
        osx.makedirs(os.path.dirname(target))
        fd = os.open(target + ".lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            tiers = _tiers(target)
            rec = tiers.get(key)
            last = rec.get("last") if isinstance(rec, dict) else None
            if isinstance(last, int) and not isinstance(last, bool):
                s = (last + 1) % size
            tiers[key] = {"last": s}
            osx.write_json(target, {"version": 1, "tiers": tiers})
        finally:
            os.close(fd)            # closing the only fd of the description drops the flock
    except (OSError, osx.OSFailure) as exc:
        print("rotation: cannot record %s in %s (%s)" % (key, target, exc), file=sys.stderr)
    return s
