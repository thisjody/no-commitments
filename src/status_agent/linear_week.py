"""A real week, read from Linear with a key that can only read and comment, turned into the same plain Week the
made-up weeks use. From there on nothing knows the difference: same tools, same checks, same person in the middle.

How Linear's records map to events:
  an issue moved to a completed state   -> completed, by the person who moved it
  an issue moved to a started state     -> started
  the label "blocked" added             -> blocked
  a comment                             -> commented, unless it is one of this tool's own posted updates
  the label "private" on an issue       -> the item is private and is never given to the agent
Changes by someone who is not a member of the team (an integration, a guest) are left out and counted; the
count is returned and the caller shows it. The tool's own updates are known by the comment ids it chose and recorded
when they were approved (never by their author: with a personal key the author is the key's owner, a team member),
and are left out and counted too, so an update is never read back as the owner's discussion or fed to the agent
as next week's input. If a read comes back full (50 issues, 50 members, or 50 history
entries or comments on one issue) the whole read is refused, because something may have been cut off.
"""
from .week import Event, Item, Week

PRIVATE, BLOCKED = "private", "blocked"


LIMIT = 50


class TooMuch(RuntimeError):
    """More issues or history than one read holds. Refused, so that nothing is dropped without anyone knowing."""


def _t(stamp):
    """Timestamps are compared as times, not as text."""
    import datetime
    s = stamp if "T" in stamp else stamp + "T00:00:00"
    d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def build(team: dict, details: dict, since: str, until: str, label: str, own=()):
    """team: the weekIssues answer's team; details: issue id -> the weekIssue answer's issue.
    Only where things stand at the end of the week is reported, and only the last person to put them there:
    an issue completed and reopened is started, not completed; one completed is reported as completed, by whoever
    completed it last, and not also as started; a blocked label added and removed is not blocked; work started
    and moved back is not started.
    own: the ids of the comments this tool posted (or will post); those comments are not anyone's events."""
    try:
        lo, hi = _t(since), _t(until)
    except ValueError as e:
        raise RuntimeError(f"dates must be ISO, like 2026-12-14 or 2026-12-14T00:00:00Z ({e})") from e
    inside = lambda x: lo <= _t(x["createdAt"]) < hi  # noqa: E731
    if len(team["issues"]["nodes"]) >= LIMIT or len(team["members"]["nodes"]) >= LIMIT:
        raise TooMuch(f"{LIMIT} or more issues changed in this period, or {LIMIT} or more team members")
    people = {m["id"]: m["name"] for m in team["members"]["nodes"]}
    own = set(own)
    items, skipped, mine = [], 0, 0
    for i in team["issues"]["nodes"]:
        d, ev = details[i["id"]], []
        if len(d["history"]["nodes"]) >= LIMIT or len(d["comments"]["nodes"]) >= LIMIT:
            raise TooMuch(f"{i['identifier']} has {LIMIT} or more history entries or comments")
        hist = sorted((h for h in d["history"]["nodes"] if inside(h)), key=lambda h: _t(h["createdAt"]))
        names = lambda h, k: [x["name"].lower() for x in h.get(k) or []]  # noqa: E731
        moves = [h for h in hist if h.get("toState")]
        final = moves[-1]["toState"]["type"] if moves else None
        keep = []  # (history entry, kind): at most one of each kind
        if final in ("completed", "started"):  # the end state only, by whoever put it there
            keep.append((moves[-1], final))
        blocked = None
        for h in hist:  # an entry that both removes and adds the label counts as added: when unsure, report it
            if BLOCKED in names(h, "addedLabels"):
                blocked = h
            elif BLOCKED in names(h, "removedLabels"):
                blocked = None
        if blocked is not None:
            keep.append((blocked, "blocked"))
        for h, k in keep:
            who = (h.get("actor") or {}).get("id")
            if who in people:
                ev.append((_t(h["createdAt"]), Event(k, who)))
            else:
                skipped += 1
        for c in d["comments"]["nodes"]:
            if own and "id" not in c:
                raise RuntimeError("the tracker's answer carries no comment ids, so this tool's own updates cannot be told apart")
            if c.get("id") in own:
                mine += inside(c)
                continue
            if inside(c):
                who = (c.get("user") or {}).get("id")
                if who in people:
                    ev.append((_t(c["createdAt"]), Event("commented", who, c.get("body") or "")))
                else:
                    skipped += 1
        if ev:
            private = any(x["name"].lower() == PRIVATE for x in i["labels"]["nodes"])
            items.append(Item(i["identifier"], i["title"], private, i.get("description") or "", tuple(e for _, e in sorted(ev, key=lambda x: x[0]))))
    week = Week(team["name"], label, people, tuple(sorted(items, key=lambda x: x.id)), lo.date().isoformat())
    return week, {"issues_read": len(team["issues"]["nodes"]), "events_without_a_person": skipped, "own_updates_left_out": mine}


def own_comment_ids(db):
    """Every comment id this tool has chosen for an update, posted or not yet posted, in this database."""
    return {r["comment_id"] for r in db.all("select comment_id from updates where comment_id is not null")}


def read(t, key, team_id, since, until, label, own=()):
    http, body = t.call(key, "weekIssues", {"id": team_id, "since": since})
    if not body.get("data"):
        raise RuntimeError(f"could not read the team (http {http}): {body.get('errors')}")
    team, details = body["data"]["team"], {}
    for i in team["issues"]["nodes"]:
        http, b = t.call(key, "weekIssue", {"id": i["id"]})
        if not b.get("data"):
            raise RuntimeError(f"could not read {i['identifier']} (http {http}): {b.get('errors')}")
        details[i["id"]] = b["data"]["issue"]
    return build(team, details, since, until, label, own)


def read_team(t, key, team_key, since, until, label=None, own=()):
    """The same, by the team's short key. Used by the command line and by the live end-to-end check."""
    http, body = t.call(key, "whoami")
    teams = {x["key"]: x["id"] for x in ((body.get("data") or {}).get("teams") or {}).get("nodes", [])}
    if team_key not in teams:
        raise RuntimeError(f"this key cannot see a team with the key {team_key!r}")
    import datetime
    try:
        lo, hi = (_t(d).astimezone(datetime.timezone.utc) for d in (since, until))
    except ValueError as e:
        raise RuntimeError(f"dates must be ISO, like 2026-12-14 or 2026-12-14T00:00:00Z ({e})") from e
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000Z")  # noqa: E731
    return read(t, key, teams[team_key], iso(lo), iso(hi), label or f"week of {lo.date().isoformat()}", own)
