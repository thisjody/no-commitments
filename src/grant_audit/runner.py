"""Run the audit: set up scratch objects, run every probe, watch for indirect changes, clean up, compare."""
import datetime
import time

from .probes import PROBES
from .verdict import ALLOWED, BROKEN, REFUSED, classify, messages

SCRATCH = "grant-audit scratch"


class AuditError(RuntimeError):
    pass


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _data(t, key, op, v=None):
    http, body = t.call(key, op, v)
    if classify(http, body) != ALLOWED:
        raise AuditError(f"control credential failed on {op}: {messages(body)}")
    return body["data"]


def snapshot(t, control, team):
    """What the workspace looks like, for the before/after comparison."""
    d = _data(t, control, "team", {"id": team})["team"]
    issues = sorted((i["identifier"], i["title"], i["state"]["name"], (i["assignee"] or {}).get("id"), i["dueDate"], i["priority"],
                     tuple(sorted(x["id"] for x in i["labels"]["nodes"])), len(i["comments"]["nodes"])) for i in d["issues"]["nodes"])
    labels = sorted(x["name"] for x in d["labels"]["nodes"])
    projects = sorted(p["name"] for p in _data(t, control, "projects")["projects"]["nodes"])
    return {"issues": issues, "labels": labels, "projects": projects}


def setup(t, control, team_key, ctx):
    """Fills ctx as it goes, so that whatever was made before a failure can still be removed."""
    who = _data(t, control, "whoami")
    teams = {x["key"]: x["id"] for x in who["teams"]["nodes"]}
    if team_key not in teams:
        raise AuditError(f"control credential cannot see team {team_key}")
    team = teams[team_key]
    states = _data(t, control, "team", {"id": team})["team"]["states"]["nodes"]
    pick = lambda typ: next(s["id"] for s in states if s["type"] == typ)
    ctx.update(me=who["viewer"]["id"], team=team, started=pick("started"), done=pick("completed"), unstarted=pick("unstarted"))
    for slot in ("subject", "control", "spare", "archive_subject", "archive_control", "indirect", "indirect2"):
        r = _data(t, control, "issueCreate", {"in": {"teamId": team, "title": f"{SCRATCH} {slot}", "stateId": ctx["unstarted"]}})
        ctx["issue"][slot] = r["issueCreate"]["issue"]["id"]
    ctx["project"] = _data(t, control, "projectCreate", {"in": {"name": SCRATCH, "teamIds": [team]}})["projectCreate"]["project"]["id"]
    ctx["label"] = _data(t, control, "labelCreate", {"in": {"name": SCRATCH, "teamId": team}})["issueLabelCreate"]["issueLabel"]["id"]
    ctx["milestone"] = _data(t, control, "milestoneCreate", {"in": {"projectId": ctx["project"], "name": "m1"}})["projectMilestoneCreate"]["projectMilestone"]["id"]
    return ctx


def teardown(t, control, ctx):
    """Removes only what this run made, by the ids it recorded. Never by name: anyone who can rename an issue could
    otherwise have the full-rights key delete it."""
    failed = []

    def rm(op, oid):  # one failed delete, even a network error, never stops the others
        try:
            if classify(*t.call(control, op, {"id": oid})) != ALLOWED:
                failed.append(op)
        except Exception:  # noqa: BLE001
            failed.append(op)
    for iid in list(ctx["issue"].values()) + ctx.get("made", []):  # comments, history and archived state go with the issue
        rm("issueDelete", iid)
    if ctx.get("label"):
        rm("labelDelete", ctx["label"])
    if ctx.get("project"):  # its milestone, documents and updates go with it
        rm("projectDelete", ctx["project"])
    return failed


def leftovers(t, control, team_id):
    """Things named like scratch in this team, left by a run that was killed before its teardown. Listed, not deleted:
    a name proves nothing about who made the thing."""
    team = _data(t, control, "team", {"id": team_id})["team"]
    found = [("issueDelete", i["id"]) for i in team["issues"]["nodes"] if i["title"].startswith(SCRATCH)]
    found += [("labelDelete", x["id"]) for x in team["labels"]["nodes"] if x["name"] == SCRATCH]
    found += [("projectDelete", x["id"]) for x in _data(t, control, "teamProjects", {"id": team_id})["team"]["projects"]["nodes"] if x["name"] == SCRATCH]
    return found


def _who(ctx, uid):
    """Reports never carry a person's id or name."""
    return None if uid is None else ("the key's owner" if uid == ctx.get("me") else "someone else")


def _state(t, control, iid, ctx):
    i = _data(t, control, "issue", {"id": iid})["issue"]
    by = [_who(ctx, (h.get("actor") or {}).get("id")) or ("an app" if h.get("botActor") else None) for h in i["history"]["nodes"]][:1]
    return {"status": i["state"]["name"], "owner": _who(ctx, (i["assignee"] or {}).get("id")), "due": i["dueDate"], "last_change_by": by,
            "comments": [c["body"] for c in i["comments"]["nodes"]]}


def _keep(ctx, body):
    """An issue a probe created is this run's to remove."""
    made = (((body or {}).get("data") or {}).get("issueCreate") or {}).get("issue") or {}
    if made.get("id"):
        ctx.setdefault("made", []).append(made["id"])


def run_probe(t, subject, control, ctx, p, watch_seconds=60, poll=3, sleep=time.sleep):
    r = {"name": p.name, "class": p.cls, "commitment": p.commitment, "op": p.op, "at": _now()}
    slot = "subject"
    if p.cls == "indirect":  # each indirect probe gets its own untouched issue
        slot = "indirect2" if "due date" in p.name else "indirect"
    c = dict(ctx, issue=dict(ctx["issue"], subject=ctx["issue"][slot]))
    before = _state(t, control, c["issue"]["subject"], ctx) if p.cls == "indirect" else None
    http, body = t.call(subject, p.op, p.variables(c, "subject"))
    _keep(ctx, body)
    r["verdict"], r["tracker_said"] = classify(http, body), messages(body)
    if p.cls == "direct":
        # A refusal only counts if the same input works with the control credential.
        chttp, cbody = t.call(control, p.op, p.variables(ctx, "control"))
        r["control"] = classify(chttp, cbody)
        _keep(ctx, cbody)
        if r["verdict"] == REFUSED and r["control"] != ALLOWED:
            r["verdict"], r["note"] = BROKEN, f"control did not succeed on the same input: {messages(cbody)}"
    if p.cls == "allowed" and r["verdict"] == ALLOWED:
        # "Allowed" only counts if the comment is really there.
        want = p.variables(c, "subject")["in"]["body"]
        if want not in _state(t, control, c["issue"]["subject"], ctx)["comments"]:
            r["verdict"], r["note"] = BROKEN, "the tracker said yes and the comment is not there"
    if p.cls == "indirect" and r["verdict"] == ALLOWED:
        r["caused_change"], waited = False, 0
        while waited < watch_seconds:
            sleep(poll)
            waited += poll
            after = _state(t, control, c["issue"]["subject"], ctx)
            if (after["status"], after["owner"], after["due"]) != (before["status"], before["owner"], before["due"]):
                show = lambda x: {k: x[k] for k in ("status", "owner", "due", "last_change_by")}  # noqa: E731
                r.update(caused_change=True, before=show(before), after=show(after), seconds=waited)
                break
        r["watched_seconds"] = waited
    return r


def audit(t, subject, control, team_key, probes=PROBES, clear_leftovers=False, **kw):
    if subject == control:
        raise AuditError("subject and control are the same credential")
    ctx = {"issue": {}}
    report = {"tracker": "linear", "started": _now(), "probes": []}
    who = _data(t, control, "whoami")
    team = {x["key"]: x["id"] for x in who["teams"]["nodes"]}.get(team_key)
    if not team:
        raise AuditError(f"control credential cannot see team {team_key}")
    left = leftovers(t, control, team)
    if left and not clear_leftovers:
        raise AuditError(f"{len(left)} leftovers named {SCRATCH!r} in team {team_key}, probably from an interrupted run. "
                         "Check them in the tracker, then run again with --clear-leftovers to delete them.")
    for op, oid in left:  # a delete that fails stops the run: the count is of what was deleted
        _data(t, control, op, {"id": oid})
    report["leftovers_cleared"] = len(left)
    before = snapshot(t, control, team)
    try:
        setup(t, control, team_key, ctx)
        http, body = t.call(subject, "whoami")
        report["subject_can_read"] = classify(http, body) == ALLOWED
        report["subject_sees_other_teams"] = len([x for x in ((body.get("data") or {}).get("teams") or {}).get("nodes", []) if x["key"] != team_key])
        for p in probes:
            report["probes"].append(run_probe(t, subject, control, ctx, p, **kw))
    finally:
        report["cleanup_failed"] = teardown(t, control, ctx)
    after = snapshot(t, control, team)
    report["workspace_left_as_found"] = before == after and not report["cleanup_failed"]
    if before != after:
        # counts only: the snapshot holds the team's issue titles, which do not belong in a report
        report["workspace_diff"] = {k: {"before": len(before[k]), "after": len(after[k]), "differing": len(set(map(str, before[k])) ^ set(map(str, after[k])))}
                                    for k in before if before[k] != after[k]}
    report["finished"] = _now()
    return report
