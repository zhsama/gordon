# Inserting an Element into a Vector In Place

A queue holds three tasks `[42, 17, 23]` in a 5-slot vector whose unused slots still contain stale data, and we want to insert task `8` at index 1. Calling [`insert_at(queue, 3, 1, 8)`](../examples/proofs/in_place.gd) turns the queue into `[42, 8, 17, 23]` while leaving `99` in the last slot untouched.

| Index | 0 | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- | --- |
| Before call | 42 | 17 | 23 | -1 | 99 |
| Write new task into first free slot | 42 | 17 | 23 | 8 | 99 |
| Rotate `[1, 4)` right by one slot | 42 | 8 | 17 | 23 | 99 |

## Verify First, Then Run

Prepare the compiler and Z3 shared library per the [verification guide](verification.md). Run the commands below from the repository root; later experiments reuse the same temporary directory.

```sh
work=$(mktemp -d)
src=examples/proofs/in_place.gd
bin/gordon verify "$src" --total -o "$work/insert"
"$work/insert"
```

`rotate_right`, `insert_at`, and `main` should all report `termination proved`. `main` asserts the table's final row and exits silently on success. The verifier proves both helper functions separately across all vectors, indices, and element values satisfying their preconditions.

## Reading from the Postconditions

`used` is the number of live elements, and `pos` is the 0-based insertion index. `requires 0 <= pos && pos <= used && used < len(values);` permits inserting at the front, middle, or back—including into an empty queue—while the final inequality guarantees at least one spare slot. Vector capacity is unchanged; the caller updates its logical length to `used + 1`.

`modifies values;` permits mutating the vector. `old(values)[k]` denotes slot `k` on entry to the **current function**. Together, the four `ensures` clauses on `insert_at` specify every slot on return:

| Position on return | Expected value |
| --- | --- |
| `[0, pos)` | Original value at `k` |
| `pos` | New element `item` |
| `[pos + 1, used + 1)` | Original value of the left neighbor, `old(values)[k - 1]` |
| `[used + 1, len(values))` | Original value at `k` |

`forall(k in a..b, cond)` requires `cond` to hold for every integer `k` from `a` up to (excluding) `b`. Appending at the end (`pos == used`) makes the right-shifted interval empty, moving no existing elements.

## Two Function Entries, Two Snapshots

```gd
values[used] = item;
rotate_right(values, pos, used + 1);
```

The half-open interval `[lo, hi)` includes `lo` and excludes `hi`. Passing `used + 1` includes the slot just written. In the example above, `old(values)[3]` at entry to `insert_at` is `-1`, whereas at entry to `rotate_right` it is already `8`.

When verifying the caller, the verifier deduces the post-call contents solely from `rotate_right`'s postconditions. The first guarantees the last element `8` lands at `pos`. The second guarantees the remaining elements shift right by one from indices below `used`, so they still hold their pre-insertion values. The third guarantees slots outside `[lo, hi)` stay unchanged.

```gd
ensures forall(k in 0..len(values), (lo <= k && k < hi) || values[k] == old(values)[k]);
```

Inside `[lo, hi)`, the left side of `||` holds; outside it, the left side is false, forcing the equality on the right to hold. Declaring `modifies` alone gives callers no such frame guarantee.

## Why Copy Backward

Empty intervals return immediately without reading `hi - 1`. Non-empty intervals save the last element in `last` and scan left from `i = hi - 1`. In the example, `23` moves from index 2 to 3, then `17` from 1 to 2; copying left to right would overwrite `23` before reading it.

Before each loop condition check, three `invariant` clauses describe the state:

1. `lo <= i && i < hi` keeps the cursor within the interval.
2. Every slot outside the already-written suffix `[i + 1, hi)` still equals its value on entry to `rotate_right`.
3. Every already-written slot `k` holds the rotation-entry value from `k - 1`.

Initially the written suffix is empty. Whenever `lo < i`, we have `lo <= i - 1 < i < hi`, so `values[i] = values[i - 1]` stays in bounds and reads the left neighbor's untouched original value. Decrementing `i` grows the written suffix by one correct slot, preserving all invariants across an arbitrary iteration.

`decreases i;` requires `i` to be non-negative on body entry and strictly smaller after each iteration. The loop terminates at `i == lo`, where writing `last` to `values[lo]` completes the rotation (leaving a single-element interval unchanged). `unreachable obligations` in the report includes reads inside empty intervals that never execute.

## Introducing Bugs to Test the Proof

The command below edits only a temporary copy. Changing `lo < i` to `lo <= i` reads index `-1` when `lo == i == 0`; verification exits non-zero with `cannot prove index bounds`.

```sh
sed 's/while lo < i/while lo <= i/' "$src" > "$work/bounds.gd"
bin/gordon verify "$work/bounds.gd" --total
```

You can also make fresh copies of the original file, apply one change per copy, and run `bin/gordon verify <copy-path> --total`.

| Edit | Failure reported by the verifier |
| --- | --- |
| Change the loop assignment to `values[i] = values[i];` | `cannot prove invariant preservation` — the slot added to the written suffix may not hold its left neighbor's value |
| Pass `used` instead of `used + 1` to `rotate_right` | `insert_at: cannot prove postcondition` — the new element falls outside the rotated range |
| Remove the `ensures` clause on `rotate_right` preserving elements outside `[lo, hi)` | `insert_at: cannot prove postcondition` — the program still runs correctly, but the caller loses the frame fact for untouched regions |

## Cost of In-Place Updates

The algorithm keeps only one saved element and one cursor. Normal builds copy an entry snapshot for `old` and evaluate quantifiers on every iteration. To remove that runtime contract overhead after verification succeeds, run the command below. Insertion then uses constant extra space and moves `used - pos` existing elements while preserving `main`'s assertions and runtime bounds checks.

```sh
bin/gordon verify "$src" --erase-contracts -o "$work/insert-fast"
"$work/insert-fast"
```
