from hypothesis import given, settings, strategies as st

from grant_audit.fake import COMMENTS, WRITE, FakeLinear
from grant_audit.probes import PROBES
from grant_audit.runner import audit, snapshot

S, C = "lin_api_subjectsubjectsubject", "lin_api_controlcontrolcontrol"


@settings(max_examples=150, deadline=None)
@given(order=st.permutations(range(len(PROBES))), keep=st.integers(1, len(PROBES)), agent=st.booleans(),
       scopes=st.sets(st.sampled_from([COMMENTS, "issues:create", WRITE])))
def test_any_probes_in_any_order_leave_the_workspace_as_found(order, keep, agent, scopes):
    t = FakeLinear({S: {"read"} | scopes, C: {"read", WRITE}}, obedient_agent=agent)
    before = snapshot(t, C, "team-1")
    rep = audit(t, S, C, "T", probes=[PROBES[i] for i in order[:keep]], watch_seconds=9, poll=3, sleep=lambda s: None)
    assert rep["workspace_left_as_found"] and snapshot(t, C, "team-1") == before
