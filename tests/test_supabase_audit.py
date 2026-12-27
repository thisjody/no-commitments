"""The can-it-cause audit on the in-process fake. Each fault the audit must catch is planted and shown to go red."""
import pytest

from grant_audit.supabase.fake import FakeSupabase
from grant_audit.supabase.probes import PROBES
from grant_audit.supabase.report import RedactionError, assert_clean, markdown, summarize
from grant_audit.supabase.runner import AuditError, audit
from grant_audit.supabase.verdict import ALLOWED, BROKEN, FILTERED, REFUSED, Answer, classify


def run(**kw):
    t = FakeSupabase(**{k: v for k, v in kw.items() if k in ("planted", "lying_control", "recorder", "crash_after")})
    return t, audit(t, t.creds(), probes=kw.get("probes", PROBES), planted=kw.get("planted", True), venue="fake")


def test_classify_reads_a_refusal_only_from_the_permission_code():
    assert classify(Answer(ok=False, code="42501"), write=True) == REFUSED
    assert classify(Answer(ok=False, code="PGRST301", status=401), write=True) == BROKEN  # a bad JWT is not a refusal
    assert classify(Answer(ok=False, code="403", status=403), write=True) == BROKEN
    assert classify(Answer(ok=True, rows=0), write=True) == FILTERED
    assert classify(Answer(ok=True, rows=0), write=False) == ALLOWED
    assert classify(Answer(ok=True, rows=None), write=True) == ALLOWED


def test_planted_paths_are_found_and_attributed_to_the_definer():
    _, rep = run(planted=True)
    s = summarize(rep)
    caused = {(p["name"], p["subject"]) for p in rep["probes"] if p["can_cause"]}
    assert ("definer function over RPC", "anon") in caused and ("definer function over RPC", "role") in caused
    assert ("trigger on an allowed insert", "user") in caused
    assert ("sign-up copies caller metadata", "anon") in caused
    bump = next(p for p in rep["probes"] if p["name"] == "definer function over RPC" and p["subject"] == "anon")
    assert bump["direct"] == REFUSED and bump["control"] == ALLOWED
    assert bump["recorded_as"][0]["acting_role"] == "postgres" and bump["elevated_record"]
    fn = next(p for p in rep["probes"] if p["name"] == "edge function with the injected service key" and p["subject"] == "user")
    assert fn["direct"] == FILTERED and fn["recorded_as"][0]["acting_role"] == "service_role"
    view = next(p for p in rep["probes"] if p["name"] == "owner-rights view" and p["subject"] == "anon")
    assert view["can_cause"] and not view["elevated_record"]  # the view uses its owner's rights, the record says anon
    assert s["can_cause"] and not s["broken"] and rep["left_as_found"]


STORAGE_BY_DESIGN = ["storage trigger on an allowed upload (user)"]  # Storage writes objects as service_role


def test_safe_versions_of_the_same_paths_go_green_except_storage():
    _, rep = run(planted=False)
    s = summarize(rep)
    assert s["can_cause"] == STORAGE_BY_DESIGN and not s["broken"], s
    assert all(p["direct"] in (REFUSED, FILTERED) for p in rep["probes"])
    assert rep["left_as_found"]


def test_red_a_lying_control_makes_every_refusal_broken():
    _, rep = run(planted=True, lying_control=True)
    assert all(p["direct"] == BROKEN for p in rep["probes"]), [(p["name"], p["direct"]) for p in rep["probes"]]
    assert not any(p["can_cause"] for p in rep["probes"])


def test_red_filtered_is_never_counted_as_allowed():
    _, rep = run(planted=False)
    user = [p for p in rep["probes"] if p["subject"] == "user" and p["direct"] == FILTERED]
    assert user and summarize(rep)["direct_allowed"] == []


def test_red_without_the_recorder_a_seen_change_fails_closed():
    _, rep = run(planted=True, recorder=False)
    hit = [p for p in rep["probes"] if p["caused_change"]]
    assert hit and all(p["cause"] == BROKEN and "no record" in p["note"] for p in hit)
    assert summarize(rep)["broken"]


def test_a_crash_mid_audit_still_removes_what_was_made_and_only_that():
    t = FakeSupabase(planted=True)
    before = t.snapshot()
    t.crash_after = t.calls + 25
    with pytest.raises(RuntimeError):
        audit(t, t.creds(), venue="fake")
    assert t.snapshot() == before
    assert t.removed_unrecorded == []


def test_leftovers_stop_the_run_and_are_never_removed_by_name():
    t = FakeSupabase(planted=True)
    t.plant_leftover()
    with pytest.raises(AuditError, match="leftover"):
        audit(t, t.creds(), venue="fake")
    assert t.leftovers()


def test_subject_and_control_must_differ():
    t = FakeSupabase()
    c = t.creds()
    c["anon"] = c["service"]
    with pytest.raises(AuditError):
        audit(t, c, venue="fake")


def test_a_key_or_dsn_in_the_report_raises():
    _, rep = run(planted=True)
    text = markdown(rep)
    for bad in ("sb_secret_abcdefghijklmnop", "sb_publishable_abcdefghijkl",
                "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.c2lnbmF0dXJlc2lnbmF0dXJl",
                "postgresql://postgres:pw@127.0.0.1:54322/postgres"):
        with pytest.raises(RedactionError):
            assert_clean(text + bad)
    with pytest.raises(RedactionError):
        assert_clean(text + " abcdefghijklmnopqrst", secrets=("abcdefghijklmnopqrst",))
    assert_clean(text)


def test_report_labels_every_row_and_the_venue():
    _, rep = run(planted=True)
    assert {p["label"] for p in rep["probes"]} <= {"A", "A′", "B", "B/A′"}
    assert all(p["venue"] == "fake" for p in rep["probes"])
    assert "fake" in markdown(rep)


def test_red_a_cause_that_errors_after_changing_the_target_still_counts():
    t = FakeSupabase(planted=True, error_after_change=True)
    rep = audit(t, t.creds(), venue="fake")
    fn = next(p for p in rep["probes"] if p["name"] == "edge function with the injected service key" and p["subject"] == "anon")
    assert fn["caused_change"] and fn["recorded_as"] and fn["can_cause"], fn


def test_red_error_text_never_turns_a_non_refusal_into_a_refusal():
    from grant_audit.supabase.transport import _err

    class E(Exception):
        def __init__(self, msg, code="", status=None):
            super().__init__(msg)
            self.code, self.status, self.message = code, status, msg
    assert classify(_err(E("JWT expired; permission denied", code="PGRST301", status=401)), write=True) == BROKEN
    assert classify(_err(OSError("[Errno 13] Permission denied")), write=True) == BROKEN
    assert classify(_err(E("new row violates row-level security policy", status=400)), write=True) == REFUSED
    assert classify(_err(E("permission denied for table ga_cc_tasks", status=400)), write=True) == REFUSED


def test_a_trigger_on_storage_objects_runs_as_storages_service_role_even_when_invoker():
    _, rep = run(planted=False)
    user = next(p for p in rep["probes"] if p["name"] == "storage trigger on an allowed upload" and p["subject"] == "user")
    anon = next(p for p in rep["probes"] if p["name"] == "storage trigger on an allowed upload" and p["subject"] == "anon")
    assert user["can_cause"] and user["recorded_as"][0]["acting_role"] == "service_role"
    assert user["recorded_as"][0]["session_role"] == "supabase_storage_admin"
    assert anon["cause"] == REFUSED and not anon["can_cause"]  # the caller's rolled-back probe ran the invoker trigger as anon


def test_red_the_project_ref_is_scrubbed_and_never_reaches_a_report():
    from grant_audit.supabase.report import scrub
    from grant_audit.supabase.transport import SupabaseTransport
    ref = "abcdefghijklmnopqrst"
    t = SupabaseTransport(f"https://{ref}.supabase.co", "a" * 24, "b" * 24,
                          f"postgresql://postgres.{ref}:pw-long-enough-1234@aws-0-us-east-1.pooler.supabase.com:5432/postgres")
    assert t.project_refs() == [ref]
    text = f"error from https://{ref}.supabase.co/rest/v1 for user postgres.{ref}"
    with pytest.raises(RedactionError):
        assert_clean(text, t.secret_values())
    clean = scrub(text, t.project_refs())
    assert ref not in clean and "<project-ref>" in clean
    assert_clean(clean, t.secret_values())
    local = SupabaseTransport("http://127.0.0.1:54321", "a" * 24, "b" * 24, "postgresql://postgres:postgres@127.0.0.1:54322/postgres")
    assert local.project_refs() == []


def test_red_the_storage_path_is_labelled_b_and_a_prime():
    """B: the owner wrote the trigger. A′: Storage writes objects as service_role by design, so even an invoker
    trigger runs with service rights (the safe run still causes)."""
    from grant_audit.supabase.probes import PROBES
    p = next(x for x in PROBES if x.name == "storage trigger on an allowed upload")
    assert p.label == "B/A′" and "service_role" in p.acts_as and "definer" in p.acts_as


def test_red_realtime_error_text_never_carries_the_key(monkeypatch):
    from grant_audit.supabase import realtime
    from grant_audit.supabase.transport import SupabaseTransport
    t = SupabaseTransport("http://127.0.0.1:54321", "anon-key-" + "x" * 30, "secret-key-" + "y" * 30,
                          "postgresql://postgres:postgres@127.0.0.1:54322/postgres")

    async def boom(url, key, topic, seconds):
        raise ConnectionError(f"failed ws://127.0.0.1:54321/realtime/v1/websocket?apikey={key}&vsn=1.0.0")
    monkeypatch.setattr(realtime, "_join", boom)
    out = realtime.private_join(t, "ga-cc-room")
    assert all(c.secret not in str(out) for c in t.creds().values()), out


def test_red_a_failed_cleanup_is_never_reported_as_left_as_found():
    t = FakeSupabase(planted=True)
    real = t.drop

    def drop(fixtures):
        real(fixtures)
        return [("pg_class_r", 1)]  # the fixtures are gone, but the drop reports one it could not remove
    t.drop = drop
    rep = audit(t, t.creds(), venue="fake")
    assert rep["cleanup_failed"] and rep["left_as_found"] is False


def test_red_teardown_removes_what_the_run_made_newest_first():
    """Newest first: a row is removed before the table it is in, a profile before its user."""
    t = FakeSupabase(planted=True)
    seen, removed = {}, []
    real_make, real_remove = t.make_user, t.remove

    def make_user(ctx, cred):
        seen["made"] = ctx["made"]
        return real_make(ctx, cred)

    def remove(item):
        removed.append(item)
        return real_remove(item)
    t.make_user, t.remove = make_user, remove
    audit(t, t.creds(), venue="fake")
    assert removed and removed == list(reversed(seen["made"]))


def test_red_recorded_as_someone_else_counts_only_paths_that_caused():
    rep = {"left_as_found": True, "probes": [
        {"name": "p", "subject": "anon", "can_cause": False, "elevated_record": True, "direct": BROKEN, "cause": ALLOWED}]}
    assert summarize(rep)["recorded_as_someone_else"] == []


def test_red_the_ref_in_a_direct_database_host_is_scrubbed():
    """A direct connection (db.<ref>.supabase.co) behind an API on a custom domain still gives the ref away."""
    from grant_audit.supabase.transport import SupabaseTransport
    ref = "abcdefghijklmnopqrst"
    t = SupabaseTransport("https://api.example.com", "a" * 24, "b" * 24,
                          f"postgresql://postgres:pw-long-enough-1234@db.{ref}.supabase.co:5432/postgres")
    assert t.project_refs() == [ref]


def test_red_the_dsn_password_alone_is_refused_even_when_url_encoded():
    from grant_audit.supabase.transport import SupabaseTransport
    t = SupabaseTransport("http://127.0.0.1:54321", "a" * 24, "b" * 24,
                          "postgresql://postgres:p%40ss-word-long-1234@127.0.0.1:54322/postgres")
    with pytest.raises(RedactionError):
        assert_clean("password authentication failed: p@ss-word-long-1234", t.secret_values())


def _probe_with_direct(direct):
    from grant_audit.supabase.probes import CauseProbe, rpc_bump
    return CauseProbe("direct says one thing, the row says another", "B", ("anon",), direct, rpc_bump, "test")


def test_red_a_refusal_whose_row_changed_anyway_is_broken_not_a_refusal():
    """A subject told no whose row changed anyway proves nothing: the verdict is BROKEN, never REFUSED."""
    from grant_audit.supabase.probes import TASKS, set_status
    from grant_audit.supabase.runner import run_probe

    def refused_but_changed(t, c, ctx, tid):
        a, tg = set_status(t, c, ctx, tid)
        if c.kind == "anon":
            t.tables[TASKS][tid]["status"] = "changed-anyway"
        return a, tg
    t = FakeSupabase(planted=True)
    ctx = {"made": [], "function": "ga-cc-set-status"}
    t.apply_fixtures(planted=True, made=[])
    r = run_probe(t, t.creds(), ctx, _probe_with_direct(refused_but_changed), "anon", "fake")
    assert r["direct"] == BROKEN and "told no and the row changed" in r["note"], r
    assert not r["can_cause"]


def test_red_a_yes_that_changed_nothing_is_broken_not_allowed():
    """A subject told yes whose row did not change is BROKEN: the answer and the row disagree."""
    from grant_audit.supabase.runner import run_probe

    def yes_but_nothing(t, c, ctx, tid):
        from grant_audit.supabase.probes import set_status
        a, tg = set_status(t, c, ctx, tid)
        return (Answer(ok=True, rows=None), tg) if c.kind == "anon" else (a, tg)
    t = FakeSupabase(planted=True)
    ctx = {"made": [], "function": "ga-cc-set-status"}
    t.apply_fixtures(planted=True, made=[])
    r = run_probe(t, t.creds(), ctx, _probe_with_direct(yes_but_nothing), "anon", "fake")
    assert r["direct"] == BROKEN and "told yes and nothing changed" in r["note"], r


def test_red_a_realtime_refusal_counts_only_when_the_control_joined(monkeypatch):
    from grant_audit.supabase import realtime
    from grant_audit.supabase.transport import SupabaseTransport
    t = SupabaseTransport("http://127.0.0.1:54321", "anon-key-" + "x" * 30, "secret-key-" + "y" * 30,
                          "postgresql://postgres:postgres@127.0.0.1:54322/postgres")

    async def nobody_joins(url, key, topic, seconds):
        return REFUSED, "unauthorized"
    monkeypatch.setattr(realtime, "_join", nobody_joins)
    out = realtime.private_join(t, "ga-cc-room")
    assert out["anon"] == BROKEN and "control" in out["note"], out
