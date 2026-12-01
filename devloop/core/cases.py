"""Acceptance cases and test files as git sees them: what a branch changed in them between two
revisions. Shared by ticket_issuer (a ticket branch changes the verifier's cases only where the
worker declared it, D-110) and auto_fixer (a fix round changes no case and no test, issue #36)."""

import ast
import fnmatch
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


def test_roots(cfg):
    """The project's configured test locations (board/config.json `tests`): every
    tests.unittest.roots folder and every tests.junit.files glob, as a tuple of strings."""
    raw = getattr(cfg, "raw", None) or {}
    tests = raw.get("tests") or {}
    out = []
    for key, sub in (("unittest", "roots"), ("junit", "files")):
        vals = (tests.get(key) or {}).get(sub) or []
        out += [str(v) for v in (vals if isinstance(vals, list) else [vals]) if v]
    return tuple(out)


def _under_root(path, root):
    root = root.replace("\\", "/").strip("/")
    if not root or root == ".":
        return False
    if any(ch in root for ch in "*?["):
        return fnmatch.fnmatch(path, root) or fnmatch.fnmatch(path, root.replace("**/", ""))
    return path == root or path.startswith(root + "/")


def is_test_path(path, roots=()):
    """A path the project's tests live in: under a configured test root (`roots`, test_roots(cfg):
    a folder or a glob), any conftest.py, and by the usual conventions a tests/ or test/ folder,
    test_*.py, *_test.*, *.test.*, *.spec.*."""
    path = path.replace("\\", "/")
    parts = path.split("/")
    base = parts[-1]
    if "__pycache__" in parts or base.endswith((".pyc", ".pyo")):
        return False                                    # generated, not a test
    if base == "conftest.py" or any(_under_root(path, r) for r in roots or ()):
        return True
    if any(p in ("test", "tests", "__tests__") for p in parts[:-1]):
        return True
    return bool(re.match(r"test_.+\.py$", base) or re.search(r"_test\.[^.]+$", base)
                or re.search(r"\.(test|spec)\.[^.]+$", base))


def blob(git, rev, path):
    """The blob sha of path at rev, or None when it is not there."""
    res = git.run("rev-parse", "--verify", "--quiet", "%s:%s" % (rev, path), check=False)
    return res.out.strip() if res.ok else None


def round_changes(git, old, new, also=None, roots=()):
    """What the commits from old to new changed: ([(path, case name, ticket id)], [test path]).
    The cases are every definition carrying some ticket's case mark that differs; the tests are
    every changed test file (is_test_path with the project's `roots`), whatever changed in it
    (imports too: the fixer changes no test, D-110), except a file whose only change is the cases
    already listed. With `also` (main, when the round merged it)
    a case or test file is left out only when it came from there: at new exactly as at `also`,
    and changed on `also` since the merge base of old and `also`. A case file that does not parse
    at either side is (path, None, None)."""
    mark = "Acceptance"
    after = case_definitions(git, new, mark)
    before = case_definitions(git, old, mark)
    there = case_definitions(git, also, mark) if also else {}
    base = None
    if also:
        res = git.run("merge-base", old, also, check=False)
        base = res.out.strip() if res.ok and res.out.strip() else None
    at_base = case_definitions(git, base, mark) if base else {}
    cases = []
    for path, name in changed_definitions(after, before):
        if name is not None and not CASE_RE.search(name):
            continue
        key = (path, name)
        if (also and key in after and after.get(key) == there.get(key)
                and there.get(key) != at_base.get(key)):
            continue
        cases.append((path, name, CASE_RE.search(name).group(1) if name else None))
    tests = []
    for path in [p for p in git.out("diff", "--name-only", old, new).splitlines() if p]:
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
