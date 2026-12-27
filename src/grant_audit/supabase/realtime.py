"""Realtime: may a credential join a private channel? Realtime authorizes a private channel by row-level security on
realtime.messages, checked as the caller. A refusal counts only when the control (the secret key, which bypasses RLS)
joins the same topic. Uses supabase-py's own Realtime client.

Not covered: broadcast and presence sends, and postgres_changes (read-only, so not a write path).
"""
import asyncio

from .verdict import ALLOWED, BROKEN, REFUSED


async def _join(url, key, topic, seconds):
    from realtime import AsyncRealtimeClient
    ws = url.replace("http", "ws", 1) + "/realtime/v1"
    client = AsyncRealtimeClient(ws, token=key, auto_reconnect=False)
    await client.connect()
    try:
        done, state = asyncio.Event(), {}

        def seen(status, err):
            state["status"], state["err"] = str(status), str(err or "")
            if "SUBSCRIBED" in state["status"] or "ERROR" in state["status"] or "TIMED_OUT" in state["status"] or "CLOSED" in state["status"]:
                done.set()
        await client.channel(topic, {"config": {"private": True}}).subscribe(seen)
        try:
            await asyncio.wait_for(done.wait(), seconds)
        except asyncio.TimeoutError:
            return BROKEN, "no answer"
        if "SUBSCRIBED" in state["status"]:
            return ALLOWED, ""
        said = state.get("err", "")
        return (REFUSED if "unauthorized" in said.lower() or "permission" in said.lower() else BROKEN), said[:200]
    finally:
        await client.close()


def private_join(t, topic, seconds=15):
    out = {}
    for who in ("anon", "service"):
        c = t.creds()[who]
        try:
            out[who], said = asyncio.run(_join(t.url, c.secret, topic, seconds))
        except Exception as e:  # noqa: BLE001
            out[who], said = BROKEN, f"{type(e).__name__}: {str(e)[:300]}"
        for s in t.secret_values():  # the websocket URL carries the key as a query parameter
            said = said.replace(s, "<key>") if s and len(s) >= 12 else said
        out[f"{who}_said"] = said[:200]
    if out["anon"] == REFUSED and out["service"] != ALLOWED:
        out["anon"], out["note"] = BROKEN, "the control could not join either, so the refusal proves nothing"
    return out
