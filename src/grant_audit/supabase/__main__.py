"""python -m grant_audit.supabase --env-file FILE --out evidence/supabase-local [--safe] [--venue "local stack"]
Plants the fixtures (or their safe versions), runs every can-it-cause probe and then the census on the same fixtures,
removes what it made,
and writes <out>.json (with the census) and <out>.md. FILE is the KEY=VALUE file `supabase status -o env` writes;
its keys and DSN never reach the output. Exit 0 when nothing was broken and the project was left as found."""
import argparse
import json
import pathlib
import sys

from .census import census
from .report import assert_clean, markdown, scrub, summarize
from .runner import audit
from .transport import SupabaseTransport


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--env-file", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--safe", action="store_true", help="the safe (invoker) versions of the same paths")
    a.add_argument("--venue", default="local stack")
    a.add_argument("--anon-key", choices=("legacy", "publishable"), default="legacy", help="which key is S1")
    n = a.parse_args(argv)
    t = SupabaseTransport.from_env_file(n.env_file, anon=n.anon_key)
    rep = audit(t, t.creds(), planted=not n.safe, venue=n.venue, census=census)
    out = pathlib.Path(n.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    secrets = t.secret_values()
    refs = t.project_refs()
    rep["s1_key"] = n.anon_key
    out.with_suffix(".json").write_text(assert_clean(scrub(json.dumps(rep, indent=1, default=str), refs), secrets))
    out.with_suffix(".md").write_text(assert_clean(scrub(markdown(rep), refs), secrets))
    s = summarize(rep)
    print(f"can cause: {len(s['can_cause'])}; broken: {len(s['broken'])}; left as found: {rep['left_as_found']}")
    return 0 if not s["broken"] and rep["left_as_found"] else 1


if __name__ == "__main__":
    sys.exit(main())
