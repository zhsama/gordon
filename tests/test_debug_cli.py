"""Exercise opt-in Linux debug builds through the installed CLI and dev session."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / "bin"
CLI = BIN / "gordon"
CC = Path(os.environ.get("GORDONC", BIN / "gordonc")).resolve()


@unittest.skipUnless(CLI.is_file() and CC.is_file(), "build the Linux toolchain first")
class DebugCLI(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon debug "))).resolve()
        self.source = self.root / "main.gd"
        self.source.write_text("fn main() { println(arg(1)); }\n")

    def cli(self, *args, cwd=None, status=0, compiler=CC):
        env = dict(os.environ, GORDONC=str(compiler), GORDON_ZIG="missing")
        result = subprocess.run([CLI, *args], cwd=cwd or self.root, capture_output=True, env=env, timeout=15)
        self.assertEqual(result.returncode, status, (args, result.stderr))
        self.assertNotIn(b"Traceback", result.stderr)
        return result

    def test_relative_inputs_and_optimization_flags(self):
        self.cli("build", "main.gd", "-g", "--scalar", "--sse2")
        binary = self.root / "a.out"
        self.assertIn(os.fsencode(self.source), binary.read_bytes())
        self.assertEqual(subprocess.check_output([binary, "ok"], timeout=5), b"ok\n")
        self.assertEqual(self.cli("run", "--debug", "main.gd", "--", "-g").stdout, b"-g\n")
        self.assertFalse((self.root / "target").exists())

    def test_native_targets_and_cross_runner_receive_debug_images(self):
        with patch.object(sys, "path", [str(BIN.parent / "tools"), *sys.path]):
            from gordon.binary import check_format

        for cpu in ("x86_64", "aarch64", "riscv32", "riscv64", "loongarch64", "powerpc64le", "s390x", "i686", "armv7"):
            target = cpu + "-linux"
            output = self.root / target
            with self.subTest(target=target):
                self.cli("build", "--debug", "--target", target, "--backend=native", "main.gd", "-o", output)
                check_format(output, target)
                self.assertIn(os.fsencode(self.source), output.read_bytes())
        probe = "from pathlib import Path; import sys; sys.stdout.buffer.write(Path(sys.argv[1]).read_bytes())"
        run = self.cli("run", "main.gd", "-g", "--target=armv7-linux", "--backend=auto",
                       "--runner", sys.executable, "--runner-arg=-c", "--runner-arg=" + probe)
        self.assertEqual(run.stdout, (self.root / "armv7-linux").read_bytes())

    def test_dev_and_project_cache_switch_both_ways(self):
        self.cli("init", "--name", "demo")
        main = self.root / "src/main.gd"
        main.write_bytes(self.source.read_bytes())
        binary = self.root / "target/gordon/demo"
        self.cli("build")
        normal = binary.read_bytes()
        self.assertNotIn(os.fsencode(main), normal)
        self.cli("build", "--debug", "--locked")
        self.assertIn(os.fsencode(main), binary.read_bytes())
        with binary.open("rb") as current:
            result = self.cli("dev", "-c", "run -g --locked -- foo", "-c", "build --debug --backend native")
            self.assertIn(b"foo\n", result.stdout)
            self.assertTrue(os.path.samestat(os.fstat(current.fileno()), binary.stat()))
        result = self.cli("dev", "-c", "run --debug -- bar", "-c", "run -- --debug")
        self.assertEqual(result.stdout, b"bar\n--debug\n")
        self.assertEqual(binary.read_bytes(), normal)
        self.cli("build", "--debug", "-o", "custom")
        self.assertIn(os.fsencode(main), (self.root / "custom").read_bytes())
        self.assertEqual(binary.read_bytes(), normal)

    def test_moving_cached_project_or_renaming_source_updates_debug_paths(self):
        self.cli("new", "app")
        app = self.root / "app"
        extra = app / "src/extra.gd"
        extra.write_text("fn answer() -> i64 { return 42; }\n")
        (app / "src/main.gd").write_text("fn main() { println(answer()); }\n")
        self.cli("build", "--debug", cwd=app)
        moved = app.rename(self.root / "moved")
        self.cli("run", "--debug", "--locked", cwd=moved)
        binary = moved / "target/gordon/app"
        self.assertNotIn(os.fsencode(extra), binary.read_bytes())
        old = moved / "src/extra.gd"
        self.assertIn(os.fsencode(old), binary.read_bytes())
        new = old.rename(old.with_name("renamed.gd"))
        self.cli("build", "--debug", "--locked", cwd=moved)
        self.assertIn(os.fsencode(new), binary.read_bytes())
        self.assertNotIn(os.fsencode(old), binary.read_bytes())

    def test_incompatible_options_fail_before_compilation(self):
        for flags in (("--backend=c",), ("--backend=llvm",), ("--target=x86_64-linux-musl", "--backend=native"),
                      ("--target=aarch64-unknown-linux-gnu",), ("--target=arm-linux-musleabihf",),
                      ("--target=wasm32-wasi",), ("--target=x86_64-windows",), ("--target=aarch64-apple-darwin",),
                      ("--lib",), ("--dump-ir",), ("--emit-c",), ("--emit-llvm",), ("--emit-arm64",),
                      ("--backend-plugin", "absent")):
            with self.subTest(flags=flags):
                error = self.cli("build", "main.gd", "--debug", *flags, status=2, compiler="missing")
                self.assertIn(b"--debug", error.stderr)
        for args in (("run", "main.gd", "-g", "--target=x86_64-macos"),
                     ("dev", "-c", "run --debug --backend c main.gd"), ("check", "main.gd", "--debug")):
            with self.subTest(args=args):
                error = self.cli(*args, status=2, compiler="missing")
                self.assertIn(b"--debug", error.stderr)
        self.assertFalse((self.root / "a.out").exists())
        self.cli("new", "lib", "--lib")
        error = self.cli("build", "--debug", cwd=self.root / "lib", status=1, compiler="missing")
        self.assertIn(b"binary package", error.stderr)


if __name__ == "__main__":
    unittest.main()
