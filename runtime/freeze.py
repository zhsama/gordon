"""Rebuild and verify the freestanding Linux runtimes with the pinned Zig.

Source builds use the checked-in images so a C compiler and GNU binutils
remain sufficient for bootstrapping on x86-64. No image is ever executed by
this script. Regenerate all images together when a runtime input changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

if __package__:
    from .direct import ARCHES, ELF32, build
else:
    from direct import ARCHES, ELF32, build

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "linux.json"
SOURCES = ("direct.c", "direct.ld", "direct.py", "llvm.c", "portable_core.h", "portable_io.h",
           "parallel_linux.h", "reduce.h", "spawn_risc.h", "spawn_legacy.h", "spawn_mainframe.h", "schedule.h")
ORIGIN = 256
HELPERS32 = ("div", "rem", "mul_fits", "checked_mul", "umul_fits", "checked_umul", "to_i64", "to_f64")


def source_digest() -> str:
    digest = hashlib.sha256()
    for name in SOURCES:
        digest.update(name.encode() + b"\0")
        digest.update(hashlib.sha256((HERE / name).read_bytes()).digest())
    return digest.hexdigest()


def extract(arch: str, path: Path) -> dict:
    """Read one linked ELF image, including its public function offsets."""
    machine, flags, _ = ARCHES[arch]
    raw = path.read_bytes()
    order, encoding = (">", 2) if arch == "s390x" else ("<", 1)
    narrow = arch in ELF32
    header = order + ("HHI4I6H" if narrow else "HHIQQQI6H")
    section_header = struct.Struct(order + ("10I" if narrow else "IIQQQQIIQQ"))
    kind, cpu, _, entry, _, start, abi, _, _, _, width, count, _ = struct.unpack_from(header, raw, 16)
    if (raw[:7] != b"\x7fELF" + bytes((1 if narrow else 2, encoding, 1))
            or kind != 2 or cpu != machine or abi != flags or width != section_header.size):
        raise ValueError(f"{arch}: unexpected runtime ELF format")
    sections = [section_header.unpack_from(raw, start + i * width) for i in range(count)]
    loaded = [section for section in sections if section[2] & 2 and section[5]]
    if len(loaded) != 1 or any(s[1] in (4, 9) and s[5] for s in sections):
        raise ValueError(f"{arch}: expected a single section with no outstanding relocations")
    section = loaded[0]
    _, kind, attrs, address, pos, size, *_ = section
    if (kind != 1 or attrs & 7 != 6 or address != ORIGIN or pos != ORIGIN or entry != ORIGIN
            or pos + size > min(len(raw), 65536)):
        raise ValueError(f"{arch}: runtime must be a compact read-only executable section")
    text = raw[pos:pos + size]
    symbols = {}
    pool = None
    toc = None
    trampolines = {}
    for _, kind, _, _, pos, size, link, _, _, stride in sections:
        if kind != 2:  # SHT_SYMTAB
            continue
        names = sections[link][4]
        for site in range(pos, pos + size, stride):
            if narrow:
                off, value, _, info, _, index = struct.unpack_from(order + "IIIBBH", raw, site)
            else:
                off, info, _, index, value, _ = struct.unpack_from(order + "IBBHQQ", raw, site)
            if not off or not index:
                continue
            name = raw[names + off:raw.index(0, names + off)].decode("ascii")
            if index >= count:
                if name in ("gd_entry", "gd_state"):
                    trampolines[name] = value
                continue
            if arch == "armv7" and (name == "$t" or name.startswith("$t.")):
                raise ValueError("ARMv7 runtime contains Thumb code")
            if name == "g_pool_start":
                pool = value
            if name == ".TOC.":
                toc = value
            if info & 15 == 2 and name.startswith("gd_") and sections[index] == section:
                symbols[name[3:]] = value
    if trampolines != {"gd_entry": 160 if narrow else 232, "gd_state": 192 if narrow else 244}:
        raise ValueError(f"{arch}: unexpected runtime trampoline locations")
    if not pool or not ORIGIN < pool <= symbols["schedule"] < ORIGIN + len(text):
        raise ValueError(f"{arch}: missing scheduler suffix")
    image = {"entry": entry, "symbols": symbols, "pool": pool,
             "code": [text[i:i + 32].hex() for i in range(0, len(text), 32)]}
    if arch == "powerpc64le":
        # All runtime entry points must fit one signed displacement from r2.
        if toc != 0x8000:
            raise ValueError("unexpected PowerPC64LE TOC base")
        image["toc"] = toc
    return image


def generate(literal, declarations: bytes) -> list[str]:
    data = json.loads(SNAPSHOT.read_text("ascii"))
    if data["source_sha256"] != source_digest():
        raise ValueError("stale Linux runtimes, run python3 runtime/freeze.py --update")
    names = sorted(n.decode("ascii") for n in re.findall(rb"@gd_(\w+)\(", declarations))
    names.append("schedule")
    lines = []
    for arch, (_, _, prefix) in ARCHES.items():
        info = data[arch]
        raw = bytes.fromhex("".join(info["code"]))
        alignment = {"i686": 1, "riscv32": 2, "riscv64": 2, "s390x": 2}.get(arch, 4)
        expected = sorted([*names, *HELPERS32]) if arch in ELF32 else sorted(names)
        pool = info["pool"]
        if (not ORIGIN < pool <= info["symbols"]["schedule"] or pool % 4
                or any(pc >= pool for name, pc in info["symbols"].items() if name != "schedule")):
            raise ValueError(f"invalid Linux scheduler boundary for {arch}")
        if (info["entry"] != ORIGIN or sorted(info["symbols"]) != expected
                or not 0 < len(raw) <= 65536 - ORIGIN
                or not all(ORIGIN <= pc < ORIGIN + len(raw) and pc % alignment == 0
                           for pc in info["symbols"].values())):
            raise ValueError(f"invalid Linux runtime image for {arch}")
        lines.extend((literal(f"RT_{prefix}", raw), f"const RT_{prefix}_ENTRY: i64 = {info['entry']};"))
        if arch == "powerpc64le":
            lines.append(f"const RT_{prefix}_TOC: i64 = {info['toc']};")
    lines.extend(("", "fn direct_serial_end(arch: i64) -> i64 {"))
    for arch, (_, _, prefix) in ARCHES.items():
        lines.extend((f"    if arch == ASM_{prefix} {{", f"        return {data[arch]['pool']};", "    }"))
    lines.extend(('    panic("internal error: unknown Linux runtime");', "}", "",
                  "fn direct_handler(name: str, arch: i64) -> i64 {"))
    for name in [*names, *HELPERS32]:
        lines.append(f'    if name == "{name}" {{')
        for arch, (_, _, prefix) in ARCHES.items():
            if name not in data[arch]["symbols"]:
                continue
            address = data[arch]["symbols"][name]
            lines.extend((f"        if arch == ASM_{prefix} {{", f"            return {address};", "        }"))
        lines.append("    }")
    lines += ['    panic("internal error: missing Linux runtime symbol");', '}', '']
    return lines


def main() -> None:
    sys.path.insert(0, str(HERE.parent / "tools"))
    from gordon.toolchain import ZIG_VERSION, find_zig

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default=find_zig(), help=f"Zig {ZIG_VERSION} executable")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="compare against the checked-in runtime images")
    action.add_argument("--update", action="store_true", help="replace all runtime images")
    args = parser.parse_args()
    if not args.zig or subprocess.check_output([args.zig, "version"], text=True).strip() != ZIG_VERSION:
        parser.error(f"rebuilding Linux runtimes requires Zig {ZIG_VERSION}")
    data = {"source_sha256": source_digest()}
    with tempfile.TemporaryDirectory() as work:
        for arch in ARCHES:
            path = Path(work) / (arch + ".elf")
            build(args.zig, arch, path)
            data[arch] = extract(arch, path)
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("ascii")
    if args.update:
        SNAPSHOT.write_bytes(encoded)
    elif encoded != SNAPSHOT.read_bytes():
        sys.exit("the rebuilt Linux runtimes differ from linux.json")
    print(hashlib.sha256(encoded).hexdigest(), " linux.json")


if __name__ == "__main__":
    main()
