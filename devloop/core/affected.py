"""What a ticket's change touched, as text an existing test could name (issue #58): the tokens the
issuer greps the test files for before merging, so the old tests that reference a changed string or
function run in the ticket instead of first at the group regression. Pure: no git here; the issuer
hands in `git diff -U0` text."""

import re

MIN_LEN = 4
GENERIC_FILES = 20    # #59: a token more test files than this name is too generic to point at a test
MAX_IDS = 200         # #59: the affected run takes files (most hits first) while their ids stay within this

# a definition on a source line: Python def / class, JS function / class, Go func, Rust fn, Perl sub
DEF_RE = re.compile(r"\b(?:def|class|function|func|fn|sub)\s+(?:\([^)]*\)\s*)?([A-Za-z_$][\w$]*)")
# a string literal on one line: '...', "..." or `...` with backslash escapes
STRING_RE = re.compile(r"""'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\\n]|\\.)*)`""")
HUNK_RE = re.compile(r"^@@ [^@]* @@ ?(.*)$")
WORDY = re.compile(r"[\w]")

# git's diff drivers with a hunk-header (funcname) rule for a file extension; the issuer passes them
# through a temporary attributes file so the hunk header names the enclosing function or method
DIFF_DRIVERS = {
    "py": "python", "go": "golang", "rb": "ruby", "rs": "rust", "java": "java", "kt": "kotlin",
    "c": "cpp", "h": "cpp", "cc": "cpp", "cpp": "cpp", "hpp": "cpp", "cs": "csharp", "php": "php",
    "sh": "bash", "pl": "perl", "m": "objc", "ex": "elixir", "exs": "elixir",
}


def attributes():
    """The text of a gitattributes file that sets DIFF_DRIVERS."""
    return "".join("*.%s diff=%s\n" % (ext, drv) for ext, drv in sorted(DIFF_DRIVERS.items()))


def _name_ok(name):
    return len(name) >= MIN_LEN and not (name.startswith("__") and name.endswith("__"))


def definitions(line):
    """The names defined on one source line (DEF_RE), dunder names and names shorter than MIN_LEN
    left out."""
    return [m.group(1) for m in DEF_RE.finditer(line) if _name_ok(m.group(1))]


def strings(line):
    """The string literals on one source line, stripped, at least MIN_LEN characters long and
    holding a letter, digit or underscore (pure whitespace or punctuation is no token)."""
    out = []
    for m in STRING_RE.finditer(line):
        text = next(g for g in m.groups() if g is not None).strip()
        if len(text) >= MIN_LEN and WORDY.search(text):
            out.append(text)
    return out


def tokens(diff_text, keep=None):
    """(names, texts) a `git diff -U0` text touched, each sorted and without repeats, over the files
    `keep(path)` takes (every file when keep is None): `names` are the functions / classes / methods
    defined on a changed (+ or -) line and the enclosing definitions git names in the hunk headers;
    `texts` are the string literals of the removed (-) lines that are not also a literal of an
    added line of the same file (the old values an existing test may assert)."""
    names, texts = set(), set()
    per_file = []                      # (removed literals, added literals) per kept file
    path, take, in_hunk, removed, added = None, False, False, [], []

    def close():
        if take:
            per_file.append((removed, set(added)))

    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            close()
            path, take, in_hunk, removed, added = None, False, False, [], []
            continue
        if not in_hunk and (line.startswith("+++ ") or line.startswith("--- ")):
            rest = line[4:].strip()
            if rest != "/dev/null":
                rest = rest[2:] if rest[:2] in ("a/", "b/") else rest
                if line.startswith("+++ ") or path is None:
                    path = rest
            take = path is not None and (keep is None or keep(path))
            continue
        hunk = HUNK_RE.match(line)
        if hunk:
            in_hunk = True
            if take:
                names.update(definitions(hunk.group(1)))
            continue
        if not take:
            continue
        if line[:1] in ("+", "-"):
            body = line[1:]
            names.update(definitions(body))
            if line[0] == "-":
                removed.extend(strings(body))
            else:
                added.extend(strings(body))
    close()
    for gone, now in per_file:
        texts.update(s for s in gone if s not in now)
    return sorted(names), sorted(texts)


def matches(grep_out):
    """{token: {path: count}} from `git grep -o -z` output (one `path\\0match` line per match)."""
    out = {}
    for line in grep_out.split("\n"):
        path, sep, token = line.partition("\0")
        if sep and path and token:
            per = out.setdefault(token, {})
            per[path] = per.get(path, 0) + 1
    return out


def narrow(per_token, keep=None, generic=GENERIC_FILES):
    """(hits, dropped): hits = {path: matches} over the paths `keep(path)` takes (all when None),
    counting only the tokens that at most `generic` of those paths name; dropped = the other tokens,
    sorted (#59: a string every test names points at no test in particular)."""
    hits, dropped = {}, []
    for token in sorted(per_token):
        paths = {p: n for p, n in per_token[token].items() if keep is None or keep(p)}
        if len(paths) > generic:
            dropped.append(token)
            continue
        for p, n in paths.items():
            hits[p] = hits.get(p, 0) + n
    return hits, dropped


def cap_ids(per_file, most=MAX_IDS):
    """(ids, kept, rest) over [(path, ids)] in hit order: whole files are taken in that order while
    the ids taken (without repeats) stay at most `most`; the first file that would pass it stops
    the taking (it and every later file are `rest`)."""
    ids, kept = [], []
    for at, (path, mine) in enumerate(per_file):
        new = [i for i in mine if i not in ids]
        if len(ids) + len(new) > most:
            return ids, kept, [p for p, _ in per_file[at:]]
        ids += new
        kept.append(path)
    return ids, kept, []
