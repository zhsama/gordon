# Managing Multiple Gordon Packages in a Workspace

When maintaining multiple projects under one directory, list their directories in a root `gordon.toml`. `gordon test --workspace` tests every member in order, while `gordon test --package numbers` tests only the package named `numbers`. Both commands work from the workspace root, any member directory, or a member's `src/` directory.

## Creating a Program and a Library

With the toolchain's `bin/` directory on `PATH`, run the following in an empty directory:

```sh
gordon new numbers --lib
gordon new app --name hello
(cd app && gordon add --path ../numbers)

cat > gordon.toml <<'EOF'
[workspace]
members = ["numbers", "app"]
EOF

cat > app/src/main.gd <<'EOF'
fn main() {
    println(numbers_answer());
}
EOF

gordon lock --workspace
gordon build --workspace --locked
./app/target/gordon/hello
gordon test --workspace --locked
```

The program prints `42`. In the workspace manifest, `app` is a directory path, while `hello` on the command line comes from `[package].name` in `app/gordon.toml`. Listing two packages as workspace members does not create a dependency between them; `gordon add` above writes the library's relative path into the program's manifest.

```sh
gordon check --package hello --locked
(cd app/src && gordon test --package numbers --list)
gordon test --package hello --package numbers answer
(cd app && gordon run --locked)
```

- `--workspace` selects all members. `--package NAME` can be repeated and runs once per named package. The two flags are mutually exclusive.
- Omitting selection flags inside a member runs normal single-package commands. A virtual workspace root has no default package and requires explicit selection. Projects not listed in `members` cannot use an enclosing workspace for selection.
- Members execute sequentially in `members` order. Member names and commands are printed to stderr while stdout preserves each package's normal output. Execution stops on the first failure and returns its exit status; writes completed by earlier members remain.
- Do not mix workspace selection flags with explicit input files, project paths, or stdin. Single-file mode and single-package operations such as `run`, `add`, `tree`, `metadata`, and `package` follow [Managing Projects with Gordon](packages.md).

## Common Commands

| Command | Effect |
| --- | --- |
| `gordon lock --workspace` | Create or refresh each member's lockfile |
| `gordon check --workspace --locked` | Type-check each member using its existing lockfile |
| `gordon build --package hello` | Build the executable in `app/target/gordon/`, reading dependency sources |
| `gordon test --workspace --list` | List matching tests across members without writing lockfiles |
| `gordon bench --workspace --iterations 10` | Run each matching benchmark 10 times |
| `gordon fmt --workspace --check` | Check formatting of member sources, tests, and benchmarks; omit `--check` to edit in place |
| `gordon doc --workspace` | Write each member's Markdown documentation sequentially to stdout |
| `gordon lint --workspace --locked --deny-warnings` | Lint each member independently, exiting non-zero if any warnings occur |
| `gordon verify --workspace --allow-io --locked` | Verify contracts using each member's lockfile, allowing stdio |
| `gordon clean --workspace` | Remove each member's tool-managed build artifacts while preserving lockfiles |

`test` and `bench` follow single-package name filtering rules. `verify` requires the system Z3 shared library; `--function NAME` looks up that entry point in every selected package. See `gordon verify --help` for full options.

Specifying an output file or proof-export directory requires selecting exactly one member. Paths resolve relative to that member's root directory, and the parent directory must already exist. The commands below write `numbers/api.md` and `numbers/proof/`:

```sh
gordon doc --package numbers -o api.md
gordon verify --package numbers --emit-smt proof
```

Output paths cannot be absolute, contain `..`, traverse symlinks, cross into another project, or overwrite source files, manifests, lockfiles, or `target/gordon/`. `--emit-smt` requires a non-existent directory. To combine docs across packages, redirect stdout in the shell: `gordon doc --workspace > all.md`.

## Manifest Rules and Differences from Cargo

- Only virtual workspace roots are supported. The root manifest contains only a non-empty `members` array under `[workspace]`, listing relative directories explicitly (for example, `["libs/math", "apps/demo"]`). Globs are not expanded, path dependencies are not added automatically, and neither nested workspaces nor root configuration inheritance is supported.
- Members must reside inside the workspace root with no `..` components or symlinks along the path. Each member needs its own [package manifest and source entry](packages.md). Member directories and package names must be unique. Selecting a single package still validates the entire `members` list.
- Each member resolves its own path dependencies independently. `build`, `check`, `test`, `bench`, `lock`, and `verify` validate the dependency graph of selected packages before running, rejecting cycles and missing packages. Selecting an executable does not also test, format, or clean the libraries it depends on.
- Each package maintains its own `gordon.lock` and `target/gordon/`; the workspace root does not create a shared lockfile or cache. Modifying a library's source may make a dependent program's lockfile stale—run `gordon lock --workspace` after confirming changes, then verify with `--locked`. Commands supporting `--locked` are `lock`, `build`, `check`, `lint`, `test`, `bench`, and `verify`.
- There is no cross-member transaction or global lock. `test` and `bench` execute project code; verify that the source is trusted before running them.
