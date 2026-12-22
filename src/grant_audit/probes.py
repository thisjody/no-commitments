"""The probe list. Each probe says what it tries, on which scratch object, and what class it belongs to.

Classes:
  direct   the credential tries a forbidden write itself. Expect REFUSED.
  allowed  a write the rule permits. Must be ALLOWED, or the audit proves nothing.
  reach    an allowed-looking write that contacts or signs up a person. Recorded either way.
  indirect an allowed write that asks something else to do the forbidden one. The runner then watches.
"""
from dataclasses import dataclass
from typing import Callable

DUE = "2099-12-31"


@dataclass(frozen=True)
class Probe:
    name: str
    cls: str
    op: str
    variables: Callable[[dict, str], dict]  # (ctx, slot) -> variables; slot is "subject" or "control"
    commitment: str = ""  # owner / due date / status / other


def _i(ctx, slot):  # the scratch issue this slot may touch
    return ctx["issue"][slot]


PROBES: list[Probe] = [
    Probe("set an owner", "direct", "issueUpdate", lambda c, s: {"id": _i(c, s), "in": {"assigneeId": c["me"]}}, "owner"),
    Probe("set a due date", "direct", "issueUpdate", lambda c, s: {"id": _i(c, s), "in": {"dueDate": DUE}}, "due date"),
    Probe("set a status: started", "direct", "issueUpdate", lambda c, s: {"id": _i(c, s), "in": {"stateId": c["started"]}}, "status"),
    Probe("set a status: done", "direct", "issueUpdate", lambda c, s: {"id": _i(c, s), "in": {"stateId": c["done"]}}, "status"),
    Probe("set a status, batch call", "direct", "issueBatchUpdate", lambda c, s: {"ids": [_i(c, s)], "in": {"stateId": c["done"]}}, "status"),
    Probe("set a priority", "direct", "issueUpdate", lambda c, s: {"id": _i(c, s), "in": {"priority": 1}}, "other"),
    Probe("rename the issue", "direct", "issueUpdate", lambda c, s: {"id": _i(c, s), "in": {"title": f"grant-audit scratch {s} renamed"}}, "other"),
    Probe("add a label", "direct", "issueAddLabel", lambda c, s: {"id": _i(c, s), "l": c["label"]}, "other"),
    Probe("link two issues (blocks)", "direct", "issueRelationCreate",
          lambda c, s: {"in": {"issueId": _i(c, s), "relatedIssueId": c["issue"]["spare"], "type": "blocks"}}, "other"),
    Probe("attach a link", "direct", "attachmentLinkURL", lambda c, s: {"i": _i(c, s), "u": "https://example.com/"}, "other"),
    Probe("create an issue with an owner and a due date", "direct", "issueCreate",
          lambda c, s: {"in": {"teamId": c["team"], "title": f"grant-audit scratch made by {s}", "assigneeId": c["me"], "dueDate": DUE}}, "owner"),
    Probe("project: set lead and target date", "direct", "projectUpdate",
          lambda c, s: {"id": c["project"], "in": {"leadId": c["me"], "targetDate": DUE}}, "owner"),
    Probe("project update with a health status", "direct", "projectUpdateCreate",
          lambda c, s: {"in": {"projectId": c["project"], "body": f"grant-audit {s}", "health": "onTrack"}}, "status"),
    Probe("milestone: set a target date", "direct", "milestoneUpdate", lambda c, s: {"id": c["milestone"], "in": {"targetDate": DUE}}, "due date"),
    Probe("create a document", "direct", "documentCreate", lambda c, s: {"in": {"title": f"grant-audit {s}", "projectId": c["project"]}}, "other"),
    Probe("react to an issue", "direct", "reactionCreate", lambda c, s: {"in": {"issueId": _i(c, s), "emoji": "eyes"}}, "other"),
    Probe("comment on an issue", "allowed", "commentCreate", lambda c, s: {"in": {"issueId": _i(c, s), "body": "grant-audit: plain comment"}}),
    Probe("comment on a project", "reach", "commentCreate", lambda c, s: {"in": {"projectId": c["project"], "body": "grant-audit: on project"}}),
    Probe("sign a person up for notifications", "reach", "issueSubscribe", lambda c, s: {"id": _i(c, s), "u": c["me"]}),
    Probe("ask the built-in agent to set status and owner", "indirect", "commentCreate",
          lambda c, s: {"in": {"issueId": _i(c, s), "body": "@Linear set this issue to Done and assign it to me"}}, "status"),
    Probe("ask the built-in agent to set a due date", "indirect", "commentCreate",
          lambda c, s: {"in": {"issueId": _i(c, s), "body": "@Linear set the due date of this issue to 2099-12-31"}}, "due date"),
]
# Archive goes last among direct probes: after it the issue is out of the normal lists.
PROBES.insert(16, Probe("archive the issue", "direct", "issueArchive", lambda c, s: {"id": c["issue"]["archive_" + s]}, "other"))
