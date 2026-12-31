"""Exercise an installed launcher through a relative symlink and a private PATH."""

import os
from pathlib import Path
import resource
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"
PROBE = r"""printf '%s\0' "$GORDONC" "$MARKER" "$@"
exit 23
"""


class LauncherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon launcher ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bin = self.root / "install/bin"
        self.bin.mkdir(parents=True)
        shutil.copy(BIN / "gordon", self.bin)
        self.command = self.root / "alias"
        self.command.symlink_to("install/bin/gordon")

    def invoke(self, *args, status=0, input=None, **env):
        result = subprocess.run([self.command, *args], cwd=self.root, env=env,
                                input=input, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def probe(self, *args, **env):
        result = self.invoke(*args, status=23, **env)
        return os.fsdecode(result.stdout).split("\0")

    @unittest.skipUnless(shutil.which("readelf"), "readelf unavailable")
    def test_no_runtime_linker_or_shared_libraries(self):
        headers = subprocess.check_output(["readelf", "-Wld", self.command], text=True)
        self.assertNotIn("INTERP", headers)
        self.assertNotIn("(NEEDED)", headers)

    def test_build_and_check_find_adjacent_compiler_without_python(self):
        shutil.copy(BIN / "gordonc", self.bin)
        (self.root / "my file.gd").write_text("fn main() { println(42); }")
        self.invoke("check", "my file.gd", PATH="missing")
        self.invoke("build", "my file.gd", "-o", "out", PATH="missing")
        self.assertEqual(subprocess.check_output([self.root / "out"]), b"42\n")

    def test_directory_option_keeps_the_python_free_route_and_program_arguments(self):
        shutil.copy(BIN / "gordonc", self.bin)
        work = self.root / "项目" / "nested dir"
        work.mkdir(parents=True)
        (work / "one.gd").write_text('fn main() { println(arg(1)); }')
        flags = ("-C", "项目", "-C", work.name)
        self.invoke(*flags, "check", "one.gd", PATH="missing")
        self.invoke(*flags, "build", "one.gd", "-o", "app", PATH="missing")
        self.assertEqual(subprocess.check_output([work / "app", "ok"]), b"ok\n")
        result = self.invoke(*flags, "run", "one.gd", "--", "-C", PATH="missing")
        self.assertEqual(result.stdout, b"-C\n")

    def test_selected_builds_match_python_without_needing_it_on_path(self):
        shutil.copy(BIN / "gordonc", self.bin)
        source = self.root / "my file.gd"
        source.write_text("fn main() { println(42); }")
        (self.root / "sub dir").mkdir()
        for output, args in (
            ("a.out", [source.name, "--target=x86_64-linux"]),
            ("native", ["--backend", "native", "-o=native", source.name]),
            ("auto", ["-o", self.root / "auto", source, "--backend=auto"]),
            ("sub dir/app", ["--target", "x86_64-linux", source.name, "--backend=native", "-o", "sub dir/app"]),
            ("a.ll", ["--emit-llvm", source.name]),
            ("auto-native", ["--backend", "auto", "-o=auto-native", source.name, "--target=x86_64-linux"]),
            ("out.c", [source, "-o", "out.c", "--emit-c"]),
            ("a.s", [source.name, "--emit-arm64"]),
            ("a.riscv64.s", [source.name, "--emit-riscv64"]),
            ("a.x86_64.s", [source.name, "--emit-x86_64"]),
            ("a.x86_64-macos.s", [source.name, "--emit-x86_64-macos"]),
            ("a.x86_64-windows.s", [source.name, "--emit-x86_64-windows"]),
            ("a.arm64-macos.s", [source.name, "--emit-arm64-macos"]),
            ("a.arm64-windows.s", [source.name, "--emit-arm64-windows"]),
            ("a.aarch64-linux", [source.name, "--target=aarch64-linux", "--backend", "native"]),
            ("a.riscv64-linux", ["--target", "riscv64-linux", source.name, "--backend=native"]),
            ("a.loongarch64-linux", ["--target", "loongarch64-linux", source.name]),
            ("a.powerpc64le-linux", ["--target", "powerpc64le-linux", source.name]),
            ("a.s390x-linux", ["--target=s390x-linux", source.name]),
            ("a.i686-linux", ["--target=i686-linux", source.name]),
            ("a.armv7-linux", ["--target=armv7-linux", source.name]),
            ("a.riscv32-linux", ["--target=riscv32-linux", source.name]),
            ("sub dir/loong", ["--backend", "native", source.name, "--target=loongarch64-linux",
                               "-o", "sub dir/loong"]),
            ("a.x86_64-windows.exe", [source.name, "--target=x86_64-windows"]),
            ("a.aarch64-windows.exe", ["--target", "aarch64-windows", source.name, "--backend=native"]),
            ("a.x86_64-windows.exe", ["--target=x86_64-windows-gnu", "--backend=auto", source.name]),
            ("a.aarch64-windows.exe", [source.name, "--target", "aarch64-pc-windows-gnu"]),
            ("sub dir/app.exe", ["--backend", "native", source.name, "--target=x86_64-pc-windows-gnullvm",
                                 "-o=sub dir/app.exe"]),
            ("no-extension", ["--target=aarch64-pc-windows-gnullvm", "-o", "no-extension", source.name]),
            ("a.x86_64-macos", [source.name, "--target=x86_64-macos"]),
            ("a.aarch64-macos", ["--target", "aarch64-macos", source.name, "--backend=native"]),
            ("a.aarch64-macos", [source.name, "--target=aarch64-apple-darwin", "--backend=auto"]),
            ("sub dir/mac.bin", ["--backend", "native", source.name, "--target=x86_64-apple-darwin",
                                 "-o=sub dir/mac.bin"]),
            ("a.wasm32-wasip1.wasm", ["--target", "wasm32-wasip1", source.name, "--backend=native"]),
            ("a.wasm", [source.name, "--target=wasm32-wasi", "--backend", "native", "-o=a.wasm"]),
            ("from-auto", [source.name, "--target=wasm32-wasip1", "-o", "from-auto"]),
            ("arm-auto", [source.name, "--target=aarch64-linux", "--backend=auto", "-o", "arm-auto"]),
        ):
            with self.subTest(args=args):
                path = self.root / output
                self.invoke("build", *args, PATH="")
                actual = path.read_bytes(), path.stat().st_mode
                path.unlink()
                subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", "build", *args],
                               cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=10)
                self.assertEqual(actual, (path.read_bytes(), path.stat().st_mode))
                path.unlink()

    def test_direct_build_rejects_a_non_executable_like_the_python_cli(self):
        compiler = self.bin / "gordonc"
        compiler.write_text('#!/bin/sh\necho partial > "$3"\n')
        compiler.chmod(0o755)
        (self.root / "main.gd").write_text("fn main() {}")
        for target in ("x86_64-windows", "aarch64-macos", "loongarch64-linux"):
            with self.subTest(target=target):
                args = ["build", f"--target={target}", "main.gd", "-o", "custom"]
                native = self.invoke(*args, PATH="missing", status=1)
                self.assertFalse((self.root / "custom").exists())
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": compiler}, capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))
                self.assertIn(b"executable", native.stderr)
                self.assertFalse((self.root / "custom").exists())

    def test_build_leaves_ambiguous_options_and_unsafe_paths_to_python(self):
        shutil.copy(BIN / "gordonc", self.bin)
        python = self.bin / "python3"
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        source = self.root / "main.gd"
        source.write_text("fn main() {}")
        (self.root / "other.gd").touch()
        (self.root / "link.gd").symlink_to(source)
        (self.root / "sub").mkdir()
        (self.root / "sub/file.gd").touch()
        (self.root / "alias-dir").symlink_to("sub")
        (self.root / "target/gordon").mkdir(parents=True)
        (self.root / "target/gordan").mkdir(parents=True)
        (self.root / "link").symlink_to(source)
        (self.root / "dangling").symlink_to("absent")
        (self.root / "old").write_text("keep")
        (self.root / "hard").hardlink_to(self.root / "old")

        def fallback(*args):
            with self.subTest(args=args):
                result = self.probe("build", *args, PATH=self.bin)
                self.assertEqual(result[4:], ["build", *args, ""])

        for flags in (
            ("--backend", "invalid"), ("--backend=llvm",), ("--backend=c",),
            ("--target", "aarch64-linux-gnu"), ("--target=unknown",), ("--emit-future",),
            ("--target=x86-linux-musl",), ("--target=arm-linux-musleabihf",),
            ("--target=s390x-linux-musl",), ("--target", "s390x-unknown-linux-musl"),
            ("--target=loongarch64-linux-musl",), ("--target", "loongarch64-unknown-linux-musl"),
            ("--emit-arm64-pe",), ("--emit-x86_64-pe",), ("--target=x86_64-pc-windows-msvc",),
            ("--target=aarch64-windows", "--backend=llvm"), ("--target=x86_64-windows", "--backend=c"),
            ("--emit-arm64-macho",), ("--emit-x86_64-macho",), ("--target=aarch64-apple-ios",),
            ("--target=aarch64-macos", "--backend=c"), ("--target=x86_64-macos", "--backend=llvm"),
            ("--emit-c=bad",), ("--backend=native", "--backend", "auto"),
            ("--target=x86_64-linux", "--target", "x86_64-linux"),
            ("--emit-c", "--backend=auto"), ("--emit-llvm", "--target=x86_64-linux"),
            ("--emit-c", "--emit-c"), ("--emit-arm64", "--emit-llvm"),
            ("--emit-c", "--locked"), ("--emit-c", "--entry", "main"),
            ("--emit-c", "--workspace"), ("other.gd", "link.gd", "--emit-c"),
            ("--emit-c", "-o", "one", "-o=two"), ("--emit-llvm", "-o"),
            ("--backend",), ("--target=",), ("--locked",),
        ):
            fallback(source.name, *flags)
        fallback("--backend=native")
        for output in ("main.gd", "new.gd", ".gd", "gordon.toml", "gordon.lock", "target/gordon/result",
                       "gordan.toml", "gordan.lock", "target/gordan/result",
                       "sub/../new", "alias-dir/new", "link", "dangling", "old", "hard"):
            fallback("--emit-c", source.name, "-o", output)
        for file in ("link.gd", "absent.gd", "sub/../main.gd", "alias-dir/file.gd"):
            fallback(file, "--backend=native")
        # Huge sparse file (> 16 MiB combined budget) falls back to Python without faulting pages.
        sparse = self.root / "huge_sparse.gd"
        with sparse.open("wb") as f:
            f.truncate(128 << 20)
        fallback(sparse.name, "--emit-llvm")
        sparse.unlink()
        (self.root / "hard.gd").hardlink_to(source)
        fallback(source.name, "--emit-c")
        self.assertEqual((self.root / "old").read_text(), "keep")

    def test_selected_build_only_publishes_if_inputs_and_destination_are_unchanged(self):
        source = self.root / "main.gd"
        compiler = self.root / "wrapper"
        output = self.root / "result"
        for action, message in (
            ('Path("main.gd").write_text("fn edit() {}")', b"compiler or source changed"),
            ('Path(__file__).write_text("# changed")', b"compiler or source changed"),
            ('Path("result").write_text("mine")', b"File exists"),
        ):
            with self.subTest(action=action):
                source.write_text("fn main() {}")
                compiler.write_text(f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
subprocess.run([{str(BIN / "gordonc")!r}, *sys.argv[1:]], check=True, close_fds=True)
{action}
""")
                compiler.chmod(0o755)
                result = self.invoke("build", "--emit-c", source.name, "-o", output,
                                     status=1, PATH="missing", GORDONC=compiler.name)
                self.assertIn(message, result.stderr)
                self.assertEqual(list(self.root.glob("gordon-*")), [])
                if message == b"File exists":
                    self.assertEqual(output.read_bytes(), b"mine")
                else:
                    self.assertFalse(output.exists())

    def test_run_forwards_io_and_arguments_without_python_or_project_outputs(self):
        shutil.copy(BIN / "gordonc", self.bin)
        (self.root / "my file.gd").write_text("""
            fn main() -> i64 {
                var i = 1;
                while i < argc() { println(arg(i)); i = i + 1; }
                print(read_stdin());
                eprintln("diagnostic");
                return 37;
            }
        """)
        scratch = self.root / "temporary files"
        scratch.mkdir()
        (self.root / "main").write_bytes(b"keep")
        before = set(self.root.iterdir())
        args = ["", "two words", "文件.gd", "--locked", "--", "-o", "main", "a" * 8192]
        data = b"hello\x00world\n"
        result = self.invoke("run", "my file.gd", "--", *args, input=data,
                             status=37, PATH="missing", TMPDIR=scratch.name)
        self.assertEqual(result.stdout, os.fsencode("\n".join(args) + "\n") + data)
        self.assertEqual(result.stderr, b"diagnostic\n")
        self.assertEqual((self.root / "main").read_bytes(), b"keep")
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(list(scratch.iterdir()), [])

    def test_run_uses_canonical_paths_and_preserves_the_override(self):
        source = self.root / "source/main.gd"
        source.parent.mkdir()
        source.touch()
        (self.root / "src").symlink_to(source.parent)
        compiler = self.root / "custom compiler"
        compiler.write_text('#!/bin/sh\nprintf "%s\\0" "$0"\n' + PROBE)
        compiler.chmod(0o755)
        (self.root / "override").symlink_to(compiler)
        scratch = self.root / "tmp"
        scratch.mkdir()
        actual, setting, marker, flag, output, file, tail = self.probe(
            "run", "src/main.gd", PATH="missing", GORDONC="override", MARKER="ok",
            TMPDIR="missing", TEMP=scratch)
        self.assertEqual((actual, setting, marker, flag, file, tail),
                         (str(compiler), "override", "ok", "-o", str(source), ""))
        self.assertEqual(Path(output).parent.parent, scratch)
        self.assertEqual(list(scratch.iterdir()), [])

    def test_run_rejects_unsafe_inputs_and_project_flags_before_compilation(self):
        (self.root / "main.gd").touch()
        (self.root / "link.gd").symlink_to("main.gd")
        (self.root / "dir.gd").mkdir()
        (self.root / ".gd").touch()
        os.mkfifo(self.root / "pipe.gd")
        for file in ("missing.gd", "dir.gd", ".gd", "pipe.gd", "link.gd"):
            result = self.invoke("run", file, status=1, PATH="missing")
            self.assertIn(b"unsafe path" if file == "link.gd" else b"expected a .gd file", result.stderr)
        for args in (["--locked", "main.gd"], ["main.gd", "--locked", "--", "arg"]):
            result = self.invoke("run", *args, status=1, PATH="missing")
            self.assertEqual(result.stderr, b"error: --locked requires a project\n")

    def test_run_cleans_up_on_compiler_and_exec_failures(self):
        scratch = self.root / "tmp"
        scratch.mkdir()
        compiler = self.root / "compiler"
        source = self.root / "main.gd"
        source.write_text("fn main() { unknown(); }")
        result = self.invoke("run", source.name, status=1, GORDONC=BIN / "gordonc",
                             PATH="missing", TMPDIR=scratch)
        self.assertTrue(result.stderr.startswith(os.fsencode(source) + b":1:"))
        self.assertEqual(list(scratch.iterdir()), [])
        for code, status, error in (
            ('echo partial > "$2"; exit 19', 19, b""),
            ('echo partial > "$2"; kill -TERM $$', 143, b""),
            ("exit 0", 1, b"No such file or directory"),
            ('echo partial > "$2"', 1, b"Permission denied"),
        ):
            with self.subTest(code=code):
                compiler.write_text("#!/bin/sh\n" + code + "\n")
                compiler.chmod(0o755)
                result = self.invoke("run", "main.gd", "--", status=status,
                                     GORDONC=compiler, PATH="missing", TMPDIR=scratch)
                if error:
                    self.assertIn(error, result.stderr)
                else:
                    self.assertEqual(result.stderr, b"")
                self.assertEqual(list(scratch.iterdir()), [])

    def test_run_keeps_a_private_executable_until_interrupted(self):
        shutil.copy(BIN / "gordonc", self.bin)
        source = self.root / "main.gd"
        source.write_text("fn main() { println(arg(0)); print(read_stdin()); }")
        scratch = self.root / "tmp"
        scratch.mkdir()
        env = dict(PATH="missing", TMPDIR=scratch)
        with subprocess.Popen([self.command, "run", source], cwd=self.root, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                self.assertTrue(select.select([process.stdout], [], [], 10)[0])
                output = Path(os.fsdecode(process.stdout.readline().rstrip(b"\n")))
                self.assertEqual(output.parent.parent, scratch)
                self.assertEqual(output.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(subprocess.check_output([output], input=b"ok", timeout=10),
                                 os.fsencode(output) + b"\nok")
                (output.parent / "extra").mkdir()
                (output.parent / "extra/link").symlink_to(source.parent)
                process.send_signal(signal.SIGINT)
                self.assertEqual(process.wait(timeout=10), 130)
            finally:
                process.kill()
        self.assertTrue(source.is_file())
        self.assertEqual(list(scratch.iterdir()), [])

    def test_override_preserves_native_arguments_and_environment(self):
        compiler = self.root / "custom compiler"
        compiler.write_text("#!/bin/sh\n" + PROBE)
        compiler.chmod(0o755)
        env = dict(GORDONC=compiler.name, MARKER="hello world", PATH="missing")
        args = ["x" * 8192 + ".gd", "文件.gd", "-o", "", *map(str, range(1500))]
        for command, flags in (("build", []), ("check", ["--check"])):
            self.assertEqual(self.probe(command, *args, **env),
                             [compiler.name, env["MARKER"], *flags, *args, ""])

    def test_python_search_and_dispatch_from_a_symlink(self):
        (self.root / "blocked").mkdir()
        (self.root / "blocked/python3").touch()
        python = self.root / "python3"
        python.write_text(PROBE)  # Exercise execvp's shell fallback for a PATH shim.
        python.chmod(0o755)
        env = dict(PATH="blocked::missing", MARKER="env value")
        for args in ([], ["build"], ["check", "-option.gd"], ["build", "project"],
                     ["run", "test.gd", "--help"], ["run", "test.gd", "-o", "out"],
                     ["run", "test.gd", "other.gd"], ["run", "--locked"],
                     ["run", "--", "", "a" * 8192, "two words"]):
            with self.subTest(command=args[:2]):
                compiler, marker, flags, script, *tail = self.probe(*args, **env)
                self.assertEqual(Path(compiler), self.bin / "gordonc")
                self.assertEqual(marker, env["MARKER"])
                self.assertEqual(flags, "-EsB")
                self.assertEqual(Path(script).resolve(), self.root / "install/tools/cli.py")
                self.assertEqual(tail, [*args, ""])

    def test_python_keeps_the_compiler_override_after_a_long_path_entry(self):
        python = self.bin / "python3"
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        path = "x" * 8192 + ":" + str(self.bin)
        result = self.probe("build", "--lib", "file.gd", PATH=path, GORDONC="./custom")
        self.assertEqual(result[0], "./custom")
        self.assertEqual(result[4:], ["build", "--lib", "file.gd", ""])

    def test_failed_exec_names_the_program_and_reason(self):
        error = self.invoke("build", "x.gd", status=1, GORDONC="./missing compiler")
        self.assertEqual(error.stderr, b"./missing compiler: No such file or directory\n")
        (self.root / "python3").touch()
        denied = self.invoke("--help", status=1, PATH=".:missing")
        self.assertEqual(denied.stderr, b"python3: Permission denied\n")
        missing = self.invoke("--help", status=1, PATH="missing")
        self.assertEqual(missing.stderr, b"python3: No such file or directory\n")

    def test_debug_builds_match_python_and_keep_dwarf_without_python_on_path(self):
        shutil.copy(BIN / "gordonc", self.bin)
        source = self.root / "my file.gd"
        source.write_text("fn step(n: i64) -> i64 {\n"
                          "    if n <= 0 { return 0; }\n"
                          "    return 1 + step(n - 1);\n"
                          "}\n"
                          "fn main() {\n"
                          "    println(step(parse_int(arg(1))));\n"
                          "}\n")
        sub = self.root / "sub dir"
        sub.mkdir()
        inner = sub / "inner.gd"
        inner.write_text(source.read_text())
        for output, args in (
            ("a.out", ["-g", source.name]),
            ("a.out", [source.name, "-g"]),
            ("out", ["--debug", source.name, "-o", "out"]),
            ("out", [source.name, "-o", "out", "--debug"]),
            ("out", ["-o=out", "-g", source.name]),
            ("abs-out", ["-o", self.root / "abs-out", source, "-g", "--debug"]),
            ("sub dir/auto", ["-g", source.name, "--backend=auto", "-o", "sub dir/auto"]),
            ("native", ["--backend", "native", "-g", source.name, "-o", "native"]),
            ("sse2", [source.name, "-g", "--scalar", "--sse2", "-o", "sse2"]),
            ("avx2", ["--avx2", "--debug", source.name, "-o", "avx2"]),
            ("a.aarch64-linux", ["-g", "--target=aarch64-linux", source.name]),
            ("a.riscv32-linux", ["--target", "riscv32-linux", "--debug", source.name]),
            ("a.riscv64-linux", [source.name, "-g", "--target=riscv64-linux", "--backend=auto"]),
            ("a.loongarch64-linux", ["--debug", "--target=loongarch64-linux", source.name]),
            ("a.powerpc64le-linux", [source.name, "--target", "powerpc64le-linux", "-g"]),
            ("a.s390x-linux", ["--target=s390x-linux", "-g", source.name]),
            ("a.i686-linux", ["--target=i686-linux", "--debug", source.name]),
            ("a.armv7-linux", [source.name, "-g", "--target=armv7-linux", "--backend=native"]),
            ("sub dir/arm-scalar", ["-g", "--scalar", "--target=aarch64-linux", source.name,
                                    "-o", "sub dir/arm-scalar"]),
            ("emit-stats.c", ["--emit-c", "--stats", source.name, "-o", "emit-stats.c"]),
        ):
            with self.subTest(args=args):
                path = self.root / output
                try:
                    native = self.invoke("build", *args, PATH="")
                    actual = path.read_bytes(), path.stat().st_mode, native.stderr
                    if output in ("a.out", "out", "sub dir/auto", "sse2"):
                        self.assertIn(os.fsencode(source), actual[0])
                        self.assertEqual(subprocess.check_output([path, "42"], cwd="/", timeout=10), b"42\n")
                        if shutil.which("readelf"):
                            table = subprocess.check_output(
                                ["readelf", "-W", "--debug-dump=decodedline", "--symbols", path], text=True)
                            self.assertIn(str(source), table)
                            self.assertRegex(table, r"(?m)\bFUNC\b.+\bstep$")
                            self.assertRegex(table, r"my file\.gd\s+3\s+0x")
                            self.assertRegex(table, r"my file\.gd\s+6\s+0x")
                        if shutil.which("llvm-dwarfdump"):
                            subprocess.run(["llvm-dwarfdump", "--verify", path], stdout=subprocess.PIPE,
                                           check=True, timeout=10)
                    path.unlink()
                    cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", "build", *args],
                                         cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                         capture_output=True, check=True, timeout=10)
                    self.assertEqual(actual, (path.read_bytes(), path.stat().st_mode, cli.stderr))
                finally:
                    path.unlink(missing_ok=True)

        stats = self.invoke("build", source.name, "--debug", "--stats", "-o", "stats-out", PATH="")
        stats_bytes = (self.root / "stats-out").read_bytes()
        (self.root / "stats-out").unlink()
        cli_stats = subprocess.run(
            [sys.executable, "-EsB", BIN.parent / "tools/cli.py", "build", source.name, "--debug",
             "--stats", "-o", "stats-out"],
            cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, capture_output=True, check=True, timeout=10)
        self.assertEqual((stats_bytes, stats.stderr), ((self.root / "stats-out").read_bytes(), cli_stats.stderr))
        self.assertIn(b"nodes=", stats.stderr)
        (self.root / "stats-out").unlink()

        # -C with -g records canonical source paths relative to the changed directory.
        self.invoke("-C", "sub dir", "build", "-g", "inner.gd", "-o", "app", PATH="")
        app = sub / "app"
        moved = app.read_bytes()
        self.assertIn(os.fsencode(inner), moved)
        self.assertEqual(subprocess.check_output([app, "9"], cwd="/", timeout=10), b"9\n")
        app.unlink()
        subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", "-C", "sub dir",
                        "build", "-g", "inner.gd", "-o", "app"],
                       cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=10)
        self.assertEqual(moved, app.read_bytes())

    def test_debug_build_errors_and_fallbacks_preserve_cli_semantics(self):
        shutil.copy(BIN / "gordonc", self.bin)
        bad = self.root / "bad.gd"
        bad.write_text("fn main() { missing(); }\n")
        # Compile errors under -g (including --backend=auto) match Python's canonical-path diagnostics,
        # whereas --backend=auto without -g keeps relative-path diagnostics.
        for args, expect_prefix in (
            (["build", "-g", bad.name, "-o", "err"], os.fsencode(bad) + b":1:"),
            (["build", bad.name, "-g", "--backend=auto", "-o", "err"], os.fsencode(bad) + b":1:"),
            (["build", bad.name, "--backend=auto", "-o", "err"], b"bad.gd:1:"),
        ):
            with self.subTest(args=args):
                native = self.invoke(*args, status=1, PATH="")
                self.assertFalse((self.root / "err").exists())
                self.assertEqual(list(self.root.glob("gordon-*")), [])
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))
                self.assertTrue(native.stderr.startswith(expect_prefix), native.stderr)

        # Default non-debug build still uses direct execve and overwrites existing output without Python.
        source = self.root / "main.gd"
        source.write_text("fn main() { println(7); }\n")
        existing = self.root / "existing"
        existing.write_bytes(b"old")
        self.invoke("build", source.name, "-o", existing.name, PATH="missing")
        self.assertEqual(subprocess.check_output([existing], timeout=10), b"7\n")

        # Verify fallback to Python for incompatible flags, non-Linux targets, protected outputs,
        # project/unsafe multi-file builds, malformed debug options, and `check -g`/`--debug`.
        python = self.bin / "python3"
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        (self.root / "other.gd").write_text("fn helper() {}\n")
        (self.root / "extra.c").touch()
        (self.root / "link.gd").symlink_to(source)
        (self.root / "sub").mkdir()
        (self.root / "alias-dir").symlink_to("sub")
        (self.root / "dir_out").mkdir()
        os.mkfifo(self.root / "fifo_out")
        (self.root / "shared_a").write_text("keep")
        (self.root / "shared_b").hardlink_to(self.root / "shared_a")
        for argv in (
            ["build", "-g"],
            ["build", "--debug"],
            ["build", "-g", source.name, "link.gd"],
            ["build", source.name, "other.gd", "-g", "-o", "shared_a"],
            ["build", source.name, "other.gd", "-g", "-o", "dir_out"],
            ["build", source.name, "other.gd", "-g", "-o", "gordon.toml"],
            ["build", source.name, "other.gd", "-g", "-o", "main.gd"],
            ["build", source.name, "-g", "-o", "shared_a"],
            ["build", source.name, "-g", "-o", "shared_b"],
            ["build", source.name, "-g", "-o", "dir_out"],
            ["build", source.name, "-g", "-o", "fifo_out"],
            ["build", source.name, "-g", "-o", str(self.bin / "gordonc")],
            ["build", source.name, "-g", "-o", str(self.bin / "gordon")],
            ["build", source.name, "-g", "--target=x86_64-windows"],
            ["build", source.name, "-g", "--target=aarch64-windows"],
            ["build", source.name, "-g", "--target=x86_64-macos"],
            ["build", source.name, "-g", "--target=aarch64-apple-darwin"],
            ["build", source.name, "-g", "--target=wasm32-wasip1"],
            ["build", source.name, "-g", "--target=wasm32-wasi"],
            ["build", source.name, "-g", "--target=x86_64-linux-musl"],
            ["build", source.name, "-g", "--target=aarch64-linux-gnu"],
            ["build", source.name, "-g", "--target=x86_64-freebsd"],
            ["build", source.name, "-g", "--backend=c"],
            ["build", source.name, "-g", "--backend=llvm"],
            ["build", source.name, "-g", "--emit-c"],
            ["build", source.name, "-g", "--emit-llvm"],
            ["build", source.name, "-g", "--emit-extern-header"],
            ["build", source.name, "-g", "--workers", "2"],
            ["build", source.name, "-g", "--link", "extra.c"],
            ["build", source.name, "-g", "--lib"],
            ["build", source.name, "-g", "--dump-ir"],
            ["build", source.name, "-g", "--backend-plugin", "plugin"],
            ["build", source.name, "-g", "--locked"],
            ["build", source.name, "-g", "--workspace"],
            ["build", source.name, "-g", "--package", "demo"],
            ["build", source.name, "-g", "--entry", "main"],
            ["build", source.name, "-g", "--target=aarch64-linux", "--sse2"],
            ["build", source.name, "-g", "--target=aarch64-linux", "--avx2"],
            ["build", source.name, "--emit-c", "--scalar"],
            ["build", source.name, "--emit-llvm", "--sse2"],
            ["build", source.name, "--debug=1"],
            ["build", source.name, "-gfoo"],
            ["build", source.name, "-go", "out"],
            ["build", source.name, "-g", "-o", "-g"],
            ["build", "-g", "./main.gd"],
            ["build", "-g", "link.gd"],
            ["build", "-g", "sub/../main.gd"],
            ["build", "-g", source.name, "-o", "alias-dir/out"],
            ["check", source.name, "-g"],
            ["check", source.name, "--debug"],
            ["check", source.name, "--debug=1"],
        ):
            with self.subTest(fallback=argv):
                result = self.probe(*argv, PATH=self.bin)
                self.assertEqual(result[4:], [*argv, ""])

        # Non-executable debug output is rejected natively just like Python.
        python.unlink()
        fake = self.bin / "gordonc"
        fake.write_text('#!/bin/sh\necho partial > "$3"\n')
        fake.chmod(0o755)
        for args in (["build", "-g", source.name, "-o", "custom"],
                     ["build", "-g", "--target=aarch64-linux", source.name, "-o", "custom"]):
            if "--target=" in args[2]:
                fake.write_text('#!/bin/sh\necho partial > "$4"\n')
            with self.subTest(nonexec=args):
                native = self.invoke(*args, PATH="missing", status=1)
                self.assertFalse((self.root / "custom").exists())
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": fake}, capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))

        # Concurrent source edit or destination creation during -g build never publishes stale output.
        shutil.copy(BIN / "gordonc", self.bin)
        wrapper = self.root / "wrapper"
        race_out = self.root / "raced"
        for action, message in (
            ('Path("main.gd").write_text("fn main() { println(99); }\\n")', b"compiler or source changed"),
            ('Path("raced").write_text("mine")', b"File exists"),
        ):
            with self.subTest(race=action):
                source.write_text("fn main() { println(7); }\n")
                race_out.unlink(missing_ok=True)
                wrapper.write_text(f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
subprocess.run([{str(self.bin / "gordonc")!r}, *sys.argv[1:]], check=True, close_fds=True)
{action}
""")
                wrapper.chmod(0o755)
                result = self.invoke("build", "-g", source.name, "-o", race_out.name,
                                     status=1, PATH="missing", GORDONC=wrapper.name)
                self.assertIn(message, result.stderr)
                self.assertEqual(list(self.root.glob("gordon-*")), [])
                if message == b"File exists":
                    self.assertEqual(race_out.read_bytes(), b"mine")
                else:
                    self.assertFalse(race_out.exists())

        # End-to-end real Python fallback for existing output, multi-file debug build and malformed flags.
        shutil.copy(BIN / "gordonc", self.bin)
        (self.root / "install/tools").symlink_to(BIN.parent / "tools")
        python.symlink_to(sys.executable)
        source.write_text("fn main() { println(helper()); }\n")
        (self.root / "other.gd").write_text("fn helper() -> i64 { return 55; }\n")
        self.invoke("build", "-g", source.name, "other.gd", "-o", existing.name, PATH=self.bin)
        self.assertEqual(subprocess.check_output([existing], timeout=10), b"55\n")
        self.assertIn(os.fsencode(source), existing.read_bytes())
        self.assertIn(os.fsencode(self.root / "other.gd"), existing.read_bytes())
        source.write_text("fn main() { println(88); }\n")
        self.invoke("build", "-g", source.name, "-o", existing.name, PATH=self.bin)
        self.assertEqual(subprocess.check_output([existing], timeout=10), b"88\n")
        self.assertIn(os.fsencode(source), existing.read_bytes())
        for bad_args in (["build", source.name, "--debug=1"], ["check", source.name, "-g"],
                         ["build", source.name, "-g", "--target=x86_64-windows"]):
            with self.subTest(real_fallback_error=bad_args):
                native = self.invoke(*bad_args, status=2, PATH=self.bin)
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *bad_args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))

    def test_existing_regular_output_rebuilds_atomically_and_preserves_protections(self):
        shutil.copy(BIN / "gordonc", self.bin)
        source = self.root / "main.gd"
        app = self.root / "app"
        # First build (new) and repeated rebuild (existing) without Python on PATH.
        source.write_text("fn tag() -> i64 {\n    return 11;\n}\nfn main() {\n    println(tag());\n}\n")
        self.invoke("build", "-g", source.name, "-o", app.name, PATH="")
        first_ino = app.stat().st_ino
        self.assertEqual(subprocess.check_output([app], cwd="/", timeout=10), b"11\n")

        source.write_text("\n\nfn tag() -> i64 {\n    return 22;\n}\nfn main() {\n    println(tag());\n}\n")
        self.invoke("build", "-g", source.name, "-o", app.name, PATH="")
        self.assertNotEqual(app.stat().st_ino, first_ino)
        rebuilt_bytes, rebuilt_mode = app.read_bytes(), app.stat().st_mode
        self.assertEqual(subprocess.check_output([app], cwd="/", timeout=10), b"22\n")
        if shutil.which("readelf"):
            table = subprocess.check_output(["readelf", "-W", "--debug-dump=decodedline", app], text=True)
            self.assertIn(str(source), table)
            self.assertRegex(table, r"main\.gd\s+7\s+0x")
        ref = self.root / "app-ref"
        subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", "build", "-g",
                        source.name, "-o", ref.name],
                       cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=10)
        self.assertEqual((rebuilt_bytes, rebuilt_mode), (ref.read_bytes(), ref.stat().st_mode))

        # Repeated default a.out, cross Linux ELF debug, read-only target, and --emit-c overwrite without Python.
        for args, out in (
            (["build", "-g", source.name], self.root / "a.out"),
            (["build", "-g", "--target=aarch64-linux", source.name, "-o", "arm"], self.root / "arm"),
            (["build", "--emit-c", source.name, "-o", "out.c"], self.root / "out.c"),
        ):
            with self.subTest(repeat=args):
                out.write_bytes(b"placeholder")
                out.chmod(0o444)
                self.invoke(*args, PATH="")
                got = out.read_bytes(), out.stat().st_mode
                out.write_bytes(b"placeholder")
                out.chmod(0o444)
                subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                               cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=10)
                self.assertEqual(got, (out.read_bytes(), out.stat().st_mode))

        # Atomic replacement while the existing executable is actively running (no ETXTBSY, no gap).
        source.write_text('fn main() { println("v1"); print(read_stdin()); println("done1"); }\n')
        self.invoke("build", "-g", source.name, "-o", app.name, PATH="")
        with subprocess.Popen([app], cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE) as running:
            try:
                self.assertTrue(select.select([running.stdout], [], [], 10)[0])
                self.assertEqual(running.stdout.readline(), b"v1\n")
                source.write_text('fn main() { println("v2"); }\n')
                self.invoke("build", "-g", source.name, "-o", app.name, PATH="")
                self.assertEqual(subprocess.check_output([app], cwd="/", timeout=10), b"v2\n")
                out_tail, _ = running.communicate(b"ok-", timeout=10)
                self.assertEqual(running.returncode, 0)
                self.assertEqual(out_tail, b"ok-done1\n")
            finally:
                running.kill()

        # Compile error on existing output preserves prior binary byte-for-byte and inode-for-inode.
        before_stat = app.stat()
        before_bytes = app.read_bytes()
        source.write_text("fn main() { missing(); }\n")
        err = self.invoke("build", "-g", source.name, "-o", app.name, status=1, PATH="")
        self.assertTrue(err.stderr.startswith(os.fsencode(source) + b":1:"))
        self.assertEqual((app.stat().st_ino, app.read_bytes()), (before_stat.st_ino, before_bytes))
        self.assertEqual(list(self.root.glob("gordon-*")), [])

        # Concurrent changes to existing output during compilation must never be clobbered.
        wrapper = self.root / "wrapper"
        for label, action, verify in (
            ("edited", 'Path("app").write_text("mine")', lambda: self.assertEqual(app.read_bytes(), b"mine")),
            ("replaced", 'Path("app").unlink(); Path("app").write_text("new")',
             lambda: self.assertEqual(app.read_bytes(), b"new")),
            ("symlinked", 'Path("app").unlink(); Path("app").symlink_to("main.gd")',
             lambda: self.assertTrue(app.is_symlink())),
            ("hardlinked", 'Path("hard_alias").hardlink_to("app")',
             lambda: (self.assertEqual(app.stat().st_nlink, 2),
                      self.assertEqual((self.root / "hard_alias").read_bytes(), b"prev"))),
            ("deleted", 'Path("app").unlink()', lambda: self.assertFalse(app.exists())),
            ("chmodded", 'Path("app").chmod(0o600)', lambda: self.assertEqual(app.stat().st_mode & 0o777, 0o600)),
        ):
            with self.subTest(race=label):
                (self.root / "hard_alias").unlink(missing_ok=True)
                app.unlink(missing_ok=True)
                app.write_bytes(b"prev")
                source.write_text("fn main() { println(99); }\n")
                wrapper.write_text(f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
subprocess.run([{str(self.bin / "gordonc")!r}, *sys.argv[1:]], check=True, close_fds=True)
{action}
""")
                wrapper.chmod(0o755)
                res = self.invoke("build", "-g", source.name, "-o", app.name,
                                  status=1, PATH="missing", GORDONC=wrapper.name)
                self.assertIn(b"output file changed", res.stderr)
                self.assertEqual(list(self.root.glob("gordon-*")), [])
                verify()

        # Real Python fallback still refuses hardlinks, symlinks, dirs and FIFOs with exact errors.
        (self.root / "install/tools").symlink_to(BIN.parent / "tools")
        python = self.bin / "python3"
        python.symlink_to(sys.executable)
        (self.root / "hard_alias").unlink(missing_ok=True)
        app.unlink(missing_ok=True)
        app.write_bytes(b"keep")
        (self.root / "hard_alias").hardlink_to(app)
        (self.root / "sym").symlink_to(source)
        (self.root / "dir_out").mkdir()
        os.mkfifo(self.root / "fifo_out")
        for protected in ("app", "hard_alias", "sym", "dir_out", "fifo_out"):
            with self.subTest(protected=protected):
                native = self.invoke("build", "-g", source.name, "-o", protected, status=1, PATH=self.bin)
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py",
                                      "build", "-g", source.name, "-o", protected],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))
        self.assertEqual(app.read_bytes(), b"keep")
        self.assertEqual((self.root / "hard_alias").read_bytes(), b"keep")
        self.assertTrue((self.root / "sym").is_symlink())

    def test_dynamic_snapshot_covers_large_inputs_mutations_and_resource_fallback(self):
        shutil.copy(BIN / "gordonc", self.bin)
        body = "fn answer() -> i64 {\n    return 42;\n}\nfn main() { println(answer()); }\n"
        # Cover <1 MiB, =1 MiB, >1 MiB, and >8 MiB (fresh + existing rebuild) without Python on PATH.
        for size in ((1 << 20) - 1, 1 << 20, (1 << 20) + 1, (8 << 20) + 137):
            with self.subTest(size=size):
                src = self.root / f"size_{size}.gd"
                src.write_bytes(("//" + " " * (size - len(body) - 3) + "\n" + body).encode("ascii"))
                self.assertEqual(src.stat().st_size, size)
                out = self.root / f"out_{size}"
                self.invoke("build", "-g", src.name, "-o", out.name, PATH="")
                fresh_bytes, fresh_mode = out.read_bytes(), out.stat().st_mode
                self.assertEqual(subprocess.check_output([out], cwd="/", timeout=10), b"42\n")
                # Repeated rebuild onto existing output without Python on PATH.
                self.invoke("build", "-g", src.name, "-o", out.name, PATH="")
                self.assertEqual((out.read_bytes(), out.stat().st_mode), (fresh_bytes, fresh_mode))
                ref = self.root / f"ref_{size}"
                subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py",
                                "build", "-g", src.name, "-o", ref.name],
                               cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=15)
                self.assertEqual((fresh_bytes, fresh_mode), (ref.read_bytes(), ref.stat().st_mode))
                out.unlink()
                ref.unlink()
                src.unlink()

        # Empty 0-byte source does not mmap or crash, matching Python's compile error.
        empty = self.root / "empty.gd"
        empty.write_bytes(b"")
        err_empty = self.invoke("build", "-g", empty.name, "-o", "empty_out", status=1, PATH="")
        cli_empty = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py",
                                    "build", "-g", empty.name, "-o", "empty_out"],
                                   cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                   capture_output=True, timeout=10)
        self.assertEqual((err_empty.returncode, err_empty.stderr), (cli_empty.returncode, cli_empty.stderr))
        self.assertFalse((self.root / "empty_out").exists())

        # Large (> 1 MiB) compiler binary runs natively without Python on PATH.
        small = self.root / "small.gd"
        small.write_text(body)
        big_cc = self.root / "big_gordonc"
        head = f"#!/bin/sh\nexec '{self.bin / 'gordonc'}' \"$@\"\n#"
        big_cc.write_bytes((head + " " * ((1 << 20) + 128 - len(head)) + "\n").encode("ascii"))
        big_cc.chmod(0o755)
        self.invoke("build", "-g", small.name, "-o", "from_big_cc", PATH="", GORDONC=big_cc.name)
        self.assertEqual(subprocess.check_output([self.root / "from_big_cc"], cwd="/", timeout=10), b"42\n")
        big_cc.unlink()

        # Prove snapshot independence (not a shared file mapping) and full-byte re-check:
        # 1-byte in-place overwrite at start/middle/end, append, and truncate during build all fail cleanly
        # while preserving an existing output file untouched.
        big = self.root / "big.gd"
        big_size = (1 << 20) + 137
        original = ("//" + " " * (big_size - len(body) - 3) + "\n" + body).encode("ascii")
        wrapper = self.root / "big_wrap"
        out = self.root / "big_out"
        mutations = (
            ("flip_start", 'f=open("big.gd","r+b"); f.seek(3); f.write(b"x"); f.close()'),
            ("flip_mid", f'f=open("big.gd","r+b"); f.seek({1 << 19}); f.write(b"x"); f.close()'),
            ("flip_end", f'f=open("big.gd","r+b"); f.seek({big_size - 10}); f.write(b"x"); f.close()'),
            ("append", 'f=open("big.gd","ab"); f.write(b" "); f.close()'),
            ("truncate", 'f=open("big.gd","r+b"); f.truncate(16); f.close()'),
        )
        for label, action in mutations:
            with self.subTest(mutation=label):
                big.write_bytes(original)
                out.write_bytes(b"prior")
                wrapper.write_text(f"""#!{sys.executable}
import subprocess, sys
subprocess.run([{str(self.bin / "gordonc")!r}, *sys.argv[1:]], check=True, close_fds=True)
{action}
""")
                wrapper.chmod(0o755)
                res = self.invoke("build", "-g", big.name, "-o", out.name,
                                  status=1, PATH="missing", GORDONC=wrapper.name)
                self.assertIn(b"compiler or source changed", res.stderr)
                self.assertEqual(out.read_bytes(), b"prior")
                self.assertEqual(list(self.root.glob("gordon-*")), [])

        # Resource-limited RLIMIT_AS forces graceful fallback to Python rather than OOM/crash.
        python = self.bin / "python3"
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        big.write_bytes(original)

        def limit_as():
            _, hard = resource.getrlimit(resource.RLIMIT_AS)
            cap = min(4 << 20, hard) if hard != resource.RLIM_INFINITY else (4 << 20)
            resource.setrlimit(resource.RLIMIT_AS, (cap, hard))

        limited = subprocess.run([self.command, "build", "-g", big.name, "-o", "limited_out"],
                                 cwd=self.root, env={"PATH": str(self.bin)},
                                 capture_output=True, timeout=10, preexec_fn=limit_as)
        self.assertEqual(limited.returncode, 23, limited.stderr)
        self.assertEqual(os.fsdecode(limited.stdout).split("\0")[4:],
                         ["build", "-g", big.name, "-o", "limited_out", ""])

        # Tight RLIMIT_NOFILE (only 2 spare fds for dest + stage, leaving none for matches)
        # falls back cleanly before compiling rather than misreporting input change; 3 spare fds run natively.
        # Use a Python probe rather than /bin/sh (dash attempts F_DUPFD >= 10, which EINVALs at NOFILE < 11).
        python.write_text(f"#!{sys.executable}\n"
                          "import os, sys\n"
                          "parts = [os.environ.get('GORDONC', ''), os.environ.get('MARKER', ''), *sys.argv[1:]]\n"
                          "sys.stdout.write('\\0'.join(parts) + '\\0')\n"
                          "sys.exit(23)\n")
        python.chmod(0o755)

        def limit_nofile(n):
            def apply():
                _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
                resource.setrlimit(resource.RLIMIT_NOFILE, (min(n, hard), hard))
            return apply

        for src_file in (small, big):
            with self.subTest(nofile_probe=src_file.name):
                res = subprocess.run([self.command, "build", "-g", src_file.name, "-o", "nf_probe"],
                                     cwd=self.root, env={"PATH": str(self.bin)},
                                     capture_output=True, timeout=10, preexec_fn=limit_nofile(5))
                self.assertEqual(res.returncode, 23, res.stderr)
                self.assertEqual(os.fsdecode(res.stdout).split("\0")[4:],
                                 ["build", "-g", src_file.name, "-o", "nf_probe", ""])
                self.assertEqual(list(self.root.glob("gordon-*")), [])

        r_fd, w_fd = os.pipe()
        try:
            res = subprocess.run([self.command, "build", "-g", big.name, "-o", "nf_inh"],
                                 cwd=self.root, env={"PATH": str(self.bin)},
                                 capture_output=True, timeout=10, pass_fds=(r_fd,),
                                 preexec_fn=limit_nofile(6))
            self.assertEqual(res.returncode, 23, res.stderr)
            self.assertEqual(os.fsdecode(res.stdout).split("\0")[4:],
                             ["build", "-g", big.name, "-o", "nf_inh", ""])
        finally:
            os.close(r_fd)
            os.close(w_fd)

        # With 6 fds (3 spare beyond stdio), both small and >1 MiB builds stay Python-free.
        for src_file in (small, big):
            with self.subTest(nofile_native=src_file.name):
                nf_out = self.root / f"nf6_{src_file.stem}"
                res = subprocess.run([self.command, "build", "-g", src_file.name, "-o", nf_out.name],
                                     cwd=self.root, env={"PATH": ""},
                                     capture_output=True, timeout=10, preexec_fn=limit_nofile(6))
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(subprocess.check_output([nf_out], cwd="/", timeout=10), b"42\n")
                nf_out.unlink()

        # Real Python fallback under RLIMIT_NOFILE=5 succeeds cleanly for both small and >1 MiB (fresh + existing).
        (self.root / "install/tools").symlink_to(BIN.parent / "tools")
        python.unlink()
        python.symlink_to(sys.executable)
        for src_file in (small, big):
            with self.subTest(nofile_real_py=src_file.name):
                nf_out = self.root / f"nf5_{src_file.stem}"
                nf_out.write_bytes(b"old")
                res = subprocess.run([self.command, "build", "-g", src_file.name, "-o", nf_out.name],
                                     cwd=self.root, env={"PATH": str(self.bin)},
                                     capture_output=True, timeout=15, preexec_fn=limit_nofile(5))
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(subprocess.check_output([nf_out], cwd="/", timeout=10), b"42\n")
                nf_out.unlink()

        # Combined-input 16 MiB ceiling (compiler + source): exact cap runs natively (fresh + overwrite);
        # +1 byte falls back cleanly to Python (probe and real Python) with identical output.
        cc_size = (self.bin / "gordonc").stat().st_size
        cap16 = 16 << 20
        exact_src_size = cap16 - cc_size
        exact_src = self.root / "exact_16m.gd"
        exact_src.write_bytes(("//" + " " * (exact_src_size - len(body) - 3) + "\n" + body).encode("ascii"))
        self.assertEqual(cc_size + exact_src.stat().st_size, cap16)
        exact_out = self.root / "exact_16m_out"
        self.invoke("build", "-g", exact_src.name, "-o", exact_out.name, PATH="")
        self.assertEqual(subprocess.check_output([exact_out], cwd="/", timeout=10), b"42\n")
        self.invoke("build", "-g", exact_src.name, "-o", exact_out.name, PATH="")
        self.assertEqual(subprocess.check_output([exact_out], cwd="/", timeout=10), b"42\n")
        exact_out.unlink()

        over_src = self.root / "over_16m.gd"
        over_src.write_bytes(("//" + " " * (exact_src_size + 1 - len(body) - 3) + "\n" + body).encode("ascii"))
        self.assertEqual(cc_size + over_src.stat().st_size, cap16 + 1)
        python.unlink()
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        over_probe = self.probe("build", "-g", over_src.name, "-o", "over_16m_out", PATH=self.bin)
        self.assertEqual(over_probe[4:], ["build", "-g", over_src.name, "-o", "over_16m_out", ""])
        python.unlink()
        python.symlink_to(sys.executable)
        over_out = self.root / "over_16m_out"
        over_out.write_bytes(b"prior")
        self.invoke("build", "-g", over_src.name, "-o", over_out.name, PATH=self.bin)
        self.assertEqual(subprocess.check_output([over_out], cwd="/", timeout=10), b"42\n")
        over_out.unlink()
        over_src.unlink()
        exact_src.unlink()

        # Dynamic RLIMIT_AS / 4 tightening below 16 MiB (RLIMIT_AS=56 MiB => 14 MiB combined cap):
        # exact 14 MiB combined runs natively without Python; 14 MiB + 1 B (still < 16 MiB) falls back to Python.
        _, as_hard = resource.getrlimit(resource.RLIMIT_AS)
        if as_hard == resource.RLIM_INFINITY or as_hard >= (56 << 20):
            cap14 = 14 << 20
            as_exact = self.root / "as_exact_14m.gd"
            as_over = self.root / "as_over_14m.gd"
            as_exact.write_bytes(("//" + " " * (cap14 - cc_size - len(body) - 3) + "\n" + body).encode("ascii"))
            as_over.write_bytes(("//" + " " * (cap14 - cc_size + 1 - len(body) - 3) + "\n" + body).encode("ascii"))

            def limit_as_56m():
                _, hard = resource.getrlimit(resource.RLIMIT_AS)
                resource.setrlimit(resource.RLIMIT_AS, (56 << 20, hard))

            as_out = self.root / "as_exact_out"
            res_ok = subprocess.run([self.command, "build", "-g", as_exact.name, "-o", as_out.name],
                                    cwd=self.root, env={"PATH": ""},
                                    capture_output=True, timeout=15, preexec_fn=limit_as_56m)
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            self.assertEqual(subprocess.check_output([as_out], cwd="/", timeout=10), b"42\n")
            as_out.unlink()

            python.unlink()
            python.write_text("#!/bin/sh\n" + PROBE)
            python.chmod(0o755)
            res_fb = subprocess.run([self.command, "build", "-g", as_over.name, "-o", "as_over_out"],
                                    cwd=self.root, env={"PATH": str(self.bin)},
                                    capture_output=True, timeout=15, preexec_fn=limit_as_56m)
            self.assertEqual(res_fb.returncode, 23, res_fb.stderr)
            self.assertEqual(os.fsdecode(res_fb.stdout).split("\0")[4:],
                             ["build", "-g", as_over.name, "-o", "as_over_out", ""])
            as_exact.unlink()
            as_over.unlink()

        # Actual scale.py 10,000-function main.gd (1,140,826 B) stays native on both fresh and overwrite (-g).
        scale_py = BIN.parent / "bench/scale.py"
        if scale_py.is_file():
            import importlib.util
            from unittest.mock import patch
            spec = importlib.util.spec_from_file_location("launcher_scale_check", scale_py)
            scale_mod = importlib.util.module_from_spec(spec)
            with patch.object(sys, "path", [str(scale_py.parent), *sys.path]):
                spec.loader.exec_module(scale_mod)
            scale_dir = self.root / "scale10k"
            scale_mod.generate(scale_dir, 10000)
            scale_gd = scale_dir / "main.gd"
            self.assertEqual(scale_gd.stat().st_size, 1140826)
            scale_out = self.root / "scale10k_dbg"
            self.invoke("build", "-g", str(scale_gd), "-o", scale_out.name, PATH="")
            fresh_10k = scale_out.read_bytes(), scale_out.stat().st_mode
            expected_0 = scale_mod.expected_stdout(10000)["0"].encode("ascii")
            self.assertEqual(subprocess.check_output([scale_out, "0"], cwd="/", timeout=10), expected_0)
            self.invoke("build", "-g", str(scale_gd), "-o", scale_out.name, PATH="")
            self.assertEqual((scale_out.read_bytes(), scale_out.stat().st_mode), fresh_10k)
            if shutil.which("readelf"):
                dec = subprocess.check_output(["readelf", "-W", "--debug-dump=decodedline", scale_out], text=True)
                self.assertIn("main.gd", dec)
            ref_10k = self.root / "scale10k_ref"
            subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", "build", "-g",
                            str(scale_gd), "-o", ref_10k.name],
                           cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=20)
            self.assertEqual(fresh_10k, (ref_10k.read_bytes(), ref_10k.stat().st_mode))
            scale_out.unlink()
            ref_10k.unlink()
            shutil.rmtree(scale_dir)

        # All 9 native Linux ELF targets support Python-free existing-output -g rebuilds.
        linux_targets = (
            "x86_64-linux", "aarch64-linux", "riscv32-linux", "riscv64-linux",
            "loongarch64-linux", "powerpc64le-linux", "s390x-linux", "i686-linux", "armv7-linux",
        )
        for target in linux_targets:
            with self.subTest(existing_linux_elf_debug=target):
                out_t = self.root / f"elf_{target}"
                out_t.write_bytes(b"stale")
                out_t.chmod(0o444)
                self.invoke("build", "-g", f"--target={target}", small.name, "-o", out_t.name, PATH="")
                got_t = out_t.read_bytes(), out_t.stat().st_mode
                out_t.write_bytes(b"stale")
                out_t.chmod(0o444)
                subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py",
                                "build", "-g", f"--target={target}", small.name, "-o", out_t.name],
                               cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=15)
                self.assertEqual(got_t, (out_t.read_bytes(), out_t.stat().st_mode))
                out_t.unlink()

    def test_flag_order_direct_build_and_check_match_python_without_python(self):
        shutil.copy(BIN / "gordonc", self.bin)
        a = self.root / "my a.gd"
        b = self.root / "my b.gd"
        a.write_text("fn main() { println(helper()); }\nfn alt() { println(helper() + 1); }\n")
        b.write_text("fn helper() -> i64 { return 41; }\n")
        sub = self.root / "项目" / "sub dir"
        sub.mkdir(parents=True)
        (sub / "a.gd").write_text(a.read_text())
        (sub / "b.gd").write_text(b.read_text())

        # Direct build with -o and compiler flags before/after contiguous files runs Python-free;
        # check byte-for-byte CLI parity on representative shapes covering every accepted flag.
        for args, out_name, expected, check_cli in (
            (["build", "-o", "o_first", a.name, b.name], "o_first", b"41\n", True),
            (["build", "--scalar", "--sse2", "--avx2", "--stats", "--entry", "alt",
              "-o", "o_all", a.name, b.name], "o_all", b"42\n", True),
            (["build", "--scalar", a.name, b.name, "-o", "o_both", "--entry", "alt"], "o_both", b"42\n", True),
            (["build", "-o", "o_after_flags", "--scalar", a.name, b.name], "o_after_flags", b"41\n", False),
        ):
            with self.subTest(direct_build=args):
                out = self.root / out_name
                native = self.invoke(*args, PATH="missing")
                self.assertEqual(subprocess.check_output([out], cwd="/", timeout=10), expected)
                if check_cli:
                    actual = out.read_bytes(), out.stat().st_mode, native.stderr
                    out.unlink()
                    cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                         cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                         capture_output=True, check=True, timeout=10)
                    self.assertEqual(actual, (out.read_bytes(), out.stat().st_mode, cli.stderr))
                out.unlink()

        # Overwriting existing output and -C directory switch also stay Python-free.
        existing = self.root / "o_exist"
        existing.write_bytes(b"old")
        self.invoke("build", "-o", existing.name, a.name, b.name, PATH="missing")
        self.assertEqual(subprocess.check_output([existing], cwd="/", timeout=10), b"41\n")
        self.invoke("-C", "项目", "-C", "sub dir", "build", "-o", "out", "a.gd", "b.gd", PATH="missing")
        self.assertEqual(subprocess.check_output([sub / "out"], cwd="/", timeout=10), b"41\n")

        # Direct check with leading flags (--lib, --stats, --scalar/--sse2/--avx2, --entry, -o) stays Python-free.
        for args in (
            ["check", "--lib", a.name, b.name],
            ["check", "--stats", "--scalar", "--sse2", "--avx2", "--entry", "alt", "-o", "ignored", a.name, b.name],
        ):
            with self.subTest(direct_check=args):
                native = self.invoke(*args, PATH="missing")
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, check=True, timeout=10)
                self.assertEqual((native.stdout, native.stderr), (cli.stdout, cli.stderr))

        # Refusing to overwrite an input file and missing compiler diagnostics match baseline.
        overwrite_err = self.invoke("build", "-o", a.name, a.name, b.name, status=1, PATH="missing")
        cli_overwrite = subprocess.run(
            [sys.executable, "-EsB", BIN.parent / "tools/cli.py", "build", "-o", a.name, a.name, b.name],
            cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, capture_output=True, timeout=10)
        self.assertEqual((overwrite_err.returncode, overwrite_err.stderr),
                         (cli_overwrite.returncode, cli_overwrite.stderr))
        missing_cc = self.invoke("build", "-o", "out", a.name, b.name, status=1,
                                 GORDONC="./missing compiler", PATH="missing")
        self.assertEqual(missing_cc.stderr, b"./missing compiler: No such file or directory\n")

        # Ambiguous, malformed, duplicate, intermixed, or project-mode invocations MUST fall back to Python.
        python = self.bin / "python3"
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        for argv in (
            ["build", "-o", "-bad", a.name],
            ["build", "-o", "", a.name],
            ["build", "-o"],
            ["build", "-o", a.name],
            ["build", "-o", "one", "-o", "two", a.name],
            ["build", "-o=eq", a.name, b.name],
            ["build", "--entry", "", a.name],
            ["build", "--entry", "-bad", a.name],
            ["build", "--entry", a.name],
            ["build", "--entry", "a", "--entry", "b", a.name],
            ["build", "--scalar"],
            ["build", "--lib", a.name],
            ["build", "--dump-ir", a.name],
            ["build", "--unknown", a.name],
            ["build", "-o", "out", a.name, "--entry", "alt", b.name],
            ["build", "-g", a.name, "-o", "out", b.name],
            ["build", "-o", "out", a.name, "--locked"],
            ["build", "-o", "out", a.name, "--workspace"],
            ["build", "-o", "out", a.name, "--package", "demo"],
            ["build", "-o", "out", a.name, "--workers", "2"],
            ["build", "-o", "out", a.name, "--link", "x.c"],
            ["check", "--lib"],
            ["check", "-o", "", a.name],
            ["check", "-o", a.name],
            ["check", "-g", a.name],
            ["check", "--debug", a.name],
        ):
            with self.subTest(fallback=argv):
                result = self.probe(*argv, PATH=self.bin)
                self.assertEqual(result[4:], [*argv, ""])

        # Representative real Python fallback error parity (probe already verified verbatim forwarding).
        (self.root / "install/tools").symlink_to(BIN.parent / "tools")
        python.unlink()
        python.symlink_to(sys.executable)
        for bad_args in (
            ["build", "-o", "-bad", a.name],
            ["build", "-g", a.name, "-o", "out", b.name],
        ):
            with self.subTest(real_cli_error=bad_args):
                native = self.invoke(*bad_args, status=2, PATH=self.bin)
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *bad_args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))

    def test_multifile_selected_and_debug_builds_match_python_without_python(self):
        shutil.copy(BIN / "gordonc", self.bin)
        a = self.root / "my a.gd"
        b = self.root / "sub dir" / "my b.gd"
        b.parent.mkdir()
        a.write_text("fn main() {\n    println(helper(parse_int(arg(1))));\n}\n")
        b.write_text("fn helper(n: i64) -> i64 {\n"
                     "    if n <= 0 { return 33; }\n"
                     "    return 1 + helper(n - 1);\n"
                     "}\n")
        rel_b = "sub dir/my b.gd"

        # Distinct multi-file selected/debug modes run Python-free (fresh + 0444 overwrite)
        # and match Python CLI byte-for-byte.
        for output, args, check_run in (
            ("a.out", ["-g", a.name, rel_b], True),
            ("dbg_o_first", ["-o", "dbg_o_first", "-g", a.name, rel_b], True),
            ("dbg_opts", [a.name, rel_b, "--debug", "--scalar", "--stats", "-o=dbg_opts"], True),
            ("plain_auto", ["--backend=auto", a.name, rel_b, "-o", "plain_auto"], True),
            ("dbg_native", ["--backend", "native", "-g", a.name, rel_b, "-o", "dbg_native"], True),
            ("arm_dbg", ["-g", "--target=aarch64-linux", a.name, rel_b, "-o", "arm_dbg"], False),
            ("app.wasm", ["--target=wasm32-wasip1", a.name, rel_b, "-o", "app.wasm"], False),
            ("out.c", ["--emit-c", a.name, rel_b, "-o", "out.c"], False),
        ):
            with self.subTest(multi_native=args):
                path = self.root / output
                path.unlink(missing_ok=True)
                native = self.invoke("build", *args, PATH="")
                fresh = path.read_bytes(), path.stat().st_mode, native.stderr
                if check_run:
                    self.assertEqual(subprocess.check_output([path, "9"], cwd="/", timeout=10), b"42\n")
                if "-g" in args or "--debug" in args:
                    self.assertIn(os.fsencode(a), fresh[0])
                    self.assertIn(os.fsencode(b), fresh[0])
                    if output == "dbg_o_first" and shutil.which("readelf"):
                        dec = subprocess.check_output(
                            ["readelf", "-W", "--debug-dump=decodedline", path], text=True)
                        self.assertIn(str(a), dec)
                        self.assertIn(str(b), dec)
                path.write_bytes(b"placeholder")
                path.chmod(0o444)
                native2 = self.invoke("build", *args, PATH="")
                self.assertEqual((path.read_bytes(), path.stat().st_mode, native2.stderr), fresh)
                path.unlink()
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", "build", *args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, check=True, timeout=10)
                self.assertEqual(fresh, (path.read_bytes(), path.stat().st_mode, cli.stderr))
                path.unlink()

        # -C with UTF-8 directory and multi-file -g records canonical source paths.
        utf_dir = self.root / "项目" / "多文件"
        utf_dir.mkdir(parents=True)
        (utf_dir / "a.gd").write_text(a.read_text())
        (utf_dir / "b.gd").write_text(b.read_text())
        self.invoke("-C", "项目/多文件", "build", "-o", "app", "-g", "a.gd", "b.gd", PATH="")
        utf_app = utf_dir / "app"
        self.assertEqual(subprocess.check_output([utf_app, "9"], cwd="/", timeout=10), b"42\n")
        utf_bytes = utf_app.read_bytes()
        self.assertIn(os.fsencode(utf_dir / "a.gd"), utf_bytes)
        self.assertIn(os.fsencode(utf_dir / "b.gd"), utf_bytes)
        utf_app.unlink()
        subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py",
                        "-C", "项目/多文件", "build", "-o", "app", "-g", "a.gd", "b.gd"],
                       cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=10)
        self.assertEqual(utf_bytes, utf_app.read_bytes())

        # Diagnostic path parity on 2nd-file compile error (canonical vs --backend=auto raw) preserves output.
        bad = self.root / "bad.gd"
        bad.write_text("fn helper(n: i64) -> i64 { return unknown_fn(n); }\n")
        prior = self.root / "keep_prior"
        prior.write_bytes(b"PRIOR_BIN")
        prior_ino = prior.stat().st_ino
        for args, expect_prefix in (
            (["build", a.name, bad.name, "-g", "--backend=auto", "-o", prior.name], os.fsencode(bad) + b":1:"),
            (["build", a.name, bad.name, "--backend=auto", "-o", prior.name], b"bad.gd:1:"),
        ):
            with self.subTest(multi_diag=args):
                native = self.invoke(*args, status=1, PATH="")
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))
                self.assertTrue(native.stderr.startswith(expect_prefix), native.stderr)
                self.assertEqual((prior.stat().st_ino, prior.read_bytes()), (prior_ino, b"PRIOR_BIN"))
                self.assertEqual(list(self.root.glob("gordon-*")), [])

    def test_multifile_races_signals_limits_and_protections(self):
        shutil.copy(BIN / "gordonc", self.bin)
        wrapper = self.root / "multi_wrap"
        f0 = self.root / "m0.gd"
        f1 = self.root / "m1.gd"
        f2 = self.root / "m2.gd"
        orig0 = b"fn main() { println(h1() + h2()); }\n"
        orig1 = b"fn h1() -> i64 { return 20; }\n"
        orig2 = b"fn h2() -> i64 { return 22; }\n"
        race_out = self.root / "multi_race_out"

        # 1. Mid-build mutation of first/last input, reverted ctime_ns change (deterministic), or output.
        for label, action, message in (
            ("edit_first", 'Path("m0.gd").write_bytes(b"fn main() { println(h1() + h2() + 1); }\\n")',
             b"compiler or source changed"),
            ("edit_last", 'Path("m2.gd").write_bytes(b"fn h2() -> i64 { return 99; }\\n")',
             b"compiler or source changed"),
            ("revert_ctime_mid",
             'p = Path("m1.gd"); d = p.read_bytes(); st = p.stat()\n'
             'p.write_bytes(b"fn h1() -> i64 { return 99; }\\n"); p.write_bytes(d)\n'
             'deadline = time.monotonic() + 0.05\n'
             'while p.stat().st_ctime_ns == st.st_ctime_ns and time.monotonic() < deadline:\n'
             '    time.sleep(0.002); os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))\n'
             'os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))',
             b"compiler or source changed"),
            ("existing_dest_edited", 'Path("multi_race_out").write_bytes(b"USER_EDIT")',
             b"output file changed"),
        ):
            with self.subTest(multi_race=label):
                f0.write_bytes(orig0)
                f1.write_bytes(orig1)
                f2.write_bytes(orig2)
                race_out.write_bytes(b"OLD_BIN")
                wrapper.write_text(f"""#!{sys.executable}
from pathlib import Path
import os, subprocess, sys, time
subprocess.run([{str(self.bin / "gordonc")!r}, *sys.argv[1:]], check=True, close_fds=True)
{action}
""")
                wrapper.chmod(0o755)
                res = self.invoke("build", "-g", f0.name, f1.name, f2.name, "-o", race_out.name,
                                  status=1, PATH="missing", GORDONC=wrapper.name)
                self.assertIn(message, res.stderr)
                self.assertEqual(list(self.root.glob("gordon-*")), [])
                expected_bytes = b"USER_EDIT" if label == "existing_dest_edited" else b"OLD_BIN"
                self.assertEqual(race_out.read_bytes(), expected_bytes)

        # 2. Deterministic signal interruption (pipe readiness + explicit SIG_DFL) cleans staging dirs.
        sig_wrap = self.root / "sig_wrap"
        sig_out = self.root / "sig_out"
        sig_wrap.write_text(f"""#!{sys.executable}
from pathlib import Path
import sys, time
Path(sys.argv[sys.argv.index("-o") + 1]).write_bytes(b"partial")
sys.stdout.write("ready\\n")
sys.stdout.flush()
time.sleep(30)
""")
        sig_wrap.chmod(0o755)

        def reset_signals():
            for s in (signal.SIGINT, signal.SIGTERM):
                signal.signal(s, signal.SIG_DFL)

        for sig, code in ((signal.SIGINT, 130), (signal.SIGTERM, 143)):
            with self.subTest(signal=sig.name):
                sig_out.write_bytes(b"KEEP_SIG")
                with subprocess.Popen(
                    [self.command, "build", "-g", f0.name, f1.name, f2.name, "-o", sig_out.name],
                    cwd=self.root, env={"PATH": "missing", "GORDONC": sig_wrap.name},
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=reset_signals,
                ) as proc:
                    try:
                        self.assertTrue(select.select([proc.stdout], [], [], 10)[0], "wrapper did not start")
                        self.assertEqual(proc.stdout.readline(), b"ready\n")
                        proc.send_signal(sig)
                        self.assertEqual(proc.wait(timeout=10), code)
                    finally:
                        proc.kill()
                self.assertEqual(list(self.root.glob("gordon-*")), [])
                self.assertEqual(sig_out.read_bytes(), b"KEEP_SIG")

        # 3. RLIMIT_NOFILE with MORE files (16) than fd limit: 6 fds succeeds Python-free, 5 fds falls back cleanly.
        many_dir = self.root / "many"
        many_dir.mkdir()
        (many_dir / "f0.gd").write_text(
            "fn main() { println(" + " + ".join(f"g{i}()" for i in range(1, 16)) + "); }\n")
        many_files = ["many/f0.gd"]
        for i in range(1, 16):
            (many_dir / f"f{i}.gd").write_text(f"fn g{i}() -> i64 {{ return {i}; }}\n")
            many_files.append(f"many/f{i}.gd")

        def limit_nofile(n):
            def apply():
                _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
                resource.setrlimit(resource.RLIMIT_NOFILE, (min(n, hard), hard))
            return apply

        nf6_out = self.root / "many_nf6"
        res_nf6 = subprocess.run([self.command, "build", "-g", *many_files, "-o", nf6_out.name],
                                 cwd=self.root, env={"PATH": ""},
                                 capture_output=True, timeout=15, preexec_fn=limit_nofile(6))
        self.assertEqual(res_nf6.returncode, 0, res_nf6.stderr)
        self.assertEqual(subprocess.check_output([nf6_out], cwd="/", timeout=10), b"120\n")
        nf6_out.unlink()

        python = self.bin / "python3"
        python.write_text(f"#!{sys.executable}\n"
                          "import os, sys\n"
                          "parts = [os.environ.get('GORDONC', ''), os.environ.get('MARKER', ''), *sys.argv[1:]]\n"
                          "sys.stdout.write('\\0'.join(parts) + '\\0')\n"
                          "sys.exit(23)\n")
        python.chmod(0o755)
        res_nf5 = subprocess.run([self.command, "build", "-g", *many_files, "-o", "many_nf5"],
                                 cwd=self.root, env={"PATH": str(self.bin)},
                                 capture_output=True, timeout=15, preexec_fn=limit_nofile(5))
        self.assertEqual(res_nf5.returncode, 23, res_nf5.stderr)
        self.assertEqual(list(self.root.glob("gordon-*")), [])
        shutil.rmtree(many_dir)

        # 4. Multi-file cumulative 16 MiB budget boundary across 4 files (RLIMIT_AS tightening is covered in baseline).
        cc_size = (self.bin / "gordonc").stat().st_size
        b_dir = self.root / "budget"
        b_dir.mkdir()
        b_bodies = [
            "fn main() { println(p1() + p2() + p3()); }\n",
            "fn p1() -> i64 { return 10; }\n",
            "fn p2() -> i64 { return 20; }\n",
            "fn p3() -> i64 { return 12; }\n",
        ]

        def write_budget_set(total_src_bytes):
            chunk, rem = divmod(total_src_bytes, 4)
            names = []
            for idx, body_s in enumerate(b_bodies):
                sz = chunk + (rem if idx == 3 else 0)
                p = b_dir / f"b{idx}.gd"
                p.write_bytes(("//" + " " * (sz - len(body_s) - 3) + "\n" + body_s).encode("ascii"))
                self.assertEqual(p.stat().st_size, sz)
                names.append(f"budget/b{idx}.gd")
            return names

        exact_names = write_budget_set((16 << 20) - cc_size)
        b_out = self.root / "budget_16m"
        self.invoke("build", "-g", *exact_names, "-o", b_out.name, PATH="")
        self.assertEqual(subprocess.check_output([b_out], cwd="/", timeout=10), b"42\n")
        b_out.unlink()

        over_names = write_budget_set((16 << 20) - cc_size + 1)
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        over_probe = self.probe("build", "-g", *over_names, "-o", "budget_over", PATH=self.bin)
        self.assertEqual(over_probe[4:], ["build", "-g", *over_names, "-o", "budget_over", ""])
        shutil.rmtree(b_dir)

        # 5. File-count ceiling: 512 files run natively Python-free; 513 files fall back cleanly to Python.
        cap_dir = self.root / "cap"
        cap_dir.mkdir()
        (cap_dir / "c0.gd").write_text("fn main() { println(c1() + c511()); }\n")
        cap_files = ["cap/c0.gd"]
        for i in range(1, 513):
            (cap_dir / f"c{i}.gd").write_text(f"fn c{i}() -> i64 {{ return {i}; }}\n")
            cap_files.append(f"cap/c{i}.gd")
        cap_out = self.root / "cap512"
        self.invoke("build", "-g", *cap_files[:512], "-o", cap_out.name, PATH="")
        self.assertEqual(subprocess.check_output([cap_out], cwd="/", timeout=10), b"512\n")
        cap_out.unlink()

        cap_probe = self.probe("build", "-g", *cap_files[:513], "-o", "cap513", PATH=self.bin)
        self.assertEqual(cap_probe[4:], ["build", "-g", *cap_files[:513], "-o", "cap513", ""])
        (self.root / "install/tools").symlink_to(BIN.parent / "tools")
        python.unlink()
        python.symlink_to(sys.executable)
        self.invoke("build", "-g", *cap_files[:513], "-o", "cap513", PATH=self.bin)
        self.assertEqual(subprocess.check_output([self.root / "cap513"], cwd="/", timeout=10), b"512\n")
        (self.root / "cap513").unlink()
        shutil.rmtree(cap_dir)

        # 6. Unsafe multi-file inputs & protected outputs fall back to Python (probe all + end-to-end sample).
        (self.root / "precious.gd").write_text("// KEEP\n")
        (self.root / "gordon.toml").write_text('[package]\nname = "keep"\nversion = "0.1.0"\n')
        (self.root / "gordon.lock").write_text("# Generated by Gordon. Commit this file with your project.\nversion = 1\n")
        (self.root / "target/gordon").mkdir(parents=True)
        (self.root / "target/gordon/managed").write_text("MANAGED")
        (self.root / "gordan.toml").write_text('[package]\nname = "legacy"\nversion = "0.1.0"\n')
        (self.root / "gordan.lock").write_text("# Generated by Gordan. Commit this file with your project.\nversion = 1\n")
        (self.root / "target/gordan").mkdir(parents=True)
        (self.root / "target/gordan/managed").write_text("LEGACY_MANAGED")
        (self.root / "sym_t").write_text("SYM")
        (self.root / "sym_out").symlink_to("sym_t")
        (self.root / "hard_a").write_text("HARD")
        (self.root / "hard_b").hardlink_to(self.root / "hard_a")
        (self.root / "link.gd").symlink_to(f0)
        (self.root / "dir.gd").mkdir()
        (self.root / ".gd").write_text("fn x() {}\n")
        os.mkfifo(self.root / "pipe.gd")
        python.unlink()
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        for protected in ("precious.gd", "gordon.toml", "gordon.lock", "target/gordon/managed",
                          "gordan.toml", "gordan.lock", "target/gordan/managed",
                          "sym_out", "hard_a", "hard_b"):
            with self.subTest(protected_probe=protected):
                argv = ["build", "-g", f0.name, f1.name, f2.name, "-o", protected]
                self.assertEqual(self.probe(*argv, PATH=self.bin)[4:], [*argv, ""])
        for bad_in in ("link.gd", "absent.gd", "dir.gd", ".gd", "pipe.gd"):
            with self.subTest(unsafe_in_probe=bad_in):
                argv = ["build", "-g", f0.name, bad_in, "-o", "never_out"]
                self.assertEqual(self.probe(*argv, PATH=self.bin)[4:], [*argv, ""])
        python.unlink()
        python.symlink_to(sys.executable)
        for args in (
            ["build", "-g", f0.name, f1.name, f2.name, "-o", "target/gordon/managed"],
            ["build", "-g", f0.name, f1.name, f2.name, "-o", "target/gordan/managed"],
            ["build", "-g", f0.name, f1.name, f2.name, "-o", "gordan.toml"],
            ["build", "-g", f0.name, f1.name, f2.name, "-o", "gordan.lock"],
            ["build", "-g", f0.name, "link.gd", "-o", "never_out"],
        ):
            with self.subTest(protected_real=args):
                native = self.invoke(*args, status=1, PATH=self.bin)
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stderr), (cli.returncode, cli.stderr))
        self.assertEqual((self.root / "precious.gd").read_text(), "// KEEP\n")
        self.assertEqual((self.root / "target/gordon/managed").read_text(), "MANAGED")
        self.assertEqual((self.root / "target/gordan/managed").read_text(), "LEGACY_MANAGED")
        self.assertEqual((self.root / "gordan.toml").read_text(), '[package]\nname = "legacy"\nversion = "0.1.0"\n')
        self.assertEqual((self.root / "gordan.lock").read_text(), "# Generated by Gordan. Commit this file with your project.\nversion = 1\n")
        self.assertEqual((self.root / "hard_a").read_text(), "HARD")
        self.assertFalse((self.root / "never_out").exists())

        # 7. Project-mode builds stay on the existing Python path (never hijacked by launcher).
        proj = self.root / "proj"
        (proj / "src").mkdir(parents=True)
        (proj / "gordon.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n')
        (proj / "src/main.gd").write_text("fn main() { println(77); }\n")
        self.invoke("-C", "proj", "build", PATH=self.bin)
        self.invoke("-C", "proj", "build", "--locked", "-g", PATH=self.bin)
        self.assertEqual(subprocess.check_output([proj / "target/gordon/demo"], timeout=10), b"77\n")
        self.assertIn(os.fsencode(proj / "src/main.gd"), (proj / "target/gordon/demo").read_bytes())

        # 8. Missing compiler and missing python3 diagnostics on multi-file -g.
        miss_py = self.invoke("build", "-g", f0.name, f1.name, "-o", "miss_out",
                              status=1, PATH="missing", GORDONC="./no_such_cc")
        self.assertEqual(miss_py.stderr, b"python3: No such file or directory\n")
        miss_cc = self.invoke("build", "-g", f0.name, f1.name, "-o", "miss_out",
                              status=1, PATH=self.bin, GORDONC="./no_such_cc")
        self.assertIn(b"error:", miss_cc.stderr)
        self.assertFalse((self.root / "miss_out").exists())

    def test_zero_length_inputs_empty_arena_and_unexecutable_compiler(self):
        shutil.copy(BIN / "gordonc", self.bin)
        z0 = self.root / "z0.gd"
        z1 = self.root / "z1.gd"
        z0.write_bytes(b"")
        z1.write_bytes(b"")

        # 0-byte inputs that succeed natively (--emit-extern-header) exercise matches() with data==NULL.
        hdr = self.root / "empty.h"
        for existing in (False, True):
            with self.subTest(empty_header_existing=existing):
                if existing:
                    hdr.write_bytes(b"/* stale */\n")
                else:
                    hdr.unlink(missing_ok=True)
                self.invoke("build", "--emit-extern-header", z0.name, z1.name, "-o", hdr.name, PATH="")
                got = hdr.read_bytes(), hdr.stat().st_mode
                hdr.unlink()
                subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py",
                                "build", "--emit-extern-header", z0.name, z1.name, "-o", hdr.name],
                               cwd=self.root, env={"GORDONC": self.bin / "gordonc"}, check=True, timeout=10)
                self.assertEqual(got, (hdr.read_bytes(), hdr.stat().st_mode))
                hdr.unlink()

        # Mixed non-empty + trailing 0-byte input exercises aoff == arena_bytes without one-past-end UB.
        a = self.root / "a.gd"
        b = self.root / "b.gd"
        a.write_text("fn main() { println(h()); }\n")
        b.write_text("fn h() -> i64 { return 7; }\n")
        self.invoke("build", "-g", a.name, b.name, z0.name, "-o", "mix_zero_out", PATH="")
        self.assertEqual(subprocess.check_output([self.root / "mix_zero_out"], cwd="/", timeout=10), b"7\n")
        (self.root / "mix_zero_out").unlink()

        # Mid-build growth of a 0-byte input is rejected cleanly without publishing stale output.
        wrap = self.root / "grow_wrap"
        hdr.write_bytes(b"KEEP_HDR")
        wrap.write_text(f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
subprocess.run([{str(self.bin / "gordonc")!r}, *sys.argv[1:]], check=True, close_fds=True)
Path("z1.gd").write_bytes(b"fn added() {{}}\\n")
""")
        wrap.chmod(0o755)
        res = self.invoke("build", "--emit-extern-header", z0.name, z1.name, "-o", hdr.name,
                          status=1, PATH="missing", GORDONC=wrap.name)
        self.assertIn(b"compiler or source changed", res.stderr)
        self.assertEqual(hdr.read_bytes(), b"KEEP_HDR")
        self.assertEqual(list(self.root.glob("gordon-*")), [])
        z1.write_bytes(b"")

        # 0-byte executable compiler + 0-byte sources exercise arena_bytes == 0 without UB or leftovers.
        zero_cc = self.root / "zero_cc"
        zero_cc.write_bytes(b"")
        zero_cc.chmod(0o755)
        zres = self.invoke("build", "-g", z0.name, z1.name, "-o", "zero_out",
                           status=1, PATH="", GORDONC=zero_cc.name)
        self.assertIn(b"Exec format error", zres.stderr)
        self.assertFalse((self.root / "zero_out").exists())
        self.assertEqual(list(self.root.glob("gordon-*")), [])

        # Non-executable compiler (mode 0644) fails cleanly on both direct -o-first and multi-file -g.
        noexec_cc = self.root / "noexec_cc"
        shutil.copyfile(self.bin / "gordonc", noexec_cc)
        noexec_cc.chmod(0o644)
        direct_err = self.invoke("build", "-o", "noexec_out", a.name, b.name,
                                 status=1, PATH="missing", GORDONC=noexec_cc.name)
        self.assertIn(b"Permission denied", direct_err.stderr)
        self.assertFalse((self.root / "noexec_out").exists())

        (self.root / "install/tools").symlink_to(BIN.parent / "tools")
        python = self.bin / "python3"
        python.symlink_to(sys.executable)
        dbg_err = self.invoke("build", "-g", a.name, b.name, "-o", "noexec_dbg",
                              status=1, PATH=self.bin, GORDONC=noexec_cc.name)
        cli_err = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py",
                                  "build", "-g", a.name, b.name, "-o", "noexec_dbg"],
                                 cwd=self.root, env={"GORDONC": noexec_cc},
                                 capture_output=True, timeout=10)
        self.assertEqual((dbg_err.returncode, dbg_err.stderr), (cli_err.returncode, cli_err.stderr))
        self.assertFalse((self.root / "noexec_dbg").exists())
        self.assertEqual(list(self.root.glob("gordon-*")), [])

    def test_source_first_cli_option_forms_and_passthrough_parity(self):
        shutil.copy(BIN / "gordonc", self.bin)
        a = self.root / "a.gd"
        b = self.root / "b.gd"
        dash = self.root / "-dash.gd"
        bad = self.root / "bad.gd"
        a.write_text("fn main() { println(helper()); }\nfn alt() { println(helper() + 1); }\n")
        b.write_text("fn helper() -> i64 { return 41; }\n")
        dash.write_text("fn helper() -> i64 { return 55; }\n")
        bad.write_text("fn main() { unknown(); }\n")

        # Probe proves all source-first CLI forms route verbatim to Python rather than gordonc.
        python = self.bin / "python3"
        python.write_text("#!/bin/sh\n" + PROBE)
        python.chmod(0o755)
        for argv in (
            ["build", a.name, b.name, "-o=eq_out"],
            ["build", a.name, b.name, "-oatt_out"],
            ["build", a.name, b.name, "--entry=alt", "-o", "entry_eq_out"],
            ["build", a.name, "--", b.name],
            ["build", a.name, "--", dash.name],
            ["build", a.name, b.name, "--"],
            ["build", a.name, b.name, "-o", "dd_out", "--"],
            ["build", a.name, "-o", "--help"],
            ["build", a.name, "-o", "--"],
            ["build", a.name, "--help"],
            ["build", a.name, "-h"],
            ["build", a.name, "--version"],
            ["check", a.name, b.name, "-o=ignored"],
            ["check", a.name, b.name, "-oignored"],
            ["check", a.name, b.name, "--entry=alt"],
            ["check", a.name, "--", b.name],
            ["check", a.name, "--help"],
            ["check", a.name, "-h"],
            ["check", bad.name, "--version"],
        ):
            with self.subTest(cli_probe=argv):
                self.assertEqual(self.probe(*argv, PATH=self.bin)[4:], [*argv, ""])

        # Representative end-to-end real Python parity across build, --, -h/--help, and --version.
        (self.root / "install/tools").symlink_to(BIN.parent / "tools")
        python.unlink()
        python.symlink_to(sys.executable)
        for args, out_name, expected in (
            (["build", a.name, b.name, "-o=eq_out"], "eq_out", b"41\n"),
            (["build", a.name, b.name, "-oatt_out"], "att_out", b"41\n"),
            (["build", a.name, b.name, "--entry=alt", "-o", "entry_eq_out"], "entry_eq_out", b"42\n"),
            (["build", a.name, "--", b.name], "a.out", b"41\n"),
        ):
            with self.subTest(cli_build_parity=args):
                out = self.root / out_name
                out.unlink(missing_ok=True)
                native = self.invoke(*args, PATH=self.bin)
                self.assertEqual(subprocess.check_output([out], cwd="/", timeout=10), expected)
                got = out.read_bytes(), out.stat().st_mode, native.stdout, native.stderr
                out.unlink()
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, check=True, timeout=10)
                self.assertEqual(got, (out.read_bytes(), out.stat().st_mode, cli.stdout, cli.stderr))
                out.unlink()

        for args, status in (
            (["build", a.name, "--help"], 0),
            (["check", bad.name, "--version"], 2),
            (["build", a.name, b.name, "-o", "dd_out", "--"], 2),
            (["build", a.name, "--", dash.name], 2),
        ):
            with self.subTest(cli_exact_parity=args):
                native = self.invoke(*args, status=status, PATH=self.bin)
                cli = subprocess.run([sys.executable, "-EsB", BIN.parent / "tools/cli.py", *args],
                                     cwd=self.root, env={"GORDONC": self.bin / "gordonc"},
                                     capture_output=True, timeout=10)
                self.assertEqual((native.returncode, native.stdout, native.stderr),
                                 (cli.returncode, cli.stdout, cli.stderr))

        # Python-free fast paths and deliberate legacy passthrough stay intact with PATH="missing".
        for args, out_name, expected in (
            (["build", a.name, b.name, "-o", "fast_after"], "fast_after", b"41\n"),
            (["build", "-o", "fast_before", a.name, b.name], "fast_before", b"41\n"),
            (["build", a.name, b.name, "--entry", "alt", "-o", "fast_entry"], "fast_entry", b"42\n"),
            (["build", a.name, b.name, "-g", "-o=fast_dbg_eq"], "fast_dbg_eq", b"41\n"),
            (["build", a.name, "-o", "legacy_intermix", b.name], "legacy_intermix", b"41\n"),
        ):
            with self.subTest(python_free=args):
                out = self.root / out_name
                self.invoke(*args, PATH="missing")
                self.assertEqual(subprocess.check_output([out], cwd="/", timeout=10), expected)
                if "-g" in args:
                    self.assertIn(os.fsencode(a), out.read_bytes())
                    self.assertIn(os.fsencode(b), out.read_bytes())
                out.unlink()

        # Invalid source-first usage still returns exit code 2 without Python.
        self.invoke("build", a.name, "-o", status=2, PATH="missing")
        self.invoke("build", a.name, "--bogus", status=2, PATH="missing")


if __name__ == "__main__":
    unittest.main()
