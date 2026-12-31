"""Stage, validate and smoke-check Gordon SDK payloads from archives, SDKs or source."""

from __future__ import annotations

from contextlib import contextmanager
import compileall
import gzip
import os
from pathlib import Path
import py_compile
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib

from . import targets
from .binary import check_format
from .project import VERSION, directory_link, file_hash, portable_path, regular_file

RECEIPT = ".gordon-install.sha256"
COMMANDS = ("gordon", "gordonc")
SUFFIX = ".exe" if os.name == "nt" else ""
SYMLINKS = () if SUFFIX else COMMANDS
_EXECUTABLES = {"build.py", "gordon", "bin/gordon", "bin/gordonc", "bin/gordon.exe", "bin/gordonc.exe"}
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"\s*$', re.MULTILINE)
RELEASE_RE = re.compile(rf"^gordon-({VERSION.pattern})-(.+)$")


@contextmanager
def defer_signals():
    if not hasattr(signal, "pthread_sigmask"):
        yield
        return
    blocked = {sig for sig in (signal.SIGINT, getattr(signal, "SIGTERM", None)) if sig is not None}
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, blocked)
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


@contextmanager
def temp_dir(prefix: str):
    tmp: tempfile.TemporaryDirectory[str] | None = None
    try:
        with defer_signals():
            tmp = tempfile.TemporaryDirectory(prefix=prefix)
        yield Path(tmp.name).resolve()
    finally:
        if tmp is not None:
            with defer_signals():
                tmp.cleanup()


def host_tags() -> dict[str, str]:
    if targets.HOST not in targets.DIRECT or targets.HOST == targets.WASI:
        raise ValueError(f"unsupported host for SDK installation: {targets.HOST}")
    if targets.HOST == targets.NATIVE:
        return {"linux-x86_64": targets.NATIVE, "x86_64-linux-musl": "x86_64-linux-musl"}
    return {targets.HOST: targets.HOST}


def target_for_release(release: str) -> str:
    match = RELEASE_RE.fullmatch(release)
    if not match:
        raise ValueError(f"unexpected release directory name: {release!r}")
    tag = match.group(2)
    allowed = host_tags()
    if tag not in allowed:
        raise ValueError(f"release {release!r} targets {tag!r}, which does not match host {targets.HOST!r}")
    return allowed[tag]


def _file_mode(relative_posix: str) -> int:
    return 0o755 if relative_posix in _EXECUTABLES else 0o644


def _read_checksum_file(path: Path, archive_name: str) -> str:
    lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"empty checksum file: {path}")
    matches = []
    for line in lines:
        if _SHA256_RE.fullmatch(line) and len(lines) == 1:
            return line.lower()
        parts = line.split(None, 1)
        if len(parts) != 2 or not _SHA256_RE.fullmatch(parts[0]):
            raise ValueError(f"invalid checksum line in {path}: {line!r}")
        digest, name = parts[0].lower(), parts[1].lstrip("*").strip()
        if name == archive_name or Path(name).name == archive_name:
            matches.append(digest)
    if len(matches) != 1:
        raise ValueError(f"checksum file {path} does not uniquely match {archive_name}")
    return matches[0]


def verify_archive_sha256(archive: Path, sha256_spec: str | None) -> None:
    expected = None
    if sha256_spec is not None:
        raw = sha256_spec.strip()
        expected = raw.lower() if _SHA256_RE.fullmatch(raw) else _read_checksum_file(
            regular_file(Path(sha256_spec).expanduser()), archive.name)
    else:
        sibling = archive.with_name(archive.name + ".sha256")
        if sibling.is_symlink():
            raise ValueError(f"refusing symlinked checksum file: {sibling}")
        if sibling.exists():
            expected = _read_checksum_file(regular_file(sibling), archive.name)
    if expected is not None:
        actual = file_hash(archive)
        if actual != expected:
            raise ValueError(f"SHA-256 mismatch for {archive.name}: expected {expected}, got {actual}")


def precheck_source(root: Path, source: Path | None, *, from_source: bool, sha256: str | None) -> str:
    host_tags()
    if from_source:
        if source is not None:
            raise ValueError("cannot combine source bootstrap with --from")
        if sha256 is not None:
            raise ValueError("--sha256 requires a --from archive")
        from .source_build import seed_driver

        try:
            seed_driver()
        except ValueError as exc:
            hint = ("; pass --from PATH to install a pre-built archive or SDK without a C compiler"
                    if (root / "bin" / ("gordonc" + SUFFIX)).is_file() else "")
            raise ValueError(f"{exc}{hint}") from exc
        return "source"
    if source is None:
        if sha256 is not None:
            raise ValueError("--sha256 requires a --from archive")
        return "sdk"
    raw = Path(os.path.abspath(source.expanduser()))
    if raw.is_symlink() or directory_link(raw):
        raise PermissionError(f"refusing symlinked install source: {raw}")
    if not raw.exists():
        raise ValueError(f"install source does not exist: {raw}")
    if raw.is_dir():
        if sha256 is not None:
            raise ValueError("--sha256 applies to an archive file, not a directory")
        return "sdk"
    if raw.is_file():
        verify_archive_sha256(raw, sha256)
        return "archive"
    raise ValueError(f"expected a release archive or SDK directory: {raw}")


def _member_parts(raw_name: str, is_dir: bool) -> tuple[str, list[str]]:
    if "\\" in raw_name or ":" in raw_name or not raw_name.isprintable() or raw_name.startswith("/"):
        raise ValueError(f"unsafe archive entry path: {raw_name!r}")
    parts = raw_name.rstrip("/").split("/")
    if not parts or not portable_path(parts) or any(part in (".", "..") for part in parts):
        raise ValueError(f"unsafe archive entry path: {raw_name!r}")
    if len(parts) == 1 and not is_dir:
        raise ValueError(f"archive member outside release directory: {raw_name!r}")
    if "__pycache__" in parts[1:] or parts[1:] == [RECEIPT]:
        raise ValueError(f"unexpected cache or receipt entry in archive: {raw_name!r}")
    return parts[0], parts[1:]


def _check_sdk_layout(staging: Path) -> None:
    required = (f"bin/gordon{SUFFIX}", f"bin/gordonc{SUFFIX}", "build.py", "build/runtime.gd",
                "tools/cli.py", "tools/gordon/__init__.py", "std/gordon.toml")
    for rel in required:
        path = staging / rel
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"incomplete SDK payload, missing {rel}")


def _read_sdk_version(sdk_root: Path) -> str:
    init_file = regular_file(sdk_root / "tools/gordon/__init__.py")
    match = _VERSION_RE.search(init_file.read_text(encoding="utf-8"))
    if not match or not VERSION.fullmatch(match.group(1)):
        raise ValueError(f"cannot determine Gordon version from {init_file}")
    return match.group(1)


def _check_archive_manifest(
    staging: Path, release_name: str, extracted: set[str], extracted_dirs: set[str]
) -> None:
    version = _read_sdk_version(staging)
    if not release_name.startswith(f"gordon-{version}-"):
        raise ValueError(f"archive release name {release_name!r} does not match SDK version {version!r}")
    ns = _load_manifest(staging, None, None)
    inputs = ns.get("RELEASE_INPUTS")
    if not isinstance(inputs, dict) or not all(
        isinstance(folder, str) and isinstance(names, str) for folder, names in inputs.items()
    ):
        raise ValueError(f"invalid release manifest in {staging / 'build.py'}")
    optional_raw = ns.get("OPTIONAL_BENCH_RESULTS", ())
    if not isinstance(optional_raw, (tuple, list, set, frozenset)) or not all(
        isinstance(name, str) for name in optional_raw
    ):
        raise ValueError(f"invalid release manifest in {staging / 'build.py'}")
    required = {"build.py", "gordon", f"bin/gordon{SUFFIX}", f"bin/gordonc{SUFFIX}"}
    for folder, names in inputs.items():
        for name in names.split():
            required.add(name if folder == "." else f"{folder}/{name}")
    optional = {f"bench/results/{name}" for name in optional_raw}
    missing = sorted(required - extracted)
    if missing:
        raise ValueError(f"incomplete SDK archive, missing manifest entries: {', '.join(missing[:5])}")
    extra = sorted(extracted - required - optional)
    if extra:
        raise ValueError(f"unexpected unmanifested entries in SDK archive: {', '.join(extra[:5])}")
    allowed_dirs: set[str] = set()
    for rel in required | optional:
        cur = rel
        while "/" in cur:
            cur = cur.rsplit("/", 1)[0]
            allowed_dirs.add(cur)
    extra_dirs = sorted(extracted_dirs - allowed_dirs)
    if extra_dirs:
        raise ValueError(f"unexpected unmanifested directories in SDK archive: {', '.join(extra_dirs[:5])}")


def _extract_archive(archive: Path, staging: Path) -> str:
    archive = regular_file(Path(os.path.abspath(archive.expanduser())))
    staging.mkdir(parents=True, exist_ok=False)
    release_name: str | None = None
    seen_files: set[str] = set()
    extracted_files: set[str] = set()
    extracted_dirs: set[str] = set()

    def write_entry(raw_name: str, is_dir: bool, reader) -> None:
        nonlocal release_name
        top, rel_parts = _member_parts(raw_name, is_dir)
        if release_name is None:
            target_for_release(top)
            release_name = top
        elif top != release_name:
            raise ValueError(f"archive contains multiple top-level directories: {release_name!r} and {top!r}")
        if not rel_parts:
            return
        dest = staging.joinpath(*rel_parts)
        rel_posix = "/".join(rel_parts)
        if is_dir:
            dest.mkdir(parents=True, exist_ok=True)
            extracted_dirs.add(rel_posix)
            return
        folded = rel_posix.casefold()
        if folded in seen_files:
            raise ValueError(f"duplicate or case-colliding archive entry: {rel_posix!r}")
        seen_files.add(folded)
        extracted_files.add(rel_posix)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with reader() as src, dest.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        dest.chmod(_file_mode(rel_posix))

    try:
        if archive.suffix.lower() == ".zip":
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            with zipfile.ZipFile(archive, "r") as package:
                for entry in package.infolist():
                    if entry.flag_bits & 0x1:
                        raise ValueError(f"encrypted ZIP archive entry is not supported: {entry.filename!r}")
                    kind = stat.S_IFMT(entry.external_attr >> 16)
                    expected = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
                    if kind not in (0, expected) or (entry.external_attr & reparse):
                        raise ValueError(f"unsafe ZIP archive entry: {entry.filename!r}")
                    write_entry(entry.orig_filename, entry.is_dir(), lambda e=entry: package.open(e, "r"))
        else:
            with gzip.open(archive, "rb") as gz:
                with tarfile.open(fileobj=gz, mode="r|") as package:
                    for entry in package:
                        if entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE):
                            raise ValueError(f"unsafe tar archive entry: {entry.name!r}")

                        def read_tar(e=entry):
                            stream = package.extractfile(e)
                            if stream is None:
                                raise ValueError(f"unreadable archive entry: {e.name!r}")
                            return stream

                        write_entry(entry.name, entry.isdir(), read_tar)
                while gz.read(65536):
                    pass
    except (tarfile.TarError, gzip.BadGzipFile, zipfile.BadZipFile, zlib.error, EOFError,
            FileExistsError, IsADirectoryError, NotADirectoryError) as exc:
        raise ValueError(f"invalid release archive {archive}: {exc}") from exc

    if release_name is None:
        raise ValueError(f"empty release archive: {archive}")
    _check_sdk_layout(staging)
    _check_archive_manifest(staging, release_name, extracted_files, extracted_dirs)
    return release_name


def _load_manifest(root: Path, caller_root: Path | None, caller_manifest: dict | None) -> dict:
    resolved = root.resolve()
    if caller_manifest is not None and caller_root is not None and resolved == caller_root.resolve():
        return caller_manifest
    manifest = regular_file(resolved / "build.py")
    saved_path, saved_pyc = sys.path[:], sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        return runpy.run_path(str(manifest))
    except SystemExit as exc:
        raise ValueError(str(exc)) from exc
    except Exception as exc:
        raise ValueError(f"invalid release manifest in {manifest}: {exc}") from exc
    finally:
        sys.path[:] = saved_path
        sys.dont_write_bytecode = saved_pyc


def _copy_manifest_files(src_root: Path, dst_root: Path, paths) -> None:
    dst_root.mkdir(parents=True, exist_ok=False)
    for src in paths:
        if not isinstance(src, Path):
            raise ValueError(
                f"invalid release manifest in {src_root / 'build.py'}: expected Path entry, got {type(src).__name__}"
            )
        try:
            rel = src.relative_to(src_root)
        except ValueError as exc:
            raise ValueError(f"invalid release manifest in {src_root / 'build.py'}: {exc}") from exc
        dst = dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        dst.chmod(_file_mode(rel.as_posix()))


def _stage_from_sdk(sdk_root: Path, staging: Path, caller_root: Path | None, caller_manifest: dict | None) -> str:
    raw = Path(os.path.abspath(sdk_root.expanduser()))
    if directory_link(raw):
        raise PermissionError(f"refusing symlinked SDK directory: {raw}")
    if not raw.is_dir():
        raise ValueError(f"SDK directory does not exist: {raw}")
    sdk = raw.resolve()
    for name in COMMANDS:
        binary = sdk / "bin" / (name + SUFFIX)
        if binary.is_symlink() or not binary.is_file():
            raise ValueError(f"missing pre-built {binary}; pass --from ARCHIVE|SDK or build from source")

    version = _read_sdk_version(sdk)
    if RELEASE_RE.fullmatch(sdk.name) and sdk.name.startswith(f"gordon-{version}-"):
        target_for_release(sdk.name)
        release_name = sdk.name
    else:
        host_tag = "linux-x86_64" if targets.HOST == targets.NATIVE else targets.HOST
        release_name = f"gordon-{version}-{host_tag}"

    ns = _load_manifest(sdk, caller_root, caller_manifest)
    release_files_fn = ns.get("release_files")
    if not callable(release_files_fn):
        raise ValueError(f"invalid release manifest in {sdk / 'build.py'}")
    try:
        files = list(release_files_fn(sdk))
    except SystemExit as exc:
        raise ValueError(str(exc)) from exc
    except Exception as exc:
        raise ValueError(f"invalid release manifest in {sdk / 'build.py'}: {exc}") from exc
    _copy_manifest_files(sdk, staging, files)
    _check_sdk_layout(staging)
    return release_name


def _stage_from_source(source_root: Path, staging: Path, manifest: dict, *, frozen_x86: bool) -> str:
    from .source_build import build_from_seed

    raw = Path(os.path.abspath(source_root.expanduser()))
    if directory_link(raw) or not raw.is_dir():
        raise ValueError(f"expected a regular source directory: {raw}")
    src = raw.resolve()
    if (targets.HOST == targets.NATIVE and "CC" not in os.environ and not os.environ.get("GORDON_CC")
            and os.environ.get("GORDON_ZIG") and shutil.which("cc")):
        print("build: note: GORDON_ZIG overrides host cc for source bootstrap; "
              "unset GORDON_ZIG or set CC=cc to use host GCC", file=sys.stderr)

    generated = {f"bin/gordon{SUFFIX}", f"bin/gordonc{SUFFIX}", "build/runtime.gd"}
    inputs = [src / name for name in manifest["EXECUTABLES"] if name not in generated]
    inputs.extend(
        src / folder / name
        for folder, names in manifest["RELEASE_INPUTS"].items()
        for name in names.split()
        if (name if folder == "." else f"{folder}/{name}") not in generated
    )
    for name in manifest["OPTIONAL_BENCH_RESULTS"]:
        path = src / "bench/results" / name
        if path.exists() or path.is_symlink():
            inputs.append(path)

    with temp_dir("gordon-src-build-") as work:
        for path in sorted(set(inputs), key=str):
            if not path.is_file() or path.resolve() != path:
                raise ValueError(f"expected regular source file without symlinks: {path}")
            rel = path.relative_to(src)
            dst = work / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dst)
            dst.chmod(_file_mode(rel.as_posix()))
        (work / "build").mkdir(exist_ok=True)
        (work / "bin").mkdir(exist_ok=True)
        modules = (work / "compiler" / name for name in manifest["RELEASE_INPUTS"]["compiler"].split())
        binary, launcher = build_from_seed(work, modules, frozen_x86=frozen_x86)
        gordonc_dst = work / "bin" / ("gordonc" + SUFFIX)
        gordon_dst = work / "bin" / launcher.name
        shutil.copyfile(binary, gordonc_dst)
        gordonc_dst.chmod(0o755)
        shutil.copyfile(launcher, gordon_dst)
        gordon_dst.chmod(0o755)
        print(f"stage1 = stage2 = stage3  sha256 {file_hash(gordonc_dst)}", flush=True)
        try:
            files = list(manifest["release_files"](work))
        except SystemExit as exc:
            raise ValueError(str(exc)) from exc
        _copy_manifest_files(work, staging, files)
    _check_sdk_layout(staging)
    return manifest["RELEASE"]


def stage_payload(kind: str, staging: Path, root: Path, source: Path | None,
                  manifest: dict, *, frozen_x86: bool) -> str:
    if kind == "archive":
        assert source is not None
        return _extract_archive(source, staging)
    if kind == "source":
        return _stage_from_source(root, staging, manifest, frozen_x86=frozen_x86)
    return _stage_from_sdk(source if source is not None else root, staging, root, manifest)


def finalize_staging(staging: Path, release_name: str, digest_fn) -> bytes:
    target_triple = target_for_release(release_name)
    check_format(staging / "bin" / ("gordonc" + SUFFIX), target_triple)
    if SUFFIX == ".exe":
        check_format(staging / "bin/gordon.exe", target_triple)
    if sys.pycache_prefix is None:
        compileall.compile_dir(
            staging / "tools/gordon", stripdir=staging, quiet=2,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
    receipt = digest_fn(staging).encode("ascii")
    (staging / RECEIPT).write_bytes(receipt)
    return receipt


def verify_candidate(gordon_bin: Path, install_dir: Path, expected_receipt: bytes,
                     verify_tmp: Path, digest_fn) -> None:
    home, scratch = verify_tmp / "home", verify_tmp / "tmp"
    home.mkdir(exist_ok=True)
    scratch.mkdir(exist_ok=True)
    env = {
        "HOME": str(home), "TMPDIR": str(scratch), "GORDON_HOME": str(home / ".gordon"),
        "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"), "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C",
    }
    if os.name == "nt":
        env.update(PATH=os.environ.get("PATH", ""), TEMP=str(scratch), TMP=str(scratch),
                   USERPROFILE=str(home), GORDON_PYTHON=sys.executable)
        for key in ("SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT"):
            if key in os.environ:
                env[key] = os.environ[key]
    else:
        pybin = verify_tmp / "pybin"
        pybin.mkdir(exist_ok=True)
        pylink = pybin / "python3"
        if not pylink.exists() and not pylink.is_symlink():
            pylink.symlink_to(sys.executable)
        base_path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
        env["PATH"] = f"{pybin}:{base_path}" if base_path else str(pybin)

    doctor = subprocess.run([str(gordon_bin), "doctor"], cwd=verify_tmp, env=env,
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if doctor.returncode != 0:
        detail = (doctor.stderr or doctor.stdout).strip()[:400]
        raise ValueError(f"smoke check 'gordon doctor' failed (exit {doctor.returncode}): {detail}")

    if targets.HOST == targets.NATIVE and os.name != "nt":
        source, output = verify_tmp / "smoke.gd", verify_tmp / "smoke_out"
        source.write_text("fn main() { println(42); }\n", encoding="utf-8")
        output.unlink(missing_ok=True)
        with gordon_bin.open("rb") as stream:
            is_elf = stream.read(4) == b"\x7fELF"
        build_env = {**env, "PATH": ""} if is_elf else env
        built = subprocess.run([str(gordon_bin), "build", str(source), "-o", str(output)],
                               cwd=verify_tmp, env=build_env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=30)
        if built.returncode != 0:
            detail = (built.stderr or built.stdout).strip()[:400]
            raise ValueError(f"smoke check 'gordon build' failed (exit {built.returncode}): {detail}")
        ran = subprocess.run([str(output)], cwd=verify_tmp, env=build_env,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if ran.returncode != 0 or ran.stdout != "42\n":
            raise ValueError(f"smoke binary returned rc={ran.returncode}, stdout={ran.stdout!r}")

    if digest_fn(install_dir).encode("ascii") != expected_receipt:
        raise ValueError(f"installation receipt drifted during verification: {install_dir}")
