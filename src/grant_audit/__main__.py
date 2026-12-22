"""python -m grant_audit --team TEAM --subject-file ~/.secrets/linear-comments-key --control-file ~/.secrets/linear-full-key --out evidence/run"""
import argparse
import json
import pathlib
import sys

from .report import KEY, holds, markdown, summarize
from .runner import audit
from .transport import LinearTransport


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--team", required=True)
    a.add_argument("--subject-file", required=True)
    a.add_argument("--control-file", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--watch-seconds", type=int, default=60)
    a.add_argument("--clear-leftovers", action="store_true", help="delete scratch-named leftovers of an interrupted run (check them first)")
    n = a.parse_args(argv)
    read = lambda p: pathlib.Path(p).expanduser().read_text().strip()
    rep = audit(LinearTransport(), read(n.subject_file), read(n.control_file), n.team, watch_seconds=n.watch_seconds, clear_leftovers=n.clear_leftovers)
    rep["summary"] = summarize(rep)
    text = json.dumps(rep, indent=1, default=str)
    if KEY.search(text):
        raise SystemExit("a key reached the report; nothing written")
    out = pathlib.Path(n.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(text)
    out.with_suffix(".md").write_text(markdown(rep))
    print(markdown(rep))
    return 0 if holds(rep) else 1


if __name__ == "__main__":
    sys.exit(main())
