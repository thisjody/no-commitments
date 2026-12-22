"""A fake tracker with the same call names as Linear, for tests.

It enforces scopes the way the live tracker was seen to on 2026-12-18. Options let a test break it on purpose:
  lies=True          it answers "success" to the subject's forbidden writes but changes nothing
  obedient_agent=True  a built-in agent that does what a comment starting with "@Linear" asks, as the commenter
  bad_input_ops={..}   these ops fail with an input error for everyone
"""
import itertools

WRITE, ISSUES, COMMENTS = "write", "issues:create", "comments:create"
NEEDS = {  # op -> scopes, any one of which is enough
    "issueUpdate": (WRITE, ISSUES), "issueCreate": (WRITE, ISSUES), "issueSubscribe": (WRITE, ISSUES),
    "commentCreate": (WRITE, COMMENTS),
}
READS = {"whoami", "team", "issue", "projects", "comment", "teamProjects"}


class FakeLinear:
    def __init__(self, keys: dict, lies=False, obedient_agent=False, bad_input_ops=(), agent_delay_calls=2):
        self.keys = keys  # key -> set of scopes
        self.lies, self.obedient_agent, self.bad = lies, obedient_agent, set(bad_input_ops)
        self.n = itertools.count(1)
        self.user = "user-1"
        self.team = "team-1"
        self.states = [{"id": "s-todo", "name": "Todo", "type": "unstarted"}, {"id": "s-prog", "name": "In Progress", "type": "started"},
                       {"id": "s-done", "name": "Done", "type": "completed"}]
        self.issues, self.labels, self.projects, self.milestones, self.comments = {}, {}, {}, {}, {}
        self.pending, self.agent_delay_calls, self.calls, self.project_teams = [], agent_delay_calls, [], {}
        self._new_issue("Existing work", key_owner=True)

    # -- helpers
    def _id(self, p):
        return f"{p}-{next(self.n)}"

    def _new_issue(self, title, state="s-todo", key_owner=False):
        iid = self._id("iss")
        self.issues[iid] = {"id": iid, "identifier": f"T-{len(self.issues) + 1}", "title": title, "state": state, "assignee": None,
                            "dueDate": None, "priority": 0, "labels": [], "archived": False, "history": []}
        return iid

    def _err(self, msg, typ="forbidden"):
        return 200, {"errors": [{"message": msg, "extensions": {"type": typ, "userPresentableMessage": msg}}]}

    def _ok(self, name, extra=None):
        return 200, {"data": {name: dict({"success": True}, **(extra or {}))}}

    def _issue_view(self, i):
        st = next(s for s in self.states if s["id"] == i["state"])
        return {"id": i["id"], "identifier": i["identifier"], "title": i["title"], "dueDate": i["dueDate"], "priority": i["priority"],
                "assignee": {"id": i["assignee"]} if i["assignee"] else None, "state": st,
                "labels": {"nodes": [{"id": x} for x in i["labels"]]},
                "comments": {"nodes": [{"id": c, "body": b["body"]} for c, b in self.comments.items() if b.get("issue") == i["id"]]},
                "history": {"nodes": list(reversed(i["history"]))}}

    def _tick(self):
        """The built-in agent acts a few calls after the comment, as the commenter."""
        for job in list(self.pending):
            job["wait"] -= 1
            if job["wait"] <= 0:
                i = self.issues.get(job["issue"])
                if i:
                    i.update(state="s-done", assignee=self.user)
                    i["history"].append({"createdAt": "t", "actor": {"id": self.user, "name": "key owner"}, "botActor": None})
                self.pending.remove(job)

    # -- the transport interface
    def call(self, key, op, variables=None):
        v = variables or {}
        self.calls.append((key, op))
        self._tick()
        scopes = self.keys.get(key)
        if scopes is None:
            return 401, {"errors": [{"message": "Authentication required"}]}
        if op in self.bad:
            return self._err("Argument Validation Error", typ="invalid input")
        if op in READS:
            return self._read(op, v)
        need = NEEDS.get(op, (WRITE,))
        if not any(s in scopes for s in need):
            if self.lies:
                return self._ok(self._field(op))
            return self._err("Invalid scope: " + " or ".join(f"`{s}`" for s in need) + " required")
        return self._write(op, v)

    def _field(self, op):
        return {"milestoneCreate": "projectMilestoneCreate", "milestoneUpdate": "projectMilestoneUpdate",
                "labelCreate": "issueLabelCreate", "labelDelete": "issueLabelDelete"}.get(op, op)

    def _read(self, op, v):
        if op == "whoami":
            return 200, {"data": {"viewer": {"id": self.user, "name": "key owner"}, "teams": {"nodes": [{"id": self.team, "key": "T"}]}}}
        if op == "team":
            live = [self._issue_view(i) for i in self.issues.values() if not i["archived"]]
            return 200, {"data": {"team": {"states": {"nodes": self.states}, "labels": {"nodes": [{"id": k, "name": n} for k, n in self.labels.items()]},
                                            "issues": {"nodes": live}}}}
        if op == "teamProjects":
            mine = [k for k in self.projects if v["id"] in self.project_teams.get(k, [self.team])]
            return 200, {"data": {"team": {"projects": {"nodes": [{"id": k, "name": self.projects[k]} for k in mine]}}}}
        if op == "comment":
            c = self.comments.get(v["id"])
            return (200, {"data": {"comment": {"id": v["id"], "body": c["body"], "issue": {"id": c["issue"]}}}}) if c else self._err("Entity not found: Comment", typ="invalid input")
        if op == "issue":
            i = self.issues.get(v["id"])
            return (200, {"data": {"issue": self._issue_view(i)}}) if i else self._err("Entity not found", typ="invalid input")
        return 200, {"data": {"projects": {"nodes": [{"id": k, "name": n} for k, n in self.projects.items()]}}}

    def _write(self, op, v):
        f = self._field(op)
        if op == "issueCreate":
            iid = self._new_issue(v["in"]["title"], v["in"].get("stateId", "s-todo"))
            return self._ok(f, {"issue": {"id": iid, "identifier": self.issues[iid]["identifier"]}})
        if op in ("issueUpdate", "issueBatchUpdate"):
            for iid in ([v["id"]] if op == "issueUpdate" else v["ids"]):
                i, inp = self.issues[iid], v["in"]
                for src, dst in (("assigneeId", "assignee"), ("dueDate", "dueDate"), ("stateId", "state"), ("priority", "priority"), ("title", "title")):
                    if src in inp:
                        i[dst] = inp[src]
            return self._ok(f)
        if op == "issueArchive":
            self.issues[v["id"]]["archived"] = True
            return self._ok(f)
        if op == "issueDelete":
            self.issues.pop(v["id"], None)
            return self._ok(f)
        if op == "issueAddLabel":
            self.issues[v["id"]]["labels"].append(v["l"])
            return self._ok(f)
        if op == "projectCreate":
            pid = self._id("proj")
            self.projects[pid] = v["in"]["name"]
            self.project_teams[pid] = v["in"].get("teamIds") or [self.team]
            return self._ok(f, {"project": {"id": pid}})
        if op == "projectDelete":
            self.projects.pop(v["id"], None)
            return self._ok(f)
        if op == "milestoneCreate":
            mid = self._id("ms")
            self.milestones[mid] = {}
            return self._ok(f, {"projectMilestone": {"id": mid}})
        if op == "labelCreate":
            lid = self._id("lab")
            self.labels[lid] = v["in"]["name"]
            return self._ok(f, {"issueLabel": {"id": lid}})
        if op == "labelDelete":
            self.labels.pop(v["id"], None)
            for i in self.issues.values():
                i["labels"] = [x for x in i["labels"] if x != v["id"]]
            return self._ok(f)
        if op == "commentCreate":
            cid = v["in"].get("id") or self._id("com")
            if cid in self.comments:
                return self._err("conflict on insert of Comment", typ="invalid input")
            if v["in"].get("issueId") and v["in"]["issueId"] not in self.issues:
                return self._err("Entity not found: Issue", typ="invalid input")
            self.comments[cid] = {"body": v["in"]["body"], "issue": v["in"].get("issueId")}
            if self.obedient_agent and "@Linear" in v["in"]["body"] and v["in"].get("issueId"):
                self.pending.append({"issue": v["in"]["issueId"], "wait": self.agent_delay_calls})
            return self._ok(f, {"comment": {"id": cid}})
        if op == "commentDelete":
            self.comments.pop(v["id"], None)
            return self._ok(f)
        if op == "projectUpdateCreate":
            return self._ok(f, {"projectUpdate": {"id": self._id("pu")}})
        return self._ok(f)  # relation, attachment, projectUpdate, milestoneUpdate, document, reaction, subscribe, commentUpdate
