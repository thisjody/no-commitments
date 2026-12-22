"""Nothing is started by the governed runner without a row: an owner, a tier, the tools granted, the test suite
(which week files, by content hash, and how many repeats), and the people who may approve its updates."""
import hashlib
import json
import pathlib

from status_agent.post import Refused  # one refusal type for the whole path

__all__ = ["Refused", "register", "get", "file_sha"]


def file_sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def register(db, name, owner, tier, tool_grant, weeks, repeats, approvers):
    """weeks: paths of the test weeks. Their content hashes are stored, so the suite cannot change unnoticed."""
    for k, v in (("name", name), ("owner", owner), ("tier", tier)):
        if not str(v or "").strip():
            raise Refused(f"a registry row needs {k}")
    approvers = [a.strip() for a in approvers if a and a.strip()]
    if not approvers:
        raise Refused("a registry row needs at least one approver")
    if not weeks or int(repeats) < 1:
        raise Refused("a registry row needs a test suite: at least one week, at least one repeat")
    suite = {"weeks": {str(w): file_sha(w) for w in weeks}, "repeats": int(repeats)}
    db.execute("delete from agents where name=?", (name,))
    db.execute("insert into agents(name, owner, tier, tool_grant, test_suite, human_gate) values(?,?,?,?,?,?)",
               (name, owner, tier, json.dumps(sorted(tool_grant)), json.dumps(suite, sort_keys=True), json.dumps(approvers)))


def get(db, name) -> dict:
    r = db.one("select * from agents where name=?", (name,))
    if r is None:
        raise Refused(f"no registry row for {name!r}: it may not run")
    d = {k: r[k] for k in ("name", "owner", "tier")}
    d.update(tool_grant=json.loads(r["tool_grant"]), test_suite=json.loads(r["test_suite"]), human_gate=json.loads(r["human_gate"]))
    return d
