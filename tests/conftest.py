"""Tests run on SQLite. With GA_PG_DSN set the same tests run on Postgres, each in its own schema,
which is dropped afterwards together with its role."""
import os
import uuid

import pytest

from agent_gate.db import DB, connect

PG = os.environ.get("GA_PG_DSN")
_schemas, _open = [], []


def keep(db):
    """Postgres has a limited number of connections: only the most recent few stay open."""
    _open.append(db)
    while len(_open) > 8:
        try:
            _open.pop(0).c.close()
        except Exception:  # noqa: BLE001
            pass
    return db


def newdb():
    if not PG:
        return connect(":memory:")
    db = connect(PG, "t_" + uuid.uuid4().hex[:16])
    _schemas.append(db.schema)
    return keep(db)


@pytest.fixture(autouse=True, scope="session")
def _cleanup():
    yield
    if PG:
        from agent_gate import pg_grant
        while _open:
            try:
                _open.pop().c.close()
            except Exception:  # noqa: BLE001
                pass
        for s in _schemas:
            admin = DB(PG, s)
            try:
                pg_grant.drop(admin)
            finally:
                admin.c.close()
