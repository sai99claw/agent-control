#!/usr/bin/env python3
"""release_switch : the main session pauses the project's releases (the pool's release.json).

    python3 devloop/release_switch.py pause [--reason R] [--by NAME]   # landings go on, releases are held
    python3 devloop/release_switch.py resume [--by NAME]               # the newest held landing is released once

One pool write (commit 'release: paused'); while paused, every group that lands gets its release
recorded held instead of run, and the first held group of a pause gets one landed page. A release
already running is not stopped. Already paused: one stderr line, exit 2, nothing written.
resume: one pool write (commit 'release: resumed') that ends the pause; of the groups held (and
those of this pause released on purpose) the newest by git ancestry of landed_sha stays held and
the controller starts its release at its next tick; every other held group becomes superseded and
is never released. Not paused: one stderr line, exit 2, nothing written.
CLI: `actl release pause|resume`.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import osx, release_pause  # noqa: E402
from core.config import Config, pool_for  # noqa: E402
from core.gitx import Git  # noqa: E402


def newest_of(cands, shas, git):
    """The newest of `cands` (gids, in order) by git ancestry of their landed shas (`shas`: gid ->
    sha): the one every other is an ancestor of; a sha git cannot resolve is older than every other."""
    known = {c: bool(shas.get(c)) and git.run("cat-file", "-e", "%s^{commit}" % shas[c], check=False).ok
             for c in cands}

    def key(c):
        return (known[c], sum(1 for o in cands if o != c and known[o] and known[c]
                              and git.is_ancestor(shas[o], shas[c])))
    return max(cands, key=key)


def resume_lines(res, groups):
    """resume's stdout lines for release_pause.resume's result `res` over the pool's `groups`."""
    out = ["releases resumed (pause %s ended)" % res["id"]]
    top = res["newest"]
    if top is None:
        out.append("nothing was held")
    else:
        g = groups[top]
        sha12 = (g.get("landed_sha") or "")[:12]
        if res["release"] is not None:
            out.append("release of %s (%s) starts at the controller's next tick "
                       "(start one with `actl run` when none runs)" % (top, sha12))
        else:
            out.append("nothing to release: %s (%s), the newest group landed during the pause, had its "
                       "release run on purpose (%s)" % (top, sha12, g.get("release")))
    if res["superseded"]:
        out.append("superseded: " + ", ".join(res["superseded"]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pause")
    p.add_argument("--reason", default=None)
    p.add_argument("--by", default=None)
    r = sub.add_parser("resume")
    r.add_argument("--by", default=None)
    args = ap.parse_args(argv)
    try:
        cfg = Config()
        pool = pool_for(cfg)
        if not pool.exists():
            raise osx.OSFailure("no ticket pool at %s" % pool.path)
        if args.cmd == "resume":
            git = Git(cfg.root)

            def change(tx):
                groups = tx.data.groups
                res = release_pause.resume(tx, args.by, lambda cands: newest_of(
                    cands, {c: groups[c].get("landed_sha") for c in cands}, git))
                return resume_lines(res, groups)
            lines = pool.update(change, "release: resumed")
        else:
            mark = pool.update(lambda tx: release_pause.pause(tx, args.by, args.reason), "release: paused")
    except osx.OSFailure as exc:
        print("release_switch: %s" % exc, file=sys.stderr)
        return 2
    if args.cmd == "resume":
        print("\n".join(lines))
        return 0
    print("releases paused (pause %d): landings go on and their releases are held until `actl release resume`"
          % mark["id"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
