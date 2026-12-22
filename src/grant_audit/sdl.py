"""A small reader for a published GraphQL schema: enough to build a type-valid call for every mutation."""
import re

DESC = re.compile(r'"""(?:.|\n)*?"""')
ZERO = "00000000-0000-4000-8000-000000000000"
SCALARS = {"String": ZERO, "ID": ZERO, "UUID": ZERO, "Int": 1, "Float": 1.0, "Boolean": False,
           "DateTime": "2099-01-01T00:00:00.000Z", "TimelessDate": "2099-01-01", "JSON": {}, "JSONObject": {}}


def parse(text: str) -> dict:
    s = DESC.sub("", text)
    s = re.sub(r"^\s*#.*$", "", s, flags=re.M)
    out = {"inputs": {}, "enums": {}, "objects": set(), "mutations": {}, "scalars": set()}
    blocks = re.findall(r"^(input|enum|type|interface)\s+(\w+)[^{\n]*\{\n(.*?)\n\}", s, re.S | re.M)
    blocks += re.findall(r"^(input|enum|type|interface)\s+(\w+)[^{\n]*\{([^\n{}]*)\}", s, re.M)  # one-line form
    for kind, name, body in blocks:
        if kind == "enum":
            out["enums"][name] = re.findall(r"\b(\w+)\b", body)
        elif kind == "input":
            out["inputs"][name] = re.findall(r"(\w+)\s*:\s*([\[\]\w!]+)", body)
        else:
            out["objects"].add(name)
            if name == "Mutation":
                for f, args, ret, dep in re.findall(r"^\s{2}(\w+)\s*(?:\(((?:.|\n)*?)\))?\s*:\s*([\[\]\w!]+)([^\n]*)", body, re.M):
                    a = re.findall(r"(\w+)\s*:\s*([\[\]\w!]+)", args or "")
                    out["mutations"][f] = {"args": a, "returns": ret.strip("[]!"), "deprecated": "@deprecated" in dep}
    out["scalars"] = set(re.findall(r"^scalar\s+(\w+)", s, re.M))
    return out


def dummy(schema: dict, typ: str, depth=0):
    """A value of this type. Only required fields of input objects are filled."""
    t = typ.strip().rstrip("!")
    if t.startswith("["):
        return [dummy(schema, t[1:-1], depth)]
    if t in SCALARS:
        return SCALARS[t]
    if t in schema["enums"]:
        return schema["enums"][t][0]
    if t in schema["inputs"]:
        if depth > 6:
            return {}
        return {f: dummy(schema, ft, depth + 1) for f, ft in schema["inputs"][t] if ft.strip().endswith("!")}
    return ZERO  # an unknown scalar


def build(schema: dict, name: str):
    """(query text, variables) for one mutation, with required arguments only."""
    m = schema["mutations"][name]
    req = [(a, t) for a, t in m["args"] if t.endswith("!")]
    decl = ",".join(f"${a}:{t}" for a, t in req)
    use = ",".join(f"{a}:${a}" for a, t in req)
    sel = "{__typename}" if m["returns"] in schema["objects"] else ""
    q = f"mutation{'(' + decl + ')' if decl else ''}{{{name}{'(' + use + ')' if use else ''}{sel}}}"
    return q, {a: dummy(schema, t) for a, t in req}
