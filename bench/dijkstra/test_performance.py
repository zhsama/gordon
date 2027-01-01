"""Exercise the Dijkstra gate without timing the host."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import check_performance as guard
import run


class PerformanceGate(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def compare(self, mode, samples):
        values = iter(samples)

        def sample(order):
            elapsed, faults = next(values)
            return {
                "base": {"median_build_ms": 100, "median_total_ms": 100, "median_found_ms": 100, "minflt": 100},
                "head": {"median_build_ms": elapsed, "median_total_ms": elapsed, "median_found_ms": elapsed, "minflt": faults},
            }

        return guard.compare(mode, mode, sample)

    def test_outlier_and_one_noisy_pass_are_tolerated(self):
        noisy = [(150, 100)] * guard.PAIRS
        normal = [(110, 100)] * (guard.PAIRS - 1) + [(999, 100)]
        self.assertEqual(self.compare("warm", normal), [])
        self.assertEqual(self.compare("warm", noisy + normal), [])
        self.assertEqual(self.compare("warm", noisy * 2), ["warm median_total_ms"])
        self.assertEqual(self.compare("spawn", [(115, 100)] * guard.PAIRS), [])
        self.assertEqual(self.compare("spawn", noisy * 2), ["spawn median_found_ms"])

    def test_same_metric_must_regress_twice(self):
        slow = [(120, 100)] * guard.PAIRS
        more_pages = [(95, 120)] * guard.PAIRS
        self.assertEqual(self.compare("alloc", slow + more_pages), [])
        self.assertEqual(self.compare("alloc", more_pages * 2), ["alloc minflt"])

    def test_compilation_has_a_separate_budget(self):
        self.assertEqual(self.compare("build", [(120, 100)] * guard.PAIRS), [])
        slow = [(121, 100)] * (2 * guard.PAIRS)
        self.assertEqual(self.compare("build", slow), ["build median_build_ms"])

    def test_failed_compiler_stops_the_gate(self):
        (self.work / "bench/dijkstra/langs/gordon").mkdir(parents=True)
        (self.work / "bin").mkdir()
        (self.work / "bin/gordon").symlink_to("/bin/false")
        with self.assertRaises(subprocess.CalledProcessError):
            guard.build_solver(self.work, self.work / "solver")

    def test_incorrect_or_incomplete_timed_results_fail(self):
        route = dict(src=1, dst=2, dist_dm=42, settled=2, path_len=2)
        output = "RUN 0 dist=42 settled=2 path_len=2 setup_ns=5 search_ns=95 total_ns=100\n"
        for bad in (output.replace("dist=42", "dist=99"), output.replace("settled=2", "settled=1"),
                    output.replace("total_ns=100", "total_ns=0"), ""):
            with self.subTest(output=bad), patch("run.subprocess.run") as launch:
                launch.return_value.stdout = bad
                with self.assertRaises(ValueError):
                    run.bench_inproc("launcher", "0", [route], "csr", {"head": "solver"}, "alloc", 0, 1)

    def test_changed_trace_fails_even_with_matching_summary(self):
        route = dict(src=1, dst=2, dist_dm=42, settled=2, path_len=2)

        def dump(command, **kwargs):
            parent = 1 if command[0] == "reference" else 2
            Path(command[-1]).write_bytes(struct.pack("<9I", 42, 2, 2, 1, 1, 2, parent, 1, 2))

        with patch("run.subprocess.run", side_effect=dump), self.assertRaisesRegex(ValueError, "trace"):
            run.verify_dump_parity({"base": "reference", "head": "solver"}, [route], "csr",
                                   self.work, self.work, require_exact=True)
