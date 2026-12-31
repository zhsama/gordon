#!/usr/bin/env python3
"""Offline behavioral tests for bench/upstream/prepare.py."""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare  # noqa: E402


class PrepareContractTests(unittest.TestCase):
    def test_shared_json_fixture_create_reuse_and_refuse_conflict(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-upstream-fixture-") as tmp:
            base = Path(tmp)
            fixture = base / "grace_std_bench" / "payload.json"

            out = prepare.ensure_shared_json_fixture(fixture)
            self.assertEqual(out, fixture)
            self.assertEqual(fixture.stat().st_size, prepare.JSON_BYTES)
            self.assertEqual(prepare.sha256_file(fixture), prepare.JSON_SHA256)
            st1 = fixture.stat()

            prepare.ensure_shared_json_fixture(fixture)
            st2 = fixture.stat()
            self.assertEqual((st1.st_ino, st1.st_mtime_ns), (st2.st_ino, st2.st_mtime_ns))

            conflict = base / "conflict.json"
            original = b'[{"id":0,"name":"user_0","score":0,"active":true,"tags":["a","b"]}]'
            conflict.write_bytes(original)
            with self.assertRaisesRegex(RuntimeError, "refusing to overwrite conflicting shared fixture"):
                prepare.ensure_shared_json_fixture(conflict)
            self.assertEqual(conflict.read_bytes(), original)

            sym = base / "symlink.json"
            sym.symlink_to(fixture)
            with self.assertRaisesRegex(RuntimeError, "refusing to overwrite non-regular shared fixture"):
                prepare.ensure_shared_json_fixture(sym)
            self.assertTrue(sym.is_symlink())

    def test_safe_extract_tar_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-upstream-tar-") as tmp:
            base = Path(tmp)
            bad = base / "bad.tar.gz"
            with tarfile.open(bad, "w:gz") as tf:
                info = tarfile.TarInfo("../escape.txt")
                info.size = 3
                tf.addfile(info, io.BytesIO(b"bad"))
            with self.assertRaisesRegex(RuntimeError, "unsafe archive entry"):
                prepare.safe_extract_tar(bad, base / "out")

            bad_sym = base / "bad-sym.tar.gz"
            with tarfile.open(bad_sym, "w:gz") as tf:
                info = tarfile.TarInfo("link")
                info.type, info.linkname = tarfile.SYMTYPE, "../../etc/passwd"
                tf.addfile(info)
            with self.assertRaisesRegex(RuntimeError, "unsafe archive link"):
                prepare.safe_extract_tar(bad_sym, base / "out2")

            good = base / "good.tar.gz"
            with tarfile.open(good, "w:gz") as tf:
                info = tarfile.TarInfo("tool/bin")
                info.size = 3
                tf.addfile(info, io.BytesIO(b"ok\n"))
            prepare.safe_extract_tar(good, base / "good")
            self.assertEqual((base / "good/tool/bin").read_bytes(), b"ok\n")

    def test_offline_missing_source_fails_without_fetching(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-upstream-offline-") as tmp:
            base = Path(tmp)
            with self.assertRaisesRegex(RuntimeError, "pass --fetch"):
                prepare.main([
                    "--targets", "grace",
                    "--work-dir", str(base / "work"),
                    "--cache-dir", str(base / "cache"),
                    "--json-fixture", str(base / "payload.json"),
                ])

    def test_verify_binary_text_and_binary_stdout(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-upstream-verify-") as tmp:
            base = Path(tmp)
            raw = b"P4\n8 8\n\xff\x80\x00\xfe\xab\xcd\xef\x01"
            bin_script = base / "emit_bin.py"
            bin_script.write_text(f"#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write({raw!r})\n", encoding="utf-8")
            os.chmod(bin_script, 0o755)
            got = prepare.verify_binary(
                bin_script, [], expected_stdout=None,
                expected_sha256=hashlib.sha256(raw).hexdigest(), expected_bytes=len(raw), cwd=base,
            )
            self.assertEqual(got, raw)
            with self.assertRaisesRegex(RuntimeError, "sha256 mismatch"):
                prepare.verify_binary(bin_script, [], expected_stdout=None, expected_sha256="0" * 64, expected_bytes=len(raw), cwd=base)

            err_script = base / "emit_err.py"
            err_script.write_text("#!/usr/bin/env python3\nimport sys\nsys.stdout.write('ok\\n'); sys.stderr.write('w\\n')\n", encoding="utf-8")
            os.chmod(err_script, 0o755)
            with self.assertRaisesRegex(RuntimeError, "unexpected stderr"):
                prepare.verify_binary(err_script, [], expected_stdout="ok\n", expected_sha256=hashlib.sha256(b"ok\n").hexdigest(), expected_bytes=3, cwd=base)

    def test_resolve_clang_creates_shim_for_versioned_binary(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-upstream-clang-") as tmp:
            base = Path(tmp)
            mock_clang = base / "clang-19"
            mock_clang.write_text("#!/usr/bin/env bash\necho 'Debian clang version 19.1.7 (mock)'\n", encoding="utf-8")
            os.chmod(mock_clang, 0o755)
            cache = base / "cache"
            clang_bin, clang_path, libdir, ver = prepare.resolve_clang(mock_clang, None, cache)
            self.assertEqual(clang_bin, mock_clang.resolve())
            self.assertIsNone(libdir)
            self.assertEqual(ver, "Debian clang version 19.1.7 (mock)")
            self.assertTrue((cache / "clang-shim/clang").is_symlink())
            self.assertTrue(clang_path.startswith(str(cache / "clang-shim") + ":"))


if __name__ == "__main__":
    unittest.main()
