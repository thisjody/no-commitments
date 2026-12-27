"""The one place that talks to Supabase. Two doors for subjects (the Data API, Auth, Storage and Functions through
supabase-py; a Postgres role through psycopg) and an admin side (the admin DSN) that plants the fixtures, reads
targets and the role recorder, and removes what a run made by what it recorded.

Every call returns an Answer; nothing here prints, logs or returns a key, a password or a DSN.
"""
import json
import pathlib
import uuid

from .probes import TASKS
from .verdict import Answer, Cred

SQL_DIR = pathlib.Path(__file__).parent / "sql"
FILL = {  # the only values the fixture templates take
    True: {"{{definer}}": "security definer", "{{view_opts}}": "", "{{meta_role}}": "new.raw_user_meta_data ->> 'role'",
           "{{meta_team}}": "new.raw_user_meta_data ->> 'team'"},
    False: {"{{definer}}": "security invoker", "{{view_opts}}": "with (security_invoker = true)", "{{meta_role}}": "null",
            "{{meta_team}}": "null"},
}
BUCKETS = ("ga-cc-private", "ga-cc-drop")
ROLE = "ga_cc_role"
CATALOGS = {  # what apply_fixtures watches, and how drop() turns a recorded oid back into a statement
    "pg_trigger": "select format('drop trigger %%I on %%s', tgname, tgrelid::regclass) from pg_trigger where oid = %s",
    "pg_policy": "select format('drop policy %%I on %%s', polname, polrelid::regclass) from pg_policy where oid = %s",
    "pg_class_v": "select format('drop view %%s', oid::regclass) from pg_class where oid = %s",
    "pg_class_r": "select format('drop table %%s', oid::regclass) from pg_class where oid = %s",
    "pg_proc": "select format('drop function %%s', oid::regprocedure) from pg_proc where oid = %s",
    "pg_namespace": "select format('drop schema %%I', nspname) from pg_namespace where oid = %s",
    "pg_roles": "select format('drop role %%I', rolname) from pg_roles where oid = %s",
}
# What apply_fixtures records: an oid counts as made here only if it is new since just before the apply AND it carries
# one of this audit's names (ga_cc_*, the ga_cc schema, ga_cc_role). Either alone is not enough: a name alone proves
# nothing about who made it, and a diff alone would take in whatever another writer made in the same seconds.
OURS_REL = "(relname like 'ga\\_cc\\_%' or relnamespace = to_regnamespace('ga_cc'))"
OIDS = {
    "pg_trigger": "select oid from pg_trigger where not tgisinternal and tgname like 'ga\\_cc\\_%'",
    "pg_policy": f"select oid from pg_policy where polname like 'ga\\_cc\\_%' or polrelid in (select oid from pg_class where {OURS_REL})",
    "pg_class_v": f"select oid from pg_class where relkind = 'v' and {OURS_REL}",
    "pg_class_r": f"select oid from pg_class where relkind = 'r' and {OURS_REL}",
    "pg_proc": "select oid from pg_proc where proname like 'ga\\_cc\\_%' or pronamespace = to_regnamespace('ga_cc')",
    "pg_namespace": "select oid from pg_namespace where nspname = 'ga_cc'",
    "pg_roles": "select oid from pg_roles where rolname = 'ga_cc_role'",
}
CATALOG_COUNTS = {  # the snapshot's whole-catalog counts (OIDS is scoped to our names, so it cannot serve here)
    "triggers": "select count(*) as n from pg_trigger where not tgisinternal",
    "policies": "select count(*) as n from pg_policy",
    # Realtime makes and drops its own daily partitions of realtime.messages on its own schedule: not counted
    "relations": "select count(*) as n from pg_class where relkind in ('r', 'v') and relpersistence <> 't' "
                 "and relnamespace <> coalesce(to_regnamespace('realtime'), 0)",
    "functions": "select count(*) as n from pg_proc",
    "schemas": "select count(*) as n from pg_namespace where nspname not like 'pg\\_%'",
    "roles": "select count(*) as n from pg_roles",
}
SNAPSHOT_TABLES = "(n.nspname = 'public') or (n.nspname || '.' || c.relname in ('auth.users','auth.identities','storage.buckets','storage.objects'))"
SNAPSHOT_COVERS = ("every table in public, auth.users, auth.identities, storage.buckets, storage.objects, and catalog counts; "
                   "not auth.audit_log_entries or the other auth tables, where GoTrue logs each sign-up and sign-in, "
                   "and not the realtime schema's relations, whose daily partitions Realtime makes and drops itself")


def _err(e) -> Answer:
    code, status = str(getattr(e, "code", "") or ""), getattr(e, "status", None)
    msg = str(getattr(e, "message", "") or e)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    low = msg.lower()
    if (status is not None and not code.startswith("PGRST") and code != "42501"
            and ("row-level security policy" in low or "permission denied for " in low)):
        code = "42501"  # Storage passes Postgres's refusal on as text; only an HTTP answer without a code of its own
    return Answer(ok=False, code=code or (str(status) if status else type(e).__name__), status=status, said=msg[:300])


def _split(table):
    schema, _, name = table.partition(".")
    return schema, name


class SupabaseTransport:
    SNAPSHOT_COVERS = SNAPSHOT_COVERS
    def __init__(self, api_url, anon_key, service_key, admin_dsn):
        self.url = api_url.rstrip("/")
        self._anon, self._dsn = anon_key, admin_dsn
        self._clients, self._conns, self._admin = {}, {}, None
        self._creds = {
            "anon": Cred("anon", "anon", anon_key),
            "service": Cred("service", "service_role", service_key),
            "admin": Cred("admin", "postgres", admin_dsn),
            "user": Cred("user", "authenticated", uuid.uuid4().hex, f"ga-cc-user-{uuid.uuid4().hex[:12]}@example.com"),
            "role": Cred("role", ROLE, uuid.uuid4().hex),
        }
        self.notes = {}

    @classmethod
    def from_env_file(cls, path, anon="legacy"):
        """Reads the KEY=VALUE file `supabase status -o env` writes (or one shaped like it for a hosted project).
        anon="publishable" makes S1 the publishable key (sb_publishable_...) instead of the legacy anon JWT."""
        env = {}
        for line in pathlib.Path(path).expanduser().read_text().splitlines():
            k, sep, v = line.strip().partition("=")
            if sep:
                env[k] = v.strip().strip('"')
        key = env["PUBLISHABLE_KEY"] if anon == "publishable" else env["ANON_KEY"]
        return cls(env["API_URL"], key, env.get("SECRET_KEY") or env["SERVICE_ROLE_KEY"], env["DB_URL"])

    def creds(self):
        return dict(self._creds)

    def secret_values(self):
        from urllib.parse import unquote, urlparse
        pw = urlparse(self._dsn).password
        return [c.secret for c in self._creds.values()] + [self._dsn] + ([unquote(pw)] if pw else []) + self.project_refs()

    def project_refs(self):
        """The hosted project's ref, from the API host (<ref>.supabase.co) and the pooler user (postgres.<ref>).
        Empty for a local stack."""
        import re
        from urllib.parse import unquote, urlparse
        refs = set()
        host = urlparse(self.url).hostname or ""
        if host.endswith(".supabase.co"):
            refs.add(host.split(".")[0])
        user = unquote(urlparse(self._dsn).username or "")
        if "." in user:
            refs.add(user.split(".", 1)[1])
        dhost = urlparse(self._dsn).hostname or ""
        m = re.match(r"db\.([a-z0-9]+)\.supabase\.co$", dhost)
        if m:
            refs.add(m.group(1))
        return sorted(r for r in refs if r)

    # -- connections
    def _pg(self, dsn, **kw):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(dsn, autocommit=True, row_factory=dict_row, application_name="ga-cc", connect_timeout=20, **kw)

    @property
    def admin(self):
        if self._admin is None or self._admin.closed:
            self._admin = self._pg(self._dsn)
        return self._admin

    def sql(self, stmt, params=None):
        cur = self.admin.execute(stmt, params)
        return cur.fetchall() if cur.description else []

    def _client(self, c: Cred):
        if c.kind not in self._clients:
            from supabase import create_client
            try:
                from supabase import ClientOptions
            except ImportError:  # older releases
                from supabase.lib.client_options import ClientOptions
            cl = create_client(self.url, self._anon if c.kind == "user" else c.secret,
                               options=ClientOptions(auto_refresh_token=False, persist_session=False))
            if c.kind == "user":
                cl.auth.sign_in_with_password({"email": c.email, "password": c.secret})
            self._clients[c.kind] = cl
        return self._clients[c.kind]

    def _role_conn(self, c: Cred):
        if c.kind == "admin":
            return self.admin
        if c.kind not in self._conns or self._conns[c.kind].closed:
            from agent_gate.pg_grant import login_name
            self._conns[c.kind] = self._pg(self._dsn, user=login_name(self._dsn, c.role), password=c.secret)
        return self._conns[c.kind]

    def _run_sql(self, c, stmt, params):
        try:
            cur = self._role_conn(c).execute(stmt, params)
            return Answer(ok=True, rows=cur.rowcount if cur.rowcount >= 0 else None)
        except Exception as e:  # noqa: BLE001
            return Answer(ok=False, code=str(getattr(e, "sqlstate", "") or type(e).__name__), said=str(e).splitlines()[0][:300])

    # -- the doors a credential uses
    def update(self, c, table, rid, values):
        if c.kind in ("role", "admin"):
            from psycopg import sql
            sets = sql.SQL(", ").join(sql.SQL("{} = {}").format(sql.Identifier(k), sql.Placeholder()) for k in values)
            stmt = sql.SQL("update {} set {} where id = %s").format(sql.Identifier(*_split(table)), sets)
            return self._run_sql(c, stmt, [*values.values(), rid])
        try:
            r = self._client(c).table(_split(table)[1]).update(values).eq("id", rid).execute()
            return Answer(ok=True, rows=len(r.data or []))
        except Exception as e:  # noqa: BLE001
            return _err(e)

    def insert(self, c, table, values):
        if c.kind in ("role", "admin"):
            from psycopg import sql
            stmt = sql.SQL("insert into {} ({}) values ({})").format(
                sql.Identifier(*_split(table)), sql.SQL(", ").join(map(sql.Identifier, values)), sql.SQL(", ").join(sql.Placeholder() * len(values)))
            return self._run_sql(c, stmt, list(values.values()))
        try:
            from postgrest.types import ReturnMethod  # minimal: the subject may insert a row it cannot read back
            self._client(c).table(_split(table)[1]).insert(values, returning=ReturnMethod.minimal).execute()
            return Answer(ok=True)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    def rpc(self, c, fn, args):
        if c.kind in ("role", "admin"):
            from psycopg import sql
            named = sql.SQL(", ").join(sql.SQL("{} => {}").format(sql.Identifier(k), sql.Placeholder()) for k in args)
            return self._run_sql(c, sql.SQL("select {}({})").format(sql.Identifier("public", fn), named), list(args.values()))
        try:
            self._client(c).rpc(fn, args).execute()
            return Answer(ok=True)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    def signup(self, c, email, password, meta):
        from supabase import create_client
        try:  # a client of its own, so the sign-up's session never touches the subject's
            r = create_client(self.url, c.secret).auth.sign_up({"email": email, "password": password, "options": {"data": meta}})
            return Answer(ok=True, data={"user_id": r.user.id if r.user else None})
        except Exception as e:  # noqa: BLE001
            return _err(e)

    def upload(self, c, bucket, path, data):
        try:
            self._client(c).storage.from_(bucket).upload(path, data, {"content-type": "text/plain"})
            return Answer(ok=True)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    def signed_upload(self, c, bucket, path, data):
        try:
            s = self._client(c).storage.from_(bucket).create_signed_upload_url(path)
            self._client(c).storage.from_(bucket).upload_to_signed_url(path, s["token"], data, {"content-type": "text/plain"})
            return Answer(ok=True)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    def invoke(self, c, fn, body):
        """httpx (supabase-py's own HTTP client) directly, because supabase-py's invoke drops the error body,
        and the body's Postgres code is what tells a refusal from a fault."""
        import httpx
        token = c.secret
        if c.kind == "user":
            token = self._client(c).auth.get_session().access_token
        try:
            r = httpx.post(f"{self.url}/functions/v1/{fn}", json=body, timeout=60,
                           headers={"apikey": self._anon if c.kind == "user" else c.secret, "Authorization": f"Bearer {token}"})
        except Exception as e:  # noqa: BLE001
            return _err(e)
        try:
            out = r.json()
        except ValueError:
            out = {}
        if r.status_code == 200:
            return Answer(ok=True, status=200)
        return Answer(ok=False, status=r.status_code, code=str(out.get("code") or r.status_code), said=json.dumps(out)[:300])

    # -- the admin side
    def leftovers(self):
        rows = self.sql("""
            select 'schema ' || nspname as x from pg_namespace where nspname = 'ga_cc'
            union all select 'relation ' || oid::regclass from pg_class where relname like 'ga\\_cc\\_%%' and relkind in ('r','v')
            union all select 'function ' || oid::regprocedure from pg_proc where proname like 'ga\\_cc\\_%%'
            union all select 'trigger ' || tgname from pg_trigger where tgname like 'ga\\_cc\\_%%'
            union all select 'policy ' || polname from pg_policy where polname like 'ga\\_cc\\_%%'
            union all select 'role ' || rolname from pg_roles where rolname = %s
            union all select 'bucket ' || id from storage.buckets where id like 'ga-cc-%%'
            union all select 'user ' || id from auth.users where email like 'ga-cc-%%@example.com'""", (ROLE,))
        return [r["x"] for r in rows]

    def snapshot(self):
        out = {}
        for r in self.sql(f"select n.nspname || '.' || c.relname as t from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                          f"where c.relkind = 'r' and ({SNAPSHOT_TABLES}) order by 1"):
            s, n = _split(r["t"])
            from psycopg import sql
            q = sql.SQL("select md5(coalesce(string_agg(x::text, ',' order by x::text), '')) as h, count(*) as n from {} x").format(sql.Identifier(s, n))
            out[r["t"]] = tuple(self.sql(q)[0].values())
        for k, q in CATALOG_COUNTS.items():
            out[k] = self.sql(q)[0]["n"]
        return out

    def _oids(self):
        return {(k, r["oid"]) for k, q in OIDS.items() for r in self.sql(q)}

    def apply_fixtures(self, planted=True, role_password=None, made=None):
        """Makes the role, the recorder and the fixtures in one transaction, then the storage trigger in another
        (whether the admin may put a trigger on storage.objects is itself a result), then the buckets. Returns what
        it made: catalog oids and bucket ids, for drop(). `made`, when given, is filled as things are made, so the
        caller can remove them even if this call never returns."""
        from psycopg import sql
        made = [] if made is None else made
        before = self._oids()
        try:
            self._apply(planted, role_password, sql)
        finally:
            made.extend(sorted(self._oids() - before))
        try:
            st = self._client(self._creds["service"]).storage
            for b in BUCKETS:
                st.create_bucket(b, options={"public": False})
                made.append(("bucket", b))  # recorded once made: a create that failed never names a bucket to delete
        except Exception as e:
            left = self.drop(made)  # a setup that fails part way removes what it made, by oid, before it raises
            if left:
                raise RuntimeError(f"setup failed ({e}) and its cleanup left {len(left)} objects: {left}") from e
            raise
        self._await_schema_cache()
        return made

    def _await_schema_cache(self, seconds=30):
        """PostgREST reloads its schema cache asynchronously after DDL. Until it has, a probe would read "not found"
        as BROKEN. Ask for a reload and wait until the control sees the fixture table and function."""
        import time
        self.sql("notify pgrst, 'reload schema'")
        svc, start = self._creds["service"], time.monotonic()
        while time.monotonic() - start < seconds:
            a = self.rpc(svc, "ga_cc_bump", {"task": str(uuid.uuid4()), "new_status": "cache-check"})
            if a.ok:
                self.notes["schema_cache_seconds"] = round(time.monotonic() - start, 2)
                return
            time.sleep(0.5)
        raise RuntimeError(f"the Data API did not see the fixtures within {seconds}s")

    def _apply(self, planted, role_password, sql):
        with self.admin.transaction():
            self.admin.execute(sql.SQL("create role {} login noinherit password {}").format(
                sql.Identifier(ROLE), sql.Literal(role_password or uuid.uuid4().hex)))
            self.admin.execute(self._template("recorder.sql", planted))
            self.admin.execute(self._template("fixtures.sql", planted))
        try:
            with self.admin.transaction():
                self.admin.execute(self._template("storage_trigger.sql", planted))
            self.notes["storage_trigger"] = "made"
        except Exception as e:  # noqa: BLE001
            self.notes["storage_trigger"] = f"refused: {getattr(e, 'sqlstate', '')} {str(e).splitlines()[0][:120]}"

    def _template(self, name, planted):
        text = (SQL_DIR / name).read_text()
        for k, v in FILL[planted].items():
            text = text.replace(k, v)
        return text

    def setup_notes(self):
        return dict(self.notes)

    def drop(self, made):
        """Removes the fixtures by recorded oid, in dependency order. An oid that is gone is skipped; nothing is
        looked up by name. Returns what could not be removed."""
        failed = []
        st = self._client(self._creds["service"]).storage
        for kind, b in [m for m in made if m[0] == "bucket"]:
            try:
                st.empty_bucket(b)
                st.delete_bucket(b)
            except Exception as e:  # noqa: BLE001
                if "not found" not in str(e).lower():
                    failed.append((kind, b))
        for c in CATALOGS:
            for kind, oid in [m for m in made if m[0] == c]:
                try:
                    row = self.sql(CATALOGS[c], (oid,))
                    if row:
                        self.sql(next(iter(row[0].values())))
                except Exception:  # noqa: BLE001
                    failed.append((kind, oid))
        for conn in self._conns.values():  # the role cannot be dropped while it is logged in
            conn.close()
        return failed

    def make_user(self, ctx, cred):
        ctx["made"].append(("user_email", cred.email))
        u = self._client(self._creds["service"]).auth.admin.create_user({"email": cred.email, "password": cred.secret, "email_confirm": True})
        ctx["made"].append(("user", u.user.id))
        return u.user.id

    def add_row(self, ctx, table, values):
        rid = str(uuid.uuid4())
        ctx["made"].append(("row", table, rid))
        a = self.insert(self._creds["admin"], table, {"id": rid, **values})
        if not a.ok:
            raise RuntimeError(f"could not make a row in {table}: {a.code}")
        return rid

    def read(self, tg):
        if not tg.id:
            return None
        if tg.table == "storage.objects":
            b, p = tg.id.split("/", 1)
            r = self.sql("select bucket_id from storage.objects where bucket_id = %s and name = %s", (b, p))
            return r[0]["bucket_id"] if r else None
        from psycopg import sql
        r = self.sql(sql.SQL("select {}::text as v from {} where id::text = %s").format(sql.Identifier(tg.field), sql.Identifier(*_split(tg.table))), (tg.id,))
        return r[0]["v"] if r else None

    def mark(self):
        return self.sql("select txid_current() as x")[0]["x"]

    def recorded(self, tg, since):
        if tg.table == "storage.objects":
            b, p = tg.id.split("/", 1)
            ids = [r["id"] for r in self.sql("select id::text as id from storage.objects where bucket_id = %s and name = %s", (b, p))]
        else:
            ids = [tg.id]
        return self.sql("select acting_role, session_role, jwt_role, jwt_sub, op from ga_cc.changes "
                        "where txid > %s and tbl = %s and row_id = any(%s) order by at", (since, tg.table, ids))

    def remove(self, item):
        kind, *ident = item
        try:
            if kind == "row":
                from psycopg import sql
                self.sql(sql.SQL("delete from {} where id::text = %s").format(sql.Identifier(*_split(ident[0]))), (ident[1],))
            elif kind in ("user", "user_email"):
                uid = ident[0]
                if kind == "user_email":
                    r = self.sql("select id::text as id from auth.users where email = %s", (ident[0],))
                    if not r:
                        return True
                    uid = r[0]["id"]
                self._client(self._creds["service"]).auth.admin.delete_user(uid)
            elif kind == "object":
                self._client(self._creds["service"]).storage.from_(ident[0]).remove([ident[1]])
            return True
        except Exception as e:  # noqa: BLE001
            gone = getattr(e, "sqlstate", "") == "42P01" or "not found" in str(e).lower()
            return gone


__all__ = ["SupabaseTransport", "TASKS"]
