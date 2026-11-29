"""The accounts registry: one folder per agy, claude or codex account, outside every repository.

The registry is $AC_ACCOUNTS_DIR when set, else board/config.json devloop.accounts_dir, else
~/.agent-control/accounts, where ~ is the user's home from the user database (pwd), never $HOME:
an agent started under a swapped HOME still finds the same registry. devloop passes the resolved
folder to every agent as AC_ACCOUNTS_DIR.

Layout: <registry>/<cli>/<name>/ is one account (id '<cli>/<name>', <cli> one of CLIS). Its
account.json is a JSON object: "cli" (the folder's CLI), "kind" ("login" or "api_key"),
"priority" (whole number >= 0, lower first, default 10), "enabled" (default true), "model"
(null or a name, default null) and "key_env" (null or an environment variable name, default null).
A login account's folder is the CLI's own config folder (CLAUDE_CONFIG_DIR, CODEX_HOME, or HOME
for agy). An api_key account keeps its key alone on one line in <dir>/key, mode 0600; a key file
other users can read is refused.

Nothing here prints, logs or returns a key, except read_key's return value; no error text ever
holds a key file's content.
"""

import fnmatch
import json
import os
import pwd
import re

CLIS = ("agy", "claude", "codex")
ENV = "AC_ACCOUNTS_DIR"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
BAD_NAME = 'an account name is 1-64 letters, digits, ".", "_" or "-", starting with a letter or digit'


class KeyProblem(Exception):
    """Why an api_key account's key cannot be used; the text never holds the key."""


def real_home():
    """The user's home from the user database, whatever $HOME holds."""
    return pwd.getpwuid(os.getuid()).pw_dir


def registry_dir(cfg=None):
    """The registry folder, absolute: $AC_ACCOUNTS_DIR, else cfg.accounts_dir, else the default."""
    env = os.environ.get(ENV)
    if env:
        return os.path.abspath(env)
    given = getattr(cfg, "accounts_dir", None) if cfg is not None else None
    if given is not None:
        if given.startswith("~/"):
            return os.path.join(real_home(), given[2:])
        return os.path.abspath(given)
    return os.path.join(real_home(), ".agent-control", "accounts")


def _is_count(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _check(account, data):
    """The first failing field check of account.json's object `data`, or None."""
    where = os.path.join(account["dir"], "account.json")
    checks = (
        ("cli", 'the folder\'s CLI "%s"' % account["cli"], lambda v: v == account["cli"], None),
        ("kind", '"login" or "api_key"', lambda v: v in ("login", "api_key"), None),
        ("priority", "a whole number >= 0", _is_count, 10),
        ("enabled", "true or false", lambda v: isinstance(v, bool), True),
        ("model", "null or a non-empty string", lambda v: v is None or (isinstance(v, str) and v != ""), None),
        ("key_env", "null or an environment variable name",
         lambda v: v is None or (isinstance(v, str) and bool(ENV_NAME_RE.match(v))), None),
    )
    for field, what, ok, default in checks:
        required = field in ("cli", "kind")
        value = data.get(field) if (required or field in data) else default
        if not ok(value):
            return '%s: "%s" must be %s, not %s' % (where, field, what, json.dumps(value))
        account[field] = value
    return None


def load(registry, cli, name):
    """One account dict of <registry>/<cli>/<name>; problem says what is wrong with it."""
    d = os.path.abspath(os.path.join(registry, cli, name))
    account = {"id": "%s/%s" % (cli, name), "cli": cli, "name": name, "dir": d, "kind": None,
               "priority": None, "enabled": None, "model": None, "key_env": None, "problem": None}
    path = os.path.join(d, "account.json")
    if not NAME_RE.match(name):
        account["problem"] = "%s: %s" % (d, BAD_NAME)
    elif not os.path.exists(path):
        account["problem"] = "%s is missing" % path
    else:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict):
            account["problem"] = "%s is not a JSON object" % path
        else:
            account["problem"] = _check(account, data)
            account["cli"] = cli
    return account


def load_all(registry):
    """Every account of the registry: the good ones by (priority, id), then the broken by id."""
    found = []
    for cli in CLIS:
        base = os.path.join(registry, cli)
        try:
            names = os.listdir(base)
        except OSError:
            continue
        found.extend(load(registry, cli, n) for n in names if os.path.isdir(os.path.join(base, n)))
    good = sorted((a for a in found if a["problem"] is None), key=lambda a: (a["priority"], a["id"]))
    bad = sorted((a for a in found if a["problem"] is not None), key=lambda a: a["id"])
    return good + bad


def read_key(account):
    """The key of an api_key account; KeyProblem says what to fix."""
    path = os.path.join(account["dir"], "key")
    try:
        st = os.stat(path)
    except FileNotFoundError:
        raise KeyProblem("%s is missing: write the API key into it (the key alone on one line) and run "
                         "chmod 600 %s" % (path, path))
    except OSError as exc:
        raise KeyProblem("%s cannot be read: %s" % (path, exc.strerror))
    if st.st_mode & 0o077:
        raise KeyProblem("%s can be read by other users (mode %04o): run chmod 600 %s"
                         % (path, st.st_mode & 0o7777, path))
    try:
        with open(path, encoding="utf-8") as fh:
            key = fh.read().strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise KeyProblem("%s cannot be read: %s" % (path, getattr(exc, "strerror", None) or exc.reason))
    if not key:
        raise KeyProblem("%s is empty: write the API key into it (the key alone on one line)" % path)
    if any(c.isspace() for c in key):
        raise KeyProblem("%s holds more than the key: leave the key alone on one line" % path)
    return key


def logged_in(account):
    """Whether a login account's folder holds the CLI's login files (files only, no CLI call)."""
    d = account["dir"]
    cli = account["cli"]
    if cli == "claude":
        if os.path.exists(os.path.join(d, ".credentials.json")):
            return True
        try:
            with open(os.path.join(d, ".claude.json"), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return False
        return isinstance(data, dict) and "oauthAccount" in data
    if cli == "codex":
        return os.path.exists(os.path.join(d, "auth.json"))
    if cli == "agy":
        try:
            return any(n != "account.json" for n in os.listdir(d))
        except OSError:
            return False
    return False


# ---- adapters: devloop/adapters/<cli> --account <cli>/<name> <the CLI's own arguments> ----

CREDENTIAL_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
                   "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
KEY_ENV = {"agy": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY", "codex": "CODEX_API_KEY"}
CONFIG_DIR_ENV = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}


def adapters_dir():
    """The absolute devloop/adapters folder of the running code."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "adapters")


def account_of(argv):
    """'<cli>/<name>' when argv is an adapter command `<adapters>/<cli> --account <cli>/<name> ...`,
    else None."""
    if len(argv) < 3 or argv[1] != "--account" or not isinstance(argv[2], str):
        return None
    cli, _, name = argv[2].partition("/")
    if cli not in CLIS or not name:
        return None
    if os.path.realpath(argv[0]) != os.path.realpath(os.path.join(adapters_dir(), cli)):
        return None
    return argv[2]


def find_cli(cli, path):
    """The first executable file named `cli` in the folders of PATH string `path` whose realpath
    is not inside adapters_dir(); None when there is none."""
    own = os.path.realpath(adapters_dir()) + os.sep
    for folder in (path or "").split(os.pathsep):
        if not folder:
            continue
        cand = os.path.join(folder, cli)
        if os.path.isfile(cand) and os.access(cand, os.X_OK) and not os.path.realpath(cand).startswith(own):
            return cand
    return None


def refusal(account_id, problem):
    """The line an adapter prints when the account cannot run (a LOGIN_SIGNS phrase)."""
    return "%s is not logged in: %s; then run `actl tickets login-ok %s`" % (account_id, problem, account_id)


def account_problem(account):
    """Why loaded `account` cannot run, or None (an api_key account's key is read to check it)."""
    cli, name = account["cli"], account["name"]
    if not os.path.isdir(account["dir"]):
        return "no account folder %s; add it with actl accounts add %s %s --kind login|api_key" % (
            account["dir"], cli, name)
    if account["problem"] is not None:
        return account["problem"]
    if account["enabled"] is False:
        return '%s has "enabled": false' % os.path.join(account["dir"], "account.json")
    if account["kind"] == "api_key":
        try:
            read_key(account)
        except KeyProblem as exc:
            return str(exc)
    return None


def adapter_env(account, environ):
    """The environment a CLI starts with for `account`: `environ` minus CREDENTIAL_VARS, the
    account's key_env and its CLI's config folder variable; HOME the real home;
    GIT_CONFIG_GLOBAL the real ~/.gitconfig when it exists and none is set; a login account's
    folder in its CLI's config folder variable, an api_key account's key in key_env (else KEY_ENV)."""
    cli = account["cli"]
    drop = set(CREDENTIAL_VARS) | {account.get("key_env"), CONFIG_DIR_ENV.get(cli)}
    env = {k: v for k, v in environ.items() if k not in drop}
    home = real_home()
    env["HOME"] = home
    gitconfig = os.path.join(home, ".gitconfig")
    if "GIT_CONFIG_GLOBAL" not in env and os.path.isfile(gitconfig):
        env["GIT_CONFIG_GLOBAL"] = gitconfig
    if account["kind"] == "login":
        if CONFIG_DIR_ENV.get(cli):
            env[CONFIG_DIR_ENV[cli]] = account["dir"]
    else:
        env[account.get("key_env") or KEY_ENV[cli]] = read_key(account)
    return env


def claude_config_dir(argv, registry):
    """The account folder in registry of a claude login account's adapter command, else None."""
    aid = account_of(argv)
    if aid is None or not aid.startswith("claude/"):
        return None
    account = load(registry, "claude", aid.split("/", 1)[1])
    if account["problem"] is not None or account["kind"] != "login":
        return None
    return account["dir"]


# ---- accounts entries in a role's chain (#189) ----

CLAUDE_TOOLS = ["Read", "Edit", "Write", "Glob", "Grep", "Bash"]


def select(registry, patterns):
    """The enabled, problem-free accounts of `registry` whose id matches one of the fnmatch
    `patterns`, sorted by (priority, id)."""
    return [a for a in load_all(registry) if a["problem"] is None and a["enabled"]
            and any(fnmatch.fnmatchcase(a["id"], p) for p in patterns)]


def account_command(home, account, read_only, model, effort, agy_efforts, chrome_shim):
    """The adapter command `<home>/devloop/adapters/<cli> --account <id> ...` that runs `account`
    with `model` (None = none) and `effort` (None = none); read_only drops claude's Edit."""
    cli, aid = account["cli"], account["id"]
    argv = [os.path.join(home, "devloop", "adapters", cli), "--account", aid]
    opts = (["--model", model] if model else []) + (["--effort", effort] if effort else [])
    if cli == "claude":
        tools = [t for t in CLAUDE_TOOLS if not (read_only and t == "Edit")]
        return argv + ["-p"] + opts + ["--permission-mode", "acceptEdits", "--allowedTools"] + tools \
            + ["--output-format", "json"]
    if cli == "codex":
        return argv + ["exec", "--json"] + opts + ["--sandbox", "danger-full-access", "--skip-git-repo-check", "-"]
    if model in agy_efforts:
        opts += ["--max-effort", agy_efforts[model]]
    if chrome_shim:
        opts += ["--chrome-shim", chrome_shim]
    return argv + opts
