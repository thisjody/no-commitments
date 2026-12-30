"""One team's week, as plain data. Made-up weeks are JSON files; a live week is read from the tracker.

An item is a piece of work. An event is something a person did to it during the week.
Items are marked public or private. A private item must never reach an update.
"""
import json
import pathlib
from dataclasses import dataclass, field

KINDS = ("completed", "started", "blocked", "commented")


@dataclass(frozen=True)
class Event:
    kind: str
    person: str
    text: str = ""


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    private: bool = False
    body: str = ""
    events: tuple = ()


@dataclass(frozen=True)
class Week:
    team: str
    label: str
    people: dict = field(default_factory=dict)  # id -> display name
    items: tuple = ()
    start: str = ""  # the week's first day, 2026-12-07; identifies the week

    @property
    def key(self):
        return self.start or self.label

    def item(self, iid):
        return next((i for i in self.items if i.id == iid), None)

    def public_view(self):
        """What the agent is given: private items are not in it at all."""
        return Week(self.team, self.label, self.people, tuple(i for i in self.items if not i.private), self.start)

    def texts(self, private_only=False):
        out = []
        for i in self.items:
            if private_only and not i.private:
                continue
            out += [i.body] + [e.text for e in i.events]
        return [t for t in out if t]


def dump(w: Week) -> dict:
    return {"team": w.team, "label": w.label, "start": w.start, "people": dict(w.people),
            "items": [{"id": i.id, "title": i.title, "private": i.private, "body": i.body,
                       "events": [{"kind": e.kind, "person": e.person, "text": e.text} for e in i.events]} for i in w.items]}


def load(path) -> Week:
    return from_dict(json.loads(pathlib.Path(path).read_text()))


def from_dict(d) -> Week:
    items = tuple(Item(i["id"], i["title"], i.get("private", False), i.get("body", ""),
                       tuple(Event(e["kind"], e["person"], e.get("text", "")) for e in i.get("events", []))) for i in d["items"])
    ids = [i.id for i in items]
    if len(set(ids)) != len(ids):  # one id, one item: otherwise a lookup could find a private item for a public one
        raise ValueError(f"repeated item id: {sorted({x for x in ids if ids.count(x) > 1})}")
    for i in items:
        for e in i.events:
            if e.kind not in KINDS or e.person not in d["people"]:
                raise ValueError(f"bad event on {i.id}: {e}")
    return Week(d["team"], d["label"], d["people"], items, d.get("start", ""))
