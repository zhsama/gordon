# Distributing Static Package Repositories

`gordon index` exports a [local registry](packages.md#standard-library-and-local-registry) as a directory of static files that teams can host on any existing HTTPS static site. The tool does not start a server, upload files, or look up default sources. Both publishers and consumers need only the Gordon toolchain and the Python 3.11+ standard library.

## Building and Verifying a Snapshot Locally

Add `gordon` to `PATH` and run the following commands in an empty directory. The entire workflow runs offline.

```sh
registry="$PWD/registry"
gordon new numbers --lib
(cd numbers && gordon publish --registry "$registry")
sed -i 's/^version = "0\.1\.0"$/version = "0.1.1"/' numbers/gordon.toml
(cd numbers && gordon publish --registry "$registry")

gordon new hello
(cd hello &&
    gordon add numbers@0.1.1 --registry "$registry" &&
    gordon publish --locked --registry "$registry")

gordon index --registry "$registry" --output site
gordon index --registry "$registry" --output check-site
diff -r site check-site
```

`diff` should produce no output. Given the same inputs and toolchain, directory names, file permissions, and timestamps do not affect archive bytes. Each published release bundles its transitive dependencies, so packages can be distributed even when their dependencies are not published separately. The example `site/` directory contains four files:

```text
index.json
hello-0.1.0.tar.gz
numbers-0.1.0.tar.gz
numbers-0.1.1.tar.gz
```

`publish` and `index` accept local directories only. `index` validates each release's checksum, identity, dependency boundaries, and lockfile, renaming the temporary output directory to the target only after all checks succeed. The target path must lie outside the local registry and must not already exist. When updating a hosted repository, export to a fresh directory and either deploy archives before swapping `index.json` or swap the entire directory atomically. Retain previous snapshots for reproducibility and rollback.

## Fetching Packages from an HTTPS Host

The example below uses `https://packages.example.org/gordon/2026-01/` as a deployed directory where `index.json` is served directly; replace it with a URL you trust. The host must return raw files directly without redirects or extra compression.

```sh
registry=https://packages.example.org/gordon/2026-01/
gordon search num --registry "$registry"
gordon new client
cd client
gordon add numbers@0.1.0 --registry "$registry"
gordon update 'numbers@^0.1.0' --registry "$registry"
gordon tree --locked
gordon build --locked
gordon install 'hello@~0.1.0' --registry "$registry" --root ../local
```

- `search` downloads only `index.json` and filters by package name locally. The other three `--registry` commands each read `index.json` once and download a single archive for the selected version. Exact versions, `^`, and `~` follow the [local selection rules](packages.md#selecting-and-pinning-versions). If the selected release is corrupt, the command fails immediately.
- After the update above, `gordon tree --locked` shows `numbers v0.1.1 (vendor/numbers-0.1.1)`. Commit `gordon.toml`, `gordon.lock`, and the referenced `vendor/` copies to build offline. Neither the URL nor the version range is written to the project. Running `gordon update` with no arguments refreshes only local checksums.
- `update --package <name>` and `update --workspace` work with version specifiers and HTTPS registries. Members in the same invocation reuse a single verified download. Each member updates sequentially and independently; if one fails, changes already written to earlier members remain. These commands also work inside `gordon dev`, re-resolving versions on each invocation.
- `install` builds `../local/bin/hello` with the local compiler without running the program or overwriting existing files. Uninstall with `gordon uninstall hello --root ../local`. Downloaded archives are kept only until the command exits.

## Format, Trust, and Limits

- Only explicit HTTPS directory URLs are accepted, validated against system trust roots and hostnames. URLs must be ASCII and cannot contain credentials, query strings, or fragments. The client connects directly without proxies, authentication, or redirects, with a 15-second timeout per blocking network operation.
- `index.json` is a UTF-8 JSON object up to 2 MiB. `version` is the integer `1`, and each object in `releases` contains `name`, `version`, `kind` (`lib` or `bin`), `size` (archive size in bytes), `sha256` (archive digest), and `checksum` (source-tree digest recorded in the local registry). Both SHA-256 digests are 64 lowercase hexadecimal characters. Archive filenames are fixed as `<name>-<version>.tar.gz`; the index does not supply URLs. Duplicate JSON keys or duplicate name/version entries invalidate the entire index.
- Archive size is limited to 16 MiB, and the decompressed tar stream (including headers and padding) is limited to 64 MiB. Only regular files within a single gzip stream are accepted, with at most 1024 files per package and at most 256 KiB per `gordon.toml`. The top-level directory `<name>-<version>` is limited to 128 characters, nested paths to 32 segments, and entries must satisfy USTAR filename length limits. Path segments must satisfy [Windows filename rules](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file): no reserved device names, trailing spaces or periods, non-printable characters, backslashes, colons, empty segments, `.`, or `..`. Links, special files, and duplicate or conflicting paths are rejected.
- The tool checks archive size and SHA-256 first, unpacks into an isolated temporary directory, and validates the source tree, package name, version, kind, dependencies, and lockfile using the local registry rules. Because the index and archives come from the same host, **digests help detect corruption only—they do not authenticate the publisher or prevent the host from replacing the entire snapshot**. Use only trusted hosts, and inspect source code and dependencies before running or testing programs.
