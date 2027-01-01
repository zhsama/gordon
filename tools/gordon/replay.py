"""Rebuild verification queries from a saved typed IR and compare the evidence."""

import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys
import tempfile

from .lex import QUALIFIED
from .project import directory_link, file_hash
from .targets import NATIVE, canonical_target, select_backend
from .verify import add_jobs, check_test_entries, compiled_tree, select_tests, validate_inputs
from .verify.engine import VerificationError, verify
from .verify.solver import SolverError


@contextmanager
def _directory(path):
    if os.name == "nt":
        # Windows has no dir_fd operations. Reject junctions and symbolic links
        # before opening the trace, then validate each opened file's identity.
        path = path.absolute()
        for part in (*reversed(path.parents), path):
            if directory_link(part) or not part.is_dir():
                raise ValueError(f"expected a directory without links: {part}")
        yield path
        return
    # Pin each component so a link cannot redirect a later read.
    with ExitStack() as stack:
        fd = None
        for part in path.parts or (".",):
            fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


@contextmanager
def _file(directory, name):
    # O_NONBLOCK keeps an unexpected FIFO from hanging the reader before fstat.
    before = None
    if os.name == "nt":
        name = directory / name
        before = name.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"expected a regular file without links: {name}")

    def opener(path, flags):
        if os.name == "nt":
            return os.open(path, flags)
        return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=directory)

    with open(name, "rb", opener=opener) as stream:
        info = os.fstat(stream.fileno())
        if before is not None and not os.path.samestat(before, info):
            raise ValueError(f"file changed during replay: {name}")
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"expected a regular file without hard links: {name!r}")
        yield stream


def _invalid_number(value):
    raise ValueError("verification records require integer JSON numbers")


_NAME = re.compile(QUALIFIED)


def _concrete(name):
    """Recognize nested type applications in compiler-canonical spelling."""
    if not isinstance(name, str):
        return False
    depth = pos = 0
    while word := _NAME.match(name, pos):
        pos = word.end()
        if name.startswith("[", pos):
            depth += 1
            pos += 1
            continue
        while depth and name.startswith("]", pos):
            depth -= 1
            pos += 1
        if not depth:
            return pos == len(name)
        if not name.startswith(",", pos):
            return False
        pos += 1
    return False


def _function_name(name):
    return isinstance(name, str) and _concrete(name.removeprefix("$eq:"))


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    # Ranges, discarded patterns and structural comparisons introduce private symbols, never types.
    if "type" in obj and not _concrete(obj["type"]):
        raise ValueError("invalid IR type")
    if "name" in obj and not _function_name(obj["name"]):
        if not isinstance(obj["name"], str) or not re.fullmatch(r"\$(?:lhs|rhs|(?:a|b|index|bound|discard)[0-9]+)", obj["name"]):
            raise ValueError("invalid IR name")
    for key in ("line", "column"):
        if key in obj and (type(obj[key]) is not int or obj[key] < 1):
            raise ValueError(f"invalid IR {key}")
    return obj


def _decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                      parse_float=_invalid_number, parse_constant=_invalid_number)


def _load(directory):
    with _file(directory, "report.json") as stream:
        raw = stream.read()
    checksum = hashlib.sha256(raw).hexdigest().encode("ascii") + b"\n"
    with _file(directory, "report.sha256") as stream:
        if stream.read(len(checksum) + 1) != checksum:
            raise ValueError("report.json SHA-256 mismatch")
    report = _decode(raw)
    fields = {"version", "roots", "total", "program_sha256", "allow_io",
              "timeout_ms", "executable_sha256", "contracts_erased", "reports"}
    if not isinstance(report, dict) or type(report.get("version")) is not int:
        raise ValueError("incomplete or unsupported report.json")
    if report["version"] in (2, 3, 5):
        fields.add("target")
        target = report.get("target")
        if (not isinstance(target, str) or canonical_target(target) != target
                or not report.get("executable_sha256")):
            raise ValueError("invalid build target in report.json")
        if report["version"] in (3, 5):
            fields.add("backend")
            backend = report.get("backend")
            if (not isinstance(backend, str) or select_backend(target, backend) != backend
                    or (report["version"] == 3 and backend == "native" and target == NATIVE)):
                raise ValueError("invalid backend in report.json")
            if report["version"] == 5:
                fields.add("workers")
                workers = report.get("workers")
                if type(workers) is not int or not 1 <= workers <= 64:
                    raise ValueError("invalid workers in report.json")
        elif target == NATIVE:
            raise ValueError("invalid portable target in report.json")
    elif report["version"] == 4:
        fields.add("test_function")
    if report["version"] not in (1, 2, 3, 4, 5) or report.keys() != fields:
        raise ValueError("incomplete or unsupported report.json")
    for flag in ("total", "allow_io", "contracts_erased"):
        if type(report[flag]) is not bool:
            raise ValueError(f"invalid {flag} in report.json")
    roots = report["roots"]
    if roots is not None and (not isinstance(roots, list) or not roots
                              or not all(_function_name(name) for name in roots)
                              or len(set(roots)) != len(roots)):
        raise ValueError("invalid roots in report.json")
    if "test_function" in report:
        function = report["test_function"]
        if (report["executable_sha256"] is not None or not roots or roots != sorted(roots)
                or (function is not None and roots != [function])):
            raise ValueError("invalid test verification report")

    with _file(directory, "program.json") as stream:
        raw = stream.read()
    if hashlib.sha256(raw).hexdigest() != report["program_sha256"]:
        raise ValueError("program.json SHA-256 mismatch")
    ir = _decode(raw)
    if (type(ir["version"]) is not int
            or not all(isinstance(ir[key], list) for key in ("functions", "globals", "structs", "enums"))):
        raise ValueError("invalid program.json")
    for fn in ir["functions"]:
        if "extern" in fn:
            body_valid = (fn["extern"] == "C" and fn["body"] is None and not fn.get("pure")
                          and not fn["requires"] and not fn["ensures"] and fn.get("decreases") is None)
        else:
            body_valid = isinstance(fn["body"], list)
        if (not body_valid or not isinstance(fn["file"], str) or not fn["file"]
                or not all(isinstance(fn[k], list) for k in ("params", "requires", "ensures"))):
            raise ValueError("invalid function in program.json")
    if "test_function" in report:
        check_test_entries(ir, roots)
    return report, ir


def _check_binary(report, ir, binary):
    digest = report["executable_sha256"]
    if digest is None:
        if report["contracts_erased"]:
            raise ValueError("contracts_erased requires an executable SHA-256")
        if binary is not None:
            raise ValueError("no executable SHA-256 recorded (create the record with verify -o FILE)")
        return
    if not re.fullmatch("[0-9a-f]{64}", digest) or report["roots"] != ["main"] or not report["total"]:
        raise ValueError("invalid executable verification report")
    if any(g["mutable"] is not False for g in ir["globals"]):
        raise ValueError("executable verification excludes mutable globals")
    entry = next((fn for fn in ir["functions"] if fn["name"] == "main"), None)
    if not entry or entry["params"] or entry["type"] not in ("void", "i64"):
        raise ValueError("invalid executable entry function")
    if binary is not None:
        with _directory(binary.parent) as parent, _file(parent, binary.name) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"executable SHA-256 mismatch: {binary}")


def _relocatable(ir):
    # Only declaration locations can move. Retain basenames and the partition
    # of declarations into files, including distinct dependencies named lib.gd.
    files = {}
    normalized = ir.copy()
    for key in ("functions", "globals", "structs", "enums", "templates"):
        if key not in ir:
            continue
        declarations = []
        for entry in ir[key]:
            path = entry["file"]
            name = PureWindowsPath(path).name if PureWindowsPath(path).drive else Path(path).name
            identity = files.setdefault(path, len(files)), name
            declarations.append({**entry, "file": identity})
        normalized[key] = declarations
    return json.dumps(normalized, sort_keys=True)


@contextmanager
def _source_check(paths, locked, report, ir, directory):
    # Never open a filename taken from the record. Compile only the files
    # explicitly supplied by the caller, including resolved project dependencies.
    digest = report["executable_sha256"]
    output = directory / "rebuilt" if digest else None
    tests = "test_function" in report
    backend = report.get("backend", "c" if report["version"] == 2 else "native")
    with compiled_tree(paths, locked, output, erase_contracts=report["contracts_erased"],
                       target=report.get("target", NATIVE), backend=backend, tests=tests,
                       workers=report.get("workers")) as (raw, _, entries):
        if _relocatable(_decode(raw)) != _relocatable(ir):
            raise ValueError("source does not match the recorded typed IR")
        if tests and select_tests(entries, report["test_function"]) != report["roots"]:
            raise ValueError("source does not match the recorded test entries")
        yield
    if output and file_hash(output) != digest:
        raise ValueError("rebuilt executable SHA-256 mismatch")


def _replay(trace, binary, *, paths=(), locked=False, jobs=1):
    with ExitStack() as stack:
        directory = stack.enter_context(_directory(trace))
        tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="gordon-replay-"))
        report, ir = _load(directory)
        _check_binary(report, ir, binary)
        # Let the engine reproduce both entry order (script numbers) and
        # completion order (reports). Never submit the supplied scripts to Z3.
        generated = Path(tmp)
        if paths:
            stack.enter_context(_source_check(paths, locked, report, ir, generated))
        models = {}
        for item in report["reports"]:
            if "models" in item:
                if not isinstance(item["models"], list) or not item["models"]:
                    raise ValueError("invalid model candidates in report.json")
                models[item["name"]] = item["models"]
        # Older records used a single expansion size. Rebuild that query
        # sequence and still compare every generated script and report.
        compact = any(item.get("compact_models") is True for item in report["reports"])
        sparse_folds = any(item.get("sparse_folds") is True for item in report["reports"])
        pinned_divisions = any(item.get("pinned_divisions") is True for item in report["reports"])
        propagated_divisors = any(item.get("propagated_divisors") is True for item in report["reports"])
        reports = verify(ir, timeout_ms=report["timeout_ms"], roots=report["roots"],
                         allow_io=report["allow_io"], trace=generated, jobs=jobs, tests="test_function" in report,
                         replay_models=models, compact_models=compact, sparse_folds=sparse_folds,
                         pinned_divisions=pinned_divisions, propagated_divisors=propagated_divisors)
        if report["total"] and any(not item.terminates for item in reports):
            raise ValueError("cannot prove termination for a total verification record")
        # JSON distinguishes true from 1 and false from 0, unlike Python equality.
        expected = json.dumps([item.record() for item in reports], sort_keys=True)
        if json.dumps(report["reports"], sort_keys=True) != expected:
            raise ValueError("verification results differ from report.json")

        scripts = sorted(generated.iterdir())
        names = {"report.json", "report.sha256", "program.json", *(p.name for p in scripts)}
        difference = names.symmetric_difference(os.listdir(directory))
        if difference:
            raise ValueError(f"missing or unexpected trace entry: {min(difference)!r}")
        for script in scripts:
            with _file(directory, script.name) as stream:
                if stream.read(script.stat().st_size + 1) != script.read_bytes():
                    raise ValueError(f"SMT trace mismatch: {script.name}")
    return report, reports


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gordon replay", allow_abbrev=False,
                                     description="Recheck a complete gordon verify --emit-smt record")
    parser.add_argument("trace", type=Path, metavar="TRACE_DIR")
    parser.add_argument("--binary", type=Path, metavar="FILE",
                        help="compare the recorded executable SHA-256 without running FILE")
    parser.add_argument("--source", type=Path, nargs="+", default=[], metavar="FILE_OR_PROJECT",
                        help="recompile sources, compare typed IR and rebuild a recorded executable")
    parser.add_argument("--locked", action="store_true", help="require a current lockfile for --source PROJECT")
    add_jobs(parser)
    args = parser.parse_args(argv)
    validate_inputs(parser, args.source, args.locked)
    try:
        report, reports = _replay(args.trace, args.binary, paths=args.source, locked=args.locked, jobs=args.jobs)
    except (OSError, ValueError, SolverError, VerificationError, subprocess.CalledProcessError) as exc:
        print(f"replay: {exc}", file=sys.stderr)
        return 1
    except (KeyError, IndexError, AttributeError, TypeError, RecursionError, OverflowError) as exc:
        print(f"replay: malformed verification record: {exc}", file=sys.stderr)
        return 1
    if report["allow_io"]:
        print("assumption: standard I/O completes successfully; input bytes are arbitrary")
    if report.get("target"):
        print(f"recorded build target: {report['target']} ({report.get('backend', 'c')})")
    if "workers" in report:
        print(f"recorded build option: --workers {report['workers']}")
    if report["contracts_erased"]:
        print("recorded build option: --erase-contracts")
    for item in reports:
        print(item)
    print(f"replayed {len(reports)} {'function' if len(reports) == 1 else 'functions'}")
    if args.source:
        print("source matched the recorded typed IR")
        if report["executable_sha256"] is not None:
            print("rebuilt executable SHA-256 matched")
    if args.binary is not None:
        print("executable SHA-256 matched")
    elif not args.source and report["executable_sha256"] is not None:
        print("executable SHA-256 not checked (use --binary FILE)")
    return 0
