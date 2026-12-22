import random

import pytest

import prollytable
from prollytable import Repo, Store, Table, cut, merge


def some_rows(count, seed=0, text=False):
    rng = random.Random(seed)
    keys = rng.sample(range(count * 10), count)
    return {(f"k{k}" if text else k): (f"name {k % 7}", k % 13, rng.randrange(100)) for k in keys}


@pytest.fixture(params=[4, 32])
def size(request, monkeypatch):
    monkeypatch.setattr(prollytable, "SIZE", request.param)


@pytest.mark.parametrize("count", [0, 1, 2, 50, 3000])
@pytest.mark.parametrize("text", [False, True])
def test_reading(size, count, text):
    rows = some_rows(count, text=text)
    table = Table.build(Store(), rows)
    assert list(table.rows()) == sorted(rows.items())
    for key in list(rows)[:50]:
        assert table.get(key) == rows[key]
    assert table.get("no" if text else -5) is None
    assert table.get("zz" if text else 10**9) is None


def test_ranges(size):
    rows = some_rows(1000)
    table = Table.build(Store(), rows)
    rng = random.Random(1)
    for _ in range(100):
        low, high = sorted(rng.sample(range(-5, 10_010), 2))
        assert list(table.rows(low, high)) == [
            (k, rows[k]) for k in sorted(rows) if low <= k <= high
        ]


def test_a_range_opens_few_chunks():
    store = Store()
    table = Table.build(store, {i: (i,) for i in range(20_000)})
    store.opened.clear()
    assert len(list(table.rows(5000, 5010))) == 11
    assert len(store.opened) < 10


@pytest.mark.parametrize("seed", range(40))
def test_the_way_does_not_matter(size, seed):
    """Random edits in random portions always lead to the same root as writing it all at once."""
    rng, store = random.Random(seed), Store()
    rows = some_rows(rng.choice([0, 3, 100, 800]), seed)
    table = Table.build(store, rows)
    for _ in range(12):
        changes = {}
        for _ in range(rng.choice([1, 2, 10, 200])):
            if rows and rng.random() < 0.5:
                key = rng.choice(list(rows))
                changes[key] = None if rng.random() < 0.6 else ("new", 0, rng.randrange(9))
            else:
                changes[rng.randrange(-50, 9000)] = ("new", 1, rng.randrange(9))
        if rng.random() < 0.1:
            changes = dict.fromkeys(rows)  # everything goes
        table = table.edit(changes)
        for key, row in changes.items():
            if row is None:
                rows.pop(key, None)
            else:
                rows[key] = row
        assert table == Table.build(Store(), rows)
    assert list(table.rows()) == sorted(rows.items())


@pytest.mark.parametrize("seed", range(20))
def test_diff(size, seed):
    rng, store = random.Random(seed), Store()
    a = some_rows(rng.choice([0, 20, 2000]), seed)
    b = dict(a) if rng.random() < 0.8 else some_rows(300, seed + 99)
    for key in rng.sample(sorted(b), min(len(b), 15)):
        b[key] = ("other", 0, 0)
    for key in rng.sample(sorted(b), min(len(b), 15)):
        del b[key]
    b[-1] = ("first", 0, 0)
    found = Table.build(store, a).diff(Table.build(store, b))
    assert found == {k: (a.get(k), b.get(k)) for k in a.keys() | b.keys() if a.get(k) != b.get(k)}


def test_diff_opens_few_chunks():
    store = Store()
    table = Table.build(store, {i: (i, "text") for i in range(50_000)})
    other = table.edit({25_000: None})
    store.opened.clear()
    assert table.diff(other) == {25_000: ((25_000, "text"), None)}
    assert len(store.opened) < 15
    assert table.diff(table) == {}


def merge_by_hand(base, ours, theirs):
    result, conflicts = dict(ours), set()
    for key in base.keys() | ours.keys() | theirs.keys():
        o, m, n = base.get(key), ours.get(key), theirs.get(key)
        if n == o or m == n:
            continue
        if m == o:
            new = n
        elif None in (o, m, n) or any(x != y != z != x for x, y, z in zip(o, m, n)):
            conflicts.add(key)
            continue
        else:
            new = tuple(z if y == x else y for x, y, z in zip(o, m, n))
        if new is None:
            result.pop(key, None)
        else:
            result[key] = new
    return result, conflicts


@pytest.mark.parametrize("seed", range(30))
def test_merge(size, seed):
    rng, store = random.Random(seed), Store()
    base = {k: (rng.randrange(3), rng.randrange(3), rng.randrange(3)) for k in range(400)}

    def change(rows):
        rows = dict(rows)
        for key in rng.sample(range(450), 60):
            old = rows.get(key)
            if old and rng.random() < 0.7:
                i = rng.randrange(3)
                rows[key] = (*old[:i], rng.randrange(3), *old[i + 1 :])
            elif old:
                del rows[key]
            else:
                rows[key] = (0, 0, rng.randrange(2))
        return rows

    ours, theirs = change(base), change(base)
    table, conflicts = merge(*(Table.build(store, rows) for rows in (base, ours, theirs)))
    expected, clash = merge_by_hand(base, ours, theirs)
    assert dict(table.rows()) == expected
    assert conflicts.keys() == clash
    for key, (old, own, new) in conflicts.items():
        assert (old, own, new) == (base.get(key), ours.get(key), theirs.get(key))


def test_a_repo():
    repo = Repo({1: ("tea", 3), 2: ("coffee", 4)})
    repo.branch("prices")
    repo.commit("prices", {1: ("tea", 5)}, "tea costs more")
    repo.commit("main", {1: ("green tea", 3), 3: ("milk", 1)}, "new names")
    assert repo.merge("main", "prices") == {}
    assert dict(repo.table("main").rows()) == {
        1: ("green tea", 5),
        2: ("coffee", 4),
        3: ("milk", 1),
    }
    assert dict(repo.table("prices").rows()) == {1: ("tea", 5), 2: ("coffee", 4)}
    repo.commit("prices", {2: ("coffee", 9)}, "coffee too")
    repo.commit("main", {2: ("coffee", 7)}, "coffee, differently")
    before = repo.branches["main"]
    assert repo.merge("main", "prices") == {2: (("coffee", 4), ("coffee", 7), ("coffee", 9))}
    assert repo.branches["main"] == before, "with a conflict, nothing happens"
    with pytest.raises(ValueError, match="already"):
        repo.branch("prices")


def test_merging_what_is_already_there():
    repo = Repo({1: ("a",)})
    repo.branch("x")
    repo.commit("main", {2: ("b",)}, "more")
    count = len(repo.commits)
    assert repo.merge("main", "x") == {}
    assert len(repo.commits) == count


def test_cut():
    entries = [[i, None] for i in range(5000)]
    pieces = cut(0, entries)
    assert [e for p in pieces for e in p] == entries
    assert 100 < len(pieces) < 220
