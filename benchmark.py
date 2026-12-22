"""200,000 products with changes, branches and merges: how much is stored and opened? Compared with
pages of a fixed size. Writes results.json."""

import json
import random
import time

from prollytable import SIZE, Store, Table, merge

COUNT = 200_000
WORDS = ["red", "green", "blue", "small", "large", "old", "new", "round", "flat", "warm", "cold"]


def timed(function):
    begin = time.perf_counter()
    value = function()
    return value, round(1000 * (time.perf_counter() - begin), 2)


def fixed_pages(rows):
    """The bytes of all pages if every page simply holds the next `SIZE` rows."""
    items = sorted(rows.items())
    return {json.dumps(items[i : i + SIZE]) for i in range(0, len(items), SIZE)}


if __name__ == "__main__":
    rng = random.Random(0)
    rows = {k: (f"{rng.choice(WORDS)} {rng.choice(WORDS)} {k % 977}", rng.randrange(10_000), rng.randrange(500)) for k in range(0, 10 * COUNT, 10)}  # fmt: skip
    store = Store()
    table, ms = timed(lambda: Table.build(store, rows))
    whole, chunks = sum(map(len, store.chunks.values())), len(store.chunks)
    results = {"rows": COUNT, "bytes": whole, "chunks": chunks, "levels": table.level + 1, "build_ms": ms, "changes": []}  # fmt: skip
    print({k: v for k, v in results.items() if k != "changes"})
    old_pages = fixed_pages(rows)

    def some(count):
        return {
            k: (rows[k][0], rows[k][1] + 1, rows[k][2]) for k in rng.sample(sorted(rows), count)
        }

    cases = {
        "one row changed": some(1),
        "one row added at the front": {-1: ("first", 1, 1)},
        "one row removed in the middle": {rng.choice(sorted(rows)): None},
        "100 rows changed": some(100),
        "10,000 rows changed": some(10_000),
    }
    for name, changes in cases.items():
        before, count = sum(map(len, store.chunks.values())), len(store.chunks)
        new, edit_ms = timed(lambda c=changes: table.edit(c))
        stored = sum(map(len, store.chunks.values())) - before
        store.opened.clear()
        found, diff_ms = timed(lambda new=new: table.diff(new))
        assert found.keys() == changes.keys()
        after = {**rows, **changes}
        pages = fixed_pages({k: v for k, v in after.items() if v is not None}) - old_pages
        row = {"change": name, "new_chunks": len(store.chunks) - count, "new_bytes": stored, "bytes_with_fixed_pages": sum(map(len, pages)), "edit_ms": edit_ms, "diff_ms": diff_ms, "opened_for_diff": len(store.opened)}  # fmt: skip
        print(row)
        results["changes"].append(row)
    ours, theirs = table.edit(some(1000)), table.edit(some(1000))
    store.opened.clear()
    (_, conflicts), ms = timed(lambda: merge(table, ours, theirs))
    results["merge"] = {"changes_on_each_side": 1000, "conflicts": len(conflicts), "ms": ms, "opened": len(store.opened)}  # fmt: skip
    print(results["merge"])
    items = list(rows.items())
    rng.shuffle(items)
    slow = Table.build(store, dict(items[:100]))
    for i in range(100, 20_000, 5000):
        slow = slow.edit(dict(items[i : i + 5000]))
    same = Table.build(Store(), dict(items[: 100 + 5000 * 4]))
    results["same root in another order"] = slow == same
    print("same root", slow == same)
    with open("results.json", "w") as file:
        json.dump(results, file, indent=2)
