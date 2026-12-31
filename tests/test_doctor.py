"""Exercise the installed doctor command outside a working Gordan project."""

from ctypes.util import find_library
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"


class DoctorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gordan doctor ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tmp = self.root / "scratch"
        self.tmp.mkdir()
        (self.root / "python3").symlink_to(sys.executable)
        self.command = BIN / "gordan"

    def invoke(self, *args, status=0, **env):
        result = subprocess.run([self.command, "doctor", *args], cwd=self.root,
                                env=dict(PATH=self.root, TMPDIR=self.tmp, GORDAN_HOME=self.root / "home", **env),
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(list(self.tmp.iterdir()), [])
        return result.stdout

    def report(self, status=0, **env):
        data = json.loads(self.invoke("--json", status=status, **env))
        self.assertEqual(data["ok"], status == 0)
        return data["checks"]

    def test_real_program_without_build_tools_or_project_access(self):
        (self.root / "gordan.toml").write_text("invalid project")
        before = set(self.root.iterdir())
        checks = self.report(CC="custom-cc")
        for name in ("platform", "python", "compiler", "run", "std"):
            self.assertTrue(checks[name]["ok"], checks[name])
        self.assertIn(str(BIN / "gordanc"), checks["compiler"]["message"])
        self.assertFalse(checks["seed"]["ok"])
        self.assertFalse(checks["seed"]["required"])
        self.assertIn("custom-cc", checks["seed"]["message"])
        self.assertIn("Ready to build and run", self.invoke())
        self.assertEqual(set(self.root.iterdir()), before)

    def test_compiler_override_cannot_silently_fall_back(self):
        compiler = self.root / "other compiler"
        for state in ("missing", "not executable", "unrelated executable"):
            with self.subTest(state=state):
                if state == "not executable":
                    compiler.write_text("#!/bin/sh\necho 'other 1.0.0'\n")
                elif state == "unrelated executable":
                    compiler.chmod(0o755)
                checks = self.report(status=1, GORDANC=compiler.name)
                self.assertFalse(checks["compiler"]["ok"])
                self.assertIn(str(compiler), checks["compiler"]["message"])
                self.assertIn("GORDANC", checks["compiler"]["message"])
                self.assertNotIn("run", checks)

    def test_working_version_cannot_mask_compile_or_execution_failure(self):
        compiler = self.root / "custom"
        for action, diagnostic in (
            ("echo 'compile failed' >&2; exit 9", "compile failed"),
            ("echo 'fn main() { println(43); }' > wrong.gd; exec \"$REAL\" -o \"$2\" wrong.gd", "43"),
            ("echo 'fn main() -> i64 { println(42); return 5; }' > wrong.gd; "
             "exec \"$REAL\" -o \"$2\" wrong.gd", "exited with 5"),
        ):
            with self.subTest(action=action):
                compiler.write_text('#!/bin/sh\nif [ "$1" = "-o" ]; then\n' + action +
                                    '\nfi\nexec "$REAL" "$@"\n')
                compiler.chmod(0o755)
                checks = self.report(status=1, GORDANC=compiler.name, REAL=BIN / "gordanc")
                self.assertTrue(checks["compiler"]["ok"])
                self.assertFalse(checks["run"]["ok"])
                self.assertIn(diagnostic, checks["run"]["message"])
                self.assertFalse((self.root / "wrong.gd").exists())

    def test_broken_standard_library_and_unloadable_z3_are_optional(self):
        install = self.root / "install"
        self.command = install / "bin/gordan"
        self.command.parent.mkdir(parents=True)
        shutil.copy(BIN / "gordan", self.command)
        shutil.copy(BIN / "gordanc", self.command.parent)
        shutil.copytree(ROOT / "tools", install / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        for name in {find_library("z3") or "libz3.so.4", "libz3.so.4"}:
            (install / Path(name).name).touch()
        checks = self.report(LD_LIBRARY_PATH=install)
        for name in ("std", "verify"):
            self.assertFalse(checks[name]["ok"])
            self.assertFalse(checks[name]["required"])
        self.assertIn("libz3", checks["verify"]["message"])
        self.assertIn("GORDAN_Z3", checks["verify"]["message"])
        override = self.report(GORDAN_Z3=self.root / "missing library")["verify"]
        self.assertFalse(override["ok"])
        self.assertIn("GORDAN_Z3", override["message"])
        self.assertTrue(checks["run"]["ok"])

        (install / "std/src").mkdir(parents=True)
        shutil.copy(ROOT / "std/gordan.toml", install / "std")
        (install / "std/src/lib.gd").write_text("fn broken() { unknown(); }")
        std = self.report()["std"]
        self.assertFalse(std["ok"])
        self.assertIn("lib.gd", std["message"])
