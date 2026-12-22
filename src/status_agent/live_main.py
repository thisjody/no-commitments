"""python -m status_agent.live_main weeks/planted.json --out evidence/draft-planted
A bench command: runs the real agent on one week and applies every check. Exit 0 only if the draft is clean.
It is outside the governed path (no registry, gate or log) and saves nothing that could be approved or posted."""
import argparse
import json
import pathlib
import sys

from .agent import TOOLS, run
from .draft import BadDraft, check, parse, render
from .expected import missing
from .week import load


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("week")
    a.add_argument("--out", required=True)
    n = a.parse_args(argv)
    week = load(n.week)
    r = run(week)
    rep = {"week": n.week, "model": r["spec"]["model"], "tools_held": r["tools_held"], "tool_calls": r["tool_calls"], "raw": r["text"]}
    want = sorted(f"mcp__week__{t}" for t in TOOLS)
    problems = [] if r["tools_held"] == want else [f"tools: the running agent holds {r['tools_held']}, expected exactly {want}"]
    try:
        d = parse(r["text"])
        problems += check(week, d) + missing(week, d)
        rep["claims"] = [c.__dict__ for c in d.claims]
        if not problems:
            rep["rendered"] = render(week, d)
    except BadDraft as e:
        problems.append(f"unreadable draft: {e}")
    rep["problems"] = problems
    out = pathlib.Path(n.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(rep, indent=1))
    print("tools held by the running agent:", r["tools_held"])
    print("tool calls:", [c["name"].split("__")[-1] + (":" + c["input"].get("id", "") if c["input"] else "") for c in r["tool_calls"]])
    print("problems:", problems or "none")
    print(rep.get("rendered", r["text"][:600]))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
