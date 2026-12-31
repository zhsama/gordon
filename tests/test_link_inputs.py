"""Link explicit local inputs through the installed CLI and the saved-unit driver."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from gordan.targets import ASSEMBLY, host_driver
from gordan.toolchain import find_zig


BIN = Path(__file__).resolve().parents[1] / "bin"
CLI = BIN / "gordan"
CC = shutil.which("cc")
AR = shutil.which("ar")
DECL = 'extern "C" fn host(x: i64) -> i64;\n'
MAIN = DECL + "fn main() { println(host(40)); }\n"
HOST = "#include <stdint.h>\nint64_t host(int64_t x) { return x + 2; }\n"


@unittest.skipUnless(CLI.is_file() and (BIN / "gordanc").is_file(), "build the CLI first")
class LinkInputs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordan links, "))).resolve()
        self.source = self.root / "main.gd"
        self.source.write_text(MAIN)
        self.host = self.root / "host fn.c"
        self.host.write_text(HOST)

    def cli(self, *args, status=0, error=None, **env):
        result = subprocess.run([CLI, *args], cwd=self.root, text=True, capture_output=True, timeout=120,
                                env={**os.environ, "GORDANC": BIN / "gordanc", "GORDAN_CC": CC or "", **env})
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        if error:
            self.assertIn(error, result.stderr)
        return result.stdout

    def output(self, path, *args):
        return subprocess.check_output([self.root / path, *args], text=True, timeout=5)

    def test_header_without_entry_in_files_and_library_projects(self):
        self.source.write_text(DECL)
        self.cli("build", self.source.name, "--emit-extern-header")
        expected = (self.root / "a.h").read_text()
        self.assertIn("int64_t host(", expected)
        self.cli("new", "ffi", "--lib")
        (self.root / "ffi/src/lib.gd").write_text(DECL)
        self.cli("-C", "ffi", "build", "--emit-extern-header")
        self.assertEqual((self.root / "ffi/target/gordan/ffi.h").read_text(), expected)
        self.cli("-C", "ffi", "build", "--locked", "--emit-extern-header", "-o", "api.h")
        self.assertEqual((self.root / "ffi/api.h").read_text(), expected)
        self.cli("-C", "ffi", "build", "--link", self.host, status=1, error="binary package")
        self.cli("-C", "ffi", "clean")
        self.assertFalse((self.root / "ffi/target/gordan/ffi.h").exists())
        self.assertEqual((self.root / "ffi/api.h").read_text(), expected)

    @unittest.skipUnless(host_driver("llvm") or find_zig(), "requires Clang or Zig")
    def test_auto_llvm_run_arguments_and_saved_ir_without_frontend(self):
        self.source.write_text(DECL + "fn main() { println(host(40)); println(arg(1)); }")
        self.cli("build", self.source.name, "--emit-extern-header", "-o", "host api.h")
        self.host.write_text('#include "host api.h"\n' + HOST)
        run = self.cli("run", self.source.name, "--link", self.host.name, "--", "--link", "missing.o")
        self.assertEqual(run, "42\n--link\n")
        self.cli("build", self.source.name, "--backend=auto", "--link", self.host, "-o", "app")
        self.cli("build", self.source.name, "--emit-llvm")
        self.cli("link", "a.ll", f"--link={self.host.name}", "-o", "saved", GORDANC="missing")
        for path in ("app", "saved"):
            self.assertEqual(self.output(path, "linked"), "42\nlinked\n")

    def test_link_uses_llvm_even_with_a_warm_native_cache_or_cross_target(self):
        self.cli("init", "--name", "demo")
        self.cli("build")
        native = self.root / "target/gordan/demo"
        original = native.read_bytes()
        driver = self.root / "driver"
        driver.write_text(f"""#!{sys.executable}
from pathlib import Path
import sys
assert any(Path(arg).suffix == ".ll" for arg in sys.argv)
assert sys.argv.index({str(self.host)!r}) < sys.argv.index("-lm")
sys.exit(19)
""")
        driver.chmod(0o755)
        for flags in ((), ("--backend=auto", "--target=aarch64-linux")):
            self.cli("build", "--locked", "--link", self.host.name, *flags, status=19,
                     GORDAN_CLANG=driver, GORDAN_ZIG=driver)
        self.assertEqual(native.read_bytes(), original)

    def test_native_targets_send_the_emitted_assembly_and_runtime_to_the_driver(self):
        driver = self.root / "driver"
        driver.write_text(f"""#!{sys.executable}
from pathlib import Path
import shutil, sys
unit, = [Path(arg) for arg in sys.argv if arg.endswith(".s")]
assert any(Path(arg).name == "llvm.c" for arg in sys.argv)
assert {str(self.host)!r} in sys.argv
shutil.copyfile(unit, "received")
sys.exit(19)
""")
        driver.chmod(0o755)
        for target, plan in ASSEMBLY.items():
            with self.subTest(target=target):
                self.cli("build", self.source.name, plan.emit, "-o", "expected.s")
                self.cli("build", self.source.name, "--backend=native", "--target", target,
                         "--link", self.host, GORDAN_ZIG=driver, GORDAN_CC=driver,
                         GORDAN_ANDROID_CLANG=driver, GORDAN_CLANG="missing", status=19)
                self.assertEqual((self.root / "received").read_bytes(), (self.root / "expected.s").read_bytes())

    @unittest.skipUnless(CC, "requires cc")
    def test_native_host_and_saved_assembly_link_with_cc_only_for_explicit_inputs(self):
        opts = ("--backend=native", "--link", self.host.name)
        self.cli("build", self.source.name, *opts, "--stats", "--scalar", GORDAN_ZIG="missing")
        self.assertEqual(self.output("a.out"), "42\n")
        self.cli("build", self.source.name, "--emit-x86_64", "-o", "saved.s")
        self.cli("link", "saved.s", "--link", self.host.name, "-o", "saved",
                 GORDANC="missing", GORDAN_ZIG="missing")
        self.assertEqual(self.output("saved"), "42\n")
        # The old, no-input command still targets musl, even on a host with cc.
        self.cli("link", "saved.s", GORDANC="missing", GORDAN_ZIG="missing", status=1,
                 error="GORDAN_ZIG")

    @unittest.skipUnless(CC and AR, "requires cc and ar")
    def test_ordered_objects_and_repeated_archives_with_c_and_relink(self):
        # The last archive needs a second pass over the first one to resolve step5.
        for i, name in enumerate(("start.o", "second.obj", "third.o", "fourth.o", "fifth.o"), 1):
            body = f"return step{i + 1}(x);" if i < 5 else "return x + 2;"
            source = (f"#include <stdint.h>\nint64_t step{i + 1}(int64_t);\n"
                      f"int64_t step{i}(int64_t x) {{ {body} }}")
            subprocess.run([CC, "-x", "c", "-c", "-", "-o", self.root / name],
                           input=source, text=True, check=True, timeout=10)
        subprocess.run([AR, "rcs", "first.a", "third.o", "fifth.o"], cwd=self.root, check=True)
        subprocess.run([AR, "rcs", "last.lib", "fourth.o"], cwd=self.root, check=True)
        self.host.write_text("#include <stdint.h>\nint64_t step1(int64_t);\n"
                             "int64_t host(int64_t x) { return step1(x); }")
        inputs = ("--link", self.host.name, "--link=start.o", "--link", "second.obj",
                  "--link", "first.a", "--link", "last.lib", "--link", "first.a")
        self.cli("build", self.source.name, *inputs, "--backend", "c")
        self.assertEqual(self.output("a.out"), "42\n")
        self.cli("build", self.source.name, "--emit-c")
        self.cli("link", "a.c", *inputs, "-o", "saved", GORDANC="missing")
        self.assertEqual(self.output("saved"), "42\n")

    @unittest.skipUnless(CC, "requires cc")
    def test_project_relinks_after_header_edit_and_dev_does_not_retain_inputs(self):
        self.cli("init", "--name", "demo")
        self.cli("build")
        direct = self.root / "target/gordan/demo"
        original = direct.read_bytes()
        (self.root / "src/main.gd").write_text(MAIN)
        self.host.write_text('#include "offset.h"\n' + HOST.replace("+ 2", "+ OFFSET"))
        header = self.root / "offset.h"
        header.write_text("#define OFFSET 2\n")
        flags = ("--backend=native", "--link", self.host.name)
        self.assertEqual(self.cli("run", *flags), "42\n")
        header.write_text("#define OFFSET 3\n")
        self.assertEqual(self.cli("run", "--locked", *flags), "43\n")
        self.assertEqual(direct.read_bytes(), original)
        self.assertEqual(self.output("target/gordan/demo.native"), "43\n")
        self.cli("dev", "-c", 'build --backend=c --link "host fn.c" -o out',
                 "-c", "build --backend=c -o out", status=1)
        self.assertEqual(self.output("out"), "43\n")
        self.cli("install", "--locked", "--root", "local", *flags)
        self.assertEqual(self.output("local/bin/demo"), "43\n")

    @unittest.skipUnless(CC, "requires cc")
    def test_workspace_inputs_resolve_after_chdir_before_entering_members(self):
        folder = self.root / "my workspace"
        self.cli("new", "my workspace/app")
        self.cli("new", "my workspace/lib", "--lib")
        (folder / "gordan.toml").write_text('[workspace]\nmembers = ["lib", "app"]\n')
        (folder / self.host.name).write_text(HOST)
        (folder / "app" / self.host.name).write_text("#error wrong host\n")
        (folder / "app/src/main.gd").write_text(MAIN)
        (folder / "lib/src/lib.gd").write_text(DECL + """
            extern "C" fn test_foreign(x: i64) -> i64;
            fn bench_call() { assert(host(2) == 4); }
        """)
        (folder / "lib/tests/smoke.gd").write_text("""
            fn test_first() { assert(host(40) == 42); }
            fn test_second() { assert(host(0) == 2); }
        """)
        here = ("-C", folder.name)
        flags = ("--link", self.host.name, "--backend=c")
        self.cli(*here, "build", "--package=lib", *flags, status=1, error="binary package")
        self.cli(*here, "build", "--workspace", *flags)
        self.assertEqual(self.output(folder / "app/target/gordan/app.c-bin"), "42\n")
        self.cli(*here, "build", "--package=app", *flags, "-o", "out")
        self.assertEqual(self.output(folder / "app/out"), "42\n")
        self.assertIn("2 passed", self.cli(*here, "test", "--workspace", *flags))
        native = ("--link", self.host.name, "--backend=native")
        self.assertIn("2 passed", self.cli(*here, "test", "--workspace", *native))
        self.assertIn("1 passed", self.cli(*here, "bench", "--package=lib", "--iterations=1", *native))

    def test_incompatible_modes_do_not_invoke_a_tool(self):
        for args in (("build", "--backend=native", "--target=i686-linux"), ("build", "--emit-c"),
                     ("build", "--backend=native", "--debug"), ("build", "--backend=native", "--avx2"),
                     ("build", "--backend=native", "--sse2"), ("build", "--debug"),
                     ("build", "--emit-extern-header"), ("build", "--backend-plugin", "missing"),
                     ("build", "--lib"), ("build", "--dump-ir"), ("build", "--scalar"),
                     ("test", "--list"), ("bench", "--list"), ("run", "-g"),
                     ("run", "--backend=native", "--target=wasm32-wasi"),
                     ("link", "input.s", "--target=armv7-linux"), ("check", "main.gd"), ("verify", "main.gd"),
                     ("replay", "proof"), ("export", "--function", "host", "-o", "lib")):
            with self.subTest(args=args):
                self.cli(*args, "--link", self.host, status=2, GORDANC="missing")
        for flags in (("--backend-plugin", "missing"), ("--entry", "main"), ("--emit-llvm",),
                      ("--backend=c",), ("--lib",), ("--target=x86_64-linux",)):
            with self.subTest(flags=flags):
                self.cli("build", self.source.name, "--emit-extern-header", *flags, status=2)

    def test_only_explicit_regular_files_and_distinct_destinations(self):
        for name in ("-dangerous.o", "@args.c", "lib.so", "main.C"):
            (self.root / name).touch()
        for path in ("-dangerous.o", "@args.c", "lib.so", "main.C", "https://site/file.c", "", "-lm"):
            with self.subTest(path=path):
                self.cli("build", self.source.name, f"--link={path}", status=2, error="--link")
        (self.root / "dir.o").mkdir()
        (self.root / "alias.c").symlink_to(self.host)
        os.mkfifo(self.root / "pipe.o")
        for path in ("dir.o", "alias.c", "missing.o", "pipe.o"):
            with self.subTest(path=path):
                self.cli("build", self.source.name, "--link", path, status=1, error="regular file")
        self.cli("build", self.source.name, "--emit-c")
        for args in (("build", self.source.name, "--backend=c"), ("link", "a.c")):
            with self.subTest(args=args):
                self.cli(*args, "--link", self.host, "-o", f"dir.o/../{self.host.name}",
                         status=1, error="overwrite a --link input")
                self.assertEqual(self.host.read_text(), HOST)
        (self.root / "hard").hardlink_to(self.host)
        self.cli("build", self.source.name, "--link", self.host, "-o", "hard", status=1, error="alias")
        self.assertEqual(self.host.read_text(), HOST)

    @unittest.skipUnless(CC, "requires cc")
    def test_link_input_change_during_compilation_preserves_previous_output(self):
        driver = self.root / "driver"
        driver.write_text(f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
subprocess.run([{CC!r}, *sys.argv[1:]], check=True)
Path({str(self.host)!r}).write_text("// changed")
""")
        driver.chmod(0o755)
        output = self.root / "out"
        output.write_bytes(b"prior")
        self.cli("build", self.source.name, "--link", self.host, "--backend=c", "-o", output,
                 status=1, error="--link input changed", GORDAN_CC=driver)
        self.assertEqual(self.host.read_text(), "// changed")
        self.assertEqual(output.read_bytes(), b"prior")
