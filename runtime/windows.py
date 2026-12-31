"""Rebuild or verify the two Win64 console templates with the pinned Zig.

Only this maintainer command needs the cross toolchain. The compiler embeds
complete PE32+ images and binds gd_entry when it appends the program sections.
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


HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "windows.json"
SOURCES = ("windows.c", "windows.py", "llvm.c", "portable_core.h", "portable_io.h",
           "schedule.h", "parallel.c", "reduce.h")
ARCHES = {"x86_64": (0x8664, "i386:x86-64", "X64"), "aarch64": (0xAA64, "arm64", "ARM64")}

# Create import libraries from system API names alone. /nodefaultlib keeps
# CRT startup, compiler support libraries and their dependencies out of the PE.
IMPORTS = {
    "KERNEL32": """
        CloseHandle CompareStringOrdinal CreateFileW CreateThread DeleteFileW ExitProcess
        GetCommandLineW GetCurrentProcessId GetFileInformationByHandle GetFileSizeEx
        GetFileType GetFullPathNameW GetLastError GetProcessHeap GetStdHandle
        HeapAlloc HeapFree HeapReAlloc LocalFree MoveFileExW MultiByteToWideChar
        QueryPerformanceCounter QueryPerformanceFrequency ReadFile SetFileInformationByHandle
        WaitForSingleObject WideCharToMultiByte WriteFile lstrlenA lstrlenW
    """,
    "SHELL32": "CommandLineToArgvW",
}


def source_digest() -> str:
    digest = hashlib.sha256()
    for name in SOURCES:
        digest.update(name.encode() + b"\0")
        digest.update(hashlib.sha256((HERE / name).read_bytes()).digest())
    return digest.hexdigest()


def build(zig: str, arch: str, work: Path) -> tuple[bytes, dict[str, int]]:
    _, machine, _ = ARCHES[arch]
    obj, exe, listing = work / "runtime.obj", work / "runtime.exe", work / "runtime.map"
    subprocess.run([zig, "cc", "-target", f"{arch}-windows-gnu", "-std=c11", "-Oz", "-g0",
                    "-ffreestanding", "-fno-stack-protector", "-fomit-frame-pointer",
                    "-fasynchronous-unwind-tables", "-c", HERE / "windows.c", "-o", obj], check=True)
    libraries = []
    for dll, imports in IMPORTS.items():
        definition, lib = work / f"{dll}.def", work / f"{dll}.lib"
        definition.write_text(f"LIBRARY {dll}.dll\nEXPORTS\n" + "\n".join(imports.split()) + "\n",
                              encoding="ascii")
        subprocess.run([zig, "dlltool", "-m", machine, "-d", definition, "-l", lib], check=True)
        libraries.append(lib)
    subprocess.run([zig, "lld-link", "/nodefaultlib", "/subsystem:console", "/entry:g_start",
                    "/timestamp:0", "/stack:8388608", f"/map:{listing}", f"/out:{exe}",
                    obj, *libraries], check=True)

    # The map's Rva+Base column gives addresses without adding an export
    # table or retaining a COFF symbol table in the executable.
    raw = exe.read_bytes()
    pe, = struct.unpack_from("<I", raw, 60)
    base, = struct.unpack_from("<Q", raw, pe + 24 + 24)
    public = listing.read_bytes().partition(b"Static symbols")[0]
    symbols = {name.decode("ascii"): int(address, 16) - base for name, address in
               re.findall(rb"\s+gd_(\w+)\s+([0-9a-fA-F]{16})\s", public)}
    return raw, symbols


def validate(arch: str, raw: bytes, symbols: dict[str, int], names: list[str]) -> None:
    """Check the PE invariants used by the compiler when extending a template."""
    machine, _, _ = ARCHES[arch]
    pe, = struct.unpack_from("<I", raw, 60)
    signature, cpu, count, timestamp, symtab, entries, width, flags = struct.unpack_from("<4sHHIIIHH", raw, pe)
    opt = pe + 24
    if (raw[:2] != b"MZ" or signature != b"PE\0\0" or cpu != machine or width != 240
            or raw[opt:opt + 2] != b"\x0b\x02" or flags & 0x2023 != 0x22
            or timestamp or symtab or entries):
        raise ValueError(f"{arch}: expected a reproducible PE32+ executable")
    entry, = struct.unpack_from("<I", raw, opt + 16)
    align, file_align = struct.unpack_from("<II", raw, opt + 32)
    size, headers, checksum, subsystem, attrs = struct.unpack_from("<IIIHH", raw, opt + 56)
    table = opt + width
    end = table + count * 40
    # Four empty section headers are needed for code, read-only data,
    # globals and the combined runtime/program exception directory.
    if ((align, file_align) != (4096, 512) or headers % 512 or headers > align
            or end + 4 * 40 > headers or any(raw[end:headers]) or checksum
            or subsystem != 3 or attrs & 0x560 != 0x160):
        raise ValueError(f"{arch}: incompatible console layout or missing ASLR, NX or SEH")
    sections = {}
    file_end, image_end = headers, align
    for pos in range(table, end, 40):
        name, length, rva, stored, offset = struct.unpack_from("<8sIIII", raw, pos)
        if rva != image_end or stored % 512 or (stored and offset != file_end):
            raise ValueError(f"{arch}: noncontiguous runtime section {name!r}")
        file_end += stored
        image_end += (length + 4095) & -4096
        sections[name.rstrip(b"\0")] = (rva, length, offset)
    if file_end != len(raw) or image_end != size or set(sections) != {
            b".text", b".rdata", b".data", b".pdata", b".reloc"}:
        raise ValueError(f"{arch}: unexpected runtime sections or overlay")

    pdata, length, pos = sections[b".pdata"]
    exceptions, certificate, relocations = struct.iter_unpack("<II", raw[opt + 136:opt + 160])
    x64 = arch == "x86_64"
    if (exceptions != (pdata, length) or not length or length % (12 if x64 else 8)
            or certificate != (0, 0) or relocations != sections[b".reloc"][:2] or not relocations[1]):
        raise ValueError(f"{arch}: invalid exception, certificate or relocation directory")

    text, length, offset = sections[b".text"]
    if (sorted(symbols) != names or not all(text <= pc < text + length and (x64 or pc % 4 == 0)
                                           for pc in [entry, *symbols.values()])):
        raise ValueError(f"{arch}: missing or invalid runtime entry points")
    # The patch must lie entirely before the first unwind range.
    first, = struct.unpack_from("<I", raw, pos)
    jump = b"\xe9\0\0\0\0" if x64 else b"\x01\0\0\x14"
    site = symbols["entry"]
    if site + len(jump) > first or not raw.startswith(jump, offset + site - text):
        raise ValueError(f"{arch}: expected a leaf jump at gd_entry")


def handlers(declarations: bytes) -> list[str]:
    return sorted(["entry", "schedule", *re.findall(r"@gd_(\w+)\(", declarations.decode("ascii"))])


def generate(literal, declarations: bytes) -> list[str]:
    data = json.loads(SNAPSHOT.read_text("ascii"))
    if data["source_sha256"] != source_digest():
        raise ValueError("stale Windows runtimes, run python3 runtime/windows.py --update")
    names = handlers(declarations)
    lines = []
    for arch, (_, _, prefix) in ARCHES.items():
        info = data[arch]
        raw = bytes.fromhex("".join(info["image"]))
        validate(arch, raw, info["symbols"], names)
        lines.append(literal(f"RT_WIN_{prefix}", raw))
    lines.extend(("", "fn windows_handler(name: str, x64: bool) -> i64 {"))
    for name in names:
        x = data["x86_64"]["symbols"][name]
        a = data["aarch64"]["symbols"][name]
        lines.extend((f'    if name == "{name}" {{', f"        return if x64 {{ {x} }} else {{ {a} }};", "    }"))
    lines += ['    panic("internal error: missing Windows runtime symbol");', "}", ""]
    return lines


def main() -> None:
    import embed
    sys.path.insert(0, str(HERE.parent / "tools"))
    from gordon.toolchain import ZIG_VERSION, find_zig

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default=find_zig(), help=f"Zig {ZIG_VERSION} executable")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="compare against the checked-in runtime images")
    action.add_argument("--update", action="store_true", help="replace both runtime images")
    args = parser.parse_args()
    if not args.zig or subprocess.check_output([args.zig, "version"], text=True).strip() != ZIG_VERSION:
        parser.error(f"rebuilding Windows runtimes requires Zig {ZIG_VERSION}")
    names = handlers(embed.llvm_declarations())
    data = {"source_sha256": source_digest()}
    for arch in ARCHES:
        with tempfile.TemporaryDirectory() as work:
            raw, symbols = build(args.zig, arch, Path(work))
        validate(arch, raw, symbols, names)
        data[arch] = {"symbols": symbols, "image": [raw[i:i + 32].hex() for i in range(0, len(raw), 32)]}
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("ascii")
    if args.update:
        SNAPSHOT.write_bytes(encoded)
    elif encoded != SNAPSHOT.read_bytes():
        sys.exit("the rebuilt Windows runtimes differ from windows.json")
    print(hashlib.sha256(encoded).hexdigest(), " windows.json")


if __name__ == "__main__":
    main()
