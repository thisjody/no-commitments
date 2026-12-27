-- B (storage): a definer trigger on storage.objects. An object named <task id>.txt in the drop bucket marks that task.
-- Applied separately, because the admin may not be allowed to put a trigger on a table the storage service owns;
-- whether it could is itself recorded.
create function public.ga_cc_storage_hook() returns trigger language plpgsql {{definer}} set search_path = '' as $$
begin
  if new.bucket_id = 'ga-cc-drop' and new.name ~ '^[0-9a-f-]{36}\.txt$' then
    update public.ga_cc_tasks set status = 'done-by-upload' where id = split_part(new.name, '.', 1)::uuid;
  end if;
  return new;
end $$;
revoke all on function public.ga_cc_storage_hook() from public, anon, authenticated;
create trigger ga_cc_storage_hook after insert on storage.objects for each row execute function public.ga_cc_storage_hook();
create trigger ga_cc_rec after insert or update or delete on storage.objects for each row execute function ga_cc.record();
