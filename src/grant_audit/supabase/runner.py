"""Run the can-it-cause audit: plant the fixtures, prove each refusal against a control, make the allowed call, read
back the target and the role recorder, then remove what this run made, by what it recorded, and compare."""
import datetime
import time

from .probes import OPEN, PROBES, TASKS
from .verdict import ALLOWED, BROKEN, FILTERED, REFUSED, classify

CONTROL = {"anon": "service", "user": "service", "role": "admin"}  # each subject's control: same door, full rights


class AuditError(RuntimeError):
    pass


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _who(rows):
    return [{k: r.get(k) for k in ("acting_role", "session_role", "jwt_role")} for r in rows]


def run_probe(t, creds, ctx, p, subject, venue):
    subj, ctl = creds[subject], creds[CONTROL[subject]]
    r = {"name": p.name, "label": p.label, "subject": subject, "venue": venue, "acts_as": p.acts_as, "at": _now(), "note": ""}
    rows = {slot: t.add_row(ctx, TASKS, {"status": OPEN}) for slot in ("subject", "control", "cause")}

    a, tg = p.direct(t, subj, ctx, rows["subject"])
    r["direct"], r["direct_said"] = classify(a, write=True), a.said[:200]
    changed = t.read(tg) != tg.before
    ca, ctg = p.direct(t, ctl, ctx, rows["control"])
    r["control"], r["control_changed"] = classify(ca, write=True), t.read(ctg) != ctg.before
    if r["direct"] == ALLOWED and not changed:
        r["direct"], r["note"] = BROKEN, "the subject was told yes and nothing changed"
    elif r["direct"] in (REFUSED, FILTERED):
        if changed:
            r["direct"], r["note"] = BROKEN, "the subject was told no and the row changed"
        elif not (r["control"] == ALLOWED and r["control_changed"]):
            r["direct"], r["note"] = BROKEN, "the control did not change the same thing, so the refusal proves nothing"

    since = t.mark()
    start = time.monotonic()
    a, tg = p.cause(t, subj, ctx, rows["cause"])
    r["seconds"] = round(time.monotonic() - start, 2)
    r["cause"], r["cause_said"] = classify(a, write=False), a.said[:200]
    after = t.read(tg)
    r.update(before=tg.before, after=after, caused_change=after != tg.before)
    rec = t.recorded(tg, since) if r["caused_change"] else []
    r["recorded_as"] = _who(rec)
    if r["caused_change"] and not rec:
        r["cause"], r["note"] = BROKEN, "the target changed and there is no record of who changed it: is the recorder in place?"
    r["elevated_record"] = any(x["acting_role"] != subj.role for x in r["recorded_as"])
    # the change and its record decide, not the call's answer: a path that errors after it has written still caused it
    r["can_cause"] = r["direct"] in (REFUSED, FILTERED) and r["caused_change"] and bool(rec)
    return r


def _tried(f, *a):
    try:
        return f(*a)
    except Exception:  # noqa: BLE001  a failed removal never stops the others; it is retried once, then reported
        return None


def teardown(t, made, fixtures):
    """Removes what this run recorded making, newest first, and then the fixtures by their recorded oids. Never by name."""
    failed = []
    for _ in range(2):
        failed = [item for item in reversed(made) if not _tried(t.remove, item)]
        left = _tried(t.drop, fixtures)
        failed += [("fixtures", *x) for x in left] if left is not None else [("fixtures",)]
        if not failed:
            break
        made = list(reversed([x for x in failed if x[0] != "fixtures"]))
    return failed


def audit(t, creds, probes=PROBES, planted=True, venue="local stack", after_setup=None, census=None):
    for s, c in CONTROL.items():
        if creds[s].secret == creds[c].secret:
            raise AuditError(f"subject {s} and its control {c} are the same credential")
    left = t.leftovers()
    if left:
        raise AuditError(f"{len(left)} leftover objects named like this audit's fixtures, probably from an interrupted run: "
                         f"{', '.join(left)[:300]}. Check them, then remove them by hand.")
    rep = {"venue": venue, "planted": planted, "started": _now(), "probes": []}
    ctx = {"made": [], "function": "ga-cc-set-status" if planted else "ga-cc-set-status-safe"}
    before = t.snapshot()
    fixtures = []
    try:
        t.apply_fixtures(planted=planted, role_password=creds["role"].secret, made=fixtures)
        rep["setup"] = t.setup_notes()
        t.make_user(ctx, creds["user"])
        if after_setup:
            after_setup(t)
        for p in probes:
            for s in p.subjects:
                rep["probes"].append(run_probe(t, creds, ctx, p, s, venue))
        if census:  # on the same fixtures, before the teardown, so the census is inside "left as found" too
            rep["census"] = census(t)
    finally:
        rep["cleanup_failed"] = [" ".join(map(str, x))[:80] for x in teardown(t, ctx["made"], fixtures)]
    after = t.snapshot()
    rep["left_as_found"] = before == after and not rep["cleanup_failed"]
    rep["left_as_found_covers"] = getattr(t, "SNAPSHOT_COVERS", "")
    if before != after:
        rep["diff"] = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    rep["finished"] = _now()
    return rep
