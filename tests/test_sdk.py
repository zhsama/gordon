"""Exercise unified SDK installation, upgrade, rollback, security and platform rules."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import build
from gordon import sdk, sdk_payload, targets


@unittest.skipUnless(os.name != "nt" and targets.HOST == targets.NATIVE
                     and (build.BIN / "gordon").is_file() and (build.BIN / "gordonc").is_file(),
                     "requires built Linux x86-64 toolchain")
class SdkLifecycleTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(prefix="gordon sdk "))
        self.root = Path(directory).resolve()
        self.source = self.root / "source"
        build.copy_release(self.source)
        self.enterContext(patch.multiple(build, ROOT=self.source, BIN=self.source / "bin", BUILD=self.source / "build"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def _chmod_tree(self, root: Path, *, writable: bool) -> None:
        if not root.exists():
            return
        for dirpath, _, filenames in os.walk(root, topdown=writable):
            dp = Path(dirpath)
            if writable:
                os.chmod(dp, dp.stat().st_mode | 0o700)
            for name in filenames:
                fp = dp / name
                if not fp.is_symlink():
                    mode = fp.stat().st_mode
                    os.chmod(fp, (mode | 0o600) if writable else (mode & ~0o222))
            if not writable:
                os.chmod(dp, dp.stat().st_mode & ~0o222)

    def _make_archive(self, tag: str, marker: str, *, release: str | None = None,
                      portable_launcher: bool = False) -> tuple[Path, Path]:
        stage = self.root / f"stage-{tag}"
        build.copy_release(stage)
        readme = stage / "README.md"
        readme.write_text(readme.read_text(encoding="utf-8") + f"\n<!-- {marker} -->\n", encoding="utf-8")
        if portable_launcher:
            shutil.copyfile(stage / "bootstrap/portable.py", stage / "bin/gordon")
            (stage / "bin/gordon").chmod(0o755)
        rel = release or build.RELEASE
        archive = self.root / f"{tag}-{rel}.tar.gz"
        files = sorted(p for p in stage.rglob("*") if p.is_file())
        build.write_archive(stage, files, archive, rel)
        checksum = archive.with_name(archive.name + ".sha256")
        checksum.write_text(f"{build.fingerprint(archive)}  {archive.name}\n", encoding="ascii")
        return archive, stage

    def _seed_private(self, prefix: Path) -> None:
        (prefix / "bin").mkdir(parents=True, exist_ok=True)
        (prefix / "lib/other-app").mkdir(parents=True, exist_ok=True)
        (prefix / "share/notes").mkdir(parents=True, exist_ok=True)
        tool = prefix / "bin/my-tool"
        tool.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        tool.chmod(0o755)
        (prefix / "lib/other-app/data.txt").write_text("private-data\n", encoding="utf-8")
        (prefix / "share/notes/memo.txt").write_text("private-memo\n", encoding="utf-8")

    def _assert_private(self, prefix: Path) -> None:
        self.assertEqual((prefix / "bin/my-tool").read_text(encoding="utf-8"), "#!/bin/sh\necho ok\n")
        self.assertEqual((prefix / "lib/other-app/data.txt").read_text(encoding="utf-8"), "private-data\n")
        self.assertEqual((prefix / "share/notes/memo.txt").read_text(encoding="utf-8"), "private-memo\n")

    def _sdk_install(self, prefix: Path, **kwargs) -> Path:
        return sdk.install(prefix, root=self.source, manifest=build._manifest(), **kwargs)

    def _sdk_upgrade(self, prefix: Path, **kwargs) -> Path:
        return sdk.upgrade(prefix, root=self.source, manifest=build._manifest(), **kwargs)

    def test_archive_install_readonly_sdk_upgrade_and_self_uninstall(self):
        v1_archive, _ = self._make_archive("v1", "v1-marker")
        _, v2_sdk = self._make_archive("v2", "v2-marker")
        self._chmod_tree(v2_sdk, writable=False)
        self.addCleanup(self._chmod_tree, v2_sdk, writable=True)

        prefix = self.root / "prefix"
        self._seed_private(prefix)
        expected_gordon = build.fingerprint(self.source / "bin/gordon")

        with patch.dict(os.environ, {"CC": "/nonexistent-cc", "GORDON_ZIG": "/nonexistent-zig"}):
            target = build.install(prefix, source=v1_archive)
        self.assertIn("v1-marker", (target / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(build.fingerprint(target / "bin/gordon"), expected_gordon)
        self._assert_private(prefix)

        with self.assertRaisesRegex(SystemExit, "already installed"):
            build.install(prefix, source=v2_sdk)

        self._chmod_tree(target, writable=False)
        with patch.dict(os.environ, {"CC": "/nonexistent-cc", "GORDON_ZIG": "/nonexistent-zig"}):
            upgraded = build.upgrade(prefix, source=v2_sdk)
        self.assertEqual(upgraded, target)
        self.assertIn("v2-marker", (upgraded / "README.md").read_text(encoding="utf-8"))
        self.assertEqual([p.name for p in (prefix / "lib").iterdir() if p.name.startswith(".gordon")], [])
        self._assert_private(prefix)

        self._chmod_tree(upgraded, writable=False)
        result = subprocess.run(
            [sys.executable, str(upgraded / "build.py"), "uninstall", "--prefix", str(prefix)],
            cwd=upgraded,
            env={"PATH": "/nonexistent", "HOME": str(self.root / "home"), "TMPDIR": str(self.root)},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(upgraded.exists())
        self.assertFalse((prefix / "bin/gordon").exists())
        self.assertFalse((prefix / "bin/gordonc").exists())
        self._assert_private(prefix)

    def test_upgrade_and_uninstall_auto_rollback_on_failures_and_missing_cc(self):
        v1_archive, _ = self._make_archive("v1", "v1-rollback")
        v2_archive, _ = self._make_archive("v2", "v2-rollback")
        prefix = self.root / "prefix-rb"
        self._seed_private(prefix)
        target = self._sdk_install(prefix, source=v1_archive)
        v1_receipt = (target / build.RECEIPT).read_bytes()

        self._chmod_tree(target, writable=False)
        self.addCleanup(self._chmod_tree, target, writable=True)

        for point in ("pre_cutover", "mid_cutover", "post_verify"):
            with self.subTest(point=point):
                with self.assertRaises((OSError, ValueError)):
                    self._sdk_upgrade(prefix, source=v2_archive, _inject_failure=point)
                self.assertTrue(target.is_dir())
                self.assertIn("v1-rollback", (target / "README.md").read_text(encoding="utf-8"))
                self.assertEqual((target / build.RECEIPT).read_bytes(), v1_receipt)
                self.assertEqual(sdk.installed_digest(target).encode("ascii"), v1_receipt)
                self.assertEqual((prefix / "bin/gordon").resolve(), target / "bin/gordon")
                self.assertEqual((prefix / "bin/gordonc").resolve(), target / "bin/gordonc")
                self.assertEqual([p.name for p in (prefix / "lib").iterdir() if p.name.startswith(".gordon")], [])
                self._assert_private(prefix)

        missing_cc_prefix = self.root / "missing-cc-new"
        with patch.dict(os.environ, {"CC": "/nonexistent-seed-cc"}):
            with self.assertRaisesRegex(ValueError, "seed C compiler.*--from"):
                self._sdk_install(missing_cc_prefix, from_source=True)
            self.assertFalse(missing_cc_prefix.exists())
            with self.assertRaisesRegex(ValueError, "seed C compiler"):
                self._sdk_upgrade(prefix, from_source=True)
        self.assertIn("v1-rollback", (target / "README.md").read_text(encoding="utf-8"))
        self.assertEqual((target / build.RECEIPT).read_bytes(), v1_receipt)

        with self.assertRaises(PermissionError):
            sdk.uninstall(prefix, _inject_failure="retire_rename")
        self.assertTrue(target.is_dir())
        self.assertEqual((prefix / "bin/gordon").resolve(), target / "bin/gordon")
        self.assertEqual((prefix / "bin/gordonc").resolve(), target / "bin/gordonc")

    def test_refuses_user_edits_custom_commands_and_preserves_external_hardlinks(self):
        v1_archive, _ = self._make_archive("v1", "v1-prot")
        v2_archive, _ = self._make_archive("v2", "v2-prot")
        prefix = self.root / "prefix-prot"
        target = self._sdk_install(prefix, source=v1_archive)

        readme = target / "README.md"
        original_readme = readme.read_bytes()
        readme.write_bytes(b"user custom readme\n")
        for fn in (lambda: self._sdk_upgrade(prefix, source=v2_archive),
                   lambda: sdk.uninstall(prefix)):
            with self.assertRaisesRegex(ValueError, "changed"):
                fn()
        self.assertEqual(readme.read_bytes(), b"user custom readme\n")
        readme.write_bytes(original_readme)

        extra_dir = target / "my-notes"
        extra_dir.mkdir()
        with self.assertRaisesRegex(ValueError, "changed"):
            self._sdk_upgrade(prefix, source=v2_archive)
        self.assertTrue(extra_dir.is_dir())
        extra_dir.rmdir()

        link = prefix / "bin/gordon"
        old_dest = link.readlink()
        link.unlink()
        link.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
        link.chmod(0o755)
        for fn in (lambda: self._sdk_upgrade(prefix, source=v2_archive),
                   lambda: sdk.uninstall(prefix)):
            with self.assertRaisesRegex(ValueError, "unrelated command"):
                fn()
        self.assertIn("custom", link.read_text(encoding="utf-8"))
        link.unlink()
        link.symlink_to(old_dest)

        partner = self.root / "external-hardlink-readme"
        readme.chmod(0o444)
        os.link(readme, partner)
        self.assertEqual(partner.stat().st_nlink, 2)
        self._sdk_upgrade(prefix, source=v2_archive)
        self.assertEqual(partner.stat().st_nlink, 1)
        self.assertEqual(partner.read_bytes(), original_readme)
        self.assertEqual(partner.stat().st_mode & 0o777, 0o444)

    def test_ownership_legitimate_symlinks_and_escape_rejection(self):
        v1_archive, _ = self._make_archive("v1", "v1-sec")
        v2_archive, _ = self._make_archive("v2", "v2-sec")

        prefix = self.root / "owned-prefix"
        foreign_uid = os.geteuid() + 9999
        with self.assertRaisesRegex(PermissionError, "owned by uid|ambiguous ownership"):
            self._sdk_install(prefix, source=v1_archive, expected_uid=foreign_uid)
        self.assertFalse(prefix.exists())

        self._sdk_install(prefix, source=v1_archive)
        with self.assertRaisesRegex(PermissionError, "owned by uid"):
            self._sdk_upgrade(prefix, source=v2_archive, expected_uid=foreign_uid)
        with self.assertRaisesRegex(PermissionError, "owned by uid"):
            sdk.uninstall(prefix, expected_uid=foreign_uid)

        # Symlinked prefix and foreign-owned symlinked ancestor must be refused.
        outside = self.root / "outside"
        outside.mkdir()
        sym_prefix = self.root / "sym-prefix"
        sym_prefix.symlink_to(outside)
        with self.assertRaisesRegex(PermissionError, "symlinked prefix"):
            self._sdk_install(sym_prefix, source=v1_archive)
        with self.assertRaisesRegex(PermissionError, "foreign symlinked directory"):
            self._sdk_install(sym_prefix / "nested", source=v1_archive, expected_uid=foreign_uid)

        # Normal user-owned symlinked ancestor (e.g. symlinked TMPDIR) & OS root symlinks succeed.
        sym_parent_real = self.root / "sym-parent-real"
        sym_parent_real.mkdir()
        sym_parent = self.root / "sym-parent"
        sym_parent.symlink_to(sym_parent_real)
        nested = self._sdk_install(sym_parent / "nested", source=v1_archive)
        self.assertEqual(nested, sym_parent_real / "nested/lib" / build.RELEASE)
        self._sdk_upgrade(sym_parent / "nested", source=v2_archive)
        sdk.uninstall(sym_parent / "nested")
        for os_sym in (Path("/var/run"), Path("/bin"), Path("/lib")):
            if os_sym.is_symlink() and os_sym.lstat().st_uid == 0:
                sdk._check_ancestors(os_sym / "gordon-check", uid=0)
                sdk._check_ancestors(os_sym / "gordon-check", uid=None)
                break

        # Legitimate in-prefix symlinked bin/ and lib/ work across install, relocate, upgrade & uninstall.
        in_prefix = self.root / "in-prefix-sym"
        (in_prefix / "commands/bin").mkdir(parents=True)
        (in_prefix / "pkg/lib").mkdir(parents=True)
        (in_prefix / "bin").symlink_to("commands/bin")
        (in_prefix / "lib").symlink_to("pkg/lib")
        in_target = self._sdk_install(in_prefix, source=v1_archive)
        self.assertEqual(in_target, in_prefix / "pkg/lib" / build.RELEASE)
        moved = in_prefix.rename(self.root / "in-prefix-moved")
        self._sdk_upgrade(moved, source=v2_archive)
        self.assertIn("v2-sec", (moved / "pkg/lib" / build.RELEASE / "README.md").read_text(encoding="utf-8"))
        sdk.uninstall(moved)
        self.assertFalse((moved / "pkg/lib" / build.RELEASE).exists())

        # Escaping, dangling, and conflicting lib/bin symlinks must be refused with zero writes outside.
        for label, setup_fn, exc_type, pattern in (
            ("escape-lib", lambda p: (p / "lib").symlink_to(outside), PermissionError, "escaping prefix"),
            ("escape-bin", lambda p: (p / "bin").symlink_to(outside), PermissionError, "escaping prefix"),
            ("dangling-bin", lambda p: (p / "bin").symlink_to("does-not-exist"), PermissionError, "dangling"),
            ("overlap-bin", lambda p: ((p / "lib").mkdir(), (p / "bin").symlink_to("lib")), ValueError, "conflicting"),
        ):
            with self.subTest(label=label):
                bad = self.root / f"bad-{label}"
                bad.mkdir()
                setup_fn(bad)
                with self.assertRaisesRegex(exc_type, pattern):
                    self._sdk_install(bad, source=v1_archive)
                self.assertEqual(list(outside.iterdir()), [])

        # Unwritable bin must fail before creating lib/.
        ro_bin = self.root / "ro-bin"
        (ro_bin / "bin").mkdir(parents=True)
        (ro_bin / "bin").chmod(0o555)
        self.addCleanup((ro_bin / "bin").chmod, 0o755)
        if not os.access(ro_bin / "bin", os.W_OK):
            with self.assertRaises(PermissionError):
                self._sdk_install(ro_bin, source=v1_archive)
            self.assertFalse((ro_bin / "lib").exists())

    def test_archive_validation_cross_release_upgrade_and_checksums(self):
        v1_archive, _ = self._make_archive("v1", "v1-x")
        musl_archive, _ = self._make_archive(
            "musl", "musl-x", release=f"gordon-{build.__version__}-x86_64-linux-musl", portable_launcher=True
        )

        # Bad sibling .sha256 rejected before creating non-existent prefix.
        bad_prefix = self.root / "bad-prefix"
        sha_file = v1_archive.with_name(v1_archive.name + ".sha256")
        good_sha = sha_file.read_text(encoding="ascii")
        sha_file.write_text("0" * 64 + f"  {v1_archive.name}\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self._sdk_install(bad_prefix, source=v1_archive)
        self.assertFalse(bad_prefix.exists())
        sha_file.write_text(good_sha, encoding="ascii")

        # Multi-entry SHA256SUMS file and raw hex digest both work.
        sums = self.root / "SHA256SUMS"
        sums.write_text(good_sha + f"{build.fingerprint(musl_archive)}  {musl_archive.name}\n", encoding="ascii")
        p_sum = self.root / "sum-prefix"
        self._sdk_install(p_sum, source=v1_archive, sha256=str(sums))
        sdk.uninstall(p_sum)

        # Unsafe tar members rejected.
        for name, member_name, kind in (
            ("wrong-host", "gordon-0.1.0-aarch64-linux/README.md", tarfile.REGTYPE),
            ("traversal", f"{build.RELEASE}/../escape", tarfile.REGTYPE),
            ("symlink", f"{build.RELEASE}/link", tarfile.SYMTYPE),
            ("hardlink", f"{build.RELEASE}/hlink", tarfile.LNKTYPE),
            ("pycache", f"{build.RELEASE}/tools/__pycache__/x.pyc", tarfile.REGTYPE),
            ("receipt", f"{build.RELEASE}/{build.RECEIPT}", tarfile.REGTYPE),
        ):
            with self.subTest(case=name):
                bad_tar = self.root / f"{name}.tar.gz"
                with tarfile.open(bad_tar, "w:gz") as tf:
                    info = tarfile.TarInfo(member_name)
                    info.type = kind
                    if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                        info.linkname = "README.md"
                        tf.addfile(info)
                    else:
                        info.size = 1
                        tf.addfile(info, io.BytesIO(b"x"))
                with self.assertRaisesRegex(ValueError, "does not match host|unsafe|cache|receipt"):
                    self._sdk_install(bad_prefix, source=bad_tar)

        # Case-colliding tar entries rejected.
        case_tar = self.root / "case.tar.gz"
        with tarfile.open(case_tar, "w:gz") as tf:
            for nm in (f"{build.RELEASE}/README.md", f"{build.RELEASE}/readme.md"):
                info = tarfile.TarInfo(nm)
                info.size = 1
                tf.addfile(info, io.BytesIO(b"x"))
        with self.assertRaisesRegex(ValueError, "case-colliding"):
            self._sdk_install(bad_prefix, source=case_tar)

        # Cross-release upgrade (linux-x86_64 -> x86_64-linux-musl) with post_verify rollback then success.
        prefix = self.root / "cross-rel-prefix"
        native_target = self._sdk_install(prefix, source=v1_archive)
        with self.assertRaisesRegex(ValueError, "post-cutover"):
            self._sdk_upgrade(prefix, source=musl_archive, _inject_failure="post_verify")
        self.assertEqual((prefix / "bin/gordon").resolve(), native_target / "bin/gordon")
        self.assertTrue(native_target.is_dir())
        self.assertFalse((prefix / "lib" / f"gordon-{build.__version__}-x86_64-linux-musl").exists())

        musl_target = self._sdk_upgrade(prefix, source=musl_archive)
        self.assertEqual(musl_target.name, f"gordon-{build.__version__}-x86_64-linux-musl")
        self.assertEqual((prefix / "bin/gordon").resolve(), musl_target / "bin/gordon")
        self.assertFalse(native_target.exists())
        sdk.uninstall(prefix)
        self.assertFalse(musl_target.exists())

    def test_unsupported_hosts_and_zip_windows_validation(self):
        # Hosts without direct/seed support must never be promised as installable.
        for bad_host in ("x86_64-freebsd", "aarch64-freebsd", "aarch64-linux-android", "wasm32-wasip1", "mips64-linux"):
            with self.subTest(host=bad_host), patch.object(targets, "HOST", bad_host):
                with self.assertRaisesRegex(ValueError, "unsupported host"):
                    sdk_payload.host_tags()

        # Unsafe ZIP entries (symlink, traversal, wrong host, reserved Windows name, reparse point, encrypted).
        for label, member_name, ext_attr, encrypted in (
            ("zip-symlink", f"{build.RELEASE}/link", 0o120777 << 16, False),
            ("zip-traversal", f"{build.RELEASE}/../escape", 0o100644 << 16, False),
            ("zip-wrong-host", "gordon-0.1.0-x86_64-windows/README.md", 0o100644 << 16, False),
            ("zip-reserved", f"{build.RELEASE}/CON.txt", 0o100644 << 16, False),
            ("zip-reparse", f"{build.RELEASE}/junction", 0x400, False),
            ("zip-encrypted", f"{build.RELEASE}/README.md", 0o100644 << 16, True),
        ):
            with self.subTest(label=label):
                zpath = self.root / f"{label}.zip"
                with zipfile.ZipFile(zpath, "w") as zf:
                    info = zipfile.ZipInfo(member_name)
                    info.external_attr = ext_attr
                    zf.writestr(info, b"x")
                if encrypted:
                    raw = bytearray(zpath.read_bytes())
                    raw[6] |= 0x01
                    cd = raw.index(b"PK\x01\x02")
                    raw[cd + 8] |= 0x01
                    zpath.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "unsafe|does not match host|encrypted"):
                    self._sdk_install(self.root / f"zip-out-{label}", source=zpath)

        # Simulate Windows host tag matching: rejects Linux archive and accepts x86_64-windows.
        with patch.object(targets, "HOST", "x86_64-windows"):
            self.assertEqual(sdk_payload.target_for_release("gordon-0.1.0-x86_64-windows"), "x86_64-windows")
            with self.assertRaisesRegex(ValueError, "does not match host"):
                sdk_payload.target_for_release("gordon-0.1.0-linux-x86_64")

    def test_cli_dispatch_validation_and_keyboard_interrupt_rollback(self):
        v1_archive, v1_dir = self._make_archive("v1", "v1-cli")
        v2_archive, _ = self._make_archive("v2", "v2-cli")
        prefix = self.root / "cli-prefix"

        build.main(["install", "--from", str(v1_archive), "--prefix", str(prefix)])
        target = prefix / "lib" / build.RELEASE
        self.assertTrue(target.is_dir())
        v1_receipt = (target / build.RECEIPT).read_bytes()

        # Simulate KeyboardInterrupt right after cutover during post-verify: must auto-rollback.
        self._chmod_tree(target, writable=False)
        self.addCleanup(self._chmod_tree, target, writable=True)
        calls = 0
        real_verify = sdk.verify_candidate

        def interrupt_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise KeyboardInterrupt("simulated Ctrl-C")
            return real_verify(*args, **kwargs)

        with patch.object(sdk, "verify_candidate", side_effect=interrupt_second):
            with self.assertRaises(KeyboardInterrupt):
                self._sdk_upgrade(prefix, source=v2_archive)
        self.assertIn("v1-cli", (target / "README.md").read_text(encoding="utf-8"))
        self.assertEqual((target / build.RECEIPT).read_bytes(), v1_receipt)
        self.assertEqual([p.name for p in (prefix / "lib").iterdir() if p.name.startswith(".gordon")], [])

        build.main(["upgrade", "--from", str(v2_archive), "--prefix", str(prefix)])
        self.assertIn("v2-cli", (target / "README.md").read_text(encoding="utf-8"))
        build.main(["uninstall", "--prefix", str(prefix)])
        self.assertFalse(target.exists())

        for bad_argv in (
            ["install", "--sha256", "0" * 64],
            ["install", "--from", str(v1_archive), "--frozen-x86"],
            ["uninstall", "--from", str(v1_archive)],
            ["uninstall", "--frozen-x86"],
        ):
            with self.subTest(bad_argv=bad_argv), self.assertRaises(SystemExit) as cm:
                with patch("sys.stderr", io.StringIO()):
                    build.main(bad_argv)
            self.assertEqual(cm.exception.code, 2)

        with self.assertRaisesRegex(SystemExit, "not a directory"):
            build.install(prefix, source=v1_dir, sha256="0" * 64)

    def test_cutover_interrupt_windows_archive_manifest_parity_and_cleanup(self):
        v1_archive, v1_dir = self._make_archive("v1", "v1-reg")
        v2_archive, _ = self._make_archive("v2", "v2-reg")
        musl_archive, _ = self._make_archive(
            "musl", "musl-reg", release=f"gordon-{build.__version__}-x86_64-linux-musl", portable_launcher=True
        )
        orig_rename = Path.rename
        orig_unlink = Path.unlink

        # 1. Interrupt immediately after old_target.rename(rollback) in same-target upgrade must restore v1.
        p_same = self.root / "reg-same"
        t_same = self._sdk_install(p_same, source=v1_archive)
        v1_rec = (t_same / build.RECEIPT).read_bytes()

        def fail_after_rb(self_path, dst):
            res = orig_rename(self_path, dst)
            if ".gordon-rollback-" in str(dst):
                raise KeyboardInterrupt("after rollback rename")
            return res

        with patch.object(Path, "rename", fail_after_rb):
            with self.assertRaises(KeyboardInterrupt):
                self._sdk_upgrade(p_same, source=v2_archive)
        self.assertTrue(t_same.is_dir())
        self.assertEqual((t_same / build.RECEIPT).read_bytes(), v1_rec)
        self.assertEqual([p.name for p in (p_same / "lib").iterdir() if p.name.startswith(".gordon")], [])

        # 2. Interrupt immediately after staged.rename(new_target) in cross-target upgrade must clean orphan.
        p_cross = self.root / "reg-cross"
        t_old = self._sdk_install(p_cross, source=v1_archive)
        t_musl = p_cross / "lib" / f"gordon-{build.__version__}-x86_64-linux-musl"

        def fail_after_cross(self_path, dst):
            res = orig_rename(self_path, dst)
            if str(dst) == str(t_musl):
                raise KeyboardInterrupt("after cross staged rename")
            return res

        with patch.object(Path, "rename", fail_after_cross):
            with self.assertRaises(KeyboardInterrupt):
                self._sdk_upgrade(p_cross, source=musl_archive)
        self.assertTrue(t_old.is_dir())
        self.assertFalse(t_musl.exists())
        self.assertEqual((p_cross / "bin/gordon").resolve(), t_old / "bin/gordon")

        # 3. Interrupt immediately after staged.rename(target) in fresh install must clean orphan & empty prefix.
        p_inst = self.root / "reg-inst"
        t_inst = p_inst / "lib" / build.RELEASE

        def fail_after_inst(self_path, dst):
            res = orig_rename(self_path, dst)
            if str(dst) == str(t_inst):
                raise KeyboardInterrupt("after install rename")
            return res

        with patch.object(Path, "rename", fail_after_inst):
            with self.assertRaises(KeyboardInterrupt):
                self._sdk_install(p_inst, source=v1_archive)
        self.assertFalse(p_inst.exists())

        # 4. Interrupt immediately after unlinking bin/gordon during uninstall must restore both links.
        p_un = self.root / "reg-un"
        t_un = self._sdk_install(p_un, source=v1_archive)

        def fail_after_unlink(self_path, *args, **kwargs):
            res = orig_unlink(self_path, *args, **kwargs)
            if self_path.name == "gordon" and self_path.parent == p_un / "bin":
                raise KeyboardInterrupt("after unlink")
            return res

        with patch.object(Path, "unlink", fail_after_unlink):
            with self.assertRaises(KeyboardInterrupt):
                sdk.uninstall(p_un)
        self.assertTrue(t_un.is_dir())
        self.assertEqual((p_un / "bin/gordon").resolve(), t_un / "bin/gordon")
        self.assertEqual((p_un / "bin/gordonc").resolve(), t_un / "bin/gordonc")

        # 5. Incomplete archive (missing manifest files) & stray unmanifested files rejected, with no prefix leak.
        inc_stage = self.root / "inc-stage"
        shutil.copytree(v1_dir, inc_stage)
        (inc_stage / "tools/gordon/sdk.py").unlink()
        inc_tar = self.root / "incomplete.tar.gz"
        with tarfile.open(inc_tar, "w:gz") as tf:
            for p in sorted(inc_stage.rglob("*")):
                if p.is_file():
                    tf.add(p, arcname=f"{build.RELEASE}/{p.relative_to(inc_stage).as_posix()}")
        p_leak = self.root / "no-leak-incomplete"
        with self.assertRaisesRegex(ValueError, "missing manifest entries"):
            self._sdk_install(p_leak, source=inc_tar)
        self.assertFalse(p_leak.exists())

        stray_stage = self.root / "stray-stage"
        shutil.copytree(v1_dir, stray_stage)
        (stray_stage / "stray.txt").write_text("stray\n", encoding="utf-8")
        stray_tar = self.root / "stray.tar.gz"
        with tarfile.open(stray_tar, "w:gz") as tf:
            for p in sorted(stray_stage.rglob("*")):
                if p.is_file():
                    tf.add(p, arcname=f"{build.RELEASE}/{p.relative_to(stray_stage).as_posix()}")
        p_stray = self.root / "no-leak-stray"
        with self.assertRaisesRegex(ValueError, "unmanifested entries"):
            self._sdk_install(p_stray, source=stray_tar)
        self.assertFalse(p_stray.exists())

        # 6. Corrupt ZIP deflate stream raises clean ValueError (not unhandled zlib.error) and leaks no prefix.
        bad_zip = self.root / "corrupt-deflate.zip"
        with zipfile.ZipFile(bad_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{build.RELEASE}/README.md", b"hello world " * 500)
        raw_z = bytearray(bad_zip.read_bytes())
        cd_idx = raw_z.index(b"PK\x01\x02")
        for i in range(70, min(cd_idx - 4, 100)):
            raw_z[i] ^= 0xAA
        bad_zip.write_bytes(raw_z)
        p_bz = self.root / "no-leak-badzip"
        with self.assertRaisesRegex(ValueError, "invalid release archive"):
            self._sdk_install(p_bz, source=bad_zip)
        self.assertFalse(p_bz.exists())

        # 7. --sha256 expands leading ~ and Windows (SYMLINKS=()) blocks installing a 2nd version in same prefix.
        fake_home = self.root / "fake-home"
        fake_home.mkdir()
        shutil.copy2(v1_archive.with_name(v1_archive.name + ".sha256"), fake_home / "v1.sha256")
        p_tilde = self.root / "tilde-sha-prefix"
        with patch.dict(os.environ, {"HOME": str(fake_home)}):
            self._sdk_install(p_tilde, source=v1_archive, sha256="~/v1.sha256")
        sdk.uninstall(p_tilde)

        p_win = self.root / "win-multiver"
        (p_win / "lib/gordon-0.1.0-x86_64-windows").mkdir(parents=True)
        with patch.object(targets, "HOST", "x86_64-windows"), \
                patch.object(sdk_payload, "SUFFIX", ".exe"), \
                patch.object(sdk, "SUFFIX", ".exe"), \
                patch.object(sdk, "SYMLINKS", ()):
            with self.assertRaisesRegex(ValueError, "already installed"):
                self._sdk_install(p_win, source=v1_archive)

        # 8. Calling sdk.install from a worker thread does not crash on signal.signal.
        import threading
        err_box: list[BaseException] = []
        p_thr = self.root / "thread-prefix"

        def worker():
            try:
                self._sdk_install(p_thr, source=v1_archive)
                sdk.uninstall(p_thr)
            except BaseException as exc:
                err_box.append(exc)

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(err_box, [])

    def test_recheck_cutover_guards_locked_retire_archive_crc_and_concurrent_prefix_cleanup(self):
        v1_archive, v1_dir = self._make_archive("v1", "v1-rc")
        v2_archive, _ = self._make_archive("v2", "v2-rc")
        musl_archive, _ = self._make_archive(
            "musl", "musl-rc", release=f"gordon-{build.__version__}-x86_64-linux-musl", portable_launcher=True
        )
        orig_rename = Path.rename
        orig_symlink_to = Path.symlink_to
        orig_rm = sdk._remove_owned_tree

        # 1. Failed staged.rename(target) must not delete an unmanaged pre-existing directory (install & cross-upgrade).
        p_pre = self.root / "rc-preexist"
        t_pre = p_pre / "lib" / build.RELEASE
        sentinel = t_pre / "keep.txt"

        def fail_install_rename(self_path, dst):
            if str(dst) == str(t_pre):
                t_pre.mkdir(parents=True)
                sentinel.write_text("user-data\n", encoding="utf-8")
                raise OSError(39, "Directory not empty")
            return orig_rename(self_path, dst)

        with patch.object(Path, "rename", fail_install_rename):
            with self.assertRaises(OSError):
                self._sdk_install(p_pre, source=v1_archive)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "user-data\n")
        self.assertEqual([p.name for p in (p_pre / "lib").iterdir() if p.name.startswith(".gordon")], [])

        p_cross_pre = self.root / "rc-cross-preexist"
        t_cross_old = self._sdk_install(p_cross_pre, source=v1_archive)
        t_cross_new = p_cross_pre / "lib" / f"gordon-{build.__version__}-x86_64-linux-musl"
        sentinel_c = t_cross_new / "keep-cross.txt"

        def fail_cross_rename(self_path, dst):
            if str(dst) == str(t_cross_new):
                t_cross_new.mkdir(parents=True)
                sentinel_c.write_text("user-cross\n", encoding="utf-8")
                raise OSError(39, "Directory not empty")
            return orig_rename(self_path, dst)

        with patch.object(Path, "rename", fail_cross_rename):
            with self.assertRaises(OSError):
                self._sdk_upgrade(p_cross_pre, source=musl_archive)
        self.assertEqual(sentinel_c.read_text(encoding="utf-8"), "user-cross\n")
        self.assertTrue(t_cross_old.is_dir())
        self.assertEqual((p_cross_pre / "bin/gordon").resolve(), t_cross_old / "bin/gordon")

        # 2. Interrupt immediately after link.symlink_to() in install() must unlink the created link and prefix.
        p_sym_ki = self.root / "rc-sym-ki"

        def fail_after_symlink(self_path, dst, *args, **kwargs):
            res = orig_symlink_to(self_path, dst, *args, **kwargs)
            if self_path.name == "gordon" and self_path.parent == p_sym_ki / "bin":
                raise KeyboardInterrupt("after symlink_to")
            return res

        with patch.object(Path, "symlink_to", fail_after_symlink):
            with self.assertRaises(KeyboardInterrupt):
                self._sdk_install(p_sym_ki, source=v1_archive)
        self.assertFalse(p_sym_ki.exists())

        # 3. Post-cutover retired cleanup blocked by OS lock (e.g. WinError 5/32 or EBUSY) reports clear
        #    already-switched / already-uninstalled state, never rolls back, and remains recoverable.
        p_lock = self.root / "rc-locked-retire"
        t_lock = self._sdk_install(p_lock, source=v1_archive)

        def fail_rollback_rm(path, uid):
            if ".gordon-rollback-" in path.name:
                raise PermissionError("simulated OS lock on retired rollback dir")
            return orig_rm(path, uid)

        with patch.object(sdk, "_remove_owned_tree", fail_rollback_rm):
            with self.assertRaisesRegex(OSError, r"upgraded .*could not remove retired directory .*manually"):
                self._sdk_upgrade(p_lock, source=v2_archive)
        self.assertIn("v2-rc", (t_lock / "README.md").read_text(encoding="utf-8"))
        rb_dirs = [p for p in (p_lock / "lib").iterdir() if p.name.startswith(".gordon-rollback-")]
        self.assertEqual(len(rb_dirs), 1)
        # Subsequent upgrade & uninstall still work cleanly despite the leftover retired directory.
        self._sdk_upgrade(p_lock, source=v1_archive)
        self.assertIn("v1-rc", (t_lock / "README.md").read_text(encoding="utf-8"))

        def fail_retire_rm(path, uid):
            if ".gordon-retire-" in path.name:
                raise PermissionError("simulated OS lock on retired uninstall dir")
            return orig_rm(path, uid)

        with patch.object(sdk, "_remove_owned_tree", fail_retire_rm):
            with self.assertRaisesRegex(OSError, r"uninstalled .*could not remove retired directory .*manually"):
                sdk.uninstall(p_lock)
        self.assertFalse(t_lock.exists())
        self.assertFalse((p_lock / "bin/gordon").exists())
        # Re-installing into the prefix succeeds cleanly even while the locked retired dir exists.
        self._sdk_install(p_lock, source=v2_archive)
        self.assertTrue(t_lock.is_dir())
        sdk.uninstall(p_lock)

        # 4. Corrupt gzip CRC-32 trailer, stray empty dir, version mismatch & broken archive build.py rejected cleanly.
        bad_gz = self.root / "bad-crc.tar.gz"
        raw_gz = bytearray(v1_archive.read_bytes())
        raw_gz[-8] ^= 0xFF
        bad_gz.write_bytes(raw_gz)
        p_bad_gz = self.root / "rc-bad-gz"
        with self.assertRaisesRegex(ValueError, "invalid release archive"):
            self._sdk_install(p_bad_gz, source=bad_gz)
        self.assertFalse(p_bad_gz.exists())

        empty_dir_tar = self.root / "stray-empty-dir.tar.gz"
        with tarfile.open(empty_dir_tar, "w:gz") as tf:
            for item in sorted(v1_dir.rglob("*")):
                if item.is_file():
                    tf.add(item, arcname=f"{build.RELEASE}/{item.relative_to(v1_dir).as_posix()}")
            dinfo = tarfile.TarInfo(f"{build.RELEASE}/stray_empty_dir")
            dinfo.type = tarfile.DIRTYPE
            dinfo.mode = 0o755
            tf.addfile(dinfo)
        p_empty_dir = self.root / "rc-empty-dir"
        with self.assertRaisesRegex(ValueError, "unmanifested directories"):
            self._sdk_install(p_empty_dir, source=empty_dir_tar)
        self.assertFalse(p_empty_dir.exists())

        ver_tar = self.root / "ver-mismatch.tar.gz"
        with tarfile.open(ver_tar, "w:gz") as tf:
            for item in sorted(v1_dir.rglob("*")):
                if item.is_file():
                    tf.add(item, arcname=f"gordon-0.9.9-linux-x86_64/{item.relative_to(v1_dir).as_posix()}")
        p_ver = self.root / "rc-ver-mismatch"
        with self.assertRaisesRegex(ValueError, "does not match SDK version"):
            self._sdk_install(p_ver, source=ver_tar)
        self.assertFalse(p_ver.exists())

        for label, bad_py in (
            ("nameerror", "undefined_symbol_xyz\n"),
            ("bad_inputs", 'RELEASE_INPUTS = {".": 12345}\n'),
            ("bad_optional", 'RELEASE_INPUTS = {}\nOPTIONAL_BENCH_RESULTS = 12345\n'),
        ):
            with self.subTest(label=label):
                stage_bad = self.root / f"stage-bad-{label}"
                shutil.copytree(v1_dir, stage_bad)
                (stage_bad / "build.py").write_text(bad_py, encoding="utf-8")
                bad_tar = self.root / f"bad-{label}.tar.gz"
                with tarfile.open(bad_tar, "w:gz") as tf:
                    for item in sorted(stage_bad.rglob("*")):
                        if item.is_file():
                            tf.add(item, arcname=f"{build.RELEASE}/{item.relative_to(stage_bad).as_posix()}")
                p_bp = self.root / f"rc-bp-{label}"
                with self.assertRaisesRegex(ValueError, "invalid release manifest"):
                    self._sdk_install(p_bp, source=bad_tar)
                self.assertFalse(p_bp.exists())

        # 5. Concurrent failing install cleaning newly-created prefix dirs does not break waiting valid install.
        p_race = self.root / "rc-race"
        a_ready_r, a_ready_w = os.pipe()
        a_go_r, a_go_w = os.pipe()
        b_ready_r, b_ready_w = os.pipe()
        wrong_host = self.root / "wrong-host-race.tar.gz"
        with tarfile.open(wrong_host, "w:gz") as tf:
            info = tarfile.TarInfo("gordon-0.1.0-aarch64-linux/README.md")
            info.size = 1
            tf.addfile(info, io.BytesIO(b"x"))
        env_base = {
            **os.environ,
            "PYTHONPATH": f"{self.source}:{self.source / 'tools'}",
            "CC": "/nonexistent-cc",
            "GORDON_ZIG": "/nonexistent-zig",
        }
        code_a = (
            "import os, sys; import build; from gordon import sdk\n"
            "orig = sdk.stage_payload\n"
            "def hooked(*a, **kw):\n"
            "    os.write(int(os.environ['A_READY']), b'A')\n"
            "    os.read(int(os.environ['A_GO']), 1)\n"
            "    return orig(*a, **kw)\n"
            "sdk.stage_payload = hooked\n"
            f"build.main(['install', '--from', {str(wrong_host)!r}, '--prefix', {str(p_race)!r}])\n"
        )
        code_b = (
            "import fcntl, os, sys; import build\n"
            "orig = fcntl.flock\n"
            "def hooked(fd, op):\n"
            "    os.write(int(os.environ['B_READY']), b'B')\n"
            "    return orig(fd, op)\n"
            "fcntl.flock = hooked\n"
            f"build.main(['install', '--from', {str(v1_archive)!r}, '--prefix', {str(p_race)!r}])\n"
        )
        pa = subprocess.Popen(
            [sys.executable, "-B", "-c", code_a],
            env={**env_base, "A_READY": str(a_ready_w), "A_GO": str(a_go_r)},
            pass_fds=(a_ready_w, a_go_r),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        os.close(a_ready_w)
        os.close(a_go_r)
        try:
            self.assertEqual(os.read(a_ready_r, 1), b"A")
            pb = subprocess.Popen(
                [sys.executable, "-B", "-c", code_b],
                env={**env_base, "B_READY": str(b_ready_w)},
                pass_fds=(b_ready_w,),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            os.close(b_ready_w)
            self.assertEqual(os.read(b_ready_r, 1), b"B")
            os.write(a_go_w, b"G")
            _, err_a = pa.communicate(timeout=30)
            _, err_b = pb.communicate(timeout=60)
            self.assertNotEqual(pa.returncode, 0, err_a)
            self.assertEqual(pb.returncode, 0, err_b)
            self.assertTrue((p_race / "lib" / build.RELEASE / "bin/gordon").is_file())
            self.assertTrue((p_race / "bin/gordon").is_symlink())
        finally:
            os.close(a_ready_r)
            os.close(a_go_w)
            os.close(b_ready_r)

    def test_final_accept_tilde_archive_utf8_checksum_and_concurrent_prefix_windows(self):
        v1_archive, v1_dir = self._make_archive("v1", "v1-fa")
        v2_archive, _ = self._make_archive("v2", "v2-fa")

        # 1. --from ~/archive.tar.gz expands leading ~ consistently for install and upgrade.
        fake_home = self.root / "fa-home"
        fake_home.mkdir()
        home_v1 = fake_home / "v1.tar.gz"
        home_v2 = fake_home / "v2.tar.gz"
        shutil.copy2(v1_archive, home_v1)
        shutil.copy2(v2_archive, home_v2)
        p_tilde = self.root / "fa-tilde"
        with patch.dict(os.environ, {"HOME": str(fake_home)}):
            self._sdk_install(p_tilde, source=Path("~/v1.tar.gz"))
            self._sdk_upgrade(p_tilde, source=Path("~/v2.tar.gz"))
        self.assertIn("v2-fa", (p_tilde / "lib" / build.RELEASE / "README.md").read_text(encoding="utf-8"))
        sdk.uninstall(p_tilde)

        # 2. UTF-8 (including BOM and non-ASCII filenames) checksum files work cleanly.
        u_dir = self.root / "fa-unicode"
        u_dir.mkdir()
        u_tar = u_dir / "发布包-v1.tar.gz"
        shutil.copy2(v1_archive, u_tar)
        csum = u_dir / "SHA256SUMS"
        csum.write_text(f"{build.fingerprint(u_tar)}  *{u_tar.name}\n", encoding="utf-8-sig")
        p_utf8 = self.root / "fa-utf8-prefix"
        self._sdk_install(p_utf8, source=u_tar, sha256=str(csum))
        sdk.uninstall(p_utf8)

        # 3. Broken release_files() inside --from SDK_DIR raises clean ValueError without prefix leak.
        bad_sdk = self.root / "fa-bad-sdk"
        shutil.copytree(v1_dir, bad_sdk)
        (bad_sdk / "build.py").write_text("def release_files(root=None):\n    raise RuntimeError('boom')\n",
                                          encoding="utf-8")
        p_bad_sdk = self.root / "fa-bad-sdk-prefix"
        with self.assertRaisesRegex(ValueError, "invalid release manifest"):
            self._sdk_install(p_bad_sdk, source=bad_sdk)
        self.assertFalse(p_bad_sdk.exists())

        # 4. Concurrent prefix removal during _resolve_prefix / before lib_dir.lstat() retries cleanly.
        wrong_host = self.root / "fa-wrong-host.tar.gz"
        with tarfile.open(wrong_host, "w:gz") as tf:
            info = tarfile.TarInfo("gordon-0.1.0-aarch64-linux/README.md")
            info.size = 1
            tf.addfile(info, io.BytesIO(b"x"))
        env_base = {
            **os.environ,
            "PYTHONPATH": f"{self.source}:{self.source / 'tools'}",
            "CC": "/nonexistent-cc",
            "GORDON_ZIG": "/nonexistent-zig",
        }
        for hook_label, hook_src in (
            ("after_resolve",
             "orig = sdk._resolve_prefix\n"
             "once = False\n"
             "def hooked(*a, **kw):\n"
             "    global once\n"
             "    res = orig(*a, **kw)\n"
             "    if not once:\n"
             "        once = True\n"
             "        os.write(int(os.environ['B_READY']), b'B')\n"
             "        os.read(int(os.environ['B_GO']), 1)\n"
             "    return res\n"
             "sdk._resolve_prefix = hooked\n"),
            ("mid_resolve",
             "orig = sdk._check_confined_subdir\n"
             "once = False\n"
             "def hooked(resolved, name, uid):\n"
             "    global once\n"
             "    if not once and name == 'lib':\n"
             "        once = True\n"
             "        os.write(int(os.environ['B_READY']), b'B')\n"
             "        os.read(int(os.environ['B_GO']), 1)\n"
             "    return orig(resolved, name, uid)\n"
             "sdk._check_confined_subdir = hooked\n"),
        ):
            with self.subTest(hook=hook_label):
                p_race = self.root / f"fa-race-{hook_label}"
                a_r, a_w = os.pipe()
                ag_r, ag_w = os.pipe()
                b_r, b_w = os.pipe()
                bg_r, bg_w = os.pipe()
                code_a = (
                    "import os; import build; from gordon import sdk\n"
                    "orig = sdk.stage_payload\n"
                    "def hooked(*a, **kw):\n"
                    "    os.write(int(os.environ['A_READY']), b'A')\n"
                    "    os.read(int(os.environ['A_GO']), 1)\n"
                    "    return orig(*a, **kw)\n"
                    "sdk.stage_payload = hooked\n"
                    f"build.main(['install', '--from', {str(wrong_host)!r}, '--prefix', {str(p_race)!r}])\n"
                )
                code_b = (
                    "import os; import build; from gordon import sdk\n"
                    f"{hook_src}"
                    f"build.main(['install', '--from', {str(v1_archive)!r}, '--prefix', {str(p_race)!r}])\n"
                )
                pa = subprocess.Popen(
                    [sys.executable, "-B", "-c", code_a], cwd=self.root,
                    env={**env_base, "A_READY": str(a_w), "A_GO": str(ag_r)},
                    pass_fds=(a_w, ag_r), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                os.close(a_w); os.close(ag_r)
                try:
                    self.assertEqual(os.read(a_r, 1), b"A")
                    pb = subprocess.Popen(
                        [sys.executable, "-B", "-c", code_b], cwd=self.root,
                        env={**env_base, "B_READY": str(b_w), "B_GO": str(bg_r)},
                        pass_fds=(b_w, bg_r), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    )
                    os.close(b_w); os.close(bg_r)
                    self.assertEqual(os.read(b_r, 1), b"B")
                    os.write(ag_w, b"G")
                    pa.communicate(timeout=30)
                    self.assertNotEqual(pa.returncode, 0)
                    os.write(bg_w, b"G")
                    _, err_b = pb.communicate(timeout=60)
                    self.assertEqual(pb.returncode, 0, err_b)
                    self.assertTrue((p_race / "bin/gordon").is_symlink())
                finally:
                    for fd in (a_r, ag_w, b_r, bg_w):
                        os.close(fd)

        # 5. Stale-lock retry never deletes prefix/bin while a concurrent winner holds the live lock.
        p3 = self.root / "fa-3proc-stale"
        pipes = [os.pipe() for _ in range(13)]
        (al_r, al_w), (ag1_r, ag1_w), (alk_r, alk_w), (ag2_r, ag2_w), \
            (bb_r, bb_w), (bg1_r, bg1_w), (bfl_r, bfl_w), (bst_r, bst_w), (bg2_r, bg2_w), \
            (bi2_r, bi2_w), (bg3_r, bg3_w), (cs_r, cs_w), (cg_r, cg_w) = pipes
        code_a3 = (
            "import os; from pathlib import Path; import build; from gordon import sdk\n"
            "orig_mkdir = Path.mkdir\n"
            "def hm(self, *a, **kw):\n"
            "    res = orig_mkdir(self, *a, **kw)\n"
            f"    if self == Path({str(p3 / 'lib')!r}):\n"
            "        os.write(int(os.environ['A_LIB']), b'1')\n"
            "        os.read(int(os.environ['A_GO1']), 1)\n"
            "    return res\n"
            "Path.mkdir = hm\n"
            "orig_st = sdk.stage_payload\n"
            "def hs(*a, **kw):\n"
            "    os.write(int(os.environ['A_LK']), b'2')\n"
            "    os.read(int(os.environ['A_GO2']), 1)\n"
            "    return orig_st(*a, **kw)\n"
            "sdk.stage_payload = hs\n"
            f"build.main(['install', '--from', {str(wrong_host)!r}, '--prefix', {str(p3)!r}])\n"
        )
        code_b3 = (
            "import fcntl, os; from pathlib import Path; import build; from gordon import sdk\n"
            "orig_mkdir = Path.mkdir\n"
            "orig_flock = fcntl.flock\n"
            "orig_lstat = Path.lstat\n"
            "orig_res = sdk._resolve_prefix\n"
            "done_bin = False\n"
            "def hm(self, *a, **kw):\n"
            "    global done_bin\n"
            "    res = orig_mkdir(self, *a, **kw)\n"
            f"    if not done_bin and self == Path({str(p3 / 'bin')!r}):\n"
            "        done_bin = True\n"
            "        os.write(int(os.environ['B_BIN']), b'1')\n"
            "        os.read(int(os.environ['B_GO1']), 1)\n"
            "    return res\n"
            "Path.mkdir = hm\n"
            "fl_seen = False\n"
            "def hf(fd, op):\n"
            "    global fl_seen\n"
            "    if not fl_seen:\n"
            "        fl_seen = True\n"
            "        os.write(int(os.environ['B_FL']), b'F')\n"
            "    return orig_flock(fd, op)\n"
            "fcntl.flock = hf\n"
            "stale_hit = False\n"
            "def hl(self, *a, **kw):\n"
            "    global stale_hit\n"
            "    try:\n"
            "        return orig_lstat(self, *a, **kw)\n"
            "    except FileNotFoundError:\n"
            f"        if fl_seen and not stale_hit and self == Path({str(p3 / 'lib')!r}):\n"
            "            stale_hit = True\n"
            "            os.write(int(os.environ['B_STALE']), b'2')\n"
            "            os.read(int(os.environ['B_GO2']), 1)\n"
            "        raise\n"
            "Path.lstat = hl\n"
            "res_calls = 0\n"
            "def hr(*a, **kw):\n"
            "    global res_calls\n"
            "    res_calls += 1\n"
            "    if res_calls == 2:\n"
            "        os.write(int(os.environ['B_I2']), b'3')\n"
            "        os.read(int(os.environ['B_GO3']), 1)\n"
            "    return orig_res(*a, **kw)\n"
            "sdk._resolve_prefix = hr\n"
            f"build.main(['install', '--from', {str(v1_archive)!r}, '--prefix', {str(p3)!r}])\n"
        )
        code_c3 = (
            "import os; import build; from gordon import sdk\n"
            "orig_st = sdk.stage_payload\n"
            "def hs(*a, **kw):\n"
            "    os.write(int(os.environ['C_ST']), b'1')\n"
            "    os.read(int(os.environ['C_GO']), 1)\n"
            "    return orig_st(*a, **kw)\n"
            "sdk.stage_payload = hs\n"
            f"build.main(['install', '--from', {str(v2_archive)!r}, '--prefix', {str(p3)!r}])\n"
        )
        pa3 = subprocess.Popen(
            [sys.executable, "-B", "-c", code_a3], cwd=self.root,
            env={**env_base, "A_LIB": str(al_w), "A_GO1": str(ag1_r), "A_LK": str(alk_w), "A_GO2": str(ag2_r)},
            pass_fds=(al_w, ag1_r, alk_w, ag2_r), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        os.close(al_w); os.close(ag1_r); os.close(alk_w); os.close(ag2_r)
        try:
            self.assertEqual(os.read(al_r, 1), b"1")
            pb3 = subprocess.Popen(
                [sys.executable, "-B", "-c", code_b3], cwd=self.root,
                env={**env_base, "B_BIN": str(bb_w), "B_GO1": str(bg1_r), "B_FL": str(bfl_w),
                     "B_STALE": str(bst_w), "B_GO2": str(bg2_r), "B_I2": str(bi2_w), "B_GO3": str(bg3_r)},
                pass_fds=(bb_w, bg1_r, bfl_w, bst_w, bg2_r, bi2_w, bg3_r),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            os.close(bb_w); os.close(bg1_r); os.close(bfl_w); os.close(bst_w); os.close(bg2_r); os.close(bi2_w); os.close(bg3_r)
            self.assertEqual(os.read(bb_r, 1), b"1")
            os.write(ag1_w, b"G")
            self.assertEqual(os.read(alk_r, 1), b"2")
            os.write(bg1_w, b"G")
            self.assertEqual(os.read(bfl_r, 1), b"F")
            os.write(ag2_w, b"G")
            pa3.communicate(timeout=30)
            self.assertNotEqual(pa3.returncode, 0)
            # B woke up on stale flock(L1) and observed missing L1; now launch C to take live flock(L2).
            self.assertEqual(os.read(bst_r, 1), b"2")
            pc3 = subprocess.Popen(
                [sys.executable, "-B", "-c", code_c3], cwd=self.root,
                env={**env_base, "C_ST": str(cs_w), "C_GO": str(cg_r)},
                pass_fds=(cs_w, cg_r), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            os.close(cs_w); os.close(cg_r)
            self.assertEqual(os.read(cs_r, 1), b"1")
            # Let B complete its stale-lock retry exit up to start of iteration 2.
            os.write(bg2_w, b"G")
            self.assertEqual(os.read(bi2_r, 1), b"3")
            # p3/bin must still exist while C holds the live lock!
            self.assertTrue((p3 / "bin").is_dir())
            os.write(cg_w, b"G")
            _, err_c3 = pc3.communicate(timeout=60)
            os.write(bg3_w, b"G")
            _, err_b3 = pb3.communicate(timeout=60)
            self.assertEqual(pc3.returncode, 0, err_c3)
            self.assertNotEqual(pb3.returncode, 0)
            self.assertIn("already installed", err_b3)
            self.assertTrue((p3 / "bin/gordon").is_symlink())
        finally:
            for fd in (al_r, ag1_w, alk_r, ag2_w, bb_r, bg1_w, bfl_r, bst_r, bg2_w, bi2_r, bg3_w, cs_r, cg_w):
                os.close(fd)

    def test_waiter_cancellation_retry_exhaustion_dir_identity_and_non_path_manifest(self):
        import signal

        v1_archive, v1_dir = self._make_archive("v1", "v1-cancel")
        v2_archive, _ = self._make_archive("v2", "v2-cancel")

        # 1. Non-Path and outside-root entries from release_files() raise consistent ValueError without prefix leak.
        for label, body in (
            ("str", "def release_files(root=None):\n    return ['README.md']\n"),
            ("int", "def release_files(root=None):\n    return [123]\n"),
            ("outside", "from pathlib import Path\ndef release_files(root=None):\n    return [Path('/etc/hosts')]\n"),
        ):
            with self.subTest(manifest=label):
                bad_sdk = self.root / f"cancel-bad-sdk-{label}"
                shutil.copytree(v1_dir, bad_sdk)
                (bad_sdk / "build.py").write_text(body, encoding="utf-8")
                p_bad = self.root / f"cancel-bad-prefix-{label}"
                with self.assertRaisesRegex(ValueError, "invalid release manifest"):
                    self._sdk_install(p_bad, source=bad_sdk)
                self.assertFalse(p_bad.exists())

        # 2. Single-process pre-lock interrupt cleans newly created prefix; replaced empty dir inode is preserved.
        p_solo = self.root / "cancel-solo-ki"

        def interrupt_before_lock(lib_dir):
            raise KeyboardInterrupt("solo interrupt before lock")

        with patch.object(sdk, "directory_lock", interrupt_before_lock):
            with self.assertRaises(KeyboardInterrupt):
                self._sdk_install(p_solo, source=v1_archive)
        self.assertFalse(p_solo.exists())

        p_ident = self.root / "cancel-dir-identity"
        (p_ident / "lib").mkdir(parents=True)

        def replace_bin_and_fail(*args, **kwargs):
            bin_dir = p_ident / "bin"
            old_ino = bin_dir.lstat().st_ino
            bin_dir.rmdir()
            for i in range(4):
                (p_ident / f"hold-ino-{i}").mkdir()
                bin_dir.mkdir()
                if bin_dir.lstat().st_ino != old_ino:
                    break
                bin_dir.rmdir()
            self.assertNotEqual(bin_dir.lstat().st_ino, old_ino)
            raise ValueError("fail after bin inode changed")

        with patch.object(sdk, "stage_payload", replace_bin_and_fail):
            with self.assertRaisesRegex(ValueError, "fail after bin inode changed"):
                self._sdk_install(p_ident, source=v1_archive)
        self.assertTrue((p_ident / "bin").is_dir())

        # 3. External SIGTERM / SIGINT on a waiter blocked on flock exits promptly without removing winner's bin/.
        env_base = {
            **os.environ,
            "PYTHONPATH": f"{self.source}:{self.source / 'tools'}",
            "CC": "/nonexistent-cc",
            "GORDON_ZIG": "/nonexistent-zig",
        }
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig.name):
                p_sig = self.root / f"cancel-waiter-{sig.name.lower()}"
                b1_r, b1_w = os.pipe()
                bg_r, bg_w = os.pipe()
                bblk_r, bblk_w = os.pipe()
                a1_r, a1_w = os.pipe()
                ag_r, ag_w = os.pipe()
                code_b = (
                    "import fcntl, os, signal, sys; import build; from gordon import sdk\n"
                    "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
                    "orig_res = sdk._resolve_prefix\n"
                    "orig_fl = fcntl.flock\n"
                    "once = False\n"
                    "def hres(*a, **kw):\n"
                    "    global once\n"
                    "    res = orig_res(*a, **kw)\n"
                    "    if not once:\n"
                    "        once = True\n"
                    "        os.write(int(os.environ['B_CREATED']), b'1')\n"
                    "        os.read(int(os.environ['B_GO']), 1)\n"
                    "    return res\n"
                    "sdk._resolve_prefix = hres\n"
                    "def hfl(fd, op):\n"
                    "    if not (op & fcntl.LOCK_NB):\n"
                    "        try:\n"
                    "            orig_fl(fd, op | fcntl.LOCK_NB)\n"
                    "        except BlockingIOError:\n"
                    "            os.write(int(os.environ['B_BLK']), b'1')\n"
                    "            return orig_fl(fd, op)\n"
                    "        raise RuntimeError('expected active holder')\n"
                    "    return orig_fl(fd, op)\n"
                    "fcntl.flock = hfl\n"
                    "try:\n"
                    f"    build.main(['install', '--from', {str(v1_archive)!r}, '--prefix', {str(p_sig)!r}])\n"
                    "except KeyboardInterrupt:\n"
                    "    sys.exit(130)\n"
                )
                code_a = (
                    "import os; import build; from gordon import sdk\n"
                    "orig_vc = sdk.verify_candidate\n"
                    "once = False\n"
                    "def hvc(*a, **kw):\n"
                    "    global once\n"
                    "    if not once:\n"
                    "        once = True\n"
                    "        os.write(int(os.environ['A_LOCKED']), b'1')\n"
                    "        os.read(int(os.environ['A_GO']), 1)\n"
                    "    return orig_vc(*a, **kw)\n"
                    "sdk.verify_candidate = hvc\n"
                    f"build.main(['install', '--from', {str(v2_archive)!r}, '--prefix', {str(p_sig)!r}])\n"
                )
                pb = subprocess.Popen(
                    [sys.executable, "-B", "-c", code_b], cwd=self.root,
                    env={**env_base, "B_CREATED": str(b1_w), "B_GO": str(bg_r), "B_BLK": str(bblk_w)},
                    pass_fds=(b1_w, bg_r, bblk_w), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                os.close(b1_w); os.close(bg_r); os.close(bblk_w)
                pa = None
                try:
                    self.assertEqual(os.read(b1_r, 1), b"1")
                    pa = subprocess.Popen(
                        [sys.executable, "-B", "-c", code_a], cwd=self.root,
                        env={**env_base, "A_LOCKED": str(a1_w), "A_GO": str(ag_r)},
                        pass_fds=(a1_w, ag_r), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    )
                    os.close(a1_w); os.close(ag_r)
                    self.assertEqual(os.read(a1_r, 1), b"1")
                    os.write(bg_w, b"G")
                    self.assertEqual(os.read(bblk_r, 1), b"1")
                    os.kill(pb.pid, sig)
                    pb.communicate(timeout=15)
                    self.assertNotEqual(pb.returncode, 0)
                    self.assertTrue((p_sig / "bin").is_dir())
                    os.write(ag_w, b"G")
                    _, err_a = pa.communicate(timeout=60)
                    self.assertEqual(pa.returncode, 0, err_a)
                    self.assertTrue((p_sig / "bin/gordon").is_symlink())
                finally:
                    for fd in (b1_r, bg_w, bblk_r, a1_r, ag_w):
                        os.close(fd)
                    for proc in (pa, pb):
                        if proc is not None and proc.poll() is None:
                            proc.kill(); proc.wait()
                sdk.uninstall(p_sig)

        # 4. Retry-8 exhaustion never deletes prefix/bin while another installer holds the live lock.
        p_r8 = self.root / "cancel-retry8"
        r_b1, w_b1 = os.pipe()
        r_bg, w_bg = os.pipe()
        r_c1, w_c1 = os.pipe()
        r_cg, w_cg = os.pipe()
        code_b8 = (
            "import os; import build; from gordon import sdk\n"
            "orig_res = sdk._resolve_prefix\n"
            "calls = 0\n"
            "def hres(*a, **kw):\n"
            "    global calls\n"
            "    calls += 1\n"
            "    if calls == 1:\n"
            "        res = orig_res(*a, **kw)\n"
            "        os.write(int(os.environ['B_RDY']), b'1')\n"
            "        os.read(int(os.environ['B_GO']), 1)\n"
            "        return res\n"
            "    raise FileNotFoundError('prefix churn')\n"
            "sdk._resolve_prefix = hres\n"
            "def hlock(lib_dir):\n"
            "    raise FileNotFoundError('lib removed before lock')\n"
            "sdk.directory_lock = hlock\n"
            f"build.main(['install', '--from', {str(v1_archive)!r}, '--prefix', {str(p_r8)!r}])\n"
        )
        code_c8 = (
            "import os; import build; from gordon import sdk\n"
            "orig_vc = sdk.verify_candidate\n"
            "once = False\n"
            "def hvc(*a, **kw):\n"
            "    global once\n"
            "    if not once:\n"
            "        once = True\n"
            "        os.write(int(os.environ['C_LK']), b'1')\n"
            "        os.read(int(os.environ['C_GO']), 1)\n"
            "    return orig_vc(*a, **kw)\n"
            "sdk.verify_candidate = hvc\n"
            f"build.main(['install', '--from', {str(v2_archive)!r}, '--prefix', {str(p_r8)!r}])\n"
        )
        pb8 = subprocess.Popen(
            [sys.executable, "-B", "-c", code_b8], cwd=self.root,
            env={**env_base, "B_RDY": str(w_b1), "B_GO": str(r_bg)},
            pass_fds=(w_b1, r_bg), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        os.close(w_b1); os.close(r_bg)
        pc8 = None
        try:
            self.assertEqual(os.read(r_b1, 1), b"1")
            pc8 = subprocess.Popen(
                [sys.executable, "-B", "-c", code_c8], cwd=self.root,
                env={**env_base, "C_LK": str(w_c1), "C_GO": str(r_cg)},
                pass_fds=(w_c1, r_cg), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            os.close(w_c1); os.close(r_cg)
            self.assertEqual(os.read(r_c1, 1), b"1")
            os.write(w_bg, b"G")
            _, err_b8 = pb8.communicate(timeout=30)
            self.assertNotEqual(pb8.returncode, 0)
            self.assertIn("changed repeatedly while locking", err_b8)
            self.assertTrue((p_r8 / "bin").is_dir())
            os.write(w_cg, b"G")
            _, err_c8 = pc8.communicate(timeout=60)
            self.assertEqual(pc8.returncode, 0, err_c8)
            self.assertTrue((p_r8 / "bin/gordon").is_symlink())
        finally:
            for fd in (r_b1, w_bg, r_c1, w_cg):
                os.close(fd)
            for proc in (pb8, pc8):
                if proc is not None and proc.poll() is None:
                    proc.kill(); proc.wait()
        sdk.uninstall(p_r8)

    def test_legacy_gordan_archive_rejected_and_existing_gordan_coexists(self):
        v1_archive, _ = self._make_archive("v1", "v1-gordon")
        v2_archive, _ = self._make_archive("v2", "v2-gordon")

        # Legacy Gordan archives are rejected without creating the target prefix.
        legacy_tar = self.root / "gordan-0.1.0-linux-x86_64.tar.gz"
        with tarfile.open(legacy_tar, "w:gz") as tf:
            info = tarfile.TarInfo("gordan-0.1.0-linux-x86_64/README.md")
            info.size = 4
            tf.addfile(info, io.BytesIO(b"old\n"))
        p_leg = self.root / "legacy-reject"
        with self.assertRaisesRegex(ValueError, "unexpected release directory name"):
            self._sdk_install(p_leg, source=legacy_tar)
        self.assertFalse(p_leg.exists())

        # Coexistence: Gordon install/upgrade/uninstall never touch legacy Gordan commands or lib dir.
        prefix = self.root / "coexist-prefix"
        old_lib = prefix / "lib/gordan-0.1.0-linux-x86_64"
        (old_lib / "bin").mkdir(parents=True)
        (prefix / "bin").mkdir(parents=True)
        for cmd in ("gordan", "gordanc"):
            (old_lib / "bin" / cmd).write_text("#!/bin/sh\necho legacy\n", encoding="utf-8")
            (old_lib / "bin" / cmd).chmod(0o755)
            (prefix / "bin" / cmd).symlink_to(f"../lib/gordan-0.1.0-linux-x86_64/bin/{cmd}")
        (old_lib / ".gordan-install.sha256").write_text("a" * 64 + "\n", encoding="ascii")

        for fn in (lambda: self._sdk_upgrade(prefix, source=v2_archive), lambda: sdk.uninstall(prefix)):
            with self.assertRaisesRegex(ValueError, "missing or unrelated command"):
                fn()

        target = self._sdk_install(prefix, source=v1_archive)
        self.assertFalse((target / ".gordan-install.sha256").exists())
        self._sdk_upgrade(prefix, source=v2_archive)
        sdk.uninstall(prefix)
        self.assertFalse(target.exists())
        self.assertEqual((prefix / "bin/gordan").readlink(), Path("../lib/gordan-0.1.0-linux-x86_64/bin/gordan"))
        self.assertEqual((prefix / "bin/gordanc").readlink(), Path("../lib/gordan-0.1.0-linux-x86_64/bin/gordanc"))
        self.assertEqual((old_lib / ".gordan-install.sha256").read_text(encoding="ascii"), "a" * 64 + "\n")
