"""Scaffolding, dependency edits and self-contained source distributions."""

from __future__ import annotations

import re
import shutil
import tempfile
import tomllib
from pathlib import Path

from .artifacts import directory_lock, ensure_directory, generate, write_project
from .project import (LEGACY_LOCK, LEGACY_MANIFEST, MANIFEST, Package, Project, canonical,
                      check_name, directory_link, fingerprint, literal, manifest_name, read_package,
                      regular_file, relative_path, resolve, source_files)


def _manifest(name: str, version: str, deps: dict[str, str], native: dict[str, list[str]] | None = None) -> str:
    lines = ["[package]", f"name = {literal(name)}", f"version = {literal(version)}",
             "", "[dependencies]"]
    lines.extend(f"{key} = {{ path = {literal(path)} }}" for key, path in sorted(deps.items()))
    if native:
        lines.extend(["", "[native]"])
        lines.extend(f"{key} = {literal(names)}" for key, names in native.items() if names)
    return "\n".join(lines) + "\n"


def scaffold(directory: Path, *, new: bool, library: bool, name: str | None) -> None:
    if directory_link(directory):
        raise ValueError(f"refusing symlink: {directory}")
    root = canonical(directory, strict=False)
    try:
        name = check_name(root.name if name is None else name)
    except ValueError as exc:
        if name is not None:
            raise
        raise ValueError(f"{exc}. Keep the directory name and pass --name hello to set the package name.") from exc
    if new and root.exists():
        raise ValueError(f"{root} already exists (try 'gordon init' in an empty directory)")
    if library:
        stem = name.replace("-", "_")
        function = f"{stem}_answer"
        # Suite discovery checks the final name segment, even in src/.
        if function.startswith(("test_", "bench_")):
            function = f"{stem}::answer"
        files = {
            "src/lib.gd": f"fn {function}() -> i64 {{\n    return 42;\n}}\n",
            "tests/smoke.gd": f"fn test_{stem}_answer() {{\n    assert({function}() == 42);\n}}\n",
        }
    else:
        files = {"src/main.gd": 'fn main() -> i64 {\n    println("Hello, world!");\n    return 0;\n}\n'}
    files[MANIFEST] = _manifest(name, "0.1.0", {})
    root.mkdir(parents=True, exist_ok=not new)
    with directory_lock(root):
        ignore = root / ".gitignore"
        if not ignore.exists() and not ignore.is_symlink():
            files[".gitignore"] = "/target/\n"
        for relative in {*files, LEGACY_MANIFEST, LEGACY_LOCK, "src/main.gd", "src/lib.gd"}:
            path = root / relative
            if directory_link(path.parent) or path.is_symlink() or path.exists():
                raise ValueError(f"refusing to overwrite existing project files: {path}")
        for parent in {Path(path).parent for path in files}:
            ensure_directory(root / parent)
        for relative, content in files.items():
            with (root / relative).open("x", encoding="utf-8", newline="\n") as output:
                output.write(content)
    print(f"Created {'library' if library else 'binary'} {name} in {root}")


def edit_dependency(text: str, name: str, path: str | None, *, update: bool = False,
                    manifest: str = MANIFEST) -> str:
    # Only splice simple entries and confirm the entire parsed document afterwards.
    # This keeps comments and unrelated formatting intact without a second TOML parser.
    expected = tomllib.loads(text)
    deps = expected.setdefault("dependencies", {})
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    if path is not None and not update:
        if name in deps:
            raise ValueError(f"duplicate dependency {name}")
        deps[name] = {"path": path}
        entry = f"{name} = {{ path = {literal(path)} }}{newline}"
        for i, line in enumerate(lines):
            if re.fullmatch(r"\s*\[\s*dependencies\s*\]\s*(?:#.*)?\s*", line):
                if not line.endswith("\n"):
                    lines[i] += newline
                lines.insert(i + 1, entry)
                break
        else:
            lines.extend([newline, "[dependencies]", newline, entry])
    else:
        if name not in deps:
            raise ValueError(f"unknown dependency {name}")
        key = rf"""^\s*(?:{name}|"{name}"|'{name}')\s*=\s*\{{"""
        if path is None:
            del deps[name]
            for i, line in enumerate(lines):
                if re.match(key, line):
                    del lines[i]
                    break
        else:
            old = deps[name]["path"]
            deps[name]["path"] = path
            prefix = key + r"""\s*(?:path|"path"|'path')\s*=\s*["']"""
            for i, line in enumerate(lines):
                match = re.match(prefix, line)
                if match and line.startswith(old, match.end()):
                    start = match.end()
                    lines[i] = line[:start] + path + line[start + len(old):]
                    break
    edited = "".join(lines)
    try:
        if tomllib.loads(edited) == expected:
            return edited
    except tomllib.TOMLDecodeError:
        pass
    raise ValueError(f"cannot safely edit {manifest}, use one inline path entry per dependency")


def change_dependency(root: Path, name: str | None, path: Path | None) -> None:
    manifest = manifest_name(root)
    text = regular_file(root / manifest).read_bytes().decode()
    read_package(root, text)
    relative = None
    if path is not None:
        dependency = read_package(canonical(path))
        if name is not None and name != dependency.name:
            raise ValueError(f"expected package {name}, found {dependency.name}")
        name = dependency.name
        relative = relative_path(dependency.root, root)
    edited = edit_dependency(text, check_name(name), relative, manifest=manifest)
    write_project(resolve(root, edited), manifest=edited)
    print(f"{'Added' if path is not None else 'Removed'} {name}")


def copy_package(pkg: Package, target: Path, deps: dict[str, str], *, extras: bool = False) -> None:
    """Copy only source distribution files, with explicit rebased dependencies."""
    target.mkdir(parents=True)
    native = pkg.native_paths() if pkg.c_sources else None
    (target / MANIFEST).write_text(_manifest(pkg.name, pkg.version, deps, native), "utf-8", newline="\n")
    files = [*pkg.files, *pkg.c_sources, *pkg.c_headers]
    if extras:
        for directory in ("tests", "benches"):
            files.extend(source_files(pkg.root / directory))
    for name in ("README.md", "LICENSE", "LICENSE.md"):
        path = pkg.root / name
        if path.exists() or path.is_symlink():
            files.append(regular_file(path))
    for path in files:
        output = target / path.relative_to(pkg.root)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, output)


def export(project: Project, destination: Path) -> Project:
    """Rebase all edges, including shared transitive dependencies, inside one tree."""
    for pkg in project.packages.values():
        is_root = pkg == project.package
        target = destination if is_root else destination / "vendor" / pkg.name
        prefix = "vendor" if is_root else ".."
        deps = {name: f"{prefix}/{name}" for name in pkg.dependencies}
        copy_package(pkg, target, deps, extras=is_root)
    snapshot = resolve(destination, confined=True)
    write_project(snapshot)
    return snapshot


def export_destination(project: Project, path: Path) -> Path:
    destination = canonical(path, strict=False)
    for pkg in project.packages.values():
        if any(destination.is_relative_to(pkg.root / d) for d in ("src", "tests", "benches")):
            raise ValueError(f"cannot export into a source directory: {path}")
    return destination


def vendor(project: Project, directory: Path) -> None:
    if directory.exists() or directory_link(directory):
        raise ValueError(f"destination already exists: {directory}")
    destination = export_destination(project, directory)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        staging = Path(temporary) / "package"
        export(project, staging)
        staging.rename(destination)
    print(f"Exported {destination}")


def write_archive(output: Path, prefix: str, root: Path, files: list[Path], *, ustar: bool = False) -> None:
    """Use stable metadata and a single package directory, independent of the source path."""
    import gzip
    import tarfile

    archive_format = tarfile.USTAR_FORMAT if ustar else tarfile.PAX_FORMAT
    with output.open("wb") as stream, gzip.GzipFile(
        filename="", fileobj=stream, mode="wb", mtime=0
    ) as compressed, tarfile.open(fileobj=compressed, mode="w|", format=archive_format) as tar:
        for file in files:
            info = tarfile.TarInfo(f"{prefix}/{file.relative_to(root).as_posix()}")
            info.size = regular_file(file).stat().st_size
            with file.open("rb") as source:
                tar.addfile(info, source)


def package(project: Project) -> None:
    root = project.package
    prefix = f"{root.name}-{root.version}"
    with tempfile.TemporaryDirectory() as temporary:
        staging = Path(temporary) / prefix
        export(project, staging)
        files = sorted((p for p in staging.rglob("*") if p.is_file()), key=lambda p: p.parts)
        key = fingerprint(files, staging.parent)
        output = generate(root.root, f"{prefix}.tar.gz", key,
                          lambda path: write_archive(path, prefix, staging, files))
    print(f"Packaged {output}")
