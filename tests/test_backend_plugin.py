"""Exercise explicitly selected code generators through the public CLI."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"
CC = ROOT / "bin/gordanc"


@unittest.skipUnless(CC.is_file(), "build the Linux toolchain first")
class BackendPlugin(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordan plugin ")))
        self.path = self.root / "custom generator"
        self.main = self.root / "main.gd"
        self.main.write_text("fn select_answer() -> i64 { return 23; } fn main() -> i64 { return 42; }")
        self.plugin = ["--backend-plugin", self.path.name]
        self.exe = self.root / "output"

    def driver(self, body):
        self.path.write_text(f"""#!{sys.executable}
from pathlib import Path
import json, os, sys
protocol, target, kind, entry = sys.argv[1:5]
tree, base, out = map(Path, sys.argv[5:])
assert protocol == "--gordan-backend-v1" and tree.is_absolute() and base.is_file()
assert out.is_absolute() and not out.exists()
ir = json.loads(tree.read_bytes())
assert ir['version'] == 1
{body}
""")
        self.path.chmod(0o755)

    def cli(self, *args, status=0, **env):
        result = subprocess.run([CLI, *args], capture_output=True, cwd=self.root, timeout=30,
                                env={**os.environ, "GORDANC": str(CC), **env})
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        return result

    def test_regenerate_from_checked_tree_for_nondefault_entry_and_link(self):
        self.driver("""assert kind == 'c' and target == 'x86_64-linux'
decl = next(f for f in ir['functions'] if f['name'] == entry)
expr = decl['body'][0]['value']
assert expr['kind'] == 'int'
out.write_text('int main(void) {return %d;}' % (expr['value'] + 1))""")
        self.cli("build", *self.plugin, "--backend", "c", "--entry", "select_answer", self.main,
                 "-o", self.exe, GORDAN_CC=shutil.which("cc"))
        run = subprocess.run([self.exe], timeout=5)
        self.assertEqual(run.returncode, 24)

    def test_direct_targets_pass_the_final_image_to_the_plugin_without_linking(self):
        for name, kind in (("riscv64-linux", "riscv64-elf"), ("loongarch64-linux", "loongarch64-elf"),
                           ("powerpc64le-linux", "powerpc64le-elf"), ("s390x-linux", "s390x-elf"),
                           ("i686-linux", "i686-elf"), ("armv7-linux", "armv7-elf"),
                           ("wasm32-wasip1", "wasm"),
                           ("x86_64-windows", "x86_64-pe"), ("aarch64-windows", "arm64-pe"),
                           ("x86_64-macos", "x86_64-macho"), ("aarch64-macos", "arm64-macho")):
            with self.subTest(target=name):
                self.driver(f"""assert kind == {kind!r} and target == {name!r}
out.write_bytes(base.read_bytes())""")
                args = ["--target", name, "--backend", "native", self.main]
                self.cli("build", *args, "-o", "base", GORDAN_ZIG="missing")
                self.cli("build", *args, *self.plugin, "-o", self.exe, GORDAN_ZIG="missing")
                self.assertEqual(self.exe.read_bytes(), (self.root / "base").read_bytes())
                if kind != "wasm":
                    self.assertTrue(os.access(self.exe, os.X_OK))

    def test_project_separates_plugin_outputs_and_never_reuses_plugin_results(self):
        self.driver("""assert kind == 'llvm' and target == '-' and entry == 'main'
out.write_bytes(base.read_bytes() + os.environ['EXTRA'].encode())""")
        self.cli("init", "--name", "demo")
        self.cli("build", "--emit-llvm")
        normal = self.root / "target/gordan/demo.ll"
        other = normal.with_name("demo.plugin.ll")
        original = normal.read_bytes()
        for marker in ("; first", "; second"):
            self.cli("build", "--locked", "--emit-llvm", *self.plugin, EXTRA=marker)
            self.assertEqual(other.read_bytes(), original + marker.encode())
            self.assertEqual(normal.read_bytes(), original)
        self.cli("clean")
        self.assertFalse(other.exists())

    def test_ill_typed_input_rejected_before_generator_or_output(self):
        self.driver("Path('invoked').touch()")
        self.main.write_text("fn main() -> i64 { return false; }")
        self.cli("build", self.main, *self.plugin, "-o", self.exe, status=1)
        self.assertFalse((self.root / "invoked").exists())
        self.assertFalse(self.exe.exists())

    def test_failed_build_leaves_prior_file_and_never_falls_back(self):
        self.exe.write_bytes(b"previous")
        for code, status in (("out.write_bytes(b'incomplete'); sys.exit(7)", 7),
                             ("pass", 1), ("out.touch()", 1), ("out.symlink_to(base)", 1),
                             ("out.hardlink_to(base)", 1), ("out.write_bytes(b'wrong format')", 1),
                             ("out.write_bytes(base.read_bytes()); tree.parent.joinpath('note').touch(); "
                              "Path('main.gd').write_text('fn main() {}')", 1)):
            with self.subTest(case=code):
                self.driver(code)
                self.cli("build", *self.plugin, self.main, "-o", self.exe, status=status)
                self.assertEqual(self.exe.read_bytes(), b"previous")

    def test_does_not_replace_plugin_or_load_it_implicitly(self):
        self.driver("Path('invoked').touch()")
        script = self.path.read_bytes()
        self.cli("build", self.main, *self.plugin, "-o", self.path, status=1)
        self.cli("build", *self.plugin, *self.plugin, self.main, status=2)
        self.cli("verify", *self.plugin, self.main, status=2)
        self.cli("build", self.main, "-o", self.exe)
        self.assertFalse((self.root / "invoked").exists())
        self.assertEqual(self.path.read_bytes(), script)

    def test_gordan_llvm_instrumentation_for_output_and_execution(self):
        self.cli("build", ROOT / "examples/backends/calls.gd", "-o", self.path)
        self.main.write_text("fn f(n: i64) -> i64 { return n + 1; } fn main() { println(f(f(40))); }")
        self.cli("build", *self.plugin, "--emit-llvm", self.main, "-o", "profile.ll")
        if not (os.environ.get("GORDAN_CLANG") or shutil.which("clang-19") or shutil.which("clang")):
            self.skipTest("requires Clang to execute instrumented output")
        self.cli("link", "profile.ll", "-o", self.exe)
        self.cli("build", *self.plugin, "--backend", "llvm", self.main, "-o", "single")
        for binary in (self.exe, self.root / "single"):
            run = subprocess.run([binary], capture_output=True, check=True, timeout=5)
            self.assertEqual((run.stdout, run.stderr), (b"42\n", b"3\n"))
