"""The splinter bridge: Supabase's own Security Advisor lints (splinter.sql, vendored unchanged) say which objects
MIGHT let a narrow caller act with more rights; each hit becomes a candidate for the probe that proves it live.
splinter says "might"; the probes say "did, and recorded as whom".

splinter.sql runs as written, in a transaction that is always rolled back (it sets transaction-local settings).
"""
import pathlib

SQL = pathlib.Path(__file__).parent / "sql" / "splinter" / "splinter.sql"
PROBE_FOR = {  # lint -> the probe that proves a hit live
    "security_definer_view": "owner-rights view",
    "anon_security_definer_function_executable": "definer function over RPC",
    "authenticated_security_definer_function_executable": "definer function over RPC",
    "anon_dynamic_sql_function_executable": "definer function over RPC",
    "authenticated_dynamic_sql_function_executable": "definer function over RPC",
    "function_search_path_mutable": "definer function over RPC",
    "rls_references_user_metadata": "sign-up copies caller metadata",
    "auth_users_exposed": "",
    "rls_disabled_in_public": "",
    "policy_exists_rls_disabled": "",
    "rls_policy_always_true": "",
    "sensitive_columns_exposed": "",
}


def lints(t):
    """Every splinter lint row, as dicts."""
    text = SQL.read_text()
    with t.admin.transaction(force_rollback=True):
        cur = t.admin.execute(text)
        rows = []
        while True:
            if cur.description and any(d.name == "cache_key" for d in cur.description):
                rows += [dict(r) for r in cur.fetchall()]
            if not cur.nextset():
                break
    return rows


def candidates(t):
    """The security lints that name an object, each with the probe that would prove it (empty: no live probe yet)."""
    out = []
    for r in lints(t):
        if r["name"] not in PROBE_FOR:
            continue
        m = r.get("metadata") or {}
        obj = ".".join(x for x in (m.get("schema"), m.get("name")) if x)
        out.append({"lint": r["name"], "level": r["level"], "object": obj, "probe": PROBE_FOR[r["name"]], "detail": r["detail"]})
    return out
