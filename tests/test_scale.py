"""Exercise the scale runner without installing any comparison toolchain."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless((ROOT / "bin/gordan").is_file(), "build bin/gordan first")
class ScaleTests(unittest.TestCase):
    def test_wrong_output_is_isolated_to_one_tool_and_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "rattle").mkdir()
            (directory / "rattle/rattle").symlink_to(ROOT / "bin/gordan")
            # A stand-in comparator returns the right answer only for seed zero
            # on its second build. Its earlier sample must not yield a median.
            (directory / "wrong.gd").write_text("fn main() { println(1); }\n")
            wrapper = directory / "build-rattle"
            wrapper.write_text("""#!/bin/sh
set -eu
here=${0%/*}
src=main.gd
if [ ! -f "$here/started" ]; then
    touch "$here/started"
elif [ -f "$here/wrong.gd" ]; then
    mv "$here/wrong.gd" "$2.gd"
    src="$2.gd"
fi
exec "$here/rattle/rattle" build "$src" -o "$2"
""")
            wrapper.chmod(0o755)
            report = directory / "report.json"
            result = subprocess.run(
                [sys.executable, ROOT / "bench/scale.py", "--comparators", directory,
                 "--tools", "gordan", "rattle", "--sizes", "1", "65", "4097",
                 "--builds", "3", "--output", report],
                capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 1, result.stderr)
            workloads = json.loads(report.read_text())["workloads"]
            first = workloads["1"]["samples"]
            self.assertIn("expected", first["rattle"]["error"])
            self.assertEqual(first["rattle"]["failed_round"], 2)
            self.assertEqual(len(first["rattle"]["builds"]), 1)
            self.assertNotIn("median_build_ns", first["rattle"])
            self.assertNotIn("build_ratio_to_gordan", first["rattle"])
            self.assertEqual(len(first["gordan"]["builds"]), 3)

            # The last leaf must survive an incomplete group at each depth.
            for size in ("65", "4097"):
                for row in workloads[size]["samples"].values():
                    self.assertNotIn("error", row)
                    self.assertEqual(len(row["builds"]), 3)
                    self.assertGreater(row["build_ratio_to_gordan"], 0)
