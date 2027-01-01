# Formatting and API Documentation

## Formatting Source Code

Running `gordon fmt` inside a package recursively formats `.gd` files under `src/`, `tests/`, and `benches/`. You can also pass a package directory or one or more source files. Only explicitly selected files and packages are touched; dependencies are not traversed and `gordon.lock` is not updated.

```sh
gordon fmt
gordon fmt src/main.gd tests/smoke.gd
gordon fmt --check ./examples/stats
gordon fmt - < src/main.gd
```

- Modifies files in place by default. Before writing anything, the formatter checks UTF-8 encoding, lexing, and bracket matching across all inputs; if any input fails, all files remain unchanged. Each file is replaced atomically, with no multi-file transaction.
- `-` and `--stdin` read from stdin and write formatted output to stdout. Stdin cannot be mixed with file paths.
- `--check` verifies formatting without writing files, printing one path per line for each file that needs formatting (or `<stdin>` for stdin). Exits 0 if all inputs are formatted, 1 on formatting differences or processing errors, and 2 on CLI usage errors. Error diagnostics go to stderr.
- The formatter does not type-check or fully parse programs; run `gordon check` separately to validate code.

### Layout Rules

File-header `use` statements remain in their original order, one per line, with a blank line separating the last `use` from the following definition. `::` has no surrounding spaces; `as` has one space on each side. Inline `//` comments inside declarations and the line breaks after them are preserved.

```gordon
use metric::Point;
use screen::Point as Pixel;

fn screen::project(p: Point) -> Pixel {
    return Pixel(p.x, p.y);
}
```

Indentation is four spaces per level. Function and loop contracts appear one per line, indented one level, with the opening `{` aligned with the declaration or loop keyword. Short structs and enums stay on a single line. Parameter lists, indices, struct field lists, and enum variant lists wrap across lines if they contain a line comment or exceed 100 characters overall; type parameter and type argument lists follow the same rule. Function signature length includes the return type, wrapping parameters first when too long. Long expressions and strings have no hard line-width limit.

```gordon
/// Clamp x to the closed interval [0, hi].
fn clamp(x: i64, hi: i64) -> i64
    requires hi >= 0;
    ensures result >= 0 && result <= hi;
{
    if x < 0 {
        return 0;
    } else if x > hi {
        return hi;
    }
    return x;
}
```

Short `if` expressions stay on one line: `return if x < 0 { -x } else { x };`. If keeping the expression inline would exceed 100 characters, or if it contains a line comment, each branch value starts on a new line indented one level; an entire `else if` chain wraps uniformly. Branch values omit trailing semicolons, and field access or indexing attaches directly to the closing brace, such as `if ok { a } else { b }[i]`. Regular `if` statements keep the layout shown above.

Each `match` arm starts on a new line with one space on each side of `=>`. A trailing `else => { ... }` aligns with the other arms. Existing commas on enum variants and match arms are preserved. Range loops format as `for i in 0..n` with no spaces around `..`.

```gordon
enum Reply { Missing, Count(i64) }

fn show(reply: Reply) {
    match reply {
        Missing => {},
        Count(n) => {
            for i in 0..n {
                println(i);
            }
        },
    }
}
```

Arms of `match` expressions also appear one per line. Each arm's braces hold a single expression with no trailing semicolon. Short arms format as `Count(n) => { n }`. If the full line exceeds 100 characters, or the branch value contains a line comment or a nested `match`, the value wraps onto its own line indented one level. Field access and indexing attach directly to the closing brace of `match`.

```gordon
fn count_or_zero(reply: Reply) -> i64 {
    return match reply {
        Missing => { 0 },
        Count(n) => { n }
    };
}
```

`fold_left(i in 0..n, acc = seed, acc + i)` uses the same range spacing, with one space on each side of `=` before the initial value. When wrapped, the range, initial value, and update expression each take their own line.

The formatter preserves the original spelling of comments, literals, and escape sequences, including trailing whitespace in comments. End-of-line comments are preceded by two spaces. Non-empty output uses LF line endings and terminates with a single newline. Output is re-tokenized to verify every token's kind and text; formatting the result again produces no diff.

### Generics

Square brackets for type parameters and type arguments attach directly to the name, with one space after each comma. For calls with explicit type arguments, there is no space between `]` and `(`. Both explicit and [inferred](language.md#generics) forms are preserved. Payloadless variants still take `()`, such as `None[i64]()`. Match arms write only the variant name and bindings. Indexing remains `a[i]`.

```gordon
struct data::Pair[A, B] { left: A, right: B }

enum Maybe[T] { Some(T), None }

/// Select a value based on a condition.
fn choose[T](flag: bool, a: T, b: T) -> T {
    if flag {
        return a;
    }
    return b;
}

fn sample(flag: bool) -> i64 {
    let pair = data::Pair[str, i64]("x", 1);
    let item: Maybe[data::Pair[str, i64]] = Some[data::Pair[str, i64]](pair);
    let empty = None[data::Pair[str, i64]]();
    match choose[Maybe[data::Pair[str, i64]]](flag, item, empty) {
        Some(v) => {
            return v.right;
        }
        None => {
            return 0;
        }
    }
}
```

## Generating Markdown

```sh
gordon doc
gordon doc ./std -o api.md
gordon doc src/main.gd src/math.gd
gordon doc - < src/math.gd
```

`gordon doc` reads the current package's `src/` by default, listing top-level functions, structs, enums, constants, and globals in path order. Explicitly passed files follow command-line order. Functions retain signatures and contracts while omitting implementations. `if` and `match` expressions inside contracts retain all branches. For pure functions, place `///` comments above `pure`; generated signatures keep `pure fn`, such as `pure fn sorted(xs: vec) -> bool`. Generation never compiles or executes source code. Output writes to stdout by default, or to a file with `-o`.

`use` declarations apply only to their file and produce no separate doc entries. Imported names in signatures, contracts, type definitions, and global initializers expand to their fully qualified names—for example, `fn screen::project(p: Point) -> Pixel` in the [file-local imports example](../examples/language/imports.gd) renders as `fn screen::project(p: metric::Point) -> screen::Point`. Same-named fields, strings, and `///` prose stay verbatim.

Each generic declaration appears once (for example, `fn choose[T](flag: bool, a: T, b: T) -> T`). Multiline signatures are reflowed while retaining namespaces and nested type arguments in parameters and return types. Run `gordon doc ./examples/generics` from the repository root to view the API of the [multi-file generics example](../examples/generics).

Consecutive standalone `///` lines immediately above a declaration, struct field, or enum variant form its Markdown body. Use a bare `///` line to separate paragraphs. Blank lines and regular `//` comments break the attachment, and trailing inline `///` comments never attach to the following declaration. Undocumented declarations are still listed.
