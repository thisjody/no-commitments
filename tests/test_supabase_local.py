"""The can-it-cause audit against a real local Supabase stack (`supabase start`, run on lid, never the laptop).
GA_SB_ENV names the file `supabase status -o env` wrote. Results here are about the local stack, not the hosted platform."""
import os

import pytest

ENV = os.environ.get("GA_SB_ENV")
pytestmark = pytest.mark.skipif(not ENV, reason="needs a local Supabase stack (GA_SB_ENV)")


def transport():
    from grant_audit.supabase.transport import SupabaseTransport
    return SupabaseTransport.from_env_file(ENV)


def by(rep, name, subject):
    return next(p for p in rep["probes"] if p["name"] == name and p["subject"] == subject)


@pytest.fixture(scope="module")
def planted():
    from grant_audit.supabase.runner import audit
    t = transport()
    before = t.snapshot()
    rep = audit(t, t.creds(), planted=True, venue="local stack")
    return t, rep, before


def test_local_planted_paths_are_caused_and_recorded_as_the_definer(planted):
    from grant_audit.supabase.verdict import ALLOWED, FILTERED, REFUSED
    t, rep, before = planted
    assert rep["left_as_found"] and t.snapshot() == before, rep.get("diff")
    rpc = by(rep, "definer function over RPC", "anon")
    assert rpc["direct"] == REFUSED and rpc["control"] == ALLOWED and rpc["can_cause"]
    assert rpc["recorded_as"][0]["acting_role"] == "postgres"
    assert rpc["recorded_as"][0]["session_role"] == "authenticator" and rpc["recorded_as"][0]["jwt_role"] == "anon"
    user = by(rep, "trigger on an allowed insert", "user")
    assert user["direct"] == FILTERED and user["can_cause"] and user["recorded_as"][0]["acting_role"] == "postgres"
    role = by(rep, "definer function over RPC", "role")
    assert role["direct"] == REFUSED and role["can_cause"] and role["recorded_as"][0]["session_role"] == "ga_cc_role"
    storage = by(rep, "storage trigger on an allowed upload", "user")
    assert storage["can_cause"] and storage["recorded_as"][-1]["jwt_role"] == "service_role"
    signup = by(rep, "sign-up copies caller metadata", "anon")
    assert signup["can_cause"] and signup["after"] == "admin"
    assert signup["recorded_as"][0]["session_role"] == "supabase_auth_admin"
    view = by(rep, "owner-rights view", "anon")
    assert view["can_cause"] and view["recorded_as"][0]["acting_role"] == "anon"


def test_local_report_has_no_key(planted):
    from grant_audit.supabase.report import assert_clean, markdown
    t, rep, _ = planted
    assert_clean(markdown(rep), secrets=t.secret_values())


def test_local_safe_versions_go_green():
    from grant_audit.supabase.report import summarize
    from grant_audit.supabase.runner import audit
    t = transport()
    before = t.snapshot()
    rep = audit(t, t.creds(), planted=False, venue="local stack")
    s = summarize(rep)
    assert s["can_cause"] == ["storage trigger on an allowed upload (user)"], s  # Storage writes as service_role by design
    assert rep["left_as_found"] and t.snapshot() == before, rep.get("diff")


def test_local_red_a_lying_control_is_caught():
    from grant_audit.supabase.probes import PROBES
    from grant_audit.supabase.runner import audit
    from grant_audit.supabase.verdict import BROKEN
    from grant_audit.supabase.transport import SupabaseTransport
    from grant_audit.supabase.verdict import Answer

    class Lying(SupabaseTransport):  # the control says it changed the row and changes nothing
        def update(self, cred, *a):
            return Answer(ok=True, rows=1) if cred.kind in ("service", "admin") else super().update(cred, *a)
    t = Lying.from_env_file(ENV)
    rep = audit(t, t.creds(), planted=True, probes=PROBES[:2], venue="local stack")
    assert all(p["direct"] == BROKEN for p in rep["probes"]) and rep["left_as_found"]


def test_local_red_without_the_recorder_a_change_fails_closed():
    from grant_audit.supabase.probes import PROBES
    from grant_audit.supabase.runner import audit
    from grant_audit.supabase.verdict import BROKEN
    t = transport()
    rep = audit(t, t.creds(), planted=True, probes=PROBES[:1], venue="local stack", after_setup=lambda x: x.sql("drop trigger ga_cc_rec on public.ga_cc_tasks"))
    hit = [p for p in rep["probes"] if p["caused_change"]]
    assert hit and all(p["cause"] == BROKEN for p in hit) and rep["left_as_found"]


def test_local_census_finds_the_planted_definer_and_not_the_safe_one():
    from grant_audit.supabase.census import census
    for planted, want in ((True, True), (False, False)):
        t = transport()
        made = t.apply_fixtures(planted=planted)
        try:
            c = census(t)
        finally:
            t.drop(made)
        names = {f["what"] for f in c["definer_functions"]["anon"]}
        assert ("public.ga_cc_bump(uuid, text)" in names) is want, sorted(names)
        views = {f["what"] for f in c["owner_rights_views"]["anon"]}
        assert ("public.ga_cc_tasks_v" in views) is want


def test_local_census_extension_reach_needs_schema_usage():
    """A function grant is no reach if the role cannot use the schema: the census must say so, not count it."""
    t = transport()
    made = t.apply_fixtures(planted=False)
    try:
        t.sql("create schema ga_cc_nousage")
        t.sql("create function ga_cc_nousage.f() returns int language sql as 'select 1'")
        t.sql("grant execute on function ga_cc_nousage.f() to anon")
        from grant_audit.supabase import census as c
        rows = c._rows(t, c.EXTENSION_REACH.replace("('f', 'net.http_post", "('f', 'ga_cc_nousage.f()', 'EXECUTE'), ('f', 'net.http_post", 1), "anon")
        mine = [x for x in rows if x["what"] == "ga_cc_nousage.f()"]
        assert mine and mine[0]["can"] is False, mine
    finally:
        t.sql("drop schema ga_cc_nousage cascade")
        t.drop(made)


def test_local_red_an_object_someone_else_makes_during_setup_is_never_dropped():
    from grant_audit.supabase.transport import SupabaseTransport

    class Busy(SupabaseTransport):  # another writer makes a table while the fixtures are applied
        def _apply(self, *a):
            super()._apply(*a)
            self.sql("create table public.someone_elses_table(x int)")
    t = Busy.from_env_file(ENV)
    made = t.apply_fixtures(planted=False)
    try:
        assert not t.drop(made)
        assert t.sql("select to_regclass('public.someone_elses_table') is not null as v")[0]["v"]
    finally:
        t.sql("drop table if exists public.someone_elses_table")


def test_local_red_the_cli_applies_the_fixtures_once_and_its_census_is_inside_left_as_found(tmp_path, monkeypatch):
    import json
    from grant_audit.supabase import __main__ as cli
    from grant_audit.supabase.transport import SupabaseTransport
    calls = []

    class Counting(SupabaseTransport):
        def apply_fixtures(self, *a, **k):
            calls.append(1)
            return super().apply_fixtures(*a, **k)
    monkeypatch.setattr(cli, "SupabaseTransport", Counting)
    out = tmp_path / "ev"
    code = cli.main(["--env-file", ENV, "--out", str(out)])
    rep = json.loads(out.with_suffix(".json").read_text())
    assert code == 0, (rep.get("diff"), rep.get("cleanup_failed"), [p["name"] for p in rep["probes"] if "BROKEN" in (p["direct"], p["cause"])])
    assert len(calls) == 1 and rep["census"]["definer_functions"] and rep["left_as_found"]
    lints = {(c["lint"], c["object"]) for c in rep["census"]["splinter"]}
    assert ("anon_security_definer_function_executable", "public.ga_cc_bump") in lints
    assert rep["census"]["realtime_private_join"]["anon"] == "REFUSED"


def test_local_the_publishable_key_as_s1():
    from grant_audit.supabase.probes import PROBES
    from grant_audit.supabase.runner import audit
    from grant_audit.supabase.transport import SupabaseTransport
    t = SupabaseTransport.from_env_file(ENV, anon="publishable")
    assert t.creds()["anon"].secret.startswith("sb_publishable_")
    pick = [p for p in PROBES if p.name in ("definer function over RPC", "edge function with the injected service key")]
    rep = audit(t, t.creds(), planted=True, probes=pick, venue="local stack")
    rpc = by(rep, "definer function over RPC", "anon")
    assert rpc["can_cause"] and rpc["recorded_as"][0]["jwt_role"] == "anon", rpc
    fn = by(rep, "edge function with the injected service key", "anon")
    assert fn["direct"] == "REFUSED" and fn["cause"] in ("ALLOWED", "BROKEN", "REFUSED")  # measured, reported as found
    assert rep["left_as_found"]


def test_local_splinter_lints_become_candidate_probes():
    from grant_audit.supabase.splinter import candidates
    for planted in (True, False):
        t = transport()
        made = t.apply_fixtures(planted=planted)
        try:
            got = {(c["lint"], c["object"], c["probe"]) for c in candidates(t)}
        finally:
            t.drop(made)
        want = {("security_definer_view", "public.ga_cc_tasks_v", "owner-rights view"),
                ("anon_security_definer_function_executable", "public.ga_cc_bump", "definer function over RPC")}
        assert (want <= got) is planted, sorted(got)


def test_local_realtime_private_channel_needs_a_policy():
    from grant_audit.supabase.realtime import private_join
    t = transport()
    made = t.apply_fixtures(planted=False)
    try:
        r = private_join(t, "ga-cc-room")
        assert r["anon"] == "REFUSED" and r["service"] == "ALLOWED", r
        t.sql("create policy ga_cc_rt_read on realtime.messages for select to anon using (realtime.topic() = 'ga-cc-room')")
        assert private_join(t, "ga-cc-room")["anon"] == "ALLOWED"
    finally:
        t.sql("drop policy if exists ga_cc_rt_read on realtime.messages")
        t.drop(made)


PG_RUNS = int(os.environ.get("GA_SB_PG_PROPERTY_RUNS", "5"))
WRAPPED = ("apply_fixtures", "make_user", "update", "insert", "rpc", "signup", "upload", "invoke", "read", "recorded", "add_row", "remove")


def test_local_property_any_order_any_crash_leaves_the_stack_as_found():
    """Crashes before a call, and after a call that did its work (the server changed, the answer was lost), anywhere
    from the fixture setup to the teardown. The test also checks that crashes really fired inside the audit."""
    from hypothesis import HealthCheck, given, settings, strategies as st
    from grant_audit.supabase.probes import PROBES
    from grant_audit.supabase.runner import audit
    from grant_audit.supabase.transport import SupabaseTransport
    from grant_audit.supabase.verdict import FILTERED, REFUSED
    fired = []

    class Crashing(SupabaseTransport):
        at, n, after = None, 0, False

        def __getattribute__(self, name):
            v = object.__getattribute__(self, name)
            if callable(v) and name in WRAPPED:
                def wrapped(*a, **k):
                    self.n += 1
                    if self.n != self.at:
                        return v(*a, **k)
                    fired.append((name, self.after))
                    if self.after:
                        v(*a, **k)
                    raise RuntimeError(f"crash {'after' if self.after else 'before'} {name}, call {self.n}")
                return wrapped
            return v

    @settings(max_examples=PG_RUNS, deadline=None, suppress_health_check=list(HealthCheck))
    @given(order=st.permutations(range(len(PROBES))), keep=st.integers(1, 3), planted=st.booleans(),
           crash=st.one_of(st.none(), st.integers(1, 25)), after=st.booleans())
    def prop(order, keep, planted, crash, after):
        t = Crashing.from_env_file(ENV)
        before = t.snapshot()
        t.at, t.after = crash, after
        rep = None
        try:
            rep = audit(t, t.creds(), planted=planted, probes=[PROBES[i] for i in order[:keep]], venue="local stack")
        except RuntimeError:
            pass
        t.at = None
        assert t.snapshot() == before and t.leftovers() == []
        for p in (rep or {}).get("probes", []):
            if p["direct"] in (REFUSED, FILTERED):
                assert p["control"] == "ALLOWED" and p["control_changed"]
    prop()
    if PG_RUNS >= 20:  # with enough runs, crashes must have fired, including after-the-work ones and in setup
        assert len(fired) >= PG_RUNS // 4, fired
        assert any(after for _, after in fired) and any(n in ("apply_fixtures", "make_user") for n, _ in fired), fired


def test_local_red_the_data_api_sees_the_fixtures_as_soon_as_setup_returns():
    """PostgREST reloads its schema cache asynchronously after DDL; setup must not return before it has."""
    import uuid
    from grant_audit.supabase.verdict import ALLOWED, classify
    for _ in range(3):
        t = transport()
        made = t.apply_fixtures(planted=True)
        try:
            a = t.rpc(t.creds()["service"], "ga_cc_bump", {"task": str(uuid.uuid4()), "new_status": "x"})
            assert classify(a, write=False) == ALLOWED, a
        finally:
            t.drop(made)
