# Gordon 0.1 Benchmark Report

All 7 core suites below were collected **natively on Linux x86-64** and do not substitute for real hardware testing on other target platforms (see the [platform matrix](targets.md) for cross-target native execution vs. emulation boundaries). Across the 6 end-to-end runtime workloads, **2/6** ran at least 10× faster than both Blood and Rattle release builds (below the 10× threshold: CLI echo, Integer dependency chain, Heapsort, File count); the three standalone extended runtime suites scored **2/3** on matrix multiplication (with overflow-check and ISA differences in the first two variants), **0/3** on edit distance, and **2/3** on substring search. Build times must be read by exact flag profile rather than generalized as generic release/dev wins: the legacy heavy-optimization release profile (Blood forced `--lto full`, Rattle `--whole-program`, Rust `-O3` without LTO) passed **9/9**; the legacy dev comparison (default non-DWARF Gordon against comparator dev builds, with `--scalar` used only as a whole-group ablation) passed **8/8** (file count not measured in dev). These 7 core suites ran with affinity restricted to 1/8 logical CPUs, which can constrain parallelism in multi-threaded comparator compilers (even with all cores available, not every tool saturates all threads). Stripped ELF size stayed at or below 1/10 of standard Rust release binaries on **6/6** workloads (ratios 95.23×–545.34×; lowest: File count at 95.23×); on the 5 fixed workloads, Gordon met 1/10 of the smaller of Rust `s`/`z` on **5/5** (80.23×–456.83×) and met 1/10 of direct-syscall Rust `no_std` on **0/5** (1.61×–4.20×). These numbers describe only the stated inputs, tool versions, flags, and machine; they do not imply general speedups for arbitrary programs.

Standalone summary of archived same-version supplemental build tracks (not mixed into the 7 core suites' pass rates): Full-core (8/8 logical CPUs) pure `new-output` same-flags legacy track: legacy heavy-opt **3/3**; legacy dev (non-DWARF Gordon) **2/3** (missed: 10,000 functions). Single-file homogeneous-function `scale.py` fair supplemental comparisons (strictly separated from the 7 core suites, with `new-output` and `overwrite` never mixed): common default release (Group A, Blood default `--release` and Rattle `-O3`, across 4 archived tracks; Rust shown separately as reference) at **12/12**, `--scalar` whole-group ablation **12/12**; non-DWARF dev (Group B, against `blood-dev` and `rattle-dev`; Rust shown separately as reference) at 1-CPU new-output **3/3** (`--scalar` whole-group ablation 2/3), 1-CPU overwrite **3/3** (`--scalar` whole-group ablation 2/3), 8-CPU new-output **2/3** (missed: 10,000 functions; `--scalar` whole-group ablation 2/3), 8-CPU overwrite **2/3** (missed: 10,000 functions; `--scalar` whole-group ablation 2/3); real DWARF debug (Group C, `gordon build -g`) cannot be scored on the dual-target 10× rate because Rattle lacks DWARF support, and `gordon -g` emits only DWARF 4 line tables and function names rather than full DWARF as in `blood --symbols` / `rust-debug`. This comparison measures only single-file homogeneous functions and excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`, so it must not be extrapolated to multi-file projects; `--scalar` is a whole-group ablation disabling multiple optional passes (including `reroll`) and its timing or size deltas cannot be attributed solely to `reroll`.

Ratios are comparator median divided by Gordon median. Values above 1 mean Gordon was faster or smaller. All threshold checks use unrounded medians. Every workload is listed individually rather than averaging over misses.

## Runtime

Full-process wall-clock time in milliseconds, including process startup, I/O, and allocation. CLI echo primarily reflects startup overhead. File count reads a 16 MiB non-periodic synthetic input with the OS page cache warm.

| Workload | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| Periodic scan | 0.367 | 16.370 | 4.081 | 16.160 |
| CLI echo | 0.169 | 0.429 | 0.236 | 0.566 |
| Integer dependency chain | 47.707 | 59.987 | 53.191 | 60.309 |
| Prime sieve | 2.764 | 35.993 | 44.242 | 43.282 |
| Heapsort | 25.366 | 49.675 | 49.182 | 49.898 |
| File count | 2.775 | 17.199 | 41.972 | 56.719 |

The first column below shows Gordon's median time in milliseconds; the remaining columns show runtime speedup ratios.

| Workload | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| Periodic scan | 0.367 | 44.63× | 11.13× | 44.05× |
| CLI echo | 0.169 | 2.54× | 1.39× | 3.35× |
| Integer dependency chain | 47.707 | 1.26× | 1.11× | 1.26× |
| Prime sieve | 2.764 | 13.02× | 16.01× | 15.66× |
| Heapsort | 25.366 | 1.96× | 1.94× | 1.97× |
| File count | 2.775 | 6.20× | 15.13× | 20.44× |

The 4 workloads below the 10× threshold: CLI echo, Integer dependency chain, Heapsort, File count. The 21 runs of Periodic scan spanned 0.191–0.645 ms (max/min ratio 3.37×; zero-argument baseline median 0.172 ms), giving 11.13× over Rattle under both sub-millisecond scheduling variance and the closed-form periodic optimization (see below).

## Source to Executable

Measured in milliseconds. Both the 7 official suites and the legacy 8-CPU track are pure `new-output`: each build writes a **fresh output file** from source in a clean empty directory (not an incremental rebuild and not a warm overwrite of an existing binary). Timing covers the launcher/wrapper and linking, while excluding preinstalled standard libraries, Rattle proofs (`--unproved`), downloads, stripping, and output verification. The Linux x86-64 launcher dispatches by path: regular builds support `-o`-first followed by contiguous `.gd` files directly executing `gordonc` (coexisting with the legacy source-first pass-through path that allows interleaved flags), both bypassing Python without the 512-file cap or staged-snapshot memory budget; the cap of up to 512 contiguous `.gd` files and a combined input (compiler plus all sources) limit of `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` (with sufficient free FDs and successful anonymous mapping) applies only to staged-snapshot fast paths such as `-g`, selected `--target`, explicit native backend, and `--emit-*` (covering canonical `new-output` and single-hardlink regular-file `overwrite`); project builds (`gordon.toml`/`gordon build --locked`) and other uncovered cases (staged fast paths exceeding 512 files or the combined input budget, low FDs, flags interleaved between source files, non-canonical/symlink/multi-hardlink/special paths, external backends, and non-Linux-x86-64 hosts) still fall back to the Python CLI. This single-file comparison excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`. Supplemental comparisons must keep `new-output` and `overwrite` on separate tracks, and single-file timings or pass counts must not be extrapolated to multi-file projects or over-budget large inputs.

### Legacy Heavy-Optimization Release Comparison (Blood full LTO / Rattle whole-program / Rust -O3 without LTO)

This table retains the original 7-suite flags: `blood` forces `--release --opt 3 --lto full` (substantially slower than Blood's actual default `--release`), `rattle` uses `--unproved -O3 --whole-program --no-fallback`, and `rust` uses `-C opt-level=3 -C strip=symbols` (no LTO); `gordon` uses its default non-DWARF build, which triggers `reroll` folding on the single-file homogeneous `scale.py` trees. Do not read this table as a comparison of each tool's default release flags.

| Workload | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| Periodic scan | 0.811 | 3,570.877 | 355.507 | 106.393 |
| CLI echo | 0.625 | 3,347.788 | 306.760 | 72.863 |
| Integer dependency chain | 0.646 | 3,537.975 | 354.584 | 94.032 |
| Prime sieve | 0.751 | 3,501.144 | 376.362 | 98.037 |
| Heapsort | 0.700 | 3,445.960 | 357.950 | 110.364 |
| File count | 0.791 | 3,698.050 | 419.247 | 88.851 |
| 100 functions | 0.810 | 3,572.238 | 354.025 | 128.858 |
| 1,000 functions | 2.072 | 4,437.366 | 383.700 | 463.434 |
| 10,000 functions | 14.525 | 17,884.640 | 765.246 | 9,050.629 |

The first column below shows Gordon's build time in milliseconds; the remaining columns show speedup ratios under the legacy heavy-optimization release profile above.

| Workload | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| Periodic scan | 0.811 | 4,402.90× | 438.34× | 131.18× |
| CLI echo | 0.625 | 5,352.96× | 490.50× | 116.51× |
| Integer dependency chain | 0.646 | 5,476.74× | 548.89× | 145.56× |
| Prime sieve | 0.751 | 4,662.30× | 501.18× | 130.55× |
| Heapsort | 0.700 | 4,921.98× | 511.27× | 157.64× |
| File count | 0.791 | 4,672.49× | 529.72× | 112.26× |
| 100 functions | 0.810 | 4,410.25× | 437.08× | 159.09× |
| 1,000 functions | 2.072 | 2,141.68× | 185.19× | 223.68× |
| 10,000 functions | 14.525 | 1,231.27× | 52.68× | 623.09× |

### Legacy Dev Comparison (Default Non-DWARF Gordon vs. Comparator Dev Builds)

Gordon has no separate dev profile; `gordon` below is still its default build (no DWARF debug info, with `reroll`), compared against `blood-dev` (`.symtab` only, no user DWARF), `rattle-dev` (`.symtab` only, no user DWARF), and `rust-debug` (`-C opt-level=0 -C debuginfo=2`, full DWARF). Under this run's affinity cap, this asymmetric legacy comparison was at least 10× faster than both `blood-dev` and `rattle-dev` on **8/8** workloads. File count was not measured in dev mode. All values are in milliseconds. Debug builds via `gordon build -g` are excluded from the 7 core suites and reported in the fair supplemental tracks below.

| Workload | `gordon` | `blood-dev` | `rattle-dev` | `rust-debug` |
| --- | ---: | ---: | ---: | ---: |
| Periodic scan | 0.811 | 423.897 | 22.108 | 80.455 |
| CLI echo | 0.625 | 407.277 | 17.796 | 66.525 |
| Integer dependency chain | 0.646 | 407.308 | 20.015 | 74.340 |
| Prime sieve | 0.751 | 420.503 | 20.428 | 77.450 |
| Heapsort | 0.700 | 409.496 | 21.137 | 78.867 |
| 100 functions | 0.810 | 448.277 | 22.250 | 90.763 |
| 1,000 functions | 2.072 | 805.232 | 47.528 | 239.713 |
| 10,000 functions | 14.525 | 4,143.002 | 179.293 | 1,861.995 |

Note: these runs were pinned to 1/8 logical CPUs (`[7]`), constraining build parallelism in multi-threaded compilers (Blood, Rattle, Rust), whereas Gordon's compiler is single-threaded; the timings above (including 12.34× vs. `rattle-dev` on 10,000 functions) reflect only this affinity restriction and cannot be equated directly with unrestricted multi-core build speed ratios. `gordon-scalar` serves solely as an ablation reference with optional passes (including `reroll`) disabled (still without DWARF); it is not a dev profile, and because it is a whole-group ablation, total timing or size differences from the default build cannot be attributed solely to `reroll`. On 10,000 functions (a single-file tree of identical single-argument integer functions), `gordon-scalar` built in 18.937 ms and produced 485,151 bytes (compared with 13,539 bytes for default Gordon with `reroll` and 580,768 bytes for Rust release: 42.90× vs. Rust for default Gordon, only 1.20× vs. Rust for `gordon-scalar` whole-group ablation, and 9.47× vs. `rattle-dev` build time for `gordon-scalar`).

## Executable Size

Stripped ELF file size in bytes. Gordon emits standalone sectionless ELFs directly. Shared library sizes are excluded; on the fixed workloads, `gordon`, `rattle`, `rust-nostd` have no dynamic library dependencies; `blood` depends on `libc.so.6`; `rust` depends on `libgcc_s.so.1`, `libc.so.6`, `ld-linux-x86-64.so.2`; `rust-s`, `rust-z` depend on `libgcc_s.so.1`, `libc.so.6`.

| Workload | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| Periodic scan | 1,894 | 124,152 | 146,168 | 342,248 |
| CLI echo | 623 | 119,000 | 125,352 | 339,744 |
| Integer dependency chain | 1,279 | 124,968 | 142,072 | 341,392 |
| Prime sieve | 3,558 | 125,136 | 146,168 | 341,272 |
| Heapsort | 1,763 | 124,024 | 150,264 | 342,200 |
| File count | 3,642 | 134,736 | 179,064 | 346,832 |

Across all 6 end-to-end workloads, standard dynamically linked Rust release binaries are at least 10× larger than Gordon on **6/6** (ratios 95.23×–545.34×; lowest: File count at 95.23×). The table below lists only the 5 fixed workloads that also measured `rust-s`, `rust-z`, and `rust-nostd` (excluding external file count), so the lowest standard Rust ratio shown in this table is Prime sieve at 95.92×, whereas across all 6 workloads above the lowest is File count at 95.23×. On the 5 fixed workloads, Gordon is at most 1/10 the size of the smaller of Rust's `s` and `z` size-optimized builds on **5/5** (80.23×–456.83×). Against direct-Linux-syscall Rust `no_std` (also with no dynamic dependencies), **0/5** met the same 10× target (`rust-nostd` stripped sizes: CLI echo 1,728, Integer dependency chain 5,368, Periodic scan 5,464, Prime sieve 5,736, Heapsort 5,992 bytes; ratios 1.61×–4.20×).

| Workload | `gordon` | `rust` | `rust-s` | `rust-z` | `rust-nostd` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Periodic scan | 1,894 | 180.70× | 150.55× | 150.48× | 2.88× |
| CLI echo | 623 | 545.34× | 457.01× | 456.83× | 2.77× |
| Integer dependency chain | 1,279 | 266.92× | 223.17× | 223.09× | 4.20× |
| Prime sieve | 3,558 | 95.92× | 80.23× | 80.25× | 1.61× |
| Heapsort | 1,763 | 194.10× | 162.45× | 162.57× | 3.40× |

## Scope of Optimizations

The table below compares runtime in milliseconds for the same Gordon source and compiler under different optimization settings. `--scalar` is a whole-group ablation flag (disabling multiple optional transformations at once), not a dev profile, so deltas cannot be attributed solely to SIMD or any single pass.

| Workload | `gordon` | `gordon-scalar` |
| --- | ---: | ---: |
| Periodic scan | 0.367 | 84.625 |
| CLI echo | 0.169 | 0.152 |
| Integer dependency chain | 47.707 | 52.989 |
| Prime sieve | 2.764 | 39.869 |
| Heapsort | 25.366 | 34.360 |
| File count | 2.775 | 65.204 |

- [Periodic scan](benchmarks.md) generates bytes from a known affine-shift formula. The default compiler merges 64 read-only queries into a shared histogram; when all 256 byte values occur uniformly within a period (input length 2,097,155, period 32,768, remainder 3 bytes), the compiler avoids filling even one full period, fills only a 16-byte-aligned remainder prefix, writes the 256 buckets via a closed-form formula, and counts only the trailing remainder bytes (only non-uniform periods fill up to one period). Logical scanned bytes divided by runtime must not be treated as memory bandwidth.
- Prime sieve stores its private flag array as packed bits and merges long-stride marks across cache blocks.
- In Heapsort, the default compiler proves all stored values fit in unsigned 32-bit integers and enables compact 4-byte vector storage (`compact_vec`, vs. 8-byte `i64` in comparators); Integer dependency chain is rewritten into a masked-shift recurrence (`shifted_loops`), but remains bound by per-step data dependencies, while Heapsort remains bound by data-dependent branches and memory accesses.
- [Scaling workloads](scaling.md) consist of many identically shaped single-argument functions, allowing the default build to fold them back into loops (`reroll`). Real projects with heterogeneous function bodies, modules, and call graphs will behave differently in both compile time and binary size.

[File count](streams.md) uses a non-periodic external input unlike Periodic scan. The default configuration streams in chunks and dispatches by CPU capability. `--sse2` and `--avx2` cap the instruction set, while `--scalar` retains the whole file in memory. Values are in milliseconds.

| Workload | `gordon` | `gordon-scalar` | `gordon-sse2` | `gordon-avx2` |
| --- | ---: | ---: | ---: | ---: |
| File count | 2.775 | 65.204 | 3.866 | 2.729 |

Rotation-order disclosure: `bench/streams/measure.py` rotates a fixed 7-tool list left by one each round, so except when scheduled first in a round, each configuration always runs immediately after the same predecessor; predecessor workloads may affect adjacent readings (this split is recorded as observed without asserting an underlying causal mechanism). Breakdown across the 21 raw runs: `gordon` (first in round (3/21 runs): median 2.066 ms, immediately after `rust` (18/21 runs): median 2.958 ms; all-21-run median 2.775 ms); `gordon-avx2` (first in round (3/21 runs): median 3.002 ms, immediately after `gordon-sse2` (18/21 runs): median 2.696 ms; all-21-run median 2.729 ms). All 21 raw runs are retained as measured without dropping outliers or reordering rounds, and all official metrics in this report use the full 21-run medians.

## Single-Threaded Matrix Multiplication

Uses the [public rattle-bench specification](matmul.md) at matrix size 256. Each variant runs 3 processes, warming up for at least 1 second per process before 7 timed repetitions. Values below are medians of per-process medians in milliseconds, timing only the multiplication kernel (excluding process startup and input generation). This suite is scored separately from the end-to-end runtime table above.

| Workload | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Column dot product | 0.804 | 21.773 | 19.698 | 21.745 | 36.569 |
| Row accumulation | 0.156 | 15.277 | 22.905 | 14.683 | 20.122 |
| Blocked optimized | 0.149 | 0.851 | 0.863 | 0.811 | 20.314 |

Within matching variants, **2/3** beat both Blood and Rattle by at least 10×. The first two variants have major baseline and ISA asymmetries: (1) Blood (`BLOOD_CPU=x86-64-v3`), Rust (`-C target-cpu=x86-64-v3`), and all three comparators' `optimized` sources (`i32x8` / `micro_avx2`) target 256-bit AVX2 `i32`, whereas default Gordon dispatches 512-bit instructions at runtime on supporting CPUs — using a row-vector kernel (AVX-512 `vpmulld`) for `naive`, and a batched kernel for `reordered` and `optimized` that checks at runtime whether all inputs fit in signed 16-bit integers (0–999 in this spec) before narrowing and using AVX-512 VNNI (`vpdpwssd`) or AVX2 `vpmaddwd`; (2) in the first two variants, Blood and Rattle use default overflow-checked source (not upstream `-wrapping` variants) and this Rust build explicitly enabled `-C overflow-checks=yes`, whereas Gordon integer arithmetic wraps by default — overflow checks inhibit loop reordering and auto-vectorization in the comparator compilers. On `optimized`, where all three comparators disable hot-loop overflow checks and use explicit SIMD, ratios are `blood` 5.70×, `rattle` 5.79×, `rust` 5.44× (below the 10× threshold). The first column below shows Gordon's time in milliseconds; the remaining columns show speedup ratios.

| Workload | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Column dot product | 0.804 | 27.08× | 24.50× | 27.05× | 45.48× |
| Row accumulation | 0.156 | 97.71× | 146.49× | 93.91× | 128.69× |
| Blocked optimized | 0.149 | 5.70× | 5.79× | 5.44× | 136.18× |

## Single-Threaded Edit Distance

Generates 50 four-letter strings of length 100 to 500 per the [public specification](edit-distance.md). Each repetition computes all pairwise distances across 101,465,075 DP cells, with a total distance checksum of 234,871. Each variant runs 3 processes, warming up for at least 1 second per process before 7 timed repetitions. Values below are medians of per-process medians in milliseconds.

| Workload | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full table | 207.275 | 325.099 | 330.284 | 304.939 | 267.866 |
| Rolling two-row | 126.474 | 163.273 | 292.811 | 126.844 | 179.441 |
| Bit-parallel | 4.194 | 4.142 | 4.638 | 4.061 | 5.919 |

Within matching variants, **0/3** beat both Blood and Rattle by at least 10×. Variants where Gordon was slower than comparators: Bit-parallel (`blood` 0.99×, `rattle` 1.11×, `rust` 0.97×). The first two variants use the same recurrence, but Gordon uses wrapping 32-bit table entries while the three comparators use overflow-checked 64-bit entries (Blood/Rattle do not use `-wrapping` variants, and this Rust build explicitly enabled `-C overflow-checks=yes`); in addition, Blood and Rattle copy arrays element-by-element per row in `tworow`, whereas Gordon and Rust swap row references. Gordon's bit-parallel variant uses a 3-strip (3×64-row) unrolled Myers/Hyyrö implementation per upstream `SPEC.md`, differing from the single-strip loop in upstream Blood, Rattle, and Rust sources; mask construction is included in the timed kernel. The first column below shows Gordon's time in milliseconds; the remaining columns show speedup ratios.

| Workload | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full table | 207.275 | 1.57× | 1.59× | 1.47× | 1.29× |
| Rolling two-row | 126.474 | 1.29× | 2.32× | 1.00× | 1.42× |
| Bit-parallel | 4.194 | 0.99× | 1.11× | 0.97× | 1.41× |

## Substring Search

Finds all match offsets (including overlapping matches) across the [same raw byte inputs](find.md), reusing the same executables across all three inputs. Gordon calls standard-library `str_find` (selecting a second filter byte from the sample, dispatching to wide AVX-512 filtering at runtime when supported); comparator sources filter fixed first/last bytes, and Blood (`BLOOD_CPU=x86-64-v3`) and Rust (`-C target-cpu=x86-64-v3`) cap target ISA differently. Values are in milliseconds and include process startup, file reading, searching, and printing all offsets. Scored separately from the 6 core runtime workloads; single-round build times and sizes are recorded in the raw JSON.

| Workload | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Compiler source | 2.356 | 27.585 | 29.979 | 27.369 | 37.843 |
| Binary data | 1.285 | 9.758 | 12.349 | 9.710 | 22.386 |
| Repeated prefix | 0.318 | 4.386 | 3.232 | 4.422 | 0.914 |

Across the three inputs, **2/3** beat both Blood and Rattle by at least 10×. Below the 10× threshold: Binary data. The first column below shows Gordon's time in milliseconds; the remaining columns show speedup ratios.

| Workload | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Compiler source | 2.356 | 11.71× | 12.72× | 11.61× | 16.06× |
| Binary data | 1.285 | 7.60× | 9.61× | 7.56× | 17.43× |
| Repeated prefix | 0.318 | 13.78× | 10.15× | 13.89× | 2.87× |

## Three Backends from One Gordon Source

Compares [native direct emission, LLVM, and C](backend-bench.md) on Linux x86-64. The latter two optimize and statically link musl via Zig 0.17.1. Each backend runs one preflight build followed by 3 timed builds with the Zig cache preserved. Cross-language compile-speed and size claims above apply only to the default native backend. The table below shows median build times in milliseconds; the `native` column uses the default single-file command.

| Workload | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| Periodic scan | 0.669 | 116.014 | 172.085 |
| CLI echo | 0.567 | 92.819 | 130.168 |
| Integer dependency chain | 0.611 | 105.306 | 151.265 |
| Prime sieve | 0.658 | 109.658 | 166.005 |
| Heapsort | 0.706 | 114.982 | 165.940 |
| File count | 0.670 | 104.946 | 189.461 |

The first LLVM preflight build on the initial workload took 25.81 s to populate target libraries for the first time and is excluded from the medians. The raw JSON also records explicit native-backend selection and verifies identical binaries against the default command on every round.

Each backend's produced executable runs 1 warmup followed by 11 timed runs; values below are full-process medians in milliseconds.

| Workload | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| Periodic scan | 0.253 | 56.624 | 56.685 |
| CLI echo | 0.144 | 0.227 | 0.228 |
| Integer dependency chain | 47.588 | 58.622 | 58.628 |
| Prime sieve | 2.627 | 40.575 | 40.556 |
| Heapsort | 25.520 | 51.207 | 50.932 |
| File count | 1.953 | 25.841 | 25.662 |

Raw executable size in bytes directly from each build, without an extra stripping step.

| Workload | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| Periodic scan | 1,894 | 26,152 | 25,704 |
| CLI echo | 623 | 24,376 | 23,864 |
| Integer dependency chain | 1,279 | 24,760 | 24,296 |
| Prime sieve | 3,558 | 25,848 | 25,112 |
| Heapsort | 1,763 | 25,784 | 24,776 |
| File count | 3,642 | 29,864 | 29,496 |

## Supplemental Build Comparisons (Full-Core and Fair Groups, `new-output` and `overwrite` on Separate Tracks, Not Mixed with the 7 Core Suites)

All supplemental datasets below pass strict same-version `bin/gordon` / `bin/gordonc` and comparator toolchain digest verification and are reported separately: **they do not replace the official single-CPU `scaling.json`, nor are pass rates mixed across groups**. Blood's actual default `--release` (without `--lto full`) and the legacy heavy-optimization group (`--lto full`) stay on separate tracks, and **`new-output` (creating a fresh output file at a canonical path) and `overwrite` (overwriting an existing output file) are strictly separated and never mixed**. Process affinity (`affinity`), container CPU set (`cpuset`), and effective cgroup `cpu.max` quota must also be distinguished separately: schedulable logical CPUs in a VM/container are not equivalent to dedicated physical hardware cores, and available CPU count does not mean every tool runs at full thread saturation (Blood caps concurrency by physical/cgroup memory by default, and Gordon's compiler is single-threaded).

### Same-Host Full-Core (8/8 Logical CPUs) Legacy Heavy-Opt / Legacy Dev Comparison · Pure `new-output`

Uses the original `bench/scale.py` flags (pure `new-output`, all newly measured with zero reuse, 3 builds per scale into fresh empty directories, strictly separated from `overwrite`; process affinity `[0, 1, 2, 3, 4, 5, 6, 7]`, container `cpuset=0-7`, effective `cpu.max` quota `unlimited (max)`, virtualization `KVM`; schedulable logical CPUs are not equivalent to dedicated physical hardware cores). Shown alongside the official single-CPU `scaling.json` without mixing.

| Scale | Tool | 1 CPU (ms) | Full-Core (ms) | Ratio vs. Track `gordon` |
| --- | --- | ---: | ---: | ---: |
| 100 functions | `gordon` | 0.810 | 0.839 | - |
| 100 functions | `gordon-scalar` | 0.797 | 0.767 | 0.91× |
| 100 functions | `blood` | 3,572.238 | 2,604.995 | 3,103.51× |
| 100 functions | `rattle` | 354.025 | 140.558 | 167.46× |
| 100 functions | `rust` | 128.858 | 129.164 | 153.88× |
| 100 functions | `blood-dev` | 448.277 | 372.754 | 444.09× |
| 100 functions | `rattle-dev` | 22.250 | 20.618 | 24.56× |
| 100 functions | `rust-debug` | 90.763 | 87.365 | 104.08× |
| 1,000 functions | `gordon` | 2.072 | 2.053 | - |
| 1,000 functions | `gordon-scalar` | 2.480 | 2.528 | 1.23× |
| 1,000 functions | `blood` | 4,437.366 | 3,127.697 | 1,523.56× |
| 1,000 functions | `rattle` | 383.700 | 136.235 | 66.36× |
| 1,000 functions | `rust` | 463.434 | 470.754 | 229.31× |
| 1,000 functions | `blood-dev` | 805.232 | 505.970 | 246.47× |
| 1,000 functions | `rattle-dev` | 47.528 | 26.350 | 12.84× |
| 1,000 functions | `rust-debug` | 239.713 | 251.795 | 122.65× |
| 10,000 functions | `gordon` | 14.525 | 19.239 | - |
| 10,000 functions | `gordon-scalar` | 18.937 | 20.332 | 1.06× |
| 10,000 functions | `blood` | 17,884.640 | 13,412.494 | 697.14× |
| 10,000 functions | `rattle` | 765.246 | 300.792 | 15.63× |
| 10,000 functions | `rust` | 9,050.629 | 9,158.151 | 476.01× |
| 10,000 functions | `blood-dev` | 4,143.002 | 1,926.556 | 100.14× |
| 10,000 functions | `rattle-dev` | 179.293 | 88.315 | 4.59× |
| 10,000 functions | `rust-debug` | 1,861.995 | 1,873.834 | 97.40× |

- Track-standalone pass count (≥ 10× faster than both Blood and Rattle; Rust shown as reference only, not mixed with the 1-CPU 7-suite results): legacy heavy-opt release **3/3**; legacy dev (non-DWARF Gordon) **2/3** (missed: 10,000 functions).

### Fair Supplemental Comparison: 1 CPU Available · `new-output` (Creating a Non-Existent Output File)

Output mode `new-output`; process affinity `[7]` / online logical CPUs `8` / container `cpuset=0-7` / effective `cpu.max` quota `unlimited (max)` / virtualization `KVM`. All Gordon configurations are built via the real `bin/gordon build` launcher (including real `bin/gordon build -g`), with user-source DWARF verified via `readelf --debug-dump=decodedline` before stripping. This track is a standalone `new-output` track (strictly separated from `overwrite`); by raw per-row `origin`, 6 matching-flag configurations (18/45 rows, marked `*(reused)*` in the tables) are reused from `scaling.json`, while the remaining 9 configurations (27/45 rows) are newly measured in this track (only newly measured configurations are interleaved by round within this track). Reused prior timings and newly measured configurations belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians from different windows; pass rates are not mixed across groups. Launcher path boundaries are the same as above: regular `-o`-first followed by contiguous `.gd` files and legacy source-first invocations both exec `gordonc` directly (not subject to the 512-file cap or snapshot budget); the cap of up to 512 contiguous `.gd` files and a **combined input** (compiler plus all sources) limit of `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` applies only to staged-snapshot fast paths such as `-g`, covering canonical `new-output` and single-hardlink regular-file `overwrite` (for this track's 100, 1,000, 10,000-function workloads, largest `main.gd` = 1,140,826 B plus `gordonc` 745,766 B = 1,886,592 B (1.80 MiB / 1.89 MB), all within the 16 MiB limit); project builds and uncovered cases fall back to the Python CLI. `new-output` and `overwrite` must stay on separate tracks; this single-file homogeneous comparison excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`, so single-file release or `-g` pass counts must not be extrapolated to real multi-file projects, other platforms, or over-budget large inputs.

**Group A: Common Default Release (Blood default `--release` without `--lto full` / Rattle `-O3` without `--whole-program`)**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.810 *(reused)* | 0.797 *(reused)* | 751.856 | 360.907 | 128.858 *(reused)* | `gordon-scalar` 0.98× · Dual target: `blood-release-default` 928.23×; `rattle-release-o3` 445.57× · Reference: `rust` 159.09× | Dual target: `blood-release-default` 943.50×; `rattle-release-o3` 452.90× · Reference: `rust` 161.70× |
| 1,000 functions | 2.072 *(reused)* | 2.480 *(reused)* | 1,803.306 | 399.406 | 463.434 *(reused)* | `gordon-scalar` 1.20× · Dual target: `blood-release-default` 870.36×; `rattle-release-o3` 192.77× · Reference: `rust` 223.68× | Dual target: `blood-release-default` 727.28×; `rattle-release-o3` 161.08× · Reference: `rust` 186.91× |
| 10,000 functions | 14.525 *(reused)* | 18.937 *(reused)* | 12,450.095 | 929.820 | 9,050.629 *(reused)* | `gordon-scalar` 1.30× · Dual target: `blood-release-default` 857.13×; `rattle-release-o3` 64.01× · Reference: `rust` 623.09× | Dual target: `blood-release-default` 657.44×; `rattle-release-o3` 49.10× · Reference: `rust` 477.93× |

- Track Group A dual-target pass count (≥ 10× faster than both `blood-release-default` and `rattle-release-o3`): **3/3** (`--scalar` whole-group ablation: **3/3**; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust` shown as reference only and excluded from the dual-target pass rate.

- Group reuse and timing-window note: entries marked `*(reused)*` (`gordon`, `gordon-scalar`, `rust`) are reused from `scaling.json`, while `blood-release-default`, `rattle-release-o3` are newly measured in this track; reused prior timings and newly measured runs belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows.

**Group B: Non-DWARF Dev Configurations**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.810 *(reused)* | 0.797 *(reused)* | 448.277 *(reused)* | 22.250 *(reused)* | 83.130 | `gordon-scalar` 0.98× · Dual target: `blood-dev` 553.44×; `rattle-dev` 27.47× · Reference: `rust-dev-nodebug` 102.63× | Dual target: `blood-dev` 562.54×; `rattle-dev` 27.92× · Reference: `rust-dev-nodebug` 104.32× |
| 1,000 functions | 2.072 *(reused)* | 2.480 *(reused)* | 805.232 *(reused)* | 47.528 *(reused)* | 209.297 | `gordon-scalar` 1.20× · Dual target: `blood-dev` 388.64×; `rattle-dev` 22.94× · Reference: `rust-dev-nodebug` 101.02× | Dual target: `blood-dev` 324.75×; `rattle-dev` 19.17× · Reference: `rust-dev-nodebug` 84.41× |
| 10,000 functions | 14.525 *(reused)* | 18.937 *(reused)* | 4,143.002 *(reused)* | 179.293 *(reused)* | 1,459.481 | `gordon-scalar` 1.30× · Dual target: `blood-dev` 285.23×; `rattle-dev` 12.34× · Reference: `rust-dev-nodebug` 100.48× | Dual target: `blood-dev` 218.77×; `rattle-dev` 9.47× · Reference: `rust-dev-nodebug` 77.07× |

- Track Group B dual-target pass count (≥ 10× faster than both `blood-dev` and `rattle-dev`): **3/3** (`--scalar` whole-group ablation: **2/3**, missed: 10,000 functions; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust-dev-nodebug` shown as reference only and excluded from the dual-target pass rate (`rust-dev-nodebug` includes prebuilt stdlib debug sections only, with no user `main.rs` DWARF).

- Group reuse and timing-window note: entries marked `*(reused)*` (`gordon`, `gordon-scalar`, `blood-dev`, `rattle-dev`) are reused from `scaling.json`, while `rust-dev-nodebug` is newly measured in this track; reused prior timings and newly measured runs belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows.

**Group C: Real User-Source DWARF Debug (real `gordon build -g`)**

Debug-level disparity: `gordon -g` emits only DWARF 4 line tables + CU/function names + `.symtab` (no local variable types, locations, or `.debug_loc`); `blood-dev-symbols`, `blood-release-symbols`, and `rust-debug` (`-C debuginfo=2`) emit full DWARF (including `.debug_loc`, etc.); `rust-dev-lines` / `rust-release-lines` (`-C debuginfo=line-tables-only`) are closest in debug-info granularity to `gordon -g`. Measured ELF debug sections for each configuration are listed in the configuration table at the end of this report.

| Scale | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, full DWARF) | `blood-release-symbols` (ms, full DWARF) | `rust-dev-lines` (ms, line-tables ref) | `rust-release-lines` (ms, line-tables ref) | `rust-debug` (ms, full DWARF ref) | vs. `gordon-debug` | vs. `gordon-debug-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 1.543 | 1.455 | 949.800 | 3,672.658 | 81.170 | 138.884 | 90.763 *(reused)* | `gordon-debug-scalar` 0.94× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 615.49×; `blood-release-symbols` 2,379.97× · Reference Rust: `rust-dev-lines` 52.60×; `rust-release-lines` 90.00×; `rust-debug` 58.82× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 652.85×; `blood-release-symbols` 2,524.43× · Reference Rust: `rust-dev-lines` 55.79×; `rust-release-lines` 95.46×; `rust-debug` 62.39× |
| 1,000 functions | 2.844 | 3.618 | 1,388.639 | 4,958.552 | 221.285 | 497.996 | 239.713 *(reused)* | `gordon-debug-scalar` 1.27× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 488.33×; `blood-release-symbols` 1,743.74× · Reference Rust: `rust-dev-lines` 77.82×; `rust-release-lines` 175.13×; `rust-debug` 84.30× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 383.83×; `blood-release-symbols` 1,370.57× · Reference Rust: `rust-dev-lines` 61.16×; `rust-release-lines` 137.65×; `rust-debug` 66.26× |
| 10,000 functions | 16.055 | 25.622 | 5,520.849 | 17,676.156 | 1,656.012 | 9,495.393 | 1,861.995 *(reused)* | `gordon-debug-scalar` 1.60× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 343.87×; `blood-release-symbols` 1,100.98× · Reference Rust: `rust-dev-lines` 103.15×; `rust-release-lines` 591.43×; `rust-debug` 115.98× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 215.47×; `blood-release-symbols` 689.89× · Reference Rust: `rust-dev-lines` 64.63×; `rust-release-lines` 370.60×; `rust-debug` 72.67× |

- Unsupported configuration preserved: `rattle-debug` = `unsupported` (rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).) — therefore this group cannot compute a dual-target 10× pass rate against both Blood and Rattle, and unsupported entries must never be counted as passing.

- Group reuse and timing-window note: entries marked `*(reused)*` (`rust-debug`) are reused from `scaling.json`, while `gordon-debug`, `gordon-debug-scalar`, `blood-dev-symbols`, `blood-release-symbols`, `rust-dev-lines`, `rust-release-lines` are newly measured in this track; reused prior timings and newly measured runs belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows.

### Fair Supplemental Comparison: 8 CPUs Available · `new-output` (Creating a Non-Existent Output File)

Output mode `new-output`; process affinity `[0, 1, 2, 3, 4, 5, 6, 7]` / online logical CPUs `8` / container `cpuset=0-7` / effective `cpu.max` quota `unlimited (max)` / virtualization `KVM`. All Gordon configurations are built via the real `bin/gordon build` launcher (including real `bin/gordon build -g`), with user-source DWARF verified via `readelf --debug-dump=decodedline` before stripping. This track is a standalone `new-output` track (strictly separated from `overwrite`); by raw per-row `origin`, 6 matching-flag configurations (18/45 rows, marked `*(reused)*` in the tables) are reused from `scaling-8cpu.json`, while the remaining 9 configurations (27/45 rows) are newly measured in this track (only newly measured configurations are interleaved by round within this track). Reused prior timings and newly measured configurations belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians from different windows; pass rates are not mixed across groups. Launcher path boundaries are the same as above: regular `-o`-first followed by contiguous `.gd` files and legacy source-first invocations both exec `gordonc` directly (not subject to the 512-file cap or snapshot budget); the cap of up to 512 contiguous `.gd` files and a **combined input** (compiler plus all sources) limit of `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` applies only to staged-snapshot fast paths such as `-g`, covering canonical `new-output` and single-hardlink regular-file `overwrite` (for this track's 100, 1,000, 10,000-function workloads, largest `main.gd` = 1,140,826 B plus `gordonc` 745,766 B = 1,886,592 B (1.80 MiB / 1.89 MB), all within the 16 MiB limit); project builds and uncovered cases fall back to the Python CLI. `new-output` and `overwrite` must stay on separate tracks; this single-file homogeneous comparison excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`, so single-file release or `-g` pass counts must not be extrapolated to real multi-file projects, other platforms, or over-budget large inputs.

**Group A: Common Default Release (Blood default `--release` without `--lto full` / Rattle `-O3` without `--whole-program`)**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.839 *(reused)* | 0.767 *(reused)* | 591.988 | 144.724 | 129.164 *(reused)* | `gordon-scalar` 0.91× · Dual target: `blood-release-default` 705.28×; `rattle-release-o3` 172.42× · Reference: `rust` 153.88× | Dual target: `blood-release-default` 771.52×; `rattle-release-o3` 188.62× · Reference: `rust` 168.34× |
| 1,000 functions | 2.053 *(reused)* | 2.528 *(reused)* | 762.426 | 142.025 | 470.754 *(reused)* | `gordon-scalar` 1.23× · Dual target: `blood-release-default` 371.39×; `rattle-release-o3` 69.18× · Reference: `rust` 229.31× | Dual target: `blood-release-default` 301.57×; `rattle-release-o3` 56.18× · Reference: `rust` 186.20× |
| 10,000 functions | 19.239 *(reused)* | 20.332 *(reused)* | 2,937.522 | 256.545 | 9,158.151 *(reused)* | `gordon-scalar` 1.06× · Dual target: `blood-release-default` 152.68×; `rattle-release-o3` 13.33× · Reference: `rust` 476.01× | Dual target: `blood-release-default` 144.48×; `rattle-release-o3` 12.62× · Reference: `rust` 450.43× |

- Track Group A dual-target pass count (≥ 10× faster than both `blood-release-default` and `rattle-release-o3`): **3/3** (`--scalar` whole-group ablation: **3/3**; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust` shown as reference only and excluded from the dual-target pass rate.

- Group reuse and timing-window note: entries marked `*(reused)*` (`gordon`, `gordon-scalar`, `rust`) are reused from `scaling-8cpu.json`, while `blood-release-default`, `rattle-release-o3` are newly measured in this track; reused prior timings and newly measured runs belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows.

**Group B: Non-DWARF Dev Configurations**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.839 *(reused)* | 0.767 *(reused)* | 372.754 *(reused)* | 20.618 *(reused)* | 78.678 | `gordon-scalar` 0.91× · Dual target: `blood-dev` 444.09×; `rattle-dev` 24.56× · Reference: `rust-dev-nodebug` 93.73× | Dual target: `blood-dev` 485.80×; `rattle-dev` 26.87× · Reference: `rust-dev-nodebug` 102.54× |
| 1,000 functions | 2.053 *(reused)* | 2.528 *(reused)* | 505.970 *(reused)* | 26.350 *(reused)* | 198.408 | `gordon-scalar` 1.23× · Dual target: `blood-dev` 246.47×; `rattle-dev` 12.84× · Reference: `rust-dev-nodebug` 96.65× | Dual target: `blood-dev` 200.13×; `rattle-dev` 10.42× · Reference: `rust-dev-nodebug` 78.48× |
| 10,000 functions | 19.239 *(reused)* | 20.332 *(reused)* | 1,926.556 *(reused)* | 88.315 *(reused)* | 1,472.095 | `gordon-scalar` 1.06× · Dual target: `blood-dev` 100.14×; `rattle-dev` 4.59× · Reference: `rust-dev-nodebug` 76.51× | Dual target: `blood-dev` 94.75×; `rattle-dev` 4.34× · Reference: `rust-dev-nodebug` 72.40× |

- Track Group B dual-target pass count (≥ 10× faster than both `blood-dev` and `rattle-dev`): **2/3**; missed: 10,000 functions (`--scalar` whole-group ablation: **2/3**, missed: 10,000 functions; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust-dev-nodebug` shown as reference only and excluded from the dual-target pass rate (`rust-dev-nodebug` includes prebuilt stdlib debug sections only, with no user `main.rs` DWARF).

- Group reuse and timing-window note: entries marked `*(reused)*` (`gordon`, `gordon-scalar`, `blood-dev`, `rattle-dev`) are reused from `scaling-8cpu.json`, while `rust-dev-nodebug` is newly measured in this track; reused prior timings and newly measured runs belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows.

**Group C: Real User-Source DWARF Debug (real `gordon build -g`)**

Debug-level disparity: `gordon -g` emits only DWARF 4 line tables + CU/function names + `.symtab` (no local variable types, locations, or `.debug_loc`); `blood-dev-symbols`, `blood-release-symbols`, and `rust-debug` (`-C debuginfo=2`) emit full DWARF (including `.debug_loc`, etc.); `rust-dev-lines` / `rust-release-lines` (`-C debuginfo=line-tables-only`) are closest in debug-info granularity to `gordon -g`. Measured ELF debug sections for each configuration are listed in the configuration table at the end of this report.

| Scale | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, full DWARF) | `blood-release-symbols` (ms, full DWARF) | `rust-dev-lines` (ms, line-tables ref) | `rust-release-lines` (ms, line-tables ref) | `rust-debug` (ms, full DWARF ref) | vs. `gordon-debug` | vs. `gordon-debug-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 1.644 | 1.555 | 400.639 | 1,281.708 | 78.719 | 135.341 | 87.365 *(reused)* | `gordon-debug-scalar` 0.95× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 243.66×; `blood-release-symbols` 779.52× · Reference Rust: `rust-dev-lines` 47.88×; `rust-release-lines` 82.31×; `rust-debug` 53.13× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 257.67×; `blood-release-symbols` 824.32× · Reference Rust: `rust-dev-lines` 50.63×; `rust-release-lines` 87.04×; `rust-debug` 56.19× |
| 1,000 functions | 3.152 | 3.792 | 551.877 | 1,369.175 | 212.039 | 509.706 | 251.795 *(reused)* | `gordon-debug-scalar` 1.20× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 175.10×; `blood-release-symbols` 434.41× · Reference Rust: `rust-dev-lines` 67.28×; `rust-release-lines` 161.72×; `rust-debug` 79.89× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 145.53×; `blood-release-symbols` 361.06× · Reference Rust: `rust-dev-lines` 55.92×; `rust-release-lines` 134.41×; `rust-debug` 66.40× |
| 10,000 functions | 16.904 | 27.460 | 2,013.043 | 3,824.463 | 1,658.100 | 9,245.204 | 1,873.834 *(reused)* | `gordon-debug-scalar` 1.62× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 119.08×; `blood-release-symbols` 226.24× · Reference Rust: `rust-dev-lines` 98.09×; `rust-release-lines` 546.91×; `rust-debug` 110.85× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 73.31×; `blood-release-symbols` 139.27× · Reference Rust: `rust-dev-lines` 60.38×; `rust-release-lines` 336.68×; `rust-debug` 68.24× |

- Unsupported configuration preserved: `rattle-debug` = `unsupported` (rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).) — therefore this group cannot compute a dual-target 10× pass rate against both Blood and Rattle, and unsupported entries must never be counted as passing.

- Group reuse and timing-window note: entries marked `*(reused)*` (`rust-debug`) are reused from `scaling-8cpu.json`, while `gordon-debug`, `gordon-debug-scalar`, `blood-dev-symbols`, `blood-release-symbols`, `rust-dev-lines`, `rust-release-lines` are newly measured in this track; reused prior timings and newly measured runs belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows.

### Fair Supplemental Comparison: 1 CPU Available · `overwrite` (Overwriting an Existing Output File)

Output mode `overwrite`; process affinity `[7]` / online logical CPUs `8` / container `cpuset=0-7` / effective `cpu.max` quota `unlimited (max)` / virtualization `KVM`. All Gordon configurations are built via the real `bin/gordon build` launcher (including real `bin/gordon build -g`), with user-source DWARF verified via `readelf --debug-dump=decodedline` before stripping. This track is a standalone `overwrite` track (strictly separated from `new-output`); all 15 configurations (45/45 rows) are newly measured with zero reuse and interleaved by round within this track, without reusing prior timings from the `new-output` track; pass rates are not mixed across groups. Launcher path boundaries are the same as above: regular `-o`-first followed by contiguous `.gd` files and legacy source-first invocations both exec `gordonc` directly (not subject to the 512-file cap or snapshot budget); the cap of up to 512 contiguous `.gd` files and a **combined input** (compiler plus all sources) limit of `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` applies only to staged-snapshot fast paths such as `-g`, covering canonical `new-output` and single-hardlink regular-file `overwrite` (for this track's 100, 1,000, 10,000-function workloads, largest `main.gd` = 1,140,826 B plus `gordonc` 745,766 B = 1,886,592 B (1.80 MiB / 1.89 MB), all within the 16 MiB limit); project builds and uncovered cases fall back to the Python CLI. `new-output` and `overwrite` must stay on separate tracks; this single-file homogeneous comparison excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`, so single-file release or `-g` pass counts must not be extrapolated to real multi-file projects, other platforms, or over-budget large inputs.

**Group A: Common Default Release (Blood default `--release` without `--lto full` / Rattle `-O3` without `--whole-program`)**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.825 | 0.799 | 732.000 | 357.696 | 127.875 | `gordon-scalar` 0.97× · Dual target: `blood-release-default` 887.14×; `rattle-release-o3` 433.51× · Reference: `rust` 154.98× | Dual target: `blood-release-default` 915.88×; `rattle-release-o3` 447.55× · Reference: `rust` 160.00× |
| 1,000 functions | 2.055 | 2.502 | 1,787.423 | 441.387 | 460.702 | `gordon-scalar` 1.22× · Dual target: `blood-release-default` 869.66×; `rattle-release-o3` 214.75× · Reference: `rust` 224.15× | Dual target: `blood-release-default` 714.32×; `rattle-release-o3` 176.40× · Reference: `rust` 184.11× |
| 10,000 functions | 15.831 | 19.911 | 12,369.288 | 797.503 | 8,966.420 | `gordon-scalar` 1.26× · Dual target: `blood-release-default` 781.35×; `rattle-release-o3` 50.38× · Reference: `rust` 566.40× | Dual target: `blood-release-default` 621.23×; `rattle-release-o3` 40.05× · Reference: `rust` 450.32× |

- Track Group A dual-target pass count (≥ 10× faster than both `blood-release-default` and `rattle-release-o3`): **3/3** (`--scalar` whole-group ablation: **3/3**; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust` shown as reference only and excluded from the dual-target pass rate.

**Group B: Non-DWARF Dev Configurations**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.825 | 0.799 | 436.382 | 20.419 | 73.210 | `gordon-scalar` 0.97× · Dual target: `blood-dev` 528.87×; `rattle-dev` 24.75× · Reference: `rust-dev-nodebug` 88.73× | Dual target: `blood-dev` 546.00×; `rattle-dev` 25.55× · Reference: `rust-dev-nodebug` 91.60× |
| 1,000 functions | 2.055 | 2.502 | 809.046 | 34.220 | 198.504 | `gordon-scalar` 1.22× · Dual target: `blood-dev` 393.64×; `rattle-dev` 16.65× · Reference: `rust-dev-nodebug` 96.58× | Dual target: `blood-dev` 323.33×; `rattle-dev` 13.68× · Reference: `rust-dev-nodebug` 79.33× |
| 10,000 functions | 15.831 | 19.911 | 4,243.674 | 181.433 | 1,449.774 | `gordon-scalar` 1.26× · Dual target: `blood-dev` 268.07×; `rattle-dev` 11.46× · Reference: `rust-dev-nodebug` 91.58× | Dual target: `blood-dev` 213.13×; `rattle-dev` 9.11× · Reference: `rust-dev-nodebug` 72.81× |

- Track Group B dual-target pass count (≥ 10× faster than both `blood-dev` and `rattle-dev`): **3/3** (`--scalar` whole-group ablation: **2/3**, missed: 10,000 functions; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust-dev-nodebug` shown as reference only and excluded from the dual-target pass rate (`rust-dev-nodebug` includes prebuilt stdlib debug sections only, with no user `main.rs` DWARF).

**Group C: Real User-Source DWARF Debug (real `gordon build -g`)**

Debug-level disparity: `gordon -g` emits only DWARF 4 line tables + CU/function names + `.symtab` (no local variable types, locations, or `.debug_loc`); `blood-dev-symbols`, `blood-release-symbols`, and `rust-debug` (`-C debuginfo=2`) emit full DWARF (including `.debug_loc`, etc.); `rust-dev-lines` / `rust-release-lines` (`-C debuginfo=line-tables-only`) are closest in debug-info granularity to `gordon -g`. Measured ELF debug sections for each configuration are listed in the configuration table at the end of this report.

| Scale | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, full DWARF) | `blood-release-symbols` (ms, full DWARF) | `rust-dev-lines` (ms, line-tables ref) | `rust-release-lines` (ms, line-tables ref) | `rust-debug` (ms, full DWARF ref) | vs. `gordon-debug` | vs. `gordon-debug-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 1.400 | 1.437 | 944.558 | 3,604.803 | 77.216 | 132.574 | 80.900 | `gordon-debug-scalar` 1.03× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 674.89×; `blood-release-symbols` 2,575.62× · Reference Rust: `rust-dev-lines` 55.17×; `rust-release-lines` 94.72×; `rust-debug` 57.80× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 657.25×; `blood-release-symbols` 2,508.31× · Reference Rust: `rust-dev-lines` 53.73×; `rust-release-lines` 92.25×; `rust-debug` 56.29× |
| 1,000 functions | 2.773 | 3.998 | 1,427.591 | 4,831.414 | 212.543 | 526.043 | 238.671 | `gordon-debug-scalar` 1.44× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 514.73×; `blood-release-symbols` 1,742.01× · Reference Rust: `rust-dev-lines` 76.63×; `rust-release-lines` 189.67×; `rust-debug` 86.06× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 357.08×; `blood-release-symbols` 1,208.46× · Reference Rust: `rust-dev-lines` 53.16×; `rust-release-lines` 131.58×; `rust-debug` 59.70× |
| 10,000 functions | 15.458 | 26.175 | 5,663.099 | 17,653.451 | 1,702.295 | 9,297.763 | 1,879.834 | `gordon-debug-scalar` 1.69× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 366.35×; `blood-release-symbols` 1,142.01× · Reference Rust: `rust-dev-lines` 110.12×; `rust-release-lines` 601.48×; `rust-debug` 121.61× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 216.35×; `blood-release-symbols` 674.43× · Reference Rust: `rust-dev-lines` 65.03×; `rust-release-lines` 355.21×; `rust-debug` 71.82× |

- Unsupported configuration preserved: `rattle-debug` = `unsupported` (rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).) — therefore this group cannot compute a dual-target 10× pass rate against both Blood and Rattle, and unsupported entries must never be counted as passing.

### Fair Supplemental Comparison: 8 CPUs Available · `overwrite` (Overwriting an Existing Output File)

Output mode `overwrite`; process affinity `[0, 1, 2, 3, 4, 5, 6, 7]` / online logical CPUs `8` / container `cpuset=0-7` / effective `cpu.max` quota `unlimited (max)` / virtualization `KVM`. All Gordon configurations are built via the real `bin/gordon build` launcher (including real `bin/gordon build -g`), with user-source DWARF verified via `readelf --debug-dump=decodedline` before stripping. This track is a standalone `overwrite` track (strictly separated from `new-output`); all 15 configurations (45/45 rows) are newly measured with zero reuse and interleaved by round within this track, without reusing prior timings from the `new-output` track; pass rates are not mixed across groups. Launcher path boundaries are the same as above: regular `-o`-first followed by contiguous `.gd` files and legacy source-first invocations both exec `gordonc` directly (not subject to the 512-file cap or snapshot budget); the cap of up to 512 contiguous `.gd` files and a **combined input** (compiler plus all sources) limit of `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` applies only to staged-snapshot fast paths such as `-g`, covering canonical `new-output` and single-hardlink regular-file `overwrite` (for this track's 100, 1,000, 10,000-function workloads, largest `main.gd` = 1,140,826 B plus `gordonc` 745,766 B = 1,886,592 B (1.80 MiB / 1.89 MB), all within the 16 MiB limit); project builds and uncovered cases fall back to the Python CLI. `new-output` and `overwrite` must stay on separate tracks; this single-file homogeneous comparison excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`, so single-file release or `-g` pass counts must not be extrapolated to real multi-file projects, other platforms, or over-budget large inputs.

**Group A: Common Default Release (Blood default `--release` without `--lto full` / Rattle `-O3` without `--whole-program`)**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.806 | 0.844 | 598.714 | 151.547 | 128.028 | `gordon-scalar` 1.05× · Dual target: `blood-release-default` 743.07×; `rattle-release-o3` 188.09× · Reference: `rust` 158.90× | Dual target: `blood-release-default` 708.96×; `rattle-release-o3` 179.45× · Reference: `rust` 151.60× |
| 1,000 functions | 2.182 | 2.570 | 790.706 | 158.922 | 479.900 | `gordon-scalar` 1.18× · Dual target: `blood-release-default` 362.40×; `rattle-release-o3` 72.84× · Reference: `rust` 219.95× | Dual target: `blood-release-default` 307.66×; `rattle-release-o3` 61.83× · Reference: `rust` 186.72× |
| 10,000 functions | 15.879 | 20.710 | 3,195.569 | 271.782 | 8,971.944 | `gordon-scalar` 1.30× · Dual target: `blood-release-default` 201.25×; `rattle-release-o3` 17.12× · Reference: `rust` 565.03× | Dual target: `blood-release-default` 154.30×; `rattle-release-o3` 13.12× · Reference: `rust` 433.22× |

- Track Group A dual-target pass count (≥ 10× faster than both `blood-release-default` and `rattle-release-o3`): **3/3** (`--scalar` whole-group ablation: **3/3**; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust` shown as reference only and excluded from the dual-target pass rate.

**Group B: Non-DWARF Dev Configurations**

| Scale | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, ref) | vs. `gordon` | vs. `gordon-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 0.806 | 0.844 | 372.881 | 18.759 | 73.599 | `gordon-scalar` 1.05× · Dual target: `blood-dev` 462.79×; `rattle-dev` 23.28× · Reference: `rust-dev-nodebug` 91.34× | Dual target: `blood-dev` 441.54×; `rattle-dev` 22.21× · Reference: `rust-dev-nodebug` 87.15× |
| 1,000 functions | 2.182 | 2.570 | 518.089 | 28.887 | 201.226 | `gordon-scalar` 1.18× · Dual target: `blood-dev` 237.45×; `rattle-dev` 13.24× · Reference: `rust-dev-nodebug` 92.23× | Dual target: `blood-dev` 201.58×; `rattle-dev` 11.24× · Reference: `rust-dev-nodebug` 78.29× |
| 10,000 functions | 15.879 | 20.710 | 1,991.948 | 127.846 | 1,477.533 | `gordon-scalar` 1.30× · Dual target: `blood-dev` 125.45×; `rattle-dev` 8.05× · Reference: `rust-dev-nodebug` 93.05× | Dual target: `blood-dev` 96.18×; `rattle-dev` 6.17× · Reference: `rust-dev-nodebug` 71.34× |

- Track Group B dual-target pass count (≥ 10× faster than both `blood-dev` and `rattle-dev`): **2/3**; missed: 10,000 functions (`--scalar` whole-group ablation: **2/3**, missed: 10,000 functions; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`); `rust-dev-nodebug` shown as reference only and excluded from the dual-target pass rate (`rust-dev-nodebug` includes prebuilt stdlib debug sections only, with no user `main.rs` DWARF).

**Group C: Real User-Source DWARF Debug (real `gordon build -g`)**

Debug-level disparity: `gordon -g` emits only DWARF 4 line tables + CU/function names + `.symtab` (no local variable types, locations, or `.debug_loc`); `blood-dev-symbols`, `blood-release-symbols`, and `rust-debug` (`-C debuginfo=2`) emit full DWARF (including `.debug_loc`, etc.); `rust-dev-lines` / `rust-release-lines` (`-C debuginfo=line-tables-only`) are closest in debug-info granularity to `gordon -g`. Measured ELF debug sections for each configuration are listed in the configuration table at the end of this report.

| Scale | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, full DWARF) | `blood-release-symbols` (ms, full DWARF) | `rust-dev-lines` (ms, line-tables ref) | `rust-release-lines` (ms, line-tables ref) | `rust-debug` (ms, full DWARF ref) | vs. `gordon-debug` | vs. `gordon-debug-scalar` (whole-group ablation) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 functions | 1.617 | 1.628 | 409.312 | 1,247.835 | 79.411 | 135.558 | 81.387 | `gordon-debug-scalar` 1.01× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 253.14×; `blood-release-symbols` 771.73× · Reference Rust: `rust-dev-lines` 49.11×; `rust-release-lines` 83.84×; `rust-debug` 50.33× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 251.49×; `blood-release-symbols` 766.70× · Reference Rust: `rust-dev-lines` 48.79×; `rust-release-lines` 83.29×; `rust-debug` 50.01× |
| 1,000 functions | 3.087 | 3.995 | 562.033 | 1,404.353 | 223.061 | 514.841 | 242.044 | `gordon-debug-scalar` 1.29× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 182.04×; `blood-release-symbols` 454.87× · Reference Rust: `rust-dev-lines` 72.25×; `rust-release-lines` 166.76×; `rust-debug` 78.40× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 140.69×; `blood-release-symbols` 351.53× · Reference Rust: `rust-dev-lines` 55.84×; `rust-release-lines` 128.87×; `rust-debug` 60.59× |
| 10,000 functions | 17.754 | 28.638 | 2,075.278 | 3,882.644 | 1,633.870 | 9,549.346 | 1,892.705 | `gordon-debug-scalar` 1.61× · Single-comparator Blood (full DWARF): `blood-dev-symbols` 116.89×; `blood-release-symbols` 218.69× · Reference Rust: `rust-dev-lines` 92.03×; `rust-release-lines` 537.87×; `rust-debug` 106.61× | Single-comparator Blood (full DWARF): `blood-dev-symbols` 72.47×; `blood-release-symbols` 135.58× · Reference Rust: `rust-dev-lines` 57.05×; `rust-release-lines` 333.45×; `rust-debug` 66.09× |

- Unsupported configuration preserved: `rattle-debug` = `unsupported` (rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).) — therefore this group cannot compute a dual-target 10× pass rate against both Blood and Rattle, and unsupported entries must never be counted as passing.

## Verification and Provenance

Host CPU: Intel(R) Xeon(R) Processor; platform: `Linux-6.12.115+-x86_64-with-glibc2.41`. The host exposes 8 online logical CPUs, and the 7 core suites ran with process affinity restricted to 1 logical CPU (affinity set `[7]`), which can constrain parallel compilation in multi-threaded compilers and tools; process affinity, container `cpuset`, and effective cgroup `cpu.max` quota must be verified separately, and schedulable logical CPUs inside a VM/container are not equivalent to dedicated physical hardware cores. Start timestamps for the 7 core suites: 2026-12-31T18:47:44, 2026-12-31T18:53:07, 2026-12-31T18:53:36, 2026-12-31T18:55:52, 2026-12-31T18:56:55, 2026-12-31T18:58:46, 2026-12-31T18:58:53 UTC. Tools are interleaved by round with full wall-clock timings retained and no empty-process subtraction. Scheduling noise in shared environments is especially noticeable on sub-millisecond samples. All benchmarks cover native Linux x86-64 code generation and execution only; cross-target verification spans native runs, emulators/compatibility layers (QEMU, Wine, FreeBSD QEMU TCG, Node WASI), and format/link-only checks (macOS Mach-O) — see [platforms and test scope](targets.md). This report also includes 5 same-version-verified supplemental build comparison datasets and 5 metadata files (17 records total including the 7 core suites, presented in a standalone section below and not mixed with the 7 core suites). The following notable single-run spikes were observed in the raw records (no kernel or host tracing was performed to assign root cause, so no unproven attribution is made; all medians retain every raw sample without outlier removal): `fair-scaling-8cpu-overwrite/100/rattle-dev` build peak 44.6 ms (3-run median 18.8 ms, max/min ratio 2.6×); `fair-scaling-8cpu-overwrite/10000/rattle-dev` build peak 209.4 ms (3-run median 127.8 ms, max/min ratio 2.6×).

- [Fixed workloads raw data](../bench/results/linux-x86_64.json): 5 builds, 2 warmups, 21 runs per configuration.
- [File count raw data](../bench/results/streams.json): 5 builds, 2 warmups, 21 runs per configuration.
- [Scaling raw data](../bench/results/scaling.json): 3 builds per configuration, verifying 4 inputs per build without recording runtime.
- [Matrix multiplication raw data](../bench/results/matmul.json): per-process stdout, input checksum, and upstream source digests.
- [Edit distance raw data](../bench/results/edit-distance.json): includes verified DP work count and distance checksum.
- [Substring search raw data](../bench/results/find.json): includes every query and expected offset; 1 warmup and 11 runs per input.
- [Three-backend raw data](../bench/results/backends.json): includes cold preflight builds, warm-cache builds, runtimes, and binary sizes.
- [8-CPU legacy heavy-opt / legacy dev standalone track (`scaling-8cpu.json`)](../bench/results/scaling-8cpu.json) and [metadata](../bench/results/scaling-8cpu-meta.json): `new-output`, 3 builds per scale, affinity `[0, 1, 2, 3, 4, 5, 6, 7]`.
- [1-CPU fair supplemental comparison (`fair-scaling-1cpu.json`)](../bench/results/fair-scaling-1cpu.json) and [metadata](../bench/results/fair-scaling-1cpu-meta.json): `new-output`, 3 builds per scale, affinity `[7]`.
- [8-CPU fair supplemental comparison (`fair-scaling-8cpu.json`)](../bench/results/fair-scaling-8cpu.json) and [metadata](../bench/results/fair-scaling-8cpu-meta.json): `new-output`, 3 builds per scale, affinity `[0, 1, 2, 3, 4, 5, 6, 7]`.
- [1-CPU fair supplemental comparison (overwrite) (`fair-scaling-1cpu-overwrite.json`)](../bench/results/fair-scaling-1cpu-overwrite.json) and [metadata](../bench/results/fair-scaling-1cpu-overwrite-meta.json): `overwrite`, 3 builds per scale, affinity `[7]`.
- [8-CPU fair supplemental comparison (overwrite) (`fair-scaling-8cpu-overwrite.json`)](../bench/results/fair-scaling-8cpu-overwrite.json) and [metadata](../bench/results/fair-scaling-8cpu-overwrite-meta.json): `overwrite`, 3 builds per scale, affinity `[0, 1, 2, 3, 4, 5, 6, 7]`.

Compiler `bin/gordonc` SHA-256: `1b8dea4ea67c34939a87d0bd549e81da3c3d7a297f14f2f79cad6af0e9b7e945`; launcher `bin/gordon` SHA-256: `dca71775ab3e0d16b265106b7c7029bf2f00848b8d77ceafec4a35beb7c68b22`. Rattle uses an unofficial prebuilt binary matching the recorded upstream commit and builds with `--unproved` (proofs skipped). Both matrix multiplication and edit distance pin `THREADS=1`, `BLOOD_THREADS=1`, and `BLOOD_JOBS=1` for building and running. The table below summarizes the actual tool versions and build flags extracted from the raw JSON (including measured ELF debug-section evidence from archived supplemental tracks); see [comparator setup](comparators.md) for provenance and reproduction steps.

| Configuration | Version | Actual Build Flags & Key Environment |
| --- | --- | --- |
| `gordon` | `gordon 0.1.0` | `build`; measured sections: none (sectionless, no user DWARF) |
| `gordon-scalar` | `gordon 0.1.0` | `build --scalar`; measured sections: none (sectionless, no user DWARF) |
| `blood` | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --opt 3 --lto full --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local` |
| `blood-dev` | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --dev --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`; no user-source DWARF, measured sections: .eh_frame, .symtab, .strtab |
| `rattle` | `rattle 3237c1496` | `--unproved -O3 --whole-program --no-fallback` |
| `rattle-dev` | `rattle 3237c1496` | `--unproved`; no user-source DWARF, measured sections: .symtab, .strtab |
| `rust` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=3 -C strip=symbols`; no user-source DWARF, measured sections: .eh_frame |
| `rust-debug` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=2`; user-source DWARF present, measured sections: .debug_gdb_scripts, .eh_frame, .debug_loc, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-s` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=s -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols` |
| `rust-z` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=z -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols` |
| `rust-nostd` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=z -C link-arg=-nostartfiles -C relocation-model=static -C link-arg=-static -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols` |
| `rust (matmul/edit-distance)` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `-O -C target-cpu=x86-64-v3 -C overflow-checks=yes -C codegen-units=1` |
| `rattle (matmul/edit-distance)` | `rattle 3237c1496` | `build --unproved -O3 --whole-program --no-fallback --threads 1` |
| `gordon-debug` *(supplemental)* | `gordon 0.1.0` | `build -g`; user-source DWARF present, measured sections: .debug_line, .debug_abbrev, .debug_info, .symtab, .strtab |
| `gordon-debug-scalar` *(supplemental)* | `gordon 0.1.0` | `build -g --scalar`; user-source DWARF present, measured sections: .debug_line, .debug_abbrev, .debug_info, .symtab, .strtab |
| `blood-release-default` *(supplemental)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`; no user-source DWARF, measured sections: .eh_frame |
| `blood-dev-symbols` *(supplemental)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --dev --symbols --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`; user-source DWARF present, measured sections: .eh_frame, .debug_abbrev, .debug_info, .debug_str, .debug_line, .debug_ranges, .debug_loc, .symtab, .strtab |
| `blood-release-symbols` *(supplemental)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --symbols --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`; user-source DWARF present, measured sections: .eh_frame, .debug_loc, .debug_abbrev, .debug_info, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rattle-release-o3` *(supplemental)* | `rattle 3237c1496` | `--unproved -O3`; no user-source DWARF, measured sections: .symtab, .strtab |
| `rust-dev-nodebug` *(supplemental)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=0`; no user-source DWARF (prebuilt stdlib debug sections only), measured sections: .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-dev-lines` *(supplemental)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=line-tables-only`; user-source DWARF present, measured sections: .debug_gdb_scripts, .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-release-lines` *(supplemental)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=3 -C debuginfo=line-tables-only`; user-source DWARF present, measured sections: .debug_gdb_scripts, .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rattle-debug` *(supplemental)* | `rattle 3237c1496` | `unsupported` (rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).) |

Run `python3 tools/bench_report.py --check` from the repository root to regenerate inputs and reference outputs and verify all 7 core suites (plus any archived supplemental scaling JSONs in the same directory): raw samples, medians, scripts, source manifests, this Markdown report, and HTML template rendering. When the default `build/benchmarks.html` exists locally (or when `--html-out` / `--require-html` is passed), `--check` also verifies that the HTML chart matches the freshly rendered output byte-for-byte (SDK release archives omit the locally derived `build/benchmarks.html`, so freshly unpacked or read-only SDKs do not fail when it is absent; overriding `--markdown-out` without `--html-out`/`--require-html` checks only the specified Markdown file and HTML template renderability). Add `--require-local` to verify local compiler and launcher digests and rebuild every Gordon configuration (including real DWARF checks for `gordon build -g`), matching every recorded ELF size and SHA-256. Run `python3 tools/bench_report.py` to regenerate this report and `build/benchmarks.html` from the raw JSON files. These checks detect drift and inconsistencies; they do not replace re-measuring on your target machine.
