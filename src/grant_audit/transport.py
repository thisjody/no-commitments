"""The one place that talks to Linear. A transport takes (key, op, variables) and returns (http, body)."""
import json
import urllib.error
import urllib.request

from .ops import OPS

URL = "https://api.linear.app/graphql"


def auth_header(key: str) -> str:
    """Personal keys go as they are; app tokens are bearer tokens."""
    return key if key.startswith("lin_api_") else f"Bearer {key}"


class LinearTransport:
    def call(self, key: str, op: str, variables: dict | None = None):
        data = json.dumps({"query": OPS[op], "variables": variables or {}}).encode()
        req = urllib.request.Request(URL, data=data, headers={"Content-Type": "application/json", "Authorization": auth_header(key)})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"errors": [{"message": raw[:300]}]}
