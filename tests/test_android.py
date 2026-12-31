"""Check Android tool selection and exercise a configured NDK without running target code."""

import argparse
from contextlib import chdir
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from check_targets import add_runner_options, runner_for
from gordon import targets
from gordon.binary import check_android_library, check_format

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
BUILT = CLI.is_file() and (ROOT / "bin/gordonc").is_file()
DRIVERS = targets.ANDROID_ENV
TARGETS = ("x86_64-linux-android", "aarch64-linux-android", "armv7-linux-androideabi", "i686-linux-android")


class AndroidTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="android test "))).resolve()
        self.enterContext(patch.dict(os.environ, GORDON_ZIG="missing", GORDON_CC="missing", GORDON_CLANG="missing"))
        for key in DRIVERS:
            os.environ.pop(key, None)

    def cli(self, *args, status=0, **env):
        result = subprocess.run([CLI, *args], cwd=self.work, env={**os.environ, **env},
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_cross_checks_need_an_android_runner_even_for_the_host_cpu(self):
        cli = argparse.ArgumentParser()
        add_runner_options(cli)
        args = cli.parse_args([])
        args.qemu_aarch64 = sys.executable
        for target in TARGETS:
            with self.subTest(target=target):
                self.assertEqual(runner_for(args, target), (None, None))
        args = cli.parse_args(["--runner", f"{TARGETS[0]}={sys.executable}"])
        self.assertEqual(runner_for(args, TARGETS[0])[1], Path(sys.executable).absolute())
        self.assertEqual(runner_for(args, TARGETS[1]), (None, None))

    def test_workspace_paths_and_explicit_driver_precedence(self):
        self.enterContext(patch.object(targets, "HOST", "aarch64-macos"))
        tools = self.work / "ndk/toolchains/llvm/prebuilt/darwin-x86_64"
        clang = tools / "bin" / ("clang.exe" if os.name == "nt" else "clang")
        clang.parent.mkdir(parents=True)
        clang.touch(mode=0o755)
        member = self.work / "member"
        member.mkdir()
        with chdir(self.work):
            os.environ["ANDROID_NDK_ROOT"] = "ndk"
            with self.assertRaisesRegex(ValueError, "sysroot"):
                targets.android_driver()
            (tools / "sysroot").mkdir()
            os.environ["ANDROID_NDK_HOME"] = "ndk"
            os.environ["ANDROID_NDK_ROOT"] = "stale"
            with targets.absolute_drivers(), chdir(member):
                self.assertEqual(targets.android_driver(), [str(clang), f"--sysroot={tools / 'sysroot'}"])
            os.environ["GORDON_ANDROID_CLANG"] = "absent"
            with self.assertRaisesRegex(ValueError, "GORDON_ANDROID_CLANG"):
                targets.android_driver()
            os.environ["GORDON_ANDROID_CLANG"] = str(clang.relative_to(self.work))
            with targets.absolute_drivers(), chdir(member):
                self.assertEqual(targets.android_driver(), [str(clang)])

    @unittest.skipUnless(BUILT, "build the CLI first")
    def test_missing_ndk_and_unsupported_targets_do_not_replace_output(self):
        program = self.work / "main.gd"
        program.write_text("fn main() {}")
        image = self.work / "app"
        image.write_bytes(b"previous")
        for name in (*TARGETS, "armv7a-unknown-linux-android21", "aarch64-unknown-linux-android",
                     "armv7-unknown-linux-androideabi"):
            result = self.cli("build", program, "--target", name, "-o", image, status=1)
            self.assertIn("ANDROID_NDK_HOME", result.stderr)
        for name in ("aarch64-linux-android20", "i686-linux-android22", "armv7a-linux-androideabi35",
                     "x86_64-linux-android021", "armv7-linux-androideabihf"):
            self.cli("build", program, "--target", name, "-o", image, status=2)
        for name in ("i686-linux-android", "armv7a-linux-androideabi"):
            self.cli("build", program, "--target", name, "--backend=native", "-o", image, status=2)
        result = self.cli("run", program, "--target", "x86_64-linux-android", status=2)
        self.assertIn("--runner", result.stderr)
        self.assertEqual(image.read_bytes(), b"previous")

    @unittest.skipUnless(BUILT and os.name == "posix", "requires POSIX launcher")
    def test_wrong_driver_cannot_publish_host_elf_or_partial_bundle(self):
        driver = self.work / "wrong clang"
        driver.write_text('#!/bin/sh\nwhile [ "$1" != "-o" ]; do shift; done\ncp "$HOST_IMAGE" "$2"\n')
        driver.chmod(0o755)
        os.environ.update(GORDON_ANDROID_CLANG=str(driver), HOST_IMAGE=str(CLI))
        program = self.work / "main.gd"
        program.write_text("fn main() {} fn id(x:i64) -> i64 { return x; }")
        output = self.work / "app"
        output.write_bytes(b"previous")
        self.cli("build", program, "--target=x86_64-linux-android", "-o", output, status=1)
        self.assertEqual(output.read_bytes(), b"previous")
        for kind in ("object", "shared"):
            self.cli("export", program, "--target=x86_64-linux-android", "--kind", kind,
                     "--function", "id", "-o", "bundle", status=1)
            self.assertFalse((self.work / "bundle").exists())


@unittest.skipUnless(BUILT and any(os.environ.get(k) for k in DRIVERS), "configure an Android NDK")
class NdkTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="ndk link "))).resolve()
        self.enterContext(patch.dict(os.environ, GORDON_ZIG="missing", GORDON_CC="missing", GORDON_CLANG="missing"))
        self.enterContext(targets.absolute_drivers())

    def cli(self, *args):
        subprocess.run([CLI, *args], cwd=self.work, check=True, stdout=subprocess.PIPE, timeout=120)

    def test_android_only_matrix_does_not_probe_zig_or_execute_linux_elf(self):
        # Any accidental "zig version" invocation would fail with Python.
        cmd = [sys.executable, ROOT / "tools/check_targets.py", "--zig", sys.executable,
               "--target", "x86_64-linux-android", "--backend", "native"]
        proc = subprocess.run(cmd, cwd=self.work, text=True, check=True, capture_output=True, timeout=120)
        self.assertIn("FORMAT ONLY", proc.stdout)
        required = subprocess.run([*cmd, "--require-run"], cwd=self.work, text=True,
                                  capture_output=True, timeout=120)
        self.assertNotEqual(required.returncode, 0)
        self.assertIn("no supported runner", required.stderr)

    def test_build_relink_and_replay(self):
        source = ROOT / "tests/abi.gd"
        proof = ROOT / "examples/proofs/color.gd"
        for target in TARGETS:
            alias = ("armv7a-linux-androideabi" if target == "armv7-linux-androideabi" else target) + "21"
            for backend in ("llvm", "c", "native"):
                if backend == "native" and target not in targets.ASSEMBLY:
                    continue
                with self.subTest(target=target, backend=backend):
                    plan = targets.output_plan(target, backend)
                    flags = [] if backend == "llvm" else ["--backend", backend]
                    self.cli("build", source, "--target", alias, *flags, "-o", "app")
                    self.cli("build", source, plan.emit, "-o", "unit" + plan.extension)
                    self.cli("link", "unit" + plan.extension, "--target", target, "-o", "linked")
                    self.assertEqual((self.work / "app").read_bytes(), (self.work / "linked").read_bytes())
                    trace = self.work / f"{target}-{backend}"
                    self.cli("verify", proof, "--target", alias, *flags, "--allow-io", "--erase-contracts",
                             "--emit-smt", trace, "-o", "verified")
                    report = json.loads((trace / "report.json").read_bytes())
                    self.assertEqual((report["target"], report["backend"]), (target, backend))
                    self.cli("replay", trace, "--source", proof, "--binary", "verified")

    def test_pic_exports_link_to_independent_c_caller(self):
        (self.work / "lib.gd").write_text("fn pick(x:f64, a:vecf, i:i64) -> f64 { return x * a[i] - 1.0; }")
        caller = self.work / "caller.c"
        caller.write_text("""
#include "gordon.h"
#if !defined(__BIONIC__) || __ANDROID_API__ != 21 || defined(__ARM_PCS_VFP)
#error unexpected Android target
#endif
int main(void) {
    double a[] = {1.0 - 0x1p-27}, out;
    return gordon_pick(1.0 + 0x1p-27, a, 1, 0, &out) || out != 0.0;
}
""")
        for target in TARGETS:
            driver, _ = targets.compiler_driver(target, "c")
            for kind, name in (("object", "gordon.o"), ("shared", "gordon.so")):
                with self.subTest(target=target, kind=kind):
                    bundle = self.work / f"{target}-{kind}"
                    self.cli("export", "lib.gd", "--function", "pick", "--target", target, "--kind", kind,
                             "-o", bundle)
                    app = bundle / "caller"
                    subprocess.run([*driver, "-std=c11", "-fPIE", "-pie", *targets.ANDROID_LINK_FLAGS, "-I", bundle,
                                    caller, bundle / name, "-lm", "-o", app], check=True, timeout=120)
                    check_format(app, target)
                    if kind == "shared":
                        self.assertIn(b"gordon.so\0", app.read_bytes())
                        self.assertNotIn(os.fsencode(bundle), app.read_bytes())

    def test_loader_api_alignment_and_softfp_are_checked_on_real_images(self):
        source = ROOT / "tests/abi.gd"
        app = self.work / "app"
        target = "x86_64-linux-android"
        self.cli("build", source, "--target", target, "-o", app)
        with self.assertRaises(ValueError):
            check_format(app, "x86_64-linux")
        with self.assertRaises(ValueError):
            check_android_library(app, target, "shared")
        good = app.read_bytes()
        table, = struct.unpack_from("<Q", good, 32)
        size, count = struct.unpack_from("<HH", good, 54)
        headers = range(table, table + count * size, size)
        load = next(i for i in headers if struct.unpack_from("<I", good, i)[0] == 1)
        note = good.index(b"Android\0" + struct.pack("<I", 21))
        for offset, wrong in ((16, b"\x02"), (good.index(b"/system/bin/linker64"), b"!"),
                              (note, b"!"), (note + 8, b"\x16"), (load + 48, struct.pack("<Q", 4096))):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                app.write_bytes(good[:offset] + wrong + good[offset + len(wrong):])
                check_format(app, target)
        dynamic = next(i for i in headers if struct.unpack_from("<I", good, i)[0] == 2)
        offset, = struct.unpack_from("<Q", good, dynamic + 8)
        flags = good.index(struct.pack("<Q", 0x6FFFFFFB), offset)
        for tag, value in ((0x6FFFFFFB, 0), (22, 0), (30, 4)):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                data = bytearray(good)
                struct.pack_into("<QQ", data, flags, tag, value)
                app.write_bytes(data)
                check_format(app, target)
        # A second PT_NOTE pointing at the same identity is still ambiguous.
        second = next(i for i in headers if struct.unpack_from("<I", good, i)[0] == 0x6474E551)  # PT_GNU_STACK
        duplicate = bytearray(good)
        note_size = 20 + struct.unpack_from("<I", good, note - 8)[0]
        struct.pack_into("<II6Q", duplicate, second, 4, 4, note - 12, 0, 0, note_size, note_size, 4)
        app.write_bytes(duplicate)
        with self.assertRaisesRegex(ValueError, "Android API 21"):
            check_format(app, target)
        self.cli("build", source, "--target", "armv7a-linux-androideabi", "-o", app)
        data = bytearray(app.read_bytes())
        struct.pack_into("<I", data, 36, 0x05000400)
        app.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "softfp"):
            check_format(app, "armv7-linux-androideabi")
