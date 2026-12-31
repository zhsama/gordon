"""Exercise worker selection, project caches and linking of saved translation units."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from gordan.binary import check_format
from gordan.targets import ASSEMBLY, DIRECT, HOST, NATIVE, WASI, host_driver
from gordan.toolchain import find_zig

BIN = Path(__file__).resolve().parents[1] / "bin"
CLI = BIN / "gordan"
COMPILER = BIN / "gordanc"
PROGRAM = """
fn answer(n: i64) -> i64 {
    let a = vec(n);
    for i in 0..n { a[i] = i * 3 + 2; }
    return a[0] + a[n - 1];
}
fn main() { println(answer(65537)); if argc() > 1 { println(arg(1)); } }
fn test_first() { assert(answer(65537) == 196612); }
fn test_second() { assert(answer(3) == 10); }
fn bench_loop() { assert(answer(65537) == 196612); }
"""


@unittest.skipUnless(CLI.is_file() and COMPILER.is_file(), "build the CLI first")
class WorkersCLI(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordan workers "))).resolve()
        (self.root / "main.gd").write_text(PROGRAM)
        (self.root / "plain.gd").write_text("fn main() {}")

    def cli(self, *args, status=0, **env):
        result = subprocess.run([CLI, *args], cwd=self.root, text=True, capture_output=True, timeout=120,
                                env={**os.environ, "GORDANC": COMPILER, **env})
        self.assertEqual(result.returncode, status, (args, result.stdout, result.stderr))
        self.assertNotIn("Traceback", result.stderr)
        return result

    def link_args(self, *args, **env):
        # Stop before producing a binary so the target driver need not be installed.
        driver = self.root / "driver"
        driver.write_text(f"#!{sys.executable}\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\nsys.exit(19)\n")
        driver.chmod(0o755)
        result = self.cli(*args, status=19, GORDAN_CC=driver, GORDAN_CLANG=driver, GORDAN_ZIG=driver,
                          GORDAN_ANDROID_CLANG=driver, **env)
        return [Path(word).name for word in json.loads(result.stdout)]

    def test_invalid_counts_and_modes_are_rejected_before_compilation(self):
        for count in ("", "0", "65", "+2", "-1", "1_0", "２", " 2", "2 ", "9" * 5000):
            with self.subTest(count=count[:8]):
                result = self.cli("build", "main.gd", "--workers", count, status=2, GORDANC="missing")
                self.assertIn("--workers", result.stderr)
        for args in (("build", "main.gd", "--workers=1"), ("build", "main.gd", "--scalar"),
                     ("run", "main.gd", "-g"), ("check", "main.gd"), ("test", "--list"), ("bench", "--list"),
                     ("build", "--lib"), ("build", "--dump-ir"), ("build", "--emit-extern-header"),
                     ("build", "--backend-plugin", "missing")):
            with self.subTest(args=args):
                result = self.cli(*args, "--workers", "1", status=2, GORDANC="missing")
                self.assertIn("--workers", result.stderr)
        for flag, value in (("--backend-plugin", "missing"), ("--scalar", "--emit-c"),
                            ("--avx2", "--backend=llvm"), ("--sse2", "--emit-x86_64")):
            with self.subTest(flag=flag):
                result = self.cli("build", "main.gd", "--stats", flag, value, status=2, GORDANC="missing")
                self.assertIn(flag, result.stderr)
        self.assertFalse((self.root / "a.out").exists())

    def test_stats_report_direct_plans_and_wasi_stays_serial(self):
        output = self.root / "output"
        for target in DIRECT:
            with self.subTest(target=target):
                result = self.cli("build", "main.gd", "--target", target, "--workers", "2", "--stats", "-o", output)
                check_format(output, target)
                self.assertIn(f"parallel_loops={int(target != WASI)} ", result.stderr)
        header = self.cli("build", "main.gd", "--emit-extern-header", "--stats")
        self.assertIn("parallel_loops=0 ", header.stderr)

    @unittest.skipUnless(HOST == NATIVE, "requires direct x86_64-linux output")
    def test_explicit_files_native_stats_and_program_arguments(self):
        self.cli("build", "main.gd", "-o", "default")
        self.cli("build", "main.gd", "--workers", "1")
        self.assertEqual((self.root / "default").read_bytes(), (self.root / "a.out").read_bytes())
        build = self.cli("build", "main.gd", "--workers=64", "--stats", "--backend=native")
        self.assertIn("parallel_loops=1", build.stderr)
        run = self.cli("run", "--workers", "2", "main.gd", "--", "--workers", "0")
        self.assertEqual(run.stdout, "196612\n--workers\n")

    @unittest.skipUnless(HOST == NATIVE, "requires direct x86_64-linux output")
    def test_dev_cache_separates_counts_and_does_not_retain_flags(self):
        self.cli("init", "--name=demo")
        (self.root / "src/main.gd").write_text(PROGRAM)
        wrapper = self.root / "record"
        wrapper.write_text(f"""#!{sys.executable}
import json, os, sys
with open("calls", "a") as log:
    print(json.dumps(sys.argv[1:]), file=log)
os.execv({str(COMPILER)!r}, sys.argv)
""")
        wrapper.chmod(0o755)
        self.cli("dev", "-c", "build", "-c", "run --workers 2", "-c", "build --workers=002 --locked",
                 "-c", "build --stats --workers 2", "-c", "run --workers 2", "-c", "build --workers 4",
                 "-c", "run", "-c", "build --workers 1 -o custom", GORDANC=wrapper)
        calls = [json.loads(line) for line in (self.root / "calls").read_text().splitlines()]
        counts = [args[args.index("--workers") + 1] if "--workers" in args else None for args in calls]
        self.assertEqual(counts, [None, "2", "2", "4", None, "1"])
        self.assertIn("--stats", calls[2])
        self.assertEqual((self.root / "custom").read_bytes(), (self.root / "target/gordan/demo").read_bytes())

    @unittest.skipUnless(HOST == NATIVE, "requires direct x86_64-linux output")
    def test_workspace_batches_and_individual_entries_rebuild_with_workers(self):
        self.cli("new", "app")
        self.cli("new", "lib", "--lib")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers = ["lib", "app"]\n')
        (self.root / "app/src/main.gd").write_text(PROGRAM)
        for args, image in ((("build", "--workspace"), "app"),
                            (("test", "--package=app"), "test.suite.0"),
                            (("test", "--package=app", "--no-batch"), "test.test_first"),
                            (("bench", "--workspace", "--iterations=1"), "bench.bench_loop")):
            with self.subTest(args=args):
                path = self.root / "app/target/gordan" / image
                self.cli(*args)
                serial = path.read_bytes()
                self.cli(*args, "--workers", "2")
                self.assertNotEqual(path.read_bytes(), serial)
        self.cli("build", "--package", "app", "--workers", "2", "-o", "custom")
        self.assertTrue((self.root / "app/custom").is_file())
        result = self.cli("build", "--package=lib", "--workers", "2", status=1)
        self.assertIn("binary package", result.stderr)

    @unittest.skipUnless(HOST == NATIVE and (host_driver("asm") or find_zig()), "requires an x86_64-linux driver")
    def test_package_c_inputs_and_explicit_links_use_the_actual_backend(self):
        self.cli("init", "--name=demo")
        (self.root / "src/main.gd").write_text(PROGRAM)
        (self.root / "tests").mkdir()
        (self.root / "tests/link.gd").write_text('extern "C" fn extra() -> i64;\n'
                                                 "fn test_link() { assert(extra() == answer(3)); }\n")
        (self.root / "extra.c").write_text("#include <stdint.h>\nint64_t extra(void) { return 10; }\n")
        with (self.root / "gordan.toml").open("a") as manifest:
            manifest.write('\n[native]\nsources = ["extra.c"]\n')
        flags = ("--workers", "2", "--backend=native")
        result = self.cli("build", *flags, "--stats")
        self.assertIn("parallel_loops=1 ", result.stderr)
        self.assertEqual(self.cli("run", *flags, "--locked").stdout, "196612\n")
        self.assertIn("3 passed", self.cli("test", *flags).stdout)
        self.assertIn("1 passed", self.cli("bench", *flags, "--iterations=1").stdout)
        self.cli("build", "--workers", "2", "--emit-x86_64", "-o", "out.s")
        self.cli("link", "out.s", "--link", "extra.c", "-o", "saved", GORDANC="missing")
        self.cli("build", "main.gd", *flags, "--link", "extra.c", "-o", "explicit")
        image = (self.root / "target/gordan/demo.native").read_bytes()
        for name in ("explicit", "saved"):
            self.assertEqual((self.root / name).read_bytes(), image)
        for args in (("--target=aarch64-linux",), ("main.gd", "--link", "extra.c")):
            linked = self.link_args("build", "--workers", "2", "--stats", *args)
            self.assertIn("main.ll", linked)
            self.assertIn("parallel.c", linked)
            self.assertIn("extra.c", linked)

    def test_assembly_links_the_scheduler_in_place_of_the_base_runtime(self):
        units = {}
        for target, plan in ASSEMBLY.items():
            with self.subTest(target=target):
                if plan not in units:
                    unit = self.root / ("saved" + plan.extension)
                    result = self.cli("build", "main.gd", "--workers", "2", plan.emit, "--stats", "-o", unit)
                    self.assertIn("parallel_loops=1 ", result.stderr)
                    units[plan] = unit
                args = self.link_args("link", units[plan], "--target", target, GORDANC="missing")
                self.assertEqual(args.count("schedule.c"), 1)
                self.assertNotIn("llvm.c", args)
                self.assertNotIn("parallel.c", args)
                self.assertEqual("-pthread" in args, not target.endswith(("-android", "-windows")))
        (self.root / "extra.c").touch()
        for source, count, parallel in (("main.gd", "1", False), ("main.gd", "2", True), ("plain.gd", "2", False)):
            args = self.link_args("build", source, "--workers", count, "--target=x86_64-linux",
                                  "--backend=native", "--link", "extra.c")
            self.assertEqual("schedule.c" in args, parallel)
            self.assertEqual("llvm.c" in args, not parallel)
            self.assertEqual("-pthread" in args, parallel)

    def test_link_uses_only_the_matching_leading_marker_and_the_target_abi(self):
        for backend, suffix in (("c", "c"), ("llvm", "ll")):
            unit = self.root / ("saved." + suffix)
            result = self.cli("build", "main.gd", "--workers", "2", "--emit-" + backend, "--stats", "-o", unit)
            self.assertIn("parallel_loops=1 ", result.stderr)
            direct = self.link_args("build", "main.gd", "--backend", backend, "--workers", "2",
                                    "--target=x86_64-linux")
            self.assertIn("-pthread", direct)
            self.assertEqual(direct.count("parallel.c"), int(backend == "llvm"))
            for target in ("x86_64-linux", "aarch64-macos", "x86_64-freebsd", "aarch64-linux-android",
                           "x86_64-windows", "wasm32-wasi"):
                with self.subTest(target=target, backend=backend):
                    args = self.link_args("link", unit, "--target", target, GORDANC="missing")
                    self.assertEqual("-pthread" in args, target.endswith(("-linux", "-macos", "-freebsd")))
                    self.assertEqual(args.count("parallel.c"), int(backend == "llvm"))
            unit.write_bytes(b"\n" + unit.read_bytes())
            args = self.link_args("link", unit, "--target=x86_64-linux", GORDANC="missing")
            self.assertNotIn("-pthread", args)
            self.assertNotIn("parallel.c", args)
            for source, count in (("main.gd", "1"), ("plain.gd", "2")):
                args = self.link_args("build", source, "--backend", backend, "--workers", count)
                self.assertNotIn("-pthread", args)
                self.assertNotIn("parallel.c", args)

    def test_host_one_pass_and_saved_units_match_without_reinvoking_gordanc(self):
        for backend, suffix in (("c", "c"), ("llvm", "ll")):
            with self.subTest(backend=backend):
                if not host_driver(backend) and not find_zig():
                    self.skipTest(f"no {backend} driver available")
                result = self.cli("build", "main.gd", "--workers", "2", "--stats", "--backend", backend,
                                  "-o", "direct")
                self.assertIn("parallel_loops=1 ", result.stderr)
                unit = "saved." + suffix
                self.cli("build", "main.gd", "--workers", "2", "--emit-" + backend, "-o", unit)
                self.cli("link", unit, "-o", "linked", GORDANC="missing")
                self.assertEqual((self.root / "direct").read_bytes(), (self.root / "linked").read_bytes())
                for image in ("direct", "linked"):
                    output = subprocess.check_output([self.root / image, "arg"], text=True, timeout=10)
                    self.assertEqual(output, "196612\narg\n")


if __name__ == "__main__":
    unittest.main()
