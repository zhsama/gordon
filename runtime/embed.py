"""Embed the runtime, its independently movable sections and rel32 edges."""

import argparse
from pathlib import Path
import re
import sys

SOURCE = Path(__file__).resolve().parent

if __package__:
    from . import freeze, macos, wasm, windows, x86
else:
    sys.path.insert(0, str(SOURCE))
    import freeze
    import macos
    import wasm
    import windows
    import x86

relocations = x86.relocations


def literal(name: str, data: bytes) -> str:
    escaped = "".join(f"\\x{byte:02x}" for byte in data)
    return f'const {name}: str = "{escaped}";'


def llvm_declarations() -> bytes:
    """Keep the IR declarations in sync with the runtime's scalar C ABI."""
    declarations = []
    pattern = re.compile(r"(_Noreturn )?(G|void) (gd_\w+)\(([^()]*)\) \{")
    for line in (SOURCE / "llvm.c").read_text(encoding="utf-8").splitlines():
        if not line.startswith(("G gd_", "void gd_", "_Noreturn void gd_", "_Noreturn G gd_")):
            continue
        match = pattern.fullmatch(line)
        if not match:
            raise ValueError(f"unsupported runtime signature: {line}")
        fatal, result, name, args = match.groups()
        types = []
        for arg in ([] if args == "void" else args.split(", ")):
            if re.fullmatch(r"G \w+", arg):
                types.append("i64")
            elif re.fullmatch(r"void \*\w+", arg):
                types.append("ptr")
            else:
                raise ValueError(f"unsupported ABI argument: {arg}")
        ret = "i64" if result == "G" else "void"
        attrs = " noreturn cold" if fatal else ""
        declarations.append(f"declare {ret} @{name}({', '.join(types)}){attrs}\n")
    if not declarations:
        raise ValueError("missing LLVM runtime declarations")
    return "".join(declarations).encode("ascii")


def generate(*, frozen_x86: bool = False) -> str:
    runtime = x86.frozen() if frozen_x86 else x86.build()
    lines = [literal("RT_IMAGE", runtime.image)]
    parallel = (SOURCE / "parallel.c").read_bytes()
    lines.append(literal("RT_PARALLEL_C", parallel.replace(
        b'#include "reduce.h"', (SOURCE / "reduce.h").read_bytes())))
    for name in ("portable_core", "portable_io", "library"):
        lines.append(literal("RT_" + name.upper(), (SOURCE / (name + ".h")).read_bytes()))
    declarations = llvm_declarations()
    lines.append(literal("RT_LLVM", declarations))
    lines.extend(freeze.generate(literal, declarations))
    lines.extend(wasm.generate(literal, declarations))
    lines.extend(windows.generate(literal, declarations))
    lines.extend(macos.generate(literal, declarations))
    lines.extend(runtime.constants(literal))
    decimal = (SOURCE / "decimal.gd").read_text(encoding="utf-8")
    library = "\n".join((decimal, (SOURCE / "float_text.gd").read_text(encoding="utf-8"),
                         (SOURCE / "float_io.gd").read_text(encoding="utf-8")))
    word_math = (SOURCE / "uint_math.gd").read_bytes()
    lines.append(literal("RT_FLOAT_IO", library.encode("utf-8")))
    lines.append(literal("RT_EQUALITY", (SOURCE / "equality.gd").read_bytes()))
    lines.append(literal("RT_UINT_MATH", word_math))
    lines.append(literal("RT_UINT_IO", (SOURCE / "uint_io.gd").read_bytes()))
    # Compile the same rounding and unsigned division algorithms into gordonc.
    lines.extend((decimal.rstrip(), "", word_math.decode("ascii").rstrip()))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen-x86", action="store_true",
                        help="use the checked-in Linux x86-64 runtime without GNU binutils")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.write_text(generate(frozen_x86=args.frozen_x86), encoding="ascii", newline="\n")
    except (OSError, ValueError) as error:
        sys.exit(f"embed.py: {error}")
