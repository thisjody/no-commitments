"""What exactly is running. If any part changes, the fingerprint changes, and the old gate pass no longer counts.

Covered: the model name asked for, the full instructions and the prompt, every tool's name, description and
inputs, the turn limit, the version of the agent library, a hash of the code that feeds the agent and checks its
answer, and the test suite (which week files, by content, and how many repeats).

Not covered: a model changed behind an unchanged name. The session reports the name it was asked for, not a
dated version. The only defence is to rerun the gate; a blocked gate withdraws the pass.
"""
import hashlib
import json


def of(parts: dict) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def parts(spec: dict, suite: dict) -> dict:
    return dict(spec, suite=suite)


def changed(old: dict, new: dict) -> list[str]:
    return sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
