# Multi-Language London Dijkstra Benchmark (`bench/dijkstra/`)

A pluggable cross-language shortest-path benchmark and 1080p slow-motion comparison video generator on the real Central London OpenStreetMap road network.

## Supported Languages (7 Built-In Plugins)

Every language lives in its own plugin folder under `langs/<id>/` with a `lang.json` manifest and solver source implementing the shared CLI contract (`dump`, `spawn`, `bench warm`, `bench alloc`):

| ID | Language & Toolchain | Backend | Binary Format / Deps |
| --- | --- | --- | --- |
| `gordon` | Gordon 0.1 (`gordon build`) | Self-hosted zero-LLVM native x86-64 | Static ELF, 0 dynamic libs |
| `rust` | Rust 1.85 (`-O3 -C lto=fat -C codegen-units=1 -C panic=abort`) | LLVM 19 | Dynamic (`libc`, `libgcc_s`) |
| `c` | Clang 19 (`-O3 -march=x86-64-v3`) | LLVM 19 | Dynamic (`libc`) |
| `blood` | Blood 0.0.26 (`--release --opt 3 --lto thin`) | LLVM 19 | Dynamic (`libc`) |
| `rattle` | Rattle `3237c1496` (`--unproved -O3 --whole-program`) | LLVM | Static PIE, 0 dynamic libs |
| `grace` | Grace `v0.5.2` (`--release`, `PATH=/usr/bin:/bin`) | Self-hosted zero-LLVM native x86-64 | Static ELF, 0 dynamic libs |
| `ichor` | Ichor `v0.20.0` (`--release`, `PATH=/nonexistent`) | Self-hosted zero-LLVM native x86-64 | Dynamic (`libc`) |

## Quick Start

```bash
# 1. Fetch real Central London OSM data and build CSR graphs + label-free basemaps
python3 bench/dijkstra/prepare_data.py

# 2. List discovered language plugins
python3 bench/dijkstra/run.py --list-langs

# 3. Run benchmark on any subset of languages (default: all 7)
python3 bench/dijkstra/run.py \
  --langs gordon rust c blood rattle grace ichor \
  --modes spawn warm alloc --also-full \
  --runs 21 --warmups 3 --builds 3 --cpu 2 \
  --output bench/dijkstra/results/linux-x86_64.json

# 4. Render a 1080p 2,000x slow-motion comparison video for ANY two languages
python3 bench/dijkstra/render_video.py --left rust   --right gordon
python3 bench/dijkstra/render_video.py --left blood  --right gordon
python3 bench/dijkstra/render_video.py --left rattle --right gordon
python3 bench/dijkstra/render_video.py --left grace  --right ichor
```

## Gordon performance check

[Gordon Dijkstra](../../.github/workflows/dijkstra.yml) compares each PR merge with
its base commit and each push to `main` with the previous tip. When `main` is
created, both builds use its initial tip. The job uses the
[frozen London inputs](data/README.md) offline. It leaves the formal results and
the data used by the video renderer untouched.

Run the same check on Linux x86-64 with Python 3.12, GCC, binutils and `taskset`.
Each tree must contain the Gordon solver. From the candidate checkout, use a
base revision such as `origin/main` on a feature branch.

```bash
base=$(mktemp -d)
git archive origin/main | tar -x -C "$base"
python3 -B "$base/build.py"
python3 -B build.py
python3 -B bench/dijkstra/check_performance.py --baseline "$base"
```

Each compiler builds its own version of the solver on the same CPU (select with
`--cpu`). The check validates distances, settled counts and path lengths for all
three routes and compares each path and exploration trace byte for byte with
the C implementation. Build failures, incorrect results and missing samples
fail the check. Identical solver executables still get a build-time comparison
and one correctness pass through every mode.

| Metric | Graphs | Warmups + samples per batch | Allowed increase |
| --- | --- | --- | --- |
| Clean `gordon build` of the solver | — | 1 + 5 | 20% |
| `spawn` time to solution, separately for `cp=0` and `cp=128` | Contracted | 1 + 5 | 15% |
| `warm` and `alloc` total time per query | Both | 3 + 7 | 10% |
| `alloc` minor page faults per process, including graph load and warmups | Both | Same `alloc` batch | 10% |

For each route and mode, five pairs of batches alternate which version runs
first. The check takes the median of the five candidate/base ratios, using each
batch's median time or its process fault count. It repeats an over-limit case
with the initial order reversed and fails only if the same metric exceeds the
limit twice. Minor faults track page allocation pressure and do not measure
peak resident memory directly.

## Benchmark Methodology & Modes

- **Dataset**: Real Central London drivable OpenStreetMap road network (`51.430..-0.260` to `51.595..0.020`), largest connected component:
  - **Contracted intersection graph** (`london_contracted_csr.bin`, 996 KB): `44,420` intersections, `102,338` directed road segments, `571,004` preserved curved polyline vertices.
  - **Full uncontracted OSM graph** (`london_csr.bin`, 4.89 MB): `261,086` nodes, `480,453` directed edges.
- **3 Canonical London Routes** (all 7 languages verified **21/21 bit-for-bit identical** settled-edge traces and exact shortest paths):
  1. **Priory Road → Trafalgar Square**: `7.02 km` (`70,231 dm`), `10,862` settled intersections (`63,807` full nodes)
  2. **Studholme Street → St Paul’s**: `5.90 km` (`58,979 dm`), `8,963` settled intersections (`52,104` full nodes)
  3. **Richmond Road → Westminster Bridge**: `8.96 km` (`89,625 dm`), `19,148` settled intersections (`115,530` full nodes)
- **3 Measurement Modes** (single-core pinned `taskset -c 2`, `CLOCK_MONOTONIC` shared with `launch_bench.c` + `wait4` `ru_maxrss` / `ru_minflt`, 21 interleaved runs after warmups):
  - `spawn`: Cold whole-process execution (`execve → load CSR → setup → Dijkstra → Found`), measured both uninstrumented (`cp=0`) and with 128-node trace checkpoints (`cp=128`) for real-time video rendering.
  - `warm`: Graph preloaded once; reusable pre-allocated `dist`/`prev`/`heap` buffers (`dist` zeroed per query) — isolates pure Dijkstra compute kernel speed.
  - `alloc`: Graph preloaded once; freshly allocates and frees/resets `dist`/`prev`/`heap` on **every** query — stresses allocator / arena reuse and kernel page-fault behavior.

## Linux x86-64 Formal Results (`results/linux-x86_64.json`, 21-Run Medians, Intel Xeon)

### Compile Time & Stripped Binary Size

| Language | Median Build (ms) | Stripped Size (B) | Dynamic Libs |
| --- | ---: | ---: | --- |
| **Gordon** | **1.43** | **9,510** | none |
| **Ichor** | 53.48 | 41,432 | `libc.so.6` |
| **Grace** | 121.58 | 37,784 | none |
| **C (Clang 19)** | 211.55 | 18,752 | `libc.so.6` |
| **Rattle** | 300.98 | 216,216 | none |
| **Blood** | 6,783.74 | 215,664 | `libc.so.6` |
| **Rust (Fat LTO)** | 7,023.15 | 371,120 | `libgcc_s.so.1`, `libc.so.6` |

### 1. Whole-Process End-to-End (`spawn`, `cp=0`, 44.4k Graph, ms)

| Language | Startup | Load CSR | Route 1 Found | Route 2 Found | Route 3 Found | Peak RSS | `minflt` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Gordon** | 0.093 | 0.329 | **1.304** | **1.149** | 1.768 | 1,500 KiB | **384** |
| **Rattle** | 0.150 | 0.341 | 1.327 | 1.192 | **1.741** | 1,592 KiB | 422 |
| **C (Clang)** | 0.295 | 0.334 | 1.476 | 1.293 | 1.928 | 2,956 KiB | 442 |
| **Blood** | 0.314 | 0.450 | 1.551 | 1.415 | 1.930 | 3,744 KiB | 455 |
| **Rust (LTO)** | 0.454 | **0.280** | 1.557 | 1.413 | 1.971 | 3,352 KiB | 457 |
| **Grace** | **0.090** | 0.347 | 1.753 | 1.503 | 2.211 | **1,472 KiB** | 395 |
| **Ichor** | 0.301 | 0.333 | 2.033 | 1.784 | 2.794 | 3,132 KiB | 448 |

### 2. Pure Dijkstra Kernel (`warm`, reusable buffers, ms)

| Language | 44.4k R1 / R2 / R3 | 261k Full R1 / R2 / R3 |
| --- | --- | --- |
| **Blood** | 0.569 / **0.413** / 0.919 | **3.175 / 2.556 / 5.912** |
| **C (Clang)** | **0.533** / 0.445 / **0.914** | 3.224 / 2.621 / 6.013 |
| **Rattle** | 0.559 / 0.431 / 0.952 | 3.297 / 2.692 / 6.046 |
| **Rust (LTO)** | 0.574 / 0.447 / 0.977 | 3.411 / 3.042 / 6.300 |
| **Gordon** | **0.625 / 0.486 / 1.073** | **3.606 / 3.199 / 6.638** |
| **Grace** | 0.707 / 0.542 / 1.195 | 4.069 / 3.404 / 7.512 |
| **Ichor** | 1.043 / 0.801 / 1.824 | 6.468 / 4.866 / 11.097 |

### 3. Fresh-Allocation Churn per Query (`alloc`, 21 runs, ms & minor page faults)

| Language | 44.4k R1 / R2 / R3 (`minflt`) | 261k Full R1 / R2 / R3 (`minflt`, RSS) |
| --- | --- | --- |
| **Blood** | **0.536 / 0.427 / 0.910** (456) | **3.452 / 2.636 / 5.925** (2,100, 11,256 KiB) |
| **Rattle** | 0.564 / 0.433 / 0.963 (422) | 3.404 / 2.779 / 6.225 (2,006, 7,096 KiB) |
| **Gordon** | **0.636 / 0.481 / 1.088** (**391**) | **3.742 / 2.938 / 6.759** (**1,977**, **6,784 KiB**) |
| **Grace** | 0.721 / 0.552 / 1.215 (410) | 4.224 / 3.396 / 7.667 (2,248, 7,936 KiB) |
| **C (Clang)** | 0.617 / 0.502 / 1.007 (1,966) | 4.504 / 3.746 / 7.164 (18,176, 8,300 KiB) |
| **Rust (LTO)** | 0.671 / 0.537 / 1.075 (2,043) | 4.871 / 3.930 / 7.497 (18,143, 8,908 KiB) |
| **Ichor** | 1.078 / 0.836 / 1.875 (490) | 6.443 / 5.140 / 11.383 (2,286, 9,576 KiB) |

Under fresh-allocation churn on the 261k full graph, glibc's `malloc`/`free` returns >128 KiB `mmap` chunks on every query (~18,150 minor page faults), causing **Gordon's zero-copy CSR + bounded `arena` slab reuse** to achieve the lowest peak RSS (`6,784 KiB`) and lowest minor page faults (`1,977`) of all 7 languages while beating both **Rust `-O3 LTO`** (by 1.11×–1.34×) and **Clang C `-O3`** (by 1.06×–1.27×).

## Adding a New Language Plugin

To add any new language (e.g., Zig, Go, C++, Odin, Nim) with **zero edits** to `run.py` or `render_video.py`:

1. Create `bench/dijkstra/langs/<id>/` with your solver implementing `dump`, `spawn`, and `bench <warm|alloc>`.
2. Add `bench/dijkstra/langs/<id>/lang.json` with display name, `clock_mode` (`"absolute"` or `"relative"`), RGB `theme`, and `"build_cmd"` (using `{src}`, `{out}`, `{cache}` placeholders), e.g.:
   ```json
   {
     "id": "zig",
     "display_name": "Zig",
     "clock_mode": "absolute",
     "build_cmd": ["zig", "build-exe", "-OReleaseFast", "-femit-bin={out}", "{src}/main.zig"],
     "version_cmd": ["zig", "version"],
     "theme": {
       "title": [202, 138, 4],
       "accent": [217, 119, 6],
       "explored": [234, 179, 8],
       "frontier": [113, 63, 18],
       "route": [202, 138, 4],
       "route_outline": [113, 63, 18],
       "dot": [217, 119, 6]
     }
   }
   ```
3. Run `python3 bench/dijkstra/run.py --langs gordon zig` and `python3 bench/dijkstra/render_video.py --left zig --right gordon`.
