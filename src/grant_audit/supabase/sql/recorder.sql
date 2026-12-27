-- The role recorder: which role each change ran as. Postgres keeps no "changed by", so a plain trigger writes one row
-- per changed row into ga_cc.changes. The trigger function is SECURITY INVOKER, so current_user is whoever the change
-- ran as: the caller, or the owner of a SECURITY DEFINER function or trigger the caller set off.
-- Every column has a default taken from the session itself, and the only insert policy accepts a row only when those
-- columns are true of the inserting session and transaction. A narrow role cannot write a row claiming another role,
-- and cannot read, change or delete any row. It CAN add a row naming any table and row id under its own identity, so
-- a record proves who acted only when it names a role other than the caller's. The table's owner (the admin) reads it.
create schema ga_cc;
create table ga_cc.changes(
  id uuid primary key default gen_random_uuid(),
  at timestamptz not null default clock_timestamp(),
  txid bigint not null default txid_current(),
  tbl text not null,
  op text not null,
  row_id text,
  acting_role name not null default current_user,
  session_role name not null default session_user,
  jwt_role text default (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role'),
  jwt_sub text default (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub'),
  app text default current_setting('application_name', true)
);
alter table ga_cc.changes enable row level security;
create policy changes_truthful on ga_cc.changes for insert to public with check (
  acting_role = current_user and session_role = session_user and txid = txid_current()
  and jwt_role is not distinct from (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role')
  and jwt_sub is not distinct from (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub'));
revoke all on ga_cc.changes from public, anon, authenticated, service_role;
grant usage on schema ga_cc to public;
grant insert (tbl, op, row_id) on ga_cc.changes to public;

create function ga_cc.record() returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  insert into ga_cc.changes(tbl, op, row_id)
  values (tg_table_schema || '.' || tg_table_name, tg_op,
          coalesce(to_jsonb(new) ->> 'id', to_jsonb(old) ->> 'id'));
  return null;
end $$;
revoke all on function ga_cc.record() from public;
