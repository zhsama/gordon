"""C imports have a strict ABI and cannot constitute proofs of foreign code."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from gordon.targets import host_driver
from gordon.toolchain import find_zig


ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "bin/gordon"
CC = ROOT / "bin/gordonc"
IMPORT = 'extern "C" fn channel(x: i64) -> i64;\n'


class Extern(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon imports ")))
        self.source = self.root / "main.gd"
        self.output = self.root / "app"

    def invoke(self, *argv, ok=True, data=b""):
        cmd = subprocess.run(argv, cwd=self.root, env={**os.environ, "GORDONC": str(CC)},
                             input=data, capture_output=True, timeout=180)
        self.assertEqual(cmd.returncode, 0 if ok else 1, (argv, cmd.stdout, cmd.stderr))
        self.assertNotIn(b"Traceback", cmd.stderr)
        return cmd.stdout if ok else cmd.stderr

    def test_invalid_abi_and_types_in_unused_imports(self):
        for decl in (
            "extern fn channel();", 'extern "Rust" fn channel();',
            'extern "C" fn ns::channel();', 'extern "C" fn channel[T](x: T);',
            'extern "C" fn channel(x: bool);', 'extern "C" fn channel(x: void);',
            'extern "C" fn channel(x: i64, x: f64);', 'extern "C" fn channel() -> buf;',
            'struct Row { key: i64 } extern "C" fn channel(x: Row);',
            'extern "C" fn channel() -> bool;', 'extern "C" fn main();',
            'extern "C" fn gd_entry();', 'extern "C" fn s123();',
            'extern "C" fn while();', 'extern "C" fn double();',
            'extern "C" fn channel() {}', 'extern "C" fn channel() requires true;',
            IMPORT + "fn channel() {}", IMPORT + IMPORT,
        ):
            with self.subTest(decl=decl):
                self.source.write_text(decl)
                self.assertIn(b": error:", self.invoke(CC, "--check", "--lib", self.source, ok=False))

    def test_type_and_effect_checks_apply_before_backend_selection(self):
        for body in (
            "fn f() { channel(false); }", "fn f() { channel(); }",
            "fn f() { channel[i64](0); }",
            "pure fn f(i: i64) -> i64 { return channel(i); }",
            "fn f() ghost requires channel(1) == 1; {}",
            "fn f() { assert(forall(i in 0..100, channel(i) == i)); }",
        ):
            with self.subTest(body=body):
                self.source.write_text(IMPORT + body)
                self.assertIn(b": error:", self.invoke(CC, "--check", "--lib", self.source, ok=False))

    def test_unsupported_backends_reject_calls_and_preserve_destination(self):
        self.source.write_text(IMPORT + "fn main() -> i64 { return channel(0); }")
        self.output.write_bytes(b"previous")
        for options in ((), ("--emit-riscv32-elf",), ("--emit-arm64-pe",), ("--emit-x86_64-macho",),
                        ("--emit-wasm",), ("--emit-riscv64-elf",),
                        ("--emit-c-lib", "--header", "out.h", "--export", "main"),
                        ("--emit-wasm-lib", "--header", "out.js", "--export", "main")):
            with self.subTest(options=options):
                err = self.invoke(CC, *options, self.source, "-o", self.output, ok=False)
                self.assertIn(b"extern", err)
                self.assertEqual(self.output.read_bytes(), b"previous")

    def test_verifier_rejects_opaque_dependencies_even_with_io_or_ghost_erasure(self):
        self.source.write_text(IMPORT + """
            fn transform(x: i64) -> i64 { return channel(x); }
            fn main() -> i64 { return transform(0); }
        """)
        self.output.write_bytes(b"previous")
        for options in (("--function", "channel"), ("--function", "main", "--allow-io"),
                        ("--erase-contracts", "--allow-io", "-o", self.output)):
            with self.subTest(options=options):
                error = self.invoke(DRIVER, "verify", self.source, *options, ok=False)
                self.assertIn(b"channel: cannot verify an external C function", error)
                self.assertEqual(self.output.read_bytes(), b"previous")

    def test_unreachable_import_stays_in_ir_with_no_fake_body_and_replays(self):
        self.source.write_text(IMPORT + """
            fn other() -> i64 { return channel(2); }
            fn main() -> i64 ensures result == 42; { return 42; }
        """)
        self.invoke(DRIVER, "verify", self.source, "--emit-smt", "trace", "--erase-contracts",
                    "-o", self.output)
        ir = json.loads((self.root / "trace/program.json").read_bytes())
        value = next(f for f in ir["functions"] if f["name"] == "channel")
        self.assertEqual(value["extern"], "C")
        self.assertIsNone(value["body"])
        self.invoke(DRIVER, "replay", "trace", "--source", self.source, "--binary", self.output)
        self.assertEqual(subprocess.run([self.output], timeout=10).returncode, 42)
        self.source.write_text(self.source.read_text().replace("channel", "other_channel"))
        self.assertIn(b"source does not match", self.invoke(DRIVER, "replay", "trace", "--source", self.source, ok=False))
        for flag in ("--emit-c", "--emit-llvm", "--emit-x86_64", "--emit-arm64", "--emit-riscv64"):
            self.invoke(CC, flag, self.source, "-o", "module")
            self.assertNotIn(b"other_channel", (self.root / "module").read_bytes())

    def test_calls_keep_effects_and_borrow_each_argument_once(self):
        # This also compiles a real C definition against the generated prototype.
        backends = ["c", "native"]
        if host_driver("llvm") or find_zig():
            backends.append("llvm")
        log = self.invoke(sys.executable, ROOT / "tools/check_abi.py", "--imports",
                          "--require-run", "--backend", *backends)
        for backend in backends:
            self.assertIn(f"{backend}/x86_64-linux: 5 passed".encode(), log)

    def test_libc_name_does_not_authorize_folding_the_foreign_call(self):
        self.source.write_text('extern "C" fn fabs(x: f64) -> f64;\n'
                               'fn main() { println(f64_bits(fabs(-0.0))); }')
        # Define the symbol without letting a C frontend recognize the function
        # being defined as one of the standard library's reserved names.
        host = self.root / "host.c"
        host.write_text('double foreign(double x) __asm__("fabs");\n'
                        'double foreign(double x) { return x; }\n')
        for backend in ("c", "llvm", "native"):
            if backend == "llvm" and not (host_driver("llvm") or find_zig()):
                continue
            with self.subTest(backend=backend):
                self.invoke(DRIVER, "build", "--backend", backend, "--link", host, self.source,
                            "-o", self.output)
                self.assertEqual(self.invoke(self.output), b"-9223372036854775808\n")

    def test_calibrate_example_writes_back_unsigned_bytes(self):
        folder = ROOT / "examples/interop"
        self.invoke(DRIVER, "build", "--backend", "c", folder / "calibrate.gd",
                    "--link", folder / "calibrate.c", "-o", self.output)
        self.assertEqual(self.invoke(self.output, data=b"\x00\xff"), b"-1.0\n126.5\n62.75\n")
        self.assertEqual(self.invoke(self.output), b"0.0\n")
