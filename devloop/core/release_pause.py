"""release_pause : the release pause switch, kept in the pool file release.json.

    {"paused": {"id": n, "at": stamp, "by": name|null, "reason": text|null} | (absent),
     "pauses": n, "history": [{"at", "event", "id", "by", "reason"}, ...]}

release_switch.py is its only writer; the controller only reads it, inside a landing's own pool
write: while paused, a landed group's release is recorded "held" (release_held: {pause, at})
instead of run, and the first group held under a pause gets the one page of that pause.
resume() ends the pause: the newest candidate stays held (the controller starts its release when
not paused) and every other held group becomes "superseded" (release_superseded: {by, at}).

A group that lands while the project phase does not release automatically (explore, D-114) is
held by the phase instead (release_held: {phase, at}; hold_for_phase): no pause takes part, every
such landing has its own page, the controller never starts its release (only `actl tickets
release gN` does), resume() leaves it alone, and the next landing that releases supersedes it.
"""

from . import chain, osx
from .pool import event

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


def phase_held(grp):
    """True when `grp`'s release is held by the project phase (hold_for_phase), not by a pause."""
    return grp.get("release") == "held" and bool((grp.get("release_held") or {}).get("phase"))


def hold_for_phase(grp, name):
    """Set `grp`'s release held by the phase `name` (the caller writes the event and the group)."""
    grp["release"], grp["release_held"] = "held", {"phase": name, "at": osx.now()}


def phase_page_lines(name, gid):
    """The line a phase-held group's landed page carries after its first line."""
    return ["the project phase is %s (D-114): landing does not release; `actl tickets release %s` releases "
            "this group now; after `actl phase set iterate` the next landing releases its own newer sha as "
            "usual and this one stays unreleased" % (name, gid)]


def supersede(tx, grp, by):
    """Inside the caller's change(tx): `grp`'s held release is superseded by group `by`; writes the group."""
    grp["release"], grp["release_superseded"] = "superseded", {"by": by, "at": osx.now()}
    event(grp, "release superseded", by=by)
    tx.put_group(grp)


def resume(tx, by, newest):
    """End the current pause inside the caller's change(tx). `newest` (candidate gids -> the newest
    one) orders the candidates: every held group plus every group held under this pause. The newest
    stays held when it is held; every other held candidate is superseded. Returns
    {"id", "newest", "release", "superseded"}. Raises osx.OSFailure (nothing written) when not paused."""
    now = paused(tx.data)
    if now is None:
        raise osx.OSFailure("releases are not paused")
    n, groups = now["id"], tx.data.groups
    cands = [gid for gid, g in groups.items() if not phase_held(g)
             and (g.get("release") == "held" or (g.get("release_held") or {}).get("pause") == n)]
    top = newest(cands) if cands else None
    keep = top if top is not None and groups[top].get("release") == "held" else None
    gone = [gid for gid in chain.sequence(tx.data) if gid in cands and gid != keep
            and groups[gid].get("release") == "held"]
    for gid in gone:
        supersede(tx, groups[gid], top)
    rec = dict(tx.data.raw.get("release") or {})
    rec["paused"] = None
    rec["history"] = list(rec.get("history") or []) + [dict(at=osx.now(), event="resumed", id=n, by=_given(by),
                                                            release=keep, superseded=gone)]
    tx.write(RECORD, rec)
    return {"id": n, "newest": top, "release": keep, "superseded": gone}
