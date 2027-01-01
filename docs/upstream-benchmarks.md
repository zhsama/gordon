# Upstream Cross-Language Benchmark Reproduction Guide (Gordon vs. Grace / Ichor / Blood / C)

This guide explains how to prepare and verify third-party public upstream benchmarks alongside their Gordon ports on the same Linux x86-64 host. All scripts and sources live in [bench/upstream/](../bench/upstream/README.md), and two independent formal measurement runs are reported in [Upstream Benchmark Results](upstream-results.md). This directory is strictly isolated from the existing [end-to-end benchmarks](benchmarks.md), [native performance comparators](comparators.md), [measured results](results.md), `bench/*.py`, `bench/results/*.json`, and the `build.py` release manifest. Neither preparation script **performs formal timing**, and this repository does not redistribute third-party source trees, toolchain binaries, or private host logs.

Pinned upstream commits, archive/seed SHA-256 digests, and official build flags are recorded in [PROVENANCE.md](../bench/upstream/PROVENANCE.md). Per-case Gordon algorithm and backend disclosures are documented in [DIFFERENCES.md](../bench/upstream/gordon/DIFFERENCES.md). Upstream MIT and Revised 3-Clause BSD license notices appear in [THIRD-PARTY-NOTICES.md](../bench/upstream/gordon/THIRD-PARTY-NOTICES.md).

## Scope (167 Entries Across All Backends / 123 Native-Only)

### 1. Gordon Ports ([gordon.py](../bench/upstream/gordon.py), 22 Executable Targets)

All 22 targets (23 `.gd` source files, including shared `std/json_lib`) compile from the **exact same unmodified `.gd` source**. By default `gordon.py` builds `gordon-native` (22 entries); passing `--all-backends` also builds the auxiliary `gordon-llvm` and `gordon-c` backends (66 entries total):

| `--suites` | Directory | Targets | Suite and Role |
| --- | --- | ---: | --- |
| `core` | `gordon/core/` | 5 + 2 | `threeway` Track 1 primary cases: `collatz`, `vec_sum`, `sieve_50m`, `quicksort_2m`, `tail_lcg` (`unmodified`) + 2 algorithmic diagnostic controls `core/controls/{quicksort_2m_ichor_rec,tail_lcg_iter}.gd` (`threeway-control`, `variant_id="control"`, `role="diagnostic"`) |
| `std` | `gordon/std/` | 8 + 1 | `threeway` Track 2 primary cases: `crc32c`, `sha256`, `base64`, `churn`, `mapint`, `heap`, `sort`, `json` (`unmodified`) + isolated variant `json_strict` (`variant_id="strict"`); each package pins the repository's standard library via relative path `../../../../../std` |
| `clbg` | `gordon/clbg/` | 5 + 1 | `blood-clbg` strict 1:1 kernels: `nbody`, `spectral-norm`, `fannkuch-redux`, `mandelbrot`, `binary-trees` (Gordon `binary-trees` marked `exclude_from_ranking`) + isolated variant `binary-trees-arena` (`variant_id="arena"`) |

### 2. Third-Party Upstream Comparators ([prepare.py](../bench/upstream/prepare.py) + [pins.json](../bench/upstream/pins.json), 6 Targets, 101 Entries)

| `--targets` | Suite | Entries | Specification and Role |
| --- | --- | ---: | --- |
| `grace` | `threeway` | 13 | Grace `v0.5.2` (zero-LLVM native static ELF), `role="primary"` (5 pure codegen + 8 stdlib) |
| `grace-0.2.17` | `threeway` | 13 | Grace `v0.2.17` (historical three-way baseline, LLVM + Clang), `role="historical"` |
| `ichor` | `threeway` | 17 | Ichor `v0.20.0` (zero-LLVM native; CLI self-reports `0.13.0`): 13 `primary` + 3 same-case diagnostics (`vec_sum`/`tail_lcg` `--no-alg-opt`, `sha256` `ICHOR_NO_HW_SHA2=1`) + isolated variant `json_strict` (`variant_id="strict"`) |
| `ichor-0.1.0` | `threeway` | 19 | Ichor `v0.1.0` (historical LLVM baseline): 13 `historical` + 5 same-case diagnostics (`--no-alg-opt`, `--arch portable`) + isolated variant `json_strict` |
| `blood-clbg` | `blood-clbg` | 20 | Blood `0.0.26` + Clang C (`clbg-kernels`): 5 strict 1:1 cases (`blood` `primary`, `blood:thin_lto` `diagnostic`, `clang` `reference`, plus 2-case-only `clang:nofma` on `nbody`/`spectral-norm`; `mandelbrot` emits 2,000,013 B binary PBM P4 with `expected_stdout: null`, verified by `expected_stdout_sha256` + byte length) + isolated variant `binary-trees-arena` (`variant_id="arena"`, 3 entries) |
| `blood-threeway` | `threeway` | 19 | Blood `0.0.26` (`egoist/grace/bench/blood`): 13 default overflow-checked `primary` + 6 `@overflow(wrap)` diagnostic variants |

## Environment, Cache Isolation, and Shared JSON Fixture

- **Host and dependencies**: Linux `x86-64-v3`, Python 3.11+, and `git`.
  - Default `native` builds in `gordon.py` require only `bin/gordon` and `bin/gordonc` built via `./build.py` (no Zig required); adding `llvm`/`c` requires Zig `0.17.1` (resolved via `gordon toolchain path zig`, `GORDON_ZIG`, or `--zig`).
  - In `prepare.py`, `grace` and `ichor` are zero-LLVM and do not need `clang`. The remaining 4 targets require `clang` (and sibling `ld.lld`/`lld` for Blood); if system `clang` is absent, pass `--clang` and optional `--clang-libdir` explicitly (versioned names such as `clang-19` are supported).
- **Cache isolation**: Blood `0.0.26` refuses a `BLOOD_CACHE_DIR` inside a Git working tree. Both scripts create isolated cache directories under system `TMPDIR` and write only binaries, `cases.json`, `SHA256SUMS.txt` (plus Gordon's `verification.json`) under `--work-dir`, without modifying the source tree or user home directory.
- **Shared JSON fixture (read-only reuse, refuse overwrite on conflict)**: Unmodified upstream `json` and `json_strict` sources hardcode `/tmp/grace_std_bench/payload.json` (Gordon ports default to the same path and also accept a CLI argument or `--json-fixture` for testing). All languages share the **Grace zero-padded format** (100,000 records, `user_000000`, `7,827,791` B, SHA-256 `3e902759134b5aea659e3c8204569a7fd767aaf81e6aa6afe8815b2c10f4c156`); never mix in the unpadded version generated by Ichor's `run_3way_bench.ichor`. If absent, the fixture is published atomically via temp file + `os.link`; if present with matching hash, it is reused read-only; **any content conflict, non-regular file, or symlink causes an immediate refusal and non-zero exit**.

## Reproduction Commands

### 1. Build and Verify Gordon Ports

```sh
# Default native backend (22 targets, including source fmt/check/lint, independent oracles, and full perturbation checks)
python3 bench/upstream/gordon.py --work-dir build/upstream-gordon

# Add auxiliary llvm and c backends (66 entries; requires Zig 0.17.1); add --check-repro for byte-identical rebuild checks
python3 bench/upstream/gordon.py --all-backends --check-repro --work-dir build/upstream-gordon

# Build a single suite or restrict verification to canonical outputs only
python3 bench/upstream/gordon.py --suites clbg --backends native --verify default --work-dir build/upstream-gordon-clbg
```

`--verify full` (default) does not trust hardcoded answers: on `core/`, it runs pure-Python math oracles, checks `tail_lcg` under a 256 KiB `RLIMIT_STACK` constant-stack guard, and recompiles 19 `.gd` constant-substitution perturbations; on `std/`, it checks RFC 3720, FIPS 180-4, RFC 4648, UTF-8 surrogate handling, `exit 2` on invalid inputs, and peak RSS reclamation on `churn`; on `clbg/`, it runs multi-scale IEEE-754, PBM P4, and tree-depth oracles, verifies omitted-argument defaults, validates `binary-trees-arena` at `N=18`, and checks `exit 2` on invalid arguments.

### 2. Prepare Third-Party Upstream Comparators (Offline by Default; Pass `--fetch` to Download)

```sh
# Fetch and prepare all 101 entries online (append --clang /path/to/clang --clang-libdir /path/to/lib if needed)
python3 bench/upstream/prepare.py --fetch --work-dir build/upstream-work

# Prepare only the zero-LLVM native subset (no clang or Blood required)
python3 bench/upstream/prepare.py --fetch --targets grace ichor --work-dir build/upstream-zero-llvm
```

In restricted networks, pass read-only local checkouts matching `pins.json` commits along with pre-downloaded archives/binaries and omit `--fetch` for fully offline execution (**verification caveat**: `--fetch` and `--blood-tar` verify both `tar_sha256` and extracted `bin_sha256`; passing a custom `--blood-bin` skips `pins.json`'s `bin_sha256` check to allow locally built binaries and checks only executability plus `0.0.26` in `blood --version`, whereas `--grace-bin` and `--grace-0217-bin` always enforce `bin_sha256`. Prefer `--fetch` or `--blood-tar` for strict official-release reproduction, or check a custom `blood` binary against `pins.json` beforehand):

```sh
python3 bench/upstream/prepare.py \
  --work-dir build/upstream-repro \
  --grace-src /path/to/grace-src \
  --ichor-src /path/to/ichor-src \
  --blood-benchmarks-src /path/to/blood-benchmarks-src \
  --grace-bin /path/to/grace-v0.5.2/grace \
  --grace-0217-bin /path/to/grace-v0.2.17/grace \
  --blood-tar /path/to/blood-0.0.26-linux-x86_64.tar.gz \
  --clang /path/to/clang \
  --clang-libdir /path/to/llvm-libdir
```

### 3. Offline Self-Tests and Checksum Verification

```sh
PYTHONPATH=bench/upstream python3 -B -m unittest discover -s bench/upstream -p 'test_*.py' -v
(cd bench/upstream/gordon && sha256sum -c SHA256SUMS.txt)
(cd build/upstream-gordon && sha256sum -c SHA256SUMS.txt)
(cd build/upstream-work && sha256sum -c SHA256SUMS.txt)
```

### 4. Single-Core Harness, Errata Rendering, and Strict Historical Audit (`upstream_bench`)

Both `gordon.py` and `prepare.py` emit top-level JSON arrays (`cases.json`) conforming to the `upstream-bench-v2` contract. The current [bench/upstream/upstream_bench/](../bench/upstream/upstream_bench) package is an errata release built on top of the frozen measurement baseline; `validate` and `run` accept both `--cases A B` and repeated `--cases A --cases B`:

```sh
# Validate manifests
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli validate \
  --require-oracle \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json

# Formal single-core sampling on an idle CPU (2 warmups + 11 interleaved rounds, written under build/)
taskset -c 2 env PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli run \
  --mode formal --cpu 2 --warmups 2 --runs 11 \
  --gordon-sdk . --gordon-source-rev ab93eb575c17ef71e49ec61e574446e1b004803d \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json \
  --output-dir build/upstream-formal

# Strictly recompute archived historical JSON (leaves labels and input files untouched; reports runner status HISTORICAL)
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run2.json

# Default errata rendering with round-trip verification (refreshes stale labels with Errata Display Note; input JSON unchanged)
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli report \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --md build/upstream-run1.md --html build/upstream-run1.html
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --refresh-disclosures \
  --md build/upstream-run1.md --html build/upstream-run1.html
```

- **Errata CLI report verification and `runner_sha256` flags (current errata CLI only; do not pass to the frozen commit)**:
  - Verify `--md`/`--html` produced by default `report` using `verify-results --input <raw.json> --refresh-disclosures --md ... --html ...`; if rendered with `--preserve-stored-labels`, omit `--refresh-disclosures`; if a refreshed JSON was exported via `--json-out <refreshed.json>`, verify it directly with `verify-results --input <refreshed.json> --md ... --html ...`.
  - `verify-results --require-runner-match` enforces byte-for-byte equality between all 14 on-disk runner files and the JSON's `runner_sha256`—use it for **fresh runs produced by this errata tree**; running it against historical `run1`/`run2` on the errata tree accurately reports `HISTORICAL` and exits non-zero.
- **Exact audit against the frozen measurement commit**: The frozen commit that introduced both raw JSON archives is `882b079255aae34ce808f79d8be5326fa48fb817` (also locatable via `git log --diff-filter=A --format=%H -n 1 -- bench/upstream/results/linux-x86_64-run1.json`; **never use `HEAD~1`**). Frozen CLI `v0.2.0` at that commit **does not have `--require-runner-match` or `--refresh-disclosures`**. Export it to a temporary directory via `git archive`, run frozen `verify-results`, and independently verify all 14 `runner_sha256` digests:

```sh
MEAS_COMMIT=882b079255aae34ce808f79d8be5326fa48fb817
git diff --exit-code "$MEAS_COMMIT" HEAD -- \
  bench/upstream/results/linux-x86_64-run1.json bench/upstream/results/linux-x86_64-run2.json
TMP_VERIFY=$(mktemp -d)
git archive "$MEAS_COMMIT" bench/upstream | tar -x -C "$TMP_VERIFY"
for f in linux-x86_64-run1.json linux-x86_64-run2.json; do
  PYTHONPATH="$TMP_VERIFY/bench/upstream" python3 -B -m upstream_bench.cli verify-results \
    --input "$TMP_VERIFY/bench/upstream/results/$f"
done
python3 -B - "$TMP_VERIFY/bench/upstream" <<'PY'
import hashlib, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
for name in ("linux-x86_64-run1.json", "linux-x86_64-run2.json"):
    stored = json.loads((root / "results" / name).read_text(encoding="utf-8"))["runner_sha256"]
    for rel, exp in sorted(stored.items()):
        got = hashlib.sha256((root / "upstream_bench" / rel).read_bytes()).hexdigest()
        assert got == exp, f"{name}: {rel} mismatch"
    print(f"{name}: runner_sha256 MATCH ({len(stored)}/{len(stored)})")
PY
rm -rf "$TMP_VERIFY"
```

The two independent formal datasets collected against pinned release `ab93eb575c17ef71e49ec61e574446e1b004803d` are archived unmodified at [linux-x86_64-run1.json](../bench/upstream/results/linux-x86_64-run1.json) and [linux-x86_64-run2.json](../bench/upstream/results/linux-x86_64-run2.json) (retaining original auto-labels, heuristic ranks, sanitized `<repo>/build/...` placeholders, and historical reference digests with zero private data). Full analysis appears in [docs/upstream-results.md](upstream-results.md).

## Fairness Disclosures and Non-Reproducible Boundaries

Keep all tracks strictly separated when reading or summarizing reports: never compute a cross-track geometric mean across Track 1, Track 2, and CLBG; never report throughput speedups on `< 10 ms` folded cases; keep isolated variants (`json_strict`, `binary-trees-arena`, `threeway-control`) separate; and note that `peak_rss_kib`/`peak_rss_mib` in reports is the **median of per-run peak RSS (`ru_maxrss`) across 11 rounds**, not the 11-round maximum. Where automated labels, heuristic tie/uncertain tags, or early rendered reports from the two historical JSON archives diverge from verified behavior, this section and Section 4 of [docs/upstream-results.md](upstream-results.md) are authoritative:

1. **Track 1 compiler rewrites and work differences**:
   - **Grace `v0.5.2`** rewrites all 5 cases under default `--release` with no `--no-alg-opt` flag: `collatz` (collapses consecutive even steps), `vec_sum` (folds 500 passes into `1x500` plus 8 MB preallocation), `sieve_50m` (256 KiB L2-segmented sieve), `quicksort_2m` (blocked branchless partitioning), and `tail_lcg` (folds 50M steps into $O(\log N)$ matrix exponentiation). `grace-0.2.17` also folds `vec_sum` and `tail_lcg`, while keeping the other 3 scalar/unsegmented.
   - **Ichor `v0.20.0`** folds `vec_sum` and `tail_lcg` by default (disableable via `--no-alg-opt`), collapses consecutive even steps in `collatz` (no disable flag), lowers strided fills/scans in `sieve_50m`, and writes `quicksort_2m` with double recursion (tail-call optimized on the right branch). **Legacy Ichor `v0.1.0`** does not fold `collatz` (pure scalar) and folds `vec_sum`/`tail_lcg` by default, but disassembly confirms that its `tail_lcg` with `--no-alg-opt` still **coalesces 16 iterations** via Clang `-O3` and is not equivalent to 50M individual steps in `v0.20.0` or `gordon-native`.
   - **Blood `0.0.26`** implements `tail_lcg` iteratively (not self-tail-recursive), and both default overflow-checked and `@overflow(wrap)` builds coalesce multiple loop steps under LLVM `-O3`; default overflow checks block LLVM vectorization in `vec_sum` and `sieve_50m` (lifted by `@overflow(wrap)`).
   - **Gordon**: `gordon-native` applies representation optimizations on `sieve_50m` (~6.25 MB bitset vs. 50 MB byte array in comparators) and `quicksort_2m` (4-byte compact storage ~8 MB vs. 16 MB); `gordon-llvm` and `gordon-c` coalesce multiple affine steps in `tail_lcg` under `-O2` (still $O(N)$). See [DIFFERENCES.md](../bench/upstream/gordon/DIFFERENCES.md) for current details.
2. **Track 2 stdlib, application ports, and runtime differences**:
   - **`sort` (all four execute radix sort)**: Source and disassembly confirm that all four primary implementations (and both historical versions) run $O(N)$ integer radix sort on 2M `i64` elements—Grace `v0.5.2` ([`std/sort.grace#L1465-L1470`](https://github.com/egoist/grace/blob/abfe919327c6edf4a094bba423ef0173ed3c487c/std/sort.grace#L1465-L1470)), Grace `v0.2.17`, Blood `0.0.26` ([`std/slice.blood#L1104-L1108`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/slice.blood#L1104-L1108)), Ichor, and Gordon (`std::vec_radix_sort`).
   - **`mapint` (all four request initial capacity `1,000,000`)**: Source inspection confirms all four benchmarks preallocate 1,000,000 entries (Gordon `int_map(n)`, Grace/Ichor `HashMap.with_capacity(n)`, Blood `std.Map.with_capacity(1_000_000)`). The only structural difference is that Gordon's `IntMap` is fixed-capacity while the three peers are growable hash tables—**never attribute runtime differences to runtime dynamic growth**.
   - **Gordon stdlib vs. application ports (historical baseline `ab93eb57`)**: Gordon `sort` and `mapint` call stdlib directly; `heap` is a local wrapper delegating to `std::vec_sift_down`; `churn` uses built-in `vec` + `arena` (returning memory to the OS each iteration, incurring ~977k minor page faults vs. ~448–4,002 in comparators); whereas `crc32c`, `sha256`, `base64`, `json`, and `json_strict` in that archived baseline were **pure Gordon application ports (not built-in stdlib)** and must not be described as built-in stdlib performance.
   - **`heap`**: Grace `v0.5.2` uses a radix-merge + loser-tree structure for large heaps; Ichor `v0.1.0` uses an 8-ary heap; Ichor `v0.20.0` and Blood `0.0.26` use 4-ary heaps; Gordon wraps a binary heap.
   - **`json` / `json_strict`**: Grace `v0.5.2` and Ichor do not materialize a full DOM on the 7.8 MB input (median per-run peak RSS ~`7.4 MiB` and `8.2 MiB`, `v0.1.0` ~`10.1 MiB`); Blood (~`21.6 MiB`) and the Gordon application port (~`32.5–40.4 MiB`, with strict Unicode scalar validation accepting valid UTF-16 surrogate pairs and rejecting lone/reversed surrogates) materialize full structures.
   - **`crc32c` / `sha256` / `base64`**: Separated into hardware/SIMD vs. software/scalar tiers, with no intra-tier winner claims in the hardware group due to kernel-time coupling with host state. For `crc32c`, Grace `v0.5.2` and Ichor `v0.20.0` use runtime hardware CRC dispatch (multi-tier HW + fallback), `grace-0.2.17` / `ichor-v0.1.0` use SSE4.2 hardware CRC, Blood ([`std/hash.blood#L2514-L2537`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/hash.blood#L2514-L2537)) uses pure-software parallel slicing-by-8/16 tables, and Gordon uses a single-lane slicing-by-8 software port. For `base64`, Grace `v0.5.2`, Ichor `v0.20.0` (runtime AVX-512 VBMI / AVX2 dispatch), `grace-0.2.17`, and Blood ([`std/enc/base64.blood#L58-L306`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/enc/base64.blood#L58-L306)) use SIMD paths, whereas Ichor `v0.1.0` runs a scalar source loop on x86-64 (its `--arch portable` flag does not strip Clang `-march=native`) and Gordon uses a scalar port. For `sha256`, Ichor `v0.20.0` supports `ICHOR_NO_HW_SHA2=1` (`--arch portable` is a no-op), while Ichor `v0.1.0` and Gordon are scalar software implementations.
3. **CLBG memory model, subset denominators, and compiler flags**:
   - **`binary-trees`**: Gordon performs all $2^{d+1}-1$ per-node `enum` allocations but reclaims them via $O(1)$ region reset rather than per-node `free`/destruction, so it is marked `allocator_model_mismatch` / `exclude_from_ranking` (measurements and verification retained, excluded from strict per-node-free rankings; use isolated `binary-trees-arena` for matched memory models).
   - **Flags and subset denominators**: `gordon-llvm` and `gordon-c` keep the unmodified driver defaults `zig cc -O2 -ffp-contract=off` (baseline SSE2), whereas Blood and Clang C use `-O3 -march=x86-64-v3` (Clang allows FMA by default on `nbody`/`spectral-norm`, supplemented by `-ffp-contract=off` `clang:nofma`). **`clang:nofma` covers only 2 cases (`nbody`, `spectral-norm`) and must never be compared directly against the 4-case CLBG geometric mean.**
4. **Toolchains and excluded upstream suites**: Upstream `blood-clbg` receipts used `clang-23` + `blood 0.0.12` (EPYC 9554P), whereas local reproduction uses local `--clang` (e.g., Debian Clang 19.1.7) + Blood `0.0.26`. Ichor `v0.1.0` ships no official Linux x86-64 binary and must bootstrap from `ichor_stage0.ll.gz` via `--clang` (`stage1.ll == stage2.ll` deterministically, while final ELFs vary with host Clang and `-march=native`; Grace `v0.2.17` likewise depends on host Clang/glibc). Pinned archives target Linux `x86-64-v3` only. Non-CLI, VM, multithreaded, or external-C-library upstream benchmarks (`blood_bench.sim`, `mt_mandelbrot`, `det_race_1000`, `bench_ai`, `gzip`/`toml`, `bvr41`, `benches/json`, `bsqlite`, `brotli`, `zstd`) are excluded.
