"""Exercise package-owned C inputs through the public CLI, including relocated releases."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import unittest

from gordon.targets import host_driver
from gordon.toolchain import find_zig

if __package__:
    from .test_lsp import LspSession
else:
    from test_lsp import LspSession


BIN = Path(__file__).resolve().parents[1] / "bin"
BUILT = (BIN / "gordon").is_file() and (BIN / "gordonc").is_file()
CC, AR = shutil.which("cc"), shutil.which("ar")
SOURCE = "native/value part.c"
HEADER = "native/value.h"
MAIN = "fn main() { println(app_value() + total()); }"


def package(root, name, code, *, value=None, deps=(), library=False):
    path = root / name
    (path / "src").mkdir(parents=True)
    manifest = f'[package]\nname = "{name}"\nversion = "0.1.0"\n\n[dependencies]\n'
    for dep in deps:
        manifest += f'{dep} = {{ path = "../{dep}" }}\n'
    if value is not None:
        # Equal basenames in different packages must resolve to different files.
        manifest += f'\n[native]\nsources = ["{SOURCE}"]\nheaders = ["{HEADER}"]\n'
        (path / "native").mkdir()
        (path / HEADER).write_text(f"#define VALUE {value}\n")
        (path / SOURCE).write_text('#include <stdint.h>\n#include "value.h"\n'
                                   f'int64_t {name}_value(void) {{ return VALUE; }}\n')
        (path / "native/private.c").write_text("#error undeclared source\n")
        (path / "native/private.h").write_text("#error undeclared header\n")
        code = f'extern "C" fn {name}_value() -> i64;\n' + code
    (path / "gordon.toml").write_text(manifest)
    (path / ("src/lib.gd" if library else "src/main.gd")).write_text(code + "\n")
    return path


def libraries(root):
    package(root, "base", "", library=True, value=30)
    return package(root, "bridge", "fn total() -> i64 { return base_value() + bridge_value(); }",
                   library=True, value=10, deps=("base",))


@unittest.skipUnless(BUILT, "build the CLI first")
class NativePackages(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon native packages ")))

    def cli(self, *args, cwd=None, fail=False, **env):
        result = subprocess.run([BIN / "gordon", *args], text=True, cwd=cwd or self.root,
                                capture_output=True, timeout=120,
                                env={**os.environ, "GORDONC": BIN / "gordonc", **env})
        self.assertIn(result.returncode, (1, 2) if fail else (0,), f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr if fail else result.stdout

    def app(self):
        libraries(self.root)
        return package(self.root, "app", MAIN, value=2, deps=("bridge",))

    def test_metadata_and_execution_from_nested_directory(self):
        app = self.app()
        data = json.loads(self.cli("metadata", cwd=app / "src"))
        self.assertCountEqual([pkg["name"] for pkg in data["packages"]], ["base", "bridge", "app"])
        for pkg in data["packages"]:
            self.assertEqual(pkg["c_sources"], [SOURCE])
            self.assertEqual(pkg["c_headers"], [HEADER])
        self.assertTrue(all(name.endswith(".gd") for name in data["sources"]))
        self.assertFalse((app / "gordon.lock").exists())
        self.assertEqual(self.cli("-C", "app/src", "run", "--backend=c"), "42\n")

    @unittest.skipUnless(host_driver("llvm") or find_zig(), "requires Clang or Zig")
    def test_only_transitive_package_declares_c_and_auto_selects_llvm(self):
        base = package(self.root, "base", 'extern "C" fn answer() -> i64;', library=True)
        with (base / "gordon.toml").open("a") as manifest:
            manifest.write('\n[native]\nsources = ["wrapper.c", "impl.c"]\n')
        (base / "wrapper.c").write_text("#include <stdint.h>\nint impl(void);\nint64_t answer(void) { return impl(); }")
        (base / "impl.c").write_text("int impl(void) { return 42; }")
        package(self.root, "bridge", "fn total() -> i64 { return answer(); }", library=True, deps=("base",))
        app = package(self.root, "app", "fn main() { println(total()); }", deps=("bridge",))
        records = json.loads(self.cli("metadata", cwd=app))["packages"]
        provider = next(record for record in records if record["name"] == "base")
        self.assertEqual(provider["c_sources"], ["wrapper.c", "impl.c"])
        self.assertEqual(provider["c_headers"], [])
        self.assertEqual(self.cli("run", cwd=app, GORDON_CC="missing"), "42\n")
        self.assertEqual(self.cli("run", "--backend=native", "--locked", cwd=app), "42\n")

    @unittest.skipUnless(CC and AR, "requires cc and ar")
    def test_workspace_suites_combine_package_sources_with_explicit_inputs(self):
        app = self.app()
        (self.root / "gordon.toml").write_text('[workspace]\nmembers = ["bridge", "app"]\n')
        (app / "tests").mkdir()
        (app / "tests/calls.gd").write_text("fn test_total() { assert(total() + app_value() == 42); }\n"
                                            "fn test_base() { assert(base_value() == 30); }\n")
        (self.root / "bridge/tests").mkdir()
        (self.root / "bridge/tests/suite.gd").write_text("fn test_library() { assert(total() == 40); }")
        tests = self.cli("test", "--workspace", "--backend=native")
        for name in ("test_library", "test_total", "test_base"):
            self.assertIn(f"test {name} ... ok", tests)

        # Only the package C unit references bonus, so a one-pass linker needs the archive after it.
        subprocess.run([CC, "-x", "c", "-c", "-", "-o", "extra.o"], cwd=self.root, timeout=10,
                       input=b"int bonus(void) { return 7; }", check=True)
        subprocess.run([AR, "rcs", "extra file.a", "extra.o"], cwd=self.root, check=True, timeout=10)
        (app / SOURCE).write_text("#include <stdint.h>\nint bonus(void);\nint64_t app_value(void) { return bonus(); }")
        (app / "benches").mkdir()
        (app / "benches/call.gd").write_text("fn bench_call() { assert(total() + app_value() == 47); }")
        bench = self.cli("bench", "--package=app", "--backend=c", "--iterations=1", "--link", "extra file.a",
                         GORDON_CC=CC)
        self.assertIn("1 passed", bench)

    def test_locked_rebuilds_root_but_requires_review_of_transitive_c_and_headers(self):
        app = self.app()
        self.assertEqual(self.cli("run", "--backend=native", cwd=app), "42\n")
        lock = app / "gordon.lock"
        original = lock.read_bytes()
        (app / HEADER).write_text("#define VALUE 5\n")
        self.assertEqual(self.cli("run", "--backend=native", "--locked", cwd=app), "45\n")
        (app / SOURCE).write_text((app / SOURCE).read_text().replace("return VALUE", "return VALUE + 1"))
        base = self.root / "base"
        (base / "native/private.c").write_text("#error edited but not declared\n")
        self.assertEqual(self.cli("run", "--backend=native", "--locked", cwd=app), "46\n")
        self.assertEqual(lock.read_bytes(), original)
        for path in (base / HEADER, base / SOURCE):
            with self.subTest(path=path):
                content = path.read_bytes()
                path.write_bytes(content + b"\n")
                self.assertIn("stale", self.cli("check", "--locked", cwd=app, fail=True))
                self.assertEqual(lock.read_bytes(), original)
                path.write_bytes(content)

    def test_non_linking_commands_and_explicit_files_ignore_broken_c(self):
        app = self.app()
        (self.root / "base" / SOURCE).write_text("#error do not compile during analysis\n")
        self.cli("build", cwd=self.root / "bridge")
        self.cli("check", cwd=app)
        self.cli("lint", "--deny-warnings", cwd=app)
        for command in ("test", "bench"):
            self.cli(command, "--list", cwd=app)
        self.cli("build", "--emit-extern-header", "-o", "api.h", cwd=app)
        self.assertIn("base_value(", (app / "api.h").read_text())
        self.cli("build", "--emit-llvm", "-o", "out.ll", cwd=app)
        (app / "single.gd").write_text("fn main() { println(17); }")
        self.assertEqual(self.cli("run", "single.gd", "--backend=c", cwd=app), "17\n")

    def test_incompatible_flags_rejected_before_running_a_plugin(self):
        app = self.app()
        plugin = app / "plugin"
        plugin.write_text("#!/bin/sh\ntouch invoked\nexit 1\n")
        plugin.chmod(0o755)
        for flag in ("--debug", "--sse2", "--avx2", "--backend-plugin"):
            with self.subTest(flag=flag):
                args = [flag, plugin] if flag == "--backend-plugin" else [flag]
                self.assertIn(flag, self.cli("build", *args, cwd=app, fail=True))
        self.assertFalse((app / "invoked").exists())

    def test_project_outputs_cannot_replace_declared_inputs_even_when_emitting_text(self):
        app = self.app()
        for directory in (app, self.root / "base"):
            for path, mode in ((directory / SOURCE, "--emit-c"), (directory / HEADER, "--backend=c")):
                with self.subTest(path=path):
                    prior = path.read_bytes()
                    self.cli("build", mode, "-o", path, cwd=app, fail=True)
                    self.assertEqual(path.read_bytes(), prior)
        output = app / "program"
        self.cli("build", "--backend=c", "-o", output, cwd=app)
        prior = output.read_bytes()
        for path in (app / SOURCE, self.root / "base" / HEADER):
            content = path.read_bytes()
            path.unlink()
            self.assertIn(path.name, self.cli("build", "--backend=c", "-o", output, cwd=app, fail=True))
            self.assertEqual(output.read_bytes(), prior)
            path.write_bytes(content)

    def test_only_explicit_portable_regular_files_can_be_declared(self):
        app = self.app()
        manifest = app / "gordon.toml"
        prefix = manifest.read_text().split("[native]")[0] + "[native]\n"
        (app / "native/alias.c").symlink_to(app / SOURCE)
        (app / "alias").symlink_to(app / "native", target_is_directory=True)
        (app / "dir.c").mkdir()
        nonportable = ("native./file.c", "native /file.c", "native/COM¹.h.c", "native/NUL.c", "native/host?.c")
        for name in ("target/generated.c", "vendor/copy.c", "other.o", "native\\odd.c", *nonportable):
            (app / name).parent.mkdir(exist_ok=True)
            (app / name).touch()
        invalid = [
            f'headers = ["{HEADER}"]', 'sources = []', f'sources = "{SOURCE}"',
            f'sources = ["{SOURCE}", "{SOURCE}"]', f'sources = ["{SOURCE}"]\nheaders = ["{SOURCE}"]',
            f'sources = ["{SOURCE}"]\nheaders = ["{HEADER}", "{HEADER}"]',
            f'sources = ["{SOURCE}"]\nflags = ["-lm"]',
        ]
        for name in (str(app / SOURCE), f"../base/{SOURCE}", f"native/../{SOURCE}", f"./{SOURCE}",
                     "native//value part.c", "native\\odd.c", "other.o", HEADER, "dir.c",
                     "native/alias.c", "alias/value part.c", "target/generated.c", "vendor/copy.c", *nonportable):
            invalid.append(f"sources = {json.dumps([name])}")
        for table in invalid:
            with self.subTest(table=table):
                manifest.write_text(prefix + table + "\n")
                self.cli("lock", cwd=app, fail=True)
                self.assertFalse((app / "gordon.lock").exists())

    def test_vendor_and_archive_preserve_only_declared_native_files_and_rebase_dependencies(self):
        app = self.app()
        exported = self.root / "export"
        self.cli("vendor", exported, cwd=app)
        self.cli("package", "--locked", cwd=app)
        with tarfile.open(app / "target/gordon/app-0.1.0.tar.gz") as archive:
            prefix = "app-0.1.0/"
            expected = {folder + name for folder in ("", "vendor/base/", "vendor/bridge/")
                        for name in (SOURCE, HEADER)}
            self.assertEqual({p.removeprefix(prefix) for p in archive.getnames() if p.endswith((".c", ".h"))},
                             expected)
            for path in expected:
                self.assertEqual(archive.extractfile(prefix + path).read(), (exported / path).read_bytes())
            for manifest in exported.rglob("gordon.toml"):
                packed = archive.extractfile(prefix + manifest.relative_to(exported).as_posix())
                metadata = tomllib.loads(packed.read().decode())
                self.assertEqual(metadata["native"], {"sources": [SOURCE], "headers": [HEADER]})
                self.assertEqual(metadata, tomllib.loads(manifest.read_text()))
        for name in ("base", "bridge", "app"):
            (self.root / name).rename(self.root / ("old-" + name))
        self.assertFalse(list(exported.rglob("private.*")))
        self.assertEqual(self.cli("run", "--backend=c", "--locked", cwd=exported), "42\n")

    def test_publish_add_update_and_install_without_the_original_sources(self):
        bridge = libraries(self.root)
        registry = self.root / "local registry"
        app = package(self.root, "app", MAIN, value=2)
        self.cli("publish", "--registry", registry, cwd=bridge)
        self.cli("add", "bridge@0.1.0", "--registry", registry, cwd=app)
        (bridge / HEADER).write_text("#define VALUE 11\n")
        manifest = bridge / "gordon.toml"
        manifest.write_text(manifest.read_text().replace("0.1.0", "0.2.0"))
        self.cli("publish", "--registry", registry, cwd=bridge)
        for name in ("bridge", "base"):
            (self.root / name).rename(self.root / ("old-" + name))
        self.assertEqual(self.cli("run", "--backend=c", "--locked", cwd=app), "42\n")
        self.cli("update", "bridge@0.2.0", "--registry", registry, cwd=app)
        self.assertFalse(list((app / "vendor").rglob("private.*")))
        self.cli("publish", "--registry", registry, "--locked", cwd=app)
        self.assertFalse(list(registry.rglob("private.*")))
        registry.rename(self.root / "offline")
        self.cli("install", "--path", app, "--root", "local", "--backend=native", "--locked")
        app.rename(self.root / "old-app")
        self.cli("install", "app@0.1.0", "--registry", "offline", "--root", "from-release",
                 "--backend=c", "--locked")
        for prefix in ("local", "from-release"):
            output = subprocess.check_output([self.root / prefix / "bin/app"], timeout=5, text=True)
            self.assertEqual(output, "43\n")

    def test_proving_gordon_does_not_certify_an_executable_with_native_dependencies(self):
        libraries(self.root)
        app = package(self.root, "app", "fn main() { assert(true); }", deps=("bridge",))
        self.assertIn("verified main", self.cli("verify", "--function", "main", cwd=app))
        output = app / "prior"
        output.write_bytes(b"keep")
        self.assertIn("[native]", self.cli("verify", "-o", output, cwd=app, fail=True))
        self.assertEqual(output.read_bytes(), b"keep")


@unittest.skipUnless(BUILT, "build the CLI first")
class NativePackageLsp(LspSession):
    def test_diagnostics_resolve_gordon_imports_without_compiling_c(self):
        libraries(self.root)
        (self.root / "base" / SOURCE).write_text("#error do not compile during diagnostics\n")
        app = package(self.root, "app", MAIN, value=2, deps=("bridge",))
        main = app / "src/main.gd"
        self.start(native=True)
        self.open(main.read_text(), main.as_uri())
        self.assertEqual(self.diagnostics(main.as_uri())["diagnostics"], [])
        self.stop()
        self.assertFalse((app / "gordon.lock").exists())
