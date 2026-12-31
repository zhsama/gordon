"""Link independent C callers against staged library exports."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gordon.library import build_library
from gordon.targets import HOST, TARGETS, WASI
from gordon.toolchain import find_zig

CC = shutil.which(os.environ.get("GORDON_CC", "cc"))
ZIG = find_zig()

SOURCE = """
#include <math.h>
#include <setjmp.h>

static _Thread_local jmp_buf escape;

#if defined(_WIN32) && defined(GORDON_SHARED)
__declspec(dllexport)
#endif
double probe(double x, double y, double z) {
    if (setjmp(escape)) return -1;
    if (x < 0) longjmp(escape, 1);
    return sin(x * y + z);
}
"""

CALLER = """
#if defined(_WIN32) && defined(GORDON_SHARED)
__declspec(dllimport)
#endif
double probe(double, double, double);

int main(void) {
    if (probe(-1, 0, 0) != -1) return 1;
    // The product rounds to 2^54 before subtraction. Fusing would leave -1.
    return probe(134217729., 134217727., -18014398509481984.) != 0;
}
"""


class LibraryDriverTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon, library ")))
        self.source = self.work / "gordon.c"
        self.source.write_text(SOURCE)
        self.caller = self.work / "caller.c"
        self.caller.write_text(CALLER)

    @unittest.skipUnless(CC and HOST in TARGETS, "requires a host C compiler")
    def test_host_caller_runs_after_relocating_the_export(self):
        self.enterContext(patch.dict(os.environ, GORDON_CC=CC, GORDON_ZIG="missing"))
        for kind in ("object", "shared"):
            with self.subTest(kind=kind):
                stage = self.work / kind
                stage.mkdir()
                library = build_library(self.source, stage, HOST, kind)
                app = stage / ("app" + TARGETS[HOST].suffix)
                if kind == "object":
                    flags = [library, "-lm"]
                    if HOST.endswith("-linux"):
                        subprocess.run([CC, "-shared", library, "-lm", "-o", stage / "embedded.so"], check=True)
                elif HOST.endswith("-windows"):
                    flags = ["-DGORDON_SHARED", stage / "gordon.lib"]
                elif HOST.endswith("-macos"):
                    flags = [library, "-Wl,-rpath,@loader_path"]
                else:
                    flags = [library, "-Wl,-rpath,$ORIGIN"]
                subprocess.run([CC, self.caller, *flags, "-o", app], check=True)
                moved = stage.rename(self.work / ("moved " + kind))
                subprocess.run([moved / app.name], check=True, timeout=10)

    @unittest.skipUnless(ZIG, "requires Zig")
    def test_zig_import_library_and_darwin_install_name(self):
        self.enterContext(patch.dict(os.environ, GORDON_ZIG=ZIG, GORDON_CC=""))
        for target in ("x86_64-windows", "aarch64-macos"):
            with self.subTest(target=target):
                stage = self.work / target
                stage.mkdir()
                library = build_library(self.source, stage, target, "shared")
                windows = target.endswith("-windows")
                app = stage / ("app" + TARGETS[target].suffix)
                subprocess.run([ZIG, "cc", "-target", TARGETS[target].triple, "-s", "-DGORDON_SHARED",
                                self.caller, stage / "gordon.lib" if windows else library, "-o", app],
                               check=True, timeout=300)
                self.assertIn(b"gordon.dll\0" if windows else b"@rpath/gordon.dylib\0", app.read_bytes())

    def test_unsupported_targets_explain_the_required_abi(self):
        with patch.dict(os.environ, GORDON_ZIG="missing", GORDON_CC=""):
            for kind in ("object", "shared"):
                with self.assertRaisesRegex(ValueError, "longjmp"):
                    build_library(self.source, self.work, WASI, kind)
            for target in ("aarch64-linux", "aarch64-linux-musl"):
                with self.assertRaisesRegex(ValueError, "glibc.*aarch64-linux-gnu"):
                    build_library(self.source, self.work, target, "shared")


if __name__ == "__main__":
    unittest.main()
