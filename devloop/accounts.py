#!/usr/bin/env python3
"""accounts : the accounts registry (devloop/core/accounts.py) from the command line.

    python3 devloop/accounts.py list
    python3 devloop/accounts.py add <cli> <name> --kind login|api_key [--priority P]

list prints the registry folder and one line per account (kind, priority, enabled, whether it is
logged in or its key is usable, and its cooldown state); it never prints a key. add creates the
account folder (0700), its account.json and, for api_key, an empty key file (0600), and says which
file to write or which login command to run; it refuses a registry inside a git work tree.
Config(KEEPDAG_ROOT) is read only when KEEPDAG_ROOT is set and has board/config.json.
CLI: `actl accounts list|add`.
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import accounts, cooldown, osx  # noqa: E402

LOGIN = {
    "claude": "log in with: CLAUDE_CONFIG_DIR=%s claude auth login",
    "codex": "log in with: CODEX_HOME=%s codex login",
    "agy": "log in with: HOME=%s agy (start agy under that HOME, sign in, then quit it)",
}


class Refused(Exception):
    pass


def registry():
    root = os.environ.get("KEEPDAG_ROOT")
    cfg = None
    if root and os.path.exists(os.path.join(root, "board", "config.json")):
        from core.config import Config
        cfg = Config(root)
    return accounts.registry_dir(cfg)


def repo_top(path):
    """The top folder of the git work tree holding `path` (or its nearest existing parent), or None."""
    here = path
    while not os.path.isdir(here):
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=here, capture_output=True,
                             text=True)
    except OSError:
        return None
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else None


def state(account, recs, now):
    aid = account["id"]
    parts = []
    if (recs.get(aid) or {}).get("state") == "needs_login":
        parts.append("needs login")
    if (recs.get(aid) or {}).get("state") == "no_credit":
        parts.append("no credit (re-checked after %s)" % recs[aid].get("until"))
    for k in sorted(recs):
        rec = recs[k]
        if not (k == aid or k.startswith(aid + " ")) or rec.get("state") != "quota":
            continue
        when = cooldown.epoch(rec.get("until"))
        if when is None or when <= now:
            continue
        text = "quota until %s" % rec.get("until")
        if k != aid:
            text += " (%s)" % k[len(aid) + 1:]
        parts.append(text)
    return "; ".join(parts) or "ready"


def cmd_list(reg):
    print("registry: %s" % reg)
    found = accounts.load_all(reg)
    if not found:
        print("no accounts yet: add one with actl accounts add <cli> <name> --kind login|api_key")
        return 0
    recs = cooldown.records()
    now = time.time()
    for a in found:
        if a["problem"] is not None:
            print("%s | broken: %s" % (a["id"], a["problem"]))
            continue
        if a["kind"] == "login":
            ready = "logged in: yes" if accounts.logged_in(a) else "logged in: no"
        else:
            try:
                accounts.read_key(a)
                ready = "key: yes"
            except accounts.KeyProblem as exc:
                ready = "key: no (%s)" % exc
        print("%s | %s | priority %d | %s | %s | %s"
              % (a["id"], a["kind"], a["priority"], "enabled" if a["enabled"] else "disabled", ready,
                 state(a, recs, now)))
    return 0


def mkdir_private(path):
    if not os.path.isdir(path):
        os.mkdir(path)
        os.chmod(path, 0o700)


def cmd_add(reg, cli, name, kind, priority):
    if cli not in accounts.CLIS:
        raise Refused("the CLI must be one of %s, not %r" % (", ".join(accounts.CLIS), cli))
    if not accounts.NAME_RE.match(name):
        raise Refused("%r: %s" % (name, accounts.BAD_NAME))
    if kind not in ("login", "api_key"):
        raise Refused("--kind must be login or api_key, not %r" % (kind,))
    if not (priority.isdigit() and priority.isascii()):
        raise Refused("--priority must be a whole number >= 0, not %r" % (priority,))
    prio = int(priority)
    d = os.path.join(reg, cli, name)
    if os.path.lexists(d):
        raise Refused("%s already exists: edit its account.json by hand" % d)
    top = repo_top(reg)
    if top:
        raise Refused("the registry %s lies inside the git repository %s: keys must never be committed; "
                      "set devloop.accounts_dir or KEEPDAG_ACCOUNTS_DIR to a folder outside every repository"
                      % (reg, top))
    os.makedirs(os.path.dirname(reg), exist_ok=True)
    mkdir_private(reg)
    mkdir_private(os.path.join(reg, cli))
    os.mkdir(d)
    os.chmod(d, 0o700)
    meta = os.path.join(d, "account.json")
    with open(meta, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"cli": cli, "kind": kind, "priority": prio, "enabled": True}, indent=2) + "\n")
    os.chmod(meta, 0o600)
    q = shlex.quote(d)
    print("added %s/%s (%s, priority %d) in %s" % (cli, name, kind, prio, q))
    if kind == "api_key":
        key = os.path.join(d, "key")
        os.close(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        os.chmod(key, 0o600)
        print("write the API key into %s/key (the key alone on one line; keep the file mode 0600)" % q)
    else:
        print(LOGIN[cli] % q)
    print("check with: actl accounts list")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="actl accounts", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    add = sub.add_parser("add")
    add.add_argument("cli")
    add.add_argument("name")
    add.add_argument("--kind", default="")
    add.add_argument("--priority", default="10")
    args = ap.parse_args(argv)
    try:
        reg = registry()
        if args.cmd == "list":
            return cmd_list(reg)
        return cmd_add(reg, args.cli, args.name, args.kind, args.priority)
    except (Refused, osx.OSFailure) as exc:
        print("accounts: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
