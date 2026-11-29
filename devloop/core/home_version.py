"""Which agent-control commit runs, and whether that checkout is behind its upstream (#215)."""

import os
import time

from .gitx import Git
from .osx import OSFailure

STAMP = "agent-control-fetched"
FETCH_EVERY = 600       # seconds between fetches
FETCH_TIMEOUT = 20


def head(home):
    """The full sha of `git rev-parse HEAD` in `home` when `home` is the top folder of a git work
    tree, else None (not a checkout, a git error)."""
    home = os.path.realpath(home)
    git = Git(home)
    try:
        top = git.run("rev-parse", "--show-toplevel", check=False)
        res = git.run("rev-parse", "HEAD", check=False)
    except OSFailure:
        return None
    if not top.ok or os.path.realpath(top.out.strip()) != home or not res.ok:
        return None
    sha = res.out.strip()
    return sha if len(sha) == 40 else None


def only_under(home, old, new, paths):
    """True when git in `home` can diff `old` against `new` and every changed file lies under one
    of `paths` (folder entries ending in /); False when it cannot tell or another file changed."""
    try:
        res = Git(os.path.realpath(home)).run("diff", "--name-only", "--no-renames", old, new, check=False)
    except OSFailure:
        return False
    if not res.ok:
        return False
    changed = [line for line in res.out.splitlines() if line]
    return bool(changed) and all(any(f.startswith(p) for p in paths) for f in changed)


def check(home):
    """(first line, [(warning text, fix or None)]) for the agent-control folder `home`."""
    home = os.path.realpath(home)
    git = Git(home)
    sha = head(home)
    if sha is None:
        return ("agent-control unknown at %s" % home,
                [("agent-control at %s is not a git checkout: its commit and whether it is behind "
                  "are unknown" % home, None)])
    line = "agent-control %s at %s" % (sha[:12], home)
    branch = git.run("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    name = branch.out.strip() if branch.ok else "detached HEAD"
    up = git.run("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", check=False)
    if not branch.ok or not up.ok:
        return line, [("agent-control: %s has no upstream, so whether it is behind is unknown"
                       % name, None)]
    upstream = up.out.strip()
    warnings = []
    common = git.run("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    stamp = os.path.join(common.out.strip() or os.path.join(home, ".git"), STAMP)
    try:
        due = time.time() - os.path.getmtime(stamp) > FETCH_EVERY
    except OSError:
        due = True
    if due:
        try:
            with open(stamp, "a"):
                pass
            os.utime(stamp, None)
        except OSError:
            pass
        res = git.run("fetch", "--quiet", check=False, timeout=FETCH_TIMEOUT)
        if not res.ok:
            lines = (res.err or res.out).strip().splitlines()
            why = "timeout" if res.timed_out else (lines[-1] if lines else "rc %s" % res.rc)
            warnings.append(("agent-control: git fetch failed (%s); compared with %s as last fetched"
                             % (why, upstream), None))
    count = git.run("rev-list", "--count", "HEAD..@{upstream}", check=False)
    if count.ok and count.out.strip().isdigit() and int(count.out.strip()) >= 1:
        n = int(count.out.strip())
        sha = git.run("rev-parse", "@{upstream}", check=False).out.strip()[:12]
        warnings.append(("agent-control is %d commit%s behind %s (%s)" % (
            n, "" if n == 1 else "s", upstream, sha), "git -C %s pull, then restart actl run" % home))
    return line, warnings
