# Auto-Vectorization via Grayscale Conversion

[grayscale.gd](../examples/proofs/grayscale.gd) takes a `vec32` of 4-byte `0xAARRGGBB` pixels and writes 1-byte luminance values to a `buf`. Red, green, and blue channels are weighted by 77, 150, and 29, rounded by adding 128, and shifted right by 8 bits. The weights sum to 256, so full white maps cleanly to 255.

```gordon
let color = pixels[i];
let red = (color >> 16) & 255;
let green = (color >> 8) & 255;
let blue = color & 255;
gray[i] = (red * 77 + green * 150 + blue * 29 + 128) >> 8;
```

## Running and Verifying

Run from the repository root on Linux x86-64. The example includes assertions and exits quietly on success; `--stats` prints to stderr.

```sh
bin/gordon build examples/proofs/grayscale.gd --stats -o build/gray
build/gray
bin/gordon build examples/proofs/grayscale.gd --scalar --stats -o build/gray-scalar
build/gray-scalar
```

With Z3, you can also verify array safety, the output formula, and termination for arbitrary equal-length inputs. Choose a nonexistent output directory for the proof bundle:

```sh
bin/gordon verify examples/proofs/grayscale.gd --total --erase-contracts \
  --emit-smt build/gray-proof -o build/gray-verified
bin/gordon replay build/gray-proof --source examples/proofs/grayscale.gd \
  --binary build/gray-verified
build/gray-verified
```

The `ghost invariant` states that every pixel written so far satisfies the formula. To refute "some pixel has the wrong result," the verifier splits on whether that index is the current write: if so, it substitutes the new value and checks rounding and byte truncation; otherwise, the invariant from the prior step closes the case. Try changing `red * 77` in the body to `red * 76` while leaving the contracts intact and running `bin/gordon verify examples/proofs/grayscale.gd --function grayscale --total` to inspect the counterexample.

[Verification](verification.md) operates on the typed IR, and replay checks source and binary digests. Machine instruction correctness is verified independently by [lane boundary tests](../tests/test_lanes.py) and [multi-CPU differential tests](../tools/check_x86.py).

## Reading Compiler Statistics

Simple contiguous integer sums and byte counts are reported separately under `vector_loops`. For instance, `count_byte` in the [byte scan benchmark](../bench/scan/main.gd) compares 32 bytes per iteration on direct [ARM64](arm64.md), Linux i686, and Windows/macOS x86-64 targets. `count_if(i in lo..hi, needle == data[i])` and `fold_left(i in lo..hi, x=seed, x+data[i])` reuse these same kernels when the predicate is a single-byte equality/inequality comparison or the reduction is integer addition. Bounds and initial values are evaluated once; if the full range cannot be proven in bounds, the compared value lies outside byte range, or the length is shorter than one chunk, execution falls back to original elementwise order. Because `vector_loops` aggregates several specialized patterns, do not add it to the counters below as a speedup metric.

[Search loops](../compiler/asm_search.gd) also increment `vector_loops`. All three direct ARM64 targets use [NEON](../compiler/neon_search.gd), while Linux i686 and Windows/macOS x86-64 use [SSE2](../compiler/sse_search.gd), comparing 16 bytes, 4 unsigned `vec32` elements, or 2 signed `vec` elements per step. A loop such as `for i in 0..n { if a[i] < b[i] { return i; } }` resumes scalar execution at the first possible match, preserving exact evaluation order even when later condition clauses call functions or mutate arrays. If any part of the range could trap out of bounds, the compiler retains per-element checks so an earlier `return` still occurs before the failing index.

Linux x86-64 and the three direct ARM64 backends share the [lane loop analysis](../compiler/lanes.gd). `lane_loops` counts integer and floating-point loops vectorized through this pass; `dword_loops` and `float_loops` count the subsets using 32-bit integer lanes and binary64 floating-point lanes respectively. For `grayscale.gd`, the defaults report `lane_loops=1`, `dword_loops=1`, and `float_loops=0`; `--scalar` or `--sse2` on Linux x86-64 drops all three to `0`. These counters reflect generated code—runtime dispatch still validates CPU features, OS support, index ranges, and array lengths.

| ISA Path | `i64` or `f64` Elements / Batch | 32-Bit Narrowed Elements / Batch |
| --- | ---: | ---: |
| [ARM64 NEON](arm64.md) | 2 | 4 |
| AVX2 | 4 | 8 |
| AVX-512F, BW, DQ | 8 | 16 |

On Linux x86-64, `--avx2` caps dispatch at the AVX2 path. Inputs shorter than one full 512-bit batch (16 elements at 32 bits, 8 at 64 bits), CPUs or OSes lacking required features or register-state saving, or unproven ranges run the scalar loop. Vector execution starts at the loop's lower bound, and trailing partial batches run elementwise. Other architectures, LLVM, and C use their own code-generation strategies.

## Eligible Loop Shapes

[Lane analysis](../compiler/lanes.gd) matches half-open `for` loops containing integer `let` bindings, same-index reads and writes, side-effect-free wrapping integer arithmetic, bitwise operations, and constant shifts, plus an optional simple additive accumulator. When multiple aliases refer to the same object, later reads observe prior writes already truncated to element width. Because every access uses the same index, iterations touch disjoint elements. Loop-carried dependencies such as `a[i] = a[i-1] + 1`, remaining loop checks, and potentially trapping calls prevent vectorization.

[Bit-width analysis](../compiler/lanes_width.gd) tracks unsigned upper bounds per expression. Addition, subtraction, multiplication, bitwise ops, and left shifts only need to preserve the low 32 bits, whereas right shifts and accumulator inputs require proving the high 32 bits are zero. Potentially negative right-shift operands or 8-byte array accesses keep 64-bit lanes. Summing 32-bit values widens each element before accumulating modulo 2⁶⁴.

[Register allocation](../compiler/lanes.gd) reserves vector registers for loop-invariant broadcast constants, index vectors, and accumulators, freeing ordinary intermediates after their last use. If register demand exceeds capacity, vectorization is skipped. AVX2, AVX-512, and NEON provide 14, 30, and 20 vector value registers respectively.

## Processing Input in Chunks

The program below counts newline bytes on standard input. Because the input is consumed only by a single full-range count expression, the direct Linux x86-64 backend accumulates while reading (`streams=1` in `--stats`).

```gordon
fn main() {
    let data = read_stdin();
    println(count_if(i in 0..len(data), data[i] == '\n'));
}
```

Replacing the count with `fold_left(i in 0..len(data), total = 7, total + data[i])` likewise streams; the seed `7` is added exactly once, including on empty input. Reading `data` again later or using `len(data)` in the seed retains full buffering. Use `--scalar` as a baseline. For an example counting bytes, lines, and words in one pass, see [Streaming File Counts](streams.md).

## Floating-Point Calibration

The [sensor example](../examples/proofs/affine.gd) updates `values[i] = scale * values[i] + bias` in place. Multiplication and addition execute as separate steps so each rounds to `f64` independently. Negation flips only the sign bit, preserving NaN payloads and signed zeros, and arithmetic NaNs are canonicalized before being stored or negated. Sequential floating-point reductions preserve scalar order.

```sh
bin/gordon build --stats examples/proofs/affine.gd -o build/calibrate
bin/gordon build --target aarch64-linux --stats examples/proofs/affine.gd -o build/calibrate-arm
bin/gordon verify examples/proofs/affine.gd --total
```

On Linux x86-64, both builds report `float_loops=1`. The example operates on 17 elements, handling the final element on the scalar tail. See the counterexample in [float differential tests](../tests/test_float.py), where multiplying, rounding, and subtracting `1` produces `0`, whereas fused multiply-add produces `−2⁻⁵⁴`.

Compare batch execution and scalar tails with [LLVM 19's loop vectorization guide](https://releases.llvm.org/19.1.0/docs/Vectorizers.html), and consult the [Intel Architectures Software Developer's Manual](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html) for instruction semantics and CPUID feature bits.
