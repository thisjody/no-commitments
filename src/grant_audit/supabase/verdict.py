"""One answer from Supabase, whichever door it came through, turned into a verdict.

REFUSED  Postgres said the role lacks the privilege, or a row-level security policy refused it (SQLSTATE 42501;
         the Data API passes it through as the body's "code", Storage as its row-level-security message).
FILTERED a write that succeeded and changed 0 rows. Row-level security hides rows from an UPDATE or DELETE instead
         of refusing it. Never counted as allowed, and only counted as a refusal when the control, making the same write through the
         same door on a row of its own, changes it.
BROKEN   anything else that failed: a bad or expired JWT (401 with a PGRST code), a missing function, a network fault.
         Never counted as a refusal.
"""
from dataclasses import dataclass, field

from ..verdict import ALLOWED, BROKEN, REFUSED

FILTERED = "FILTERED"
__all__ = ["ALLOWED", "BROKEN", "FILTERED", "REFUSED", "Answer", "Cred", "classify"]


@dataclass
class Answer:
    ok: bool
    rows: int | None = None  # rows the call says it changed or returned; None when it does not say
    code: str = ""  # SQLSTATE, PGRST code, or the HTTP status as text
    status: int | None = None
    said: str = ""
    data: dict = field(default_factory=dict)  # e.g. the id of a user a sign-up made


@dataclass(frozen=True)
class Cred:
    """A credential, by the door it uses. The secret never appears in a repr, a log or a report."""
    kind: str  # anon | user | role (subjects); service | admin (controls)
    role: str  # the Postgres role its requests are expected to run as
    secret: str = field(repr=False)  # the API key, the user's password, or the password or DSN of a Postgres role
    email: str = ""  # user only


def classify(a: Answer, write: bool) -> str:
    if a.ok:
        return FILTERED if write and a.rows == 0 else ALLOWED
    return REFUSED if a.code == "42501" else BROKEN
