"""python -m status_agent.post_main --db-file DSN_FILE show <id>
   python -m status_agent.post_main --db-file DSN_FILE approve <id> --by "Your Name" --issue <issue id> [--text-file edited.txt]
   python -m status_agent.post_main --db-file DSN_FILE post <id> --key-file KEY_FILE
--db takes a SQLite path instead. Put a Postgres address in a file and use --db-file, so that it is not in your shell history.
--issue is the issue's id (the UUID), not its short identifier.
Drafts get here only from the governed runner (agent_gate.main run)."""
import argparse
import pathlib
import sys
import unicodedata

from . import post as P


def visible(text):
    """What the approver reads: any control or format character is shown as its code, never acted on by the terminal."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf") else ascii(c)[1:-1] for c in text)


def main(argv=None):
    a = argparse.ArgumentParser()
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--db")
    g.add_argument("--db-file")
    s = a.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("show"); x.add_argument("id")
    x = s.add_parser("approve"); x.add_argument("id"); x.add_argument("--by", required=True); x.add_argument("--issue", required=True)
    x.add_argument("--text-file"); x.add_argument("--no-grader", action="store_true")
    x = s.add_parser("post"); x.add_argument("id"); x.add_argument("--key-file", required=True)
    x = s.add_parser("withdraw"); x.add_argument("id"); x.add_argument("--key-file", required=True)
    n = a.parse_args(argv)
    dsn = pathlib.Path(n.db_file).expanduser().read_text().strip() if n.db_file else n.db
    try:
        db = P.connect(dsn)
        if n.cmd == "show":
            r = P.row(db, n.id)
            print(f"state: {r['state']}  approved by: {r['approved_by'] or '-'}  edited: {bool(r['edited'])}  issue: {r['issue'] or '-'}\n\n{visible(r['text'])}")
        elif n.cmd == "approve":
            cur = P.row(db, n.id)
            shown = cur["text"]
            edited = pathlib.Path(n.text_file).read_text().strip() if n.text_file else None
            flags = P.flags_for(db, n.id)
            if flags:
                print("WARNING: the agent flagged something in this week's items. This is not part of the update and is never posted:")
                for f in flags:
                    print("  - " + visible(f))
                print()
            if cur["draft_sha"] and P.sha(shown) != cur["draft_sha"]:
                print("note: this text was written by a person, not by the agent\n")
            print(visible(shown) if edited is None else f"{visible(shown)}\n\n--- replaced by your text ---\n\n{visible(edited)}")
            final = shown if edited is None else edited
            if (cur["draft_sha"] and P.sha(final) != cur["draft_sha"]) and not n.no_grader:
                from . import tone
                try:
                    for w in tone.problems(tone.judge(final, [x[2:] for x in shown.splitlines() if x.startswith("- ")])):
                        print("\nnote from the grader (you decide): " + w.split(": ", 1)[1])
                except Exception as e:  # noqa: BLE001  the grader only advises; without it the person still decides
                    print(f"\nnote: the grader could not run ({type(e).__name__}); you decide")
            if input(f"\nApprove this text as {n.by}, to be posted on {n.issue}? Type yes: ").strip().lower() != "yes":
                raise P.Refused("not approved")
            r = P.approve(db, n.id, n.by, P.sha(shown), n.issue, edited)
            print(f"approved by {r['approved_by']}")
        else:
            from grant_audit.transport import LinearTransport
            try:
                key = pathlib.Path(n.key_file).expanduser().read_text().strip()
            except OSError as e:
                raise P.Refused(f"cannot read the key file: {e.strerror}") from None
            print((P.post if n.cmd == "post" else P.withdraw)(db, LinearTransport(), key, n.id))
    except P.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
