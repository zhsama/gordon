"""Check the Linux x86-64 runtime snapshot and the tool-free bootstrap path."""

from dataclasses import replace
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runtime import embed, x86


BINUTILS = (sys.platform == "linux" and platform.machine() == "x86_64"
            and all(shutil.which(tool) for tool in ("as", "ld", "objcopy", "nm", "readelf")))


class X86SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon x86 ")))
        self.runtime = self.work / "runtime 源码"
        shutil.copytree(x86.HERE, self.runtime, ignore=shutil.ignore_patterns("__pycache__"))
        self.output = self.work / "runtime 输出.gd"

    def run_script(self, script, *args, tools=False, error=None):
        env = os.environ.copy()
        if not tools:
            env["PATH"] = ""
        result = subprocess.run([sys.executable, "-I", "-S", "-B", self.runtime / script, *args],
                                cwd=self.work, env=env, capture_output=True, text=True, timeout=30)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_isolated_python_needs_no_external_tools_or_import_path(self):
        (self.runtime / "unrelated.s").write_bytes(b"not an assembly input")
        self.run_script("embed.py", "--frozen-x86", self.output)
        source = self.output.read_bytes()
        self.assertNotIn(b"\r", source)
        self.assertEqual(source, embed.generate(frozen_x86=True).encode("ascii"))

    def test_changed_inputs_and_damaged_image_do_not_replace_output(self):
        self.output.write_bytes(b"previous")
        for name in ("scan.s", "x86.py"):
            with self.subTest(name=name):
                path = self.runtime / name
                original = path.read_bytes()
                path.write_bytes(original + b"\n# changed\n")
                self.run_script("embed.py", "--frozen-x86", self.output, error="runtime/x86.py --update")
                path.write_bytes(original)
        snapshot = self.runtime / "x86.json"
        data = json.loads(snapshot.read_bytes())
        code = bytearray.fromhex(data["image"][0])
        code[0] ^= 1
        data["image"][0] = code.hex()
        snapshot.write_text(json.dumps(data), encoding="ascii")
        self.run_script("embed.py", "--frozen-x86", self.output, error="corrupt x86-64 runtime")
        self.assertEqual(self.output.read_bytes(), b"previous")

    def test_invalid_section_symbol_and_rel32_metadata(self):
        runtime = x86.frozen()
        size = len(runtime.image)
        site, target = struct.unpack_from("<HH", runtime.edges)
        for label, change in (
            ("64 KiB", dict(image=bytes(65536), parts=[0, 65536])),
            ("incomplete coverage", dict(parts=[0, size - 1])),
            ("empty part", dict(parts=[0, 0, size])),
            ("invalid entry", dict(symbols={**runtime.symbols, "rt_exit": size})),
            ("partial edge", dict(edges=runtime.edges[:-1])),
            ("overlap", dict(edges=runtime.edges[:4] + runtime.edges)),
            ("split displacement", dict(parts=[0, site + 2, size])),
            ("truncated displacement", dict(edges=struct.pack("<HH", size - 3, target))),
            ("wrong target", dict(edges=struct.pack("<HH", site, target ^ 1))),
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                replace(runtime, **change)

    @unittest.skipUnless(BINUTILS, "requires GNU binutils for Linux x86-64")
    def test_live_and_frozen_outputs_and_rebuilt_snapshot_match_byte_for_byte(self):
        (self.work / "scan.s").write_bytes(b"this file must not shadow the included scan.s")
        self.run_script("x86.py", "--check", tools=True)
        snapshot = self.runtime / "x86.json"
        original = snapshot.read_bytes()
        snapshot.write_bytes(original + b"\n")
        self.run_script("x86.py", "--check", tools=True, error="differs from x86.json")
        snapshot.unlink()
        self.run_script("embed.py", self.output, tools=True)
        live = self.output.read_bytes()
        self.run_script("x86.py", "--update", tools=True)
        self.assertEqual(snapshot.read_bytes(), original)
        self.run_script("embed.py", "--frozen-x86", self.output)
        self.assertEqual(self.output.read_bytes(), live)

    @unittest.skipUnless(BINUTILS, "requires GNU binutils for Linux x86-64")
    def test_update_rejects_untracked_includes_and_absolute_relocations(self):
        source = self.runtime / "runtime.s"
        original = source.read_bytes()
        (self.runtime / "new.s").write_bytes(b"")
        source.write_bytes(original + b'\n.include "new.s"\n')
        self.run_script("x86.py", "--update", tools=True, error="assembly dependencies differ")
        source.write_bytes(original + b"\n.quad rt_alloc\n")
        self.run_script("x86.py", "--update", tools=True, error="unsupported relocation")
        self.assertEqual((self.runtime / "x86.json").read_bytes(), x86.SNAPSHOT.read_bytes())


if __name__ == "__main__":
    unittest.main()
