"""python -m grant_audit.sweep_main --schema schema.graphql --subject-file ~/.secrets/linear-comments-key --out evidence/sweep"""
import argparse
import json
import pathlib
import time

from .report import KEY
from .sdl import parse
from .sweep import sweep


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--schema", required=True)
    a.add_argument("--subject-file", required=True)
    a.add_argument("--out", required=True)
    n = a.parse_args(argv)
    schema = parse(pathlib.Path(n.schema).expanduser().read_text())
    rep = sweep(schema, pathlib.Path(n.subject_file).expanduser().read_text().strip(), pause=lambda: time.sleep(0.2))
    text = json.dumps(rep, indent=1, default=str)
    if KEY.search(text):
        raise SystemExit("a key reached the report; nothing written")
    out = pathlib.Path(n.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(text)
    print(f"write calls in the schema: {rep['total_write_calls']}; tried: {rep['tried']}; never tried (account or workspace level): {len(rep['skipped_unsafe'])}")
    print(f"refused on permission: {rep['refused']}")
    print(f"went through: {rep['went_through']}")
    print(f"not refused on permission ({len(rep['not_refused_on_permission'])}):")
    for r in rep["rows"]:
        if r["verdict"] == "NOT REFUSED ON PERMISSION":
            print("  ", r["call"], "|", "; ".join(r["tracker_said"])[:110])


if __name__ == "__main__":
    main()
