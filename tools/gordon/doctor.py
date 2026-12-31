"""Check the installed Gordon toolchain without opening a user project."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from . import __version__

STD = Path(__file__).resolve().parents[2] / "std"


@dataclass
class Check:
    ok: bool
    message: str
    required: bool = True


def _run(directory: Path, *args: str | Path) -> bytes:
    try:
        result = subprocess.run(args, cwd=directory, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=10)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{args[0]} timed out after {exc.timeout}s") from exc
    if result.returncode:
        output = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        detail = f": {output.splitlines()[0][:200]}" if output else ""
        raise ValueError(f"{args[0]} exited with {result.returncode}{detail}")
    return result.stdout


def _compiler_version(directory: Path) -> tuple[Path, str]:
    from .commands import _compiler
    from .project import VERSION

    compiler = _compiler()
    version = _run(directory, compiler, "--version").decode("utf-8", "replace").strip()
    fields = version.split()
    if len(fields) < 2 or fields[0] != "gordonc" or not VERSION.fullmatch(fields[1]):
        raise ValueError(f"{compiler} returned an unexpected version: {version[:100]!r}")
    return compiler, version


def _program(directory: Path, compiler: Path) -> str:
    from .targets import HOST, artifact_name, target_output

    source = directory / "main.gd"
    output = directory / artifact_name("main", HOST)
    source.write_text("fn main() { println(6 * 7); }\n", encoding="utf-8")
    with target_output(output, HOST) as (mode, dest):
        _run(directory, compiler, *mode, "-o", dest, source)
    actual = _run(directory, output)
    if actual != b"42\n":
        raise ValueError(f"expected 42 on its own line, got {actual[:100]!r}")
    return "Compiled and ran a test program. It printed 42."


def _standard_library(directory: Path, compiler: Path | None) -> str:
    from .project import resolve

    project = resolve(STD, confined=True)
    if project.package.name != "std" or project.package.kind != "lib":
        raise ValueError(f"{STD} must contain a library named std")
    if compiler is None:
        return f"Found standard library sources at {STD} (not type-checked)"
    _run(directory, compiler, "--check", "--lib", *project.sources())
    return f"Standard library {project.package.version} at {STD} (gordon add std)"


def _native_checks(directory: Path) -> dict[str, Check]:
    checks = {}
    try:
        compiler, version = _compiler_version(directory)
        checks["compiler"] = Check(True, f"{version} at {compiler}")
    except (OSError, ValueError) as exc:
        compiler = None
        checks["compiler"] = Check(False, f"{exc}. Check GORDONC or restore bin/gordonc.")

    if compiler is not None:
        try:
            checks["run"] = Check(True, _program(directory, compiler))
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            hint = "Check GORDONC or restore bin/gordonc."
            if isinstance(exc, PermissionError):
                hint = "Use a writable TMPDIR that allows execution."
            checks["run"] = Check(False, f"Test program failed: {exc}. {hint}")

    try:
        checks["std"] = Check(True, _standard_library(directory, compiler), required=False)
    except (OSError, ValueError) as exc:
        checks["std"] = Check(False, f"{exc}. Restore std/ from the same release.", required=False)
    return checks


def _verification() -> Check:
    try:
        from .verify.solver import Solver, SolverError
    except ImportError as exc:
        return Check(False, f"Cannot load gordon verify: {exc}", required=False)

    try:
        with Solver(timeout_ms=1000) as solver:
            if solver.check("false") is not None:
                raise SolverError("unexpected result for false")
    except (SolverError, OSError, ValueError) as exc:
        return Check(False, f"gordon verify: {exc}", required=False)
    return Check(True, f"gordon verify can use libz3 ({solver.z3._name})", required=False)


def _diagnose() -> dict[str, Check]:
    system, machine = platform.system(), platform.machine()
    from .targets import DIRECT, HOST, canonical_target, host_driver, select_backend

    try:
        canonical_target(HOST)
        supported = True
    except ValueError:
        supported = False
    host = f"{system} {machine}"
    recent = sys.version_info >= (3, 11)
    python = f"Python {platform.python_version()} ({sys.executable})"
    checks = {
        "platform": Check(supported, host if supported else host + ". See gordon targets for supported architectures."),
        "python": Check(recent, python if recent else python + ". Put Python 3.11+ first on PATH."),
    }

    # Report unsupported hosts before running a test program.
    if supported and recent:
        try:
            with tempfile.TemporaryDirectory(prefix="gordon-doctor-") as tmp:
                checks.update(_native_checks(Path(tmp).resolve()))
        except OSError as exc:
            checks["temporary_directory"] = Check(False, f"{exc}. Set TMPDIR to a writable directory.")
        checks["verify"] = _verification()

    if not supported:
        return checks
    if HOST not in DIRECT:
        from .toolchain import find_zig
        tool = host_driver(select_backend(HOST))
        found = shutil.which(tool) if tool else find_zig()
        missing = tool or os.environ.get("GORDON_ZIG", "zig")
        checks["linker"] = Check(bool(found), f"Host toolchain: {found or 'missing ' + missing}")
        return checks

    from .source_build import live_x86, seed_driver
    try:
        driver, _ = seed_driver()
        method = "GNU binutils" if live_x86() else "x86 runtime snapshot"
        check = Check(True, f"Rebuild from seed ({' '.join(driver)}, {method})", required=False)
    except (ValueError, OSError) as exc:
        check = Check(False, f"Rebuild from seed ({exc})", required=False)
    checks["seed"] = check
    return checks


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gordon doctor", allow_abbrev=False,
                                     description="Check the installed Gordon toolchain offline.")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    checks = _diagnose()
    ok = all(check.ok for check in checks.values() if check.required)
    if args.json:
        report = {name: vars(check) for name, check in checks.items()}
        print(json.dumps(dict(version=__version__, ok=ok, checks=report), indent=2))
    else:
        print(f"Gordon {__version__}")
        for check in checks.values():
            if check.required:
                print(f"[{'ok' if check.ok else 'FAIL'}] {check.message}")
        print("Ready to build and run." if ok else "Fix the failures and run 'gordon doctor' again.")
        print("\nOptional features")
        for check in checks.values():
            if not check.required:
                print(f"[{'ok' if check.ok else 'warn'}] {check.message}")
    return 0 if ok else 1
