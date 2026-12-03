"""Test ids as runners name them: dotted (unittest `module.Class.method`) and pytest
(`path::Class::test[param]`). The one rule for "this id covers that one", shared by the test
interface (`run`'s result check), the built-in unittest adapter (rows for ids nothing ran for) and
devloop's pre-merge gates (core/testrun.py loads this file by path)."""

NESTING = (".", "::", "[")   # what may follow an id inside a longer id nested under it


def nested(inner, outer):
    """True when `inner` is `outer` or an id under it (`outer.x`, `outer::x`, `outer[x]`)."""
    return inner == outer or (inner.startswith(outer) and inner[len(outer):].startswith(NESTING))


def ids_overlap(a, b):
    """True when one id is the other or nested under it: running either runs some of the other."""
    return nested(a, b) or nested(b, a)
