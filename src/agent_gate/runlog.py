"""Every prompt, tool call and decision of a run, in order. Tool calls are written as they happen.

rebuild() recomputes the outcome from the log's own record of the week and the agent's answer, and compares it
with the decision in the log and with the draft row. It catches a changed answer, a changed decision
or a changed draft. It does not catch someone who rewrites the answer, the decision and the draft to agree: the
log is an ordinary table, not a signed one.
"""
import json
import time
import uuid

from status_agent.decide import decide
from status_agent.post import seal, sha
from status_agent.week import from_dict


RULES = 3  # 2: flags beside the claims, and coverage lines written by code. 3: a valid answer is kept (text around it
# and malformed flags become warnings; left-out completed or blocked items are written by code). Decisions written
# before 2 carry no "rules"; anything not made under these rules is rebuilt as "earlier".


def start(db, agent, week_key, fingerprint, now=time.time):
    rid = str(uuid.uuid4())
    db.execute("insert into runs(id, agent, week, fingerprint, started_at) values(?,?,?,?,?)", (rid, agent, week_key, fingerprint, now()))
    return rid


def write(db, run_id, kind, payload):
    n = db.one("select coalesce(max(seq), 0) as n from log where run_id=?", (run_id,))["n"]
    db.execute("insert into log(run_id, seq, kind, payload) values(?,?,?,?)", (run_id, n + 1, kind, json.dumps(payload, sort_keys=True)))


def finish(db, run_id, outcome):
    db.execute("update runs set outcome=? where id=?", (outcome, run_id))


def read(db, run_id):
    return [(r["kind"], json.loads(r["payload"])) for r in db.all("select kind, payload from log where run_id=? order by seq", (run_id,))]


def content_problems(week, answer):
    """(problems, decision) from the agent's answer alone (see status_agent.decide)."""
    dec = decide(week, answer)
    return dec.problems, dec


def rebuild(db, run_id) -> dict:
    """Returns {"complete", "problems", "text", "tool_calls", "matches_log", "matches_draft"}."""
    by = {}
    for kind, p in read(db, run_id):
        by.setdefault(kind, []).append(p)
    out = {"complete": all(k in by for k in ("input", "answer", "session", "decision")), "problems": None, "text": None,
           "tool_calls": by.get("tool_call", []), "matches_log": False, "matches_draft": False, "rules": None}
    if not out["complete"]:
        return out  # a run that stopped early: the log says how far it got, and there is nothing to rebuild
    rules = by["input"][0].get("rules")  # written before the agent ran, so the decision row cannot vouch for itself
    if rules != RULES:
        # made under earlier rules (none recorded: before flags and coverage; 2: before keep-valid): this code would
        # rebuild it differently, so it says so instead of reporting a change. Nothing is compared.
        logged = by["decision"][-1]
        out.update(rules="earlier", problems=logged.get("problems"), text=logged.get("text"), matches_log=None, matches_draft=None)
        return out
    out["rules"] = rules
    week = from_dict(by["input"][0]["week"])
    problems, dec = content_problems(week, by["answer"][0]["text"])
    problems = by["session"][0]["problems"] + problems
    text = dec.text if not problems else None
    logged = by["decision"][-1]
    saved = db.one("select text, draft_sha, edited, state, approved_by, issue, comment_id, approved_sha from updates where run_id=?", (run_id,))
    if saved is None or text is None:
        same = saved is None and text is None
    else:  # the draft as saved, and the text now in the row unless a person replaced it at approval
        approved_edit = (bool(saved["edited"]) and saved["state"] != "drafted"
                         and seal(saved["text"], saved["approved_by"], saved["issue"], saved["comment_id"]) == saved["approved_sha"])
        same = saved["draft_sha"] == sha(text) and (approved_edit or saved["text"] == text)
    out.update(problems=problems, text=text, flags=dec.flags, matches_draft=same,
               matches_log=(logged.get("rules") == RULES and logged.get("problems") == problems and logged.get("text") == text
                            and logged.get("flags") == dec.flags and logged.get("dropped") == dec.dropped
                            and logged.get("around") == dec.around and logged.get("warnings") == dec.warnings))
    return out
