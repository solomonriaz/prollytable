"""Tables with branches, fast diffs and merges, stored in a prolly tree.

A table is cut into chunks, and every chunk is stored under the hash of its content. A list of these
hashes is a table again, which is cut into chunks in the same way, until a single one is left. Its
hash stands for the whole table.

Where to cut is decided by the hashes of the keys. So the same content always gives the same chunks,
no matter in which order it was written, and a small change only touches a few of them.
"""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Mapping, Sequence
from functools import cached_property
from hashlib import blake2b
from typing import Any, NamedTuple

Key = int | str
Row = tuple
SIZE = 32  # entries in a chunk, on average


class Store:
    """Keeps every chunk under the hash of its content, so equal chunks are kept once."""

    def __init__(self) -> None:
        self.chunks: dict[str, bytes] = {}
        self.opened: set[str] = set()

    def put(self, level: int, entries: list) -> str:
        data = json.dumps([level, entries], separators=(",", ":")).encode()
        name = blake2b(data, digest_size=16).hexdigest()
        self.chunks.setdefault(name, data)
        return name

    def get(self, name: str) -> tuple[int, list]:
        """The level of a chunk and its entries: [key, row] at the bottom, [last key, chunk] above."""
        self.opened.add(name)
        level, entries = json.loads(self.chunks[name])
        return level, entries


def is_end(level: int, key: Key) -> bool:
    """Does a chunk end after this key? About one of `SIZE` keys says yes."""
    return (
        int.from_bytes(blake2b(f"{level} {key!r}".encode(), digest_size=4).digest(), "big") % SIZE
        == 0
    )


def cut(level: int, entries: Sequence[list]) -> list[list]:
    pieces, piece = [], []
    for entry in entries:
        piece.append(entry)
        if is_end(level, entry[0]):
            pieces.append(piece)
            piece = []
    return pieces + [piece] * bool(piece)


def _apply(entries: list, edits: Mapping[Key, Any]) -> list:
    known = dict(entries)
    for key, value in edits.items():
        if value is None:
            known.pop(key, None)
        else:
            known[key] = value
    return [[key, known[key]] for key in sorted(known)]


class Table:
    """Never changes. `edit` returns a new table that shares most of its chunks with the old one."""

    def __init__(self, store: Store, root: str) -> None:
        self.store, self.root = store, root

    @cached_property
    def level(self) -> int:
        return self.store.get(self.root)[0]

    @classmethod
    def build(cls, store: Store, rows: Mapping[Key, Sequence]) -> Table:
        return cls(store, _grow(store, 0, [[key, list(rows[key])] for key in sorted(rows)]))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Table) and self.root == other.root

    def __hash__(self) -> int:
        return hash(self.root)

    def _child(self, level: int, key: Key, after: bool = False) -> list | None:
        """[last key, name] of the chunk on this level that holds the key, or in which it belongs.
        With `after`, the first chunk that ends behind the key, or None."""
        found, (at, entries) = None, self.store.get(self.root)
        while at > level:
            keys = [entry[0] for entry in entries]
            i = bisect_right(keys, key) if after else min(bisect_left(keys, key), len(keys) - 1)
            if i == len(keys):
                return None
            found = entries[i]
            at, entries = self.store.get(found[1])
        return found

    def get(self, key: Key) -> Row | None:
        at, entries = self.store.get(self.root)
        while True:
            i = bisect_left(entries, key, key=lambda entry: entry[0])
            if i == len(entries):
                return None
            if at == 0:
                return tuple(entries[i][1]) if entries[i][0] == key else None
            at, entries = self.store.get(entries[i][1])

    def rows(self, low: Key | None = None, high: Key | None = None) -> Iterator[tuple[Key, Row]]:
        """All rows in order, or those with low <= key <= high."""

        def walk(name: str) -> Iterator[tuple[Key, Row]]:
            level, entries = self.store.get(name)
            for i, (key, value) in enumerate(entries):
                if low is not None and key < low:
                    continue
                if level == 0:
                    if high is None or key <= high:
                        yield key, tuple(value)
                elif high is None or i == 0 or entries[i - 1][0] < high:
                    yield from walk(value)

        return walk(self.root)

    def edit(self, changes: Mapping[Key, Sequence | None]) -> Table:
        """Writes rows, and removes those that are None. Works from the bottom to the top. On every
        level, the chunks that changed are entries that change on the level above."""
        edits: dict[Key, Any] = {k: None if v is None else list(v) for k, v in changes.items()}
        for level in range(self.level):
            edits = self._edit_level(level, edits)
        if not edits:
            return self
        return Table(self.store, _grow(self.store, self.level, _apply(self.store.get(self.root)[1], edits)))  # fmt: skip

    def _edit_level(self, level: int, edits: dict[Key, Any]) -> dict[Key, Any]:
        above: dict[Key, Any] = {}
        old: dict[Key, str] = {}
        keys, i = sorted(edits), 0
        while i < len(keys):
            chunk, entries = self._child(level, keys[i]), []
            while chunk:
                last, name = chunk
                old[last], above[last] = name, None
                following = self._child(level, last, after=True)
                # Behind the last chunk there is nothing, so it takes all the keys that are left.
                stop = bisect_right(keys, last) if following else len(keys)
                here = {key: edits[key] for key in keys[i:stop]}
                entries += _apply(self.store.get(name)[1], here)
                i = max(i, stop)
                # A chunk that lost its end grows into the next one.
                chunk = None if entries and is_end(level, entries[-1][0]) or not entries else following  # fmt: skip
            for piece in cut(level, entries):
                above[piece[-1][0]] = self.store.put(level, piece)
        return {key: name for key, name in above.items() if name != old.get(key)}

    def diff(self, other: Table) -> dict[Key, tuple[Row | None, Row | None]]:
        """{key: (row here, row there)} for all rows that differ. Chunks that both tables have are
        never opened."""
        sides = {self.root}, {other.root}
        for level in range(max(self.level, other.level), -1, -1):
            here, there = sides
            sides = here - there, there - here
            if level:
                sides = tuple({child for name in side for child in self._open(name, level)} for side in sides)  # fmt: skip
        a, b = ({key: tuple(row) for name in side for key, row in self.store.get(name)[1]} for side in sides)  # fmt: skip
        return {
            k: (a.get(k), b.get(k)) for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)
        }

    def _open(self, name: str, level: int) -> list[str]:
        at, entries = self.store.get(name)
        return [entry[1] for entry in entries] if at == level else [name]


def _grow(store: Store, level: int, entries: list) -> str:
    """Stores one level and all levels above it. The root is the lowest level that fits into one
    chunk."""
    while len(pieces := cut(level, entries)) > 1:
        entries = [[piece[-1][0], store.put(level, piece)] for piece in pieces]
        level += 1
    while level and len(entries) == 1:  # the level below already fits into one chunk
        level, entries = store.get(entries[0][1])
    return store.put(level if entries else 0, entries)


class Conflict(NamedTuple):
    base: Row | None
    ours: Row | None
    theirs: Row | None


def merge(base: Table, ours: Table, theirs: Table) -> tuple[Table, dict[Key, Conflict]]:
    """Takes over what they changed since `base`. Two people may change different cells of the same
    row. If they changed the same cell to different values, our row stays and is returned as a
    conflict."""
    mine, changes, conflicts = base.diff(ours), {}, {}
    for key, (old, new) in base.diff(theirs).items():
        if key not in mine:
            changes[key] = new
            continue
        own = mine[key][1]
        if own == new:
            continue
        if (
            None in (old, own, new)
            or not len(old) == len(own) == len(new)
            or any(o != m != n != o for o, m, n in zip(old, own, new))
        ):
            conflicts[key] = Conflict(old, own, new)
        else:
            changes[key] = tuple(n if m == o else m for o, m, n in zip(old, own, new))
    return ours.edit(changes), conflicts


class Commit(NamedTuple):
    root: str
    parents: tuple[int, ...]
    message: str


class Repo:
    """Branches and their history, as in Git."""

    def __init__(self, rows: Mapping[Key, Sequence] | None = None) -> None:
        self.store = Store()
        self.commits = [Commit(Table.build(self.store, rows or {}).root, (), "start")]
        self.branches = {"main": 0}

    def table(self, branch: str) -> Table:
        return Table(self.store, self.commits[self.branches[branch]].root)

    def branch(self, name: str, of: str = "main") -> None:
        if name in self.branches:
            raise ValueError(f"there is already a branch {name}")
        self.branches[name] = self.branches[of]

    def commit(self, branch: str, changes: Mapping[Key, Sequence | None], message: str) -> None:
        self._add(branch, self.table(branch).edit(changes), (), message)

    def _add(self, branch: str, table: Table, others: tuple[int, ...], message: str) -> None:
        self.commits.append(Commit(table.root, (self.branches[branch], *others), message))
        self.branches[branch] = len(self.commits) - 1

    def _history(self, commit: int) -> set[int]:
        seen, todo = set(), [commit]
        while todo:
            if (at := todo.pop()) not in seen:
                seen.add(at)
                todo += self.commits[at].parents
        return seen

    def merge(self, into: str, of: str) -> dict[Key, Conflict]:
        """Brings the changes of one branch into another. With conflicts, nothing is changed."""
        a, b = self.branches[into], self.branches[of]
        # shortcut: the latest common commit, a mix of several is needed if branches cross.
        base = max(self._history(a) & self._history(b))
        table, conflicts = merge(*(Table(self.store, self.commits[c].root) for c in (base, a, b)))
        if not conflicts and base != b:
            self._add(into, table, (b,), f"merge {of}")
        return conflicts
