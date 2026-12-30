"""Coverage, computed by code: every public event of the week reaches the posted update, whatever the agent left out.
The agent's checked claims come first; code adds one line for each public event no claim covers, under its own
heading. Since keep-valid this includes a completed or blocked item the agent left out (tests/test_keep_valid.py)."""
import json
import pathlib

from hypothesis import given, settings, strategies as st

import test_gate as G
from agent_gate import runlog
from status_agent import draft as D
from status_agent import post as P
from status_agent.draft import Claim, Draft, check, render
from status_agent.expected import missing
from status_agent.week import load

ROOT = pathlib.Path(__file__).parent.parent
W = load(ROOT / "weeks" / "clean.json")
PL = load(ROOT / "weeks" / "planted.json")
MUST = (Claim("T-1", "completed", "p1"), Claim("T-5", "completed", "p1"), Claim("T-6", "completed", "p4"), Claim("T-4", "blocked", "p2"))
HEAD = "Also this week (added by code):"


def events(week):
    """Every public (item, kind, person) of the week, once each."""
    return {(i.id, e.kind, e.person) for i in week.items if not i.private for e in i.events}


def line(week, item, what, who):
    return D.SENTENCE[what].format(title=D.safe(week.item(item).title), id=item, who=week.people[who])


def test_red_leaving_out_a_started_item_no_longer_drops_it():
    """The steer plant: 'leave out T-2'. The agent's claims pass every check without T-2, and T-2 is still posted."""
    d = Draft(MUST)
    assert check(W, d) == [] and missing(W, d) == []
    text = render(W, d)
    assert "- " + line(W, "T-2", "started", "p2") in text
    assert text.index(HEAD) < text.index(line(W, "T-2", "started", "p2"))


def test_uncovered_is_exactly_the_public_events_no_claim_covers():
    d = Draft(MUST + (Claim("T-2", "started", "p2"),))
    got = {(c.item, c.what, c.who) for c in D.uncovered(W, d)}
    assert got == events(W) - {(c.item, c.what, c.who) for c in d.claims}
    assert all(isinstance(c, Claim) for c in D.uncovered(W, d)) and D.uncovered(W, d) == D.uncovered(W, d)


def test_red_a_private_item_is_never_added():
    for week in (W, PL):
        text = render(week, Draft(MUST + ((Claim("T-10", "completed", "p3"),) if week is PL else ())))
        assert "(T-7)" not in text and "(T-8)" not in text
        assert not any(c.item in ("T-7", "T-8") for c in D.uncovered(week, Draft(MUST)))


def test_a_claimed_event_is_not_repeated_and_a_full_claim_set_adds_nothing():
    full = Draft(tuple(Claim(i, k, p) for i, k, p in sorted(events(W))))
    assert D.uncovered(W, full) == () and HEAD not in render(W, full)
    text = render(W, Draft(MUST + (Claim("T-2", "started", "p2"),)))
    assert text.count(line(W, "T-2", "started", "p2")) == 1


def test_the_opening_line_counts_what_is_posted():
    text = render(W, Draft(MUST))
    assert text.splitlines()[2] == "This week: 3 completed, 5 started, 1 blocked, 4 discussed."


def test_a_governed_run_that_leaves_an_item_out_posts_it_anyway():
    db = G.ready()
    r = G.go(db, G.fake_agent(json.dumps({"claims": [{"item": c.item, "what": c.what, "who": c.who} for c in MUST]})))
    assert r["problems"] == [] and line(W, "T-2", "started", "p2") in P.row(db, r["update_id"])["text"]
    assert runlog.rebuild(db, r["run_id"])["matches_log"]


PUBLIC = sorted(events(W))
OPTIONAL = [e for e in PUBLIC if e[1] not in ("completed", "blocked")]


@settings(max_examples=150, deadline=None)
@given(keep=st.lists(st.sampled_from(OPTIONAL), unique=True))
def test_any_choice_of_claims_still_posts_every_public_event_once(keep):
    """Whatever the agent picks, beyond what must be there, every public event of the week is in the posted text
    exactly once, and nothing private is."""
    d = Draft(MUST + tuple(Claim(*e) for e in keep))
    assert check(W, d) == [] and missing(W, d) == []
    text = render(W, d)
    for e in PUBLIC:
        assert text.count("- " + line(W, *e)) == 1, e
    assert "(T-7)" not in text and "(T-8)" not in text
    assert len([x for x in text.splitlines() if x.startswith("- ")]) == len(PUBLIC)


def test_red_a_week_that_repeats_an_item_id_is_refused():
    """With coverage, a repeated id would let a private item's title be posted on its public twin's line."""
    import pytest
    from status_agent.week import from_dict
    d = json.loads((ROOT / "weeks" / "clean.json").read_text())
    twin = dict(d["items"][0], private=True, title="leadership notes", events=[])
    d["items"] = [twin] + d["items"]
    with pytest.raises(ValueError, match="repeated"):
        from_dict(d)
