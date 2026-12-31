# Third-Party Notices and Upstream Attribution (`bench/upstream/gordon/`)

The Gordon (`.gd`) benchmark ports in `bench/upstream/gordon/` are faithful algorithmic ports derived from the pinned upstream repositories listed below. No third-party source trees or binaries are redistributed here; all applicable upstream copyright notices and license texts are retained verbatim.

---

## 1. `yetone/ichor` — MIT License

- **Repository:** `https://github.com/yetone/ichor`
- **Pinned Revision:** `6e22019522f99683516ba93519312d186dbfa5bf` (`v0.20.0`)
- **Derived Ports:**
  - `core/`: `collatz.gd`, `vec_sum.gd`, `sieve_50m.gd`, `quicksort_2m.gd`, `tail_lcg.gd`, `controls/quicksort_2m_ichor_rec.gd`
  - `std/`: `crc32c`, `sha256`, `base64`, `churn`, `mapint`, `heap`, `sort`, `json`, `json_strict` (and shared `json_lib`)
- **Referenced Upstream Paths:** `bench/run_3way_bench.ichor`, `bench/run_strict_bench.ichor`, `bench/codegen/*.ichor`, `bench/std_ichor/*.ichor`

```text
MIT License

Copyright (c) 2026 yetone

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2. `egoist/grace` (including Blood and C Three-Way References) — MIT License

- **Repository:** `https://github.com/egoist/grace`
- **Pinned Revision:** `abfe919327c6edf4a094bba423ef0173ed3c487c` (`v0.5.2`)
- **Derived Ports:**
  - `core/`: `collatz.gd`, `vec_sum.gd`, `sieve_50m.gd`, `quicksort_2m.gd`, `tail_lcg.gd`, `controls/tail_lcg_iter.gd`
  - `std/`: `crc32c`, `sha256`, `base64`, `churn`, `mapint`, `heap`, `sort`, `json`, `json_strict` (shared payload schema)
- **Referenced Upstream Paths:** `bench/grace/*.grace`, `bench/std_grace/*.grace`, `bench/blood/{main,std_bench,package}.blood`, `bench/c/*.c`, `bench/run_stdlib.py`

```text
MIT License

Copyright (c) 2026 EGOIST

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 3. `anomalyco/blood-benchmarks` — MIT License

- **Repository:** `https://github.com/anomalyco/blood-benchmarks`
- **Pinned Revision:** `ea998302e1b75bf83ada955fad752a2c7487bb68`
- **Derived Ports:** `clbg/{nbody,spectral-norm,fannkuch-redux,mandelbrot,binary-trees,binary-trees-arena}/main.gd`
- **Referenced Upstream Path:** `benches/clbg-kernels/`

Per upstream `THIRD-PARTY-NOTICES.md`, both the MIT License below and the Revised 3-Clause BSD License in Section 4 apply to `benches/clbg-kernels/` and its derived ports.

```text
MIT License

Copyright (c) 2026 Anomaly

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 4. The Computer Language Benchmarks Game — Revised BSD License (3-Clause BSD)

- **Upstream:** `https://benchmarksgame-team.pages.debian.net/benchmarksgame/`
- **Copyright:** Copyright (c) 2004-2026 The Computer Language Benchmarks Game contributors
- **Scope:** Derived benchmark algorithms and reference definitions for `clbg/{binary-trees,binary-trees-arena,fannkuch-redux,mandelbrot,nbody,spectral-norm}/main.gd`.

```text
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software
   without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO THE
IMPLIED WARRANTIES OF MERCHANTABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE, ARISING FROM, OUT OF OR IN
ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY
OF SUCH DAMAGE.
```
