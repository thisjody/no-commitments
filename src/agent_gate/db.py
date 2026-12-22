"""One small door to the database. The same statements run on SQLite (tests, a laptop) and on Postgres (Supabase).

Statements use "?" for values. Everything is plain SQL so that every claim about a run, an approval or the
tally can be answered by a query anyone with read access can run.
"""
import contextlib
import os
import re
import sqlite3

SCHEMA = (
    """create table if not exists agents(
 name text primary key, owner text not null, tier text not null, tool_grant text not null,
 test_suite text not null, human_gate text not null)""",
    """create table if not exists gate_passes(
 fingerprint text primary key, at double precision not null, model_reported text, detail text not null)""",
    """create table if not exists gate_blocks(
 fingerprint text not null, at double precision not null)""",
    """create table if not exists runs(
 id text primary key, agent text not null, week text not null, fingerprint text not null,
 started_at double precision not null, outcome text)""",
    """create table if not exists log(
 run_id text not null, seq integer not null, kind text not null, payload text not null, primary key(run_id, seq))""",
    """create table if not exists updates(
 id text primary key, week text not null, text text not null, draft_sha text,
 state text not null check(state in ('drafted','approved','posting','posted')),
 edited integer not null default 0, approved_by text, approved_at double precision, approved_sha text,
 comment_id text unique, issue text, posted_at double precision,
 agent text, team text, run_id text, items integer not null default 0)""",
    """create table if not exists tally(
 agent text not null, team text not null, week text not null, update_id text not null, items integer not null,
 posted_at double precision not null, primary key(agent, team, week))""",
)


class DB:
    def __init__(self, dsn: str, schema: str = None, **login):
        schema = schema or default_schema()
        self.pg = dsn.startswith(("postgres://", "postgresql://"))
        self.schema = schema
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row
            if not re.fullmatch(r"[a-z_][a-z0-9_]{0,40}", schema) or schema == "public" or schema.startswith("pg_"):
                raise ValueError("schema name: lower-case letters, digits and underscores, at most 41 characters; not public, not pg_*")
            self.c = psycopg.connect(dsn, autocommit=True, row_factory=dict_row, prepare_threshold=None, **login)
        else:
            self.c = sqlite3.connect(dsn, isolation_level=None)
            self.c.row_factory = sqlite3.Row

    def execute(self, sql, params=()):
        return self.c.execute(sql.replace("?", "%s") if self.pg else sql, tuple(params))

    def one(self, sql, params=()):
        return self.execute(sql, params).fetchone()

    def all(self, sql, params=()):
        return self.execute(sql, params).fetchall()

    @contextlib.contextmanager
    def tx(self):
        """All of it or none of it."""
        self.execute("begin")
        try:
            yield self
            self.execute("commit")
        except BaseException:
            self.c.execute("rollback")
            raise

    def lock(self, key):
        """Inside a transaction: waits for, then holds until commit, a lock on this key. On SQLite the
        transaction's write lock already puts writers in order."""
        if self.pg:
            self.execute("select pg_advisory_xact_lock(hashtext(?))", (key,))

    def use(self):
        """On Postgres everything lives in its own schema, never in "public": on Supabase the public schema is
        served by the project's web API, and these tables are not for the web. The schema is chosen per
        session, so connect directly or through a session-mode pooler, not a transaction-mode one."""
        if self.pg:
            self.c.execute(f"set search_path to {self.schema}")
        return self

    def create(self):
        if self.pg:
            self.c.execute(f"create schema if not exists {self.schema}")
        self.use()
        for s in SCHEMA:
            self.execute(s)
        # one approved update per agent, team and week, enforced by the database and not only by a lookup
        self.execute("create unique index if not exists one_update_per_week on updates(agent, team, week) "
                     "where state in ('approved','posting','posted')")
        return self


def default_schema():
    return os.environ.get("GA_SCHEMA", "agent_gate")


def connect(dsn, schema=None) -> DB:
    return DB(str(dsn), schema or default_schema()).create()
