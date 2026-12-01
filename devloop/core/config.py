"""Where things are and how the project wants the loop run.

Project settings live in `<project>/board/config.json` under the key "devloop"; everything has a
default except `release` (D-080: a project must ship a release script; the controller only calls
it). `hard_block` is the project's existing top-level list.
"""

import json
import os
import sys

from . import accounts, agents as agents_mod, cooldown, machine, osx, phase as phase_mod
from .gitx import Git

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # .../loop
AC_HOME = os.path.dirname(HERE)                                      # the agent-control clone
LOCAL_MEMORY = (".devloop", "memory")                                # D-109: default memory folder, under the root
READ_ONLY_ROLES = ("creator", "reviewer", "consolidator", "consolidator_peer")   # claude without Edit


def claude(model, effort, edit=True):
    """A headless Claude Code command. Read-only roles may still Write (their hand-in file)."""
    tools = ["Read", "Edit", "Write", "Glob", "Grep", "Bash"] if edit else ["Read", "Write", "Glob", "Grep", "Bash"]
    return ["claude", "-p", "--model", model, "--effort", effort, "--permission-mode", "acceptEdits",
            "--allowedTools"] + tools + ["--output-format", "json"]


# The chain a simple ticket's role runs instead (D-075 complexity); configured as [] or null it
# falls back to the role's own chain.
SIMPLE_CHAINS = {"worker": "worker_simple", "verifier": "verifier_simple"}

# Each role: a chain of commands, tried in order (D-049 ②; a chain entry may also be a tier
# {"rotate": [command, ...]} whose members take turns per chain start, #180; the user's defaults in D-084:
# worker opus medium, simple tickets sonnet medium, opener opus extra-high; a simple ticket's
# verifier runs verifier_simple, sonnet medium, like its worker). The consolidator
# is the higher model (D-013) with opus as its fallback.
DEFAULT_AGENTS = {
    "creator": [claude("opus", "xhigh", edit=False)],
    "worker": [claude("opus", "medium")],
    "worker_simple": [claude("sonnet", "medium")],
    "verifier": [claude("opus", "medium")],
    "verifier_simple": [claude("sonnet", "medium")],
    "reviewer": [claude("opus", "medium", edit=False)],
    "fixer": [claude("opus", "medium")],
    "consolidator": [claude("fable", "medium", edit=False), claude("opus", "medium", edit=False)],
    "consolidator_peer": [claude("opus", "medium", edit=False)],
}


def starter_agents(registry):
    """`actl init`'s starter devloop.agents (#219): per role of DEFAULT_AGENTS, one accounts entry per
    default command, naming the registry's usable accounts in (priority, id) order with that command's
    claude model and effort; None when the registry has no usable account. An account of another
    CLI is named only when its registry file gives its model: every command names its model (D-113)."""
    ids = [a["id"] for a in accounts.select(registry, ["*"]) if a["cli"] == "claude" or a["model"]]
    if not ids:
        return None
    block = {}
    for role, chain in DEFAULT_AGENTS.items():
        block[role] = []
        for argv in chain:
            entry = {"accounts": list(ids)}
            if "--model" in argv:
                entry["model"] = {"claude": agents_mod.model_of(argv)}
            if agents_mod.effort_of(argv) is not None:
                entry["effort"] = agents_mod.effort_of(argv)
            block[role].append(entry)
    return block

# The one list of devloop.* keys (#42): (key, type, default). scripts/project_config.py derives its
# devloop.* schema rows from it (check and doctor type every key here); DEFAULTS is its defaults.
# Types: int (not bool), number (int or float, not bool), bool, string, list, object; a trailing ?
# also allows null. A REQUIRED key's None default means "missing" (the project must set it).
KEYS = [
    ("pool", "string?", None),                  # default <AC_HOME>/pools/<project name>
    ("pool_branch", "string", "main"),
    ("pool_remote", "string?", "origin"),
    ("main_branch", "string", "main"),
    ("remote", "string?", "origin"),            # code remote to push main to; null = local only
    ("worktrees", "string?", None),             # default <project>/../<project name>-devloop
    ("max_parallel", "int", 2),
    ("max_rounds", "int", 3),
    ("issuer_timeout_seconds", "number", 3 * 3600),
    ("agent_timeout_seconds", "number", 3600),
    ("quota_retry_seconds", "int", 1800),       # wait after an agent hit its usage limit when its message names no reset
    ("no_credit_recheck_hours", "number", 6),   # #33: a command whose credit is too low is tried again this many hours on
    ("handoff_wait_minutes", "number?", 30),    # an issuer hands its ticket off instead of a parked wait longer than this;
                                                # null = issuers wait as before
    ("max_unmeasured_red_checks", "int", 2),    # a ticket whose red check ended unmeasured in this many rounds in a row
                                                # stops as env (one env page naming the red-check log)
    ("max_same_red_checks", "int", 2),          # the red check rejecting the same case for the same reason in this many
                                                # rounds in a row sends the ticket to the opener (source "red check")
    ("regression_timeout_seconds", "number", 3 * 3600),
    ("poll_seconds", "number", 10),
    ("release", "string", None),                # required: shell command run at the landed sha
    ("release_timeout_seconds", "number", 3600), # time limit of the release command at landing
    ("notify", "string?", None),                # shell command run (detached) for every new decision, env or idle page
    ("notify_remind_hours", "number?", 2),      # an unread decision or env page is pushed again this many hours after
                                                # its last push (by a running controller); null = no reminders
    ("notify_remind_max", "int", 3),            # at most this many reminders per page
    ("worktree_setup", "string?", None),        # D-091 item 10: shell command run in every new worktree devloop
                                                # makes (cwd = the worktree, AC_ROOT = the project); null = nothing
    ("preview_command", "string?", None),       # #45: shell command run (60 s limit) in a worktree at the verified sha of a
                                                # group with a verify "manual" ticket; what it prints (a URL or a file
                                                # path) is shown on the group's manual-check page; null = no preview
    ("base_tests", "list?", None),              # D-073 ①: ids of the ~1 minute base set; default tests.unittest.base
    ("rehearse_ids", "object?", None),          # #216: actl doctor --rehearse's layers, {layer name: one test id};
                                                # null = one layer `base` (the base ids)
    ("rehearse_ignored_files", "list", [".env*"]), # #217: fnmatch patterns of gitignored files the rehearsal names
                                                # when the main checkout has them and a worktree lacks them; [] = off
    ("code_map", "bool", True),                 # D-038 / D-115: every agent start gets a code map built from its tree
                                                # in <run_dir>/code-map.md; false = off
    ("required_fields", "object", {}),          # extra ticket fields the opener must fill: {"name": "what to write"}
    ("unlimited_tokens", "bool", False),        # D-084 Q1: when true, memory consolidation is a two-model discussion
    ("machine_slots", "int?", None),            # at most N agent / test runs at once on the machine; null = no limit
    ("regression_exclusive", "bool", False),    # true: a regression runs alone on the machine (needs machine_slots)
    ("slot_wait_seconds", "int?", 3600),        # #35: longest wait for a machine slot by an agent, the issuer's test runs
                                                # and the rehearsal (then it reports the holders); null = no limit
    ("accounts_dir", "string?", None),          # #184: the accounts registry; null = ~/.agent-control/accounts (pwd home)
    ("memory", "string?", None),                # D-088 / D-109: folder of the role/model/project memory files; null =
                                                # <root>/.devloop/memory (a local git repository of its own), relative =
                                                # against the project root; a folder in the root must have its own .git
    ("memory_reweigh_days", "number?", 14),     # #39 / D-108: a memory file not consolidated for this many days is
                                                # re-weighed even with no lesson waiting; null = off
    ("no_reverify_paths", "list", ["memory/", "docs/DECISIONS.md", "docs/HANDOFF.md"]),
                                                # D-090: when main moved after verification only in these paths,
                                                # the controller merges main in and lands without a second regression
    ("host_sample_seconds", "int?", 60),        # #44: the controller samples the machine into <worktrees>/runs/host/
                                                # <hostname>.jsonl every N seconds; null = off
    ("min_free_memory_gib", "number?", 1),      # #145: below this much available memory (GiB) the controller starts
                                                # no new agent or regression; null = off
    ("prices", "object?", None),                # model name -> {"input", "cached_input", "output"} US dollars per
                                                # million tokens, for codex cost rows; null/{} = dollars unknown
    ("delegate_reading", "list", []),           # #181: roles whose runs hand bulk reading to a subagent on delegate_model
    ("delegate_model", "string", "haiku"),      # #181: the subagent's model (claude: CLAUDE_CODE_SUBAGENT_MODEL)
    ("revise_effort", "string?", "medium"),     # the revising opener's (actl new --revise) effort on the creator
                                                # chain; null = the chain's own effort (creator: xhigh)
    ("agy_efforts", "object", {}),              # #189: agy model -> the highest effort it offers (adapter --max-effort)
    ("agy_chrome_shim", "string?", None),       # #189: absolute path of the Chrome program agy accounts wrap; null = none
    ("sandbox", "string?", None),               # #44: null/"off" | "auto" | "bwrap" | "sandbox-exec": agents write only
                                                # their cwd, run dir, temp dir and account folder (core/sandbox.py)
    ("sandbox_writable", "list", []),           # #44: more paths sandboxed agents may write (absolute or ~/...)
    ("phase", "string", "iterate"),             # D-114: "explore" | "iterate" | "stable", the starting phase;
                                                # `actl phase set` (the pool's phase.json) wins once used
    ("agents", "object", DEFAULT_AGENTS),
]
DEFAULTS = {key: default for key, _, default in KEYS}
REQUIRED = ("release",)
KIND_WORDS = {"int": "a whole number", "number": "a number", "bool": "true or false",
              "string": "a string", "list": "a list", "object": "an object"}


def type_ok(value, kind):
    """Whether value has the KEYS type `kind` (also scripts/project_config.py's schema types)."""
    if kind.endswith("?"):
        return value is None or type_ok(value, kind[:-1])
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, {"bool": bool, "string": str, "list": list, "object": dict}[kind])


class Config:
    def __init__(self, root=None):
        self.home = AC_HOME
        self.root = root or project_root()
        self.name = os.path.basename(self.root.rstrip(os.sep))
        raw = osx.read_json(os.path.join(self.root, "board", "config.json"), {}) or {}
        loop = raw.get("devloop") or {}
        if not isinstance(loop, dict):
            raise osx.OSFailure("board/config.json: \"devloop\" must be an object")
        self.raw = raw
        self.values = dict(DEFAULTS)
        self.values.update({k: v for k, v in loop.items() if k != "agents"})
        agents = dict(DEFAULTS["agents"])
        agents.update(loop.get("agents") or {})
        self.values["agents"] = agents
        slots = self.values.get("machine_slots")
        if slots is not None and (isinstance(slots, bool) or not isinstance(slots, int) or slots < 1):
            raise osx.OSFailure("board/config.json devloop.machine_slots must be null or a whole number "
                                ">= 1, not %r" % (slots,))
        mem = self.values.get("memory")
        if mem is not None and not (isinstance(mem, str) and mem):
            raise osx.OSFailure("board/config.json devloop.memory must be null or a folder path (a "
                                "non-empty string), not %r" % (mem,))
        if mem is not None:
            self._check_memory_folder(mem)
        days = self.values.get("memory_reweigh_days")
        if days is not None and (isinstance(days, bool) or not isinstance(days, (int, float)) or not days > 0):
            raise osx.OSFailure("board/config.json devloop.memory_reweigh_days must be null or a number of "
                                "days > 0, not %r" % (days,))
        acc = self.values.get("accounts_dir")
        if acc is not None and not (isinstance(acc, str) and (os.path.isabs(acc) or acc.startswith("~/"))):
            raise osx.OSFailure("board/config.json devloop.accounts_dir must be null or a folder outside "
                                "every repository, given as an absolute path or one starting with ~/, "
                                "not %r" % (acc,))
        setup = self.values.get("worktree_setup")
        if setup is not None and not (isinstance(setup, str) and setup):
            raise osx.OSFailure("board/config.json devloop.worktree_setup must be null or a shell "
                                "command (a non-empty string), not %r" % (setup,))
        preview = self.values.get("preview_command")
        if preview is not None and not (isinstance(preview, str) and preview):
            raise osx.OSFailure("board/config.json devloop.preview_command must be null or a shell "
                                "command (a non-empty string), not %r" % (preview,))
        rehearse = self.values.get("rehearse_ids")
        if rehearse is not None and not (isinstance(rehearse, dict) and rehearse and all(
                isinstance(k, str) and k and isinstance(v, str) and v for k, v in rehearse.items())):
            raise osx.OSFailure("board/config.json devloop.rehearse_ids must be null or a non-empty object "
                                "of layer name -> one test id (both non-empty strings), not %r" % (rehearse,))
        ignored = self.values.get("rehearse_ignored_files")
        if not (isinstance(ignored, list) and all(isinstance(p, str) and p for p in ignored)):
            raise osx.OSFailure("board/config.json devloop.rehearse_ignored_files must be a list of "
                                "non-empty fnmatch patterns ([] = off), not %r" % (ignored,))
        notify = self.values.get("notify")
        if notify is not None and not (isinstance(notify, str) and notify):
            raise osx.OSFailure("board/config.json devloop.notify must be null or a shell "
                                "command (a non-empty string), not %r" % (notify,))
        hours = self.values.get("notify_remind_hours")
        if hours is not None and not (isinstance(hours, (int, float)) and not isinstance(hours, bool)
                                      and hours > 0):
            raise osx.OSFailure("board/config.json devloop.notify_remind_hours must be null or a "
                                "number of hours > 0, not %r" % (hours,))
        recheck = self.values.get("no_credit_recheck_hours")
        if not (isinstance(recheck, (int, float)) and not isinstance(recheck, bool) and recheck > 0):
            raise osx.OSFailure("board/config.json devloop.no_credit_recheck_hours must be a number of "
                                "hours > 0, not %r" % (recheck,))
        wait = self.values.get("handoff_wait_minutes")
        if wait is not None and not (isinstance(wait, (int, float)) and not isinstance(wait, bool) and wait > 0):
            raise osx.OSFailure("board/config.json devloop.handoff_wait_minutes must be null or a "
                                "number of minutes > 0, not %r" % (wait,))
        unmeasured = self.values.get("max_unmeasured_red_checks")
        if isinstance(unmeasured, bool) or not isinstance(unmeasured, int) or unmeasured < 1:
            raise osx.OSFailure("board/config.json devloop.max_unmeasured_red_checks must be a whole "
                                "number >= 1, not %r" % (unmeasured,))
        same = self.values.get("max_same_red_checks")
        if isinstance(same, bool) or not isinstance(same, int) or same < 1:
            raise osx.OSFailure("board/config.json devloop.max_same_red_checks must be a whole "
                                "number >= 1, not %r" % (same,))
        poll = self.values.get("poll_seconds")
        if type_ok(poll, "number") and not poll > 0:      # a wrong type is the generic check's
            raise osx.OSFailure("board/config.json devloop.poll_seconds must be a number of seconds "
                                "> 0, not %r" % (poll,))
        parallel = self.values.get("max_parallel")
        if type_ok(parallel, "int") and parallel < 1:
            raise osx.OSFailure("board/config.json devloop.max_parallel must be a whole number >= 1, "
                                "not %r" % (parallel,))
        most = self.values.get("notify_remind_max")
        if not (isinstance(most, int) and not isinstance(most, bool) and most >= 1):
            raise osx.OSFailure("board/config.json devloop.notify_remind_max must be a whole number "
                                ">= 1, not %r" % (most,))
        prices = self.values.get("prices")
        if prices is not None:
            if not isinstance(prices, dict):
                raise osx.OSFailure("board/config.json devloop.prices must be null or an object of "
                                    "model name -> prices, not %r" % (prices,))
            for model, entry in prices.items():
                if not isinstance(entry, dict):
                    raise osx.OSFailure("board/config.json devloop.prices[%r] must be an object with "
                                        "input, cached_input and output, not %r" % (model, entry))
                for key in ("input", "cached_input", "output"):
                    price = entry.get(key)
                    if key not in entry or isinstance(price, bool) or not isinstance(price, (int, float)) \
                            or not price >= 0:
                        raise osx.OSFailure("board/config.json devloop.prices[%r].%s must be a number "
                                            ">= 0 (US dollars per million tokens), not %r"
                                            % (model, key, entry.get(key)))
        nrv = self.values.get("no_reverify_paths")
        if not (isinstance(nrv, list) and all(isinstance(p, str) and p for p in nrv)):
            raise osx.OSFailure("board/config.json devloop.no_reverify_paths must be a list of "
                                "non-empty path strings ([] turns it off), not %r" % (nrv,))
        self.values["no_reverify_paths"] = list(nrv)
        every = self.values.get("host_sample_seconds")
        if every is not None and (isinstance(every, bool) or not isinstance(every, int) or every < 1):
            raise osx.OSFailure("board/config.json devloop.host_sample_seconds must be null or a whole "
                                "number >= 1, not %r" % (every,))
        gib = self.values.get("min_free_memory_gib")
        if gib is not None and (isinstance(gib, bool) or not isinstance(gib, (int, float)) or not gib > 0):
            raise osx.OSFailure("board/config.json devloop.min_free_memory_gib must be null or a number "
                                "> 0 (GiB), not %r" % (gib,))
        slot_wait = self.values.get("slot_wait_seconds")
        if slot_wait is not None and (isinstance(slot_wait, bool) or not isinstance(slot_wait, int)
                                      or slot_wait < 1):
            raise osx.OSFailure("board/config.json devloop.slot_wait_seconds must be null or a whole "
                                "number of seconds >= 1, not %r" % (slot_wait,))
        exclusive = self.values.get("regression_exclusive")
        if not isinstance(exclusive, bool):
            raise osx.OSFailure("board/config.json devloop.regression_exclusive must be true or false, "
                                "not %r" % (exclusive,))
        if exclusive and slots is None:
            raise osx.OSFailure("board/config.json devloop.regression_exclusive is true but "
                                "devloop.machine_slots is not set: exclusivity is counted in slots, "
                                "so it needs a slot count")
        retry = self.values.get("quota_retry_seconds")
        if isinstance(retry, bool) or not isinstance(retry, int) or retry < 1:
            raise osx.OSFailure("board/config.json devloop.quota_retry_seconds must be a whole number "
                                ">= 1, not %r" % (retry,))
        names = sorted(DEFAULT_AGENTS)
        roles = self.values.get("delegate_reading")
        if not (isinstance(roles, list) and all(isinstance(r, str) and r in names for r in roles)):
            raise osx.OSFailure("board/config.json devloop.delegate_reading must be a list of role names "
                                "(%s), not %r" % (", ".join(names), roles))
        model = self.values.get("delegate_model")
        if not (isinstance(model, str) and model):
            raise osx.OSFailure("board/config.json devloop.delegate_model must be a model name (a "
                                "non-empty string), not %r" % (model,))
        revise_effort = self.values.get("revise_effort")
        if revise_effort is not None and revise_effort not in agents_mod.EFFORTS:
            raise osx.OSFailure("board/config.json devloop.revise_effort must be null or one of %s, not %r"
                                % (", ".join(agents_mod.EFFORTS), revise_effort))
        efforts = self.values.get("agy_efforts")
        if not (isinstance(efforts, dict) and all(isinstance(k, str) and k and v in agents_mod.EFFORTS
                                                  for k, v in efforts.items())):
            raise osx.OSFailure("board/config.json devloop.agy_efforts must be an object of agy model -> "
                                "the highest effort it offers (low, medium, high, xhigh, max), not %r"
                                % (efforts,))
        shim = self.values.get("agy_chrome_shim")
        if shim is not None and not (isinstance(shim, str) and os.path.isabs(shim)):
            raise osx.OSFailure("board/config.json devloop.agy_chrome_shim must be null or the absolute "
                                "path of the Chrome program to wrap, not %r" % (shim,))
        phase = self.values.get("phase")
        if phase not in phase_mod.PHASES:
            raise osx.OSFailure('board/config.json devloop.phase must be "explore", "iterate" or "stable", '
                                'not %r' % (phase,))
        box = self.values.get("sandbox")
        if box not in ("off", "auto", "bwrap", "sandbox-exec") and box is not None:
            raise osx.OSFailure('board/config.json devloop.sandbox must be null, "off", "auto", "bwrap" '
                                'or "sandbox-exec", not %r' % (box,))
        writable = self.values.get("sandbox_writable")
        if not (isinstance(writable, list) and all(
                isinstance(p, str) and (os.path.isabs(p) or p.startswith("~/")) for p in writable)):
            raise osx.OSFailure("board/config.json devloop.sandbox_writable must be a list of absolute "
                                "paths or paths starting with ~/, not %r" % (writable,))
        # Every key the checks above do not word more precisely: its KEYS type (#42).
        for key, kind, _ in KEYS:
            value = self.values.get(key)
            if key in REQUIRED and value is None:
                continue
            if not type_ok(value, kind):
                raise osx.OSFailure("board/config.json devloop.%s must be %s%s, not %r" % (
                    key, "null or " if kind.endswith("?") else "", KIND_WORDS[kind.rstrip("?")], value))
        hb = raw.get("hard_block") or {}
        self.hard_paths = list(hb.get("paths") or [])
        self.hard_patterns = list(hb.get("patterns") or [])

    def __getattr__(self, key):
        values = self.__dict__.get("values", {})
        if key in values:
            return values[key]
        raise AttributeError(key)

    @property
    def pool_path(self):
        path = self.values.get("pool") or os.path.join(self.home, "pools", self.name)
        return path if os.path.isabs(path) else os.path.join(self.home, path)

    @property
    def memory_dir(self):
        """The folder holding memory/role, memory/model and project.md, as an absolute path."""
        path = self.values.get("memory")
        if path is None or getattr(self, "_memory_legacy", False):
            return os.path.join(self.root, *LOCAL_MEMORY)
        return self._memory_setting()

    def _memory_setting(self):
        path = self.values.get("memory")
        return os.path.normpath(path if os.path.isabs(path) else os.path.join(self.root, path))

    @property
    def legacy_memory_dir(self):
        """The legacy devloop.memory folder inside the checkout (_check_memory_folder), else None:
        the migration into the local repository takes its files first (memory.old_places). The
        checkout's root itself is never one (its project.md is not memory)."""
        if not getattr(self, "_memory_legacy", False):
            return None
        folder = self._memory_setting()
        return None if os.path.realpath(folder) == os.path.realpath(self.root) else folder

    def _check_memory_folder(self, value):
        """D-109: live memory is never committed into the project's own branch, so a devloop.memory
        folder inside the project root must be a git repository of its own (or the default)."""
        folder, root = os.path.realpath(self.memory_dir), os.path.realpath(self.root)
        inside = folder == root or folder.startswith(root.rstrip(os.sep) + os.sep)
        if (not inside or folder == os.path.realpath(os.path.join(self.root, *LOCAL_MEMORY))
                or (folder != root and os.path.exists(os.path.join(folder, ".git")))):
            return
        # A legacy setting (memory committed in the project's own checkout, e.g. "memory") is not
        # refused, so a project keeps running after updating agent-control: its memory moves to the
        # default local repository (which takes <root>/memory/'s files once) and one warning says so.
        self._memory_legacy = True
        sys.stderr.write(
            "devloop: board/config.json devloop.memory %r is a folder inside the project checkout that is "
            "not a git repository of its own; live memory now lives in the local repository %s/ (D-109), "
            "which took that folder's files once and leaves them in place. Remove devloop.memory to "
            "silence this.\n" % (value, "/".join(LOCAL_MEMORY)))

    @property
    def worktree_root(self):
        path = self.values.get("worktrees") or os.path.join(
            os.path.dirname(self.root.rstrip(os.sep)), self.name + "-devloop")
        return path if os.path.isabs(path) else os.path.join(self.root, path)

    def runs_dir(self, *parts):
        return osx.makedirs(os.path.join(self.worktree_root, "runs", *parts))

    def agent_entries(self, role):
        """A role's chain as a list of entries, each a list of commands: a command entry is a
        one-command list, a tier {"rotate": [command, ...]} is its members in configured order, and
        an accounts entry {"accounts": [pattern, ...], "model": ..., "effort": ...} becomes one entry
        per priority level of the registry's matching accounts (#189), read at every call."""
        name = role
        value = self.values["agents"].get(role)
        if role in SIMPLE_CHAINS.values() and not value:
            name = next(full for full, simple in SIMPLE_CHAINS.items() if simple == role)
            value = self.values["agents"].get(name)
        where = "board/config.json devloop.agents.%s" % name

        def command(c):
            return isinstance(c, list) and bool(c) and all(isinstance(x, str) for x in c)

        if isinstance(value, dict) and "accounts" in value:
            self._check_accounts_entry(where, value)
            return self._expand(name, role, [value], where, single=True)
        if not (isinstance(value, list) and value):
            raise osx.OSFailure("%s must be a command (a list of strings) or a chain (a list of commands "
                                "and {\"rotate\": [command, ...]} tiers), not %s" % (where, json.dumps(value)))
        if command(value):
            _check_model(where, value)
            return [[list(value)]]
        for i, entry in enumerate(value):
            if isinstance(entry, dict) and "accounts" in entry:
                self._check_accounts_entry("%s[%d]" % (where, i), entry)
                continue
            if not (command(entry) or (isinstance(entry, dict) and list(entry) == ["rotate"])):
                raise osx.OSFailure("%s[%d] must be a command (a list of strings) or a tier {\"rotate\": "
                                    "[command, ...]}, not %s" % (where, i, json.dumps(entry)))
            if command(entry):
                continue
            members = entry["rotate"]
            if not (isinstance(members, list) and members):
                raise osx.OSFailure("%s[%d].rotate must be a non-empty list of commands, not %s"
                                    % (where, i, json.dumps(members)))
            for j, m in enumerate(members):
                if not command(m):
                    raise osx.OSFailure("%s[%d].rotate[%d] must be a command (a list of strings), not %s"
                                        % (where, i, j, json.dumps(m)))
            keys = [cooldown.key(m) for m in members]
            for k in range(len(keys)):
                for j in range(k):
                    if keys[j] == keys[k]:
                        raise osx.OSFailure("%s[%d].rotate[%d] and rotate[%d] share the cooldown key %s "
                                            "(one quota record skips both); give each member its own "
                                            "program name or --model" % (where, i, j, k, json.dumps(keys[k])))
        for i, entry in enumerate(value):     # D-113, after every shape check
            if command(entry):
                _check_model("%s[%d]" % (where, i), entry)
            elif "rotate" in entry and "accounts" not in entry:
                for j, m in enumerate(entry["rotate"]):
                    _check_model("%s[%d].rotate[%d]" % (where, i, j), m)
        return self._expand(name, role, value, where)

    def _check_accounts_entry(self, where, entry):
        """Refuse a malformed accounts entry (keys, accounts, model, effort, in that order)."""
        for key in entry:
            if key not in ("accounts", "model", "effort"):
                raise osx.OSFailure("%s has the unknown key %s; an accounts entry takes \"accounts\", "
                                    "\"model\" and \"effort\"" % (where, json.dumps(key)))
        pats = entry["accounts"]
        if not (isinstance(pats, list) and pats and all(isinstance(p, str) and p for p in pats)):
            raise osx.OSFailure("%s.accounts must be a non-empty list of account patterns such as "
                                "\"claude/*\", not %s" % (where, json.dumps(pats)))
        model = entry.get("model")
        if not (model is None or (isinstance(model, str) and model) or (
                isinstance(model, dict) and all(_model_key(k) and isinstance(v, str) and v
                                                for k, v in model.items()))):
            raise osx.OSFailure("%s.model must be null, a model name or an object of account id or CLI "
                                "name -> model name, not %s" % (where, json.dumps(model)))
        effort = entry.get("effort")
        if not (effort is None or effort in agents_mod.EFFORTS):
            raise osx.OSFailure("%s.effort must be null or one of low, medium, high, xhigh, max, not %s"
                                % (where, json.dumps(effort)))

    def _expand(self, name, role, value, where, single=False):
        """The checked chain `value` as entries, each accounts entry replaced in place by one entry
        per priority level of the accounts it selects; refuses a chain left with no command, and an
        account the entry gives no model (D-113)."""
        out, patterns, registry = [], [], None
        for i, e in enumerate(value):
            if isinstance(e, dict) and "rotate" in e and "accounts" not in e:
                out.append([list(m) for m in e["rotate"]])
                continue
            if not isinstance(e, dict):
                out.append([list(e)])
                continue
            patterns.extend(e["accounts"])
            if registry is None:
                registry = accounts.registry_dir(self)
            model, effort = e.get("model"), e.get("effort")
            levels = {}
            for a in accounts.select(registry, e["accounts"]):
                if isinstance(model, dict):
                    m = model.get(a["id"]) or model.get(a["cli"]) or a["model"]
                else:
                    m = model or a["model"]
                if not m:
                    at = where if single else "%s[%d]" % (where, i)
                    raise osx.OSFailure(
                        "%s: the accounts entry gives the account %s no model; every agent command must "
                        "name its model (D-113): give the entry \"model\": \"<name>\" or {\"%s\": "
                        "\"<name>\"}, or set \"model\" in that account's registry file"
                        % (at, a["id"], a["cli"]))
                levels.setdefault(a["priority"], []).append(accounts.account_command(
                    self.home, a, role in READ_ONLY_ROLES, m, effort,
                    self.values["agy_efforts"], self.values["agy_chrome_shim"]))
            out.extend(levels[p] for p in sorted(levels))
        if not out:
            raise osx.OSFailure("board/config.json devloop.agents.%s selects no command: no enabled account "
                                "in %s matches %s" % (name, registry, json.dumps(patterns)))
        return out

    def agent_chain(self, role):
        """Every command of a role's chain (agent_entries flattened), in configured order. A role
        may be configured as one command (a list of strings) or a chain of commands and
        {"rotate": [command, ...]} tiers."""
        return [c for entry in self.agent_entries(role) for c in entry]

    def agent(self, role):
        """The first command of a role (its model names the role's model memory)."""
        return self.agent_chain(role)[0]

    @property
    def base_test_ids(self):
        ids = self.values.get("base_tests")
        if ids is None:
            ids = ((self.raw.get("tests") or {}).get("unittest") or {}).get("base") or []
        return [str(i) for i in ids]

    def require_release(self):
        cmd = self.values.get("release")
        if not cmd or not isinstance(cmd, str):
            raise osx.OSFailure(
                "board/config.json devloop.release is missing: every project must have a release "
                "script; the controller only calls it (e.g. \"sh scripts/release.sh\")")
        return cmd

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k not in PARENT_SESSION}
        env.update(AC_HOME=self.home, AC_ROOT=self.root, PYTHONDONTWRITEBYTECODE="1",
                   AC_REPORTS_DIR=os.path.join(self.worktree_root, "reports"),
                   AC_COOLDOWN_FILE=cooldown.path(), AC_MACHINE_DIR=machine.folder(),
                   AC_ACCOUNTS_DIR=accounts.registry_dir(self))
        env.update({k: str(v) for k, v in extra.items() if v is not None})
        return env


# When devloop is started from inside a Claude Code session, these name that session. An agent
# that inherits them reports under the parent's session id and may post into its transcript;
# each agent must be its own session.
PARENT_SESSION = ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_REMOTE_SESSION_ID", "CLAUDE_CODE_REMOTE_SDK_URL",
                  "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_SYNC_SESSION_REFS",
                  "CLAUDE_CODE_POST_FOR_SESSION_INGRESS_V2", "CLAUDE_CODE_MESSAGING_SOCKET",
                  "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_PID")


def _check_model(where, argv):
    """Refuse a configured command that names no model: every agent command, a project wrapper
    script too, must carry `--model <name>` (D-113)."""
    if agents_mod.model_of(argv) is None:
        raise osx.OSFailure(
            "%s: the command %s names no model; every agent command must name its model (D-113): "
            "add \"--model\", \"<name>\" to it (a wrapper script passes it on)" % (where, json.dumps(argv)))


def _model_key(k):
    """Whether k names a CLI or an account id '<cli>/<name>' (a model object's key)."""
    cli, _, rest = k.partition("/")
    return cli in accounts.CLIS and (not _ or bool(rest))


def project_root():
    """AC_ROOT, else the main repository of the current directory."""
    env = os.environ.get("AC_ROOT")
    if env:
        return os.path.abspath(env)
    try:
        return Git(os.getcwd()).common_root()
    except osx.OSFailure:
        raise osx.OSFailure("not inside a git repository and AC_ROOT is not set")


def pool_for(cfg):
    from .pool import Pool
    notify = cfg.values.get("notify")
    return Pool(cfg.pool_path, branch=cfg.pool_branch, remote=cfg.pool_remote, root=os.path.realpath(cfg.root),
                notify=(notify, cfg.root, os.path.join(cfg.worktree_root, "runs", "notify.log"))
                if notify else None)
