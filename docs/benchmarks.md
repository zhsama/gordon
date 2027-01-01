# End-to-End Benchmarks

[bench/run.py](../bench/run.py) measures full from-source build time to an executable, whole-process runtime, and stripped ELF size in bytes. Five workloads are reported individually, covering command-line echoing, an integer dependency chain, a prime sieve, in-place heapsort, and repeated byte scanning. Results apply only to the tested inputs, tool versions, and host machine.

## Reproduction

On Linux x86-64, you need Python 3.11 or newer, GNU `strip` and `readelf`, and a temporary directory that permits executing binaries. Only the selected tools must be installed. Gordon uses `bin/gordon` and `bin/gordonc` from this repository. Versions, CPU requirements, precompiled standard libraries, and Rattle wrapper scripts for the other tools are documented in [Comparator Setup](comparators.md). Run the commands below from the repository root.

```sh
# Benchmark Gordon only; writes build/benchmarks.json by default
python3 bench/run.py

# Release configurations and Rust binary-size comparators across all five workloads
python3 bench/run.py --tools gordon blood rattle rust rust-s rust-z rust-nostd \
  --builds 3 --warmups 1 --runs 11 --output build/release.json

# Compare development builds separately
python3 bench/run.py --tools gordon blood-dev rattle-dev rust-debug \
  --output build/dev.json

# Verify direct-syscall vs. stdlib output equivalence; a single sample is not for performance claims
python3 bench/run.py --tools rust-nostd rust \
  --builds 1 --runs 1 --warmups 0 --output build/smoke.json
```

`--tools` and `--workloads` each accept any space-separated subset; when omitted, only Gordon's five workloads run. Every configuration supports all five workloads. The script does not download dependencies or skip missing tools, and its temporary directory defaults to `/tmp` (which must lie outside the repository checkout tree; see [Comparator Setup](comparators.md#temporary-directories-caches-and-release-locks)). When using the standalone tool directory from this test setup, configure the Rust environment before the command (formal collection invokes the toolchain's `bin/rustc` directly to exclude `rustup` proxy overhead) and pass a trusted comparator directory. The script sources `env.sh` in a subshell only for Blood, and invokes `rattle/rattle` and `build-rattle[-dev]` for Rattle.

```sh
RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo \
python3 bench/run.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust rust-s rust-z rust-nostd rust-debug blood-dev rattle-dev \
  --builds 5 --warmups 2 --runs 21 --output build/all.json
```

## Compiler Regression Checks

On Linux x86-64, run `python3 -B build.py` from the repository root, then `python3 -B bench/compiler/check_performance.py` to reproduce the CI checks.

The first six groups check type inference. Each runs the same `gordonc --check` binary on two equal-length sources. The first five declare generic instances with 1 vs. 4,096 type parameters and compare 4,096 repetitions of struct construction, enum construction, pattern matching, argument inference, or field access. The sixth declares 32,000 structs and 32,000 pure functions, comparing functions that all return the same type against functions each returning a distinct type.

The seventh group runs `gordonc --check` on nested field access. Both sources read through 704 nested struct layers 64 times: the control reads from a parameter of known type, while the stress case reads from the result of a `match`, catching repeated re-scans of remaining fields at every layer.

Two groups measure compilation when 2,048 variables read a shared reference that is itself reassigned 2,048 times. Each pair moves the shared declaration from before the readers to after them. One group borrows a parameter, and the other uses a string allocated before the loop. Each executable must return the correct final value after 2,048 iterations under an 8 MiB address space limit. Retaining every iteration’s temporary buffer exceeds this limit.

The next pair matches a 256-field enum returned by a call with 256 arguments. One program names the result before matching, and the other matches the call directly. The compiler should analyze the shared expression once. Both executables must select the same field and finish under the same 8 MiB limit.

The final group compiles once and runs the same executable on a 16-byte string and a 32 KiB string. Each run compares two references to the same string 32,768 times and verifies that every comparison evaluates equal. When both operands refer to the same immutable string, comparison cost must not scale with string length.

The script pins a single CPU, warms up one pair per group, and then measures five alternating pairs of combined user and kernel CPU time. Each pair divides the stress time by the control time; CI fails if the median of the five ratios exceeds 4x. This threshold catches repeated traversals of type tables, full type-argument lists, or string bytes. London routing correctness and performance are checked separately by the Dijkstra benchmark.

## Inputs and Validation

Every language reads the same single command-line argument. The Rust standard-library build and Rattle share `main.rs` in each workload directory. All computations are single-threaded and use 64-bit integers with bounds-checked indexing. Array indices are signed in Gordon and unsigned in Blood and Rust; within the tested ranges all indices are non-negative and representable. Gordon's addition, subtraction, and multiplication wrap; Blood uses `@overflow(wrap)`; the shared `main.rs` hot loops explicitly use `wrapping_*`. All intermediate values remain within their respective types on tested inputs.

`rust-nostd` builds from `nostd.rs` in each directory. The four compute workloads `include!` the same `main.rs`, retaining `i64`, `usize`, `u8`, integer parsing, and array bounds checks. [Shared support code](../bench/nostd) reads arguments from the initial Linux process stack, formats integers with `core`, and issues `write` and `exit` syscalls directly. The three array workloads use `alloc::vec!` backed by anonymous zeroed `mmap` pages released with `munmap`. [echo](../bench/echo/nostd.rs) writes the argument bytes and a trailing LF directly. Error handling for invalid arguments is out of scope.

| Program | Timed Argument | Workload and Stdout (each line terminated with LF) |
| --- | ---: | --- |
| [echo](../bench/echo) | `hello world` | Echoes the single argument plus LF to observe minimal binary size and startup cost |
| [mix](../bench/mix) | 24000000 | Starts from the argument; for each step from 0 upward, XORs with `>> 11`, multiplies by `1103515245`, adds the iteration index, and masks to the low 31 bits; outputs `641509779` |
| [sieve](../bench/sieve) | 10000000 | Allocates `n + 1` zeroed bytes, marks composites from each prime's square up through `n` inclusive, and outputs prime count `664579` and sum `3203324994356` |
| [heapsort](../bench/heapsort) | 400000 | Seeds with `n`, advances `(1664525 * state + 1013904223) mod 2^31`, stores `state >> 12` in a 64-bit array, sorts ascending with an in-place max-heap, then folds from 0 by multiplying by `65599`, adding each element, and keeping the low 31 bits; outputs `1842099052` |
| [scan](../bench/scan) | 2097155 | Fills `n` bytes from index 0 with `(37 * i + (i >> 7) + n) mod 256`; for `q` from 0 to 63 counts occurrences of `(n + 37 * q) mod 256` across the full array; folds from 0 by multiplying by `31`, adding each count, and keeping the low 31 bits; outputs `380565439` |

Every language's `scan` source writes 64 full passes. Default Gordon builds merge read-only queries into a [single histogram pass](../compiler/histogram.gd). In addition, the low 8 bits of the fill formula repeat every 32,768 indices, with all 256 byte values appearing uniformly across each full period. When aliasing and later reads are excluded, [period analysis](../compiler/periods.gd) and [fill optimization](../compiler/fills.gd) retain the full-length allocation: for uniform periods they avoid filling even one full period, filling only the remainder prefix aligned to 16 bytes, writing the 256 buckets via closed-form counts, and counting only the remainder bytes (non-uniform periods fill at most one period). Run `bin/gordon build bench/scan/main.gd --stats -o build/scan` to inspect `histograms=1 periodic=1`. On `scan`'s uniform 32,768-byte periodic input, this folding collapses a 2 MiB fill and 64 full scans into constant-time closed-form counts plus remainder bytes, so end-to-end time primarily reflects process startup rather than scanning 134 MB, whereas comparators execute the full fill and scan. General non-periodic byte-scanning throughput must be measured with [external file counting](streams.md) (`wc`), not extrapolated from `scan`. Across 21 round-robin rounds on Linux x86-64, `scan` (`gordon`) ran in `0.191–0.196 ms` when scheduled first in a round vs. `0.325–0.645 ms` immediately after heavier predecessors (overall median `0.367 ms`, max/min ratio `3.37x`, narrow relative to Rattle's `11.13x`); this records the observed predecessor effect without extrapolating underlying microarchitectural causes.

In `heapsort`, when default Gordon proves all values written to a `vec` fit in unsigned 32-bit integers, it enables compact 4-byte storage (`compact_vec=1`), whereas comparators use 8-byte `i64`. `mix` rewrites into a masked shift recurrence (`shifted_loops=1`). In `sieve`, the source uses one byte per logical flag; when default Gordon proves the array does not escape and is accessed only by strided writes of `1` and reads, it [bit-packs the flags](../compiler/flags.gd), batch-marks short strides, and scans word-by-word for matching indices. Run `bin/gordon build bench/sieve/main.gd --stats -o build/sieve` to confirm `flags=1`. Use `--scalar` to compare with these transformations disabled.

The [Python oracle](../bench/oracle.py) computes reference outputs outside timed regions using arbitrary-precision integers, slice marking, built-in sorting, and `bytes.count`. Each build is checked on timed and extra inputs—25 cases across the five workloads covering the empty string, multi-byte UTF-8 text, zero length, tiny arrays, primes, prime squares, and 15-, 16-, and 17-byte scan boundaries. Every warmup and timed run must also exit with status 0, empty stderr, and byte-identical stdout. Any failure aborts without writing results. Checksums for sorting and scanning can still collide; output verification does not replace algorithmic inspection.

## Sampling Methodology

- **Build**: Defaults to 3 rounds per workload. Each round spawns a new process per tool in a fresh empty directory to compile from source into a **new output file** (not an incremental rebuild and not a warm rebuild overwriting an existing output). Blood receives a fresh absolute `BLOOD_CACHE_DIR` every round. Timing spans command launch to compiler exit, including wrapper/launcher and linking, while excluding downloads, bootstrapping, preinstalled standard libraries, Rattle proofs (`--unproved`), external stripping, and output validation. OS page cache is kept warm. Incremental builds, no-op rebuilds, overwrite rebuilds, and cold-boot systems are not measured.
- **Run**: Uses the final stripped binary from the build phase, with 1 extra warmup round followed by 11 timed rounds. Every sample measures full process execution from Python launch until all output is collected and the process exits, including scheduling, argument parsing, allocation, and I/O. The four compute workloads also run the same binary with argument `0` each round to estimate minimal-work process overhead; this is recorded separately and never subtracted from total time. Pure in-process compute time is not measured.
- **Ordering**: Grouped by workload. Both build and run phases begin in the CLI `--tools` order and rotate the leading tool to the end after each round. Tools run serially and interleaved; wall-clock time is captured with `perf_counter_ns()` and summarized by the median without removing outliers. Reports flag prominent single-round spikes only above fixed thresholds (build: `n > 3` >= 5x, `n <= 3` >= 2.5x; run: >= 10x); the absence of a flag does not imply zero jitter—first-round cold-cache builds and sub-millisecond runs still show ordinary dispersion. Each command has a 120-second timeout. Re-measure on an idle host and inspect raw sample spread, especially for sub-millisecond timings. The script does not lock CPU frequencies or pin affinity; if the caller restricts affinity (for example via `taskset`), child processes inherit it. JSON records both `machine.logical_cpus` (total online logical CPUs) and `machine.affinity` (sampling process affinity set); note that `nproc` reflects only process affinity, container `cpuset` and active cgroup `cpu.max`/quota must be checked separately, and schedulable logical CPUs inside a VM or container are not equivalent to dedicated physical cores. Even when all cores are available, not every tool uses full thread concurrency (for example, Blood caps parallelism by memory/cgroup limits and its `--lto full` link stage is single-threaded; Gordon's compiler is single-threaded).
- **Binary Size**: Records the raw file size for every build. ELFs with section headers are stripped with `strip --strip-all`; sectionless ELFs are kept intact and recorded as `sectionless`. Comparisons use median byte counts and list direct dynamic dependencies from `readelf -Wd`. Shared-library footprint, install size, resident memory, and executable size are separate metrics.

## Configurations and Interpreting Results

| Configuration | Build Specification |
| --- | --- |
| `gordon` | `bin/gordon build FILE.gd -o OUT`; no DWARF debug info by default; no separate dev profile, used as baseline across the legacy 7-suite runs |
| `gordon-scalar` / `gordon-sse2` / `gordon-avx2` | Adds `--scalar`, `--sse2`, or `--avx2`; `--scalar` is solely an ablation control disabling optional optimizations (including `reroll`/SIMD, still without DWARF) and is **not** a dev build profile |
| `blood` / `blood-dev` | `blood build --offline`; legacy heavy-optimization release forces `--release --opt 3 --lto full` (markedly slower than Blood's actual default `--release`); `blood-dev` uses `--dev` (`.symtab` only, no user DWARF). Pinned local toolchain and `BLOOD_CPU=x86-64-v3` |
| `rattle` / `rattle-dev` | Precompiled stdlib, both `--unproved` (proof time excluded, no proof guarantees). Legacy heavy-optimization release adds `-O3 --whole-program --no-fallback`; `rattle-dev` is the default dev build (both `.symtab` only; Rattle has no DWARF flag) |
| `rust` / `rust-debug` | Rust 2024 targeting `x86-64-v3`. Standard release uses `-C opt-level=3 -C strip=symbols` (no LTO); debug uses `-C opt-level=0 -C debuginfo=2` (full DWARF) |
| `rust-s` / `rust-z` | `opt-level=s` and `opt-level=z` respectively, both with `codegen-units=1`, `lto=fat`, `panic=abort`, and `strip=symbols` |
| `rust-nostd` | All five workloads inherit `rust-z`'s Rust 2024, `x86-64-v3`, and optimization flags plus `-C link-arg=-nostartfiles -C relocation-model=static -C link-arg=-static`, linking neither `std` nor C startup files |

In the JSON output, `machine`, `tools`, and `protocol` record platform metadata, timestamps, tool versions, command templates, file digests, and round counts. When `rust-nostd` is enabled, `workloads.<task>.sha256` also includes hashes of the shared `../nostd/` sources. Rattle wrapper scripts record their digest and expected flags; reviewers should verify the wrapper contents. Under `workloads.<task>.samples.<config>`, `builds` stores per-round `build_ns`, `raw_bytes`, `stripped_bytes`, `stripped_sha256`, and `needed`, `run_ns` and `zero_ns` store runtime samples, and `median_*` stores the corresponding medians.

### Verifying Historical Samples

The published samples in `bench/results/` match commit `ab93eb575c17ef71e49ec61e574446e1b004803d`. Because the substring-search benchmark generates its corpus from compiler sources, modifying the compiler and verifying historical samples directly reports `find sources or scripts changed`. In a checkout with full Git history, archive that commit into a temporary directory to verify independently while leaving the working tree untouched:

```sh
snapshot=$(mktemp -d)
git archive ab93eb575c17ef71e49ec61e574446e1b004803d | tar -x -C "$snapshot"
(cd "$snapshot" && python3 -B tools/bench_report.py --check)
```

Running `python3 tools/bench_report.py --check` from the repository root recomputes medians for the seven published datasets (plus the supplementary compile-time comparisons archived in `bench/results/`), covering the fixed workloads, [compile-time scaling](scaling.md), [external file counting](streams.md), [single-threaded matrix multiplication](matmul.md), [text edit distance](edit-distance.md), [substring search](find.md), and [backend comparison](backend-bench.md). It regenerates inputs and reference outputs, verifies source and script manifests, and checks `docs/results.md` and HTML template rendering; if derived `build/benchmarks.html` exists locally (or `--html-out` / `--require-html` is passed), it also checks exact HTML equality (SDK release archives omit derived `build/benchmarks.html` by default, so its absence on a fresh or read-only SDK does not cause failure). Passing `--require-local` checks the local launcher, compiler, and Zig digests, recompiles every Gordon configuration from source (including real `gordon build -g` DWARF verification in supplementary tracks), and verifies every recorded ELF size and digest. The check runs only the local toolchain and never executes commands or binaries embedded in reports. Different C compiler versions may produce different launcher binaries. Digests detect inconsistencies, but cannot prove measurement origin or reproduce original host load.

Ratios are computed per workload and metric as comparator median divided by Gordon median. Runtimes are compared separately against Blood and Rattle release configurations. Build times must explicitly distinguish legacy heavy-optimization releases (Blood `--lto full` / Rattle `--whole-program` / Rust `-O3` without LTO), legacy dev comparisons (default Gordon without DWARF vs. comparator dev builds), and separately archived default-release and real `gordon build -g` (DWARF-verified) fair supplementary comparisons—never combine them into one undifferentiated dev/release pass rate. All five fixed workloads report size ratios separately against standard Rust release, the smaller of `rust-s` and `rust-z`, and direct-syscall `rust-nostd`. Non-periodic external [file counting](streams.md) (`wc`) is excluded from `*-dev` builds (making the legacy dev denominator 8/8 rather than 9/9) and from `rust-s`/`rust-z`/`rust-nostd` size checks (denominators 5/5 and 0/5 rather than 6/6). A claim that Gordon's executable is at most one-tenth the size of a given comparator requires the corresponding ratio to reach 10. Do not apply stdlib ratios to `no_std`, do not carry supplementary samples across compiler versions, and do not extrapolate single-workload results to whole-language claims.
