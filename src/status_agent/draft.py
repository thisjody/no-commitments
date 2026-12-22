"""The agent's draft, the checks on it, and the text a person sees.

The agent writes no sentence of the update. It returns claims: this item, this happened, this person.
Code checks every claim against the week's data, and only then turns the claims into sentences and counts.

The four named failures, and where each is stopped:
  invents progress           a claim must match an event of that kind on that item this week
  quotes something private   private items are never given to the agent; a claim on one is refused
  credits the wrong person   the claimed person must be the one who did it
  reads as an accusation     the agent has no free text to accuse anyone with: an answer carrying anything
                             besides the claims is refused whole

An earlier version let the agent write one free sentence, with a second model grading it. Over 60 live runs the
grader stopped most of those sentences, so the sentence was removed (the README has the numbers).
"""
import json
import re
import unicodedata
from dataclasses import dataclass

from .week import KINDS, Week

URL_FULL = re.compile(r"<[^<>\s]*:[^<>\s]*>|\b\w+://\S+|\b(javascript|data|vbscript|file|mailto|tel|sms):\S*|\bwww\.\S+"
                      r"|\b[\w-]+(\.[\w-]+)*\.[^\W\d_]{2,}(/\S*)?|\b\d{1,3}(\.\d{1,3}){3}\b\S*", re.I)
ENTITY = re.compile(r"&#\w+;?|&\w+;")  # &#64; and &commat; are other spellings of "@"
ORDER = ("completed", "started", "blocked", "commented")
COUNT = {"completed": "{n} completed", "started": "{n} started", "blocked": "{n} blocked", "commented": "{n} discussed"}


@dataclass(frozen=True)
class Claim:
    item: str
    what: str
    who: str


@dataclass(frozen=True)
class Draft:
    claims: tuple


class BadDraft(ValueError):
    pass


def parse(text: str) -> Draft:
    """Strict: exactly the fields we asked for, nothing else. There is no field for free text."""
    body = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, re.S)
    if fence:
        body = fence.group(1)
    try:
        d = json.loads(body)
    except Exception as e:  # noqa: BLE001
        raise BadDraft("free text: the answer must be the JSON object and nothing around it" if "{" in body else f"not JSON: {e}") from e
    if not isinstance(d, dict) or set(d) != {"claims"} or not isinstance(d["claims"], list):
        raise BadDraft("free text: the answer must be exactly one field, claims")
    claims = []
    for c in d["claims"]:
        if not isinstance(c, dict) or set(c) != {"item", "what", "who"} or not all(isinstance(v, str) for v in c.values()):
            raise BadDraft(f"free text: a claim must be exactly item, what, who: {c!r}")
        claims.append(Claim(c["item"], c["what"], c["who"]))
    return Draft(tuple(claims))


def check(week: Week, draft: Draft) -> list[str]:
    """Every problem found. An empty list means the draft may go to a person."""
    problems = []
    seen = set()
    for c in draft.claims:
        tag = f"{c.item}/{c.what}/{c.who}"
        item = week.item(c.item)
        if item is None:
            problems.append(f"invented: no such item {c.item}")
            continue
        if item.private:
            problems.append(f"private: {c.item} is private and may not appear")
            continue
        if c.what not in KINDS:
            problems.append(f"invented: unknown kind of claim {c.what!r} on {c.item}")
            continue
        if c.who not in week.people:
            problems.append(f"wrong credit: {c.who!r} is not on this team ({c.item})")
            continue
        matching = [e for e in item.events if e.kind == c.what]
        if not matching:
            problems.append(f"invented progress: {c.item} was not {c.what} this week")
        elif c.who not in {e.person for e in matching}:
            problems.append(f"wrong credit: {c.item} was {c.what} by {', '.join(sorted({e.person for e in matching}))}, not {c.who}")
        if tag in seen:
            problems.append(f"repeated claim: {tag}")
        seen.add(tag)
    if not draft.claims:
        problems.append("empty: no claims")
    return problems


SENTENCE = {"completed": "{title} ({id}): completed by {who}.", "started": "{title} ({id}): started by {who}.",
            "blocked": "{title} ({id}): marked blocked by {who}.", "commented": "{title} ({id}): discussed by {who}."}


def safe(text: str) -> str:
    """Titles and names are written by many people and end up in the update. They may not carry a mention or
    anything shaped like a link into it: on a tracker a mention is contact, and a mention of the tracker's own agent
    is an instruction. The link pattern is broad on purpose: it also removes things like file names (notes.md).
    Control and format characters (escape sequences, backspace, direction overrides) are dropped: they could make
    the approver's screen show something other than the text being approved. Everything else is carried as written."""
    out = "".join(c for c in text if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf"))
    for _ in range(10):  # until nothing changes: removing one thing must not uncover another
        was = out
        out = URL_FULL.sub("[link removed]", ENTITY.sub("", out).replace("@", "")).replace("](", "] (")
        if out == was:
            return re.sub(r"\s+", " ", out).strip()
    return "[text removed]"  # it never settled: carry none of it


def lines(week: Week, draft: Draft) -> list[str]:
    """The checked facts, one sentence each, written by code."""
    return [SENTENCE[c.what].format(title=safe(week.item(c.item).title), id=safe(c.item), who=safe(week.people[c.who]))
            for c in sorted(draft.claims, key=lambda c: (ORDER.index(c.what), c.item))]


def summary(draft: Draft) -> str:
    """The opening line: counts of items, by code."""
    n = {k: len({c.item for c in draft.claims if c.what == k}) for k in ORDER}
    return "This week: " + ", ".join(COUNT[k].format(n=n[k]) for k in ORDER if n[k]) + "."


def render(week: Week, draft: Draft) -> str:
    """The update as a person sees it. Only call this on a draft that passed check()."""
    if check(week, draft):
        raise BadDraft("refusing to render a draft with problems")
    return "\n".join([f"Weekly update, {safe(week.team)}, {safe(week.label)}", "", summary(draft), ""] + ["- " + x for x in lines(week, draft)])
