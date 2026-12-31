"""gordon verify: prove contracts on compiler-produced typed IR."""

import argparse
from contextlib import ExitStack, contextmanager, nullcontext
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from ..artifacts import directory_lock, staged, write_project
from ..commands import _compiler, _destination, has_entry_prefix, suite_inputs
from ..targets import (HOST, NATIVE, add_backend, add_workers, parse_backend,
                       parse_target, parse_workers, select_backend, target_output)
from ..project import (LEGACY_LOCK, LEGACY_MANIFEST, LOCK, MANIFEST, canonical, file_hash,
                       find_root, regular_file, resolve, sources)
from .engine import VerificationError, verify
from .errors import fail
from .solver import SolverError


def add_jobs(parser, *, default=1):
    def count(value):
        n = int(value)
        if n < 1:
            raise argparse.ArgumentTypeError("expected at least one verification job")
        return n

    parser.add_argument("-j", "--jobs", type=count, metavar="N", default=default,
                        help="prove independent call groups concurrently (default: 1)")


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gordon verify", allow_abbrev=False,
                                     description="Verify contracts, arithmetic safety and index bounds")
    parser.add_argument("paths", type=Path, nargs="*", metavar="FILE_OR_PROJECT",
                        help="one project (default: current) or one or more .gd files")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--function", metavar="NAME", help="check NAME and its callees (generic names select all compiled instances)")
    scope.add_argument("--all", action="store_true", help="include unused dependency functions")
    scope.add_argument("-o", type=Path, dest="output", metavar="PATH",
                       help="publish an executable only after total verification from main")
    parser.add_argument("--tests", action="store_true",
                        help="verify test_* entries, zero i64 results and callees without executing them "
                             "(--function selects one exact test name)")
    parser.add_argument("--target", action="append", help="build a verified executable for TARGET (requires -o)")
    add_backend(parser)
    add_workers(parser)
    parser.add_argument("--total", action="store_true", help="reject partial correctness")
    parser.add_argument("--erase-contracts", action="store_true",
                        help="omit proved pure contracts from the executable (requires -o)")
    parser.add_argument("--allow-io", action="store_true",
                        help="assume successful standard I/O and arbitrary input bytes")
    parser.add_argument("--emit-smt", type=Path, metavar="DIR",
                        help="write the typed IR and replayable SMT-LIB queries to a new directory")
    parser.add_argument("--locked", action="store_true", help="require a current project lockfile")
    parser.add_argument("--timeout-ms", type=int, default=5000, help="per Z3 query (default: 5000)")
    add_jobs(parser)
    return parser


def parse_args(argv):
    parser = argument_parser()
    args = parser.parse_intermixed_args(argv)
    args.paths = args.paths or [Path.cwd()]
    if args.tests:
        if args.output or args.all:
            parser.error("--tests cannot be combined with -o or --all")
        if len(args.paths) != 1 or not args.paths[0].is_dir():
            parser.error("--tests requires a project directory")
    validate_inputs(parser, args.paths, args.locked)
    if args.erase_contracts and not args.output:
        parser.error("--erase-contracts requires -o")
    if args.target:
        if not args.output:
            parser.error("--target requires -o")
        args.target = parse_target(parser, args.target)
    else:
        args.target = HOST if args.output else None
    if args.backend and not args.output:
        parser.error("--backend requires -o")
    if args.output:
        args.backend = select_backend(args.target, parse_backend(parser, args.backend, args.target))
    if args.workers is not None:
        if not args.output:
            parser.error("--workers requires -o")
        args.workers = parse_workers(parser, args.workers)
    return args


def validate_inputs(parser, paths, locked):
    if len(paths) > 1 and any(not p.is_file() for p in paths):
        parser.error("expected a single project or a list of .gd files")
    if locked and (len(paths) != 1 or not paths[0].is_dir()):
        parser.error("--locked requires a project directory")


@contextmanager
def inputs(paths, locked):
    if len(paths) != 1 or not paths[0].is_dir():
        yield [file for path in paths for file in sources(path)], None
        return
    root = find_root(paths[0])
    with directory_lock(root):
        project = resolve(root)
        if locked:
            write_project(project, locked=True)
        yield project.sources(), project
        if locked:
            write_project(resolve(root), locked=True)


def check_destination(path, files, project):
    _destination(path)
    reserved = list(files)
    if project:
        reserved.extend(project.native_files())
        for package in project.packages.values():
            reserved.extend((package.root / MANIFEST, package.root / LOCK,
                             package.root / LEGACY_MANIFEST, package.root / LEGACY_LOCK))
    destination = canonical(path, strict=False)
    if destination in reserved:
        raise ValueError(f"output would overwrite an input file: {path}")
    if path.exists() or path.is_symlink():
        regular_file(path)
        if any(item.exists() and path.samefile(item) for item in reserved):
            raise ValueError(f"output would overwrite an input file: {path}")


def require_total(reports):
    for report in reports:
        if not report.terminates:
            raise VerificationError(f"verify: cannot prove termination of {report.name}")


def select_tests(entries, function):
    if not entries:
        raise ValueError("no test_* functions in the root package")
    if function is None:
        return entries
    if function not in entries:
        raise ValueError(f"{function!r} is not a test entry in the root package")
    return [function]


def check_test_entries(ir, roots):
    # --dump-ir --lib skips the compiler's executable entry checks.
    functions = {fn["name"]: fn for fn in ir["functions"]}
    for name in roots:
        fn = functions.get(name)
        if not fn or "extern" in fn or "[" in name or not has_entry_prefix(name, "test_"):
            raise VerificationError(f"invalid or missing concrete test entry: {name}")
        if fn["params"] or fn["type"] not in ("void", "i64"):
            fail(fn, fn, "test entry must take no parameters and return i64 or void")


def prove(args, output, project, raw, entries):
    ir = json.loads(raw)
    templates = {t["name"] for t in ir.get("templates", ()) if t["kind"] == "fn"}
    if output and any(g["mutable"] for g in ir["globals"]):
        raise VerificationError("verify: executable verification excludes mutable globals")
    roots = None
    if output:
        roots = ["main"]
    elif args.tests:
        roots = select_tests(entries, args.function)
        check_test_entries(ir, roots)
    elif args.function in templates:
        roots = [fn["name"] for fn in ir["functions"] if fn["name"].startswith(args.function + "[")]
        if not roots:
            raise VerificationError(
                f"generic function {args.function} has no concrete instances: add a call with concrete type arguments")
    elif args.function is not None:
        roots = [args.function]
    elif project is not None and not args.all:
        package_files = set(project.package.files)
        roots = [fn["name"] for fn in ir["functions"] if Path(fn["file"]) in package_files]
    if args.emit_smt:
        args.emit_smt.mkdir()
        (args.emit_smt / "program.json").write_bytes(raw)
    reports = verify(ir, timeout_ms=args.timeout_ms,
                     allow_io=args.allow_io, roots=roots, trace=args.emit_smt, jobs=args.jobs, tests=args.tests)
    if args.total or output:
        require_total(reports)
    return roots, reports, bool(templates)


@contextmanager
def pending_tree(compiler, flags, *, erase_contracts=False):
    """Keep the checked tree alive. An exception closes stdin without authorizing code generation."""
    with subprocess.Popen([compiler, "--emit-ir", "--await-proof", *flags],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        raw = child.stdout.readline()
        if not raw:
            raise VerificationError("verify: compilation failed")
        yield raw
        answer = b"erase-contracts\n" if erase_contracts else b"keep-contracts\n"
        tail, _ = child.communicate(answer)
        if child.returncode or tail:
            raise VerificationError("verify: code generation failed")


@contextmanager
def compiled_tree(paths, locked, output, *, destination=None, erase_contracts=False,
                  target=NATIVE, backend="auto", tests=False, workers=None):
    """Generate an executable only after the consumer accepts this exact tree."""
    with ExitStack() as stack:
        with inputs(paths, locked) as (files, project):
            entries = None
            if tests:
                if not project:
                    raise VerificationError("test verification requires a project directory")
                files, entries, _ = suite_inputs("test", project, files)
            compiler = _compiler()
            if output:
                if project and project.native_files():
                    raise VerificationError("verify: cannot certify an executable linked with [native] C sources")
                check_destination(destination or output, files, project)
                mode, dest = stack.enter_context(target_output(output, target, backend))
                if workers is not None:
                    mode.extend(("--workers", str(workers)))
                raw = stack.enter_context(pending_tree(
                    compiler, [*mode, "-o", dest, *files], erase_contracts=erase_contracts))
            else:
                result = subprocess.run([compiler, "--dump-ir", "--lib", *files],
                                        stdout=subprocess.PIPE)
                raw = result.stdout
                if not raw or result.returncode:
                    raise VerificationError("verify: compilation failed")
        yield raw, project, entries


def _check_trace(path, output=None):
    if path.exists() and path.is_dir() and not path.is_symlink():
        try:
            _destination(path)
        except ValueError as exc:
            if "overwrite" in str(exc):
                raise
        raise ValueError(f"--emit-smt requires a new directory: {path}")
    _destination(path)
    if path.exists() or path.is_symlink():
        raise ValueError(f"--emit-smt requires a new directory: {path}")
    if output is not None and canonical(path, strict=False) == canonical(output, strict=False):
        raise ValueError("-o and --emit-smt must use different paths")


def run(args, output):
    if args.emit_smt:
        _check_trace(args.emit_smt, args.output)
    with compiled_tree(args.paths, args.locked, output, destination=args.output,
                       erase_contracts=args.erase_contracts, target=args.target,
                       backend=args.backend, tests=args.tests, workers=args.workers) as (raw, project, entries):
        roots, reports, generic = prove(args, output, project, raw, entries)
    if args.emit_smt:
        data = {
            "version": 1,
            "roots": roots,
            "total": bool(args.total or output),
            "contracts_erased": args.erase_contracts,
            "program_sha256": hashlib.sha256(raw).hexdigest(),
            "allow_io": args.allow_io,
            "timeout_ms": args.timeout_ms,
            "executable_sha256": file_hash(output) if output else None,
            "reports": [report.record() for report in reports],
        }
        if args.workers is not None:
            data.update(version=5, target=args.target, backend=args.backend, workers=args.workers)
        elif output and (args.target != NATIVE or args.backend != "native"):
            data.update(version=3, target=args.target, backend=args.backend)
        if args.tests:
            data.update(version=4, test_function=args.function)
        report = json.dumps(data, indent=2, ensure_ascii=False)
        report_path = args.emit_smt / "report.json"
        report_path.write_text(report + "\n", encoding="utf-8", newline="\n")
        (args.emit_smt / "report.sha256").write_text(file_hash(report_path) + "\n", encoding="ascii", newline="\n")
    return reports, generic


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    try:
        if args.output:
            _destination(args.output)
        if args.emit_smt:
            _check_trace(args.emit_smt, args.output)
        with staged(args.output) if args.output else nullcontext() as output:
            reports, generic = run(args, output)
    except VerificationError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (ValueError, OSError, SolverError, subprocess.CalledProcessError) as exc:
        print(f"verify: {exc}", file=sys.stderr)
        return 1
    except (KeyError, TypeError, RecursionError) as exc:
        print(f"verify: unsupported or malformed compiler IR: {exc}", file=sys.stderr)
        return 1
    if generic:
        print("generic functions: only the concrete instances listed below were verified")
    if args.allow_io:
        print("assumption: standard I/O completes successfully; input bytes are arbitrary")
    if args.erase_contracts:
        print("omitted verified contracts; assertions and runtime safety checks remain")
    for report in reports:
        print(report)
    return 0
