"""From a checked draft to one comment on the tracker, with a person in between.

  save      a draft that passed every check waits as a row, under the name of a registered agent
  approve   a named approver approves the exact text they were shown, or their own edit, for one named issue
  post      plain code (never the agent) carries the approved text to that issue as one comment

Posting is safe to repeat. The credential used here can create a comment and cannot edit or delete one, so a
second copy could never be taken back. The comment's id is chosen at approval and sent with the create call:
before posting we ask the tracker whether that id exists, and the tracker refuses a second comment with the same
id. A crash at any point is repaired by running post again.

The text may not contain "@". On a tracker a mention is contact, and a mention of the tracker's own built-in
agent is an instruction that agent may carry out with the commenter's rights (see the key proof, module 1).

What this does not do: it does not prove who is typing. The approver's name is checked against the names in the
agent's registry row, and anyone who can run the command can type one of them.
"""
import hashlib
import json
import time
import unicodedata
import uuid


class Refused(Exception):
    pass


def connect(dsn):
    from agent_gate.db import connect as c
    return c(dsn)


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def seal(text, by, issue, comment_id):
    """What an approval covers: the text, who approved it, where it goes, and the comment it will become."""
    return sha(json.dumps([text, by, issue, comment_id]))


def row(db, uid):
    r = db.one("select * from updates where id=?", (uid,))
    if r is None:
        raise Refused(f"no update {uid}")
    return r


def carryable(text):
    if not text.strip():
        raise Refused("empty text")
    if "@" in text:
        raise Refused('the text contains "@": a mention is contact, and may be read as an instruction by the tracker\'s own agent')
    if any(c not in "\n\t" and unicodedata.category(c) in ("Cc", "Cf") for c in text):
        raise Refused("the text contains a control or format character: what a person is shown must be what is posted")


def save(db, week_key, text, agent, team, run_id=None, items=0):
    """Every draft belongs to a registered agent, so every draft has registered approvers."""
    if not approvers(db, agent):
        raise Refused(f"no registered agent {agent!r} with an approver: nothing saved")
    if not (team or "").strip() or not (week_key or "").strip():
        raise Refused("a draft names its team and its week")
    carryable(text)
    uid = str(uuid.uuid4())
    db.execute("insert into updates(id, week, text, draft_sha, state, agent, team, run_id, items) values(?,?,?,?, 'drafted', ?,?,?,?)",
               (uid, week_key.strip(), text, sha(text), agent, team.strip(), run_id, items))
    return uid


def flags_for(db, uid):
    """What the agent flagged in the run that made this draft, in the safe form the run logged (see draft.flag_lines).
    Read from the log at approval time, to warn the approver; never part of the update."""
    r = row(db, uid)
    if not r["run_id"]:
        return []
    d = db.one("select payload from log where run_id=? and kind='decision' order by seq desc limit 1", (r["run_id"],))
    return list(json.loads(d["payload"]).get("flags", [])) if d else []


def warnings_for(db, uid):
    """Everything the approver is warned of for the run that made this draft (see status_agent.decide): the flags, the
    count of malformed flags dropped and the text the agent wrote around its answer, in the safe form the run logged.
    A run logged before these warnings existed shows its flags only. Never part of the update."""
    r = row(db, uid)
    if not r["run_id"]:
        return []
    d = db.one("select payload from log where run_id=? and kind='decision' order by seq desc limit 1", (r["run_id"],))
    if not d:
        return []
    p = json.loads(d["payload"])
    return list(p.get("warnings", p.get("flags", [])))


def approvers(db, agent):
    r = db.one("select human_gate from agents where name=?", (agent,))
    return json.loads(r["human_gate"]) if r else []


def approve(db, uid, by, seen_sha, issue, edited_text=None, now=time.time):
    """by: the approver. seen_sha: the hash of the text they were shown; if the row has changed since, nothing is
    approved. issue: where it will be posted, fixed now. edited_text: their own words, if they replace the draft."""
    by = (by or "").strip()
    if not by:
        raise Refused("approval needs a person's name")
    if not (issue or "").strip():
        raise Refused("approval names the issue the update will be posted on")
    r = row(db, uid)
    if r["state"] != "drafted":
        raise Refused(f"update is already {r['state']}")
    names = approvers(db, r["agent"])
    if by not in names:
        raise Refused(f"{by!r} is not an approver for {r['agent']} (registered: {names})")
    if r["run_id"]:  # a draft made under a gate pass that has since been withdrawn is not approved
        run = db.one("select fingerprint from runs where id=?", (r["run_id"],))
        if run is None or db.one("select 1 as x from gate_passes where fingerprint=?", (run["fingerprint"],)) is None:
            raise Refused("the run that made this draft no longer has a gate pass; run the agent again")
    other = db.one("select id from updates where agent=? and team=? and week=? and state in ('approved','posting','posted') and id<>?",
                   (r["agent"], r["team"], r["week"], uid))
    if other:
        raise Refused(f"this team and week already has an approved update ({other['id']})")
    if sha(r["text"]) != seen_sha:
        raise Refused("the text changed after it was shown; nothing approved")
    text = r["text"] if edited_text is None else edited_text
    carryable(text)
    cid, issue = str(uuid.uuid4()), issue.strip()
    try:
        cur = db.execute("update updates set text=?, edited=?, state='approved', approved_by=?, approved_at=?, approved_sha=?, comment_id=?, issue=? "
                         "where id=? and state='drafted' and text=?",
                         (text, int(sha(text) != r["draft_sha"] if r["draft_sha"] else text != r["text"]), by, now(), seal(text, by, issue, cid), cid, issue, uid, r["text"]))
    except Exception as e:
        if _is_week_rule(e):  # the database's own rule: one approved update per agent, team and week
            raise Refused("this team and week already has an approved update") from e
        raise
    if cur.rowcount != 1:
        raise Refused("the update changed while it was being approved; nothing approved")
    return row(db, uid)


def _is_week_rule(e):
    """True only for a violation of the one-update-per-week index, on either database."""
    import sqlite3
    if isinstance(e, sqlite3.IntegrityError):
        return "updates.agent, updates.team, updates.week" in str(e)
    return getattr(e, "sqlstate", None) == "23505" and "one_update_per_week" in str(e)


def _exists(t, key, cid):
    """True if the tracker has a comment with this id, False if it says there is none. Anything else stops us."""
    http, body = t.call(key, "comment", {"id": cid})
    if body.get("data") and body["data"].get("comment"):
        return True
    msg = " ".join(e.get("message", "") for e in body.get("errors", []))
    if "not found" in msg.lower():
        return False
    raise Refused(f"could not tell whether the comment exists (http {http}: {msg[:120]}); nothing posted")


def withdraw(db, t, key, uid):
    """Turns an approved update that is not on the tracker back into a draft, so it can be approved again (for
    example on the right issue). Refused once the comment exists: then it is posted, and `post` finishes counting it."""
    r = row(db, uid)
    if r["state"] not in ("approved", "posting"):
        raise Refused(f"update is {r['state']}; only an approved update that is not on the tracker can be withdrawn")
    if _exists(t, key, r["comment_id"]):
        raise Refused("the comment is already on the tracker; run post to finish")
    cur = db.execute("update updates set state='drafted', approved_by=null, approved_at=null, approved_sha=null, comment_id=null, issue=null "
                     "where id=? and state in ('approved','posting') and comment_id=?", (uid, r["comment_id"]))
    if cur.rowcount != 1:
        raise Refused("the update changed while it was being withdrawn; nothing withdrawn")
    return "withdrawn: the update is a draft again" + (" (it still holds a person's text, not the agent's)" if r["edited"] else "")


def post(db, t, key, uid, now=time.time):
    """Returns 'posted' or 'already posted'. Raises Refused if the update may not go."""
    r = row(db, uid)
    if r["state"] == "posted":
        return "already posted"
    if r["state"] not in ("approved", "posting"):
        raise Refused(f"update is {r['state']}; only an approved update is posted")
    if not r["approved_by"] or seal(r["text"], r["approved_by"], r["issue"], r["comment_id"]) != r["approved_sha"]:
        raise Refused("this is not what was approved (the text, the approver, the issue or the comment id has changed)")
    carryable(r["text"])
    counted = db.one("select update_id from tally where agent=? and team=? and week=?", (r["agent"], r["team"], r["week"]))
    if counted and counted["update_id"] != uid:  # checked before anything reaches the tracker
        raise Refused(f"this team and week is already counted for another update ({counted['update_id']})")
    cur = db.execute("update updates set state='posting' where id=? and state in ('approved','posting') and comment_id=?", (uid, r["comment_id"]))
    if cur.rowcount != 1:  # withdrawn, or approved again, since it was read: nothing reaches the tracker
        raise Refused("the update changed while it was being posted; nothing posted")
    if not _exists(t, key, r["comment_id"]):
        http, body = t.call(key, "commentCreate", {"in": {"id": r["comment_id"], "issueId": r["issue"], "body": r["text"]}})
        ok = bool(body.get("data") and (body["data"].get("commentCreate") or {}).get("success"))
        if not ok and not _exists(t, key, r["comment_id"]):
            msg = " ".join(e.get("message", "") for e in body.get("errors", []))
            raise Refused(f"the tracker did not take the comment (http {http}: {msg[:160]}); run post again")
    with db.tx():  # the update is marked posted and counted in the tally together, or neither happens
        cur = db.execute("update updates set state='posted', posted_at=? where id=? and state='posting' and comment_id=?", (now(), uid, r["comment_id"]))
        if cur.rowcount != 1:
            raise Refused(f"the update was withdrawn while it was being posted; comment {r['comment_id']} may be on the tracker, check it")
        db.execute("insert into tally(agent, team, week, update_id, items, posted_at) values(?,?,?,?,?,?) on conflict do nothing",
                   (r["agent"], r["team"], r["week"], uid, r["items"], now()))
        counted = db.one("select update_id from tally where agent=? and team=? and week=?", (r["agent"], r["team"], r["week"]))
        if counted["update_id"] != uid:  # cannot happen while the index above holds; if it does, say so loudly
            raise Refused(f"this team and week is already counted for another update ({counted['update_id']})")
    return "posted"
