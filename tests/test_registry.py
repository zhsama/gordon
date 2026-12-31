"""Exercise local releases and installation through the native launcher and compiler."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gordon import registry
from gordon.project import fingerprint, read_package

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "bin/gordon"
COMPILER = REPO / "bin/gordonc"


@unittest.skipUnless(CLI.is_file() and COMPILER.is_file(), "native toolchain has not been built")
class RegistryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="gordon registry ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.registry = self.root / "local registry"
        self.prefix = self.root / "prefix"
        self.env = dict(os.environ, GORDONC=str(COMPILER), HOME=str(self.root / "home"),
                        PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])

    def cli(self, *args, cwd=None, status=0):
        result = subprocess.run([CLI, *args], env=self.env, cwd=cwd or self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout if status == 0 else result.stderr

    def create(self, name, *, library=False):
        self.cli("new", name, "--lib" if library else "--bin")
        return self.root / name

    def publish_versions(self, project, *versions):
        manifest = project / "gordon.toml"
        template = manifest.read_text()
        current = read_package(project).version
        for version in versions:
            manifest.write_text(template.replace(f'version = "{current}"', f'version = "{version}"'))
            self.cli("publish", "--registry", self.registry, cwd=project)

    def with_releases(self):
        numbers = self.create("numbers", library=True)
        self.cli("publish", "--registry", self.registry, cwd=numbers)
        app = self.create("app")
        self.cli("add", "numbers@0.1.0", "--registry", self.registry, cwd=app)
        (app / "src/main.gd").write_text("fn main() { println(numbers_answer()); }")
        (numbers / "src/lib.gd").write_text("fn numbers_answer() -> i64 { return 49; }")
        self.cli("add", "std", cwd=numbers)
        self.publish_versions(numbers, "0.2.0")
        return app

    def test_search_and_ranges_order_stable_versions_numerically(self):
        numbers = self.create("numbers", library=True)
        versions = ["0.0.0", "0.0.3", "0.0.4", "0.2.9", "0.2.10", "0.3.0",
                    "1.2.3", "1.2.9", "1.2.10", "1.9.0", "1.10.0", "2.0.0", "10.0.0"]
        self.publish_versions(numbers, *reversed(versions))
        for invalid in ("1.11", "1.11.00", "1.11.0-alpha", "1.11.0+build"):
            (self.registry / "numbers" / invalid).mkdir()
        output = self.cli("search", "--registry", self.registry)
        self.assertEqual(output.splitlines(), [f"numbers@{version} (lib)" for version in versions])
        for requirement, expected in (("1.2.3", "1.2.3"), ("^1.2.3", "1.10.0"), ("~1.2.3", "1.2.10"),
                                      ("^0.2.3", "0.2.10"), ("~0.2.10", "0.2.10"),
                                      ("^0.0.3", "0.0.3"), ("~0.0.3", "0.0.4"), ("^0.0.0", "0.0.0")):
            with self.subTest(requirement=requirement):
                found = registry.lookup(self.registry, f"numbers@{requirement}")
                self.assertEqual(found.package.version, expected)

    def test_range_add_and_update_pin_exact_copies_for_offline_builds(self):
        numbers = self.create("numbers", library=True)
        self.publish_versions(numbers, "1.2.3", "1.2.10", "1.3.0")
        app = self.create("app")
        (app / "src/main.gd").write_text("fn main() { println(numbers_answer()); }")
        added = self.cli("add", "numbers@~1.2.3", "--registry", self.registry, cwd=app)
        self.assertIn("numbers@1.2.10", added)
        (numbers / "src/lib.gd").write_text("fn numbers_answer() -> i64 { return 49; }")
        self.publish_versions(numbers, "1.2.11", "1.10.0", "2.0.0")
        self.cli("update", cwd=app)
        self.assertIn("numbers v1.2.10", self.cli("tree", "--locked", cwd=app))
        self.assertEqual(self.cli("run", "--locked", cwd=app), "42\n")
        updated = self.cli("update", "numbers@^1.2.3", "--registry", self.registry, cwd=app)
        self.assertIn("1.2.10 -> 1.10.0", updated)
        for name in ("gordon.toml", "gordon.lock"):
            contents = (app / name).read_text()
            self.assertIn("vendor/numbers-1.10.0", contents)
            self.assertNotIn(self.registry.name, contents)
            self.assertNotIn("^1.2.3", contents)
        self.registry.rename(self.root / "offline")
        self.assertEqual(self.cli("run", "--locked", cwd=app), "49\n")

    def test_install_compiles_the_highest_matching_binary(self):
        app = self.create("app")
        for version in ("0.0.1", "0.0.2", "0.1.0"):
            (app / "src/main.gd").write_text(f'fn main() {{ println("{version}"); }}')
            self.publish_versions(app, version)
        installed = self.cli("install", "app@~0.0.1", "--locked", "--registry", self.registry,
                             "--root", self.prefix)
        self.assertIn("app@0.0.2", installed)
        self.assertEqual(subprocess.check_output([self.prefix / "bin/app"], cwd=self.root, text=True),
                         "0.0.2\n")

    def test_range_never_falls_back_from_a_corrupt_or_unsafe_highest_match(self):
        numbers = self.create("numbers", library=True)
        self.publish_versions(numbers, "1.0.0", "1.2.0")
        app = self.create("app")
        original = (app / "gordon.toml").read_bytes()
        add = ("add", "numbers@^1.0.0", "--registry", self.registry)
        highest = self.registry / "numbers/1.2.0"
        (highest / "package/src/lib.gd").write_text("fn modified() {}")
        self.assertIn("checksum mismatch for numbers@1.2.0", self.cli(*add, cwd=app, status=1))
        highest.rename(self.root / "damaged")
        highest.symlink_to(self.registry / "numbers/1.0.0")
        self.assertIn("without symlinks", self.cli(*add, cwd=app, status=1))
        self.assertEqual((app / "gordon.toml").read_bytes(), original)
        self.assertFalse((app / "gordon.lock").exists())
        self.assertFalse((app / "vendor").exists())

    def test_update_switches_direct_release_and_preserves_format_and_offline_copies(self):
        app = self.with_releases()
        other = self.create("other", library=True)
        self.cli("add", "--path", other, cwd=app)
        self.cli("add", "std", cwd=app)
        manifest = app / "gordon.toml"
        before = manifest.read_text().replace(
            'numbers = { path = "vendor/numbers-0.1.0" }',
            """'numbers' = {path='vendor/numbers-0.1.0'} # keep numbers-0.1.0""")
        original = before.replace("\n", "\r\n").encode()
        manifest.write_bytes(original)
        (self.root / "gordon.toml").write_text('[workspace]\nmembers = ["app", "other"]\n')
        old = app / "vendor/numbers-0.1.0/src/lib.gd"
        source = old.read_bytes()
        self.cli("update", "numbers@0.2.0", "--registry", self.registry.name, "--package", "app")
        self.assertEqual(manifest.read_bytes(), original.replace(b"numbers-0.1.0", b"numbers-0.2.0", 1))
        self.assertFalse((other / "gordon.lock").exists())
        self.assertEqual(old.read_bytes(), source)
        self.assertIn("(*)", self.cli("tree", "--locked", cwd=app))
        self.assertEqual(self.cli("run", "--locked", cwd=app), "49\n")
        for version in ("0.2.0", "0.1.0"):
            self.cli("update", f"numbers@{version}", "--registry", self.registry, cwd=app / "src")
        self.assertEqual(manifest.read_bytes(), original)
        self.assertTrue((app / "vendor/numbers-0.2.0/src/lib.gd").is_file())
        self.registry.rename(self.root / "offline")
        self.assertEqual(self.cli("run", "--locked", cwd=app), "42\n")

    def test_update_requires_valid_release_and_direct_vendored_dependency(self):
        app = self.with_releases()
        manifest = (app / "gordon.toml").read_bytes()
        lock = (app / "gordon.lock").read_bytes()
        update = ("numbers@0.2.0", "--registry", self.registry)
        for args in (update[:1], update[1:], (*update, "--locked"),
                     ("numbers@^0.2.0", "--registry", self.registry, "--locked")):
            self.cli("update", *args, cwd=app, status=2)
        for version in ("numbers", "numbers@latest", "numbers@0.2", "numbers@01.0.0",
                        "numbers@~0.2", "numbers@^0.02.0", "numbers@^^0.2.0",
                        "numbers@~0.2.0-rc.1", "numbers@^0.2.0+build"):
            error = self.cli("update", version, "--registry", self.registry, cwd=app, status=1)
            self.assertIn("expected an exact release", error)
        for spec, message in (("numbers@0.3.0", "release numbers@0.3.0 not found"),
                              ("numbers@^0.1.1", "no matching release for numbers@^0.1.1"),
                              ("numbers@~0.2.1", "no matching release for numbers@~0.2.1"),
                              ("unknown@0.1.0", "package unknown not found")):
            error = self.cli("update", spec, "--registry", self.registry, cwd=app, status=1)
            self.assertIn(message, error)
        self.assertEqual((app / "gordon.toml").read_bytes(), manifest)
        self.assertEqual((app / "gordon.lock").read_bytes(), lock)
        lib = self.create("wrapper", library=True)
        self.cli("add", "numbers@0.1.0", "--registry", self.registry, cwd=lib)
        client = self.create("client")
        self.cli("add", lib, cwd=client)
        self.assertIn("direct dependency", self.cli("update", *update, cwd=client, status=1))
        self.cli("add", lib / "vendor/numbers-0.1.0", cwd=client)
        self.assertIn("path dependency", self.cli("update", *update, cwd=client, status=1))
        self.assertFalse((client / "vendor").exists())
        self.cli("check", "--locked", cwd=client)

    def test_update_workspace_uses_the_callers_registry_for_each_member(self):
        app = self.with_releases()
        client = self.create("client", library=True)
        self.cli("add", "numbers@0.1.0", "--registry", self.registry, cwd=client)
        (self.root / "gordon.toml").write_text('[workspace]\nmembers = ["app", "client"]\n')
        self.cli("update", "numbers@0.2.0", "--workspace", "--registry", "../local registry", cwd=app)
        for member in (app, client):
            self.assertIn("numbers v0.2.0", self.cli("tree", "--locked", cwd=member))
        self.assertFalse((self.root / "gordon.lock").exists())

    def test_update_rejects_modified_copies_and_corrupt_release_without_relocking(self):
        app = self.with_releases()
        update = ("update", "numbers@0.2.0", "--registry", self.registry)
        files = [app / "gordon.toml", app / "gordon.lock"]
        original = [path.read_bytes() for path in files]
        source = app / "vendor/numbers-0.1.0/src/lib.gd"
        previous = source.read_bytes()
        source.write_text("fn numbers_answer() -> i64 { return 999; }")
        self.assertIn("stale", self.cli(*update, cwd=app, status=1))
        self.assertIn("999", source.read_text())
        source.write_bytes(previous)
        destination = app / "vendor/numbers-0.2.0"
        self.assertFalse(destination.exists())
        destination.mkdir()
        note = destination / "note"
        note.write_text("mine")
        self.assertIn("different content", self.cli(*update, cwd=app, status=1))
        self.assertEqual(note.read_text(), "mine")
        (self.registry / "numbers/0.2.0/package/src/lib.gd").write_text("fn broken() {}")
        self.assertIn("checksum", self.cli(*update, cwd=app, status=1))
        self.assertEqual([path.read_bytes() for path in files], original)

    def test_update_rolls_back_incompatible_project_and_conflicting_transitive_paths(self):
        app = self.with_releases()
        numbers = self.root / "numbers"
        (numbers / "src/lib.gd").write_text("fn renamed_answer() -> i64 { return 49; }")
        self.publish_versions(numbers, "0.2.1")
        update = ("update", "numbers@^0.2.0", "--registry", self.registry)
        files = [app / "gordon.toml", app / "gordon.lock"]
        for conflict in (False, True):
            if conflict:
                self.cli("add", "--path", REPO / "std", cwd=app)
            original = [path.read_bytes() for path in files]
            error = self.cli(*update, cwd=app, status=1)
            self.assertIn("conflicting paths" if conflict else "numbers_answer", error)
            self.assertEqual([path.read_bytes() for path in files], original)
            self.assertEqual(list((app / "vendor").iterdir()), [app / "vendor/numbers-0.1.0"])
            self.assertEqual(self.cli("run", "--locked", cwd=app), "42\n")

    def test_update_restores_both_files_if_lock_replacement_fails(self):
        app = self.with_releases()
        release = registry.lookup(self.registry, "numbers@0.2.0")
        files = [app / "gordon.toml", app / "gordon.lock"]
        original = [path.read_bytes() for path in files]
        replace = Path.replace

        def interrupt(path, destination):
            if destination == app / "gordon.lock":
                if after:
                    replace(path, destination)
                raise OSError("interrupted lock replacement")
            return replace(path, destination)

        for after in (False, True):
            with patch.object(Path, "replace", interrupt), self.assertRaisesRegex(OSError, "interrupted"):
                registry.import_library(app, release, lambda project: None, update=True)
            self.assertEqual([path.read_bytes() for path in files], original)
            self.assertEqual(list((app / "vendor").iterdir()), [app / "vendor/numbers-0.1.0"])
            self.cli("check", "--locked", cwd=app)

    def test_update_preserves_concurrent_edits_and_rolls_back_only_untouched_copies(self):
        app = self.with_releases()
        release = registry.lookup(self.registry, "numbers@0.2.0")
        note = app / "vendor/numbers-0.2.0/note"
        source = app / "src/main.gd"

        def edit_during_check(project):
            if project.package.root == app:
                source.write_text("fn main() { println(7); }")
                note.symlink_to(source)

        with self.assertRaisesRegex(ValueError, "changed during update"):
            registry.import_library(app, release, edit_during_check, update=True)
        self.assertTrue(note.is_symlink())
        self.assertEqual(note.read_text(), "fn main() { println(7); }")
        self.assertFalse(list((app / "vendor").glob("std-*")))
        self.assertIn("numbers v0.1.0", self.cli("tree", "--locked", cwd=app))

    def test_immutable_releases_and_relocatable_transitive_std(self):
        numbers = self.create("numbers", library=True)
        self.cli("add", "std", cwd=numbers)
        publish = ("publish", "--locked", "--registry", self.registry)
        self.cli(*publish, cwd=numbers)
        self.cli(*publish, cwd=numbers)
        (numbers / "src/lib.gd").write_text("fn numbers_answer() -> i64 { return 49; }")
        self.assertIn("different content", self.cli(*publish, cwd=numbers, status=1))
        manifest = numbers / "gordon.toml"
        manifest.write_text(manifest.read_text().replace('version = "0.1.0"', 'version = "0.2.0"'))
        self.cli("publish", "--registry", self.registry, cwd=numbers)
        moved = self.registry.rename(self.root / "moved")
        numbers.rename(self.root / "gone")
        found = self.cli("search", "NuM", "--registry", moved)
        self.assertIn("numbers@0.1.0", found)
        self.assertIn("numbers@0.2.0", found)
        self.assertEqual(self.cli("search", "other", "--registry", moved), "")

        app = self.create("app")
        self.cli("add", "numbers@0.1.0", "--registry", moved, cwd=app)
        self.cli("add", "std", cwd=app)
        self.assertIn("(*)", self.cli("tree", "--locked", cwd=app))
        self.cli("add", "numbers@0.2.0", "--registry", moved, cwd=app, status=1)
        moved.rename(self.root / "offline")
        (app / "src/main.gd").write_text("fn main() { println(int_max(numbers_answer(), 2)); }")
        relocated = app.rename(self.root / "relocated")
        self.assertEqual(self.cli("run", "--locked", cwd=relocated), "42\n")
        self.assertNotIn(str(self.root), (relocated / "gordon.lock").read_text())

    def test_broken_source_is_not_published_and_no_hooks_run(self):
        app = self.create("app")
        source = app / "src/main.gd"
        source.write_text("fn main() { missing(); }")
        self.cli("publish", "--registry", self.registry, cwd=app, status=1)
        self.assertFalse((self.registry / "app/0.1.0").exists())
        source.write_text('fn main() { write_file("ran", "yes"); println("ok"); }')
        self.cli("publish", "--registry", self.registry, cwd=app)
        self.cli("install", "app@0.1.0", "--root", self.prefix, "--registry", self.registry)
        self.assertFalse((app / "ran").exists())
        self.assertFalse((self.root / "ran").exists())
        binary = self.prefix / "bin/app"
        self.assertEqual(subprocess.check_output([binary], cwd=self.root, text=True), "ok\n")
        self.assertTrue((self.root / "ran").is_file())
        self.cli("uninstall", "app", "--root", self.prefix)
        self.assertFalse(binary.exists())

    def test_reject_damaged_or_non_self_contained_release_before_edit(self):
        lib = self.create("numbers", library=True)
        self.cli("publish", "--registry", self.registry, cwd=lib)
        release = self.registry / "numbers/0.1.0"
        source = release / "package"
        app = self.create("app")
        original = (app / "gordon.toml").read_bytes()
        add = ("add", "numbers@0.1.0", "--registry", self.registry)
        file = source / "src/lib.gd"
        file.write_text("fn tampered() {}")
        self.assertIn("checksum", self.cli(*add, cwd=app, status=1))
        file.unlink()
        file.symlink_to(lib / "src/lib.gd")
        self.cli(*add, cwd=app, status=1)
        file.unlink()
        file.write_text("fn other() {}")
        external = self.create("outside", library=True)
        with (source / "gordon.toml").open("a") as stream:
            stream.write('outside = { path = "' + os.path.relpath(external, source) + '" }\n')
        files = sorted(path for path in source.rglob("*") if path.is_file())
        (release / "sha256").write_text(fingerprint(files, source) + "\n")
        self.assertIn("escapes", self.cli(*add, cwd=app, status=1))
        self.assertEqual((app / "gordon.toml").read_bytes(), original)
        self.assertFalse((app / "gordon.lock").exists())
        self.assertFalse((app / "vendor").exists())

    def test_conflicting_dependency_preserves_existing_vendor_files(self):
        lib = self.create("numbers", library=True)
        self.cli("add", "std", cwd=lib)
        self.cli("publish", "--registry", self.registry, cwd=lib)
        app = self.create("app")
        self.cli("add", "std", cwd=app)
        source = next((app / "vendor").glob("std-*/src/lib.gd"))
        source.write_text("fn user_customization() {}")
        before = (app / "gordon.toml").read_bytes()
        self.cli("add", "numbers@0.1.0", "--registry", self.registry, cwd=app, status=1)
        self.assertEqual((app / "gordon.toml").read_bytes(), before)
        self.assertFalse((app / "vendor/numbers-0.1.0").exists())
        self.assertEqual(source.read_text(), "fn user_customization() {}")

    def test_install_never_clobbers_or_removes_unowned_files(self):
        app = self.create("app")
        install = ("install", "--root", self.prefix)
        uninstall = ("uninstall", "app", "--root", self.prefix)
        self.cli("install", cwd=app, status=2)
        self.assertFalse((self.root / "home").exists())
        self.prefix.mkdir()
        directory = self.prefix / "bin"
        directory.symlink_to(self.root)
        self.cli(*install, cwd=app, status=1)
        directory.unlink()
        directory.mkdir()
        binary = directory / "app"
        binary.write_text("mine")
        self.cli(*install, "--path", app, status=1)
        self.cli(*uninstall, status=1)
        self.assertEqual(binary.read_text(), "mine")
        binary.unlink()
        self.cli(*install, "--path", app, "--locked")
        self.assertEqual(subprocess.check_output([binary], cwd=self.root, text=True), "Hello, world!\n")
        self.cli(*uninstall)
        self.cli(*install, cwd=app)
        binary.write_text("edited")
        self.cli(*uninstall, status=1)
        self.assertEqual(binary.read_text(), "edited")

    def test_legacy_registry_release_and_install_receipt_boundaries(self):
        # A valid legacy Gordan release (gordan.toml + gordan.lock + sha256) passes add/install verification,
        # while a tampered lockfile still fails closed.
        app = self.create("app")
        release = self.registry / "oldlib/0.1.0"
        pkg_dir = release / "package"
        (pkg_dir / "src").mkdir(parents=True)
        (pkg_dir / "gordan.toml").write_text('[package]\nname = "oldlib"\nversion = "0.1.0"\n\n[dependencies]\n')
        (pkg_dir / "gordan.lock").write_text(
            "# Generated by Gordan. Commit this file with your project.\n"
            'version = 1\n\n[[package]]\nname = "oldlib"\nversion = "0.1.0"\n'
            'kind = "lib"\npath = "."\ndependencies = []\n'
        )
        (pkg_dir / "src/lib.gd").write_text("fn oldlib_answer() -> i64 { return 42; }\n")
        files = sorted((p for p in pkg_dir.rglob("*") if p.is_file()), key=lambda p: p.parts)
        (release / "sha256").write_text(fingerprint(files, pkg_dir) + "\n")

        self.assertIn("oldlib@0.1.0 (lib)", self.cli("search", "--registry", self.registry))
        self.cli("add", "oldlib@0.1.0", "--registry", self.registry, cwd=app)
        self.assertTrue((app / "vendor/oldlib-0.1.0/gordon.toml").is_file())
        (app / "src/main.gd").write_text("fn main() { println(oldlib_answer()); }\n")
        self.assertEqual(self.cli("run", "--locked", cwd=app), "42\n")

        # Legacy installed executable with .<name>.gordan-install receipt:
        # install refuses to overwrite binary or orphaned legacy receipt;
        # uninstall refuses modified binary or dual receipts, and safely removes unmodified legacy binary.
        from gordon.project import file_hash

        bin_dir = self.prefix / "bin"
        bin_dir.mkdir(parents=True)
        legacy_bin = bin_dir / "app"
        legacy_bin.write_text("legacy-exe")
        legacy_receipt = bin_dir / ".app.gordan-install"
        legacy_receipt.write_text(f"gordan-install-v1 app {file_hash(legacy_bin)}\n")

        self.cli("install", "--root", self.prefix, cwd=app, status=1)
        # Modified binary is refused by uninstall.
        legacy_bin.write_text("tampered")
        self.cli("uninstall", "app", "--root", self.prefix, status=1)
        self.assertEqual(legacy_bin.read_text(), "tampered")
        legacy_bin.write_text("legacy-exe")
        # Dual receipts are refused.
        new_receipt = bin_dir / ".app.gordon-install"
        new_receipt.write_text(f"gordon-install-v1 app {file_hash(legacy_bin)}\n")
        self.assertIn("conflicting install receipts", self.cli("uninstall", "app", "--root", self.prefix, status=1))
        new_receipt.unlink()
        # Unmodified legacy binary + legacy receipt uninstalls cleanly.
        self.cli("uninstall", "app", "--root", self.prefix)
        self.assertFalse(legacy_bin.exists())
        self.assertFalse(legacy_receipt.exists())
        # Orphaned legacy receipt without binary still blocks install.
        legacy_receipt.write_text("gordan-install-v1 app " + "0" * 64 + "\n")
        self.cli("install", "--root", self.prefix, cwd=app, status=1)
        self.assertFalse(legacy_bin.exists())

    def test_import_reuses_untouched_legacy_vendor_copy_and_rejects_modifications(self):
        # Publish helper@0.1.0 and helper@0.2.0 that both depend on std.
        helper = self.create("helper", library=True)
        self.cli("add", "std", cwd=helper)
        (helper / "src/lib.gd").write_text("fn helper_val() -> i64 { return int_max(40, 2); }\n")
        self.cli("publish", "--registry", self.registry, cwd=helper)
        (helper / "gordon.toml").write_text(
            (helper / "gordon.toml").read_text().replace('version = "0.1.0"', 'version = "0.2.0"')
        )
        (helper / "src/lib.gd").write_text("fn helper_val() -> i64 { return int_max(40, 49); }\n")
        self.cli("publish", "--registry", self.registry, cwd=helper)

        # Simulate a legacy project whose vendor/std-0.1.0 was created by old Gordan (gordan.toml).
        app = self.create("legacy_app")
        self.cli("add", "std", cwd=app)
        std_dir = app / "vendor/std-0.1.0"
        (std_dir / "gordon.toml").rename(std_dir / "gordan.toml")
        (app / "gordon.toml").rename(app / "gordan.toml")
        (app / "gordon.lock").unlink()
        self.cli("lock", cwd=app)
        self.assertTrue((app / "gordan.lock").read_text().startswith("# Generated by Gordan."))

        # Adding a library sharing std-0.1.0, updating it, and re-adding std all reuse the untouched legacy copy.
        self.cli("add", "helper@0.1.0", "--registry", self.registry, cwd=app)
        self.assertTrue((std_dir / "gordan.toml").is_file())
        self.assertFalse((std_dir / "gordon.toml").exists())
        self.assertTrue((app / "vendor/helper-0.1.0/gordon.toml").is_file())
        (app / "src/main.gd").write_text("fn main() { println(helper_val()); }\n")
        self.assertEqual(self.cli("run", "--locked", cwd=app), "40\n")

        self.cli("update", "helper@0.2.0", "--registry", self.registry, cwd=app)
        self.assertEqual(self.cli("run", "--locked", cwd=app), "49\n")

        self.cli("remove", "std", cwd=app)
        self.cli("add", "std", cwd=app)
        self.cli("check", "--locked", cwd=app)

        # Any modification, extra file, or dual-manifest entry in the legacy vendor copy is still rejected.
        extra = self.create("extra", library=True)
        self.cli("add", "std", cwd=extra)
        self.cli("publish", "--registry", self.registry, cwd=extra)
        before_manifest = (app / "gordan.toml").read_bytes()
        orig_std_toml = (std_dir / "gordan.toml").read_bytes()

        (std_dir / "gordan.toml").write_bytes(orig_std_toml + b"# edited\n")
        self.assertIn("different content", self.cli("add", "extra@0.1.0", "--registry", self.registry, cwd=app, status=1))
        self.assertFalse((app / "vendor/extra-0.1.0").exists())
        (std_dir / "gordan.toml").write_bytes(orig_std_toml)

        (std_dir / "extra.txt").write_text("untracked")
        self.assertIn("different content", self.cli("add", "extra@0.1.0", "--registry", self.registry, cwd=app, status=1))
        (std_dir / "extra.txt").unlink()

        (std_dir / "gordon.toml").mkdir()
        self.assertIn("different content", self.cli("add", "extra@0.1.0", "--registry", self.registry, cwd=app, status=1))
        (std_dir / "gordon.toml").rmdir()

        self.assertEqual((app / "gordan.toml").read_bytes(), before_manifest)


if __name__ == "__main__":
    unittest.main()
