"""Check the release verifier against freshly built local programs."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import bench_report as report

LINUX_X64_BUILT = (
    sys.platform == "linux"
    and platform.machine() == "x86_64"
    and (report.ROOT / "bin/gordon").is_file()
    and (report.ROOT / "bin/gordonc").is_file()
)


class BenchmarkReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.tmp = Path(directory.name)
        if LINUX_X64_BUILT:
            target = cls.tmp / "echo.json"
            subprocess.run([sys.executable, report.BENCH / "run.py", "--tools", "gordon",
                            "--workloads", "echo", "--builds", "2", "--warmups", "0",
                            "--runs", "3", "--output", target], check=True,
                           stdout=subprocess.DEVNULL, timeout=20)
            raw = json.loads(target.read_text(encoding="utf-8"))
        else:
            raw = json.loads((report.BENCH / "results/linux-x86_64.json").read_text(encoding="utf-8"))
        cls.protocol = raw["protocol"]
        cls.work = raw["workloads"]["echo"]

    def setUp(self):
        self.row = deepcopy(self.work["samples"]["gordon"])

    @unittest.skipUnless(LINUX_X64_BUILT, "requires built Linux x86-64 toolchain")
    def test_rebuild_checks_all_artifacts_even_if_sizes_match(self):
        source = report.BENCH / "echo"
        with patch.dict(os.environ, GORDONC="/cannot-use-ambient-override"):
            report.verify_binary(source, self.tmp, "gordon", self.row)
        self.row["builds"][0]["stripped_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "executable differs"):
            report.verify_binary(source, self.tmp, "gordon", self.row)

    def test_checks_raw_samples_not_just_reported_medians(self):
        report.check_row(self.row, self.protocol, baseline=False)
        self.row["median_run_ns"] += 1
        with self.assertRaisesRegex(ValueError, "incorrect median"):
            report.check_row(self.row, self.protocol, baseline=False)
        self.row["run_ns"].pop()
        with self.assertRaisesRegex(ValueError, "invalid samples"):
            report.check_row(self.row, self.protocol, baseline=False)

    def test_matrix_medians_are_grounded_in_the_parsed_process_outputs(self):
        sample = {
            "stdout": ("RESULT lang=gordon variant=naive n=7 reps=2 threads=1 "
                       "min_ms=0.125 median_ms=0.250 checksum=17\n"),
            "min_ms": 0.125, "median_ms": 0.25,
        }
        row = dict(processes=[sample], median_min_ms=0.125, median_ms=0.25)

        def check():
            return report.kernel_row(report.matrix, row, "gordon", "naive", 7, 2, 1, 17)

        self.assertEqual(check(), 0.25)
        row["median_ms"] = 0.5
        with self.assertRaisesRegex(ValueError, "median_ms"):
            check()
        sample["median_ms"] = 0.5
        with self.assertRaisesRegex(ValueError, "output mismatch"):
            check()

    def test_missing_source_and_changed_oracle_are_not_accepted(self):
        work = deepcopy(self.work)
        # A release suite additionally includes the no_std shared inputs.
        work["sha256"] = {k.replace("\\", "/"): v
                          for k, v in report.run.source_hashes(report.BENCH / "echo", True).items()}
        report.verify_sources("echo", work, self.tmp)
        work["expected_stdout"]["hello world"] = "other"
        with self.assertRaisesRegex(ValueError, "reference outputs"):
            report.verify_sources("echo", work, self.tmp)
        del work["sha256"]["main.gd"]
        with self.assertRaisesRegex(ValueError, "source changed"):
            report.verify_sources("echo", work, self.tmp)

    def test_release_suite_refuses_omissions(self):
        names, tools = report.SUITES["linux-x86_64"]
        data = dict(tools=dict.fromkeys(tools), workloads=dict.fromkeys(names),
                    protocol=dict(self.protocol, tool_order=sorted(tools), workload_order=names),
                    runner_sha256={p.name: report.run.digest(p) for p in report.BENCH.glob("*.py")})
        report.verify_suite("linux-x86_64", data)
        data["runner_sha256"].clear()
        with self.assertRaisesRegex(ValueError, "scripts changed"):
            report.verify_suite("linux-x86_64", data)
        del data["workloads"]["mix"]
        with self.assertRaisesRegex(ValueError, "incomplete release suite"):
            report.verify_suite("linux-x86_64", data)

    def _fast_datasets(self):
        res = report.BENCH / "results"
        datasets = []
        for fn in ("linux-x86_64", "streams", "scaling"):
            rep = json.loads((res / f"{fn}.json").read_text(encoding="utf-8"))
            data = {}
            for name, work in rep["workloads"].items():
                baseline = "runs" in rep["protocol"] and name != "echo"
                data[name] = {t: report.check_row(r, rep["protocol"], baseline=baseline)
                              for t, r in work["samples"].items()}
            datasets.append((rep, data))
        for fn, prefix, metric in (("matmul", "", "kernel_ns"), ("edit-distance", "edit-", "edit_ns")):
            rep = json.loads((res / f"{fn}.json").read_text(encoding="utf-8"))
            data = {prefix + name: {t: {metric: round(r["median_ms"] * 1e6)}
                                    for t, r in work["samples"].items()}
                    for name, work in rep["workloads"].items()}
            datasets.append((rep, data))
        rep = json.loads((res / "find.json").read_text(encoding="utf-8"))
        datasets.append((rep, {f"find-{name}": {t: {"find_ns": r["median_ns"]}
                                                for t, r in work["samples"].items()}
                               for name, work in rep["workloads"].items()}))
        rep = json.loads((res / "backends.json").read_text(encoding="utf-8"))
        from tools.bench_samples import backend_row
        datasets.append((rep, {f"backend-{name}": {t: backend_row(r, rep["protocol"], t == "native",
                                                                  baseline=name != "echo")
                                                   for t, r in work["samples"].items()}
                               for name, work in rep["workloads"].items()}))
        return datasets

    def test_rendered_report_and_html_reflect_affinity_and_comparator_flags_dynamically(self):
        base = self._fast_datasets()

        # Synthetic restricted-affinity case (1/4 CPUs) with explicit overflow-checks=yes.
        restricted = deepcopy(base)
        restricted[0][0]["machine"]["logical_cpus"] = 4
        restricted[0][0]["machine"]["affinity"] = [2]
        for idx_ds in (3, 4):
            rust_cmd = restricted[idx_ds][0]["tools"]["rust"]["command"]
            if "overflow-checks=yes" not in rust_cmd:
                rust_cmd[1:1] = ["-C", "overflow-checks=yes"]
        md = report.render_markdown(restricted)
        html = report.render_html(restricted)
        self.assertIn("1/4 logical CPUs", md)
        self.assertIn("affinity set `[2]`", md)
        self.assertIn("met 1/10 of direct-syscall Rust `no_std` on", md)
        self.assertIn("`rust (matmul/edit-distance)`", md)
        self.assertIn("explicitly enabled `-C overflow-checks=yes`", md)
        self.assertNotIn("/* BENCHMARKS */", html)
        self.assertNotIn("/* META */", html)
        self.assertIn('"logical_cpus":4,"affinity":[2]', html)

        # Synthetic full-core case without -C overflow-checks=yes: output must adapt dynamically.
        full_core = deepcopy(base)
        full_core[0][0]["machine"]["logical_cpus"] = 4
        full_core[0][0]["machine"]["affinity"] = [0, 1, 2, 3]
        for idx_ds in (3, 4):
            rust_cmd = full_core[idx_ds][0]["tools"]["rust"]["command"]
            if "overflow-checks=yes" in rust_cmd:
                i = rust_cmd.index("overflow-checks=yes")
                del rust_cmd[i - 1:i + 1]
        md_full = report.render_markdown(full_core)
        html_full = report.render_html(full_core)
        self.assertIn("full-core availability", md_full)
        self.assertNotIn("affinity restricted to", md_full)
        self.assertIn("available CPUs do not imply every tool uses all threads", md_full)
        self.assertIn("not every tool uses all threads", html_full)
        self.assertIn("used default overflow settings", md_full)
        self.assertIn('"matmul_overflow_checks":false', html_full)
        self.assertIn('"edit_overflow_checks":false', html_full)

    def test_legacy_disclosures_and_dynamic_edit_strip3_guard(self):
        base = self._fast_datasets()
        # Live detection must match whether measured edit-distance / find source hashes match local updated sources.
        edit_meta = base[4][0]
        local_edit = report.BENCH / "levenshtein/main.gd"
        expected_live_strip3 = (
            (edit_meta.get("sha256") or {}).get("gordon/main.gd") == report.run.digest(local_edit)
            and "myers_strip3_" in local_edit.read_text(encoding="utf-8")
        )
        self.assertEqual(report.detect_edit_strip3(edit_meta), expected_live_strip3)
        find_meta = base[5][0]
        local_strings = report.ROOT / "std/src/strings.gd"
        expected_live_find = (
            (find_meta.get("sha256") or {}).get("std/src/strings.gd") == report.run.digest(local_strings)
            and "_str_can_skip_mismatch" in local_strings.read_text(encoding="utf-8")
        )
        self.assertEqual(report.detect_find_adaptive(find_meta), expected_live_find)

        # Historical / non-strip3 / non-adaptive data must NEVER receive new algorithm prose (works on both v1 and v2 trees).
        hist = deepcopy(base)
        hist[4][0]["sha256"]["gordon/main.gd"] = "0" * 64
        hist[5][0]["sha256"]["std/src/strings.gd"] = "0" * 64
        md = report.render_markdown(hist)
        html = report.render_html(hist)
        self.assertNotIn("3-strip", md)
        self.assertIn('"edit_strip3":false', html)
        self.assertNotIn("mismatch-prefix skipping", md)
        self.assertIn('"find_adaptive":false', html)
        # Explicit legacy heavy-opt, legacy dev, --scalar ablation, new-output, and cross-target boundaries.
        self.assertIn("Legacy Heavy-Optimization Release Comparison", md)
        self.assertIn("Legacy Dev Comparison (Default Non-DWARF Gordon vs. Comparator Dev Builds)", md)
        self.assertIn("fresh output file", md)
        self.assertIn("not an incremental rebuild and not a warm overwrite of an existing binary", md)
        self.assertIn("`gordon-scalar` serves solely as an ablation reference with optional passes (including `reroll`) disabled", md)
        self.assertIn("natively on Linux x86-64", md)
        self.assertIn("see the [platform matrix](targets.md) for cross-target native execution vs. emulation boundaries", md)
        self.assertNotIn("/* SUPPLEMENTAL */", html)
        self.assertIn("Legacy heavy-opt: faster of Blood (full LTO) / Rattle (WP)", html)

        # Formal edit-distance / find data measured with updated sources dynamically enables updated disclosures.
        with patch.object(report, "detect_edit_strip3", return_value=True), \
                patch.object(report, "detect_find_adaptive", return_value=True):
            md_next = report.render_markdown(base)
            html_next = report.render_html(base)
        self.assertIn("3-strip (3×64-row) unrolled", md_next)
        self.assertIn('"edit_strip3":true', html_next)
        self.assertIn("adaptive probe re-selection and mismatch-prefix skipping", md_next)
        self.assertIn('"find_adaptive":true', html_next)

    @unittest.skipUnless(LINUX_X64_BUILT, "requires built Linux x86-64 toolchain")
    def test_supplemental_validation_non_mixing_and_cross_version_guards(self):
        base = self._fast_datasets()
        fixed_meta = deepcopy(base[0][0])
        scale_meta = deepcopy(base[2][0])

        # Build a valid synthetic supplemental dir using real local size=10 Gordon smoke builds
        # (never touching repo bench/results or fabricating unmeasured formal claims).
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            src = tmp / "src"
            helpers = report.scale.generate(src, 10)
            files = {p.name: {"bytes": p.stat().st_size, "sha256": report.run.digest(p)}
                     for p in sorted(src.iterdir())}
            expected = report.scale.expected_stdout(10)
            g_bin = tmp / "g"
            subprocess.run([report.ROOT / "bin/gordon", "build", src / "main.gd", "-o", g_bin],
                           check=True, timeout=30)
            gd_bin = tmp / "gd"
            subprocess.run([report.ROOT / "bin/gordon", "build", "-g", src / "main.gd", "-o", gd_bin],
                           check=True, timeout=30)
            gd_stripped = tmp / "gd.stripped"
            subprocess.run(["strip", "--strip-all", "-o", gd_stripped, gd_bin], check=True)

            supp_dir = tmp / "supp"
            supp_dir.mkdir()
            g_spec = deepcopy(fixed_meta["tools"]["gordon"])
            gd_spec = {**g_spec, "expect_user_dwarf": True, "command": [g_spec["compiler"], "build", "-g", "{src}/main.gd", "-o", "{out}"]}
            fair_doc = {
                "schema_version": 1,
                "machine": {**fixed_meta["machine"], "affinity": [2]},
                "tools": {"gordon": {**g_spec, "expect_user_dwarf": False}, "gordon-debug": gd_spec},
                "unsupported": {"rattle-debug": {"status": "unsupported", "reason": "no DWARF option"}},
                "runner_sha256": {p.name: report.run.digest(p) for p in report.BENCH.glob("*.py")},
                "protocol": {"builds": 1, "clock": "perf_counter_ns", "fanout": report.scale.FANOUT,
                             "tool_order": ["gordon", "gordon-debug"], "workload_order": [10]},
                "workloads": {"10": {
                    "functions": 10, "helpers": helpers, "files": files, "expected_stdout": expected,
                    "samples": {
                        "gordon": {
                            "origin": "measured",
                            "builds": [{"build_ns": 700000, "raw_bytes": g_bin.stat().st_size,
                                        "stripped_bytes": g_bin.stat().st_size,
                                        "stripped_sha256": report.run.digest(g_bin),
                                        "sectionless": True, "needed": []}],
                            "median_build_ns": 700000, "median_stripped_bytes": g_bin.stat().st_size,
                        },
                        "gordon-debug": {
                            "origin": "measured",
                            "builds": [{"build_ns": 50000000, "raw_bytes": gd_bin.stat().st_size,
                                        "stripped_bytes": gd_stripped.stat().st_size,
                                        "stripped_sha256": report.run.digest(gd_stripped),
                                        "sectionless": False, "needed": [],
                                        "elf_debug_sections": [".debug_line", ".debug_abbrev", ".debug_info", ".symtab", ".strtab"],
                                        "has_debug_line": True, "user_source_in_decodedline": True}],
                            "median_build_ns": 50000000, "median_stripped_bytes": gd_stripped.stat().st_size,
                        },
                    },
                }},
            }
            fair_meta = {"smoke_only": True, "valid_for_release_report": False,
                         "cgroup_before": {"effective_quota_cpus": "unlimited (max)"}}
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(fair_doc))
            (supp_dir / "fair-scaling-1cpu-meta.json").write_text(json.dumps(fair_meta))

            # 1. Smoke record and missing-meta record must BOTH be refused by default.
            with self.assertRaisesRegex(ValueError, "smoke/non-release"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=False)
            (supp_dir / "fair-scaling-1cpu-meta.json").unlink()
            with self.assertRaisesRegex(ValueError, "missing required fair-scaling-1cpu-meta.json"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=False)
            # Forged formal meta with mismatched fair_json_sha256 must be rejected.
            bad_meta = {
                "smoke_only": False, "valid_for_release_report": True, "cpu_mode": "1cpu",
                "output_mode": "new-output",
                "sdk": {"gordon_sha256": g_spec["sha256"], "gordonc_sha256": g_spec["gordonc_sha256"]},
                "artifacts": {"fair_json_sha256": "0" * 64},
                "cgroup_before": {"sched_affinity": [2], "effective_quota_cpus": "unlimited (max)"},
                "cgroup_after": {"sched_affinity": [2], "effective_quota_cpus": "unlimited (max)"},
                "competing_before": [], "competing_after": [],
                "cgroup_throttling_delta": {"throttled_usec": 0},
            }
            (supp_dir / "fair-scaling-1cpu-meta.json").write_text(json.dumps(bad_meta))
            with self.assertRaisesRegex(ValueError, "fair_json_sha256 does not match"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=False)
            (supp_dir / "fair-scaling-1cpu-meta.json").write_text(json.dumps(fair_meta))

            # 2. Accepted only with explicit allow_smoke=True; local rebuild verifies real `gordon build -g` DWARF.
            loaded = report.load_supplemental(fixed_meta, local=True, directory=supp_dir, allow_smoke=True)
            self.assertIn("fair-scaling-1cpu", loaded)
            md_base = report.render_markdown(base)
            md_supp = report.render_markdown(base, loaded)
            html_supp = report.render_html(base, loaded)
            # Top 7-suite counts must remain untouched (no mixing).
            self.assertEqual(md_base.splitlines()[2], md_supp.splitlines()[2])
            self.assertIn("SMOKE PREVIEW ONLY — NOT FOR OFFICIAL CONCLUSIONS", md_supp)
            self.assertIn("rattle-debug", md_supp)
            self.assertIn('"fair-scaling-1cpu":', html_supp)

            # 3. Cross-version gordonc mismatch must be rejected.
            bad_ver = deepcopy(fair_doc)
            bad_ver["tools"]["gordon"]["gordonc_sha256"] = "0" * 64
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(bad_ver))
            with self.assertRaisesRegex(ValueError, "cross-version mismatch"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            # 4. Missing DWARF decodedline, flipped expect_user_dwarf, missing origin, direct gordonc,
            #    and drifted new-comparator tools (blood-release-default / rust-dev-lines) must all be rejected.
            bad_dwarf = deepcopy(fair_doc)
            bad_dwarf["workloads"]["10"]["samples"]["gordon-debug"]["builds"][0]["user_source_in_decodedline"] = False
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(bad_dwarf))
            with self.assertRaisesRegex(ValueError, "missing verified user-source DWARF"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            bad_expect = deepcopy(fair_doc)
            bad_expect["tools"]["gordon-debug"]["expect_user_dwarf"] = False
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(bad_expect))
            with self.assertRaisesRegex(ValueError, "expect_user_dwarf"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            bad_origin = deepcopy(fair_doc)
            del bad_origin["workloads"]["10"]["samples"]["gordon-debug"]["origin"]
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(bad_origin))
            with self.assertRaisesRegex(ValueError, "invalid origin"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            bad_direct = deepcopy(fair_doc)
            bad_direct["tools"]["gordon-debug"]["command"] = [str(report.ROOT / "bin/gordonc"), "--debug", "{src}/main.gd", "-o", "{out}"]
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(bad_direct))
            with self.assertRaisesRegex(ValueError, "real bin/gordon launcher"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            bad_comp = deepcopy(fair_doc)
            bad_comp["tools"]["rust-dev-lines"] = {
                **deepcopy(fixed_meta["tools"]["rust"]),
                "expect_user_dwarf": True,
                "rustc_sha256": "1" * 64,
                "command": ["/usr/bin/rustc", "--edition", "2024", "-C", "target-cpu=x86-64-v3",
                            "-C", "opt-level=0", "-C", "debuginfo=line-tables-only", "{src}/main.rs", "-o", "{out}"],
            }
            bad_comp["workloads"]["10"]["samples"]["rust-dev-lines"] = deepcopy(bad_comp["workloads"]["10"]["samples"]["gordon-debug"])
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(bad_comp))
            with self.assertRaisesRegex(ValueError, "comparator rust-dev-lines.rustc_sha256"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            bad_lto = deepcopy(fair_doc)
            bad_lto["tools"]["blood-release-default"] = {
                **deepcopy(fixed_meta["tools"]["blood"]),
                "expect_user_dwarf": False,
                "command": [fixed_meta["tools"]["blood"]["compiler"], "build", "--release", "--opt", "3", "--lto", "full", "--offline", "-o", "{out}"],
            }
            bad_lto["workloads"]["10"]["samples"]["blood-release-default"] = deepcopy(bad_lto["workloads"]["10"]["samples"]["gordon"])
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(bad_lto))
            with self.assertRaisesRegex(ValueError, "command flags mismatch"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            # 5. Output-mode anti-mixing + separate overwrite track + negative build_ns + reused DWARF probe guards.
            ow_doc = deepcopy(fair_doc)
            ow_doc["protocol"]["output_mode"] = "overwrite"
            ow_meta = {**fair_meta, "output_mode": "overwrite",
                       "report_attribution": {"mix_new_output_and_overwrite": False}}
            (supp_dir / "fair-scaling-1cpu.json").unlink()
            (supp_dir / "fair-scaling-1cpu-meta.json").unlink()
            # Putting overwrite JSON in new-output filename must be rejected.
            (supp_dir / "fair-scaling-1cpu.json").write_text(json.dumps(ow_doc))
            (supp_dir / "fair-scaling-1cpu-meta.json").write_text(json.dumps(ow_meta))
            with self.assertRaisesRegex(ValueError, "output_mode mismatch"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)
            (supp_dir / "fair-scaling-1cpu.json").unlink()
            (supp_dir / "fair-scaling-1cpu-meta.json").unlink()

            # Valid overwrite track loads, verifies real `gordon build -g` overwrite rebuild, and renders separately.
            (supp_dir / "fair-scaling-1cpu-overwrite.json").write_text(json.dumps(ow_doc))
            (supp_dir / "fair-scaling-1cpu-overwrite-meta.json").write_text(json.dumps(ow_meta))
            loaded_ow = report.load_supplemental(fixed_meta, local=True, directory=supp_dir, allow_smoke=True)
            self.assertIn("fair-scaling-1cpu-overwrite", loaded_ow)
            md_ow = report.render_markdown(base, loaded_ow)
            html_ow = report.render_html(base, loaded_ow)
            self.assertIn("overwrite", md_ow)
            self.assertIn("combined input", md_ow)
            self.assertIn("512", md_ow)
            self.assertIn("staged-snapshot fast paths", md_ow)
            self.assertIn("newly measured with zero reuse", md_ow)
            self.assertNotIn("sum of two inputs", md_ow)
            self.assertNotIn("multi-file/project builds", md_ow)
            self.assertIn("16 MiB", md_ow)
            ref_max_bytes = base[2][0]["workloads"]["10000"]["files"]["main.gd"]["bytes"]
            self.assertIn(f"{ref_max_bytes:,} B", md_ow)
            self.assertIn('"fair-scaling-1cpu-overwrite":', html_ow)

            # Negative build_ns must be rejected.
            neg_doc = deepcopy(ow_doc)
            neg_doc["workloads"]["10"]["samples"]["gordon"]["builds"][0]["build_ns"] = -1
            neg_doc["workloads"]["10"]["samples"]["gordon"]["median_build_ns"] = -1
            (supp_dir / "fair-scaling-1cpu-overwrite.json").write_text(json.dumps(neg_doc))
            with self.assertRaisesRegex(ValueError, "invalid samples for build_ns"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            # Unverified reused DWARF probe must be rejected.
            reused_doc = deepcopy(ow_doc)
            reused_doc["workloads"]["10"]["samples"]["gordon-debug"]["origin"] = "reused"
            reused_doc["elf_debug_probes"] = {"gordon-debug": {"has_debug_line": True, "user_source_in_decodedline": False}}
            (supp_dir / "fair-scaling-1cpu-overwrite.json").write_text(json.dumps(reused_doc))
            with self.assertRaisesRegex(ValueError, "reused DWARF missing verified elf_debug_probes"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

            # 6. Single-CPU affinity misfiled as scaling-8cpu.json must be rejected.
            (supp_dir / "fair-scaling-1cpu-overwrite.json").unlink()
            (supp_dir / "fair-scaling-1cpu-overwrite-meta.json").unlink()
            (supp_dir / "scaling-8cpu.json").write_text(json.dumps(scale_meta))
            with self.assertRaisesRegex(ValueError, "not unrestricted full-host"):
                report.load_supplemental(fixed_meta, local=False, directory=supp_dir, allow_smoke=True)

    def test_check_html_sync_drift_missing_default_and_require_html(self):
        base = self._fast_datasets()
        supp = report.load_supplemental(base[0][0], local=False)
        expected_md = report.render_markdown(base, supp)
        expected_html = report.render_html(base, supp)

        with tempfile.TemporaryDirectory() as d:
            fake_root = Path(d)
            (fake_root / "docs").mkdir()
            md_path = fake_root / "docs/results.md"
            md_path.write_text(expected_md, encoding="utf-8")
            html_path = fake_root / "build/benchmarks.html"

            def run_main(*cli_args):
                buf = io.StringIO()
                with patch.object(report, "REPORT", md_path), \
                        patch.object(report, "HTML_REPORT", html_path), \
                        patch.object(report, "load_reports", return_value=base), \
                        patch.object(report, "load_supplemental", return_value=supp), \
                        patch.object(sys, "argv", ["bench_report.py", *cli_args]), \
                        redirect_stdout(buf):
                    report.main()
                return buf.getvalue()

            # 1. Unpacked / read-only SDK: build/benchmarks.html does not exist -> default --check succeeds.
            self.assertIn("skipped", run_main("--check"))

            # 2. Explicit --require-html or explicit --html-out MUST fail when HTML is missing.
            with self.assertRaisesRegex(ValueError, "missing HTML chart"):
                run_main("--check", "--require-html")
            with self.assertRaisesRegex(ValueError, "missing HTML chart"):
                run_main("--check", "--html-out", str(html_path))

            # 3. Once build/benchmarks.html exists and matches -> --check and --require-html both pass.
            html_path.parent.mkdir()
            html_path.write_text(expected_html, encoding="utf-8")
            self.assertIn("HTML chart match", run_main("--check"))
            self.assertIn("HTML chart match", run_main("--check", "--require-html"))

            # 4. Intentional HTML drift MUST fail default --check and explicit --html-out --check.
            html_path.write_text(expected_html.replace("Gordon 0.1 Benchmark Comparison", "DRIFTED"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "out of date"):
                run_main("--check")
            with self.assertRaisesRegex(ValueError, "out of date"):
                run_main("--check", "--html-out", str(html_path))

            # 5. Redirecting --markdown-out without --html-out/--require-html checks Markdown only.
            custom_md = fake_root / "custom.md"
            custom_md.write_text(expected_md, encoding="utf-8")
            run_main("--check", "--markdown-out", str(custom_md))

            # 6. Intentional Markdown drift MUST fail --check.
            custom_md.write_text(expected_md + "\ndrift\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "out of date"):
                run_main("--check", "--markdown-out", str(custom_md))

    @staticmethod
    def _strip_all_spikes(datasets):
        """Return a deep copy of 7-suite datasets with every round equal to its median."""
        clean = deepcopy(datasets)
        for idx in (0, 1, 2):
            for work in clean[idx][0]["workloads"].values():
                for row in work["samples"].values():
                    for b in row["builds"]:
                        b["build_ns"] = row["median_build_ns"]
                    if "run_ns" in row:
                        row["run_ns"] = [row["median_run_ns"]] * len(row["run_ns"])
        for work in clean[5][0]["workloads"].values():
            for row in work["samples"].values():
                row["run_ns"] = [row["median_ns"]] * len(row["run_ns"])
        for work in clean[6][0]["workloads"].values():
            for row in work["samples"].values():
                for b in row["builds"]:
                    b["build_ns"] = row["median_build_ns"]
                row["run_ns"] = [row["median_run_ns"]] * len(row["run_ns"])
        return clean

    @staticmethod
    def _make_fair_doc(base, aff, rows_by_size, origins=None, reused_from=None):
        origins, reused_from = origins or {}, reused_from or {}
        g_spec = {**base[0][0]["tools"]["gordon"], "gordonc_sha256": "f" * 64}
        tools_map = {
            "gordon": g_spec,
            "gordon-scalar": g_spec,
            "gordon-debug": {**g_spec, "command": ["gordon", "build", "-g", "{src}/main.gd", "-o", "{out}"]},
            "blood-release-default": base[0][0]["tools"]["blood"],
            "rattle-release-o3": base[0][0]["tools"]["rattle"],
            "blood-dev": base[0][0]["tools"]["blood-dev"],
            "rattle-dev": base[0][0]["tools"]["rattle-dev"],
            "rust": base[0][0]["tools"]["rust"],
            "rust-debug": base[0][0]["tools"]["rust"],
        }
        used = list(next(iter(rows_by_size.values())))
        workloads = {}
        for sz, spec_map in rows_by_size.items():
            s = str(sz)
            samples = {}
            for t, ns in spec_map.items():
                orig = origins.get((s, t), "measured")
                row = {
                    "origin": orig, "median_build_ns": ns,
                    "builds": [{"build_ns": ns, "elf_debug_sections": [".debug_line"] if "debug" in t else [],
                                "user_source_in_decodedline": "debug" in t}] * 3,
                }
                if orig == "reused" and (s, t) in reused_from:
                    row["reused_from"] = reused_from[(s, t)]
                samples[t] = row
            workloads[s] = {"files": {"main.gd": {"bytes": 1000 * int(sz)}}, "samples": samples}
        return {
            "machine": {**base[0][0]["machine"], "affinity": aff},
            "tools": {t: tools_map[t] for t in used},
            "unsupported": {"rattle-debug": {"status": "unsupported", "reason": "custom no-dwarf reason"}},
            "protocol": {"builds": 3, "clock": "perf_counter_ns", "fanout": 64, "output_mode": "new-output",
                         "tool_order": used, "workload_order": [int(sz) for sz in rows_by_size]},
            "workloads": workloads,
        }

    @staticmethod
    def _wrap_fair(doc, key="fair-scaling-1cpu", *, meta=None):
        return {key: {
            "report": doc, "meta": meta if meta is not None else {"cgroup_before": {}},
            "smoke": False, "output_mode": "overwrite" if "overwrite" in key else "new-output",
            "cpu_mode": "8cpu" if "8cpu" in key else "1cpu",
            "path": str(report.BENCH / f"results/{key}.json"),
        }}

    def test_dynamic_disclosures_no_hardcoding_partial_tracks_and_outliers(self):
        base = self._fast_datasets()

        # 1. Without supplemental files: clean 7-suite report; ratios computed from raw JSON.
        md_only7 = report.render_markdown(base, {})
        html_only7 = report.render_html(base, {})
        self.assertNotIn("Standalone summary of archived same-version supplemental build tracks", md_only7)
        self.assertNotIn("## Supplemental Build Comparisons", md_only7)
        self.assertNotIn("*(supplemental)*", md_only7)
        fixed_data, streams_data = base[0][1], base[1][1]
        all_progs = fixed_data | streams_data
        min_all_r, min_all_name = min(
            (r["rust"]["stripped_bytes"] / r["gordon"]["stripped_bytes"], report.NAMES[k])
            for k, r in all_progs.items()
        )
        min_fix_r, min_fix_name = min(
            (r["rust"]["stripped_bytes"] / r["gordon"]["stripped_bytes"], report.NAMES[k])
            for k, r in fixed_data.items()
        )
        self.assertIn(f"lowest: {min_all_name} at {min_all_r:.2f}×", md_only7)
        if min_all_name != min_fix_name:
            self.assertIn(f"lowest standard Rust ratio shown in this table is {min_fix_name} at {min_fix_r:.2f}×", md_only7)
        self.assertIn("meta.find_adaptive", html_only7)
        self.assertNotIn("dynamic two-byte probe", html_only7)
        self.assertNotIn("shared KVM host pause", md_only7)
        self.assertNotIn("shared KVM host pause", html_only7)

        # 2. Spike-free & opposite-outcome synthetic dataset + v3 meta.sdk.gordonc_bytes:
        #    proves zero hardcoded v2 timings, ratios, pass counts, spikes, or commits.
        clean = self._strip_all_spikes(base)
        live_rattle_rev = base[0][0]["tools"]["rattle"]["version"].splitlines()[0].split()[-1][:9]
        live_wc_ratio = streams_data["wc"]["rust"]["stripped_bytes"] / streams_data["wc"]["gordon"]["stripped_bytes"]
        # Flip outcomes vs typical v2: wc no longer min Rust size, rust-nostd passes 1/5, edit-optimized faster.
        clean[1][1]["wc"]["rust"]["stripped_bytes"] = clean[1][1]["wc"]["gordon"]["stripped_bytes"] * 999
        clean[0][1]["echo"]["rust-nostd"]["stripped_bytes"] = clean[0][1]["echo"]["gordon"]["stripped_bytes"] * 12
        for t in ("blood", "rattle", "rust"):
            clean[4][1]["edit-optimized"][t]["edit_ns"] = clean[4][1]["edit-optimized"]["gordon"]["edit_ns"] * 2
        for idx in (0, 3, 4):
            clean[idx][0]["tools"]["rattle"]["version"] = "rattle commit:   deadbeef0123456789"
        clean[0][0]["tools"]["rattle-dev"]["version"] = "rattle commit:   deadbeef0123456789"

        # Opposite supplemental outcomes: 8-CPU dev passes 2/2 while 1-CPU dev drops to 1/2; Group A drops to 1/2.
        # Also exercise v3 meta.sdk.gordonc_bytes hermetic budget calculation (and reject mismatched gordonc_sha256).
        opp_1cpu = self._make_fair_doc(clean, [7], {
            100: {"gordon": 1_000_000, "gordon-debug": 2_000_000, "blood-release-default": 50_000_000,
                  "rattle-release-o3": 20_000_000, "blood-dev": 40_000_000, "rattle-dev": 20_000_000, "rust": 30_000_000},
            1000: {"gordon": 2_000_000, "gordon-debug": 3_000_000, "blood-release-default": 60_000_000,
                   "rattle-release-o3": 15_000_000, "blood-dev": 50_000_000, "rattle-dev": 15_000_000, "rust": 40_000_000},
        })
        opp_8cpu = self._make_fair_doc(clean, [0, 1, 2, 3, 4, 5, 6, 7], {
            100: {"gordon": 1_000_000, "blood-dev": 40_000_000, "rattle-dev": 20_000_000, "rust": 30_000_000},
            1000: {"gordon": 2_000_000, "blood-dev": 50_000_000, "rattle-dev": 30_000_000, "rust": 40_000_000},
        })
        opp_supp = {
            **self._wrap_fair(opp_1cpu, "fair-scaling-1cpu",
                              meta={"cgroup_before": {}, "sdk": {"gordonc_sha256": "f" * 64, "gordonc_bytes": 750_000}}),
            **self._wrap_fair(opp_8cpu, "fair-scaling-8cpu",
                              meta={"cgroup_before": {}, "sdk": {"gordonc_sha256": "0" * 64, "gordonc_bytes": 999_999}}),
        }
        md_clean = report.render_markdown(clean, opp_supp)
        html_clean = report.render_html(clean, opp_supp)
        self.assertNotIn(live_rattle_rev, md_clean)
        self.assertIn("`rattle deadbeef0`", md_clean)
        self.assertIn("custom no-dwarf reason", md_clean)
        if abs(live_wc_ratio - min_fix_r) > 0.01:
            self.assertNotIn(f"{live_wc_ratio:.2f}×", md_clean)
        self.assertIn("met 1/10 of direct-syscall Rust `no_std` on **1/5**", md_clean)
        self.assertNotIn("Variants where Gordon was slower than comparators", md_clean)
        self.assertIn("at **1/2** (missed: 1-CPU new-output (1,000 functions))", md_clean)
        self.assertIn("1-CPU new-output **1/2** (missed: 1,000 functions)", md_clean)
        self.assertIn("8-CPU new-output **2/2**", md_clean)
        self.assertNotIn("8-CPU new-output **2/2** (missed", md_clean)
        # v3 meta.sdk.gordonc_bytes picked up when SHA matches (1,000,000 + 750,000), ignored when SHA mismatches.
        self.assertIn("= 1,750,000 B", md_clean)
        self.assertIn("combined total 1,750,000 B", html_clean)
        self.assertNotIn("999,999 B", md_clean)
        # Zero single-round spikes anywhere.
        self.assertNotIn("notable single-run spikes", md_clean)
        self.assertIn('"outliers":[]', html_clean)

        # 3. Real 17-file formal dataset checks: every expectation independently computed from raw JSONs.
        formal_supp = report.load_supplemental(base[0][0], local=False)
        if set(formal_supp) == set(report.SUPPLEMENTAL_KEYS):
            md_full = report.render_markdown(base, formal_supp)
            html_full = report.render_html(base, formal_supp)
            self.assertNotIn("1.88 MiB", md_full)
            self.assertIn("17 records total", md_full)

            # Budget note derived strictly from JSON/meta (must never read local bin/gordonc from disk).
            f1_doc, f1_meta = formal_supp["fair-scaling-1cpu"]["report"], formal_supp["fair-scaling-1cpu"]["meta"]
            max_sz = str(max(f1_doc["protocol"]["workload_order"]))
            gd_b = f1_doc["workloads"][max_sz]["files"]["main.gd"]["bytes"]
            cc_b = (f1_doc["tools"]["gordon"].get("gordonc_bytes")
                    or ((f1_meta or {}).get("sdk") or {}).get("gordonc_bytes"))
            ref_b = gd_b + cc_b if cc_b else gd_b
            expected_size_pair = f"{ref_b / (1024 * 1024):.2f} MiB / {ref_b / 1_000_000:.2f} MB"
            self.assertIn(expected_size_pair, md_full)
            self.assertIn(expected_size_pair, html_full)
            if cc_b is None:
                self.assertIsNone(report._matching_gordonc_bytes(f1_doc, f1_meta))

            # Independent Group A & Group B pass counts from raw median_build_ns.
            ga_pass = ga_tot = 0
            for k, lbl in (("fair-scaling-1cpu", "1-CPU new-output"), ("fair-scaling-1cpu-overwrite", "1-CPU overwrite"),
                           ("fair-scaling-8cpu", "8-CPU new-output"), ("fair-scaling-8cpu-overwrite", "8-CPU overwrite")):
                doc = formal_supp[k]["report"]
                sizes = [str(s) for s in doc["protocol"]["workload_order"]]
                gb_ok = 0
                gb_miss = []
                for s in sizes:
                    sm = doc["workloads"][s]["samples"]
                    g_ns = sm["gordon"]["median_build_ns"]
                    ga_tot += 1
                    if sm["blood-release-default"]["median_build_ns"] >= 10 * g_ns and sm["rattle-release-o3"]["median_build_ns"] >= 10 * g_ns:
                        ga_pass += 1
                    if sm["blood-dev"]["median_build_ns"] >= 10 * g_ns and sm["rattle-dev"]["median_build_ns"] >= 10 * g_ns:
                        gb_ok += 1
                    else:
                        gb_miss.append(f"{int(s):,} functions")
                if gb_miss:
                    self.assertIn(f"{lbl} **{gb_ok}/{len(sizes)}** (missed: {', '.join(gb_miss)}", md_full)
                else:
                    self.assertIn(f"{lbl} **{gb_ok}/{len(sizes)}**", md_full)
            self.assertIn(f"at **{ga_pass}/{ga_tot}**", md_full)

            # Independent single-round outlier scan across raw JSONs (no private report helper).
            raw_spikes = []
            for sname, sdoc, skip_reused in [
                ("linux-x86_64", base[0][0], False), ("streams", base[1][0], False),
                ("scaling", base[2][0], False), ("backends", base[6][0], False),
                *((k, formal_supp[k]["report"], k.startswith("fair-")) for k in report.SUPPLEMENTAL_KEYS),
            ]:
                for wname, work in sdoc["workloads"].items():
                    for tname, row in work["samples"].items():
                        if skip_reused and row.get("origin") == "reused":
                            continue
                        if "builds" in row:
                            bv = [b["build_ns"] for b in row["builds"]]
                            sp = max(bv) / min(bv)
                            if sp >= 5.0 or (len(bv) <= 3 and sp >= 2.5):
                                raw_spikes.append((sname, wname, tname, round(max(bv) / 1e6, 1)))
                        if row.get("run_ns") and max(row["run_ns"]) / min(row["run_ns"]) >= 10.0:
                            raw_spikes.append((sname, wname, tname, round(max(row["run_ns"]) / 1e6, 1)))
            for wname, work in base[5][0]["workloads"].items():
                for tname, row in work["samples"].items():
                    rv = row.get("run_ns") or []
                    if rv and max(rv) / min(rv) >= 10.0:
                        raw_spikes.append(("find", wname, tname, round(max(rv) / 1e6, 1)))
            if raw_spikes:
                spike_sec = md_full.split("The following notable single-run spikes were observed in the raw records", 1)[1].split("\n", 1)[0]
                for sname, wname, tname, max_ms in raw_spikes:
                    self.assertIn(f"`{sname}/{wname}/{tname}`", spike_sec)
                    self.assertIn(f"{max_ms:,.1f} ms", spike_sec)
                self.assertIn("max/min ratio ", spike_sec)
            else:
                self.assertNotIn("notable single-run spikes", md_full)
                self.assertIn('"outliers":[]', html_full)

            # Independent streams rotation split directly from raw streams.json.
            s_doc = base[1][0]
            s_order = s_doc["protocol"]["tool_order"]
            s_runs = s_doc["protocol"]["runs"]
            g_idx = s_order.index("gordon")
            g_pred = s_order[(g_idx - 1) % len(s_order)]
            g_vals = s_doc["workloads"]["wc"]["samples"]["gordon"]["run_ns"]
            g_first = [v for i, v in enumerate(g_vals) if i % len(s_order) == g_idx]
            g_after = [v for i, v in enumerate(g_vals) if i % len(s_order) != g_idx]
            self.assertIn("Rotation-order disclosure", md_full)
            self.assertIn("without asserting an underlying causal mechanism", md_full)
            self.assertIn(f"All {s_runs} raw runs are retained as measured", md_full)
            self.assertIn(
                f"first in round ({len(g_first)}/{s_runs} runs): median {median(g_first) / 1e6:,.3f} ms",
                md_full,
            )
            self.assertIn(
                f"immediately after `{g_pred}` ({len(g_after)}/{s_runs} runs): median {median(g_after) / 1e6:,.3f} ms",
                md_full,
            )

            # Independent reuse/zero-reuse disclosures checked against raw origin fields.
            for k in ("fair-scaling-1cpu", "fair-scaling-8cpu"):
                doc = formal_supp[k]["report"]
                srcs = {
                    Path(row["reused_from"].replace("\\", "/")).name
                    for w in doc["workloads"].values()
                    for row in w["samples"].values()
                    if row.get("origin") == "reused" and row.get("reused_from")
                }
                for src_name in srcs:
                    self.assertIn(f"reused from `{src_name}`", md_full)
                if srcs:
                    self.assertIn("belong to separate timing windows and were not interleaved in the same rounds", md_full)
            self.assertIn("without reusing prior timings from the `new-output` track", md_full)
            ow_sec = md_full.split("### Fair Supplemental Comparison: 1 CPU Available · `overwrite`", 1)[1].split("## Verification and Provenance", 1)[0]
            self.assertIn("newly measured with zero reuse", ow_sec)
            self.assertNotIn("*(reused)*", ow_sec)
            self.assertNotIn("Group reuse and timing-window note", ow_sec)

            # Structural disclosures & v3 P1 launcher boundaries.
            self.assertIn("`rust` (ms, ref)", md_full)
            self.assertIn("prebuilt stdlib debug sections only", md_full)
            self.assertIn("`rattle-debug` *(supplemental)*", md_full)
            self.assertIn("cannot compute a dual-target 10× pass rate against both Blood and Rattle", md_full)
            self.assertIn("build/benchmarks.html", md_full)
            self.assertIn("`--require-html`", md_full)
            for txt in (md_full, html_full):
                self.assertIn("gordon build --locked", txt)
                self.assertIn("whole-group ablation", txt)
                self.assertIn("512", txt)
                self.assertIn("staged-snapshot fast paths", txt)
                self.assertIn("-o-first followed by contiguous" if txt is html_full else "`-o`-first followed by contiguous", txt)
                self.assertIn("source-first", txt)
                self.assertNotIn("without `reroll` ablation", txt)
                self.assertNotIn("no-reroll ablation", txt)
                self.assertNotIn("multi-file/project builds", txt)
                self.assertNotIn("project/multi-file builds", txt)
                self.assertNotIn("sum of two inputs", txt)

    def test_origin_reuse_branches_streams_rotation_dynamic_no_hardcoding(self):
        base = self._fast_datasets()

        # 1. Synthetic streams rotation: custom runs & values update dynamically without leaking live numbers.
        live_s = base[1][0]
        live_order = live_s["protocol"]["tool_order"]
        live_runs = live_s["protocol"]["runs"]
        live_g_idx = live_order.index("gordon")
        live_g_vals = live_s["workloads"]["wc"]["samples"]["gordon"]["run_ns"]
        live_first_ms = f"{median(v for i, v in enumerate(live_g_vals) if i % len(live_order) == live_g_idx) / 1e6:,.3f}"
        live_after_ms = f"{median(v for i, v in enumerate(live_g_vals) if i % len(live_order) != live_g_idx) / 1e6:,.3f}"

        syn = deepcopy(base)
        s_doc = syn[1][0]
        s_doc["protocol"]["runs"] = 7
        order = s_doc["protocol"]["tool_order"]
        for t in order:
            idx = order.index(t)
            vals = [5_000_000 if (idx - i) % len(order) == 0 else 4_000_000 for i in range(7)]
            s_doc["workloads"]["wc"]["samples"][t]["run_ns"] = vals
            s_doc["workloads"]["wc"]["samples"][t]["median_run_ns"] = 4_000_000
            syn[1][1]["wc"][t]["run_ns"] = 4_000_000

        # 2. Synthetic supplemental tracks: zero-reuse, partial per-row reuse, single/multi-source all-reused.
        rows_2sz = {
            100: {"gordon": 1_000_000, "blood-release-default": 25_000_000, "rust": 15_000_000},
            1000: {"gordon": 2_000_000, "blood-release-default": 50_000_000, "rust": 30_000_000},
        }
        make_fair = lambda origins, rf=None: self._wrap_fair(self._make_fair_doc(syn, [3], rows_2sz, origins, rf))

        # Zero-reuse new-output.
        md_zero = report.render_markdown(syn, make_fair({}))
        html_zero = report.render_html(syn, make_fair({}))
        self.assertIn("first in round (1/7 runs): median 5.000 ms", md_zero)
        self.assertIn("immediately after `rust` (6/7 runs): median 4.000 ms", md_zero)
        self.assertIn("All 7 raw runs are retained as measured", md_zero)
        if live_first_ms not in ("5.000", "4.000"):
            self.assertNotIn(live_first_ms, md_zero)
        if live_after_ms not in ("5.000", "4.000"):
            self.assertNotIn(live_after_ms, md_zero)
        if live_runs != 7:
            self.assertNotIn(f"All {live_runs} raw runs", md_zero)
        self.assertIn("newly measured with zero reuse", md_zero)
        self.assertNotIn("*(reused)*", md_zero)
        self.assertNotIn("Group reuse and timing-window note", md_zero)
        self.assertIn('"first_ms":5.0,"after_pred_n":6,"after_pred_ms":4.0', html_zero)

        # Partial per-row reuse within one tool (Windows path basename + non-contradictory group wording).
        part_supp = make_fair({("100", "rust"): "reused"}, {("100", "rust"): r"C:\bench\prev\custom-src.json"})
        md_part = report.render_markdown(syn, part_supp)
        html_part = report.render_html(syn, part_supp)
        self.assertIn("1/6 rows (spanning 1 configuration, marked `*(reused)*` in the tables) are reused from `custom-src.json`", md_part)
        self.assertIn("`rust` (subset of scales)", md_part)
        self.assertIn("`rust` (remaining scales)", md_part)
        self.assertIn("15.000 *(reused)*", md_part)
        self.assertNotIn("30.000 *(reused)*", md_part)
        self.assertNotIn(r"C:\bench", md_part)
        self.assertNotIn("C:\\\\bench", html_part)
        self.assertIn('"reused_from":"custom-src.json"', html_part)

        # All-reused single-source & multi-source (cross-window disclosed across distinct sources, no "remaining 0/").
        all_origins = {(sz, t): "reused" for sz in ("100", "1000") for t in ("gordon", "blood-release-default", "rust")}
        md_all_one = report.render_markdown(syn, make_fair(all_origins, {k: "/tmp/archive/base.json" for k in all_origins}))
        self.assertIn("all 6/6 rows (marked `*(reused)*` in the tables) are reused from `base.json` (not re-collected in this track)", md_all_one)
        self.assertNotIn("remaining 0/", md_all_one)
        multi_srcs = {k: ("/tmp/a/srcA.json" if k[1] == "gordon" else "/tmp/b/srcB.json") for k in all_origins}
        md_all_multi = report.render_markdown(syn, make_fair(all_origins, multi_srcs))
        self.assertIn("`srcA.json`, `srcB.json`", md_all_multi)
        self.assertIn("reused rows from distinct sources come from separate timing windows and were not interleaved in the same rounds", md_all_multi)
        self.assertNotIn("remaining 0/", md_all_multi)

    @unittest.skipUnless(shutil.which("node"), "requires node for HTML DOM interaction tests")
    def test_html_real_node_interactions_reuse_outliers_streams_and_grey_ref(self):
        base = self._fast_datasets()
        formal_supp = report.load_supplemental(base[0][0], local=False)
        html_full = report.render_html(base, formal_supp)

        harness = r"""
const fs = require('fs');
const vm = require('vm');
const scriptSrc = fs.readFileSync(process.argv[1], 'utf8');
class El {
  constructor(tag, attrs = {}) {
    this.tag = tag; this.attrs = { ...attrs }; this.className = attrs.class || '';
    this.textContent = ''; this.children = []; this.style = {}; this.hidden = Boolean(attrs.hidden);
    this.dataset = {}; this.listeners = {}; this.options = []; this.value = ''; this.title = '';
    for (const [k, v] of Object.entries(attrs)) if (k.startsWith('data-')) this.dataset[k.slice(5)] = v;
    this.classList = {
      add: c => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); s.add(c); this.className = [...s].join(' '); },
      remove: c => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); s.delete(c); this.className = [...s].join(' '); },
    };
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; this.options = []; this.value = ''; }
  add(opt) { this.options.push(opt); if (this.options.length === 1) this.value = opt.value; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  click() { (this.listeners.click || []).forEach(fn => fn()); }
  changeTo(val) {
    if (!this.options.some(o => o.value === val)) throw new Error('missing option ' + val);
    this.value = val; (this.listeners.change || []).forEach(fn => fn());
  }
}
const byId = Object.fromEntries(
  ['against','total','score','smoke-badge','unit','subject','ratio','rows','method','env','legend']
    .map(id => [id, new El(id === 'against' ? 'select' : 'div', { id, hidden: id === 'smoke-badge' })])
);
const axis = new El('div', { class: 'axis' });
const buttons = ['run_ns','build_ns','stripped_bytes','kernel_ns','edit_ns','find_ns','backend','supplemental']
  .map(k => new El('button', { 'data-key': k, hidden: k === 'supplemental' }));
const document = {
  createElement: tag => new El(tag),
  getElementById: id => byId[id] || null,
  querySelector: sel => sel === '#rows' ? byId.rows : sel === '#against' ? byId.against
    : sel === '.axis' ? axis : sel === '#smoke-badge' ? byId['smoke-badge']
    : buttons.find(b => sel === 'button[data-key="' + b.dataset.key + '"]') || null,
  querySelectorAll: sel => sel === 'button' ? buttons : [],
};
function Option(text, value) { return { text, value }; }
const ctx = vm.createContext({ document, Option, console, Number, Math, Set, Object, Array, Boolean, String });
vm.runInContext(scriptSrc + '\nglobalThis.__state = { meta, supplemental, suppSpecs };', ctx);
const { meta, supplemental, suppSpecs } = ctx.__state;
const assert = (cond, msg) => { if (!cond) throw new Error('ASSERT FAILED: ' + msg); };
const btn = k => buttons.find(b => b.dataset.key === k);
const rowEls = () => byId.rows.children.filter(c => c.className.split(/\s+/).includes('row'));
const infoEls = () => byId.rows.children.filter(c => c.className.split(/\s+/).includes('info'));
const noticeEls = () => byId.rows.children.filter(c => c.className.split(/\s+/).includes('notice'));
"""
        # 1. Exhaustive invariant sweep across EVERY visible tab & dropdown option on real data.
        formal_checks = r"""
let views = 0;
for (const b of buttons) {
  if (b.hidden) continue;
  b.click();
  const tab = b.dataset.key;
  for (const opt of byId.against.options) {
    byId.against.changeTo(opt.value);
    views++;
    const rows = rowEls();
    assert(rows.length > 0, tab + '/' + opt.value + ' rendered 0 rows');
    if (tab !== 'supplemental') {
      const isSingleRef = tab === 'stripped_bytes'
        ? (opt.value === 'blood' || opt.value === 'rattle')
        : (tab !== 'backend' && ['blood','rattle','rust','rust-debug'].includes(opt.value));
      if (isSingleRef) {
        assert(rows.every(r => r.className.includes('ref') && !r.className.includes('pass')),
          tab + '/' + opt.value + ' must render grey .ref only');
      }
      if (opt.value === 'gordon-scalar' || tab === 'backend') {
        assert(byId.legend.textContent.includes('excluded from the cross-language 10× primary target'), tab + '/' + opt.value + ' legend');
        if (opt.value === 'gordon-scalar') assert(byId.score.textContent.includes('whole-group ablation'), tab + ' scalar score');
      }
    } else {
      const sp = suppSpecs[opt.value];
      const active = supplemental[sp.key];
      let anyViewReuse = false, anyTrackReuse = false;
      for (const s of active.sizes) for (const t of active.tools) if (active.workloads[s]?.[t]?.origin === 'reused') anyTrackReuse = true;
      let idx = 0;
      const groups = [sp.goal ? sp.dual : (sp.singleTargets || []), sp.refs || []];
      for (const grp of groups) {
        for (const s of active.sizes) {
          const w = active.workloads[s];
          if (!w?.[sp.base]?.build_ns) continue;
          for (const t of grp) {
            if (!w?.[t]?.build_ns) continue;
            const r = rows[idx++];
            const bR = w[sp.base].origin === 'reused', tR = w[t].origin === 'reused';
            if (bR || tR) anyViewReuse = true;
            assert(r.children[0].children[0].textContent.includes(' (reused)') === bR, opt.value + ' left reuse');
            assert(r.children[2].children[0].textContent.includes(' (reused)') === tR, opt.value + ' right reuse');
            assert(r.title.includes('(cross-window, not interleaved)') === (bR !== tR || (bR && tR && w[sp.base].reused_from && w[t].reused_from && w[sp.base].reused_from !== w[t].reused_from)),
              opt.value + ' tooltip cross-window');
          }
        }
      }
      assert(idx === rows.length, opt.value + ' row count match');
      assert(infoEls().length === (anyViewReuse ? 1 : 0), opt.value + ' reuse banner count');
      assert(noticeEls().length === (sp.unsupportedKey && active.unsupported?.[sp.unsupportedKey] ? 1 : 0), opt.value + ' notice count');
      if (!anyTrackReuse) {
        assert(byId.method.textContent.includes('all newly measured') && byId.method.textContent.includes('zero reuse'), opt.value + ' zero-reuse method');
      }
      const hasTrackOutlier = (meta.outliers || []).some(o => o.suite === sp.key || (o.reused_in && o.reused_in.includes(sp.key)));
      assert(byId.method.textContent.includes('max/min ratio') === hasTrackOutlier, opt.value + ' outlier ratio');
    }
  }
}
btn('run_ns').click();
assert(byId.method.textContent.includes('left-shift rotation') && byId.method.textContent.includes('without causal attribution')
  && byId.method.textContent.includes('all ' + meta.streams_rotation.runs + ' runs are retained'), 'run_ns streams rotation');
assert(byId.method.textContent.includes('max/min ratio') === (meta.outliers || []).some(o => o.metric === 'run' && (o.suite === 'linux-x86_64' || o.suite === 'streams')),
  'run_ns outlier consistency');
btn('build_ns').click();
assert(byId.method.textContent.includes('-o-first followed by contiguous') && byId.method.textContent.includes('staged-snapshot fast paths'), 'build_ns v3 launcher');
assert(byId.method.textContent.includes('max/min ratio') === (meta.outliers || []).some(o => o.metric === 'build' && ['linux-x86_64','streams','scaling'].includes(o.suite)),
  'build_ns outlier consistency');
assert(views >= 38, 'expected >= 38 views, got ' + views);
console.log('NODE_FORMAL_OK:' + views);
"""
        # 2. Synthetic spike-free + opposite-outcome HTML (8-CPU dev passes 2/2, zero outliers across all tabs).
        clean = self._strip_all_spikes(base)
        clean_8cpu = self._make_fair_doc(clean, [0, 1, 2, 3, 4, 5, 6, 7], {
            sz: {"gordon": 1_000_000, "blood-dev": 50_000_000, "rattle-dev": 20_000_000} for sz in (100, 1000)
        })
        clean_html = report.render_html(clean, self._wrap_fair(clean_8cpu, "fair-scaling-8cpu"))
        clean_checks = r"""
assert((meta.outliers || []).length === 0, 'clean fixture must have 0 outliers');
for (const k of ['run_ns','build_ns','find_ns','backend','supplemental']) {
  btn(k).click();
  assert(!byId.method.textContent.includes('max/min ratio') && !byId.method.textContent.includes('Raw samples retain all single-run spikes'),
    k + ' must NOT show outlier prose when spike-free');
}
btn('build_ns').click();
assert(!byId.method.textContent.includes('8-CPU dev drops to'), '8 CPU dev 2/2 must NOT claim drop');
console.log('NODE_CLEAN_OK');
"""
        # 3. Synthetic spikes (scaling + find + backends) + partial per-row reuse + reused --scalar ablation.
        syn = self._strip_all_spikes(base)
        syn[2][0]["workloads"]["100"]["samples"]["blood"]["builds"] = [
            {"build_ns": 100_000_000}, {"build_ns": 100_000_000}, {"build_ns": 1_000_000_000}
        ]
        syn[2][0]["workloads"]["100"]["samples"]["blood"]["median_build_ns"] = 100_000_000
        syn[5][0]["workloads"]["compiler"]["samples"]["rattle"]["run_ns"] = [1_000_000] * 10 + [10_000_000]
        syn[5][0]["workloads"]["compiler"]["samples"]["rattle"]["median_ns"] = 1_000_000
        syn[6][0]["workloads"]["scan"]["samples"]["llvm"]["builds"] = [
            {"build_ns": 10_000_000}, {"build_ns": 10_000_000}, {"build_ns": 100_000_000}
        ]
        syn[6][0]["workloads"]["scan"]["samples"]["llvm"]["median_build_ns"] = 10_000_000
        syn_fair = self._make_fair_doc(
            syn, [3],
            {
                100: {"gordon": 1_000_000, "gordon-scalar": 1_200_000, "gordon-debug": 2_000_000,
                      "blood-release-default": 25_000_000, "rattle-release-o3": 20_000_000, "rust-debug": 40_000_000},
                1000: {"gordon": 2_000_000, "gordon-scalar": 2_500_000, "gordon-debug": 3_000_000,
                       "blood-release-default": 40_000_000, "rattle-release-o3": 30_000_000, "rust-debug": 80_000_000},
            },
            origins={("100", "gordon-scalar"): "reused", ("100", "rust-debug"): "reused"},
            reused_from={("100", "gordon-scalar"): "prev.json", ("100", "rust-debug"): "prev.json"},
        )
        syn_html = report.render_html(syn, self._wrap_fair(syn_fair, "fair-scaling-1cpu"))
        syn_checks = r"""
for (const k of ['build_ns', 'find_ns', 'backend']) {
  btn(k).click();
  assert(byId.method.textContent.includes('max/min ratio 10.0×'), k + ' missing synthetic 10.0x outlier');
}
btn('supplemental').click();
byId.against.changeTo('fair-scaling-1cpu:ga');
assert(infoEls().length === 0, 'ga with all-measured main table must NOT show reuse banner');
assert(byId.method.textContent.includes('the --scalar whole-group ablation below includes reused rows') && byId.method.textContent.includes('prev.json'),
  'ga must disclose reused --scalar ablation and track reuse');
byId.against.changeTo('fair-scaling-1cpu:gc');
assert(infoEls().length === 1 && infoEls()[0].textContent.includes('rust-debug (subset of scales)')
  && infoEls()[0].textContent.includes('rust-debug (remaining scales)'), 'gc partial per-row reuse banner');
console.log('NODE_SYN_OK');
"""
        with tempfile.TemporaryDirectory() as d:
            for name, html_txt, checks, marker in (
                ("formal.js", html_full, formal_checks, "NODE_FORMAL_OK:"),
                ("clean.js", clean_html, clean_checks, "NODE_CLEAN_OK"),
                ("syn.js", syn_html, syn_checks, "NODE_SYN_OK"),
            ):
                m = re.search(r"<script>([\s\S]*?)</script>", html_txt)
                self.assertIsNotNone(m)
                js_path = Path(d) / name
                js_path.write_text(m.group(1), encoding="utf-8")
                proc = subprocess.run(["node", "-e", harness + checks, str(js_path)],
                                      capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, f"{name} failed:\n{proc.stderr}\n{proc.stdout}")
                self.assertIn(marker, proc.stdout)

    def test_windows_crlf_scale_sources_utf8_and_lf_report_output(self):
        scaling = json.loads((report.BENCH / "results/scaling.json").read_text(encoding="utf-8"))
        work100 = scaling["workloads"]["100"]

        orig_generate = report.scale.generate

        def crlf_generate(folder, size):
            helpers = orig_generate(folder, size)
            for path in folder.iterdir():
                raw = path.read_bytes().replace(b"\r\n", b"\n")
                path.write_bytes(raw.replace(b"\n", b"\r\n"))
            return helpers

        with tempfile.TemporaryDirectory() as d:
            with patch.object(report.scale, "generate", side_effect=crlf_generate):
                report.verify_sources("100", work100, Path(d))

        base = self._fast_datasets()
        supp = report.load_supplemental(base[0][0], local=False)
        with tempfile.TemporaryDirectory() as d:
            out_md = Path(d) / "results.md"
            out_html = Path(d) / "benchmarks.html"
            with patch.object(report, "load_reports", return_value=base), \
                    patch.object(report, "load_supplemental", return_value=supp), \
                    patch.object(sys, "argv", ["bench_report.py", "--markdown-out", str(out_md),
                                               "--html-out", str(out_html)]), \
                    redirect_stdout(io.StringIO()):
                report.main()
            self.assertNotIn(b"\r\n", out_md.read_bytes())
            self.assertNotIn(b"\r\n", out_html.read_bytes())

    def test_windows_backslash_keys_and_no_pyc_written_without_dash_b(self):
        work = deepcopy(self.work)
        canonical = {k.replace("\\", "/"): v
                     for k, v in report.run.source_hashes(report.BENCH / "echo", True).items()}
        work["sha256"] = canonical
        win_keys = {k.replace("/", "\\"): v for k, v in canonical.items()}
        with patch.object(report.run, "source_hashes", return_value=win_keys):
            report.verify_sources("echo", work, self.tmp)
            tampered = dict(win_keys)
            first_key = next(iter(tampered))
            tampered[first_key] = "0" * 64
            with patch.object(report.run, "source_hashes", return_value=tampered):
                with self.assertRaisesRegex(ValueError, "benchmark source changed"):
                    report.verify_sources("echo", work, self.tmp)

        with tempfile.TemporaryDirectory() as d:
            pycache = Path(d) / "pycache"
            pycache.mkdir()
            env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
            env["PYTHONPYCACHEPREFIX"] = str(pycache)
            proc = subprocess.run(
                [sys.executable, str(report.ROOT / "tools/bench_report.py"), "--help"],
                cwd=report.ROOT, env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            sdk_mods = {"bench_report", "bench_samples", "run", "scale", "oracle", "measure", "backends"}
            sdk_pycs = [p for p in pycache.rglob("*.pyc") if p.stem.split(".")[0] in sdk_mods]
            self.assertEqual(sdk_pycs, [])

    def test_html_single_comparator_grey_ref_and_internal_legend(self):
        base = self._fast_datasets()
        supp = report.load_supplemental(base[0][0], local=False)
        html_full = report.render_html(base, supp)
        self.assertIn('return value === "rust" || value === "rust-debug" || value === "blood" || value === "rattle";', html_full)
        self.assertIn("excluded from the cross-language 10× primary target", html_full)
