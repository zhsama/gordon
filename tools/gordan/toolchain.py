"""Locate host tools offline and install pinned distributions on explicit request."""

from __future__ import annotations

import argparse
from contextlib import contextmanager, suppress
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from . import z3
from .project import directory_link, regular_file

ZIG_VERSION = "0.17.1"
# Compressed bytes and SHA-256 from https://ziglang.org/download/index.json.
_ARCHIVES = {
    "x86_64-linux": (57_411_036, "3581863e3cbcfd0fce0efc682ce7e9e93da96668a977791d356a26d2a7e9b17a"),
    "aarch64-linux": (52_977_364, "a1546d5646eb184437918d6635ca6b762a0e889eac09cef720ee7a1ed3fe7795"),
    "riscv64-linux": (57_202_796, "b31a3fd8b42b614cb68f93f18aab11c1721336654a9c8dd389ff7bab3a6827dc"),
    "loongarch64-linux": (54_346_288, "cc698ceda768c2bd94eb15dfa53496da94bc432f20ac713b60798b9f319cc228"),
    "powerpc64le-linux": (57_103_788, "f06911010b44fa4fdd8e8775669acf499310ff18e209bb392f2eb2428dccc05e"),
    "s390x-linux": (57_321_120, "e88c93115bdc18f7f37551945cb55ba041a002d2334fd1d6f7424187bec3dee8"),
    "i686-linux": (59_914_316, "0855367e096917bb0b628050d994d1871cc8c1f9192542163f9f93b6a30c9c6c"),
    "armv7-linux": (53_933_248, "45b5262ef4d4d1e70d21683b2ef4c1b765b067f34a13e2aa57d5f92bb02382a9"),
    "x86_64-windows": (100_343_666, "b03f477a1943673e02aca0f570e8030dffd536ce1f45cbc4d3326ec31159562e"),
    "aarch64-windows": (96_063_469, "4789895bdb1e312a2ea73b2a7c0a0cc8d2ab62ba6976e834a7c54cf443377c15"),
    "x86_64-macos": (59_496_824, "9af07b20319fbd0c92ee46ad23e81d6a782b1aaea2cfb8dcbff35f1d2c7ddbb7"),
    "aarch64-macos": (54_001_240, "75f1bc7a1e9852f17ec9a0c1895f767c4ec56d46bc8a834920eece1d0359dd8d"),
}
ZIG_HOSTS = tuple(_ARCHIVES)


def _which(name: str) -> str | None:
    if not name:
        return None
    if os.name == "nt" and not os.path.splitext(name)[1]:
        name += ".exe"
    if os.path.dirname(name):
        return shutil.which(os.path.abspath(name))
    # A bare which() can prepend the working directory on Windows.
    for directory in os.get_exec_path():
        if Path(directory).is_absolute():
            found = shutil.which(os.path.join(directory, name))
            if found:
                return found
    return None


def _root(name: str) -> Path:
    home = Path(os.environ["GORDAN_HOME"]) if "GORDAN_HOME" in os.environ else Path.home() / ".gordan"
    if not home.is_absolute():
        raise ValueError("GORDAN_HOME must be an absolute path")
    cache = home / "toolchains"
    root = cache / name
    for path in (home, cache, root):
        if directory_link(path):
            raise ValueError(f"refusing symlink: {path}")
    return root


def _managed(host: str) -> Path:
    from .targets import TARGETS

    if host not in _ARCHIVES:
        raise ValueError(f"unsupported host for Zig {ZIG_VERSION}: {host}")
    # Zig names both the download and its top-level directory by CPU and OS,
    # e.g. x86-linux and arm-linux for Gordan's i686 and armv7 hosts.
    cpu, system, *_ = TARGETS[host].triple.split("-")
    root = _root(f"zig-{cpu}-{system}-{ZIG_VERSION}")
    return root / ("zig.exe" if host.endswith("-windows") else "zig")


def _installed(binary: Path) -> bool:
    # "zig version" alone succeeds even after the bundled library is removed.
    library = binary.parent / "lib" / "std" / "std.zig"
    return (binary.is_file() and not binary.is_symlink() and os.access(binary, os.X_OK)
            and not directory_link(library.parent.parent) and not directory_link(library.parent)
            and library.is_file() and not library.is_symlink())


def find_zig() -> str | None:
    """Return the chosen absolute path without running Zig, writing files or fetching data."""
    if "GORDAN_ZIG" in os.environ:
        return _which(os.environ["GORDAN_ZIG"])
    from .targets import HOST

    with suppress(OSError, ValueError, RuntimeError):
        binary = _managed(HOST)
        if _installed(binary):
            return str(binary)
    return _which("zig")


def _z3_root(host: str) -> Path:
    return _root(f"z3-{host}-{z3.VERSION}")


def find_z3() -> str | None:
    """Return an explicit or managed library, leaving system lookup to ctypes."""
    if "GORDAN_Z3" in os.environ:
        name = os.environ["GORDAN_Z3"]
        if not name:
            raise ValueError("GORDAN_Z3 is empty, set a library path or unset it")
        return os.path.abspath(name) if os.path.dirname(name) else name
    from .targets import HOST

    with suppress(OSError, ValueError, RuntimeError):
        z3.wheel(HOST)
        root = _z3_root(HOST)
        if z3.installed(root, HOST):
            return str(root / z3.libraries(HOST)[0])
    return None


def z3_hint() -> str:
    from .targets import HOST

    if "GORDAN_Z3" in os.environ:
        return "check or unset GORDAN_Z3"
    try:
        z3.wheel(HOST)
    except ValueError:
        return "install system libz3 or set GORDAN_Z3"
    return "run 'gordan toolchain install z3', install system libz3 or set GORDAN_Z3"


@contextmanager
def _source(archive: Path | None, server: str, path: str):
    if archive is not None:
        with regular_file(archive).open("rb") as source:
            yield source
        return

    from http.client import HTTPException, HTTPSConnection
    import ssl

    filename = path.rsplit("/", 1)[1]
    connection = HTTPSConnection(server, timeout=30, context=ssl.create_default_context())
    try:
        connection.request("GET", path)
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"cannot download {filename}: HTTP {response.status}")
            yield response
    except HTTPException as exc:
        raise ValueError(f"cannot download {filename}: invalid HTTP response") from exc
    finally:
        connection.close()


def _copy_verified(archive: Path | None, destination: Path, server: str, path: str,
                   size: int, expected: str) -> None:
    # Extract only the private copy, even if the caller replaces the local file.
    digest = hashlib.sha256()
    total = 0
    with _source(archive, server, path) as source, destination.open("xb") as output:
        while chunk := source.read(min(1 << 20, size + 1 - total)):
            total += len(chunk)
            if total > size:
                break
            digest.update(chunk)
            output.write(chunk)
    if total != size:
        raise ValueError(f"size mismatch for {destination.name}: expected {size} bytes")
    if digest.hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch for {destination.name}")


def _member(root: Path, name: str, directory: bool) -> Path:
    parts = name.removesuffix("/").split("/")
    if (parts[0] != root.name or "\\" in name or ":" in name or not name.isprintable()
            or any(not part or part.endswith((".", " ")) for part in parts)
            or (len(parts) == 1 and not directory)):
        raise ValueError(f"unsafe Zig archive path: {name!r}")
    path = root.joinpath(*parts[1:])
    if directory:
        path.mkdir(parents=True, exist_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _check_zip_entry(entry) -> None:
    kind = stat.S_IFMT(entry.external_attr >> 16)
    if (kind not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
            or entry.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"unsafe ZIP archive entry: {entry.filename!r}")


def _extract_z3(archive: Path, root: Path, host: str) -> None:
    import zipfile

    root.mkdir()
    # The macOS wheels also contain Windows DLLs. Never use member paths as destinations.
    wanted = {f"z3/lib/{name}": root / name for name in z3.libraries(host)}
    try:
        with zipfile.ZipFile(archive) as package:
            for entry in package.infolist():
                if entry.orig_filename in wanted:
                    _check_zip_entry(entry)
                    with package.open(entry) as source, wanted[entry.orig_filename].open("xb") as dest:
                        shutil.copyfileobj(source, dest)
    except (zipfile.BadZipFile, EOFError) as exc:
        raise ValueError(f"invalid Z3 wheel: {exc}") from exc
    (root / "LICENSE.txt").write_bytes(z3.LICENSE)


def _extract(archive: Path, root: Path) -> None:
    import tarfile
    import zipfile

    # Never restore links, device nodes or permissions from archive metadata.
    try:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as package:
                for entry in package.infolist():
                    _check_zip_entry(entry)
                    path = _member(root, entry.orig_filename, entry.is_dir())
                    if not entry.is_dir():
                        with package.open(entry) as source, path.open("xb") as dest:
                            shutil.copyfileobj(source, dest)
        else:
            with tarfile.open(archive, "r:xz") as package:
                for entry in package:
                    if entry.type not in (tarfile.DIRTYPE, tarfile.REGTYPE, tarfile.AREGTYPE):
                        raise ValueError(f"unsafe Zig archive entry: {entry.name!r}")
                    path = _member(root, entry.name, entry.isdir())
                    if not entry.isdir():
                        with package.extractfile(entry) as source, path.open("xb") as dest:
                            shutil.copyfileobj(source, dest)
    except (tarfile.TarError, zipfile.BadZipFile, EOFError) as exc:
        raise ValueError(f"invalid Zig archive: {exc}") from exc


def _check_version(binary: Path, host: str, tool: str) -> None:
    if tool == "zig":
        if not _installed(binary):
            raise ValueError(f"incomplete or unsafe Zig installation: {binary.parent}")
        command = [binary, "version"]
        expected = ZIG_VERSION
    else:
        if not z3.installed(binary.parent, host):
            raise ValueError(f"incomplete or unsafe Z3 installation: {binary.parent}")
        command = [sys.executable, "-IB", z3.__file__, binary]
        expected = z3.VERSION + ".0"
    try:
        result = subprocess.run(command, cwd=binary.parent, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=15)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{binary} version timed out") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()[:300]
        raise ValueError(f"cannot run {binary} version check (exit {result.returncode}): {detail}")
    if result.stdout.strip() != expected.encode():
        raise ValueError(f"expected {tool} {expected} from {binary}, got {result.stdout[:100]!r}")


def _install(tool: str, host: str, archive: Path | None) -> None:
    from .artifacts import directory_lock

    if tool == "zig":
        binary = _managed(host)
        label = f"Zig {ZIG_VERSION}"
        suffix = ".zip" if host.endswith("-windows") else ".tar.xz"
        server = "ziglang.org"
        path = f"/download/{ZIG_VERSION}/{binary.parent.name}{suffix}"
        size, digest = _ARCHIVES[host]
    else:
        try:
            path, size, digest = z3.wheel(host)
        except ValueError as exc:
            raise ValueError(f"{exc}, install system libz3 or set GORDAN_Z3") from exc
        binary = _z3_root(host) / z3.libraries(host)[0]
        label = f"Z3 {z3.VERSION}"
        server = "files.pythonhosted.org"
    root = binary.parent
    cache = root.parent
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    with directory_lock(cache):
        if root.exists():
            _check_version(binary, host, tool)
            print(f"{label} already installed at {binary}")
            return
        with tempfile.TemporaryDirectory(dir=cache) as temporary:
            staging = Path(temporary) / root.name
            package = Path(temporary) / path.rsplit("/", 1)[1]
            _copy_verified(archive, package, server, path, size, digest)
            candidate = staging / binary.name
            if tool == "zig":
                _extract(package, staging)
                regular_file(candidate).chmod(0o755)
            else:
                _extract_z3(package, staging, host)
            _check_version(candidate, host, tool)
            staging.rename(root)
    print(f"Installed {label} at {binary}")


def _list_z3(host: str) -> None:
    try:
        z3.wheel(host)
        state = "installed" if z3.installed(_z3_root(host), host) else "not installed"
    except ValueError as exc:
        state = f"unavailable ({exc})"
    print(f"z3 {z3.VERSION} ({host})  managed: {state}")
    try:
        selected = find_z3()
    except ValueError as exc:
        print(exc)
        return
    if selected:
        print(f"Selected: {selected}")
    else:
        print("Using system lookup. Run 'gordan toolchain path z3' to check.")
        if state == "not installed":
            print("Run 'gordan toolchain install z3' to install.")


def main(argv: list[str]) -> int:
    from .targets import HOST

    parser = argparse.ArgumentParser(prog="gordan toolchain", allow_abbrev=False,
                                     description="List local tools or explicitly install a host toolchain.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("list", help="show installed and selected tools (default)")
    install = commands.add_parser("install", allow_abbrev=False,
                                  help=f"install Zig {ZIG_VERSION} or Z3 {z3.VERSION}")
    install.add_argument("tool", choices=["zig", "z3"])
    install.add_argument("--archive", type=Path, metavar="PATH", help="use a local official archive offline")
    path = commands.add_parser("path", help="print the selected executable or library")
    path.add_argument("tool", choices=["zig", "z3"])
    args = parser.parse_args(argv)
    try:
        if args.command == "install":
            _install(args.tool, HOST, args.archive)
            return 0
        if args.command == "path" and args.tool == "z3":
            from .verify.solver import SolverError, library

            try:
                print(library()._name)
            except SolverError as exc:
                raise ValueError(str(exc)) from exc
            return 0
        selected = find_zig()
        if args.command == "path":
            if not selected:
                if "GORDAN_ZIG" in os.environ:
                    raise ValueError(f"cannot find Zig specified by GORDAN_ZIG={os.environ['GORDAN_ZIG']!r}")
                _managed(HOST)
                raise ValueError("cannot find Zig, run 'gordan toolchain install zig' or set GORDAN_ZIG")
            print(selected)
            return 0
        installed = HOST in _ARCHIVES and _installed(_managed(HOST))
        state = "installed" if installed else "not installed"
        print(f"zig {ZIG_VERSION} ({HOST})  {state if HOST in _ARCHIVES else 'unavailable'}")
        if selected:
            print(f"Selected: {selected}")
        elif "GORDAN_ZIG" in os.environ:
            print("GORDAN_ZIG does not name an executable")
        elif HOST in _ARCHIVES and not installed:
            print("Run 'gordan toolchain install zig' to install.")
        _list_z3(HOST)
        return 0
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
