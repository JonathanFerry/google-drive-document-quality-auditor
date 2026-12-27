"""One change that a person can approve or reject.

A proposal says exactly what it is about: the file, the state of that file, the places in
it, and what each place becomes. Its ID is made from all of that. An approval belongs to an
ID, so it can never be used for another replacement, another place or another state.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from drivenorm.normalize.models import Edit, digest

TEXT, LOOK, RENAME, MOVE, CONVERT, MANUAL = "text", "look", "rename", "move", "convert", "by hand"
OPERATIONS = {
    TEXT: "replace text",
    LOOK: "change formatting",
    RENAME: "rename the file",
    MOVE: "move the file",
    CONVERT: "convert to a Google file",
    MANUAL: "for you to do by hand",
}

# What a person decided.
APPROVED, REJECTED, LATER, DONE = "approved", "rejected", "later", "done"
UNDECIDED = ""
# What became of it.
PENDING = "pending"
SENT = "sent, not checked yet"
VERIFIED = "applied and verified"
TURNED_DOWN = "rejected"
BY_HAND = "done by hand and verified"
REPLACED = "replaced by a newer proposal"
FAILED = "failed"
STALE = "out of date"
CONFLICT = "conflict"
RESOLVED = frozenset({VERIFIED, TURNED_DOWN, BY_HAND, REPLACED})


@dataclass(frozen=True)
class Proposal:
    file_id: str
    name: str
    folder: str
    url: str
    format: str
    check: str
    operation: str
    value: str  # what was found, such as "em dash"
    wanted: str  # what it should be, such as "hyphen"
    where: str
    now: str  # the text, look, name or folder as it is
    then: str  # and as it will be
    count: int
    why: str
    basis: str  # "your rule" or "baseline"
    policy: str  # which rule or habit, as a fingerprint
    state: str  # fingerprint of the file, or its name or folder, when this was proposed
    content: str  # fingerprint of what is changed, for remembering a rejection
    edits: tuple[Edit, ...] = ()
    note: str = ""  # what to know before deciding, or why it is for a person
    finding_id: str = ""
    with_conversion: bool = False  # done in the Google file that an Office file becomes

    @property
    def proposal_id(self) -> str:
        """Made from everything but the words that explain it."""
        said = asdict(self)
        for key in ("why", "note", "url"):
            del said[key]
        return digest(said)[:12]

    @property
    def rejection(self) -> str:
        """The same as long as the file has the same content here, the same replacement is
        proposed, and it follows from the same rule or habit."""
        return digest([self.file_id, self.operation, self.check, self.value, self.wanted,
                       self.basis, self.policy, self.content])[:12]  # fmt: skip

    @property
    def automatic(self) -> bool:
        return self.operation != MANUAL

    @property
    def change(self) -> str:
        """What its group is called."""
        if self.operation in (TEXT, LOOK):
            return f"{self.check}: {self.value} → {self.wanted or 'none'}"
        if self.operation == RENAME:
            return f"{OPERATIONS[RENAME]} ({self.value})"
        if self.operation == MOVE:
            return f"{OPERATIONS[MOVE]} to {self.then}"
        if self.operation == CONVERT:
            return f"{OPERATIONS[CONVERT]}, and move the {self.format} file to the trash"
        return f"{self.check}: {self.value}"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> Proposal:
        data = json.loads(raw)
        data["edits"] = tuple(Edit(*e) for e in data["edits"])
        return cls(**data)


@dataclass
class Item:
    """A proposal in a review, with what has become of it. ``edits`` and ``state`` move
    along when this tool itself changes something else in the same file."""

    proposal: Proposal
    batch: int = 1
    decision: str = UNDECIDED
    outcome: str = PENDING
    detail: str = ""
    edits: tuple[Edit, ...] = ()
    state: str = ""
    expected: str = ""  # fingerprint of the file after the change that was sent

    @property
    def id(self) -> str:
        return self.proposal.proposal_id

    @property
    def resolved(self) -> bool:
        return self.outcome in RESOLVED


@dataclass(frozen=True)
class Group:
    """Changes that can be decided together. Which ones they are is fixed by its ID."""

    kind: str  # "change" or "file"
    label: str
    members: tuple[str, ...]
    files: int
    example: str
    batch: int = field(default=1)

    @property
    def group_id(self) -> str:
        return digest([self.kind, self.label, sorted(self.members)])[:12]


def groups(items: list[Item]) -> list[Group]:
    """All changes of one kind, and all changes of one file, for each round of proposals.
    A conversion is not one of "all changes of this file": it replaces the file."""
    found: dict[tuple[int, str, str, str], list[Item]] = {}
    for item in items:
        p = item.proposal
        if p.automatic:
            label = f"{p.change} ({p.basis})"
            found.setdefault((item.batch, "change", label, ""), []).append(item)
        if p.automatic and p.operation != CONVERT:
            path = f"{p.folder}/{p.name}".strip("/")
            found.setdefault((item.batch, "file", path, p.file_id), []).append(item)
    return [
        Group(kind, label, tuple(i.id for i in members), len({i.proposal.file_id for i in members}),
              f"{members[0].proposal.now} → {members[0].proposal.then}", batch)
        for (batch, kind, label, _), members in sorted(found.items())
        if len(members) > 1
    ]  # fmt: skip
