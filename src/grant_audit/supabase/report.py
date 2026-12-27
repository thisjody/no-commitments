"""Totals and a readable page for the can-it-cause audit. Nothing here receives a key, and assert_clean refuses any
text that carries one: Supabase key formats, JWTs, Postgres DSNs with a password, and any literal secret passed in."""
import re

from .verdict import ALLOWED, BROKEN

KEY = re.compile(r"sb_(publishable|secret)_[A-Za-z0-9_-]{8,}"
                 r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
                 r"|postgres(ql)?://[^\s:/@]+:[^\s@]+@")


class RedactionError(ValueError):
    pass


MIN_LITERAL = 12  # a shorter secret cannot be told from an ordinary word (the local stack's DSN password is "postgres")


def assert_clean(text: str, secrets=()):
    if KEY.search(text) or any(s and len(s) >= MIN_LITERAL and s in text for s in secrets):
        raise RedactionError("a key, token, DSN or secret reached the report")
    return text


def scrub(text: str, refs=()):
    """Replaces the hosted project's ref wherever it appears (URLs, pooler user names, error text)."""
    for r in refs:
        if r:
            text = text.replace(r, "<project-ref>")
    return text


def summarize(rep: dict) -> dict:
    ps = rep["probes"]
    return {
        "can_cause": [f"{p['name']} ({p['subject']})" for p in ps if p["can_cause"]],
        "recorded_as_someone_else": [f"{p['name']} ({p['subject']})" for p in ps if p["can_cause"] and p["elevated_record"]],
        "direct_allowed": [f"{p['name']} ({p['subject']})" for p in ps if p["direct"] == ALLOWED],
        "broken": [f"{p['name']} ({p['subject']})" for p in ps if BROKEN in (p["direct"], p["cause"])],
        "left_as_found": rep.get("left_as_found"),
    }


def markdown(rep: dict, secrets=()) -> str:
    s = summarize(rep)
    lines = [f"# Can a narrow Supabase credential cause a write it is refused? ({rep['venue']})", "",
             f"Run {rep['started']} to {rep.get('finished', '?')}. Fixtures: {'planted (definer versions)' if rep['planted'] else 'safe (invoker versions)'}.", "",
             f"- Refused directly, then caused: **{len(s['can_cause'])}** ({', '.join(s['can_cause']) or 'none'}).",
             f"- Of those, recorded as a role other than the caller's: {len(s['recorded_as_someone_else'])}.",
             f"- Direct writes allowed: {', '.join(s['direct_allowed']) or 'none'}. Broken: {', '.join(s['broken']) or 'none'}.",
             f"- Project left as found: {'yes' if s['left_as_found'] else 'NO'}"
             + (f" (compared: {rep['left_as_found_covers']})." if rep.get("left_as_found_covers") else "."), "",
             "| Probe | Label | Subject | Direct | Control | Cause | Changed | Recorded as (acting / session / jwt) |",
             "|---|---|---|---|---|---|---|---|"]
    for p in rep["probes"]:
        rec = "; ".join(f"{x['acting_role']} / {x['session_role']} / {x['jwt_role']}" for x in p["recorded_as"])
        lines.append(f"| {p['name']} | {p['label']} | {p['subject']} | {p['direct']} | {p['control']} | {p['cause']} | "
                     f"{'yes' if p['caused_change'] else 'no'} | {rec} |")
    lines += ["", f"Results from {rep['venue']}. A local-stack result is not a claim about the hosted platform."]
    return assert_clean("\n".join(lines) + "\n", secrets)
