# Managing Projects with Gordon

Add the built `bin/` directory to `PATH` and verify `gordon --version` prints `gordon 0.1.0`. The project CLI requires only the Python 3.11+ standard library. The compiler, runtime, and generated binaries have no Python package dependencies.

## Starting with a Program

Run the following commands in the directory where you want to create your project:

```sh
gordon new hello
cd hello
gordon check
gordon run
```

The program prints `Hello, world!`. Edit `src/main.gd` and run `gordon run` again to see changes. If the directory already exists, run `gordon init` inside it instead. Both commands create an executable package by default, accept `--bin` and `--lib`, and accept `--name hello` to specify the package name separately. Existing entry files or manifests block initialization; an existing `.gitignore` is preserved.

Project commands search upward from the current directory for the nearest `gordon.toml`, so running them inside `src/` still builds the entire project. From a parent directory, use `gordon -C hello run`. Place `-C <dir>` before the subcommand; all relative paths and the executed program's working directory resolve from that directory. When repeated, each directory resolves relative to the previous one. `gordon -C hello dev` applies to the entire session.

| Command | Purpose |
| --- | --- |
| `gordon check` | Type-check the package and all of its dependencies |
| `gordon lint` | Check for [common mistakes](lint.md) such as duplicate conditions and unreachable statements without modifying files |
| `gordon build` | Build `target/gordon/hello`. Libraries are distributed as source; building a library type-checks it |
| `gordon build --stats` | Recompile and print emitted function and optimization counts to stderr. Results remain reusable by subsequent normal builds. With the native backend, add `--scalar` to compare against [vectorized execution](vectorization.md) |
| `gordon targets` | List [supported targets and backends](targets.md). For example, `gordon build --target riscv64-linux --backend native` builds for Linux RISC-V |
| `gordon toolchain list` | Show Zig and Z3 installation status; install as needed with [`toolchain install`](toolchain.md) |
| `gordon build --backend llvm --backend-plugin ./generator` | Pass the type-checked AST and LLVM IR to a [backend plugin](backend-plugins.md), then link the result |
| `gordon link app.ll -o app` | Link an intermediate file exported by `gordon build --emit-llvm` into an executable |
| `gordon test --target wasm32-wasip1` | Run project tests on [WASI Preview 1](wasm.md) via Node.js |
| `gordon test --target aarch64-linux --backend native --runner /usr/bin/qemu-aarch64` | Execute cross-target tests with a [runner](targets.md#running-cross-target-programs-with-runners). `run` accepts the same flags |
| `gordon run -- a "b c"` | Build and run the program in the current working directory, passing the two arguments after `--` verbatim and returning the program's exit code |
| `gordon fmt --check` | Check formatting for the package; omit `--check` to format in place |
| `gordon doc -o api.md` | Write declarations and doc comments as Markdown (does not accept `--locked`); see [Formatting and API Documentation](format.md) |
| `gordon verify` | Run the contract verifier; see `gordon verify --help` for options |
| `gordon lsp` | Start the editor language server over stdio |
| `gordon clean` | Remove tool-managed build artifacts and caches while keeping the lockfile and other files |

You can also work without creating a project using `gordon run demo.gd -- arg`, `gordon test demo.gd`, `gordon check demo.gd`, or `gordon build demo.gd -o demo`. Explicit file mode compiles only the specified source files and does not load package dependencies. Single-file `run` and `test` use temporary directories and leave no project cache.

Run `gordon` or `gordon help` to list all commands, `gordon help build` for build options, or `gordon help toolchain install` for subcommand options. Help commands never compile or run project code.

## Continuous Development

Run `gordon dev` in a terminal to start an interactive foreground session. At the `gordon>` prompt, enter commands such as `check`, `run`, or `build`, and re-run them after saving edits. `help` lists commands, `help test` shows test options, and `exit` or Ctrl+D ends the session. Errors return to the prompt so you can fix code and retry.

In scripts, pass one or more commands with `-c`. The example below type-checks the project, builds the executable, and runs it with locked dependencies. Execution stops at the first failing command and returns its exit code.

```sh
gordon dev --timings -c check -c 'build --locked' -c 'run --locked'
```

A session reuses only the CLI parser and loaded Python tool modules. Each command still reads the project, verifies the lockfile, and checks the build cache; no background processes remain after exit. `--timings` prints per-command durations to stderr, including first-time loading of the relevant tool modules but excluding session startup.

Command arguments follow shell-style quoting and whitespace splitting without expanding environment variables, globs, or redirections. Pass arguments with spaces using `run -- "two words"`. With `-c`, stdin stays available to the executed program. Non-interactive environments require explicit `-c` flags; piped stdin is never interpreted as session commands. Start the language server outside a session with `gordon lsp`.

## Adding a Local Library

From inside `hello/` above, create a sibling library and add it as a path dependency:

```sh
gordon new ../numbers --lib
gordon add --path ../numbers
gordon tree
```

`hello/gordon.toml` now looks like this:

```toml
[package]
name = "hello"
version = "0.1.0"

[dependencies]
numbers = { path = "../numbers" }
```

Update `hello/src/main.gd` as follows; `gordon run` prints `42`:

```gordon
fn main() -> i64 {
    println(numbers_answer());
    return 0;
}
```

Add a test in `hello/` so that later dependency upgrades verify whether the library's return value changed:

```sh
mkdir -p tests
cat > tests/answer.gd <<'GD'
fn test_answer() {
    assert(numbers_answer() == 42);
}
GD
gordon test
```

- `src/main.gd` marks an executable package; without it, `src/lib.gd` marks a library. Dependencies must be libraries. Each package recursively collects `.gd` files under `src/`.
- Top-level names in a program share a global namespace. Libraries can declare namespaced types such as `metric::Point` and `pixels::Point`; callers can write qualified names directly or disambiguate them at the top of a file with [`use metric::Point;` and `use pixels::Point as Pixel;`](language.md#names-and-imports). Package and file names do not add automatic prefixes. `use` does not affect the dependency graph or lockfile; see the [same-name types example](../examples/names).
- When maintaining multiple packages together, use [workspaces](workspaces.md) with `--workspace` and `--package` to select members in bulk.
- Package names start with an ASCII letter or underscore, followed by ASCII letters, digits, underscores, or hyphens. Versions consist of three dot-separated non-negative integers without leading zeros (e.g., `1.2.0`). Dependency keys must match the target package name.
- Beyond the fields shown above, manifests can declare [bundled C sources](#locking-and-caching). Dependency paths in a manifest are relative to that manifest. `--path` on the command line resolves relative to the working directory and is stored as a manifest-relative path.
- `gordon add numbers --path ../numbers` additionally checks the package name. `gordon remove numbers` removes a direct dependency. Automatic editing supports the one-entry-per-line format shown above; if a manifest cannot be edited safely, the tool prompts you to edit it manually.
- Dependencies with the same name must resolve to the same directory. A shared library reached through multiple paths is compiled once, and `gordon tree` marks repeated references with `(*)`. Cycles, same-named dependencies pointing to different directories, and duplicate additions produce errors. `gordon metadata` outputs JSON containing the package list, dependency edges, absolute source paths, and artifact directory.

## Standard Library and Local Registry

`gordon add std` copies the toolchain's bundled standard library into the project (making functions such as `int_max(2, 3)` available). Writing `vendor/std-0.1.0/gordon.toml` normalizes the manifest format (adding an empty `[dependencies]` section), so the `std` checksum in `gordon.lock` differs from the digest of the SDK's original `std/` directory even though all `src/*.gd` source files are byte-for-byte identical. To reference a separately maintained standard library checkout, use `gordon add --path ../std`.

To share fixed library versions with other projects, use a plain directory as a local registry. Continuing from `hello/` above, replace the sibling path dependency with a pinned registry copy:

```sh
registry="$PWD/../registry"
(cd ../numbers && gordon publish --registry "$registry")
gordon search num --registry "$registry"
gordon remove numbers
gordon add numbers@0.1.0 --registry "$registry"
gordon add std
gordon run --locked
```

- `publish` stages a source snapshot including transitive dependencies in a temporary directory, type-checks it with the compiler, and writes it to `<registry>/<package>/<version>/`. Republishing the same name and version succeeds only if the snapshot is byte-for-byte identical. Bump the manifest version whenever source, docs, or tests change. `publish` does not run programs or tests.
- `search` performs a case-insensitive substring match on package names; omitting the query lists all versions. Versions of the same package sort numerically in ascending order by major, minor, and patch (for example, `1.2.9` before `1.2.10`). Searching a local directory is completely offline.
- Reading a release verifies its SHA-256 digest, package name, version, dependency boundaries, and lockfile. Because checksums are stored alongside the source in the same registry, they detect corruption but do not authenticate the publisher. Use registries only from trusted sources.
- `add` checks the library source and stores it and its transitive dependencies under `vendor/<package>-<version>/`. Identical copies are reused; an existing directory with different contents is preserved and reported as an error.
- `remove` deletes only the direct dependency entry, leaving vendored directories on disk. Once `gordon tree` confirms an old copy is no longer referenced, delete it manually.

For cross-machine distribution, run `gordon index --registry "$registry" --output ../site` to export a static snapshot. Once hosted, `search`, `add`, targeted `update`, and `install` accept `--registry https://…`. See [Distributing Static Package Repositories](catalog.md) for snapshot creation, hosting requirements, and trust boundaries.

### Selecting and Pinning Versions

When passing `--registry` to `add`, `update`, or `install`, specify an exact version or an explicit `^` or `~` range. Both operators follow [Cargo's version requirement syntax](https://doc.rust-lang.org/cargo/reference/specifying-dependencies.html#version-requirement-syntax). Gordon keeps bare versions exact; every specifier requires all three version components and rejects wildcards, prerelease labels, and build metadata.

| Specifier | Matching versions |
| --- | --- |
| `numbers@1.2.3` | Only `1.2.3` |
| `numbers@^1.2.3` | `>=1.2.3` and `<2.0.0` |
| `numbers@^0.2.3` | `>=0.2.3` and `<0.3.0` |
| `numbers@^0.0.3` | Only `0.0.3`; `^0.0.0` likewise matches only `0.0.0` |
| `numbers@~1.2.3` | `>=1.2.3` and `<1.3.0` |
| `numbers@~0.0.3` | `>=0.0.3` and `<0.1.0` |

For example, when a registry contains `0.1.0`, `0.1.10`, and `0.2.0`, `gordon add 'numbers@^0.1.0' --registry "$registry"` selects and prints `numbers@0.1.10`. The lower bound itself does not need to exist in the registry. Only the highest matching snapshot is checked; if no version matches or the chosen snapshot is corrupt, the command fails without falling back to an older release.

Ranges apply only to the current invocation. `add` and targeted `update` write the selected version's relative path into `gordon.toml` and record the exact version and checksum in `gordon.lock`; neither stores the version range or registry location. Commit the referenced `vendor/` copies alongside `gordon.toml` and `gordon.lock`. Even if newer releases are published later or the registry disappears, `gordon build --locked` builds directly from those copies and aborts on any checksum mismatch.

### Switching a Direct Dependency Version

Still inside `hello/`, bump the sibling `numbers` library to `0.2.0` while keeping its behavior unchanged, publish it, switch to the new version, and verify the tree and tests. You should see `numbers v0.2.0` and `1 passed`.

```sh
(cd ../numbers &&
    sed -i 's/^version = "0\.1\.0"$/version = "0.2.0"/' gordon.toml &&
    gordon publish --registry "$registry")
gordon update 'numbers@^0.2.0' --registry "$registry"
gordon tree --locked
gordon test --locked
```

- Targeted updates require `--registry` (a local directory or HTTPS URL) and an exact version or range. To roll back, run `gordon update numbers@0.1.0 --registry "$registry"`. Targeted updates modify the lockfile and cannot be combined with `--locked`. Running `gordon update` with no arguments only refreshes checksums for the existing dependency graph without changing versions.
- Manifests do not store dependency provenance. A direct dependency can be switched only when its manifest path is exactly `vendor/<package>-<current-version>` and resolves to that directory (manually placed libraries in the same location follow the same rule). Plain `--path` dependencies continue to be maintained in their source directories. To replace a path dependency with a registry copy, run `gordon remove numbers` followed by `gordon add numbers@0.2.0 --registry "$registry"`. Transitive dependencies update together with the upstream library that brings them in.
- Before updating, the existing lockfile must match the full dependency graph. If local source or manifests changed, inspect the diff and either revert unintended edits or confirm intended changes with `gordon lock`. The new version and its transitive dependencies follow `add`'s validation and copy-reuse rules, and same-named dependencies must still resolve to one directory.
- The tool type-checks the new library first, then type-checks the updated project without running programs or tests. On check or write failure, the original manifest, lockfile, and existing copies remain untouched. On success, the old version directory is also kept for inspection or rollback.
- In a workspace, select a member with `--package hello`. With `--workspace`, every member must directly depend on the library being switched. Registry paths resolve relative to the working directory. Members update independently in manifest order; if one fails, earlier members keep their updates.

## Installing and Uninstalling Programs

Install the current project from inside `hello/`, or from another directory using `gordon install --path <project-dir> --root <install-dir>`. The installation root must be specified explicitly; Gordon never modifies `PATH`.

```sh
prefix="$PWD/../local"
gordon install --locked --root "$prefix"
"$prefix/bin/hello"
gordon uninstall hello --root "$prefix"
```

Executable packages can also be published. The commands below rebuild and install a release from a local registry:

```sh
gordon publish --locked --registry "$registry"
gordon install 'hello@~0.1.0' --registry "$registry" --root "$prefix"
```

Installing from a registry always verifies the selected snapshot's lockfile. Even with `--locked`, range specifiers re-resolve against the registry on every invocation. To install the exact same version on another machine, keep the same registry snapshot and pass the exact version printed during installation, such as `gordon install hello@0.1.0 --registry "$registry" --root "$prefix"`.

`install` accepts only executable packages and never executes project code, build scripts, or precompiled binaries inside a package. The target filesystem must support hard links. An existing file with the same name blocks installation. `uninstall` verifies the hidden installation receipt in `bin/` and the installed binary's contents; if the receipt is missing or the binary has been modified, the file is preserved. Uninstall the old version before upgrading.

## Locking and Caching

If a project or library needs to [call C functions](extern.md), list its bundled C implementation files and local headers in that package's `gordon.toml`:

```toml
[native]
sources = ["src/host.c"]
headers = ["src/host.h"]
```

- `sources` must contain at least one `.c` file; `headers` is optional. Use `/` separators relative to the package root. For cross-platform distribution, directory and file names cannot end with spaces or periods and cannot use [Windows reserved names or characters](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file). Absolute paths, `.` or `..` components, symlinks, duplicate entries for the same file, and paths under `.git/`, `target/`, or `vendor/` at the package root are rejected.
- `package`, `vendor`, `publish`, and `install` preserve the declared files and their relative paths. C sources from transitive dependencies are also linked. The lockfile records the paths, and dependency checksums cover their contents. Editing only C file contents in the root package remains compatible with `--locked`; adding or removing entries requires updating the lockfile.
- `check` validates only Gordon declarations and calls. Building a final executable compiles with the LLVM backend by default, or with `--backend c` or `--backend native` where supported for the target. Programs with C sources re-link on every build. Emitting IR, assembly, or headers skips linking.
- Use only trusted C sources. The C compiler can include headers outside the manifest, and C initializers can execute before `main`. List all local headers explicitly and provide matching system headers and toolchains in the target environment. The package manager does not scan `#include` directives, run custom build scripts, or sandbox C code.

Ad-hoc `--link` arguments accept local C source files, object files, and static libraries. Inside a workspace, paths resolve relative to the command's starting directory (after applying `-C`). These files are passed after manifest sources in argument order, must be kept available manually, and are not recorded in the lockfile.

Commit `gordon.toml` and `gordon.lock` together. The first build creates the lockfile, and normal `build`, `run`, `test`, `bench`, `package`, and dependency-editing commands refresh it automatically. Read-only `tree` and `metadata` never write the lockfile.

The lockfile records each package's name, version, kind, relative path, and dependency graph. Each dependency's SHA-256 checksum covers its manifest, relative source paths, and file contents. The root package's source can be edited without rewriting the lockfile on every change. Dependency tests and docs are neither compiled nor included in checksums.

```sh
gordon lock
gordon check --locked
gordon test --locked
gordon build --locked
```

Use the last three commands in CI. `--locked` fails before compilation if the lockfile is missing or out of date, leaving existing files untouched. After confirming dependency changes locally, run `gordon lock` or argumentless `gordon update` to refresh it. Both read only local paths and never query the network.

Cache keys for executables, tests, and benchmarks incorporate compiler binary contents, input paths, source contents, and entry options; cache hits also verify the output file's contents. If compilation fails or inputs change while compiling, the tool preserves the last successful artifact—re-run once editing completes.

Builds, cleans, lockfile updates, and dependency edits in the same project are serialized by a directory lock on the project root (advisory `flock` on POSIX, kernel mutex on Windows), released automatically when the process exits. External editors or other projects sharing a path dependency are not governed by this lock. `install` and `uninstall` separately lock `<root>/bin/`.

`run`, `test`, and `bench` release the project lock before launching user programs. `test` and `bench` build all selected entries up front and then execute them sequentially. Temporary hard links retain the selected binaries during execution, allowing concurrent `clean` or rebuilds without affecting remaining tests or benchmark iterations. The project filesystem must support directory locks and hard links.

Interrupted builds can be safely retried; cache records are checked against files on disk. After an interrupted dependency edit, review `gordon.toml` and run `gordon lock` to reconcile the lockfile. Do not manually edit files under `target/gordon/`. If an unowned or hand-edited file conflicts with an output path, move it aside first.

## Testing and Benchmarking

Use the `hello/tests/answer.gd` file created earlier to list, filter, and run tests:

```sh
gordon test --list
gordon test answer
gordon test
```

The runner discovers functions in the current package's `src/` and `tests/` whose final name segment starts with `test_` (both `test_answer` and `numbers::test_answer` match). Filters match case-sensitive substrings of the function name. Each test must take no parameters and return `void` or `i64`. Each test executes in its own process with the package root as working directory; exit code 0 passes. Remaining tests still run after a failure, followed by a summary, and any failure causes exit code 1. Compilation errors abort the run. Run a dependency's tests from its own directory.

When multiple tests are selected, the bundled compiler builds them in batches into shared executables. Each process selects its test from its invoked filename while `argc()` remains 1. Each batch has an independent cache record. Tests do not share globals, memory, or exit state. Custom runners must preserve the invoked executable name; if a runner alters it, pass `gordon test --no-batch` to compile each entry separately. Selecting another compiler via `GORDONC` compiles each test separately by default.

[`gordon verify --tests`](verification.md#verifying-project-tests) statically verifies tests and the functions they call, and checks that selected `i64` tests return zero, without executing them. For the example above, add `ensures result == 42;` to `numbers_answer` so callers can prove the assertion, then run `gordon verify --tests --function test_answer` to verify that single entry.

In a workspace, run `gordon verify --tests --workspace --locked` to verify members one by one; every selected package must contain tests. When exporting proofs, pick a single member with `--package NAME`; `--emit-smt` resolves relative to that member's directory.

Benchmarks are always compiled individually under the same entry rules, searching the current package's `src/` and `benches/` for `bench_` functions. `gordon bench --iterations 15` reports the median runtime of each benchmark across 15 separate process runs (default: 5). Timing includes process startup and program I/O, excluding compilation. For short functions, loop enough times inside the benchmark and use the computed result.

## Offline Distribution

```sh
gordon vendor ../hello-offline --locked
(cd ../hello-offline && gordon build --locked)
gordon package --locked
```

`vendor` requires that the target directory does not yet exist. It exports a self-contained project with all transitive dependencies copied under `vendor/` and regenerated relative-path manifests and lockfile. Copy that directory to another machine with the toolchain installed to build offline.

`package` writes the same layout to `target/gordon/hello-0.1.0.tar.gz`. Archive entries are sorted by path with fixed timestamps, permissions, and ownership, so identical toolchains and inputs reproduce identical archive bytes. Neither command runs project code or substitutes for building and testing.

Exported contents are limited to the generated manifests and lockfile, `.gd` files under each package's `src/`, `.gd` files under the root package's `tests/` and `benches/`, `.c` and `.h` files declared under each package's `[native]`, and any existing `README.md`, `LICENSE`, and `LICENSE.md` files in each package. Other runtime data must be provided separately. Symlinks inside source directories are rejected. Inspect source code and dependencies before running, testing, or benchmarking external projects.

## Migrating from Gordan Projects

- **Existing projects continue working directly**: Legacy projects, workspaces, and local or static HTTPS registry snapshots containing only `gordan.toml` and a matching `gordan.lock` (`# Generated by Gordan.`) work directly with `gordon check/build/test/run/verify --locked` and `gordon add/install --registry`. The tool verifies dependency digests against the actual manifest filename and **never rewrites `gordan.lock`**. Existing unmodified `vendor/<package>-<version>/gordan.toml` copies are reused in place without modification when `add` or `update` selects the same version; if contents changed, extra files exist, dual manifests are present, or symlinks appear, replacement is still rejected.
- **Build outputs and ignore rules**: For both legacy and new projects, Gordon writes default artifacts and caches to `target/gordon/` (`gordon clean` removes only `target/gordon/` and never touches a legacy `target/gordan/`). `gordon new` and `gordon init` generate a `.gitignore` containing `/target/`, ignoring both build directories. The launcher, project commands, and `verify -o` / `--emit-smt` all refuse to write to new or legacy manifests, lockfiles, `target/gordon/`, or `target/gordan/`.
- **Conflicts, immutable releases, and legacy install receipts**: Commands fail immediately if a directory contains both `gordon.toml` and `gordan.toml`, mixes manifest and lockfile names (such as `gordan.lock` next to `gordon.toml`), runs `gordon init` inside a legacy project directory, or contains both `.<name>.gordon-install` and `.<name>.gordan-install` receipts for the same program. Published registry snapshots are byte-immutable: an existing release published with `gordan.toml` cannot be overwritten in place with different bytes after renaming to `gordon.toml`—bump the version to republish. `gordon install` refuses to overwrite existing files or orphaned legacy receipts; `gordon uninstall` verifies and safely removes unmodified legacy `gordan-install-v1` installations.
- **Gradual migration to canonical naming**: `gordon new`, `init`, `vendor`, `package`, `publish`, and `add` writing under `vendor/` always produce canonical `gordon.toml` and `gordon.lock` files. To migrate an existing project manually, run `mv gordan.toml gordon.toml`, remove `gordan.lock` (or rename it to `gordon.lock`), and run `gordon lock` to generate a new `gordon.lock` (`# Generated by Gordon.` with updated dependency digests); remove the old `target/gordan/` directory afterward as needed.
