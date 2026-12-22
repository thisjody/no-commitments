"""The work the agent has absorbed, as a query. One row per (agent, team, week starting), written in the same transaction
that marks the update posted, so it is counted once however many times posting is retried.

What it counts: updates a person approved and that were posted (one per team and week; approval refuses a second), and the distinct items each covered. It does not count
time. Minutes saved per update is a number a person supplies, shown as their assumption.
"""
QUERY = "select agent, count(*) as updates, sum(items) as items from tally group by agent order by agent"


def absorbed(db, minutes_per_update=None):
    out = []
    for r in db.all(QUERY):
        d = {"agent": r["agent"], "updates": r["updates"], "items": r["items"]}
        if minutes_per_update is not None:
            d["minutes_assumed"] = r["updates"] * minutes_per_update
        out.append(d)
    return out
