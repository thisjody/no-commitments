"""Postgres only: runs where GA_PG_DSN points at a Postgres (developed against Supabase's image)."""
import uuid

import pytest
from conftest import PG, keep, newdb

pytestmark = pytest.mark.skipif(not PG, reason="needs Postgres")
PW = "t-" + uuid.uuid4().hex


def login(role):
    """The name to log in with: Supabase's shared pooler wants the project's suffix."""
    from agent_gate.pg_grant import login_name
    return login_name(PG, role)


def pair():
    from agent_gate import pg_grant
    from agent_gate.db import DB
    admin = newdb()
    role = pg_grant.setup(admin, PW)
    return admin, keep(DB(PG, admin.schema, user=login(role), password=PW).use())


def test_the_agents_role_reads_one_view_and_nothing_else():
    from agent_gate import pg_grant
    admin, agent = pair()
    assert agent.one("select current_user as u")["u"] == pg_grant.role_for(admin.schema)
    r = pg_grant.audit(agent, admin)
    assert r["holds"], ([x for x in r["rows"] if x["got"] != x["expected"]], r["holds_in_this_schema"], r["other_rights_elsewhere"])
    assert sorted(r["holds_in_this_schema"]) == [["relation", f"{admin.schema}.memory", "SELECT"], ["schema", admin.schema, "USAGE"]]
    assert sum(x["got"] == "refused" for x in r["rows"]) == len(r["rows"]) - 1
    assert admin.one("select count(*) as n from updates")["n"] == 0  # the control's writes were rolled back


def test_red_one_extra_grant_is_found_by_the_probes_and_by_the_catalog():
    from agent_gate import pg_grant
    admin, agent = pair()
    admin.c.execute(f"grant update on {admin.schema}.updates to {pg_grant.role_for(admin.schema)}")
    r = pg_grant.audit(agent, admin)
    assert not r["holds"] and not r["catalog_is_exactly_the_view"]
    assert ["relation", f"{admin.schema}.updates", "UPDATE"] in r["holds_in_this_schema"]
    assert {x["probe"] for x in r["rows"] if x["got"] != x["expected"]} == {"approve an update", "mark an update posted"}


def test_red_a_grant_no_probe_looks_for_is_still_found_by_the_catalog():
    from agent_gate import pg_grant
    admin, agent = pair()
    admin.c.execute(f"grant references on {admin.schema}.tally to {pg_grant.role_for(admin.schema)}")
    r = pg_grant.audit(agent, admin)
    assert all(x["got"] == x["expected"] for x in r["rows"]) and not r["holds"]


def test_red_a_write_grant_in_another_schema_is_found():
    from agent_gate import pg_grant
    a, agent = pair()
    b = newdb()
    a.c.execute(f"grant usage on schema {b.schema} to {pg_grant.role_for(a.schema)}")
    a.c.execute(f"grant insert on {b.schema}.tally to {pg_grant.role_for(a.schema)}")
    r = pg_grant.audit(agent, a)
    assert not r["holds"] and ["relation", f"{b.schema}.tally", "INSERT"] in r["other_rights_elsewhere"]
    a.c.execute(f"revoke all on {b.schema}.tally from {pg_grant.role_for(a.schema)}")
    a.c.execute(f"revoke all on schema {b.schema} from {pg_grant.role_for(a.schema)}")


def grant_and_check(statements, undo=()):
    from agent_gate import pg_grant
    admin, agent = pair()
    role = pg_grant.role_for(admin.schema)
    for st in statements:
        admin.c.execute(st.format(s=admin.schema, r=role))
    try:
        return pg_grant.audit(agent, admin), admin
    finally:
        for st in undo:
            admin.c.execute(st.format(s=admin.schema, r=role))


def test_red_read_access_somewhere_else_that_is_not_everyones_is_found():
    other = newdb()
    r, _ = grant_and_check([f"grant usage on schema {other.schema} to {{r}}", f"grant select on {other.schema}.updates to {{r}}"],
                           [f"revoke all on {other.schema}.updates from {{r}}", f"revoke all on schema {other.schema} from {{r}}"])
    assert not r["holds"] and ["relation", f"{other.schema}.updates", "SELECT"] in r["other_rights_elsewhere"]


def test_red_a_grant_on_one_column_is_found():
    r, admin = grant_and_check(["grant update (text) on {s}.updates to {r}"])
    assert not r["holds"] and ["column of relation", f"{admin.schema}.updates", "UPDATE"] in r["holds_in_this_schema"]


def test_red_maintain_is_found():
    v = newdb().c.execute("select current_setting('server_version_num')::int as v").fetchone()["v"]
    if v < 170000:
        pytest.skip("MAINTAIN is a Postgres 17 privilege")
    r, admin = grant_and_check(["grant maintain on {s}.updates to {r}"])
    assert not r["holds"] and ["relation", f"{admin.schema}.updates", "MAINTAIN"] in r["holds_in_this_schema"]


def test_red_membership_in_another_role_and_role_attributes_are_found():
    r, _ = grant_and_check(["grant pg_read_all_data to {r}"], ["revoke pg_read_all_data from {r}"])
    assert not r["holds"] and ["member of role", "pg_read_all_data", "yes"] in r["other_rights_elsewhere"]
    r, _ = grant_and_check(["alter role {r} createdb"], ["alter role {r} nocreatedb"])
    assert not r["holds"] and ["role attribute", "create database", "yes"] in r["other_rights_elsewhere"]


def test_red_execute_on_a_function_that_is_not_everyones_is_found():
    other = newdb()
    other.c.execute(f"create function {other.schema}.peek() returns int language sql security definer as 'select 1'")
    other.c.execute(f"revoke execute on function {other.schema}.peek() from public")
    r, _ = grant_and_check([f"grant usage on schema {other.schema} to {{r}}", f"grant execute on function {other.schema}.peek() to {{r}}"],
                           [f"revoke all on function {other.schema}.peek() from {{r}}", f"revoke all on schema {other.schema} from {{r}}"])
    assert not r["holds"] and ["function", f"{other.schema}.peek", "EXECUTE"] in r["other_rights_elsewhere"]


def test_keep_temp_setup_passes_the_audit_whether_or_not_temporary_rights_are_still_there():
    from agent_gate import pg_grant
    from agent_gate.db import DB
    admin = newdb()
    role = pg_grant.setup(admin, PW, lock_temp=False)
    agent = keep(DB(PG, admin.schema, user=login(role), password=PW).use())
    r = pg_grant.audit(agent, admin, temp_locked=False)
    assert r["temp_locked"] is False and r["holds"], ([x for x in r["rows"] if x["got"] != x["expected"]], r["other_rights_elsewhere"])
    admin.execute("insert into updates(id, week, text, state, team) values('d1','w','an unapproved draft','drafted','Platform')")
    assert agent.all("select text from memory") == []


def test_red_a_broken_statement_is_not_counted_as_refused():
    from agent_gate import pg_grant
    admin, agent = pair()
    assert pg_grant._try(agent, "delete from no_such_table")[0] == "broken"
    assert pg_grant._try(agent, "delete from updates where 1=0")[0] == "refused"


def test_the_role_cannot_make_temporary_objects_or_a_function_to_look_behind_the_view():
    from agent_gate import pg_grant
    admin, agent = pair()
    admin.execute("insert into updates(id, week, text, state, team) values('d1','w','an unapproved draft','drafted','Platform')")
    assert pg_grant._try(agent, "create temporary table x(y int)")[0] == "refused"
    assert pg_grant.leak_probe(agent)[0] == "refused"
    assert agent.all("select text from memory") == []
    barrier = admin.c.execute("select reloptions from pg_class c join pg_namespace n on n.oid=c.relnamespace where relname='memory' and nspname=%s", (admin.schema,)).fetchone()
    assert "security_barrier=true" in (barrier["reloptions"] or [])


def test_two_installs_on_one_server_have_separate_roles():
    from agent_gate import pg_grant
    from agent_gate.db import DB
    a = newdb()
    role_a = pg_grant.setup(a, "password-of-a")
    b = newdb()
    pg_grant.setup(b, "password-of-b")  # a second install on the same server
    still = keep(DB(PG, a.schema, user=login(role_a), password="password-of-a").use())  # the first install's credential still works
    assert still.one("select current_user as u")["u"] == role_a != pg_grant.role_for(b.schema)
    import psycopg
    with pytest.raises(psycopg.OperationalError, match="(?i)password|authentication"):
        DB(PG, b.schema, user=login(pg_grant.role_for(b.schema)), password="password-of-a")


def test_memory_is_the_last_posted_update_for_the_team():
    from agent_gate import pg_grant
    admin, agent = pair()
    read = pg_grant.memory_reader(agent, "Platform")
    assert read() is None
    for n, (team, state) in enumerate([("Platform", "posted"), ("Platform", "posted"), ("Platform", "approved"), ("Other", "posted")]):
        admin.execute("insert into updates(id, week, text, state, team, posted_at) values(?,?,?,?,?,?)", (str(n), "w", f"text {n}", state, team, float(n)))
    assert read() == "text 1"


def test_two_gates_settling_at_once_never_leave_a_pass_beside_a_block():
    """A pass sits uncommitted while a second gate records a block for the same run: the block must win."""
    import threading
    from agent_gate import runner
    from agent_gate.db import DB
    a = newdb()
    b = keep(DB(PG, a.schema).use())
    fp, held, go_on = "fp-" + uuid.uuid4().hex, threading.Event(), threading.Event()

    def pause():
        held.set()
        go_on.wait(5)
    first = threading.Thread(target=runner.settle, args=(a, fp, True, [], 0, {}, "m"), kwargs={"_before_commit": pause})
    first.start()
    assert held.wait(5)
    second = threading.Thread(target=runner.settle, args=(b, fp, False, [], 0, {}, "m"))
    second.start()
    second.join(1)  # with the lock it waits here for the first to commit
    go_on.set()
    first.join(5)
    second.join(5)
    passes = a.one("select count(*) as n from gate_passes where fingerprint=%s", (fp,))["n"]
    blocks = a.one("select count(*) as n from gate_blocks where fingerprint=%s", (fp,))["n"]
    assert blocks == 1 and passes == 0


def test_red_pg_main_keeps_temporary_rights_unless_asked_and_a_revoke_can_be_given_back(tmp_path):
    """Jody 12/23: by default pg_main leaves PUBLIC's temporary-object rights alone. --revoke-temp takes them,
    and --restore-temp gives them back."""
    from agent_gate import pg_main
    admin = newdb()
    db = admin.one("select current_database() as d")["d"]
    public_temp = lambda: admin.one(  # noqa: E731
        "select exists(select 1 from pg_database d, aclexplode(coalesce(d.datacl, acldefault('d', d.datdba))) a "
        "where d.datname = current_database() and a.grantee = 0 and a.privilege_type = 'TEMPORARY') as x")["x"]
    admin.c.execute(f'grant temporary on database "{db}" to public')  # start from Postgres's default
    (tmp_path / "dsn").write_text(PG)
    (tmp_path / "pw").write_text(PW)
    base = ["--db-file", str(tmp_path / "dsn"), "--agent-password-file", str(tmp_path / "pw"), "--schema", admin.schema]
    assert pg_main.main(base + ["--out", str(tmp_path / "keep")]) == 0
    assert public_temp(), "pg_main took temporary-object rights from PUBLIC without being asked"
    assert pg_main.main(base + ["--out", str(tmp_path / "revoke"), "--revoke-temp"]) == 0
    assert not public_temp()
    assert pg_main.main(["--db-file", str(tmp_path / "dsn"), "--schema", admin.schema, "--restore-temp"]) == 0
    assert public_temp()


def test_red_temp_taken_from_public_is_false_when_public_never_had_it(tmp_path):
    from agent_gate import pg_main
    import json
    admin = newdb()
    db = admin.one("select current_database() as d")["d"]
    admin.c.execute(f'revoke temporary on database "{db}" from public')
    try:
        (tmp_path / "dsn").write_text(PG)
        (tmp_path / "pw").write_text(PW)
        out = tmp_path / "revoke"
        assert pg_main.main(["--db-file", str(tmp_path / "dsn"), "--agent-password-file", str(tmp_path / "pw"),
                             "--schema", admin.schema, "--out", str(out), "--revoke-temp"]) == 0
        assert json.loads(out.with_suffix(".json").read_text())["temp_taken_from_public"] is False
    finally:
        admin.c.execute(f'grant temporary on database "{db}" to public')
