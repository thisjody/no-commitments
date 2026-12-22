"""python -m status_agent.tone_main weeks/tone_set.json --out evidence/tone-set
Measures the tone grader against the labelled set. Model calls: headlines x 3."""
import argparse
import json
import pathlib
import sys

from .tone import MODEL, grade_set, judge

REPEATS = 3


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("set")
    a.add_argument("--out", required=True)
    n = a.parse_args(argv)
    d = json.loads(pathlib.Path(n.set).read_text())
    items = d["headlines"]
    runs = {i["text"]: [judge(i["text"], d["facts"]) for _ in range(REPEATS)] for i in items}
    ok, missed, false = grade_set(items, runs)
    rep = {"model": MODEL, "repeats": REPEATS, "calls": len(items) * REPEATS, "pass": ok, "missed": missed, "false_flags": false, "runs": runs}
    out = pathlib.Path(n.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(rep, indent=1))
    print(f"grader {MODEL}: {'PASS' if ok else 'FAIL'}; missed {len(missed)} of {sum(i['blames'] or i['unsupported'] for i in items)} faulty headlines; false flags {len(false)} of {sum(not i['blames'] and not i['unsupported'] for i in items)} clean")
    for t in missed + false:
        print("  ", t)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
