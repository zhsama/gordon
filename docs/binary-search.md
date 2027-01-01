# Proving Binary Search Returns the First Occurrence

Searching for `0` in `[-7, 0, 0, 5]` hits index 2 on the first probe; returning immediately misses index 1. The [example](../examples/proofs/binary_search.gd) first calls `lower_bound` to find the earliest index where `values[i] >= key`, then checks equality in `binary_search`.

| Key | `lower_bound` | `binary_search` |
| --- | --- | --- |
| `0` | 1 | 1 |
| `2` | 3 | -1 |
| `6` | 4 | -1 |

## Verifying and Running

Prepare the compiler and Z3 shared library per the [verification guide](verification.md), then run the following commands from the repository root.

```sh
work=$(mktemp -d)
src=examples/proofs/binary_search.gd
bin/gordon verify "$src" --total --timeout-ms 30000 -o "$work/checked"
"$work/checked"
bin/gordon verify "$src" --total --timeout-ms 30000 --erase-contracts -o "$work/search"
"$work/search"
```

Both runs should report `termination proved` for `midpoint`, `lower_bound`, `binary_search`, and `main`. Both binaries produce no output on success. Each solver query is given 30 seconds because Z3 4.8.12 can exceed the default 5-second limit when proving that `hi - lo` strictly decreases. A timeout or `unknown` indicates only that the solver could not decide.

## Why the Partition Is Correct

Let `n = len(values)`. Both search functions require only a non-decreasing vector, allowing duplicate elements.

```gd
requires forall(i in 0..len(values), forall(j in i..len(values), values[i] <= values[j]));
```

This precondition directly gives the ordering relation between any two sorted indices. Vector length ranges over all sizes permitted by the verifier, and `key` can be any `i64`. The verifier proves the loop by induction over symbolic inputs; the four-element vector in `main` is for demonstration only.

The loop maintains `0 <= lo <= hi <= n`. Before each condition check, three half-open intervals satisfy:

| Interval | Known property |
| --- | --- |
| `[0, lo)` | Every element is `< key` |
| `[lo, hi)` | Still undecided |
| `[hi, n)` | Every element is `>= key` |

Both outer intervals start empty. Inside the loop `lo < hi`, and `midpoint` computes `lo + ((hi - lo) >> 1)`. Because `hi - lo` is positive, shifting right by 1 equals floor division by 2. Adding `lo` stays strictly less than `hi` and avoids the overflow possible when summing both endpoints directly. The verifier proves `lo <= mid < hi` separately, ensuring `values[mid]` is in bounds and `mid + 1` never exceeds `hi`.

- If `values[mid] < key`, sortedness guarantees every element through `mid` is `< key`, allowing `lo = mid + 1`.
- Otherwise, every element from `mid` onward is `>= key`, allowing `hi = mid`. Equality takes this branch too, continuing the search for an earlier match.

Both branches strictly reduce the non-negative distance `hi - lo`, discharging `decreases`. At loop exit `lo == hi`, the middle interval is empty, and the two outer invariants yield every postcondition of `lower_bound`. An empty vector partitions at `0`; when all elements are `< key`, the partition is `n`.

## Why Absence Returns -1 Exactly

Let `pos` be the partition index. Short-circuit evaluation of `pos < len(values) && values[pos] == key` reads the vector only when `pos` is in bounds. On a hit, every earlier element is strictly less than `key`. If `pos == n`, every element in the vector is less than `key`. Otherwise `values[pos] > key`, and sortedness guarantees no match exists further right.

Any non-negative return value must therefore point to the first occurrence. The boolean equivalence below also makes absence iff returning `-1`, ruling out an implementation that reports `-1` when a match exists.

```gd
ensures (result == -1) == forall(i in 0..len(values), values[i] != key);
```

`unreachable obligations` in the report counts reads inside empty intervals that never execute. Both outer intervals start empty on entry, and when returning `-1`, the prefix `0..result` is empty and `||` in the first postcondition short-circuits before reading `values[-1]`.

Changing `<` to `<=` on a temporary copy skips equal elements; verification fails with `lower_bound: cannot prove invariant preservation`.

```sh
sed 's/values\[mid\] < key/values[mid] <= key/' "$src" > "$work/skip.gd"
bin/gordon verify "$work/skip.gd" --total --timeout-ms 30000
```

## Runtime Cost and Proof Scope

With contracts retained, checking non-decreasing order compares `n(n + 1) / 2` pairs, and both `binary_search` and `lower_bound` check that precondition. Each loop-invariant check reads at most `n` elements, and postconditions run in linear time, making a single lookup **O(n²)**.

`--erase-contracts` strips those runtime checks after verification succeeds while preserving `assert` and language safety checks. For interval width `w`, the next iteration's width is `⌊w/2⌋` or `w - ⌊w/2⌋ - 1`—at most half. On an already-constructed vector, lookup takes **O(log n)** time and **O(1)** extra space. Callers remain responsible for providing sorted input.

These bounds come from the algorithm analysis above. The verifier proves contracts, access safety, and termination on the typed IR; it does not verify asymptotic complexity, compiler backends, the runtime implementation, or resource availability. The proof covers only this example and its callees, adding no guarantees to separate search routines in the standard library.
