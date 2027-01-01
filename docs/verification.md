# Verifying Contracts and Access Bounds with `gordon verify`

For any input satisfying `requires`, the verifier checks assertions, call preconditions, non-zero divisors, indexing, and allocation sizes, and proves that every normal return satisfies `ensures`. Output showing `termination proved` means termination was proved as well. When `partial correctness only` is reported, the program may run forever.

## Running

Verification requires Python 3.11+, a built `gordonc`, and the Z3 shared library. Run [`gordon toolchain install z3`](toolchain.md) to install a pinned version. Via `ctypes`, the verifier searches in order: the library specified by `GORDON_Z3`, the installed managed library, and system libraries. It executes SMT-LIB through the [Z3 4.13.3 C API](https://github.com/Z3Prover/z3/blob/z3-4.13.3/src/api/z3_api.h); neither the Python `z3` package nor a standalone `z3` executable is required.

```sh
bin/gordon verify examples/proofs/verified.gd
bin/gordon verify examples/proofs/verified.gd --function transfer
bin/gordon verify --timeout-ms 10000 --function next_byte examples/proofs/verified.gd
bin/gordon verify examples/proofs/sequences.gd
bin/gordon verify examples/proofs/quantified.gd --total
bin/gordon verify examples/proofs/range_guard.gd --total
bin/gordon verify examples/proofs/series.gd --total
bin/gordon verify examples/proofs/polynomial.gd --total
bin/gordon verify examples/proofs/updates.gd --total
bin/gordon verify examples/proofs/recursion.gd --total
bin/gordon verify examples/proofs/choices.gd -o build/checked
build/checked
bin/gordon verify std --function int_parse --locked --total
bin/gordon verify std --function str_count_byte
bin/gordon verify std --function vec_binary_search
bin/gordon verify std --locked --total -j 4 --timeout-ms 30000
```

You can also pass multiple `.gd` files or a project directory. Omitting the path selects the current project. Projects use the sources and local dependencies resolved by the package manager. The verifier invokes `gordonc --dump-ir --lib` to read version 1 typed IR without executing the target program.

Standalone files default to verifying every function. Projects default to verifying every function in the root package together with transitively called dependency functions; `--all` checks remaining dependency definitions as well. Verification stops at the first failure. `--function NAME` selects one entry point and all functions it calls directly or indirectly; other definitions must still pass compiler type checking, though no proofs are produced for them. The command exits non-zero if no function matches, the input contains no functions, the solver is missing, a query returns `unknown` or times out, or an unsupported operation is encountered. Each solver query defaults to a 5000 ms timeout, adjustable with `--timeout-ms`.

### Verifying Project Tests

`gordon verify --tests` selects entry points from the package's `src/` and `tests/` directories using the rules of [`gordon test --list`](packages.md#testing-and-benchmarking), proving those functions and everything they call directly or indirectly. Dependency packages contribute only their `src/` sources. When passing `--function`, write the full test name including any `::` prefix. Even when selecting a single entry point, all other test sources must still pass type checking.

```sh
bin/gordon verify std --tests --function test_result_optional_value --total --locked -j 2 \
  --emit-smt build/option-proof
bin/gordon replay build/option-proof --source std --locked
```

Neither verification nor replay executes tests. Beyond assertions, contracts, and safety checks, the verifier proves that every selected `i64` test entry returns zero on all normal return paths. It checks the full integer value without truncating to an OS exit code. Pass `--total` to require termination as well. The command fails if no tests exist, an entry signature is invalid, or the named function is not a test in the current package. `--tests` cannot be combined with standalone source files, `--all`, or `-o`.

Test proofs write a version 4 `report.json`. `roots` lists the selected entry points, and `test_function` records the specified full name or `null` when verifying all tests. `replay --source` requires a project directory, rediscovers entry points, and compares the full typed IR; modifying an unselected test can still cause a mismatch. Regular project verification and replay of older traces continue to read only `src/` from the project and its dependencies.

### Parallel Verification

`verify -j 2 --workers 4 -o app` splits proof work across two processes while building `app` to run [independent loops](parallel.md) on up to four threads. When only verifying, `-j` alone is sufficient.

`-j N` or `--jobs N` verifies up to `N` independent function groups concurrently. The default is 1, capped at the system's logical CPU count (and at most 61 worker processes on Windows). Callers wait for their callees to finish proving. Mutually recursive functions form one group, and other functions can rely on their contracts only after the entire group succeeds. A single dependency chain verifies sequentially.

Independent tasks run across a [process pool](https://docs.python.org/3.13/library/concurrent.futures.html#processpoolexecutor), with each function using its own [Z3 context](https://github.com/Z3Prover/z3/blob/z3-4.13.3/src/api/z3_api.h#L1490-L1495). This isolates [solver tactics chosen based on process memory usage](https://github.com/Z3Prover/z3/blob/z3-4.13.3/src/tactic/smtlogics/qfbv_tactic.cpp#L90-L106). Spawning processes and copying typed IR takes time, and additional processes raise peak memory; keep the default single-process mode for short programs.

`-j` does not change proof scope, per-query timeouts, report order, or script numbering. `gordon replay` and `gordon export --verify` accept the same flag. If any group fails, no success report is written and no new binary is published; in-flight verifications may finish before the command exits.

Standard library tests can be proved as a batch and replayed from source at a different concurrency level. Complex hash-table deletion and sliding-window invariants need more solver time; the commands below set a 30-second per-query timeout.

```sh
work=$(mktemp -d)
bin/gordon verify std --tests --total --locked -j 4 --timeout-ms 30000 --emit-smt "$work/stdlib"
bin/gordon replay "$work/stdlib" -j 3 --source std --locked
```

## Binding Proofs to Build Artifacts

`--total` requires a termination proof for every selected function; any partial-correctness report fails the command. `--locked` requires a project directory with an up-to-date lockfile and refuses to update it automatically.

`gordon verify <file-or-project> -o <path>` treats `main` as the sole entry point, verifies `main` and all reachable callees, implies `--total`, and cannot be combined with `--function`. This mode rejects `[native]` C sources and mutable global variables in the project and its dependencies so startup initialization cannot bypass verification. Standalone uncalled functions must still pass type checking.

The compiler emits verification IR in a single `--emit-ir --await-proof` invocation and retains the checked AST in memory. Only after the proof succeeds does it emit target code from that AST, assemble and link as required, and atomically replace the output in the target directory. Output paths colliding with input sources, the project manifest, the lockfile, or aliases of them are rejected. Compilation errors, failed proofs, solver timeouts, or unsupported operations leave any existing output untouched.

Use `--backend` and `--target` to choose a [target platform](targets.md); both require `-o`. The example below builds an ARM64 Linux binary via LLVM and replays the proof on the build host. Only the target toolchain is needed; the ARM binary is never executed.

```sh
gordon verify examples/proofs/checked_math.gd --backend llvm --target aarch64-linux \
  -o build/amount-arm --emit-smt build/amount-proof
gordon replay build/amount-proof --source examples/proofs/checked_math.gd --binary build/amount-arm
```

Runtime checks from normal builds remain enabled by default. You can explicitly pass `--erase-contracts` (valid only with `-o`). The verifier still checks every contract; once proved, the compiler omits preconditions, postconditions, loop invariants, `decreases` measures, writable-parameter aliasing checks, and entry snapshots. `assert` statements and evaluation of their arguments still execute, and language safety checks such as division by zero and bounds checks follow regular build rules. This workflow avoids re-reading source files between verification and code generation, but does not prove backend translation correct.

## Arbitrary Inputs and Solver Traces

External I/O is rejected by default. To verify CLI programs, `--allow-io` explicitly assumes standard I/O completes successfully and permits `print`, `println`, `eprint`, `eprintln`, `read_stdin`, `argc`, and `arg`. The verifier still checks argument evaluation, and every `arg(i)` call must prove `0 <= i && i < argc()`. Stdin and command-line arguments are modeled as arbitrary byte strings; separate reads can yield different contents, so this conservative model may not prove equality across repeated reads. Proofs do not guarantee that external devices are available, will not block, or produced expected text.

```sh
bin/gordon verify examples/proofs/checked_input.gd --allow-io -o build/first-byte
printf 'hello' | build/first-byte
bin/gordon verify examples/proofs/choices.gd -o build/choices --emit-smt build/choices-trace
bin/gordon replay build/choices-trace --source examples/proofs/choices.gd --binary build/choices
```

`--emit-smt` creates a new directory and never overwrites an existing one. `program.json` stores the verified typed AST, and per-function `.smt2` files record the queries sent to Z3. Each query includes comments marking its purpose and expected result: proof obligations search for counterexamples, so `unsat` means none exist; feasibility queries check reachability, so `sat` appears normally. Replay individual files using the same Z3 CLI version, for example `z3 build/choices-trace/0001-main.smt2`.

On success, `report.json` records entry points, termination requirements, contract-erasure settings, external assumptions, query timeout, input digests, and proof statistics, plus the output artifact's SHA-256 when `-o` is used. `report.sha256` detects standalone edits to the report. The [replay command](replay.md) re-runs verification from the IR and checks it against the trace. `--source` recompiles the given source to verify the typed IR and, when an artifact was built, rebuilds and checks its digest. `--binary` checks an existing file's digest independently. Digests do not prove provenance. On failure, partial queries remain on disk for inspection. Traces are intended for reproduction and auditing; the solver and semantic encoding remain trusted. Because traces can contain absolute paths and literals, review them before sharing.

## Reading Proof Output

- `verified` lists proved obligations and counts. One postcondition can produce multiple obligations across different return sites. `assumed N requires` reports `N` preconditions assumed at function entry, each proved at call sites.
- `checked ... no proof obligations` means no reachable proof obligations exist. A standalone `return x + 1;`, for instance, makes no claim that its result exceeds the input, and the verifier does not synthesize one.
- `unreachable obligations` separately counts obligations whose path condition is unsatisfiable. If preconditions contradict each other, or symbolic execution finds no feasible normal return path, verification fails with `vacuous`. Because loops and calls use approximate models, a path feasible in the model may still be unreachable at runtime.
- `cannot prove` reports the file, line, and 1-based UTF-8 byte column. Values marked `solver model` after `counterexample` are an assignment that falsifies the check. The verifier does not execute the program, so that state may not be reachable at runtime. If a counterexample violates a property that actually holds, strengthen loop invariants or callee postconditions.
- `unsupported` indicates code outside the supported subset. `inconclusive` means the solver could not decide. Neither proves the program is incorrect.

### Reading an Out-of-Bounds Counterexample

```gd
fn main() {
    let a = vec32(2);
    a[1 + 1] = 13;
}
```

Running `gordon verify` on this code reports `vec32 write at index=2, length=2`. Check `length` first: the array has two 0-based slots, so only `a[0]` and `a[1]` are valid. Check `index` next: `1 + 1` evaluates to `2`, which is out of bounds. To write the last element, write `a[1] = 13;`. A zero-length array has no valid indices.

`read` denotes a load and `write` a store. Lengths and indices count bytes for `str` and `buf`, and elements for `vec32`, `vec`, and `vecf`. If you first write `-1` to `a[0]` above and then index with `a[0]`, the report shows `index=4294967295` because `vec32` keeps only the low 32 bits and reads them back unsigned. Out-of-bounds positions have no reportable element value.

`slice` reports start, end, and original length; `text` reports requested byte count and buffer length. For `arg(i)`, compare the index against `argc()`. Allocation-size failures list the requested length and permitted range.

Within a model, `i@loop:17` is a loop-header value, `f@8:12` is a call's return value, and `s@9:14[0]=255` means reading `s[0]` at line 9, column 14 produced `255`. Read traces show only the 8 most recent reads whose enclosing branch holds in the model; `earlier reads omitted` gives the omitted count. `symbolic values omitted` indicates values that could not be concretized. Omission affects display only; all bounds checks remain enforced. When a full query containing an accumulated prefix times out, the verifier may still search shorter inputs for a counterexample satisfying all constraints. Finding none within that bounded search remains inconclusive and does not prove the assertion.

## Arithmetic, Control Flow, and Calls

[`extern "C" fn`](extern.md) provides only a signature—no Gordon implementation exists to inspect its return value, array writes, or termination. The verifier rejects it as a root or as a dependency of any selected root, and `--allow-io` does not relax this rule. When a program contains extern calls, use `--function` to verify standalone computation functions separately.

Both `i64` and `u64` are modeled as 64-bit bitvectors. Addition, subtraction, multiplication, and negation wrap modulo 2⁶⁴; shift counts mask to the low 6 bits. `i64` comparisons, division/remainder, and right shifts use signed semantics: division truncates toward zero, and dividing the minimum integer by −1 yields itself with remainder 0. `u64` uses unsigned comparisons, division/remainder, and logical right shifts, with counterexamples printed in non-negative decimal. Both `i64(x)` and `u64(x)` preserve all bits. `/` and `%` always require proving a non-zero divisor, including inside contracts. Across multiple `requires` clauses, only earlier conditions guard later expressions.

[Bit counting and reordering](language.md#bit-counting-and-reordering) uses [bit-level definitions](../tools/gordon/verify/bitops.py). For example, `count_ones` widens and sums 64 individual bits hierarchically. The verifier uses these definitions to check platform-independent properties. Running `gordon verify examples/proofs/bitops.gd --total` from the repository root proves for every 64-bit input that the set-bit count never exceeds its active bit width, reversing bits per byte twice restores the input, and rotating left and right by the same distance restores the input. Proofs cover source semantics; machine instructions undergo separate differential testing.

In the [packet header example](../examples/proofs/packet.gd), `unpack` proves for any 64-bit input that all three fields stay in range and reassemble to the original value. `roundtrip` proves the converse: packing and unpacking any fields meeting the bit-width constraints recovers them. Removing the mask on `sequence` breaks the first property.

For `checked_add`, `checked_sub`, and `checked_mul`, the verifier also proves that the mathematical result fits in the shared type of both operands: −2⁶³ through 2⁶³ − 1 for `i64`, and 0 through 2⁶⁴ − 1 for `u64`. Handle out-of-range cases first with `add_fits`, `sub_fits`, and `mul_fits`. See [Checked Arithmetic](checked-math.md).

Variable remainder still uses exact `bvsrem`. To reduce solver cost on wide divisions, the verifier also asserts truncating-remainder range facts: when `x >= 0 && d > 0`, `0 <= x % d && x % d < d` (negative dividends cannot use that non-negative lower bound). In quantified queries, the verifier may first treat remainders as unknown integers constrained only by range bounds and congruence (equal operands yield equal remainders). A proof is accepted only when this weaker constraint set is already unsat; counterexample generation and reachability checks restore the full remainder equations.

For `if`, the verifier builds separate path conditions per branch and merges surviving variable values with conditional expressions. A value expression `if d != 0 { x / d } else { 0 }` requires proving division safety only on the non-zero branch. Arrays selected as values can be read directly, but if selection would carry a writable-array alias across a later write, the verifier rejects it; move writes into each branch so the mutated array is explicit. `&&` and `||` check their right-hand side only along paths where it executes—for instance, `d == 0 || result == x / d` in the [positive examples](../examples/proofs/verified.gd) is safe when `d` is zero.

To prove a goal `P`, the solver checks whether `path_condition && !P` is satisfiable; only `unsat` establishes a proof. On calls to regular functions, the verifier proves the callee's body first, proves preconditions at the call site, and on normal return constrains a fresh return value solely with the proved postconditions. Without postconditions, callers cannot deduce properties of the return value. If any callee lacks a termination proof, the caller also reports partial correctness only.

### Pure Functions

`pure fn` names reusable expressions. Below, `first` relies on `sorted(xs)` to prove the first element does not exceed the second.

```gd
pure fn sorted(xs: vec) -> bool {
    return forall(i in 1..len(xs), xs[i-1] <= xs[i]);
}

fn first(xs: vec) -> i64
    requires len(xs) >= 2;
    ghost requires sorted(xs);
    ensures result <= xs[1];
{
    return xs[0];
}
```

The verifier checks each reachable pure function's safety and termination independently over arbitrary valid inputs. Even if every caller passes a non-empty vector, a pure function that directly returns `xs[0]` fails on the empty-vector case. Pure functions cannot declare preconditions; guard reads inline with expressions such as `len(xs) > 0 && xs[0] > 0`.

In regular code, contracts, `ghost` conditions, and quantifiers, the verifier evaluates pure-function calls by expanding their return expression. Arguments evaluate once from left to right: scalars read early retain their values, while array references passed early see mutations performed by later arguments. Parameters and quantifier indices remain bound to their own scopes. Expanded expressions still obey short-circuiting, floating-point, and quantifier rules, and nesting depth for counts and folds is measured after expansion.

Pure functions may return immutable structs and enums selected from fields or parameters, such as [`std::value_or`](stdlib.md#optional-values-and-error-handling) in the standard library. The verifier preserves variant tags, payloads, and fields so callers can unpack them in contracts. Mutable arrays cannot escape through pure-function returns. Recursive types and types outside the [supported scope](#structs-enums-and-arenas) are rejected.

`--function first` also lists `sorted` in its report. `--emit-smt` records a separate proof for `sorted` and keeps the expanded expression inside the caller's queries. `replay` re-verifies both from the recorded typed IR.

### Floating-Point Numbers and Conversions

`f64` values are stored as raw 64-bit patterns, with arithmetic and comparisons modeled in Z3's floating-point theory. Each arithmetic operation and square root rounds to nearest-even individually, using a canonical NaN bit pattern when producing NaN. `f64_bits`, `f64_from_bits`, and unary negation operate directly on bit patterns. Counterexamples report `f64_from_bits(0x…)`, which can be pasted straight into code to reproduce exact values including negative zero and NaNs with custom payloads.

Be explicit about the property comparisons should verify. `a == b` treats `+0.0` and `-0.0` as equal and always returns false for NaN. To prove a copy preserves every NaN bit, write `f64_bits(a) == f64_bits(b)`. `to_i64(x)` requires proving −2⁶³ ≤ x < 2⁶³ before execution, which excludes NaN and infinities.

The [color channel example](../examples/proofs/color.gd) clamps an arbitrary reading to `[0, 1]` and maps it to a byte. Verification covers all floating-point bit patterns including NaN (missing reading). Running it prints three lines: `0`, `128`, and `255`.

```sh
bin/gordon verify examples/proofs/color.gd --total --allow-io --erase-contracts -o build/color
build/color
```

[Sensor calibration](../examples/proofs/affine.gd) scales each reading in an array and adds an offset. Two loop invariants describe the calibrated prefix and the suffix still matching entry values. The contract compares raw bits of every result across arbitrary lengths and all floating-point bit patterns. Reproduce with `bin/gordon verify examples/proofs/affine.gd --total`; changing `+ bias` to `- bias` in the body causes prefix-invariant preservation to fail.

For quantified goals, the verifier may first abstract each floating-point operation as an uninterpreted function from input bits to output bits, preserving only congruence (equal inputs produce equal outputs). If the relaxed problem has no counterexample, the property holds under exact IEEE semantics as well. Any counterexample must be confirmed under exact floating-point semantics, and finite unrolling can prove a goal only after proving the unrolling completely covers the range. See [floating-point encoding](../tools/gordon/verify/floats.py) and [the solver pipeline](../tools/gordon/verify/solver.py).

Static verification does not yet model decimal conversions in `parse_float` and `str_float`. With `--allow-io`, floating-point values can be printed, though proofs do not guarantee textual output formatting.

## Proof-Only Contracts

`ghost` marks conditions that participate only in static verification. For example, the [standard library binary search](../std/src/vec.gd) expects a sorted vector, but checking all elements before every query would defeat binary search. It states the input requirement as:

```gordon
ghost requires forall(i in 0..len(values), forall(j in i..len(values), values[i] <= values[j]));
```

When verifying this function alone, the verifier assumes the precondition and checks that it is satisfiable. When verifying callers, each call site must prove the passed vector satisfies it. Unverified callers receive no compiler-inserted sortedness check; callers remain responsible for ordering, and unsorted data can produce wrong results.

`ghost ensures` is proved at normal returns, and `ghost invariant` is proved on initial entry and every back-edge. Inside a function body, `ghost let` snapshots a value at a point in execution and `ghost assert` proves an intermediate fact. The snippet below is from [inventory transfer](../examples/proofs/transfer.gd), moving stock between two distinct slots while checking total conservation:

```gordon
ghost let total = checked_add(stock[source], stock[target]);
stock[source] = checked_sub(stock[source], units);
ghost assert(stock[target] == old(stock)[target]);
stock[target] = checked_add(stock[target], units);
ghost assert(checked_add(stock[source], stock[target]) == total);
```

`total` captures the sum at the declaration site, whereas `old(stock)` always refers to function-entry contents—a distinction that holds inside loops as well. The verifier proves every index access is in bounds, every checked operation does not overflow, and every assertion holds on all paths reaching that line; once proved, subsequent lines may rely on it. Run `gordon verify examples/proofs/transfer.gd --total` to check the complete example.

`ghost let` follows standard `let` scoping and naming rules. Bindings can store scalars, strings, and structs or enums containing no mutable arrays. They can read array elements, but cannot store an array reference itself. Bindings may appear only in subsequent visible `ghost` expressions and cannot affect regular conditions, assertions, return values, or other runtime behavior. `ghost` expressions share the purity, typing, and access-safety rules of ordinary contracts; `ghost` cannot modify `modifies`, `decreases`, or mutable declarations.

`--dump-ir` tags proof-only contract expressions and statement nodes with `"ghost":true`. Regular builds still type-check them and strip them before code generation, so unverified binaries will not trap on a failing `ghost assert`. Use `assert` when a runtime check is needed. After verification succeeds, `verify --erase-contracts -o PATH` additionally omits regular contract checks while keeping regular `assert`.

Two adjacent `forall` quantifiers can be merged into quantification over index pairs, and similarly for two adjacent `exists` quantifiers. The second index's range may still depend on the first index, and refutation witnesses need not have equal indices. The verifier may first sample index pairs from counterexample candidates and array reads to rule out counterexamples via necessary conditions; the standard library uses this to derive arbitrary pairwise order from a single adjacent-element scan.

For nested quantifiers, the verifier may also replace structurally identical inner predicates with an uninterpreted function parameterized by all captured outer values (identical arguments yield identical truth values). Because every model of the original formula can interpret that function as the real predicate, an unsat relaxed refutation query suffices for a proof. Candidate models or inconclusive results continue into exact verification; only models of the exact formula are reported as counterexamples.

## Generic Functions

Verification operates per [concrete instantiation](language.md#generics). `gordon verify examples/generics --total --allow-io` lists `demo::value_or[str]` and `demo::value_or[demo::Pair[str,i64]]` separately. `--function demo::value_or` checks both instantiations produced by this compilation and their callees; naming a template with no instantiations fails. Uninstantiated templates produce no proofs. To target one specific combination, pass `--function 'demo::flip[str,i64]'`. `--emit-smt` records concrete parameter and return types, so `replay` does not need to re-instantiate from source.

## Structs, Enums, and Arenas

The verifier models immutable structs as field tuples and enums as a variant tag constrained to valid discriminants plus the corresponding payload. On `match`, arms are checked under their tag constraints and results merged along paths. A trailing `else` arm uses one condition covering all unlisted tags and is verified once. Postconditions can constrain fields such as `result.value`; see [reading normalization](../examples/proofs/choices.gd). In counterexamples, `.tag` is the 0-based declaration index, and only the selected arm's payload is printed.

`==` and `!=` compare immutable structs or enums of the same type directly. The compiler expands structural equality into pure functions during type checking, which appear in reports under helper names such as `$eq:Point`. Proofs proceed field by field and over the active variant's payload. To let callers deduce that a return value equals an argument, write `ensures result == input;`. That equality may fail when values contain NaN; check raw floating-point bits with `f64_bits`.

[Interval width](../examples/proofs/interval.gd) demonstrates constraining an enum return value with a `match` expression: `ensures match result { Empty => { start == end }, Width(n) => { n > 0 && n == end - start } };` requires matching endpoints for an empty interval and an exact positive length for a non-empty one. The verifier proves each arm under its tag's path condition, letting callers prove `width(measure(start, end)) == 0` when endpoints coincide. Pattern bindings stay scoped to their arm, and patterns in postconditions cannot bind a variable named `result`.

Supported types include integers, floats, booleans, strings, and other finite structs or enums. A struct may also directly own array fields if all remaining fields are arrays, integers, floats, booleans, or strings; such a struct cannot be placed inside another struct or enum. The verifier rejects recursive types, enums carrying mutable arrays, and types expanding beyond 4096 nodes. `arena` blocks are handled as local scopes whose non-escaping references rely on the compiler's region check; the verifier does not model memory reclamation itself.

## Bytes and Arrays

`str`, `buf`, `vec32`, `vec`, and `vecf` are each represented by a non-negative length and an SMT array. `len` returns bytes for the first two and elements for vectors. Reads from `str` and `buf` lie between 0 and 255. `vec32` elements are 32-bit bitvectors, zero-extended to 64 bits on read. `vec` preserves full signed 64-bit values. `vecf` stores each float as a 64-bit bitvector initialized to positive zero. String equality compares length and every valid byte, including embedded null bytes—for example, `len("€\0") == 4`.

Symbolic lengths of mutable arrays are also bounded by runtime allocation limits. Leaving headroom for the length word, 16-byte alignment, chunk header, and page rounding, `buf` holds at most 2⁶³ − 4136 bytes; `vec32` caps at that limit divided by 4 (floor), and `vec` and `vecf` at that limit divided by 8 (floor). Every read and write must prove `0 <= i && i < len(data)`, including reads in preconditions, postconditions, invariants, and `decreases` measures. The postconditions below read the vector only when the index is valid.

```gd
fn lookup_or(values: vec, i: i64, fallback: i64) -> i64
    ensures i < 0 || i >= len(values) || result == values[i];
    ensures (i >= 0 && i < len(values)) || result == fallback;
{
    if i >= 0 && i < len(values) {
        return values[i];
    }
    return fallback;
}
```

Array parameters are read-only by default and may be passed to other verified read-only functions. Local arrays newly allocated by the current function via `buf(n)`, `vec32(n)`, `vec(n)`, or `vecf(n)` are writable, zero-initialized, and truncate writes to the low 8 bits (`buf`) or low 32 bits (`vec32`). The verifier checks that lengths are non-negative and conservatively reserves space for the runtime length field, alignment, chunk header, and page rounding. A symbolic length without an upper bound may fail the allocation-size check. Even when proved, execution can still exhaust memory.

Functions may return newly allocated arrays or structs owning newly allocated arrays, but returning a parameter-borrowed array (or a struct containing one) is rejected. When constructing a struct, array fields must directly receive a fresh allocation expression or a call returning a fresh array so no existing name keeps referencing the same storage. `let` may alias an existing array, an array-owning struct, or one of its array fields—for example, after `let a = queue.values;`, writing `a[0]` also updates `queue.values[0]`. The verifier resolves these aliases before analyzing loop write sets and call arguments. Aliasing grants no extra write permission and cannot bypass call-site exclusivity. Writable aliases produced by conditional selection, `var` aliasing of writable arrays, and rebinding sequences or array-owning structs remain rejected. When a loop body may write an array, the inductive step preserves its length and introduces arbitrary fresh contents; to use element values after the loop, state them explicitly in an invariant as in [fill_last](../examples/proofs/sequences.gd).

`slice` and `text` require the half-open subrange or prefix to lie within input bounds; `concat` checks total length; all three check the new allocation size. The verifier models the new string as an independent, zero-padded byte snapshot so later writes to the original buffer do not affect it. Comparisons against short known string literals are checked byte by byte. Some array-equality goals involving symbolic slices may return `inconclusive`.

In the standard library, [`int_parse`](stdlib.md#decimal-integers) proves that the success flag is equivalent to decimal syntax plus the range predicate `int::fits(s)`, covering arbitrary leading zeros and signed extremes. Each non-zero digit sets a lower bound on the magnitude of later prefixes, making 20 significant digits impossible; for inputs of at most 19 digits, the proof shows the prefix before the last digit fits and then checks the final digit. On success, it also proves the numeric value matches the 64-bit multiply-by-ten-and-add recurrence with sign applied; on failure, the value is 0.

`str_count_byte` proves read safety, count bounds, exact occurrence count, and termination. Under a sorted-vector precondition, `vec_binary_search` proves it returns the first matching index when present and −1 when absent.

## In-Place Updates and Entry Values

[Element swap](../examples/proofs/updates.gd) declares a writable parameter with `modifies values;`. In `ensures` or `invariant`, `values[k]` is the current value and `old(values)[k]` is the value at entry to the current function. Each recursive frame preserves its own entry snapshot, and inside loops `old(...)` still refers to function entry. Regular builds copy an array only when a non-ghost runtime contract uses `old`.

With or without a return value, a function may list one or more writable parameters in a single `modifies` clause, each typed as `vec`, `vec32`, `vecf`, `buf`, or a struct directly owning arrays. Call sites may pass a named fresh array or struct, one of the caller's own writable parameters, or one of their array fields. Regular builds check at entry that all writable arrays are disjoint from one another and do not share storage with other parameters or their direct fields; read-only arguments may alias freely. Complete checks on write permissions, restricted aggregate types, and local aliases are enforced by `verify`. Unverified regular code keeps normal language reference semantics.

[Prefix swap](../examples/proofs/swap_prefix.gd) declares `modifies x, y;` and passes two distinct array fields of the same struct at the call site. Each iteration proves processed slots hold values from `old(y)` and `old(x)` respectively while untouched slots retain their entry values. The two arrays need not have the same length. Passing the same field twice is rejected by `verify`. Because `old` appears only in `ghost` clauses here, regular builds copy neither array.

The [stack example](../examples/proofs/stack.gd) places the element array and stack size in one `Stack` struct. `modifies s;` allows mutating its arrays, and `old(s).size[0]` reads the pre-push size. For any stack with free capacity, `round_trip` proves that pushing and popping returns the pushed value, restores the size, and preserves prior live elements while leaving unused tail slots unconstrained.

Arguments evaluate left to right. An array reference passed earlier sees writes performed by later arguments, whereas already-read scalars and copied strings retain their original values—for example, `text(a, fill(a))` calls `fill` first and then copies the updated contents up to the returned length. Writes on the right-hand side of `&&` or `||` happen only if that side executes. If a `while` condition mutates an array, the verifier also compares the measure across consecutive loop-body entries so the condition cannot increase a decreased measure.

Across a modifying call, the verifier preserves array lengths, introduces fresh symbolic contents, and constrains them solely via the callee's proved postconditions. To let callers depend on unmodified regions, write frame conditions explicitly as below. Modifying calls nested inside branches, `arena`, `match`, or inner loops count toward the enclosing loop's write set.

```gd
ensures forall(k in 0..len(values), k == i || k == j || values[k] == old(values)[k]);
```

### Element Multiplicity

In `ghost` clauses, `permutation(a, b)` states that two arrays have equal length and identical element multiplicities—for instance, `[2, 2, 9]` and `[9, 2, 2]` satisfy it, whereas `[2, 9, 9]` does not. Use the postcondition below to state that an operation may reorder elements without dropping or duplicating any.

```gd
ghost ensures permutation(values, old(values));
```

Both arguments must share the same array type (`buf`, `vec32`, `vec`, or `vecf`). Comparison operates on stored bit patterns: `buf` and `vec32` truncate written values first, and `vecf` distinguishes `+0.0` from `-0.0` as well as distinct NaN bit patterns. This predicate is proof-only and cannot appear inside quantifiers. Regular builds neither copy arrays nor compute frequencies for it. The [reversal example](../examples/proofs/permutation.gd) shows how to propagate a swap's guarantee through an entire loop.

The verifier maintains a value-to-count map per input. A single-element write decrements the overwritten value's count by one and increments the written value's count by one. Branches select the map along the taken path; calls and loop induction introduce fresh symbolic contents. Initial proof attempts may leave input frequencies unconstrained, accepting a proof only if that relaxed query is already unsat. When checking path feasibility or constructing counterexamples, input frequencies must match every element in the visible range exactly: short arrays construct explicit element-wise models, while general cases use a quantified recurrence accumulating from an empty map.

## Bounded Quantifiers

`forall` and `exists` express universal and existential conditions over half-open ranges; see [finding the first negative element and filling an array](../examples/proofs/quantified.gd). Ranges use signed comparisons and permit empty intervals, negative lower bounds, and nesting. Evaluation short-circuits at runtime, whereas the verifier conservatively requires every in-range index to evaluate safely: `exists(i in 0..2, i == 0 || 1 / (i - 1) > 0)` succeeds at `i == 0` at runtime, yet the verifier still rejects the division by zero at `i == 1`.

The verifier encodes bitvector-indexed quantifiers directly with no unrolling limit on range length. Proof search may first check a set of necessary instances: if the weakened condition is already unsat, the full condition is unsat too. Candidate counterexamples still require full verification, and feasibility checks accept only models satisfying the full formula. When multiple contracts stack, for instance, the verifier may first solve a strengthened query requiring all non-empty ranges to lie within `[0, 16)` and checking each index explicitly; any model found confirms reachability, while finding none falls back to the full query. Inconclusive heuristic queries always fall back to the full query, and final timeouts or `unknown` never count as proofs.

For deep call chains, the verifier can also prove separately that finite unrolling covers every possible index. Keeping the path condition and negated goal while temporarily leaving quantifier results unconstrained, it checks whether any range can exceed the unrolling bound (recomputing inner range bounds for each outer index in nested quantifiers). Only when that out-of-range query is unsat is finite unrolling equivalent to the full problem for both proofs and counterexamples; otherwise the original range is solved directly.

## Loop Induction

```gd
fn transfer(n: i64) -> i64
    requires n >= 0;
    ensures result == n;
{
    var rest = n;
    var moved = 0;
    while rest > 0
        invariant rest >= 0 && rest <= n;
        invariant moved == n - rest;
        decreases rest;
    {
        rest = rest - 1;
        moved = moved + 1;
    }
    return moved;
}
```

1. Prove every `invariant` before the first condition evaluation, including the zero-iteration case.
2. Introduce fresh arbitrary values for every outer variable the loop body may modify, including writes inside nested loops. Assume the invariants hold and verify one arbitrary iteration where the condition is true.
3. Prove the invariants hold on normal back-edges to the loop header and on `continue` paths. When `decreases` is present, also prove the measure is non-negative on every body entry and strictly smaller on every back-edge.
4. When the condition is false, the invariants imply `rest == 0` and thus `moved == n`. `break` exits directly with the break-site state without assuming the loop condition is false. `return` checks function postconditions directly.

For simple scans lacking explicit invariants whose first check is `i < len(s)` and whose body updates `i` once at top level via `i = i + 1`, the verifier attempts to infer the index range, proves both initialization and back-edge preservation, and labels those checks `inferred invariant`. Other unannotated loops preserve only unmodified facts and array lengths. Without `decreases`, safety and normal-return contracts are still checked; if every reachable path exits the loop immediately, the verifier can also prove there is no reachable back-edge. Proofs do not depend on loop unrolling counts.

If the first condition check can be proved false, the verifier retains pre-loop state while still checking initial invariants and evaluation safety of the condition itself. `for i in lo..hi` snapshots its bounds on loop entry. The verifier proves a private cursor stays within the inductive range and strictly increases under signed comparison on every back-edge; the finite integer domain guarantees termination without computing a potentially overflowing `hi - lo`. Explicit invariants on `for` are checked alongside the inferred range. At the loop header, the next index describes the processed prefix, and `continue` must preserve those invariants as well.

### Arithmetic Series and Integer Multiplication

[Arithmetic series](../examples/proofs/series.gd) starts from a term-by-term accumulation loop and proves that for any signed interval, the result matches the closed form using first term, stride, and triangular numbers. Reversed and empty intervals produce zero; non-empty forward intervals interpret `n = hi - lo` unsigned as the iteration count. The program first proves `triangle(n + 1) == triangle(n) + n` by parity, then uses a loop invariant to preserve the summation formula across iterations. Here `n != -1` constrains only counts that still step forward; the final count may reach 2⁶⁴ − 1. Proofs cover source-level integer identities; target register usage and machine instructions undergo separate differential testing.

[Cubic polynomial summation](../examples/proofs/polynomial.gd) verifies higher degrees in three steps. `cubic_term` proves that differences of four consecutive sample points recover any polynomial of degree at most 3 even when sample points wrap past `i64` max. `accumulate` proves via a loop invariant that index-by-index summation equals the closed form for arbitrary initial values, empty ranges, and ranges crossing zero. `polynomial` verifies the factorization used by the backend. All three share one `closed` definition. Some functions in the example have postconditions and empty bodies, and the verifier still proves those equalities for all inputs satisfying their preconditions.

For integer goals containing multiple symbolic multiplications, the verifier may first relax multiplication to an uninterpreted function preserving only congruence. If the relaxed query is unsat, the original goal is unsat too; if sat or inconclusive, full 64-bit multiplication re-checks it. Path reachability and counterexamples always use exact multiplication.

### Verified Chunked Reading

[Loop index guard proof](../examples/proofs/range_guard.gd) compares distances directly in `u64`. `flipped_order` separately proves that flipping the top bit of both operands and performing a signed comparison is equivalent. Even when `lo` and `hi` straddle zero and the iteration count exceeds signed max, `cursor - lo` interpreted unsigned stays strictly below `hi - lo` inside any non-empty loop. Combined with entry checks on the first index and remaining length, this proves every `cursor + bias` stays in bounds. The proof covers 64-bit integer arithmetic; compiler binding-stability analysis and instruction encoding still require separate testing.

[Line counting](../examples/proofs/line_count.gd) proves read safety, a result between zero and byte length, and exact equality with the LF count on arbitrary inputs. The loop invariant `lines == count_if(k in 0..i, data[k] == '\n')` tracks the scanned prefix. Changing the increment to `lines = 1;` and re-verifying yields an invariant-preservation counterexample.

```sh
bin/gordon verify examples/proofs/line_count.gd --allow-io --total \
    --erase-contracts -o build/lines --emit-smt build/lines-proof
printf 'a\nb\n' | build/lines
bin/gordon replay build/lines-proof --binary build/lines
```

Regular builds retain prefix checks, so long inputs may require repeated scans. Once verified and built with `--erase-contracts`, only the total length query or scalar result remains outside the loop, allowing the compiler to read input in chunks. If the program reads input contents elsewhere, the compiler keeps the full buffer.

The [counting model](../tools/gordon/verify/counts.py) uses 64-bit prefix sums. For a fixed predicate and captured outer values, every visited index `j` satisfies `P[j+1] = P[j] + (1 if the predicate holds, else 0)`. A non-empty range produces `P[hi] - P[lo]`, and an empty range produces 0, using 64-bit wrapping arithmetic while range order remains signed. Modifying an array or captured value creates a distinct version.

A single-level `forall` or `exists` body may use `count_if`—for example, `forall(b in 0..len(bins), bins[b] == count_if(j in 0..i, a[j] == b))` states that each bucket equals that value's count in the processed prefix. Prefix functions take captured values as arguments so one predicate on one array version can be queried per bucket. Path conditions, count bounds, and recurrence axioms rebind to the outer index. Even under an outer `exists`, counts must be exact at every candidate index. When a counting predicate simply compares an index against an index-independent value, the verifier computes the count of `<`, `==`, or `>` elements in the range directly.

Using `count_if` inside two or more quantifier layers, inside another `count_if`, or inside a `fold_left` step expression is rejected. `fold_left` is also rejected in those positions and inside single-level quantifiers.

The verifier may first look for counterexamples on short ranges. For finite inputs such as concrete digit strings, it can separately prove that every range in the formula lies within the unrolling bound and then replace quantifiers with element-wise constraints. If any range exceeds the bound or has undetermined size, this path cannot yield a proof. Failing to find a counterexample on short ranges never proves a general statement. On long ranges, proofs succeed only when necessary conditions are already unsat or the full quantified formula excludes counterexamples. Complex predicates may time out.

### Sequential Folding

[Seeded summation](../examples/proofs/sum.gd) links the loop's processed prefix to `fold_left`. Before each iteration, `sum` equals the result of adding the first `i` elements starting from `seed`; on exit, the prefix covers the full vector. Changing `+` to `-` in the loop produces an invariant-preservation counterexample.

```sh
bin/gordon verify examples/proofs/sum.gd --total --erase-contracts \
    -o build/sum --emit-smt build/sum-proof
build/sum
bin/gordon replay build/sum-proof --binary build/sum
```

The [sequential folding model](../tools/gordon/verify/counts.py) sets `P[lo] = seed` and constrains `P[j+1] = step(j, P[j])` for `lo <= j < hi`, returning `P[hi]` on non-empty ranges and `seed` otherwise. Prefix type is taken from `seed`. `i64` and `u64` addition wraps modulo 64 bits while comparisons and division preserve their signedness. `f64` rounds sequentially in index order, and `bool` evaluates every step. Even when the index or accumulator variable is renamed, folds with the same seed, start index, step rule, and captured values share the same prefix function.

The verifier enforces a conservative safety condition: it checks every index in range against an arbitrary accumulator value of that type, so programs whose non-zero divisor or index bounds depend on values accumulated during the fold may fail verification. Step expressions and other quantifier bodies cannot nest `count_if` or `fold_left`, including after pure-function expansion. Empty ranges still require proving evaluation safety of `seed`.

## Direct and Mutual Recursion

[distance](../examples/proofs/recursion.gd) uses a function-level `decreases hi - lo;`. The verifier first proves the entry measure is non-negative under the preconditions. At every recursive call, it proves the arguments satisfy the callee's preconditions and the new measure is non-negative and strictly less than the caller's entry value before assuming the callee's postconditions as an inductive hypothesis.

In [parity checking](../examples/proofs/mutual.gd), `even(n)` calls `odd(n - 1)` and `odd(n)` calls `even(n - 1)`. Each defines its base case at 0, and every call edge strictly decreases the measure. Selecting one entry point verifies both functions:

```sh
gordon verify examples/proofs/mutual.gd --function even --total
```

Functions in a recursive cycle may use different expressions provided they compare on the same non-negative integer scale; omitting a measure rejects the whole cycle. Changing `odd(n - 1)` to `odd(n)` yields a counterexample on that edge for an unchanged measure even though the other edge still decreases. A binary built with contracts retained fails at runtime with a `function decreases` error.

Even with termination proved, deep recursion can still exhaust the machine stack. Certain direct tail calls reuse stack frames; see [Architecture](architecture.md).

## Reproducing Failures

Each function in the [negative examples](../examples/proofs/counterexamples.gd) is a standalone failing case; every command below exits non-zero.

```sh
bin/gordon verify examples/proofs/counterexamples.gd --function overflow
bin/gordon verify examples/proofs/counterexamples.gd --function unsafe_division
bin/gordon verify examples/proofs/counterexamples.gd --function overshoot
bin/gordon verify examples/proofs/counterexamples.gd --function stalled
bin/gordon verify examples/proofs/counterexamples.gd --function impossible
```

`overflow` wraps at `x = 9223372036854775807`, and `unsafe_division` traps at `d = 0`. `overshoot` increments by 2 and violates its upper bound. `stalled` repeats `continue` at 1 without decreasing its measure. `impossible` has unsatisfiable preconditions.

## Verification Scope

Supported constructs include `i64`, `u64`, `f64`, `bool`, `void` returns, the restricted sequence and aggregate types above, constants, local bindings and assignments, scalar operations, branches, loops, early returns, `arena`, `assert`, and direct or mutual recursion with `decreases` measures. Rejected constructs include mutable global state, other unmodeled types, unmeasured recursion, file operations, `monotonic_ns` timing, and unmodeled built-in calls such as `parse_int`, `parse_uint`, and `str_uint`. For verified unsigned parsing, use [`std::parse_u64`](stdlib.md#integers) instead. Standard I/O requires `--allow-io`. Trailing statements in the same block after an unconditional transfer of control are also rejected.

Proofs rely on compiler-supplied types and bindings, the verifier's semantic encoding, and Z3's solver decisions. Conclusions apply to the IR of the selected functions only. They do not cover compiler backends, the runtime implementation, global initialization, machine stack space, or other resource exhaustion, nor do they guarantee that contracts fully capture intended business logic.
