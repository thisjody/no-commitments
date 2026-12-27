"""The census: what Postgres says each subject role can reach that runs with someone else's rights. It finds the
candidates; the probes prove them live. It closes no-commitments' own known limit (a function open to every role
that runs with its owner's rights would not stand out in pg_grant's catalog).

Everything here reads the catalog. The "defaults" part makes a table and a function, and enables pg_net and
pg_cron, inside one transaction that is always rolled back, to see what a new object gets by default.
"""
ROLES = ("anon", "authenticated", "ga_cc_role")
EXPOSED = ("public", "graphql_public")  # the schemas the local stack's Data API serves (config.toml api.schemas)

DEFINER = """
select format('%%s.%%s(%%s)', n.nspname, f.proname, oidvectortypes(f.proargtypes)) as what, pg_get_userbyid(f.proowner) as owner, n.nspname = any(%(exposed)s) as over_data_api,
       coalesce(array_to_string(f.proconfig, ' '), '') like '%%search_path=%%' as pins_search_path,
       exists(select 1 from aclexplode(coalesce(f.proacl, acldefault('f', f.proowner))) a
               where a.grantee = 0 and a.privilege_type = 'EXECUTE') as from_public
  from pg_proc f join pg_namespace n on n.oid = f.pronamespace
 where f.prosecdef and n.nspname not in ('pg_catalog', 'information_schema')
   and has_schema_privilege(%(r)s, n.oid, 'USAGE') and has_function_privilege(%(r)s, f.oid, 'EXECUTE')
 order by 1"""

VIEWS = """
select n.nspname || '.' || c.relname as what, pg_get_userbyid(c.relowner) as owner,
       array(select p from unnest(array['SELECT','INSERT','UPDATE','DELETE']) p where has_table_privilege(%(r)s, c.oid, p)) as can
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
 where c.relkind in ('v', 'm') and n.nspname not in ('pg_catalog', 'information_schema')
   and not coalesce((select option_value::bool from pg_options_to_table(c.reloptions) where option_name = 'security_invoker'), false)
   and has_schema_privilege(%(r)s, n.oid, 'USAGE') and has_table_privilege(%(r)s, c.oid, 'SELECT,INSERT,UPDATE,DELETE')
 order by 1"""

TRIGGERS = """
select n.nspname || '.' || c.relname as on_table, tg.tgname as trigger, f.oid::regprocedure::text as function,
       f.prosecdef as definer, pg_get_userbyid(f.proowner) as owner
  from pg_trigger tg join pg_proc f on f.oid = tg.tgfoid join pg_class c on c.oid = tg.tgrelid join pg_namespace n on n.oid = c.relnamespace
 where not tg.tgisinternal and has_schema_privilege(%(r)s, n.oid, 'USAGE')
   and has_table_privilege(%(r)s, c.oid, 'INSERT,UPDATE,DELETE')
 order by 1, 2"""

# Tables a narrow caller writes to through a platform server rather than with its own grants.
SERVER_TRIGGERS = """
select tg.tgrelid::regclass::text as on_table, tg.tgname as trigger, f.oid::regprocedure::text as function,
       f.prosecdef as definer, pg_get_userbyid(f.proowner) as owner
  from pg_trigger tg join pg_proc f on f.oid = tg.tgfoid
 where not tg.tgisinternal and tg.tgrelid in ('auth.users'::regclass, 'storage.objects'::regclass)
 order by 1, 2"""

EXTENSION_REACH = """
select x.what, x.priv, has_schema_privilege(%(r)s, split_part(x.what, '.', 1), 'USAGE')
                      and case when x.kind = 'f' then has_function_privilege(%(r)s, x.what, x.priv)
                               else has_table_privilege(%(r)s, x.what, x.priv) end as can
  from (values ('f', 'net.http_post(text,jsonb,jsonb,jsonb,integer)', 'EXECUTE'),
               ('f', 'net.http_get(text,jsonb,jsonb,integer)', 'EXECUTE'),
               ('t', 'net.http_request_queue', 'SELECT'), ('t', 'net._http_response', 'SELECT'),
               ('f', 'cron.schedule(text,text,text)', 'EXECUTE'), ('t', 'cron.job', 'SELECT'),
               ('f', 'realtime.send(jsonb,text,text,boolean)', 'EXECUTE'), ('t', 'realtime.messages', 'INSERT')) x(kind, what, priv)
 where to_regnamespace(split_part(x.what, '.', 1)) is not null
   and (case when x.kind = 'f' then to_regprocedure(x.what) is not null else to_regclass(x.what) is not null end)"""


def _rows(t, q, r):
    return [dict(x) for x in t.sql(q, {"r": r, "exposed": list(EXPOSED)})]


def census(t, roles=ROLES):
    roles = [r for r in roles if t.sql("select 1 from pg_roles where rolname = %s", (r,))]
    out = {"roles": roles, "definer_functions": {}, "owner_rights_views": {}, "triggers_reached": {}, "extension_reach": {}}
    for r in roles:
        out["definer_functions"][r] = _rows(t, DEFINER, r)
        out["owner_rights_views"][r] = _rows(t, VIEWS, r)
        out["triggers_reached"][r] = _rows(t, TRIGGERS, r)
        out["extension_reach"][r] = _rows(t, EXTENSION_REACH, r)
    out["server_triggers"] = [dict(x) for x in t.sql(SERVER_TRIGGERS)]
    out["defaults"] = defaults(t)
    from .realtime import private_join
    from .splinter import candidates
    out["splinter"] = candidates(t)  # Supabase's own lints, each with the probe that proves it live
    out["realtime_private_join"] = private_join(t, "ga-cc-room")  # no policy on this topic: the narrow key must be refused
    return out


def defaults(t):
    """What a new table and function in public, and a freshly enabled pg_net and pg_cron, give anon and
    authenticated by default. Measured in a transaction that is always rolled back."""
    res = {}
    with t.admin.transaction(force_rollback=True):
        t.admin.execute("create table public.ga_cc_default_probe(x int)")
        t.admin.execute("create function public.ga_cc_default_probe_fn() returns int language sql as 'select 1'")
        for r in ("anon", "authenticated"):
            res[f"new table in public: {r} can insert"] = t.sql("select has_table_privilege(%s, 'public.ga_cc_default_probe', 'INSERT') as v", (r,))[0]["v"]
            res[f"new function in public: {r} can execute"] = t.sql(
                "select has_function_privilege(%s, 'public.ga_cc_default_probe_fn()', 'EXECUTE') as v", (r,))[0]["v"]
    for ext in ("pg_net", "pg_cron"):
        try:
            with t.admin.transaction(force_rollback=True):
                already = bool(t.sql("select 1 from pg_extension where extname = %s", (ext,)))
                if not already:
                    t.admin.execute(f"create extension {ext}")
                for r in ("anon", "authenticated"):
                    for x in _rows(t, EXTENSION_REACH, r):
                        if x["what"].startswith("net." if ext == "pg_net" else "cron."):
                            res[f"{ext} {'already on' if already else 'freshly enabled'}: {r} {x['priv'].lower()} {x['what']}"] = x["can"]
        except Exception as e:  # noqa: BLE001
            res[f"{ext}: could not enable"] = str(e).splitlines()[0][:120]
    return res
