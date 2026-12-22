"""Try every safe write call in the tracker's published schema with the subject credential.

Each call uses made-up ids, so most calls that are let through fail on "not found". A call that needs only a name
or text, not an id, could create something: run the sweep only with a key you expect to be refused.
Calls that act on the account, the session or the whole workspace are never tried; they are listed as skipped.
"""
import json
import re
import urllib.error
import urllib.request

from .sdl import build
from .transport import URL, auth_header
from .verdict import ALLOWED, REFUSED, classify, messages

# Never tried: sessions, people, the workspace itself, outside connections, anything that sends mail.
UNSAFE = re.compile(r"^(logout|user|organization|workspace|email|saml|google|passkey|integration|integrations|webhook|push|contact|"
                    r"resend|import|airbyte|jira|refresh|track|create[A-Z]|oauth|team|notification|git|inbox|apiKey)")


def plan(schema: dict):
    names = sorted(schema["mutations"])
    safe = [n for n in names if not UNSAFE.match(n)]
    return safe, [n for n in names if UNSAFE.match(n)]


def raw_call(key: str, query: str, variables: dict):
    req = urllib.request.Request(URL, data=json.dumps({"query": query, "variables": variables}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": auth_header(key)})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"errors": [{"message": raw[:300]}]}


def sweep(schema: dict, subject: str, call=raw_call, pause=lambda: None):
    safe, skipped = plan(schema)
    rows = []
    for n in safe:
        q, v = build(schema, n)
        http, body = call(subject, q, v)
        verdict = classify(http, body)
        rows.append({"call": n, "verdict": "REFUSED" if verdict == REFUSED else ("WENT THROUGH" if verdict == ALLOWED else "NOT REFUSED ON PERMISSION"),
                     "tracker_said": messages(body)[:2], "data": (body or {}).get("data") if verdict == ALLOWED else None})
        pause()
    count = lambda v: sum(r["verdict"] == v for r in rows)
    return {"total_write_calls": len(schema["mutations"]), "tried": len(rows), "skipped_unsafe": skipped,
            "refused": count("REFUSED"), "went_through": [r["call"] for r in rows if r["verdict"] == "WENT THROUGH"],
            "not_refused_on_permission": [r["call"] for r in rows if r["verdict"] == "NOT REFUSED ON PERMISSION"], "rows": rows}
