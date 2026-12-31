"""Check that a linker produced the requested class, machine and executable ABI."""

from __future__ import annotations

from pathlib import Path
import struct
from typing import BinaryIO

from .targets import ANDROID_API, ANDROID_PAGE_SIZE, is_android

_ANDROID32 = b"/system/bin/linker\0"
_ANDROID64 = b"/system/bin/linker64\0"

# ELF e_machine, PE Machine and Mach-O cputype use different number spaces.
_ELF = {"x86_64": 62, "aarch64": 183, "riscv32": 243, "riscv64": 243, "armv7": 40, "i686": 3,
        "loongarch64": 258, "powerpc64le": 21, "s390x": 22}
_PE = {"x86_64": 0x8664, "aarch64": 0xAA64}
_MACH = {"x86_64": 0x01000007, "aarch64": 0x0100000C}
_FREEBSD_INTERP = b"/libexec/ld-elf.so.1\0"
_INTERP = {
    "x86_64-freebsd": _FREEBSD_INTERP,
    "aarch64-freebsd": _FREEBSD_INTERP,
    "x86_64-linux-gnu": b"/lib64/ld-linux-x86-64.so.2\0",
    "aarch64-linux-gnu": b"/lib/ld-linux-aarch64.so.1\0",
    "riscv64-linux-gnu": b"/lib/ld-linux-riscv64-lp64d.so.1\0",
}


def image_kind(target: str) -> tuple[str, int | None]:
    cpu, _, system = target.partition("-")
    if system == "windows":
        return "PE32+", _PE[cpu]
    if system == "macos":
        return "Mach-O64", _MACH[cpu]
    if system == "wasip1":
        return "Wasm", None
    return ("ELF32" if cpu in {"i686", "armv7", "riscv32"} else "ELF64"), _ELF[cpu]


def _android_ident(stream: BinaryIO, notes: list[tuple[int, int]]) -> bool:
    # The CRT puts the minimum API first, optionally followed by NDK build information.
    # Only a unique NT_ANDROID_TYPE_IDENT in a PT_NOTE counts, never a string in .rodata.
    found = False
    for pos, size in notes:
        end = pos + size
        while pos < end:
            if end - pos < 12:
                return False
            stream.seek(pos)
            namesz, descsz, kind = struct.unpack("<III", stream.read(12))
            pos += 12 + ((namesz + 3) & ~3) + ((descsz + 3) & ~3)
            if pos > end:
                return False
            if kind == 1 and namesz == 8 and stream.read(8) == b"Android\0":
                if found or descsz < 4 or int.from_bytes(stream.read(4), "little") != ANDROID_API:
                    return False
                found = True
    return found


def _android_dynamic(stream: BinaryIO, pos: int, size: int, *, small: bool, shared: bool) -> bool:
    pair = struct.Struct("<II" if small else "<QQ")
    if size % pair.size:
        return False
    stream.seek(pos)
    flags = None
    for _ in range(size // pair.size):
        tag, value = pair.unpack(stream.read(pair.size))
        if tag == 0:  # DT_NULL
            return bool((flags or 0) & 0x08000000) != shared  # DF_1_PIE
        if tag == 22 or (tag == 30 and value & 4):  # DT_TEXTREL or DF_TEXTREL
            return False
        if tag == 0x6FFFFFFB:  # DT_FLAGS_1
            if flags is not None:
                return False
            flags = value
    return False


def _elf(stream: BinaryIO, header: bytes, cpu: int, target: str, *, small: bool,
         library: str | None = None) -> bool:
    arch = target.split("-")[0]
    order = ">" if arch == "s390x" else "<"
    signature = b"\x7fELF" + bytes((1 if small else 2, 2 if order == ">" else 1, 1))
    freebsd = target.endswith("-freebsd")
    # Zig uses ELFOSABI_NONE on both platforms. Check PT_INTERP below as well.
    if not header.startswith(signature) or header[7] not in (0, 9 if freebsd else 3):
        return False
    layout = order + ("HHIII" if small else "HHIQQ")
    kind, machine, version, entry, offset = struct.unpack_from(layout, header, 16)
    if machine != cpu or version != 1:
        return False
    flags, _, size, count = struct.unpack_from(order + "IHHH", header, 36 if small else 48)
    android = is_android(target)
    if library == "object":
        # ET_REL has no CRT note. Clang sets the ARM float ABI bits at final link.
        sections, = struct.unpack_from("<I" if small else "<Q", header, 32 if small else 40)
        width, number = struct.unpack_from("<HH", header, 46 if small else 58)
        return (kind == 1 and not entry and not count and not offset and sections >= (52 if small else 64)
                and width == (40 if small else 64) and number > 0 and sections + width * number <= stream.seek(0, 2)
                and (arch != "armv7" or flags & 0xFF000600 == 0x05000000))
    shared = library == "shared"
    if kind not in (2, 3) or (android and kind != 3) or (entry == 0) != shared:
        return False
    if arch == "powerpc64le" and flags & 3 != 2:
        raise ValueError(f"{target}: expected ELFv2, got ELF flags {flags:#x}")
    if arch == "loongarch64" and flags & 7 != 3:
        raise ValueError(f"{target}: expected LP64D, got ELF flags {flags:#x}")
    if arch == "armv7" and flags & 0xFF000600 != (0x05000200 if android else 0x05000400):
        abi = "softfp" if android else "hard-float"
        raise ValueError(f"{target}: expected EABI5 {abi}, got ELF flags {flags:#x}")
    if arch in ("riscv32", "riscv64") and flags & 0xE != 4:  # Double-float ABI, no RVE
        abi = "ILP32D" if small else "LP64D"
        raise ValueError(f"{target}: expected {abi}, got ELF flags {flags:#x}")
    # An ET_DYN shared library can also have a nonzero e_entry. Check that the
    # entry actually names code in a file-backed executable load segment.
    segments = struct.Struct(order + ("8I" if small else "II6Q"))
    length = stream.seek(0, 2)
    if size != segments.size or not count or offset + count * size > length:
        return False
    stream.seek(offset)
    executable = False
    interpreter = None
    dynamic = None
    notes = []
    for _ in range(count):
        data = stream.read(size)
        if len(data) != size:
            return False
        if small:
            kind, pos, address, _, filesz, memsz, permissions, align = segments.unpack(data)
        else:
            kind, permissions, pos, address, _, filesz, memsz, align = segments.unpack(data)
        if kind == 1:  # PT_LOAD
            if filesz > memsz or pos + filesz > length:
                return False
            if android and (align < ANDROID_PAGE_SIZE or align & (align - 1) or (address - pos) % align):
                return False
            if permissions & 1 and filesz and (shared or address <= entry < address + filesz):
                executable = True
        elif kind == 3:  # PT_INTERP
            if interpreter is not None or pos + filesz > length:
                return False
            interpreter = pos, filesz
        elif android and kind == 2:  # PT_DYNAMIC
            if dynamic is not None or pos + filesz > length:
                return False
            dynamic = pos, filesz
        elif android and kind == 4:  # PT_NOTE
            if pos + filesz > length:
                return False
            notes.append((pos, filesz))
    if not executable:
        return False
    if android:
        if not _android_ident(stream, notes):
            raise ValueError(f"{target}: expected one Android API {ANDROID_API} ELF note")
        if dynamic is None or not _android_dynamic(stream, *dynamic, small=small, shared=shared):
            return False
        if shared:
            return interpreter is None
        expected = _ANDROID32 if small else _ANDROID64
    else:
        expected = _INTERP.get(target)
    if interpreter is None:
        return expected is None
    pos, filesz = interpreter
    stream.seek(pos)
    if target == "x86_64-linux":
        # Keep host libc flexibility without accepting another supported OS's loader.
        foreign = (_FREEBSD_INTERP, _ANDROID32, _ANDROID64)
        return filesz > max(map(len, foreign)) or stream.read(filesz) not in foreign
    return expected is not None and filesz == len(expected) and stream.read(filesz) == expected


def check_android_library(path: Path, target: str, kind: str) -> None:
    """Reject a mismatched output before the staged C ABI bundle is published."""
    image, cpu = image_kind(target)
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or not _elf(stream, header, cpu, target, small=image == "ELF32", library=kind):
            raise ValueError(f"{path}: expected {image} {kind} library for {target}")


def _windows(stream: BinaryIO, header: bytes, machine: int) -> bool:
    if not header.startswith(b"MZ"):
        return False
    stream.seek(struct.unpack_from("<I", header, 60)[0])
    pe = stream.read(94)
    # Require a console program with an entry point, never a DLL.
    return (len(pe) == 94 and pe.startswith(b"PE\0\0")
            and pe[4:6] == struct.pack("<H", machine) and pe[24:26] == b"\x0b\x02"
            and struct.unpack_from("<H", pe, 22)[0] & 0x2002 == 2
            and any(pe[40:44]) and pe[92:94] == b"\x03\0")


def _macos(stream: BinaryIO, header: bytes, machine: int) -> bool:
    # iOS and macOS ARM64 images share the same magic, CPU and file type.
    magic, cpu, _, kind, commands, remaining = struct.unpack_from("<6I", header)
    if (magic, cpu, kind) != (0xFEEDFACF, machine, 2):
        return False
    stream.seek(32)
    for _ in range(commands):
        entry = stream.read(12)
        if len(entry) != 12:
            return False
        command, size, platform = struct.unpack("<III", entry)
        if not 12 <= size <= remaining:
            return False
        if command == 0x32:  # LC_BUILD_VERSION
            return size >= 24 and platform == 1
        if command == 0x24:  # LC_VERSION_MIN_MACOSX
            return size >= 16
        stream.seek(size - 12, 1)
        remaining -= size
    return False


def check_format(path: Path, target: str) -> None:
    """Catch misconfigured cross compilers before publishing a staged artifact."""
    kind, machine = image_kind(target)
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64:
            raise ValueError(f"{path}: truncated executable")
        if kind == "Wasm":
            data = header + stream.read()
            valid = (header.startswith(b"\0asm\x01\0\0\0") and b"\x16wasi_snapshot_preview1" in data
                     and b"\x06_start\0" in data and b"\x06memory\x02" in data)
        elif kind.startswith("ELF"):
            valid = _elf(stream, header, machine, target, small=kind == "ELF32")
        elif kind == "PE32+":
            valid = _windows(stream, header, machine)
        else:
            valid = _macos(stream, header, machine)
    if not valid:
        raise ValueError(f"{path}: expected {kind} executable for {target}")
