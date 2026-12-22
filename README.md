# prollytable

[![tests](https://github.com/solomonriaz/prollytable/actions/workflows/tests.yml/badge.svg)](https://github.com/solomonriaz/prollytable/actions/workflows/tests.yml)

Tables with branches, fast comparisons and merges, as Git has them for text. A table with 200,000 rows takes 7.6 MB. Changing a row stores 4 new pieces with 11.7 kB, and everything else is shared with the old version. Finding the changed row again takes 0.14 ms, because equal parts are never opened.

```python
from prollytable import Repo

repo = Repo({1: ("tea", 3), 2: ("coffee", 4)})
repo.branch("prices")
repo.commit("prices", {1: ("tea", 5)}, "tea costs more")
repo.commit("main", {1: ("green tea", 3), 3: ("milk", 1)}, "better names")

print(repo.table("main").diff(repo.table("prices")))
print(repo.merge("main", "prices"))  # no conflicts, different cells of the same row
print(dict(repo.table("main").rows()))
```

```
{1: (('green tea', 3), ('tea', 5)), 3: (('milk', 1), None)}
{}
{1: ('green tea', 5), 2: ('coffee', 4), 3: ('milk', 1)}
```

## Inspired by Palantir

Foundry has [branches for data](https://www.palantir.com/docs/foundry/data-integration/branching/). A dataset is like a repository, a transaction is like a commit, and a branch points to the latest transaction. The page also says that these branches cannot be merged, unlike those in Git. That made me wonder what a table has to look like inside so that merging gets easy.

This is an independent project. It is not affiliated with Palantir. The structure is a prolly tree, which was invented for the database Noms and is used by [Dolt](https://github.com/dolthub/dolt).

## How it works

The sorted rows are cut into chunks, and every chunk is stored under the hash of its content. The list of these hashes is sorted by key too, so it is cut into chunks in the same way, until only one is left. Its hash stands for the whole table.

The hash of a key alone decides if a chunk ends behind it. That has two consequences. A change moves no borders except around itself. And two tables with the same content always have the same root, no matter in which order they were written. So comparing two tables means comparing two hashes, then the parts that differ, and so on down to the rows.

A merge looks for the last common version, compares both sides with it, and takes over the changes. If two people changed different cells of a row, both changes count. If they changed the same cell to different values, this row is a conflict and the branch stays as it was.

## Results

From `results.json`, written by `python benchmark.py`. The table is cut into 6,466 chunks on 4 levels. For comparison: pages that simply hold the next 32 rows.

| Change | New chunks | Stored | Stored with fixed pages | Time to write | Time to compare |
| --- | --- | --- | --- | --- | --- |
| One row changed | 4 | 11.7 kB | 1.3 kB | 0.43 ms | 0.14 ms |
| One row added at the front | 4 | 4.9 kB | 8,036.2 kB | 0.25 ms | 0.07 ms |
| One row removed in the middle | 4 | 10.8 kB | 5,572.9 kB | 0.38 ms | 0.13 ms |
| 100 rows changed | 164 | 377.9 kB | 128.3 kB | 16.84 ms | 5.8 ms |
| 10,000 rows changed | 4,096 | 6,474.3 kB | 6,490.0 kB | 399.55 ms | 145.48 ms |

Merging two branches with 1,000 changed rows each takes 193 ms.

A row in front shifts all rows behind it into other pages. That is why fixed pages have to be written again completely.

The tests make 40 random tables go through twelve random edits each, with two chunk sizes, and compare the root after every edit with that of a table written in one go. Comparisons and merges are checked against plain dictionaries.

## Where it fails

For changes in place, fixed pages are better. One changed row costs 11.7 kB here and 1.3 kB with fixed pages. The chunks have very different sizes, and long ones are changed more often. Also, a new chunk is needed on every level up to the root. With 10,000 changed rows, most of the table is stored again either way.

## Run it

```
git clone https://github.com/solomonriaz/prollytable
cd prollytable
pip install -e ".[dev]"
pytest
python benchmark.py
```

## Limitations

- Everything is kept in memory, and old chunks are never thrown away.
- Rows are stored as JSON, so cells can be text, numbers, true, false and nothing.
- If two branches have been merged back and forth, the last common version is not always a good starting point. Git mixes several in this case. This does not.

## License

MIT, for the code in this repository.
