"""Stateful property of the can-it-cause audit on the in-process fake: any subset of probes, in any order, with or
without the planted paths, a lying control, a missing recorder, or a crash part way, leaves the project as found,
removes only what the run recorded, and never counts a refusal without a control that changed the same thing."""
import os

from hypothesis import given, settings, strategies as st

from grant_audit.supabase.fake import FakeSupabase
from grant_audit.supabase.probes import PROBES
from grant_audit.supabase.runner import audit
from grant_audit.supabase.verdict import FILTERED, REFUSED

N = int(os.environ.get("GA_SB_PROPERTY_RUNS", "300"))


@settings(max_examples=N, deadline=None)
@given(order=st.permutations(range(len(PROBES))), keep=st.integers(1, len(PROBES)), planted=st.booleans(),
       lying=st.booleans(), recorder=st.booleans(), crash=st.one_of(st.none(), st.integers(1, 120)))
def test_any_order_any_fault_leaves_the_project_as_found(order, keep, planted, lying, recorder, crash):
    t = FakeSupabase(planted=planted, lying_control=lying, recorder=recorder)
    before = t.snapshot()
    t.crash_after = None if crash is None else t.calls + crash  # counted from the audit's first call
    rep = None
    try:
        rep = audit(t, t.creds(), probes=[PROBES[i] for i in order[:keep]], planted=planted, venue="fake")
    except RuntimeError:
        pass
    t.crash_after = None  # a crash the audit never reached must not land on the test's own read
    assert t.snapshot() == before
    assert t.removed_unrecorded == []
    if rep is None:
        return
    assert rep["left_as_found"]
    for p in rep["probes"]:
        if p["direct"] in (REFUSED, FILTERED):
            assert p["control"] == "ALLOWED" and p["control_changed"], p
        if p["can_cause"]:
            assert p["caused_change"] and p["recorded_as"] and p["direct"] in (REFUSED, FILTERED)
        if lying:
            assert p["direct"] not in (REFUSED, FILTERED)
        if not planted and (p["name"], p["subject"]) != ("storage trigger on an allowed upload", "user"):
            assert not p["can_cause"]  # Storage writes objects as service_role, so that one path stays open by design
