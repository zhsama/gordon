"""Exercise the public matrix protocol without external compilers or kernel timings."""

from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bench.matmul import measure


def reference(n):
    state = 42
    data = []
    for _ in range(2 * n * n):
        state = (state * 1103515245 + 12345) & 0x7fffffff
        data.append((state // 65536) % 1000)
    a, b = data[:n * n], data[n * n:]
    return sum(a[i * n + k] * b[k * n + j]
               for i in range(n) for j in range(n) for k in range(n))


def result(lang, variant, n, reps, low, middle, total):
    return (f"RESULT lang={lang} variant={variant} n={n} reps={reps} threads=1 "
            f"min_ms={low:.6f} median_ms={middle:.6f} checksum={total}\n").encode()


class MatrixProtocolTests(unittest.TestCase):
    def test_streamed_checksum_matches_direct_multiplication(self):
        for n in (1, 2, 7, 16, 17, 33):
            with self.subTest(n=n):
                self.assertEqual(measure.checksum(n), reference(n))

    def test_result_must_describe_exactly_one_matching_measurement(self):
        total = reference(17)
        valid = result("rattle-rust-dialect", "optimized", 17, 7, 1, 2, total)

        def parse(line):
            return measure.parse_result(line, "rattle", "optimized", 17, 7, total)

        self.assertEqual(parse(valid)["stdout"].encode(), valid)
        for old, new in [
            (b"rattle-rust-dialect", b"rattle"), (b"optimized", b"reordered"),
            (b"n=17", b"n=16"), (b"reps=7", b"reps=6"), (b"threads=1", b"threads=2"),
            (b"threads=1", b"threads=1 threads=1"), (b"threads=1 ", b""),
            (b"1.000000", b"3.000"), (b"1.000000", b"0.000"), (b"1.000000", b"-1"),
            (b"2.000000", b"nan"), (b"2.000000", b"inf"), (b"2.000000", b"9" * 400),
            (str(total).encode(), str(total + 1).encode()),
            (b"\n", b""), (b"\n", b" extra=1\n"), (b"\n", b"\n" + valid),
        ]:
            with self.subTest(old=old, new=new), self.assertRaises(RuntimeError):
                parse(valid.replace(old, new))
        with self.assertRaises(RuntimeError):
            measure.parse_result(valid.replace(b"reps=7", b"reps=1"), "rattle", "optimized", 17, 1, total)


class MatrixReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="matrix test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = self.root / "report.json"
        self.suite = self.root / "rattle-bench-src/matmul"
        (self.root / "main.gd").write_bytes(b"fixture Gordan")
        self.enterContext(patch.object(measure, "HERE", self.root))
        pins = {}
        for name in measure.PUBLIC_SHA256:
            path = self.suite / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"fixture {name}".encode())
            pins[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.enterContext(patch.dict(measure.PUBLIC_SHA256, pins))
        (self.root / "env.sh").write_text("export THREADS=8 BLOOD_THREADS=8 BLOOD_JOBS=8\n")
        for name in ("bin/gordanc", "bin/rustc"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"simulated compiler")
        self.enterContext(patch.dict(os.environ, GORDANC="override", LANG_LABEL="override",
                                     THREADS="4", BLOOD_JOBS="4", BLOOD_THREADS="4"))
        self.enterContext(patch.object(measure.signal, "signal"))
        self.enterContext(patch.object(measure.run, "ROOT", self.root))
        self.enterContext(patch.object(measure.run, "machine", return_value={}))
        self.enterContext(patch.object(measure.run, "executable", return_value=str(self.root / "bin/gordanc")))
        self.enterContext(patch.object(measure.run, "output", return_value=str(self.root)))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.order = []
        self.total = reference(17)
        self.elapsed = 2_000_000_000
        self.stderr = b""
        self.timed = self.enterContext(patch.object(measure.run, "timed", side_effect=self.simulate))

    def simulate(self, command, cwd=None, env=None):
        environment = env if env is not None else os.environ
        for key in ("THREADS", "BLOOD_THREADS", "BLOOD_JOBS"):
            self.assertEqual(environment[key], "1")
        if cwd:
            flag = "--output" if "--output" in command else "-o"
            binary = Path(command[command.index(flag) + 1])
            binary.write_bytes(binary.name.encode())
            return
        self.assertNotIn("LANG_LABEL", environment)
        self.assertNotIn("GORDANC", environment)
        binary, variant, n, reps = command
        tool = Path(binary).name
        index = self.order.count((variant, tool))
        self.order.append((variant, tool))
        # Give each variant a different denominator, and each process a different outlier.
        factor = {"naive": 3, "reordered": 2, "optimized": 1}[variant] if tool == "gordan" else 6
        middle = factor * (9, 1, 2)[index]
        label = {"rattle": "rattle-rust-dialect", "gordan-scalar": "gordan"}.get(tool, tool)
        line = result(label, variant, n, reps, (0.25, 0.5, 0.125)[index], middle, self.total)
        return self.elapsed, subprocess.CompletedProcess(command, 0, stdout=line, stderr=self.stderr)

    def invoke(self, *options):
        with patch.object(sys, "argv", ["measure.py", "--comparators", str(self.root),
                                        "--n", "17", "--output", str(self.report), *options]):
            measure.main()
        return json.loads(self.report.read_text())

    def test_serial_rounds_keep_raw_output_and_compare_within_each_variant(self):
        tools = ["gordan", "blood", "rattle", "rust", "gordan-scalar"]
        report = self.invoke("--tools", *tools, "--variants", "naive", "reordered", "optimized")
        self.assertEqual(report["input"]["expected_checksum"], self.total)
        self.assertEqual(self.order[:15], [("naive", t) for i in range(3) for t in tools[i:] + tools[:i]])
        for tool in tools:
            self.assertEqual(report["binaries"][tool]["sha256"], hashlib.sha256(tool.encode()).hexdigest())
        for variant, ratio in (("naive", 2), ("reordered", 3), ("optimized", 6)):
            rows = report["workloads"][variant]["samples"]
            self.assertEqual(rows["gordan"]["ratio_to_gordan"], 1)
            for tool in tools[1:]:
                self.assertEqual(rows[tool]["ratio_to_gordan"], ratio)
            self.assertEqual(rows["rust"]["median_min_ms"], 0.25)
            self.assertEqual(rows["rust"]["median_ms"], 12)
            self.assertEqual([p["median_ms"] for p in rows["rust"]["processes"]], [54, 6, 12])
            self.assertEqual(rows["rust"]["processes"][0]["stdout"].encode(),
                             result("rust", variant, 17, 7, 0.25, 54, self.total))

    def test_no_default_gordan_means_no_ratio(self):
        report = self.invoke("--tools", "gordan-scalar", "rust")
        for row in report["workloads"]["reordered"]["samples"].values():
            self.assertNotIn("ratio_to_gordan", row)

    def test_changed_public_source_fails_before_build(self):
        (self.suite / "blood/main.blood").write_bytes(b"local changes")
        with self.assertRaisesRegex(RuntimeError, "differs"):
            self.invoke()
        self.timed.assert_not_called()
        self.assertFalse(self.report.exists())

    def test_short_warmup_stderr_or_shared_wrong_answer_blocks_report(self):
        self.elapsed = 999_999_999
        with self.assertRaisesRegex(RuntimeError, "warm-up"):
            self.invoke()
        self.elapsed = 2_000_000_000
        self.stderr = b"warning"
        with self.assertRaisesRegex(RuntimeError, "stderr"):
            self.invoke()
        self.stderr = b""
        self.total += 1
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            self.invoke()
        self.assertFalse(self.report.exists())
