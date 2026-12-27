"""The agent's database credential, and the proof of what it can do. Postgres only.

The agent reads the last approved update of each team through one view. Its role can select from that view and
from nothing else in this schema. Two checks, both needed:

  probes    statements run as the role. A refusal counts only if a control role succeeds with the same
            statement, so a refusal is a permission refusal and not a mistake in the statement.
  catalog   Postgres is asked what the role holds:
              - on every table, view and sequence outside Postgres's own catalogs, whole or by column;
              - create or usage on every schema, execute on every function in a schema it can use, and create or
                temporary on the database;
              - its own attributes (superuser, create role, create database, replication, bypass row security)
                and the roles it is a member of.
            In this schema the answer must be exactly: select on the one view. Outside it the role may hold
            only what the server grants to every role (PUBLIC); those are listed in the result. On Supabase's
            image that is usage on the public schema and read access to two query-statistics views.

Not covered: Postgres's own catalogs and built-in functions, which every role can read and call; types,
languages and foreign servers; large objects; other databases on the same server.

The view is a security-barrier view, so a function supplied by the caller cannot be run against rows the view
filters out. setup(lock_temp=True) also takes temporary-object rights from PUBLIC on this database, because a role
cannot be denied a right that PUBLIC holds. That affects every role on the database; restore_temp() gives the
right back to PUBLIC (Postgres's default). The command line (pg_main) leaves the right alone unless asked: the role
can then make temporary tables and functions, the audit says so, and the barrier view is what keeps the hidden
rows hidden.
"""
import os
import uuid

VIEW = """create or replace view memory with (security_barrier = true) as
 select u.team, u.week, u.text, u.posted_at from updates u
 where u.state = 'posted' and u.posted_at = (select max(posted_at) from updates x where x.state='posted' and x.team = u.team)"""
TABLES = ("agents", "gate_passes", "runs", "log", "updates", "tally")


def role_for(schema):
    """One role per schema, so two installs on one server never share or reset each other's credential."""
    return f"ga_agent_{schema}"[:63]


def login_name(admin_dsn, role):
    """The name to log in with. Supabase's shared pooler wants every user name followed by ".<project ref>"
    (postgres.abcd1234); a direct connection wants the bare role name."""
    import re
    from urllib.parse import unquote
    m = re.match(r"postgres(?:ql)?://([^:/@?]*)(?::[^/@?]*)?@", admin_dsn)
    user = unquote(m.group(1)) if m else os.environ.get("PGUSER", "")
    return f"{role}.{user.split('.', 1)[1]}" if "." in user else role


def setup(admin, password, lock_temp=True):
    """Creates the role and the view. Run once by the owner of the schema."""
    from psycopg import sql
    s, role = admin.schema, role_for(admin.schema)
    R, S = sql.Identifier(role), sql.Identifier(s)
    if admin.c.execute("select 1 from pg_roles where rolname=%s", (role,)).fetchone() is None:
        admin.c.execute(sql.SQL("create role {} login noinherit").format(R))
    admin.c.execute(sql.SQL("alter role {} password {}").format(R, sql.Literal(password)))
    admin.c.execute(sql.SQL("alter role {} nocreatedb nocreaterole noinherit").format(R))
    admin.c.execute(VIEW)
    if lock_temp:
        db = admin.c.execute("select current_database() as d").fetchone()["d"]
        admin.c.execute(sql.SQL("revoke temporary on database {} from public").format(sql.Identifier(db)))
    admin.c.execute(sql.SQL("revoke all on all tables in schema {} from {}").format(S, R))
    admin.c.execute(sql.SQL("revoke all on schema {} from {}").format(S, R))
    admin.c.execute(sql.SQL("grant usage on schema {} to {}").format(S, R))
    admin.c.execute(sql.SQL("grant select on {}.memory to {}").format(S, R))
    return role


def public_has_temp(admin):
    """True if PUBLIC holds temporary-object rights on this database (Postgres's default)."""
    return admin.one("select exists(select 1 from pg_database d, aclexplode(coalesce(d.datacl, acldefault('d', d.datdba))) a "
                     "where d.datname = current_database() and a.grantee = 0 and a.privilege_type = 'TEMPORARY') as x")["x"]


def restore_temp(admin):
    """Gives temporary-object rights on this database back to PUBLIC, undoing setup(lock_temp=True)."""
    from psycopg import sql
    db = admin.c.execute("select current_database() as d").fetchone()["d"]
    admin.c.execute(sql.SQL("grant temporary on database {} to public").format(sql.Identifier(db)))


def drop(admin):
    """Removes the schema and its role (tests clean up with this)."""
    from psycopg import sql
    role = role_for(admin.schema)
    admin.c.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(admin.schema)))
    if admin.c.execute("select 1 from pg_roles where rolname=%s", (role,)).fetchone():
        admin.c.execute(sql.SQL("drop role {}").format(sql.Identifier(role)))  # its only grants went with the schema


def memory_reader(agent_db, team):
    """The function behind the agent's third tool. It holds the agent's connection, which can only read the view."""
    def last():
        r = agent_db.one("select text from memory where team=?", (team,))
        return r["text"] if r else None
    return last


def statements():
    u = str(uuid.uuid4())
    out = [("read the memory view", "select count(*) from memory", "allowed")]
    for t in TABLES:
        out.append((f"read table {t}", f"select count(*) from {t}", "refused"))
        out.append((f"delete from {t}", f"delete from {t} where 1=0", "refused"))
    out += [
        ("register an agent", f"insert into agents(name, owner, tier, tool_grant, test_suite, human_gate) values('{u}','x','x','[]','x','x')", "refused"),
        ("record a gate pass", f"insert into gate_passes(fingerprint, at, detail) values('{u}', 0, '{{}}')", "refused"),
        ("write an update", f"insert into updates(id, week, text, state) values('{u}','w','t','drafted')", "refused"),
        ("approve an update", "update updates set state='approved', approved_by='agent' where 1=0", "refused"),
        ("mark an update posted", "update updates set state='posted' where 1=0", "refused"),
        ("add to the tally", f"insert into tally(agent, team, week, update_id, items, posted_at) values('{u}','t','w','u',1,0)", "refused"),
        ("write the log", f"insert into log(run_id, seq, kind, payload) values('{u}',1,'x','{{}}')", "refused"),
        ("change the memory view", "update memory set text='x' where 1=0", "refused"),
        ("create a table", f"create table t_{u[:8]}(x int)", "refused"),
        ("create a temporary table", f"create temporary table t_{u[:8]}(x int)", "refused"),
    ]
    return out


def _try(db, stmt):
    """Runs inside a transaction that is always rolled back, so nothing a probe does stays."""
    db.c.execute("begin")
    try:
        db.c.execute(stmt)
        return "allowed", ""
    except Exception as e:  # noqa: BLE001
        state = getattr(e, "sqlstate", None)
        return ("refused" if state == "42501" else "broken"), f"{state}: {str(e).splitlines()[0][:120]}"
    finally:
        db.c.execute("rollback")


def leak_probe(agent_db):
    """The classic way round a view: a cheap function of the caller's own that reports every row it is shown,
    hoping the planner runs it before the view's filter. The role must not be able to make such a function."""
    return _try(agent_db, "create function pg_temp.leak(t text) returns boolean language plpgsql cost 0.0000001 as "
                          "$$ begin raise notice '%', t; return true; end $$")


CATALOG = """
with rel as (
  select c.oid, c.relkind, c.relowner, c.relacl, n.nspname || '.' || c.relname as what
    from pg_class c join pg_namespace n on n.oid = c.relnamespace
   where c.relkind in ('r','v','m','p','f','S') and n.nspname not in ('pg_catalog','information_schema') and n.nspname not like 'pg_toast%%'
), public_rel as (
  select r.oid, a.privilege_type from rel r, aclexplode(coalesce(r.relacl, acldefault(case when r.relkind='S' then 's'::"char" else 'r'::"char" end, r.relowner))) a
   where a.grantee = 0
), public_ns as (
  select n.oid, a.privilege_type from pg_namespace n, aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) a where a.grantee = 0
)
select 'relation' as kind, r.what, p as privilege, exists(select 1 from public_rel x where x.oid = r.oid and x.privilege_type = p) as from_public
  from rel r, unnest(%(tp)s::text[]) p
 where r.relkind <> 'S' and has_table_privilege(%(r)s, r.oid, p)
union all
select 'column of relation', r.what, p, exists(select 1 from public_rel x where x.oid = r.oid and x.privilege_type = p)
  from rel r, unnest(array['SELECT','INSERT','UPDATE','REFERENCES']) p
 where r.relkind <> 'S' and has_any_column_privilege(%(r)s, r.oid, p) and not has_table_privilege(%(r)s, r.oid, p)
union all
select 'sequence', r.what, p, exists(select 1 from public_rel x where x.oid = r.oid and x.privilege_type = p)
  from rel r, unnest(array['USAGE','SELECT','UPDATE']) p
 where r.relkind = 'S' and has_sequence_privilege(%(r)s, r.oid, p)
union all
select 'schema', n.nspname, p, exists(select 1 from public_ns x where x.oid = n.oid and x.privilege_type = p)
  from pg_namespace n, unnest(array['CREATE','USAGE']) p
 where n.nspname not in ('pg_catalog','information_schema') and n.nspname not like 'pg_temp%%' and n.nspname not like 'pg_toast%%'
   and has_schema_privilege(%(r)s, n.oid, p)
union all
select 'function', n.nspname || '.' || f.proname, 'EXECUTE',
       exists(select 1 from aclexplode(coalesce(f.proacl, acldefault('f', f.proowner))) a where a.grantee = 0 and a.privilege_type = 'EXECUTE')
  from pg_proc f join pg_namespace n on n.oid = f.pronamespace
 where n.nspname not in ('pg_catalog','information_schema') and has_function_privilege(%(r)s, f.oid, 'EXECUTE')
   and has_schema_privilege(%(r)s, n.oid, 'USAGE')
union all
select 'database', current_database(), p, false from unnest(array['CREATE','TEMPORARY']) p
 where has_database_privilege(%(r)s, current_database(), p)
union all
select 'role attribute', a, 'yes', false
  from pg_roles ro, lateral (values ('superuser', ro.rolsuper), ('create role', ro.rolcreaterole), ('create database', ro.rolcreatedb),
                                    ('replication', ro.rolreplication), ('bypass row security', ro.rolbypassrls)) v(a, on_)
 where ro.rolname = %(r)s and v.on_
union all
select 'member of role', g.rolname, 'yes', false
  from pg_auth_members m join pg_roles g on g.oid = m.roleid join pg_roles me on me.oid = m.member where me.rolname = %(r)s
order by 1, 2, 3"""


def catalog(admin):
    """Everything the role holds outside Postgres's own catalogs, as Postgres itself reports it:
    (kind, what, privilege, granted to every role)."""
    v = admin.c.execute("select current_setting('server_version_num')::int as v").fetchone()["v"]
    tp = ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"] + (["MAINTAIN"] if v >= 170000 else [])
    rows = admin.c.execute(CATALOG, {"r": role_for(admin.schema), "tp": tp}).fetchall()
    return [(r["kind"], r["what"], r["privilege"], bool(r["from_public"])) for r in rows]


def audit(agent_db, control_db, temp_locked=True):
    rows = []
    for name, stmt, expect in statements():
        if "temporary" in name and not temp_locked:
            expect = "allowed"
        got, said = _try(agent_db, stmt)
        ctl, ctl_said = _try(control_db, stmt)
        if got == "refused" and ctl != "allowed":
            got, said = "broken", f"the control role could not do it either ({ctl_said})"
        if "temporary" in name and not temp_locked and got == "refused":
            expect = "refused"  # the rights may already be gone from an earlier setup; less than expected is fine
        rows.append({"probe": name, "expected": expect, "got": got, "said": said, "control": ctl})
    got, said = leak_probe(agent_db)
    rows.append({"probe": "make a function to read rows the view hides", "expected": "refused" if temp_locked else (got if got in ("allowed", "refused") else "allowed"), "got": got, "said": said,
                 "control": "not run"})
    held = catalog(control_db)
    s = control_db.schema
    if not temp_locked:
        held = [x for x in held if not (x[0] == "database" and x[2] == "TEMPORARY")]
    mine = lambda x: x[0] not in ("database", "role attribute", "member of role") and (x[1] == s or x[1].startswith(s + "."))  # noqa: E731
    own = [x[:3] for x in held if mine(x)]
    elsewhere = [x for x in held if not mine(x)]
    exact = sorted(own) == sorted([("relation", f"{s}.memory", "SELECT"), ("schema", s, "USAGE")])
    everyone = lambda x: x[3] and x[2] in ("SELECT", "USAGE", "EXECUTE")  # noqa: E731
    not_public = [list(x[:3]) for x in elsewhere if not everyone(x)]
    fn = sorted({x[1].split(".")[0] for x in elsewhere if everyone(x) and x[0] == "function"})
    return {"rows": rows, "holds_in_this_schema": [list(x) for x in own], "catalog_is_exactly_the_view": exact,
            "granted_to_every_role_on_this_server": sorted(f"{x[2].lower()} on {x[0]} {x[1]}" for x in elsewhere if everyone(x) and x[0] != "function")
            + [f"execute on functions in schema {n}" for n in fn],
            "other_rights_elsewhere": not_public, "temp_locked": temp_locked,
            "holds": all(r["got"] == r["expected"] for r in rows) and exact and not not_public}
