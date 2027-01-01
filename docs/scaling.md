# Compile-Time Scaling with Function Count

[bench/scale.py](../bench/scale.py) generates single-file programs of varying sizes from the same integer kernel and measures full from-source build time from compiler launch to a **new executable** in a fresh empty directory (not incremental rebuilds and not warm rebuilds overwriting an existing output). The archived `bench/results/scaling.json` retains the legacy heavy-optimization release flags (Blood `--lto full`, Rattle `--whole-program`, Rust `-O3` without LTO) and legacy dev comparison (default Gordon without DWARF vs. comparator dev builds); do not summarize either legacy track as a general default-release or equivalent-dev pass rate. For each size, the ratio is comparator median divided by Gordon median; if any valid result is missing, the target cannot be marked passed.

## Reproduction

Set up the Linux x86-64 toolchains, precompiled standard libraries, and Rattle wrappers per [Comparator Setup](comparators.md), and build this repository's `bin/gordon` and `bin/gordonc`. Python 3.11+, GNU `strip` and `readelf`, and an executable temporary directory are required. Run from the repository root:

```sh
# Benchmark this repository's Gordon only, ignoring GORDONC
python3 bench/scale.py --output /tmp/gordon-only.json

# Standalone local toolchains; passing a trusted directory sources Blood's env.sh and runs Rattle wrappers
export RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo

# Smoke test including cross-group calls; a single round validates the pipeline only
python3 bench/scale.py --comparators /tmp/gordan-comparators \
  --sizes 1 65 --builds 1 --output /tmp/gordon-scale-smoke.json

# Default release set (gordon blood rattle rust); writes build/scaling.json by default
python3 bench/scale.py --comparators /tmp/gordan-comparators

# Full configuration used for the published report
python3 bench/scale.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust blood-dev rattle-dev rust-debug \
  --builds 3 --output /tmp/gordon-scale.json

# Development configurations only
python3 bench/scale.py --comparators /tmp/gordan-comparators \
  --tools gordon blood-dev rattle-dev rust-debug --output /tmp/gordon-scale-dev.json
```

`--tools` accepts any configuration from the [fixed-workload benchmarks](benchmarks.md) except `rust-nostd`. When `--tools` is omitted, passing `--comparators` runs the four release configurations; otherwise only Gordon runs. Defaults are `--sizes 100 1000 10000 --builds 3`; pass space-separated positive integers for other sizes. Do not mix results across different configurations.

## Program Generation and Validation

Each size `N` generates `N` distinct compute functions, grouping functions, and one entry point. The entry point parses a command-line integer as the initial value. Compute function `i` (from `1` to `N`) takes the previous result and updates:

```text
x = ((x ^ (x >> 11)) * 1103515245 + i) & 2147483647
```

All languages use signed 64-bit integers; intermediate values stay in range for default inputs and sizes. Rattle and Rust share identical source code. Each grouping function sequentially calls up to 64 child functions, grouping hierarchically until a single root remains. Sizes 100, 1,000, and 10,000 require 3, 17, and 161 grouping functions respectively, reaching at most three layers at the largest default size so the benchmark avoids deep expression nesting, long recursion chains, or an entry point with tens of thousands of statements. Every compute function is reachable from the entry point and executes once, though optimizers may still inline or fold code.

Default Gordon builds emit no DWARF debug info and [reroll consecutive isomorphic assignments back into loops](../compiler/reroll.gd). The generated single-argument functions fit this transform because only the constant `i` increments by 1; all steps still execute in source order. Type checking covers every function, while code generation needs to retain only reachable functions and loops. `gordon-scalar` serves solely as an ablation control disabling optional optimizations (including `reroll`, still without DWARF)—it is not a dev build profile—to contrast code size and compile cost. Real projects with heterogeneous logic, multiple modules, or DWARF debug info (`gordon build -g`) cannot extrapolate size or build-time ratios directly from this benchmark.

After each build and strip, the binary runs once each on inputs `0`, `1`, `123456789`, and `2147483647`. A Python oracle computes expected outputs using arbitrary-precision integers with floor division by 2048 and modulo `2^31`, without reading generated code or call trees. Every run must exit 0 with empty stderr and stdout matching the decimal result plus a single LF byte-for-byte.

## Timing and Failure Handling

Tool configurations, timing, and ELF checks reuse [run.py](../bench/run.py). Within each size, tool order rotates per round and tools spawn serially in fresh processes. Both the official 7-suite track and legacy 8-CPU track use pure `new-output` mode (a fresh empty output directory and fresh Blood cache per round, never warm overwrite rebuilds). OS page cache is preserved. `perf_counter_ns()` measures wall-clock build time including wrappers/launcher and linking, excluding source generation, oracle computation, stripping, and runtime validation. Each build and each validation run has a 120-second timeout. Distinguish sampling process affinity (`affinity`, which is all `nproc` reports), container `cpuset`, and effective cgroup `cpu.max`/quota; 8 schedulable logical CPUs inside a VM or container are not 8 dedicated physical cores, and available CPUs do not imply full thread utilization by every tool (for example, Blood caps parallelism based on physical/cgroup memory, and Gordon's compiler is single-threaded).

To evaluate unrestricted cores (such as 8 logical CPUs), Blood's actual default `--release` (without `--lto full`, tracked strictly separately from legacy full LTO), Rattle's standard `-O3` (without `--whole-program`), and real `gordon build -g` against comparable DWARF debug builds, archive same-version supplementary JSON files (`scaling-8cpu.json`, `fair-scaling-1cpu.json`, `fair-scaling-8cpu.json`, and separate `fair-scaling-{1cpu,8cpu}-overwrite.json`) and check them with `tools/bench_report.py --check --require-local`. Never blend them into the single-core 7-suite pass rate, never mix `new-output` with `overwrite`, and never apply results across compiler versions. Under the integrated Linux x86-64 launcher, only memory-staged snapshot fast paths (`-g`, explicit target/backend, export, etc.) are capped at 512 `.gd` files and `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` combined input size (plain `-o`-leading pass-through has been tested to 600 files, and source-first interleaved arguments keep non-snapshot pass-through semantics, neither subject to the snapshot cap). Canonical single-file and contiguous multi-file builds (`<= 512` files) in both `new-output` and `overwrite` modes take the native `-g` path whenever the **combined size of the compiler binary plus all source files** fits within that dynamic cap (with sufficient FDs and anonymous mapping succeeding; in this suite, 100-, 1,000-, and 10,000-function `main.gd` = 1,140,826 B plus `gordonc` totals ~1.80 MiB / 1.89 MB, well under 16 MiB). Project builds (`gordon build --locked`), staged builds exceeding 512 files or the memory budget, non-canonical/symlink/hardlink/special paths, and non-Linux x86-64 hosts still fall back to the Python CLI. Keep `new-output` and `overwrite` tracks separate, and do not extrapolate single-file `-g` timings to project builds, other platforms, or oversized sources.

JSON stores machine metadata, tool versions, commands, script digests, and rounds. `workloads` keys by the decimal string `N`, storing grouping function count, per-file sizes and SHA-256 digests, and expected outputs. `samples` records raw build times, medians, and `build_ratio_to_gordon` per tool. Console ratios are rounded; 10x threshold checks use unrounded medians.

On any build, ELF check, or output verification failure, the script records `failed_round` and `error`, preserves prior valid samples, skips remaining rounds for that tool at that size, and omits its median and ratio. Other tools and subsequent sizes continue, and the script exits non-zero after writing the report. If Gordon fails at a given size, all ratios for that size are omitted. Missing tools at startup or a changing `gordonc` binary during execution abort immediately without writing a report.

These synthetic programs primarily exercise single-file isomorphic small functions and sequential calls (without multi-file dependency resolution, `gordon build --locked` project cold start, or heterogeneous code). The fair supplementary default-release compile pass rate (12/12) and dev comparisons apply strictly to this single-file synthetic scope and do not predict multi-module project builds, incremental builds, or runtime performance. Note also that `fair-scaling-1cpu` and `fair-scaling-8cpu` (`new-output`) reuse medians from earlier windows for unchanged baseline configs (marked `*(reused)*` in reports) rather than interleaving them in the same rounds; normal cross-window drift can produce apparent inversions (for instance, in 8-CPU `new-output` at 10,000 functions, the reused non-`-g` `gordon` median of `19.239 ms` is slightly above the newly measured `gordon-debug` median of `16.904 ms`, without affecting pass/fail status). When comparing non-`-g` against `-g` directly, use the zero-reuse same-window `overwrite` track or a dedicated interleaved re-run. Binary sizes are recorded as auxiliary context only; evaluate runtime and size goals with the [fixed-workload benchmarks](benchmarks.md).
