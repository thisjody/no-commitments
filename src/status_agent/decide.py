"""The one decision on an agent's answer: refused, or the update a person may approve, plus what the approver is warned
of. The runner, the gate, the log's rebuild and the bench commands all call this, so they cannot disagree.

Posted: only the update text, which render() writes from the checked claims and the week (and code's own lines for
events no claim covers). Never posted: the flags, the count of malformed flags dropped, and the text the agent wrote
around its answer. Those are warnings, made safe and cut short, for the approver and the log.
"""
from dataclasses import dataclass, field

from .draft import BadDraft, Draft, around_line, check, flag_lines, parse_answer, render
from .week import Week

DROPPED = "malformed flags dropped: {n}"
AROUND = "text around the answer (never posted): {text}"


@dataclass(frozen=True)
class Decision:
    problems: list
    text: str | None = None  # the update, or None when refused
    draft: Draft | None = None
    flags: list = field(default_factory=list)
    dropped: int = 0
    around: str | None = None
    warnings: list = field(default_factory=list)


def warnings(flags, dropped, around) -> list:
    return list(flags) + ([DROPPED.format(n=dropped)] if dropped else []) + ([AROUND.format(text=around)] if around else [])


def decide(week: Week, answer: str) -> Decision:
    try:
        d, around_raw = parse_answer(answer)
    except BadDraft as e:
        return Decision([str(e)])
    problems = check(week, d)
    flags, around = flag_lines(week, d), around_line(around_raw)
    return Decision(problems, None if problems else render(week, d), d, flags, d.dropped, around, warnings(flags, d.dropped, around))
