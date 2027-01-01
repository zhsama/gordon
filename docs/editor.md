# Editor Support

Unpack a [host release archive](distribution.md) or build `bin/gordon` and `bin/gordonc` from source, and ensure Python 3.11 or newer is installed. On Windows, the executables are `bin\gordon.exe` and `bin\gordonc.exe`. From the repository root, add `bin/` to `PATH` so editors launched from that terminal find the toolchain:

```sh
export PATH="$PWD/bin:$PATH"
gordon lsp --help
```

`gordon lsp` exchanges LSP messages over stdin and stdout and waits for an editor client to connect. Any LSP-capable editor can launch it with `["gordon", "lsp"]` for `.gd` files using language ID `gordon`.

On Linux, you can also [debug native binaries with GDB](debugging.md) using embedded source line numbers and function names.

## VS Code

The extension requires VS Code 1.91 or newer. With Node.js 22+ and npm, [package and install the local extension](https://code.visualstudio.com/api/working-with-extensions/publishing-extension#packaging-extensions) from the repository root:

```sh
cd editors/vscode
npm ci --ignore-scripts
npx --yes @vscode/vsce@4.1.1 package --allow-missing-repository --skip-license --out gordon.vsix
code --install-extension ./gordon.vsix
```

If you previously installed the legacy `gordan.gordan` extension, uninstall it first to avoid `.gd` file-association conflicts. The extension reads only `gordon.path` and `gordon.lint`; it does not inherit legacy `gordan.*` settings or silently invoke an old `gordan` executable.

When developing the extension, after running `npm ci` above you can execute `node tests/test_editor.js` from the repository root. It launches VS Code with an isolated profile and exercises commands, diagnostic locations, semantic highlighting, and cross-file navigation in temporary workspaces. This requires a graphical display, the `code` CLI, and Z3.

Open a `.gd` file in a trusted local workspace; the bottom-right status bar should show **Gordon**. Use F12 for Go to Definition, Shift+F12 for Find All References, and F2 for Rename Symbol. Type `[` for type-argument signature help, `(` or `,` for call-argument signature help, and run **Format Document** to apply `gordon fmt` formatting.

Try inlay hints and cross-file symbol search with [examples/names](../examples/names): open that directory as a workspace, then open [src/main.gd](../examples/names/src/main.gd).

1. In `let paper = Point(7, 4);`, `: metric::Point` appears inline after `paper`. The hint is rendered only in the editor and is never written to the file. If hints do not appear, check that [`editor.inlayHints.enabled`](https://github.com/microsoft/vscode/blob/1.91.0/src/vs/editor/common/config/editorOptions.ts#L2783-L2793) is set to `"on"`.
2. Press [Ctrl+T](https://github.com/microsoft/vscode/blob/1.91.0/src/vs/workbench/contrib/search/browser/searchActionsSymbol.ts#L20-L29) and search for `Point` to see definitions from both libraries. Type `metric::Point` to narrow the list and press Enter to jump to the declaration.

If VS Code launched from the desktop cannot find `gordon`, set the absolute executable path in **User Settings** and run **Developer: Reload Window**. Do not append `lsp` to the path:

```json
{
  "gordon.path": "/absolute/path/to/gordon/bin/gordon"
}
```

If you also use Godot, add `"files.associations": { "*.gd": "gordon" }` to your Gordon project's workspace settings to avoid colliding with GDScript.

### Verification, Build, and Test

Press Ctrl+Shift+P and type `Gordon`. The commands below run in the VS Code task terminal using the same `gordon.path` as the language server. Saving files does not trigger tasks.

| Command | Scope |
| --- | --- |
| **Gordon: Verify File** | Verifies only the current `.gd` file. Use project verification if the file references definitions from other files. |
| **Gordon: Verify Current Function** | Uses `--function` to verify the function containing the cursor and all functions it calls directly or indirectly. Generic functions check every concrete instantiation in the current compilation unit. Files under a project's `src/` load the full project and dependencies; other files load standalone. |
| **Gordon: Verify Project** | Verifies all functions in the project's root package and any dependency functions they call directly or indirectly. To verify unused dependency functions as well, run `gordon verify --all` in a terminal. |
| **Gordon: Build Project** | Runs `gordon build` to build an executable or type-check a library. |
| **Gordon: Test Project** | Runs `gordon test` to compile and execute the project's `test_` tests. |

Project commands search upward from the active file for the nearest `gordon.toml` (to support legacy project migration, the extension also watches and recognizes legacy `gordan.toml`/`gordan.lock` to refresh diagnostics and prompt for saving), stopping at the file's workspace folder. When no file is open, commands target the workspace folder itself, prompting to choose one in multi-root workspaces. Tasks read from disk and prompt you to save if the target file or any project source, manifest, or lockfile is unsaved. Save local dependencies outside the project as well.

Verification requires Z3. Open `examples/proofs/counterexamples.gd`, place the cursor inside `overflow`, run **Gordon: Verify Current Function**, and click the error in the **Problems** panel to jump to the counterexample. Built-in extension tasks parse raw `gordon` output directly and convert CLI UTF-8 byte columns to editor UTF-16 positions, preventing column drift when long non-ASCII paths wrap in the terminal or lines contain multibyte characters. You can also write custom `"type": "gordon"` tasks in `.vscode/tasks.json` (which reuse `gordon.path` and the same diagnostic positioning without setting `"problemMatcher": "$gordon"`); plain `shell`/`process` tasks using `"problemMatcher": "$gordon"` still match terminal output using CLI UTF-8 byte columns. When you need `--total`, `--allow-io`, `--locked`, or `-o`, use a custom task or run from a terminal as described in the [verification guide](verification.md). When a `"type": "gordon"` task is canceled, the extension signals the task's process group (`Ctrl+C` in the terminal sends `SIGINT`; closing the task sends `SIGTERM` and escalates to `SIGKILL` if it does not exit). However, if a custom `gordon.path` invokes a third-party wrapper script whose grandchild process both ignores termination signals and closes all standard streams (stdin/stdout/stderr), the task close event fires as soon as the parent exits, and the extension can no longer deliver `SIGKILL` to that detached grandchild—you must terminate it manually.

## Neovim 0.11 and Later

Add the configuration below to `init.lua`. It uses Neovim's built-in [filetype detection](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lua.txt#L2475) and [LSP client](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L793) with no additional plugins, associating all `.gd` files with Gordon.

```lua
vim.filetype.add({ extension = { gd = "gordon" } })
vim.lsp.config("gordon", {
  cmd = { "gordon", "lsp" },
  filetypes = { "gordon" },
  root_markers = { "gordon.toml", ".git" },
})
vim.lsp.enable("gordon")
```

After opening a file, run `:checkhealth vim.lsp` to verify the connection. Press `K` for hover, `Ctrl-X` then `Ctrl-O` in insert mode for completion, `:lua vim.lsp.buf.definition()` for Go to Definition, and `:lua vim.lsp.buf.format()` to format.

Run `:lua vim.lsp.inlay_hint.enable(true, { bufnr = 0 })` to [enable inlay hints](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L1797-L1810) for the current buffer. Search [workspace symbols](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L1603-L1612) with `:lua vim.lsp.buf.workspace_symbol("Point")` and open results with `:copen`.

## Semantic Highlighting

Open the [generics example](../examples/generics/src/main.gd). In `demo::Pair[str, i64]`, `demo` is a namespace, `Pair` is a struct, and `str` and `i64` are built-in types. Struct and enum-variant constructors (`Pair`, `Some`) are also distinguished from functions (`flip`). In VS Code, colors come from the active theme; if categories look the same, check them with **Developer: Inspect Editor Tokens and Scopes** or verify [`editor.semanticHighlighting.enabled`](https://code.visualstudio.com/api/language-extensions/semantic-highlight-guide#enablement-of-semantic-highlighting).

The server supports [LSP 3.18 semantic tokens](https://github.com/microsoft/language-server-protocol/blob/gh-pages/_specifications/lsp/3.18/language/semanticTokens.md) for both full-document and range requests (`textDocument/semanticTokens/full`, `textDocument/semanticTokens/range`). Both resolve names against current unsaved source buffers, tagging declarations with `declaration` and tagging parameters, constants, fields, and read-only bindings introduced by `let`, loops, pattern matches, and quantifiers with `readonly`. A read-only binding may still refer to a mutable array.

Comments, literals, control-flow keywords, and unresolved names fall back to TextMate grammar highlighting. VS Code still provides TextMate highlighting when semantic highlighting is disabled or the language server is not running.

In `let mask: u64 = 0xffu64;`, `u64` after the colon is tagged as a built-in type and `0xffu64` as a number. In `let bits = i64(mask);`, `i64` is a built-in conversion function; hover displays its signature and `bits` receives the hint `: i64`. The reverse conversion is `u64(bits)`; both preserve the underlying 64 bits.

[`extern "C" fn`](extern.md) supports signature help, completion, hover, and Go to Definition to the Gordon declaration. The language server does not rename external C functions so it cannot break linkage with C implementations.

## File-Local Imports

Create `width.gd` under [examples/names/src](../examples/names/src), placing `use` declarations before all definitions. Typing `use metric::` completes visible qualified names.

```gd
use metric::Point;
use metric::x as distance;

fn width() -> i64 {
    let p = Point(7, 4);
    return distance(p);
}
```

Pressing F12 on `distance` jumps to `metric::x`; hover and signature help also show the original name. Typing `p.` completes fields. Find References finds imports, short names, and qualified names together, and Call Hierarchy groups calls using either form under the same function. Aliases apply only to the current file and update live as unsaved imports are edited. Only `use` and `as` inside import statements are highlighted as keywords; `fn use()` and `fn as()` remain regular functions.

When pressing F2, cursor position determines rename scope:

- Renaming `distance` updates only the file-local alias and its references in that file. Renaming `Point` in `Point(7, 4)` to `PaperPoint` updates the import to `use metric::Point as PaperPoint;`. Same-named fields are unaffected.
- Renaming the original declaration or the qualified name inside `use` updates [cross-package references](#cross-package-references-and-rename) while preserving each file's local short name. For instance, renaming `metric::Point` to `metric::Position` updates the import above to `use metric::Position as Point;`.

If any file imports a declaration via `use`, renaming that declaration requires a qualified name containing `::`. The server rejects a rename with an explanation if an import is incomplete, the target is ambiguous, or the new name conflicts with a visible top-level declaration, file alias, local binding, or type parameter.

### Quick Fixes for Unresolved Short Names

Delete `use metric::Point;` from the example above, place the cursor on `Point` in `Point(7, 4)`, and press Ctrl+. in VS Code or run `:lua vim.lsp.buf.code_action()` in Neovim. Choosing **Import metric::Point** restores the import at the top of the file; choosing **Replace with metric::Point** rewrites only that occurrence to `metric::Point(7, 4)`.

The server looks up candidates within the current package's and dependencies' [indexing scope](#diagnostics-and-indexing-scope), preferring unsaved buffer contents. Same-named candidates are listed individually by full qualified name so you can pick the right one. If the target is already imported under another alias, or the short name conflicts with a binding in another scope in the file, only single-site replacement is offered. Generic type arguments remain at the call site—for example, `Box[i64]` corresponds to `use model::Box;`.

Clients supporting [LSP 3.18 code action](https://github.com/microsoft/language-server-protocol/blob/gh-pages/_specifications/lsp/3.18/language/codeAction.md) literals can request `quickfix` via `textDocument/codeAction`. The server returns text edits for the current file only; applying them is up to the client. Quick fixes never access the network, add dependencies, edit lockfiles, save files, or run programs.

## Generic Completion and Navigation

Open [examples/generics](../examples/generics) and inspect `demo::flip[str, i64](order)` in [main.gd](../examples/generics/src/main.gd). Hovering the function name displays return type `demo::Pair[i64, str]`. Typing `row.` offers `left: i64` and `right: str`. Functions, structs, and enum variants also infer type arguments from call arguments—for example, `demo::Some(label)` takes its payload type from `label`.

Changing `let note: str = demo::value_or(demo::None(), "no note");` to `let note = demo::value_or(demo::None(), "no note");` still hints `str` on `note`: both parameters share type parameter `T`, which `"no note"` fixes to `str`. Hovering the first argument's constructor displays `demo::None[str]() -> demo::Maybe[str]`.

Within a single expression, type annotations, assignment targets, and function return types can determine part of the type arguments while nested call arguments supply the rest. Branches of `if` and `match` expressions also supply types to one another.

Arithmetic and bitwise results share their operand type, so type hints flow across operator chains including unary `-` and `~`. Both arguments of `checked_*` and `*_fits` constrain each other's types. Comparison operands also constrain each other without propagating the resulting `bool` back to them—for example, in `demo::None() == demo::Some(1)`, `None` resolves as `demo::None[i64]`.

In a standalone `let missing = demo::None();`, later statements cannot fill in the missing type. Write `demo::None[str]()` or annotate `missing` as `demo::Maybe[str]`. When constraints conflict or lack enough information, hover and signature help fall back to the generic declaration.

Renaming `T` on `demo::value_or[T]` in [types.gd](../examples/generics/src/types.gd) modifies only type references inside that function, leaving type parameters in other declarations, same-named variables, and array indices untouched. In `match` arms, write `demo::Some(value)` or `demo::None` directly; the server infers payload types from the matched expression.

### Match Expressions

Create `quantity.gd` under [examples/generics/src](../examples/generics/src) to initialize a variable from a `match` expression:

```gd
fn quantity(m: demo::Maybe[demo::Pair[str, i64]]) -> i64 {
    let row = match m {
        demo::Some(pair) => { pair },
        demo::None => { demo::Pair("", 0) }
    };
    return row.right;
}
```

Both `row` and `pair` receive the hint `demo::Pair[str, i64]`. Typing `row.` completes `left: str` and `right: i64`, as does typing `.` immediately after the closing brace of `match`. Pressing F2 on `pair` renames only that arm's binding and references.

When completing the next pattern, already-matched variants are omitted, including variants written through aliases. You can also replace `demo::None` with `else` to handle all remaining variants in the final arm. Both `match` expressions and statements allow at most one `else` arm; it cannot bind a payload and must cover at least one unmatched variant. Once written, the server stops suggesting additional variants for that `match`.

When arms are missing or duplicated, `else` is unreachable, or arm types conflict, the server omits the inlay hint for the entire expression while still offering field completion on bindings whose types are known. Renaming a variant leaves `else` untouched.

### Enum Conditional Patterns

Create `first.gd` in the same directory to try `if let` branching and `let-else` early returns:

```gd
use demo::Some as Present;

fn first(a: demo::Maybe[demo::Pair[str, i64]], b: demo::Maybe[demo::Pair[str, i64]]) -> i64 {
    if let Present(row) = a {
        return row.right;
    }
    let Present(row) = b else {
        return 0;
    };
    return row.right;
}
```

Both `row` bindings receive the hint `demo::Pair[str, i64]`. Pressing F2 on either renames only that binding and its references. The first `row` is visible only in the matched branch, not in following `else if let` or `else` branches. The second `row` is visible from after `};` until the end of the enclosing block; the `else` branch must exit the current path.

`while let Present(row) = a` introduces `row` only inside the loop body; loop header clauses (`invariant`, `ghost invariant`, and `decreases`) cannot see it. All three conditional pattern forms are statements only. Payloadless variants may be written as `demo::None` in `if let` and `while let`, but must be written as `demo::None()` in `let-else`.

While editing patterns, the server completes variants and imported aliases based on the right-hand side's type. Pressing F12 on `Present` jumps to `demo::Some`. As in `match`, `_` may appear multiple times in payload positions to discard values; each `_` occupies a slot but has no inlay hint, Go to Definition, or rename.

## Call Hierarchy

Place the cursor on a function name at its declaration or a call site. In VS Code, press [Shift+Alt+H](https://github.com/microsoft/vscode/blob/1.91.0/src/vs/workbench/contrib/callHierarchy/browser/callHierarchy.contribution.ts#L163-L239) to open Call Hierarchy and press it again to flip direction. In Neovim, run [`:lua vim.lsp.buf.incoming_calls()`](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L1541-L1551) for callers or `:lua vim.lsp.buf.outgoing_calls()` for callees.

For example, inspecting incoming calls on `demo::value_or` in [main.gd](../examples/generics/src/main.gd) finds `main` and [test_missing_and_zero_are_different](../examples/generics/tests/values.gd), with two calls each. The server groups results by declaration while preserving each call location; explicitly instantiated and type-inferred generic calls group under the same declaration.

The server implements [LSP 3.17 Call Hierarchy](https://github.com/microsoft/language-server-protocol/blob/gh-pages/_specifications/lsp/3.17/language/callHierarchy.md) (`textDocument/prepareCallHierarchy`, `callHierarchy/incomingCalls`, `callHierarchy/outgoingCalls`). It expands one level at a time, prefers unsaved buffer contents, and locates callers using the [cross-package reference scope](#cross-package-references-and-rename). Results include recursive calls, calls inside contracts, and `extern "C"` functions declared in Gordon. Built-in operations, struct and enum constructors, and ambiguously resolved calls are omitted. If edits rename a function or move its declaration, reopen Call Hierarchy from the new location.

## Diagnostics and Indexing Scope

- The server resolves `src/` and local dependencies from the enclosing `gordon.toml`. Checking files under `tests/` or `benches/` also loads the corresponding test or benchmark directory. Files elsewhere are checked standalone.
- While editing, open files are checked using temporary copies of their in-memory contents. The server invokes the compiler in the background and maps diagnostics back to original files and UTF-16 positions. It never runs programs, writes source files, or updates lockfiles.
- VS Code enables [linting](lint.md) by default. `gordon.lint` accepts `on`, `unused`, or `off`. The first two run `gordonc --dump-ir --lib` and display warnings for open files only after type checking succeeds; `unused` additionally checks unread local variables. `off` runs `gordonc --check --lib` and shows compiler errors only. Other clients disable extra lint checks by default; enable them via `"initializationOptions": { "lint": "on" }` (in Neovim: `init_options = { lint = "on" }`).
- Go to Definition, References, Hover, Document Symbols, Completion, and Rename rely on a lightweight lexical index that tracks local scopes and identifies struct fields from type annotations, constructor calls, and function return types. Incomplete syntax or uninferred types may omit some results.
- Inlay hints (`textDocument/inlayHint`) annotate unannotated local `let`, `var`, and names introduced by `for`, `match`, [enum conditional patterns](#enum-conditional-patterns), `forall`, `exists`, `count_if`, and `fold_left` within the requested range. Hints are omitted when a type is written explicitly or the index cannot determine it. Compiler diagnostics remain authoritative for type checking.
- After typing `ghost ` in a statement position inside a regular function, completion suggests `let` and `assert`; in a loop header it suggests `invariant`. Hover displays the type of a `ghost let` binding. After declaration, that name is suggested only inside `ghost let` initializers, `ghost assert`, and `ghost invariant` expressions in the current block and its sub-blocks—ordinary `assert` and `decreases` cannot read it.
- In `let total = fold_left(i in 0..4, acc = 0, acc + i);`, `total`, `i`, and `acc` each receive the hint `i64`. `i` and `acc` are visible only in the final expression, so renaming them does not touch same-named references in the bounds or initial value.
- Workspace symbol search (`workspace/symbol`) matches name substrings case-insensitively across top-level declarations, struct fields, and enum variants. On each request, the server reads `src/`, `tests/`, and `benches/` of the workspace root package or [virtual workspace members](workspaces.md), plus `src/` of local dependencies. Without a root manifest, it searches from open `.gd` files and their enclosing packages rather than scanning the entire workspace tree. Both search and hints prefer unsaved contents of open buffers.

## Cross-Package References and Rename

Before renaming public symbols in a shared library, open the [virtual workspace root](workspaces.md) or add each consumer package directory to the workspace. The server traces references along path dependencies starting from workspace root packages, listed workspace members, and packages owning open files; it does not scan sibling directories for other callers.

For top-level names and struct fields declared in `src/`, queries started from the library definition, an application call site, a test, or a benchmark share the same scope. The server inspects the defining package and every package that depends on it directly or transitively (including intermediate libraries) across their `src/`, `tests/`, and `benches/` directories, even when files are closed. Each package is resolved independently, and tests and benchmarks are resolved separately—a helper declared only in tests does not affect a same-named function in benchmarks.

Preview changes after pressing F2. The server rejects the entire rename if any manifest or relevant source fails to load, if there are lexical errors or mismatched brackets, if a declaration is ambiguous, or if the new name collides with an existing symbol. A reference in shared source that resolves only via a caller-provided definition also blocks rename.

Symbols in ordinary local path libraries can be renamed. [Vendored dependency copies](packages.md) matching `vendor/<package>-<version>/` or `vendor/<package>/` are included in Find References, but any rename that would modify a vendored copy is rejected. The server never updates lockfiles. After saving and checking library edits, run `gordon lock` in affected consumer packages and verify with `--locked`. `gordon lock --workspace` updates lockfiles for all workspace members at once; intermediate libraries not listed as members must be updated separately.
