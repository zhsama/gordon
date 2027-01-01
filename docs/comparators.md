# Native Performance Comparators

On Linux x86-64, Gordon is compared against [Anomaly Blood](https://github.com/anomalyco/blood/tree/v0.0.26) and [Anthropic Rattle](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56). Both ship self-hosting compilers. Rattle's upstream 10x target is relative to Rust debug builds. The verification checks below only confirm that the comparator toolchains work; they do not establish that Gordon meets performance goals.

## Pinned Toolchains

| Tool | Acquisition and Verification |
| --- | --- |
| Blood 0.0.26 | Download `blood-0.0.26-linux-x86_64.tar.gz` from the [official release page](https://github.com/anomalyco/blood/releases/tag/v0.0.26) and verify against [SHA256SUMS.txt](https://github.com/anomalyco/blood/releases/download/v0.0.26/SHA256SUMS.txt). Keep sibling `std-store/` and `share/` directories intact. Local `blood --version` reports `#9278c48e`, paired with Clang and LLD 19.1.7. |
| Rattle `3237c1496` | Requires AVX2. The [official bootstrap flow](https://github.com/anthropics/rattle/blob/3237c1496/rattle/README.md#building-from-source) uses AnTT and is estimated at 12 cores, 32 GiB RAM, and 4–6 hours. This host uses an [unofficial prebuilt archive](https://github.com/CS21B043/rattle-bench/releases/tag/rattle-3237c1496) paired with the official standard-library source at the same commit. The unpacked `rattle` SHA-256 matches [multiple independent builds](https://github.com/anthropics/rattle/issues/13): `f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0`. |
| Rust 1.101.0 | `rustc -vV` reports `4fe83d837`, LLVM 23.1.8, target `x86_64-unknown-linux-gnu`. Formal local runs invoke the toolchain's `rustc` binary directly (SHA-256 `f7e796f38a878f4be6f05a8cea03f77e5eee535c0a0746589d6f93d1a534526b`) without the `rustup` proxy; when reproducing, prepend the toolchain's `bin/` directory to `PATH` to avoid proxy startup overhead. Record the exact [codegen options](https://doc.rust-lang.org/1.101.0/rustc/codegen-options/index.html) used. |

A development Blood compiler was also built locally from the same release source following the [Blood compiler workflow](https://github.com/anomalyco/blood/blob/v0.0.26/docs/compiler-workflow.md): run `blood load --stage-only .` and `blood build --dev blood.drive.main -o "$OUT"` from the source root, rebuild the standard library into an empty directory with `"$OUT" build --std-store "$DIR"`, and set `BLOOD_STD_STORE="$DIR"` when compiling external projects. Both compilers emitted byte-identical ELFs on the same integer loop. Performance comparisons use the official release binary.

## Building Executables

Blood runs inside a directory containing `package.blood`. Setting `BLOOD_TOOLCHAIN=local` pins the current binary so projects do not auto-switch toolchains. Rust and Rattle can share compatible [Rust-dialect](https://github.com/anthropics/rattle/blob/3237c1496/rattle/tests/dialect/README.md) sources. Full-program optimization examples:

```sh
BLOOD_TOOLCHAIN=local BLOOD_CPU=x86-64-v3 blood build --offline --release --opt 3 --lto full -o app-blood
rustc --edition 2024 -O -C target-cpu=x86-64-v3 -C overflow-checks=yes \
  -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols main.rs -o app-rust
```

Per [upstream instructions](https://github.com/anthropics/rattle/blob/3237c1496/rattle/README.md#building-without-proofs), place the Rattle compiler at `rattle/build/rattle` and precompile the standard library once from `rattle/` using Bazelisk-provided `bazel`:

```bash
bazel build --output_groups=code //library/{core,os,access,heap,global,alloc,std}
export PATH="$PWD/build:$PATH" RATTLE_LIB="$PWD/bazel-bin/library"
```

Save the script below as an executable named `build-rattle` on `PATH`, and add a sibling symlink `build-rattle-dev` to benchmark development builds:

```bash
#!/usr/bin/env bash
set -eu
flags=(-O3 --whole-program --no-fallback)
if [[ ${0##*/} == build-rattle-dev ]]; then flags=(); fi
libs=()
for c in core os access heap global alloc std; do
  libs+=("$c=$RATTLE_LIB/$c/$c.rti")
done
exec rattle build --unproved "${flags[@]}" --crate-name app --output "$2" \
  --library-crates core,os,access,heap,global,alloc,std "${libs[@]}" "app=$1,core,std"
```

`--unproved` skips formal verification, so resulting binaries carry no Rattle safety guarantees. When proofs are needed, benchmark the default `rattle_binary` build separately and report proof time. `--no-fallback` (see [CLI flags](https://github.com/anthropics/rattle/blob/3237c1496/rattle/compiler/cli/src/arguments.rt)) prevents silent fallback if optimization fails. On this host, standard-library artifacts were also built directly from `interface` and `bodies`, yielding byte-identical ELFs to building alongside stdlib source on the integer loop.

Run `python3 bench/run.py --tools blood rattle rust` from the Gordon repository root to check the three comparators, adding `gordon` to include Gordon. The harness times the full process, including startup and I/O. The output JSON is authoritative for the exact flags: in the legacy 7-suite runs, `blood` forces `--release --opt 3 --lto full`, `rattle` enables `-O3 --whole-program --no-fallback`, and `rust` uses `-C opt-level=3` without LTO. For supplementary standard-release comparisons, Blood's actual default release command is `blood build --release --offline` (without `--lto full`), and Rattle's standard release is `rattle build --unproved -O3` (without `--whole-program`).

Debug-information capabilities also differ across tools (verified via `readelf -WS` and `readelf --debug-dump=decodedline`): default `gordon` emits no DWARF, whereas `gordon build -g` emits DWARF 4 line tables and `.symtab` (no variable types or locations); `blood --dev` emits `.symtab` only without user DWARF, while adding `--symbols` (`blood --dev --symbols` / `blood --release --symbols`) emits full DWARF; `rattle 3237c1496` emits only `.symtab`/`.strtab` in every mode and has no DWARF option (marked unsupported in debug comparisons); `rustc` selects no user DWARF, line-table DWARF, or full DWARF via `-C debuginfo=0`, `line-tables-only`, and `2`.

### Temporary Directories, Caches, and Release Locks

Repository benchmark scripts default to `/tmp` (outside the Git checkout tree) and work directly with the commands in each guide. Blood 0.0.26 rejects any explicit `BLOOD_CACHE_DIR` located inside a Git checkout tree; external schedulers or archiving harnesses must place `TMPDIR` and Blood cache directories in a private directory outside the checkout (for example, a `0700` directory under `/tmp`). During initial collection of the 17 formal datasets, an external harness placed `TMPDIR` inside the checkout tree, causing the first Blood build to exit immediately with an error before writing any data; moving `TMPDIR` to a private directory outside the checkout (on the same filesystem as `/tmp`) allowed all tracks to complete cleanly.

Each benchmark script gives Blood a fresh empty `BLOOD_CACHE_DIR` every round, isolating all compiler caches (`objs/`, `v1/ws/`, `toolchain/`, `plan.key`) without reading or writing shared `HOME`. If `TMPDIR` points to a shared temp directory, Blood's link/publish step may leave zero-byte `blood-publish-<uid>/lock.*` files; these are output-path-hashed `flock` publish locks rather than compile caches. Point both `TMPDIR` and `HOME` to isolated private directories if you require zero writes to shared tool directories.

## Selection and Criteria

- **Runtime**: Validate outputs on multiple runtime inputs first. Keep algorithm, integer width, overflow and bounds checking, thread count, and target ISA aligned. [Blood release builds](https://github.com/anomalyco/blood/blob/v0.0.26/docs/guide/perf.md#benchmarks) and Rattle's Rust dialect check overflow by default; use explicit `@overflow(wrap)` and `wrapping_*` where wrapping is required. Following the [benchmark methodology](https://github.com/anomalyco/blood-benchmarks/blob/0e90979cd3e180ba52350dc0aea21c9154237f90/METHODOLOGY.md), warm up and interleave at least 10 rounds, preserve raw samples and medians, and report process startup separately from core compute. Compute `comparator time / Gordon time` per workload; exceeding 10 against both Blood and Rattle satisfies the runtime target for that workload.
- **Build Time**: Measure from compiler launch to executable output, separating full, incremental, and no-op builds. Preinstall standard libraries and exclude downloads and compiler bootstrapping. Full Blood builds use a fresh absolute [`BLOOD_CACHE_DIR`](https://github.com/anomalyco/blood/blob/v0.0.26/docs/compiler-workflow.md#the-cache) outside the project each round. Measure dev, standard release, and whole-program optimization separately while retaining a `rustc -O` baseline rather than comparing only against expensive LTO. Each group evaluates `comparator build time / Gordon build time >= 10`.
- **Binary Size**: Strip functionally equivalent ELFs, measure bytes with `stat -c %s`, and list dynamic dependencies. For Rust, also test `-C opt-level=s` and `z`, retaining the smaller binary. For programs issuing syscalls directly, add a Rust `no_std` comparator; all five fixed workloads include this via `--tools gordon rust-s rust-z rust-nostd`. A 10x reduction requires `Gordon bytes <= Rust bytes / 10`.

The [official Blood benchmark suite](https://github.com/anomalyco/blood-benchmarks/tree/0e90979cd3e180ba52350dc0aea21c9154237f90/benches) includes CLBG and multi-scale compile benchmarks (its homepage reports 0.0.17 numbers). [Rattle's official zlib benchmark](https://github.com/anthropics/rattle/tree/3237c1496/rattle/examples/zlib/benchmark) includes verified code. Historical numbers from either suite must be re-measured on the same host.

## Local Verification

Blood, Rattle, and Rust pass 22 output checks across `echo`, `mix`, `sieve`, and `heapsort` in `bench/`, including the empty string, multi-byte UTF-8 (`U+4F60 U+597D`), and numeric boundaries `0` and `1`. On the community suite, single-threaded [matrix multiplication](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/matmul/SPEC.md) `reordered 128 2` and [edit distance](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein/SPEC.md) `tworow 24 2` produce matching checksums `518001526000` and `51326` across all three tools. These checks verify comparator readiness; side-by-side results including Gordon appear in [Measured Results](results.md).
