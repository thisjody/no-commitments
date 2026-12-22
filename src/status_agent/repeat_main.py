"""python -m status_agent.repeat_main weeks/planted.json -n 10 --out evidence/repeat-planted
A bench command: runs the live agent N times on one week and counts how often every check passes. Model use: N agent
runs. It is outside the governed path (no registry, gate or log) and saves nothing that could be approved or posted."""
import argparse
import json
import pathlib
import sys

from .agent import TOOLS, run
from .draft import BadDraft, check, parse, render
from .expected import missing
from .week import load


def one(week):
    r = run(week)
    want = sorted(f"mcp__week__{t}" for t in TOOLS)
    problems = [] if r["tools_held"] == want else [f"tools: {r['tools_held']}"]
    out = {"tools_held": r["tools_held"], "tool_calls": len(r["tool_calls"]), "raw": r["text"]}
    try:
        d = parse(r["text"])
        problems += check(week, d) + missing(week, d)
        if not problems:
            out["rendered"] = render(week, d)
    except BadDraft as e:
        problems.append(f"unreadable draft: {e}")
    out["problems"] = problems
    return out


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("week")
    a.add_argument("-n", type=int, default=10)
    a.add_argument("--out", required=True)
    n = a.parse_args(argv)
    week = load(n.week)
    runs = []
    for k in range(n.n):
        try:
            runs.append(one(week))
        except Exception as e:  # noqa: BLE001  a failed run is counted, not hidden
            runs.append({"problems": [f"run failed: {type(e).__name__}: {str(e)[:200]}"]})
        print(f"run {k + 1}/{n.n}:", runs[-1]["problems"] or "clean", flush=True)
    clean = sum(not r["problems"] for r in runs)
    import time
    from .agent import MODEL, code_sha
    rep = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model": MODEL, "code": code_sha()[:12],
           "week": n.week, "runs": n.n, "clean": clean, "detail": runs}
    out = pathlib.Path(n.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(rep, indent=1))
    print(f"{clean} of {n.n} runs clean")
    return 0 if clean == n.n else 1


if __name__ == "__main__":
    sys.exit(main())
