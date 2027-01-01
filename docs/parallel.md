# Automatic Parallel Loops

Passing `--workers 4` at compile time allows up to four threads (including the caller) to split a loop's iterations. Omitting the flag or specifying `--workers 1` generates single-threaded code. Source-level `for` loops preserve their original sequential semantics.

The [audio limiter example](../examples/proofs/parallel.gd) clamps samples exceeding a peak threshold to the bounds, preserves in-range values, and accumulates their sum starting from `17`. It computes `701` and exits silently after assertions pass.

```sh
bin/gordon build examples/proofs/parallel.gd --workers 4 --stats -o build/limit
build/limit
bin/gordon run examples/proofs/parallel.gd --workers 1
```

`--stats` prints `parallel_loops` and `parallel_reductions` to stderr. On Linux x86-64, this example reports `parallel_loops=2 parallel_reductions=1`: both clamping and summation emit chunked parallel paths, with summation merging per-chunk results. At runtime, execution may fall back to sequential mode if the input is short, the range needs element-by-element bounds checks, system resources are unavailable, or the target lacks thread support. Large arrays can also hit memory-bandwidth limits; measure 1, 2, and 4 workers on the target machine with the same inputs.

## Writing Parallelizable Loops

```gordon
fn calibrate(samples: vecf, scale: f64, bias: f64) {
    for i in 0..len(samples) {
        samples[i] = samples[i] * scale + bias;
    }
}
```

Each iteration reads and writes only its own `samples[i]`. The compiler splits the range into disjoint contiguous chunks, and each thread processes its chunk in ascending index order. Multiple arrays can be processed together; even if two parameters alias the same array, all reads and writes for a given index remain in the same iteration and run in source order. Before continuing past the loop, the calling thread waits for every chunk to finish.

Iterations can also combine results into a single `i64` or `u64` accumulator, known as an integer reduction.

```gordon
fn sum_samples(samples: vec, seed: i64) -> i64 {
    var sum = seed;
    for i in 0..len(samples) {
        sum = sum + samples[i];
    }
    return sum;
}
```

Each chunk starts its local sum at zero. Once all threads finish, partial sums are combined and `seed` is added once. An empty range returns the original `seed`. Wrapping 64-bit integer addition, subtraction, and multiplication produce identical results when chunked. Bitwise AND, OR, XOR, and conditional updates are also supported. The following patterns stay sequential:

- `sum = sum + samples[i]; samples[i] = sum;` writes each prefix sum, making every chunk depend on the previous chunk's result.
- `sum = samples[i] - sum;` uses the accumulator as the subtrahend. `sum = sum - samples[i];` can parallelize because each element contributes its negation.
- Floating-point addition can change rounding when regrouped. Checked operations such as `checked_add` could also fail at different points if evaluation order changed.

The current [independence analysis](../compiler/parallel.gd) uses conservative rules:

- The outer loop is a bounded `for i in lo..hi` that writes at least one array or updates one integer accumulator. Local computation, branches, and simple nested range loops are allowed. Every element access must index directly with the outer `i`. Reading array and string lengths is allowed.
- The loop body may read outer locals and modify locals declared within the iteration. It may update at most one outer integer binding, referencing it directly only in update expressions of the same reduction kind (addition and subtraction may be mixed). The compiler captures at most 32 outer bindings and limits expression and native stack-frame sizes.
- Reading a prior iteration's intermediate result, accessing globals, allocating, performing I/O, calling user functions, or exiting early inhibits chunking. Operations that may trap—such as integer division by a runtime divisor—also inhibit chunking. Other [single-threaded optimizations](vectorization.md) still apply.
- `ghost` invariants may describe the whole array. Contracts that must execute at the loop header or back-edge keep step-by-step checking.

At runtime, the loop first checks the starting bound and the length of every captured sequence. If `hi` exceeds an array's length while an inner condition guards the access, the program may still be valid; the loop falls back to sequential execution and traps only if an out-of-bounds element is actually accessed. Empty ranges read nothing. Currently, plain loops assign at least 16,384 iterations per thread, and loops with an inner loop assign at least 256 iterations per thread. Thresholds may change with tuning.

## Platforms and Resources

`build`, `run`, `test`, and `bench` accept decimal integers from 1 through 64. `--workers` is mutually exclusive with `--scalar` and `--debug`. It applies to executable builds, not library exports. No separate threading package is required.

| Backend / Target | Execution mechanism |
| --- | --- |
| Direct Linux native emission | Spawns threads with [clone](https://man7.org/linux/man-pages/man2/clone.2.html) and waits on exit with [futex](https://man7.org/linux/man-pages/man2/futex.2.html). Single-threaded builds omit this dispatch code. |
| Direct Windows native emission and linkable backends | Windows threads. |
| Direct macOS native emission; C, LLVM, and assembly output on other POSIX systems | POSIX threads. Relinking text artifacts whose first-line header marker was preserved via `gordon link` automatically includes the required runtime and linker flags. |
| WASI Preview 1 | Accepts the same build flags and runs single-threaded. |

Worker threads borrow data only for the duration of the loop, each reserving a 128 KiB stack. If thread creation hits a resource limit partway through, the calling thread executes the entire unassigned suffix. Already-spawned threads finish before stacks are released and the loop returns. Gordon programs manage no thread objects and introduce no garbage collector.

## Verification and Replay

`-j` limits concurrent verification worker processes; `--workers` limits runtime threads in the generated program. Both flags are configured independently. Using `--workers` with `verify` requires `-o`.

```sh
work=$(mktemp -d)
src=examples/proofs/parallel.gd
bin/gordon verify "$src" --total -j 2 --workers 4 --erase-contracts \
    --emit-smt "$work/proof" -o "$work/limit"
bin/gordon replay "$work/proof" --source "$src" --binary "$work/limit"
"$work/limit"
```

This proof covers arbitrary-length sample vectors and any non-negative peak threshold, checking both output range and each output element's relation to its input. `sum_samples`'s postcondition defines sequential summation with `fold_left`, covering any `i64` seed and wrapping accumulation. The test entry passes 131,077 samples—enough to trigger 4-way chunking and exercise an uneven tail. The verifier proves the typed program's sequential semantics; the compiler's independence check, machine-code generation, thread spawning, and synchronization remain trusted. `replay --source` rebuilds using the recorded worker count and verifies the artifact digest. See [Proof Replay](replay.md).
