#!/usr/bin/env python3
"""actl doctor: what keeps this project from running, one row per finding (#214).

    python3 devloop/doctor.py        # root = $AC_ROOT, else the main repository of the cwd
    python3 devloop/doctor.py --rehearse   # then the rehearsal (devloop/core/rehearse.py, #216)

Prints the rows of `scripts/project_config.py doctor`, then one row per devloop.agents command
that cannot start on this machine (checked against this shell's PATH), the devloop.sandbox
setting with whether its program is on PATH (an error when it is on and missing, #44), the project
phase in force (D-114), and a warning when the pool
lies inside agent-control's checkout with no remote (#226), in the same form; rc 1
when any row is an error. Rows are (severity, text, fix or None). With --rehearse the rehearsal
follows the rows: rc 2 when it cannot start, else 1 when it or a row failed, else 0.
"""

import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "scripts")]

import project_config  # noqa: E402
from core import accounts, agents, config, home_version, osx, phase, rehearse, sandbox  # noqa: E402
from core.pool import Pool  # noqa: E402

ROLES = config.ROLES
NOT_CHECKED = ("warning", "devloop.agents not checked: fix the errors above first", None)
EDIT = "edit board/config.json"


def program_problem(argv, root, path):
    """(key, text, fix) when the command `argv` cannot start under PATH string `path`, else None.
    key groups one problem across roles."""
    aid = accounts.account_of(argv)
    if aid is not None:
        cli = aid.split("/", 1)[0]
        if accounts.find_cli(cli, path) is None:
            return (("account", aid), "account %s needs a %s program on PATH besides the adapter"
                    % (aid, cli), "install %s on PATH, or disable %s (actl accounts list)" % (cli, aid))
        return None
    prog = argv[0]
    if "/" not in prog:
        if shutil.which(prog, path=path) is None:
            return (("path", prog), "agent command %s is not on PATH" % prog,
                    "install %s or add its folder to PATH, or %s (devloop.agents)" % (prog, EDIT))
        return None
    full = prog if os.path.isabs(prog) else os.path.join(root, prog)
    if not os.path.exists(full):
        return (("file", prog), "agent command %s does not exist" % prog,
                "create %s or %s (devloop.agents)" % (full, EDIT))
    if not (os.path.isfile(full) and os.access(full, os.X_OK)):
        return (("file", prog), "agent command %s is not executable" % prog, "chmod +x %s" % full)
    return None


def entry_rows(cfg, key):
    """A warning for each accounts entry of devloop.agents.<key> that selects no account."""
    value = cfg.values["agents"].get(key)
    entries = [value] if isinstance(value, dict) else value if isinstance(value, list) else []
    registry = accounts.registry_dir(cfg)
    return [("warning", "devloop.agents.%s: the accounts entry %s selects no account in %s"
             % (key, json.dumps(e["accounts"]), registry), "actl accounts list")
            for e in entries if isinstance(e, dict) and "accounts" in e
            and not accounts.select(registry, e["accounts"])]


def role_row(cfg, role, chain):
    """One info row: which chain `role` runs (the shared devloop.agents.default or its own
    override, D-116) and the models and efforts it runs with."""
    key, _ = cfg.chain_source(role)
    source = ("the shared chain (devloop.agents.default)" if key == "default" else "its own chain"
              if key == role else "%s's own chain (it is set to [] or null)" % key)

    def distinct(values):
        out = []
        for v in values:
            if v not in out:
                out.append(v)
        return ", ".join(v or "-" for v in out)
    return ("info", "devloop.agents: %s runs %s (model %s, effort %s)" % (
        role, source, distinct(agents.model_of(a) for a in chain), distinct(agents.effort_of(a) for a in chain)),
        None)


def agent_rows(root, rows, path):
    """Rows for the devloop.agents commands, given the rows printed before them."""
    if any(r[0] == "error" for r in rows):
        return [NOT_CHECKED]
    try:
        cfg = config.Config(root)
    except osx.OSFailure as exc:
        return [("error", str(exc), EDIT)]
    out, problems, keys = [], {}, []   # problems: key -> [text, fix, roles], first-seen order
    for role in ROLES:
        try:
            chain = cfg.agent_chain(role)
        except osx.OSFailure as exc:
            row = ("error", str(exc), EDIT)
            if row not in out:          # a broken shared chain is one row, not one per role
                out.append(row)
            continue
        out.append(role_row(cfg, role, chain))
        key = cfg.chain_source(role)[0]
        if key not in keys:
            keys.append(key)
            out.extend(entry_rows(cfg, key))
        for argv in chain:
            found = program_problem(argv, root, path)
            if found is None:
                continue
            roles = problems.setdefault(found[0], [found[1], found[2], []])[2]
            if role not in roles:
                roles.append(role)
    return out + [("error", "%s (devloop.agents: %s)" % (text, ", ".join(roles)), fix)
                  for text, fix, roles in problems.values()]


def sandbox_rows(root, path=None, platform=None):
    """One row: devloop.sandbox and whether its program is on PATH string `path` (#44); none
    when the config cannot be read (agent_rows reports that)."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    return [sandbox.describe(cfg, path, platform)]


def phase_rows(root):
    """One info row: the project phase in force (D-114) and where it comes from; none when the
    config cannot be read. Reads the pool (built directly, as pool_rows does) when it exists."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    snap = None
    if os.path.isdir(os.path.join(cfg.pool_path, ".git")):
        try:
            snap = Pool(cfg.pool_path, branch=cfg.pool_branch, remote=cfg.pool_remote).snapshot()
        except osx.OSFailure:
            snap = None
    return [("info", "devloop.phase: " + phase.describe(cfg, snap), None)]


def pool_rows(root, home=None):
    """A warning when the pool is a git repository inside agent-control's checkout `home` and has
    no remote: a git clean -x there deletes it (#226). Builds the Pool directly, not with
    config.pool_for, so that checking writes no pool record."""
    home = config.AC_HOME if home is None else home
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    path = cfg.pool_path
    if not os.path.isdir(os.path.join(path, ".git")):
        return []
    real, real_home = os.path.realpath(path), os.path.realpath(home)
    if real != real_home and not real.startswith(real_home.rstrip(os.sep) + os.sep):
        return []
    if Pool(path, branch=cfg.pool_branch, remote=cfg.pool_remote).remote:
        return []
    return [("warning", "the pool %s is inside agent-control's checkout %s and has no remote: a git "
             "clean -x in %s deletes it with its tickets and memory" % (path, home, home),
             "give it a remote (git -C %s remote add %s <url>, then push), or set devloop.pool to a "
             "folder outside %s" % (path, cfg.pool_remote or "origin", home))]


def main(argv):
    if argv not in ([], ["--rehearse"]):
        sys.stderr.write("usage: actl doctor [--rehearse]\n")
        return 2
    try:
        root = os.path.abspath(os.environ.get("AC_ROOT") or config.project_root())
    except osx.OSFailure as exc:
        sys.stderr.write("doctor: %s\n" % exc)
        return 2
    line, warnings = home_version.check(config.AC_HOME)
    print(line)
    rows = project_config.doctor_rows(root)
    rows = [("warning", text, fix) for text, fix in warnings] + rows
    code = project_config.print_rows(rows + agent_rows(root, rows, os.environ.get("PATH", ""))
                                     + sandbox_rows(root, os.environ.get("PATH", "")) + phase_rows(root)
                                     + pool_rows(root))
    if not argv:
        return code
    sys.stdout.flush()
    rehearsed = rehearse.main(root)
    return rehearsed if rehearsed == 2 else max(code, rehearsed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
