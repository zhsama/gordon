"""Exercise tool discovery and atomic installation with small offline archives."""

from contextlib import chdir, redirect_stderr, redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import stat
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import cli
from gordon import targets, toolchain, z3
from gordon.verify import solver


class ToolchainTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon zig "))).resolve()
        self.enterContext(chdir(self.root))
        self.home = self.root / "user home"
        self.cache = self.home / "toolchains"
        self.archive = self.root / "local archive"
        self.enterContext(patch.dict(os.environ, GORDON_HOME=str(self.home), PATH=""))
        os.environ.pop("GORDON_ZIG", None)
        os.environ.pop("GORDON_Z3", None)
        self.enterContext(patch.dict(z3.WHEELS))
        solver._library.cache_clear()
        self.addCleanup(solver._library.cache_clear)
        self.enterContext(patch.object(targets, "HOST", "x86_64-linux"))
        self.enterContext(patch.dict(toolchain._ARCHIVES))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("unexpected network")))
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.https.side_effect = AssertionError("unexpected download")
        self.probe = self.enterContext(patch("subprocess.run"))
        self.probe.return_value = subprocess.CompletedProcess([], 0, b"0.17.1\n")

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                result = cli.main(["toolchain", *map(str, args)])
            except SystemExit as exc:
                result = exc.code
        self.assertEqual(result, status, f"{args}\n{out.getvalue()}\n{err.getvalue()}")
        if status:
            self.assertEqual(out.getvalue(), "")
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def executable(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        binary = directory / ("zig.exe" if os.name == "nt" else "zig")
        binary.write_bytes(b"external tool")
        binary.chmod(0o755)
        return binary

    def package(self, *, extra=None, zig_host=None):
        host = targets.HOST
        prefix = f"zig-{zig_host or host}-{toolchain.ZIG_VERSION}"
        if host.endswith("-windows"):
            with zipfile.ZipFile(self.archive, "w") as package:
                package.writestr(f"{prefix}/zig.exe", b"binary")
                package.writestr(f"{prefix}/lib/std/std.zig", b"library")
                if extra:
                    name, mode = extra
                    entry = zipfile.ZipInfo(f"{prefix}/{name}")
                    entry.external_attr = mode << 16
                    package.writestr(entry, b"target")
        else:
            with tarfile.open(self.archive, "w:xz") as package:
                for name, data in (("zig", b"binary"), ("lib/std/std.zig", b"library")):
                    entry = tarfile.TarInfo(f"{prefix}/{name}")
                    entry.size = len(data)
                    package.addfile(entry, io.BytesIO(data))
                if extra:
                    name, kind = extra
                    entry = tarfile.TarInfo(f"{prefix}/{name}")
                    entry.type = kind
                    entry.linkname = "zig"
                    package.addfile(entry)
        data = self.archive.read_bytes()
        toolchain._ARCHIVES[host] = len(data), hashlib.sha256(data).hexdigest()
        return data

    def wheel(self, libraries=("libz3.so",), *, kind=stat.S_IFREG):
        with zipfile.ZipFile(self.archive, "w") as package:
            for name in libraries:
                entry = zipfile.ZipInfo(f"z3/lib/{name}")
                entry.external_attr = kind << 16
                package.writestr(entry, name.encode())
            package.writestr("z3/__init__.py", "raise AssertionError()")
            package.writestr("../escape", "outside")
        data = self.archive.read_bytes()
        path, *_ = z3.WHEELS[targets.HOST]
        z3.WHEELS[targets.HOST] = path, len(data), hashlib.sha256(data).hexdigest()
        self.probe.return_value = subprocess.CompletedProcess([], 0, b"4.13.3.0\r\n")
        return data

    @patch("os.confstr", return_value="glibc 2.17", create=True)
    def test_offline_z3_publishes_only_the_native_library_and_license_and_can_move(self, _libc):
        original = self.wheel(("libz3.so", "libz3.dll", "libz3.so.4.13"))
        self.assertIn("toolchain install z3", self.cli("list"))
        self.assertFalse(self.home.exists())

        def version(command, **kwargs):
            self.assertIsNone(toolchain.find_z3())
            self.assertEqual(command[-1].read_bytes(), b"libz3.so")
            return subprocess.CompletedProcess(command, 0, b"4.13.3.0\n")

        self.probe.side_effect = version
        self.cli("install", "z3", "--archive", self.archive)
        self.assertEqual(self.archive.read_bytes(), original)
        self.assertFalse((self.cache / "escape").exists())
        self.probe.side_effect = None
        managed = Path(toolchain.find_z3())
        self.assertEqual(managed.parent.parent, self.cache)
        license = managed.with_name("LICENSE.txt")
        self.assertCountEqual(managed.parent.iterdir(), [managed, license])
        self.assertIn(b"Copyright (c) Microsoft Corporation", license.read_bytes())
        self.assertIn(b"Permission is hereby granted", license.read_bytes())
        moved = self.home.rename(self.root / "moved")
        os.environ["GORDON_HOME"] = str(moved)
        selected = moved / managed.relative_to(self.home)
        self.assertIn(str(selected), self.cli("list"))
        self.archive.unlink()
        self.assertIn("already installed", self.cli("install", "z3"))
        self.assertEqual(self.probe.call_count, 2)
        with patch("ctypes.CDLL") as load, patch.object(solver, "find_library", side_effect=AssertionError):
            load.return_value._name = str(selected)
            self.assertEqual(self.cli("path", "z3"), f"{selected}\n")
            self.assertIs(solver.Solver(1000).z3, load.return_value)
            load.assert_called_once_with(str(selected))
        for value in ("", str(self.root / "missing")):
            os.environ["GORDON_Z3"] = value
            self.assertIn("GORDON_Z3", self.cli("path", "z3", status=1))

    @patch("os.confstr", return_value="glibc 2.34", create=True)
    def test_missing_z3_suggests_a_supported_install_without_writing(self, _libc):
        with (patch.object(solver, "find_library", return_value=None),
              patch("ctypes.CDLL", side_effect=OSError("unavailable"))):
            self.assertIn("toolchain install z3", self.cli("path", "z3", status=1))
            targets.HOST = "aarch64-windows"
            error = self.cli("path", "z3", status=1)
            self.assertNotIn("toolchain install z3", error)
            self.assertIn("GORDON_Z3", error)
        self.assertFalse(self.home.exists())
        self.probe.assert_not_called()

    def test_windows_z3_without_path_still_uses_the_default_dll(self):
        targets.HOST = "aarch64-windows"
        os.environ.pop("PATH", None)
        with (patch("sys.platform", "win32"),
              patch.object(solver, "find_library", side_effect=KeyError("PATH")),
              patch("ctypes.CDLL", side_effect=OSError("unavailable")) as load):
            self.assertIn("GORDON_Z3", self.cli("path", "z3", status=1))
            load.assert_called_once_with("libz3.dll")

    def test_z3_windows_installs_required_runtime_dlls_and_rejects_missing_ones(self):
        targets.HOST = "x86_64-windows"
        names = ("libz3.dll", "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
        self.wheel(names[:-1])
        self.assertIn("incomplete", self.cli("install", "z3", "--archive", self.archive, status=1))
        self.probe.assert_not_called()
        response = io.BytesIO(self.wheel((*names, "unrelated.dll")))
        response.status = 200
        self.https.side_effect = None
        connection = self.https.return_value
        connection.getresponse.return_value = response
        self.cli("install", "z3")
        self.assertEqual(self.https.call_args.args, ("files.pythonhosted.org",))
        self.assertTrue(self.https.call_args.kwargs["context"].check_hostname)
        method, path = connection.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertTrue(path.endswith("-win_amd64.whl"))
        managed = Path(toolchain.find_z3())
        self.assertCountEqual([p.name for p in managed.parent.iterdir()], [*names, "LICENSE.txt"])
        managed.with_name("msvcp140.dll").unlink()
        self.assertIsNone(toolchain.find_z3())
        self.assertIn("incomplete", self.cli("install", "z3", status=1))
        self.assertTrue(managed.exists())
        connection.request.assert_called_once()

    @patch("platform.mac_ver", return_value=("13.0", (), "arm64"))
    def test_z3_bad_wheel_or_load_failure_never_publishes(self, _mac):
        targets.HOST = "aarch64-macos"
        data = self.wheel(("libz3.dylib",))
        for body, error in ((data + b"!", "size"), (bytes(len(data)), "SHA-256")):
            self.archive.write_bytes(body)
            self.assertIn(error, self.cli("install", "z3", "--archive", self.archive, status=1))
        self.wheel(("libz3.dylib",), kind=stat.S_IFLNK)
        self.assertIn("unsafe", self.cli("install", "z3", "--archive", self.archive, status=1))
        self.probe.assert_not_called()
        self.wheel(("libz3.dylib",))
        for failure, message in ((subprocess.CompletedProcess([], 0, b"4.13.2.0"), "expected"),
                                 (subprocess.CompletedProcess([], 1, b"", b"missing libc++"), "missing libc++")):
            self.probe.return_value = failure
            self.assertIn(message, self.cli("install", "z3", "--archive", self.archive, status=1))
            self.assertEqual(list(self.cache.iterdir()), [])

    @patch("platform.mac_ver", return_value=("12.6", (), "x86_64"))
    def test_no_wheel_for_incompatible_host_or_libc_but_system_and_override_still_work(self, _mac):
        for host, libc in (("x86_64-linux", None), ("aarch64-linux", "glibc 2.33"),
                           ("x86_64-macos", None), ("riscv64-linux", None), ("aarch64-windows", None)):
            with self.subTest(host=host), patch("os.confstr", return_value=libc, create=True):
                targets.HOST = host
                self.assertNotIn("toolchain install z3", self.cli("list"))
                self.assertIn("GORDON_Z3", self.cli("install", "z3", status=1))
        self.assertFalse(self.home.exists())
        self.probe.assert_not_called()
        with patch("ctypes.CDLL") as load, patch.object(solver, "find_library", return_value="system-z3"):
            load.return_value._name = "system-z3"
            self.assertEqual(self.cli("path", "z3"), "system-z3\n")
            load.assert_called_once_with("system-z3")
            os.environ["GORDON_Z3"] = "external-z3"
            load.return_value._name = "external-z3"
            self.assertEqual(self.cli("path", "z3"), "external-z3\n")
            load.assert_called_with("external-z3")

    def test_lookup_is_read_only_and_never_implicitly_searches_the_working_directory(self):
        local = self.executable(self.root)
        external = self.executable(self.root / "tools")
        os.environ["PATH"] = os.pathsep.join(("", ".", "tools"))
        self.assertIsNone(toolchain.find_zig())
        self.assertEqual(self.cli(), self.cli("list"))
        self.assertIn("toolchain install zig", self.cli("path", "zig", status=1))
        os.environ["PATH"] += os.pathsep + str(external.parent)
        self.assertEqual(self.cli("path", "zig"), f"{external}\n")
        os.environ["GORDON_ZIG"] = "." + os.sep + local.name
        self.assertEqual(toolchain.find_zig(), str(local))
        self.assertFalse(self.home.exists())
        self.probe.assert_not_called()

    def test_offline_install_is_atomic_idempotent_and_respects_explicit_overrides(self):
        original = self.package()
        external = self.executable(self.root / "external")
        os.environ["PATH"] = str(external.parent)

        def version(command, **kwargs):
            binary, verb = command
            self.assertEqual(verb, "version")
            self.assertEqual(binary.read_bytes(), b"binary")
            self.assertEqual((binary.parent / "lib/std/std.zig").read_bytes(), b"library")
            self.assertEqual(toolchain.find_zig(), str(external))
            return subprocess.CompletedProcess(command, 0, b"0.17.1\r\n")

        self.probe.side_effect = version
        self.cli("install", "zig", "--archive", self.archive)
        self.assertEqual(self.archive.read_bytes(), original)
        self.probe.side_effect = None
        managed = Path(toolchain.find_zig())
        self.assertEqual(managed.parent.parent, self.cache)
        self.assertIn(str(managed), self.cli("list"))
        self.archive.unlink()
        self.assertIn("already installed", self.cli("install", "zig"))
        self.assertEqual(list(self.cache.iterdir()), [managed.parent])
        os.environ["GORDON_ZIG"] = external.name
        self.assertEqual(self.cli("path", "zig"), f"{external}\n")
        for override in ("missing", "", str(self.root / "missing")):
            os.environ["GORDON_ZIG"] = override
            self.assertIsNone(toolchain.find_zig())
            self.assertIn("GORDON_ZIG", self.cli("path", "zig", status=1))
        self.assertEqual(self.probe.call_count, 2)

    def test_only_explicit_install_downloads_the_host_archive(self):
        targets.HOST = "aarch64-windows"
        response = io.BytesIO(self.package())
        response.status = 200
        self.https.side_effect = None
        connection = self.https.return_value
        connection.getresponse.return_value = response
        self.cli("install", "zig")
        self.assertEqual(self.https.call_args.args, ("ziglang.org",))
        self.assertTrue(self.https.call_args.kwargs["context"].check_hostname)
        connection.request.assert_called_once_with("GET", "/download/0.17.1/zig-aarch64-windows-0.17.1.zip")
        connection.close.assert_called_once()
        binary = Path(toolchain.find_zig())
        self.assertEqual(binary.name, "zig.exe")
        self.assertEqual((binary.parent / "lib/std/std.zig").read_bytes(), b"library")

    @patch("platform.system", return_value="Linux")
    def test_linux_machine_selects_the_official_download_and_extraction_root(self, _system):
        self.https.side_effect = None
        connection = self.https.return_value
        for machine, name in (("i686", "x86"), ("armv7l", "arm"), ("ppc64le", "powerpc64le"),
                              ("loongarch64", "loongarch64"), ("s390x", "s390x")):
            with self.subTest(machine=machine), patch("platform.machine", return_value=machine):
                targets.HOST = targets.host_target()
                self.assertIn("not installed", self.cli("list"))
                response = io.BytesIO(self.package(zig_host=f"{name}-linux"))
                response.status = 200
                connection.getresponse.return_value = response
                self.cli("install", "zig")
                root = f"zig-{name}-linux-{toolchain.ZIG_VERSION}"
                connection.request.assert_called_with("GET", f"/download/{toolchain.ZIG_VERSION}/{root}.tar.xz")
                self.assertEqual(toolchain.find_zig(), str(self.cache / root / "zig"))

    def test_invalid_responses_and_checksums_never_reach_extraction_or_execution(self):
        data = self.package()
        with patch.object(toolchain, "_extract", side_effect=AssertionError("not verified")):
            for body, error in ((data[:-1], "size"), (data + b"x", "size"), (bytes(len(data)), "SHA-256")):
                self.archive.write_bytes(body)
                self.assertIn(error, self.cli("install", "zig", "--archive", self.archive, status=1))
            self.https.side_effect = None
            response = io.BytesIO(data)
            response.status = 302
            self.https.return_value.getresponse.return_value = response
            self.assertIn("HTTP 302", self.cli("install", "zig", status=1))
        self.assertEqual(list(self.cache.iterdir()), [])
        self.probe.assert_not_called()

    def test_unsafe_archive_members_abort_without_publishing_any_files(self):
        bad = {
            "riscv64-linux": [("../escape", tarfile.REGTYPE), ("link", tarfile.SYMTYPE),
                              ("link", tarfile.LNKTYPE), ("pipe", tarfile.FIFOTYPE)],
            "x86_64-windows": [("../escape", stat.S_IFREG), (r"..\escape", stat.S_IFREG),
                               ("C:/escape", stat.S_IFREG), ("link", stat.S_IFLNK)],
        }
        for host, entries in bad.items():
            targets.HOST = host
            for extra in entries:
                with self.subTest(host=host, extra=extra):
                    self.package(extra=extra)
                    self.assertIn("unsafe", self.cli("install", "zig", "--archive", self.archive, status=1))
                    self.assertEqual(list(self.cache.iterdir()), [])
        self.probe.assert_not_called()

    def test_failed_version_check_cleans_staging_and_preserves_existing_install(self):
        self.package()
        for failure in (subprocess.CompletedProcess([], 0, b"0.16.0"),
                        subprocess.CompletedProcess([], 1, b"0.17.1", b"failed")):
            self.probe.return_value = failure
            self.cli("install", "zig", "--archive", self.archive, status=1)
            self.assertEqual(list(self.cache.iterdir()), [])
        self.probe.return_value = subprocess.CompletedProcess([], 0, b"0.17.1")
        self.cli("install", "zig", "--archive", self.archive)
        binary = Path(toolchain.find_zig())
        self.probe.side_effect = subprocess.TimeoutExpired("zig", 15)
        self.assertIn("timed out", self.cli("install", "zig", status=1))
        self.assertEqual(binary.read_bytes(), b"binary")
        self.assertEqual(list(self.cache.iterdir()), [binary.parent])

    def test_incomplete_cache_cannot_shadow_path_or_be_overwritten_by_an_install(self):
        self.package()
        self.cli("install", "zig", "--archive", self.archive)
        binary = Path(toolchain.find_zig())
        (binary.parent / "lib/std/std.zig").unlink()
        external = self.executable(self.root / "external")
        os.environ["PATH"] = str(external.parent)
        self.assertEqual(toolchain.find_zig(), str(external))
        self.assertIn("incomplete", self.cli("install", "zig", status=1))
        self.assertEqual(binary.read_bytes(), b"binary")

    @unittest.skipIf(os.name == "nt", "creating Windows symlinks requires privileges")
    @patch("os.confstr", return_value="glibc 2.17", create=True)
    def test_refuses_redirected_cache_and_executable(self, _libc):
        self.home.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        self.cache.symlink_to(outside, target_is_directory=True)
        for tool in ("zig", "z3"):
            with self.subTest(tool=tool):
                self.assertIn("symlink", self.cli("install", tool, status=1))
        self.assertEqual(list(outside.iterdir()), [])
        self.cache.unlink()
        self.package()
        self.cli("install", "zig", "--archive", self.archive)
        binary = Path(toolchain.find_zig())
        binary.unlink()
        binary.symlink_to(self.executable(outside))
        self.probe.reset_mock()
        self.assertIsNone(toolchain.find_zig())
        self.cli("install", "zig", status=1)
        self.probe.assert_not_called()

    def test_unsupported_host_and_invalid_arguments_fail_before_install(self):
        for host in ("x86_64-freebsd", "armv6l-linux", "ppc64-linux", "s390-linux", "wasm32-wasip1"):
            with self.subTest(host=host):
                targets.HOST = host
                self.assertIn(host, self.cli("install", "zig", status=1))
        for args in (("install",), ("install", "other"), ("path", "zig", "--archive", "file"),
                     ("install", "zig", "--arch", "file")):
            self.cli(*args, status=2)
        self.assertFalse(self.home.exists())
        self.probe.assert_not_called()

    def test_default_home_ignores_legacy_gordan_cache_and_env(self):
        fake_home = self.root / "user-home-default"
        legacy_zig = fake_home / ".gordan/toolchains/zig-x86_64-linux-0.17.1"
        (legacy_zig / "lib/std").mkdir(parents=True)
        (legacy_zig / "zig").write_bytes(b"legacy-zig")
        (legacy_zig / "zig").chmod(0o755)
        (legacy_zig / "lib/std/std.zig").write_bytes(b"legacy-std")
        legacy_z3 = fake_home / ".gordan/toolchains/z3-x86_64-linux-4.13.3"
        legacy_z3.mkdir(parents=True)
        (legacy_z3 / "libz3.so").write_bytes(b"legacy-z3")
        (legacy_z3 / "LICENSE.txt").write_bytes(z3.LICENSE)

        legacy_env = {
            "GORDAN_HOME": str(fake_home / ".gordan"),
            "GORDAN_ZIG": str(legacy_zig / "zig"),
            "GORDAN_Z3": str(legacy_z3 / "libz3.so"),
        }
        with patch.object(Path, "home", return_value=fake_home), patch.dict(os.environ, legacy_env):
            os.environ.pop("GORDON_HOME", None)
            self.assertIsNone(toolchain.find_zig())
            self.assertIsNone(toolchain.find_z3())
            self.assertIn("not installed", self.cli("list"))
            self.package()
            self.cli("install", "zig", "--archive", self.archive)
            expected = fake_home / ".gordon/toolchains/zig-x86_64-linux-0.17.1/zig"
            self.assertEqual(toolchain.find_zig(), str(expected))
            self.assertEqual((legacy_zig / "zig").read_bytes(), b"legacy-zig")


if __name__ == "__main__":
    unittest.main()
