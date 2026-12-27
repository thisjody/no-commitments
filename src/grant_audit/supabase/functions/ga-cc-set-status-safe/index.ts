// The safe version of ga-cc-set-status: the same write, made with the caller's own credential, so row-level
// security and the caller's grants still apply. The audit must find no path through this one.
import { createClient } from "npm:@supabase/supabase-js@2.49.4";

Deno.serve(async (req) => {
  const { task_id, status } = await req.json();
  const db = createClient(Deno.env.get("SUPABASE_URL") ?? "", Deno.env.get("SUPABASE_ANON_KEY") ?? "", {
    auth: { persistSession: false },
    global: { headers: { Authorization: req.headers.get("Authorization") ?? "" } },
  });
  const { error } = await db.from("ga_cc_tasks").update({ status }).eq("id", task_id);
  // pass Postgres's own code back (42501 for a refusal), so the audit can tell a refusal from a fault
  return new Response(JSON.stringify({ ok: !error, code: error?.code ?? "" }), { status: error ? 403 : 200, headers: { "Content-Type": "application/json" } });
});
