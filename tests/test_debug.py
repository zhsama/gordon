"""Source mapping and loadable program identity with optional ELF debug info."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from tools.check_targets import direct_linux
from tools.gordon.binary import check_format


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()


class DebugInfo(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon debug ")))
        self.app = self.work / "main.gd"
        self.library = self.work / "递归 example.gd"
        self.app.write_text("fn main() {\n    println(count(3));\n}\n")
        self.library.write_text("""fn count(n:i64)->i64
    requires n>=0;
    decreases n;
    ensures result==n;
{
    if n==0 {return 0;}
    return 1 + count(n-1);
}
fn unused() {}
""")

    def compile(self, name, *flags):
        path = self.work / name
        subprocess.run([CC, *flags, self.library, self.app, "-o", path],
                       env={"PATH": ""}, check=True, timeout=10)
        return path

    def test_all_linux_images_retain_code_and_resolve_source(self):
        # The top-level declaration in main.gd is not the first input.
        # The postcondition has an earlier source line than the return.
        dwarf = shutil.which("llvm-dwarfdump")
        for cpu, emitter, prefix in [("x86_64", "", []), *direct_linux()]:
            with self.subTest(cpu=cpu):
                flags = [emitter] if emitter else []
                release = self.compile("release", *flags).read_bytes()
                program = self.compile("program", "--debug", *flags)
                check_format(program, f"{cpu}-linux")
                raw = program.read_bytes()
                phoff = 52 if raw[4] == 1 else 64
                self.assertEqual(raw[phoff:len(release)], release[phoff:])
                self.assertNotIn(bytes(self.library), release)
                self.assertEqual(self.compile("renamed", "-g", *flags).read_bytes(), raw)
                table = subprocess.check_output(["readelf", "-W", "--debug-dump=decodedline",
                                                 "--symbols", program], text=True)
                self.assertRegex(table, r"(?m)\bFUNC\b.+\bcount$")
                self.assertNotIn("unused", table)
                self.assertRegex(table, r"main\.gd\s+2\s+0x")
                self.assertRegex(table, r"example\.gd\s+7\s+0x")
                self.assertRegex(table, r"example\.gd\s+4\s+0x")
                if dwarf:
                    subprocess.run([dwarf, "--verify", program], stdout=subprocess.PIPE,
                                   check=True, timeout=10)
                if not emitter or prefix:
                    self.assertEqual(subprocess.check_output([*prefix, program], timeout=10), b"3\n")

    def test_addresses_survive_long_negative_line_deltas_and_large_sources(self):
        # Exercise SLEB line deltas, grow the line matrix, and cross the
        # compact source location's byte-column and line-number limits.
        self.library.write_text("\n" * 131072 + """fn count(n:i64)->i64
    ensures result==n+540;
{
    var total=n;
""" + "    total=total+1;\n" * 540 + " " * 300 + "return total;\n}\n")
        program = self.compile("wide", "--scalar", "-g")
        self.assertEqual(subprocess.check_output([program], timeout=10), b"543\n")
        rows = subprocess.check_output(["readelf", "-W", "--debug-dump=decodedline", program],
                                       text=True)
        pc = re.search(r"example\.gd\s+131617\s+(0x[0-9a-f]+)", rows)
        self.assertIsNotNone(pc)
        symbol, path = subprocess.check_output(
            ["addr2line", "-e", program, "-f", pc.group(1)], text=True).splitlines()
        self.assertEqual((symbol, path), ("count", f"{self.library}:131617"))
        self.assertIn("131074", rows)
        subprocess.run(["strip", "--strip-all", program], check=True)
        self.assertEqual(subprocess.check_output([program], timeout=10), b"543\n")

    def test_reject_unsupported_formats_without_publishing(self):
        output = self.work / "preserve"
        output.write_bytes(b"previous")
        for flag in ("--check", "--dump-ir", "--emit-ir", "--emit-c", "--emit-llvm",
                     "--emit-x86_64-macho", "--emit-arm64-pe", "--emit-wasm"):
            with self.subTest(flag=flag):
                proc = subprocess.run([CC, self.library, "-g", self.app, flag, "-o", output],
                                      capture_output=True, timeout=10)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(b"--debug", proc.stderr)
                self.assertEqual(output.read_bytes(), b"previous")

    def test_short_and_wide_locations_across_257_files_and_line_65536(self):
        # Cross bit 31 (file 128), 8-bit file index (255/256), 16-bit line (65535/65536) and 8-bit column (255/256).
        files = []
        for i in range(257):
            p = self.work / f"m{i:03d}.gd"
            if i == 127:
                p.write_text("fn p128(a: i64) -> i64 {\n    let x = a + 100;\n    return x;\n}\n")
            elif i == 254:
                p.write_text("fn p255(a: i64) -> i64 {\n    let x = a + 200;\n    return x;\n}\n")
            elif i == 255:
                p.write_text("fn p256(a: i64) -> i64 {\n    let x = a + 84;\n    return x;\n}\n")
            elif i == 256:
                p.write_text(
                    "\n" * 65534
                    + " " * 251 + "fn edge65535() -> i64 { return p128(0) + p255(0); }\n"
                    + " " * 252 + "fn main() { println(edge65535() + p256(0)); }\n"
                )
            else:
                p.write_text(f"fn filler_{i}() -> i64 {{ return {i}; }}\n")
            files.append(p)
        ir = json.loads(subprocess.check_output([CC, "--dump-ir", *files], text=True, timeout=15))
        by_name = {fn["name"]: fn for fn in ir["functions"]}
        self.assertEqual((Path(by_name["p128"]["file"]).name, by_name["p128"]["line"]), ("m127.gd", 1))
        self.assertEqual((Path(by_name["p255"]["file"]).name, by_name["p255"]["line"]), ("m254.gd", 1))
        self.assertEqual((Path(by_name["p256"]["file"]).name, by_name["p256"]["line"]), ("m255.gd", 1))
        self.assertEqual((Path(by_name["edge65535"]["file"]).name, by_name["edge65535"]["line"],
                          by_name["edge65535"]["column"]), ("m256.gd", 65535, 255))
        self.assertEqual((Path(by_name["main"]["file"]).name, by_name["main"]["line"],
                          by_name["main"]["column"]), ("m256.gd", 65536, 256))
        program = self.work / "many"
        subprocess.run([CC, "-g", *files, "-o", program], env={"PATH": ""}, check=True, timeout=15)
        self.assertEqual(subprocess.check_output([program], timeout=10), b"384\n")
        rows = subprocess.check_output(["readelf", "-W", "--debug-dump=decodedline", program], text=True)
        for pattern in (r"m127\.gd\s+2\s+0x", r"m254\.gd\s+2\s+0x", r"m255\.gd\s+2\s+0x",
                        r"m256\.gd\s+65535\s+0x", r"m256\.gd\s+65536\s+0x"):
            self.assertRegex(rows, pattern)
        bad = self.work / "m256.gd"
        bad.write_text("\n" * 65535 + " " * 256 + "fn main() { let x: i64 = true; }\n")
        err = subprocess.run([CC, "--check", *files], capture_output=True, text=True, timeout=15)
        self.assertEqual(err.returncode, 1)
        self.assertIn("m256.gd:65536:282:", err.stderr)
