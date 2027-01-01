# Finding the First Equals Sign in `key=value=2`

Suppose you need to split a configuration entry into a key and a value. For `key=value=2`, the key is `key` and the value is `value=2`—the second `=` must stay intact. This tutorial walks through a [complete project](../examples/verified_search) and uses Gordon to verify two guarantees: when a separator is present, the program splits at the **first** occurrence; when absent, it leaves the entire input on the left.

## 1. Try a Few Inputs

Prepare the repository toolchain on Linux x86-64 as described in [First Run](../README.md#first-run). Verification also requires the Z3 shared library, which `gordon doctor` checks. Start from the repository root and run all subsequent commands in the same terminal.

```sh
export PATH="$PWD/bin:$PATH"
cd examples/verified_search
printf 'key=value=2' | gordon run --locked -- 61
```

> If your extracted or installed SDK directory is read-only, `gordon doctor`, `verify`, `replay`, `bootstrap`, and `bench_report.py --check` work in place. However, `gordon run`, `test`, and `build` write `target/` inside the example directory, so copy both `examples/` and `std/` to a writable directory while preserving their relative layout.

The output is `3 4`. Indexing starts at 0: the first `=` sits at offset 3, and the right-hand value starts at offset 4.

```text
Offset 0 1 2 3 4 5 6 7 8 9 10
Input  k e y = v a l u e = 2
```

`|` pipes stdout from the left command into stdin on the right; `printf` does not append a newline here. `--locked` requires project dependencies to match the lockfile. The `61` after `--` is passed to the program as the decimal byte value of `=`. Passing `0` searches for a NUL byte instead.

```sh
printf 'key='    | gordon run --locked -- 61
printf 'key'     | gordon run --locked -- 61
printf '雪=白'   | gordon run --locked -- 61
printf 'a\000b'  | gordon run --locked -- 0
```

| Input | Output | Meaning |
| --- | --- | --- |
| `key=` | `3 4` | Found; right side is empty |
| `key` | `3 3` | Not found; both offsets equal input length |
| `雪=白` | `3 4` | `雪` occupies 3 bytes in UTF-8 |
| `a`, NUL byte, `b` | `1 2` | NUL bytes work as separators too |

The [entry point `main`](../examples/verified_search/src/main.gd) checks the argument count and parses a decimal integer with the standard library's `int_parse`. If the argument is missing, duplicated, malformed, or outside `0..255`, the program writes a diagnostic to stderr and exits with status 2. On valid input, `read_stdin()` reads until EOF (newlines count as bytes), and both found and not-found cases exit with status 0.

## 2. Write Expectations as Tests

Open the [test file](../examples/verified_search/tests/search.gd) and inspect the first function:

```gordon
fn test_first_separator() {
    let data = "key=value=2";
    let cut = split_once(data, '=', 0, len(data));
    assert(cut.left_end == 3 && cut.right_start == 4);
    assert(slice(data, 0, cut.left_end) == "key");
    assert(slice(data, cut.right_start, len(data)) == "value=2");
}
```

`fn` defines a function and `let` binds an immutable name. `len(data)` returns the byte length, and the single-quoted byte literal `'='` evaluates to `61`. `split_once` returns a `Split` struct holding both offsets: `cut.left_end` marks the end of the left segment and `cut.right_start` marks the start of the right segment.

`slice(data, 0, 3)` copies bytes at offsets 0, 1, and 2—a half-open interval `[0, 3)` that includes the start and excludes the end. Taking the left and right slices therefore skips the first `=` exactly. The main program prints only the two offsets; the test copies both slices to inspect their contents.

`assert` checks that its boolean condition holds (`==` tests equality, `&&` is logical AND). Run this single test, then all `test_` functions, and finally check formatting with `fmt --check` (silent when clean):

```sh
gordon test --locked first_separator
gordon test --locked
gordon fmt --check
```

The test suite should report `6 passed, 0 failed`. One test places every byte value from 0 through 255 in sequence and looks up each one—yet even testing all 256 byte values exercises only a single arrangement. Next, we state the rule that must hold for *every* byte string.

## 3. Specify What Counts as Correct

Look at the declaration of the [search function](../examples/verified_search/src/search.gd). `str` is a byte string, `i64` is a signed 64-bit integer, and `-> Split` returns the two split offsets.

```gordon
struct Split { left_end: i64, right_start: i64 }

fn split_once(data: str, separator: i64, lo: i64, hi: i64) -> Split
    requires separator >= 0 && separator <= 255;
    requires 0 <= lo && lo <= hi && hi <= len(data);
    decreases hi - lo;
    ensures lo <= result.left_end && result.left_end <= result.right_start && result.right_start <= hi;
    ensures result.left_end == hi || data[result.left_end] == separator;
    ensures result.left_end == hi || result.right_start == result.left_end + 1;
    ensures forall(i in lo..result.left_end, data[i] != separator);
```

These clauses attached to the function signature are **contracts**. `requires` states caller preconditions: `separator` must be a valid byte value, and `[lo, hi)` must lie within `data` (empty ranges are allowed). `main` passes `0` and `len(data)` to search the entire input.

`ensures` states postconditions that the function must satisfy on every return, with `result` referring to the return value. Reading the four lines in order:

1. Both offsets lie within `[lo, hi]`, and `left_end` never exceeds `right_start`.
2. Either `left_end == hi` (not found), or `data[left_end]` equals `separator`. Logical OR (`||`) short-circuits, so `data[len(data)]` is never read when `left_end == hi`.
3. If found, the right segment starts immediately after the separator byte.
4. `forall` means "for every index". The range `lo..result.left_end` includes `lo` and excludes `left_end`; every byte `data[i]` inside it must differ from `separator`. An empty range contains no counterexample, so the clause holds vacuously.

The fourth postcondition does double duty. When a match is found, it rules out any earlier occurrence. When `left_end == hi`, it spans the entire search range—proving the separator does not occur—while the first postcondition also forces `right_start == hi`.

## 4. See How the Search Narrows the Range

Trace `a==b`. The midpoint at offset 2 is `=`, yet returning it immediately would be wrong because offset 1 is also `=`. Here is the function body (`if` executes its block when the condition holds; `return` hands back the result and exits the call):

```gordon
if lo == hi {
    return Split(hi, hi);
}
let mid = lo + (hi - lo) / 2;
if exists(i in lo..mid, data[i] == separator) {
    return split_once(data, separator, lo, mid);
}
if data[mid] == separator {
    return Split(mid, mid + 1);
}
return split_once(data, separator, mid + 1, hi);
```

`exists` means "there is at least one index". On `[0, 4)`, `mid` is 2. Because `[0, 2)` contains `=`, the function recurses on `[0, 2)`. On the next call, `mid` is 1, `[0, 1)` contains only `a`, and `data[1] == '='`, so it returns `1 2`. Only when neither the left half nor `mid` matches does it search the right half. The input does not need to be sorted.

`decreases hi - lo` requires the range length to be non-negative and strictly smaller on every recursive call. When `lo == hi`, the function returns immediately; otherwise `lo <= mid` and `mid < hi`, so both recursive branches shrink the remaining bytes and must terminate. Computing the midpoint as `lo + (hi - lo) / 2` also avoids signed overflow from `lo + hi`.

```sh
printf 'a==b' | gordon run --locked -- 61
gordon verify --locked --function split_once --total
```

Look for `verified split_once` and `termination proved` in the output. The verifier checks that every byte index stays in bounds, every return satisfies all four postconditions, and every recursive call decreases the measure. `--total` requires termination proofs as well. Any `unreachable obligations` line simply notes checks that cannot execute on a given path—for example, skipping the right-hand side of `||` when returning on an empty range.

**Why halve the range?** Ordinary Gordon builds check contracts at runtime as well. For an input of `n` bytes, scanning the entire visited prefix with `forall` at every byte of a linear loop would inspect roughly `1 + 2 + … + n` positions when no separator is present. By halving the interval, the `exists` and `forall` scans at each level inspect at most the current slice once, summing to at most `n + n/2 + n/4 + … <= 2n`. Worst-case search time stays O(n) even with runtime contracts enabled. Recursion depth is O(log n), and `read_stdin()` uses O(n) space to hold the input.

## 5. Reading a Failure

Suppose someone writes the empty-range check as `lo > hi`. Create a broken copy inside `target/` without modifying the original source:

```sh
mkdir -p target
sed 's/if lo == hi/if lo > hi/' src/search.gd > target/bad-search.gd
gordon verify --total target/bad-search.gd
```

Verification fails with `cannot prove index bounds` pointing to `data[mid]`. Inspect the values printed after `counterexample`: the key pattern is that `lo`, `hi`, and `len(data)` are all equal. On an empty input, all three are `0`; `0 > 0` is false, so execution proceeds to read `data[0]` even though the input contains zero bytes. Restoring `lo == hi` fixes the defect.

## 6. Verify Tests, the Full Program, and the Binary

```sh
work=$(mktemp -d)
gordon verify --tests --locked --total --timeout-ms 30000 --emit-smt "$work/tests-proof"
gordon replay "$work/tests-proof" --source . --locked
gordon verify --locked --allow-io --total --timeout-ms 30000
mkdir -p target
gordon verify --locked --allow-io --timeout-ms 30000 -o target/verified_search
printf 'key=value=2' | target/verified_search 61
python3 tests/cli.py
```

The first two commands statically verify all six `test_` entry points together with the search and parsing helpers they call, then re-check the recorded proof with `replay --source . --locked`. Because the tests perform no I/O, `--allow-io` is not needed. Calls into the standard library's `int_parse` approach the default 5-second per-query timeout, so `--timeout-ms 30000` gives comfortable headroom.

The next commands verify `main` and all reachable standard library functions. With `-o`, Gordon emits `target/verified_search` only after `main` and every reachable callee pass verification and prove termination. Running the resulting binary prints `3 4`. Finally, the [CLI test script](../examples/verified_search/tests/cli.py) uses Python's standard library to check stdout, stderr routing, exit statuses, and a 1,000,000-byte non-matching input, printing `OK` on success.

Verifying `main` requires `--allow-io`, which models stdin content as arbitrary and assumes standard I/O operations succeed. The proof covers decimal separator parsing (`parse_separator`'s `ghost ensures`), the byte range passed to `split_once`, and the resulting split offsets; it does not prove that a terminal displays the output or that the host has sufficient memory. See [verification scope and counterexamples](verification.md) and [replaying proof records](replay.md) for details.
