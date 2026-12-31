"""Validate PE loader and debugger views even when Wine isn't installed."""

import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from tools.check_targets import wine_environment
from tools.gordon.binary import check_format


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
TARGETS = {"x86_64": "--emit-x86_64-pe", "aarch64": "--emit-arm64-pe"}


@unittest.skipUnless(CC.is_file(), "build bin/gordonc first")
class WindowsImages(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon pe ")))

    def build(self, arch, source):
        src = self.work / "input.gd"
        src.write_text(source, encoding="utf-8")
        exe = self.work / (arch + ".exe")
        subprocess.run([CC, TARGETS[arch], src, "-o", exe], cwd=self.work, check=True,
                       env={"PATH": ""}, timeout=30)
        check_format(exe, arch + "-windows")
        return exe

    def check_tables(self, arch, exe):
        data = exe.read_bytes()
        pe, = struct.unpack_from("<I", data, 60)
        sections, = struct.unpack_from("<H", data, pe + 6)
        header_size, = struct.unpack_from("<H", data, pe + 20)
        opt = pe + 24
        page, alignment = struct.unpack_from("<II", data, opt + 32)
        memory, headers = struct.unpack_from("<II", data, opt + 56)
        self.assertLessEqual(opt + header_size + 40 * sections, headers)
        self.assertEqual(headers % alignment, 0)
        next_rva = (headers + page - 1) // page * page
        end = headers
        directories = []
        code = []
        for i in range(sections):
            name, size, rva, rawsize, raw, flags = struct.unpack_from(
                "<8sIIII12xI", data, opt + header_size + 40 * i)
            self.assertEqual(rva, next_rva)
            next_rva += (size + page - 1) // page * page
            if rawsize:
                self.assertEqual(rawsize % alignment, 0)
                self.assertEqual(raw, end)
                end += rawsize
            else:
                self.assertEqual(raw, 0)
            if flags & 0x20000000:
                self.assertFalse(flags & 0x80000000, "writable code section")
                code.append((rva, rva + size))
            if name.rstrip(b"\0") == b".pdata":
                directories.append((rva, size, raw))
        self.assertEqual(len(data), end)
        self.assertEqual(memory, next_rva)

        # Windows follows the exception directory. LLVM also discovers
        # these records by section name. Both must see the same table.
        rva, size = struct.unpack_from("<II", data, opt + 112 + 8 * 3)
        self.assertEqual(len(directories), 1)
        self.assertEqual(directories[0][:2], (rva, size))
        table = directories[0][2]
        records = list(struct.iter_unpack("<III" if arch == "x86_64" else "<II",
                                          data[table:table + size]))
        self.assertTrue(all(a[0] < b[0] for a, b in zip(records, records[1:])))
        self.assertTrue(records[0][0] < code[-1][0], "missing runtime unwind info")
        cursor, limit = code[-1]
        for start, *info in records:
            if start < code[-1][0]:
                continue
            self.assertEqual(start, cursor)
            if arch == "x86_64":
                cursor = info[0]
            else:
                # ARM64 FunctionLength is a count of four-byte instructions.
                unwind = info[0]
                if unwind & 3:
                    length = (unwind >> 2) & 0x7ff
                else:
                    for i in range(sections):
                        span, base, _, pos = struct.unpack_from("<IIII", data, opt + header_size + i * 40 + 8)
                        if base <= unwind < base + span:
                            word, = struct.unpack_from("<I", data, pos + unwind - base)
                            length = word & 0x3ffff
                            break
                    else:
                        self.fail("unmapped ARM64 exception record")
                cursor += length * 4
            self.assertGreater(cursor, start)
        self.assertEqual(cursor, limit, "unwind ranges must cover the generated code")
        return limit - code[-1][0]

    def test_minimal_and_large_images(self):
        # Exercise growth of both the strings and the unwind tables and
        # force ARM64 to split one function beyond the 18-bit length field.
        parts = ["var a: vec = vec(2);"]
        for i in range(96):
            parts.append(f'fn step{i}() {{ a[1] = a[1] + {i}; }}')
        parts.append("fn main() { let n = parse_int(arg(1));")
        parts.extend(f"step{i}();" for i in range(96))
        parts.append("if n >= 0 { a[0] = n; }")
        parts.extend(["if a[0] != 0 { a[1] = a[1] * 0x8001ffff80000801 + n; }"] * 8193)
        parts.append('print("' + "雪" * 1700 + '"); println(a[1]); }')
        large = "\n".join(parts)
        for arch in TARGETS:
            with self.subTest(arch=arch):
                self.check_tables(arch, self.build(arch, "fn main() {}"))
                exe = self.build(arch, large)
                size = self.check_tables(arch, exe)
                if arch == "aarch64":
                    self.assertGreater(size, 1 << 20)
                runner = (shutil.which(os.environ.get("GORDON_WINE", "wine64")) if arch == "x86_64"
                          else shutil.which(os.environ.get("GORDON_WINE_ARM64", "wine-arm64")))
                if not runner:
                    continue
                work = self.work / arch
                work.mkdir()
                with wine_environment(Path(runner), work, os.environ) as env:
                    for n in (0, 1):
                        want = sum(range(96))
                        if n:
                            for _ in range(8193):
                                want = (want * 0x8001ffff80000801 + n) % (1 << 64)
                            if want >= 1 << 63:
                                want -= 1 << 64
                        got = subprocess.check_output([runner, exe, str(n)], cwd=work, env=env, timeout=30)
                        self.assertEqual(got, ("雪" * 1700 + f"{want}\n").encode())


if __name__ == "__main__":
    unittest.main()
