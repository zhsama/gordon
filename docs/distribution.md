# Distributing and Installing Gordon

## Using a Release Archive

On Linux x86-64, place the release archive and its matching `.sha256` file in the same directory, verify the digest, and extract it. The commands below use version 0.1.0.

```sh
release=gordon-0.1.0-linux-x86_64
sha256sum -c "$release.tar.gz.sha256"
tar -xzf "$release.tar.gz"
export PATH="$PWD/$release/bin:$PATH"
gordon doctor
```

The digest verifies file integrity; obtain both the archive and checksum file from a trusted source. Keep the extracted directory intact, because commands locate the compiler, Python tools, and standard library relative to it. Project commands and [installation diagnostics](doctor.md) require Python 3.11 or newer on `PATH`. Verification and [proof replay](replay.md) also require the Z3 shared library. The static Linux x86-64 launcher locates itself through `/proc/self/exe`.

### Verifying the Standard Library

`gordon-0.1.0-stdlib-proof.tar.gz` is an optional companion proof archive. Place it alongside its `.sha256` file in the SDK root directory and extract it into a fresh temporary directory. The commands below regenerate proof obligations, check them with Z3, and verify the source files and test entries.

```sh
sha256sum -c gordon-0.1.0-stdlib-proof.tar.gz.sha256
proof=$(mktemp -d)
tar -xzf gordon-0.1.0-stdlib-proof.tar.gz -C "$proof"
bin/gordon replay "$proof/stdlib" --source std --locked -j 3
```

You can also generate the proof record yourself. `--tests` verifies assertions and reachable function instances starting from test entry points; a second run without `--tests` covers the library definitions themselves. Generics are verified only for instantiated types. See [proof replay](replay.md) for verification scope and version requirements.

```sh
work=$(mktemp -d)
bin/gordon verify std --tests --locked --total -j 3 --timeout-ms 30000 --emit-smt "$work/stdlib"
bin/gordon verify std --locked --total -j 3 --timeout-ms 30000
```

## Release Archives for Other Hosts

Archive names use the **host** target name, such as `gordon-0.1.0-aarch64-linux.tar.gz` and `gordon-0.1.0-x86_64-windows.zip`. Extract the archive and run `bin/gordon` or `bin\gordon.exe`. Cross-platform host archives already include a `gordonc` binary built for that host. Apart from the native Linux x86-64 launcher, portable host packages run `bin/gordon` through a Python launcher and require Python 3.11 or newer (calling `bin/gordonc` directly does not require Python). The Windows launcher searches for `python.exe` or accepts a full interpreter path in `GORDON_PYTHON`; POSIX portable archives use `#!/usr/bin/env python3` and ignore `GORDON_PYTHON`.

```powershell
$archive = "gordon-0.1.0-x86_64-windows.zip"
$expected = ((Get-Content "$archive.sha256") -split " ")[0]
if ((Get-FileHash -Algorithm SHA256 $archive).Hash -ne $expected) { throw "Checksum mismatch" }
Expand-Archive -LiteralPath $archive -DestinationPath .
$env:Path = "$PWD\gordon-0.1.0-x86_64-windows\bin;$env:Path"
gordon targets
gordon doctor
```

macOS release archives (`gordon-0.1.0-aarch64-macos.tar.gz` and `gordon-0.1.0-x86_64-macos.tar.gz`) use a Python launcher for `bin/gordon` and require `python3` 3.11 or newer on `PATH` (even if `build.py install --from` was run with a versioned interpreter, invoking `gordon` directly still requires `python3` 3.11+ on `PATH`). Verify the checksum on macOS with built-in `shasum`:

```sh
release=gordon-0.1.0-aarch64-macos   # For Intel hosts, use gordon-0.1.0-x86_64-macos
shasum -a 256 -c "$release.tar.gz.sha256"
tar -xzf "$release.tar.gz"
export PATH="$PWD/$release/bin:$PATH"
gordon doctor
```

`bin/gordonc` inside macOS archives carries only an ad hoc signature—it is not signed with a Developer ID or notarized by Apple, and has not yet been executed on Darwin/macOS hardware (see the [macOS guide](macos.md)). Verify the SHA-256 checksum before running locally and follow your system's trust and security prompts. For managed Z3's minimum macOS version, see [Managing Zig and Z3](toolchain.md).

Default host-native builds on every host archive require no external [linking tools](targets.md). Explicit LLVM, C, or assembly paths do; run `gordon toolchain install zig` or configure an existing Clang or C toolchain. Use `gordon bootstrap` to [rebuild and test the host compiler](bootstrap.md) in a temporary directory. To build programs for another platform without running the compiler there, use `gordon build --target` rather than downloading that platform's host archive.

### Checking an Extracted Toolchain on the Host

After extraction, run `python3 tools/check_host.py` (on Windows, `python tools\check_host.py`). The script uses the bundled compiler and ignores `GORDONC`. The temporary directory must support executable files and hard links. The entire check runs offline and the installation directory may be read-only.

The script runs `doctor`, checks that stage1 and stage2 bootstrap outputs are byte-for-byte identical, builds, runs, and tests `frequencies` with its lockfile, and queries the language server over stdio for workspace symbols before checking for a clean exit. Pass `--backend native`, `--backend llvm`, or `--backend c` as supported by the host (`doctor` always checks the default configuration). If [Z3 is installed](toolchain.md), add `--verify` to verify and run the example, replay the proof, and check both source and executable digests.

## Installing, Upgrading, and Uninstalling

Installation, upgrades, and uninstallation are handled uniformly by `build.py`, shipped with both the source tree and every release archive. All installation sources share one staging, verification, and rollback path rather than maintaining parallel installers:

- **Prebuilt archive or extracted SDK (no system C compiler; must come from a trusted source)**: pass `--from PATH` pointing to a `.tar.gz`/`.zip` release archive or an extracted SDK directory (including read-only directories). It does not re-bootstrap and is unaffected by cross-compilation environment variables such as `GORDON_ZIG`. If a sibling `<archive>.sha256` file exists, its digest is verified automatically; `--sha256` also accepts an explicit checksum file or 64-character hex digest. Unpacking and validation check the archive format, gzip CRC-32/ISIZE trailer, top-level version, and manifest completeness (rejecting unlisted files and empty directories). **During staged verification, `build.py` loads the package's release manifest and executes the candidate `gordon doctor`**—these checks guard against corruption and tampering, not untrusted code or sandboxing, so pass only trusted archives or SDKs to `--from`.
- **Bootstrapping from trusted source**: omit `--from` and run `./build.py install` or `./build.py upgrade` (optionally with `--frozen-x86`) on a host that supports [building from seed](seed.md). Bootstrapping runs in an isolated temporary directory without modifying the source tree (read-only source directories are supported); if a C compiler is missing, compilation fails, or execution is interrupted, any existing installation stays intact.

### Installing and Upgrading from a Prebuilt Archive or Read-Only SDK

When you only downloaded a release archive and its `.sha256` file (without cloning the repository, or when an older installed `build.py` lacks `upgrade`), verify and extract the new archive first, then run `build.py` from inside the extracted package:

```sh
prefix="$HOME/.local"
release="gordon-0.1.0-linux-x86_64"
sha256sum -c "$release.tar.gz.sha256"
tar -xzf "$release.tar.gz"

# Fresh install (refuses to overwrite an existing installation in the prefix)
python3 "$release/build.py" install --from "$release" --prefix "$prefix"
export PATH="$prefix/bin:$PATH"
gordon doctor

# Or safely upgrade an existing installation (stages and verifies first, switches over, and rolls back automatically on caught failures or interrupts)
python3 "$release/build.py" upgrade --from "$release" --prefix "$prefix"
```

From a source tree or a directory containing a current `build.py`, you can pass the archive directly to `--from` (verifying the sibling `.sha256` automatically):

```sh
python3 build.py install --from "$release.tar.gz" --prefix "$prefix"
python3 build.py upgrade --from "$release.tar.gz" --prefix "$prefix"
```

### Bootstrapping Installation and Upgrades from Source

Run the following on a Linux, macOS, or Windows host that supports [building from seed](seed.md). Python 3.11+ and a GNU C11 toolchain are required; full Linux x86-64 testing additionally requires GCC, GNU binutils, and Z3. Both the build and temporary directories must permit executable files (set `TMPDIR` if needed).

```sh
prefix="$HOME/.local"
./build.py install --prefix "$prefix"
./build.py upgrade --prefix "$prefix"
export PATH="$prefix/bin:$PATH"
gordon doctor
```

Installation precompiles the bundled Python modules (unless an external Python cache directory is configured) and writes an installation receipt at `.gordon-install.sha256`. Precompilation only accelerates matching interpreters and does not alter release archives. A native Linux x86-64 install places files under `$prefix/lib/gordon-0.1.0-linux-x86_64` (other hosts such as `x86_64-linux-musl` use their corresponding target suffix) and creates relative `gordon` and `gordonc` symlinks in `$prefix/bin`.

On Windows, both executables live directly under the version directory's `bin` folder without global symlinks. The PowerShell snippet below adds an x64 installation to the current session (substitute `aarch64-windows` on ARM64 hosts):

```powershell
$prefix = "$HOME\gordon-sdk"
$release = "gordon-0.1.0-x86_64-windows"
# Install from an extracted prebuilt release directory (no C compiler required)
python "$release\build.py" install --from "$release" --prefix "$prefix"
# Or install directly from the ZIP archive: python "$release\build.py" install --from "$release.zip" --prefix "$prefix"
# Or bootstrap from source: python build.py install --prefix "$prefix"
$env:Path = "$prefix\lib\$release\bin;$env:Path"
gordon doctor
```

### Security Boundaries, Platform Limits, and Uninstalling

- **Protecting user edits and unrelated files**: Before upgrading or uninstalling, `build.py` verifies the `.gordon-install.sha256` receipt and, on POSIX, the targets of `bin/gordon` and `bin/gordonc` symlinks. If files inside the version directory were modified or added, or if the command entries were replaced with custom scripts, `build.py` leaves everything untouched and exits; back up changes or move the old directory aside before doing a fresh install. Other tools, unrelated symlinks, and personal directories in the prefix are untouched, and external hard-link peers keep their contents and mode bits.
- **Ownership and symlink rules**: On POSIX, `prefix`, `lib`, `bin`, the entire version directory tree, and command symlinks must be owned by the current effective user (`st_uid == geteuid()`). Standard parent symlinks owned by root or the current user (such as `/var` or a symlinked `TMPDIR`) and `lib`/`bin` symlinks that stay strictly inside the prefix (such as `prefix/bin -> commands/bin`) are allowed. A symlinked `prefix` itself, foreign-owned parent symlinks, and symlinks escaping the prefix are rejected.
- **Read-only old version directories**: **A version directory may be made read-only (for example `0500`) after installation.** As long as `prefix/lib` and (on POSIX) `prefix/bin` are writable by the current user, `build.py upgrade` and `uninstall` retire and clean up the old version via sibling renames without being blocked by read-only permissions inside it. For shared installs, set `umask 022` before installing and create projects in a writable directory; to run bundled examples, copy `examples/` and `std/` together into a writable directory while preserving their relative layout.
- **Concurrency, commit points, leftover recovery, and power-loss boundaries**:
  - **Concurrency serialization and signal protection**: Concurrent `install`, `upgrade`, and `uninstall` operations on the same prefix are serialized with a directory lock (`flock` on POSIX, a kernel mutex on Windows; concurrent initial installs creating a new prefix retry automatically and clean up self-created empty directories only after confirming inode identity). If a waiter receives `SIGINT`/`SIGTERM` or exhausts retries while waiting for the lock, it cleans up self-created empty directories only if it can acquire a valid lock without blocking; otherwise it exits immediately without ever deleting a concurrent winner's `prefix/bin` or `prefix/lib`. **If all concurrent callers ultimately fail, reusable empty directories (such as empty `prefix/`, `prefix/lib`, `prefix/bin`) may remain**, without blocking a subsequent `install`. Candidates are staged, checked for executable format, and verified with `gordon doctor` in an isolated environment (plus an empty-`PATH` build-and-run check on native Linux x86-64) before switchover, then re-verified afterward. `SIGINT` and `SIGTERM` are masked during switchover and temporary-directory cleanup, and caught errors or signals automatically roll back to the previous version and remove staging and temporary directories.
  - **Locked old directories after switchover and recovery**: During cross-version `upgrade` or `uninstall`, if renaming the old version directory to its retirement directory is itself blocked by an OS file lock (before the commit point), `build.py` **automatically rolls back** (restoring the previous command symlinks and old directory, and deleting the new staging directory) so the old installation remains intact. Once the old directory has been renamed to its retirement path and the switchover has committed (the new version is live and verified, or the old symlinks and directory have been retired), if subsequent deletion of the retirement directory (`prefix/lib/.gordon-rollback-*` or `.gordon-retire-*`) is blocked by an OS file lock (such as `WinError 5`/`32` on Windows/Wine or `EBUSY` on POSIX NFS), `build.py` **does not roll back the committed switchover**. Instead, it exits non-zero with a message stating that the operation completed (`upgraded ...` / `uninstalled ...`) along with the path to the remaining retirement directory. The new version (or uninstalled state) is already active; close any still-running Gordon processes and delete the reported `.gordon-rollback-*` / `.gordon-retire-*` directory manually. Hidden retirement directories are not treated as installed versions and do not block future `upgrade`, `uninstall`, or `install` runs.
  - **Power-loss and `SIGKILL` boundaries**: `build.py` does not guarantee cross-directory transaction atomicity against `SIGKILL` or sudden power loss (operating systems cannot atomically replace non-empty directories, and no directory-tree `fsync` journal is maintained). During an in-place same-version upgrade (such as upgrading `gordon-0.1.0-linux-x86_64` to the same directory name), the old directory is renamed to `prefix/lib/.gordon-rollback-*` just before moving the new directory into place, so concurrent readers may briefly observe `ENOENT`; cross-target-tag upgrades replace `bin/gordon` and `bin/gordonc` via two `os.replace` calls. If interrupted by `SIGKILL` or power loss, inspect `prefix/lib/gordon-<version>-<target>` and `prefix/bin/{gordon,gordonc}`: remove leftover `.gordon-stage-*`/`.gordon-failed-*` directories, and if the live version directory is missing while `.gordon-rollback-*` remains, rename it back and restore the `prefix/bin` symlinks (or rerun `upgrade`).
  - **Trust assumptions, supported hosts, and Windows limits**: `--from` is intended only for trusted archives or SDK directories; checksum, format, and manifest checks verify integrity rather than sandboxing untrusted code. Installation and upgrades accept only the 13 hosts with direct-emission and bootstrap support (9 Linux architectures, Windows x64/ARM64, macOS x64/ARM64) and explicitly reject unsupported hosts such as FreeBSD, Android, and WASI. Windows lacks POSIX UID checks (relying on directory ACLs) and locks running `gordon.exe`/`gordonc.exe` executables as well as directories held open as a process's working directory; close running tools under that prefix and run upgrades or uninstalls from outside the install directory.

Uninstalling requires only Python—no source tree or C toolchain is needed:

```sh
prefix="$HOME/.local"
./build.py uninstall --prefix "$prefix"
# If the source tree has been removed, run build.py directly from the installed copy (without writing .pyc files)
"$prefix/lib/gordon-0.1.0-linux-x86_64/build.py" uninstall --prefix "$prefix"
```

Windows uninstall example:

```powershell
python "$prefix\lib\gordon-0.1.0-x86_64-windows\build.py" uninstall --prefix "$prefix"
```

Manually extracted release archives have no installation receipt: remove the directory from `PATH`, verify any personal projects are stored elsewhere, and delete the extracted folder. Applications installed via `gordon install` are managed separately with [`gordon uninstall`](packages.md#installing-and-uninstalling-programs).

## Renaming and Migration from Gordan 0.1.0

The `.gd` source extension, version `0.1.0`, standard library package name `std`, and internal runtime ABI (`gd_*`, etc.) are unchanged. User-facing commands, paths, and external interfaces have been renamed to `Gordon` / `gordon`:

- **Commands and launchers**: `gordan` and `gordanc` are now `gordon` and `gordonc`. Both the native Linux launcher and Python CLI reject `-o` targets that would overwrite `target/gordon`, `gordon.{toml,lock}`, or legacy `target/gordan` and `gordan.{toml,lock}`.
- **SDK installs and retirement**: New installations under `lib/gordon-0.1.0-<host>` with receipt `.gordon-install.sha256` are physically isolated from existing `gordan-0.1.0-<host>` directories and never overwrite them. After installing and verifying Gordon, safely remove the old installation using its own `$prefix/lib/gordan-0.1.0-<host>/build.py uninstall --prefix "$prefix"`.
- **Toolchain environment variables and caches**: All environment variables are renamed to `GORDONC`, `GORDON_HOME`, `GORDON_ZIG`, `GORDON_Z3`, `GORDON_CC`, `GORDON_CLANG`, `GORDON_ANDROID_CLANG`, and `GORDON_PYTHON`. Managed toolchains now live in `~/.gordon/toolchains` (`%USERPROFILE%\.gordon\toolchains` on Windows). Gordon does not silently fall back to `GORDANC`, `GORDAN_*`, or `~/.gordan`; existing `~/.gordan` directories remain untouched, and offline environments can populate `~/.gordon` with `gordon toolchain install zig --archive ...`.
- **Project manifests, lockfiles, and build caches**: New projects create `gordon.toml`, `gordon.lock`, caches under `target/gordon/` (`.gordon-cache`), and app install receipts `.<name>.gordon-install` (`gordon-install-v1`). Existing single-manifest legacy projects (`gordan.toml` paired with `gordan.lock`) and legacy repository snapshots can run directly under `--locked` (writing build outputs to `target/gordon/` without modifying `gordan.lock` or `target/gordan/`). Conflicts such as dual manifests, cross-paired lockfiles, or dual app receipts are rejected. `gordon uninstall` can safely remove unmodified legacy `.<name>.gordan-install` installations. See [Migrating from Gordan Projects](packages.md#migrating-from-gordan-projects) for gradual migration and conflict rules.
- **Editor, plugins, and FFI/Wasm exports**: The VS Code extension is now `gordon.gordon` (`gordon-0.1.0.vsix`, `gordon.path` / `gordon.lint`, task `"type": "gordon"`, grammar `source.gordon`); uninstall the old `gordan.gordan` after installing the new one. C exports now produce `gordon.{c,h,o,so,dylib,dll,lib}`, symbol prefix `gordon_<NAME>`, and macro `GORDON_SHARED`. Wasm exports now produce `gordon.{wasm,json,mjs}` with custom section `gordon.interface`. The external backend plugin protocol flag is now `--gordon-backend-v1`.

## Pre-Release Verification

```sh
./build.py test
./build.py dist
```

Run only the second command if you just want to produce a release archive. Both commands rebuild from seed, compare all three native bootstrap stages byte-for-byte, and copy the release payload into a temporary directory. Windows packages use ZIP; all other hosts use tar.gz. Hosts other than Linux x86-64 run `tools/check_host.py --backend native` and `test --locked` on every package, including `std`. Run `python tools/check_host.py --verify` for additional Z3 checks.

On Linux x86-64, `test` discovers Python tests in the working tree while `dist` discovers them in the temporary copy and packages directly from the verified copy so the archive uses the exact tested inputs. Both commands run the following checks in the temporary copy before cleaning it up:

- Run `doctor` to compile and execute a small program, and run `fmt --check` across every bundled `.gd` file, including the compiler, runtime constants, standard library, examples, and benchmarks.
- Run `test --locked` individually on the standard library and every locked example. Verify word-count, frequency, and median outputs on real inputs, and run the cross-package duplicate-type-name example.
- Rebuild the host compiler and run ABI boundary tests. Fully verify the standard library and [overflow-checked arithmetic](checked-math.md), and replay both source and executable digests for the floating-point color conversion example.
- Fully verify and run `examples/proofs/verified.gd`. Verify the [delimiter-search project](tutorial.md) from `main` with `--locked --allow-io --total` (30-second solver limit per query), emitting both the executable and proof record. Then run `replay --binary` to verify the proof and binary digest, and validate actual I/O and exit codes of that same binary with the project's `tests/cli.py`.

Once checks pass, `dist` writes `build/gordon-0.1.0-linux-x86_64.tar.gz` and its `.sha256` file. Packaging and installation share the release file manifest in [build.py](../build.py). `dist`, `install`, and `upgrade` compile only the compiler modules listed in that manifest, whereas routine builds and `test` use `compiler/*.gd`. Update the manifest whenever adding release files. Every manifest entry must be a regular file whose path traverses no symlinks. Release archives keep the VS Code extension source and npm lockfile while excluding local dependencies, built VSIX packages, build caches, temporary projects, and proof records.

Archive entries are sorted by relative path with zeroed ownership and timestamps. Both native binaries, root `build.py`, and `gordon` carry mode `0755`; all other files carry `0644`. Gzip headers omit filenames and build timestamps. Pin the release contents, host toolchain, Python version, and compression library when comparing two builds for reproducibility.

### Building Release Archives for Other Hosts

Use the pinned Zig version from a Linux x86-64 working tree that has already passed `./build.py dist`. Run `python3 tools/distribute.py --help` to list supported hosts, or pass `--all` to build archives and checksums for every host under `build/`:

```sh
python3 tools/distribute.py --target x86_64-windows
python3 tools/distribute.py --all
```

The distribution script reads compiler sources from the release manifest and invokes Gordon directly to build compilers for Windows, macOS, and the eight non-x86-64 Linux hosts. The additional `x86_64-linux-musl` host archive is built with Zig from the C11 file emitted by the compiler. Windows archives also compile their native launcher with Zig, while other portable host archives use a Python launcher. Host archives do not bundle Zig, Python, Z3, or OS SDKs. Cross-packaging does not execute target binaries; see [target testing notes](targets.md).

## Verifying Bootstrap on Linux x86-64 Without a System Compiler

Run these commands inside an extracted archive or installed version directory. Outputs are written to a temporary directory, so the release directory may be read-only. Neither compilation looks up external commands on `PATH`, and both `cmp` checks must pass:

```sh
work=$(mktemp -d)
export LC_ALL=C
PATH=/nonexistent bin/gordonc compiler/*.gd build/runtime.gd -o "$work/first"
PATH=/nonexistent "$work/first" compiler/*.gd build/runtime.gd -o "$work/second"
cmp bin/gordonc "$work/first"
cmp "$work/first" "$work/second"
```

This verification reuses the runtime constants shipped in the release archive. After editing runtime assembly, regenerate them from source as described in [architecture.md](architecture.md).
