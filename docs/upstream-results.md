# Upstream Cross-Language Benchmark Results (Gordon vs. Grace / Ichor / Blood / C)

This page summarizes **two independent formal single-core benchmark runs** (Run 1 and Run 2, both passing **167/167** output and digest checks; neither merged nor cherry-picked) against pinned public release `ab93eb575c17ef71e49ec61e574446e1b004803d`. Both unmodified, sanitized raw archives are preserved at [linux-x86_64-run1.json](../bench/upstream/results/linux-x86_64-run1.json) and [linux-x86_64-run2.json](../bench/upstream/results/linux-x86_64-run2.json) (embedded auto-labels and heuristic ranks remain untouched as historical measurement baselines). The current errata harness and recomputation tooling live in [bench/upstream/upstream_bench/](../bench/upstream/upstream_bench); full reproduction procedures and fairness disclosures appear in [Upstream Benchmark Reproduction Guide](upstream-benchmarks.md) and [bench/upstream/README.md](../bench/upstream/README.md). This report is strictly separate from the 17-dataset [Gordon 0.1 Benchmark Report](results.md).

## Key Findings and Reading Boundaries

- **No cross-suite/cross-track overall leaderboard or cross-run winner**: Track 1 (pure codegen), Track 2 (stdlib / app ports), and `blood-clbg` are never combined into a cross-suite geometric mean. Only **6 primary cases + 1 isolated variant** admit direct same-work comparisons: Track 2's `sort` and `mapint`, the 4 strict 1:1 CLBG kernels (`nbody`, `spectral-norm`, `fannkuch-redux`, `mandelbrot`), and isolated `binary-trees-arena` (`binary-trees` is **not** one of the 4 strict CLBG kernels).
- **2 strictly comparable Track 2 cases**: On 2M `i64` `sort` (**all four primary implementations verified via source/disassembly to run $O(N)$ integer radix sort**) and `mapint` (**all four request initial capacity `1,000,000`**), `gordon-native` is decisively slowest in both runs (`sort` `88.89 / 87.85 ms`, ~2.3x–3.7x slower than peers; `mapint` `138.36 / 132.59 ms`, ~2.3x–4.5x slower). On `sort`, raw medians consistently order `ichor < grace < blood < gordon-native` across both runs. On `mapint`, **Grace and Ichor invert median order between runs** (R1: Ichor `30.52 ms` vs. Grace `34.38 ms`; R2: Grace `38.91 ms` vs. Ichor `46.37 ms`), accompanied by high noise and large minor-fault swings. **Do not treat historical JSON `uncertain` markers or heuristic `=1` bandwidth ties as statistical parity, and do not declare a `mapint` or Track 2 overall/cross-run champion between Grace and Ichor.**
- **4-case strict CLBG geometric mean**: `gordon-native` records **`1,458.31 / 1,459.13 ms`**, **`4.00x / 4.01x`** Blood (`364.42 / 364.26 ms`) and **`3.97x`** reference Clang (`367.23 / 367.22 ms`). `gordon-llvm` (`942 ms`) and `gordon-c` (`894–895 ms`) run at `2.45x–2.59x` Blood. `clang:nofma` covers only 2 cases (`nbody`, `spectral-norm`) and must not be compared against the 4-case CLBG summary. On isolated `binary-trees-arena`, `gordon-native` measures `151.14 / 151.51 ms` (`1.57x–1.59x` Blood, `2.23x–2.26x` Clang).
- **Major rewrite and representation differences on Track 1 (0/5 unified rankings)**:
  - `gordon-native`'s **`15.00 / 15.00 ms`** on `sieve_50m` (median per-run peak RSS `5.9 MiB`) stems from compressing the 50 MB byte array into a 1-bit bitset (`gordon-llvm`/`gordon-c` keep the full 50 MB byte array and run in `231–236 ms`, on par with peers)—a pattern-specific representation advantage that **does not generalize**.
  - On `tail_lcg`, default Grace and Ichor fold to $O(\log N)$ (~0.21 ms); with `--no-alg-opt`, Ichor `v0.20.0` measures `78.81 / 78.75 ms`, **virtually matching** `gordon-native` (`78.94 / 78.65 ms`, < 0.2% difference). Note that legacy `ichor-v0.1.0-llvm:no_alg_opt` (`5.44 / 5.43 ms`) **coalesces 16 iterations** via Clang `-O3` and is not comparable to 50M literal steps; Blood (both default and `overflow_wrap` at ~`8.3–8.4 ms`) and `gordon-llvm`/`gordon-c` (~`15.9 ms`) also benefit from loop coalescing. On `vec_sum`, un-folded full 500-pass implementations cluster at `137–151 ms` (Blood default checked `195–196 ms`).
- **Noise, RSS definition, and historical baseline scope**: **33/167** entries in Run 1 and **29/167** in Run 2 trigger high-noise flags (`IQR% > 5%` or `MAD% > 3%`); `host_telemetry` records activity on other cores in both runs (up to 38.5% in R1, 27.5% in R2) plus minor hypervisor steal (1–3 ticks; cgroup throttling 0). Every RSS figure (`peak_rss_kib` / `peak_rss_mib`) here and in tool output is the **median of the 11 per-run peak RSS (`ru_maxrss`) values**, not the 11-round maximum. Both archived JSON files remain byte-for-byte unmodified; Section 4 documents every erratum against their historical automated labels and heuristic ranks.

---

## Measurement Protocol and Primary Evidence

- **Host and protocol**: Linux `x86_64` (`Linux-6.12.115+-x86_64-with-glibc2.41`, Intel Xeon VM, 8 logical CPUs), pinned to single core `CPU 2`, default OS ASLR (`va_space=2`) and permissions; **2 warmups + 11 left-rotated interleaved rounds** per group (`CLOCK_MONOTONIC_RAW` + C `exec_probe` `wait4` capturing child `ru_maxrss` and `ru_minflt`; all tabled RSS figures are 11-round medians of per-run peak RSS); `/bin/true` startup reference is `0.416 ms` (R1) / `0.410 ms` (R2) and is **never subtracted**.
- **Pinned identities**: Gordon `ab93eb575c17ef71e49ec61e574446e1b004803d` (`bin/gordon` `dca71775ab3e...`, `bin/gordonc` `1b8dea4ea67c...`); Grace `v0.5.2` (historical `v0.2.17`), Ichor `v0.20.0` (CLI self-reports `0.13.0`; historical `v0.1.0`), Blood `0.0.26` (`BLOOD_CPU=x86-64-v3`), Clang `19.1.7` (`-O3 -march=x86-64-v3`). Across both runs, all 167 binary digests, output SHA-256 digests, and frozen `runner_sha256` entries (14/14) match identically.
- **Raw evidence (all tables report `Run 1 / Run 2` median milliseconds recomputed independently from `raw_wall_ns`; `*` denotes a high-noise run)**:
  - Run 1 (`2026-12-31T20:33:39Z`): [linux-x86_64-run1.json](../bench/upstream/results/linux-x86_64-run1.json) (`2,600,056 B`, `d494e8bc80724b26dd95379c6295726cdeeb2ee6aaf1148532477eb530973096`)
  - Run 2 (`2026-12-31T20:49:23Z`): [linux-x86_64-run2.json](../bench/upstream/results/linux-x86_64-run2.json) (`2,600,901 B`, `a85e7434e434b4a21c502d08a6dce1202002956ae302fa3153655f5fd147d722`)

---

## 1. Strictly Comparable Benchmarks

### 1.1 `threeway` Track 2 Comparable Stdlib Cases (`sort`, `mapint`; ms, `R1 / R2`)

| Case | `gordon-native` | `gordon-llvm` | `gordon-c` | `grace` (v0.5.2) | `ichor` (v0.20.0) | `blood` (0.0.26) | Historical Refs (`grace-0.2.17` / `ichor-0.1.0`) | Cross-Run Observations and Verification |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `sort` | 88.89 / 87.85 | 79.46 / 79.80 | 87.50 / 87.15 | 27.26 / 25.71 | 23.72 / 23.58 | 38.36 / 38.72 | 25.50 / 25.30 · 27.25 / 26.45 | Both runs consistently order `ichor < grace < blood < gordon-native` (Ichor leads Grace by ~9%–15% in both runs; R2 `=1` in historical JSON is only a 2xIQR heuristic band, not statistical parity). **Source and disassembly confirm all four primary implementations (and both historical versions) execute radix sort on 2M `i64`**: Grace [`std/sort.grace#L1465-L1470`](https://github.com/egoist/grace/blob/abfe919327c6edf4a094bba423ef0173ed3c487c/std/sort.grace#L1465-L1470), Blood [`std/slice.blood#L1104-L1108`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/slice.blood#L1104-L1108), Ichor, and Gordon `std::vec_radix_sort` |
| `mapint` | 138.36* / 132.59 | 99.47 / 97.54 | 99.42 / 97.24 | 34.38 / 38.91 | 30.52* / 46.37* | 58.58 / 56.64* | 31.93* / 38.07* · 37.82 / 34.01 | **Grace and Ichor flip median order across runs** (R1: Ichor `30.52` vs. Grace `34.38`; R2: Grace `38.91` vs. Ichor `46.37`, IQR 24.8%, alongside minor faults jumping from ~174–178 to ~3,240–3,244); no winner between them and no Track 2 champion. **All four request initial capacity `1,000,000`** (Gordon `IntMap` is fixed-capacity vs. growable peer types—never attribute the gap to dynamic resizing); `gordon-native` is clearly slowest in both runs |

### 1.2 `blood-clbg` 4 Strict 1:1 Kernels, Geometric Mean, and Isolated `binary-trees` (ms, `R1 / R2`)

All 4 strict 1:1 kernels (excluding `binary-trees`) reproduce within < 1% across runs with low noise (IQR <= 1.9%). Blood and Clang compile with `-O3 -march=x86-64-v3` (Clang permits FP contraction by default on `nbody`/`spectral-norm`, paired with 2-case `-ffp-contract=off` `clang:nofma`); `gordon-llvm` and `gordon-c` keep unmodified driver defaults `zig cc -O2 -ffp-contract=off`.

| Case (Default `N`) | Scope | `gordon-native` | `gordon-llvm` | `gordon-c` | `blood` (`--release`) | `blood` (`thin_lto`) | `clang` (Ref) | `clang:nofma` (2 Cases Only) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nbody` (`5,000,000`) | Strict 1:1 | 1,340.65 / 1,344.13 | 1,244.21 / 1,247.80 | 919.87 / 923.17 | 237.65 / 238.28 | 237.66 / 237.87 | 230.48 / 230.76 | 354.79 / 358.30 |
| `spectral-norm` (`2,500`) | Strict 1:1 | 3,016.19 / 3,017.90 | 614.14 / 613.03 | 574.34 / 574.31 | 315.66 / 314.53 | 316.05 / 314.90 | 316.07 / 315.72 | 316.63 / 316.86 |
| `fannkuch-redux` (`10`) | Strict 1:1 | 290.06 / 290.36 | 219.44 / 220.07 | 230.53 / 230.90 | 228.46 / 229.16 | 261.81 / 262.97 | 242.56 / 244.27 | — |
| `mandelbrot` (`4,000`) | Strict 1:1 (0-FMA) | 3,855.92 / 3,848.53 | 4,699.78 / 4,683.48 | 5,250.21 / 5,242.84 | 1,029.08 / 1,025.06 | 1,030.33 / 1,027.06 | 1,029.25 / 1,021.88 | — (main is already 0-FMA) |
| **4-Case Strict CLBG Geomean** | **Per-run geomean** | **1,458.31 / 1,459.13** | **942.19 / 942.29** | **894.23 / 895.07** | **364.42 / 364.26** | **377.29 / 377.14** | **367.23 / 367.22** | — (2 cases only; excluded from 4-case summary) |
| Ratio vs. Blood (lower is faster) | 4-case geomean ratio | **4.00x / 4.01x** | 2.59x / 2.59x | 2.45x / 2.46x | 1.00x / 1.00x | 1.04x / 1.04x | 1.01x / 1.01x | — |
| `binary-trees-arena` (`16`) | **Isolated matched variant** (8 B/node) | 151.14 / 151.51 | 491.84 / 488.11 | 498.64 / 486.92 | 96.40 / 95.30 | 95.30 / 94.70 | 67.82 / 67.08 | — |
| `binary-trees` (`16`) | **Unranked** (not in 4-case CLBG) | 105.07 / 105.10 (`UNRANKED`) | 127.61 / 127.74 | 116.49 / 116.60 | 247.16 / 248.13 (solo primary, no `#1`) | 236.91 / 235.99 | 238.24 / 235.58 | — |

- **`clang:nofma` and `binary-trees` boundaries**: `clang:nofma` covers only `nbody` and `spectral-norm` (2-case geomean `335.17 / 336.94 ms` vs. 2-case `clang` `269.90 / 269.92 ms` and `blood` `273.89 / 273.76 ms`); **never place a 2-case subset ratio beside the 4-case CLBG geomean**. In `binary-trees`, Gordon allocates per node but bulk-reclaims via $O(1)$ region reset rather than per-node free, so it is `UNRANKED` and excluded from the 4-case strict CLBG geomean. On matched `binary-trees-arena`, `gordon-native` is `1.57x–1.59x` Blood (~26.7k minor faults), while `gordon-llvm`/`gordon-c` take `487–499 ms` (~`358.7k` minor faults).

---

## 2. Work, Representation, or Hardware-Acceleration Divergences (No Unified Ranking)

### 2.1 `threeway` Track 1 Pure Codegen — 5 Cases (with `--no-alg-opt`, `overflow_wrap`, and Historical Refs; ms, `R1 / R2`)

| Case | `gordon-native` | `gordon-llvm` / `gordon-c` | `grace` (v0.5.2) | `ichor` (v0.20.0) | `ichor:no_alg_opt` | `blood` (default / `wrap`) | Historical Refs (`grace-0.2.17` / `ichor-0.1.0`) | Primary Work / Representation Difference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `collatz` | 396.99 / 397.94 | 164.54 / 164.85 · 166.54 / 166.57 | 83.40 / 83.38 | 84.53 / 84.65 | — | 259.94 / 260.36 · 160.71 / 161.82 | 158.85 / 158.81 · 162.92 / 162.86 | Grace `v0.5.2` and Ichor `v0.20.0` collapse consecutive even steps by default; remaining scalar builds (`gordon-llvm`/`c`, Blood `wrap`, historical refs) cluster at 159–167 ms, Blood default checked ~260 ms, `gordon-native` ~397 ms |
| `vec_sum` | 143.27* / 143.04 | 149.67* / 138.95* · 142.92* / 137.33* | 11.55* / 5.27* | 8.04* / 3.93* | 150.51* / 146.68 | 195.13* / 196.02 · 142.83* / 145.69 | 4.44* / 4.16* · 4.55* / 3.56 (`0.1.0:no_alg_opt` 138.56* / 145.12) | Default Grace and Ichor fold 500 passes into `1x500` (with 51%–145% IQR); **with folding disabled**, full 500-pass builds (all 3 Gordon backends, Ichor `no_alg_opt`, Blood `wrap`) cluster at **137–151 ms** |
| `sieve_50m` | **15.00 / 15.00** | 231.39 / 235.67 · 233.77 / 236.16 | 137.51* / 127.50* | 239.56* / 223.39* | — | 252.11 / 255.30 · 208.06 / 209.50 | 248.18* / 235.91* · 212.81 / 219.35 | **`gordon-native`'s 15 ms reflects a 50 MB -> ~6.25 MB bitset representation (median peak RSS 5.9 MiB) and does not generalize**; Grace `v0.5.2` runs a segmented sieve; full 50 MB byte-array builds (including `gordon-llvm`/`c`) run at 208–255 ms |
| `quicksort_2m` | 205.03 / 203.77 | 199.28 / 196.82 · 196.29 / 194.21 | 145.04* / 139.92* | 204.87 / 198.31* | — | 214.59 / 212.30 · 208.94 / 205.16 | 207.80 / 202.21* · 192.14 / 191.82 | Grace `v0.5.2` rewrites to blocked branchless partitioning; `gordon-native` enables 4-byte compact storage (median peak RSS 7.6 MiB vs. 15–17 MiB); Ichor uses double recursion; remaining scalar Hoare runs cluster at 192–215 ms |
| `tail_lcg` | 78.94 / 78.65 | 15.93 / 15.91 · 15.96 / 15.92 | 0.21 / 0.20 | 0.21 / 0.21 | **78.81 / 78.75** | 8.37 / 8.31 · 8.39 / 8.35 | 0.52 / 0.51 · 0.56* / 0.52 (`0.1.0:no_alg_opt` 5.44 / 5.43) | Default Grace/Ichor fold to $O(\log N)$; **un-folded `gordon-native` and `ichor:no_alg_opt` (v0.20.0) are virtually identical (~78.8 ms)**; **legacy `ichor-v0.1.0-llvm:no_alg_opt` coalesces 16 steps via LLVM (`5.44 / 5.43 ms`) and is not 50M literal steps**; Blood default & `overflow_wrap` (~8.3–8.4 ms) and `gordon-llvm`/`c` (~15.9 ms) also coalesce loops |

- **Track 1 algorithmic controls (`threeway-control`)**: `quicksort_2m_ichor_rec` runs in Gordon native `201.33 / 200.73`, LLVM `197.56 / 194.31`, C `193.90 / 192.05 ms`; `tail_lcg_iter` runs in native `78.62 / 78.69`, LLVM `15.90 / 15.94`, C `15.91 / 15.94 ms`.

### 2.2 `threeway` Track 2 Remaining 6 Cases and Isolated `json_strict` (ms, `R1 / R2`)

In this archived baseline (`ab93eb57`), Gordon's `crc32c`, `sha256`, `base64`, `json`, and `json_strict` are **pure Gordon application ports (not built-in stdlib)**, and `heap` is a local wrapper delegating to `std::vec_sift_down`. Because the hardware-accelerated tiers of `crc32c`, `sha256`, and `base64` exhibit kernel-time variance coupled to host state, **no intra-tier hardware rankings are assigned**.

| Case | Tier / Divergence | `gordon-native` | `gordon-llvm` / `gordon-c` | `grace` (v0.5.2) | `ichor` (v0.20.0) | `blood` (0.0.26) | Software / Historical Supplements (`R1 / R2`) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `crc32c` | HW dispatch vs. SW lookup | 109.81 / 106.83 (SW) | 107.54 / 103.52 · 104.70 / 101.94 (SW) | 82.67* / 110.81* (HW dispatch) | 80.51* / 94.93* (HW dispatch) | 70.44 / 68.13 (SW table) | Grace `v0.5.2` and Ichor `v0.20.0` use runtime HW CRC dispatch (multi-tier HW + fallback); Blood [`std/hash.blood#L2514-L2537`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/hash.blood#L2514-L2537) uses pure-SW parallel slicing-by-8/16, beating single-lane SW Gordon and `ichor-0.1.0:portable` (287.26 / 285.62); `grace-0.2.17` 89.46* / 101.51*, `ichor-0.1.0` 58.07 / 55.01* |
| `sha256` | HW accel vs. scalar SW | 556.32 / 551.70 (SW) | 379.59 / 375.79 · 387.31 / 383.66 (SW) | 83.84* / 99.59* (HW) | 52.63* / 92.72* (HW) | 72.04 / 71.12 (HW) | `ichor:no_hw_sha2` 711.79* / 733.70 (SW); `ichor-0.1.0` 282.65 / 280.42 (SW); `grace-0.2.17` 56.32* / 94.40* (HW) |
| `base64` | SIMD accel vs. scalar SW | 106.25 / 107.27 (SW) | 98.06 / 102.90* · 99.78 / 103.28* (SW) | 32.76* / 82.64* (SIMD) | 11.58* / 49.12* (SIMD) | 34.38* / 33.36* (SIMD) | Grace `v0.5.2` and Ichor `v0.20.0` use runtime SIMD dispatch (AVX-512 VBMI / AVX2); Blood [`std/enc/base64.blood#L58-L306`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/enc/base64.blood#L58-L306) uses SIMD; `ichor-0.1.0` (123.26 / 117.19*) and `:portable` (117.87 / 118.05) run scalar source loops; `grace-0.2.17` 22.16* / 75.90* |
| `churn` | Region OS-return vs. allocator reuse | 1,715.85 / 1,729.00 | 1,745.25 / 1,756.30 · 1,739.19 / 1,747.20 | 307.81 / 307.25 | 304.61 / 305.50 | 542.68 / 543.38 (`wrap` 484.89 / 484.06) | Measured minor faults: Gordon ~977k vs. Grace/Ichor 448–518, Blood ~2,041, Ichor `v0.1.0` ~4,002; `grace-0.2.17` 602.01 / 599.86; `ichor-0.1.0` 475.99 / 475.10 |
| `heap` | Heap structure / wrapper differs | 157.15 / 151.72 | 161.36 / 159.57 · 160.65 / 159.16 | 29.51 / 33.47* | 70.14 / 69.81 | 121.38 / 119.19 | Grace uses a different priority-queue design; `grace-0.2.17` 62.33 / 60.86; `ichor-0.1.0` 59.21 / 57.95 |
| `json` | Full structure vs. lazy/on-demand parse | 39.18 / 37.91 (32.5 MiB) | 32.19 / 30.07 · 30.88 / 30.31 (40.4 MiB) | 8.39* / 7.55 (7.4 MiB) | 9.88 / 9.58 (8.2 MiB) | 12.49 / 11.92 (21.6 MiB) | Parentheses show median of 11 per-run peak RSS values: Grace `v0.5.2` and Ichor avoid full DOM materialization; Blood and Gordon app port materialize full structures; `grace-0.2.17` 10.92* / 10.15; `ichor-0.1.0` 12.02 / 11.78 |
| `json_strict` | **Isolated variant** (absolute ms) | 45.07 / 43.79 | 32.21 / 31.36 · 30.32* / 30.06 | — | 18.25 / 17.59 | — | `ichor-0.1.0` 14.82 / 14.55 (all sum 100k `score` fields = `499950000`) |

---

## 3. Representative Gaps Across Gordon Backends (`gordon-native` vs. `gordon-llvm` / `gordon-c`)

| Direction | Representative Cases | `gordon-native` (R1 / R2) | `gordon-llvm` (R1 / R2) | `gordon-c` (R1 / R2) | Observed Behavior |
| --- | --- | ---: | ---: | ---: | --- |
| Native clearly ahead | `sieve_50m` | 15.00 / 15.00 | 231.39 / 235.67 | 233.77 / 236.16 | Native triggers 1-bit bitset compression (~15x faster) |
| Native clearly ahead | `binary-trees-arena` | 151.14 / 151.51 | 491.84 / 488.11 | 498.64 / 486.92 | Native ~3.2x faster (~26.7k minor faults vs. ~358.7k on LLVM/C) |
| Native clearly ahead | `mandelbrot` | 3,855.92 / 3,848.53 | 4,699.78 / 4,683.48 | 5,250.21 / 5,242.84 | Native ~1.22x faster than LLVM, ~1.36x faster than C |
| Backends close | `vec_sum` / `quicksort_2m` / `crc32c` / `churn` / `heap` | 143 / 204 / 108 / 1,722 / 154 | 144 / 198 / 106 / 1,751 / 160 | 140 / 195 / 103 / 1,743 / 160 | Within ~1%–6% across all three backends |
| LLVM/C clearly ahead | `spectral-norm` | 3,016.19 / 3,017.90 | 614.14 / 613.03 | 574.34 / 574.31 | Largest gap: nested scalar FP64 loops (LLVM/C ~4.9x–5.3x faster) |
| LLVM/C clearly ahead | `tail_lcg` | 78.94 / 78.65 | 15.93 / 15.91 | 15.96 / 15.92 | LLVM/C `-O2` coalesces multi-step affine recurrence (~5.0x faster) |
| LLVM/C clearly ahead | `collatz` | 396.99 / 397.94 | 164.54 / 164.85 | 166.54 / 166.57 | Scalar branch/division loop gap (LLVM/C ~2.4x faster) |
| LLVM/C clearly ahead | `sha256` / `nbody` / `mapint` / `fannkuch-redux` | 554 / 1,342 / 135 / 290 | 378 / 1,246 / 99 / 220 | 385 / 922 / 98 / 231 | LLVM/C ~1.25x–1.47x faster (`gordon-llvm` slightly edges Blood on `fannkuch-redux`) |

---

## 4. Variance Boundaries, Historical Auto-Labels, and Errata Display Scope

1. **Multi-factor variance boundary (no single-cause attribution)**: High noise appears in 33/167 entries (R1) and 29/167 (R2), with `host_telemetry` observing peer-core activity in several groups (up to 38.5% in R1, 27.5% in R2) and small hypervisor steal (1–3 ticks; cgroup throttling 0). On Grace and Ichor `base64`, `sha256`, `crc32c`, and `mapint`, cross-run drift co-occurs with large swings in kernel time (`stime`) and minor page faults (`ru_minflt`)—for example, Grace `sha256` shifts from 89 to 16,440 faults and Grace/Ichor `mapint` shifts from ~174–178 to ~3,240–3,244, while `crc32c` shows large `stime` drift even with unchanged `minflt`. This reflects coupling across kernel time, memory subsystem behavior, and concurrent host load rather than a single cause. By contrast, all 4 strict CLBG kernels, most long-running Gordon cases, and `collatz`/`tail_lcg` agree within ±1% between runs.
2. **Historical JSON immutability and known auto-label / rank errata**: Both archived JSON files are kept byte-for-byte unmodified (sanitized `<repo>/build/...` placeholders and historical reference SHAs contain no private information and need no rewriting). Their embedded automated labels, heuristic ranks, and early auto-rendered reports are historical measurement baselines with the following verified errata (**default `upstream_bench.cli report` leaves input JSON untouched while refreshing stale display descriptions from the current registry with an Errata Display Note, suppressing noisy headline geomean ranks, and splitting partial-subset `clang:nofma` out of full-denominator tables; this page reflects all verified conclusions**):
   - **`threeway/sort`**: Historical JSON mislabeled Grace and Blood as comparison sorts; source and disassembly confirm all four primary implementations (and both historical versions) run $O(N)$ radix sort on 2M `i64`. R2's `=1` tag in historical JSON is solely a 2xIQR heuristic band, not statistical parity (raw runs stably order `ichor < grace < blood < gordon-native`).
   - **`threeway/mapint` and Track 2 auto-ranking**: Historical JSON labeled the three comparators "dynamic growth"; in fact all four request initial capacity `1,000,000` (fixed-capacity vs. growable type only). Historical JSON also flips Track 2 two-case geomean `#1/#2` between runs and prints asymmetric `~2`/`~3 (uncertain)` badges—neither supports declaring a Grace/Ichor winner, statistical tie, or cross-run champion.
   - **`threeway/tail_lcg`**: Historical JSON mislabeled `ichor-v0.1.0-llvm:no_alg_opt` as `TAILREC_50M_STEPS` / `same_actual_work`; disassembly confirms Clang `-O3` coalesces 16 iterations (`5.44 / 5.43 ms`). `blood:overflow_wrap` shares `blood`'s 10-step loop coalescing (~`8.3–8.4 ms`), which historical JSON left under inconsistent `work_class` tags.
   - **`threeway/crc32c` and `threeway/base64`**: Historical JSON gave overly narrow hardware-path descriptions for Grace `v0.5.2` and Ichor `v0.20.0` (`crc32c` uses runtime multi-tier hardware dispatch with fallback; `base64` uses runtime SIMD dispatch). Hardware-tier runs are kernel-noise-dominated and unranked within tier.
   - **`threeway/churn`, `threeway/json`, `blood-clbg`, and RSS semantics**: Static notes in historical JSON for `churn`, `json`, and `binary-trees-arena` contain superseded probe figures; raw `blood-clbg` metadata listed `binary-trees` under `rankable_unmodified_cases` (errata display separates `actively ranked: 4` from `unranked/solo-primary: 1`), and pairwise summaries mixed 2/4-subset `clang:nofma` alongside 4/4 CLBG geomeans. `peak_rss_kib`/`peak_rss_mib` represents the median of 11 per-run peak RSS values.

---

## 5. Full Reproduction and Independent Recomputation Commands

### 1. Build Manifests and Run Formal Single-Core Measurement

`validate` and `run` accept both `--cases A B` and repeated `--cases A --cases B`:

```sh
# 1. Build Gordon: 22 targets x 3 backends (66 entries)
python3 bench/upstream/gordon.py --all-backends \
  --revision ab93eb575c17ef71e49ec61e574446e1b004803d \
  --work-dir build/upstream-gordon

# 2. Prepare third-party upstream comparators (101 entries; pass --clang / --clang-libdir if needed)
python3 bench/upstream/prepare.py --fetch --work-dir build/upstream-work

# 3. Validate manifests and run formal single-core sampling (2 warmups + 11 interleaved rounds)
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli validate \
  --require-oracle \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json

taskset -c 2 env PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli run \
  --mode formal --cpu 2 --warmups 2 --runs 11 \
  --gordon-sdk . --gordon-source-rev ab93eb575c17ef71e49ec61e574446e1b004803d \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json \
  --output-dir build/upstream-formal
```

### 2. Audit, Errata Rendering, and Frozen-Commit Verification (No Re-Measurement Needed)

```sh
# 1) Strictly recompute archived samples on the current errata tree (0 diffs, 0 leaks; runner status HISTORICAL)
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run2.json

# 2) Default errata render with round-trip verification (input JSON untouched; omit --refresh-disclosures if using
#    --preserve-stored-labels; JSON exported via --json-out verifies directly without --refresh-disclosures)
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli report \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --md build/upstream-run1.md --html build/upstream-run1.html
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --refresh-disclosures \
  --md build/upstream-run1.md --html build/upstream-run1.html

# 3) Trace frozen commit 882b079255aae34ce808f79d8be5326fa48fb817 introducing both raw JSON files
#    (also found via: git log --diff-filter=A --format=%H -n 1 -- bench/upstream/results/linux-x86_64-run1.json;
#     never use HEAD~1; frozen CLI v0.2.0 has neither --require-runner-match nor --refresh-disclosures)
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

Zero-dependency standard-library Python script to independently recompute all 167 medians, high-noise counts, 4-case strict CLBG geomeans, 2-case `clang:nofma` comparison, and `mapint` medians:

```sh
python3 -B - <<'PY'
import json, math, pathlib, statistics

for name in ("linux-x86_64-run1.json", "linux-x86_64-run2.json"):
    d = json.loads((pathlib.Path("bench/upstream/results") / name).read_text(encoding="utf-8"))
    entries = [e for g in d["groups"] for e in g["entries"]]
    ok = sum(1 for e in entries if e["measured_valid"] and e["self_check_ok"])
    hn = sum(1 for e in entries if e["stats"]["iqr_pct"] > 5.0 or e["stats"]["mad_pct"] > 3.0)
    err = max(abs(statistics.median(e["raw_wall_ns"]) / 1e6 - e["median_ms"]) for e in entries)
    m = {
        (g["suite"], g["case"], e["participant"]["participant_id"]): statistics.median(e["raw_wall_ns"]) / 1e6
        for g in d["groups"] for e in g["entries"]
    }
    clbg = ("nbody", "spectral-norm", "fannkuch-redux", "mandelbrot")
    gm = {p: math.exp(sum(math.log(m[("blood-clbg", c, p)]) for c in clbg) / 4) for p in ("gordon-native", "blood", "clang")}
    g2_cl = math.sqrt(m[("blood-clbg", "nbody", "clang")] * m[("blood-clbg", "spectral-norm", "clang")])
    g2_nf = math.sqrt(m[("blood-clbg", "nbody", "clang:nofma")] * m[("blood-clbg", "spectral-norm", "clang:nofma")])
    gn, bl = gm["gordon-native"], gm["blood"]
    mg, mi = m[("threeway", "mapint", "grace")], m[("threeway", "mapint", "ichor")]
    print(f"{name}: valid={ok}/{len(entries)} high_noise={hn} max_med_err={err:.1e} "
          f"CLBG4_gm(gordon={gn:.2f}, blood={bl:.2f}, ratio={gn/bl:.2f}x) "
          f"CLBG2(clang={g2_cl:.2f}, nofma={g2_nf:.2f}) "
          f"mapint(grace={mg:.2f}, ichor={mi:.2f})")
PY
```
