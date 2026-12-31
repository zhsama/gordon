"""Prepare the two Darwin runtime images for Gordan's Mach-O writer.

Zig fixes the displacements inside the runtime. Moving all its code, constants,
stubs and imported pointers by the same whole pages preserves those references.
The compiler binds the application separately and signs the resulting image.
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
SNAPSHOT = HERE / "macos.json"
SOURCES = ("macos.py", "llvm.c", "portable_core.h", "portable_io.h", "schedule.h", "parallel.c", "reduce.h")
ARCHES = {"x86_64": (0x1000007, "X64"), "aarch64": (0x100000c, "ARM64")}
BASE = 1 << 32
APP = 2048
SEGMENT, SYMTAB, DYSYMTAB = 0x19, 2, 11
MAIN, DYLD, UUID, SIGNATURE = 0x80000028, 0x80000022, 0x1b, 0x1d


def digest() -> str:
    result = hashlib.sha256()
    for name in SOURCES:
        result.update(name.encode() + b"\0")
        result.update(hashlib.sha256((HERE / name).read_bytes()).digest())
    return result.hexdigest()


def build(zig, arch, names, work):
    # The real entry point is a tail transfer. Reserve enough room even
    # for an out-of-range AArch64 target (ADRP, ADD and BR).
    source = r'''#define _POSIX_C_SOURCE 200809L
#include "llvm.c"
#include "schedule.h"
__asm__(".text\n.p2align 2\n.globl _gd_entry\n.private_extern _gd_entry\n_gd_entry:\n.space 12");
'''
    source += "".join(f'__asm__(".no_dead_strip _gd_{name}");\n' for name in names)
    (work / "runtime.c").write_text(source, encoding="ascii")
    subprocess.run([zig, "cc", "-target", f"{arch}-macos.11.0", "-std=c11", "-Oz", "-g0",
                    "-fno-stack-protector", "-fno-asynchronous-unwind-tables", "-fno-unwind-tables",
                    "-fno-jump-tables", "-fvisibility=hidden", "-fno-omit-frame-pointer",
                    "-I", HERE, "runtime.c", "-o", "runtime"], check=True, cwd=work)
    return (work / "runtime").read_bytes()


def command_layout(image: bytearray, arch: str):
    magic, cpu, _, kind, count, size, flags, _ = struct.unpack_from("<8I", image)
    if (magic, cpu, kind) != (0xfeedfacf, ARCHES[arch][0], 2) or not flags & 0x200000:
        raise ValueError("expected a position-independent Darwin executable")
    if 32 + size + 176 > APP:
        raise ValueError("Darwin load commands outgrew the reserved header")
    # Insert the application code and read-only literal sections at the
    # beginning of __TEXT. Existing section numbers move by two.
    text = 32 + 72
    first = text + 72
    if struct.unpack_from("<II", image, text) != (SEGMENT, 392):
        raise ValueError("unexpected Darwin text segment")
    image[first + 160:32 + size + 160] = image[first:32 + size]
    image[first:first + 160] = bytes(160)
    for section, name, alignment, attributes in [(first, b"__text", 4, 0x80000400),
                                                  (first + 80, b"__const", 3, 0)]:
        struct.pack_into("<16s16sQQII", image, section, name, b"__TEXT", BASE + APP, 0, APP, alignment)
        struct.pack_into("<I", image, section + 64, attributes)
    struct.pack_into("<I", image, text + 4, 552)
    struct.pack_into("<I", image, text + 64, 6)
    struct.pack_into("<16s", image, first + 160, b"__runtime")
    size += 160
    pos = 32
    sections, segments, commands = {}, {}, {}
    for _ in range(count):
        code, length = struct.unpack_from("<II", image, pos)
        if length < 8 or length % 8 or pos + length > 32 + size:
            raise ValueError("invalid Darwin load command")
        if code == SEGMENT:
            name, va, _, off, _, _, _, n = struct.unpack_from("<16s4Q3I", image, pos + 8)
            name = name.rstrip(b"\0")
            if length != 72 + 80 * n or (name != b"__PAGEZERO" and va != off + BASE):
                raise ValueError("invalid Darwin segment")
            segments[name] = pos
            for section in range(pos + 72, pos + length, 80):
                label = bytes(image[section:section + 16]).rstrip(b"\0")
                if label in sections or any(image[section + 56:section + 64]):
                    raise ValueError("duplicate Darwin section or unlinked relocations")
                sections[label] = section
        elif code in commands:
            raise ValueError("duplicate Darwin load command")
        else:
            commands[code] = pos
        pos += length
    if pos != 32 + size or list(segments) != [b"__PAGEZERO", b"__TEXT", b"__DATA_CONST",
                                             b"__DATA", b"__LINKEDIT"]:
        raise ValueError("unexpected Darwin segment layout")
    if list(sections) != [b"__text", b"__const", b"__runtime", b"__stubs", b"__stub_helper", b"__cstring",
                          b"__got", b"__la_symbol_ptr", b"__data", b"__bss"]:
        raise ValueError("unexpected Darwin sections")
    if SIGNATURE not in commands:
        commands[SIGNATURE] = pos
        struct.pack_into("<II", image, pos, SIGNATURE, 16)
        size += 16
        count += 1
    struct.pack_into("<II", image, 16, count, size)
    if set(commands) != {DYLD, 0x26, 0x29, SYMTAB, DYSYMTAB, 0xe, MAIN, 0x2a, 0x32, UUID, 0xc, SIGNATURE}:
        raise ValueError("unexpected Darwin load commands")
    return segments, sections, commands


def lazy_bindings(image, arch, dyld, lazy, helper):
    # Each import has one SET_SEGMENT, SET_SYMBOL, SET_DYLIB, DO_BIND, DONE
    # program. Its helper passes the program's byte offset to dyld. Derive
    # that offset here, including for linkers that emit a zero placeholder.
    rebase, rsize, _, _, _, _, start, size = struct.unpack_from("<8I", image, dyld + 8)
    slots, nbytes = struct.unpack_from("<QQ", image, lazy + 32)
    base, length = struct.unpack_from("<QQ", image, helper + 32)
    if nbytes % 8 or nbytes // 8 >= 128 or not image.startswith(
            b"\x11\x23\0\x60" + bytes([nbytes // 8, 0]), rebase) or rsize != 8:
        raise ValueError("unrecognized Darwin pointer rebase table")
    pos = start
    for disp in range(0, nbytes, 8):
        record = pos
        address = bytes([disp]) if disp < 128 else bytes([(disp & 127) | 128, disp >> 7])
        prefix = b"\x73" + address + b"\x40"
        if not image.startswith(prefix, pos):
            raise ValueError("unexpected Darwin lazy pointer offset")
        pos = image.index(0, pos + len(prefix), start + size) + 1
        if not image.startswith(b"\x11\x90\0", pos):
            raise ValueError("unexpected Darwin lazy bind operation")
        pos += 3
        target, = struct.unpack_from("<Q", image, slots - BASE + disp)
        if not base <= target < base + length:
            raise ValueError("invalid Darwin lazy binding helper")
        at = target - BASE
        if arch == "aarch64":
            if not image.startswith(b"\x50\0\0\x18", at):
                raise ValueError("expected a literal load in the ARM64 helper")
            at += 8
        else:
            if image[at] != 0x68:
                raise ValueError("expected a push in the x86-64 helper")
            at += 1
        struct.pack_into("<I", image, at, record - start)
    if any(image[pos:start + size]):
        raise ValueError("unrecognized Darwin lazy binding data")


def prepare(arch, raw, names):
    image = bytearray(raw)
    seg, sec, cmd = command_layout(image, arch)

    def word(at):
        return struct.unpack_from("<I", image, at)[0]

    text, got, data, link = [seg[key] for key in (b"__TEXT", b"__DATA_CONST", b"__DATA", b"__LINKEDIT")]
    dyld, symbols = cmd[DYLD], cmd[SYMTAB]
    first = word(sec[b"__runtime"] + 48)
    if not APP <= first <= word(text + 48) or any(image[32 + word(20):first]):
        raise ValueError("insufficient space for Darwin application code")
    if word(sec[b"__bss"] + 32) + word(sec[b"__bss"] + 40) != word(data + 24) + word(data + 32):
        raise ValueError("expected Darwin zero-fill storage at the end of __DATA")
    if any(word(cmd[c] + 12) for c in (0x26, 0x29)):
        raise ValueError("unexpected Darwin function or literal map")
    if not image.startswith(b"/usr/lib/libSystem.B.dylib\0", cmd[0xc] + 24):
        raise ValueError("expected Darwin libSystem imports")
    handlers = {}
    external = []
    for i in range(word(symbols + 12)):
        at = word(symbols + 8) + i * 16
        key, kind, section, _, address = struct.unpack_from("<IBBHQ", image, at)
        pos = word(symbols + 16) + key
        name = bytes(image[pos:image.index(0, pos)]).decode("ascii")
        if kind & 14 == 0 and not address:
            continue
        if kind & 14 != 14 or not 0 < section <= len(sec) - 2:
            raise ValueError("unexpected Darwin symbol type")
        if kind == 15:
            external.append(name)
        if name == "__mh_execute_header" and address == BASE:
            continue
        image[at + 5] += 2
        # Only private externs are handlers. The thread callback is a local gd_* symbol.
        if kind == 0x1e and name.startswith("_gd_"):  # N_PEXT | N_SECT
            if section != 1 or not first <= address - BASE < first + word(sec[b"__runtime"] + 40):
                raise ValueError("invalid Darwin runtime symbol")
            handlers[name[4:]] = address - BASE
    if set(handlers) != set(names) or any(image[handlers["entry"]:handlers["entry"] + 12]):
        raise ValueError("missing Darwin runtime entry points")
    if sorted(external) != ["___dso_handle", "__mh_execute_header"]:
        raise ValueError("unexpected public Darwin symbols")
    lazy_bindings(image, arch, dyld, sec[b"__la_symbol_ptr"], sec[b"__stub_helper"])
    # The header export is fixed. The last terminal (___dso_handle) is
    # rewritten with its final image-relative offset by the compiler.
    export = word(dyld + 40)
    trie = b"\0\1__\0\x06\0\x02mh_execute_header\0(_dso_handle\0,\x02\0\0\0"
    if word(dyld + 44) < len(trie) + 8 or not image.startswith(trie, export):
        raise ValueError("unexpected Darwin export trie")
    limit = word(symbols + 16) + word(symbols + 20)
    if limit > len(image) or not word(link + 40) < limit:
        raise ValueError("invalid end of Darwin link data")
    struct.pack_into("<16s", image, cmd[UUID] + 8, b"")
    struct.pack_into("<Q", image, cmd[SIGNATURE] + 8, 0)
    header = image[:32 + word(20)]
    chunks = {"HEAD": header, "CODE": image[first:word(text + 48)],
              "LINK": image[word(link + 40):limit]}
    for label, segment in [("GOT", got), ("DATA", data)]:
        begin = word(segment + 40)
        chunks[label] = image[begin:begin + word(segment + 48)]

    # Only the low words need relocation. Every address below __LINKEDIT
    # has the same slide, including code referenced by dyld's lazy pointers.
    slides = [text + 32, text + 48, got + 24, got + 40, data + 24, data + 40, cmd[MAIN] + 8]
    for section in list(sec.values())[2:]:
        slides.append(section + 32)
        if word(section + 48):
            slides.append(section + 48)
    links = [link + 24, link + 40, symbols + 8, symbols + 16, cmd[DYSYMTAB] + 56,
             cmd[0x26] + 8, cmd[0x29] + 8, *range(dyld + 8, dyld + 48, 8)]
    info = dict(APP=APP, APP_SECTION=sec[b"__text"], LITERALS=sec[b"__const"], RUNTIME=sec[b"__runtime"],
                TEXT=text, GOT=got, DATA=data, LINKEDIT=link, BSS=sec[b"__bss"], LAZY=sec[b"__la_symbol_ptr"],
                DSO=sec[b"__data"], SYMTAB=symbols, DYLD=dyld, EXPORT_SIZE=len(trie), UUID=cmd[UUID] + 8,
                SIGN=cmd[SIGNATURE])
    return chunks, handlers, (info, slides, links)


def handlers(declarations):
    return sorted(["entry", "schedule", *re.findall(r"@gd_(\w+)\(", declarations.decode("ascii"))])


def generate(literal, declarations):
    data = json.loads(SNAPSHOT.read_text("ascii"))
    if data["source_sha256"] != digest():
        raise ValueError("stale Darwin runtimes, run python3 runtime/macos.py --update")
    lines, functions, layout = [], {}, None
    names = handlers(declarations)
    for arch, (_, suffix) in ARCHES.items():
        raw = bytes.fromhex("".join(data[arch]))
        chunks, functions[arch], fields = prepare(arch, raw, names)
        if layout is not None and fields != layout:
            raise ValueError("Darwin runtime layouts differ")
        layout = fields
        lines.extend(literal(f"RT_MAC_{suffix}_{key}", value) for key, value in chunks.items())
    info, slides, links = layout
    lines.extend(f"const MAC_{key}: i64 = {value};" for key, value in info.items())
    lines.append(literal("MAC_SLIDES", struct.pack(f"<{len(slides)}H", *slides)))
    lines.append(literal("MAC_LINKS", struct.pack(f"<{len(links)}H", *links)))
    lines.extend(("", "fn macos_handler(name: str, x64: bool) -> i64 {"))
    for name in names:
        x, a = functions["x86_64"][name], functions["aarch64"][name]
        lines.extend((f'    if name == "{name}" {{', f"        return if x64 {{ {x} }} else {{ {a} }};", "    }"))
    lines += ['    panic("internal error: missing Darwin runtime symbol");', '}', '']
    return lines


def main():
    import embed
    sys.path.insert(0, str(HERE.parent / "tools"))
    from gordan.toolchain import ZIG_VERSION, find_zig

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default=find_zig(), help=f"Zig {ZIG_VERSION} executable")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="compare both Darwin runtime images")
    action.add_argument("--update", action="store_true", help="replace both Darwin runtime images")
    args = parser.parse_args()
    if not args.zig or subprocess.check_output([args.zig, "version"], text=True).strip() != ZIG_VERSION:
        parser.error(f"rebuilding Darwin runtimes requires Zig {ZIG_VERSION}")
    names = handlers(embed.llvm_declarations())
    data = {"source_sha256": digest()}
    for arch in ARCHES:
        with tempfile.TemporaryDirectory() as work:
            raw = build(args.zig, arch, names, Path(work))
        prepare(arch, raw, names)
        data[arch] = [raw[i:i + 32].hex() for i in range(0, len(raw), 32)]
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("ascii")
    if args.update:
        SNAPSHOT.write_bytes(encoded)
    elif encoded != SNAPSHOT.read_bytes():
        sys.exit("the rebuilt Darwin runtimes differ from macos.json")
    print(hashlib.sha256(encoded).hexdigest(), " macos.json")


if __name__ == "__main__":
    main()
