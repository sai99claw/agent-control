"""A ticket's 'merged' write, and the check that its code already reached its target.

The issuer moves the target (int/gK) to t/<N>'s head first and writes 'merged' after. An issuer
stopped between the two (SIGTERM: ticket_issuer.release; gone: the controller's _release_orphan)
must not put the ticket back to ready while its commits sit in the target: that code would land
under a ticket that runs again (audit F2)."""

from .pool import event


def record(t, target, costs=(), **detail):
    """The merged write on ticket `t`: the issuer's normal one (Issuer._merged) and the recovered
    one after a stop; `detail` goes on the 'merged' event."""
    t["state"], t["run"], t["feedback"] = "merged", None, []
    t.pop("handoff", None)
    t.setdefault("cost", []).extend(costs)
    if "approval_pending" in t:
        t["approval_pending"] = False   # end_approval: the approved change merged
    event(t, "merged", target=target, **detail)
    return t


def in_target(repo, t):
    """True when t/<N>'s head moved past the target sha its last round started on (branch_base,
    written by rebase_round before any agent) and is contained in the ticket's target. A branch
    with nothing of its own since that start is never taken as merged."""
    target, branch = t.get("target"), "t/%s" % t.get("id")
    base = (t.get("branch_base") or {}).get(branch)
    if not target or not base:
        return False
    head, tip = repo.sha("refs/heads/" + branch), repo.sha("refs/heads/" + target)
    if not head or not tip or not repo.sha(base):
        return False
    if repo.is_ancestor(head, base):
        return False
    return repo.is_ancestor(head, tip)
