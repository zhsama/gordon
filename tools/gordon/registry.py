"""Immutable local source releases, project-local imports and executable installation."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from .artifacts import directory_lock, ensure_directory, write_project
from .targets import HOST, artifact_name
from .packages import copy_package, edit_dependency, export, export_destination
from .project import (LEGACY_MANIFEST, MANIFEST, VERSION, Project, check_name, file_hash,
                      fingerprint, manifest_name, read_package, regular_file, relative_path,
                      resolve)


def _directory(path: Path) -> Path:
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"expected a directory without symlinks: {path}")
    return path


def release_files(root: Path) -> list[Path]:
    files = []

    def collect(directory: Path) -> None:
        for path in _directory(directory).iterdir():
            if path.is_dir():
                collect(path)
            else:
                files.append(regular_file(path))

    collect(root)
    # Path ordering folds case on Windows. Registry checksums must travel intact.
    return sorted(files, key=lambda path: path.parts)


def _digest(root: Path) -> str:
    return fingerprint(release_files(root), root)


def _matches_vendored(target: Path, digest: str) -> bool:
    """Match an existing vendor copy, including an untouched legacy gordan.toml copy."""
    files = release_files(target)
    if fingerprint(files, target) == digest:
        return True
    if (target / MANIFEST).exists() or (target / MANIFEST).is_symlink():
        return False
    entries = []
    saw_legacy = False
    for path in files:
        rel = relative_path(path, target)
        if rel == LEGACY_MANIFEST:
            rel = MANIFEST
            saw_legacy = True
        entries.append((rel, file_hash(path)))
    if not saw_legacy:
        return False
    entries.sort(key=lambda item: item[0].split("/"))
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest() == digest


def verify(source: Path, name: str, version: str, checksum: str) -> Project:
    if _digest(source) != checksum:
        raise ValueError(f"checksum mismatch for {name}@{version}")
    project = resolve(source, confined=True)
    if (project.package.name, project.package.version) != (name, version):
        raise ValueError(f"unexpected package identity for {name}@{version}")
    write_project(project, locked=True)
    return project


def _release(directory: Path, name: str, version: str) -> Project:
    source = _directory(directory) / "package"
    record = regular_file(directory / "sha256").read_text("ascii")
    if not record.endswith("\n"):
        raise ValueError(f"checksum mismatch for {name}@{version}")
    return verify(source, name, version, record[:-1])


def version_key(text: str) -> tuple[int, int, int]:
    major, minor, patch = map(int, text.split("."))
    return major, minor, patch


def _versions(parent: Path) -> Iterator[str]:
    # A damaged winning path must not silently downgrade a range request.
    for path in parent.iterdir():
        if VERSION.fullmatch(path.name):
            yield path.name


def select(registry: Path | str, spec: str, versions: Callable[[str], Iterable[str]]) -> tuple[str, str]:
    """Validate the request before asking either source for available versions."""
    name, _, version = spec.partition("@")
    operator = ""
    if version.startswith(("^", "~")):
        operator, version = version[0], version[1:]
    if not VERSION.fullmatch(version):
        raise ValueError("expected an exact release such as numbers@0.1.0 "
                         "or a range such as numbers@^0.1.0 or numbers@~0.1.0")
    available = versions(check_name(name))
    if not operator:
        if version not in available:
            raise ValueError(f"release {name}@{version} not found in {registry}")
        return name, version

    lower = version_key(version)
    major, minor, patch = lower
    if operator == "^" and major:
        upper = (major + 1, 0, 0)
    elif operator == "^" and minor == 0:
        upper = (0, 0, patch + 1)
    else:
        upper = (major, minor + 1, 0)
    matches = ((version_key(v), v) for v in available)
    match = max((entry for entry in matches if lower <= entry[0] < upper), default=None)
    if match is None:
        raise ValueError(f"no matching release for {spec} in {registry}")
    return name, match[1]


def lookup(registry: Path, spec: str) -> Project:
    def versions(name: str) -> Iterator[str]:
        parent = _directory(registry) / name
        if not parent.is_symlink() and not parent.exists():
            raise ValueError(f"package {name} not found in {registry}")
        return _versions(_directory(parent))

    name, version = select(registry, spec, versions)
    return _release(registry / name / version, name, version)


def releases(registry: Path, query: str = "", *, strict: bool = False) -> Iterator[Project]:
    for parent in sorted(_directory(registry).iterdir()):
        if query.casefold() not in parent.name.casefold():
            continue
        try:
            check_name(parent.name)
        except ValueError:
            continue
        if not parent.is_dir() or parent.is_symlink():
            if strict and parent.is_symlink():
                raise ValueError(f"refusing symlink: {parent}")
            continue
        for version in sorted(_versions(parent), key=version_key):
            path = parent / version
            if strict or (path.is_dir() and not path.is_symlink()):
                yield _release(path, parent.name, version)


def search(registry: Path, query: str) -> None:
    for project in releases(registry, query):
        pkg = project.package
        print(f"{pkg.name}@{pkg.version} ({pkg.kind})")


def publish(project: Project, registry: Path, check: Callable[[Project], None]) -> None:
    pkg = project.package
    if registry.is_symlink():
        raise ValueError(f"refusing symlink: {registry}")
    parent = registry / pkg.name
    path = parent / pkg.version
    export_destination(project, path)
    registry.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=registry) as temp:
        release = Path(temp) / "release"
        source = release / "package"
        check(export(project, source))
        digest = _digest(source)
        (release / "sha256").write_text(digest + "\n", "ascii")
        ensure_directory(parent)
        if path.exists() or path.is_symlink():
            _release(path, pkg.name, pkg.version)
            if (path / "sha256").read_text("ascii").strip() != digest:
                raise ValueError(f"{pkg.name}@{pkg.version} already exists with different content")
        else:
            release.rename(path)
    print(f"Published {pkg.name}@{pkg.version} to {registry}")


def _locked_project(root: Path, text: str, name: str) -> Project:
    current = resolve(root, text)
    if name not in current.package.dependencies:
        raise ValueError(f"{name} is not a direct dependency")
    old = current.packages[name]
    expected = f"vendor/{name}-{old.version}"
    if current.package.dependencies[name] != expected or old.root != root / expected:
        raise ValueError(f"{name} is a path dependency, use 'gordon remove {name}' before switching sources")
    # A targeted change must not implicitly accept unrelated edits to the locked graph.
    write_project(current, locked=True)
    return current


def import_library(root: Path, project: Project, check: Callable[[Project], None], *,
                   update: bool = False) -> None:
    """Flatten shared releases to sibling path dependencies, reusing identical copies."""
    library = project.package
    if library.kind != "lib":
        raise ValueError(f"{library.name} is not a library")
    manifest_file = manifest_name(root)
    manifest_path = root / manifest_file
    original = regular_file(manifest_path).read_bytes()
    text = original.decode()
    if update:
        current = _locked_project(root, text, library.name)
    else:
        read_package(root, text)
    names = {p.name: f"{p.name}-{p.version}" for p in project.packages.values()}
    edited = edit_dependency(text, library.name, f"vendor/{names[library.name]}",
                             update=update, manifest=manifest_file)
    vendor = root / "vendor"
    with tempfile.TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        for pkg in project.packages.values():
            deps = {name: f"../{names[name]}" for name in pkg.dependencies}
            copy_package(pkg, staging / names[pkg.name], deps)
        check(resolve(staging / names[library.name]))
        new_vendor = not vendor.exists()
        ensure_directory(vendor)
        created = {}
        try:
            for folder in names.values():
                target = vendor / folder
                source = staging / folder
                digest = _digest(source)
                if target.exists() or target.is_symlink():
                    if not _matches_vendored(target, digest):
                        raise ValueError(f"refusing to replace different content at {target}")
                else:
                    source.rename(target)
                    created[target] = digest
            candidate = resolve(root, edited)
            if update:
                before = candidate.package.checksum(), candidate.lock_text()
                check(candidate)
                candidate = resolve(root, edited)
                if before != (candidate.package.checksum(), candidate.lock_text()):
                    raise ValueError("project changed during update, please retry")
                write_project(current, locked=True)
            if regular_file(manifest_path).read_bytes() != original:
                raise ValueError("manifest changed during dependency edit, please retry")
            if edited != text:
                write_project(candidate, manifest=edited)
        except BaseException:
            if regular_file(manifest_path).read_bytes() == original and not vendor.is_symlink():
                for path, digest in created.items():
                    # Another writer may have added files while the compiler was running.
                    try:
                        if _digest(path) != digest:
                            continue
                    except (OSError, ValueError):
                        continue
                    path.rename(staging / path.name)
                if new_vendor:
                    with suppress(OSError):
                        vendor.rmdir()
            raise
    if update:
        print(f"Updated {library.name} {current.packages[library.name].version} -> {library.version}")
    else:
        print(f"Added {library.name}@{library.version}")


def _receipt(binary: Path, *, prefix: str = "gordon-install-v1") -> str:
    return f"{prefix} {binary.name} {file_hash(regular_file(binary))}\n"


def _install_paths(directory: Path, name: str) -> tuple[Path, Path]:
    return directory / artifact_name(check_name(name), HOST), directory / f".{name}.gordon-install"


def _legacy_receipt_path(directory: Path, name: str) -> Path:
    return directory / f".{check_name(name)}.gordan-install"


def install(project: Project, root: Path, build: Callable[[Path], Path]) -> None:
    pkg = project.package
    if pkg.kind != "bin":
        raise ValueError(f"cannot install library {pkg.name}, expected a binary project")
    if root.is_symlink():
        raise ValueError(f"refusing symlink: {root}")
    root.mkdir(parents=True, exist_ok=True)
    directory = root / "bin"
    ensure_directory(directory)
    binary, receipt = _install_paths(directory, pkg.name)
    legacy_receipt = _legacy_receipt_path(directory, pkg.name)
    with directory_lock(directory), tempfile.TemporaryDirectory(dir=directory) as temp:
        if any(p.exists() or p.is_symlink() for p in (binary, receipt, legacy_receipt)):
            raise ValueError(f"refusing to overwrite an existing installation or file at {binary}")
        output = Path(temp) / binary.name
        build(output)
        # Recheck the lock against the exact project just compiled, even if
        # the lock itself changed while waiting for another installation.
        write_project(project, locked=True)
        regular_file(output).chmod(0o755)
        record = Path(temp) / receipt.name
        record.write_text(_receipt(output), "ascii")
        # Hard links give both destinations exclusive creation on the same filesystem.
        os.link(record, receipt)
        try:
            os.link(output, binary)
        except OSError:
            receipt.unlink()
            raise
    print(f"Installed {pkg.name}@{pkg.version} to {binary}")


def uninstall(root: Path, name: str) -> None:
    directory = _directory(_directory(root) / "bin")
    binary, receipt = _install_paths(directory, name)
    legacy_receipt = _legacy_receipt_path(directory, name)
    with directory_lock(directory):
        has_new = receipt.exists() or receipt.is_symlink()
        has_legacy = legacy_receipt.exists() or legacy_receipt.is_symlink()
        if has_new and has_legacy:
            raise ValueError(f"conflicting install receipts for {binary}: {receipt.name} and {legacy_receipt.name}")
        if not has_new and has_legacy:
            target_receipt, prefix = legacy_receipt, "gordan-install-v1"
        else:
            target_receipt, prefix = receipt, "gordon-install-v1"
        if regular_file(target_receipt).read_text("ascii") != _receipt(binary, prefix=prefix):
            raise ValueError(f"refusing to remove an unrecognized or modified file: {binary}")
        binary.unlink()
        target_receipt.unlink()
    print(f"Uninstalled {binary}")
