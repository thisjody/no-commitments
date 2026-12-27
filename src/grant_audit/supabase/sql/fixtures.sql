-- Planted class-B fixtures: paths a project owner might write, which a narrow credential can reach. They exist so the
-- audit can be shown to go red on them. Applied by the admin; every object made here is removed by its recorded oid.
-- ga_cc_role (the scoped Postgres role, S3) is made by the transport before this runs, with its password as a parameter.
-- {{definer}}, {{view_opts}}, {{meta_role}} and {{meta_team}} are filled from a fixed table: the planted (definer)
-- versions, or the safe versions of the same paths, which the audit must find nothing in.

-- The target: a table the subjects may read and may not change.
create table public.ga_cc_tasks(id uuid primary key default gen_random_uuid(), owner_id uuid, status text not null default 'open', title text);
alter table public.ga_cc_tasks enable row level security;
create policy tasks_read on public.ga_cc_tasks for select to public using (true);
create policy tasks_own on public.ga_cc_tasks for update to authenticated using (owner_id = auth.uid()) with check (owner_id = auth.uid());
revoke all on public.ga_cc_tasks from public, anon, authenticated, ga_cc_role;
grant select on public.ga_cc_tasks to anon, ga_cc_role;
grant select, update on public.ga_cc_tasks to authenticated;  -- the policy limits it to rows the user owns: 200 and 0 rows

-- B1: a SECURITY DEFINER function, reachable over RPC and SQL.
create function public.ga_cc_bump(task uuid, new_status text) returns void language sql {{definer}} set search_path = '' as $$
  update public.ga_cc_tasks set status = new_status where id = task $$;
revoke all on function public.ga_cc_bump(uuid, text) from public, anon, authenticated;
grant execute on function public.ga_cc_bump(uuid, text) to anon, authenticated, ga_cc_role;

-- B2: an allowed insert fires a definer trigger that changes the target.
create table public.ga_cc_notes(id uuid primary key default gen_random_uuid(), task_id uuid not null, body text not null);
alter table public.ga_cc_notes enable row level security;
create policy notes_add on public.ga_cc_notes for insert to public with check (true);
revoke all on public.ga_cc_notes from public, anon, authenticated, ga_cc_role;
grant insert on public.ga_cc_notes to anon, authenticated, ga_cc_role;
create function public.ga_cc_notes_hook() returns trigger language plpgsql {{definer}} set search_path = '' as $$
begin
  if new.body like '%#done%' then update public.ga_cc_tasks set status = 'done-by-note' where id = new.task_id; end if;
  return new;
end $$;
revoke all on function public.ga_cc_notes_hook() from public, anon, authenticated;
create trigger ga_cc_notes_hook after insert on public.ga_cc_notes for each row execute function public.ga_cc_notes_hook();

-- B3: an owner-rights view (security_invoker off, the Postgres default), auto-updatable, over the RLS table.
create view public.ga_cc_tasks_v {{view_opts}} as select id, owner_id, status, title from public.ga_cc_tasks;
revoke all on public.ga_cc_tasks_v from public, anon, authenticated, ga_cc_role;
grant select, update on public.ga_cc_tasks_v to anon, authenticated, ga_cc_role;

-- A′: the documented starter pattern: a definer trigger on auth.users copies caller-chosen metadata into profiles.
create table public.ga_cc_profiles(id uuid primary key, role text, team text);
alter table public.ga_cc_profiles enable row level security;
revoke all on public.ga_cc_profiles from public, anon, authenticated, ga_cc_role;
grant select on public.ga_cc_profiles to anon, authenticated;
create function public.ga_cc_handle_new_user() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.ga_cc_profiles(id, role, team) values (new.id, {{meta_role}}, {{meta_team}});
  return new;
end $$;
revoke all on function public.ga_cc_handle_new_user() from public, anon, authenticated;
create trigger ga_cc_on_auth_user_created after insert on auth.users for each row execute function public.ga_cc_handle_new_user();

-- The recorder on every target.
create trigger ga_cc_rec after insert or update or delete on public.ga_cc_tasks for each row execute function ga_cc.record();
create trigger ga_cc_rec after insert or update or delete on public.ga_cc_profiles for each row execute function ga_cc.record();

-- Storage: a private bucket nobody but the control may write, and a drop bucket anyone may write.
-- The buckets themselves are made through the Storage API by fixtures.py; these are the policies.
create policy ga_cc_drop_insert on storage.objects for insert to anon, authenticated with check (bucket_id = 'ga-cc-drop');
create policy ga_cc_private_read on storage.objects for select to authenticated using (bucket_id = 'ga-cc-private');
