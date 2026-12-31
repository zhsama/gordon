"""Exercise distribution artifacts without bootstrapping or invoking the test runner again."""

from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import build


@unittest.skipUnless((build.BIN / "gordan").is_file(), "build bin/gordan first")
class DistributionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="gordan dist ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.source = self.root / "source"
        self.prefix = self.root / "installed tools"
        build.copy_release(self.source)
        self.enterContext(patch.multiple(build, ROOT=self.source, BUILD=self.source / "build"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_archive_content_metadata_and_checksum_are_reproducible(self):
        build.dist()
        archive = build.BUILD / f"{build.RELEASE}.tar.gz"
        original = archive.read_bytes()
        extras = (
            "compiler/local.gd", "tools/gordan/debug.py", "docs/notes.md", "tests/test_local.py",
            "examples/other/gordan.toml", "examples/stats/target/test.gd", "std/src/scratch.gd",
            "editors/vscode/node_modules/module/package.json", "editors/vscode/local.vsix",
            "editors/vscode/extra.js", "bench/results/local.json", "build/stage0",
        )
        for name in extras:
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"unpublished")
        for name, mode in (("bin/gordanc", 0o600), ("README.md", 0o777)):
            path = self.source / name
            path.chmod(mode)
            os.utime(path, (1, 1))
        build.dist()
        self.assertEqual(archive.read_bytes(), original)
        checksum = hashlib.sha256(original).hexdigest()
        self.assertEqual(archive.with_suffix(".gz.sha256").read_text(),
                         f"{checksum}  {archive.name}\n")
        with tarfile.open(archive) as package:
            names = package.getnames()
            self.assertEqual(names, sorted(set(names)))
            for member in package:
                name = str(Path(member.name).relative_to(build.RELEASE))
                self.assertTrue(member.isfile())
                self.assertEqual((member.uid, member.gid, member.mtime), (0, 0, 0))
                executable = name in {"bin/gordan", "bin/gordanc", "build.py", "gordan"}
                self.assertEqual(member.mode, 0o755 if executable else 0o644, name)
            for name in ("editors/vscode/extension.js", "editors/vscode/package-lock.json",
                         "editors/vscode/syntaxes/gordan.tmLanguage.json", "build/runtime.gd",
                         "examples/verified_search/tests/cli.py"):
                self.assertIn(f"{build.RELEASE}/{name}", names)

    def test_archive_keeps_the_tested_snapshot_when_sources_change_during_tests(self):
        snapshot = self.root / "tested"
        build.copy_release(snapshot)
        program = Path("compiler/main.gd")
        (self.source / program).write_bytes(b"untested change")
        build.dist(snapshot)
        with tarfile.open(build.BUILD / f"{build.RELEASE}.tar.gz") as package:
            self.assertEqual(package.extractfile(f"{build.RELEASE}/{program}").read(), (snapshot / program).read_bytes())

    def test_release_rejects_symlinked_inputs_including_parent_directories(self):
        for name in ("README.md", "tools/gordan"):
            with self.subTest(name=name):
                path = self.source / name
                moved = path.rename(self.root / path.name)
                path.symlink_to(moved)
                with self.assertRaisesRegex(SystemExit, "symlink"):
                    build.dist()
                path.unlink()
                moved.rename(path)

    def test_relocated_read_only_install_can_build_a_project_with_std(self):
        commands = self.prefix / "commands/bin"
        commands.mkdir(parents=True)
        (self.prefix / "bin").symlink_to("commands/bin")
        build.install(self.prefix)
        prefix = self.prefix.rename(self.root / "moved prefix")
        for path in [prefix, *prefix.rglob("*")]:
            if not path.is_symlink():
                path.chmod(path.stat().st_mode & 0o555)
        (self.root / "python3").symlink_to(sys.executable)
        env = {"PATH": f"{prefix}/bin:{self.root}", "GORDAN_HOME": str(self.root / "home")}

        def cli(*args, cwd=self.root):
            result = subprocess.run(["gordan", *args], cwd=cwd, env=env, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        checks = json.loads(cli("doctor", "--json"))["checks"]
        self.assertTrue(checks["std"]["ok"], checks["std"])
        self.assertFalse(checks["seed"]["ok"])
        self.assertIn(str(prefix / "lib" / build.RELEASE), checks["compiler"]["message"])
        cli("new", "sample")
        project = self.root / "sample"
        cli("add", "std", cwd=project)
        (project / "src/main.gd").write_text("fn main() { println(int_midpoint(-4, 10)); }\n")
        self.assertEqual(cli("run", "--locked", cwd=project), b"3\n")

    def test_uninstall_after_relocation_works_without_a_build_toolchain(self):
        build.install(self.prefix)
        prefix = self.prefix.rename(self.root / "moved")
        target = prefix / "lib" / build.RELEASE
        neighbor = prefix / "bin/other"
        neighbor.write_text("untouched")
        subprocess.run([prefix / "bin/gordan", "--version"], capture_output=True, check=True)
        result = subprocess.run([sys.executable, target / "build.py", "uninstall", "--prefix", prefix],
                                cwd=self.root, env={"PATH": "/nonexistent"}, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(target.exists())
        self.assertEqual(list(neighbor.parent.iterdir()), [neighbor])
        self.assertEqual(neighbor.read_text(), "untouched")

    def test_uninstall_refuses_unrecorded_files_edits_and_replaced_links(self):
        build.install(self.prefix)
        target = self.prefix / "lib" / build.RELEASE
        extra = target / "my project"
        extra.mkdir()
        with self.assertRaisesRegex(SystemExit, "changed"):
            build.uninstall(self.prefix)
        extra.rmdir()
        doc = target / "README.md"
        original = doc.read_bytes()
        doc.write_bytes(b"local edits")
        with self.assertRaisesRegex(SystemExit, "changed"):
            build.uninstall(self.prefix)
        self.assertEqual(doc.read_bytes(), b"local edits")
        doc.write_bytes(original)
        link = self.prefix / "bin/gordanc"
        link.unlink()
        link.symlink_to(sys.executable)
        with self.assertRaisesRegex(SystemExit, "unrelated command"):
            build.uninstall(self.prefix)
        self.assertTrue(link.samefile(sys.executable))
        self.assertTrue((link.parent / "gordan").is_file())

    def test_uninstall_restores_commands_when_retiring_the_tree_fails(self):
        build.install(self.prefix)
        with patch.object(Path, "rename", side_effect=PermissionError), self.assertRaises(PermissionError):
            build.uninstall(self.prefix)
        for name in ("gordan", "gordanc"):
            self.assertTrue((self.prefix / "bin" / name).is_file())
        build.uninstall(self.prefix)

    def test_unwritable_bin_does_not_leave_a_partial_install(self):
        commands = self.prefix / "bin"
        commands.mkdir(parents=True, mode=0o555)
        if os.access(commands, os.W_OK):
            self.skipTest("effective user can write to read-only directories")
        with self.assertRaises(PermissionError):
            build.install(self.prefix)
        self.assertFalse((self.prefix / "lib" / build.RELEASE).exists())
        commands.chmod(0o755)
        build.install(self.prefix)
        with self.assertRaisesRegex(SystemExit, "already installed"):
            build.install(self.prefix)
