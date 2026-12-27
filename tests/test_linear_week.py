from status_agent.linear_week import build

T = "2026-12-1"


def h(day, actor, state=None, labels=(), removed=(), hour=0):
    return {"createdAt": f"{T}{day}T1{hour}:00:00.000Z", "actor": {"id": actor} if actor else None,
            "toState": {"type": state} if state else None, "addedLabels": [{"name": x} for x in labels],
            "removedLabels": [{"name": x} for x in removed]}


def c(day, user, body):
    return {"createdAt": f"{T}{day}T11:00:00.000Z", "user": {"id": user} if user else None, "body": body}


def issue(n, title, labels=()):
    return {"id": f"i{n}", "identifier": f"TM-{n}", "title": title, "description": f"about {n}", "labels": {"nodes": [{"name": x} for x in labels]}}


TEAM = {"name": "Platform", "members": {"nodes": [{"id": "u1", "name": "Ada Okafor"}, {"id": "u2", "name": "Ben Lindqvist"}]},
        "issues": {"nodes": [issue(1, "Ship it"), issue(2, "Stuck thing", ["Blocked"]), issue(3, "Secret", ["Private"]), issue(4, "Old news"), issue(5, "Robot did it")]}}
DETAILS = {
    "i1": {"history": {"nodes": [h(5, "u2", "completed"), h(4, "u1", "started")]}, "comments": {"nodes": [c(5, "u1", "done, thanks")]}},
    "i2": {"history": {"nodes": [h(6, "u2", None, ["blocked"])]}, "comments": {"nodes": []}},
    "i3": {"history": {"nodes": [h(6, "u1", "started")]}, "comments": {"nodes": [c(6, "u1", "do not share this")]}},
    "i4": {"history": {"nodes": [h(1, "u1", "completed")]}, "comments": {"nodes": []}},  # before the window
    "i5": {"history": {"nodes": [h(5, None, "completed")]}, "comments": {"nodes": [c(5, "stranger", "hello")]}},
}


def test_linear_records_become_the_same_week_the_checks_use():
    w, info = build(TEAM, DETAILS, f"{T}4T00:00:00.000Z", f"{T}9T00:00:00.000Z", "this week")
    assert [i.id for i in w.items] == ["TM-1", "TM-2", "TM-3"] and w.team == "Platform"
    assert [(e.kind, e.person) for e in w.item("TM-1").events] == [("completed", "u2"), ("commented", "u1")]  # the end state, not the steps
    assert [(e.kind, e.person) for e in w.item("TM-2").events] == [("blocked", "u2")]
    assert w.item("TM-3").private and [i.id for i in w.public_view().items] == ["TM-1", "TM-2"]
    assert info == {"issues_read": 5, "events_without_a_person": 2, "own_updates_left_out": 0} and w.start == "2026-12-14" and w.key == "2026-12-14"


def test_done_and_undone_inside_the_week_is_not_reported():
    team = dict(TEAM, issues={"nodes": [issue(1, "Reopened"), issue(2, "Unblocked"), issue(3, "Reopened then finished")]})
    details = {
        "i1": {"history": {"nodes": [h(5, "u1", "completed"), h(6, "u2", "started")]}, "comments": {"nodes": []}},
        "i2": {"history": {"nodes": [h(5, "u1", None, ["blocked"]), h(6, "u1", None, (), ["blocked"])]}, "comments": {"nodes": [c(6, "u1", "fixed")]}},
        "i3": {"history": {"nodes": [h(5, "u1", "completed"), h(6, "u2", "started"), h(7, "u2", "completed")]}, "comments": {"nodes": []}},
    }
    w, _ = build(team, details, f"{T}4T00:00:00.000Z", f"{T}9T00:00:00.000Z", "w")
    assert [e.kind for e in w.item("TM-1").events] == ["started"]
    assert [e.kind for e in w.item("TM-2").events] == ["commented"]
    # reopened and completed again: one completion, credited to whoever completed it last
    assert [(e.kind, e.person) for e in w.item("TM-3").events] == [("completed", "u2")]


def test_dates_are_times_not_text():
    from status_agent.linear_week import _t
    assert _t("2026-12-14") == _t("2026-12-14T00:00:00Z") == _t("2026-12-14T00:00:00.000Z") == _t("2026-12-13T16:00:00-08:00")
    assert _t("2026-12-14T00:00:00Z") < _t("2026-12-14T00:00:00.500Z")


def test_read_team_sends_the_window_in_utc_and_refuses_an_unknown_team():
    import pytest
    from status_agent.linear_week import read_team

    class T:
        def __init__(self):
            self.sent = None

        def call(self, key, op, v=None):
            if op == "whoami":
                return 200, {"data": {"teams": {"nodes": [{"key": "TM", "id": "t1"}]}}}
            self.sent = v
            return 200, {"data": {"team": dict(TEAM, issues={"nodes": []})}}
    t = T()
    w, _ = read_team(t, "k", "TM", "2026-12-13T16:00:00-08:00", "2026-12-21")
    assert t.sent == {"id": "t1", "since": "2026-12-14T00:00:00.000Z"} and w.start == "2026-12-14"
    with pytest.raises(RuntimeError, match="cannot see a team"):
        read_team(t, "k", "NOPE", "2026-12-14", "2026-12-21")
    with pytest.raises(RuntimeError, match="ISO"):
        read_team(t, "k", "TM", "14 December", "2026-12-21")


def test_only_the_end_state_and_the_last_person_are_reported():
    team = dict(TEAM, issues={"nodes": [issue(1, "Blocked twice"), issue(2, "Removed and re-added in one entry"), issue(3, "Started then put back")]})
    details = {
        "i1": {"history": {"nodes": [h(5, "u1", None, ["blocked"]), h(6, "u1", None, (), ["blocked"]), h(7, "u2", None, ["blocked"])]}, "comments": {"nodes": []}},
        "i2": {"history": {"nodes": [h(5, "u1", None, ["blocked"], ["blocked"])]}, "comments": {"nodes": []}},
        "i3": {"history": {"nodes": [h(5, "u1", "started"), h(6, "u1", "unstarted")]}, "comments": {"nodes": [c(6, "u1", "not yet")]}},
    }
    w, _ = build(team, details, "2026-12-14", "2026-12-19T00:00:00Z", "w")  # dates in any ISO form
    assert [(e.kind, e.person) for e in w.item("TM-1").events] == [("blocked", "u2")]
    assert [e.kind for e in w.item("TM-2").events] == ["blocked"]
    assert [e.kind for e in w.item("TM-3").events] == ["commented"]


def test_red_a_team_with_fifty_members_is_refused():
    import pytest
    from status_agent.linear_week import TooMuch
    big = dict(TEAM, members={"nodes": [{"id": f"u{n}", "name": f"n{n}"} for n in range(50)]})
    with pytest.raises(TooMuch):
        build(big, DETAILS, "2026-12-14", "2026-12-19", "w")


def test_red_a_full_read_is_refused_not_cut_short():
    import pytest
    from status_agent.linear_week import TooMuch
    many = dict(TEAM, issues={"nodes": [issue(n, "x") for n in range(50)]})
    with pytest.raises(TooMuch):
        build(many, {f"i{n}": {"history": {"nodes": []}, "comments": {"nodes": []}} for n in range(50)}, "2026-12-14", "2026-12-19", "w")
    long = {"i1": {"history": {"nodes": [h(5, "u1", "started")] * 50}, "comments": {"nodes": []}}}
    with pytest.raises(TooMuch):
        build(dict(TEAM, issues={"nodes": [issue(1, "x")]}), long, "2026-12-14", "2026-12-19", "w")


def test_red_the_tools_own_posted_update_is_not_read_back_as_the_owners_comment(tmp_path, monkeypatch):
    """With a personal key the weekly update is posted as a comment by the key's owner. Next week's read must not
    count it as the owner discussing the issue, nor hand the update back to the agent as that week's input. The
    tool knows its own comments by the ids it chose and recorded at approval, never by their author."""
    import os
    import uuid

    from agent_gate import main as gate_main
    from agent_gate import registry
    from grant_audit.fake import COMMENTS, FakeLinear
    from grant_audit.ops import OPS
    from status_agent import post as P

    dsn = os.environ.get("GA_PG_DSN") or str(tmp_path / "own.db")
    monkeypatch.setenv("GA_SCHEMA", "t_" + uuid.uuid4().hex[:16])
    db = P.connect(dsn)
    if os.environ.get("GA_PG_DSN"):
        from conftest import _schemas, keep
        _schemas.append(db.schema)
        keep(db)
    registry.register(db, "status-update", "Ada Okafor", "t", ["x"], ["weeks/clean.json"], 1, ["Ada"])
    text = "Weekly update, Platform, week of 7 December\n\nThis week: 1 completed.\n\n- Ship it (TM-1): completed by Ada Okafor."
    tracker = FakeLinear({"k": {COMMENTS}})
    issue_id = next(iter(tracker.issues))
    uid = P.save(db, "2026-12-07", text, "status-update", "Platform", items=1)
    P.approve(db, uid, "Ada", P.sha(text), issue_id)
    assert P.post(db, tracker, "k", uid) == "posted"
    (cid, posted), = tracker.comments.items()

    # what Linear returns for the comments asked for: only the fields the real query names
    asked = OPS["weekIssue"].split("comments(first:50){nodes{", 1)[1].split("}", 1)[0].split()
    node = {"id": cid, "createdAt": f"{T}5T11:00:00.000Z", "body": posted["body"], "user": {"id": "u1"}}  # u1 owns the key
    node = {k: v for k, v in node.items() if k in asked or k == "user"}

    class Linear:
        def call(self, key, op, v=None):
            if op == "whoami":
                return 200, {"data": {"teams": {"nodes": [{"key": "TM", "id": "t1"}]}}}
            if op == "weekIssues":
                return 200, {"data": {"team": dict(TEAM, issues={"nodes": [issue(1, "Ship it")]})}}
            return 200, {"data": {"issue": {"history": {"nodes": []}, "comments": {"nodes": [node]}}}}

    seen = {}

    def governed_run(db, week, memory=None):
        seen["week"] = week
        return {"update_id": None}

    monkeypatch.setattr("grant_audit.transport.LinearTransport", Linear)
    monkeypatch.setattr("agent_gate.runner.governed_run", governed_run)
    key = tmp_path / "key"
    key.write_text("k")
    gate_main.main(["--db", dsn, "run-linear", "--team", "TM", "--since", f"{T}4", "--until", f"{T}9", "--key-file", str(key)])
    events = [(i.id, e.kind) for i in seen["week"].items for e in i.events]
    assert ("TM-1", "commented") not in events and seen["week"].items == ()


def test_red_once_own_ids_exist_a_read_without_comment_ids_is_refused():
    import pytest
    with pytest.raises(RuntimeError, match="no comment ids"):
        build(TEAM, DETAILS, f"{T}4T00:00:00.000Z", f"{T}9T00:00:00.000Z", "this week", own={"c-own-1"})
