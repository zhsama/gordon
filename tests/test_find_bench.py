"""Guard the byte search protocol, independent oracle and whole-process sampling."""

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bench.find import measure


class FindBenchmark(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordan find ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_raw_module_through_both_gordan_builds(self):
        output = self.root / "results.json"
        subprocess.run([sys.executable, measure.__file__, "--file", "search.gd", "--bytes", "257",
                        "--tools", "gordan", "gordan-scalar", "--warmups", "0", "--runs", "1",
                        "--output", output], check=True, timeout=20, stdout=subprocess.DEVNULL)
        report = json.loads(output.read_text())
        source = measure.run.ROOT / "compiler/search.gd"
        case = report["workloads"]["compiler"]
        self.assertEqual(case["sha256"], measure.run.digest(source))
        self.assertEqual(set(case["samples"]), {"gordan", "gordan-scalar"})
        self.assertEqual(report["sha256"]["std/src/strings.gd"],
                         measure.run.digest(measure.run.ROOT / "std/src/strings.gd"))
        self.check_positions(case, source.read_bytes())

    def check_positions(self, case, data):
        expected = []
        starts = 0
        for needle in map(bytes.fromhex, case["needles_hex"]):
            positions = range(len(data) - len(needle) + 1)
            starts += len(positions)
            expected.extend(i for i in positions if data.startswith(needle, i))
            expected.append(-1)
        self.assertEqual(case["candidate_starts"], starts)
        self.assertEqual(list(map(int, case["expected_stdout"].splitlines())), expected)
        self.assertGreater(starts, len(data))

    def test_release_files_once_and_variable_binary_with_overlaps(self):
        modules = self.root / "repo/compiler"
        modules.mkdir(parents=True)
        for name in measure.COMPILER:
            (modules / name).write_bytes(name.encode() * 4)
        (modules / "private.gd").write_bytes(b"not shipped")
        with patch.object(measure.run, "ROOT", modules.parent):
            cases = measure.prepare_inputs(self.root, None, 257)
        data = (self.root / "compiler").read_bytes()
        self.assertEqual(data, b"".join(name.encode() * 4 for name in sorted(measure.COMPILER)))
        for name, case in cases.items():
            self.check_positions(case, (self.root / name).read_bytes())
        self.assertIn("128\n130\n132\n", cases["binary"]["expected_stdout"])
        larger = self.root / "larger"
        larger.mkdir()
        other = measure.prepare_inputs(larger, "search.gd", 4096)["binary"]
        self.assertGreater(other["candidate_starts"], cases["binary"]["candidate_starts"])
        self.assertNotEqual(other["expected_stdout"], cases["binary"]["expected_stdout"])

    def test_all_offsets_checked_during_warmups_and_rotated_samples(self):
        args = argparse.Namespace(tools=["gordan", "rust"], warmups=1, runs=3)
        case = measure.write_case(self.root / "input", b"ababa", [b"aba", b"abc"])
        binaries = {tool: self.root / tool for tool in args.tools}
        order = []
        stdout = b"0\n2\n-1\n-1\n"

        def timed(command):
            order.append(Path(command[0]).name)
            return len(order), subprocess.CompletedProcess(command, 0, stdout=stdout, stderr=b"")

        def sample():
            measure.benchmark(args, self.root, {"input": case}, binaries)

        with patch.object(measure.run, "timed", side_effect=timed), redirect_stdout(io.StringIO()):
            sample()
            self.assertEqual(order, ["rust", "gordan", "gordan", "rust"] * 2)
            self.assertEqual(case["samples"]["gordan"],
                             {"run_ns": [3, 6, 7], "min_ns": 3, "median_ns": 6, "max_ns": 7})
            # Same number and sum of hits, different positions.
            stdout = b"1\n1\n-1\n-1\n"
            with self.assertRaisesRegex(RuntimeError, "expected"):
                sample()
            self.assertEqual(len(order), 9)
