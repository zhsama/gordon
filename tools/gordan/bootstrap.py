"""Rebuild the installed compiler and check a host executable fixed point."""

from __future__ import annotations

import argparse
from contextlib import chdir
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

from .artifacts import staged
from .binary import check_format
from .commands import _compiler, _destination
from .project import canonical, file_hash, regular_file
from .targets import (DIRECT, HOST, RUNTIME, TARGETS, absolute_drivers, add_backend, host_driver, parse_backend,
                      select_backend, target_output)
from .toolchain import find_zig

ROOT = Path(__file__).resolve().parents[2]


def _revision(path: Path) -> tuple[int, int, int, int, str]:
    if canonical(path) != path:
        raise ValueError(f"refusing a bootstrap input through a link: {path}")
    info = regular_file(path).stat()
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, file_hash(path)


def _driver(backend: str) -> Path | None:
    if backend == "native" and HOST in DIRECT:
        return None
    local = host_driver("asm" if backend == "native" else backend)
    executable = shutil.which(local) if local else find_zig()
    return canonical(Path(executable)) if executable else None


def _sources(manifest: Path) -> list[Path]:
    # Load this installation's manifest even if the caller has a build.py.
    # build.py adds tools/ to sys.path, including in a persistent dev session.
    search = sys.path.copy()
    try:
        names = runpy.run_path(str(manifest))["RELEASE_INPUTS"]["compiler"].split()
    except (KeyError, TypeError, AttributeError, SyntaxError) as exc:
        raise ValueError(f"invalid compiler manifest in {manifest}") from exc
    finally:
        sys.path[:] = search
    if not names or any(Path(name).name != name or not name.endswith(".gd") for name in names):
        raise ValueError(f"invalid compiler manifest in {manifest}")
    return [*(ROOT / "compiler" / name for name in sorted(names)), ROOT / "build/runtime.gd"]


def _compile(compiler: Path, files: list[Path], output: Path, backend: str) -> None:
    if output.exists() or output.is_symlink():
        raise ValueError(f"unexpected pre-existing bootstrap output: {output}")
    with target_output(output, HOST, backend) as (mode, dest):
        # Repeating a long installation path for every module can exceed CreateProcessW's limit.
        names = [path.relative_to(ROOT) if path.is_relative_to(ROOT) else path for path in files]
        subprocess.run([compiler, *mode, "-o", dest, *names], cwd=ROOT, stdin=subprocess.DEVNULL, check=True)
        if regular_file(dest).stat().st_nlink != 1:
            raise ValueError(f"unexpected hard link in bootstrap output: {dest}")
    if not os.access(output, os.X_OK):
        raise ValueError(f"expected a new executable: {output}")
    if backend == "native" and HOST in DIRECT:
        check_format(output, HOST)


def _bootstrap(work: Path, backend: str, output: Path | None) -> None:
    seed = _compiler()
    driver = _driver(backend)
    manifest = ROOT / "build.py"
    inputs = {manifest: _revision(manifest), seed: _revision(seed)}
    if driver:
        inputs[driver] = _revision(driver)
    files = _sources(manifest)
    inputs.update((path, _revision(path)) for path in files)
    if backend == "llvm" or (backend == "native" and HOST not in DIRECT):
        for path in (RUNTIME, RUNTIME.with_name("portable_core.h"), RUNTIME.with_name("portable_io.h")):
            inputs[path] = _revision(path)

    def validate() -> None:
        if (_compiler() != seed or _driver(backend) != driver
                or any(_revision(p) != rev for p, rev in inputs.items())):
            raise ValueError("compiler or source changed during bootstrap, please retry")

    suffix = TARGETS[HOST].suffix
    compiler = seed
    previous = None
    for index in (1, 2, 3):
        candidate = work / (f"stage{index}" + suffix)
        _compile(compiler, files, candidate, backend)
        validate()
        inputs[candidate] = _revision(candidate)
        image = candidate.read_bytes()
        if image == previous:
            break
        compiler, previous = candidate, image
    else:
        raise ValueError("bootstrap mismatch: stage2 differs from stage3")

    # A compiler that just copies itself also reaches a byte-for-byte fixed point.
    source = work / "probe.gd"
    with source.open("x", encoding="utf-8") as stream:
        stream.write("fn main() { println(parse_int(arg(1)) * 7); }\n")
    inputs[source] = _revision(source)
    probe = work / ("probe" + suffix)
    _compile(candidate, [source], probe, backend)
    result = subprocess.run([probe, "6"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            timeout=10, check=True)
    if result.stdout != b"42\n":
        raise ValueError(f"bootstrap probe expected 42 on its own line, got {result.stdout[:100]!r}")

    digest = hashlib.sha256(image).hexdigest()
    if output is None:
        validate()
    else:
        with staged(output, replace=False) as pending:
            with pending.open("xb") as stream:
                stream.write(image)
            pending.chmod(0o755)
            if file_hash(pending) != digest:
                raise ValueError("bootstrap output changed before publication")
            validate()
    print(f"{HOST} {backend}: stage{index - 1} = stage{index}  sha256 {digest}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gordan bootstrap", allow_abbrev=False,
                                     description="Rebuild and test the host compiler from bundled sources.")
    add_backend(parser)
    parser.add_argument("-o", metavar="PATH", dest="output", type=Path,
                        help="save the verified compiler to a new file")
    args = parser.parse_args(argv)
    try:
        backend = select_backend(HOST, parse_backend(parser, args.backend, HOST))
        output = _destination(args.output) if args.output is not None else None
        if output is not None and output.exists():
            raise ValueError(f"refusing to overwrite existing file: {output}")
        with absolute_drivers(), tempfile.TemporaryDirectory(prefix="gordan-bootstrap-") as work, chdir(work):
            _bootstrap(Path.cwd(), backend, output)
    except subprocess.CalledProcessError as exc:
        print(f"bootstrap: {exc.cmd[0]} exited with {exc.returncode}", file=sys.stderr)
        return exc.returncode if exc.returncode > 0 else 128 - exc.returncode
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"bootstrap: {exc}", file=sys.stderr)
        return 1
    return 0
