"""Freeze or check the WASI command and import-free Wasm library with the pinned Zig.

Both templates reserve gd_entry. The compiler replaces just that body and
appends new functions, so runtime indices need no relocation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "wasm.json"
SOURCES = ("wasm.c", "wasm.py", "wasm_io.h", "wasm_alloc.h", "llvm.c", "portable_core.h", "portable_io.h")
TEMPLATES = {"module": "WM_", "library": "WL_"}
LIBRARY_FUNCTIONS = (
    "gd_fail", "gd_array", "gd_record", "gd_snapshot", "gd_drop", "gd_len",
    "gd_equal", "gd_text", "gd_slice", "gd_concat", "gd_parse_int", "gd_str_int", "gd_panic",
)
MAGIC = b"\0asm\x01\0\0\0"
I64 = 0x7e


def source_digest() -> str:
    digest = hashlib.sha256()
    for name in SOURCES:
        digest.update(name.encode() + b"\0")
        digest.update(hashlib.sha256((HERE / name).read_bytes()).digest())
    return digest.hexdigest()


def build(zig: str, work: Path, names: list[str], library: bool) -> bytes:
    cc = [zig, "cc", "-target", "wasm32-wasi", "-mcpu=mvp"]
    obj, output = work / "runtime.o", work / "runtime.wasm"
    flags = ["-DG_WASM_LIBRARY"] if library else []
    subprocess.run([*cc, "-std=c11", "-Oz", "-ffreestanding", "-fno-stack-protector",
                    *flags, "-c", HERE / "wasm.c", "-o", obj], check=True)
    exports = ["-Wl,--export=" + name for name in names]
    # Gordan locals use the VM operand and call stacks. Only the runtime
    # wrappers have addressable C frames in linear memory.
    subprocess.run([*cc, "-nostdlib", "-Wl,-z,stack-size=65536", "-Wl,--no-entry",
                    "-Wl,--export-memory", *exports, "-s", obj, "-o", output], check=True)
    return output.read_bytes()


class Reader:
    """Decode just the structural fields used by the template splice."""

    def __init__(self, raw: bytes):
        self.raw = raw
        self.pos = 0

    def take(self, size: int) -> bytes:
        start = self.pos
        self.pos += size
        if self.pos > len(self.raw):
            raise ValueError("truncated Wasm runtime")
        return self.raw[start:self.pos]

    def uint(self) -> int:
        value = 0
        for shift in range(0, 32, 7):
            byte = self.take(1)[0]
            value |= (byte & 127) << shift
            if byte < 128 and value < 1 << 32:
                return value
        raise ValueError("invalid Wasm u32")

    def blob(self) -> bytes:
        return self.take(self.uint())

    def finish(self):
        if self.pos != len(self.raw):
            raise ValueError("unexpected data in Wasm runtime section")


def sections(raw: bytes) -> dict[int, bytes]:
    reader = Reader(raw)
    if reader.take(8) != MAGIC:
        raise ValueError("expected a version 1 WebAssembly module")
    result = {}
    while reader.pos < len(raw):
        code, payload = reader.take(1)[0], reader.blob()
        if not code:
            continue
        if code not in (1, 2, 3, 4, 5, 6, 7, 9, 10, 11) or code <= max(result, default=0):
            raise ValueError(f"unsupported Wasm template section {code}")
        result[code] = payload
    if not {1, 3, 5, 7, 10} <= result.keys():
        raise ValueError("missing required Wasm runtime section")
    return result


def signatures(declarations: bytes, library: bool) -> dict[str, tuple[bytes, bytes]]:
    functions = {}
    for ret, name, args in re.findall(rb"declare (i64|void) @(gd_\w+)\(([^()]*)\)", declarations):
        params = args.split(b", ") if args else []
        if name in (b"gd_mark", b"gd_reset"):
            continue
        if set(params) - {b"i64"}:
            raise ValueError(f"unsupported Wasm signature for {name!r}")
        functions[name.decode()] = bytes([I64]) * len(params), bytes([I64]) if ret == b"i64" else b""
    if library:
        # Only these scalar wrappers are independent of the command host.
        functions = {name: functions[name] for name in LIBRARY_FUNCTIONS}
        functions["gd_error"] = b"", bytes([I64])
    else:
        functions["_start"] = b"", b""
    functions["gd_entry"] = b"", bytes([I64])
    # The two 32-bit fields of an arena mark fit in a single i64.
    functions["gd_temp"] = bytes([I64]), bytes([I64])
    functions["gd_mark"] = b"", bytes([I64])
    functions["gd_reset"] = bytes([I64]), b""
    return functions


def inspect(raw: bytes, declarations: bytes, library: bool) -> dict:
    parts = sections(raw)
    types = Reader(parts[1])
    signatures_by_type = []
    for _ in range(types.uint()):
        if types.take(1) != b"\x60":
            raise ValueError("unexpected Wasm runtime type")
        signatures_by_type.append((types.blob(), types.blob()))
    types.finish()

    imports = Reader(parts.get(2, b"\0"))
    imported = imports.uint()
    if library and imported:
        raise ValueError("Wasm library must have no imports")
    if not library and not imported:
        raise ValueError("missing WASI command imports")
    for _ in range(imported):
        module, name = imports.blob(), imports.blob()
        if module != b"wasi_snapshot_preview1" or imports.take(1) != b"\0":
            raise ValueError(f"unexpected Wasm runtime import {module!r}.{name!r}")
        if imports.uint() >= len(signatures_by_type):
            raise ValueError("undefined Wasm function signature")
    imports.finish()

    funcs = Reader(parts[3])
    count = funcs.uint()
    indices = [funcs.uint() for _ in range(count)]
    funcs.finish()
    if any(i >= len(signatures_by_type) for i in indices):
        raise ValueError("undefined Wasm function signature")

    memory = Reader(parts[5])
    if memory.uint() != 1 or memory.uint() != 0:
        raise ValueError("expected one growable, unshared 32-bit memory")
    pages = memory.uint()
    memory.finish()

    exports = Reader(parts[7])
    functions = signatures(declarations, library)
    symbols = {}
    has_memory = False
    for _ in range(exports.uint()):
        name, kind, index = exports.blob().decode("ascii"), exports.take(1)[0], exports.uint()
        if name == "memory" and kind == 2 and index == 0 and not has_memory:
            has_memory = True
            continue
        if kind != 0 or name not in functions or name in symbols or not imported <= index < imported + count:
            raise ValueError(f"unexpected Wasm runtime export {name}")
        if functions[name] != signatures_by_type[indices[index - imported]]:
            raise ValueError(f"wrong Wasm runtime signature for {name}")
        symbols[name] = index
    exports.finish()
    if not has_memory or functions.keys() != symbols.keys() or not 0 < pages < 32768:
        raise ValueError("unexpected Wasm runtime memory or missing entry points")
    # Replacing the placeholder must not also replace gd_error or gd_mark.
    if any(index == symbols["gd_entry"] for name, index in symbols.items() if name != "gd_entry"):
        raise ValueError("Wasm runtime entry point shares its body with another export")

    code = Reader(parts[10])
    if code.uint() != count:
        raise ValueError("Wasm function and code section lengths differ")
    start = code.pos
    entry = symbols["gd_entry"] - imported
    for i in range(count):
        if i == entry:
            before = code.raw[start:code.pos]
        body = code.blob()
        if not body.endswith(b"\x0b"):
            raise ValueError("malformed Wasm runtime function")
        if i == entry:
            after = code.raw[code.pos:]
    code.finish()
    chunks = {"CODE_BEFORE": before, "CODE_AFTER": after}
    numbers = {"USER_BASE": imported + count, "STATIC": pages << 16}
    if not library:
        numbers["START"] = symbols["_start"]
    for section, name in ((1, "TYPE"), (3, "FUNCTION"), (11, "DATA")):
        reader = Reader(parts.get(section, b"\0"))
        numbers[name + "_COUNT"] = reader.uint()
        chunks["SEGMENTS" if name == "DATA" else name + "S"] = reader.raw[reader.pos:]
    for section, name in ((2, "IMPORTS"), (4, "TABLE"), (6, "GLOBALS"), (9, "ELEMENTS")):
        chunks[name] = parts.get(section, b"")
    return {"numbers": numbers, "chunks": chunks, "symbols": symbols}


def generate(literal, declarations: bytes) -> list[str]:
    data = json.loads(SNAPSHOT.read_text("ascii"))
    if data["source_sha256"] != source_digest():
        raise ValueError("stale Wasm runtimes, run python3 runtime/wasm.py --update")
    lines = []
    handlers = {}
    for key, prefix in TEMPLATES.items():
        info = inspect(bytes.fromhex("".join(data[key])), declarations, key == "library")
        lines.extend(literal(prefix + name, chunk) for name, chunk in info["chunks"].items())
        lines.extend(f"const {prefix}{name}: i64 = {value};" for name, value in info["numbers"].items())
        handlers[key] = []
        for name, index in sorted(info["symbols"].items()):
            if name.startswith("gd_") and name != "gd_entry":
                handlers[key].extend((f'        if name == "{name[3:]}" {{',
                                      f"            return {index};", "        }"))
    lines.extend(("", "fn wm_handler(name: str) -> i64 {", "    if export_count != 0 {",
                  *handlers["library"], "    } else {", *handlers["module"], "    }",
                  '    panic("internal error: missing Wasm runtime symbol");', '}', ''))
    return lines


def main():
    import embed
    sys.path.insert(0, str(HERE.parent / "tools"))
    from gordan.toolchain import ZIG_VERSION, find_zig

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default=find_zig(), help=f"Zig {ZIG_VERSION} executable")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="compare against the checked-in images")
    action.add_argument("--update", action="store_true", help="replace both runtime images")
    args = parser.parse_args()
    if not args.zig or subprocess.check_output([args.zig, "version"], text=True).strip() != ZIG_VERSION:
        parser.error(f"rebuilding the Wasm runtimes requires Zig {ZIG_VERSION}")
    declarations = embed.llvm_declarations()
    data = {"source_sha256": source_digest()}
    for key in TEMPLATES:
        library = key == "library"
        with tempfile.TemporaryDirectory() as work:
            raw = build(args.zig, Path(work), sorted(signatures(declarations, library)), library)
        inspect(raw, declarations, library)
        data[key] = [raw[i:i + 32].hex() for i in range(0, len(raw), 32)]
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("ascii")
    if args.update:
        SNAPSHOT.write_bytes(encoded)
    elif encoded != SNAPSHOT.read_bytes():
        sys.exit("the rebuilt Wasm runtimes differ from wasm.json")
    print(hashlib.sha256(encoded).hexdigest(), " wasm.json")


if __name__ == "__main__":
    main()
