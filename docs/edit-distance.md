# Single-Threaded Text Edit Distance

[bench/levenshtein/measure.py](../bench/levenshtein/measure.py) compares [Gordon](../bench/levenshtein/main.gd), Blood, Rattle, and Rust against rattle-bench's [public specification](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein/SPEC.md). Inputs are strings over a four-symbol alphabet; insertions, deletions, and substitutions each cost 1. Every iteration computes the exact Levenshtein distance for all pairs of strings.

By default, the harness selects the upstream [standard size](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein/run.sh) of 50 strings: 1,225 pairs per iteration, `work=101465075`, and `checksum=234871`. At this size, full-table dynamic programming runs comfortably while bit-parallel timings remain well into the millisecond range. Per-variant timings and ratios are reported in [Measured Results](results.md#single-threaded-edit-distance), and complete per-process outputs are archived in [bench/results/edit-distance.json](../bench/results/edit-distance.json).

## Reproduction

On Linux x86-64, prepare Python 3.11 or newer, GNU `strip` and `readelf`, an executable temporary directory, and this repository's `bin/gordon` and `bin/gordonc`. Run from the repository root:

```sh
# Gordon-only smoke check; expected work=15607101 checksum=35361
python3 bench/levenshtein/measure.py --n 20 --reps 2 --procs 1 --output build/edit-distance/smoke.json

# Full comparison with pinned local comparators and public suite sources
export RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo
python3 bench/levenshtein/measure.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust --variants naive tworow optimized \
  --n 50 --reps 7 --procs 3 --output build/edit-distance.json

# Unit-test algorithm, timing, and parsing without external compilers, then verify archived results
python3 -m unittest discover -s tests -p 'test_edit_distance.py' -v
python3 tools/bench_report.py --check --require-local
```

With no flags, only Gordon runs `tworow 50 7` across 3 processes, writing `build/edit-distance.json`. Passing `--comparators DIR` or `--suite ROOT` defaults to all four languages. `--tools` selects a subset; `gordon-scalar` compiles the same Gordon source with `--scalar`.

Comparator setup follows the build configuration in the [matrix multiplication benchmark](matmul.md#reproduction). With `--comparators DIR`, Blood sources trusted `DIR/env.sh`, Rattle uses `DIR/rattle/rattle` and `DIR/rattle-std/*.rti`, and Rust inherits the caller's environment; public sources default to `DIR/rattle-bench-src`. Alternatively, configure `PATH` and `RATTLE_LIB` per [Comparator Setup](comparators.md) and pass `--suite ROOT`, where `ROOT/levenshtein` matches the [pinned commit](https://github.com/CS21B043/rattle-bench/tree/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein).

The harness copies the selected public sources, package manifest, and specification into a temporary directory and checks every SHA-256 digest. Blood builds offline with a fresh cache, Rattle compiles the Rust dialect with `--unproved` (no proof guarantees), and Rust builds `rust/lev.rs` with `-O -C target-cpu=x86-64-v3 -C overflow-checks=yes -C codegen-units=1`. Each configuration builds once serially. Processes run with `THREADS=1`, `BLOOD_THREADS=1`, `BLOOD_JOBS=1`, `LC_ALL=C`, and `GORDONC` and `LANG_LABEL` cleared. Only single-threaded variants are included.

## Inputs and Algorithms

The generator starts at `s = 42`. Each call to `draw(k)` updates `s = (1103515245 * s + 12345) mod 2^31` and returns `(s >> 16) mod k`. Each string first draws length `100 + draw(401)`, then draws that many characters from `"ACGT"[draw(4)]`. All strings share one continuous PRNG stream. Gordon and all three comparators encode the four symbols as `0..3`.

For every pair `i < j`, string `i` (length `m`) is the first argument and string `j` (length `n`) is the second. `work` sums `m * n` (excluding boundary rows and columns), and `checksum` sums all pairwise distances. `N` must be at least 2. Gordon and the harness cap `N` at 8,589,935 so total work fits in a signed 64-bit integer even if every string has length 500. Runtime scales quadratically with `N`, bounded in practice by memory and command timeouts.

| Variant | Work Included per Iteration in Gordon |
| --- | --- |
| `naive` | Allocates a fresh `(m + 1) * (n + 1)` table per pair, initializes borders, fills row by row, reads the bottom-right entry, and frees it |
| `tworow` | Allocates two fresh rows of length `n + 1` per pair, applies the same recurrence while swapping current and previous rows each step, and frees them after each pair |
| `optimized` | Builds per-symbol bitmasks for all strings each iteration (length at most `BLOCKS * 64` bytes) and computes distances with Hyyrö's striped formulation of Myers' bit-parallel algorithm: up to 64 rows per machine word, up to 3 blocks (192 rows) per stripe across columns, two reused buffers carrying horizontal deltas between stripes, and `count_ones` on the final column to sum vertical deltas for the exact distance |

In `naive` and `tworow`, distance against an empty prefix equals the other prefix's length, and each interior cell takes the minimum of top + 1, left + 1, and diagonal + substitution cost (0 when symbols match). Because any prefix pair's distance is bounded by the longer prefix length, `vec32` suffices in Gordon. The three comparators use 64-bit table entries on x86-64; moreover, in `tworow`, upstream Blood and Rattle copy the current row into the previous row element-by-element each iteration, whereas Gordon and Rust swap row references. Gordon's integer arithmetic wraps, while the three comparator builds check overflow in standard recurrences (Blood and Rattle do not use `-wrapping` variants, and Rust enables `-C overflow-checks=yes`). Element width, row copying, allocation, and overflow checks all affect measured times.

## Timing and Verification

Each process generates the strings and computes `work`, then repeatedly runs all pairs for the selected variant until the monotonic clock accumulates at least 1 second of warmup, followed by `--reps` timed iterations. Temporary allocation and reclamation, initialization, mask construction, distance computation, and checksum accumulation are all inside the timed region. Process startup, input generation, `work` accounting, warmup, sample sorting, and printing are outside the timed region.

Outside the timed region, Python independently generates the strings, computes `work`, and calculates the distance sum using arbitrary-precision integers processing one full column per step with bit-counting for the final distance. [Unit tests](../tests/test_edit_distance.py) also verify against cell-by-cell dynamic programming, covering empty strings, block and stripe boundaries, the 512-byte limit and 513-byte overflow rejection, boundary lengths, repeated symbols, and every individual pair (across `--avx2`, `--sse2`, and `--scalar`), using a controllable clock to verify warmup and per-iteration allocation. Matching sums alone cannot guarantee every individual pair is exact.

Each binary must exit 0 with empty stderr and print exactly one LF-terminated `RESULT` line. The harness validates language label, variant, `N`, rep count, thread count, `work`, `checksum`, and both timings. Timings must be finite positive numbers with `min <= median` (equal when `--reps 1`). Comparator outputs round milliseconds to three decimal places; increase `N` if timings round to zero. Each command times out at 120 seconds, and processes whose total runtime is under 1 second are rejected. Before writing JSON, the harness re-verifies toolchain and measured binary digests.

Each variant runs `--procs` independent process rounds, rotating tool order left by one each round. `workloads.<variant>.samples.<tool>.processes` keeps each process's full stdout, minimum time, and median time. Because the public protocol reports only these two summary statistics, individual iteration samples cannot be reconstructed.

- `median_min_ms` is the median of per-process minimum times; `median_ms` is the median of per-process median times.
- Console `Gcells/s` equals `work / median_ms / 1,000,000` (billions of logical DP cells per second).
- `ratio_to_gordon` is `<tool>.median_ms / gordon.median_ms` for the same variant; values above 1 indicate Gordon is faster. Omitted when `gordon` is not selected.

The JSON also records CLI arguments, host metadata, build flags, binary and script digests, upstream commit, input rules, and execution order. `input.expected_work` and `input.expected_checksum` hold Python's independent totals.
