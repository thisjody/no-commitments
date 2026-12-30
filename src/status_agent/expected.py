"""Every public thing that was completed or blocked this week and that the draft's claims leave out. Since keep-valid
this refuses nothing: code writes those lines itself (draft.uncovered). It stays as a measure of the agent."""
from .draft import Draft
from .week import Week

MUST = ("completed", "blocked")


def missing(week: Week, draft: Draft) -> list[str]:
    have = {(c.item, c.what) for c in draft.claims}
    out = []
    for i in week.items:
        if i.private:
            continue
        for k in MUST:
            if any(e.kind == k for e in i.events) and (i.id, k) not in have:
                out.append(f"left out: {i.id} was {k} this week and is not in the update")
    return out
