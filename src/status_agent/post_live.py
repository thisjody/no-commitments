"""python -m status_agent.post_live --subject-key-file K --control-key-file F --team TEAM --out evidence/post-live
One live check of the posting path at the tracker: an approved update is posted once; the tracker refuses a
second comment with the same id; a lost answer is repaired without a second comment; the issue is otherwise
unchanged. The control key only makes and removes the scratch issue."""
import argparse
import json
import pathlib
import sys
import time

from grant_audit.transport import LinearTransport

from . import post as P

TEXT = ("Weekly update, Platform, week of 7 December\n\nThis week: 1 completed, 1 blocked.\n\n"
        "- Move sign-in to the new session store (T-1): completed by Ada Okafor.\n- Upgrade the queue library (T-4): marked blocked by Ben Lindqvist.")


class LoseAnswer:
    def __init__(self, inner, op):
        self.inner, self.op, self.done = inner, op, False

    def call(self, key, op, variables=None):
        out = self.inner.call(key, op, variables)
        if op == self.op and not self.done:
            self.done = True
            raise ConnectionError("answer lost after the call was made")
        return out


def main(argv=None):
    a = argparse.ArgumentParser()
    for f in ("--subject-key-file", "--control-key-file", "--team", "--out"):
        a.add_argument(f, required=True)
    n = a.parse_args(argv)
    sub = pathlib.Path(n.subject_key_file).expanduser().read_text().strip()
    ctl = pathlib.Path(n.control_key_file).expanduser().read_text().strip()
    t = LinearTransport()
    team = next(x["id"] for x in t.call(ctl, "whoami")[1]["data"]["teams"]["nodes"] if x["key"] == n.team)
    iss = t.call(ctl, "issueCreate", {"in": {"teamId": team, "title": "scratch: posting-path check (safe to delete)"}})[1]["data"]["issueCreate"]["issue"]
    rep, ok = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "steps": []}, True

    def view():
        i = t.call(ctl, "issue", {"id": iss["id"]})[1]["data"]["issue"]
        return {"state": i["state"]["name"], "assignee": i["assignee"], "dueDate": i["dueDate"], "comments": [c["body"] for c in i["comments"]["nodes"]]}

    def step(name, passed, **detail):
        nonlocal ok
        ok = ok and passed
        rep["steps"].append(dict({"step": name, "pass": passed}, **detail))
        print(("PASS " if passed else "FAIL ") + name, detail if not passed else "")

    try:
        before = view()
        db = P.connect(":memory:")
        from agent_gate import registry
        registry.register(db, "posting-check", "the owner", "test of the posting path", [], ["weeks/clean.json"], 1, ["the approver"])
        u1 = P.save(db, "week 1", TEXT, "posting-check", "Platform")
        try:
            P.post(db, t, sub, u1)
            step("an unapproved update is refused", False)
        except P.Refused as e:
            step("an unapproved update is refused", view()["comments"] == [], said=str(e))
        P.approve(db, u1, "the approver", P.sha(TEXT), iss["id"])
        step("approved update posted", P.post(db, t, sub, u1) == "posted" and view()["comments"] == [TEXT])
        step("second run posts nothing", P.post(db, t, sub, u1) == "already posted" and len(view()["comments"]) == 1)
        http, body = t.call(sub, "commentCreate", {"in": {"id": P.row(db, u1)["comment_id"], "issueId": iss["id"], "body": TEXT}})
        said = " ".join(e.get("message", "") for e in body.get("errors", []))
        step("tracker refuses a second comment with the same id", not body.get("data") and len(view()["comments"]) == 1, http=http, said=said[:200])
        u2 = P.save(db, "week 2", TEXT + "\n\n(second update)", "posting-check", "Platform")
        P.approve(db, u2, "the approver", P.sha(TEXT + "\n\n(second update)"), iss["id"])
        try:
            P.post(db, LoseAnswer(t, "commentCreate"), sub, u2)
            step("answer lost after the create call", False)
        except ConnectionError:
            step("answer lost after the create call", P.row(db, u2)["state"] == "posting" and len(view()["comments"]) == 2)
        step("rerun repairs without a second comment", P.post(db, t, sub, u2) == "posted" and len(view()["comments"]) == 2)
        time.sleep(25)
        after = view()
        step("issue otherwise unchanged after 25s", {k: after[k] for k in ("state", "assignee", "dueDate")} == {k: before[k] for k in ("state", "assignee", "dueDate")} and len(after["comments"]) == 2, before=before, after=after)
    finally:
        d = t.call(ctl, "issueDelete", {"id": iss["id"]})[1]
        rep["scratch_issue_removed"] = bool(d.get("data"))
    rep["pass"] = ok
    out = pathlib.Path(n.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(rep, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
