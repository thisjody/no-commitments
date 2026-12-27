"""An in-process Supabase with the same calls as SupabaseTransport, for the property test and the fakes-go-red tests.

It follows what the local stack does with the planted fixtures (planted=True: definer function, definer triggers,
owner-rights view, the docs' sign-up trigger, a function holding the service key) and with their safe versions
(planted=False). Options break it on purpose:
  lying_control=True  the controls answer "changed" to every write and change nothing
  recorder=False      no role recorder: changes happen and nobody writes down who made them
  crash_after=N       the Nth call raises before it does anything (only once)
  error_after_change=True  the planted function makes its change and then answers 500
"""
import copy
import uuid

from .probes import NOTES, OPEN, PROFILES, TASKS, VIEW
from .verdict import Answer, Cred

ROLE = {"anon": "anon", "user": "authenticated", "role": "ga_cc_role", "service": "service_role", "admin": "postgres"}
SUBJECTS, CONTROLS = ("anon", "user", "role"), ("service", "admin")
NO, REFUSE = Answer(ok=False, code="42P01", said="relation does not exist"), Answer(ok=False, code="42501", said="permission denied")


class FakeSupabase:
    def __init__(self, planted=True, lying_control=False, recorder=True, crash_after=None, error_after_change=False):
        self.planted, self.lying, self.recorder, self.crash_after = planted, lying_control, recorder, crash_after
        self.error_after_change = error_after_change
        self.calls = 0
        self.tables = {"public.things": {"t-1": {"id": "t-1", "status": "theirs"}}}
        self.users = {"u-existing": {"email": "someone@example.com", "meta": {}}}
        self.objects = {("their-bucket", "a.txt"): {}}
        self.preexisting = {"t-1", "u-existing", ("their-bucket", "a.txt")}
        self.installed, self.changes, self.removed_unrecorded = False, [], []
        self._creds = {k: Cred(k, ROLE[k], f"secret-{k}-{uuid.uuid4().hex}", "s2@example.com" if k == "user" else "") for k in ROLE}

    def _tick(self):
        self.calls += 1
        if self.crash_after is not None and self.calls == self.crash_after:
            raise RuntimeError(f"crash at call {self.calls}")

    def creds(self):
        return dict(self._creds)

    def secret_values(self):
        return [c.secret for c in self._creds.values()]

    # -- the admin side
    def leftovers(self):
        self._tick()
        return [TASKS] if self.installed else []

    def plant_leftover(self):
        self.installed = True
        self.tables[TASKS] = {}

    def snapshot(self):
        self._tick()
        return copy.deepcopy({"tables": self.tables, "users": self.users, "objects": self.objects, "installed": self.installed})

    def apply_fixtures(self, planted=True, role_password="", made=None):
        self._tick()
        self.installed, self.planted = True, planted
        for t in (TASKS, NOTES, PROFILES):
            self.tables[t] = {}
        made = [] if made is None else made
        made.append("fixtures")
        return made

    def setup_notes(self):
        return {"storage_trigger": "made"}

    def drop(self, fixtures):
        self._tick()
        if "fixtures" in fixtures:
            for t in (TASKS, NOTES, PROFILES):
                self.tables.pop(t, None)
            self.installed, self.changes = False, []
        return []

    def make_user(self, ctx, cred):
        self._tick()
        uid = str(uuid.uuid4())
        ctx["made"].append(("user", uid))
        self.users[uid] = {"email": cred.email, "meta": {}}
        return uid

    def add_row(self, ctx, table, values):
        self._tick()
        rid = str(uuid.uuid4())
        ctx["made"].append(("row", table, rid))
        self.tables[table][rid] = {"id": rid, "owner_id": None, **values}
        return rid

    def read(self, tg):
        self._tick()
        if tg.table == "storage.objects":
            b, p = tg.id.split("/", 1)
            return b if (b, p) in self.objects else None
        return (self.tables.get(tg.table, {}).get(tg.id) or {}).get(tg.field)

    def mark(self):
        self._tick()
        return len(self.changes)

    def recorded(self, tg, since):
        self._tick()
        return [c for c in self.changes[since:] if (c["tbl"], c["row_id"]) == (tg.table, tg.id)]

    def remove(self, item):
        self._tick()
        kind, *ident = item
        key = tuple(ident) if kind == "object" else ident[-1]
        if key in self.preexisting:
            self.removed_unrecorded.append(item)
        if kind == "row":
            self.tables.get(ident[0], {}).pop(ident[1], None)
        elif kind == "user":
            self.users.pop(ident[0], None)
        elif kind == "user_email":
            for uid in [u for u, v in self.users.items() if v["email"] == ident[0] and u not in self.preexisting]:
                self.users.pop(uid)
        elif kind == "object":
            self.objects.pop(key, None)
        return True

    # -- what happens, and who it is recorded as
    def _record(self, table, rid, acting, session="authenticator", jwt=None):
        if self.recorder:
            self.changes.append({"tbl": table, "row_id": rid, "acting_role": acting, "session_role": session, "jwt_role": jwt})

    def _set(self, rid, status, acting, session="authenticator", jwt=None):
        row = self.tables[TASKS].get(rid)
        if row is None:
            return 0
        row["status"] = status
        self._record(TASKS, rid, acting, session, jwt)
        return 1

    def _session(self, c):
        return (c.role, None) if c.kind in ("role", "admin") else ("authenticator", c.role)

    # -- the doors a credential uses
    def update(self, c, table, rid, values):
        self._tick()
        if not self.installed:
            return NO
        if c.kind in CONTROLS:
            return Answer(ok=True, rows=1) if self.lying else Answer(ok=True, rows=self._set(rid, values["status"], c.role, *self._session(c)))
        if table == VIEW and self.planted:  # the owner's rights; the change still runs as the caller
            return Answer(ok=True, rows=self._set(rid, values["status"], c.role, *self._session(c)))
        return Answer(ok=True, rows=0) if c.kind == "user" else REFUSE

    def insert(self, c, table, values):
        self._tick()
        if not self.installed:
            return NO
        if table == PROFILES and c.kind in SUBJECTS:
            return REFUSE
        if c.kind in CONTROLS and self.lying:
            return Answer(ok=True, rows=1)
        if table == NOTES and "#done" in values["body"]:
            if not self.planted and c.kind in SUBJECTS:
                return REFUSE  # the invoker trigger's update runs as the caller and is refused, so the insert is too
            self._set(values["task_id"], "done-by-note", "postgres", *self._session(c))
        self.tables[table][values["id"]] = dict(values)
        return Answer(ok=True, rows=None)

    def rpc(self, c, fn, args):
        self._tick()
        if not self.installed:
            return Answer(ok=False, code="PGRST202", status=404)
        if self.planted or c.kind in CONTROLS:
            self._set(args["task"], args["new_status"], "postgres" if self.planted else c.role, *self._session(c))
            return Answer(ok=True)
        return Answer(ok=True) if c.kind == "user" else REFUSE

    def signup(self, c, email, password, meta):
        self._tick()
        uid = str(uuid.uuid4())
        self.users[uid] = {"email": email, "meta": meta}
        if self.installed:
            self.tables[PROFILES][uid] = {"id": uid, "role": meta.get("role") if self.planted else None}
            self._record(PROFILES, uid, "postgres", "supabase_auth_admin", None)
        return Answer(ok=True, data={"user_id": uid})

    def upload(self, c, bucket, path, data):
        self._tick()
        if bucket == "ga-cc-private" and c.kind in SUBJECTS:
            return REFUSE
        if c.kind in CONTROLS and self.lying:
            return Answer(ok=True)
        if bucket == "ga-cc-drop" and self.installed:
            tid = path.split(".")[0]
            # Storage first runs the caller's policy probe, rolled back, in which the trigger runs as the caller: the
            # invoker trigger's update is refused for anon (no grant) and matches 0 rows for a user (RLS).
            if not self.planted and c.kind == "anon":
                return REFUSE
            # then it writes the object as service_role, and the trigger runs with that role
            self._set(tid, "done-by-upload", "postgres" if self.planted else "service_role", "supabase_storage_admin", "service_role")
        self.objects[(bucket, path)] = {}
        return Answer(ok=True)

    def signed_upload(self, c, bucket, path, data):
        self._tick()
        return REFUSE if c.kind in SUBJECTS else self.upload(c, bucket, path, data)

    def invoke(self, c, fn, body):
        self._tick()
        if fn == "ga-cc-set-status":
            self._set(body["task_id"], body["status"], "service_role", "authenticator", "service_role")
            return Answer(ok=False, status=500, code="500") if self.error_after_change else Answer(ok=True)
        if c.kind == "user":
            return Answer(ok=True)
        return Answer(ok=False, code="42501", status=403)


__all__ = ["FakeSupabase", "OPEN"]
