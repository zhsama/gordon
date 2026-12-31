"""Exercise x86-64 ELF, COFF and Mach-O calls, stack probes and unwind metadata."""

import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDANC", ROOT / "bin/gordanc")).resolve()
ZIG = shutil.which(os.environ.get("GORDAN_ZIG", "zig"))
WINE = shutil.which(os.environ.get("GORDAN_WINE", "wine64")) or shutil.which("wine")
LLVM = all(shutil.which("llvm-" + name) for name in ("readobj", "objdump", "nm", "dwarfdump"))
TARGETS = {"macos": "x86_64-macos", "windows": "x86_64-windows-gnu"}


def output(*args, **kwargs):
    return subprocess.check_output(args, text=True, timeout=300, **kwargs)


@unittest.skipUnless(CC.is_file() and ZIG, "requires gordanc and Zig")
class Amd64Platforms(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordan amd64 ")))

    def programs(self):
        yield "abi", [ROOT / "tests/abi.gd"]
        yield "compiler", [*sorted((ROOT / "compiler").glob("*.gd")), ROOT / "build/runtime.gd"]
        # The outer call reserves a multi-page block before evaluating its
        # first argument. Both calls cross the register/stack boundary.
        n = 2051
        params = ",".join(f"v{i}:i64" for i in range(n))
        tail = ",".join(map(str, range(1, n)))
        wide = self.work / "wide.gd"
        wide.write_text(f"""
            fn wide({params}) -> i64 {{
                return parse_int(str_int(v0)) + 3*v3 + 5*v4 + 7*v5 + 11*v6 + 13*v1024 + 17*v2050;
            }}
            fn main() {{ println(wide(wide(0,{tail}),{tail})); }}
        """)
        yield "wide", [wide]
        # Keep the alias-check loop's six logical registers live while
        # comparing the last pair, beyond the first page of references.
        fields = ",".join(f"p{i}:buf" for i in range(513))
        arrays = ",".join("buf(1)" for _ in range(511))
        records = self.work / "records.gd"
        records.write_text(f"""
            struct State {{ {fields} }}
            fn change(s:State)
                modifies s;
                ensures s.p512[0] == old(s).p512[0] + 1;
            {{
                s.p512[0] = s.p512[0] + 1;
            }}
            fn main() {{
                let last = buf(1);
                change(State({arrays}, if argc() > 1 {{ last }} else {{ buf(1) }}, last));
                println(last[0]);
            }}
        """)
        yield "records", [records]
        # Force the checked conversion and comparisons to execute at runtime.
        numeric = self.work / "numeric.gd"
        numeric.write_text("""
            fn main() {
                let x = f64_from_bits(parse_int(arg(1)));
                println(x == x);
                println(x != x);
                println(x <= 0.0);
                println(f64_bits(-x));
                println(f64_bits(sqrt(x)));
                println(to_i64(x));
            }
        """)
        yield "numeric", [numeric]

    def assemble(self, system, sources):
        asm = self.work / "program.s"
        obj = self.work / "program.o"
        output(CC, "--emit-x86_64-" + system, *sources, "-o", asm, env={"PATH": ""})
        output(ZIG, "cc", "-target", TARGETS[system], "-c", asm, "-o", obj)
        return asm, obj

    def link(self, system, obj):
        darwin = system == "macos"
        exe = self.work / ("program" if darwin else "program.exe")
        output(ZIG, "cc", "-target", TARGETS[system], "-std=c11", "-O2", "-s",
               "-ffunction-sections", "-fdata-sections", obj, ROOT / "runtime/llvm.c",
               "-lm", "-Wl,-dead_strip" if darwin else "-lshell32", "-o", exe)
        return exe

    @unittest.skipUnless(LLVM, "requires LLVM inspection tools")
    def test_objects_and_executables(self):
        for name, sources in self.programs():
            for system in TARGETS:
                with self.subTest(program=name, system=system):
                    darwin = system == "macos"
                    _, obj = self.assemble(system, sources)
                    exe = self.link(system, obj)
                    headers = output("llvm-readobj", "--file-headers", "--sections", exe)
                    if darwin:
                        self.assertIn("CpuType: X86-64", headers)
                        self.assertIn("FileType: Executable", headers)
                        self.assertIn("Name: __unwind_info", headers)
                    else:
                        self.assertIn("IMAGE_FILE_MACHINE_AMD64", headers)
                        self.assertIn("IMAGE_FILE_EXECUTABLE_IMAGE", headers)
                        self.assertIn("Name: .pdata", headers)
                    symbols = output("llvm-nm", "-g", "--defined-only", obj).splitlines()
                    self.assertEqual([line.split()[-1] for line in symbols],
                                     ["_gd_entry" if darwin else "gd_entry"])
                    dis = output("llvm-objdump", "-dr", "--no-show-raw-insn", "--no-print-imm-hex", obj)
                    self.assertNotRegex(dis, r"%(?:[yz]mm\d+|xmm(?:[6-9]|1\d))\b")
                    self.check_unwind(obj, dis, darwin)
                    if not darwin:
                        self.check_shadow_space(dis)
                    if name == "abi":
                        kind = "X86_64_RELOC_SIGNED" if darwin else "IMAGE_REL_AMD64_REL32"
                        relocations = output("llvm-readobj", "--relocations", obj)
                        for prefix in ("g", "s"):
                            self.assertRegex(relocations, rf"{kind} [^\n]*?gd_{prefix}\d+")
                    if name == "wide":
                        if darwin:
                            self.assertGreaterEqual(len(re.findall(r"subq\s+\$4096, %rsp", dis)), 3)
                        else:
                            self.assertGreaterEqual(dis.count("___chkstk_ms"), 3)

    def check_shadow_space(self, dis):
        # Check each callee independently, including zero-argument runtime
        # calls. The MinGW stack probe has its own register-only convention.
        lines = [" ".join(line.split()) for line in re.findall(r"^\s*[0-9a-f]+:\s+(.+)$", dis, re.M)]
        for i, line in enumerate(lines):
            if line.startswith("callq ") and "___chkstk_ms" not in lines[i + 1]:
                self.assertEqual(lines[i - 1], "subq $32, %rsp")
                self.assertEqual(lines[i + 2], "addq $32, %rsp")

    def check_unwind(self, obj, dis, darwin):
        bodies = re.split(r"\bretq\s*$", dis, flags=re.M)[:-1]
        if darwin:
            records = output("llvm-dwarfdump", "--eh-frame", obj).split(" FDE cie=")[1:]
        else:
            records = output("llvm-readobj", "--unwind", obj).split("RuntimeFunction {")[1:]
        self.assertGreater(len(bodies), 1)
        self.assertEqual(len(bodies), len(records))
        for body, record in zip(bodies, records):
            saved = re.findall(r"PUSHQ\s+%(\w+)", body.upper())
            self.assertEqual(saved[0], "RBP")
            self.assertEqual(saved[::-1], re.findall(r"POPQ\s+%(\w+)", body.upper()))
            if darwin:
                self.assertIn("DW_CFA_def_cfa_register: RBP", record)
                for i, reg in enumerate(saved):
                    self.assertIn(f"DW_CFA_offset: {reg} {-16 - i * 8}\n", record)
                    self.assertIn(f"DW_CFA_restore: {reg}\n", record)
            else:
                self.assertIn("SET_FPREG reg=RBP, offset=0x0", record)
                self.assertEqual(saved[::-1], re.findall(r"PUSH_NONVOL reg=(\w+)", record))
                size = sum(map(int, re.findall(r"ALLOC_\w+ size=(\d+)", record)))
                self.assertEqual((8 + 8 * len(saved) + size) % 16, 0)
                # The epilogue must trim the precise allocation recorded by SEH,
                # including any odd-register alignment padding.
                self.assertRegex(body, rf"leaq\s+{size or ''}\(%rbp\), %rsp\s+[0-9a-f]+:\s+popq")

    def execute(self, system, name, sources, asm, exe, prefix=(), env=os.environ):
        with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
            import check_abi
        if name == "compiler":
            for source in sources:
                dest = self.work / source.relative_to(ROOT)
                dest.parent.mkdir(exist_ok=True)
                shutil.copyfile(source, dest)
            inputs = [p.relative_to(ROOT) for p in sources]
            output(*prefix, exe, "--emit-x86_64-" + system, *inputs, "-o", "rebuilt.s",
                   cwd=self.work, env=env)
            self.assertTrue(asm.read_bytes() == (self.work / "rebuilt.s").read_bytes(), "assembly differs")
        elif name == "abi":
            check_abi.check_program(exe, prefix, check_abi.cases(), env)
        elif name == "wide":
            self.assertEqual(output(*prefix, exe, cwd=self.work, env=env), "96584\n")
        elif name == "records":
            check_abi.check_program(exe, prefix, [
                ((), b"", (0, b"1\n", b"")),
                (("alias",), b"", (101, b"", b"runtime error: precondition failed\n")),
            ], env)
        else:
            invalid = b"runtime error: f64 cannot be represented as i64\n"
            # Negation flips only the sign bit, while sqrt canonicalizes NaN.
            nan = 0x7ff0000000000012
            minimum = check_abi.i64(0xc3e0000000000000)
            canonical = 0x7ff8000000000000
            unordered = f"false\ntrue\nfalse\n{nan - (1 << 63)}\n{canonical}\n"
            endpoint = f"true\nfalse\ntrue\n{0x43e0000000000000}\n{canonical}\n{check_abi.MIN}\n"
            check_abi.check_program(exe, prefix, [
                ((nan,), b"", (101, unordered.encode(), invalid)),
                ((minimum,), b"", (0, endpoint.encode(), b"")),
            ], env)

    @unittest.skipUnless(WINE, "requires Wine (or GORDAN_WINE)")
    def test_windows_under_wine(self):
        with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
            from check_targets import wine_environment
        built = []
        for name, sources in self.programs():
            with self.subTest(program=name):
                asm, obj = self.assemble("windows", sources)
                exe = self.link("windows", obj)
                built.append((name, sources, asm.rename(self.work / f"{name}.s"),
                              exe.rename(self.work / f"{name}.exe")))
        if not built:
            return
        with wine_environment(Path(WINE), self.work, os.environ) as env:
            for name, sources, asm, exe in built:
                with self.subTest(program=name):
                    self.execute("windows", name, sources, asm, exe, [WINE], env)

    @unittest.skipUnless(LLVM and sys.platform == "linux" and platform.machine() == "x86_64",
                         "requires x86-64 Linux and LLVM inspection tools")
    def test_darwin_instructions_with_linux_runtime(self):
        # ELF supplies the local runtime. Only directives and symbol decoration
        # change. The Mach-O executable itself is inspected separately above.
        for name, sources in self.programs():
            with self.subTest(program=name):
                asm, obj = self.assemble("macos", sources)
                source, elf, exe = (self.work / ("linux" + suffix) for suffix in (".s", ".o", ""))
                output(CC, "--emit-x86_64", *sources, "-o", source, env={"PATH": ""})
                driver = (ZIG, "cc", "-target", "x86_64-linux-musl")
                output(*driver, "-c", source, "-o", elf)
                self.assertTrue(self.encodings(obj) == self.encodings(elf), "instruction stream differs")
                output(*driver, "-O2", "-static", elf, ROOT / "runtime/llvm.c", "-lm", "-o", exe)
                self.execute("macos", name, sources, asm, exe)

    def encodings(self, obj):
        dis = output("llvm-objdump", "-d", obj)
        insns = re.findall(r"^\s*[0-9a-f]+: ((?:[0-9a-f]{2} )+)\s+(\w+)", dis, re.M)
        self.assertTrue(insns)
        # ELF resolves local calls while Mach-O may relocate them at link time.
        return [op if op == "callq" else bits for bits, op in insns]


if __name__ == "__main__":
    unittest.main()
