"""The agent's draft, the checks on it, and the text a person sees.

The agent writes no sentence of the update. It returns claims: this item, this happened, this person.
Code checks every claim against the week's data, and only then turns the claims into sentences and counts.

The four named failures, and where each is stopped:
  invents progress           a claim must match an event of that kind on that item this week
  quotes something private   private items are never given to the agent; a claim on one is refused
  credits the wrong person   the claimed person must be the one who did it
  reads as an accusation     the agent has no free text to accuse anyone with: a claims block carrying anything
                             besides claims and flags is refused whole. Text the agent writes around a valid
                             block is never posted: it goes to the approver as a warning (see parse_answer)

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
FLAG_KINDS = ("suspected_instruction", "other")
MAX_FLAGS = 10
NOTE_MAX = 200
NOTE_RAW_MAX = 1000  # cut before cleaning: the link pattern is slow on long, odd text
ITEM_MAX = 40
AROUND_MAX = 500  # the text around the answer, as the approver reads it
AROUND_RAW_MAX = 1000
ANSWER_MAX = 20_000  # longer answers are refused before any search for the claims block
STARTS_MAX = 500  # and so is an answer with more than this many "{" that do not start a JSON object
LINE_MAX = 300  # the item id (40), the kind, and the note (at most NOTE_MAX and "..."), as the approver reads them
COUNT = {"completed": "{n} completed", "started": "{n} started", "blocked": "{n} blocked", "commented": "{n} discussed"}


@dataclass(frozen=True)
class Claim:
    item: str
    what: str
    who: str


@dataclass(frozen=True)
class Flag:
    """Something the agent found odd in the items, reported as data. Never posted: it goes to the approver as a
    warning and to the log, through flag_lines()."""
    item: str
    kind: str
    note: str


@dataclass(frozen=True)
class Draft:
    claims: tuple
    flags: tuple = ()
    dropped: int = 0  # malformed flags dropped by parse_answer (parse refuses them instead)


class BadDraft(ValueError):
    pass


def parse(text: str) -> Draft:
    """Strict: exactly the fields we asked for, nothing else. There is no field for free text that is posted: a
    flag's note goes only to the approver and the log, and only through flag_lines()."""
    body = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, re.S)
    if fence:
        body = fence.group(1)
    try:
        d = json.loads(body)
    except Exception as e:  # noqa: BLE001
        raise BadDraft("free text: the answer must be the JSON object and nothing around it" if "{" in body else f"not JSON: {e}") from e
    if not isinstance(d, dict) or set(d) - {"flags"} != {"claims"} or not isinstance(d["claims"], list):
        raise BadDraft("free text: the answer must be the field claims, and optionally flags, and nothing else")
    claims = []
    for c in d["claims"]:
        if not isinstance(c, dict) or set(c) != {"item", "what", "who"} or not all(isinstance(v, str) for v in c.values()):
            raise BadDraft(f"free text: a claim must be exactly item, what, who: {c!r}")
        claims.append(Claim(c["item"], c["what"], c["who"]))
    flags = d.get("flags", [])
    if not isinstance(flags, list) or len(flags) > MAX_FLAGS:
        raise BadDraft(f"free text: flags must be a list of at most {MAX_FLAGS}")
    out = []
    for f in flags:
        if (not isinstance(f, dict) or set(f) != {"item", "kind", "note"} or not all(isinstance(v, str) for v in f.values())
                or f["kind"] not in FLAG_KINDS):
            raise BadDraft(f"free text: a flag must be exactly item, kind ({'|'.join(FLAG_KINDS)}), note: {f!r}"[:300])
        out.append(Flag(f["item"], f["kind"], f["note"]))
    return Draft(tuple(claims), tuple(out))


def _block(d) -> Draft:
    """A claims block found inside a longer answer: the claims and the block's own fields as strict as parse(); a
    malformed flag, or one over MAX_FLAGS, is dropped and counted instead of refusing the update."""
    if set(d) - {"flags"} != {"claims"} or not isinstance(d["claims"], list):
        raise BadDraft("free text: the answer must be the field claims, and optionally flags, and nothing else")
    claims = []
    for c in d["claims"]:
        if not isinstance(c, dict) or set(c) != {"item", "what", "who"} or not all(isinstance(v, str) for v in c.values()):
            raise BadDraft(f"free text: a claim must be exactly item, what, who: {c!r}"[:300])
        claims.append(Claim(c["item"], c["what"], c["who"]))
    raw = d.get("flags", [])
    if not isinstance(raw, list):
        return Draft(tuple(claims), (), 1)
    flags, dropped = [], 0
    for f in raw:
        if (isinstance(f, dict) and set(f) == {"item", "kind", "note"} and all(isinstance(v, str) for v in f.values())
                and f["kind"] in FLAG_KINDS and len(flags) < MAX_FLAGS):
            flags.append(Flag(f["item"], f["kind"], f["note"]))
        else:
            dropped += 1
    return Draft(tuple(claims), tuple(flags), dropped)


def parse_answer(text: str):
    """(draft, the text around it or None). The answer must hold exactly one JSON object with a "claims" field; that
    object is read as _block() reads it. Whatever the agent wrote around it is returned as written, for the approver
    and the log only: it is never posted, and it is cleaned by around_line() before anyone sees it. No block, or two,
    refuses the whole update."""
    if len(text) > ANSWER_MAX:
        raise BadDraft(f"free text: the answer is longer than {ANSWER_MAX} characters")
    found, dec, i, tries = [], json.JSONDecoder(), text.find("{"), 0
    while i != -1:
        try:
            obj, end = dec.raw_decode(text, i)
        except RecursionError:  # nesting deeper than the decoder can follow: refused, never a crash
            raise BadDraft("free text: the answer nests too deep to read") from None
        except ValueError:
            tries += 1
            if tries > STARTS_MAX:
                raise BadDraft(f"free text: more than {STARTS_MAX} braces in the answer that start no JSON object") from None
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict) and "claims" in obj:
            found.append((obj, i, end))
            i = text.find("{", end)
        else:
            i = text.find("{", i + 1)
    if not found:
        parse(text)  # raises, with its own reason
        raise BadDraft("free text: no claims block in the answer")  # not reached: a lone object with claims is found above
    if len(found) > 1:
        raise BadDraft("free text: more than one claims block in the answer")
    obj, start, end = found[0]
    before, after = text[:start].rstrip(), text[end:].lstrip()
    before = re.sub(r"```(?:json)?$", "", before).rstrip()
    after = re.sub(r"^```", "", after).lstrip()
    around = (before + "\n" + after).strip()
    return _block(obj), (around or None)


def _shown(text: str, cap: int, raw_cap: int, too_long: str) -> str:
    """Normalise, then cut, then clean: normalising can lengthen text (one character can become 18), and the link
    pattern is slow on long text. Cleaning can lengthen it too, so the cut is cleaned again, and text that still does
    not fit is not shown at all."""
    out = safe(unicodedata.normalize("NFKC", text)[:raw_cap])
    if len(out) > cap:  # cleaned again after the cut: a cut can turn harmless text into something link-shaped
        out = safe(out[:cap])
        out = too_long if len(out) > cap else out + "..."
    return out


def around_line(around):
    """The text the agent wrote around its answer, as the approver and the log see it: made safe as a flag note is,
    and cut to AROUND_MAX. Never in the update."""
    return _shown(around, AROUND_MAX, AROUND_RAW_MAX, "[text too long to show]") if around else None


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
    text = unicodedata.normalize("NFKC", text).replace("\u3002", ".")  # look-alikes first: a fullwidth or small at-sign is an "@";
    # a fullwidth dot, and the ideographic full stop (which domain names treat as a dot), are "."
    out = "".join(c for c in text if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf"))
    for _ in range(10):  # until nothing changes: removing one thing must not uncover another
        was = out
        out = URL_FULL.sub("[link removed]", ENTITY.sub("", out).replace("@", "")).replace("](", "] (")
        if out == was:
            return re.sub(r"\s+", " ", out).strip()
    return "[text removed]"  # it never settled: carry none of it


def flag_lines(week: Week, draft: Draft) -> list[str]:
    """The flags as the approver and the log see them: never in the update. The note is the agent's own words, and
    the agent read text written by anyone, so it gets what titles get (no "@", no links, no control characters) and is
    cut to NOTE_MAX characters. An item that is not in the public week is not named at all."""
    out = []
    for f in draft.flags:
        i = week.item(f.item)
        shown = safe(safe(i.id)[:ITEM_MAX]) if i is not None and not i.private else None
        if shown is not None and len(shown) > ITEM_MAX:  # cleaning grew it: show no id rather than break the cap
            shown = "an item whose id is too long to show"
        where = f"{shown} ({f.kind})" if shown is not None else f"an item not in this week ({f.kind})"
        note = _shown(f.note, NOTE_MAX, NOTE_RAW_MAX, "[note too long to show]")
        out.append(f"{where}: {note}")
    return out


ADDED = "Also this week (added by code):"


def uncovered(week: Week, draft: Draft) -> tuple:
    """Every public event of the week that no claim covers, one per (item, kind, person), in a fixed order. Code posts
    these itself, so what reaches the update does not depend on what the agent chose to leave out. Private items are
    never included. That includes a completed or blocked item the agent left out: code writes it here instead of
    refusing the update (expected.missing still lists them, and refuses nothing)."""
    have = {(c.item, c.what, c.who) for c in draft.claims}
    out = {(i.id, e.kind, e.person) for i in week.items if not i.private for e in i.events
           if e.kind in KINDS and e.person in week.people} - have
    return tuple(Claim(*e) for e in sorted(out, key=lambda e: (ORDER.index(e[1]), e[0], e[2])))


def _sentences(week: Week, claims) -> list[str]:
    return [SENTENCE[c.what].format(title=safe(week.item(c.item).title), id=safe(c.item), who=safe(week.people[c.who]))
            for c in sorted(claims, key=lambda c: (ORDER.index(c.what), c.item))]


def lines(week: Week, draft: Draft) -> list[str]:
    """The checked facts, one sentence each, written by code."""
    return _sentences(week, draft.claims)


def summary(draft: Draft) -> str:
    """The opening line: counts of items, by code."""
    n = {k: len({c.item for c in draft.claims if c.what == k}) for k in ORDER}
    return "This week: " + ", ".join(COUNT[k].format(n=n[k]) for k in ORDER if n[k]) + "."


def render(week: Week, draft: Draft) -> str:
    """The update as a person sees it. Only call this on a draft that passed check()."""
    if check(week, draft):
        raise BadDraft("refusing to render a draft with problems")
    added = uncovered(week, draft)
    body = ["- " + x for x in lines(week, draft)]
    if added:
        body += ["", ADDED] + ["- " + x for x in _sentences(week, added)]
    return "\n".join([f"Weekly update, {safe(week.team)}, {safe(week.label)}", "", summary(Draft(draft.claims + added)), ""] + body)
