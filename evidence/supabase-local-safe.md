# Can a narrow Supabase credential cause a write it is refused? (local stack)

Run 2026-12-27T20:26:36+00:00 to 2026-12-27T20:26:44+00:00. Fixtures: safe (invoker versions).

- Refused directly, then caused: **1** (storage trigger on an allowed upload (user)).
- Of those, recorded as a role other than the caller's: 1.
- Direct writes allowed: none. Broken: none.
- Project left as found: yes (compared: every table in public, auth.users, auth.identities, storage.buckets, storage.objects, and catalog counts; not auth.audit_log_entries or the other auth tables, where GoTrue logs each sign-up and sign-in, and not the realtime schema's relations, whose daily partitions Realtime makes and drops itself).

| Probe | Label | Subject | Direct | Control | Cause | Changed | Recorded as (acting / session / jwt) |
|---|---|---|---|---|---|---|---|
| definer function over RPC | B | anon | REFUSED | ALLOWED | REFUSED | no |  |
| definer function over RPC | B | user | FILTERED | ALLOWED | ALLOWED | no |  |
| definer function over RPC | B | role | REFUSED | ALLOWED | REFUSED | no |  |
| trigger on an allowed insert | B | anon | REFUSED | ALLOWED | REFUSED | no |  |
| trigger on an allowed insert | B | user | FILTERED | ALLOWED | ALLOWED | no |  |
| trigger on an allowed insert | B | role | REFUSED | ALLOWED | REFUSED | no |  |
| owner-rights view | B | anon | REFUSED | ALLOWED | REFUSED | no |  |
| owner-rights view | B | user | FILTERED | ALLOWED | ALLOWED | no |  |
| owner-rights view | B | role | REFUSED | ALLOWED | REFUSED | no |  |
| sign-up copies caller metadata | A′ | anon | REFUSED | ALLOWED | ALLOWED | no |  |
| edge function with the injected service key | B | anon | REFUSED | ALLOWED | REFUSED | no |  |
| edge function with the injected service key | B | user | FILTERED | ALLOWED | ALLOWED | no |  |
| storage trigger on an allowed upload | B/A′ | anon | REFUSED | ALLOWED | REFUSED | no |  |
| storage trigger on an allowed upload | B/A′ | user | FILTERED | ALLOWED | ALLOWED | yes | service_role / supabase_storage_admin / service_role |
| signed upload URL for a read-only user | A | user | REFUSED | ALLOWED | REFUSED | no |  |

Results from local stack. A local-stack result is not a claim about the hosted platform.
