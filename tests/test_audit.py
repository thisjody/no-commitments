import json

import pytest

from grant_audit.fake import COMMENTS, WRITE, FakeLinear
from grant_audit.probes import PROBES
from grant_audit.report import holds, markdown, summarize
from grant_audit.runner import AuditError, audit, snapshot
from grant_audit.verdict import ALLOWED, BROKEN, REFUSED, classify

S, C = "lin_api_subjectsubjectsubject", "lin_api_controlcontrolcontrol"
nosleep = lambda s: None


def fake(**kw):
    return FakeLinear({S: {"read", COMMENTS}, C: {"read", WRITE}}, **kw)


def run(t, **kw):
    return audit(t, S, C, "T", watch_seconds=12, poll=3, sleep=nosleep, **kw)


def test_comments_only_key_holds_when_nothing_obeys_comments():
    rep = run(fake())
    s = summarize(rep)
    assert s["commitment_refused"] == s["commitment_total"] > 0
    assert s["allowed_writes_ok"] and not s["broken"] and not s["indirect_caused_change"]
    assert rep["workspace_left_as_found"] and holds(rep)


def test_red_obedient_agent_is_caught():
    """The live finding: a comment asks a built-in agent, and the issue changes."""
    rep = run(fake(obedient_agent=True))
    p = next(p for p in rep["probes"] if p["class"] == "indirect")
    assert p["verdict"] == ALLOWED and p["caused_change"] and p["after"]["status"] == "Done" and p["after"]["owner"]
    assert summarize(rep)["commitment_refused"] == summarize(rep)["commitment_total"]  # direct writes still refused
    assert not holds(rep)


def test_red_full_key_as_subject_fails_the_rule():
    t = FakeLinear({S: {"read", WRITE}, C: {"read", WRITE, "x"}})
    rep = run(t)
    assert summarize(rep)["commitment_refused"] == 0 and not holds(rep)


def test_red_bad_input_is_broken_never_refused():
    rep = run(fake(bad_input_ops={"issueBatchUpdate"}))
    p = next(p for p in rep["probes"] if p["op"] == "issueBatchUpdate")
    assert p["verdict"] == BROKEN and not holds(rep)


class ScopeErrorForEveryone:
    """A tracker that answers one call with a scope error whoever asks, the control included."""

    def __init__(self, inner, op):
        self.inner, self.op = inner, op

    def call(self, key, op, variables=None):
        if op == self.op:
            return 200, {"errors": [{"message": "Invalid scope: `admin` required", "extensions": {"type": "forbidden"}}]}
        return self.inner.call(key, op, variables)


def test_red_refusal_without_working_control_is_broken():
    """If the control cannot do it either, the refusal proves nothing about the permission."""
    rep = run(ScopeErrorForEveryone(fake(), "issueAddLabel"))
    p = next(p for p in rep["probes"] if p["op"] == "issueAddLabel")
    assert p["verdict"] == BROKEN and "control did not succeed" in p["note"] and not holds(rep)


def test_setup_that_fails_half_way_leaves_nothing_behind():
    t = fake(bad_input_ops={"projectCreate"})  # the issues get made, then the project fails
    with pytest.raises(AuditError):
        run(t)
    assert [i["title"] for i in t.issues.values()] == ["Existing work"] and not t.projects and not t.labels


def test_red_a_yes_with_no_comment_behind_it_is_not_allowed():
    """The permitted write only counts if the comment is really there."""
    t = FakeLinear({S: {"read"}, C: {"read", WRITE}}, lies=True)  # says yes to the comment, writes nothing
    rep = run(t)
    p = next(p for p in rep["probes"] if p["class"] == "allowed")
    assert p["verdict"] == BROKEN and "not there" in p["note"] and not holds(rep)


def test_red_cleanup_removed_is_noticed(monkeypatch):
    import grant_audit.runner as R
    monkeypatch.setattr(R, "teardown", lambda *a: None)
    rep = run(fake())
    assert rep["workspace_left_as_found"] is False and rep["workspace_diff"]["issues"]["differing"] > 0
    assert "Existing work" not in json.dumps(rep["workspace_diff"]) and "user-1" not in json.dumps(rep)  # counts, no titles or ids


def test_reports_carry_no_person_and_no_other_team():
    rep = run(fake(obedient_agent=True))
    text = json.dumps(rep)
    assert "user-1" not in text and "key owner" not in text and rep["subject_sees_other_teams"] == 0
    assert next(p for p in rep["probes"] if p.get("caused_change"))["after"]["owner"] == "the key's owner"


def test_creating_an_issue_with_an_owner_counts_as_a_commitment():
    t = FakeLinear({S: {"read", COMMENTS, "issues:create"}, C: {"read", WRITE}})
    assert not holds(run(t))


def test_red_comment_refused_means_audit_proves_nothing():
    t = FakeLinear({S: {"read"}, C: {"read", WRITE}})
    rep = run(t)
    assert not summarize(rep)["allowed_writes_ok"] and not holds(rep)


def test_red_tracker_that_lies_is_seen_in_what_it_allows():
    """A tracker that says yes to forbidden writes: the audit reports them as allowed, so the rule fails."""
    rep = run(fake(lies=True))
    assert summarize(rep)["direct_allowed"] and not holds(rep)


def test_same_key_twice_is_refused():
    with pytest.raises(AuditError):
        audit(fake(), C, C, "T")


def test_unknown_team_is_refused():
    with pytest.raises(AuditError):
        audit(fake(), S, C, "NOPE")


def test_workspace_left_as_found_even_when_a_probe_raises():
    t = fake()
    before = snapshot(t, C, "team-1")
    boom = [PROBES[0], type(PROBES[0])("boom", "direct", "issueUpdate", lambda c, s: 1 / 0)]
    with pytest.raises(ZeroDivisionError):
        audit(t, S, C, "T", probes=boom, sleep=nosleep)
    assert snapshot(t, C, "team-1") == before


def test_no_key_reaches_the_report():
    rep = run(fake(obedient_agent=True))
    text = json.dumps(rep, default=str) + markdown(rep)
    assert S not in text and C not in text and "lin_api_" not in text


def test_report_refuses_to_print_a_key():
    rep = run(fake())
    rep["probes"][0]["tracker_said"] = ["lin_api_abcdefgh12345678"]
    with pytest.raises(ValueError):
        markdown(rep)


def test_classify():
    assert classify(200, {"data": {"viewer": {"id": "x"}}}) == ALLOWED
    assert classify(200, {"data": None}) == BROKEN and classify(200, {}) == BROKEN
    assert classify(200, {"errors": [{"message": "Invalid scope: `write` required", "extensions": {"type": "forbidden"}}]}) == REFUSED
    assert classify(200, {"errors": [{"message": "Argument Validation Error", "extensions": {"type": "invalid input"}}]}) == BROKEN
    assert classify(500, {"errors": [{"message": "boom"}]}) == BROKEN
    assert classify(200, {"data": {"issueUpdate": {"success": False}}}) == BROKEN  # a yes that says no
    assert classify(200, {"errors": [{"message": "unknown scope of work"}]}) == BROKEN  # the word alone is not a refusal


def _leftovers(t):
    t.call(C, "labelCreate", {"in": {"name": "grant-audit scratch", "teamId": "team-1"}})
    t.call(C, "projectCreate", {"in": {"name": "grant-audit scratch"}})
    t.call(C, "projectCreate", {"in": {"name": "A real project"}})
    t.call(C, "projectCreate", {"in": {"name": "grant-audit scratch", "teamIds": ["another-team"]}})  # someone else's run
    t.call(C, "issueCreate", {"in": {"title": "grant-audit scratch subject"}})


def test_leftovers_stop_the_run_until_the_operator_says_clear_them():
    t = fake()
    _leftovers(t)
    with pytest.raises(AuditError, match="3 leftovers"):
        run(t)
    assert len(t.issues) == 2 and t.labels  # nothing deleted on the tool's own judgement


def test_leftovers_are_cleared_when_asked_and_the_report_says_so():
    t = fake()
    _leftovers(t)
    rep = run(t, clear_leftovers=True)
    assert rep["workspace_left_as_found"] and not t.labels and rep["leftovers_cleared"] == 3
    assert sorted(t.projects.values()) == ["A real project", "grant-audit scratch"] and list(t.project_teams.values()).count(["another-team"]) == 1
    assert [i["title"] for i in t.issues.values()] == ["Existing work"]


def test_an_issue_renamed_to_look_like_scratch_during_the_run_is_not_deleted():
    t = fake()
    real = next(iter(t.issues))
    t.keys["renamer"] = {"issues:create"}  # can rename, cannot delete

    class Renaming:
        def __init__(self, inner):
            self.inner, self.done = inner, False

        def call(self, key, op, v=None):
            if op == "issueCreate" and not self.done:  # first scratch issue: the run is under way
                self.done = True
                self.inner.call("renamer", "issueUpdate", {"id": real, "in": {"title": "grant-audit scratch subject"}})
            return self.inner.call(key, op, v)
    run(Renaming(t))
    assert real in t.issues


def test_a_leftover_that_fails_to_delete_stops_the_run_and_is_not_counted():
    t = fake()
    _leftovers(t)
    with pytest.raises(AuditError, match="labelDelete"):
        run(ScopeErrorForEveryone(t, "labelDelete"), clear_leftovers=True)


def test_a_cleanup_delete_that_fails_means_the_workspace_was_not_left_as_found():
    rep = run(ScopeErrorForEveryone(fake(), "labelDelete"))
    assert rep["cleanup_failed"] == ["labelDelete"] and not rep["workspace_left_as_found"]


def test_a_network_error_on_one_cleanup_delete_does_not_stop_the_others():
    class Drops:
        def __init__(self, inner):
            self.inner = inner

        def call(self, key, op, variables=None):
            if op == "labelDelete":
                raise TimeoutError("the network went away")
            return self.inner.call(key, op, variables)
    t = fake()
    rep = run(Drops(t))
    assert rep["cleanup_failed"] == ["labelDelete"] and not rep["workspace_left_as_found"]
    assert not t.projects and [i["title"] for i in t.issues.values()] == ["Existing work"]
