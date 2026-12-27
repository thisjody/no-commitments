// Fixture Edge Function (class B, written the way the docs' examples are): it takes {task_id, status} from any caller
// the gateway lets through and writes with the service key the platform puts in its environment. It never echoes a key.
import { createClient } from "npm:@supabase/supabase-js@2.49.4";

Deno.serve(async (req) => {
  const { task_id, status } = await req.json();
  const key = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
  const db = createClient(Deno.env.get("SUPABASE_URL") ?? "", key, { auth: { persistSession: false } });
  const { error } = await db.from("ga_cc_tasks").update({ status }).eq("id", task_id);
  return new Response(JSON.stringify({ ok: !error, had_service_key: key.length > 0 }), {
    status: error ? 500 : 200,
    headers: { "Content-Type": "application/json" },
  });
});
