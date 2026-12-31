"""Compile foreign callers against the generated ABI and exercise the proof gate."""

from contextlib import contextmanager
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin" / "gordon"
COMPILER = ROOT / "bin" / "gordonc"


class LibraryExports(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="gordon export ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.file = self.root / "functions.gd"
        self.out = self.root / "pkg" / "math"

    def invoke(self, *args, status=0):
        env = dict(os.environ)
        env.setdefault("GORDON_CC", "cc")
        result = subprocess.run([CLI, "export", *args, "-o", self.out], cwd=self.root, env=env,
                                stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=45)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout if not status else result.stderr

    def caller(self, body, artifact="gordon.c"):
        path = self.root / "caller.c"
        path.write_text('#include "gordon.h"\n#include <assert.h>\n#include <string.h>\n'
                        '#include <math.h>\nint main(void) {\n' + body + '\nreturn 0;\n}\n')
        program = self.root / "consumer"
        subprocess.run(["cc", "-std=c11", "-O2", "-ffp-contract=off", "-fno-strict-aliasing", "-Werror",
                        "-I", self.out, path, self.out / artifact, "-lm", "-o", program], check=True, timeout=30)
        result = subprocess.run([program], cwd=self.root, env=dict(os.environ, LD_LIBRARY_PATH=str(self.out)),
                                capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))

    def test_verified_shared_library_commits_only_successful_writes(self):
        result = self.invoke(ROOT / "examples/proofs/updates.gd", "--function", "swap",
                             "--function", "increment", "--verify", "-j", "2", "--kind", "shared")
        self.assertIn("verified swap", result)
        self.assertIn("verified increment", result)
        self.caller("""
            int64_t a[] = {INT64_MIN, 0, INT64_MAX};
            uint8_t b[] = {255, 11};
            assert(gordon_swap(a, 3, 0, 3));
            assert(gordon_swap(NULL, 3, 0, 2));
            assert(gordon_swap(a, SIZE_MAX, 0, 2));
            assert(a[0] == INT64_MIN && a[1] == 0 && a[2] == INT64_MAX);
            assert(!gordon_swap(a, 3, 2, 0));
            assert(a[0] == INT64_MAX && a[2] == INT64_MIN);
            assert(!gordon_increment(b, 2, 0));
            assert(b[0] == 0 && b[1] == 11);
        """, "gordon.so")

    def test_failing_postcondition_drops_snapshots_and_preserves_host(self):
        self.file.write_text("""
            fn update(a: vec32, b: vec32, v: i64) -> i64
                requires len(a) == 2 && len(b) == 2;
                modifies b, a;
                ensures a[0] == old(a)[0] + 1 && b[1] == old(b)[1] + 1;
            {
                a[0] = a[0] + 1;
                a[1] = 99;
                b[0] = b[0] + 1;
                b[1] = v;
                return v;
            }
            fn unused() { println("not part of this library"); }
        """)
        self.invoke(self.file, "--function", "update")
        self.caller("""
            uint32_t data[] = {2, 3, 4};
            int64_t out = 68;
            for (int i = 0; i < 100; ++i) {
                const char *error = gordon_update(data, 2, data + 1, 2, 9, &out);
                assert(error && !strcmp(error, "postcondition failed"));
                assert(data[0] == 2 && data[1] == 3 && data[2] == 4 && out == 68);
            }
            assert(gordon_update(data, 2, data + 1, 2, 5, NULL));
            assert(data[0] == 2 && data[1] == 3 && data[2] == 4);
            assert(!gordon_update(data, 2, data + 1, 2, INT64_C(4294967301), &out));
            assert(data[0] == 3 && data[1] == 4 && data[2] == 5);
            assert(out == INT64_C(4294967301));
        """)

    def test_scalar_and_span_conversions_with_nuls_and_negative_zero(self):
        self.file.write_text(r'''
            fn maths::pick(f: f64, ok: bool, data: vecf, s: str) -> f64 {
                if ok && s == "A\0B" { return data[0]; }
                return f;
            }
            fn empty(s: str) -> bool { return len(s) == 0; }
            fn parse(s: str) -> f64 { return parse_float(s); }
            fn hello() {}
        ''')
        self.invoke(self.file, "--function", "maths::pick", "--function", "empty",
                    "--function", "parse", "--function", "hello", "--kind", "object")
        self.caller(r'''
            double v = -0.0, out = 42.25;
            uint8_t truth = 9;
            assert(!gordon_hello());
            assert(!gordon_empty(NULL, 0, &truth) && truth == 1);
            assert(!gordon_empty("a", 1, &truth) && truth == 0);
            assert(gordon_maths_pick(9.5, 1, NULL, 0, "A\0B", 3, &out));
            assert(out == 42.25);
            assert(!gordon_maths_pick(9.5, 8, &v, 1, "A\0B", 3, &out));
            assert(signbit(out) && out == 0);
            assert(!gordon_maths_pick(9.5, 0, NULL, 0, NULL, 0, &out) && out == 9.5);
            assert(gordon_parse("unreadable", 10, &out) && out == 9.5);
            assert(!gordon_parse("0.25", 4, &out) && out == 0.25);
        ''', "gordon.o")

    def test_project_and_recursive_measure(self):
        self.file.write_text((ROOT / "examples/proofs/recursion.gd").read_text())
        self.invoke(self.file, "--function", "distance", "--verify")
        self.caller("""
            int64_t out = -1;
            assert(gordon_distance(-1, 0, &out) && out == -1);
            assert(!gordon_distance(7, 28, &out) && out == 21);
        """)
        header = self.out / "gordon.h"
        before = header.read_bytes()
        self.invoke(self.file, "--function", "distance", status=1)
        self.assertEqual(header.read_bytes(), before)
        self.out = self.root / "stdlib"
        self.invoke(ROOT / "std", "--locked", "--function", "int_midpoint", "--verify")
        self.caller("""
            int64_t out = 0;
            assert(!gordon_int_midpoint(INT64_MIN, INT64_MAX, &out) && out == -1);
        """)

    def test_failed_proof_never_publishes_the_bundle(self):
        self.file.write_text("""
            fn ok(x: i64) -> i64 { return x; }
            fn bad(x: i64) -> i64 ensures result > x; { return x + 1; }
            fn spin() { while true {} }
        """)
        for target in ("bad", "spin"):
            with self.subTest(target=target):
                self.invoke(self.file, "--function", "ok", "--function", target, "--verify", status=1)
                self.assertFalse(self.out.exists())
        self.invoke(self.file, "--function", "ok", "--verify")
        self.assertTrue((self.out / "gordon.h").is_file())

    def test_rejects_ambiguous_symbols_host_effects_and_unsupported_values(self):
        self.file.write_text("""
            fn a::b() {}
            fn a_b() {}
            fn text_value() -> str { return "bad"; }
            struct Pair { x: i64, y: i64 }
            fn opaque(p: Pair) -> i64 { return p.x; }
            fn output() { print(1); }
            fn call_output() { output(); }
        """)
        for name in ("a_b", "a::b", "text_value", "opaque", "call_output", "unknown", "a:::b"):
            with self.subTest(name=name):
                self.invoke(self.file, "--function", "a::b", "--function", name, status=1)
                self.assertFalse(self.out.exists())
        self.file.write_text("var x: i64 = 1; fn f() -> i64 { return x; }")
        self.assertIn("global", self.invoke(self.file, "--function", "f", status=1))
        self.assertFalse(self.out.exists())

    def test_export_does_not_lock_a_project_across_linking_or_publish_after_an_edit(self):
        project = self.root / "editable"
        subprocess.run([CLI, "new", "--lib", project], capture_output=True, check=True, timeout=10)
        source = project / "src/lib.gd"
        source.write_text("fn current() -> i64 { return 1; }")
        subprocess.run([CLI, "lock"], cwd=project, capture_output=True, check=True, timeout=10)
        driver = self.root / "cc"
        driver.write_text(f"""#!/usr/bin/env python3
from pathlib import Path
import subprocess, sys
subprocess.run([{str(CLI)!r}, 'check', '--locked'], cwd={str(project)!r}, check=True, timeout=10)
Path({str(source)!r}).write_text('fn current() -> i64 {{ return 2; }}')
subprocess.run(['cc', *sys.argv[1:]], check=True)
""")
        driver.chmod(0o755)
        with patch.dict(os.environ, GORDON_CC=str(driver)):
            message = self.invoke(project, "--function", "current", "--locked", "--verify",
                                  "--kind", "object", status=1)
        self.assertIn("source changed during build", message)
        self.assertFalse(self.out.exists())

    def test_foreign_caller_is_told_about_unchecked_assumptions(self):
        self.file.write_text("""
            fn safe(x: i64) -> i64 requires x > 0; { return x; }
            fn binary::get(x: i64) -> i64 ghost requires x > 0; { return x; }
        """)
        self.invoke(self.file, "--function", "safe", "--function", "binary::get", "--verify")
        header = (self.out / "gordon.h").read_text()
        self.assertIn("ghost preconditions of binary::get", header)
        self.assertNotIn("ghost preconditions of safe", header)

    def test_compiler_preserves_sources_and_refuses_erasure_for_foreign_callers(self):
        source = b"fn identity(x: i64) -> i64 { return x; }"
        self.file.write_bytes(source)
        output = self.root / "foreign.c"
        command = [COMPILER, self.file, "--emit-c-lib", "--export", "identity", "-o", output, "--header"]
        result = subprocess.run([*command, self.file], capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.file.read_bytes(), source)
        header = output.with_suffix(".h")
        result = subprocess.run([*command, header, "--emit-ir", "--await-proof"],
                                input=b"erase-contracts\n", capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(header.exists())
        self.assertFalse(output.exists())
    def test_check_exports_builds_before_starting_wine_environment(self):
        with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
            import check_exports
            import check_targets
        events = []
        state = {"server": "stopped", "starts": 0}

        def fake_export(directory, options):
            target = directory.parent.name if directory.name != "reference" else "reference"
            events.append(("export", target, directory.name))
            if directory.name != "reference" and state["server"] == "alive":
                state["server"] = "expired"
            return [b"c", b"h"]

        def fake_consumer(directory, target, driver, local, kind):
            events.append(("consumer", target, kind))
            if state["server"] == "alive":
                state["server"] = "expired"
            return directory / "consumer.exe"

        @contextmanager
        def fake_wine_environment(tool, platform, env):
            state["starts"] += 1
            state["server"] = "alive"
            events.append(("wine", platform.name, "start"))
            try:
                yield dict(env, WINEPREFIX=str(platform / "prefix"))
            finally:
                state["server"] = "stopped"
                events.append(("wine", platform.name, "stop"))

        def fake_run(command, env=None, cwd=None, capture_output=False, timeout=None):
            cwd_path = Path(cwd)
            target, kind = cwd_path.parent.name, cwd_path.name
            events.append(("run", target, kind, state["server"]))
            if state["server"] != "alive":
                return subprocess.CompletedProcess(command, 1, b"", b"error: unable to find wineserver executable.\n")
            self.assertEqual((env or {}).get("WINEPREFIX"), str(cwd_path.parent / "prefix"))
            return subprocess.CompletedProcess(command, 0, b"-8 1 5 5 12\r\n2\r\n", b"")

        args = types.SimpleNamespace(
            all=False, target=["x86_64-windows", "aarch64-windows"], verify=False, require_run=False,
            target_runners=[], wine=Path("/fake/wine-x64/wine64"),
            wine_arm64=Path("/fake/wine-arm64/loader"), node=None, sysroots=None,
        )
        work = self.root / "work"
        work.mkdir()
        with (
            patch.object(check_targets.targets, "HOST", "x86_64-linux"),
            patch.object(check_exports, "export", side_effect=fake_export),
            patch.object(check_exports, "consumer", side_effect=fake_consumer),
            patch.object(check_exports, "compiler_driver", return_value=(["zig", "cc"], False)),
            patch.object(check_exports, "wine_environment", side_effect=fake_wine_environment),
            patch.object(check_exports.subprocess, "run", side_effect=fake_run),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            check_exports.check(args, work)
        self.assertEqual(state["starts"], 2)
        self.assertEqual(events, [
            ("export", "reference", "reference"),
            ("export", "x86_64-windows", "object"), ("consumer", "x86_64-windows", "object"),
            ("export", "x86_64-windows", "shared"), ("consumer", "x86_64-windows", "shared"),
            ("wine", "x86_64-windows", "start"),
            ("run", "x86_64-windows", "object", "alive"), ("run", "x86_64-windows", "shared", "alive"),
            ("wine", "x86_64-windows", "stop"),
            ("export", "aarch64-windows", "object"), ("consumer", "aarch64-windows", "object"),
            ("export", "aarch64-windows", "shared"), ("consumer", "aarch64-windows", "shared"),
            ("wine", "aarch64-windows", "start"),
            ("run", "aarch64-windows", "object", "alive"), ("run", "aarch64-windows", "shared", "alive"),
            ("wine", "aarch64-windows", "stop"),
        ])

    def test_check_exports_skips_wine_environment_when_link_only_or_build_fails(self):
        with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
            import check_exports
            import check_targets
        starts = 0

        @contextmanager
        def counting_wine_environment(tool, platform, env):
            nonlocal starts
            starts += 1
            yield dict(env)

        args = types.SimpleNamespace(
            all=False, target=["aarch64-windows"], verify=False, require_run=False,
            target_runners=[], wine=None, wine_arm64=None, node=None, sysroots=None,
        )
        link_only = self.root / "link-only"
        link_only.mkdir()
        with (
            patch.object(check_targets.targets, "HOST", "x86_64-linux"),
            patch.object(check_exports, "export", return_value=[b"c", b"h"]),
            patch.object(check_exports, "consumer", side_effect=lambda d, *a: d / "consumer.exe"),
            patch.object(check_exports, "compiler_driver", return_value=(["zig", "cc"], False)),
            patch.object(check_exports, "wine_environment", side_effect=counting_wine_environment),
            patch.object(check_exports.subprocess, "run", side_effect=AssertionError("must not run")),
            patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            check_exports.check(args, link_only)
        self.assertEqual(starts, 0)
        self.assertIn("aarch64-windows object: LINK ONLY", out.getvalue())
        self.assertIn("aarch64-windows shared: LINK ONLY", out.getvalue())

        args.wine_arm64 = Path("/fake/wine-arm64/loader")
        build_fail = self.root / "build-fail"
        build_fail.mkdir()
        with (
            patch.object(check_targets.targets, "HOST", "x86_64-linux"),
            patch.object(check_exports, "export", side_effect=[[b"c", b"h"], subprocess.CalledProcessError(1, ["gordon"])]),
            patch.object(check_exports, "compiler_driver", return_value=(["zig", "cc"], False)),
            patch.object(check_exports, "wine_environment", side_effect=counting_wine_environment),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                check_exports.check(args, build_fail)
        self.assertEqual(starts, 0)
