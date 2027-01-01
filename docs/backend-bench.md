# Linux x86-64 Backend Comparison

[bench/backends.py](../bench/backends.py) measures build time, whole-process runtime, and executable size in bytes for the same Gordon source across three backends: the default custom native backend, LLVM IR, and C11. Each workload records three primary results, plus an explicit-backend build measurement for the native backend to isolate launcher overhead. Raw data are stored separately and excluded from the [cross-language benchmark](benchmarks.md) scores.

## Reproduction

On Linux x86-64, prepare Python 3.11 or newer, GNU `readelf` and `strip`, this repository's `bin/gordon` and `bin/gordonc`, and a temporary directory allowing program execution. Both the LLVM and C backends require Zig 0.17.1. The script locates Zig via `bin/gordon toolchain path zig`, `GORDON_ZIG`, or `--zig PATH`, with `--zig` taking highest precedence. It does not install tools or skip missing backends.

```sh
# Smoke check for commands and artifacts only; reusing an existing Zig global cache avoids first-time musl prep.
ZIG_GLOBAL_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/zig" \
python3 bench/backends.py --workloads echo --builds 1 --warmups 0 --runs 1 \
  --output /tmp/gordon-backends-smoke.json

# Default six workloads using a fresh Zig cache directory retained after preflight warmup.
env -u ZIG_GLOBAL_CACHE_DIR python3 bench/backends.py \
  --builds 3 --warmups 1 --runs 11 --output build/backends.json
```

`--output` is required. `--workloads` takes a space-separated subset and defaults to the five workloads in [oracle.py](../bench/oracle.py) order followed by file counting (`wc`). A single smoke run validates only the pipeline; formal comparisons should be repeated on an idle host while inspecting per-round spread.

## Understanding Build Times

| JSON Key | Release Command | Work Included |
| --- | --- | --- |
| `native.median_build_ns` | `bin/gordon build FILE.gd -o OUT` | [Launcher](../bootstrap/launcher.c) invokes the sibling compiler directly and emits a static ELF |
| `native.median_explicit_build_ns` | `bin/gordon build --backend native --target x86_64-linux FILE.gd -o OUT` | Launcher validates input, explicit backend, and output path, then invokes the same native compiler; every round verifies digest parity with the default path |
| `llvm.median_build_ns` | `bin/gordon build --backend llvm --target x86_64-linux FILE.gd -o OUT` | Launcher, Python CLI, LLVM IR generation, [C runtime](../runtime/llvm.c) compilation, and linking |
| `c.median_build_ns` | `bin/gordon build --backend c --target x86_64-linux FILE.gd -o OUT` | Launcher, Python CLI, C11 generation with runtime, compilation, and linking |

Compare typical user commands with rows 1, 3, and 4; compare explicit backend selection with rows 2, 3, and 4. Staged-snapshot builds for explicit backend/target or `-g` are handled directly by the launcher when given canonical paths, contiguous single- or multi-file inputs (up to 512 `.gd` files), and combined inputs within the dynamic 16 MiB snapshot cap (including atomic replacement of an existing single-hardlink regular output file). Plain `-o`-leading pass-through and interleaved-flag pass-through with source files first retain non-snapshot pass-through semantics (unaffected by the 512-file / 16 MiB cap). Project builds, ambiguous paths, oversized inputs, and other platforms still dispatch through the Python CLI. Both build timings include launching a new process and writing the final executable. Because the two native paths emit byte-identical outputs, only the default binary is timed at runtime.

The script clears `GORDONC`, `GORDON_CLANG`, and `GORDON_CC` overrides so both external backends invoke the same Zig installation. The [target driver](../tools/gordon/targets.py) runs `zig cc -target x86_64-linux-musl` with release `-O2`, strict floating-point flags, `-s`, `-static`, and link-time section garbage collection. The native backend issues Linux syscalls directly, whereas the LLVM and C backends link musl statically. Runtime libraries, instruction selection, and linking all influence results; differences cannot be attributed solely to register allocation or LLVM's optimizer.

## Inputs and Validation

| Workload | Timed Input (Unmodified Source) |
| --- | --- |
| [scan](../bench/scan/main.gd) | 2,097,155 bytes, 64 count queries |
| [echo](../bench/echo/main.gd) | Single argument `hello world` (contains a space) |
| [mix](../bench/mix/main.gd) | 24,000,000 dependent integer steps |
| [sieve](../bench/sieve/main.gd) | Sieve up to 10,000,000 inclusive |
| [heapsort](../bench/heapsort/main.gd) | 400,000 elements |
| [wc](../bench/streams/main.gd) | Fixed 16 MiB input from [external file counting](streams.md) with identical seed and byte mapping |

The first five workloads reuse the oracles and boundary inputs from [run.py](../bench/run.py). `wc` directly reuses the generator and independent oracle from [measure.py](../bench/streams/measure.py), with all binaries reading the same read-only files. Every build checks that the artifact is an x86-64 ELF with no interpreter and no dynamic dependencies. Every main and boundary input must exit 0 with empty stderr and byte-identical stdout. Three failure paths are also checked: `echo` with a missing argument, numeric workloads passed `invalid`, and `wc` opening a nonexistent `missing` path; all three must exit 101 with empty stdout and byte-identical diagnostics. Any failure aborts without writing output.

Default optimizations are kept active for every backend. Periodic scanning can exploit periodicity in the fill formula, the prime sieve can change its flag layout, and file counting can fuse reads with reductions. Identical inputs and outputs therefore do not imply identical executed instructions or memory traffic. `echo` is dominated by process startup, and `wc` retains the OS page cache rather than measuring cold-disk throughput.

## Sampling and JSON

- Each workload performs one preflight build and full validation pass for all four commands; those times are recorded under `preflight` and `explicit_preflight` and excluded from medians. By default, fresh global and local Zig caches are created under a temporary directory, shared between the LLVM and C paths, and retained across all workloads. Only the first Zig compilation may incur full toolchain setup cost, so individual preflight entries should not be read as cold-cache timings. When `ZIG_GLOBAL_CACHE_DIR` is set externally, that directory and its existing contents are reused; `protocol.zig_cache` distinguishes the two modes.
- Each timed build launches a new process writing to a fresh directory and stops when the command exits. Formal numbers reflect end-to-end builds with a warm driver cache, permitting Zig cache reuse. Input generation, validation, extra stripping, and digest computation occur outside timed regions.
- Runtime benchmarks execute the raw artifact from the final build round with 1 extra warmup round and 11 timed rounds by default. Each sample spans process launch through full output capture and exit, with output verified on both warmup and timed runs. Numeric workloads also measure argument `0` and `wc` measures an empty file each round, stored separately as `zero_ns` and never subtracted. Rounds run serially and interleaved, rotating execution order left by one position per round; wall-clock time is measured with `perf_counter_ns()` and summarized by the median without outlier removal.
- Under `workloads.<task>.samples.<backend>`, `builds` and `run_ns` hold raw samples, while `median_build_ns`, `median_run_ns`, and `median_raw_bytes` are the primary metrics. Explicit native builds are stored in `explicit_builds`. Binaries with section headers have a copy stripped via `strip --strip-all` (sectionless binaries are kept intact) and reported as `median_stripped_bytes`. Every build records SHA-256 digests for both raw and stripped binaries.
- `machine`, `tools`, `runner_sha256`, `invocation`, and `protocol` record host details, tool versions and digests, script digest, CLI arguments, and command templates. Each workload stores source digests, inputs, expected outputs, and error contracts. Before writing the JSON, the script re-verifies all tool, script, binary, and input digests. Wall-clock timings will vary across machines and load conditions.
