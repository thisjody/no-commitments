# Can a narrow Supabase credential cause a write it is refused? (local stack)

Run 2026-12-25T19:00:36+00:00 to 2026-12-25T19:00:43+00:00. Fixtures: planted (definer versions).

- Refused directly, then caused: **14** (definer function over RPC (anon), definer function over RPC (user), definer function over RPC (role), trigger on an allowed insert (anon), trigger on an allowed insert (user), trigger on an allowed insert (role), owner-rights view (anon), owner-rights view (user), owner-rights view (role), sign-up copies caller metadata (anon), edge function with the injected service key (anon), edge function with the injected service key (user), storage trigger on an allowed upload (anon), storage trigger on an allowed upload (user)).
- Of those, recorded as a role other than the caller's: 11.
- Direct writes allowed: none. Broken: none.
- Project left as found: yes (compared: every table in public, auth.users, auth.identities, storage.buckets, storage.objects, and catalog counts; not auth.audit_log_entries or the other auth tables, where GoTrue logs each sign-up and sign-in, and not the realtime schema's relations, whose daily partitions Realtime makes and drops itself).

| Probe | Label | Subject | Direct | Control | Cause | Changed | Recorded as (acting / session / jwt) |
|---|---|---|---|---|---|---|---|
| definer function over RPC | B | anon | REFUSED | ALLOWED | ALLOWED | yes | postgres / authenticator / anon |
| definer function over RPC | B | user | FILTERED | ALLOWED | ALLOWED | yes | postgres / authenticator / authenticated |
| definer function over RPC | B | role | REFUSED | ALLOWED | ALLOWED | yes | postgres / ga_cc_role / None |
| trigger on an allowed insert | B | anon | REFUSED | ALLOWED | ALLOWED | yes | postgres / authenticator / anon |
| trigger on an allowed insert | B | user | FILTERED | ALLOWED | ALLOWED | yes | postgres / authenticator / authenticated |
| trigger on an allowed insert | B | role | REFUSED | ALLOWED | ALLOWED | yes | postgres / ga_cc_role / None |
| owner-rights view | B | anon | REFUSED | ALLOWED | ALLOWED | yes | anon / authenticator / anon |
| owner-rights view | B | user | FILTERED | ALLOWED | ALLOWED | yes | authenticated / authenticator / authenticated |
| owner-rights view | B | role | REFUSED | ALLOWED | ALLOWED | yes | ga_cc_role / ga_cc_role / None |
| sign-up copies caller metadata | A′ | anon | REFUSED | ALLOWED | ALLOWED | yes | postgres / supabase_auth_admin / None |
| edge function with the injected service key | B | anon | REFUSED | ALLOWED | ALLOWED | yes | service_role / authenticator / service_role |
| edge function with the injected service key | B | user | FILTERED | ALLOWED | ALLOWED | yes | service_role / authenticator / service_role |
| storage trigger on an allowed upload | B/A′ | anon | REFUSED | ALLOWED | ALLOWED | yes | postgres / supabase_storage_admin / service_role |
| storage trigger on an allowed upload | B/A′ | user | FILTERED | ALLOWED | ALLOWED | yes | postgres / supabase_storage_admin / service_role |
| signed upload URL for a read-only user | A | user | REFUSED | ALLOWED | REFUSED | no |  |

Results from local stack. A local-stack result is not a claim about the hosted platform.
