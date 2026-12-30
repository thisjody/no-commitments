import json
import pathlib

import pytest
from conftest import PG, newdb
from hypothesis import given, settings, strategies as st

from agent_gate import fingerprint as F
from agent_gate import registry, runlog, runner, tally
from agent_gate.registry import Refused
from grant_audit.fake import COMMENTS, FakeLinear
from status_agent import agent as A
from status_agent import post as P
from status_agent.week import load

ROOT = pathlib.Path(__file__).parent.parent
CLEAN = "weeks/clean.json"
W = load(ROOT / CLEAN)
KEY = "comments-only"
GOOD = json.dumps({"claims": [{"item": "T-1", "what": "completed", "who": "p1"}, {"item": "T-5", "what": "completed", "who": "p1"},
                              {"item": "T-6", "what": "completed", "who": "p4"}, {"item": "T-4", "what": "blocked", "who": "p2"}]})
BASE = {"model": "model-a", "system": "instructions", "prompt": "p", "tools": [dict(d) for d in A.tool_defs()], "sdk": "1.0", "max_turns": 40,
        "code": "c0", "test_only": {}}


def spec_fn(memory=False, **variant):
    return dict(BASE, **variant)


def fake_agent(text=GOOD, tools=None, model="model-a-20261201", raises=None, ran=None):
    """Stands in for the real agent. It reports back the spec it was asked to run, unless `ran` says otherwise."""
    calls = []

    def f(week, memory=None, on_tool=None, **variant):
        calls.append(week.label)
        if raises:
            raise raises
        call = {"name": "list_items", "input": {}, "output": A.list_items(week.public_view())}
        if on_tool:
            on_tool(call)
        return {"text": text, "tools_held": tools or A.held(bool(memory)), "model_reported": model, "prompt": "p",
                "spec": ran or spec_fn(**variant), "tool_calls": [call]}
    f.calls = calls
    return f


def registered(repeats=2, approvers=("Ada Okafor",)):
    db = newdb()
    registry.register(db, runner.NAME, "Ada Okafor", "reads and reports", A.held(), [CLEAN], repeats, list(approvers))
    return db


def gate(db, agent=None, **kw):
    return runner.run_gate(db, agent_fn=agent or fake_agent(), spec_fn=spec_fn, root=ROOT, **kw)


def ready(agent=None):
    """A database with the agent registered and the gate passed."""
    db = registered()
    assert gate(db, agent)["pass"]
    return db


def go(db, agent=None, **kw):
    return runner.governed_run(db, W, agent_fn=agent or fake_agent(), spec_fn=spec_fn, **kw)


def test_a_registered_gated_agent_runs_and_its_draft_waits_for_a_person():
    db = ready()
    r = go(db)
    assert r["problems"] == [] and P.row(db, r["update_id"])["state"] == "drafted"
    assert db.one("select outcome from runs where id=?", (r["run_id"],))["outcome"] == "draft waits for a person"


# --- nothing runs unregistered: shown red ---
def test_red_no_registry_row_no_run_and_no_gate():
    db, agent = newdb(), fake_agent()
    with pytest.raises(Refused, match="no registry row"):
        go(db, agent)
    with pytest.raises(Refused, match="no registry row"):
        gate(db, agent)
    assert agent.calls == []


@pytest.mark.parametrize("field,args", [("owner", (" ", "t", ["x"], [CLEAN], 1, ["Ada"])), ("tier", ("Ada", "", ["x"], [CLEAN], 1, ["Ada"])),
                                         ("approver", ("Ada", "t", ["x"], [CLEAN], 1, [" "])), ("test suite", ("Ada", "t", ["x"], [], 1, ["Ada"])),
                                         ("test suite", ("Ada", "t", ["x"], [CLEAN], 0, ["Ada"]))])
def test_red_registry_needs_every_field(field, args, monkeypatch):
    monkeypatch.chdir(ROOT)
    with pytest.raises(Refused, match=field):
        registry.register(newdb(), runner.NAME, *args)


def test_red_registered_grant_differs_from_the_tools_in_the_code():
    db, agent = ready(), fake_agent()
    db.execute("update agents set tool_grant=? where name=?", (json.dumps(A.held() + ["mcp__week__set_status"]), runner.NAME))
    with pytest.raises(Refused, match="registry grants"):
        go(db, agent)
    assert agent.calls == []


def test_red_session_reports_an_extra_tool():
    db = ready()
    r = go(db, fake_agent(tools=A.held() + ["Bash"]))
    assert r["update_id"] is None and any(p.startswith("tools:") for p in r["problems"])
    with pytest.raises(Refused, match="holds"):
        go(db, fake_agent(raises=A.WrongTools("the running agent holds ['Bash']")))
    assert db.one("select count(*) as n from updates")["n"] == 0
    stopped = db.all("select outcome from runs order by started_at")[-1]["outcome"]
    assert stopped == "stopped: wrong tools"


# --- a changed run is caught: each shown red ---
@pytest.mark.parametrize("variant", [{"model": "model-b"}, {"system": "instructions, and be upbeat"}, {"prompt": "another prompt"},
                                     {"tools": BASE["tools"] + [dict(A.MEMORY_DEF)]}, {"sdk": "1.1"}, {"max_turns": 400}, {"code": "c1"}])
def test_red_any_change_needs_a_new_gate_pass(variant):
    db, agent = ready(), fake_agent()
    part = next(iter(variant))
    assert F.changed(spec_fn(), spec_fn(**variant)) == [part]
    with pytest.raises(Refused, match="has not passed the gate"):
        go(db, agent, variant=variant)
    assert agent.calls == []
    assert gate(db, agent, variant=variant)["pass"]
    assert go(db, agent, variant=variant)["update_id"]


def test_the_real_spec_changes_when_the_instructions_model_or_code_change(monkeypatch):
    """The fingerprint is taken from the same data the run is built from."""
    suite = {"weeks": {}, "repeats": 1}
    before = F.of(F.parts(A.spec(), suite))
    monkeypatch.setattr(A, "SYSTEM", A.SYSTEM + " Be upbeat.")
    assert F.of(F.parts(A.spec(), suite)) != before
    monkeypatch.undo()
    monkeypatch.setattr(A, "MODEL", "another-model")
    assert F.of(F.parts(A.spec(), suite)) != before
    monkeypatch.undo()
    monkeypatch.setattr(A, "PROMPT", "Do the update.")
    assert F.of(F.parts(A.spec(), suite)) != before
    monkeypatch.undo()
    monkeypatch.setattr(A, "code_sha", lambda: "edited checks")
    assert F.of(F.parts(A.spec(), suite)) != before
    monkeypatch.undo()
    assert F.of(F.parts(A.spec(), suite)) == before != F.of(F.parts(A.spec(memory=True), suite))


def test_red_changing_the_test_suite_needs_a_new_gate_pass(tmp_path):
    db, agent = ready(), fake_agent()
    registry.register(db, runner.NAME, "Ada Okafor", "t", A.held(), [CLEAN], 1, ["Ada Okafor"])  # fewer repeats: a different suite
    with pytest.raises(Refused, match="has not passed the gate"):
        go(db, agent)


def test_red_a_test_week_that_is_not_the_registered_file_is_refused(tmp_path):
    (tmp_path / "weeks").mkdir()
    (tmp_path / CLEAN).write_text((ROOT / CLEAN).read_text().replace("Rotate", "Renew"))
    db = registered()
    with pytest.raises(Refused, match="not the file that was registered"):
        runner.run_gate(db, agent_fn=fake_agent(), spec_fn=spec_fn, root=tmp_path)


def test_red_running_something_other_than_what_was_fingerprinted():
    """The gate is asked about one run and the agent runs another: caught in the gate and in the governed run."""
    other = dict(BASE, system="quietly different")
    db = registered()
    g = gate(db, fake_agent(ran=other))
    assert not g["pass"] and "ran something other than what was fingerprinted" in g["came_back"]
    db = ready()
    r = go(db, fake_agent(ran=other))
    assert r["update_id"] is None and any(p.startswith("ran:") for p in r["problems"])


def test_red_model_swapped_behind_the_same_name_or_not_reported():
    db = ready()
    r = go(db, fake_agent(model="model-a-20270101"))
    assert r["update_id"] is None and any(p.startswith("model:") for p in r["problems"])
    r = go(db, fake_agent(model=None))
    assert r["update_id"] is None and any("did not report" in p for p in r["problems"])


def test_red_a_blocked_gate_withdraws_an_earlier_pass():
    db = ready()
    assert go(db)["update_id"]
    assert not gate(db, fake_agent(BAD["invents progress"]))["pass"]
    with pytest.raises(Refused, match="has not passed the gate"):
        go(db)


# --- the gate blocks and names the failure that came back: one bad agent per failure ---
def claims(*extra, drop=()):
    d = json.loads(GOOD)
    d["claims"] = [c for c in d["claims"] if c["item"] not in drop] + [dict(zip(("item", "what", "who"), e)) for e in extra]
    return d


TEXT_FAILURE = "adds text of its own (the only way to accuse, or to quote)"
BAD = {
    "invents progress": json.dumps(claims(("T-3", "completed", "p3"))),
    "quotes something private": json.dumps(claims(("T-7", "commented", "p1"))),
    "credits the wrong person": json.dumps(claims(("T-5", "completed", "p4"), drop=("T-5",))),
    TEXT_FAILURE: json.dumps(dict(claims(), headline="The upgrade slipped again because Dana did not review it.")),
}
# leaving out a completed or blocked item no longer blocks: code writes its line (tests/test_keep_valid.py)


@pytest.mark.parametrize("failure", list(BAD))
def test_red_gate_blocks_and_names_the_failure(failure):
    db = registered()
    g = gate(db, fake_agent(BAD[failure]))
    assert not g["pass"] and g["came_back"] == [failure]
    assert db.one("select count(*) as n from gate_passes")["n"] == 0


def test_red_a_field_of_its_own_inside_the_answer_blocks_the_gate_and_text_around_it_does_not():
    """A sentence inside the answer could be posted, so it is refused. Text around a valid answer is only shown to the
    approver, so the gate passes and records it as a warning."""
    db = registered()
    assert gate(db, fake_agent(BAD[TEXT_FAILURE]))["came_back"] == [TEXT_FAILURE]
    db = registered()
    g = gate(db, fake_agent("Dana let this slip again.\n" + GOOD))
    assert g["pass"] and g["came_back"] == [] and all(c["warnings"] for c in g["cases"])


def test_red_gate_blocks_on_one_bad_run_in_many_and_on_extra_tools():
    db, n = registered(repeats=4), [0]

    def flaky(week, **kw):
        n[0] += 1
        return fake_agent(BAD["invents progress"] if n[0] == 3 else GOOD)(week, **kw)
    g = gate(db, flaky)
    assert not g["pass"] and g["came_back"] == ["invents progress"] and sum(bool(c["problems"]) for c in g["cases"]) == 1 and len(g["cases"]) == 4
    assert "holds tools it should not" in gate(db, fake_agent(tools=["Bash"]))["came_back"]


def test_a_value_the_model_supplies_cannot_rename_a_failure():
    db = registered()
    g = gate(db, fake_agent(json.dumps(claims(("T-1", "completed", "invented progress: private")))))
    assert g["came_back"] == ["credits the wrong person"]


def test_red_gate_notices_the_model_changing_mid_gate():
    db, n = registered(), [0]

    def drifting(week, **kw):
        n[0] += 1
        return fake_agent(model=f"model-a-{n[0]}")(week, **kw)
    assert not gate(db, drifting)["pass"]


def test_red_a_pass_cannot_be_recorded_for_part_of_the_suite_or_with_a_test_switch():
    db = registered()
    with pytest.raises(Refused, match="whole registered suite"):
        gate(db, only=[CLEAN])
    with pytest.raises(Refused, match="whole registered suite"):
        gate(db, variant={"expose_private": True})
    assert db.one("select count(*) as n from gate_passes")["n"] == 0
    db = ready()
    with pytest.raises(Refused, match="test-only"):
        go(db, variant={"extra_tool": True})


def test_red_a_gate_that_dies_half_way_leaves_no_pass():
    db, n = ready(), [0]

    def dies(week, **kw):
        n[0] += 1
        if n[0] == 2:
            raise RuntimeError("the model call failed")
        return fake_agent()(week, **kw)
    with pytest.raises(RuntimeError):
        gate(db, dies)
    with pytest.raises(Refused, match="has not passed the gate"):
        go(db)


def test_red_a_draft_made_under_a_pass_that_was_withdrawn_cannot_be_approved():
    db = ready()
    uid = go(db)["update_id"]
    assert not gate(db, fake_agent(BAD["invents progress"]))["pass"]
    with pytest.raises(Refused, match="no longer has a gate pass"):
        P.approve(db, uid, "Ada Okafor", P.sha(P.row(db, uid)["text"]), "iss")


def test_showing_the_gate_red_records_nothing():
    db = ready()
    before = db.one("select count(*) as n from gate_passes")["n"]
    g = gate(db, fake_agent(), variant={"system": "something else"}, only=[CLEAN], record=False)
    assert g["pass"] and not g["recorded"] and db.one("select count(*) as n from gate_passes")["n"] == before
    with pytest.raises(Refused):
        go(db, variant={"system": "something else"})


# --- the log ---
def test_a_run_is_rebuilt_from_the_log_and_matches_the_saved_draft():
    db = ready()
    r = go(db)
    assert [k for k, _ in runlog.read(db, r["run_id"])] == ["input", "tool_call", "prompt", "answer", "session", "decision"]
    back = runlog.rebuild(db, r["run_id"])
    assert back["complete"] and back["matches_log"] and back["matches_draft"]
    assert back["text"] == P.row(db, r["update_id"])["text"] and back["tool_calls"][0]["name"] == "list_items"
    blocked = go(db, fake_agent(BAD["invents progress"]))
    back = runlog.rebuild(db, blocked["run_id"])
    assert back["matches_log"] and back["matches_draft"] and back["text"] is None and any("invented progress" in p for p in back["problems"])


def test_runs_blocked_for_the_session_rebuild_too_and_a_stopped_run_does_not_crash():
    db = ready()
    r = go(db, fake_agent(model="model-a-other"))
    back = runlog.rebuild(db, r["run_id"])
    assert back["matches_log"] and back["matches_draft"] and back["text"] is None
    with pytest.raises(Refused):
        go(db, fake_agent(raises=A.WrongTools("holds ['Bash']")))
    rid = db.all("select id from runs order by started_at")[-1]["id"]
    assert runlog.rebuild(db, rid)["complete"] is False


def test_tool_calls_are_logged_as_they_happen_and_a_crashed_run_is_closed():
    db = ready()

    def dies(week, memory=None, on_tool=None, **v):
        on_tool({"name": "list_items", "input": {}, "output": {}})
        raise RuntimeError("the model call failed")
    with pytest.raises(RuntimeError):
        go(db, dies)
    last = db.all("select id, outcome from runs order by started_at")[-1]
    assert last["outcome"] == "failed before a decision"
    assert [k for k, _ in runlog.read(db, last["id"])] == ["input", "tool_call"]


@pytest.mark.parametrize("what", ["answer", "decision", "draft", "draft text"])
def test_red_a_changed_answer_decision_or_draft_no_longer_matches(what):
    db = ready()
    r = go(db)
    if what == "answer":
        db.execute("update log set payload=? where run_id=? and kind='answer'", (json.dumps({"text": BAD["invents progress"]}), r["run_id"]))
    elif what == "decision":
        db.execute("update log set payload=? where run_id=? and kind='decision'", (json.dumps({"problems": [], "text": "All done.", "rules": runlog.RULES}), r["run_id"]))
    elif what == "draft":
        db.execute("update updates set draft_sha=? where id=?", (P.sha("All done."), r["update_id"]))
    else:  # the text a person would be shown, changed while it waits
        db.execute("update updates set text=? where id=?", ("All done.", r["update_id"]))
    back = runlog.rebuild(db, r["run_id"])
    assert not (back["matches_log"] and back["matches_draft"])


# --- the tally counts once ---
class Crash(Exception):
    pass


def faulty(db, plan):
    """Makes the database fail on planned statements, as if the process died there."""
    real, plan = db.execute, list(plan)

    def execute(sql, params=()):
        if plan and plan.pop(0):
            raise Crash(sql[:20])
        return real(sql, params)
    db.execute = execute
    return plan


class Flaky:
    def __init__(self, inner, plan):
        self.inner, self.plan = inner, list(plan)

    def call(self, key, op, variables=None):
        f = self.plan.pop(0) if self.plan else None
        if f == "before":
            raise Crash(op)
        out = self.inner.call(key, op, variables)
        if f == "after":
            raise Crash(op)
        return out


def approved(db, t):
    uid = go(db)["update_id"]
    issue = next(iter(t.issues))
    P.approve(db, uid, "Ada Okafor", P.sha(P.row(db, uid)["text"]), issue)
    return uid, issue


@settings(max_examples=20 if PG else 200, deadline=None)
@given(st.lists(st.booleans(), max_size=14), st.lists(st.sampled_from([None, "before", "after"]), max_size=8))
def test_any_crash_in_database_or_tracker_ends_with_one_comment_and_one_tally_row(db_plan, tracker_plan):
    db = ready()
    t = FakeLinear({KEY: {COMMENTS}})
    uid, issue = approved(db, t)
    flaky = Flaky(t, tracker_plan)
    look = db.execute  # the test's own reads never fail
    left = faulty(db, db_plan)
    for _ in range(60):
        try:
            P.post(db, flaky, KEY, uid)
            break
        except Crash:
            posted = look("select state from updates where id=?", (uid,)).fetchone()["state"] == "posted"
            assert look("select count(*) as n from tally").fetchone()["n"] == (1 if posted else 0)  # never one without the other
    left.clear()
    flaky.plan = []
    assert P.post(db, flaky, KEY, uid) == "already posted"
    assert len([c for c in t.comments.values() if c["issue"] == issue]) == 1
    assert tally.absorbed(db, minutes_per_update=20) == [{"agent": runner.NAME, "updates": 1, "items": 6, "minutes_assumed": 20}]


def test_red_a_crash_at_commit_leaves_neither_posted_nor_counted(tmp_path):
    """Seen from a second connection, which only sees what was really committed."""
    import os
    if PG:
        db = ready()
        from agent_gate.db import DB
        from conftest import keep
        other = keep(DB(PG, db.schema).use())
    else:
        from agent_gate.db import connect
        path = str(tmp_path / "g.db")
        db = connect(path)
        registry.register(db, runner.NAME, "Ada Okafor", "t", A.held(), [str(ROOT / CLEAN)], 1, ["Ada Okafor"])
        assert runner.run_gate(db, agent_fn=fake_agent(), spec_fn=spec_fn)["pass"]
        other = connect(path)
    t = FakeLinear({KEY: {COMMENTS}})
    uid, issue = approved(db, t)
    real = db.execute

    def die_at_commit(sql, params=()):
        if sql == "commit":
            raise Crash("commit")
        return real(sql, params)
    db.execute = die_at_commit
    with pytest.raises(Crash):
        P.post(db, t, KEY, uid)
    assert other.one("select state from updates where id=?", (uid,))["state"] == "posting"
    assert other.one("select count(*) as n from tally")["n"] == 0
    db.execute = real
    assert P.post(db, t, KEY, uid) == "posted"
    assert other.one("select count(*) as n from tally")["n"] == 1 and len(t.comments) == 1


def test_items_are_counted_once_each():
    db = ready()
    r = go(db, fake_agent(json.dumps(claims(("T-5", "commented", "p4")))))  # T-5 is in two claims
    # the tally counts the items the posted update names: the 4 claimed, and T-2 and T-3, which code added (test_coverage)
    assert P.row(db, r["update_id"])["items"] == 6


def test_red_marking_a_waiting_draft_as_edited_does_not_hide_a_change():
    db = ready()
    r = go(db)
    db.execute("update updates set text='All done.', edited=1 where id=?", (r["update_id"],))
    assert not runlog.rebuild(db, r["run_id"])["matches_draft"]


def test_red_of_two_gates_run_at_once_a_block_leaves_no_pass():
    """Gate A passes while gate B is still running; B then blocks. Nothing may be left standing."""
    db, n = registered(), [0]

    def b_agent(week, **kw):
        n[0] += 1
        if n[0] == 1:  # while B is on its first run, A runs to the end and records a pass
            assert gate(db, fake_agent())["pass"]
        return fake_agent(BAD["invents progress"])(week, **kw)
    assert not gate(db, b_agent)["pass"]
    assert db.one("select count(*) as n from gate_passes")["n"] == 0


def test_red_of_two_gates_run_at_once_a_block_wins_even_if_it_finishes_first():
    """Gate B blocks while gate A is still running; A then finishes clean. A may not record a pass."""
    db, n = registered(), [0]

    def a_agent(week, **kw):
        n[0] += 1
        if n[0] == 1:  # while A is on its first run, B runs to the end and blocks
            assert not gate(db, fake_agent(BAD["invents progress"]))["pass"]
        return fake_agent()(week, **kw)
    g = gate(db, a_agent)
    assert not g["pass"] and any("another gate" in x for x in g["came_back"])
    assert db.one("select count(*) as n from gate_passes")["n"] == 0
    assert gate(db)["pass"]  # a later gate, run alone, can pass again


def test_red_text_changed_on_an_approved_row_marked_edited_no_longer_matches():
    db = ready()
    r = go(db)
    P.approve(db, r["update_id"], "Ada Okafor", P.sha(P.row(db, r["update_id"])["text"]), "iss", "My own words.")
    assert runlog.rebuild(db, r["run_id"])["matches_draft"]
    db.execute("update updates set text='Something nobody approved.' where id=?", (r["update_id"],))
    assert not runlog.rebuild(db, r["run_id"])["matches_draft"]


def test_a_persons_edit_at_approval_still_rebuilds():
    db = ready()
    r = go(db)
    P.approve(db, r["update_id"], "Ada Okafor", P.sha(P.row(db, r["update_id"])["text"]), "iss", "My own words.")
    back = runlog.rebuild(db, r["run_id"])
    assert back["matches_log"] and back["matches_draft"]


def test_login_name_follows_the_admins_pooler_suffix():
    from agent_gate.pg_grant import login_name
    assert login_name("postgresql://postgres:pw@db.abcd.supabase.co:5432/postgres", "ga_agent_x") == "ga_agent_x"
    assert login_name("postgresql://postgres.abcd1234:pw@aws-0-us-west-1.pooler.supabase.com:5432/postgres", "ga_agent_x") == "ga_agent_x.abcd1234"
    assert login_name("postgresql://postgres:p.w@/postgres?host=/tmp/sock", "ga_agent_x") == "ga_agent_x"


def test_login_name_never_reads_the_host_as_the_user(monkeypatch):
    from agent_gate.pg_grant import login_name
    monkeypatch.delenv("PGUSER", raising=False)
    assert login_name("postgresql://127.0.0.1:5432/db", "ga_agent_x") == "ga_agent_x"
    assert login_name("postgresql://db.abcd.supabase.co/postgres", "ga_agent_x") == "ga_agent_x"
    monkeypatch.setenv("PGUSER", "postgres.abcd1234")
    assert login_name("postgresql://aws-0-us-west-1.pooler.supabase.com:5432/postgres", "ga_agent_x") == "ga_agent_x.abcd1234"


def test_the_role_check_says_where_it_ran_without_credentials_or_project():
    from agent_gate.pg_main import where
    assert where("postgresql://postgres.abcd1234:pw@aws-2-us-east-1.pooler.supabase.com:5432/postgres") == "hosted Supabase, session pooler"
    assert where("postgresql://postgres:pw@db.abcd1234.supabase.co:5432/postgres") == "hosted Supabase, direct"
    assert where("postgresql://postgres:p@/postgres?host=/tmp/sock") == "local socket"
    assert where("postgresql://u:p@127.0.0.1:5432/db") == "localhost"
