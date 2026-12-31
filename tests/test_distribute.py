"""Exercise portable releases without requiring a cross-compilation toolchain."""

from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import build
from gordon import targets, toolchain
from gordon.binary import check_format
from tools import distribute


@unittest.skipUnless((build.BIN / "gordonc").is_file(), "build bin/gordonc first")
class PortableDistributionTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(prefix="gordon portable "))
        self.root = Path(directory).resolve()
        source = self.root / "source"
        build.copy_release(source)
        self.enterContext(patch.multiple(build, ROOT=source, BIN=source / "bin", BUILD=source / "build"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_mixed_hosts_use_the_release_manifest_and_reproduce_both_formats(self):
        def link(source, output, target):
            self.assertFalse(target in targets.DIRECT and not target.endswith("-windows"),
                             f"{target} packaging must not invoke a C driver")
            output.write_text(f"{target} {build.fingerprint(source)}")

        self.enterContext(patch.object(distribute.targets, "build_c", link))
        hosts = ("x86_64-windows", "aarch64-macos", "aarch64-linux", "x86_64-macos",
                 "loongarch64-linux", "powerpc64le-linux", "riscv64-linux", "s390x-linux",
                 "i686-linux", "armv7-linux", "riscv32-linux", "x86_64-linux-musl", "aarch64-windows")
        distribute.distribute(hosts)
        archives = list(build.BUILD.glob("*.tar.gz"))
        windows = list(build.BUILD.glob("*.zip"))
        self.assertEqual(len(archives), 11)
        self.assertEqual(len(windows), 2)
        originals = {path: path.read_bytes() for path in (*archives, *windows)}
        (build.ROOT / "compiler/local.gd").write_text("invalid unpublished module")
        (build.ROOT / "tools/local.py").touch()
        (build.ROOT / "README.md").chmod(0o777)
        os.utime(build.ROOT / "README.md", (1, 1))
        distribute.distribute(reversed(hosts))
        for path, original in originals.items():
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(path.with_name(path.name + ".sha256").read_text(),
                             f"{hashlib.sha256(original).hexdigest()}  {path.name}\n")

        files = {p.relative_to(build.ROOT).as_posix() for p in build.release_files()}
        modules = sorted(Path("compiler") / name for name in build.RELEASE_INPUTS["compiler"].split())

        def direct_compiler(target, flag):
            expected = self.root / (target + targets.TARGETS[target].suffix)
            subprocess.run([build.BIN / "gordonc", flag, *modules, "build/runtime.gd", "-o", expected],
                           cwd=build.ROOT, check=True)
            check_format(expected, target)
            return expected.read_bytes()

        for target, flag in (("x86_64-linux-musl", None), ("aarch64-linux", "--emit-arm64-elf"),
                             ("i686-linux", "--emit-i686-elf"), ("armv7-linux", "--emit-armv7-elf"),
                             ("riscv32-linux", "--emit-riscv32-elf"), ("riscv64-linux", "--emit-riscv64-elf"),
                             ("loongarch64-linux", "--emit-loongarch64-elf"),
                             ("powerpc64le-linux", "--emit-powerpc64le-elf"),
                             ("s390x-linux", "--emit-s390x-elf"),
                             ("x86_64-macos", "--emit-x86_64-macho"),
                             ("aarch64-macos", "--emit-arm64-macho")):
            archive = next(path for path in archives if path.name.endswith(target + ".tar.gz"))
            prefix = archive.name.removesuffix(".tar.gz") + "/"
            with self.subTest(target=target), tarfile.open(archive) as package:
                self.assertEqual(package.getnames(), sorted(prefix + name for name in files))
                for member in package:
                    relative = Path(member.name.removeprefix(prefix))
                    self.assertEqual(member.mode, build.release_mode(relative), member.name)
                    self.assertEqual((member.mtime, member.uid, member.gid), (0, 0, 0))
                self.assertEqual(package.extractfile(prefix + "bin/gordon").read(),
                                 (build.ROOT / "bootstrap/portable.py").read_bytes())
                compiler = package.extractfile(prefix + "bin/gordonc").read()
                if flag:
                    self.assertEqual(compiler, direct_compiler(target, flag))
                else:
                    self.assertTrue(compiler.startswith(b"x86_64-linux-musl "))

        files.difference_update({"bin/gordon", "bin/gordonc"})
        files.update({"bin/gordon.exe", "bin/gordonc.exe"})
        for target, flag in (("x86_64-windows", "--emit-x86_64-pe"), ("aarch64-windows", "--emit-arm64-pe")):
            path = next(path for path in windows if path.stem.endswith(target))
            prefix = path.stem + "/"
            with self.subTest(target=target), zipfile.ZipFile(path) as package:
                self.assertEqual(package.namelist(), sorted(prefix + name for name in files))
                self.assertEqual(package.read(prefix + "bin/gordonc.exe"), direct_compiler(target, flag))
                self.assertTrue(package.read(prefix + "bin/gordon.exe").startswith(f"{target} ".encode()))
                for name in ("bin/gordonc.exe", "bin/gordon.exe"):
                    self.assertEqual(package.getinfo(prefix + name).external_attr >> 16 & 0o777, 0o755)

    def test_all_selects_one_portable_abi_per_host(self):
        with (patch.object(sys, "argv", ["distribute.py", "--all"]),
              patch.object(distribute, "distribute") as package):
            distribute.main()
        hosts, = package.call_args.args
        self.assertNotIn(targets.NATIVE, hosts)
        self.assertIn("x86_64-linux-musl", hosts)
        self.assertIn("loongarch64-linux", hosts)
        self.assertCountEqual((targets.TARGETS[host].triple for host in hosts),
                              (targets.TARGETS[host].triple for host in (*toolchain.ZIG_HOSTS, "riscv32-linux")))

    def test_direct_host_install_uses_the_bundled_compiler_without_a_linker(self):
        # Simulate host detection only. Inspect the installed executable without running it.
        launcher = build.BIN / "gordon"
        shutil.copyfile(build.ROOT / "bootstrap/portable.py", launcher)
        invoke = """import platform, runpy, sys
system, machine = sys.argv[1:3]
del sys.argv[1:3]
platform.system = lambda: system
platform.machine = lambda: machine
runpy.run_path(sys.argv.pop(1), run_name="__main__")
"""
        for system, machine, target in (("Darwin", "arm64", "aarch64-macos"),
                                        ("Darwin", "x86_64", "x86_64-macos"),
                                        ("Linux", "riscv32", "riscv32-linux"),
                                        ("Linux", "loongarch64", "loongarch64-linux")):
            with self.subTest(machine=machine):
                prefix = self.root / target
                subprocess.run([sys.executable, "-Ic", invoke, system, machine, launcher,
                                "install", "--locked", "--root", prefix],
                               cwd=build.ROOT / "examples/frequencies", check=True, stdout=subprocess.PIPE,
                               env={"PATH": "", "GORDON_CC": "missing", "GORDON_ZIG": "missing"})
                installed = prefix / "bin/frequencies"
                self.assertTrue(os.access(installed, os.X_OK))
                check_format(installed, target)

    def test_symlink_launcher_preserves_cwd_arguments_compiler_and_exit_status(self):
        shutil.copyfile(build.ROOT / "bootstrap/portable.py", build.BIN / "gordon")
        link = self.root / "gordon"
        link.symlink_to((build.BIN / "gordon").relative_to(self.root))
        (self.root / "python3").symlink_to(sys.executable)
        project = self.root / "my project"
        project.mkdir()
        for override in (None, "other compiler"):
            with self.subTest(override=override):
                env = {"PATH": str(self.root)}
                compiler = build.BIN / "gordonc"
                if override:
                    env["GORDONC"] = override
                    compiler = project / override
                compiler.write_text('#!/bin/sh\nprintf "%s\\n" "$GORDONC" "$PWD" "$@"\nexit 37\n')
                compiler.chmod(0o755)
                run = subprocess.run(["gordon", "check", "file name.gd"], cwd=project, env=env,
                                     text=True, capture_output=True)
                self.assertEqual(run.returncode, 37, run.stderr)
                self.assertEqual(run.stdout.splitlines(),
                                 [str(compiler), str(project), "--check", "file name.gd"])
