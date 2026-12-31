"""Exercise the public package CLI with a recording compiler and isolated projects."""

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from gordon.artifacts import write_project
from gordon.packages import change_dependency, export, scaffold
from gordon.project import fingerprint, read_package, resolve, sources

REPO = Path(__file__).resolve().parents[1]
CLI = [sys.executable, REPO / "tools/cli.py"]

COMPILER = r'''#!/usr/bin/env python3
from pathlib import Path
import json, os, sys

args = sys.argv[1:]
with open(os.environ["LOG"], "a") as log:
    print(json.dumps(args), file=log)
if "--check" not in args:
    output = Path(args[args.index("-o") + 1])
    output.write_text("incomplete")
    if os.environ.get("FAIL_BUILD"):
        sys.exit(1)
    entry = args[args.index("--entry") + 1] if "--entry" in args else "main"
    program = 'import json, sys\n'
    if entry == "main":
        program += 'print(json.dumps(sys.argv[1:]))\n'
        program += 'sys.exit(17 if "--fail" in sys.argv else 0)\n'
    if "bad" in entry:
        program += "sys.exit(3)\n"
    output.write_text("#!/usr/bin/env python3\n" + program)
    output.chmod(0o755)
'''


class PortableProjectTests(unittest.TestCase):
    def test_existing_example_locks_match_without_rewriting_them(self):
        locks = [REPO / "std/gordon.lock", *sorted((REPO / "examples").glob("*/gordon.lock"))]
        self.assertGreaterEqual(len(locks), 7)
        for lock in locks:
            with self.subTest(project=lock.parent.relative_to(REPO).as_posix()):
                write_project(resolve(lock.parent), locked=True)

    def test_generated_files_and_local_dependencies_are_portable(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        app, lib = root / "app", root / "lib"
        scaffold(app, new=True, library=False, name=None)
        scaffold(lib, new=True, library=True, name=None)
        (lib / "src/Z.gd").write_bytes(b"fn extra() {}\n")
        change_dependency(app, None, lib)
        project = resolve(app)
        self.assertEqual(project.package.dependencies, {"lib": "../lib"})
        self.assertEqual([p.name for p in project.packages["lib"].files], ["Z.gd", "lib.gd"])
        lock = tomllib.loads((app / "gordon.lock").read_text("utf-8"))
        self.assertEqual(lock["package"][1]["path"], "../lib")
        snapshot = export(project, root / "export")
        self.assertEqual(snapshot.packages["lib"].checksum(), project.packages["lib"].checksum())
        for path in root.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"\r", path.read_bytes(), path)

    @unittest.skipUnless(os.name == "nt", "Windows drive and root semantics")
    def test_drives_are_allowed_for_external_build_inputs_only(self):
        root = REPO / "examples/stats"
        manifest = (root / "gordon.toml").read_text("utf-8")
        for path in (r"C:\lib", "C:lib", r"\lib", "/lib"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "relative path"):
                read_package(root, manifest + f"\nlib = {{ path = '{path}' }}\n")
        other_drive = Path("D:/" if root.drive.upper() == "C:" else "C:/")
        files = [root / "src/main.gd"]
        self.assertNotEqual(fingerprint(files, other_drive), fingerprint(files, root))


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gordon tests ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.compiler = self.root / "gordonc"
        self.compiler.write_text(COMPILER)
        self.compiler.chmod(0o755)
        self.log = self.root / "compiler.jsonl"

    def cli(self, *args, cwd=None, status=0, **extra):
        env = dict(os.environ, GORDONC=str(self.compiler), LOG=str(self.log), **extra)
        result = subprocess.run([*CLI, *args], capture_output=True, cwd=cwd or self.root,
                                env=env, text=True)
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        return result

    def create(self, name, lib=False):
        self.cli("new", name, "--lib" if lib else "--bin")
        return self.root / name

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_library_example_is_not_discovered_as_a_test_or_benchmark(self):
        for name in ("test-utils", "bench"):
            with self.subTest(name=name):
                lib = self.create(name, lib=True)
                self.assertEqual(len(self.cli("test", "--list", cwd=lib).stdout.splitlines()), 1)
                self.assertEqual(self.cli("bench", "--list", cwd=lib).stdout, "")

    def test_init_and_clean_protect_unowned_paths(self):
        app = self.root / "app"
        app.mkdir()
        (app / ".gitignore").write_text("mine")
        self.cli("init", cwd=app)
        self.assertEqual((app / ".gitignore").read_text(), "mine")
        main = app / "src/main.gd"
        main.write_text("mine")
        self.cli("init", "--lib", cwd=app, status=1)
        self.cli("new", "app", status=1)
        self.assertEqual(main.read_text(), "mine")
        self.assertFalse((app / "src/lib.gd").exists())
        target = app / "target/gordon"
        target.mkdir(parents=True)
        output = target / "app"
        output.write_text("mine")
        self.cli("build", cwd=app, status=1)
        self.cli("clean", cwd=app)
        self.assertEqual(output.read_text(), "mine")
        output.rename(target / "notes")
        self.cli("build", cwd=app)
        output.write_text("edited")
        self.cli("clean", cwd=app, status=1)
        self.cli("build", cwd=app, status=1)
        self.assertEqual(output.read_text(), "edited")
        output.unlink()
        self.cli("build", cwd=app)
        self.cli("clean", cwd=app)
        self.assertFalse(output.exists())
        self.assertEqual((target / "notes").read_text(), "mine")

    def test_non_identifier_directory_can_keep_its_name(self):
        directory = "我的 项目"
        self.assertIn("--name", self.cli("new", directory, status=1).stderr)
        self.assertFalse((self.root / directory).exists())
        self.cli("new", directory, "--name", "hello")
        self.assertEqual(read_package(self.root / directory).name, "hello")

    def test_refuse_symlinks_and_unsafe_names(self):
        self.cli("new", "unsafe", "--name", "../name", status=1)
        self.assertFalse((self.root / "unsafe").exists())
        app = self.create("app")
        out = self.root / "outside"
        out.mkdir()
        (app / "target").symlink_to(out)
        self.cli("build", cwd=app, status=1)
        self.cli("clean", cwd=app, status=1)
        self.assertEqual(list(out.iterdir()), [])
        (app / "src/borrowed.gd").symlink_to(self.compiler)
        self.cli("package", cwd=app, status=1)
        with self.assertRaises(ValueError):
            sources(app)
        (app / "src/borrowed.gd").unlink()
        (app / "gordon.lock").unlink()
        (app / "gordon.lock").symlink_to(self.compiler)
        self.cli("lock", cwd=app, status=1)
        self.assertEqual(self.compiler.read_text(), COMPILER)
        (app / "loop").symlink_to("loop")
        self.cli("add", "loop", cwd=app, status=1)
        with (app / "gordon.toml").open("a") as manifest:
            manifest.write('dep = { path = "loop" }\n')
        with self.assertRaises((OSError, ValueError)):
            sources(app)

    def test_source_discovery_handles_special_entries_and_deterministic_order(self):
        app = self.create("ordered")
        for rel in ("y.gd", "Z.gd", "a.gd", "sub/Z.gd", "sub/a.gd", "Sub2/a.gd", "dir.gd/inner.gd"):
            target = app / "src" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("fn helper() {}\n")
        expected = [p.relative_to(app / "src").as_posix() for p in sources(app)]
        self.assertEqual(
            expected,
            ["Sub2/a.gd", "Z.gd", "a.gd", "dir.gd/inner.gd", "main.gd", "sub/Z.gd", "sub/a.gd", "y.gd"],
        )
        self.cli("lock", cwd=app)

        probe = self.root / "symlink_probe"
        try:
            probe.symlink_to("symlink_probe")
            can_symlink = probe.is_symlink()
        except OSError:
            can_symlink = False
        finally:
            probe.unlink(missing_ok=True)

        if can_symlink:
            (app / "src/loop").symlink_to("loop")
            self.cli("lock", cwd=app)
            (app / "src/loop").unlink()

            # Symlinked directory (even with a .gd suffix) is rejected as a symlink.
            outside = self.root / "outside_dir"
            outside.mkdir()
            (app / "src/sublink.gd").symlink_to(outside, target_is_directory=True)
            self.assertIn("refusing symlink", self.cli("lock", cwd=app, status=1).stderr)
            (app / "src/sublink.gd").unlink()

            # .gd symlink loop is rejected as a non-regular file, not an OSError.
            (app / "src/bad.gd").symlink_to("bad.gd")
            self.assertIn("regular file", self.cli("lock", cwd=app, status=1).stderr)
            (app / "src/bad.gd").unlink()

        # Non-regular .gd entry (FIFO) is rejected as a non-regular file.
        if hasattr(os, "mkfifo"):
            fifo = app / "src/pipe.gd"
            os.mkfifo(fifo)
            self.assertIn("regular file", self.cli("lock", cwd=app, status=1).stderr)
            fifo.unlink()

        # Unreadable symlink target: non-.gd ignored, .gd rejected as non-regular file.
        if can_symlink and os.name == "posix" and os.geteuid() != 0:
            secret = self.root / "secret_dir"
            secret.mkdir()
            (secret / "hidden").write_text("x")
            secret.chmod(0o000)
            self.addCleanup(secret.chmod, 0o755)
            (app / "src/note_link").symlink_to(secret / "hidden")
            self.cli("lock", cwd=app)
            (app / "src/note_link").unlink()
            (app / "src/bad.gd").symlink_to(secret / "hidden")
            self.assertIn("regular file", self.cli("lock", cwd=app, status=1).stderr)
            (app / "src/bad.gd").unlink()

    def test_manifest_validation_and_read_only_commands(self):
        app = self.create("app")
        self.cli("tree", cwd=app)
        self.cli("metadata", cwd=app)
        self.cli("test", "--list", cwd=app)
        self.cli("run", ".", cwd=app, status=1)
        self.assertFalse((app / "gordon.lock").exists())
        manifest = app / "gordon.toml"
        original = manifest.read_text()
        for entry in ['bad = "1.0"', 'bad = { path = "/etc" }',
                      'bad = { path = "one" }\nbad = { path = "two" }']:
            with self.subTest(entry=entry):
                manifest.write_text(original + entry)
                self.cli("lock", cwd=app, status=1)
                self.assertFalse((app / "gordon.lock").exists())
        self.assertFalse(self.log.exists())

    def test_edit_round_trip_and_graph_errors_are_non_destructive(self):
        a = self.create("a", lib=True)
        b = self.create("b", lib=True)
        doc = a / "gordon.toml"
        original = doc.read_text().replace("[dependencies]", "[dependencies] # keep this")
        doc.write_text(original)
        self.cli("add", "--path", "../b", cwd=a)
        added = doc.read_bytes()
        self.cli("add", "b", "--path", "../b", cwd=a, status=1)
        self.assertEqual(doc.read_bytes(), added)
        before = (b / "gordon.toml").read_bytes()
        result = self.cli("add", "../a", cwd=b, status=1)
        self.assertIn("cycle", result.stderr)
        self.assertEqual((b / "gordon.toml").read_bytes(), before)
        self.assertFalse((b / "gordon.lock").exists())
        b.rename(self.root / "gone")
        self.cli("remove", "b", cwd=a)
        self.assertEqual(doc.read_text(), original)

    def test_conflicting_transitive_dependencies(self):
        app = self.create("app")
        self.create("common", lib=True)
        dep = self.create("dep", lib=True)
        self.cli("new", "copy", "--name", "common", "--lib")
        self.cli("add", "../copy", cwd=dep)
        self.cli("add", "../common", cwd=app)
        result = self.cli("add", "../dep", cwd=app, status=1)
        self.assertIn("conflicting paths", result.stderr)
        self.assertNotIn("dep =", (app / "gordon.toml").read_text())

    def test_failed_lock_write_preserves_manifest_and_previous_lock(self):
        app = self.create("app")
        dep = self.create("dep", lib=True)
        self.cli("lock", cwd=app)
        files = [app / "gordon.toml", app / "gordon.lock"]
        original = [path.read_bytes() for path in files]
        write = Path.write_bytes

        def fail_lock(path, data):
            if path.name == "gordon.lock":
                raise OSError("no space left")
            return write(path, data)

        with patch.object(Path, "write_bytes", fail_lock), self.assertRaises(OSError):
            change_dependency(app, None, dep)
        self.assertEqual([path.read_bytes() for path in files], original)
        self.cli("tree", "--locked", cwd=app)

    def test_locked_tracks_transitive_content_and_allows_root_edits(self):
        app = self.create("app")
        dep = self.create("dep", lib=True)
        common = self.create("common", lib=True)
        self.cli("build", "--locked", cwd=app, status=1)
        self.assertFalse((app / "gordon.lock").exists())
        self.cli("add", "../common", cwd=dep)
        self.cli("add", "../dep", cwd=app)
        self.cli("add", "../common", cwd=app)
        self.assertIn("(*)", self.cli("tree", cwd=app).stdout)
        self.assertEqual(len(sources(app)), 3)
        lock = app / "gordon.lock"
        old = lock.read_bytes()
        self.assertNotIn(str(self.root), old.decode())
        self.assertEqual(len(tomllib.loads(old.decode())["package"]), 3)
        (app / "src/nested").mkdir()
        (app / "src/nested/extra.gd").write_text("fn other() {}")
        self.cli("build", "--locked", cwd=app / "src")
        compiler_sources = [p for p in self.calls()[0] if p.endswith(".gd")]
        self.assertEqual(compiler_sources, list(map(str, sources(app))))
        self.assertEqual(len(compiler_sources), 4)
        (common / "src/lib.gd").write_text("fn updated() {}")
        self.cli("build", "--locked", cwd=app, status=1)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(lock.read_bytes(), old)
        self.cli("update", cwd=app)
        self.assertNotEqual(lock.read_bytes(), old)
        self.cli("build", "--locked", cwd=app)
        self.assertEqual(len(self.calls()), 2)

    def test_cache_invalidation_and_failed_build_preserves_binary(self):
        app = self.create("app")
        self.cli("build", cwd=app)
        exe = app / "target/gordon/app"
        original = exe.read_bytes()
        result = self.cli("run", "--", "a b", "--fail", "tail.gd", cwd=app, status=17)
        self.assertEqual(json.loads(result.stdout), ["a b", "--fail", "tail.gd"])
        self.assertEqual(len(self.calls()), 1)
        self.compiler.write_text(COMPILER + "\n# new version\n")
        self.cli("build", cwd=app)
        self.assertEqual(len(self.calls()), 2)
        source = app / "src/main.gd"
        timestamp = source.stat().st_mtime_ns
        source.write_text(source.read_text().replace("world", "there"))
        os.utime(source, ns=(timestamp, timestamp))
        self.cli("build", cwd=app, status=1, FAIL_BUILD="yes")
        self.assertEqual(exe.read_bytes(), original)
        self.cli("build", cwd=app)
        self.assertEqual(len(self.calls()), 4)

    def test_library_suite_filters_and_aggregates_all_failures(self):
        dep = self.create("dep", lib=True)
        (dep / "src/extra.gd").write_text("fn test_hidden() {}")
        lib = self.create("lib", lib=True)
        self.cli("add", "../dep", cwd=lib)
        self.cli("build", cwd=lib)
        self.assertTrue({"--lib", "--check"} <= set(self.calls()[0]))
        self.cli("run", cwd=lib, status=1)
        (lib / "tests/more.gd").write_text(
            '// fn test_commented() {}\nfn test_bad1() {}\n'
            'fn // comment\ntest_bad2() { println("fn test_fake"); }')
        result = self.cli("test", "--list", "bad", cwd=lib)
        self.assertEqual(result.stdout.splitlines(), ["test_bad1", "test_bad2"])
        result = self.cli("test", cwd=lib, status=1)
        self.assertIn("1 passed, 2 failed", result.stdout)
        self.assertIn("test_lib_answer ... ok", result.stdout)
        self.assertNotIn("hidden", result.stdout)
        self.assertIn("1 passed, 0 failed", self.cli("test", "answer", cwd=lib).stdout)
        self.assertEqual(len(self.calls()), 4)

    def test_standalone_program_tests_and_bench(self):
        path = self.root / "program.gd"
        path.write_text("fn main() {}\nfn test_pass() {}\nfn bench_work() {}")
        result = self.cli("run", "program.gd", "--", "--locked", "--")
        self.assertEqual(json.loads(result.stdout), ["--locked", "--"])
        self.assertIn("1 passed", self.cli("test", "program.gd", "pass").stdout)
        self.assertIn("2 runs", self.cli("bench", "program.gd", "--iterations", "2").stdout)
        self.assertFalse((self.root / "target").exists())
        self.assertFalse((self.root / "gordon.lock").exists())

    def test_reproducible_archive_and_relocatable_offline_vendor(self):
        app = self.create("app")
        dep = self.create("dep", lib=True)
        self.create("common", lib=True)
        self.cli("add", "../common", cwd=dep)
        self.cli("add", "../dep", cwd=app)
        (app / ".env").write_text("do not include")
        (dep / "LICENSE").write_text("license")
        self.cli("package", "--locked", cwd=app)
        archive = app / "target/gordon/app-0.1.0.tar.gz"
        original = archive.read_bytes()
        with tarfile.open(archive) as tar:
            names = tar.getnames()
            self.assertIn("app-0.1.0/vendor/common/src/lib.gd", names)
            self.assertIn("app-0.1.0/vendor/dep/LICENSE", names)
            self.assertTrue(all(p.startswith("app-0.1.0/") and ".." not in p for p in names))
            self.assertNotIn("app-0.1.0/.env", names)
        self.cli("vendor", "../export", "--locked", cwd=app)
        self.cli("vendor", "../export", cwd=app, status=1)
        dep.rename(self.root / "removed")
        export = self.root / "export"
        metadata = json.loads(self.cli("metadata", "--locked", cwd=export).stdout)
        self.assertTrue(all(Path(p).is_relative_to(export) for p in metadata["sources"]))
        self.cli("package", "--locked", cwd=export)
        self.assertEqual((export / archive.relative_to(app)).read_bytes(), original)

    def test_legacy_manifest_and_lock_compatibility_conflicts_and_migration(self):
        # Legacy project (gordan.toml + gordan.lock) with legacy dependency works --locked
        # without rewriting gordan.lock or touching target/gordan/, even nested inside a Gordon project.
        outer = self.create("outer")
        legacy_dep = outer / "old_dep"
        (legacy_dep / "src").mkdir(parents=True)
        (legacy_dep / "gordan.toml").write_text('[package]\nname = "old_dep"\nversion = "0.1.0"\n')
        (legacy_dep / "src/lib.gd").write_text("fn old_dep_val() -> i64 { return 1; }\n")
        dep_checksum = fingerprint([legacy_dep / "gordan.toml", legacy_dep / "src/lib.gd"], legacy_dep)

        legacy = outer / "legacy"
        (legacy / "src").mkdir(parents=True)
        manifest_text = (
            '[package]\nname = "legacy"\nversion = "0.1.0"\n\n'
            '[dependencies]\nold_dep = { path = "../old_dep" }\n'
        )
        legacy_lock_text = (
            "# Generated by Gordan. Commit this file with your project.\n"
            "version = 1\n\n"
            '[[package]]\nname = "legacy"\nversion = "0.1.0"\nkind = "bin"\npath = "."\n'
            'dependencies = ["old_dep"]\n\n'
            '[[package]]\nname = "old_dep"\nversion = "0.1.0"\nkind = "lib"\npath = "../old_dep"\n'
            f'dependencies = []\nchecksum = "sha256:{dep_checksum}"\n'
        )
        (legacy / "gordan.toml").write_text(manifest_text)
        (legacy / "gordan.lock").write_text(legacy_lock_text)
        (legacy / "src/main.gd").write_text("fn main() { println(old_dep_val()); }\n")
        old_cache = legacy / "target/gordan/legacy"
        old_cache.parent.mkdir(parents=True)
        old_cache.write_bytes(b"old-gordan-binary")

        self.cli("build", "--locked", cwd=legacy / "src")
        self.assertEqual((legacy / "gordan.lock").read_text(), legacy_lock_text)
        self.assertFalse((legacy / "gordon.lock").exists())
        self.assertTrue((legacy / "target/gordon/legacy").is_file())
        self.assertEqual(old_cache.read_bytes(), b"old-gordan-binary")
        self.cli("clean", cwd=legacy)
        self.assertFalse((legacy / "target/gordon/legacy").exists())
        self.assertEqual(old_cache.read_bytes(), b"old-gordan-binary")

        # Editing the legacy dependency invalidates --locked (no silent bypass) and keeps gordan.lock intact.
        (legacy_dep / "src/lib.gd").write_text("fn old_dep_val() -> i64 { return 2; }\n")
        self.assertIn("stale", self.cli("check", "--locked", cwd=legacy, status=1).stderr)
        self.assertEqual((legacy / "gordan.lock").read_text(), legacy_lock_text)
        (legacy_dep / "src/lib.gd").write_text("fn old_dep_val() -> i64 { return 1; }\n")

        # Exporting/vendoring a legacy project emits canonical gordon.toml + gordon.lock.
        exported = self.root / "legacy_vendor"
        self.cli("vendor", exported, "--locked", cwd=legacy)
        self.assertTrue((exported / "gordon.toml").is_file())
        self.assertTrue((exported / "gordon.lock").read_text().startswith("# Generated by Gordon."))
        self.assertTrue((exported / "vendor/old_dep/gordon.toml").is_file())
        self.assertFalse((exported / "gordan.toml").exists())
        self.assertFalse((exported / "gordan.lock").exists())

        # init refuses to overwrite existing gordan.toml / gordan.lock.
        self.cli("init", cwd=legacy, status=1)
        self.assertFalse((legacy / "gordon.toml").exists())

        # Dual manifests (gordon.toml + gordan.toml) fail closed explicitly.
        (legacy / "gordon.toml").write_text(manifest_text)
        self.assertIn("conflicting manifests", self.cli("check", cwd=legacy, status=1).stderr)
        (legacy / "gordan.toml").unlink()

        # Mismatched lockfile (gordon.toml + leftover gordan.lock) fails closed.
        for cmd in (("check", "--locked"), ("build",), ("lock",)):
            self.assertIn("conflicting lockfile", self.cli(*cmd, cwd=legacy, status=1).stderr)
        self.assertEqual((legacy / "gordan.lock").read_text(), legacy_lock_text)
        self.assertFalse((legacy / "gordon.lock").exists())

        # Manual migration: renaming gordan.lock -> gordon.lock still fails --locked, then upgrades on 'gordon lock'.
        (legacy / "gordan.lock").rename(legacy / "gordon.lock")
        self.assertIn("stale", self.cli("check", "--locked", cwd=legacy, status=1).stderr)
        self.cli("lock", cwd=legacy)
        self.assertTrue((legacy / "gordon.lock").read_text().startswith("# Generated by Gordon."))
        self.cli("build", "--locked", cwd=legacy)

        # Output protection covers legacy manifest, lockfile and target/gordan cache paths.
        for bad_out in ("gordan.toml", "gordan.lock", "target/gordan/out"):
            self.cli("build", "--backend", "native", "-o", bad_out, cwd=legacy, status=1)
        self.assertEqual(old_cache.read_bytes(), b"old-gordan-binary")


@unittest.skipUnless(all((REPO / "bin" / name).is_file() for name in ("gordon", "gordonc")),
                     "native toolchain has not been built")
class NativeProjectTests(unittest.TestCase):
    def test_batch_preserves_names_arguments_process_state_and_failure_order(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="套件 示例 ")))
        cli = REPO / "bin/gordon"
        subprocess.run([cli, "init", "--lib", "--name", "example"], cwd=root, check=True, capture_output=True)
        source = root / "tests/smoke.gd"
        source.write_text("""
            var state:i64 = 0;
            fn case_label() -> str { return "private helper conflict"; }
            fn app::test_bad() -> i64 {
                state = 42;
                assert(argc() == 1);
                return 7;
            }
            fn app::test_good() {
                let path=arg(0);
                let label="test.app.test_good";
                assert(slice(path, len(path)-len(label), len(path)) == label);
                assert(state == 0 && argc() == 1);
                assert(case_label() == "private helper conflict");
            }
            fn app::test_panic() { panic("expected trap"); }
            fn test_last() { println(41 + 1); }
        """)

        def run(*flags):
            return subprocess.run([cli, "test", *flags], cwd=root, text=True, capture_output=True, timeout=10)

        batch = run()
        self.assertEqual(batch.returncode, 1, batch.stderr)
        self.assertIn("app::test_bad ... FAILED (exit 7)", batch.stdout, batch.stderr)
        self.assertIn("app::test_good ... ok", batch.stdout)
        self.assertIn("app::test_panic ... FAILED (exit 101)", batch.stdout)
        self.assertIn("42\ntest test_last ... ok", batch.stdout)
        self.assertIn("2 passed, 2 failed, 0 filtered out", batch.stdout)
        images = list((root / "target/gordon").glob("test.*"))
        self.assertEqual(len(images), 1)
        original = images[0].stat()
        self.assertEqual(run("--locked").stdout, batch.stdout)
        self.assertEqual(images[0].stat().st_mtime_ns, original.st_mtime_ns)
        separate = run("--locked", "--no-batch")
        self.assertEqual((separate.stdout, separate.stderr), (batch.stdout, batch.stderr))
        filtered = run("--locked", "app::")
        self.assertIn("1 passed, 2 failed, 1 filtered out", filtered.stdout)
        self.assertEqual(run("good").returncode, 0)

    def test_suite_checks_each_signature_before_running_any_case(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "bad.gd"
        for declaration in ("fn test_z(n:i64) {}", "fn test_z()->bool {return false;}"):
            source.write_text('fn test_first() { println("started"); }\n' + declaration)
            result = subprocess.run([REPO / "bin/gordon", "test", source], cwd=root, text=True,
                                    capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn("bad.gd:2:", result.stderr)
            self.assertIn("entry must take no parameters", result.stderr)

    def test_launcher_uses_library_and_isolates_failed_entries(self):
        temp = tempfile.TemporaryDirectory(prefix="native project ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        app = root / "app"

        def cli(*args, cwd=app, status=0):
            result = subprocess.run([REPO / "bin/gordon", *args], cwd=cwd,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, status, result.stdout + result.stderr)
            return result.stdout

        cli("new", "numbers", "--lib", cwd=root)
        cli("test", cwd=root / "numbers")
        cli("new", "app", cwd=root)
        cli("add", "../numbers")
        (app / "src/main.gd").write_text("fn main() { println(numbers_answer()); println(arg(1)); }")
        self.assertEqual(cli("run", "--locked", "--", "input.gd"), "42\ninput.gd\n")
        (app / "tests").mkdir()
        (app / "tests/suite.gd").write_text(
            "fn test_fail() -> i64 { return 3; }\nfn test_ok() { assert(numbers_answer() == 42); }")
        self.assertIn("1 passed, 1 failed", cli("test", "--locked", status=1))
        self.assertIn("1 passed, 0 failed", cli("test", "ok", "--locked"))


if __name__ == "__main__":
    unittest.main()
