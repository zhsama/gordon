"""Exercise release dispatch and the benchmark's acceptance gate without installing Zig."""

import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import unittest

from bench import backends
from tools.bench_samples import backend_row


# Record the real dispatcher's link requests. Supply a known native ELF so the
# runner's validation and sampling can also be tested on hosts without Zig.
LINK_PROBE = r'''#!/usr/bin/env python3
import json, os, shutil, sys
from pathlib import Path

args = sys.argv[1:]
if args == ["version"]:
    print(os.environ["TEST_ZIG_VERSION"])
elif "--version" in args:
    print("test driver")
else:
    root = Path(__file__).parent
    with (root / "links").open("a") as stream:
        print(json.dumps([args, os.environ["ZIG_GLOBAL_CACHE_DIR"], os.environ["ZIG_LOCAL_CACHE_DIR"]]),
              file=stream)
    shutil.copy(root / "fixture", args[args.index("-o") + 1])
'''


@unittest.skipUnless(backends.GORDAN.is_file() and shutil.which("readelf") and shutil.which("strip"),
                     "requires the Linux release launcher and binutils")
class BackendBenchmark(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordan backend ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "result.json"
        self.zig = self.root / "zig"
        self.zig.write_text(LINK_PROBE)
        self.zig.chmod(0o755)

    def invoke(self, version=backends.ZIG_VERSION):
        env = dict(os.environ, TEST_ZIG_VERSION=version, GORDAN_CC="unwanted-cc", GORDAN_CLANG="unwanted-clang",
                   GORDANC="unwanted-compiler", GORDAN_ZIG="unwanted-zig")
        env.pop("ZIG_GLOBAL_CACHE_DIR", None)
        return subprocess.run([sys.executable, backends.__file__, "--workloads", "echo", "--zig", self.zig,
                               "--builds", "2", "--warmups", "1", "--runs", "3", "--output", self.output],
                              cwd=self.root, capture_output=True, text=True, env=env, timeout=30)

    def fixture(self, source):
        subprocess.run([backends.GORDAN.with_name("gordanc"), source, "-o", self.root / "fixture"],
                       check=True, timeout=5)

    def test_both_translations_use_one_driver_and_exclude_preflight_from_medians(self):
        self.fixture(backends.HERE / "echo/main.gd")
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(self.output.read_bytes())
        links = [json.loads(line) for line in (self.root / "links").read_text().splitlines()]
        self.assertEqual(len({(g, local) for _, g, local in links}), 1)
        self.assertEqual(len({args[args.index("-o") + 1] for args, *_ in links}), 6)
        for args, *_ in links:
            self.assertEqual(args[args.index("-target") + 1], "x86_64-linux-musl")
            self.assertIn("-static", args)
        for suffix in ("main.c", "main.ll"):
            self.assertEqual(sum(any(Path(arg).name == suffix for arg in args) for args, *_ in links), 3)

        rows = report["workloads"]["echo"]["samples"]
        for row in rows.values():
            self.assertEqual(len(row["builds"]), 2)
            self.assertEqual(len(row["run_ns"]), 3)
            self.assertEqual(row["median_build_ns"], median(b["build_ns"] for b in row["builds"]))
            self.assertEqual(row["median_run_ns"], median(row["run_ns"]))
        explicit = rows["native"]["explicit_builds"]
        self.assertEqual(rows["native"]["median_explicit_build_ns"], median(b["build_ns"] for b in explicit))
        for name, row in rows.items():
            backend_row(row, report["protocol"], name == "native", baseline=False)

        explicit[0]["raw_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "explicit native"):
            backend_row(rows["native"], report["protocol"], True, baseline=False)
        rows["llvm"]["preflight"]["raw_bytes"] += 1
        with self.assertRaisesRegex(ValueError, "backend build output"):
            backend_row(rows["llvm"], report["protocol"], False, baseline=False)

    def test_wrong_exit_with_correct_output_stops_before_sampling_and_preserves_previous_report(self):
        source = self.root / "wrong.gd"
        source.write_text('''fn main() -> i64 {
            if argc() > 1 { println(arg(1)); return 0; }
            eprintln("runtime error: index out of bounds");
            return 100;
        }''')
        self.fixture(source)
        self.output.write_text("previous")
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("returncode=100", result.stderr)
        self.assertEqual(len((self.root / "links").read_text().splitlines()), 1)
        self.assertEqual(self.output.read_text(), "previous")

    def test_wrong_driver_version_never_reaches_linker(self):
        result = self.invoke(version="0.0.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected Zig", result.stderr)
        self.assertFalse((self.root / "links").exists())
        self.assertFalse(self.output.exists())
