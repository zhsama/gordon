# From Typed Tree to Machine Code

Gordon's code-generation paths share a single frontend. They differ in who lowers operations to machine instructions and who provides the calling convention, runtime, and executable format.
This guide uses Linux x86-64 to illustrate instruction selection. For register and stack-frame layouts on other architectures, see [AArch64](arm64.md), [RISC-V](riscv64.md), [LoongArch64](loongarch64.md), and [Other Linux Architectures](linux-abi.md). Pick targets from the [target table](targets.md), or plug in an [external backend](backend-plugins.md).

| Path | Gordon Output | Source of Machine Code and Runtime |
| --- | --- | --- |
| Direct native (Linux x86-64) | [elf.gd](../compiler/elf.gd) emits a static, position-independent ELF executable | [x86.gd](../compiler/x86.gd) encodes instructions; [link.gd](../compiler/link.gd) pulls in reachable assembly runtime parts; the binary invokes the kernel directly |
| Direct native (other Linux architectures) | [machine.gd](../compiler/machine.gd) emits a static, position-independent ELF executable | [AArch64](../compiler/a64_encode.gd), [RV32](../compiler/rv32_encode.gd), [RV64](../compiler/rv64_encode.gd), [LoongArch64](../compiler/la64_encode.gd), and [four other targets](linux-abi.md) encode instructions and patch jumps, addresses, and calls to the [embedded runtime](../runtime/direct.c) |
| Direct native (Windows x64, ARM64) | [pe.gd](../compiler/pe.gd) emits a PE32+ console executable | [x64](../compiler/x64_encode.gd) and [ARM64](../compiler/a64_frame.gd) encode instructions and unwind records; [startup code](windows.md) calls Windows system libraries |
| Direct native (macOS x86-64, ARM64) | [macho.gd](../compiler/macho.gd) emits a Mach-O executable | Encodes instructions directly, links the [Darwin runtime](macos.md), and attaches an ad hoc signature to each output |
| Direct WebAssembly | [wasm_module.gd](../compiler/wasm_module.gd) encodes `.wasm` bytecode | Embeds a [libc-free WASI command runtime or zero-import library runtime](wasm.md); the host engine lowers bytecode to the physical CPU |
| Native assembly (Linux, Windows, macOS) | [asm.gd](../compiler/asm.gd) emits target assembly | Gordon selects instructions and allocates registers; the target toolchain assembles and links the shared runtime in [llvm.c](../runtime/llvm.c) |
| LLVM | [llvm_module.gd](../compiler/llvm_module.gd) emits textual LLVM IR (`.ll`) | The target toolchain selects instructions, allocates registers, and links [llvm.c](../runtime/llvm.c) compiled for the same target |
| C | [portable.gd](../compiler/portable.gd) emits a single self-contained C11 translation unit | The target C toolchain compiles and links the output, which already embeds [portable_core.h](../runtime/portable_core.h) and [portable_io.h](../runtime/portable_io.h) |

All nine direct Linux targets also support [`--debug`](debugging.md) to emit function symbols and DWARF 4 line tables. Default builds omit debug info and section headers.

## Three Distinct Representations

1. [main.gd](../compiler/main.gd) parses source files, instantiates generics, and calls [check_program](../compiler/check.gd) to produce the **in-memory typed tree**.
   [tree.gd](../compiler/tree.gd) indexes nodes by stable integer IDs. For `s[i]`, `tag[n]` is `E_INDEX`, `left[n]` points to `s`, and `right[n]` points to `i`.
   `ty[n]` records the result type, and `binding` on name nodes points to the declaration so backends distinguish locals from same-named globals.
2. [ir.gd](../compiler/ir.gd) exports **proof JSON** prior to backend optimizations, preserving types, source locations, contracts, and `ghost` markers.
   `--dump-ir` stops after export; `--emit-ir` exports and continues. The JSON feeds the verifier—exporting it alone does not run any proof.
3. **LLVM IR** emitted by `--emit-llvm` consists of functions, basic blocks (straight-line instruction sequences ending in a terminator such as a branch or return), and SSA instructions.
   The emitter walks the in-memory tree directly without reading JSON back. The C and native paths likewise lower directly from the typed tree.

During verify-and-build, the [verification driver](../tools/gordon/verify/__init__.py) passes `--await-proof` so the compiler keeps the typed tree in memory and waits for the proof verdict, aborting codegen if verification fails.
If the proof succeeds and erasure is explicitly requested, `await_proof` removes function and loop contracts. Ordinary `assert` statements may perform I/O and stay intact, as do safety checks such as bounds checks.
Proofs reason over the source typed tree; instruction encoders and runtimes still require independent testing.

Next, `codegen` runs [optimize](../compiler/fold.gd) to fold constants and drop proof-only clauses.
Compact `vec` stride, bit-packed flags, and stack-allocated local objects apply only to the Linux x86-64 direct backend.
All paths start at the entry point and enqueue reachable functions via `schedule_function`.

## Observing Branching and Bounds Checks with Three Indices

With the compiler built on Linux x86-64 and `clang-19` on `PATH`, run the following from the repository root.
The program intentionally checks only the upper bound. With a 1-byte input, watch which path indices `1` and `-1` take.

```sh
(
    set -eu
    d=$(mktemp -d)
    trap 'rm -rf "$d"' EXIT
    cat > "$d/read.gd" <<'GD'
fn main() {
    let i = parse_int(arg(1));
    let s = read_stdin();
    println(if i < len(s) { s[i] } else { 0 });
}
GD
    bin/gordonc "$d/read.gd" -o "$d/native"
    bin/gordonc --emit-ir --emit-llvm "$d/read.gd" -o "$d/read.ll" > "$d/tree.json"
    bin/gordonc --emit-c "$d/read.gd" -o "$d/read.c"
    grep -o '"kind":"index"' "$d/tree.json"
    grep -E 'icmp (slt|ult)|@gd_fail|phi i64' "$d/read.ll"
    set -- -std=c11 -O2 -ffp-contract=off -fno-fast-math -fno-strict-aliasing
    clang-19 "$@" "$d/read.ll" runtime/llvm.c -lm -o "$d/llvm"
    clang-19 "$@" "$d/read.c" -lm -o "$d/c"
    for program in native llvm c; do
        for i in 0 1 -1; do
            printf A | "$d/$program" "$i" || echo "exit $?"
        done
    done
)
```

Every backend outputs `65` for `0`, `0` for `1`, and writes `runtime error: index out of bounds` to stderr with exit code `101` for `-1`.
Index `0` reads `'A'`. Index `1` takes the `else` arm—evaluating both arms eagerly would spuriously trap here.
Index `-1` passes the signed comparison (`icmp slt`) and is caught by the unsigned bounds check (`icmp ult`).
Because the emitted module leaves the target triple and data layout to the driver, Clang may warn `overriding the module target triple`.

### How a Branch Lowers to Instructions

- In the direct native path, `condition` in [expressions.gd](../compiler/expressions.gd) emits comparisons and conditional jumps.
  When a target label is not yet placed, `branch` chains pending 32-bit displacements and `resolve` backpatches them relative to the next instruction.
  `generate_choice` in [calls.gd](../compiler/calls.gd) emits `cmov` only when both arms read local registers and the condition permits it.
- In the LLVM path, `ll_choice` in [llvm_expr.gd](../compiler/llvm_expr.gd) branches with `br` and merges results with `phi`.
  Because the true branch itself emits a bounds check, the predecessor reaching the merge is the post-check block; the emitter therefore records `ll_here` at the end of each subexpression.
  [llvm.gd](../compiler/llvm.gd) maintains SSA form where each `%r…` is defined once. Immutable locals reuse their defining operand directly, and array lengths reuse their creation value to avoid duplicate evaluation side effects. Branch comparisons produce `i1` directly and extend to `i64` only when stored or passed. Mutable locals live in fixed entry-block `alloca` slots so LLVM can promote them to SSA without growing the stack inside loops.
- In the C path, [portable_expr.gd](../compiler/portable_expr.gd) uses C `if` statements to assign the chosen arm to a result temporary. Ordinary calls evaluate arguments into temporaries one by one before issuing the call so later side effects on globals cannot alter earlier arguments. `&&` and `||` likewise evaluate their right-hand side only when needed.

## Calling Conventions and Stack Frames

A calling convention specifies argument placement, return registers, and register preservation; together with data layout, it forms the ABI.
A stack frame is the stack space owned by a single invocation; `RBP` below is the frame pointer locating stack arguments and locals.
Across all three backend families, user functions represent every value as a single 64-bit word (`i64` in LLVM, `G` / `uint64_t` in C).
Booleans are `0` or `1`, references carry addresses, and `f64` values carry raw IEEE 754 bit patterns. Even on 32-bit pointer targets, reference words remain 64 bits wide.

| Linux x86-64 Direct Internal Convention | Rule |
| --- | --- |
| Regular call, up to 6 arguments | Passed in `RDI`, `RSI`, `RDX`, `RCX`, `R8`, `R9`; return value in `RAX`. Complex arguments may be pushed in order and popped into registers in reverse |
| Regular call, more than 6 arguments | **All arguments** are pushed in evaluation order. After frame setup, the last argument sits at `[RBP+16]` with earlier arguments every 8 bytes upward. Caller cleans up the argument area |
| Local variables | [liveness.gd](../compiler/liveness.gd), [frame_alloc.gd](../compiler/frame_alloc.gd), and [registers.gd](../compiler/registers.gd) prioritize frequently read bindings in loops by live range and call cost, reusing non-overlapping registers and stack slots. Unallocated locals live at `[RBP - 8 * slot]` |
| Register preservation | Callee saves any used `RBX`, `R12`, `R13`, `R14`. Caller preserves allocated `R10`, `R11`, `R8`, `R9`. `R15` points to process state and globals |
| Scratch registers | `RAX` and `RCX` evaluate expressions, plus `RDX` for division. Frame pointers are omitted when no stack slots or stack arguments exist; selected [leaf functions](../compiler/inline.gd) reuse argument registers directly |

When the left operand of a binary operation is already in `RAX`, right-hand indexing and simple integer operations can evaluate in `RCX`; if the right-hand side may call another function, the left operand is saved first. During postcondition checks, the return value may reuse a register whose body lifetime has ended, while parameter and quantifier registers remain live.

Before a call, [call_fn](../compiler/elf.gd) can also use `RAX` to pass the caller's `decreases` metric or a caller-reserved construction slot address.
The C and LLVM backends pass the metric as an extra formal parameter and describe runtime entry points using the C ABI. Optimizers may adjust calling conventions for private functions, whereas external symbols must honor the target ABI. LLVM exposes `@gd_entry` to the runtime, and [embed.py](../runtime/embed.py) generates `@gd_*` declarations from the C wrapper signatures.

[Calls within a recursive cycle](../compiler/recursion.gd) read the entry metric from the caller's frame; caller and callee need not share argument counts or metric slots. Mutual recursion always uses normal calls. Direct self-tail-recursion evaluates all new arguments from the old parameters, rebinds them, and jumps back to the function entry.
This transformation is skipped whenever `ensures`, `modifies`, or an enclosing arena still needs cleanup on exit.
Compare [statements.gd](../compiler/statements.gd), [llvm_control.gd](../compiler/llvm_control.gd), and [portable_control.gd](../compiler/portable_control.gd) to trace every return path.

### Shared Registers and Stack Slots

Outside the Linux x86-64 direct backend, native CPU backends share [asm_allocate](../compiler/asm.gd). On i686, every XMM register is caller-saved, so locals live on the stack. All other targets allocate from their available callee-saved register sets, selecting a set of non-overlapping local scopes per register weighted by loop depth. Walking declarations backward, the allocator compares skipping the current variable against selecting it and jumping past its scope end, keeping the higher total weight. Parameters, pattern bindings, and quantifier state conservatively occupy dedicated registers.

Block locals that do not receive a register reuse stack slots from earlier scopes that have ended. Return values that must survive exit contracts or arena resets receive dedicated slots, and struct snapshot fields stay contiguous. [Direct backend regression tests](../tests/test_direct.py) exercise both cross-branch slot reuse and live values in nested scopes.

The [condition emitter](../compiler/asm_expr.gd) branches directly on comparisons, following short-circuit edges of `&&` and `||` and materializing `0`/`1` only when a boolean is used as a value. For floating-point comparisons, it inverts machine branch conditions to preserve unordered NaN semantics.

### x86-64 Assembly and Platform ABIs

Selecting `--target x86_64-linux-musl` or `--target x86_64-linux-gnu` with `--backend native` invokes the [platform assembly generator](../compiler/amd64.gd), which shares expression evaluation, argument staging, recursion metrics, returns, and cleanup across Linux, Windows, and macOS. Emit standalone assembly with `--emit-x86_64`, `--emit-x86_64-windows`, or `--emit-x86_64-macos`.

| Target | Arguments and Stack | Calls and Unwinding |
| --- | --- | --- |
| Linux x86-64 and Darwin | First 6 words in `RDI`, `RSI`, `RDX`, `RCX`, `R8`, `R9`; 7th word at callee `[RBP+16]` | Result in `RAX`. Frame pointers chain call frames; textual assembly also emits CFI unwind directives. Symbols, constants, and zero-initialized sections are separated for ELF vs. Mach-O |
| Windows x64 | First 4 words in `RCX`, `RDX`, `R8`, `R9`; caller reserves 32 bytes of shadow space on every regular call | `RBP` points to the base of the fixed frame. Functions record SEH unwind metadata and probe large frames before adjusting `RSP` (inlined in direct PE output; MinGW helper call in assembly) |

Passed words include raw-bit `f64` values and any hidden metric argument, and runtime entry points likewise take integer-word arguments—differing from C functions taking `double`. See the [System V AMD64 ABI](https://gitlab.com/x86-psABIs/x86-64-ABI), [Apple x86-64 conventions](https://developer.apple.com/documentation/xcode/writing-64-bit-intel-code-for-apple-platforms), [Windows x64 calling convention](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention?view=msvc-170), and [Windows x64 prolog and epilog](https://learn.microsoft.com/en-us/cpp/build/prolog-and-epilog?view=msvc-170).

[Platform regression tests](../tests/test_amd64_platforms.py) cover wide argument lists, stack probing, recursion, array snapshots, and floating-point edge cases. On Linux, tests compare ELF and Mach-O instruction streams, execute ELF natively, and run Windows PE under Wine; actual Mach-O loading and execution still require macOS.

## Memory, Cleanup, and Failure Order

- Strings and arrays begin with an 8-byte length followed by element storage at `base + 8 + i * element_width`.
  [types.gd](../compiler/types.gd) sets widths to 1, 4, and 8 bytes for `str`/`buf`, `vec32`, and `vec`/`vecf`. Narrow stores truncate and narrow loads zero-extend.
  When the Linux x86-64 direct backend proves all writes fit in unsigned 32-bit integers, [storage_width](../compiler/flags.gd) narrows `vec` element stride to 4 bytes consistently across all aliases.
  Structs store one word per field; enums store the variant tag followed by payload words.
- `a[i] = f()` computes and bounds-checks the destination address before calling `f`. If `i` is out of bounds, `f` never runs; if `f` mutates a global reference, the write still targets the originally resolved element.
  When `old` is used, entry snapshots are captured at function entry and freed after postconditions complete. See [In-Place Updates](in-place.md).
- [`modifies` aliasing checks](../compiler/distinct.gd) group arrays by type, testing only pairs involving a writable field so read-only arguments may overlap. Small groups emit direct comparisons; wide structs stage addresses on the stack and compare in a loop so code size grows linearly with field count (worst-case runtime checks remain quadratic).
- [regions.gd](../compiler/regions.gd) propagates global-escape effects along reverse call edges, and `plan_scopes` selects functions and loops eligible for automatic reclamation.
  An `arena` saves the allocation cursor on entry and rewinds it on exit. `continue` runs the loop backedge and decreasing check, while `break` bypasses it; `continue`, `break`, and `return` all clean up every exited region.
  LLVM reserves two `i64` slots for marks, and the C wrapper copies the actual `GMark` so IR never hardcodes target pointer width or struct-passing ABI.
- Runtime traps preserve the first error, all prior output, and exit status `101`. The Linux x86-64 direct backend jumps to error entries in [runtime.s](../runtime/runtime.s); LLVM calls `gd_fail` followed by `unreachable`; C calls `g_fail`. Error code `1` denotes out-of-bounds access.

## Numeric Semantics Drive Instruction Selection

| Language Requirement | Lowering Constraint |
| --- | --- |
| Ordinary `i64` add/sub/mul wrap modulo 2⁶⁴ | C computes in unsigned `uint64_t`; LLVM emits `add`/`sub`/`mul` without `nsw`/`nuw`. Shift counts mask to the low 6 bits; right shift sign-extends |
| `add_fits` returns `bool`; `checked_add` traps on overflow | [checked.gd](../compiler/checked.gd) inspects the signed overflow or carry flag and cannot substitute flagless `lea`. [llvm_math.gd](../compiler/llvm_math.gd) extracts the overflow bit from `llvm.sadd.with.overflow` or `llvm.uadd.with.overflow` |
| Signed division truncates toward zero; divide-by-zero traps | With `MIN = −2⁶³`, `MIN / -1` yields `MIN` with remainder `0`. Direct backends negate on divisor `-1`; LLVM replaces the divisor with `1` for that pair to avoid `sdiv`/`srem` UB |
| `f64` follows step-by-step IEEE 754 binary64 rounding | [float.gd](../compiler/float.gd) and the other backends canonicalize arithmetic NaNs to `0x7ff8000000000000`. Bit casts preserve payloads, and negation only flips the sign bit. `to_i64` accepts only `[−2⁶³, 2⁶³)` and rejects NaN |

## Why Targets Are Layered by Platform

The host runs the compiler; the target runs the compiled program. The CPU defines available instructions, while the OS and ABI determine executable format, process startup, syscalls, and linking.
For instance, a direct ELF entry reads arguments from the stack whereas the C runtime parses wide-character command lines on Windows—emitting identical arithmetic instructions does not bridge those layers.
The [target driver](../tools/gordon/targets.py) separates `Target` (triple, ABI, aliases) from `Backend` (output artifact, link pipeline, supported targets).
Emitting intermediate code, linking cleanly, executing on the target, and self-hosting on that platform must each be verified separately.

## Design References from Other Compilers

Versions below match those checked locally: standalone Clang/LLVM 19.1.7, `rustc -Vv` reporting bundled LLVM 23.1.8, and `zig cc --version` reporting Clang 22.1.8.

- Rust 1.101.0's [MIR body](https://github.com/rust-lang/rust/blob/1.101.0/compiler/rustc_middle/src/mir/mod.rs) represents control flow via basic blocks and locals, lowered per monomorphized instance in [codegen_mir](https://github.com/rust-lang/rust/blob/1.101.0/compiler/rustc_codegen_ssa/src/mir/mod.rs).
  Gordon shares a typed tree and expands branches and cleanup per backend; if multiple backends repeatedly miss the same exit edge, that control-flow lowering should be centralized first.
- Zig 0.17.1's [std.Target](https://ziglang.org/documentation/0.17.1/std/#std.Target) separates defaultable `Query` parameters from resolved CPU, OS, ABI, and object format.
  When adding a target, specify those attributes first before deciding whether to reuse an existing backend or add a new encoder.
- LLVM 19.1.7's [CodeGenerator](https://github.com/llvm/llvm-project/blob/llvmorg-19.1.7/llvm/docs/CodeGenerator.rst) separates instruction selection, register allocation, and frame lowering.
  Gordon's direct backends fold these decisions into tree traversal and encoding; the LLVM backend delegates them downstream while still upholding [LangRef](https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-19.1.7/llvm/docs/LangRef.rst) calling conventions and arithmetic preconditions.
- Go 1.27.3's [internal ABI specification](https://github.com/golang/go/blob/go1.27.3/src/cmd/compile/abi-internal.md) distinguishes internal conventions from assembly interfaces via wrappers.
  For [`extern "C" fn`](extern.md), Gordon's assembly backends re-marshal arguments and floating-point registers per target C ABI while keeping internal calls on Gordon's word layout.

## Checklist for Adding a Backend

Start from the repository root with `python3 -m unittest discover -s tests -p 'test_codegen.py' -v` to confirm baseline results, then wire the new path into [cross-backend tests](../tests/test_codegen.py) via `check_cases` and check for tests skipped due to missing tools.

- [ ] Document target CPU, pointer width, endianness, ABI, stack alignment, binary format, and runtime dependencies. First verify an empty entry point returns a chosen exit status.
- [ ] Hook the generator into `codegen`, reusing type checking, proof handling, and reachable-function traversal. Register output and link steps in the target driver, and add new compiler and runtime files to the [release manifest](../build.py).
- [ ] Implement scalar codegen first. Verify the 6/7-argument boundary, recursion, mixed value types, and argument side effects against the independent model in [abi.gd](../tests/abi.gd) and [check_abi.py](../tools/check_abi.py).
- [ ] Run the three-index experiment above and [conditional tests](../tests/test_conditional.py) to cover nested branches, trapping untaken arms, and control flow after failed checks.
- [ ] Run [integer differential tests](../tests/test_differential.py) and [float tests](../tests/test_float.py) on both constant and dynamic inputs, covering extremes, wide shifts, NaN, and negative zero.
- [ ] Test early exits from nested arenas, zero-initialization on reused memory, aliasing checks, and entry snapshots—both with contracts retained and with contracts erased after verification.
- [ ] Extend [check_targets.py](../tools/check_targets.py) for binary-format and execution checks, comparing stdout, stderr, and exit codes byte for byte. Explicitly note format-only checks when no runner is available.
- [ ] After adding batch or vector paths, compare empty inputs, short tails, overlapping buffers, and first-trap behavior against `--scalar` before reporting performance.
