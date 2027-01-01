# Single-Threaded Matrix Multiplication

[bench/matmul/measure.py](../bench/matmul/measure.py) compares the matrix-multiplication kernels of [Gordon](../bench/matmul/main.gd), Blood, Rattle, and Rust under the [public specification](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/matmul/SPEC.md) from rattle-bench. By default it benchmarks `reordered 256 7`, matching loop order, matrix inputs, and thread count across all four languages. Timing excludes process startup and is reported separately from the [end-to-end report](results.md).

Local timings and speedups across all three variants appear in [Measured Results](results.md#single-threaded-matrix-multiplication), with full per-process outputs in [bench/results/matmul.json](../bench/results/matmul.json). Run `python3 tools/bench_report.py --check --require-local` to verify every process's reported parameters and checksums, recompute medians and sums, and recompile both Gordon configurations to check binary digests.

## Reproduction

On Linux x86-64, prepare Python 3.11 or newer, GNU `strip` and `readelf`, an executable temporary directory, and this repository's `bin/gordon` and `bin/gordonc`. Run from the repository root:

```sh
# Gordon-only smoke check; expected checksum=518001526000
python3 bench/matmul/measure.py --n 128 --reps 2 --procs 1 --output build/matmul-smoke.json

# Using prepared local comparators and public suite sources; writes build/matmul.json by default
export RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo
python3 bench/matmul/measure.py --comparators /tmp/gordan-comparators

# Compare all three variants and include Gordon's scalar build of the same source
python3 bench/matmul/measure.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust --variants naive reordered optimized \
  --n 256 --reps 7 --procs 3 --output build/matmul-all.json
```

On another host, set up the toolchains and precompiled standard libraries per [Comparator Setup](comparators.md), place `blood`, `rattle`, and `rustc` on `PATH`, set `RATTLE_LIB` to the directory holding `core/core.rti` and sibling files, and clone the public suite outside this repository:

```sh
git clone https://github.com/CS21B043/rattle-bench.git /tmp/rattle-bench
git -C /tmp/rattle-bench checkout --detach a90532a1db1208db5f20adeeca50513e45b43c82
python3 bench/matmul/measure.py --suite /tmp/rattle-bench
```

`--comparators DIR` targets a standalone comparator directory: Blood sources trusted `DIR/env.sh`, Rattle uses `DIR/rattle/rattle` and `DIR/rattle-std/*.rti`, and Rust uses the caller's environment. Public sources default to `DIR/rattle-bench-src` and can be overridden with `--suite`. Passing either flag benchmarks all four languages by default; omitting both benchmarks Gordon only. Use `--tools` to select a subset.

The harness copies the selected [public sources](https://github.com/CS21B043/rattle-bench/tree/a90532a1db1208db5f20adeeca50513e45b43c82/matmul), Blood manifest, and specification into a temporary directory and checks every SHA-256 against the pinned commit. Each configuration builds once serially. Every process runs with `THREADS=1`, `BLOOD_THREADS=1`, `BLOOD_JOBS=1`, and external `GORDONC` and `LANG_LABEL` cleared.

| Configuration | Build Command |
| --- | --- |
| `gordon` / `gordon-scalar` | `bin/gordon build main.gd -o OUT` (scalar adds `--scalar`) |
| `blood` | In `blood/`: `blood build --release --opt 3 --lto full --offline -o OUT` with local toolchain pinned, `BLOOD_CPU=x86-64-v3`, and a fresh cache |
| `rattle` | Directly invokes `rattle build --unproved -O3 --whole-program --no-fallback --threads 1` on `rattle/rust-dialect/src/main.rt`, linking precompiled stdlib without proofs (no proof guarantees) |
| `rust` | `rustc -O -C target-cpu=x86-64-v3 -C overflow-checks=yes -C codegen-units=1 rust/matmul.rs -o OUT` |

## Inputs and Verification

Matrices are stored in row-major order with dimension `N` from 1 to 2048. Starting from `s = 42`, matrix `A` is filled completely followed continuously by `B`; each element updates `s = (1103515245 * s + 12345) mod 2^31` and takes `(s >> 16) mod 1000`. Gordon stores 4-byte [`vec32`](language.md) elements read as non-negative `i64`; the other three sources use `i32`. All entries are non-negative, and the maximum dot product is `2048 * 999^2 = 2,043,906,048`, fitting exactly in signed 32-bit integers. In the plain variants (`naive`, `reordered`), Blood and Rattle use their default overflow-checked variants (upstream `-wrapping` variants are not tested), Rust explicitly sets `-C overflow-checks=yes`, and Gordon arithmetic wraps. Overflow checks impede loop reordering and auto-vectorization; in addition, Blood, Rust, and all three comparators' `optimized` implementations target `x86-64-v3` (AVX2). ISA and overflow-check differences substantially affect ratios in both plain and blocked variants.

Each binary sums all elements of `C` from the final repetition. Python independently generates inputs outside the timed region, accumulates column sums of `A`, streams rows of `B`, and sums their products:

```text
sum(C) = Σ_k (Σ_i A[i,k]) × (Σ_j B[k,j])
```

This verifies in O(N^2) time and O(N) auxiliary space, giving `4150875336870` for `N = 256`. Equal sums do not guarantee every entry matches. Each process must exit 0 with empty stderr and print exactly one LF-terminated `RESULT` line. The harness validates language label (`rattle-rust-dialect` for Rattle, `gordon` for both Gordon builds), variant, `N`, rep count, thread count, minimum time, median time, and checksum. Timings must be finite positive numbers with `min <= median` (equal when `--reps 1`). Increase `N` if small matrices round to zero milliseconds.

## Variants and Timing

| Variant | Single-Threaded Kernel |
| --- | --- |
| `naive` | Computes each dot product of row `i` of `A` and column `j` of `B` in `i, j, k` order |
| `reordered` | Zeroes `C`, iterates `i, k, j`, reading `B` contiguously and updating `C` |
| `optimized` | Language-specific optimizations allowed; Gordon tiles `B` in 32-row strips along `k`, while the three comparators pack `B` and run a `4 x 16` SIMD microkernel with edge handling |

Variant names describe the source program. When default Gordon proves read/write disjointness and index validity, it dispatches `naive` to a row-vectorized kernel (`rt_rows32`, using AVX-512 `vpmulld` on capable CPUs) and dispatches both `reordered` and `optimized` to a batched kernel (`rt_batch32` in [runtime/rows.s](../runtime/rows.s), which checks at runtime that inputs fit losslessly in signed 16-bit integers, narrows and packs them, and prefers AVX-512 VNNI `vpdpwssd` or AVX2 `vpmaddwd`). Consequently, `reordered` and `optimized` share the same fast path at runtime. `gordon-scalar` disables these transforms to separate source traversal order from compiler/runtime specialization.

Interpret variant ratios across three distinct layers: (1) **ISA ceiling**: default Gordon may dispatch AVX-512 / AVX-512 VNNI on capable CPUs, while comparators are capped at `x86-64-v3` (AVX2)—compare under a matched ISA ceiling using `--avx2`; (2) **overflow-checking semantics**: comparators retain overflow checks in plain variants while Gordon wraps, and overflow checks inhibit loop reordering and vectorization; (3) **loop rewriting and runtime narrowing**: even with AVX2 and wrapping aligned, Gordon rewrites `naive`'s column-access dot product into a row-vectorized kernel with hoisted bounds checks, and `reordered`/`optimized` dynamically narrow verified 16-bit inputs into 16-bit multiply-accumulate kernels rather than executing 32-bit scalar/vector loops. Ratios therefore capture the combined effect of default language semantics, loop rewriting, and runtime narrowing rather than pure instruction-encoding differences.

Each variant defaults to 3 independent process rounds with tool order rotated left by one per round. Each process warms up the kernel for at least 1 second and then times 7 multiplications with a monotonic clock. Required zeroing and packing are inside the kernel timing; input generation, verification, and printing are outside. `--procs` controls process rounds and `--reps` controls timed iterations per process. Per-command timeout is 120 seconds, and processes completing in under 1 second total are rejected. Ratios use kernel timings only.

The JSON records launch directory and CLI under `invocation`, plus `machine`, `tools`, `runner_sha256`, `protocol`, `upstream`, `sha256`, `input`, and `binaries` (sizes and SHA-256 of measured executables). Any build, verification, or toolchain re-check failure aborts writing the report.

`workloads.<variant>.samples.<tool>.processes` retains each process's raw stdout and parsed millisecond values. Because the public binaries report only min and median, per-iteration samples cannot be recovered. `median_min_ms` is the median of per-process minimums (matching [upstream aggregation](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/common/summarize.py)). This report's `median_ms` is the median of per-process medians, and `ratio_to_gordon` divides it by Gordon's `median_ms` on the same variant (> 1 means Gordon is faster). Ratios are omitted when `gordon` is excluded; do not compare across variants or extrapolate to multithreading.
