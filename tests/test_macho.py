"""Inspect both Mach-O executables without requiring a Darwin host or SDK."""

from collections import namedtuple
import hashlib
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
TARGETS = {"x86_64": "--emit-x86_64-macho", "arm64": "--emit-arm64-macho"}
Segment = namedtuple("Segment", "addr offset size prot")
Section = namedtuple("Section", "segment addr size offset flags index stride")


def uleb(data, pos):
    value = 0
    for shift in range(0, 64, 7):
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
    raise AssertionError("invalid dyld ULEB128")


def exports(trie, pos=0, prefix=b""):
    size, pos = uleb(trie, pos)
    if size:
        flags, start = uleb(trie, pos)
        address, end = uleb(trie, start)
        if flags or end != pos + size:
            raise AssertionError(f"invalid regular export {prefix!r}")
        yield prefix, address
        pos = end
    children = trie[pos]
    pos += 1
    for _ in range(children):
        end = trie.index(0, pos)
        edge = trie[pos:end]
        child, pos = uleb(trie, end + 1)
        yield from exports(trie, child, prefix + edge)


def adrp(pc, word):
    pages = ((word >> 5 & 0x7ffff) << 2) | (word >> 29 & 3)
    return (pc & -4096) + (((pages ^ 0x100000) - 0x100000) << 12)


def references(arch, code, base):
    # Decode PC-relative data references independently of the section layout.
    if arch == "x86_64":
        for m in re.finditer(rb"[\x48\x4c]\x8d(.)(....)", code, re.DOTALL):
            if m[1][0] & 0xc7 == 5:  # LEA disp32(%rip)
                yield base + m.end() + int.from_bytes(m[2], "little", signed=True)
    else:
        for i in range(0, len(code) - 7, 4):
            hi, lo = struct.unpack_from("<II", code, i)
            if (hi & 0x9f000000 == 0x90000000 and lo & 0xffc00000 == 0x91000000
                    and (hi & 31) == (lo >> 5 & 31)):  # ADRP + ADD
                yield adrp(base + i, hi) + (lo >> 10 & 4095)


@unittest.skipUnless(CC.is_file(), "build bin/gordonc first")
class MachOImages(unittest.TestCase):
    def build(self, arch, source, name, mtime=1_000_000_000):
        work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon macho ")))
        src, exe = work / (name + ".gd"), work / name
        src.write_text(source, encoding="utf-8")
        os.utime(src, (mtime, mtime))
        subprocess.run([CC, TARGETS[arch], "-o", exe, src], cwd=work,
                       env={"PATH": ""}, check=True, timeout=30)
        self.assertTrue(os.access(exe, os.X_OK))
        return exe

    def check_image(self, arch, data):
        magic, cpu, _, kind, count, size, flags, _ = struct.unpack_from("<8I", data)
        self.assertEqual((magic, kind), (0xfeedfacf, 2))
        self.assertEqual(cpu, 0x100000c if arch == "arm64" else 0x1000007)
        self.assertEqual(flags & 0x200004, 0x200004)  # PIE, DYLDLINK
        page = 16384 if arch == "arm64" else 4096
        commands, segments, sections = {}, {}, {}
        pos, vm_end, file_end = 32, 0, 0
        for _ in range(count):
            cmd, length = struct.unpack_from("<II", data, pos)
            self.assertTrue(length >= 8 and length % 8 == 0 and pos + length <= 32 + size)
            raw = data[pos:pos + length]
            pos += length
            if cmd != 0x19:  # LC_SEGMENT_64
                self.assertNotIn(cmd, commands)
                commands[cmd] = raw
                continue
            name, va, mem, off, stored, maximum, prot, n, attrs = struct.unpack_from("<16s4Q4I", raw, 8)
            seg = name.rstrip(b"\0")
            self.assertEqual(length, 72 + 80 * n)
            self.assertEqual((va % page, off % page), (0, 0))
            self.assertTrue(va >= vm_end and off >= file_end and stored <= mem)
            self.assertEqual(prot & maximum, prot)
            self.assertNotIn(seg, segments)
            if seg == b"__DATA_CONST":
                self.assertTrue(attrs & 0x10)  # SG_READ_ONLY after fixups
            segments[seg] = Segment(va, off, stored, prot)
            vm_end, file_end = va + mem, off + stored
            cursor = va + (32 + size if seg == b"__TEXT" else 0)
            for i in range(n):
                key, owner, addr, span, at, align, bits, index, stride = struct.unpack_from(
                    "<16s16sQQII8xIII", raw, 72 + i * 80)
                self.assertEqual(owner, name)
                self.assertTrue(cursor <= addr and addr + span <= vm_end)
                self.assertTrue(align < 64 and addr % (1 << align) == 0)
                cursor = addr + span
                if bits & 255 == 1:  # S_ZEROFILL
                    self.assertEqual((seg, at), (b"__DATA", 0))
                else:
                    self.assertEqual(at - off, addr - va)
                    self.assertLessEqual(at + span, file_end)
                sections[key.rstrip(b"\0")] = Section(seg, addr, span, at, bits, index, stride)
        self.assertEqual(pos, 32 + size)
        self.assertEqual(file_end, len(data))
        self.assertEqual({k: v.prot for k, v in segments.items()}, {
            b"__PAGEZERO": 0, b"__TEXT": 5, b"__DATA_CONST": 3, b"__DATA": 3, b"__LINKEDIT": 1})
        self.assertEqual((segments[b"__PAGEZERO"].addr, segments[b"__TEXT"].offset), (0, 0))
        self.assertEqual(struct.unpack_from("<I", commands[0x32], 8)[0], 1)  # macOS
        for cmd, path in ((0xe, b"/usr/lib/dyld"), (0xc, b"/usr/lib/libSystem.B.dylib")):
            start, = struct.unpack_from("<I", commands[cmd], 8)
            self.assertEqual(commands[cmd][start:commands[cmd].index(0, start)], path)
        entry, _ = struct.unpack_from("<QQ", commands[0x80000028], 8)
        self.assertTrue(any(s.segment == b"__TEXT" and s.flags & 0x80000000
                            and s.offset <= entry < s.offset + s.size for s in sections.values()))
        uuid = commands[0x1b][8:]
        self.assertTrue(len(uuid) == 16 and any(uuid))
        self.check_linkedit(arch, data, commands, segments, sections, entry)
        self.check_signature(data, commands[0x1d], segments[b"__TEXT"].size)
        return uuid, sections

    def check_linkedit(self, arch, data, commands, segments, sections, entry):
        start = segments[b"__LINKEDIT"].offset
        limit, = struct.unpack_from("<I", commands[0x1d], 8)

        def table(off, size):
            if size:
                self.assertTrue(start <= off < off + size <= limit)
            return data[off:off + size]

        sym, count, strings, size = struct.unpack_from("<4I", commands[2], 8)  # LC_SYMTAB
        names = table(strings, size)
        first, n, indirect, total = struct.unpack_from("<24xII24xII", commands[0xb])  # LC_DYSYMTAB
        self.assertEqual(first + n, count)
        imports, public = {}, {}
        base = segments[b"__TEXT"].addr
        ordered = list(sections.values())
        symbols = struct.iter_unpack("<IBBHQ", table(sym, 16 * count))
        for i, (at, kind, sect, desc, addr) in enumerate(symbols):
            name = names[at:names.index(0, at)]
            if i >= first:
                self.assertEqual((kind, sect, desc >> 8, addr), (1, 0, 1, 0))
                imports[i] = name
                continue
            if kind & 1:
                public[name] = addr - base
            if name == b"__mh_execute_header":
                self.assertEqual(addr, base)
            elif kind & 0xe == 0xe:
                self.assertGreater(sect, 0)
                s = ordered[sect - 1]
                self.assertTrue(s.addr <= addr < s.addr + s.size, name)
                if name == b"_main":
                    self.assertEqual(addr, base + entry)

        streams = struct.iter_unpack("<II", commands[0x80000022][8:])  # LC_DYLD_INFO_ONLY
        rebase, bind, weak, delayed, trie = (table(*pair) for pair in streams)
        self.assertEqual(dict(exports(trie)), public)
        self.assertFalse(weak)
        indices = struct.unpack(f"<{total}I", table(indirect, 4 * total))
        got, lazy, stubs = {}, {}, {}
        for s in sections.values():
            kind = s.flags & 255
            if kind not in (6, 7, 8):
                continue
            target = {6: got, 7: lazy, 8: stubs}[kind]
            stride = s.stride if kind == 8 else 8
            self.assertEqual(s.size % stride, 0)
            for i in range(s.size // stride):
                target[s.addr + i * stride] = imports[indices[s.index + i]]
        self.assertIn(b"_write", imports.values())
        self.assertCountEqual(imports.values(), [*got.values(), *lazy.values()])
        self.assertTrue(set(lazy.values()) <= set(stubs.values()))
        # A stale instruction displacement can leave both symbol tables looking valid.
        pointers = got | lazy
        for pc, name in stubs.items():
            s = sections[b"__stubs"]
            pos = s.offset + pc - s.addr
            if arch == "arm64":
                hi, load = struct.unpack_from("<II", data, pos)
                addr = adrp(pc, hi) + (load >> 10 & 4095) * 8
            else:
                addr = pc + 6 + struct.unpack_from("<i", data, pos + 2)[0]
            self.assertEqual(pointers.get(addr), name)
        bases = [v.addr for v in segments.values()]
        self.check_bindings(bind, bases, got)
        offsets = self.check_bindings(delayed, bases, lazy, True)
        self.check_rebases(arch, data, rebase, bases, sections, offsets)

    def check_rebases(self, arch, data, rebase, bases, sections, offsets):
        rebased = []
        pos = 0
        pointer_type = False
        while pos < len(rebase) and rebase[pos]:
            op, imm = divmod(rebase[pos], 16)
            pos += 1
            if op == 1:
                pointer_type = imm == 1
            elif op == 2:
                delta, pos = uleb(rebase, pos)
                addr = bases[imm] + delta
            else:
                self.assertTrue(pointer_type and op in (5, 6))
                times, pos = (imm, pos) if op == 5 else uleb(rebase, pos)
                self.assertLessEqual(times, len(offsets))
                rebased.extend(range(addr, addr + times * 8, 8))
                addr += times * 8
        self.assertFalse(any(rebase[pos:]))
        self.assertCountEqual(rebased, offsets.keys())
        for addr, expected in offsets.items():
            s = sections[b"__la_symbol_ptr"]
            helper = sections[b"__stub_helper"]
            pointer, = struct.unpack_from("<Q", data, s.offset + addr - s.addr)
            self.assertTrue(helper.addr <= pointer < helper.addr + helper.size)
            # x86 pushes the offset, ARM loads a literal after LDR and B.
            pos = helper.offset + pointer - helper.addr + (1 if arch == "x86_64" else 8)
            self.assertEqual(struct.unpack_from("<I", data, pos)[0], expected, hex(addr))

    def check_bindings(self, stream, bases, expected, lazy=False):
        found, offsets = {}, {}
        pos = start = 0
        ordinal = symbol = addr = None
        pointer_type = lazy
        while pos < len(stream):
            op, imm = divmod(stream[pos], 16)
            pos += 1
            if op == 0:
                if not lazy:
                    self.assertFalse(any(stream[pos:]))
                start, ordinal, symbol, addr = pos, None, None, None
            elif op == 1:
                ordinal = imm
            elif op == 4:
                end = stream.index(0, pos)
                symbol, pos = stream[pos:end], end + 1
            elif op == 5:
                pointer_type = imm == 1
            elif op == 7:
                delta, pos = uleb(stream, pos)
                addr = bases[imm] + delta
            else:
                self.assertEqual((op, ordinal, pointer_type), (9, 1, True))  # DO_BIND, libSystem
                self.assertIn(addr, expected)
                self.assertNotIn(addr, found)
                found[addr], offsets[addr] = symbol, start
                addr += 8
        self.assertEqual(found, expected)
        return offsets

    def check_signature(self, data, command, text_size):
        offset, size = struct.unpack_from("<II", command, 8)
        self.assertEqual(offset + size, len(data))
        magic, length, n = struct.unpack_from(">3I", data, offset)
        self.assertEqual(magic, 0xfade0cc0)
        self.assertLessEqual(length, size)
        slots = dict(struct.iter_unpack(">II", data[offset + 12:offset + 12 + 8 * n]))
        cd = data[offset + slots[0]:offset + length]
        magic, length, version, flags, hashes, ident, _, pages, limit, width, kind, _, shift = (
            struct.unpack_from(">9I4B", cd))
        self.assertEqual(magic, 0xfade0c02)
        self.assertTrue(flags & 2, "missing CS_ADHOC")
        self.assertTrue(0 < ident < cd.index(0, ident) < hashes)
        self.assertEqual((width, kind, shift), (32, 2, 12))
        self.assertEqual((limit, pages), (offset, (offset + 4095) // 4096))
        self.assertTrue(hashes + pages * width <= length <= len(cd))
        if version >= 0x20400:
            self.assertEqual(struct.unpack_from(">QQQ", cd, 64), (0, text_size, 1))
        for i in range(pages):
            page = data[i * 4096:min((i + 1) * 4096, limit)]
            at = hashes + i * width
            self.assertEqual(cd[at:at + width], hashlib.sha256(page).digest(), f"code slot {i}")

    def test_minimal_and_cross_page_images(self):
        # Move the runtime with code and literals, then push __LINKEDIT
        # independently with more than 16 KiB of writable global slots.
        literal = "雪" * 5600
        count = 2050
        source = "".join(f"var g{i}: i64 = {i};\n" for i in range(count))
        source += f'''fn main() {{
            g2049 = g2049 + parse_int(arg(1));
            print("{literal}");
            println(g0 + g2049);
        }}'''
        for arch in TARGETS:
            with self.subTest(arch=arch):
                tiny = self.build(arch, "fn main() {}", "empty")
                initial, small = self.check_image(arch, tiny.read_bytes())
                exe = self.build(arch, source, "first")
                data = exe.read_bytes()
                uuid, sections = self.check_image(arch, data)
                self.assertNotEqual(uuid, initial)
                other = self.build(arch, source, "another path", mtime=1_600_000_000)
                self.assertEqual(data, other.read_bytes())
                text, const, bss = (sections[k] for k in (b"__text", b"__const", b"__bss"))
                refs = set(references(arch, data[text.offset:text.offset + text.size], text.addr))
                raw = literal.encode()
                blob = struct.pack("<Q", len(raw)) + raw
                at = data.index(blob, const.offset, const.offset + const.size)
                self.assertIn(const.addr + at - const.offset, refs)
                self.assertEqual(bss.flags & 255, 1)
                start = bss.addr + small[b"__bss"].size
                self.assertEqual(len(refs.intersection(range(start, bss.addr + bss.size, 8))), count)
                if platform.system() == "Darwin" and platform.machine() == arch:
                    result = subprocess.check_output([exe, "3"], timeout=10)
                    self.assertEqual(result, raw + b"2052\n")


if __name__ == "__main__":
    unittest.main()
