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
| **Gordon** | **1.45** | **9,419** | none |
| **Ichor** | 47.86 | 41,432 | `libc.so.6` |
| **Grace** | 119.58 | 37,784 | none |
| **C (Clang 19)** | 179.86 | 18,752 | `libc.so.6` |
| **Rattle** | 261.30 | 216,216 | none |
| **Blood** | 6,668.23 | 215,664 | `libc.so.6` |
| **Rust (Fat LTO)** | 6,730.65 | 371,120 | `libgcc_s.so.1`, `libc.so.6` |

### 1. Whole-Process End-to-End (`spawn`, `cp=0`, 44.4k Graph, ms)

| Language | Startup | Load CSR | Route 1 Found | Route 2 Found | Route 3 Found | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Rattle** | 0.150 | 0.361 | **1.345** | **1.241** | **1.795** | 1,592 KiB |
| **C (Clang)** | 0.295 | 0.348 | 1.481 | 1.343 | 2.024 | 2,956 KiB |
| **Rust (LTO)** | 0.444 | 0.294 | 1.563 | 1.457 | 2.001 | 3,348 KiB |
| **Blood** | 0.316 | 0.462 | 1.584 | 1.461 | 1.993 | 3,700 KiB |
| **Grace** | **0.090** | 0.363 | 1.777 | 1.560 | 2.429 | **1,476 KiB** |
| **Gordon** | **0.091** | 0.802 | 1.770 | 1.662 | 2.285 | 2,304 KiB |
| **Ichor** | 0.290 | 0.352 | 2.064 | 1.817 | 2.870 | 3,132 KiB |

### 2. Pure Dijkstra Kernel (`warm`, reusable buffers, ms)

| Language | 44.4k R1 / R2 / R3 | 261k Full R1 / R2 / R3 |
| --- | --- | --- |
| **Blood** | 0.542 / 0.421 / 0.911 | **3.227 / 2.601 / 5.977** |
| **C (Clang)** | 0.631 / **0.417** / **0.909** | 3.324 / **2.564** / 6.172 |
| **Rattle** | 0.566 / 0.434 / 0.960 | 3.352 / 2.701 / 6.159 |
| **Rust (LTO)** | 0.577 / 0.451 / 0.978 | 3.476 / 2.792 / 6.403 |
| **Gordon** | **0.610 / 0.473 / 1.058** | **3.563 / 2.850 / 6.657** |
| **Grace** | 0.712 / 0.545 / 1.208 | 4.157 / 3.354 / 7.938 |
| **Ichor** | 1.068 / 0.805 / 1.819 | 6.161 / 4.900 / 11.297 |

### 3. Fresh-Allocation Churn per Query (`alloc`, 21 runs, ms & minor page faults)

| Language | 44.4k R1 / R2 / R3 (`minflt`) | 261k Full R1 / R2 / R3 (`minflt`) |
| --- | --- | --- |
| **Blood** | **0.550 / 0.416 / 0.926** (456) | **3.412 / 2.671 / 5.989** (2,100) |
| **Rattle** | 0.562 / 0.467 / 0.967 (422) | 3.501 / 2.835 / 6.157 (2,005) |
| **Gordon** | **0.624 / 0.486 / 1.063** (635) | **3.586 / 2.974 / 6.658** (3,171) |
| **Grace** | 0.721 / 0.565 / 1.213 (410) | 4.290 / 3.457 / 7.790 (2,248) |
| **C (Clang)** | 0.614 / 0.501 / 1.092 (1,965) | 4.511 / 3.760 / 7.325 (18,178) |
| **Rust (LTO)** | 0.677 / 0.531 / 1.080 (2,044) | 4.659 / 3.891 / 7.656 (18,188) |
| **Ichor** | 1.077 / 0.861 / 1.875 (490) | 6.361 / 5.169 / 11.748 (2,287) |

Under fresh-allocation churn on the 261k full graph, glibc's `malloc`/`free` returns >128 KiB `mmap` chunks on every query (~18,180 minor page faults), causing **Gordon's bounded `arena` slab reuse** to beat both **Rust `-O3 LTO`** (by 1.15×–1.31×) and **Clang C `-O3`** (by 1.10×–1.26×).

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
