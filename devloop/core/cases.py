"""Acceptance cases and test files as git sees them: what a branch changed in them between two
revisions. Shared by ticket_issuer (a ticket branch must not touch the verifier's cases) and
auto_fixer (a fix round must declare every case and test it changed, issue #36)."""

import ast
import os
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


def is_test_path(path):
    """A path the project's tests live in, by the usual conventions: a tests/ or test/ folder,
    test_*.py, *_test.*, *.test.*, *.spec.*."""
    parts = path.replace("\\", "/").split("/")
    base = parts[-1]
    if any(p in ("test", "tests", "__tests__") for p in parts[:-1]):
        return True
    return bool(re.match(r"test_.+\.py$", base) or re.search(r"_test\.[^.]+$", base)
                or re.search(r"\.(test|spec)\.[^.]+$", base))


def _without_cases(source):
    """ast.dump of a Python source with its imports and every class / function that carries a
    case mark removed; None when it does not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    class Drop(ast.NodeTransformer):
        def generic_visit(self, node):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                return None
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and CASE_RE.search(node.name):
                return None
            return super().generic_visit(node)
    return ast.dump(Drop().visit(tree))


def test_changed_beyond_cases(git, old, new, path):
    """True when the test file `path` differs between revisions old and new in more than its
    acceptance cases and imports (a file missing on one side is empty there; a file that is not
    Python or does not parse counts as changed)."""
    if not path.endswith(".py"):
        return True
    a = git.run("show", "%s:%s" % (old, path), check=False)
    b = git.run("show", "%s:%s" % (new, path), check=False)
    x, y = _without_cases(a.out if a.ok else ""), _without_cases(b.out if b.ok else "")
    return x is None or y is None or x != y


def blob(git, rev, path):
    """The blob sha of path at rev, or None when it is not there."""
    res = git.run("rev-parse", "--verify", "--quiet", "%s:%s" % (rev, path), check=False)
    return res.out.strip() if res.ok else None


def round_changes(git, old, new, also=None):
    """What the commits from old to new changed: ([(path, case name, ticket id)], [test path]).
    The cases are every definition carrying some ticket's case mark that differs; the tests are
    the changed test files (is_test_path) that differ in more than their acceptance cases. A case
    or file that is at new exactly as it is at `also` (main, when the round merged it) came from
    there and is left out. A case file that does not parse at either side is (path, None, None)."""
    mark = "Acceptance"
    after = case_definitions(git, new, mark)
    before = case_definitions(git, old, mark)
    there = case_definitions(git, also, mark) if also else {}
    cases = []
    for path, name in changed_definitions(after, before):
        if name is not None and not CASE_RE.search(name):
            continue
        if also and (path, name) in after and after.get((path, name)) == there.get((path, name)):
            continue
        cases.append((path, name, CASE_RE.search(name).group(1) if name else None))
    tests = []
    for path in [p for p in git.out("diff", "--name-only", old, new).splitlines() if p]:
        if not is_test_path(path) or (also and blob(git, new, path) == blob(git, also, path)):
            continue
        if test_changed_beyond_cases(git, old, new, path):
            tests.append(path)
    return cases, tests


def names_test(entry_test, path):
    """True when a hand-in's test id (`tests_changed[].test`) names the test file `path`: its
    path, its dotted module path or its file name without the extension appears in the id."""
    text = str(entry_test or "")
    stem = os.path.splitext(path)[0]
    tokens = re.split(r"[./:\s]+", text)
    return path in text or stem.replace("/", ".") in text or os.path.basename(stem) in tokens
