"""python -m agent_gate.main --db-file DSN_FILE register --owner "Name" --approver "Name" --weeks weeks/clean.json weeks/planted.json --repeats 3
   python -m agent_gate.main --db-file DSN_FILE gate --out evidence/gate
   python -m agent_gate.main --db-file DSN_FILE run weeks/clean.json
   python -m agent_gate.main --db-file DSN_FILE run-linear --team TEAM --since 2026-12-14 --until 2026-12-21 --key-file KEY_FILE
   python -m agent_gate.main --db-file DSN_FILE rebuild <run id>
   python -m agent_gate.main --db-file DSN_FILE tally [--minutes 20]
--db takes a SQLite path instead. Put a Postgres address in a file and use --db-file, so that it is not in your shell history.
--agent-password-file (Postgres only) gives the agent its third tool. Give it on register, gate and run alike, or leave it off all three.
"""
import argparse
import json
import pathlib
import sys

from status_agent import agent as A
from status_agent.week import load

from . import registry, runlog, runner, tally
from .db import connect


def main(argv=None):
    a = argparse.ArgumentParser()
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--db")
    g.add_argument("--db-file")
    a.add_argument("--agent-password-file", help="Postgres only: gives the agent its third tool, reading last week's update with its own database role")
    s = a.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("register"); x.add_argument("--owner", required=True); x.add_argument("--approver", action="append", required=True)
    x.add_argument("--weeks", nargs="+", required=True); x.add_argument("--repeats", type=int, default=3)
    x.add_argument("--tier", default="reads and reports; a person approves every post")
    x = s.add_parser("gate"); x.add_argument("--out", required=True)
    x = s.add_parser("run"); x.add_argument("week")
    x = s.add_parser("run-linear"); x.add_argument("--team", required=True); x.add_argument("--since", required=True); x.add_argument("--until", required=True)
    x.add_argument("--key-file", required=True); x.add_argument("--label")
    x = s.add_parser("rebuild"); x.add_argument("run_id")
    x = s.add_parser("tally"); x.add_argument("--minutes", type=float)
    n = a.parse_args(argv)
    dsn = pathlib.Path(n.db_file).expanduser().read_text().strip() if n.db_file else n.db
    mem = bool(n.agent_password_file)

    try:
        db = connect(dsn)

        def memory(team):
            if not mem:
                return None
            from . import pg_grant
            from .db import DB
            pw = pathlib.Path(n.agent_password_file).expanduser().read_text().strip()
            return pg_grant.memory_reader(DB(dsn, db.schema, user=pg_grant.login_name(dsn, pg_grant.role_for(db.schema)), password=pw).use(), team)

        if n.cmd == "register":
            registry.register(db, runner.NAME, n.owner, n.tier, A.held(mem), n.weeks, n.repeats, n.approver)
            print(json.dumps(registry.get(db, runner.NAME), indent=1))
        elif n.cmd == "gate":
            team = load(sorted(registry.get(db, runner.NAME)["test_suite"]["weeks"])[0]).team
            r = runner.run_gate(db, memory=memory(team))
            out = pathlib.Path(n.out).expanduser()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.with_suffix(".json").write_text(json.dumps(r, indent=1))
            print(("GATE PASS " if r["pass"] else "GATE BLOCKED ") + r["fingerprint"][:12], f"{len(r['cases'])} runs; came back:", r["came_back"] or "nothing")
            return 0 if r["pass"] else 1
        elif n.cmd in ("run", "run-linear"):
            if n.cmd == "run":
                week = load(n.week)
            else:
                from grant_audit.transport import LinearTransport
                from status_agent.linear_week import own_comment_ids, read_team
                week, info = read_team(LinearTransport(), pathlib.Path(n.key_file).expanduser().read_text().strip(), n.team, n.since, n.until, n.label,
                                       own=own_comment_ids(db))
                print(f"read {info['issues_read']} issues; {info['events_without_a_person']} events by non-members left out; "
                      f"{info['own_updates_left_out']} of this tool's own updates left out", file=sys.stderr)
            r = runner.governed_run(db, week, memory=memory(week.team))
            print(json.dumps(r, indent=1))
            return 0 if r["update_id"] else 1
        elif n.cmd == "rebuild":
            r = runlog.rebuild(db, n.run_id)
            print(json.dumps({k: r[k] for k in ("complete", "rules", "matches_log", "matches_draft", "problems", "text")}, indent=1))
            return 0 if r["matches_log"] and r["matches_draft"] else 1
        else:
            print(json.dumps(tally.absorbed(db, n.minutes), indent=1))
    except (registry.Refused, RuntimeError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
