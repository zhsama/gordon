# Catching Common Mistakes with gordon lint

`gordon lint` reports patterns that the compiler allows but are likely unintentional. It never executes programs, modifies source files, or updates lockfiles. `gordon build` and `gordon check` continue to apply their normal rules.

The [VS Code extension](editor.md#diagnostics-and-indexing-scope) runs the same rules live on open files. Setting `"gordon.lint": "unused"` also checks unread local bindings.

## Quick Example

Save the function below as `score.gd`:

```gordon
fn add_point(score: i64) -> i64 {
    var total = score;
    total = total;
    return total;
}
```

Running `gordon lint score.gd` produces:

```text
/home/me/score.gd:3:5: warning[self-assignment]: Assigning 'total' to itself changes nothing. Check the right-hand side.
```

`3:5` is line 3, column 5. The right-hand side is still `total`, so the score never changes. Changing that line to `total = total + 1;` and re-running prints `No warnings.`.

## Selecting Code to Lint

| Command | Scope |
| --- | --- |
| `gordon lint one.gd two.gd` | Pass the listed files together to the compiler; files may call each other |
| `gordon lint` | Search upward from the current directory for a project and lint its `src/` |
| `gordon lint my_app --locked` | Lint the project at the given directory, requiring an existing, up-to-date `gordon.lock` |
| `gordon lint --workspace` | Lint each [workspace](workspaces.md) member sequentially in manifest order |
| `gordon lint --package hello` | Lint only the member named `hello`; `--package` may be repeated |

In project mode, dependencies must still type-check, but warnings are reported only for the target package. If a dependency is also selected as a workspace member, its warnings are reported when its turn runs. `tests/` and `benches/` are not linted by default; to lint a test file, pass it explicitly along with all source files it depends on.

At a virtual workspace root, specify `--workspace` or `--package` without mixing in file or project paths. `--locked` applies only to projects and workspaces. If a lockfile is missing or stale, verify the dependency changes and refresh it with `gordon lock` (or `gordon lock --workspace`).

## Checks

| Warning | Trigger | Guidance |
| --- | --- | --- |
| `self-assignment` | Assigning a variable directly to itself, such as `x = x;` | Check whether the right-hand side names the wrong variable or omits an operation |
| `duplicate-condition` | Repeating a condition in an `if` / `else if` chain that an earlier branch already proved false | Check comparison operators and variables; the warning points to the earlier check |
| `identical-branches` | Both branches contain only a `return` with the same expression | Verify whether the two results were meant to differ |
| `discarded-result` | Ignoring the return value of `len`, `argc`, `i64`, `u64`, `add_fits`, `sub_fits`, or `mul_fits` when argument evaluation has no side effects or failure risk | Use the result in a calculation, condition, or output, or remove the redundant call |
| `unreachable` | A statement in the same block can never execute | Check the placement of `return`, `break`, `continue`, `exit`, or `panic` |
| `unused-binding` | With `--unused`, flags a local `let` or `var` that is never read | Verify whether the value was meant to be used; side-effecting initializers may still need to be kept even when the binding is unused |

To keep false positives low, branch comparisons consider only literals, variables, field accesses, basic operators (excluding division and remainder), `if` expressions whose parts are all safe, and the built-ins above when their arguments are equally safe. Comparisons are structural (ignoring redundant parentheses) and do not prove algebraic equivalence. Integers are compared by both type and value: `0xffu64` matches `255u64`, while `255` and `255u64` have different types.

A potentially state-changing call or unanalyzable condition resets tracking for subsequent branches. Because indexing can trap out of bounds, `a[i] = a[i];` is not flagged. `len(read_stdin());` reads input and `i64(x / y);` can divide by zero, so neither call triggers a warning.

Unreachable code is reported only for the first statement in each unreachable run. The check accounts for `if` statements where both branches exit, `match` statements where all arms exit, and `arena` blocks, without trying to prove whether loops definitely execute or never terminate. `--unused` ignores parameters, loop indices, match bindings, and names starting with `_`. A variable that is assigned without ever being read counts as unused; reads inside loop contracts count as uses.

## Scripting and CI

```sh
gordon lint --locked --deny-warnings
gordon lint --workspace --json --deny-warnings > lint.json
```

Warnings exit 0 by default. `--deny-warnings` exits 1 after collecting all warnings. CLI argument errors exit 2. Project resolution or compilation failures exit non-zero, write errors to stderr, and emit no partial report.

Plain-text warnings are written to stderr. `--json` writes a single JSON object to stdout even when linting multiple workspace members (workspace progress remains on stderr). When there are no warnings, it emits `{"version": 1, "warnings": []}`. Each warning object includes `code`, `message`, `function`, `file` (absolute path), `line`, and `column`. Lines and columns are 1-based, with columns counted in UTF-8 bytes matching the compiler.

Each input group runs `gordonc --dump-ir --lib` once, operating directly on the compiler's type-checked structure and source locations. Standalone functions can be linted without `main`; run `gordon check` to validate executable entry points. Having no warnings does not guarantee correctness—use [tests](packages.md) and [contract verification](verification.md) to verify program behavior.
