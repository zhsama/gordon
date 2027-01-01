# Gordon Runtime

## Direct Linux x86-64 Backend

Executables produced by the direct Linux x86-64 backend invoke Linux syscalls directly with no libc, dynamic loader, or garbage collector. Starting from reachable entry points and relocation edges, the compiler embeds only the position-independent runtime code and data actually used. Programs run single-threaded by default; `--workers` spawns helper threads with `clone` and `futex` for independent loops, and the scheduler is omitted when unused (see [Parallel Loops](parallel.md)).

## Building and Verification

Run from the repository root with Python 3.11+ and GNU binutils (`as`, `ld`, `objcopy`, `readelf`, `nm`):

```sh
mkdir -p build
python3 runtime/embed.py build/runtime.gd
python3 -m unittest discover -s tests -p 'test_runtime*.py' -v
```

`embed.py` links the runtime at address 0, encodes `.text` as the byte string constant `RT_IMAGE`, and exports each `rt_*` symbol's byte offset as a matching uppercase integer constant. `RT_PARTS` records independently relocatable chunk boundaries, and `RT_EDGES` lists relative addresses to patch during linking. The runtime image must stay under 64 KiB, and offset `0` is valid. After changing any runtime assembly file, regenerate `build/runtime.gd` and rebuild the compiler; generated outputs are not tracked in Git.

Runtime tests do not depend on the Gordon compiler. The test harness reconstructs the image from the generated constants, maps it at an unaligned address, and invokes entry points by offset. Memory tests inspect resident set size via `/proc/self/status` and exercise reclamation and OOM behavior under `RLIMIT_AS`.

## Calling Convention

Runtime entry points use the AMD64 System V integer argument registers (`rdi`, `rsi`, `rdx`, `rcx`, `r8`, `r9`) and return in `rax`. Internally, Gordon passes and returns `f64` as raw 64-bit integer patterns and moves them to SSE2 registers only for arithmetic—this does not match calling C floating-point functions directly. Runtime functions preserve `rbx`, `rbp`, and `r12`–`r15` and tolerate an 8-byte aligned stack at call sites. Booleans are `0` or `1`.

Program startup points `r15` to a writable zero-initialized state block and populates `argc` and `argv` before calling into the runtime.

| Byte Offset from `r15` | Meaning |
| --- | --- |
| 0, 8 | `argc` and `argv` (including the program's own path at `argv[0]`) |
| 16, 24, 32 | Current allocation cursor, mapping upper bound, and current block base |
| 40 | `SIGPIPE` suppression flag |
| 48 | `0` = unchecked, `1` = baseline ISA, `2` = AVX2 available |
| 49 | `1` when CPU and OS support AVX-512F, AVX-512BW, required XSAVE state, and POPCNT |
| 50 | `1` when BMI2 variable-shift instructions are available |
| 51 | `1` when CPU supports BMI1 `ANDN` |
| 52 | `1` when offset 49 is `1` and CPU also supports AVX-512 VNNI |
| 53 | `1` when offset 49 is `1` and CPU also supports AVX-512DQ |
| 54, 55 | Reserved |
| 56, 64 | Head of spare-block free list and total bytes cached in spare mappings |
| 72–127 | Reserved |
| 128+ | Compiler-assigned global variables |

All references are 64-bit addresses. `str`, `buf`, `vec32`, `vec`, and `vecf` start with an 8-byte little-endian non-negative element count followed immediately by element data (1-byte elements for `str`/`buf`, 4-byte for `vec32`, 8-byte for `vec`/`vecf`). Structs lay out fields consecutively at 8 bytes per field. Enums start with a 0-based variant tag word followed by payload words. Callers initialize all fields.

## Allocation and Scopes

`rt_alloc(n)` returns 16-byte-aligned raw memory. The fast path bumps the current block cursor. When space runs out, the runtime requests a new private anonymous `mmap` of at least 256 KiB (large objects round up to the page size). Allocation checks for negative sizes, element-count multiplication overflow, and alignment overflow. `buf`, `vec32`, `vec`, and `vecf` are guaranteed zero-initialized: fresh mappings rely on OS zero pages, and reused regions zero only the previously written range, so creating a sparse large vector never touches untouched pages.

Entering an `arena` saves the cursor with `rt_mark()`, and leaving it rewinds with `rt_reset(mark)`, immediately invalidating objects allocated inside. The runtime caches freed whole mappings up to a limit and unmaps excess blocks back to the OS. Marks nest strictly by scope; the runtime trusts compiler-supplied marks, and the compiler prevents arena references from escaping. Global allocations and allocations outside optimized scopes live until process exit.

When no allocations are live, `rt_mark()` returns `0` without allocating memory. Resetting to `0` keeps at most 16 MiB across the idle primary block and spare list, measured by page-rounded mapping size including block headers; blocks holding live objects do not count toward the idle cache. If the next allocation does not fit, the runtime unmaps the idle primary block before searching spares or mapping a larger block. Because an empty block still yields mark `0`, growing the first input object can safely move the entire block.

[Region analysis](../compiler/regions.gd) traverses the call graph to detect whether a function may write a reference into a global. Functions that cannot do so and return only a scalar or `void` can automatically rewind their allocation cursor before returning. Because arrays store only scalars and struct fields are immutable, temporary references cannot escape through writable parameters. Streaming arguments open in the caller and close in the callee, so automatic marking begins after closing the stream. Calls that only borrow arguments or write constructed values straight into caller stack slots require no mark.

For frame-reusing self-tail-recursion, the compiler analyzes tail jumps and final returns separately. If the function cannot write references to globals and every reference argument on every tail jump comes from parameters, string literals, globals, or their `let` aliases, the compiler resets the cursor after evaluating all tail-jump arguments. Intermediate iterations then reclaim temporary memory even when the final iteration returns a newly allocated string. If any tail jump might pass a newly allocated object to the next iteration, all tail jumps keep those allocations. When a tail jump occurs inside a loop, completed iterations still reclaim per iteration, and only the jumping iteration depends on its arguments. Recursive calls inside an explicit `arena` use separate frames and reclaim according to the block's rules upon return.

The compiler [tracks reference lifetimes](../compiler/ownership.gd) separately for each loop. Assigning an existing reference to an outer variable can still allow the current iteration to reclaim its temporary storage. For example, if the outer loop creates a record and the inner loop saves its string field, only the outer loop needs to retain the record's storage.

Fields and enum payloads inherit the lifetime of their source. The compiler considers all alternatives of an `if` or `match` expression and all reference arguments of a non-allocating call that cannot publish a reference. For a reassigned variable, it accounts for writes that may reach an earlier read on the next iteration. It can follow aliases and pattern bindings declared after the variable. When several variables use the same source, a shorter-lived value assigned to one of them need not prevent the others from borrowing that source. The compiler only reuses bounds known to hold, including when aliases form cycles. If this analysis reaches its per-function work limit, it conservatively keeps the affected storage alive.

A new object assigned to an outer variable usually keeps its iteration's allocations alive. A counted `for` loop can reclaim them when the next iteration starts if each pass unconditionally overwrites the same variable before reading it and no other reference escapes. The final result stays valid after the loop. An empty range preserves the initial value. This optimization currently targets straight-line bodies without loop contracts that directly allocate a fixed-size array larger than the local stack allocation budget.

On an early `return` of a reference from inside loops, the compiler preserves the current iteration's allocations for every enclosing loop on which the return value may depend. All other iterations still reclaim before advancing, including across `continue`. `break` and final loop-condition checks likewise run the required cleanup. Reclamation simply rewinds cursors and handles whole mappings without scanning live objects. `--stats` counts compiler-inserted marks in `local_arenas`. Explicit `arena` scoping and escape checking do not depend on optimization.

Small structs and enums constructed directly in `let` bindings can live in the current stack frame when they are only field-read, pattern-matched, or passed to non-capturing scalar/`void` functions, reusing the same slot across loop iterations. Callers that immediately read a field from or match a function's return value can also reserve a stack slot for the callee's construction. This applies only to the wrapper object itself; referenced arrays or strings keep their usual lifetimes. Objects that must outlive the caller or are passed to frame-reusing recursive calls fall back to normal allocation. Long-running programs should still use `arena` to bound temporary lifetimes explicitly.

`buf`, `vec32`, `vec`, and `vecf` allocated directly in `let` bindings with statically known lengths and non-escaping references can also use stack space, supporting indexing, `len`, copying to strings with `text`, and passing to non-capturing scalar/`void` functions. Each execution of the declaration resets length and re-zeros storage, including on subsequent loop iterations. Insufficient stack budget, reference counts beyond the analysis limit, or indeterminate lifetimes fall back to normal allocation.

```gordon
fn main() {
    let v = vec(1);
    arena {
        let tmp = buf(2);
        tmp[0] = 'A';
        v[0] = tmp[0];
    }
    println(v[0]);
}
```

Here only the integer `65` is copied out; once the `arena` exits, `tmp`'s storage can be reused.

Functions referencing `old(a)` capture entry snapshots in independent anonymous mappings and release them with `munmap` on every normal return path. For structs, the snapshot field table sits in the stack frame, scalars and immutable strings are copied directly, and each array is copied independently. This leaves live body allocations untouched and gives each recursive call its own snapshot. Verified binaries built with contract erasure omit these snapshots.

Private logical byte arrays proven free of escape and aliasing may switch to [bit-packed storage](../runtime/flags.s). Length remains counted in bytes while backing storage rounds up to 64-bit words. All bounds, length, and allocation checks match the source program, and strided batch writes check cursor overflow up front. When supported, BMI2 computes per-write masks and AVX2 computes match counts and index sums 256 logical flags at a time, leaving partial-word tails to scalar code. Each bit-packed array reserves two 64-bit header fields before its logical length for pending write-descriptor byte count and minimum pending index; arrays of length 393,216 or more reserve an additional 12 KiB for strided write descriptors, flushed before any potentially intersecting read (see [chunked queue](../runtime/flag_queue.s)).

## Strings, I/O, and Traps

- Strings may contain NUL bytes and are not NUL-terminated. Equality compares both length and contents. `text(b, n)` copies the first `n` bytes; `slice(s, lo, hi)` copies the half-open slice requiring `0 <= lo <= hi <= len(s)`.
- Float literals and `parse_float` share the [decimal rounding routine](../runtime/decimal.gd). [Float formatting](../runtime/float_text.gd) produces the shortest significand that rounds back to the original finite value, switching to scientific notation when the decimal exponent is `< −4` or `>= 16`; temporary scratch space is freed when the arena exits.
- `parse_int` accepts an optional single `-` and one or more ASCII decimal digits, allowing leading zeros. Plus signs, whitespace, underscores, other bytes, and values outside signed 64-bit range trap. `str_int` supports `−2⁶³`.
- `read_file` and `read_stdin` read until EOF, handling pipes and short reads. Standard reads start in the current block's free space, moving data to a dedicated block if necessary and growing with `mremap`. For regular files up to 1 GiB, `fstat` hints the initial reservation, while the actual bytes read determine the final length. Only unreturned input objects may be relocated.
- When input feeds only counting, wrapping byte summation, or `len` with no observable side effects, the compiler may use [chunked reading](../runtime/streams.s). Even discarded reads consume until EOF to preserve short-read and error semantics. Regular files larger than 64 KiB, pipes, and stream sockets are read in 64 KiB chunks aligned to 64 bytes; the chunk buffer is freed afterward, keeping only the total length. Small files, devices, `O_DIRECT` stdin, and unrecognized access patterns perform full reads and must fit in address space.
- When stdin is a datagram or seqpacket socket, the runtime probes the next message size with `MSG_PEEK | MSG_TRUNC` and grows the buffer as needed so packets are not truncated; an empty message signals EOF. Chunked mode memory usage scales with the largest packet.
- `monotonic_ns()` reads Linux `CLOCK_MONOTONIC`; intervals include scheduling and wait time. Syscall failure or nanosecond overflow beyond signed 64-bit range traps.
- `same_file(a, b)` compares kernel device ID and inode after following symlinks, returning `false` on lookup failure. The compiler uses it to detect output paths aliasing any input file.
- `rt_print_str`, `rt_print_int`, and `rt_print_bool` take a value, file descriptor, and newline flag, looping over short writes. The first write suppresses `SIGPIPE` so closed pipes surface through normal write-error handling.
- File paths must be non-empty, NUL-free, and at most 4095 bytes. `write_file` truncates and writes with mode `0666`. `write_exe` exclusively creates a mode `0755` temporary file in the target directory, writes and closes it, and atomically replaces the destination via `rename` (supporting in-place replacement of a running compiler). Both modes are subject to `umask`; replacement requires write permission on the destination directory and replaces a symlink itself rather than its target.
- Bounds failures, integer division by zero, assertion or contract failures, invalid numeric conversions, kernel allocation refusals, and file I/O errors attempt to write a diagnostic to stderr and exit with status `101`. `panic(s)` likewise prints its message and exits `101`. Kernel-level termination on actual page faults cannot be caught by the runtime.

## Other Direct Linux Backends

[direct.c](../runtime/direct.c) provides per-architecture startup and Linux syscalls while reusing the portable runtime's arithmetic, object layout, and arena marks. New blocks come from anonymous `mmap`, expansion uses `mremap`, excess blocks are returned with `munmap` on region reset, and snapshots use separate mappings freed after postconditions. Output binaries need no libc, dynamic loader, or GC.

Aside from x86-64's standalone assembly runtime, each of the [eight other Linux architectures](linux-abi.md) embeds a frozen [runtime snapshot](seed.md) that [machine.gd](../compiler/machine.gd) combines with generated program instructions into the ELF binary. Executable and writable segments are separated on 64 KiB boundaries so no page requires simultaneous write and execute permissions. Layout tests check 64 KiB alignment, and execution is tested under QEMU user-mode emulation. See [ELF Program Headers](https://gabi.xinuos.com/elf/07-pheader.html) for segment rules.

## Direct WebAssembly Backend

The [WASI runtime](wasm.md) stores 32-bit pointers and region marks inside 64-bit values while reusing the portable object and snapshot layout. Memory is host-supplied and grows in 64 KiB pages; exiting an `arena` makes space reusable without shrinking linear memory.

## Portable Runtime

[portable_core.h](../runtime/portable_core.h) defines word values, arithmetic, arrays, snapshots, and the arena allocator; [portable_io.h](../runtime/portable_io.h) implements arguments, files, standard streams, timing, and process entry. The C backend embeds both headers directly into its output. LLVM and the x86-64, AArch64, and RV64 assembly backends call the same implementation through thin wrappers in [llvm.c](../runtime/llvm.c).

At the ABI boundary, `i64`, booleans, float bit patterns, and references are all 64-bit words. Real addresses round-trip through native pointer types rather than assuming 64-bit pointers. The target C compiler determines the concrete `GMark` layout, and wrapper code reads and writes it inside the reserved 16-byte slot. Narrow elements load and store at their true widths; `vec32` reads as unsigned 32-bit integers on both big-endian and little-endian hosts.

The portable arena allocates on 16-byte boundaries, requesting new blocks via `calloc` (starting with a 256 KiB primary block). Leaving an arena frees newly added blocks and rewinds the retained block cursor, re-zeroing recycled ranges on demand. Empty arenas reuse the primary block and may replace it if a larger allocation arrives. Allocation and reclamation never trace an object graph; programs remain responsible for bounding long-lived data and recursion depth.

On Windows, paths and command lines use wide characters and standard streams run in binary mode. Under WASI Preview 1, file access is capability-gated by the host and executable permissions cannot be set. See the [target table](targets.md) for target CPUs, calling conventions, link pipelines, and test environments.
