"""Link real arm64 Mach-O and Windows ARM64 images and inspect their ABI."""

import os
from pathlib import Path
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
QEMU = shutil.which("qemu-aarch64") or shutil.which("qemu-aarch64-static")
LLVM = all(shutil.which("llvm-" + tool) for tool in ("readobj", "objdump", "nm", "dwarfdump"))
TARGETS = {"macos": "aarch64-macos", "windows": "aarch64-windows-gnu"}


def output(*command):
    return subprocess.check_output(command, text=True, timeout=300)


@unittest.skipUnless(CC.is_file(), "requires gordanc")
class ArmPlatforms(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gordan arm platforms ")
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)

    def programs(self):
        yield "events", [ROOT / "examples/language/events.gd"]
        yield "abi", [ROOT / "tests/abi.gd"]
        yield "compiler", [*sorted((ROOT / "compiler").glob("*.gd")), ROOT / "build/runtime.gd"]
        # Cross both a guard page and the unsigned scaled LDR/STR offset limit
        # in the caller's staging area and the callee's parameter spills.
        count = 4210
        args = ",".join(map(str, range(count)))
        params = ",".join(f"v{i}:i64" for i in range(count))
        wide = self.work / "wide.gd"
        wide.write_text(f"""
            fn wide({params}) -> i64 {{
                println(v0 + v8 + v4096);
                return v{count - 1};
            }}
            fn main() {{ println(wide({args})); }}
        """)
        yield "wide", [wide]

    @unittest.skipUnless(ZIG and QEMU, "requires Zig and qemu-aarch64")
    def test_large_linux_stack_arguments_match_direct_elf(self):
        sources = dict(self.programs())["wide"]
        asm, linked, direct = (self.work / name for name in ("wide.s", "linked", "direct"))
        output(CC, "--emit-arm64", *sources, "-o", asm)
        output(ZIG, "cc", "-target", "aarch64-linux-musl", "-O2", "-static", asm,
               ROOT / "runtime/llvm.c", "-lm", "-o", linked)
        output(CC, "--emit-arm64-elf", *sources, "-o", direct)
        for exe in (linked, direct):
            with self.subTest(exe=exe.name):
                self.assertEqual(output(QEMU, exe), "4104\n4209\n")

    @unittest.skipUnless(ZIG and LLVM, "requires Zig and LLVM inspection tools")
    def test_link_and_unwind(self):
        for name, sources in self.programs():
            for system, target in TARGETS.items():
                with self.subTest(program=name, target=target):
                    darwin = system == "macos"
                    asm, obj = self.work / "program.s", self.work / "program.o"
                    exe = self.work / ("program" if darwin else "program.exe")
                    output(CC, "--emit-arm64-" + system, *sources, "-o", asm)
                    driver = (ZIG, "cc", "-target", target)
                    output(*driver, "-c", asm, "-o", obj)
                    output(*driver, "-std=c11", "-O2", "-s", "-ffunction-sections", "-fdata-sections",
                           obj, ROOT / "runtime/llvm.c", "-lm",
                           "-Wl,-dead_strip" if darwin else "-lshell32", "-o", exe)
                    headers = output("llvm-readobj", "--file-headers", "--sections", exe)
                    symbols = output("llvm-nm", "-g", "--defined-only", obj).splitlines()
                    self.assertEqual([line.split()[-1] for line in symbols],
                                     ["_gd_entry" if darwin else "gd_entry"])
                    dis = output("llvm-objdump", "-d", "--no-show-raw-insn", "--no-print-imm-hex", obj)
                    self.assertNotRegex(dis, r"\b[wx]18\b")
                    functions = re.split(r"\bret\s*$", dis, flags=re.M)[:-1]
                    self.assertGreater(len(functions), 1)
                    self.check_unwind(obj, headers, functions, darwin)
                    if name == "abi":
                        self.check_relocations(obj, darwin)
                    if name == "wide":
                        self.check_stack(dis)

    def check_unwind(self, obj, headers, functions, darwin):
        if darwin:
            self.assertIn("Format: Mach-O arm64", headers)
            self.assertIn("FileType: Executable", headers)
            self.assertIn("Name: __unwind_info", headers)
            records = output("llvm-dwarfdump", "--eh-frame", obj).split(" FDE cie=")[1:]
        else:
            self.assertIn("IMAGE_FILE_MACHINE_ARM64", headers)
            self.assertIn("IMAGE_FILE_EXECUTABLE_IMAGE", headers)
            self.assertIn("Name: .pdata", headers)
            records = output("llvm-readobj", "--unwind", obj).split("RuntimeFunction {")[1:]
        self.assertEqual(len(records), len(functions))
        for body, record in zip(functions, records):
            save = r"stp\s+x(\d+), x(\d+), \[sp, #-16\]!"
            pairs = re.findall(save, body)
            restores = re.findall(r"ldp\s+x(\d+), x(\d+), \[sp\], #16", body)
            self.assertEqual(pairs[0], ("29", "30"))
            self.assertEqual(pairs, restores[::-1])
            if darwin:
                self.assertIn("DW_CFA_def_cfa: W29 +16", record)
                for i, (first, second) in enumerate(pairs, 1):
                    self.assertIn(f"DW_CFA_offset: W{first} {-16 * i}\n", record)
                    self.assertIn(f"DW_CFA_offset: W{second} {-16 * i + 8}\n", record)
            else:
                # Packed .pdata cannot unwind a dynamic sp restored via fp.
                self.assertIn("ExceptionRecord: .xdata", record)
                self.assertEqual(pairs, re.findall(save, record)[::-1])
                offset = 16 * (len(pairs) - 1)
                self.assertIn(f"add fp, sp, #{offset}" if offset else "mov sp, fp", record)

    def check_relocations(self, obj, darwin):
        reloc = output("llvm-readobj", "--relocations", obj)
        page, low = (("ARM64_RELOC_PAGE21", "ARM64_RELOC_PAGEOFF12") if darwin else
                     ("IMAGE_REL_ARM64_PAGEBASE_REL21", "IMAGE_REL_ARM64_PAGEOFFSET_12A"))
        for kind in ("g", "s"):
            symbol = ("_gd_" if darwin else "gd_") + kind + r"\d+"
            pages = re.findall(page + r".*?(" + symbol + ")", reloc)
            offsets = re.findall(low + r".*?(" + symbol + ")", reloc)
            self.assertTrue(pages, kind)
            self.assertCountEqual(pages, offsets)

    def check_stack(self, dis):
        # Both wide blocks use a counted probe loop before the partial page.
        insns = [line.split(";", 1)[0].split("//", 1)[0].strip()
                 for line in re.findall(r"^\s*[0-9a-f]+:\s+(.+)$", dis, re.M)]
        code = "\n".join(" ".join(insn.split()) for insn in insns)
        self.assertEqual(code.count("sub sp, sp, #1, lsl #12\nstr xzr, [sp]\nsubs x16, x16, #1\nb.ne "), 2)
        self.assertIn("ldr x0, [x29, #16]", code)
        self.assertIn("ldr x0, [x29, x16]", code)
        self.assertIn("str x0, [sp, x16]", code)
        self.assertIn("str x0, [x29, x16]", code)

    @unittest.skipUnless(ZIG and LLVM and QEMU, "requires Zig, LLVM and qemu-aarch64")
    def test_instructions_with_linux_runtime(self):
        # This deliberately exercises just the instruction stream. Only the
        # separate cross-link test covers the real target objects and metadata.
        with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
            import check_abi

        for name, sources in self.programs():
            for system, target in TARGETS.items():
                with self.subTest(program=name, target=target):
                    flag = "--emit-arm64-" + system
                    asm, obj = self.work / "target.s", self.work / "target.o"
                    output(CC, flag, *sources, "-o", asm)
                    output(ZIG, "cc", "-target", target, "-c", asm, "-o", obj)
                    exe = self.linux_harness(asm, obj)
                    if name == "abi":
                        check_abi.check_program(exe, [QEMU], check_abi.cases(), os.environ)
                    elif name == "compiler":
                        rebuilt = self.work / "rebuilt.s"
                        output(QEMU, exe, flag, *sources, "-o", rebuilt)
                        self.assertTrue(asm.read_bytes() == rebuilt.read_bytes(), "assembly differs")
                    elif name == "wide":
                        self.assertEqual(output(QEMU, exe), "4104\n4209\n")
                    else:
                        self.assertEqual(output(QEMU, exe), "waiting\nscore 1\nscore 4\nscore 9\nrounds 3\n")

    def linux_harness(self, asm, obj):
        # Translate only assembler directives, decoration and relocations.
        text = re.sub(r"^\.(?:seh_\w+|def|scl|type|endef|cfi_\w+|subsections_via_symbols).*\n",
                      "", asm.read_text(), flags=re.M)
        text = text.replace('.section .rdata,"dr"', ".section .rodata")
        text = text.replace(".section __TEXT,__const", ".section .rodata").replace("_gd_", "gd_")
        text = re.sub(r"\.zerofill __DATA,__bss,(\w+),8,3", r".bss\n.p2align 3\n\1: .zero 8", text)
        text = re.sub(r"(gd_\w+)@PAGEOFF", r":lo12:\1", text).replace("@PAGE", "")
        source, elf, exe = self.work / "linux.s", self.work / "linux.o", self.work / "linux"
        source.write_text(text)
        driver = (ZIG, "cc", "-target", "aarch64-linux-musl")
        output(*driver, "-c", source, "-o", elf)

        def encodings(path):
            listing = output("llvm-objdump", "-d", path)
            instructions = re.findall(r"^\s*[0-9a-f]+: ([0-9a-f]{8})\s+(\S+)", listing, re.M)
            self.assertTrue(instructions)
            # Local BL destinations may already be resolved for ELF.
            return [op if op == "bl" else bits for bits, op in instructions]

        self.assertTrue(encodings(obj) == encodings(elf), "instruction stream differs")
        output(*driver, "-O2", "-static", elf, ROOT / "runtime/llvm.c", "-lm", "-o", exe)
        return exe


if __name__ == "__main__":
    unittest.main()
