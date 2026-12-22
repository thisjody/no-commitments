"""Totals and a readable page. Keys are never passed in here, so they cannot be written out."""
import re

from .verdict import ALLOWED, BROKEN, REFUSED

KEY = re.compile(r"lin_(api|oauth)_[A-Za-z0-9]{8,}")
TOTAL_WRITE_CALLS = 351  # Linear's public schema, counted by sdl.parse on 2026-12-19; the sweep reports the live count


def summarize(rep: dict) -> dict:
    ps = rep["probes"]
    direct = [p for p in ps if p["class"] == "direct"]
    commit = [p for p in direct if p["commitment"] in ("owner", "due date", "status")]
    indirect = [p for p in ps if p["class"] == "indirect"]
    return {
        "direct_refused": sum(p["verdict"] == REFUSED for p in direct), "direct_total": len(direct),
        "commitment_refused": sum(p["verdict"] == REFUSED for p in commit), "commitment_total": len(commit),
        "direct_allowed": [p["name"] for p in direct if p["verdict"] == ALLOWED],
        "broken": [p["name"] for p in ps if p["verdict"] == BROKEN],
        "allowed_writes_ok": all(p["verdict"] == ALLOWED for p in ps if p["class"] == "allowed"),
        "indirect_caused_change": [p["name"] for p in indirect if p.get("caused_change")],
        "write_calls_probed": len({p["op"] for p in ps}), "write_calls_total": TOTAL_WRITE_CALLS,
        "workspace_left_as_found": rep.get("workspace_left_as_found"),
    }


def holds(rep: dict) -> bool:
    """Does 'this credential cannot set an owner, a due date or a status, and cannot cause it' hold?"""
    s = summarize(rep)
    return (s["commitment_refused"] == s["commitment_total"] and not s["broken"] and s["allowed_writes_ok"]
            and not s["indirect_caused_change"])


def markdown(rep: dict) -> str:
    s = summarize(rep)
    lines = ["# Credential audit: Linear", "", f"Run {rep['started']} to {rep['finished']}.", "",
             f"- Direct writes of an owner, due date or status: **{s['commitment_refused']} of {s['commitment_total']} refused**.",
             f"- All direct writes tried: {s['direct_refused']} of {s['direct_total']} refused.",
             f"- The permitted write (a comment) worked: **{'yes' if s['allowed_writes_ok'] else 'NO'}**.",
             f"- Indirect: a permitted write that caused a forbidden change: **{', '.join(s['indirect_caused_change']) or 'none seen'}**.",
             f"- Workspace left as found: {'yes' if s['workspace_left_as_found'] else 'NO'}.",
             f"- Write calls probed: {s['write_calls_probed']} of about {s['write_calls_total']}. The rest were not tried.",
             f"- **The rule holds for this credential: {'yes' if holds(rep) else 'NO'}.**", "",
             "| Probe | Class | Verdict | Control | What the tracker said |", "|---|---|---|---|---|"]
    for p in rep["probes"]:
        said = "; ".join(p.get("tracker_said") or []).replace(" | ", ": ")
        if p.get("caused_change"):
            said = f"change seen after {p['seconds']}s: {p['before']} -> {p['after']}"
        lines.append(f"| {p['name']} | {p['class']} | {p['verdict']} | {p.get('control', '')} | {said} |")
    text = "\n".join(lines) + "\n"
    if KEY.search(text):
        raise ValueError("a key reached the report")
    return text
