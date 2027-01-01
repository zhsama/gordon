# Upstream Cross-Language Benchmarks (`bench/upstream/`)

This directory reproduces the public upstream benchmarks of [Grace](https://github.com/egoist/grace), [Ichor](https://github.com/yetone/ichor), [Blood](https://github.com/anomalyco/blood) (including [blood-benchmarks](https://github.com/anomalyco/blood-benchmarks)), and Clang C on the same host, bringing Gordon's ports and a portable single-core timing/audit harness under one shared contract. It is strictly isolated from the repository's existing `bench/*.py`, `bench/results/*.json`, and `build.py` release manifest, leaving the existing 17 benchmark datasets and SDK archive untouched.

- Two independent formal measurement runs and errata disclosures: [docs/upstream-results.md](../../docs/upstream-results.md)
- Complete reproduction guide, shared fixture policy, and fairness disclosures: [docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md)

## Directory Layout

| Path | Purpose |
| --- | --- |
| [gordon.py](gordon.py) · [gordon_oracles.py](gordon_oracles.py) · [gordon_verify.py](gordon_verify.py) · [gordon/](gordon) | Portable builder for Gordon's 22 targets (default `native`, optional `--all-backends`), pure-Python independent oracles, source/perturbation verifier, 23 `.gd` sources, 10 locked `std/` packages, [DIFFERENCES.md](gordon/DIFFERENCES.md), [THIRD-PARTY-NOTICES.md](gordon/THIRD-PARTY-NOTICES.md), and [SHA256SUMS.txt](gordon/SHA256SUMS.txt) |
| [prepare.py](prepare.py) · [common.py](common.py) · [pins.json](pins.json) · [PROVENANCE.md](PROVENANCE.md) | Third-party upstream preparation entrypoint (6 targets, 101 entries) plus pinned commits, archive SHA-256 digests, and license attribution; no third-party sources or binaries are redistributed |
| [upstream_bench/](upstream_bench) | Portable single-core timing, validation, and reporting package (14 files including `exec_probe.c`; requires only Python 3 stdlib + a C compiler, zero runtime `git` dependency); current tree is the standalone errata release on top of the frozen measurement baseline |
| [results/](results) | Two independent formal single-core sanitized raw archives: [linux-x86_64-run1.json](results/linux-x86_64-run1.json) and [linux-x86_64-run2.json](results/linux-x86_64-run2.json) (immutable historical baselines, unmodified after capture) |
| [test_gordon.py](test_gordon.py) · [test_prepare.py](test_prepare.py) · [test_upstream_bench.py](test_upstream_bench.py) | Offline behavioral and contract unit tests (excluded from the top-level `tests/` discovery tree) |

## Frozen Measurement Commit vs. Errata Commit Boundary

- **Frozen measurement baseline (5 baseline commits)**: Preserves all 14 frozen `upstream_bench/` files from when `results/linux-x86_64-run{1,2}.json` were first committed, matching the embedded `runner_sha256` byte-for-byte (14/14). Both raw JSON files—including their timings, auto-labels, heuristic ranks, and sanitized relative placeholders (`<repo>/build/...` and historical reference SHAs, containing zero private data)—remain untouched as immutable historical baselines with no verification bypasses.
- **Standalone errata commits (current tree)**: Builds on top of the frozen baseline to update `prepare.py`, `upstream_bench/` errata logic, unit tests, and documentation—fixing repeated `--cases` handling (`action="extend"`) and `work_class` disclosure precedence in `schema.py`, recording legacy `ichor-v0.1.0-llvm:no_alg_opt` 16-step coalescing, refreshing descriptive tags and `actively ranked` / `unranked/solo-primary` display counts, clarifying `Med Peak RSS (MiB)` (median of 11 per-run peaks), suppressing headline geometric-mean ranks whenever an underlying common case has high-noise uncertainty while splitting `Case #1 (Sole/Tied)` and `Uncertain Cases`, separating partial-subset diagnostics such as `clang:nofma` from full-denominator tables, and cleanly separating historical auditing from errata display in `verify-results` and `report`. **No raw timing samples, RSS/fault statistics, or stored ranking math are altered.** Automated legacy tags and heuristic ranks inside the two historical JSON files are strictly historical artifacts; consult [docs/upstream-results.md](../../docs/upstream-results.md) and [docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md) for authoritative conclusions.

## CLI Usage (Run from Repository Root)

Both `validate` and `run` accept `--cases A B` as well as repeated `--cases A --cases B`.

### 1. Build Both Handoff Manifests (Compilation and Correctness Only)

```sh
# Gordon: 22 targets x 3 backends (omit --all-backends for native-only without Zig)
python3 bench/upstream/gordon.py --all-backends \
  --revision ab93eb575c17ef71e49ec61e574446e1b004803d \
  --work-dir build/upstream-gordon

# Third-party upstream comparators (101 entries; pass --targets grace ichor for the zero-LLVM subset)
python3 bench/upstream/prepare.py --fetch --work-dir build/upstream-work
```

### 2. Validate Manifests and Run Formal Single-Core Measurements (`upstream_bench`)

Formal runs require a C compiler (to build `exec_probe.c`) and single-core affinity (`taskset -c <N>` + `--cpu <N>`), keeping default OS ASLR and permissions, with 2 warmup rounds + 11 deterministic left-rotated interleaved rounds per group:

```sh
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli validate \
  --require-oracle \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json

taskset -c 2 env PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli run \
  --mode formal --cpu 2 --warmups 2 --runs 11 \
  --gordon-sdk . --gordon-source-rev ab93eb575c17ef71e49ec61e574446e1b004803d \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json \
  --output-dir build/upstream-formal
```

### 3. Strict Recomputation, Errata Rendering, and Frozen-Commit Audit

- **`verify-results` (current errata CLI strict raw audit; never modifies input files)**: Recomputes all statistics and rankings from raw `runs[]`/`raw_wall_ns`/`raw_maxrss_kib`/`raw_minflt` (0 diffs), runs a privacy leak scan (0 leaks), and checks on-disk `runner_sha256`—reporting `MATCH (14/14)` for runs collected on this tree and `HISTORICAL (N/14 differ: ...)` for archived `run1`/`run2`. `--require-runner-match` (added in the errata CLI) enforces 14/14 equality with on-disk runner files (passes on fresh runs from this tree; exits non-zero as expected on historical JSON).
- **`report` and `--md`/`--html` round-trip verification contract (errata CLI only; frozen `v0.2.0` has neither `--refresh-disclosures` nor `--require-runner-match`)**:
  - Default `report --input <raw.json> --md ... --html ...` (recomputes with zero drift, then refreshes stale display labels from the current registry with an **Errata Display Note** while leaving the input JSON unchanged) -> verify with `verify-results --input <raw.json> --refresh-disclosures --md ... --html ...`;
  - `report --input <raw.json> --preserve-stored-labels --md ... --html ...` (keeps historical stored labels) -> verify with `verify-results --input <raw.json> --md ... --html ...` (without `--refresh-disclosures`);
  - `report --input <raw.json> --json-out <refreshed.json> --md ... --html ...` (exports the refreshed JSON view) -> verify directly with `verify-results --input <refreshed.json> --md ... --html ...`.

```sh
# 1) Strictly recompute both archived JSON files on the current errata tree (0 diffs, 0 leaks, HISTORICAL runner)
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run2.json

# 2) Default errata rendering and round-trip check (archived JSON untouched; omit --refresh-disclosures if using
#    --preserve-stored-labels; exported --json-out build/run1-errata.json verifies directly without --refresh-disclosures)
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli report \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --md build/upstream-run1.md --html build/upstream-run1.html
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --refresh-disclosures \
  --md build/upstream-run1.md --html build/upstream-run1.html

# 3) Exact audit against the frozen measurement commit (commit 882b079255aae34ce808f79d8be5326fa48fb817 introducing
#    both raw JSON archives; also found via: git log --diff-filter=A --format=%H -n 1 -- bench/upstream/results/linux-x86_64-run1.json;
#    never use HEAD~1, and never pass --require-runner-match or --refresh-disclosures to frozen CLI v0.2.0)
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

# 4) Offline unit tests and Gordon source checksums
PYTHONPATH=bench/upstream python3 -B -m unittest discover -s bench/upstream -p 'test_*.py' -v
(cd bench/upstream/gordon && sha256sum -c SHA256SUMS.txt)
```
