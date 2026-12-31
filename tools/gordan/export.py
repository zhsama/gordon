"""Publish one validated set of functions as a C or WebAssembly library."""

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .artifacts import directory_lock, write_project
from .commands import Build
from .packages import export_destination
from .project import canonical, directory_link, regular_file
from .targets import HOST, WASI, parse_target
from .verify import (SolverError, VerificationError, add_jobs, inputs, pending_tree, require_total,
                     validate_inputs, verify)


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="gordan export", allow_abbrev=False,
                                     description="Export functions as a C ABI or WebAssembly library.")
    parser.add_argument("paths", type=Path, nargs="*", metavar="FILE_OR_PROJECT",
                        help="one project (default: current) or one or more .gd files")
    parser.add_argument("--function", action="append", required=True, metavar="NAME",
                        help="export NAME as gordan_NAME (repeatable, :: becomes _)")
    parser.add_argument("-o", "--output", type=Path, required=True, metavar="DIR",
                        help="new directory for the library and its interface")
    parser.add_argument("--kind", choices=("source", "object", "shared", "wasm"), default="source",
                        help="C11 source (default), object, shared library or standalone Wasm with JS bindings")
    parser.add_argument("--target", action="append", metavar="TARGET",
                        help="object or shared library target (default: current host)")
    parser.add_argument("--locked", action="store_true", help="require a current project lockfile")
    parser.add_argument("--verify", action="store_true",
                        help="prove contracts and termination before generating code")
    parser.add_argument("--timeout-ms", type=int, help="per Z3 query with --verify (default: 5000)")
    add_jobs(parser, default=None)
    args = parser.parse_intermixed_args(argv)
    args.paths = args.paths or [Path.cwd()]
    validate_inputs(parser, args.paths, args.locked)
    if args.timeout_ms is not None and not args.verify:
        parser.error("--timeout-ms requires --verify")
    if args.jobs is not None and not args.verify:
        parser.error("--jobs requires --verify")
    if args.target and args.kind in ("source", "wasm"):
        parser.error("--target requires --kind object or shared")
    args.target = parse_target(parser, args.target or [HOST])
    if args.kind in ("object", "shared") and args.target == WASI:
        parser.error("C ABI library exports require a native host with setjmp support")
    return args


def generate(args, build, staging):
    wasm = args.kind == "wasm"
    source = staging / ("gordan.wasm" if wasm else "gordan.c")
    header = staging / ("gordan.json" if wasm else "gordan.h")
    flags = ["--emit-wasm-lib" if wasm else "--emit-c-lib", "--header", header, "-o", source]
    for name in args.function:
        flags.extend(("--export", name))
    flags.extend(build.files)
    reports = []
    if args.verify:
        with pending_tree(build.compiler, flags) as raw:
            reports = verify(json.loads(raw), roots=args.function, jobs=args.jobs or 1,
                             timeout_ms=5000 if args.timeout_ms is None else args.timeout_ms)
            require_total(reports)
    else:
        subprocess.run([build.compiler, *flags], check=True)
    regular_file(header)
    regular_file(source)
    if wasm:
        shutil.copyfile(Path(__file__).with_name("wasm_library.mjs"), staging / "gordan.mjs")
    elif args.kind != "source":
        from .library import build_library

        regular_file(build_library(source, staging, args.target, args.kind))
    return reports


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    try:
        if args.output.exists() or directory_link(args.output):
            raise ValueError(f"destination already exists: {args.output}")
        # Other commands can use the project while Z3 and the linker run.
        # Recheck the input revision before making the complete bundle visible.
        with inputs(args.paths, args.locked) as (files, project):
            destination = (export_destination(project, args.output) if project
                           else canonical(args.output, strict=False))
            build = Build(project.package.root if project else Path.cwd(), files, project)
        destination.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
            staging = Path(temporary) / "library"
            staging.mkdir()
            reports = generate(args, build, staging)
            with directory_lock(build.root) if project else nullcontext():
                build.validate(compiled=True)
                if args.locked:
                    write_project(project, locked=True)
                if args.output.exists() or directory_link(args.output):
                    raise ValueError(f"destination already exists: {args.output}")
                staging.rename(destination)
    except (VerificationError, SolverError) as exc:
        print(f"export: {exc}", file=sys.stderr)
        return 1
    for report in reports:
        print(report)
    noun = "function" if len(args.function) == 1 else "functions"
    print(f"Exported {len(args.function)} {noun} to {destination}")
    return 0
