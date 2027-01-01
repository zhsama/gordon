# Gordon Language Reference

A Gordon program consists of one or more `.gd` files containing functions, constants, global variables, structs, and enums. The compiler collects all top-level names across a compilation batch before resolving references, so functions may be defined before or after their callers.

## Writing a Runnable File

Save the following program as `prices.gd` and run `gordon run prices.gd`. It prints `42`.

```gordon
fn total(prices: vec) -> i64 {
    var sum = 0;
    for i in 0..len(prices) {
        sum = sum + prices[i];
    }
    return sum;
}

fn main() {
    let prices = vec(3);
    prices[0] = 12;
    prices[1] = 10;
    prices[2] = 20;
    println(total(prices));
}
```

- Execution begins at `main`. `fn` declares a function, parameters go in parentheses, and `-> i64` gives the return type (omitted when returning nothing).
- `vec(3)` allocates three zero-initialized `i64` elements indexed `0` through `2`.
- `let` binds an immutable name: `prices` always refers to the same vector, though its elements can be mutated. `var sum` declares a reassignable local variable.
- `0..len(prices)` is half-open—inclusive on the left, exclusive on the right—so the loop runs three times.
- `return` hands the result back to the caller, and `println` prints it followed by a newline. Simple statements end with `;`; brace-delimited blocks do not.

Run `gordon check prices.gd` to check syntax and types only. Run `gordon build prices.gd -o prices` to produce a standalone executable, then invoke `./prices`. To compile multiple files directly, pass them in order to `build`. For multi-file projects and dependencies, use [`gordon.toml`](packages.md).

## Primitive Types and Literals

| Type | Values, Construction, and Constraints |
| --- | --- |
| `i64` | Signed 64-bit integer from −2⁶³ to 2⁶³−1. Decimal `1_000`, hex `0xff`, and single-byte `'A'` all have type `i64` |
| `u64` | [Unsigned 64-bit integer](#unsigned-integers) from 0 to 2⁶⁴−1, e.g. `42u64`, `0xffu64` |
| `f64` | 64-bit IEEE 754 double-precision float, e.g. `1.0`, `6.02e23`, `-2e-4` |
| `bool` | `true` or `false`; conditions must be boolean expressions |
| `str` | Immutable byte string. May contain UTF-8 text, arbitrary escaped bytes, and NUL bytes |
| `buf` | `buf(n)` creates `n` zero bytes. Reads yield `0..255`; writes store the low 8 bits of an integer |
| `vec32` | `vec32(n)` creates `n` zero 4-byte entries. Writes store the low 32 bits; reads yield an `i64` in `0..4_294_967_295` |
| `vec` | `vec(n)` creates `n` zero `i64` elements. Fixed length, mutable elements |
| `vecf` | `vecf(n)` creates `n` `+0.0` elements of type `f64` |
| `void` | Absence of a return value; variables cannot have type `void` |

Underscores in integer literals may appear only between digits. Unsuffixed integer literals have type `i64`, bounded by `9223372036854775807` on the positive side and `-9223372036854775808` on the negative side. Hexadecimal literals are interpreted as raw 64-bit patterns, so `0xffff_ffff_ffff_ffff` equals −1.

Strings use double quotes and single-byte literals use single quotes. Both support `\n`, `\r`, `\t`, `\0`, `\\`, `\"`, `\'`, and two-hex-digit `\xHH` escapes. Byte strings are not guaranteed to be valid UTF-8: `len("雪")` is 3, and `'雪'` is a compile error because `"雪"` spans three UTF-8 bytes. Identifiers consist of ASCII letters, digits, and underscores, cannot start with a digit, and are case-sensitive. `//` comments run to end of line; `///` doc comments feed [API documentation](format.md).

## Names and Imports

Top-level types, functions, enum variants, globals, and constants may use `::`-qualified names such as `metric::Point` or `net::event::value`. Segments must be adjacent to `::`. File names and package names do not create prefixes automatically. Code may write full qualified names directly or use `use` declarations at the top of a file to introduce file-local short names.

```gordon
use metric::Point;
use pixels::Point as Pixel;
use metric::x;

fn main() {
    let paper = Point(7, 4);
    let screen = Pixel(14, 8);
    assert(pixels::x(screen) == 2 * x(paper));
}
```

This example depends on [two libraries that each define `Point`](../examples/names). `use` affects name syntax only; dependencies come from [`gordon.toml`](packages.md). You can also run `gordon verify examples/language/imports.gd --total` to see a [self-contained file combining imports and generic enums](../examples/language/imports.gd).

- `use` declarations must precede all definitions. Each import names one full qualified target; the default short name is its final segment, or a single identifier given after `as`. Multiple distinct aliases may point to the same target.
- Types and enum variants are imported separately. `use message::Sample;` lets you write `Sample[i64]`, while writing `Value` in constructors or patterns requires a separate `use message::Value;`. Import declarations themselves do not carry type arguments.
- Every import is checked, even if unused. A short name cannot collide with a keyword, a built-in function name, an existing top-level definition, or another import in the same file, and cannot be shadowed by parameters, type parameters, locals, or pattern bindings in that file. Field names may match short names. `use` and `as` remain valid identifiers outside import declarations.
- Short names are scoped to the current file; other files may bind the same short name to different targets. CLI function selectors, API docs, and verification reports always use full names.

## Bindings and Values

```gordon
const PAGE: i64 = 4 * 1024;
var visited: buf = buf(PAGE);

fn main() {
    let alias = visited;
    alias[0] = -1;
    assert(visited[0] == 255);
    let copy = text(visited, 1);
    visited[0] = 0;
    assert(copy == "\xff");
}
```

Local variables must be initialized; type annotations are optional (`var n: i64 = 0;`). Parameters, `let` bindings, loop variables, and match bindings cannot be reassigned. Redeclaring a local with the same name as a currently visible local or parameter is disallowed; separate blocks may reuse names, and locals may shadow globals.

Global declarations require explicit type annotations. `const` accepts compile-time scalar or string expressions; `var` additionally accepts `buf(const)`, `vec32(const)`, `vec(const)`, and `vecf(const)`. Cyclic dependencies, negative sizes, and allocations exceeding runtime limits are rejected.

Integers, floats, and booleans are passed by value; all other data is passed by reference. Assignment and argument passing never copy containers implicitly. To capture an immutable snapshot of bytes, use `text` or `slice`; for `vec`, use `vec_clone` from the standard library. `vec32`, `vec`, and `vecf` are distinct types with no implicit conversions. Writing `-1` into a `vec32` reads back as `4294967295`; use `vec` when signed values must be preserved.

## Operations and Evaluation Order

Operators are listed from lowest to highest precedence. Binary operators at the same level are left-associative; use parentheses to override grouping.

| Level | Operators |
| ---: | --- |
| 1, 2 | Logical OR `\|\|`, logical AND `&&` |
| 3, 4, 5 | Bitwise OR `\|`, XOR `^`, bitwise AND `&` |
| 6 | `==`, `!=` |
| 7 | `<`, `<=`, `>`, `>=` |
| 8 | `<<`, `>>` |
| 9 | `+`, `-` |
| 10 | `*`, `/`, `%` |
| 11 | Unary logical NOT `!`, negation `-`, bitwise NOT `~` |
| 12 | Call, indexing, field access |

- Addition, subtraction, multiplication, and negation wrap modulo 2⁶⁴ for both integer types. Division or remainder by zero aborts the program. `i64` division truncates toward zero, and remainder takes the sign of the dividend (or zero). Dividing `I64_MIN` by `-1` yields `I64_MIN` with remainder `0`.
- When results must stay in range of the operand type (both operands must be `i64` or both `u64`), use `checked_add`, `checked_sub`, or `checked_mul`, which abort on overflow. To handle overflow explicitly, test first with `add_fits`, `sub_fits`, or `mul_fits`; see the [currency calculation example](checked-math.md).
- `i64` right shift is arithmetic (sign-extending); `u64` right shift is logical (zero-filling). Both left and right shifts mask the shift count to its low 6 bits. Ordering comparisons require matching integer types; `==` and `!=` require matching types on both sides. `i64`, `u64`, and `bool` compare by value, `str` compares all bytes, `f64` follows IEEE 754 rules below, and structs/enums compare by [fields and variants](#structs-enums-and-branching).
- Function arguments and binary operands evaluate strictly left to right. `&&` and `||` short-circuit. Indexed assignment evaluates the target container and index and checks bounds before evaluating the right-hand side. Assignment is a statement and cannot appear inside expressions.
- Indexing requires `0 <= i && i < len(data)`; negative indices and indices at or past the length trap at runtime. Bounds comparisons cannot be chained—join two comparisons with `&&`.

## Unsigned Integers

Use `u64` when all 64 bits carry non-negative magnitude. Suffix decimal or hexadecimal literals directly with lowercase `u64`; the maximum value is `18_446_744_073_709_551_615u64`. Arithmetic, bitwise, shift, and comparison operators require both operands to share the same type (`x >> 1u64` for `u64`, `x >> 1` for `i64`).

```gordon
fn main() {
    let word = 0x8000_0000_0000_002au64;
    assert(word >> 63u64 == 1u64);
    assert((word & 0xffu64) == 42u64);
    assert(word / 2u64 == 0x4000_0000_0000_0015u64);
    assert(i64(word) < 0);
    println(u64(-1));
}
```

This prints `18446744073709551615`. `u64(x)` takes `i64` and `i64(x)` takes `u64`; both reinterpret the exact 64-bit pattern. Comparisons, division, and remainder on `u64` are unsigned, and `0u64 - 1u64` wraps to the maximum value. Array indices, lengths, loop and quantifier bounds, and `decreases` measures remain `i64`. Before indexing with an unsigned value, check `x < u64(len(a))` and then index with `a[i64(x)]`.

The [packet header example](../examples/proofs/packet.gd) packs 8-, 24-, and 32-bit fields into a single word and proves round-trip conversion in both directions. To read and write integers with explicit file endianness, use the standard library's [fixed-width integer API](stdlib.md#fixed-width-integers-and-byte-order).

## Bit Counting and Reordering

These built-ins accept either `i64` or `u64` and operate on all 64 bits, including the sign bit of negative values. They are allowed in constants, pure functions, contracts, and quantifiers.

| Call | Result | Example |
| --- | --- | --- |
| `count_ones(x)` | Number of 1 bits, as `i64` | `count_ones(-1) == 64` |
| `leading_zeros(x)`, `trailing_zeros(x)` | Leading or trailing zero bits, as `i64` (`64` when `x == 0`) | `trailing_zeros(40u64) == 3` |
| `swap_bytes(x)` | Reverses the 8 bytes while preserving bit order inside each byte | `swap_bytes(1u64) == 0x0100000000000000u64` |
| `reverse_bits(x)` | Reverses all 64 bits | `reverse_bits(1u64) == 0x8000000000000000u64` |
| `rotl(x, k)`, `rotr(x, k)` | Bitwise left or right rotation | `rotl(1, -1) == rotr(1, 1)` |

The last four built-ins return the same type as `x`. The rotation count `k` must also match `x`'s type and uses only its low 6 bits: `rotl(x, 64u64)` leaves `x` unchanged, and `rotl(x, 65u64)` rotates left by 1. Arguments still evaluate once left to right. To reverse bit order within each byte while preserving byte positions, compose two reorderings as in [verified bit-order conversion](../examples/proofs/bitops.gd).

## Floating-Point Numbers

Use `f64` for floating-point arithmetic. `1 / 4` performs integer division and yields `0`, whereas `1.0 / 4.0` yields `0.25`. Integers and floats never mix implicitly: `to_f64(3)` produces `3.0`, and `to_i64(-3.9)` truncates toward zero to `-3`.

```gordon
fn main() {
    let side = vecf(2);
    side[0] = 3.0;
    side[1] = 4.0;
    let diagonal = sqrt(side[0] * side[0] + side[1] * side[1]);
    println(diagonal);
}
```

This prints `5.0`. Float literals must start with a decimal digit and include a fractional part or an exponent. A decimal point must be followed by at least one digit; exponents use `e` or `E` with an optional sign and digits; underscores may appear only between digits. Literals outside the representable finite range are compile errors; very small magnitudes may underflow to zero.

- Arithmetic follows IEEE 754 binary64: `+`, `-`, `*`, `/`, and `sqrt` each round to nearest, ties to even. Multiplying then adding rounds twice. Remainder `%` and bitwise operators are not defined on `f64`.
- `+0.0` and `-0.0` compare equal. Dividing a nonzero finite value by zero yields signed infinity; `0.0 / 0.0` and `sqrt` of a negative number yield NaN. If either operand is NaN, `!=` is `true` and all other comparisons are `false`; test NaN with `x != x`.
- `f64_bits` and `f64_from_bits` preserve all 64 bits. Unary `-` flips only the sign bit. NaNs produced by arithmetic are canonicalized to `0x7ff8000000000000`. Formatting and parsing NaN text does not guarantee preserving NaN payloads.
- `to_f64` may lose low-order precision for large integers. `to_i64(x)` succeeds only when −2⁶³ ≤ `x` < 2⁶³ and aborts otherwise; see the [color channel example](../examples/proofs/color.gd) for proving this bound statically.

## Functions and Control Flow

An executable's entry point is `fn main()` or `fn main() -> i64`, taking no parameters. Omitting a return value exits with code 0 on success; returning `i64` uses its low 8 bits as the process exit status. Command-line arguments are read via `argc()` and `arg(i)`. Functions may call forward or mutually recurse. Any function with a non-`void` return type must return along every reachable path. When an `if` condition is the literal `true` or `false`, only the selected branch affects definite-return and loop-exit analysis, though both branches are still type-checked.

```gordon
fn first_positive(values: vec) -> i64 {
    for i in 0..len(values) {
        if values[i] <= 0 {
            continue;
        }
        return i;
    }
    return -1;
}
```

`if` supports `else if` and `else`. `while` tests its condition before each iteration. `for i in lo..hi` evaluates `lo` then `hi` once before entering the loop, steps by +1, runs zero times when `lo >= hi`, and does not wrap at `I64_MAX`. `break` exits the innermost loop, `continue` advances to its next iteration, and `return` exits the enclosing function.

## Calling C Functions

```gordon
extern "C" fn calibrate(samples: str, values: vecf, gain: f64, offset: f64) -> f64;
```

An `extern "C" fn` declaration ends with `;` and is implemented externally. Parameters may be `i64`, `u64`, `f64`, `str`, or any of the four array types; return types are limited to `i64`, `u64`, `f64`, and `void`. Strings are read-only while arrays may be written back. External functions cannot be `pure` and cannot appear in contracts or quantifiers. See [importing C functions](extern.md) for runnable examples and borrowing rules.

## Pure Functions

When the same predicate or calculation is needed in both runtime code and contracts, define a `pure fn`. For example, [decimal first digit](../examples/proofs/pure.gd) names the single-digit check and reuses it to specify decimal strings.

```gordon
pure fn is_digit(b: i64) -> bool {
    return b >= '0' && b <= '9';
}

pure fn is_decimal(s: str) -> bool {
    return len(s) != 0 && forall(i in 0..len(s), is_digit(s[i]));
}
```

`is_decimal("314")` returns `true`; `""` and `"3.14"` return `false`. Writing `requires is_decimal(s);` on a function lets the verifier use the definition to prove that indexing `s[0]` is safe. Ordinary builds check that precondition at runtime too; prefix it with `ghost` (`ghost requires is_decimal(s);`) if it is only needed for proofs.

A pure function body must contain a single `return expr;` statement. It may return `bool`, `i64`, `u64`, `f64`, `str`, or select an existing immutable struct or enum from its arguments; no field or variant payload of the return type may contain a mutable array. The body may read parameters, fields, array elements, and constants, and use quantifiers, `len`, numeric built-ins, and other pure functions. Reading mutable globals, allocating, constructing aggregates, performing I/O, and direct or indirect recursion are forbidden. Pure functions carry no contracts of their own and support namespaces, generics, and type inference. If an array is mutated between calls, subsequent calls observe the updated contents.

`pure` restricts only the function body. Call-site arguments still evaluate once from left to right. Indexing, division, and conversions inside a pure function can still trap; `gordon verify` checks that the definition is safe for all valid arguments. Guard indexing on potentially empty arrays with `len(a) > 0 && ...`.

## Conditional Expressions

`if` can be used as an expression. The condition must have type `bool`, and both branches must produce the same non-`void` type. Each branch holds a single expression with no trailing semicolon. `else if` may chain conditions, and a final `else` is mandatory. Statement-form `if` may still omit `else`.

```gd
pure fn divide_or(x: i64, d: i64, fallback: i64) -> i64 {
    return if d == 0 { fallback } else { x / d };
}
```

The condition evaluates once, followed by only the selected branch (`x / d` is skipped when `d == 0`). Both branches are type-checked and validated at compile time even for constant conditions. When selecting an array, struct, or string, the expression preserves its original reference and may be indexed, field-accessed, or used in further operations directly.

## Structs, Enums, and Branching

Structs are constructed positionally in declaration order. Struct fields cannot be reassigned, though buffers or vectors referenced by fields can be mutated. Distinctly named structs are incompatible even if their fields are identical.

An enum value holds exactly one variant. Payload-less variants require `()` when constructed (`Unknown()`), which may be omitted in `match` arms. All variant names live in the top-level namespace. Each `match` evaluates its scrutinee once. Listed variants cannot repeat, and binding counts must match payload arities. You must either list every variant or handle the remainder with a trailing `else => { ... }` arm (which binds no payload; adding `else` after listing all variants is a compile error).

Comparing two values of the same struct type with `==` compares fields in declaration order, returning `false` at the first difference. Enums compare tags first, then payloads. `!=` negates `==`. Both operands evaluate once left to right. If any compared field contains NaN, `==` returns `false` even when comparing a value to itself. Recursive types, mutable arrays, and any type containing a mutable array in any field or variant cannot be compared directly.

```gordon
struct Point { x: i64, y: i64 }
enum Position { Unknown, Known(Point) }

fn horizontal(p: Position) -> i64 {
    match p {
        Unknown => { return 0; }
        Known(point) => { return point.x; }
    }
}

fn main() {
    let pos = Known(Point(7, 9));
    assert(pos == Known(Point(7, 9)) && pos != Unknown());
    println(horizontal(pos));
}
```

### Evaluating with match

In expression position, each `match` arm's braces contain a single expression with no trailing semicolon, and arms may be separated by commas. Every arm must produce the same non-`void` type, and the compiler checks all arms including those unreachable at runtime. The scrutinee evaluates once, only the matched arm runs, and pattern bindings are scoped to that arm.

```gordon
enum Span { Empty, Width(i64) }

pure fn width(s: Span) -> i64 {
    return match s {
        Width(n) => { n },
        else => { 0 }
    };
}
```

A statement starting with `match` still executes statement blocks in its arms. Value-form `match` works directly in `let`, `return`, call arguments, quantifiers, and contracts. To select an array on the left-hand side of an indexed assignment, parenthesize it: `(match s { ... })[i] = value;`. Expression `match` inside pure functions and contracts obeys the same [purity restrictions](#pure-functions). See the [interval length example](../examples/proofs/interval.gd) for using `ensures match result` to specify each return case.

### Unpacking Variants

Use `if let` when you only care about one variant, and `let … else` to keep the happy path flat. Both evaluate the scrutinee once.

```gordon
enum Read { Item(i64, i64), End }

fn report(item: Read) {
    if let Item(value, _) = item {
        println(value);
    } else {
        println("end");
    }
}

fn next_position(item: Read) -> i64 {
    let Item(_, after) = item else { return -1; };
    return after;
}
```

- Bindings in `if let` are scoped to the matching branch. `else` is optional, and `else if let` chains are supported; subsequent scrutinees are evaluated only when earlier patterns fail.
- Bindings in `let … else { … };` remain visible for the rest of the enclosing block. The `else` block must diverge—via `return`, loop `break`/`continue`, `panic`, `exit`, or an infinite `while true` with no exit—otherwise compilation fails. Payload-less variants require parentheses here (`let End() = item else { return; };`), whereas `let end = item;` binds the whole enum value.
- `while let Item(value, after) = read_at(data, i) { … }` re-evaluates the scrutinee before every iteration and exits on mismatch; side effects from the final failing call remain visible. `continue` jumps back to the loop header. Loop invariants and `decreases` clauses are checked before evaluating the scrutinee and may reference only names visible before the loop header.
- All three forms are statements supporting single-level variant patterns. Both `match` and these forms accept multiple `_` wildcards to ignore payload fields without introducing bindings or shadowing outer variables. Bound names must be unique and cannot shadow visible locals. Writing an explicit `else` when matching a single-variant enum is an unreachable-branch compile error.

A [complete example](../examples/proofs/bindings.gd) uses all three constructs to find the first nonzero element of a vector, proving that all earlier entries are zero on success and the entire vector is zero on failure:

```sh
bin/gordon verify examples/proofs/bindings.gd --total
bin/gordon run examples/proofs/bindings.gd
```

## Generics

Generic declarations place type parameters in square brackets after the name. At call sites, the compiler infers type arguments from value arguments and any known expected result type. Below, `T` resolves to `i64` in the first call and `str` in the second.

```gordon
fn choose[T](first: bool, a: T, b: T) -> T {
    if first {
        return a;
    }
    return b;
}

fn main() {
    println(choose(true, 42, 0));
    println(choose[str](false, "left", "right"));
}
```

`choose(true, 42, 0)` and `choose[i64](true, 42, 0)` refer to the same monomorphized instance. `choose(true, 42, "no")` is a type error because both `T` positions must match.

Functions, structs, and enums may declare multiple type parameters. `Pair("apples", 12)` infers `Pair[str, i64]`, and passing it to `Some` lets a function accepting `Maybe[Pair[A, B]]` infer `A` and `B`. Pattern matching takes its types from the matched enum value, so arms write `Some(value)` and `None`.

When an expected type is known, payload-less generic variants like `None()` and zero-argument generic functions like `empty()` need no explicit type arguments:

```gordon
enum Maybe[T] { Some(T), None }

fn empty[T]() -> Maybe[T] {
    return None();
}

fn main() {
    let saved: Maybe[str] = empty();
    let n = if true { Some(42) } else { None() };
    println(match n { Some(x) => { x }, None => { 0 } });
}
```

- Type annotations on `let`/`var`, assignment targets, function return types, and resolved parameter types all supply expected-type context. `if` and `match` propagate outer context into every result branch. Context guides inference without coercing types (`let n: Maybe[i64] = Some(true);` is still an error).
- Sibling arguments in the same call constrain one another: for `value_or[T](v: Maybe[T], fallback: T) -> T`, `value_or(None(), 42)` infers `T = i64` from `42`. When the return type determines only a subset of type parameters, arguments can supply the rest.
- Field access propagates expected types to the struct's type parameters: given `struct Box[T] { v: T }`, `let n: Maybe[i64] = Box(None()).v;` infers `None()` as `Maybe[i64]`. Type parameters used only by other fields still need enough information to resolve.
- Branches of `if` and `match` unify with one another. Above, `Some(42)` determines that `None()` has type `Maybe[i64]`. Given `enum Reply[T, E] { Ok(T), Err(E) }`, `if ready { Ok(1) } else { Err("busy") }` infers `Reply[i64, str]` by combining both branches.
- Arithmetic, bitwise, rotation, and byte/bit reordering operations unify operand and result types. The three bit-counting built-ins always return `i64`, so their result context does not constrain their input type. Comparisons constrain both sides against each other (`None() == Some(1)`), while their `bool` result does not constrain operand types. Arguments to `checked_*` and `*_fits` must match in type. Type checking preserves left-to-right runtime evaluation and branch short-circuiting.
- Inference uses only the current expression and its surrounding context. `let n = None();` and `None() == None()` remain ambiguous—add an annotation (`let n: Maybe[i64] = None();`) or explicit type arguments (`None[i64]()`). Subsequent statements, generic function bodies, and `fold_left` step expressions are not used to backfill missing types.

The [cross-file generics project](../examples/generics) combines all three declaration forms with `demo::Maybe[demo::Pair[str, i64]]`. Run from the repository root:

```sh
(cd examples/generics && ../../bin/gordon run --locked)
bin/gordon verify examples/generics --function 'demo::flip[str,i64]' --total
```

- `Pair[str, i64]` and `Pair[i64, str]` are distinct types. At call sites, either omit the bracketed type list entirely or supply every type argument. Type annotations must always include all type arguments. Type parameters accept types only—not values or `void`.
- Even uninstantiated templates are checked for unknown type names, duplicate type parameter, parameter, or field names within a list, and type/value argument counts on function, constructor, and built-in calls (`len()` fails immediately, whereas `len(x)` checks at instantiation time whether `x`'s concrete type supports `len`).
- Concrete operations on type parameters, return values, and contracts are checked when an instantiation is used (a template using `a == b` works for `str` or `Point` and fails for `buf`). Declaring a template does not automatically verify all possible instantiations.
- Each unique declaration and concrete type-argument combination is monomorphized once per compilation batch, with zero runtime type metadata. Concrete instances may recurse on themselves. Polymorphic recursion that keeps nesting fresh types (such as `f[T]` calling `f[Box[T]]`) errors once expansion depth exceeds 64; this limit counts only template-introduced expansion dependencies, not nested type arguments written directly in source. A single expanded name is capped at 65,535 bytes.
- `gordon doc` displays generic templates. `gordon verify` proves only the concrete instances listed in its report: `--function demo::value_or` checks all concrete instances in the program, while selecting one instance uses its unspaced concrete name quoted against shell expansion (`'demo::flip[str,i64]'`). Array write permissions, arena rules, and verifier type restrictions apply to monomorphized functions as usual.

## Memory Management Without GC

Gordon has no garbage collector. Scalars are copied by value; strings, arrays, and structs are passed by reference. To bound how long a batch of temporary allocations lives, wrap the work in an `arena` block. Leaving the block reclaims all allocations made inside it, including objects allocated by called functions.

On the native Linux x86-64 backend, the compiler stack-allocates small non-escaping structs, enums, and known-length small arrays, and reclaims non-escaping temporaries at each loop iteration boundary or function return. Other allocations survive until the enclosing `arena` exits, or at latest until process exit. Explicit `arena` blocks are still recommended whenever you want a guaranteed memory bound.

```gordon
fn main() {
    var bytes = 0;
    for i in 0..1000 {
        arena {
            let line = concat("item ", str_int(i));
            bytes = bytes + len(line);
        }
    }
    println(bytes);
}
```

Inside an `arena`, you may assign scalars to outer variables and mutate integer or float elements of outer arrays. The compiler rejects returning references from the block, assigning references to outer variables, or calling functions that may store references into globals. The escape analysis is conservative and may reject references that happen to originate from longer-lived objects. Normal exit, `break`, `continue`, and `return` all reclaim the exited arena(s). See the [native runtime](runtime.md) for details.

## Contracts

```gordon
fn successor(x: i64) -> i64
    requires x < 9223372036854775807;
    ensures result > x;
{
    return x + 1;
}
```

`requires` constrains caller arguments, `ensures` constrains every normal return, and `result` names the return value in postconditions. Contracts may use [pure functions](#pure-functions), `len`, `i64`/`u64` bit reinterpretation, `checked_*` and `*_fits` arithmetic, `sqrt`, `to_i64`, `to_f64`, `f64_bits`, and `f64_from_bits`, plus `old`, quantifiers, and `permutation` as described below. `assert` checks intermediate facts inside function bodies.

Prefix `requires`, `ensures`, or `invariant` with `ghost` when a clause is meant strictly for static verification. For example, [`vec_clone`](../std/src/vec.gd) writes `ghost ensures forall(k in 0..len(values), result[k] == values[k]);`. Ghost clauses are type-checked normally and must be proved by `gordon verify`, but ordinary builds do not execute them—and using `old` exclusively inside `ghost` clauses allocates no runtime snapshot. Inside function bodies, `ghost let total = a + b;` binds a proof-only value and `ghost assert(a + b == total);` asserts a proof-only invariant; ghost bindings may appear only inside proof expressions. Keep non-ghost `requires` clauses whenever unverified callers must be guarded at runtime. See [proof-only contracts](verification.md#proof-only-contracts).

`forall(i in lo..hi, cond)` tests whether `cond` holds for every index in the half-open signed range `[lo, hi)`; `exists` tests whether at least one index satisfies it. Both endpoints evaluate once left to right. On empty or reversed ranges (`lo >= hi`), `forall` is `true` and `exists` is `false`. At runtime, evaluation stops at the first decisive index. The bound variable is scoped to `cond` and cannot be named `result`. Quantifiers may be nested and used outside contracts subject to the same call restrictions; see [finding the first negative element](../examples/proofs/quantified.gd).

`count_if(i in lo..hi, cond)` counts indices in `[lo, hi)` where `cond` is true, returning `i64` (`0` for empty ranges). It visits every index in the range while short-circuiting `&&` and `||` inside `cond`. Counts wrap modulo 2⁶⁴, so matching every index in `[I64_MIN, I64_MAX)` yields −1. The example below evaluates to `2`:

```gordon
let text_bytes = "a\nb\n";
let lines = count_if(i in 0..len(text_bytes), text_bytes[i] == '\n');
```

### Sequential Folding

`fold_left(i in lo..hi, acc = seed, step)` starts with `seed` and evaluates `step` for each index in order, passing each step's result as the next `acc`. `lo`, `hi`, and `seed` evaluate once left to right; if `lo >= hi`, the result is `seed`. Range bounds and the index have type `i64`. `seed` determines the accumulator type—`i64`, `u64`, `f64`, or `bool`—and both `step` and the overall expression have that type. Floating-point folds round sequentially in index order. Boolean folds evaluate every index (use `exists` or `forall` for short-circuiting). The index and accumulator are read-only bindings scoped to `step`; they cannot repeat, shadow visible locals, or be named `result`. Call restrictions match quantifiers.

```gordon
let digits = "123";
let value = fold_left(k in 0..len(digits), n = 0, n * 10 + (digits[k] - '0'));
assert(value == 123);

let bytes = "\x80\x01";
let word = fold_left(i in 0..len(bytes), n = 0u64, (n << 8u64) | u64(bytes[i]));
assert(word == 32769u64);
```

These expressions may be nested freely at runtime. Static verification supports `count_if` inside a single-level `forall` or `exists` condition (both the count range and condition may reference the outer index), but does not support nesting `count_if` inside deeper quantifier conditions, `count_if` conditions, or `fold_left` steps, nor nesting `fold_left` inside those conditions or steps. For runnable proofs, see [exact line counting](../examples/proofs/line_count.gd) and [seeded summation](../examples/proofs/sum.gd).

A function may declare at most one `modifies` clause listing writable parameters separated by commas, e.g. `modifies a, b;`. Each name may appear once. Writable parameters may be `buf`, `vec32`, `vec`, `vecf`, or a non-nested struct containing direct array fields alongside integer, float, boolean, or string fields.

In postconditions and loop invariants, `old(a)[i]` reads element `i` from the entry-time snapshot of `a`, evaluating `i` at check time—for example, `old(s).size[0]` in the [stack example](../examples/proofs/stack.gd). Ordinary builds check at entry that all arrays reachable from writable parameters are distinct from one another and unaliased with any other parameter or its direct fields; static verification also enforces write permissions. Functions with `modifies` may still return values, and postconditions may relate `result`, mutated arrays, and entry snapshots. Declaring `modifies` does not imply that untouched elements stay unchanged—state any required framing explicitly:

```gordon
fn clear_first(a: vec)
    requires len(a) > 0;
    modifies a;
    ensures a[0] == 0;
    ensures forall(i in 1..len(a), a[i] == old(a)[i]);
{
    a[0] = 0;
}
```

When mutating two arrays, `old(a)` and `old(b)` refer to their respective entry-time snapshots; see [prefix swap](../examples/proofs/swap_prefix.gd).

Both `while` and `for` accept multiple `invariant` clauses and one `decreases` clause. Invariants are checked before the first condition test and on every back-edge to the loop header. The `decreases` measure must be non-negative on body entry and strictly smaller on every normal back-edge or `continue` (`break` and `return` have no back-edge).

A `for` loop's index variable enters scope after both bounds are evaluated. In header contracts, it represents the next index to process; inside the body, it is the current iteration's immutable index. After finishing a non-empty range normally, the final invariant check sees the right endpoint `hi`; on an empty range, the invariant is checked once at `lo`. This lets invariants describe "the prefix processed so far" directly:

```gordon
var count = 0;
for i in 0..len(data)
    invariant count >= 0 && count <= i;
{
    if data[i] == '\n' {
        count = count + 1;
    }
}
```

`for` loops terminate automatically by advancing through the range and do not require `decreases`, though an explicit `decreases` clause is checked by both compiler and verifier if written.

A function's `decreases` clause is evaluated once at entry and must yield a non-negative `i64`. In [direct recursion](../examples/proofs/recursion.gd) or [mutual recursion](../examples/proofs/mutual.gd), whenever both caller and callee declare `decreases` and a call path leads from the callee back to the caller, the callee's entry measure must be strictly less than the caller's entry measure. Ordinary builds skip edge checks for functions without `decreases` while still checking non-negativity on those that have one; static verification requires every function in a recursive cycle to declare `decreases`. One-way calls between distinct cycles are not compared.

Ordinary builds retain runtime contract checks, which can turn a linear loop with a prefix invariant into O(n²) work. Use `gordon verify -o FILE --erase-contracts` to strip pure contracts after proving them; see the [verification guide](verification.md).

The proof-only predicate [`permutation(a, b)`](verification.md#element-multiplicity) states that two arrays of the same type contain the same elements with identical multiplicities. It is valid only in `ghost` contracts and cannot appear inside quantifiers. Float arrays are compared by stored bit patterns.

## Built-in Functions

| Call | Observable Behavior |
| --- | --- |
| `print(x)`, `println(x)` | Writes an `i64`, `u64`, `f64`, `bool`, or `str` to stdout; `println` appends LF |
| `eprint(x)`, `eprintln(x)` | Same as above, writing to stderr |
| `assert(ok)`, `panic(message)`, `exit(code)` | Failed `assert` and `panic` exit with status 101; `exit` terminates with `code` |
| `argc()`, `arg(i)` | Argument count includes the program itself; `arg(0)` is the invocation path argument |
| `monotonic_ns()` | Returns a monotonic clock reading in `i64` nanoseconds. Subtract two readings for elapsed time; consecutive calls may return equal values. Not for wall-clock dates or proofs |
| `read_file(path)`, `read_stdin()` | Reads to EOF and returns the complete `str` |
| `write_file(path, data)`, `write_exe(path, data)` | `write_file` writes directly; `write_exe` creates an executable temporary file and replaces the target. On WASI Preview 1 `write_exe` fails; on Windows replacing a running executable may be blocked by OS locks |
| `same_file(a, b)` | Returns `true` if both paths refer to the same file, `false` if they differ or metadata cannot be read |
| `buf(n)`, `vec32(n)`, `vec(n)`, `vecf(n)`, `len(data)` | Allocates a container or returns the length of a string, buffer, or vector |
| `text(data, n)` | Copies the first `n` bytes of a buffer into an immutable `str` |
| `slice(s, lo, hi)`, `concat(a, b)` | Copies the half-open slice `[lo, hi)` or concatenates two strings |
| `i64(x)`, `u64(n)` | Bit-pattern reinterpretation between `u64` and `i64` |
| [Bit counting and reordering](#bit-counting-and-reordering) | Counts set/zero bits, swaps bytes, reverses bits, and rotates |
| `to_f64(n)`, `to_i64(x)`, `sqrt(x)` | Converts `i64` to `f64`, truncates `f64` to `i64`, and computes square root |
| `f64_bits(x)`, `f64_from_bits(n)` | Bitwise conversion between `f64` and `i64` |
| `str_float(x)`, `parse_float(s)` | Formats the shortest decimal representation that round-trips back to the same finite `f64`. `parse_float` accepts an optional sign, decimal integer/float, `inf`, or `nan` with no whitespace; invalid or overflowing decimal input aborts |
| `str_uint(n)`, `parse_uint(s)` | Formats or strictly parses `u64` in decimal. Allows an optional `+` and at least one ASCII digit; `-`, whitespace, separators, and overflow abort. Use [`std::parse_u64`](stdlib.md#integers) for recoverable error handling |
| `str_int(n)`, `parse_int(s)` | Formats or strictly parses `i64` in decimal. Allows an optional `-` and at least one digit; bad format or overflow aborts. Prefer `int_parse` from the standard library for user input |

Runtime traps print a diagnostic to stderr and exit with status 101. Compiler `path:line:col` locations are 1-based with columns counted in UTF-8 bytes; the LSP server converts positions to UTF-16 code units for editors.
