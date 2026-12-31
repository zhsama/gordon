"""Run the installed bootstrap without a C compiler, Git or a writable toolchain."""

import hashlib
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(platform.system() == "Linux" and platform.machine() == "x86_64"
                     and (ROOT / "bin/gordanc").is_file(), "requires the Linux x86-64 toolchain")
class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordan bootstrap "))).resolve()
        self.install = self.root / "relocated tools"
        for folder in ("tools", "compiler"):
            shutil.copytree(ROOT / folder, self.install / folder, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("bin/gordan", "bin/gordanc", "build.py", "build/runtime.gd"):
            dest = self.install / name
            dest.parent.mkdir(exist_ok=True)
            shutil.copy(ROOT / name, dest)
        (self.root / "python3").symlink_to(sys.executable)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.compiler = self.install / "bin/gordanc"
        self.output = self.root / "my compiler"

    def invoke(self, *args, status=0, **env):
        result = subprocess.run([self.install / "bin/gordan", "bootstrap", *args], cwd=self.root,
                                env=dict(PATH=self.root, TMPDIR=self.scratch, **env),
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(list(self.scratch.iterdir()), [])
        return result

    def wrapper(self, action):
        path = self.root / "seed"
        path.write_text(f"""#!/usr/bin/env python3
import os, subprocess, sys
subprocess.run([{str(self.compiler)!r}, *sys.argv[1:]], check=True)
{action}
""")
        path.chmod(0o755)
        return path

    def test_read_only_install_uses_its_own_manifest_and_publishes_only_on_request(self):
        (self.install / "compiler/local.gd").write_text("not part of this release")
        (self.root / "build.py").write_text("raise RuntimeError('wrong manifest')")
        for path in [self.install, *self.install.rglob("*")]:
            path.chmod(path.stat().st_mode & 0o555)
        before = set(self.root.iterdir())
        initial = self.invoke()
        self.assertEqual(before, set(self.root.iterdir()))
        result = self.invoke("--backend", "native", "-o", self.output.name)
        self.assertIn("stage1 = stage2", result.stdout)
        self.assertEqual(initial.stdout, result.stdout)
        self.assertIn(hashlib.sha256(self.output.read_bytes()).hexdigest(), result.stdout)
        self.assertIn(b"gordanc ", subprocess.check_output([self.output, "--version"]))

    def test_a_different_first_generation_must_stabilize_by_stage_three(self):
        seed = self.wrapper("with open(sys.argv[sys.argv.index('-o') + 1], 'ab') as f: f.write(b'old')")
        result = self.invoke("-o", self.output, GORDANC=seed.name)
        self.assertIn("stage2 = stage3", result.stdout)
        self.assertIn(hashlib.sha256(self.output.read_bytes()).hexdigest(), self.invoke().stdout)

    def test_copying_itself_or_never_converging_cannot_pass_as_a_compiler(self):
        source = self.root / "copy.gd"
        seed = self.root / "copier"
        for extra, reason in (("", "probe"), ("!", "mismatch")):
            with self.subTest(extra=extra):
                source.write_text('fn main() { if argc() > 2 { '
                                  f'write_exe(arg(2), concat(read_file(arg(0)), "{extra}")); }} }}')
                subprocess.run([self.compiler, "-o", seed, source], check=True)
                result = self.invoke("-o", self.output, GORDANC=seed, status=1)
                self.assertIn(reason, result.stderr)
                self.assertFalse(self.output.exists())

    def test_changed_inputs_and_output_collisions_fail_closed(self):
        runtime = self.install / "build/runtime.gd"
        for path in (runtime, self.root / "seed", self.output):
            with self.subTest(path=path):
                seed = self.wrapper("with open(os.environ['CHANGE'], 'ab') as f: f.write(b'\\n')")
                result = self.invoke("-o", self.output, GORDANC=seed, CHANGE=path, status=1)
                if path != self.output:
                    self.assertIn("changed", result.stderr)
                    self.assertFalse(self.output.exists())
        self.assertEqual(self.output.read_bytes(), b"\n")
        original = self.compiler.read_bytes()
        for path in (self.compiler, self.root / "new.gd"):
            self.invoke("-o", path, status=1)
        self.assertEqual(self.compiler.read_bytes(), original)
        self.assertFalse((self.root / "new.gd").exists())
