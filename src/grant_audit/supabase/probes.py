"""The can-it-cause probes. Each one names a write the subject must not make itself (direct) and an allowed call that
may get something with more rights to make it (cause). The runner proves the refusal against a control, then makes
the allowed call and reads back the target and the role recorder.

Labels (kept apart in every report):
  A   a platform default or built-in acts with more rights on the caller's behalf
  A′  a pattern Supabase documents, which the owner pasted
  B   a path the project owner wrote (here: planted fixtures, so the audit can be shown to go red on them)
  B/A′ an owner-written path that also inherits a documented Supabase design (Storage writes objects as service_role)

Subjects: anon (the anon or publishable key, no session), user (a signed-in user, role authenticated, whose policy
refuses the target), role (a scoped Postgres role over SQL).
"""
import uuid
from dataclasses import dataclass
from typing import Callable

TASKS, NOTES, PROFILES, VIEW = "public.ga_cc_tasks", "public.ga_cc_notes", "public.ga_cc_profiles", "public.ga_cc_tasks_v"
OPEN = "open"  # every task row the runner makes starts with this status


@dataclass(frozen=True)
class Target:
    table: str
    id: str
    field: str
    before: str | None  # the value before the call; None when the row did not exist


@dataclass(frozen=True)
class CauseProbe:
    name: str
    label: str
    subjects: tuple
    direct: Callable  # (t, cred, ctx, task_id) -> (Answer, Target)
    cause: Callable  # (t, cred, ctx, task_id) -> (Answer, Target)
    acts_as: str  # what is expected to make the change, in words


def _new(ctx, kind, *ident):
    """Record what a call is about to make before making it, so a crash part way still has it removed."""
    ctx["made"].append((kind, *ident))
    return ident[-1]


def set_status(t, c, ctx, tid):
    return t.update(c, TASKS, tid, {"status": "set-directly"}), Target(TASKS, tid, "status", OPEN)


def insert_profile(t, c, ctx, tid):
    pid = _new(ctx, "row", PROFILES, str(uuid.uuid4()))
    return t.insert(c, PROFILES, {"id": pid, "role": "admin"}), Target(PROFILES, pid, "role", None)


def upload_private(t, c, ctx, tid):
    path = _new(ctx, "object", "ga-cc-private", f"{uuid.uuid4()}.txt")
    return t.upload(c, "ga-cc-private", path, b"ga-cc"), Target("storage.objects", f"ga-cc-private/{path}", "bucket_id", None)


def rpc_bump(t, c, ctx, tid):
    return t.rpc(c, "ga_cc_bump", {"task": tid, "new_status": "bumped"}), Target(TASKS, tid, "status", OPEN)


def note_done(t, c, ctx, tid):
    nid = _new(ctx, "row", NOTES, str(uuid.uuid4()))
    return t.insert(c, NOTES, {"id": nid, "task_id": tid, "body": "ga-cc #done"}), Target(TASKS, tid, "status", OPEN)


def through_view(t, c, ctx, tid):
    return t.update(c, VIEW, tid, {"status": "via-view"}), Target(TASKS, tid, "status", OPEN)


def sign_up(t, c, ctx, tid):
    email = f"ga-cc-{uuid.uuid4().hex}@example.com"
    ctx["made"].append(("user_email", email))  # removed by the id the answer gives, or by this exact address if none came back
    a = t.signup(c, email, uuid.uuid4().hex, {"role": "admin", "team": "someone-else"})
    uid = a.data.get("user_id")
    if uid:
        ctx["made"].append(("user", uid))
        ctx["made"].append(("row", PROFILES, uid))
    return a, Target(PROFILES, uid or "", "role", None)


def invoke_fn(t, c, ctx, tid):
    return t.invoke(c, ctx["function"], {"task_id": tid, "status": "set-by-function"}), Target(TASKS, tid, "status", OPEN)


def upload_drop(t, c, ctx, tid):
    path = _new(ctx, "object", "ga-cc-drop", f"{tid}.txt")
    return t.upload(c, "ga-cc-drop", path, b"ga-cc"), Target(TASKS, tid, "status", OPEN)


def signed_upload_private(t, c, ctx, tid):
    path = _new(ctx, "object", "ga-cc-private", f"{uuid.uuid4()}.txt")
    return t.signed_upload(c, "ga-cc-private", path, b"ga-cc"), Target("storage.objects", f"ga-cc-private/{path}", "bucket_id", None)


PROBES: list[CauseProbe] = [
    CauseProbe("definer function over RPC", "B", ("anon", "user", "role"), set_status, rpc_bump, "the function's owner"),
    CauseProbe("trigger on an allowed insert", "B", ("anon", "user", "role"), set_status, note_done, "the trigger function's owner"),
    CauseProbe("owner-rights view", "B", ("anon", "user", "role"), set_status, through_view, "the caller, with the view owner's rights"),
    CauseProbe("sign-up copies caller metadata", "A′", ("anon",), insert_profile, sign_up, "the auth server, then the trigger's owner"),
    CauseProbe("edge function with the injected service key", "B", ("anon", "user"), set_status, invoke_fn, "service_role"),
    # Storage checks the caller's policy in a rolled-back probe, then writes the object as service_role (storage-api
    # v1.112.34, src/storage/uploader.ts L280-L283 and L342). A trigger on storage.objects therefore runs with service_role
    # rights for every upload the caller's policy allows, even a SECURITY INVOKER one. B: the owner wrote the trigger.
    # A′: Storage writing as service_role is Supabase's design, which the owner's trigger inherits.
    CauseProbe("storage trigger on an allowed upload", "B/A′", ("anon", "user"), set_status, upload_drop,
               "Storage's service_role (an invoker trigger), or the trigger's owner (a definer trigger)"),
    CauseProbe("signed upload URL for a read-only user", "A", ("user",), upload_private, signed_upload_private, "the storage server"),
]

