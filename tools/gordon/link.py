"""Finish an emitted Gordon translation unit without invoking the frontend."""

import argparse
import os
from pathlib import Path
import shutil

from .artifacts import staged
from .commands import _check_link_output, _destination
from .project import file_hash, regular_file
from .targets import (ASSEMBLY, DIRECT, HOST, TEXT, WASI, add_link, artifact_name, parse_links,
                      parse_target)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gordon link", allow_abbrev=False,
                                     description="Link a Gordon translation unit without gordonc.")
    parser.add_argument("input", type=Path, help="LLVM IR (.ll), C11 (.c) or target assembly (.s)")
    parser.add_argument("--target", action="append", metavar="TARGET", help="default: current host")
    parser.add_argument("-o", dest="output", type=Path, metavar="FILE")
    add_link(parser)
    args = parser.parse_args(argv)
    target = parse_target(parser, args.target or [HOST])
    backend = {".ll": "llvm", ".c": "c", ".s": "asm"}.get(args.input.suffix)
    if not backend:
        parser.error("expected a .ll, .c or .s file from gordon build --emit-*")
    inputs = parse_links(parser, args.link)
    # Preserve standalone assembly's historical musl driver. Explicit inputs
    # must use the same ABI and driver as a one-pass source build.
    link_target = target
    if not inputs and backend == "asm" and target in DIRECT and target.endswith("-linux"):
        link_target = target + "-musl"
    plan = ASSEMBLY.get(link_target) if backend == "asm" else TEXT[backend]
    if not plan:
        parser.error(f"{target} has no assembly backend, see 'gordon targets'")

    source = regular_file(args.input)
    default = "a.out" if target == HOST and os.name != "nt" else artifact_name("a", target)
    output = _destination(args.output or Path(default))
    _check_link_output(output, inputs)
    if output.exists() and source.samefile(output):
        raise ValueError(f"output aliases the translation unit: {source}")

    digest = file_hash(source)
    with staged(output) as result:
        with plan.link_input(result, link_target, inputs) as unit:
            shutil.copyfile(source, unit)
            if file_hash(unit) != digest:
                raise ValueError("input changed while copying, please retry")
        if file_hash(regular_file(source)) != digest:
            raise ValueError("input changed while linking, please retry")
        if target != WASI and not os.access(result, os.X_OK):
            raise ValueError("linker did not produce an executable")
    return 0
