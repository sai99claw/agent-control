"""Quota cooldowns: one machine-wide file of commands that are out of quota until a known reset.

When an agent run ends out of quota and the CLI's message names a reset, the command's record
goes here; every agent start on the machine (any role, any project) skips that command until then.

The file is $AC_COOLDOWN_FILE, else ~/.agent-control/cooldown.json, where ~ is the user's home from the user
database, never $HOME (as for the accounts registry):
{"version": 1, "commands": {<key>: {"state": "quota", "until", "since", "text", "project", "role"}}}.
A command's key is the program's basename plus its --model value ("claude opus"): one program and
model share one record across roles, efforts and projects.

A program whose login is missing or expired has the record {"state": "needs_login", "since",
"text", "project", "role"} (no until) under its basename alone (one login per program, D-102): it
parks every --model of that program until the record is removed (`actl tickets login-ok`). It
replaces a quota record of the same key; a quota hit never replaces it.

A command whose account needs a human (a credit balance that is too low) has the record
{"state": "needs_human", "since", "text", "project", "role"} (no until) under its argv[0] exactly
as the chain configures it (a path stays a path): it parks only that command, every --model of it,
until `actl tickets login-ok` removes the record. It replaces a quota record of the same key; a
quota hit never replaces it, and a needs_login record of the same key stays as it is.

An adapter command (`devloop/adapters/<cli> --account <cli>/<name> ...`, accounts.account_of) is
keyed by its account id instead (#188): quota under "<id>" plus " <model>" ("claude/a1 opus"),
needs_login and needs_human under "<id>" alone, so one account's quota, login or credit parks
only that account, never another account of the same CLI.

The lock is a separate file, <path>.lock (created when missing, never deleted or replaced): the
data file is rewritten whole by replacing it (osx.write_json), and a flock on a replaced file would
stop counting. LOCK_EX on it is held only while the data file is read and rewritten. A missing,
unreadable or broken data file counts as no record; a failed write prints one line on stderr.
"""

import calendar
import fcntl
import os
import sys
import time

from . import accounts, osx

ENV = "AC_COOLDOWN_FILE"
FMT = "%Y-%m-%dT%H:%M:%SZ"


def path():
    p = os.environ.get(ENV)
    if p:
        return os.path.abspath(p)
    return os.path.join(accounts.real_home(), ".agent-control", "cooldown.json")


def key(argv):
    """The account id of an adapter command, else the basename of argv[0]; plus " <model>" when
    argv has a --model value."""
    out = accounts.account_of(argv) or os.path.basename(argv[0])
    if "--model" in argv:
        i = argv.index("--model")
        if i + 1 < len(argv):
            out += " " + argv[i + 1]
    return out


def login_key(argv):
    """The key of argv's needs_login record: its account id, else its program's basename."""
    return accounts.account_of(argv) or os.path.basename(argv[0])


def human_key(argv):
    """The key of argv's needs_human record: its account id, else argv[0] as configured."""
    return accounts.account_of(argv) or argv[0]


def epoch(ts):
    """The epoch of a FMT stamp, or None."""
    try:
        return calendar.timegm(time.strptime(ts, FMT))
    except (TypeError, ValueError):
        return None


def record_key(argv, rec):
    """The key `rec` (a record blocking argv) is stored under: login_key for needs_login, key(argv)
    for quota, else human_key."""
    if rec.get("state") == "needs_login":
        return login_key(argv)
    if rec.get("state") == "quota":
        return key(argv)
    return human_key(argv)


def part(command, state, until):
    """What one parked command waits for, from its record's key, state and until stamp."""
    if state == "quota":
        return "%s until %s" % (command, until)
    if state == "needs_login":
        return "%s needs a login (actl tickets login-ok %s)" % (command, command)
    return "%s needs a human (actl tickets login-ok %s)" % (command, command)


def held_part(argv, rec):
    """One command of a held ticket's line: what its cooldown record waits for."""
    return part(record_key(argv, rec), rec.get("state"), rec.get("until"))


def records():
    """{key: record} from the file; {} when it is missing, unreadable or broken."""
    try:
        data = osx.read_json(path(), None)
    except osx.OSFailure:
        return {}
    commands = data.get("commands") if isinstance(data, dict) else None
    if not isinstance(commands, dict):
        return {}
    return {k: v for k, v in commands.items() if isinstance(v, dict)}


def _cooling(rec, now):
    when = epoch(rec.get("until"))
    return rec.get("state") == "quota" and when is not None and when > now


def _kept(rec, now):
    return _cooling(rec, now) or rec.get("state") in ("needs_login", "needs_human")


def blocking(argv, now):
    """The record that keeps `argv` from starting at `now` (its needs_login record under login_key,
    else its needs_human record under human_key, else its own cooling record), or None."""
    recs = records()
    login = recs.get(login_key(argv))
    if login is not None and login.get("state") == "needs_login":
        return login
    human = recs.get(human_key(argv))
    if human is not None and human.get("state") == "needs_human":
        return human
    rec = recs.get(key(argv))
    return rec if rec is not None and _cooling(rec, now) else None


def _rewrite(name, change):
    """Under the lock: change(commands, now) on the kept records (expired ones dropped); a True
    return writes them back. Returns what change returned, or None when the file cannot be written."""
    target = path()
    try:
        osx.makedirs(os.path.dirname(target))
        fd = os.open(target + ".lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            now = time.time()
            commands = {k: v for k, v in records().items() if _kept(v, now)}
            out = change(commands, now)
            if out:
                osx.write_json(target, {"version": 1, "commands": commands})
            return out
        finally:
            os.close(fd)            # closing the only fd of the description drops the flock
    except (OSError, osx.OSFailure) as exc:
        print("cooldown: cannot record %s in %s (%s)" % (name, target, exc), file=sys.stderr)
        return None


def record_quota(argv, until, text, project, role):
    """Set the record of argv's key (quota until epoch `until`), dropping expired records; a
    needs_login or needs_human record of that key stays as it is."""
    def change(commands, now):
        old = commands.get(key(argv))
        if old is not None and old.get("state") in ("needs_login", "needs_human"):
            return False
        commands[key(argv)] = {"state": "quota", "until": time.strftime(FMT, time.gmtime(until)),
                               "since": time.strftime(FMT, time.gmtime(now)), "text": text[:200],
                               "project": project, "role": role}
        return True
    _rewrite(key(argv), change)


def record_login(argv, text, project, role):
    """Park argv's program (login_key: its account id, else its basename) as needs_login. True when
    this call made the transition (the program had no needs_login record before, read under the lock)."""
    program = login_key(argv)

    def change(commands, now):
        old = commands.get(program)
        if old is not None and old.get("state") == "needs_login":
            return False
        commands[program] = {"state": "needs_login", "since": time.strftime(FMT, time.gmtime(now)),
                             "text": text[:200], "project": project, "role": role}
        return True
    return bool(_rewrite(program, change))


def record_human(argv, text, project, role):
    """Park human_key(argv) (its account id, else argv[0] as configured) as needs_human. True when
    this call made the transition (no needs_human or needs_login record under that key before, read
    under the lock)."""
    name = human_key(argv)

    def change(commands, now):
        old = commands.get(name)
        if old is not None and old.get("state") in ("needs_login", "needs_human"):
            return False
        commands[name] = {"state": "needs_human", "since": time.strftime(FMT, time.gmtime(now)),
                          "text": text[:200], "project": project, "role": role}
        return True
    return bool(_rewrite(name, change))


def human_names():
    """The sorted keys with a needs_human record."""
    return sorted(k for k, v in records().items() if v.get("state") == "needs_human")


def clear_human(command, exact=False):
    """Remove, under the lock, every needs_human record whose key is `command` or (unless `exact`)
    has its basename. True when it removed one."""
    base = os.path.basename(command)

    def change(commands, now):
        gone = [k for k, v in commands.items() if v.get("state") == "needs_human"
                and (k == command or (not exact and os.path.basename(k) == base))]
        for k in gone:
            del commands[k]
        return bool(gone)
    return bool(_rewrite(command, change))


def login_names():
    """The sorted names with a needs_login record."""
    return sorted(k for k, v in records().items() if v.get("state") == "needs_login")


def clear_login(name):
    """Remove the needs_login record of `name` under the lock. True when it removed one."""
    def change(commands, now):
        rec = commands.get(name)
        if rec is None or rec.get("state") != "needs_login":
            return False
        del commands[name]
        return True
    return bool(_rewrite(name, change))
