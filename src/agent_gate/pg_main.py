"""python -m agent_gate.pg_main --db-file DSN_FILE --agent-password-file PW_FILE --out evidence/pg-grant [--keep-temp]
Creates the agent's database role and view, then shows what that role can and cannot do. Exit 0 only if it holds
select on the one view and nothing else of its own.
WARNING: unless --keep-temp is given, this takes temporary-object rights from PUBLIC on the whole database."""
import argparse
import datetime
import json
import pathlib
import sys

from . import pg_grant
from .db import DB, connect


def where(dsn):
    """Where the check ran, with no credentials or project reference: a local socket, or the host's domain."""
    from urllib.parse import urlparse
    host = urlparse(dsn).hostname
    if not host or host.startswith("/"):
        return "local socket"
    if host in ("localhost", "127.0.0.1", "::1"):
        return "localhost"
    if host.endswith(".pooler.supabase.com"):
        return "hosted Supabase, session pooler" if urlparse(dsn).port in (None, 5432) else "hosted Supabase, pooler"
    if host.endswith(".supabase.co"):
        return "hosted Supabase, direct"
    return "another host"


def main(argv=None):
    a = argparse.ArgumentParser()
    for f in ("--db-file", "--agent-password-file", "--out"):
        a.add_argument(f, required=True)
    a.add_argument("--schema", default=None, help="default: GA_SCHEMA, or agent_gate")
    a.add_argument("--keep-temp", action="store_true", help="do not take temporary-object rights from PUBLIC on this database")
    n = a.parse_args(argv)
    dsn = pathlib.Path(n.db_file).expanduser().read_text().strip()
    pw = pathlib.Path(n.agent_password_file).expanduser().read_text().strip()
    admin = connect(dsn, n.schema)
    role = pg_grant.setup(admin, pw, lock_temp=not n.keep_temp)
    agent = DB(dsn, n.schema, user=pg_grant.login_name(dsn, role), password=pw).use()
    r = pg_grant.audit(agent, admin, temp_locked=not n.keep_temp)
    r["role"] = agent.one("select current_user as u")["u"]
    r["server"] = admin.one("select version() as v")["v"][:60]
    r["at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    r["connection"] = where(dsn)
    out = pathlib.Path(n.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(r, indent=1))
    for row in r["rows"]:
        print(f"{'ok ' if row['got'] == row['expected'] else 'BAD'} {row['got']:8} {row['probe']}")
    print("holds in this schema:", r["holds_in_this_schema"])
    print("granted to every role on this server:", r["granted_to_every_role_on_this_server"])
    print("anything else:", r["other_rights_elsewhere"] or "nothing")
    print(f"role {r['role']}: " + ("reads one view and nothing else" if r["holds"] else "THE GRANT DOES NOT HOLD"))
    return 0 if r["holds"] else 1


if __name__ == "__main__":
    sys.exit(main())
