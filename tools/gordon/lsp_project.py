"""Resolve a package without writing it, then check its in-memory overlays."""

import logging
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

from . import lint, project, workspace
from .lsp_document import Document

Documents = dict[Path, Document]


def has_manifest(root: Path) -> bool:
    legacy = getattr(project, "LEGACY_MANIFEST", "gordan.toml")
    return (root / project.MANIFEST).is_file() or (root / legacy).is_file() or (root / legacy).is_symlink()


def source_area(path: Path) -> Path | None:
    root = next((p for p in path.parents if has_manifest(p)), None)
    if root:
        area = root / path.relative_to(root).parts[0]
        if area.name in ("src", "tests", "benches"):
            return area
    return None


def source_root(path: Path) -> Path | None:
    area = source_area(path)
    return area.parent if area else None


def package_paths(resolved: project.Project, opened: Documents, suites: tuple[str, ...] = ()) -> set[Path]:
    root = resolved.package.root
    files = set(resolved.sources())
    dirs = {pkg.root / "src" for pkg in resolved.packages.values()}
    for suite in suites:
        files.update(project.source_files(root / suite))
        dirs.add(root / suite)
    # New, as yet unsaved modules aren't in the manifest resolver's disk listing.
    files.update(p for p in opened if p.suffix == ".gd" and not dirs.isdisjoint(p.parents))
    return files


def source_paths(path: Path, opened: Documents) -> set[Path]:
    area = source_area(path)
    if area is None:
        return {path}
    suites = () if area.name == "src" else (area.name,)
    return package_paths(project.resolve(area.parent), opened, suites) | {path}


def workspace_packages(folders: set[Path], *, strict: bool) -> set[Path]:
    packages = set()
    for root in folders:
        if not has_manifest(root):
            continue
        try:
            # The CLI selects members relative to process cwd. Never change it
            # while diagnostics may be running in another thread.
            manifest = workspace._manifest(root)
            if "workspace" not in manifest:
                packages.add(root)
                continue
            table = manifest["workspace"]
            if (manifest.keys() != {"workspace"} or not isinstance(table, dict)
                    or table.keys() != {"members"} or not isinstance(table["members"], list)
                    or not table["members"]):
                raise ValueError(f"Invalid workspace manifest in {root}")
            for entry in table["members"]:
                if not isinstance(entry, str) or not entry.strip() or any(c in entry for c in "\x00*?[]"):
                    if strict:
                        raise ValueError(f"Invalid workspace member in {root}")
                    continue
                packages.add(workspace._child(root, Path(entry)))
        except (OSError, ValueError):
            if strict:
                raise
    return packages


def workspace_paths(folders: set[Path], opened: Documents) -> set[Path]:
    """Discover projects only from explicit folders, manifest entries and open sources."""
    roots = {folder for folder in folders if has_manifest(folder)}
    packages = workspace_packages(roots, strict=False)
    files = set()
    for path in opened:
        if path.suffix != ".gd" or (folders and folders.isdisjoint(path.parents)):
            continue
        root = source_root(path)
        if root and roots.isdisjoint(path.parents):
            if not folders or not folders.isdisjoint(root.parents):
                packages.add(root)
        elif root and root not in packages and root not in roots:
            # An unlisted package under a virtual root isn't a workspace member.
            continue
        files.add(path)

    for root in packages:
        try:
            files.update(package_paths(project.resolve(root), opened, ("tests", "benches")))
        except (OSError, ValueError):
            # A broken manifest must not hide open buffers or other projects.
            continue
    return files


def caller_paths(declaration: Path, folders: set[Path], opened: Documents, *,
                 strict: bool) -> Iterator[tuple[Path, set[Path]]]:
    """Yield each source directory and the compilation unit it uses to resolve names."""
    area = source_area(declaration)
    if not area or area.name != "src":
        return
    pending = workspace_packages(folders, strict=strict)
    pending.add(area.parent)
    pending.update(root for path in opened if (root := source_root(path)))
    visited = set()
    while pending:
        root = pending.pop()
        visited.add(root)
        try:
            resolved = project.resolve(root)
            sources = package_paths(resolved, opened)
            if declaration not in sources:
                continue
            # An intermediate library may have callers in its own suites even
            # when it isn't an explicit workspace member.
            pending.update(pkg.root for pkg in resolved.packages.values()
                           if pkg.dependencies and pkg.root not in visited)
            yield root / "src", sources
            for suite in ("tests", "benches"):
                files = package_paths(resolved, opened, (suite,))
                if files != sources:
                    yield root / suite, files
        except (OSError, ValueError):
            if strict:
                raise


def vendored(area: Path | None) -> bool:
    root = area.parent if area else None
    if not root or root.parent.name != "vendor":
        return False
    parent = root.parent.parent
    if not has_manifest(parent):
        return False
    try:
        if "package" not in workspace._manifest(parent):
            return False
        # Exports use vendor/name, registry imports use vendor/name-version.
        # Ordinary path dependencies also have checksums in gordon.lock.
        pkg = project.read_package(root)
    except (OSError, ValueError):
        return False
    return root.name in (pkg.name, f"{pkg.name}-{pkg.version}")


def read_document(path: Path, opened: Documents) -> Document:
    return opened.get(path) or Document(path.as_uri(), path.read_bytes().decode("utf-8"))


def diagnostic(doc: Document, message: str, line=1, column=1) -> dict:
    return {"severity": 1, "source": "gordonc", "message": message,
            "range": doc.compiler_span(line, column)}


def check(files: set[Path], opened: Documents, results: dict[str, list], lint_mode: str) -> None:
    compiler = os.environ.get("GORDONC", "gordonc")
    with tempfile.TemporaryDirectory(prefix="gordon-lsp-") as temp:
        originals = {}
        for i, path in enumerate(sorted(files)):
            actual = path
            if path in opened:
                actual = Path(temp) / str(i) / path.name
                actual.parent.mkdir()
                actual.write_bytes(opened[path].text.encode("utf-8"))
            originals[str(actual)] = path
        enabled = lint_mode != "off"
        run = subprocess.run(
            [compiler, "--dump-ir" if enabled else "--check", "--lib", *originals],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if enabled else subprocess.DEVNULL,
            stderr=subprocess.PIPE, timeout=5, check=False,
        )
        if not run.returncode and enabled:
            selected = {name for name, path in originals.items() if path in opened}
            try:
                warnings = lint.analyze(run.stdout, selected, unused=lint_mode == "unused")
            except ValueError as exc:
                # A lint limit (e.g. JSON nesting) must not become a compiler error.
                logging.getLogger(__name__).warning("%s", exc)
                return
            for warning in warnings:
                doc = opened[originals[warning["file"]]]
                item = {"severity": 2, "source": "gordon lint", "code": warning["code"],
                        "message": warning["message"],
                        "range": doc.compiler_span(warning["line"], warning["column"])}
                # Distinct type arguments can instantiate the same source statement.
                if item not in results[doc.uri]:
                    results[doc.uri].append(item)
            return
        errors = run.stderr.decode("utf-8", "replace")
        matched = False
        for line in errors.splitlines():
            match = re.fullmatch(r"(.+?):([0-9]+):([0-9]+): error: (.+)", line)
            if not match or match[1] not in originals:
                continue
            doc = read_document(originals[match[1]], opened)
            item = diagnostic(doc, match[4], int(match[2]), int(match[3]))
            entries = results.setdefault(doc.uri, [])
            if item not in entries:
                entries.append(item)
            matched = True
        if run.returncode and not matched:
            for actual, original in originals.items():
                errors = errors.replace(actual, str(original))
            raise ValueError(errors.strip()[:2000] or f"gordonc exited with status {run.returncode}")


def diagnose(opened: Documents, cancelled, lint_mode: str) -> dict[str, list]:
    results = {doc.uri: [] for doc in opened.values()}
    checked = set()
    for path, doc in opened.items():
        if cancelled():
            break
        try:
            if path in checked:
                continue
            files = source_paths(path, opened)
            check(files, opened, results, lint_mode)
            checked.update(files)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            message = "gordonc timed out" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            results[doc.uri].append(diagnostic(doc, message))
    return results


class Diagnostics:
    """One compiler at a time. An edit supersedes the entire package snapshot."""

    def __init__(self, publish):
        self.publish = publish
        self.pending = None
        self.stopped = False
        self.condition = threading.Condition()
        self.thread = threading.Thread(target=self.run)
        self.thread.start()

    def refresh(self, opened: Documents, lint_mode: str):
        with self.condition:
            self.pending = opened.copy(), lint_mode
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopped = True
            self.condition.notify()
        self.thread.join()

    def cancelled(self):
        with self.condition:
            return self.stopped or self.pending is not None

    def run(self):
        previous = {}
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.stopped or self.pending is not None)
                if self.stopped:
                    return
                snapshot, lint_mode = self.pending
                self.pending = None
            try:
                results = diagnose(snapshot, self.cancelled, lint_mode)
            except Exception:
                logging.getLogger(__name__).exception("Failed to check Gordon sources")
                continue
            versions = {doc.uri: doc.version for doc in snapshot.values()}
            with self.condition:
                if self.stopped or self.pending is not None:
                    continue
                current = {}
                for uri in sorted(results.keys() | previous.keys()):
                    params = {"uri": uri, "diagnostics": results.get(uri, [])}
                    if uri in versions:
                        params["version"] = versions[uri]
                    if params != previous.get(uri):
                        try:
                            self.publish(params)
                        except BrokenPipeError:
                            return
                    if uri in results:
                        current[uri] = params
                previous = current
