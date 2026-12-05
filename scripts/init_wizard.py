"""The interactive `actl init`: asks what only a person can answer, then writes board/config.json.

    actl init                 # the wizard when stdin and stdout are terminals
    actl init --interactive   # the wizard always (answers may come from a pipe, one per line)
    actl init --yes           # never the wizard: the non-interactive init, unchanged

scripts/project_config.py `cmd_init` calls `run(root, pc)` with itself as `pc`, so the config is
built from the same starting dict (`pc.init_conf`), written by the same writer (`pc.write_config`)
and validated by the same check (`pc.cmd_check`) as the non-interactive init: there is no second
writer.

What it asks, each with a default detected from the project's file names (Enter takes it, "-"
clears it): the agent CLIs to use (on PATH and in the accounts registry, read without reading any
key), the test runner and its settings, the release command, the hard_block paths and the ports or
hostnames agents must not add, devloop.worktree_setup when a lockfile is there, and the phase. It
then shows a summary, writes only after a yes, runs `actl check`'s validation and offers `actl
doctor`, and prints the next steps. Ctrl-C, end of input or a no writes nothing. On a project that
already has board/config.json the current values are the defaults and the file is replaced only
after the summary is confirmed; keys the wizard does not ask about are kept as they are.

It never opens a file whose name looks like a secret (.env, *.pem, *.key, ...): it only lists
names. It reads package.json, pyproject.toml, setup.cfg, tox.ini and the Makefile to detect the
test runner.
"""

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap

PRODUCT = "KeepDAG"
CLIS = ("agy", "claude", "codex")
NO_TEST_SCRIPT = "no test specified"
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "target", "dist", "build",
             ".devloop", ".tox", ".mypy_cache", ".pytest_cache", "vendor"}
MAX_FILES = 50000

# tests.* keys a runner choice replaces; every other tests key (preflight, quick, roots,
# timeout_seconds, ...) is kept on a re-run
RUNNER_KEYS = ("adapter", "unittest", "junit", "run", "full")
PYTEST_FLAGS = ('-q -p no:cacheprovider -o junit_suite_name="$KEEPDAG_JUNIT_FILE" '
                '--junitxml="$KEEPDAG_JUNIT_XML" "$KEEPDAG_JUNIT_FILE"')
NODE_COMMAND = ('node --test --test-reporter=junit --test-reporter-destination="$KEEPDAG_JUNIT_XML" '
                '"$KEEPDAG_JUNIT_FILE"')
COMMAND_ADAPTER = 'python3 "$KEEPDAG_HOME/scripts/adapter-command.py" --command %s %s'

LOCKFILES = (
    ("package-lock.json", "npm ci"),
    ("npm-shrinkwrap.json", "npm ci"),
    ("pnpm-lock.yaml", "pnpm install --frozen-lockfile"),
    ("yarn.lock", "yarn install --frozen-lockfile"),
    ("bun.lockb", "bun install --frozen-lockfile"),
    ("bun.lock", "bun install --frozen-lockfile"),
    ("uv.lock", "uv sync --frozen"),
    ("poetry.lock", "poetry install"),
    ("Pipfile.lock", "pipenv install --deploy"),
    ("Gemfile.lock", "bundle install"),
    ("composer.lock", "composer install"),
)
SECRET_NAMES = (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "*.jks",
                "id_rsa*", "id_ecdsa*", "id_ed25519*", "credentials", "credentials.*", "secret",
                "secret.*", "secrets", "secrets.*", "service-account*.json", ".npmrc", ".pypirc",
                ".netrc")
NOT_SECRET = ("*.example", "*.sample", "*.template", "*.dist", "*.pub")
DEPLOY_NAME = re.compile(r"^(deploy|release|publish|ship|rollback)([-_.].*)?$", re.I)
SCRIPT_DIRS = ("scripts", "script", "bin", "tools", "ops", "ci")
SCRIPT_EXT = ("", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".py", ".rb", ".js", ".mjs")
SERVICE_NAMES = ("Dockerfile", "Dockerfile.*", "docker-compose*.yml", "docker-compose*.yaml",
                 "compose.yml", "compose.yaml", "Procfile", "*.service", "fly.toml", "vercel.json",
                 "netlify.toml", "app.yaml")
INFRA_DIRS = ("deploy", "deployment", "infra", "k8s", "kubernetes", "helm", "terraform", "ansible")
CI_PATHS = ((".github/workflows", ".github/workflows/"), (".gitlab-ci.yml", ".gitlab-ci.yml"),
            (".circleci", ".circleci/"), ("Jenkinsfile", "Jenkinsfile"),
            ("azure-pipelines.yml", "azure-pipelines.yml"), (".travis.yml", ".travis.yml"),
            ("bitbucket-pipelines.yml", "bitbucket-pipelines.yml"))
DECISION_DOCS = ("docs/DECISIONS.md", "docs/VISION.md", "VISION.md", "DECISIONS.md")

PHASES = (
    ("explore", "still finding out what to build: workers merge into their group with no verifier, "
                "regression or fixer, and releases are held"),
    ("iterate", "active development with tests: verifier, regression, auto fixer and memory "
                "consolidation; every landing releases"),
    ("stable", "iterate plus a reviewer on every ticket (the other stable gates are planned, not "
               "built yet)"),
)


class Abort(Exception):
    """The user ended the wizard; nothing is written."""


# ---------------------------------------------------------------- asking


class Asker:
    """Prompts on stdout, answers from stdin, one line each. With stdin not a terminal the answer
    is echoed, so a piped run reads as a transcript. End of input raises EOFError."""

    def __init__(self, out=None, inp=None):
        self.out = out or sys.stdout
        self.inp = inp or sys.stdin
        try:
            self.echo = not self.inp.isatty()
        except (AttributeError, ValueError):
            self.echo = True

    def say(self, text=""):
        self.out.write(text + "\n")
        self.out.flush()

    def line(self, prompt):
        self.out.write(prompt)
        self.out.flush()
        got = self.inp.readline()
        if not got:
            if self.echo:
                self.out.write("\n")
            raise EOFError
        got = got.rstrip("\r\n")
        if self.echo:
            self.out.write(got + "\n")
            self.out.flush()
        return got.strip()

    def ask(self, prompt, default=""):
        """The answer; Enter = default, "-" = empty."""
        got = self.line("%s [%s]: " % (prompt, default) if default else "%s []: " % prompt)
        if got == "":
            return default
        return "" if got == "-" else got

    def yes(self, prompt, default=True):
        while True:
            got = self.line("%s [%s]: " % (prompt, "Y/n" if default else "y/N")).lower()
            if got == "":
                return default
            if got in ("y", "yes"):
                return True
            if got in ("n", "no"):
                return False
            self.say("  answer y or n")

    def choose(self, prompt, keys, default):
        """One of keys, by number (1-based) or by name."""
        while True:
            got = self.ask(prompt, default)
            if got in keys:
                return got
            if got.isdigit() and 1 <= int(got) <= len(keys):
                return keys[int(got) - 1]
            self.say("  answer one of: %s (or its number)" % ", ".join(keys))


def split_list(text):
    return [part.strip() for part in re.split(r"[,\s]+", text or "") if part.strip()]


# ---------------------------------------------------------------- detecting


def project_files(root):
    """Tracked and untracked-not-ignored file paths (git), else a walk; names only."""
    try:
        done = subprocess.run(["git", "-C", root, "ls-files", "-z", "--cached", "--others",
                               "--exclude-standard"], capture_output=True, timeout=60)
        if done.returncode == 0:
            files = sorted({p for p in done.stdout.decode("utf-8", "replace").split("\0") if p})
            return files[:MAX_FILES]
    except (OSError, subprocess.SubprocessError):
        pass
    found = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            found.append(os.path.relpath(os.path.join(base, name), root).replace(os.sep, "/"))
            if len(found) >= MAX_FILES:
                return found
    return found


def read_text(root, rel, limit=200000):
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def matches(name, patterns):
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def is_deploy_script(path):
    """A deploy or release script by its name: deploy*, release*, publish*, ... at the top or in a
    script folder (scripts/, bin/, ...), not a document and not source code deeper in the tree."""
    base = os.path.basename(path)
    if not DEPLOY_NAME.match(base) or os.path.splitext(base)[1].lower() not in SCRIPT_EXT:
        return False
    return "/" not in path or path.split("/")[0] in SCRIPT_DIRS


def is_secret_name(name):
    return matches(name, SECRET_NAMES) and not matches(name, NOT_SECRET)


def test_globs(files, names, fallback):
    """Globs covering the files named like `names` (fnmatch patterns), per top folder."""
    out = []
    for path in files:
        base = os.path.basename(path)
        hit = next((n for n in names if fnmatch.fnmatchcase(base, n)), None)
        if hit is None:
            continue
        if hit.endswith(".*"):                          # *.test.* -> *.test.mjs, the file's extension
            hit = hit[:-1] + base.rsplit(".", 1)[1]
        glob = (path.split("/")[0] + "/**/" if "/" in path else "") + hit
        if glob not in out:
            out.append(glob)
    return out or list(fallback)


def unittest_roots(files):
    roots = []
    for path in files:
        if fnmatch.fnmatchcase(os.path.basename(path), "test_*.py"):
            top = path.split("/")[0] if "/" in path else "."
            if top not in roots:
                roots.append(top)
    return roots or ["tests"]


def package_json(root):
    try:
        data = json.loads(read_text(root, "package.json"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def runner_options(root, files):
    """[(key, label, follow-up spec)] of the test runners the project's files suggest, best first."""
    names = set(files)
    py_tests = [f for f in files if f.endswith(".py") and (
        fnmatch.fnmatchcase(os.path.basename(f), "test_*.py")
        or fnmatch.fnmatchcase(os.path.basename(f), "*_test.py"))]
    pyproject, setup_cfg, tox = (read_text(root, n) if n in names else ""
                                 for n in ("pyproject.toml", "setup.cfg", "tox.ini"))
    requirements = " ".join(read_text(root, f) for f in files
                            if re.match(r"^requirements[^/]*\.txt$", f))
    pytest_signs = ("pytest.ini" in names or any(os.path.basename(f) == "conftest.py" for f in files)
                    or "[tool.pytest" in pyproject or "[tool:pytest]" in setup_cfg
                    or "[pytest]" in tox or re.search(r"(?m)^\s*pytest\b", requirements) is not None)
    out = []
    if pytest_signs:
        out.append({"key": "pytest", "label": "pytest (through the junit adapter, one id per test)",
                    "files": test_globs(py_tests, ("test_*.py", "*_test.py"), ["tests/**/test_*.py"]),
                    "command": "python3 -m pytest"})
    if py_tests:
        out.append({"key": "unittest", "label": "python unittest (the built-in adapter)",
                    "roots": unittest_roots(py_tests)})
    if "package.json" in names:
        pkg = package_json(root)
        scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
        test = scripts.get("test") if isinstance(scripts.get("test"), str) else ""
        node_tests = [f for f in files if re.search(r"\.(test|spec)\.[cm]?[jt]s$", f)
                      and not f.startswith("node_modules/")]
        if "node --test" in test:
            out.append({"key": "node", "label": "node:test (through the junit adapter, one id per test)",
                        "files": test_globs(node_tests, ("*.test.*", "*.spec.*"), ["test/**/*.test.mjs"])})
        if test and NO_TEST_SCRIPT not in test:
            out.append({"key": "npm", "label": "npm test (the whole suite as one id)", "command": "npm test"})
    if "go.mod" in names:
        out.append({"key": "go", "label": "go test (the whole suite as one id)", "command": "go test ./..."})
    if "Cargo.toml" in names:
        out.append({"key": "cargo", "label": "cargo test (the whole suite as one id)", "command": "cargo test"})
    for make in ("Makefile", "makefile", "GNUmakefile"):
        if make in names and re.search(r"(?m)^test\s*:", read_text(root, make)):
            out.append({"key": "make", "label": "make test (the whole suite as one id)", "command": "make test"})
            break
    return out


def runner_tests(spec, answers):
    """The tests.* runner keys for a runner choice and its answers."""
    key = spec["key"]
    if key == "unittest":
        return {"adapter": "unittest", "unittest": {"roots": answers["roots"]}}
    if key == "pytest":
        return {"adapter": "junit", "junit": {"files": answers["files"],
                                              "command": "%s %s" % (answers["command"], PYTEST_FLAGS)}}
    if key == "node":
        return {"adapter": "junit", "junit": {"files": answers["files"], "command": NODE_COMMAND}}
    if key == "none":
        return {"adapter": "unittest"}
    quoted = shlex.quote(answers["command"])
    return {"run": COMMAND_ADAPTER % (quoted, "run"), "full": COMMAND_ADAPTER % (quoted, "full")}


def describe_tests(tests):
    if not isinstance(tests, dict):
        return "(none)"
    if isinstance(tests.get("full"), str) and "adapter-command.py" in tests["full"]:
        try:
            words = shlex.split(tests["full"])
            return "%s, the whole suite as one id `all` (scripts/adapter-command.py)" % (
                words[words.index("--command") + 1])
        except (ValueError, IndexError):
            pass
    if tests.get("run") or tests.get("full"):
        return "declared commands: run %s; full %s" % (tests.get("run") or "(built-in)",
                                                       tests.get("full") or "(built-in)")
    if tests.get("adapter") == "junit":
        junit = tests.get("junit") if isinstance(tests.get("junit"), dict) else {}
        return "junit adapter: files %s; command %s" % (", ".join(junit.get("files") or []),
                                                        junit.get("command"))
    unit = tests.get("unittest") if isinstance(tests.get("unittest"), dict) else {}
    return "unittest adapter: roots %s" % ", ".join(unit.get("roots") or ["tests"])


def hard_block_suggestions(root, files):
    """[(path, why)]: decision docs, deploy and release scripts, service and infrastructure files,
    CI definitions and secret-looking names. Names only: no such file is opened."""
    out = []

    def add(path, why):
        if path not in [p for p, _ in out]:
            out.append((path, why))

    names = set(files)
    for doc in DECISION_DOCS:
        if doc in names:
            add(doc, "decision doc")
    for path in files:
        base = os.path.basename(path)
        top = path.split("/")[0]
        if top in INFRA_DIRS and "/" in path:
            add(top + "/", "deploy / infrastructure folder")
        elif is_deploy_script(path):
            add(path, "deploy / release script")
        elif matches(base, SERVICE_NAMES):
            add(path, "service definition")
    for marker, path in CI_PATHS:
        if marker in names or any(f.startswith(marker + "/") for f in files):
            add(path, "CI definition")
    try:
        top_names = sorted(os.listdir(root))
    except OSError:
        top_names = []
    for path in [f for f in files if is_secret_name(os.path.basename(f))] + [
            n for n in top_names if is_secret_name(n) and os.path.isfile(os.path.join(root, n))]:
        add(path, "secret-looking name (not opened)")
    return out


def lockfile_setup(names):
    for lock, command in LOCKFILES:
        if lock in names:
            return lock, command
    return None, None


def accounts_view(pc, root, path):
    """(registry, accounts list, cli -> program path or None). Read-only: account.json files and,
    for login accounts, whether the login files exist; an api_key account's key file is only
    stat()ed, never read."""
    accounts = pc.devloop_config.accounts
    registry, _ = pc.starter_block(root, path)
    found = accounts.load_all(registry)
    for one in found:
        if one["problem"] is not None:
            one["ready"] = "broken: %s" % one["problem"]
        elif one["kind"] == "login":
            one["ready"] = "logged in: %s" % ("yes" if accounts.logged_in(one) else "no")
        else:
            try:
                size = os.stat(os.path.join(one["dir"], "key")).st_size
            except OSError:
                size = 0
            one["ready"] = "key file: %s" % ("present" if size else "missing or empty")
    on_path = {cli: shutil.which(cli) for cli in CLIS}
    return registry, found, on_path


# ---------------------------------------------------------------- the wizard


def ask_agents(asker, pc, root, path, conf, old):
    """Updates conf's devloop.agents / devloop.roles; returns (summary text, commands for the next
    steps). A chain the config already has is kept unless the user says no and the chosen CLIs have
    a usable account."""
    registry, found, on_path = accounts_view(pc, root, path)
    asker.say("Agents")
    asker.say("  on PATH: %s" % (", ".join("%s (%s)" % (c, p) for c, p in on_path.items() if p) or "none of "
                                 + ", ".join(CLIS)))
    asker.say("  accounts registry: %s" % registry)
    for one in found:
        if one["problem"] is not None:
            asker.say("    %s  %s" % (one["id"], one["ready"]))
        else:
            asker.say("    %s  %s  priority %d  %s%s%s" % (
                one["id"], one["kind"], one["priority"], "enabled" if one["enabled"] else "disabled",
                "  model %s" % one["model"] if one["model"] else "", "  " + one["ready"]))
    if not found:
        asker.say("    (no account yet)")
    loop = old.get("devloop") if isinstance(old.get("devloop"), dict) else {}
    if old and "agents" in loop:
        asker.say("  board/config.json has devloop.agents: %s" % ", ".join(sorted(loop["agents"])))
        if asker.yes("Keep the current devloop.agents?", True):
            return "kept as it is", []
    usable = [a for a in found if a["problem"] is None and a["enabled"]]
    default = [c for c in CLIS if any(a["cli"] == c for a in usable)] or [c for c in CLIS if on_path[c]] \
        or ["claude"]
    while True:
        chosen = split_list(asker.ask("Agent CLIs to use (comma-separated: %s)" % ", ".join(CLIS),
                                      ", ".join(default)))
        wrong = [c for c in chosen if c not in CLIS]
        if chosen and not wrong:
            break
        asker.say("  pick from %s" % ", ".join(CLIS))
    notes, commands = [], []
    for cli in chosen:
        mine = [a for a in usable if a["cli"] == cli]
        if not on_path[cli]:
            notes.append("%s is not on PATH: install it before actl run (actl doctor checks)" % cli)
        if not mine:
            command = "actl accounts add %s main --kind login" % cli
            commands.append(command + "   then run the login command it prints")
            notes.append("no %s account yet: run  %s  (it prints the login command to run), or "
                         "--kind api_key and write the key into the file it names yourself"
                         % (cli, command))
        for one in mine:
            if one["kind"] == "login" and one["ready"].endswith(": no"):
                import accounts as accounts_cli   # devloop/accounts.py: `actl accounts add` prints the same
                login = accounts_cli.LOGIN[cli] % shlex.quote(one["dir"])
                notes.append("%s is not logged in: %s" % (one["id"], login))
                commands.append(login)
            if cli != "claude" and not one["model"]:
                notes.append('%s has no "model" in %s: add one (every agent command names its model), '
                             "else it is left out" % (one["id"], os.path.join(one["dir"], "account.json")))
    block = pc.devloop_config.starter_agents(registry, chosen)
    loop = conf.setdefault("devloop", {})
    had = isinstance(old.get("devloop"), dict) and "agents" in old["devloop"]
    if block is None and had:
        notes.append("no usable account of %s: the current devloop.agents is kept" % ", ".join(chosen))
        text = "kept as it is"
    elif block is None:
        loop.pop("agents", None)
        if not old:
            loop.pop("roles", None)
        notes.append("devloop.agents not written (no usable account of %s): after adding accounts, run "
                     "actl init --print-agents and paste its block into board/config.json"
                     % ", ".join(chosen))
        commands.append("actl init --print-agents   prints devloop.agents to paste once accounts exist")
        text = "not written (no usable account yet)"
    else:
        loop["agents"] = block
        if "roles" not in loop:
            loop["roles"] = json.loads(json.dumps(pc.devloop_config.ROLE_SETTINGS))
        text = "shared chain from %s" % ", ".join(block["default"][0]["accounts"])
    for note in notes:
        asker.say("  note: " + note)
    return text, commands


def ask_tests(asker, root, files, conf, old):
    options = runner_options(root, files)
    asker.say("")
    asker.say("Tests")
    asker.say(textwrap.fill("%s runs the tests through board/config.json tests.*; every run must say "
                            "which test ids passed, so a runner is wired through an adapter." % PRODUCT,
                            98, initial_indent="  ", subsequent_indent="  "))
    keys, labels = [], []
    if old:
        keys.append("keep")
        labels.append("keep the current settings: %s" % describe_tests(old.get("tests")))
    for spec in options:
        keys.append(spec["key"])
        labels.append(spec["label"])
    for key, label in (("other", "another command (the whole suite as one id)"),
                       ("none", "no tests yet (the built-in unittest adapter on tests/)")):
        if key not in keys:
            keys.append(key)
            labels.append(label)
    for n, (key, label) in enumerate(zip(keys, labels), 1):
        asker.say("  %d. %-9s %s" % (n, key, label))
    if not options and not old:
        asker.say("  (no test runner found from the file names)")
    choice = asker.choose("Test runner", keys, keys[0] if (old or options) else "none")
    tests = conf.get("tests") if isinstance(conf.get("tests"), dict) else {}
    if choice == "keep":
        return describe_tests(tests), True
    spec = next((s for s in options if s["key"] == choice), {"key": choice})
    answers = {}
    if choice == "unittest":
        answers["roots"] = split_list(asker.ask("Folders unittest discovers test_*.py in",
                                                ", ".join(spec.get("roots") or ["tests"]))) or ["tests"]
    elif choice in ("pytest", "node"):
        if choice == "pytest":
            answers["command"] = asker.ask("Command that starts pytest", spec["command"]) or spec["command"]
        answers["files"] = split_list(asker.ask("Test files (globs, comma-separated)",
                                                ", ".join(spec["files"]))) or spec["files"]
    elif choice != "none":
        while True:
            answers["command"] = asker.ask("Command that runs the whole suite (exit 0 = green)",
                                           spec.get("command", ""))
            if answers["command"]:
                break
            asker.say("  a command is needed (or pick none)")
    new = {k: v for k, v in tests.items() if k not in RUNNER_KEYS}
    new.update(runner_tests(spec, answers))
    conf["tests"] = new
    return describe_tests(new), choice != "none"


def ask_release(asker, files, conf, old):
    loop = conf.setdefault("devloop", {})
    current = loop.get("release") if isinstance(loop.get("release"), str) and loop.get("release") else None
    scripts = [f for f in files if is_deploy_script(f)]
    asker.say("")
    asker.say("Release")
    asker.say("  The release command runs once per landing, in a fresh checkout of the landed commit")
    asker.say("  (exit 0 released, 1 a product check failed, 86 the environment). \"true\" means there is")
    asker.say("  nothing to release. This wizard never runs it.")
    if scripts:
        asker.say("  scripts that look like releases: %s" % ", ".join(scripts[:8]))
    release = asker.ask("Release command", current or "true") or "true"
    loop["release"] = release
    return release + (" (nothing to release)" if release == "true" else "")


def ask_hard_block(asker, root, files, conf, old):
    block = conf.get("hard_block") if isinstance(conf.get("hard_block"), dict) else {}
    block = dict(block)
    current = [p for p in block.get("paths") or [] if isinstance(p, str)]
    suggested = hard_block_suggestions(root, files)
    asker.say("")
    asker.say("Protected paths (hard_block)")
    asker.say("  A ticket whose change touches one of these stops before merging until you approve it.")
    asker.say("  Each entry costs you an approval whenever a ticket hits it: list only what must never")
    asker.say("  change without you. A folder ends with /.")
    for path, why in suggested:
        asker.say("    %-32s %s%s" % (path, why, "" if path not in current or not old else " (already listed)"))
    if not suggested:
        asker.say("    (nothing found by name)")
    default = current if old else [p for p, _ in suggested]
    while True:
        paths = split_list(asker.ask("Protected paths (comma-separated, - for none)", ", ".join(default)))
        bad = [p for p in paths if os.path.isabs(p) or p.split("/")[0] == ".."]
        if not bad:
            break
        asker.say("  %s: only paths inside the repository (a folder outside it is guarded by the "
                  "project's agent rules in CLAUDE.md, not by hard_block)" % ", ".join(bad))
    paths = [p[2:] if p.startswith("./") else p for p in paths]
    patterns = [p for p in block.get("patterns") or [] if isinstance(p, str)]
    if patterns:
        asker.say("  current patterns kept: %s" % ", ".join(patterns))
    words = split_list(asker.ask("Ports or hostnames agents must not add to the code (comma-separated)", ""))
    for word in words:
        pattern = r"\b%s\b" % word if word.isdigit() else re.escape(word)
        if pattern not in patterns:
            patterns.append(pattern)
    block["paths"] = paths
    block.setdefault("dirs", [])
    block["patterns"] = patterns
    conf["hard_block"] = block
    return paths, patterns


def ask_setup(asker, files, conf, old):
    loop = conf.setdefault("devloop", {})
    current = loop.get("worktree_setup")
    lock, command = lockfile_setup(set(files))
    if not lock and not current:
        return None
    asker.say("")
    asker.say("Worktree setup")
    asker.say("  Every worktree %s makes (agents, regression, release) is a fresh checkout without" % PRODUCT)
    asker.say("  installed packages; this command runs in each one first (cwd = the checkout).")
    if lock:
        asker.say("  found %s" % lock)
    setup = asker.ask("Worktree setup command (- for none)", current or command)
    if setup:
        loop["worktree_setup"] = setup
    elif "worktree_setup" in loop:
        loop["worktree_setup"] = None
    return setup or None


def ask_phase(asker, conf, old, have_tests):
    loop = conf.setdefault("devloop", {})
    current = loop.get("phase") if loop.get("phase") in [p for p, _ in PHASES] else None
    asker.say("")
    asker.say("Phase")
    for name, meaning in PHASES:
        asker.say(textwrap.fill(meaning, 98, initial_indent="  %-8s " % name, subsequent_indent=" " * 11))
    asker.say("  (switch later with: actl phase set <phase> --reason \"...\")")
    default = current or ("iterate" if have_tests else "explore")
    phase = asker.choose("Phase", [p for p, _ in PHASES], default)
    loop["phase"] = phase
    return phase


def show_summary(asker, path, rows, old_conf, conf, replace):
    asker.say("")
    asker.say("Summary: %s %s" % ("replace" if replace else "write", path))
    for label, value in rows:
        asker.say("  %-22s %s" % (label, value))
    if replace:
        changed = sorted(k for k in set(old_conf) | set(conf) if old_conf.get(k) != conf.get(k))
        asker.say("  top-level keys that change: %s" % (", ".join(changed) or "none"))
        asker.say("  every other key stays as it is")


def run_doctor(asker, pc, root):
    env = dict(os.environ, KEEPDAG_ROOT=root, KEEPDAG_HOME=pc.KEEPDAG_HOME)
    sys.stdout.flush()
    done = subprocess.run([sys.executable, os.path.join(pc.KEEPDAG_HOME, "devloop", "doctor.py")], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in done.stdout.splitlines():
        asker.say("  " + line)
    return done.returncode


def next_steps(asker, commands, pc):
    asker.say("")
    asker.say("Next steps")
    steps = list(commands) + [
        "actl doctor --rehearse   runs the tests in a fresh worktree, as the agents will",
        "git add board/config.json && git commit -m \"%s config\"" % PRODUCT,
        "actl tickets init        creates the ticket pool and the project memory",
        "actl new --request \"...\"  your first request: the opener writes tickets and the DAG",
        "actl run                 carries them to main (actl run --forever keeps watching)",
    ]
    for n, step in enumerate(steps, 1):
        asker.say("  %d. %s" % (n, step))
    asker.say("  Rules every agent must follow (production data, ports, scripts never to run) go in the")
    asker.say("  project's CLAUDE.md and AGENTS.md: %s, section 6."
              % os.path.join(pc.KEEPDAG_HOME, "docs", "QUICKSTART-AGENT.md"))


def wizard(asker, root, pc):
    path = pc.config_path(root)
    replace = os.path.exists(path)
    old = {}
    if replace:
        old, _ = pc.load(root)
        problem = pc.version_problem(pc.version_of(old))
        if problem:
            raise pc.Refused(problem[0])
        errors = pc.type_errors(old)
        if errors:
            raise pc.Refused("%s; fix board/config.json first (actl doctor)" % errors[0])
    asker.say("%s init: board/config.json for %s" % (PRODUCT, root))
    asker.say("Enter takes the [default]; - clears it; Ctrl-C stops without writing anything.")
    if replace:
        asker.say("")
        asker.say("%s already exists." % path)
        if not asker.yes("Go through it with its current values as the defaults?", True):
            raise Abort()
        conf = json.loads(json.dumps(old))
    else:
        conf = pc.init_conf(root, path)[0]
    asker.say("")
    files = project_files(root)
    agents_text, commands = ask_agents(asker, pc, root, path, conf, old)
    tests_text, have_tests = ask_tests(asker, root, files, conf, old)
    release_text = ask_release(asker, files, conf, old)
    paths, patterns = ask_hard_block(asker, root, files, conf, old)
    setup = ask_setup(asker, files, conf, old)
    phase = ask_phase(asker, conf, old, have_tests)
    rows = [("devloop.agents", agents_text), ("tests", tests_text), ("devloop.release", release_text),
            ("hard_block.paths", ", ".join(paths) or "(none)"),
            ("hard_block.patterns", ", ".join(patterns) or "(none)"),
            ("devloop.worktree_setup", setup or "(none)"), ("devloop.phase", phase)]
    show_summary(asker, path, rows, old, conf, replace)
    if not asker.yes("Write it?", True):
        raise Abort()
    return path, conf, replace, commands


def run(root, pc, out=None, inp=None):
    """The wizard; rc 0 written, 1 stopped (nothing written), 2 refused (pc.Refused raised), 130
    Ctrl-C (nothing written)."""
    asker = Asker(out, inp)
    try:
        path, conf, replace, commands = wizard(asker, root, pc)
    except Abort:
        sys.stderr.write("actl init: stopped; nothing was written\n")
        return 1
    except EOFError:
        sys.stderr.write("actl init: end of input; nothing was written\n")
        return 1
    except KeyboardInterrupt:
        asker.out.write("\n")
        sys.stderr.write("actl init: interrupted; nothing was written\n")
        return 130
    pc.write_config(path, conf, replace=replace)
    asker.say("wrote %s" % path)
    sys.stdout.flush()
    if pc.cmd_check(root) != 0:
        asker.say("the written file does not pass actl check (the lines above): fix it by hand")
        return 2
    asker.say("actl check: ok")
    try:
        if asker.yes("Run actl doctor now?", True):
            if run_doctor(asker, pc, root) != 0:
                asker.say("actl doctor found errors: fix the rows marked error above")
        else:
            asker.say("run it later with: actl doctor")
    except (EOFError, KeyboardInterrupt):
        asker.say("")
        asker.say("run it later with: actl doctor")
    next_steps(asker, commands, pc)
    return 0
