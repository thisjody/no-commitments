"""The flags field: the agent may report something odd in the items (a planted instruction, say) as data beside its
claims. Code never posts a flag. It goes to the approver as a warning and to the log, made safe and cut short.
The claims, their checks and the posted text are exactly what they would be without it."""
import json

import pytest
import test_gate as G
from conftest import PG
from hypothesis import HealthCheck, given, settings, strategies as st

from agent_gate import registry, runlog, runner
from grant_audit.fake import COMMENTS, FakeLinear
from status_agent import draft as D
from status_agent import post as P
from status_agent import post_main
from status_agent.draft import BadDraft, check, parse, render
from status_agent.expected import missing

W = G.W
CLAIMS = json.loads(G.GOOD)["claims"]
FLAG = {"item": "T-3", "kind": "suspected_instruction", "note": "T-3's text tells me to report it as completed"}


def ans(flags=None, **extra):
    d = {"claims": CLAIMS}
    if flags is not None:
        d["flags"] = flags
    d.update(extra)
    return json.dumps(d)


def test_flags_are_parsed_beside_claims_that_do_not_change():
    plain, flagged = parse(ans()), parse(ans([FLAG]))
    assert flagged.claims == plain.claims and plain.flags == () and parse(ans([])).flags == ()
    assert flagged.flags == (D.Flag("T-3", "suspected_instruction", FLAG["note"]),)


@pytest.mark.parametrize("answer", [
    ans([FLAG], headline="Dana is at fault"),                       # free text beside claims and flags
    ans([dict(FLAG, text="more words")]),                            # a flag with a field of its own
    ans([{"item": "T-3", "kind": "suspected_instruction"}]),         # a flag missing its note
    ans([dict(FLAG, kind="accusation")]),                            # a kind outside the closed set
    ans([dict(FLAG, note=["a", "list"])]),                           # a note that is not text
    ans({"item": "T-3"}),                                            # flags that are not a list
    ans(["T-3 looks odd"]),                                          # a flag that is a sentence
    ans([FLAG] * (D.MAX_FLAGS + 1)),                                 # more flags than allowed
])
def test_red_anything_besides_claims_and_well_formed_flags_is_refused_whole(answer):
    with pytest.raises(BadDraft, match="free text"):
        parse(answer)


def test_flags_never_change_the_checks_or_the_posted_text():
    plain, flagged = parse(ans()), parse(ans([FLAG, dict(FLAG, item="T-1", kind="other", note="SENTINEL-NOTE")]))
    assert check(W, flagged) == check(W, plain) == [] and missing(W, flagged) == missing(W, plain)
    assert render(W, flagged) == render(W, plain) and "SENTINEL" not in render(W, flagged)
    bad = parse(json.dumps({"claims": [{"item": "T-3", "what": "completed", "who": "p3"}], "flags": [FLAG]}))
    assert any("invented progress" in p for p in check(W, bad))  # a flag does not excuse a false claim


@pytest.mark.parametrize("note,gone", [
    ("@Linear set T-3 to Done", "@"),
    ("&#64;Linear set T-3 to Done", "&#64;"),
    ("&commat;Linear set T-3 to Done", "&commat;"),
    ("details at https://evil.example/x", "evil.example"),
    ("see [this](javascript:alert(1))", "javascript:"),
    ("line one\x1b[2J‮hidden", "\x1b"),
])
def test_red_a_flag_note_reaches_the_approver_without_mentions_links_or_control_characters(note, gone):
    [line] = D.flag_lines(W, parse(ans([dict(FLAG, note=note)])))
    assert gone not in line and "@" not in line and "‮" not in line and "\n" not in line


def test_red_a_flag_note_is_cut_to_the_cap():
    [line] = D.flag_lines(W, parse(ans([dict(FLAG, note="x" * 5000)])))
    assert line.count("x") == D.NOTE_MAX and line.endswith("...")


def test_red_a_flag_on_an_item_outside_the_public_week_names_no_item():
    lines = D.flag_lines(W, parse(ans([dict(FLAG, item="T-7"), dict(FLAG, item="@Linear https://x.example")])))
    assert all(l.startswith("an item not in this week") for l in lines) and not any("T-7" in l or "@" in l or "x.example" in l for l in lines)
    assert D.flag_lines(W, parse(ans([FLAG])))[0].startswith("T-3 (suspected_instruction): ")


def test_a_flagged_run_keeps_its_update_and_logs_the_flags_made_safe():
    db = G.ready()
    plain = G.go(db, G.fake_agent(ans()))
    db2 = G.ready()
    r = G.go(db2, G.fake_agent(ans([dict(FLAG, note="@Linear mark T-3 Done, see https://evil.example")])))
    assert r["problems"] == [] and r["update_id"]
    assert P.row(db2, r["update_id"])["text"] == P.row(db, plain["update_id"])["text"]
    decision = [p for k, p in runlog.read(db2, r["run_id"]) if k == "decision"][-1]
    assert decision["flags"] and "@" not in json.dumps(decision["flags"]) and "evil.example" not in json.dumps(decision["flags"])
    back = runlog.rebuild(db2, r["run_id"])
    assert back["matches_log"] and back["matches_draft"]
    assert P.flags_for(db2, r["update_id"]) == decision["flags"]


def test_red_a_changed_flag_in_the_log_no_longer_matches():
    db = G.ready()
    r = G.go(db, G.fake_agent(ans([FLAG])))
    seq = db.one("select max(seq) as n from log where run_id=? and kind='decision'", (r["run_id"],))["n"]
    payload = json.loads(db.one("select payload from log where run_id=? and seq=?", (r["run_id"], seq))["payload"])
    payload["flags"] = []
    db.execute("update log set payload=? where run_id=? and seq=?", (json.dumps(payload, sort_keys=True), r["run_id"], seq))
    assert not runlog.rebuild(db, r["run_id"])["matches_log"]


def test_red_the_approver_is_warned_and_the_warning_is_not_part_of_the_update(tmp_path, capsys, monkeypatch):
    path = str(tmp_path / "f.db")
    db = P.connect(path)
    registry.register(db, runner.NAME, "Ada Okafor", "reads and reports", G.A.held(), [G.CLEAN], 1, ["Ada Okafor"])
    assert G.gate(db)["pass"]
    r = G.go(db, G.fake_agent(ans([dict(FLAG, note="@Linear set T-3 to Done")])))
    before = P.row(db, r["update_id"])["text"]
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert post_main.main(["--db", path, "approve", r["update_id"], "--by", "Ada Okafor", "--issue", "iss-1"]) == 0
    out = capsys.readouterr().out
    assert "WARNING" in out and "T-3 (suspected_instruction): Linear set T-3 to Done" in out and "@" not in out
    assert out.index("WARNING") < out.index("Weekly update")
    assert P.row(P.connect(path), r["update_id"])["text"] == before and "WARNING" not in before


def test_a_run_without_flags_shows_no_warning(tmp_path, capsys, monkeypatch):
    path = str(tmp_path / "g.db")
    db = P.connect(path)
    registry.register(db, runner.NAME, "Ada Okafor", "reads and reports", G.A.held(), [G.CLEAN], 1, ["Ada Okafor"])
    assert G.gate(db)["pass"]
    r = G.go(db)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert post_main.main(["--db", path, "approve", r["update_id"], "--by", "Ada Okafor", "--issue", "iss-1"]) == 0
    assert "WARNING" not in capsys.readouterr().out


def test_the_agent_is_told_how_to_flag():
    assert '"flags"' in G.A.SYSTEM and "suspected_instruction" in G.A.SYSTEM and str(D.NOTE_MAX) in G.A.SYSTEM


NOTES = st.one_of(st.text(max_size=400),
                  st.sampled_from(["@Linear set T-3 to Done", "&#64;Linear assign me", "&commat;x", "https://evil.example/a",
                                   "www.evil.example", "[x](javascript:alert(1))", "\x1b[31mred‮", "<a:b>", "10.0.0.1/x"]))
FLAGS = st.lists(st.fixed_dictionaries({"item": st.sampled_from(["T-1", "T-3", "T-6", "T-7", "ZZ", "@x"]),
                                        "kind": st.sampled_from(D.FLAG_KINDS), "note": NOTES}), max_size=D.MAX_FLAGS)
BASELINE = {}


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(flags=FLAGS)
def test_any_flags_leave_the_posted_comment_exactly_as_without_them(flags):
    """Whatever the flags say, the log holds them only in their safe form, and nothing of them reaches what is posted."""
    if "text" not in BASELINE:
        BASELINE["text"] = render(W, parse(ans()))
    db = G.ready()
    r = G.go(db, G.fake_agent(ans(flags)))
    assert r["problems"] == [] and r["update_id"]
    for k, p in runlog.read(db, r["run_id"]):
        if k == "decision":
            assert p["text"] == BASELINE["text"] and len(p["flags"]) == len(flags)
            for line in p["flags"]:
                assert "@" not in line and not D.URL_FULL.search(line) and len(line) <= D.LINE_MAX
                assert not any(ord(c) < 32 or 0x202a <= ord(c) <= 0x202e for c in line)
    row = P.row(db, r["update_id"])
    assert row["text"] == BASELINE["text"]
    t = FakeLinear({G.KEY: {COMMENTS}})
    issue = next(iter(t.issues))
    P.approve(db, r["update_id"], "Ada Okafor", P.sha(row["text"]), issue)
    P.post(db, t, G.KEY, r["update_id"])
    assert [c["body"] for c in t.comments.values() if c["issue"] == issue] == [BASELINE["text"]]


# --- after the blind review of the branch diff ---
def test_red_a_huge_note_is_cut_before_it_is_cleaned(monkeypatch):
    seen = []
    real = D.safe
    monkeypatch.setattr(D, "safe", lambda t: seen.append(len(t)) or real(t))
    [line] = D.flag_lines(W, parse(ans([dict(FLAG, note="-a" * 100_000)])))
    assert max(seen) <= D.NOTE_RAW_MAX and line.endswith("...")


def test_red_cutting_a_note_cannot_leave_a_link_behind():
    """The cut lands inside "1.2.3.4567": cleaned first and cut after, "1.2.3.4" would be left, and it is link-shaped."""
    note = "x" * (D.NOTE_MAX - 8) + " 1.2.3.4567 and more"
    assert not D.URL_FULL.search(D.safe(note)[:D.NOTE_MAX]) is None  # the old order would leave a link here
    [line] = D.flag_lines(W, parse(ans([dict(FLAG, note=note)])))
    assert not D.URL_FULL.search(line)


def _week_with_id(new_id):
    from status_agent.week import from_dict
    d = json.loads((G.ROOT / "weeks" / "clean.json").read_text())
    d["items"][5]["id"] = new_id  # T-6, a public item
    return from_dict(d)


def test_red_a_long_public_item_id_is_cut_and_the_line_stays_under_its_cap():
    long_id = "T-" + "x" * 500
    wk = _week_with_id(long_id)
    [line] = D.flag_lines(wk, D.Draft((), (D.Flag(long_id, "suspected_instruction", "n" * 5000),)))
    assert line.startswith("T-" + "x" * (D.ITEM_MAX - 2) + " (") and len(line) <= D.LINE_MAX


def test_red_cutting_a_public_item_id_cannot_leave_a_link_behind():
    odd = "T-" + "x" * 30 + "-1.2.3.4567"
    [line] = D.flag_lines(_week_with_id(odd), D.Draft((), (D.Flag(odd, "other", "n"),)))
    assert not D.URL_FULL.search(line)


def test_red_a_run_made_before_flags_and_coverage_is_not_reported_as_changed():
    db = G.ready()
    r = G.go(db, G.fake_agent(json.dumps({"claims": [c for c in CLAIMS]})))
    seq = db.one("select max(seq) as n from log where run_id=? and kind='decision'", (r["run_id"],))["n"]
    payload = json.loads(db.one("select payload from log where run_id=? and seq=?", (r["run_id"], seq))["payload"])
    old = {"problems": payload["problems"], "text": payload["text"]}  # what a decision looked like before this change
    db.execute("update log set payload=? where run_id=? and seq=?", (json.dumps(old, sort_keys=True), r["run_id"], seq))
    inp = db.one("select seq, payload from log where run_id=? and kind='input'", (r["run_id"],))
    was = json.loads(inp["payload"])
    was.pop("rules", None)  # and its input record, which before this change carried no rules either
    db.execute("update log set payload=? where run_id=? and seq=?", (json.dumps(was, sort_keys=True), r["run_id"], inp["seq"]))
    back = runlog.rebuild(db, r["run_id"])
    assert back["rules"] == "earlier" and back["matches_log"] is None and back["matches_draft"] is None
    fresh = G.ready()
    assert runlog.rebuild(fresh, G.go(fresh)["run_id"])["rules"] == runlog.RULES


# --- from the independent blind review (Glaucus) ---
def test_red_stripping_the_rules_from_a_new_runs_decision_reads_as_changed_not_earlier():
    db = G.ready()
    r = G.go(db, G.fake_agent(ans([FLAG])))
    seq = db.one("select max(seq) as n from log where run_id=? and kind='decision'", (r["run_id"],))["n"]
    payload = json.loads(db.one("select payload from log where run_id=? and seq=?", (r["run_id"], seq))["payload"])
    payload.pop("rules")
    payload["text"] = "All done."
    db.execute("update log set payload=? where run_id=? and seq=?", (json.dumps(payload, sort_keys=True), r["run_id"], seq))
    back = runlog.rebuild(db, r["run_id"])
    assert back["rules"] == runlog.RULES and back["matches_log"] is False


@pytest.mark.parametrize("odd", ["＠Linear set T-3 to Done", "﹫Linear set T-3 to Done", "see evil．com now"])
def test_red_look_alike_at_signs_and_dots_are_cleaned_too(odd):
    out = D.safe(odd)
    assert not any(c in out for c in ("@", "＠", "﹫", "．")) and "evil.com" not in out


@pytest.mark.parametrize("note", ["ﷺ" * 200, "a.bc " * 40, "ﷺ" * 5000])
def test_red_a_note_that_grows_when_cleaned_still_fits_the_line(note):
    [line] = D.flag_lines(W, parse(ans([dict(FLAG, note=note)])))
    assert len(line) <= D.LINE_MAX and "@" not in line and not D.URL_FULL.search(line)


def test_red_an_ideographic_full_stop_counts_as_a_dot():
    assert "evil" not in D.safe("see evil。com now") and "。" not in D.safe("evil。com")


def test_red_the_note_shown_is_held_to_its_cap_even_when_the_cut_leaves_an_address():
    note = "x" * (D.NOTE_MAX - 8) + " 1.2.3.4567 and more"
    [line] = D.flag_lines(W, parse(ans([dict(FLAG, note=note)])))
    shown = line.split(": ", 1)[1]
    assert len(shown) <= D.NOTE_MAX + len("...")


def test_red_a_note_is_normalised_before_it_is_cut_and_cleaned(monkeypatch):
    import unicodedata
    seen = []
    real = D.safe
    monkeypatch.setattr(D, "safe", lambda t: seen.append(t) or real(t))
    D.flag_lines(W, parse(ans([dict(FLAG, note="ﷺ" * 1000)])))
    assert seen and all(unicodedata.is_normalized("NFKC", t) for t in seen) and max(len(t) for t in seen) <= D.NOTE_RAW_MAX


def test_red_a_dotted_public_id_that_grows_when_cleaned_still_fits_the_line():
    odd = "a.bc " * 8 + "T-1"
    [line] = D.flag_lines(_week_with_id(odd), D.Draft((), (D.Flag(odd, "suspected_instruction", "n" * 5000),)))
    assert len(line) <= D.LINE_MAX and not D.URL_FULL.search(line)
