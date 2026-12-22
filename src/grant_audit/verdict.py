"""Turn one answer from the tracker into ALLOWED, REFUSED or BROKEN.

REFUSED means the tracker said the credential lacks the permission. Anything else that failed is BROKEN:
bad input, a missing feature, a network fault. BROKEN is never counted as a refusal.
"""

ALLOWED, REFUSED, BROKEN = "ALLOWED", "REFUSED", "BROKEN"


def messages(body: dict) -> list[str]:
    out = []
    for e in (body or {}).get("errors", []) or []:
        ext = e.get("extensions") or {}
        out.append(" | ".join(str(x) for x in (ext.get("type"), ext.get("userPresentableMessage") or e.get("message")) if x))
    return out


def classify(http: int, body: dict) -> str:
    errs = (body or {}).get("errors") or []
    if http == 200 and not errs:
        if not (body or {}).get("data"):
            return BROKEN
        said_no = any(isinstance(v, dict) and v.get("success") is False for v in ((body or {}).get("data") or {}).values())
        return BROKEN if said_no else ALLOWED
    for e in errs:
        ext = e.get("extensions") or {}
        text = f"{e.get('message', '')} {ext.get('userPresentableMessage', '')}".lower()
        if "scope" in text and ext.get("type") == "forbidden":
            return REFUSED
    return BROKEN
