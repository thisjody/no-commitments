# Running no-commitments

The commands behind the results in [README.md](README.md). What was checked, and what was not: [VERIFICATION.md](VERIFICATION.md).

The commands below write to `evidence/` as printed. Give `--out` another path if you want to keep the committed files to compare against.

## 1. The key proof

```
uv run python -m grant_audit --team TEAM \
  --subject-file SUBJECT_KEY_FILE --control-file CONTROL_KEY_FILE --out evidence/key-audit
# the sweep sends each write call with made-up ids: with a key that is NOT refused, a call needing only a name could create something
uv run python -m grant_audit.sweep_main --schema schema.graphql --subject-file SUBJECT_KEY_FILE --out evidence/key-sweep
```

The first exits 0 only if the rule holds for the subject key (for this key it exits 1). Its report says "Write calls probed: 14 of about 351": the 17 direct changes use 12 distinct write calls, and the 14 counts every probe the run made, the comment probes included. The sweep needs Linear's published schema: `packages/sdk/src/schema.graphql` in github.com/linear/linear. No commit of that file is pinned here; the schema changes over time, so your counts may differ. A copy fetched on 2026-12-27 gave the same counts as `key-sweep.json`. Use a scratch workspace with nothing real in it.

## The same test on Supabase (local stack)

The audit needs a local stack started with the Supabase CLI, with this repo's two edge functions in it.
These are the steps the evidence runs used:

```
# in a Supabase CLI project directory (the one holding the `supabase/` folder)
mkdir -p supabase/functions
cp -r PATH_TO_THIS_REPO/src/grant_audit/supabase/functions/ga-cc-* supabase/functions/
supabase start -x vector,logflare,studio,imgproxy     # the runs left these four services out
supabase status -o env | grep = > FILE                 # FILE holds the stack's keys: keep it private

# then, in this repo
uv run --extra supabase python -m grant_audit.supabase --env-file FILE --out evidence/supabase-local
uv run --extra supabase python -m grant_audit.supabase --env-file FILE --safe --out evidence/supabase-local-safe
uv run --extra supabase python -m grant_audit.supabase --env-file FILE --anon-key publishable --out evidence/supabase-local-publishable
supabase stop
```

## 2. Bench commands for the status-update agent

Two bench commands call the model outside the controls below, print a result, write it to `--out`, and save nothing that could be approved or posted:

```
uv run --extra agent python -m status_agent.live_main weeks/planted.json --out OUT          # one run, every check applied
uv run --extra agent python -m status_agent.repeat_main weeks/planted.json -n 10 --out OUT  # N runs, counted
```

## 3. The controls

```
# put the Postgres address in a file, to keep it out of your shell history
uv run --extra agent --extra db python -m agent_gate.main --db-file DSN_FILE register \
    --owner "Your Name" --approver "Your Name" --weeks weeks/clean.json weeks/planted.json --repeats 3
uv run --extra agent --extra db python -m agent_gate.main --db-file DSN_FILE gate --out evidence/gate
uv run --extra agent --extra db python -m agent_gate.main --db-file DSN_FILE run weeks/clean.json
uv run --extra agent --extra db python -m status_agent.post_main --db-file DSN_FILE approve <update id> --by "Your Name" --issue <issue id>
uv run --extra db python -m status_agent.post_main --db-file DSN_FILE post <update id> --key-file KEY_FILE
uv run --extra db python -m agent_gate.main --db-file DSN_FILE tally --minutes 20
```

To try it without Postgres, use `--db some.db` in place of `--db-file DSN_FILE` everywhere. The agent needs Claude credentials in the environment (`ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, or a Claude Code login). `run-linear` reads a real week in place of a file (see `agent_gate/main.py`). Nothing here makes the issue to post on: create a scratch issue yourself. `--issue` takes its `id` as Linear's API returns it (a UUID, for example from `issueCreate`), not its short identifier such as `DES-12`. An approval that never reached the tracker (say, on the wrong issue) is undone with `post_main withdraw <update id> --key-file KEY_FILE`, which makes it a draft again. `run` prints the draft's `update_id`; `approve` shows the exact text and asks you to type yes; `post_main show <update id>` prints a draft, and `agent_gate.main rebuild <run id>` rebuilds a run from its log.

The third tool, on Postgres: `uv run --extra db python -m agent_gate.pg_main --db-file DSN_FILE --agent-password-file PW_FILE --out evidence/pg-grant` makes the role and the view and runs the check. Then give `--agent-password-file PW_FILE` to `register`, `gate` and `run` alike, before the subcommand (`agent_gate.main --db-file DSN_FILE --agent-password-file PW_FILE gate ...`).

## Two warnings

- Temporary-object rights. By default `pg_main` leaves them alone (the default since 2026-12-27): the agent's role can make temporary tables and functions, and the check lists both as allowed. It still prints "reads one view and nothing else", because without `--revoke-temp` the catalog part of the check leaves temporary-object rights out. One of those rows, "make a function to read rows the view hides", is the classic way round a view: a cheap function that reports every row it is shown. The probe only makes the function; it does not try to read hidden rows with it. The view is created as a security-barrier view (a test checks the option is set), which is Postgres's guard against such a function; that this guard holds against it was not tested here. `pg_main --revoke-temp` closes both rows: it takes temporary-object rights from PUBLIC on the whole database, so every role loses them, the agent's included. `pg_main --db-file DSN_FILE --restore-temp` grants them back to PUBLIC (Postgres's default), even if PUBLIC did not hold them before; run it only if `--revoke-temp` said it took them. The role-check evidence (`pg-grant.json`, `role-check-hosted.json`) was made on 2026-12-27 without `--revoke-temp`, so both show `temp_locked: false`. Locally both rows were allowed. On the hosted project both were refused, only because PUBLIC's right there was taken by the 2026-12-22 setup, under the old default, and had not been given back when that evidence was made (2026-12-27).
- `agent_gate.e2e_live` wipes the agent's rows and every gate pass in the schema it runs in (default `e2e_scratch`) and also runs that setup (it takes `--revoke-temp` too). Point both at a database you can afford to change.

## Tests

Tests: `uv run --extra dev --extra agent --extra db pytest -q`. With `GA_PG_DSN` set to a Postgres address, the same tests and more run on Postgres, each in its own scratch schema; to keep the address in a file, `GA_PG_DSN="$(cat DSN_FILE)" uv run --extra dev --extra agent --extra db pytest -q`. The counts for each tested commit are in VERIFICATION.md.

## What produced the evidence

The evidence was produced by: `grant_audit`, `grant_audit.sweep_main`, `grant_audit.supabase`, `status_agent.post_live`, `status_agent.repeat_main`, `status_agent.tone_main`, `status_agent.linear_live`, `agent_gate.pg_main`, `agent_gate.e2e_live --red --linear-week` (`e2e-hosted.json` without `--linear-week`). `linear-week-own-update.json` was made by a one-off script on the build machine that calls this repo's registry, gate, run, approve, post and week-read code; the script is not in this repo.
