"""release_pause : the release pause switch, kept in the pool file release.json.

    {"paused": {"id": n, "at": stamp, "by": name|null, "reason": text|null} | (absent),
     "pauses": n, "history": [{"at", "event", "id", "by", "reason"}, ...]}

release_switch.py is its only writer; the controller only reads it, inside a landing's own pool
write: while paused, a landed group's release is recorded "held" (release_held: {pause, at})
instead of run, and the first group held under a pause gets the one page of that pause.
"""

from . import osx

RECORD = "release.json"


def paused(snap):
    """The current pause ({id, at, by, reason}) of a pool snapshot, or None."""
    rec = (getattr(snap, "raw", None) or {}).get("release")
    found = rec.get("paused") if isinstance(rec, dict) else None
    return found if isinstance(found, dict) else None


def _given(text):
    return text.strip() if isinstance(text, str) and text.strip() else None


def pause(tx, by, reason):
    """Write the next pause into release.json inside the caller's change(tx); returns its record.
    Raises osx.OSFailure (nothing written) when releases are already paused."""
    now = paused(tx.data)
    if now is not None:
        raise osx.OSFailure("releases are already paused (pause %s since %s)" % (now.get("id"), now.get("at")))
    rec = dict(tx.data.raw.get("release") or {})
    n = (rec.get("pauses") if isinstance(rec.get("pauses"), int) else 0) + 1
    mark = {"id": n, "at": osx.now(), "by": _given(by), "reason": _given(reason)}
    rec["paused"], rec["pauses"] = mark, n
    rec["history"] = list(rec.get("history") or []) + [dict(at=mark["at"], event="paused", id=n,
                                                            by=mark["by"], reason=mark["reason"])]
    tx.write(RECORD, rec)
    return mark


def page_lines(mark, gid):
    """The two lines a held group's page carries after its first line: the pause and what to do."""
    return ["paused %s (pause %s); by: %s; reason: %s" % (
                mark.get("at"), mark.get("id"), "-" if mark.get("by") is None else mark["by"],
                "-" if mark.get("reason") is None else mark["reason"]),
            "groups that land while releases stay paused are held without another page; "
            "`actl release resume` releases the newest landed sha once; "
            "`actl tickets release %s` releases one group now" % gid]


def hold(tx, grp, mark):
    """Inside the caller's change(tx): set `grp`'s release held under the pause `mark` (the caller
    writes the event and the group). Returns True when no other group is held under the same pause."""
    first = not any((g.get("release_held") or {}).get("pause") == mark["id"]
                    for gid, g in tx.data.groups.items() if gid != grp["id"])
    grp["release"], grp["release_held"] = "held", {"pause": mark["id"], "at": osx.now()}
    return first
