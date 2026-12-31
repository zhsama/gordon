"""Install, upgrade and uninstall managed Gordan SDK prefixes with rollback."""

from __future__ import annotations

from contextlib import contextmanager, suppress
import hashlib
import os
from pathlib import Path
import shutil
import signal
import stat
import threading

from .artifacts import directory_lock
from .project import canonical, directory_link, file_hash
from .sdk_payload import (RECEIPT, RELEASE_RE, SUFFIX, SYMLINKS, defer_signals, finalize_staging,
                          host_tags, precheck_source, stage_payload, temp_dir, verify_candidate)


def _expected_uid(uid: int | None) -> int | None:
    if not hasattr(os, "geteuid"):
        return None
    return os.geteuid() if uid is None else uid


def _check_owner(path: Path, uid: int | None) -> os.stat_result:
    st = path.lstat()
    if uid is not None and st.st_uid != uid:
        raise PermissionError(f"refusing to modify path owned by uid {st.st_uid} (current euid {uid}): {path}")
    return st


def _check_ancestors(raw: Path, uid: int | None) -> None:
    if directory_link(raw):
        raise PermissionError(f"refusing symlinked prefix: {raw}")
    for ancestor in raw.parents:
        if ancestor == ancestor.parent:
            break
        if directory_link(ancestor) and uid is not None and ancestor.lstat().st_uid not in (0, uid):
            raise PermissionError(f"refusing prefix beneath foreign symlinked directory: {ancestor}")


def _check_confined_subdir(resolved_prefix: Path, name: str, uid: int | None) -> Path | None:
    raw_sub = resolved_prefix / name
    if directory_link(raw_sub):
        _check_owner(raw_sub, uid)
        if not raw_sub.exists():
            raise PermissionError(f"refusing dangling symlinked {name} directory: {raw_sub}")
        target = canonical(raw_sub)
        if target == resolved_prefix or not target.is_relative_to(resolved_prefix):
            raise PermissionError(f"refusing symlinked {name} directory escaping prefix: {raw_sub} -> {target}")
        if not target.is_dir():
            raise ValueError(f"expected a directory: {raw_sub}")
        cur = resolved_prefix
        for part in target.relative_to(resolved_prefix).parts:
            cur = cur / part
            _check_owner(cur, uid)
        if os.name != "nt" and not os.access(target, os.W_OK | os.X_OK):
            raise PermissionError(f"directory is not writable: {target}")
        return target
    try:
        st = raw_sub.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"expected a directory: {raw_sub}")
    if uid is not None and st.st_uid != uid:
        raise PermissionError(f"refusing to modify path owned by uid {st.st_uid} (current euid {uid}): {raw_sub}")
    if os.name != "nt" and not os.access(raw_sub, os.W_OK | os.X_OK):
        raw_sub.lstat()
        raise PermissionError(f"directory is not writable: {raw_sub}")
    return raw_sub


def _record_created(created_dirs: dict[Path, os.stat_result] | None, path: Path) -> None:
    if created_dirs is None:
        return
    with suppress(OSError):
        st = path.lstat()
        if stat.S_ISDIR(st.st_mode):
            created_dirs[path] = st


def _resolve_prefix(
    prefix: Path, uid: int | None, *, create: bool, created_dirs: dict[Path, os.stat_result] | None = None
) -> tuple[Path, Path, Path]:
    raw = Path(os.path.abspath(prefix.expanduser()))
    _check_ancestors(raw, uid)
    try:
        raw_st = raw.lstat()
    except FileNotFoundError:
        raw_st = None
    if raw_st is not None:
        if not stat.S_ISDIR(raw_st.st_mode):
            raise ValueError(f"prefix is not a directory: {raw}")
        if uid is not None and raw_st.st_uid != uid:
            raise PermissionError(f"refusing to modify path owned by uid {raw_st.st_uid} (current euid {uid}): {raw}")
    else:
        if not create:
            raise ValueError(f"installation prefix does not exist: {raw}")
        pending = [raw]
        ancestor = raw.parent
        while not ancestor.exists():
            if directory_link(ancestor):
                raise PermissionError(f"refusing dangling symlinked directory: {ancestor}")
            pending.append(ancestor)
            if ancestor == ancestor.parent:
                break
            ancestor = ancestor.parent
        if uid is not None:
            st = ancestor.stat()
            sticky_tmp = bool(stat.S_ISDIR(st.st_mode) and (st.st_mode & stat.S_ISVTX) and (st.st_mode & stat.S_IWOTH))
            if st.st_uid != uid and not sticky_tmp:
                raise PermissionError(
                    f"ambiguous ownership of parent directory (uid {st.st_uid}, current euid {uid}): {ancestor}"
                )
        for directory in reversed(pending):
            try:
                directory.mkdir()
                _record_created(created_dirs, canonical(directory, strict=False))
            except FileExistsError:
                pass
        _check_owner(raw, uid)

    resolved = canonical(raw)
    names = ("lib",) if SUFFIX else ("lib", "bin")
    # Inspect existing subdirectories before creating missing ones (e.g. unwritable bin/).
    subdirs = {name: _check_confined_subdir(resolved, name, uid) for name in names}
    for name in names:
        if subdirs[name] is None:
            if not create:
                raise ValueError(f"missing directory under prefix: {resolved / name}")
            sub = resolved / name
            try:
                sub.mkdir()
                _record_created(created_dirs, sub)
            except FileExistsError:
                pass
            _check_owner(sub, uid)
            if os.name != "nt" and not os.access(sub, os.W_OK | os.X_OK):
                sub.lstat()
                raise PermissionError(f"directory is not writable: {sub}")
            subdirs[name] = sub

    lib_dir = subdirs["lib"]
    bin_dir = lib_dir if SUFFIX else subdirs["bin"]
    if not SUFFIX and (bin_dir == lib_dir or bin_dir.is_relative_to(lib_dir) or lib_dir.is_relative_to(bin_dir)):
        raise ValueError(f"conflicting lib and bin directories under prefix: {lib_dir} and {bin_dir}")
    return resolved, lib_dir, bin_dir


def _raise_walk_error(error: OSError) -> None:
    raise error


def installed_digest(root: Path) -> str:
    """Hash every relative path, directory and file inside an installed release."""
    digest = hashlib.sha256()

    def visit(directory: Path) -> None:
        for path in sorted(directory.iterdir()):
            if path == root / RECEIPT:
                continue
            if path.is_symlink() or directory_link(path) or not (path.is_file() or path.is_dir()):
                raise ValueError(f"unexpected installation entry: {path}")
            digest.update(os.fsencode(path.relative_to(root)) + b"\0")
            if path.is_dir():
                digest.update(b"dir\0")
                visit(path)
            else:
                digest.update(file_hash(path).encode("ascii") + b"\0")

    visit(root)
    return digest.hexdigest() + "\n"


def _walk_owned_tree(root: Path, uid: int | None, *, prepare_remove: bool = False) -> None:
    st = _check_owner(root, uid)
    if directory_link(root) or stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"expected a regular installation directory: {root}")
    if prepare_remove and (st.st_mode & 0o700) != 0o700:
        os.chmod(root, st.st_mode | 0o700)
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False, onerror=_raise_walk_error):
        dp = Path(dirpath)
        for name in dirnames:
            sub = dp / name
            sst = _check_owner(sub, uid)
            if directory_link(sub) or stat.S_ISLNK(sst.st_mode) or not stat.S_ISDIR(sst.st_mode):
                raise ValueError(f"unexpected installation entry: {sub}")
            if prepare_remove and (sst.st_mode & 0o700) != 0o700:
                os.chmod(sub, sst.st_mode | 0o700)
        for name in filenames:
            fp = dp / name
            fst = _check_owner(fp, uid)
            if fp.is_symlink() or stat.S_ISLNK(fst.st_mode) or not stat.S_ISREG(fst.st_mode):
                raise ValueError(f"unexpected installation entry: {fp}")
            # On POSIX, never chmod files so external hardlink partners preserve their mode.
            if prepare_remove and os.name == "nt":
                os.chmod(fp, fst.st_mode | 0o600)


def _remove_owned_tree(root: Path, uid: int | None) -> None:
    if not root.exists() and not directory_link(root):
        return
    _walk_owned_tree(root, uid, prepare_remove=True)
    shutil.rmtree(root)


@contextmanager
def _handle_sigterm():
    if not hasattr(signal, "SIGTERM") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def _on_sigterm(_signum, _frame):
        raise SystemExit("interrupted by SIGTERM")

    previous = signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGTERM, _on_sigterm)
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


_defer_signals = defer_signals


@contextmanager
def _try_directory_lock(directory: Path):
    """Acquire directory lock without blocking and confirm its inode is still live."""
    if os.name == "nt":
        import ctypes
        from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPVOID

        try:
            info = directory.lstat()
            is_link = directory_link(directory)
        except OSError:
            yield False
            return
        if is_link or not stat.S_ISDIR(info.st_mode):
            yield False
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (LPVOID, BOOL, LPCWSTR)
        kernel32.CreateMutexW.restype = HANDLE
        kernel32.WaitForSingleObject.argtypes = (HANDLE, DWORD)
        kernel32.WaitForSingleObject.restype = DWORD
        kernel32.ReleaseMutex.argtypes = (HANDLE,)
        kernel32.CloseHandle.argtypes = (HANDLE,)
        handle = kernel32.CreateMutexW(None, False, rf"Global\Gordan.{info.st_dev:x}.{info.st_ino:x}")
        if not handle:
            yield False
            return
        acquired = False
        try:
            if kernel32.WaitForSingleObject(handle, 0) in (0, 0x80):
                acquired = True
                try:
                    live = os.path.samestat(info, directory.lstat())
                except OSError:
                    live = False
                yield live
            else:
                yield False
        finally:
            if acquired:
                kernel32.ReleaseMutex(handle)
            kernel32.CloseHandle(handle)
        return

    import fcntl

    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        yield False
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            live = os.path.samestat(os.fstat(fd), directory.lstat())
        except OSError:
            live = False
        yield live
    finally:
        os.close(fd)


def _cleanup_created_dirs(created_dirs: dict[Path, os.stat_result], uid: int | None = None) -> None:
    if not created_dirs:
        return
    with _defer_signals():
        for directory, expected_st in sorted(created_dirs.items(), key=lambda item: len(item[0].parts), reverse=True):
            with suppress(OSError):
                current_st = directory.lstat()
                if (not stat.S_ISDIR(current_st.st_mode)
                        or (uid is not None and current_st.st_uid != uid)
                        or not os.path.samestat(expected_st, current_st)):
                    continue
                directory.rmdir()


def _cleanup_created_dirs_unlocked(
    prefix: Path, created_dirs: dict[Path, os.stat_result], uid: int | None
) -> None:
    """Clean newly created empty directories only when exclusivity can be proven without blocking."""
    if not created_dirs:
        return
    with _defer_signals():
        raw = Path(os.path.abspath(prefix.expanduser()))
        if directory_link(raw):
            return
        try:
            resolved = canonical(raw)
        except OSError:
            target = canonical(raw, strict=False)
            ancestors = {d: st for d, st in created_dirs.items() if d == target or target.is_relative_to(d)}
            _cleanup_created_dirs(ancestors, uid)
            return
        try:
            lib_dir = _check_confined_subdir(resolved, "lib", uid)
        except (OSError, ValueError):
            return
        if lib_dir is None:
            ancestors = {d: st for d, st in created_dirs.items() if d == resolved or resolved.is_relative_to(d)}
            _cleanup_created_dirs(ancestors, uid)
            return
        with _try_directory_lock(lib_dir) as locked:
            if locked:
                _cleanup_created_dirs(created_dirs, uid)


def _retire_cleanup(path: Path, uid: int | None, action_done: str) -> None:
    try:
        _remove_owned_tree(path, uid)
    except (OSError, ValueError) as exc:
        raise OSError(
            f"{action_done}, but could not remove retired directory {path}: {exc}; "
            f"close any running Gordan processes and remove {path} manually"
        ) from exc


def _verify_live_links(bin_dir: Path, target: Path, uid: int | None) -> None:
    for name in SYMLINKS:
        link = bin_dir / name
        if not link.is_symlink():
            raise ValueError(f"expected command symlink: {link}")
        _check_owner(link, uid)
        if canonical(link, strict=False) != target / "bin" / name:
            raise ValueError(f"command symlink points to unexpected target: {link} -> {link.readlink()}")


def _host_releases(lib_dir: Path) -> list[Path]:
    allowed = tuple(host_tags())
    return [
        p for p in sorted(lib_dir.iterdir())
        if not directory_link(p) and p.is_dir() and RELEASE_RE.fullmatch(p.name)
        and any(p.name.endswith("-" + tag) for tag in allowed)
    ]


def _find_existing(lib_dir: Path, bin_dir: Path, uid: int | None, preferred: str | None = None) -> Path:
    if SYMLINKS:
        seen: set[Path] = set()
        for name in SYMLINKS:
            link = bin_dir / name
            if not link.is_symlink():
                raise ValueError(f"refusing to modify a missing or unrelated command: {link}")
            _check_owner(link, uid)
            resolved = canonical(link, strict=False)
            candidate = resolved.parent.parent
            if (resolved.name != name or resolved.parent.name != "bin" or candidate.parent != lib_dir
                    or directory_link(candidate) or not candidate.is_dir() or directory_link(candidate / "bin")):
                raise ValueError(f"refusing to modify a missing or unrelated command: {link} -> {link.readlink()}")
            seen.add(candidate)
        if len(seen) != 1:
            raise ValueError(f"inconsistent command symlinks under {bin_dir}")
        old_target = next(iter(seen))
    else:
        matches = _host_releases(lib_dir)
        if preferred and (lib_dir / preferred) in matches:
            old_target = lib_dir / preferred
        elif len(matches) == 1:
            old_target = matches[0]
        elif not matches:
            raise ValueError(f"no existing Gordan installation found under {lib_dir}")
        else:
            raise ValueError(f"multiple Gordan installations under {lib_dir}; cannot select unambiguously")

    _walk_owned_tree(old_target, uid)
    receipt = old_target / RECEIPT
    if receipt.is_symlink() or not receipt.is_file():
        raise ValueError(f"missing or unsafe installation record for {old_target}")
    if receipt.read_bytes() != installed_digest(old_target).encode("ascii"):
        raise ValueError(
            f"installation has changed, keeping {old_target}; "
            "back up your edits or move the directory aside before retrying"
        )
    return old_target


def _replace_symlink(link: Path, destination: str | Path, token: str) -> None:
    tmp = link.parent / f".{link.name}.tmp-{token}"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(destination)
    try:
        os.replace(tmp, link)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def install(
    prefix: Path,
    *,
    root: Path,
    manifest: dict,
    source: Path | None = None,
    from_source: bool = False,
    sha256: str | None = None,
    frozen_x86: bool = False,
    expected_uid: int | None = None,
    _inject_failure: str | None = None,
) -> Path:
    uid = _expected_uid(expected_uid)
    with _handle_sigterm():
        kind = precheck_source(root, source, from_source=from_source, sha256=sha256)
        created_dirs: dict[Path, os.stat_result] = {}
        for _ in range(8):
            entered = False
            retry = False
            try:
                _, lib_dir, bin_dir = _resolve_prefix(prefix, uid, create=True, created_dirs=created_dirs)
                lib_stat = lib_dir.lstat()
                bin_stat = None if SUFFIX else bin_dir.lstat()
                with directory_lock(lib_dir):
                    entered = True
                    try:
                        if (not os.path.samestat(lib_stat, lib_dir.lstat())
                                or (bin_stat is not None and not os.path.samestat(bin_stat, bin_dir.lstat()))):
                            retry = True
                    except FileNotFoundError:
                        retry = True
                    if not retry:
                        try:
                            if kind == "source":
                                existing = lib_dir / manifest["RELEASE"]
                                if existing.exists() or directory_link(existing):
                                    raise ValueError(
                                        f"already installed at {existing}; use 'upgrade' to update safely"
                                    )
                            if not SYMLINKS:
                                existing_releases = _host_releases(lib_dir)
                                if existing_releases:
                                    raise ValueError(
                                        f"already installed at {existing_releases[0]}; use 'upgrade' to update safely"
                                    )
                            for name in SYMLINKS:
                                link = bin_dir / name
                                if link.is_symlink() or link.exists():
                                    if link.is_symlink():
                                        resolved = canonical(link, strict=False)
                                        if resolved.parent.name == "bin" and resolved.parent.parent.parent == lib_dir:
                                            raise ValueError(
                                                f"already installed at {resolved.parent.parent}; "
                                                "use 'upgrade' to update safely"
                                            )
                                    raise ValueError(f"refusing to replace existing command {link}")

                            token = f"{os.getpid()}-{os.urandom(4).hex()}"
                            staged = lib_dir / f".gordan-stage-{token}"
                            failed = lib_dir / f".gordan-failed-{token}"
                            planned_links: list[tuple[Path, Path]] = []
                            target: Path | None = None
                            renaming_target = False
                            published: Path | None = None
                            try:
                                release_name = stage_payload(kind, staged, root, source, manifest,
                                                             frozen_x86=frozen_x86)
                                target = lib_dir / release_name
                                if target.exists() or directory_link(target):
                                    raise ValueError(f"already installed at {target}; use 'upgrade' to update safely")
                                receipt = finalize_staging(staged, release_name, installed_digest)
                                if _inject_failure == "pre_cutover":
                                    raise ValueError("injected pre-cutover failure")
                                planned_links = [
                                    (bin_dir / name, Path(os.path.relpath(target / "bin" / name, bin_dir)))
                                    for name in SYMLINKS
                                ]
                                with temp_dir("gordan-verify-") as vdir:
                                    verify_candidate(staged / "bin" / ("gordan" + SUFFIX), staged, receipt, vdir,
                                                     installed_digest)
                                    if _inject_failure == "mid_cutover":
                                        raise OSError("injected mid-cutover failure")
                                    with _defer_signals():
                                        renaming_target = True
                                        staged.rename(target)
                                        published = target
                                        for link, rel in planned_links:
                                            link.symlink_to(rel)
                                    if _inject_failure == "post_verify":
                                        raise ValueError("injected post-cutover verification failure")
                                    _verify_live_links(bin_dir, target, uid)
                                    live_bin = target / "bin" if SUFFIX else bin_dir
                                    verify_candidate(live_bin / ("gordan" + SUFFIX), target, receipt, vdir,
                                                     installed_digest)
                            except BaseException:
                                with _defer_signals():
                                    for link, rel in planned_links:
                                        if link.is_symlink():
                                            with suppress(OSError):
                                                if link.readlink() == rel:
                                                    link.unlink(missing_ok=True)
                                    target_published = published is not None or (
                                        renaming_target and not staged.exists()
                                    )
                                    if (target_published and target is not None and target.exists()
                                            and not directory_link(target)):
                                        with suppress(OSError):
                                            target.rename(failed)
                                    for cleanup in (staged, failed):
                                        with suppress(OSError, ValueError):
                                            _remove_owned_tree(cleanup, uid)
                                raise
                        except BaseException:
                            _cleanup_created_dirs(created_dirs, uid)
                            raise
            except FileNotFoundError:
                if not entered:
                    continue
                raise
            except BaseException:
                if not entered:
                    _cleanup_created_dirs_unlocked(prefix, created_dirs, uid)
                raise
            if not retry:
                break
        else:
            _cleanup_created_dirs_unlocked(prefix, created_dirs, uid)
            raise OSError(f"installation prefix changed repeatedly while locking: {prefix}")

    assert target is not None
    out_bin = target / "bin" if SUFFIX else bin_dir
    print(f"Installed {release_name} in {out_bin}")
    return target


def upgrade(
    prefix: Path,
    *,
    root: Path,
    manifest: dict,
    source: Path | None = None,
    from_source: bool = False,
    sha256: str | None = None,
    frozen_x86: bool = False,
    expected_uid: int | None = None,
    _inject_failure: str | None = None,
) -> Path:
    uid = _expected_uid(expected_uid)
    with _handle_sigterm():
        kind = precheck_source(root, source, from_source=from_source, sha256=sha256)
        _, lib_dir, bin_dir = _resolve_prefix(prefix, uid, create=False)
        with directory_lock(lib_dir):
            old_target = _find_existing(lib_dir, bin_dir, uid)
            token = f"{os.getpid()}-{os.urandom(4).hex()}"
            staged = lib_dir / f".gordan-stage-{token}"
            rollback = lib_dir / f".gordan-rollback-{token}"
            failed = lib_dir / f".gordan-failed-{token}"
            try:
                release_name = stage_payload(kind, staged, root, source, manifest, frozen_x86=frozen_x86)
                new_target = lib_dir / release_name
                if new_target != old_target and (new_target.exists() or directory_link(new_target)):
                    raise ValueError(f"cannot upgrade: target path already exists: {new_target}")
                receipt = finalize_staging(staged, release_name, installed_digest)
                if _inject_failure == "pre_cutover":
                    raise ValueError("injected pre-cutover failure")
                with temp_dir("gordan-verify-") as vdir:
                    verify_candidate(staged / "bin" / ("gordan" + SUFFIX), staged, receipt, vdir, installed_digest)
                    live_bin = new_target / "bin" if SUFFIX else bin_dir
                    committed = False
                    if new_target == old_target:
                        try:
                            with _defer_signals():
                                old_target.rename(rollback)
                                if _inject_failure == "mid_cutover":
                                    raise OSError("injected mid-cutover failure")
                                staged.rename(new_target)
                            if _inject_failure == "post_verify":
                                raise ValueError("injected post-cutover verification failure")
                            _verify_live_links(bin_dir, new_target, uid)
                            verify_candidate(live_bin / ("gordan" + SUFFIX), new_target, receipt,
                                             vdir, installed_digest)
                            with _defer_signals():
                                committed = True
                                _retire_cleanup(rollback, uid, f"upgraded {release_name} in {live_bin}")
                        except BaseException:
                            if not committed:
                                with _defer_signals():
                                    if (not staged.exists() and new_target.exists()
                                            and not directory_link(new_target) and rollback.exists()):
                                        with suppress(OSError):
                                            new_target.rename(failed)
                                    if rollback.exists() and not new_target.exists():
                                        rollback.rename(old_target)
                            raise
                    else:
                        old_links = {bin_dir / name: (bin_dir / name).readlink() for name in SYMLINKS}
                        try:
                            with _defer_signals():
                                staged.rename(new_target)
                                if _inject_failure == "mid_cutover":
                                    raise OSError("injected mid-cutover failure")
                                for name in SYMLINKS:
                                    _replace_symlink(bin_dir / name,
                                                     os.path.relpath(new_target / "bin" / name, bin_dir), token)
                            if _inject_failure == "post_verify":
                                raise ValueError("injected post-cutover verification failure")
                            _verify_live_links(bin_dir, new_target, uid)
                            verify_candidate(live_bin / ("gordan" + SUFFIX), new_target, receipt,
                                             vdir, installed_digest)
                            with _defer_signals():
                                old_target.rename(rollback)
                                committed = True
                                _retire_cleanup(rollback, uid, f"upgraded {release_name} in {live_bin}")
                        except BaseException:
                            if not committed:
                                with _defer_signals():
                                    for link, dest in old_links.items():
                                        with suppress(OSError):
                                            _replace_symlink(link, dest, f"rb-{token}")
                                    if (not staged.exists() and new_target.exists()
                                            and not directory_link(new_target)):
                                        with suppress(OSError):
                                            new_target.rename(failed)
                                    if rollback.exists() and not old_target.exists():
                                        rollback.rename(old_target)
                            raise
            except BaseException:
                with _defer_signals():
                    for cleanup in (staged, failed):
                        with suppress(OSError, ValueError):
                            _remove_owned_tree(cleanup, uid)
                raise

    out_bin = new_target / "bin" if SUFFIX else bin_dir
    print(f"Upgraded {release_name} in {out_bin}")
    return new_target


def uninstall(
    prefix: Path,
    *,
    release: str | None = None,
    expected_uid: int | None = None,
    _inject_failure: str | None = None,
) -> Path:
    uid = _expected_uid(expected_uid)
    with _handle_sigterm():
        _, lib_dir, bin_dir = _resolve_prefix(prefix, uid, create=False)
        with directory_lock(lib_dir):
            target = _find_existing(lib_dir, bin_dir, uid, preferred=release)
            out_bin = target / "bin" if SUFFIX else bin_dir
            token = f"{os.getpid()}-{os.urandom(4).hex()}"
            retired = lib_dir / f".gordan-retire-{token}"
            old_links = [(bin_dir / name, (bin_dir / name).readlink()) for name in SYMLINKS]
            with _defer_signals():
                try:
                    for link, _ in old_links:
                        link.unlink()
                    if _inject_failure == "retire_rename":
                        raise PermissionError("injected retire rename failure")
                    # Same-parent rename works even when target is chmod 0o500.
                    target.rename(retired)
                except BaseException:
                    if retired.exists() and not target.exists():
                        with suppress(OSError):
                            retired.rename(target)
                    for link, dest in old_links:
                        if not link.exists() and not link.is_symlink():
                            with suppress(OSError):
                                link.symlink_to(dest)
                    raise
                _retire_cleanup(retired, uid, f"uninstalled {target.name} from {out_bin}")

    print(f"Uninstalled {target.name} from {out_bin}")
    return target
