#!/usr/bin/env python3
"""Offline behavioral, oracle, portability, and contract tests for bench/upstream/gordon.py."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import common  # noqa: E402
import gordon  # noqa: E402
import gordon_oracles as oracles  # noqa: E402
import gordon_verify as verify  # noqa: E402


def _make_exec(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    os.chmod(path, 0o755)
    return path


class GordonPortsTests(unittest.TestCase):
    def test_inventory_and_portable_std_manifests(self) -> None:
        self.assertEqual(len(gordon.PORT_SPECS), 22)
        seen: set[str] = set()
        repo_anchor = HERE.parents[1].resolve()
        for spec in gordon.PORT_SPECS:
            self.assertNotIn(spec.case, seen)
            seen.add(spec.case)
            self.assertTrue((gordon.PORTS / spec.rel_source).is_file(), spec.rel_source)
            for comp in spec.companion_sources:
                self.assertTrue((gordon.PORTS / comp).is_file(), comp)
            if not spec.is_std_pkg:
                continue
            pkg_dir = (gordon.PORTS / spec.pkg_rel).resolve()
            manifest = tomllib.loads((pkg_dir / "gordon.toml").read_text(encoding="utf-8"))
            lock = tomllib.loads((pkg_dir / "gordon.lock").read_text(encoding="utf-8"))
            for dep, cfg in manifest.get("dependencies", {}).items():
                dep_path = Path(cfg["path"])
                self.assertFalse(dep_path.is_absolute(), f"{spec.case} dependency {dep} must be relative")
                resolved = (pkg_dir / dep_path).resolve()
                self.assertTrue(resolved.is_relative_to(repo_anchor), f"{spec.case} dependency {dep} escapes repo")
            for pkg in lock.get("package", []):
                p = Path(pkg["path"])
                self.assertFalse(p.is_absolute(), f"{spec.case} lock path must be relative: {p}")
                self.assertTrue((pkg_dir / p).resolve().is_relative_to(repo_anchor))

    def test_publishable_files_have_no_hardcoded_host_paths(self) -> None:
        host_patterns = (
            re.compile(r"/home/[A-Za-z0-9._-]+"),
            re.compile(r"/Users/[A-Za-z0-9._-]+"),
            re.compile(r"/\.t3/"),
        )
        tmp_re = re.compile(r"/tmp/[A-Za-z0-9._/-]+")
        allowed_tmp = {str(common.DEFAULT_JSON_FIXTURE), str(common.DEFAULT_JSON_FIXTURE.parent)}

        targets = [HERE / name for name in ("gordon.py", "gordon_oracles.py", "gordon_verify.py", "test_gordon.py")]
        targets.extend(p for p in gordon.PORTS.rglob("*") if p.is_file())
        for path in targets:
            text = path.read_text(encoding="utf-8")
            for pat in host_patterns:
                self.assertIsNone(pat.search(text), f"host path pattern {pat.pattern!r} in {path}")
            for match in tmp_re.finditer(text):
                self.assertIn(match.group(0), allowed_tmp, f"unexpected temp path {match.group(0)!r} in {path}")

    def test_cli_selection_and_validation(self) -> None:
        default_args = gordon.parse_args([])
        self.assertEqual(default_args.backends, ["native"])
        self.assertEqual(len(gordon.select_specs(default_args)), 22)

        all_args = gordon.parse_args(["--all-backends", "--no-controls"])
        self.assertEqual(all_args.backends, ["native", "llvm", "c"])
        self.assertEqual(len(gordon.select_specs(all_args)), 20)

        subset = gordon.select_specs(gordon.parse_args(["--suites", "clbg", "--cases", "collatz", "mandelbrot"]))
        self.assertEqual([s.case for s in subset], ["collatz", "mandelbrot"])

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            gordon.parse_args(["--backends", "native", "native"])

    def test_reference_oracles_match_published_standards(self) -> None:
        # Cross-algorithm parity: affine exponentiation vs direct LCG iteration.
        for steps, seed in ((0, 42), (1, 42), (17, 99999), (10_000, 7)):
            self.assertEqual(oracles.oracle_tail_lcg_pow(steps, seed), oracles.oracle_tail_lcg_iter(steps, seed))

        # Standard RFC / textbook / CLBG reference vectors.
        self.assertEqual(oracles.oracle_collatz(1), 0)
        self.assertEqual(oracles.oracle_collatz(10), 67)
        self.assertEqual(oracles.oracle_sieve(30), 10 ^ (2 + 3 + 5 + 7 + 11 + 13 + 17 + 19 + 23 + 29))
        self.assertEqual(oracles.oracle_crc32c_bytes(b"123456789"), 0xE3069283)
        self.assertEqual(oracles.oracle_json_strict_score(b'[{"score": 3}, {"score": true}, {"score": "x"}, {"score": 4}]'), 7)
        self.assertEqual(oracles.oracle_fannkuch_redux(0), "0\nPfannkuchen(0) = 0\n")
        self.assertEqual(oracles.oracle_fannkuch_redux(7), "228\nPfannkuchen(7) = 16\n")
        self.assertEqual(oracles.oracle_binary_trees(16), gordon.BT_N16_STDOUT)
        bt18 = oracles.oracle_binary_trees(18).encode("utf-8")
        self.assertEqual((len(bt18), common.sha256_bytes(bt18)), (verify.BT_ARENA_N18_BYTES, verify.BT_ARENA_N18_SHA256))
        mb13 = oracles.oracle_mandelbrot(13)
        self.assertTrue(mb13.startswith(b"P4\n13 13\n"))
        self.assertEqual(len(mb13), len(b"P4\n13 13\n") + ((13 + 7) // 8) * 13)
        self.assertEqual(oracles.oracle_nbody(0).splitlines()[0], "-0.169075164")
        self.assertEqual(oracles.oracle_spectral_norm(100), "1.274219991\n")

    def test_case_entry_contract_roles_variants_and_disclosure_preservation(self) -> None:
        by_case = {s.case: s for s in gordon.PORT_SPECS}
        with tempfile.TemporaryDirectory(prefix="test-gordon-schema-") as tmp:
            work = Path(tmp)
            fake_bin = work / "fake"
            fake_bin.write_bytes(b"\x7fELF")
            binfo = {"sha256": "a" * 64}
            zig = {"version": "0.17.1", "cc_version": "clang 22.1.8"}
            common_kw = dict(
                out_bin=fake_bin, bin_info=binfo, work_dir=work, revision="test-rev",
                gordon_ver="gordon 0.1.0", gordonc_sha="b" * 64, zig_info=zig,
                json_fixture=common.DEFAULT_JSON_FIXTURE, digest_fn=common.sha256_file,
            )

            # Unmodified native case omits work_class so downstream disclosures apply.
            e_core = gordon.build_case_entry(by_case["collatz"], "native", **common_kw)
            self.assertEqual((e_core["role"], e_core["kind"], e_core["is_primary"]), ("primary", "unmodified", True))
            self.assertNotIn("work_class", e_core)
            self.assertEqual(e_core["disclosure_profile"], "gordon-v2-current")

            # Frozen historical ab93eb57 SDK auto-selects legacy v1 disclosure profile.
            e_legacy = gordon.build_case_entry(
                by_case["collatz"], "native",
                **{**common_kw, "revision": "ab93eb575c17ef71e49ec61e574446e1b004803d",
                   "gordonc_sha": "1b8dea4ea67c34939a87d0bd549e81da3c3d7a297f14f2f79cad6af0e9b7e945"},
            )
            self.assertEqual(e_legacy["disclosure_profile"], "gordon-v1-ab93eb57")

            # Non-native backend is always auxiliary and never primary.
            e_llvm = gordon.build_case_entry(by_case["collatz"], "llvm", **common_kw)
            self.assertEqual((e_llvm["role"], e_llvm["is_primary"]), ("auxiliary", False))

            # Control, strict, and arena variants stay isolated; JSON reuses common.py fixture metadata.
            e_ctrl = gordon.build_case_entry(by_case["tail_lcg_iter"], "native", **common_kw)
            self.assertEqual((e_ctrl["suite"], e_ctrl["role"], e_ctrl["kind"], e_ctrl["variant_id"]), ("threeway-control", "diagnostic", "variant", "control"))
            e_jst = gordon.build_case_entry(by_case["json_strict"], "native", **common_kw)
            self.assertEqual((e_jst["kind"], e_jst["variant_id"], e_jst["is_primary"]), ("variant", "strict", False))
            self.assertEqual(e_jst["argv"], [str(fake_bin)])
            self.assertEqual(
                (e_jst["input_file"], e_jst["input_file_bytes"], e_jst["input_file_sha256"]),
                (str(common.DEFAULT_JSON_FIXTURE.resolve()), common.JSON_BYTES, common.JSON_SHA256),
            )
            e_bta = gordon.build_case_entry(by_case["binary-trees-arena"], "native", **common_kw)
            self.assertEqual((e_bta["kind"], e_bta["variant_id"], e_bta["is_primary"]), ("variant", "arena", False))

            # Custom JSON fixture path is forwarded via argv[1].
            custom_json = work / "custom.json"
            e_custom_json = gordon.build_case_entry(by_case["json"], "native", **{**common_kw, "json_fixture": custom_json})
            self.assertEqual(e_custom_json["argv"], [str(fake_bin), str(custom_json.resolve())])

            # binary-trees preserves explicit allocator_model_mismatch & exclude_from_ranking.
            e_bt = gordon.build_case_entry(by_case["binary-trees"], "native", **common_kw)
            self.assertTrue(e_bt["exclude_from_ranking"])
            self.assertEqual(e_bt["work_class"], "allocator_model_mismatch")

            # mandelbrot keeps binary stdout contract (expected_stdout=None + SHA-256 + bytes).
            e_mb = gordon.build_case_entry(by_case["mandelbrot"], "native", **common_kw)
            self.assertIsNone(e_mb["expected_stdout"])
            self.assertEqual(e_mb["expected_stdout_bytes"], 2_000_013)
            self.assertEqual(len(e_mb["expected_stdout_sha256"]), 64)

            cases_p, ver_p, sums_p = gordon.write_work_outputs(work, [e_core, e_llvm, e_mb], {"ok": True}, common.sha256_file)
            self.assertEqual(len(json.loads(cases_p.read_text(encoding="utf-8"))), 3)
            self.assertTrue(ver_p.is_file())
            lines = sums_p.read_text(encoding="utf-8").splitlines()
            self.assertEqual([line.split("  ", 1)[1] for line in lines], ["fake", "cases.json", "verification.json"])

    def test_make_build_env_probes_zig_before_redirecting_gordon_home(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-gordon-zig-probe-") as tmp:
            base = Path(tmp)
            orig_home = base / "user-gordon-home"
            orig_home.mkdir()
            cache_dir = base / "cache"
            fake_zig = _make_exec(
                base / "zig",
                "#!/bin/sh\nif [ \"$1\" = version ]; then echo 0.17.1; else echo 'clang version 22.1.8'; fi\n",
            )
            fake_gordon = _make_exec(
                base / "gordon",
                f"#!/bin/sh\nif [ \"$GORDON_HOME\" != \"{orig_home}\" ]; then echo bad_home >&2; exit 1; fi\necho \"{fake_zig}\"\n",
            )

            class _FakeRun:
                digest = staticmethod(common.sha256_file)
                @staticmethod
                def output(*cmd, env=None):
                    return subprocess.check_output([str(c) for c in cmd], text=True, env=env).strip()

            with patch.dict(os.environ, {"GORDON_HOME": str(orig_home)}, clear=False):
                env, zinfo = gordon.make_build_env(
                    gordon=fake_gordon, zig=None, needs_zig=True, cache_dir=cache_dir,
                    bench_run=_FakeRun, expected_zig_version="0.17.1",
                )
            self.assertEqual(env["GORDON_HOME"], str(cache_dir / "gordon-home"))
            self.assertEqual(env["GORDON_ZIG"], str(fake_zig.resolve()))
            self.assertEqual(zinfo["version"], "0.17.1")

    def test_prepare_std_package_root_direct_and_mirror(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-gordon-std-root-") as tmp:
            base = Path(tmp)
            repo_std = (HERE.parents[1] / "std").resolve()
            if (repo_std / "gordon.toml").is_file():
                root, direct = gordon.prepare_std_package_root(repo_std, base / "cache-direct")
                self.assertTrue(direct)
                self.assertEqual(root, gordon.PORTS / "std")

            alt_std = base / "custom-std"
            alt_std.mkdir()
            (alt_std / "gordon.toml").write_text('[package]\nname = "std"\n', encoding="utf-8")
            mirrored, direct = gordon.prepare_std_package_root(alt_std, base / "cache-mirror")
            self.assertFalse(direct)
            self.assertEqual(
                (mirrored / "sort" / "../../../../../std/gordon.toml").resolve(),
                (alt_std / "gordon.toml").resolve(),
            )
            self.assertTrue(os.path.samefile(mirrored / "sort" / "../../../../../std/gordon.toml", alt_std / "gordon.toml"))
            self.assertTrue((mirrored / "sort/gordon.toml").is_file())

    def test_build_port_native_parity_and_repro_checks(self) -> None:
        by_case = {s.case: s for s in gordon.PORT_SPECS}
        with tempfile.TemporaryDirectory(prefix="test-gordon-build-") as tmp:
            base = Path(tmp)
            cache = base / "cache"
            (cache / "tmp").mkdir(parents=True)
            fake_gordon = _make_exec(
                base / "gordon",
                f"#!{sys.executable}\nimport os, pathlib, sys\n"
                "out = pathlib.Path(sys.argv[sys.argv.index('-o') + 1])\n"
                "mode = os.environ.get('MOCK_MODE', 'det')\n"
                "if mode == 'drift_explicit' and '--backend' in sys.argv:\n"
                "    out.write_bytes(b'EXPLICIT')\n"
                "elif mode == 'nondet':\n"
                "    cfile = pathlib.Path(os.environ['MOCK_COUNT'])\n"
                "    n = int(cfile.read_text()) + 1 if cfile.exists() else 1\n"
                "    cfile.write_text(str(n))\n"
                "    out.write_bytes(f'BIN-{n}'.encode())\n"
                "else:\n"
                "    out.write_bytes(b'DET-BIN')\n",
            )
            env = {**os.environ, "MOCK_COUNT": str(base / "count.txt")}
            with patch("gordon_verify.shutil.which", return_value=None):
                info = gordon.build_port(
                    by_case["collatz"], "native", gordon=fake_gordon, std_pkg_root=None,
                    out_bin=base / "out/collatz", env=env, cache_dir=cache,
                    check_format_fn=lambda p, t: None, digest_fn=common.sha256_file, check_repro=True,
                )
                self.assertTrue(info["reproducible"])
                self.assertTrue(info["static_elf"])

                with self.assertRaisesRegex(RuntimeError, "differs from explicit --backend native"):
                    gordon.build_port(
                        by_case["collatz"], "native", gordon=fake_gordon, std_pkg_root=None,
                        out_bin=base / "out/collatz2", env={**env, "MOCK_MODE": "drift_explicit"}, cache_dir=cache,
                        check_format_fn=lambda p, t: None, digest_fn=common.sha256_file, check_repro=False,
                    )

                with self.assertRaisesRegex(RuntimeError, "non-reproducible build"):
                    gordon.build_port(
                        by_case["collatz"], "llvm", gordon=fake_gordon, std_pkg_root=None,
                        out_bin=base / "out/collatz3", env={**env, "MOCK_MODE": "nondet"}, cache_dir=cache,
                        check_format_fn=lambda p, t: None, digest_fn=common.sha256_file, check_repro=True,
                    )

    def test_verify_helpers_enforce_contracts(self) -> None:
        self.assertEqual(verify.substitute_consts("const LIMIT: i64 = 10;\n", {"LIMIT": 42}), "const LIMIT: i64 = 42;\n")
        with self.assertRaisesRegex(RuntimeError, "expected exactly 1"):
            verify.substitute_consts("const X: i64 = 1;\n", {"LIMIT": 42})

        # Isolated RSS runner captures stdout, stderr, exit code, and bounded child maxrss.
        rc, out, err, rss_kib = verify.run_with_rss(
            [sys.executable, "-B", "-c", "import sys; sys.stdout.write('ok\\n'); sys.stderr.write('w')"]
        )
        self.assertEqual((rc, out, err), (0, b"ok\n", b"w"))
        self.assertGreater(rss_kib, 0)
        self.assertLess(rss_kib, 65_536)

        # Static ELF check rejects dynamic binaries reporting INTERP or NEEDED.
        with patch("gordon_verify.shutil.which", return_value="/usr/bin/readelf"), patch(
            "gordon_verify.run_cmd",
            return_value=subprocess.CompletedProcess(["readelf"], 0, b"  INTERP  /lib64/ld-linux.so.2\n", b""),
        ):
            with self.assertRaisesRegex(RuntimeError, "expected static executable"):
                verify.verify_static_elf(Path("/bin/true"), gordon.TARGET, lambda p, t: None, {})

        # Default verifier catches output mismatches, non-empty stderr, and CLBG implicit-default drift.
        by_case = {s.case: s for s in gordon.PORT_SPECS}
        with tempfile.TemporaryDirectory(prefix="test-gordon-verify-") as tmp:
            base = Path(tmp)
            wrong_out = _make_exec(base / "wrong", "#!/bin/sh\necho wrong\n")
            with self.assertRaisesRegex(RuntimeError, "default output check failed"):
                verify.verify_default_outputs(
                    [by_case["collatz"]], ["native"], {("collatz", "native"): wrong_out},
                    work_dir=base, json_fixture=base / "unused.json", check_full_oracles=False,
                )

            noisy_err = _make_exec(base / "noisy", "#!/bin/sh\nprintf '131434424\\n'\necho warn >&2\n")
            with self.assertRaisesRegex(RuntimeError, "default output check failed"):
                verify.verify_default_outputs(
                    [by_case["collatz"]], ["native"], {("collatz", "native"): noisy_err},
                    work_dir=base, json_fixture=base / "unused.json", check_full_oracles=False,
                )

            missing_default = _make_exec(
                base / "fk",
                "#!/bin/sh\nif [ $# -eq 1 ]; then printf '73196\\nPfannkuchen(10) = 38\\n'; else echo bad; fi\n",
            )
            with self.assertRaisesRegex(RuntimeError, "implicit default check failed"):
                verify.verify_default_outputs(
                    [by_case["fannkuch-redux"]], ["native"], {("fannkuch-redux", "native"): missing_default},
                    work_dir=base, json_fixture=base / "unused.json", check_full_oracles=False,
                )

            # Invalid JSON suite retains unpaired UTF-16 surrogate key and value rejection vectors.
            bad_labels = {label for label, _ in verify._INVALID_JSON_VECTORS}
            self.assertTrue(
                {"lone_high_surrogate_prefix", "lone_low_surrogate_suffix", "reversed_surrogate_pair", "lone_surrogate_in_value"}
                <= bad_labels
            )


if __name__ == "__main__":
    unittest.main()
