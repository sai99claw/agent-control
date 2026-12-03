"""Acceptance cases and test files as git sees them: what a branch changed in them between two
revisions. Shared by ticket_issuer (a ticket branch changes the verifier's cases only where the
worker declared it, D-110) and auto_fixer (a fix round changes no case and no test, issue #36,
except an old test a member ticket redefines, issue #58: fixer_edits lists those for the pages)."""

import ast
import re

from .gitx import GitError

# the ticket id inside a case name that carries some ticket's case mark
CASE_RE = re.compile(r"T([0-9]+)Acceptance")


def case_mark(ident):
    """The name every acceptance case of ticket N carries, so the verifier's cases and the
    implementer's unit tests never collide (D-084 Q8) and the red check can find them."""
    return "T%sAcceptance" % ident


def case_definitions(git, rev, mark):
    """{(path, name): [ast.dump, ...]} of every class / function whose name contains mark, in the
    .py files at rev (a sha) that contain mark; a file that does not parse is (path, None):
    ["SyntaxError ..."]. Line numbers, comments and order of definitions do not count."""
    res = git.run("grep", "-l", "-F", mark, rev, "--", "*.py", check=False)
    if res.rc == 1:
        return {}
    if not res.ok:
        raise GitError("git grep failed at %s: %s" % (rev, (res.err or res.out).strip()))
    found = {}
    for line in res.out.splitlines():
        path = line[len(rev) + 1:] if line.startswith(rev + ":") else line
        if not path:
            continue
        source = git.run("show", "%s:%s" % (rev, path)).out
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            found[(path, None)] = ["SyntaxError: %s" % exc]
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and mark in node.name:
                found.setdefault((path, node.name), []).append(ast.dump(node))
    return found


def changed_definitions(mine, theirs):
    """The (path, name) keys whose definitions differ between two case_definitions results,
    sorted by path and name."""
    return sorted((k for k in set(mine) | set(theirs) if mine.get(k) != theirs.get(k)),
                  key=lambda k: (k[0], k[1] or ""))


def _as_list(value):
    return [str(v).replace("\\", "/").strip() for v in (value if isinstance(value, list) else [value]) if v]


def _is_glob(rule):
    return any(ch in rule for ch in "*?[")


def test_roots(cfg):
    """The project's test locations (board/config.json `tests`) as is_test_path rules, a tuple of
    strings: every `tests.roots` entry as written (a folder or a glob, #50); every
    `tests.junit.files` entry as written (a glob or a file); and for every `tests.unittest.roots`
    folder only its discovery pattern, `<root>/**/<tests.unittest.pattern>` (default test_*.py):
    a discovery start folder also holds the code its tests sit next to (#51)."""
    raw = getattr(cfg, "raw", None) or {}
    tests = raw.get("tests") or {}
    tests = tests if isinstance(tests, dict) else {}
    unit = tests.get("unittest") if isinstance(tests.get("unittest"), dict) else {}
    junit = tests.get("junit") if isinstance(tests.get("junit"), dict) else {}
    pattern = str(unit.get("pattern") or "test_*.py")
    out = _as_list(tests.get("roots"))
    for root in _as_list(unit.get("roots")):
        root = root.strip("/")
        out.append("**/" + pattern if root in ("", ".") else "%s/**/%s" % (root, pattern))
    out += _as_list(junit.get("files"))
    return tuple(out)


def glob_match(path, pattern):
    """`path` (relative, `/`-separated) matches the glob `pattern` as Python's recursive glob reads
    it: `*`, `?` and `[...]` stay inside one folder level, `**` spans any number of levels."""
    rx, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx, i = rx + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            rx, i = rx + ".*", i + 2
        elif pattern[i] == "*":
            rx, i = rx + "[^/]*", i + 1
        elif pattern[i] == "?":
            rx, i = rx + "[^/]", i + 1
        elif pattern[i] == "[" and "]" in pattern[i + 2:]:
            j = pattern.index("]", i + 2)
            inner = pattern[i + 1:j]
            inner = "^" + inner[1:] if inner.startswith("!") else inner
            rx, i = rx + "[" + inner.replace("\\", "\\\\") + "]", j + 1
        else:
            rx, i = rx + re.escape(pattern[i]), i + 1
    return re.fullmatch(rx, path) is not None


def _matches(path, rule):
    rule = rule.replace("\\", "/").strip()
    if rule.startswith("./"):
        rule = rule[2:]
    if _is_glob(rule):
        return glob_match(path, rule)
    rule = rule.strip("/")
    return bool(rule) and rule != "." and (path == rule or path.startswith(rule + "/"))


def is_test_path(path, roots=()):
    """A path the project's tests live in: one a rule of `roots` (test_roots(cfg)) takes, any
    conftest.py, and by the usual conventions a tests/ or test/ folder, test_*.py, *_test.*,
    *.test.*, *.spec.*. A rule is a glob (the files it matches) or a folder or file (the file and
    everything under the folder)."""
    path = path.replace("\\", "/")
    parts = path.split("/")
    base = parts[-1]
    if "__pycache__" in parts or base.endswith((".pyc", ".pyo")):
        return False                                    # generated, not a test
    if base == "conftest.py" or any(_matches(path, r) for r in roots or ()):
        return True
    if any(p in ("test", "tests", "__tests__") for p in parts[:-1]):
        return True
    return bool(re.match(r"test_.+\.py$", base) or re.search(r"_test\.[^.]+$", base)
                or re.search(r"\.(test|spec)\.[^.]+$", base))


def blob(git, rev, path):
    """The blob sha of path at rev, or None when it is not there."""
    res = git.run("rev-parse", "--verify", "--quiet", "%s:%s" % (rev, path), check=False)
    return res.out.strip() if res.ok else None


def _names(text):
    """The paths of a `-z --name-only` listing."""
    return [p for p in text.split("\0") if p.strip()]


def own_paths(git, old, new, also=None):
    """Issue #61: what the commits from old to new changed themselves, as (paths, merged_in).
    paths: every path a non-merge commit changed, and every path where a merge commit's result
    differs from all its parents in some hunk (git's combined diff, --cc: a conflict resolved its
    own way, or a change slipped into the merge); a path a merge took whole, or hunk by hunk, from
    one side or the other is not there. The commits walked are old..new less what `also` (main)
    holds: main's own commits a merge brought in are not the round's. merged_in: the parents the
    round's merges brought in (all but the first). When old is not an ancestor of new, every path
    of the net diff counts (None)."""
    if not git.is_ancestor(old, new):
        return None, []
    paths, merged_in = set(), []
    walk = ["rev-list", "--parents", "%s..%s" % (old, new)] + (["--not", also] if also else [])
    for line in git.out(*walk).splitlines():
        sha, parents = line.split()[0], line.split()[1:]
        if len(parents) <= 1:
            paths.update(_names(git.out("diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "--root", sha)))
            continue
        merged_in += parents[1:]
        for path in _names(git.out("diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "-c", sha)):
            if path not in paths and _own_lines(git.out("diff-tree", "--no-commit-id", "--cc", "-r", sha, "--", path),
                                                len(parents)):
                paths.add(path)
    return paths, merged_in


def _own_lines(patch, parents):
    """Issue #62: whether a merge's combined diff (--cc) of one path has a line of the merge's own:
    added against every parent (text in none of them) or removed against every parent (text all of
    them had). A conflict resolved by keeping each side's lines unchanged (their union, or one side
    only) marks each line against some parents only, and is no change of the merge's own."""
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith("@" * (parents + 1) + " "):
            in_hunk = True
            continue
        if line.startswith("diff "):
            in_hunk = False
            continue
        if not in_hunk:
            continue
        marks = line[:parents]
        if len(marks) == parents and (marks == "+" * parents or marks == "-" * parents):
            return True
    return False


def round_changes(git, old, new, also=None, roots=()):
    """What the commits from old to new changed: ([(path, case name, ticket id)], [test path]).
    The cases are every definition carrying some ticket's case mark that differs; the tests are
    every changed test file (is_test_path with the project's `roots`), whatever changed in it
    (imports too: the fixer changes no test, D-110), except a file whose only change is the cases
    already listed. Only paths the round's own commits changed count (own_paths, issue #61): what a
    merge brought in unchanged from main is main's; a path a commit of the round put back to how
    it was at old, though a merge brought in another version, counts too. With `also` (main, when
    the round merged it) a case or test file is also left out when it came from there: at new
    exactly as at `also`, and changed on `also` since the merge base of old and `also`. A case
    file that does not parse at either side is (path, None, None)."""
    mark = "Acceptance"
    own, merged_in = own_paths(git, old, new, also)
    net = _names(git.out("diff", "--name-only", "-z", old, new))
    if own is not None:
        net = [p for p in net if p in own]
        net += sorted(p for p in own - set(net) if blob(git, new, p) == blob(git, old, p)
                      and any(blob(git, m, p) != blob(git, new, p) for m in merged_in))
    paths = set(net)
    after = case_definitions(git, new, mark)
    before = case_definitions(git, old, mark)
    there = case_definitions(git, also, mark) if also else {}
    base = None
    if also:
        res = git.run("merge-base", old, also, check=False)
        base = res.out.strip() if res.ok and res.out.strip() else None
    at_base = case_definitions(git, base, mark) if base else {}
    changed = set(changed_definitions(after, before))
    for m in merged_in:             # put back to old against what a merge brought in
        changed.update(k for k in changed_definitions(after, case_definitions(git, m, mark))
                       if after.get(k) == before.get(k))
    cases = []
    for path, name in sorted(changed, key=lambda k: (k[0], k[1] or "")):
        if path not in paths or (name is not None and not CASE_RE.search(name)):
            continue
        key = (path, name)
        if (also and key in after and after.get(key) == there.get(key)
                and there.get(key) != at_base.get(key)):
            continue
        cases.append((path, name, CASE_RE.search(name).group(1) if name else None))
    tests = []
    for path in net:
        if not is_test_path(path, roots):
            continue
        if also:
            mine, theirs = blob(git, new, path), blob(git, also, path)
            if mine == theirs and theirs != (blob(git, base, path) if base else None):
                continue
        if path in {c[0] for c in cases if c[1] is not None} and not changed_beyond_cases(git, old, new, path):
            continue                    # listed above as its changed cases, nothing else changed
        tests.append(path)
    return cases, tests


def _without_cases(source):
    """ast.dump of a Python source with every class / function that carries a case mark removed
    (imports and everything else kept); None when it does not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    class Drop(ast.NodeTransformer):
        def generic_visit(self, node):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and CASE_RE.search(node.name):
                return None
            return super().generic_visit(node)
    return ast.dump(Drop().visit(tree))


def changed_beyond_cases(git, old, new, path):
    """True when the Python file `path` differs between old and new in more than its acceptance
    case definitions (an import counts; a side that is missing or does not parse counts too)."""
    a = git.run("show", "%s:%s" % (old, path), check=False)
    b = git.run("show", "%s:%s" % (new, path), check=False)
    if not (a.ok and b.ok and path.endswith(".py")):
        return True
    x, y = _without_cases(a.out), _without_cases(b.out)
    return x is None or y is None or x != y


# issue #58: the group event of a fix round's allowed test changes (auto_fixer.record_test_edits)
TEST_EDIT_EVENT = "fixer changed tests a member ticket redefines"


def fixer_edits(g):
    """The test changes of the group's kept fix rounds (TEST_EDIT_EVENT, a round dropped later
    left out), in order: [{"path", "ticket", "acceptance", "by", "round"}]."""
    rows = []
    for h in g.get("history") or []:
        text = str(h.get("event") or "")
        m = re.match(r"fix round (\d+) dropped", text)
        if m:
            rows = [r for r in rows if r.get("round") != int(m.group(1))]
        elif text == TEST_EDIT_EVENT:
            rows += [dict(t, round=h.get("round")) for t in h.get("tests") or [] if isinstance(t, dict)]
    return rows


def fixer_edits_line(g):
    """The page line listing fixer_edits, or "" without any."""
    rows = fixer_edits(g)
    if not rows:
        return ""
    return "tests the fixer changed because a ticket of this group redefines what they asserted: " + "; ".join(
        '%s (#%s: "%s", %s, fix round %s)' % (r.get("path"), r.get("ticket"), r.get("acceptance"),
                                              "listed in its updates_tests" if r.get("by") == "updates_tests"
                                              else "declared by the fixer", r.get("round"))
        for r in rows)
