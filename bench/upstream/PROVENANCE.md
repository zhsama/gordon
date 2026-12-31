# 上游基准来源与校验和（`bench/upstream/`）

机器可核验的上游提交与逐文件 SHA-256 固定在 [pins.json](pins.json)，由 [prepare.py](prepare.py) 强制校验。仓库不重新分发任何第三方源码树、编译器二进制或原始本机日志。跨语言复现步骤、共享夹具策略与公平性披露见 [docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md) 与 [gordon/DIFFERENCES.md](gordon/DIFFERENCES.md)；Gordon 移植源码对应的 MIT / Revised 3-Clause BSD 许可原文见 [gordon/THIRD-PARTY-NOTICES.md](gordon/THIRD-PARTY-NOTICES.md)。

## 1. 固定的官方仓库、工具链与许可归属

| 组件 | 官方来源 | 固定标签 / 提交 | 归档或种子 SHA-256 | 已核验二进制 / Stage-1 SHA-256 | 许可与版权归属 |
| --- | --- | --- | --- | --- | --- |
| Grace `v0.5.2`（主对照，零 LLVM 原生） | `https://github.com/egoist/grace` · [Linux x86-64 tar.gz](https://github.com/egoist/grace/releases/download/v0.5.2/grace-v0.5.2-x86_64-unknown-linux-gnu.tar.gz) | `v0.5.2` / `abfe919327c6edf4a094bba423ef0173ed3c487c` | `f374659474b51f2dc181636f6ba71e28155c912e6707b8524e268a5f9e882698` | `b80308dc11eb5522e87d370c9fe5f978b3477442a30f40234e5bb7c97f28f4b5` (`grace`) | MIT — Copyright (c) 2026 EGOIST |
| Grace `v0.2.17`（历史三方对照，LLVM + Clang） | `https://github.com/egoist/grace` · [Linux x86-64 tar.gz](https://github.com/egoist/grace/releases/download/v0.2.17/grace-v0.2.17-x86_64-unknown-linux-gnu.tar.gz) | `v0.2.17^{}` / `f71fc0aa0600a7b594348cd4d23cc272299f24b6` | `054b33533374899e2ef13799bb05c658acac8ce8ee58d372413c2b19dbf41090` | `753d0f609b2b1fd181a605295b4f460b38ac576925609d49fd31785c856db29c` (`grace`) | MIT — Copyright (c) 2026 EGOIST（全部 13 个 `.grace` 基准文件与 `v0.5.2` 逐字节一致） |
| Ichor `v0.20.0`（主对照，零 LLVM 原生；自报 `0.13.0`） | `https://github.com/yetone/ichor` (`bootstrap/ichor_stage0.linux-x64.gz`) | `v0.20.0^{}` / `6e22019522f99683516ba93519312d186dbfa5bf` | `a6c0e9f0a96b7c266a3ff54e6b9858b8ae54595d2936422214264f36d06da800` | `f4074453c3f7591be601fe46b36b55308c18a8b7abd00b2c92cc2565cbb8b920` (`stage1 == stage2 == release ichor-0.20.0-linux-x64`) | MIT — Copyright (c) 2026 yetone |
| Ichor `v0.1.0`（历史三方对照，LLVM + Clang） | `https://github.com/yetone/ichor` (`bootstrap/ichor_stage0.ll.gz`) | `v0.1.0` / `2e211e14683db4ddba74dda275321135391c75d4` | `fdddaea9caa3e5690f7e0d8135f7d22ecec7610c06f12352227a7c194a15de3b` | `e8f8cfccbceddf3244fb94e1a7902301e7ae2133cdbb6b8f24099e53c7164da2` (`stage1.ll == stage2.ll`) | MIT — Copyright (c) 2026 yetone（全部 14 个 `.ichor` 基准文件与 `v0.20.0` 逐字节一致） |
| Blood `0.0.26` 编译器 | `https://github.com/anomalyco/blood` · [Linux x86-64 tar.gz](https://github.com/anomalyco/blood/releases/download/v0.0.26/blood-0.0.26-linux-x86_64.tar.gz) | `v0.0.26` / `5e39bf1df33b6f948a10ad29dc8060682bf0233d` | `48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6` | `f6f1c44da629d35f7fc79dfb3fe16bbc4ed8aaeaba0877659229b579e2413f40` (`blood`) | MIT — Copyright (c) 2026 Anomaly |
| Blood CLBG 与 C 对照 | `https://github.com/anomalyco/blood-benchmarks` | `ea998302e1b75bf83ada955fad752a2c7487bb68` | 逐文件 SHA-256 见 `pins.json` | 记录于生成的 `cases.json` | MIT — Copyright (c) 2026 Anomaly + Revised 3-Clause BSD（`benches/clbg-kernels/`，Copyright (c) 2004–2026 CLBG contributors；上游 `THIRD-PARTY-NOTICES.md` SHA-256 `2ef6057289488a950486175a4ac7cf86210a53ab2daa57a89a58c6245f2f13e8`） |
| Blood 三方（`5+8`）源码 | `https://github.com/egoist/grace` (`bench/blood/`) | `abfe919327c6edf4a094bba423ef0173ed3c487c` | 逐文件 SHA-256 见 `pins.json` | 记录于生成的 `cases.json` | MIT — Copyright (c) 2026 EGOIST |

## 2. 官方构建标志摘要

- **Grace**：`grace build <src> --release -o <out>`（绝不使用 `--supercompile`）。`v0.5.2` 在 `PATH=/usr/bin:/bin` 下零 LLVM 构建；`v0.2.17` 需 `--clang`。
- **Ichor**：`ICHOR_THREADS=1 ichor build --release <src> -o <out>`。`v0.20.0` 在 `PATH=/nonexistent` 下运行（诊断附加 `--no-alg-opt`、`ICHOR_NO_HW_SHA2=1`）；`v0.1.0` 经 `clang -O3 -march=native -Wno-override-module ... -lm` 自举（诊断附加 `--no-alg-opt`、`--arch portable`）。
- **Blood 与 Clang C**：`BLOOD_TOOLCHAIN=local BLOOD_CPU=x86-64-v3 BLOOD_JOBS=1 blood --db <dir> build --release [--lto=thin] <entry> -o <out>`（`BLOOD_CACHE_DIR` 位于 Git 树外）；Clang C 对照使用 `clang -O3 -march=x86-64-v3 [-ffp-contract=off] <src> -lm -o <out>`（`mandelbrot` 主项与 `nbody`/`spectral-norm` 的 `nofma` 变体强制加 `-ffp-contract=off`）。
- **共享 JSON 输入**：`/tmp/grace_std_bench/payload.json`（`7,827,791` B，SHA-256 `3e902759134b5aea659e3c8204569a7fd767aaf81e6aa6afe8815b2c10f4c156`），冲突拒覆盖策略见 [docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md)。
