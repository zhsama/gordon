"""Atomic package file updates and ownership checks for target/gordon."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .project import (LEGACY_LOCK, LEGACY_LOCK_HEADER, LOCK, MANIFEST, Project, directory_link,
                      file_hash, lock_header, lock_name, regular_file)

TARGET = Path("target/gordon")
LEGACY_TARGET = Path("target/gordan")
STAMP = ".gordon-cache"


if os.name == "nt":
    import ctypes
    import stat
    from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPVOID

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = (LPVOID, BOOL, LPCWSTR)
    _kernel32.CreateMutexW.restype = HANDLE
    _kernel32.WaitForSingleObject.argtypes = (HANDLE, DWORD)
    _kernel32.WaitForSingleObject.restype = DWORD
    _kernel32.ReleaseMutex.argtypes = (HANDLE,)
    _kernel32.CloseHandle.argtypes = (HANDLE,)
    _INFINITE = 0xFFFFFFFF
    _WAIT_ABANDONED = 0x80

    @contextmanager
    def directory_lock(directory: Path) -> Iterator[None]:
        """Share one kernel mutex across path aliases without creating lock files."""
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT:
            raise ValueError(f"expected a directory without symlinks: {directory}")
        name = rf"Global\Gordon.{info.st_dev:x}.{info.st_ino:x}"
        handle = _kernel32.CreateMutexW(None, False, name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # An abandoned mutex grants ownership after the previous process exited.
            if _kernel32.WaitForSingleObject(handle, _INFINITE) not in (0, _WAIT_ABANDONED):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not os.path.samestat(info, directory.lstat()):
                    raise ValueError(f"directory changed while acquiring lock: {directory}")
                yield
            finally:
                if not _kernel32.ReleaseMutex(handle):
                    raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _kernel32.CloseHandle(handle)
else:
    import fcntl

    @contextmanager
    def directory_lock(directory: Path) -> Iterator[None]:
        """Lock the stable directory inode, never a file replaced by a writer."""
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def ensure_directory(path: Path) -> None:
    if directory_link(path):
        raise ValueError(f"refusing symlink: {path}")
    path.mkdir(exist_ok=True)


@contextmanager
def staged(path: Path, *, replace: bool = True) -> Iterator[Path]:
    """Create the temporary output on the destination filesystem for atomic replace."""
    import tempfile

    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        output = Path(directory) / path.name
        yield output
        regular_file(output)
        if replace:
            output.replace(path)
        else:
            os.link(output, path)


def write_project(project: Project, *, locked: bool = False, manifest: str | None = None) -> None:
    root = project.package.root
    manifest_file = project.package.manifest
    lock_file = lock_name(root, manifest_file)
    other_lock = LEGACY_LOCK if lock_file == LOCK else LOCK
    if (root / other_lock).is_symlink() or (root / other_lock).exists():
        raise ValueError(
            f"conflicting lockfile {root / other_lock} alongside {manifest_file}; "
            f"keep only {lock_file} paired with {manifest_file} and run 'gordon lock'"
        )
    path = root / lock_file
    expected_header = lock_header(manifest_file).encode()
    old = None
    if path.exists() or path.is_symlink():
        old = regular_file(path).read_bytes()
        # Accept a legacy header in gordon.lock for unlocked regeneration after manual rename,
        # while still rejecting it under --locked because old != new.
        legacy_header = manifest_file == MANIFEST and old.startswith(LEGACY_LOCK_HEADER.encode())
        if not old.startswith(expected_header) and not legacy_header:
            raise ValueError(f"refusing to overwrite unrecognized {path}")
    new = project.lock_text().encode()
    if locked and old != new:
        raise ValueError(f"{path} is missing or stale, review dependencies and run 'gordon lock'")
    if manifest is None:
        if old != new:
            with staged(path, replace=old is not None) as output:
                output.write_bytes(new)
        return

    # Readers hold the same directory lock. Keep the original inodes until
    # both replacements succeed so a failed second rename can be rolled back.
    original = regular_file(root / manifest_file)
    import tempfile

    with tempfile.TemporaryDirectory(dir=root) as temp:
        directory = Path(temp)
        edited = directory / manifest_file
        edited.write_bytes(manifest.encode())
        edited.chmod(original.stat().st_mode & 0o777)
        if old == new:
            edited.replace(original)
            return
        pending = directory / lock_file
        pending.write_bytes(new)
        os.link(original, directory / "old.toml")
        if old is not None:
            os.link(path, directory / "old.lock")
        try:
            edited.replace(original)
            if old is None:
                os.link(pending, path)
            else:
                pending.replace(path)
        except BaseException:
            if not edited.exists():
                os.replace(directory / "old.toml", original)
            if old is not None and not pending.exists():
                os.replace(directory / "old.lock", path)
            elif old is None and path.exists() and path.samefile(pending):
                path.unlink()
            raise


def _stamp(path: Path) -> Path:
    return path.with_name("." + path.name + STAMP)


def _previous(path: Path) -> tuple[str, str] | None:
    stamp = _stamp(path)
    if not stamp.exists() and not stamp.is_symlink():
        if path.exists() or path.is_symlink():
            raise ValueError(f"refusing to overwrite unmanaged {path}")
        return None
    lines = regular_file(stamp).read_text("ascii").splitlines()
    if len(lines) not in (1, 2) or not all(re.fullmatch("[0-9a-f]{64} [0-9a-f]{64}", line)
                                         for line in lines):
        raise ValueError(f"invalid build cache stamp: {stamp}")
    if not path.exists() and not path.is_symlink():
        return None
    actual = file_hash(regular_file(path))
    for line in lines:
        key, digest = line.split()
        if digest == actual:
            return key, digest
    raise ValueError(f"generated file was modified, move it aside before continuing: {path}")


def _write_stamp(path: Path, text: str) -> None:
    stamp = _stamp(path)
    with staged(stamp, replace=stamp.exists()) as output:
        output.write_text(text, "ascii", newline="\n")


def generate(root: Path, name: str, key: str | None, produce: Callable[[Path], None],
             *, force: bool = False) -> Path:
    """Keep a previous working output intact when the compiler fails."""
    ensure_directory(root / "target")
    ensure_directory(root / TARGET)
    path = root / TARGET / name
    previous = _previous(path)
    if previous and previous[0] == key and not force:
        return path
    with staged(path, replace=previous is not None) as output:
        produce(output)
        digest = file_hash(regular_file(output))
        if _previous(path) != previous:
            raise ValueError(f"build output changed during generation: {path}")
        # Until the atomic rename, either generation may survive an interruption.
        # Only the record matching the actual file can be used as a cache hit.
        # Uncached builds still need an ownership record for rebuild and clean.
        current = f"{key or digest} {digest}\n"
        fallback = f"{previous[0]} {previous[1]}\n" if previous and previous[1] != digest else ""
        _write_stamp(path, current + fallback)
    if fallback:
        _write_stamp(path, current)
    return path


def clean(root: Path) -> int:
    directory = root / TARGET
    if directory_link(root / "target") or directory_link(directory):
        raise ValueError(f"refusing to clean through a symlink: {directory}")
    removed = 0
    for stamp in directory.glob(".*" + STAMP):
        name = stamp.name[1:-len(STAMP)]
        if not re.fullmatch("[A-Za-z_][A-Za-z_0-9.-]*", name):
            continue
        path = directory / name
        if _previous(path) is not None:
            path.unlink()
            removed += 1
        stamp.unlink()
    if directory.is_dir() and not any(directory.iterdir()):
        directory.rmdir()
    return removed
