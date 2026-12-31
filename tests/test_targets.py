"""Exercise launcher dispatch, cross-toolchain failures and output ownership without Zig."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / "bin"
CLI = BIN / "gordan"

# Return only a target header and a source fingerprint, never runnable code.
ZIG = r'''#!/usr/bin/env python3
import hashlib, os, struct, sys
from pathlib import Path

command, *args = sys.argv[1:]
assert command == "cc"
output = Path(args[args.index("-o") + 1])
output.write_bytes(b"partial")
if os.environ.get("FAIL_LINK"):
    sys.exit(19)
target = args[args.index("-target") + 1]
source = next(Path(arg) for arg in args if arg.endswith((".c", ".ll", ".s")))
if source.suffix in (".ll", ".s"):
    assert any(Path(arg).name == "llvm.c" for arg in args)
    assert b"gd_entry" in source.read_bytes()
digest = hashlib.sha256(source.read_bytes()).hexdigest()
arch = target.split("-")[0]
if os.environ.get("WRONG_CLASS"):
    arch = {"riscv32": "riscv64", "riscv64": "riscv32"}[arch]
header = bytearray(160)
if "windows" in target:
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 64)
    struct.pack_into("<4sH", header, 64, b"PE\0\0", 0xaa64 if arch == "aarch64" else 0x8664)
    struct.pack_into("<HH", header, 86, 2, 0x020b)
    header[104] = 1
    header[156] = 3
elif target.endswith("-macos"):
    assert "-Wl,-dead_strip" in args and "-lm" in args
    if source.suffix == ".s":
        assert b"_gd_entry" in source.read_bytes()
    cpu = 0x0100000c if arch == "aarch64" else 0x01000007
    struct.pack_into("<6I", header, 0, 0xfeedfacf, cpu, 0, 2, 1, 24)
    struct.pack_into("<III", header, 32, 0x32, 24, 2 if os.environ.get("WRONG_ABI") else 1)
elif target == "wasm32-wasi":
    header[:8] = b"\0asm\x01\0\0\0"
    header.extend(b"\x16wasi_snapshot_preview1\x06_start\0\x06memory\x02")
elif arch == "riscv32":
    assert "-static" in args
    header[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHIII", header, 16, 2, 243, 1, 4096, 52)
    struct.pack_into("<IHHH", header, 36, 3 if os.environ.get("WRONG_ABI") else 5, 52, 32, 1)
    struct.pack_into("<8I", header, 52, 1, 84, 4096, 4096, 16, 16, 5, 4)
else:
    big = arch == "s390x" and not os.environ.get("WRONG_ENDIAN")
    layout = ">" if big else "<"
    header[:7] = b"\x7fELF" + bytes([2, 2 if big else 1, 1])
    cpu = {"aarch64": 183, "x86_64": 62, "riscv64": 243,
           "powerpc64le": 21, "s390x": 22, "loongarch64": 258}[arch]
    flags = {"riscv64": 4, "powerpc64le": 2, "loongarch64": 0x43}.get(arch, 0)
    if target == "loongarch64-linux-musl":
        assert "-static" in args
    struct.pack_into(layout + "HHIQQ", header, 16, 2, cpu, 1, 4096, 64)
    struct.pack_into(layout + "IHHH", header, 48, 0 if os.environ.get("WRONG_ABI") else flags, 64, 56, 1)
    struct.pack_into(layout + "II6Q", header, 64, 1, 4 if os.environ.get("NO_EXEC") else 5,
                     120, 4096, 4096, 16, 16, 8)
    if target.endswith("-freebsd"):
        header[7] = 3 if os.environ.get("WRONG_ABI") else (9 if arch == "aarch64" else 0)
    if os.environ.get("DYNAMIC") or (target.endswith("-freebsd") and not os.environ.get("NO_INTERP")):
        loader = b"/lib64/ld-linux-x86-64.so.2\0" if os.environ.get("DYNAMIC") else b"/libexec/ld-elf.so.1\0"
        struct.pack_into(layout + "H", header, 56, 2)
        header.extend(b"\0" * 16 + loader)
        struct.pack_into(layout + "II6Q", header, 120, 3, 4, 176, 0, 0, len(loader), len(loader), 1)
if os.environ.get("WRONG_ARCH"):
    header[18] ^= 1
output.write_bytes(header + f"{target} {digest}\n".encode())
output.chmod(0o755)
'''


@unittest.skipUnless(CLI.is_file() and (BIN / "gordanc").is_file(), "native toolchain has not been built")
class TargetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gordan targets ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.zig = self.root / "zig"
        self.zig.write_text(ZIG)
        self.zig.chmod(0o755)
        self.source = self.root / "main.gd"
        self.source.write_text("fn main() {}")

    def cli(self, *args, cwd=None, status=0, **env):
        environment = dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}")
        for name in ("GORDAN_ZIG", "GORDAN_CLANG", "GORDAN_CC"):
            environment.pop(name, None)
        environment["GORDAN_HOME"] = str(self.root / "tools")
        result = subprocess.run([CLI, *args], cwd=cwd or self.root, text=True,
                                capture_output=True, timeout=20,
                                env={**environment, **env})
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_native_stats_show_selected_lanes_even_on_a_warm_project(self):
        self.cli("init", "--name", "demo")
        example = BIN.parent / "examples/proofs/affine.gd"
        (self.root / "src/main.gd").write_bytes(example.read_bytes())
        target = "--target=aarch64-linux"
        cached = self.root / "target/gordan/demo.aarch64-linux"
        self.cli("build", target)
        optimized = cached.read_bytes()
        for _ in range(2):
            result = self.cli("build", target, "--stats", "--locked")
            self.assertIn("float_loops=1", result.stderr)
            self.assertEqual(cached.read_bytes(), optimized)
        with cached.open("rb") as old:
            self.cli("build", target)
            self.assertTrue(os.path.samestat(os.fstat(old.fileno()), cached.stat()))
        scalar = self.cli("build", target, "--scalar", "--stats")
        self.assertIn("float_loops=0", scalar.stderr)
        self.assertNotEqual(cached.read_bytes(), optimized)
        self.cli("build", target)
        self.assertEqual(cached.read_bytes(), optimized)
        for name in ("aarch64-windows", "aarch64-macos"):
            result = self.cli("build", "--target", name, "--stats", example, "-o", name)
            self.assertIn("float_loops=1", result.stderr)
        for flag in ("--avx2", "--sse2"):
            self.cli("build", target, flag, status=2)

    def test_default_and_explicit_native_are_identical_without_zig(self):
        self.zig.unlink()
        self.assertIn("x86_64-linux", self.cli("targets").stdout)
        self.cli("build", "main.gd", "-o", "direct")
        self.cli("build", "main.gd", "--target=x86_64-linux")
        self.assertEqual((self.root / "a.out").read_bytes(), (self.root / "direct").read_bytes())
        failed = self.cli("build", "--target", "x86_64-linux-musl", "main.gd",
                          status=1, GORDAN_ZIG=str(self.zig))
        self.assertIn("GORDAN_ZIG", failed.stderr)
        self.assertFalse((self.root / "a.x86_64-linux-musl").exists())

    def test_entry_and_multiple_files_feed_the_same_c_to_path_zig(self):
        self.source.write_text("fn alternate() -> i64 { return answer(); }")
        (self.root / "other.gd").write_text("fn answer() -> i64 { return 5; }")
        inputs = ("main.gd", "other.gd", "--entry", "alternate")
        self.cli("build", *inputs, "--emit-c", GORDAN_ZIG="missing")
        c = self.root / "a.c"
        digest = hashlib.sha256(c.read_bytes()).hexdigest()
        self.cli("build", *inputs, "--target=x86_64-pc-windows-gnu", "--backend", "c")
        image = self.root / "a.x86_64-windows.exe"
        self.assertIn(f"x86_64-windows-gnu {digest}".encode(), image.read_bytes())
        self.assertFalse((self.root / "a.out").exists())

    def test_llvm_ir_is_portable_and_the_linker_sees_the_exact_same_program(self):
        self.source.write_text("fn main() { println(checked_add(argc(), 42)); }")
        self.cli("build", "main.gd", "--emit-llvm", GORDAN_ZIG="unavailable")
        llvm = (self.root / "a.ll").read_bytes()
        self.assertIn(b"@llvm.sadd.with.overflow.i64", llvm)
        self.assertNotIn(str(self.root).encode(), llvm)
        digest = hashlib.sha256(llvm).hexdigest()
        for name, triple, extension in (("aarch64-linux", "aarch64-linux-musl", ""),
                                        ("wasm32-wasip1", "wasm32-wasi", ".wasm"),
                                        ("aarch64-windows", "aarch64-windows-gnu", ".exe")):
            self.cli("build", "--target", name, "main.gd", "--backend", "llvm")
            binary = self.root / f"a.{name}{extension}"
            self.assertIn(f"{triple} {digest}".encode(), binary.read_bytes())

    def test_direct_build_and_proof_replay_without_zig(self):
        with patch.object(sys, "path", [str(BIN.parent / "tools"), *sys.path]):
            from gordan.binary import check_format

        self.source.write_text("fn main() { assert(true); }")
        for alias, target, suffix in (
            ("loongarch64-linux", "loongarch64-linux", ""),
            ("powerpc64le-linux", "powerpc64le-linux", ""),
            ("s390x-linux", "s390x-linux", ""),
            ("i686-linux", "i686-linux", ""),
            ("armv7-linux", "armv7-linux", ""),
            ("riscv32-linux", "riscv32-linux", ""),
            ("wasm32-wasi", "wasm32-wasip1", ".wasm"),
            ("x86_64-pc-windows-gnu", "x86_64-windows", ".exe"),
            ("aarch64-windows-gnu", "aarch64-windows", ".exe"),
            ("x86_64-apple-darwin", "x86_64-macos", ""),
            ("aarch64-apple-darwin", "aarch64-macos", ""),
        ):
            with self.subTest(target=target):
                self.cli("build", "main.gd", "--target", target, "--backend=native", GORDAN_ZIG="missing")
                image = self.root / f"a.{target}{suffix}"
                check_format(image, target)
                trace = self.root / target
                verified = self.root / ("verified" + suffix)
                self.cli("verify", "main.gd", "--target", alias, "--emit-smt", trace, "-o", verified,
                         GORDAN_ZIG="missing")
                data = json.loads((trace / "report.json").read_bytes())
                self.assertEqual((data["target"], data["backend"]), (target, "native"))
                self.assertEqual(verified.read_bytes(), image.read_bytes())
                self.cli("replay", trace, "--source", "main.gd", "--binary", image, GORDAN_ZIG="missing")

    def test_wasi_bootstrap_skips_outputs_that_require_write_exe(self):
        with patch.object(sys, "path", [str(BIN.parent / "tools"), *sys.path]):
            from check_targets import bootstrap_outputs

        inputs = ([BIN / "gordanc"], {"app": [self.source]}, self.root, os.environ)
        host = dict(bootstrap_outputs(*inputs))
        wasi = dict(bootstrap_outputs(*inputs, write_exe=False))
        self.assertTrue(wasi["app.wasm"].startswith(b"\0asm"))
        # Both RISC-V widths use EM_RISCV. Check the ELF class with the machine.
        elfs = [(data[4], int.from_bytes(data[18:20], "big" if data[5] == 2 else "little"))
                for data in host.values() if data.startswith(b"\x7fELF")]
        self.assertCountEqual(elfs, [(2, 62), (2, 183), (2, 243), (2, 258), (2, 21),
                                     (2, 22), (1, 3), (1, 40), (1, 243)])
        self.assertEqual(sum(data.startswith(b"MZ") for data in host.values()), 2)
        self.assertEqual(sum(data.startswith(b"\xcf\xfa\xed\xfe") for data in host.values()), 2)
        self.assertEqual(wasi, {name: data for name, data in host.items()
                                if not name.endswith((".elf", ".exe", ".macho"))})

    def test_wrong_byte_order_abi_or_program_headers_cannot_replace_an_existing_executable(self):
        image = self.root / "app"
        for name, reason, diagnostic in (
            ("s390x-linux", "WRONG_ENDIAN", "ELF64"),
            ("s390x-linux", "DYNAMIC", "ELF64"),
            ("x86_64-freebsd", "DYNAMIC", "ELF64"),
            ("x86_64-freebsd", "WRONG_ABI", "ELF64"),
            ("aarch64-freebsd", "NO_INTERP", "ELF64"),
            ("s390x-linux", "NO_EXEC", "ELF64"),
            ("powerpc64le-linux", "WRONG_ABI", "ELFv2"),
            ("loongarch64-linux", "WRONG_ABI", "LP64D"),
            ("riscv64-linux", "WRONG_ABI", "LP64D"),
            ("riscv32-linux-musl", "WRONG_ABI", "ILP32D"),
            ("riscv32-linux-musl", "WRONG_CLASS", "ELF32"),
            ("riscv64-linux-musl", "WRONG_CLASS", "ELF64"),
            ("aarch64-macos", "WRONG_ABI", "Mach-O64"),
        ):
            with self.subTest(target=name, reason=reason):
                argv = ("build", "main.gd", "--target", name, "--backend", "llvm", "-o", image)
                self.cli(*argv)
                original = image.read_bytes()
                self.assertIn(name.encode(), original)
                bad = self.cli(*argv, status=1, **{reason: "yes"})
                self.assertIn(diagnostic, bad.stderr)
                self.assertEqual(image.read_bytes(), original)

    def test_relink_uses_emitted_unit_without_a_frontend(self):
        self.source.write_text("fn main() { println(arg(1)); }")
        for mode, target, backend, name in (
            ("--emit-c", "loongarch64-linux-musl", "c", "a.c"),
            ("--emit-c", "riscv32-unknown-linux-musl", "c", "a.c"),
            ("--emit-llvm", "riscv32gc-unknown-linux-musl", "llvm", "a.ll"),
            ("--emit-c", "powerpc64le-unknown-linux-musl", "c", "a.c"),
            ("--emit-llvm", "loongarch64-unknown-linux-musl", "llvm", "a.ll"),
            ("--emit-llvm", "s390x-linux", "llvm", "a.ll"),
            ("--emit-c", "x86_64-windows", "c", "a.c"),
            ("--emit-arm64", "aarch64-linux-musl", "native", "a.s"),
            ("--emit-arm64", "aarch64-unknown-freebsd", "native", "a.s"),
            ("--emit-x86_64", "x86_64-unknown-freebsd", "native", "a.x86_64.s"),
            ("--emit-x86_64", "x86_64-linux-musl", "native", "a.x86_64.s"),
            ("--emit-x86_64-windows", "x86_64-windows", None, "a.x86_64-windows.s"),
            ("--emit-arm64-windows", "aarch64-windows", None, "a.arm64-windows.s"),
            ("--emit-x86_64-macos", "x86_64-macos", None, "a.x86_64-macos.s"),
            ("--emit-arm64-macos", "aarch64-macos", None, "a.arm64-macos.s"),
            ("--emit-c", "aarch64-macos", "c", "a.c"),
            ("--emit-llvm", "x86_64-macos", "llvm", "a.ll"),
            ("--emit-riscv64", "riscv64-linux-musl", "native", "a.riscv64.s"),
        ):
            with self.subTest(mode=mode):
                self.cli("build", "main.gd", mode)
                image = self.root / "linked"
                self.cli("link", name, "--target", target, "-o", image, GORDANC="missing")
                self.assertIn(hashlib.sha256((self.root / name).read_bytes()).hexdigest().encode(),
                              image.read_bytes())
                # Direct Windows and macOS builds bypass the external assembler and its runtime.
                if backend:
                    self.cli("build", "main.gd", "--backend", backend, "--target", target, "-o", "one-pass")
                    self.assertEqual((self.root / "one-pass").read_bytes(), image.read_bytes())
        self.assertNotEqual((self.root / "a.s").read_bytes(), (self.root / "a.riscv64.s").read_bytes())
        error = self.cli("link", "a.s", "--target", "loongarch64-linux", status=2)
        self.assertIn("no assembly backend", error.stderr)

    def test_relink_failure_preserves_source_and_prior_output(self):
        self.cli("build", "main.gd", "--emit-llvm")
        original = (self.root / "a.ll").read_bytes()
        output = self.root / "prior"
        output.write_bytes(b"previous")
        self.cli("link", "main.gd", "-o", output, status=2)
        self.cli("link", "a.ll", "-o", "a.ll", status=1)
        self.cli("link", "a.ll", "--target", "aarch64-linux", "-o", output, FAIL_LINK="1", status=19)
        self.cli("link", "a.ll", "--target", "s390x-linux", "-o", output, WRONG_ENDIAN="1", status=1)
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertEqual((self.root / "a.ll").read_bytes(), original)

    def test_backend_selection_and_project_outputs_do_not_alias(self):
        self.cli("new", "app")
        app = self.root / "app"
        target = app / "target/gordan"
        self.cli("build", "--backend", "native", cwd=app)
        native = (target / "app").read_bytes()
        self.cli("build", "--emit-llvm", cwd=app)
        self.cli("build", "--emit-c", cwd=app)
        self.cli("build", "--backend=llvm", GORDAN_ZIG=str(self.zig), cwd=app)
        self.cli("build", "--backend=c", GORDAN_ZIG=str(self.zig), cwd=app)
        for suffix, text in ((".llvm", ".ll"), (".c-bin", ".c")):
            digest = hashlib.sha256((target / ("app" + text)).read_bytes()).hexdigest()
            self.assertIn(digest.encode(), (target / ("app" + suffix)).read_bytes())
        self.assertEqual((target / "app").read_bytes(), native)
        self.cli("clean", cwd=app)
        self.assertFalse(target.exists())

    def test_verified_codegen_records_backend_and_rebuilds_only_after_proof(self):
        image = self.root / "result"
        opts = ("--backend", "llvm", "--target", "riscv64-linux", "-o", image)
        self.source.write_text("fn main() { assert(false); }")
        failed = self.cli("verify", "main.gd", *opts, FAIL_LINK="yes", status=1)
        self.assertIn("assert", failed.stderr)
        self.assertFalse(image.exists())
        self.source.write_text("fn main() { assert(true); }")
        self.cli("verify", "main.gd", "--emit-smt", "proof", *opts)
        report = self.root / "proof/report.json"
        data = json.loads(report.read_bytes())
        self.assertEqual((data["target"], data["backend"]), ("riscv64-linux", "llvm"))
        self.cli("replay", "proof", "--source", "main.gd", "--binary", image)
        self.cli("replay", "proof", "--binary", image, GORDAN_ZIG="missing", GORDANC="missing")
        for backend in ("auto", "native", "../unknown", "c"):
            report.write_text(json.dumps({**data, "backend": backend}))
            digest = hashlib.sha256(report.read_bytes()).hexdigest()
            report.with_suffix(".sha256").write_text(digest + "\n")
            self.cli("replay", "proof", "--source", "main.gd", status=1)

    def test_rejects_incompatible_modes_and_unsupported_abis_before_writing(self):
        for flags in (("--target", "aarch64-pc-windows-msvc"), ("--target=armv7-linux-unknown",),
                      ("--target", "aarch64-linux", "--emit-c"),
                      ("--target", "aarch64-linux", "--target", "x86_64-linux"),
                      ("--emit-c", "--avx2"), ("--emit-c", "--dump-ir"), ("--emit-c", "--emit-llvm"),
                      ("--emit-riscv64", "--emit-arm64"), ("--emit-arm64", "--target", "aarch64-linux"), ("--emit-arm64", "--emit-llvm"),
                      ("--backend=llvm", "--sse2"), ("--backend=c", "--backend=native"),
                      ("--target=i686-linux-musl", "--backend=native"),
                      ("--target=riscv32-linux-musl", "--backend=native"),
                      ("--target=arm-linux-musleabihf", "--backend=native"), ("--emit-wasm",),
                      ("--target=loongarch64-linux-musl", "--backend=native"),
                      ("--emit-x86_64-pe",), ("--emit-arm64-pe",), ("--emit-x86_64-macho",),
                      ("--emit-arm64-macho",), ("--emit-loongarch64-elf",), ("--emit-loongarch64",),
                      ("--backend=c", "--emit-llvm")):
            with self.subTest(flags=flags):
                self.cli("build", "main.gd", *flags, "-o", "out", status=2)
        self.cli("build", "--emit-c", "main.gd", "--locked", status=1)
        self.assertFalse((self.root / "out").exists())

    def test_cross_execution_requires_an_explicit_runner_before_building(self):
        self.source.write_text("fn main() {} fn test_ok() {}")
        for command in ("run", "test"):
            result = self.cli(command, "main.gd", "--target=aarch64-linux", status=2,
                              GORDANC="missing", GORDAN_RUNNER=sys.executable)
            self.assertIn("--runner", result.stderr)
            for flags in (("--runner-arg=-L",), ("--runner", sys.executable, "--runner", sys.executable),
                          ("--target=i686-unknown-linux-musl", "--backend=native", "--runner", sys.executable),
                          ("--target=riscv64-linux", "--target=x86_64-linux")):
                with self.subTest(command=command, flags=flags):
                    self.cli(command, "main.gd", *flags, status=2)
            self.cli(command, "main.gd", "--runner", self.source, status=1)
            self.cli(command, "main.gd", "--locked", "--runner", sys.executable, status=1)
        self.cli("bench", "main.gd", "--runner", sys.executable, status=2)
        listing = self.cli("test", "--target=aarch64-linux", "--list", "main.gd", GORDANC="missing")
        self.assertEqual(listing.stdout, "test_ok\n")

    def test_runner_keeps_literal_arguments_and_program_status(self):
        self.source.write_text("fn main() -> i64 { println(arg(1)); return 23; }")
        probe = """import json, os, sys
print(json.dumps(sys.argv[1:]), flush=True)
os.execv(sys.argv[4], sys.argv[4:])
"""
        values = ["-L", "two words $(pwd)", ""]
        program = ["--target", "--runner", "x y", "", "--"]
        result = self.cli("run", "main.gd", "--target=x86_64-linux", "--runner", sys.executable,
                          "--runner-arg=-c", "--runner-arg=" + probe, *("--runner-arg=" + v for v in values),
                          "--", *program, status=23)
        args, first = result.stdout.splitlines()
        forwarded = json.loads(args)
        self.assertEqual((forwarded[:3], forwarded[4:], first), (values, program, program[0]))
        self.assertFalse(Path(forwarded[3]).exists())

    def test_cross_runner_reuses_the_built_program_but_always_runs_it(self):
        self.cli("new", "app")
        app = self.root / "app"
        probe = """import os, sys
status, snapshot, expected = sys.argv[1:]
assert os.path.samefile(snapshot, expected)
sys.exit(int(status))
"""
        for target, suffix in (("aarch64-linux", ""), ("loongarch64-linux", ""), ("wasm32-wasip1", ".wasm"),
                               ("x86_64-windows", ".exe"), ("aarch64-windows", ".exe"),
                               ("x86_64-macos", ""), ("aarch64-macos", "")):
            flags = (f"--target={target}", "--backend=native")
            self.cli("build", f"--target={target}", cwd=app, GORDAN_ZIG="missing")
            image = app / f"target/gordan/app.{target}{suffix}"
            with self.subTest(target=target), image.open("rb") as original:
                for status in (0, 23):
                    self.cli("run", "--locked", *flags, "--runner", sys.executable,
                             "--runner-arg=-c", "--runner-arg=" + probe, f"--runner-arg={status}",
                             "--", image, cwd=app, status=status, GORDAN_ZIG="missing")
                    self.assertTrue(os.path.samestat(os.fstat(original.fileno()), image.stat()))

    def test_cross_workspace_runner_uses_caller_path_and_member_cwd(self):
        self.cli("new", "lib", "--lib")
        self.cli("new", "app")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers = ["lib", "app"]\n')
        (self.root / "app/src/main.gd").write_text("fn main() {} fn test_a_bad() {} fn test_answer() {}")
        runner = self.root / "my runner"
        runner.write_text(f"""#!{sys.executable}
from pathlib import Path
import sys
label, path = sys.argv[1:]
image = Path(path)
assert int.from_bytes(image.read_bytes()[18:20], "little") == 243
print(label, Path.cwd().name)
sys.exit(19 if "bad" in image.name else 0)
""")
        runner.chmod(0o755)
        flags = ("--target=riscv64-linux", "--backend=native", "--runner", "./my runner",
                 "--runner-arg=running in", "--locked")
        self.assertIn("missing or stale", self.cli("test", "--workspace", *flags, status=1).stderr)
        self.cli("lock", "--workspace")
        output = self.cli("test", "--workspace", *flags, "answer").stdout
        self.assertLess(output.index("running in lib"), output.index("running in app"))
        self.assertIn("1 passed, 0 failed, 1 filtered out", output)
        failed = self.cli("test", "--package", "app", *flags, status=1)
        self.assertIn("FAILED (exit 19)", failed.stdout)
        self.assertIn("1 passed, 1 failed", failed.stdout)

    def test_loongarch_workspace_keeps_native_and_musl_outputs_separate(self):
        self.cli("new", "app")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers = ["app"]\n')
        self.cli("lock", "--workspace")
        build = ("build", "--workspace", "--locked", "--target")
        self.cli(*build, "loongarch64-linux", GORDAN_ZIG="missing")
        image = self.root / "app/target/gordan/app.loongarch64-linux"
        native = image.read_bytes()
        self.assertEqual(int.from_bytes(native[18:20], "little"), 258)
        for backend, suffix in (("llvm", ".llvm"), ("c", ".c-bin")):
            self.cli(*build, "loongarch64-linux", "--backend", backend, GORDAN_ZIG="./zig")
            linked = image.with_name(image.name + suffix).read_bytes()
            self.assertIn(b"loongarch64-linux-musl ", linked)
        self.cli(*build, "loongarch64-unknown-linux-musl", GORDAN_ZIG="./zig")
        self.assertEqual(image.with_name("app.loongarch64-linux-musl").read_bytes(),
                         image.with_name("app.loongarch64-linux.llvm").read_bytes())
        self.assertEqual(image.read_bytes(), native)

    def test_failed_link_preserves_output_and_aliases_cannot_replace_inputs(self):
        old = self.root / "image"
        old.write_bytes(b"previous")
        alias = self.root / "alias"
        alias.hardlink_to(self.source)
        (self.root / "link").symlink_to("main.gd")
        before = set(self.root.iterdir())
        flags = ("build", "--target", "aarch64-apple-darwin", "--backend=llvm", "main.gd", "-o")
        self.cli(*flags, old, FAIL_LINK="yes", status=19)
        self.assertEqual(old.read_bytes(), b"previous")
        for output in (alias, "link", "main.gd"):
            self.cli(*flags, output, status=1)
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertTrue(alias.samefile(self.source))
        self.assertTrue((self.root / "link").is_symlink())
        self.assertEqual(self.source.read_text(), "fn main() {}")

    def test_workspace_lock_target_isolation_rebuild_and_clean(self):
        self.cli("new", "lib", "--lib")
        self.cli("new", "app")
        app = self.root / "app"
        self.cli("add", "../lib", cwd=app)
        (app / "src/main.gd").write_text("fn main() { println(lib_answer()); }")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers = ["lib", "app"]\n')
        self.cli("lock", "--workspace")
        self.cli("build", "--workspace", "--locked")
        target = app / "target/gordan"
        native = (target / "app").read_bytes()
        flags = ("build", "--workspace", "--locked", "--target", "aarch64-unknown-linux-musl")
        self.cli(*flags, "-o", "shared", status=1)
        self.cli(*flags, GORDAN_ZIG="./zig")
        cross = target / "app.aarch64-linux-musl"
        self.assertIn(b"aarch64-linux-musl", cross.read_bytes())
        original = cross.read_bytes()
        wrong = self.cli(*flags, WRONG_ARCH="yes", status=1)
        self.assertIn("expected ELF64", wrong.stderr)
        self.assertEqual(cross.read_bytes(), original)
        self.cli(*flags, FAIL_LINK="yes", status=19)
        self.assertEqual(cross.read_bytes(), original)
        self.cli("build", "--emit-c", "--workspace", "--locked")
        self.assertTrue((target / "app.c").is_file())
        self.assertEqual((target / "app").read_bytes(), native)
        self.cli("build", "--emit-c", "--package", "app", "-o", "export.c")
        self.assertTrue((app / "export.c").is_file())
        lock = (app / "gordan.lock").read_bytes()
        (self.root / "lib/src/lib.gd").write_text("fn lib_answer() -> i64 { return 9; }")
        self.assertIn("stale", self.cli(*flags, status=1).stderr)
        self.assertEqual(cross.read_bytes(), original)
        self.assertEqual((app / "gordan.lock").read_bytes(), lock)
        self.cli("clean", "--workspace")
        self.assertFalse(target.exists())
        self.assertTrue((app / "export.c").is_file())

    def test_project_output_cannot_replace_dependency_inputs_or_managed_images(self):
        self.cli("new", "lib", "--lib")
        self.cli("new", "app")
        app = self.root / "app"
        self.cli("add", "../lib", cwd=app)
        self.cli("build", cwd=app)
        (app / "alias").hardlink_to(self.root / "lib/gordan.toml")
        for name in ("gordan.lock", "../lib/gordan.lock", "../lib/gordan.toml",
                     "../lib/src/lib.gd", "alias", "target/gordan/app"):
            path = app / name
            before = path.read_bytes() if path.exists() else None
            self.cli("build", "--emit-c", "-o", name, cwd=app, status=1)
            self.assertEqual(path.read_bytes() if path.exists() else None, before)


if __name__ == "__main__":
    unittest.main()
