"""Select packages from a virtual manifest and run the ordinary project commands."""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Callable
from contextlib import chdir
from pathlib import Path

from .artifacts import LEGACY_TARGET, TARGET
from .project import (LEGACY_LOCK, LEGACY_MANIFEST, LOCK, MANIFEST, ManifestConflictError, Package,
                      find_root, manifest_name, read_package, regular_file,
                      require_workspace_selection, resolve)
from .targets import absolute_drivers


def _manifest(root: Path) -> dict:
    path = regular_file(root / manifest_name(root))
    try:
        return tomllib.loads(path.read_text("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def require_selection() -> None:
    require_workspace_selection()


def _child(root: Path, relative: Path) -> Path:
    if not relative.parts or relative.anchor or ".." in relative.parts:
        raise ValueError(f"expected a relative path below {root}: {relative}")
    path = root
    for part in relative.parts:
        if path != root:
            for name in (MANIFEST, LEGACY_MANIFEST):
                candidate = path / name
                if candidate.is_symlink() or candidate.exists():
                    raise ValueError(f"workspace path crosses another project: {candidate}")
        path /= part
        if path.is_symlink():
            raise ValueError(f"refusing symlink in workspace path: {path}")
    return path


def _members(names: list[str] | None) -> list[Package]:
    try:
        current = find_root(Path.cwd())
    except ManifestConflictError:
        raise
    except ValueError as exc:
        raise ValueError(f"no [workspace] found for {Path.cwd()}") from exc
    root = current
    data = _manifest(root)
    if "workspace" not in data:
        try:
            root = find_root(current.parent)
        except ManifestConflictError:
            raise
        except ValueError as exc:
            raise ValueError(f"no [workspace] found for {current}") from exc
        data = _manifest(root)
    if "workspace" not in data:
        raise ValueError(f"no [workspace] found for {current}")
    root_manifest = root / manifest_name(root)
    table = data["workspace"]
    if data.keys() != {"workspace"} or not isinstance(table, dict) or table.keys() != {"members"}:
        raise ValueError(f"{root_manifest}: virtual root supports only [workspace] members")
    entries = table["members"]
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{root_manifest}: workspace members must be a non-empty list of directories")

    paths = set()
    packages = {}
    for entry in entries:
        if (not isinstance(entry, str) or not entry.strip()
                or any(c in entry for c in "\x00*?[]")):
            raise ValueError(f"{root_manifest}: invalid workspace member {entry!r}")
        path = _child(root, Path(entry))
        if not path.is_dir():
            raise ValueError(f"missing workspace member directory: {path}")
        if path in paths:
            raise ValueError(f"duplicate workspace member directory: {path}")
        paths.add(path)
        package = read_package(path)
        if package.name in packages:
            raise ValueError(f"duplicate workspace package {package.name}: "
                             f"{packages[package.name].root} and {path}")
        packages[package.name] = package
    if current != root and current not in paths:
        raise ValueError(f"{current} is not a member of workspace {root}")
    if names is None:
        return list(packages.values())
    for name in names:
        if name not in packages:
            raise ValueError(f"unknown workspace package {name!r}, available: {', '.join(packages)}")
    return [pkg for name, pkg in packages.items() if name in names]


def _check_outputs(package: Package, output: Path | None, trace: Path | None) -> None:
    if output is not None and output == trace:
        raise ValueError("-o and --emit-smt must use different paths")
    for path in (output, trace):
        if path is None:
            continue
        destination = _child(package.root, path)
        if (path.name in {MANIFEST, LOCK, LEGACY_MANIFEST, LEGACY_LOCK} or path.suffix == ".gd"
                or path == TARGET.parent or path.is_relative_to(TARGET)
                or path.is_relative_to(LEGACY_TARGET)):
            raise ValueError(f"refusing to overwrite a project input or managed output: {path}")
        if path == trace and destination.exists():
            raise ValueError(f"--emit-smt requires a new directory: {destination}")
        if path == output and destination.exists():
            regular_file(destination)
        if not destination.parent.is_dir():
            raise ValueError(f"missing output directory: {destination.parent}")


def run(command: str, names: list[str] | None, invoke: Callable[[], int], *,
        output: Path | None = None, trace: Path | None = None, binary_option: str | None = None) -> int:
    members = _members(names)
    if binary_option and not any(pkg.kind == "bin" for pkg in members):
        raise ValueError(f"{binary_option} requires a binary package in the workspace selection")
    if len(members) > 1 and (output or trace):
        raise ValueError("select one --package NAME for -o/--output or --emit-smt")
    # Validate selected graphs before an earlier member can update its lock.
    if len(members) > 1 and command not in {"clean", "fmt", "doc"}:
        for package in members:
            resolve(package.root)
    if command == "fmt":
        from .fmt import source_paths

        # A nested, unlisted project may own files inside src/, tests/ or benches/.
        for package in members:
            for source in source_paths([str(package.root)], include_suites=True):
                _child(package.root, source.relative_to(package.root))
    with absolute_drivers():
        for package in members:
            print(f"[{command}] {package.name}", file=sys.stderr, flush=True)
            with chdir(package.root):
                # An earlier test or benchmark may have moved a later member.
                if Path.cwd() != package.root:
                    raise ValueError(f"workspace member moved: {package.root}")
                regular_file(package.root / package.manifest)
                _check_outputs(package, output, trace)
                status = invoke()
                sys.stdout.flush()
            if status:
                return status
    return 0
