# End-to-End Byte-String Search

[bench/find/measure.py](../bench/find/measure.py) compares whole-process runtime across four languages finding every match position in a shared set of files. It is excluded from the [six-workload main table](results.md) and does not represent general string-library or kernel-only search throughput.

## Reproduction

On Linux x86-64, prepare Python 3.11 or newer, GNU `strip` and `readelf`, an executable temporary directory, and prebuilt `bin/gordon` and `bin/gordonc`. Run from the repository root:

```sh
# Quick check directly over raw compiler/search.gd
python3 bench/find/measure.py --file search.gd --bytes 65537 \
  --warmups 0 --runs 1 --output /tmp/find-smoke.json

# All four languages plus Gordon's scalar build
RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo \
python3 bench/find/measure.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust \
  --warmups 1 --runs 11 --output /tmp/find.json

python3 -m unittest discover -s tests -p test_find_bench.py
```

See [Comparator Setup](comparators.md) for tool origins and installation. The Rust environment variables above apply only to that local setup. The script sources `env.sh` and runs `build-rattle` from `--comparators`; pass only trusted directories. When `--tools` is omitted, passing `--comparators` runs all four languages, otherwise only default Gordon runs.

## Inputs and Workloads

Each dataset consists of a data file and a `.queries` file. Each query record is an unsigned length byte followed by that many raw bytes. File contents are invisible to compilers at build time. Programs load both files, search each query sequentially, and after each hit continue from `offset + 1` until the end of the file. Offsets are zero-based and overlapping hits are included. Each hit prints as one decimal line, and each query ends with `-1`. An empty needle matches every offset from `0` through the file length inclusive.

- `compiler`: concatenates every `compiler/*.gd` file in the [release manifest](../build.py) once in filename order with no delimiter, permitting cross-file matches. Flags such as `--file search.gd` use only the specified module's raw bytes. In addition to the 17 windows below, it includes 8 fixed queries covering function names, repeated-space prefixes, and absent byte sequences.
- `binary`: generates a 1 MiB buffer by default (`--bytes`, minimum 256) from SHAKE256 seeded with ASCII `gordan-find-v1`, then overwrites 32 bytes starting at `floor(N / 2)` with 16 pairs of `00 ff`. Four fixed queries test phase-shifted overlapping matches and near-match misses.
- `prefix`: fixed to 32,767 pairs of `00 ff` followed by `01 ff`. Queries start with 1, 7, 15, or 31 pairs of `00 ff` followed by `01 ff` or `02 ff`. Every valid even offset passes first/last-byte screening, requiring a full scan to the penultimate byte to reject near-matches; four match only at the end of the file and four are absent.

Both `compiler` and `binary` extract 17 32-byte windows starting at `floor(i * (N - 32) / 16)` for `i = 0..16`, spanning both ends of the file. Windows, extra queries, and ordering are fixed before execution. Searching always continues past the first match. Reported `candidate_starts` sums `max(0, N - needle_len + 1)` across all queries; actual comparison instructions executed depend on code generation and input structure.

## Implementation and Verification

[Gordon](../bench/find/main.gd) calls the standard library's [str_find](../std/src/strings.gd) directly. [Blood](../bench/find/main.blood) and the [shared Rattle/Rust source](../bench/find/main.rs) implement identical sequential search: compare first and last bytes, and only when both match compare the full query byte-by-byte from the start, stopping at the first mismatch. All implementations use bounds-checked indexing, 64-bit offsets, and single-threaded loops. The three comparators reject needles longer than the haystack before unsigned subtraction to prevent underflow. Index arithmetic wraps at 64 bits and never overflows on these inputs. Gordon copies query slices, while the other three borrow them.

Gordon's `str_find` handles length-1 and length-2 needles with direct single- or two-byte scans. For lengths >= 3, it checks the starting offset `start` first and then defaults to filtering by first and last bytes. In the main loop, if verification reaches offset `mis >= 64` before mismatching, subsequent candidates check that offset first; shorter mismatches do not overwrite it. Even in periodic data where multiple probe positions hit equally often, this rejects candidates that would repeatedly scan a long matching prefix.

No sampling happens at call entry. Probe reselection triggers only after consecutive dense false positives (within `< 32` bytes or `<= 2 * mis` bytes of the prior false positive, at least twice) or a single long-prefix false positive (`mis >= 64`), once past an exponential backoff window and with at least 65 candidate positions remaining.

During reselection, `str_find` samples two 64-byte windows—immediately following the current position and at the midpoint of the remaining haystack—bounded above by the current probe's hit count. It evaluates the mismatching offset `mis` first, then up to 4 internal offsets that mismatched in the current window within the backoff budget (skipping bytes equal to `needle[0]` within the first 64 bytes), returning immediately on zero hits or switching to a lower-hit probe. If the prioritized check byte mismatches directly, the prefix is not rescanned. Otherwise, when reselection did not trigger during consecutive dense false positives with `mis >= 3` (and neither `needle[0]` nor `needle[mis - 1]` equals the mismatching haystack byte), a single-byte scan tests whether the mismatching byte is absent from `needle[0..mis]`; if absent, the search jumps to `min(hit + mis + 1, limit)`, otherwise it advances by one.

Sampling can still mispredict, and a mismatch deep inside a long prefix adds one prefix scan. Every candidate passing the filter still undergoes full query verification. Because all three comparators filter strictly on first/last bytes with scalar loops, `find` (including the 10x result on `compiler`) reflects the overall gap between Gordon's adaptive SIMD standard-library `str_find` and minimal scalar loops—not pure codegen speedup under identical algorithms or `memchr`. Even if rewritten to match the comparators line for line, auto-vectorization of candidate filtering and byte verification still blends with stdlib I/O in whole-process timings and should be interpreted separately. Worst-case comparisons remain proportional to the product of haystack and needle lengths.

On Linux x86-64, the [compiler](../compiler/search.gd) filters 16 starting positions in parallel and resumes the original loop from the first candidate. The [wide-vector path](../compiler/search_avx.gd) handles 32 or 64 starting positions per step on capable CPUs. All three ARM64 direct-emit formats, Linux i686, and Windows/macOS x86-64 also filter [16 starting positions](vectorization.md#reading-compiler-statistics) at once. The timings here cover Linux x86-64 only. Inspect compiler statistics with the command below; `vector_loops` includes internal sampling and prefix-skip scans. Because `--scalar` also disables other optional optimizations, the difference between the two builds cannot be credited to a single instruction.

```sh
bin/gordon build std/src/*.gd bench/find/main.gd --stats -o /tmp/gordon-find
```

Python independently calls `bytes.find` to compute every match offset and `-1` terminator. Each binary is checked against all benchmark datasets plus edge cases covering empty haystacks, empty needles, overlong needles, single bytes, NUL bytes, non-UTF-8 bytes, overlaps, and matches near vector boundaries. Every warmup and timed run verifies exit code 0, empty stderr, and byte-identical stdout. Any digest check failure on inputs, queries, binaries, or toolchains aborts report generation.

## Timing Scope

Configuration, building, stripping, timing, and validation reuse [bench/run.py](../bench/run.py). Each tool builds once. Gordon uses its default build with runtime contract checks intact. Blood builds offline with a fresh cache using `--release --opt 3 --lto full` and `BLOOD_CPU=x86-64-v3`. Rattle's wrapper uses `--unproved -O3 --whole-program --no-fallback`, skipping proofs. Rust uses `-C opt-level=3 -C target-cpu=x86-64-v3 -C strip=symbols`. Actual instruction sets emitted may differ across tools.

Workloads run in order `compiler`, `binary`, `prefix`, interleaving tools within each dataset and rotating tool order left by one per round (warmups use negative round indices; timed rounds start at 0).

`perf_counter_ns` spans process launch through stdout collection and exit, covering startup, file reads, allocation, query parsing, searching, and output. OS page cache is preserved and neither startup nor I/O is subtracted. Input generation, compilation, oracle computation, and verification are excluded. Small inputs are particularly sensitive to startup overhead.

The JSON records the reproduction command, host metadata, tool versions, paths, build flags, and SHA-256 digests, along with digests of the driver, sources, binaries, per-module inputs, and query files. Each entry under `workloads` stores `needles_hex`, `expected_stdout`, `candidate_starts`, and every tool's full `run_ns`, min, median, and max. All samples are preserved; single-build data are kept strictly for traceability.

See [Measured Results](results.md#substring-search) and the [raw samples](../bench/results/find.json). Whenever compiler or standard-library sources change, check the corresponding input and tool digests first.
