"""Exercise workspace selection through the installed CLI in isolated directories."""

from ctypes.util import find_library
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"
CLI = BIN / "gordan"


@unittest.skipUnless(CLI.is_file() and (BIN / "gordanc").is_file(), "native toolchain has not been built")
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gordan workspace ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "ws"
        self.lib = self.package("libs/my lib", "numbers",
                                "fn answer() -> i64 ensures result == 42; { return 42; }")
        self.app = self.package("app", "demo", "fn main() { assert(answer() == 42); }", binary=True)
        self.depend(self.app, "numbers", "../libs/my lib")
        self.manifest = self.root / "gordan.toml"
        self.members("libs/my lib", "app")

    def package(self, directory, name, source, *, binary=False):
        path = self.root / directory
        (path / "src").mkdir(parents=True)
        (path / "gordan.toml").write_text(
            f'[package]\nname = "{name}"\nversion = "0.1.0"\n\n[dependencies]\n')
        (path / ("src/main.gd" if binary else "src/lib.gd")).write_text(source + "\n")
        return path

    def depend(self, package, name, path):
        with (package / "gordan.toml").open("a") as manifest:
            manifest.write(f'{name} = {{path = "{path}"}}\n')

    def members(self, *paths):
        self.manifest.write_text(f"[workspace]\nmembers = {json.dumps(paths)}\n")

    def cli(self, *args, cwd=None, status=0, **env):
        result = subprocess.run([CLI, *args], cwd=cwd or self.root, capture_output=True,
                                text=True, timeout=20, env={**os.environ, **env})
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_project_locks_output_and_clean_stay_with_selected_members(self):
        self.cli("build", "--workspace", "--locked", status=1)
        self.assertFalse((self.lib / "gordan.lock").exists())
        self.cli("lock", "--package", "demo", cwd=self.lib / "src")
        self.assertFalse((self.lib / "gordan.lock").exists())
        lock = self.app / "gordan.lock"
        records = tomllib.loads(lock.read_text())["package"]
        self.assertEqual([pkg["name"] for pkg in records], ["demo", "numbers"])
        self.cli("build", "--package=demo", "--locked")
        binary = self.app / "target/gordan/demo"
        self.assertTrue(binary.is_file())
        self.cli("lock", "--workspace")
        checked = self.cli("check", "--workspace", "--locked", cwd=self.app)
        self.assertEqual(checked.stdout.splitlines(), ["Checked lib numbers", "Checked bin demo"])
        original = lock.read_bytes()
        (self.lib / "src/lib.gd").write_text("fn answer() -> i64 { return 7; }\n")
        result = self.cli("check", "--workspace", "--locked", status=1)
        self.assertIn("stale", result.stderr)
        self.assertEqual(lock.read_bytes(), original)
        self.cli("build", "--workspace")
        self.assertNotEqual(lock.read_bytes(), original)
        self.cli("clean", "--package", "numbers")
        self.assertTrue(binary.exists())
        self.cli("clean", "--workspace")
        self.assertFalse(binary.exists())
        self.assertTrue(lock.exists())
        self.assertFalse((self.root / "target").exists())
        self.assertFalse((self.root / "gordan.lock").exists())

    def test_test_and_bench_flags_keep_project_scope_and_manifest_order(self):
        for pkg in (self.lib, self.app):
            (pkg / "tests").mkdir()
            (pkg / "tests/suite.gd").write_text(
                f"fn test_answer_{pkg.name.replace(' ', '_')}() {{ assert(answer() == 42); }}\n"
                "fn test_other() -> i64 { return 9; }\n")
        (self.app / "benches").mkdir()
        (self.app / "benches/sample.gd").write_text("fn bench_sample() { assert(answer() == 42); }")
        listing = self.cli("test", "--package", "demo", "--package", "numbers", "--list", "answer")
        self.assertEqual(listing.stdout.splitlines(), ["test_answer_my_lib", "test_answer_app"])
        self.assertFalse((self.lib / "gordan.lock").exists())
        self.assertFalse((self.app / "gordan.lock").exists())
        self.assertEqual(self.cli("test", "answer", "--workspace").stdout.count("1 passed"), 2)
        result = self.cli("bench", "--workspace", "--locked", "sample", "--iterations", "2")
        self.assertIn("2 runs", result.stdout)
        failed = self.cli("test", "--workspace", "--locked", "other", status=1)
        self.assertIn("FAILED (exit 9)", failed.stdout)
        self.assertNotIn("[test] demo", failed.stderr)

    def test_fmt_and_doc_do_not_follow_dependencies_or_write_root_files(self):
        lib = self.lib / "src/lib.gd"
        before = lib.read_bytes()
        app = self.app / "src/main.gd"
        unformatted = app.read_bytes()
        self.cli("fmt", "--package", "demo", "--check", status=1)
        self.assertEqual(app.read_bytes(), unformatted)
        self.cli("fmt", "--package", "demo")
        self.assertNotEqual(app.read_bytes(), unformatted)
        self.assertEqual(lib.read_bytes(), before)
        self.cli("fmt", "--workspace")
        self.cli("fmt", "--workspace", "--check")
        docs = self.cli("doc", "--workspace", "-o", "-").stdout
        self.assertLess(docs.index("## `answer`"), docs.index("## `main`"))
        self.cli("doc", "--package", "demo", "--output=api.md", cwd=self.lib)
        api = (self.app / "api.md").read_text()
        self.assertIn("## `main`", api)
        self.assertNotIn("## `answer`", api)
        self.assertFalse((self.lib / "api.md").exists())
        self.assertEqual(list(self.root.rglob("gordan.lock")), [])

    @unittest.skipUnless(find_library("z3"), "system Z3 unavailable")
    def test_verify_uses_selected_package_and_its_lock(self):
        self.cli("verify", "--workspace", "--locked", status=1)
        self.cli("lock", "--workspace")
        # Resolve explicit solver paths once at the invocation directory,
        # before entering the individual package directories.
        bad = self.cli("verify", "--workspace", "--locked", GORDAN_Z3="./missing-z3", status=1)
        self.assertIn(str(self.root / "missing-z3"), bad.stderr)
        verified = self.cli("verify", "--workspace", "--locked", "--total", "--timeout-ms=5000", "-j2")
        self.assertIn("main", verified.stdout)
        self.assertIn("answer", verified.stdout)
        self.cli("verify", "--package", "demo", "--function", "main", "--jobs", "2", "--emit-smt", "trace")
        self.assertTrue((self.app / "trace/report.json").is_file())
        self.cli("verify", "--package", "demo", "-ochecked")
        self.assertTrue(os.access(self.app / "checked", os.X_OK))
        self.assertFalse((self.root / "checked").exists())

    def test_validate_entire_selection_and_graph_before_writing(self):
        self.package("copy", "demo", "fn duplicate() {}")
        self.members("libs/my lib", "app", "copy")
        self.assertIn("duplicate", self.cli("lock", "--workspace", status=1).stderr)
        self.members("libs/my lib", "app", "./app")
        self.assertIn("duplicate", self.cli("lock", "--workspace", status=1).stderr)
        self.members("libs/my lib", "app")
        err = self.cli("lock", "--package", "demo", "--package", "app", status=1)
        self.assertIn("unknown workspace package", err.stderr)
        other = self.package("other", "other", "fn helper() {}")
        self.assertIn("not a member", self.cli("lock", "--workspace", cwd=other, status=1).stderr)
        self.members("app", "other")
        self.depend(other, "other", ".")
        self.assertIn("cycle", self.cli("lock", "--workspace", status=1).stderr)
        self.assertEqual(list(self.root.rglob("gordan.lock")), [])
        self.cli("lock", "--package", "demo")
        self.assertFalse((other / "gordan.lock").exists())

    def test_invalid_manifests_and_escaping_member_paths(self):
        outside = self.package("../outside", "outside", "fn external() {}")
        (self.root / "link").symlink_to(outside)
        (self.root / "alias").symlink_to("libs")
        (self.root / "empty").mkdir()
        for member in ("", ".", "../outside", str(outside), "link", "alias/my lib",
                       "missing", "libs/*", "empty", "app/src", 1, "bad\0path"):
            with self.subTest(member=member):
                self.members("app", member)
                self.cli("lock", "--workspace", status=1)
        for manifest in ('[workspace]\n', '[workspace]\nmembers = []',
                         '[workspace]\nmembers = "app"', '[workspace]\nmembers = ["app"]\n[package]',
                         '[workspace]\nmembers = ["app"]\nunknown = 1', '[workspace'):
            with self.subTest(manifest=manifest):
                self.manifest.write_text(manifest)
                self.cli("lock", "--workspace", status=1)
        self.assertEqual(list(self.root.parent.rglob("gordan.lock")), [])

    def test_explicit_paths_stdin_and_shared_or_escaping_outputs_are_rejected(self):
        for args in (("fmt", "--stdin"), ("fmt", "../app"), ("doc", "-"), ("verify", "."),
                     ("test", "src/main.gd"), ("build", "main.gd"), ("check", "-o", "other"),
                     ("bench", "--package", "demo")):
            with self.subTest(args=args):
                self.cli(args[0], "--workspace", *args[1:], status=2)
        self.cli("doc", "--workspace", "-o", "api.md", status=1)
        self.cli("verify", "--workspace", "--emit-smt", "shared", status=1)
        self.cli("verify", "--package", "demo", "-o", "same", "--emit-smt=same", status=1)
        (self.app / "link").symlink_to(self.lib)
        manifest = self.app / "gordan.toml"
        before = manifest.read_bytes()
        for path in ("../api.md", str(self.root / "api.md"), "link/api.md", "gordan.toml",
                     "gordan.lock", "tests.gd", "target/gordan/demo"):
            with self.subTest(output=path):
                self.cli("doc", "--package", "demo", "-o" + path, status=1)
        self.assertEqual(manifest.read_bytes(), before)
        self.assertEqual(list(self.root.rglob("api.md")), [])
        self.assertFalse((self.app / "same").exists())

    def test_fmt_cannot_edit_a_nested_project_or_an_unlisted_dependency(self):
        self.members("app")
        dependency = self.lib / "src/lib.gd"
        original = dependency.read_bytes()
        self.cli("fmt", "--workspace")
        self.assertEqual(dependency.read_bytes(), original)
        nested = self.package("app/tests/nested", "nested", "fn nested(){}")
        source = nested / "src/lib.gd"
        before = source.read_bytes()
        self.cli("fmt", "--workspace", status=1)
        self.assertEqual(source.read_bytes(), before)

    def test_later_member_cannot_be_redirected_during_a_command(self):
        outside = self.package("../outside", "other", "fn other() {}")
        compiler = self.root / "custom"
        compiler.write_text(
            '#!/bin/sh\nset -e\ncd "$WORKSPACE"\nmv app original\nln -s ../outside app\n')
        compiler.chmod(0o755)
        self.cli("check", "--workspace", status=1, GORDANC=str(compiler), WORKSPACE=str(self.root))
        self.assertTrue(self.app.is_symlink())
        self.assertFalse((outside / "gordan.lock").exists())

    def test_failure_status_relative_compiler_and_single_project_compatibility(self):
        compiler = self.root / "custom"
        compiler.write_text('#!/bin/sh\nexit 23\n')
        compiler.chmod(0o755)
        result = self.cli("check", "--workspace", status=23, GORDANC="./custom")
        self.assertIn("numbers", result.stderr)
        self.assertFalse((self.app / "gordan.lock").exists())
        for backend, driver in (("c", "GORDAN_CC"), ("llvm", "GORDAN_CLANG")):
            with self.subTest(backend=backend):
                self.cli("build", "--workspace", "--backend", backend, status=23,
                         **{driver: "./custom"})
        self.assertIn("--workspace", self.cli("clean", status=1).stderr)
        self.cli("check", cwd=self.app / "src")
        self.cli("run", "--", "--workspace", "--package", "missing", cwd=self.app)
        self.cli("check", "libs/my lib/src/lib.gd", "--lib")
        self.assertIn("--package NAME", self.cli("--help").stdout)
        self.assertIn("--workspace", self.cli("build", "--help").stdout)
        self.assertIn("--workspace", self.cli("verify", "--help").stdout)
        self.assertNotIn("--workspace", self.cli("doctor", "--help").stdout)

    def test_virtual_workspace_diagnostics_for_root_subdirs_and_non_workspace_commands(self):
        unlisted = self.root / "notes"
        unlisted.mkdir()
        for cmd in (("build",), ("build", "--locked"), ("check",), ("test", "--list"),
                    ("bench", "--list"), ("lock",), ("clean",)):
            for cwd in (self.root, unlisted):
                with self.subTest(cmd=cmd, cwd=cwd.name):
                    err = self.cli(*cmd, cwd=cwd, status=1).stderr
                    self.assertIn("is a virtual workspace", err)
        self.assertFalse((self.root / "gordan.lock").exists())
        self.assertFalse((self.root / "target").exists())

        # Non-workspace commands do not suggest --workspace/--package.
        for cmd in (("run",), ("tree",), ("metadata",), ("package",), ("add", "std"), ("remove", "foo")):
            with self.subTest(non_workspace_cmd=cmd):
                err = self.cli(*cmd, status=1).stderr
                self.assertIn("[package] needs name and version", err)
                self.assertNotIn("is a virtual workspace", err)

        # Escaped TOML [workspace] table key is still recognized as a virtual workspace.
        escaped = self.root / "escaped_ws"
        escaped.mkdir()
        (escaped / "gordan.toml").write_text('["\\u0077orkspace"]\nmembers = ["app"]\n')
        self.assertIn("is a virtual workspace", self.cli("build", cwd=escaped, status=1).stderr)

        # A regular package whose manifest mentions "workspace" in comments or name still builds.
        named = self.package("named_ws", "my_workspace", "fn main() {}", binary=True)
        (named / "gordan.toml").write_text(
            '# not a virtual workspace\n[package]\nname = "my_workspace"\nversion = "0.1.0"\n')
        self.cli("check", cwd=named)

        # A searchable-only (0o111) virtual workspace root still reports selection error, not EACCES.
        if os.name == "posix" and os.geteuid() != 0:
            self.root.chmod(0o111)
            self.addCleanup(self.root.chmod, 0o755)
            for cmd in (("build",), ("check",), ("test", "--list"), ("lock",)):
                with self.subTest(mode="0111", cmd=cmd):
                    self.assertIn("is a virtual workspace", self.cli(*cmd, status=1).stderr)


if __name__ == "__main__":
    unittest.main()
