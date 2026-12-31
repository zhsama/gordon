"""Conservative diagnostics on gordonc's typed, unoptimized tree."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from . import workspace
from .artifacts import directory_lock, write_project
from .commands import _compiler
from .lex import BIT_COUNTS, BIT_REVERSALS, FITS_PREDICATES, ROTATIONS
from .project import find_root, resolve, sources

# checked_* can trap even when their results are ignored.
_TOTAL_CALLS = {"len", "argc", "if", "u64", "i64", *FITS_PREDICATES, *BIT_COUNTS, *BIT_REVERSALS, *ROTATIONS}


def _key(expr: dict) -> tuple | None:
    """Ignore positions only for expressions that cannot mutate state or fail."""
    kind = expr["kind"]
    if kind in {"int", "str", "bool"}:
        return kind, expr["type"], expr["value"]
    if kind == "float":
        # Signed zeros and distinct NaN payloads are observable through f64_bits.
        return kind, expr["bits"]
    if kind == "var":
        return kind, expr["name"]
    if kind == "field":
        base = _key(expr["base"])
        return (kind, base, expr["name"]) if base is not None else None
    if kind == "unary":
        arg = _key(expr["arg"])
        return (kind, expr["op"], arg) if arg is not None else None
    if kind == "binary" and expr["op"] not in {"/", "%"}:
        left = _key(expr["left"])
        right = _key(expr["right"])
        if left is not None and right is not None:
            return kind, expr["op"], left, right
    # For a lazy conditional, require the test and both branches to be safe.
    if kind == "call" and expr["name"] in _TOTAL_CALLS:
        args = tuple(_key(arg) for arg in expr["args"])
        if None not in args:
            return kind, expr["name"], args
    return None


def _same_return(yes: list, no: list) -> bool:
    if len(yes) != 1 or len(no) != 1 or yes[0]["kind"] != "return" or no[0]["kind"] != "return":
        return False
    a, b = yes[0]["value"], no[0]["value"]
    if a is None or b is None:
        return False
    key = _key(a)
    return key is not None and key == _key(b)


def _read(expr: dict | None, unread: dict) -> None:
    if not unread or expr is None:
        return
    if expr["kind"] == "var":
        unread.pop(expr["name"], None)
    elif expr["kind"] == "match":
        _read(expr["value"], unread)
        for case in expr["cases"]:
            _read(case["value"], unread)
    else:
        for child in expr.values():
            if isinstance(child, dict):
                _read(child, unread)
            elif isinstance(child, list):
                for arg in child:
                    _read(arg, unread)


def _function(fn: dict, unused: bool) -> list[dict]:
    if fn.get("extern") == "C" and fn["body"] is None:
        return []
    warnings = []
    # The type checker forbids overlapping local names. Sibling blocks can
    # reuse a name, so end each binding when its own block closes.
    unread = {}

    def warn(stmt, code, message):
        warnings.append(dict(file=fn["file"], line=stmt["line"], column=stmt["column"],
                             function=fn["name"], code=code, message=message))

    def block(body, previous=None):
        """Return whether control cannot reach the end of this block."""
        declared = []
        stops = False
        for index, stmt in enumerate(body):
            if stops:
                warn(stmt, "unreachable", "No path reaches this statement. Check where the block exits.")
                break

            kind = stmt["kind"]
            if unused:
                _read(stmt.get("value"), unread)
                _read(stmt.get("cond"), unread)
                _read(stmt.get("decreases"), unread)
                for invariant in stmt.get("invariants", ()):
                    _read(invariant, unread)
                if kind == "assign" and stmt["target"]["kind"] == "index":
                    _read(stmt["target"], unread)
                if kind in {"let", "var"}:
                    name = stmt["name"]
                    # Range lowering creates private names and a copy of the cursor.
                    if not name.startswith(("_", "$")) and not stmt["value"].get("name", "").startswith("$"):
                        declared.append(name)
                        unread[name] = stmt

            if kind == "assign":
                target, value = stmt["target"], stmt["value"]
                if target["kind"] == value["kind"] == "var" and target["name"] == value["name"]:
                    warn(stmt, "self-assignment",
                         f"Assigning '{target['name']}' to itself changes nothing. Check the right-hand side.")
            elif kind == "expr" and stmt["value"]["kind"] == "call":
                value = stmt["value"]
                if _key(value) is not None:
                    warn(stmt, "discarded-result",
                         f"The result of {value['name']}() is ignored. Use it or remove the call.")
                stops = value["name"] in {"exit", "panic"}
            elif kind in {"return", "break", "continue"}:
                stops = True
            elif kind == "if":
                # Only the first statement of an else block can inherit prior
                # tests. A call in an intervening condition may change globals.
                chain = previous if index == 0 and previous is not None else {}
                key = _key(stmt["cond"]) if chain or stmt["else"] else None
                if key is not None:
                    first = chain.setdefault(key, stmt)
                    if first is not stmt:
                        warn(stmt, "duplicate-condition",
                             f"This condition was already false at {first['line']}:{first['column']}. "
                             "Check the test for this branch.")
                    elif _same_return(stmt["then"], stmt["else"]):
                        warn(stmt, "identical-branches",
                             "Both branches return the same value. Check the intended results.")
                yes = block(stmt["then"])
                no = block(stmt["else"], chain if key is not None else None)
                stops = yes and no
            elif kind == "match":
                stops = True
                for case in stmt["cases"]:
                    if not block(case["body"]):
                        stops = False
            elif kind == "arena":
                stops = block(stmt["body"])
            elif kind == "while":
                block(stmt["body"])

        for name in declared:
            stmt = unread.pop(name, None)
            if stmt is not None:
                warn(stmt, "unused-binding",
                     f"'{name}' is never read. Check its uses and keep any calls you still need.")
        return stops

    block(fn["body"])
    return sorted(warnings, key=lambda w: (w["line"], w["column"]))


def _compile(files: list[Path]) -> bytes:
    return subprocess.check_output([_compiler(), "--dump-ir", "--lib", *files])


def _lint(args) -> list[dict]:
    if args.paths and not args.paths[0].is_dir():
        roots = [file for path in args.paths for file in sources(path)]
        raw = _compile(roots)
    else:
        root = find_root(args.paths[0] if args.paths else Path.cwd())
        with directory_lock(root):
            project = resolve(root)
            if args.locked:
                write_project(project, locked=True)
            roots = project.package.files
            raw = _compile(project.sources())
            if args.locked:
                write_project(resolve(root), locked=True)

    return analyze(raw, set(map(str, roots)), unused=args.unused)


def analyze(raw: bytes, files: set[str], *, unused: bool) -> list[dict]:
    """Check selected source files within a fully resolved, typed program."""
    try:
        ir = json.loads(raw)
        if ir["version"] != 1 or not isinstance(ir["functions"], list):
            raise ValueError("expected typed IR version 1")
        return [warning for fn in ir["functions"] if fn["file"] in files
                for warning in _function(fn, unused)]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError(f"lint: unsupported or malformed compiler IR: {exc}") from exc


def main(argv: list[str], *, selection=None) -> int:
    parser = argparse.ArgumentParser(
        prog="gordon lint", allow_abbrev=False,
        description="Find likely mistakes without changing or running the program.",
        epilog="Projects include dependencies for type checking but report warnings only in the selected package. "
               "No main function is needed. Lockfiles are never updated.")
    parser.add_argument("paths", type=Path, nargs="*", metavar="FILE_OR_PROJECT",
                        help="one project (default: current) or one or more .gd files")
    parser.add_argument("--locked", action="store_true", help="require an up-to-date project lockfile")
    parser.add_argument("--unused", action="store_true", help="also warn about unread local let and var bindings")
    parser.add_argument("--json", action="store_true", help="write one JSON report to stdout")
    parser.add_argument("--deny-warnings", action="store_true", help="exit 1 if any warnings are found")
    args = parser.parse_intermixed_args(argv)
    selected = selection and (selection.workspace or selection.package)
    if selected and args.paths:
        parser.error("workspace selection cannot be combined with explicit paths")
    if args.paths and (len(args.paths) != 1 or not args.paths[0].is_dir()):
        if args.locked:
            parser.error("--locked requires a project directory")
        for path in args.paths:
            if not path.is_file() or path.suffix != ".gd":
                parser.error(f"expected a .gd file or a single project directory, got {path}")

    warnings = []
    if selected:
        def collect():
            warnings.extend(_lint(args))
            return 0

        workspace.run("lint", selection.package, collect)
    else:
        if not args.paths:
            workspace.require_selection()
        warnings = _lint(args)

    if args.json:
        print(json.dumps(dict(version=1, warnings=warnings), ensure_ascii=False))
    elif warnings:
        for warning in warnings:
            print("{file}:{line}:{column}: warning[{code}]: {message}".format(**warning), file=sys.stderr)
    else:
        print("No warnings.")
    return int(args.deny_warnings and bool(warnings))
