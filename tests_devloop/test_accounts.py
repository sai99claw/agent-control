"""accounts: the registry, actl accounts, the agy, claude and codex adapters, per-account parks and account chains"""

import importlib.util
import json
import os
import pwd
import shlex
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, HERE, HOME, LOOP, ROLES, TESTS, GitIsolatedCase, LoopCase, git, own_origin  # noqa: E402,F401
from core import osx  # noqa: E402


class T184Acceptance(LoopCase):
    """#184: one accounts registry outside every repository, `actl accounts add` and `actl accounts
    list`. Expected values come from the ticket's acceptance items 1-10, not from the code."""

    FMT = "%Y-%m-%dT%H:%M:%SZ"
    SECRET = "sk-fixture-SECRET-1"
    CFG_ERR = ("board/config.json devloop.accounts_dir must be null or a folder outside every repository, "
               "given as an absolute path or one starting with ~/, not %r")

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["AC_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.cool = os.environ["AC_COOLDOWN_FILE"]
        self.harness_reg = self.env.get("AC_ACCOUNTS_DIR")
        self.reg = os.path.join(self.tmp, "reg")
        self.env["AC_ACCOUNTS_DIR"] = os.environ["AC_ACCOUNTS_DIR"] = self.reg

    # ---------------------------------------------------------------- helpers

    def acc(self):
        self.assertIsNotNone(importlib.util.find_spec("core.accounts"), "devloop/core/accounts.py is missing")
        from core import accounts
        return accounts

    def pw_home(self):
        return pwd.getpwuid(os.getuid()).pw_dir

    def account(self, cli, name, data=None, files=None, reg=None):
        d = os.path.join(reg or self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        if data is not None:
            with open(os.path.join(d, "account.json"), "w") as fh:
                json.dump(data, fh)
        for rel, text in (files or {}).items():
            with open(os.path.join(d, rel), "w") as fh:
                fh.write(text)
        return d

    def key(self, d, text, mode):
        p = os.path.join(d, "key")
        with open(p, "w") as fh:
            fh.write(text)
        os.chmod(p, mode)
        return p

    def by_id(self, rows):
        return {r["id"]: r for r in rows}

    def cli(self, *args, env=None, cwd=None, argv=None):
        script = os.path.join(LOOP, "accounts.py")
        if argv is None:
            self.assertTrue(os.path.exists(script), "devloop/accounts.py is missing")
            argv = ["python3", script]
        try:
            return subprocess.run(argv + list(args), cwd=cwd or self.proj, env=env or self.env,
                                  capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            self.fail("%s %s timed out" % (argv, args))

    def tree(self, top):
        out = []
        for folder, dirs, files in os.walk(top):
            out.append((folder, sorted(dirs), sorted(files)))
        return sorted(out)

    # ---------------------------------------------------------------- item 1

    def test_1_real_home_and_registry(self):
        accounts = self.acc()
        self.assertEqual(accounts.CLIS, ("agy", "claude", "codex"))
        fake = os.path.join(self.tmp, "fakehome")
        os.makedirs(fake)
        os.environ["HOME"] = fake
        os.environ.pop("AC_ACCOUNTS_DIR", None)
        self.assertEqual(accounts.real_home(), self.pw_home())
        default = os.path.join(self.pw_home(), ".agent-control", "accounts")
        self.assertEqual(accounts.registry_dir(), default)
        os.environ["AC_ACCOUNTS_DIR"] = ""
        self.assertEqual(accounts.registry_dir(), default, "an empty AC_ACCOUNTS_DIR counts as unset")
        os.environ.pop("AC_ACCOUNTS_DIR")
        from core.config import Config
        self.config(accounts_dir="~/regs/a")
        self.assertEqual(accounts.registry_dir(Config(self.proj)), os.path.join(self.pw_home(), "regs", "a"))
        self.config(accounts_dir="/abs/r")
        self.assertEqual(accounts.registry_dir(Config(self.proj)), "/abs/r")
        self.config(accounts_dir=None)
        self.assertEqual(accounts.registry_dir(Config(self.proj)), default)
        # the environment wins over the project setting
        self.config(accounts_dir="/abs/r")
        os.environ["AC_ACCOUNTS_DIR"] = self.reg
        self.assertEqual(accounts.registry_dir(Config(self.proj)), self.reg)
        self.assertEqual(accounts.registry_dir(), self.reg)

    # ---------------------------------------------------------------- item 2

    def test_2_config(self):
        from core import config as cfgmod
        self.assertIn("accounts_dir", cfgmod.DEFAULTS)
        self.assertIsNone(cfgmod.DEFAULTS["accounts_dir"])
        for bad in ("accounts", "", 3, ["/x"], True, "regs/~/a"):
            self.config(accounts_dir=bad)
            with self.assertRaises(osx.OSFailure, msg="accepted %r" % (bad,)) as cm:
                cfgmod.Config(self.proj)
            self.assertEqual(str(cm.exception), self.CFG_ERR % (bad,))
        for good in ("~/x", "/abs/r", None):
            self.config(accounts_dir=good)
            cfgmod.Config(self.proj)
        self.config(accounts_dir="/abs/r")
        self.assertEqual(cfgmod.Config(self.proj).env().get("AC_ACCOUNTS_DIR"), self.reg)
        os.environ.pop("AC_ACCOUNTS_DIR")
        self.assertEqual(cfgmod.Config(self.proj).env().get("AC_ACCOUNTS_DIR"), "/abs/r")
        self.config(accounts_dir=None)
        self.assertEqual(cfgmod.Config(self.proj).env().get("AC_ACCOUNTS_DIR"),
                         os.path.join(self.pw_home(), ".agent-control", "accounts"))

    # ---------------------------------------------------------------- item 3

    def test_3_load_all(self):
        accounts = self.acc()
        self.assertEqual(accounts.load_all(os.path.join(self.tmp, "no-such-registry")), [])
        self.account("claude", "a1", {"cli": "claude", "kind": "login", "priority": 2})
        self.account("codex", "b1", {"cli": "codex", "kind": "api_key", "priority": 1, "enabled": False})
        bad = self.account("claude", "bad", {"cli": "codex", "kind": "login"})
        nofile = self.account("claude", "nofile")
        x1 = self.account("agy", "x1", {"cli": "agy", "kind": "oauth"})
        self.account("claude", "p0", {"cli": "claude", "kind": "login"})
        self.account("other", "z1", {"cli": "other", "kind": "login"})
        with open(os.path.join(self.reg, "README"), "w") as fh:
            fh.write("not an account\n")
        rows = accounts.load_all(self.reg)
        self.assertEqual([r["id"] for r in rows],
                         ["codex/b1", "claude/a1", "claude/p0", "agy/x1", "claude/bad", "claude/nofile"])
        keys = {"id", "cli", "name", "dir", "kind", "priority", "enabled", "model", "key_env", "problem"}
        for r in rows:
            self.assertEqual(set(r), keys, r["id"])
        got = self.by_id(rows)
        self.assertEqual(got["codex/b1"], {
            "id": "codex/b1", "cli": "codex", "name": "b1", "dir": os.path.join(self.reg, "codex", "b1"),
            "kind": "api_key", "priority": 1, "enabled": False, "model": None, "key_env": None, "problem": None})
        self.assertEqual(got["claude/p0"]["priority"], 10)
        self.assertIs(got["claude/p0"]["enabled"], True)
        self.assertIsNone(got["claude/a1"]["problem"])
        self.assertEqual(got["claude/bad"]["problem"],
                         '%s/account.json: "cli" must be the folder\'s CLI "claude", not "codex"' % bad)
        self.assertEqual(got["claude/nofile"]["problem"], "%s/account.json is missing" % nofile)
        self.assertEqual(got["agy/x1"]["problem"],
                         '%s/account.json: "kind" must be "login" or "api_key", not "oauth"' % x1)

    # ---------------------------------------------------------------- item 4

    def test_4_read_key(self):
        accounts = self.acc()
        self.assertTrue(issubclass(accounts.KeyProblem, Exception))
        dirs = {}
        for n in ("k1", "k2", "k3", "k4", "k5"):
            dirs[n] = self.account("claude", n, {"cli": "claude", "kind": "api_key"})
        self.key(dirs["k1"], self.SECRET + "\n", 0o600)
        self.key(dirs["k2"], self.SECRET + "\n", 0o644)
        self.key(dirs["k3"], "", 0o600)
        self.key(dirs["k4"], "sk-a sk-b", 0o600)
        got = self.by_id(accounts.load_all(self.reg))
        self.assertEqual(accounts.read_key(got["claude/k1"]), self.SECRET)
        p = {n: os.path.join(d, "key") for n, d in dirs.items()}
        want = {
            "k2": "%s can be read by other users (mode 0644): run chmod 600 %s" % (p["k2"], p["k2"]),
            "k3": "%s is empty: write the API key into it (the key alone on one line)" % p["k3"],
            "k4": "%s holds more than the key: leave the key alone on one line" % p["k4"],
            "k5": ("%s is missing: write the API key into it (the key alone on one line) and run chmod 600 %s"
                   % (p["k5"], p["k5"])),
        }
        for n, text in want.items():
            with self.assertRaises(accounts.KeyProblem, msg=n) as cm:
                accounts.read_key(got["claude/" + n])
            self.assertEqual(str(cm.exception), text)
            self.assertNotIn(self.SECRET, str(cm.exception))
            self.assertNotIn("sk-a", str(cm.exception))

    # ---------------------------------------------------------------- item 5

    def test_5_logged_in(self):
        accounts = self.acc()
        login = lambda cli: {"cli": cli, "kind": "login"}  # noqa: E731
        self.account("claude", "c1", login("claude"), {".credentials.json": "{}"})
        self.account("claude", "c2", login("claude"), {".claude.json": json.dumps({"oauthAccount": {}})})
        self.account("claude", "c3", login("claude"), {".claude.json": "{}"})
        self.account("claude", "c4", login("claude"))
        self.account("codex", "d1", login("codex"), {"auth.json": "{}"})
        self.account("codex", "d2", login("codex"))
        self.account("agy", "e1", login("agy"))
        e2 = self.account("agy", "e2", login("agy"))
        os.makedirs(os.path.join(e2, ".config"))
        got = self.by_id(accounts.load_all(self.reg))
        want = {"claude/c1": True, "claude/c2": True, "claude/c3": False, "claude/c4": False,
                "codex/d1": True, "codex/d2": False, "agy/e1": False, "agy/e2": True}
        for ident, yes in want.items():
            self.assertIs(bool(accounts.logged_in(got[ident])), yes, ident)

    # ---------------------------------------------------------------- item 6

    def test_6_add(self):
        res = self.cli("add", "codex", "b1", "--kind", "api_key", "--priority", "3")
        self.assertEqual(res.returncode, 0, res.stderr)
        d = os.path.join(self.reg, "codex", "b1")
        q = shlex.quote(d)
        self.assertEqual(res.stdout.splitlines(), [
            "added codex/b1 (api_key, priority 3) in %s" % q,
            "write the API key into %s/key (the key alone on one line; keep the file mode 0600)" % q,
            "check with: actl accounts list"])
        for folder in (self.reg, os.path.join(self.reg, "codex"), d):
            self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700, folder)
        k = os.path.join(d, "key")
        self.assertEqual(stat.S_IMODE(os.stat(k).st_mode), 0o600)
        self.assertEqual(os.path.getsize(k), 0)
        with open(os.path.join(d, "account.json"), "rb") as fh:
            self.assertEqual(fh.read(), (json.dumps({"cli": "codex", "kind": "api_key", "priority": 3,
                                                     "enabled": True}, indent=2) + "\n").encode())
        logins = {"claude": "log in with: CLAUDE_CONFIG_DIR=%s claude auth login",
                  "codex": "log in with: CODEX_HOME=%s codex login",
                  "agy": "log in with: HOME=%s agy (start agy under that HOME, sign in, then quit it)"}
        for cli, line in logins.items():
            res = self.cli("add", cli, "l1", "--kind", "login")
            self.assertEqual(res.returncode, 0, res.stderr)
            d = os.path.join(self.reg, cli, "l1")
            q = shlex.quote(d)
            self.assertEqual(res.stdout.splitlines(), [
                "added %s/l1 (login, priority 10) in %s" % (cli, q), line % q, "check with: actl accounts list"])
            self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.reg, cli)).st_mode), 0o700)
            self.assertFalse(os.path.exists(os.path.join(d, "key")))
            with open(os.path.join(d, "account.json"), "rb") as fh:
                self.assertEqual(fh.read(), (json.dumps({"cli": cli, "kind": "login", "priority": 10,
                                                         "enabled": True}, indent=2) + "\n").encode())

    def test_6_add_refusals(self):
        res = self.cli("add", "claude", "a1", "--kind", "login")
        self.assertEqual(res.returncode, 0, res.stderr)
        before = self.tree(self.reg)
        refused = [("claude", "a1", "--kind", "login"),
                   ("gemini", "a2", "--kind", "login"),
                   ("claude", "a/b", "--kind", "login"),
                   ("claude", "a2", "--kind", "oauth"),
                   ("claude", "a2", "--kind", "login", "--priority", "-1"),
                   ("claude", "a2", "--kind", "login", "--priority", "x")]
        for args in refused:
            res = self.cli("add", *args)
            self.assertEqual(res.returncode, 2, (args, res.stdout, res.stderr))
            self.assertTrue(res.stderr.startswith("accounts: "), (args, res.stderr))
            self.assertEqual(len(res.stderr.strip().splitlines()), 1, (args, res.stderr))
            self.assertEqual(self.tree(self.reg), before, args)
        # a missing registry stays missing when the request is refused
        fresh = os.path.join(self.tmp, "fresh")
        res = self.cli("add", "gemini", "a2", "--kind", "login", env=dict(self.env, AC_ACCOUNTS_DIR=fresh))
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertFalse(os.path.exists(fresh))
        # the same registry takes a valid request after the refusals
        res = self.cli("add", "claude", "a2", "--kind", "login", "--priority", "0")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.reg, "claude", "a2")))

    def test_6_add_refuses_registry_in_git_tree(self):
        inside = os.path.join(self.proj, "accounts")
        res = self.cli("add", "claude", "a1", "--kind", "login", env=dict(self.env, AC_ACCOUNTS_DIR=inside))
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertTrue(res.stderr.startswith("accounts: "), res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)
        self.assertIn(os.path.realpath(self.proj), res.stderr)
        self.assertIn("never be committed", res.stderr)
        self.assertFalse(os.path.exists(inside))

    # ---------------------------------------------------------------- item 7

    def test_7_list(self):
        self.account("claude", "a1", {"cli": "claude", "kind": "login", "priority": 2}, {".credentials.json": "{}"})
        b1 = self.account("codex", "b1", {"cli": "codex", "kind": "api_key", "priority": 1, "enabled": False})
        self.key(b1, self.SECRET + "\n", 0o600)
        self.account("agy", "c1", {"cli": "agy", "kind": "login", "priority": 2})
        k1 = self.account("claude", "k1", {"cli": "claude", "kind": "api_key", "priority": 3})
        kp = self.key(k1, self.SECRET + "\n", 0o644)
        zz = self.account("claude", "zz")
        now = time.time()
        until = time.strftime(self.FMT, time.gmtime(now + 600))
        past = time.strftime(self.FMT, time.gmtime(now - 600))
        since = time.strftime(self.FMT, time.gmtime(now - 1200))

        def rec(state, until=None):
            r = {"state": state, "since": since, "text": "t", "project": self.proj, "role": "worker"}
            if until:
                r["until"] = until
            return r
        osx.write_json(self.cool, {"version": 1, "commands": {
            "claude/a1": rec("needs_login"),
            "claude/k1": rec("needs_human"),
            "codex/b1 gpt-x": rec("quota", until),
            "agy/c1": rec("quota", past),
            "claude/a10 gpt-x": rec("quota", until),
        }})
        res = self.cli("list")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "registry: %s" % self.reg,
            "codex/b1 | api_key | priority 1 | disabled | key: yes | quota until %s (gpt-x)" % until,
            "agy/c1 | login | priority 2 | enabled | logged in: no | ready",
            "claude/a1 | login | priority 2 | enabled | logged in: yes | needs login",
            "claude/k1 | api_key | priority 3 | enabled | key: no (%s can be read by other users (mode 0644): "
            "run chmod 600 %s) | needs human" % (kp, kp),
            "claude/zz | broken: %s/account.json is missing" % zz])
        self.assertNotIn(self.SECRET, res.stdout)
        self.assertNotIn(self.SECRET, res.stderr)

    def test_7_list_empty(self):
        empty = os.path.join(self.tmp, "empty")
        res = self.cli("list", env=dict(self.env, AC_ACCOUNTS_DIR=empty))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "registry: %s" % empty,
            "no accounts yet: add one with actl accounts add <cli> <name> --kind login|api_key"])

    # ---------------------------------------------------------------- item 8

    def test_8_actl(self):
        actl = [os.path.join(HOME, "bin", "actl")]
        env = dict(self.env)
        env.pop("AC_ROOT", None)
        env.pop("CLAUDE_PROJECT_DIR", None)
        res = self.cli("accounts", "list", env=env, cwd=self.tmp, argv=actl)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertEqual(res.stdout.splitlines()[:1], ["registry: %s" % self.reg])
        reg2 = os.path.join(self.tmp, "reg2")
        self.config(accounts_dir=reg2)
        env.pop("AC_ACCOUNTS_DIR", None)
        res = self.cli("accounts", "list", env=env, cwd=self.proj, argv=actl)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertEqual(res.stdout.splitlines()[:1], ["registry: %s" % reg2])
        res = self.cli("--help", env=env, cwd=self.tmp, argv=actl)
        lines = [ln for ln in res.stdout.splitlines() if ln.startswith("  accounts list|add")]
        self.assertEqual(len(lines), 1, res.stdout)
        self.assertIn("devloop/accounts.py", lines[0])

    def test_8_bad_config(self):
        self.config(accounts_dir="accounts")
        env = dict(self.env)
        env.pop("AC_ACCOUNTS_DIR", None)
        res = self.cli("list", env=env)
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertEqual(res.stderr.strip(), "accounts: " + self.CFG_ERR % ("accounts",))

    # ---------------------------------------------------------------- item 9

    def test_9_harness(self):
        self.assertEqual(self.harness_reg, os.path.join(self.tmp, "accounts"))

    # ---------------------------------------------------------------- item 10

    def test_10_readme(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        sections = text.split("\n## ")
        titles = [s.split("\n", 1)[0] for s in sections]
        self.assertIn("Accounts and keys", titles)
        i = titles.index("Accounts and keys")
        self.assertEqual(titles[i - 1], "Roles")
        self.assertEqual(titles[i + 1], "Agents, models and tests (D-084)")
        body = sections[i].split("\n", 1)[1].strip("\n")
        parts = body.split("\n- ")
        first = parts[0]
        for word in ("agy", "claude", "codex", "outside every repository"):
            self.assertIn(word, first)
        bullets = parts[1:]
        prefixes = ["Where:", "Layout:", "API keys:", "Logins:", "Priority:", "`actl accounts list`"]
        self.assertTrue(bullets and bullets[0].startswith("Where:"), bullets[:1])
        found = []
        for b in bullets:
            for p in prefixes:
                if b.startswith(p):
                    found.append((p, b))
        self.assertEqual([p for p, _ in found], prefixes)
        got = dict(found)
        needs = {
            "Where:": ["~/.agent-control/accounts", "devloop.accounts_dir", "AC_ACCOUNTS_DIR", "user database"],
            "Layout:": ["<cli>/<name>/", "account.json", '"kind"', '"priority"', '"enabled"', '"model"',
                        '"key_env"'],
            "API keys:": ["/key", "0600", "chmod 600", "never", "printed", "logged", "prompt", "committed",
                          "run folder"],
            "Logins:": ["CLAUDE_CONFIG_DIR=", "claude auth login", "CODEX_HOME=", "codex login", "HOME="],
            "Priority:": ["lower", "default 10"],
            "`actl accounts list`": ["actl accounts add", "logged in", "needs login", "needs human", "quota until"],
        }
        for p, words in needs.items():
            for w in words:
                self.assertIn(w, got[p], "%s bullet lacks %r" % (p, w))
        runs = sections[titles.index("What the main session runs")].splitlines()
        rows = [n for n, ln in enumerate(runs) if ln.startswith("| `python3 devloop/board.py serve")]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0] + 1 < len(runs) and runs[rows[0] + 1].startswith(
            "| `actl accounts list` / `actl accounts add <cli> <name> --kind login|api_key [--priority P]`"),
            runs[rows[0] + 1:rows[0] + 2])


# ---- claude adapter: acceptance ----

# ---- claude adapter: unit tests ----

# ---- codex adapter: acceptance ----

# ---- codex adapter: unit tests ----

# ---- agy adapter: acceptance ----

# ---- agy adapter: unit tests ----

# ---- per-account parks: acceptance ----

# ---- per-account parks: unit tests ----

# ---- account chains: acceptance ----

# ---- account chains: unit tests ----
