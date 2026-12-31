"""Behavioral & regression tests for upstream_bench (neutral synthetic fixtures only)."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile
import unittest
from unittest import mock

PKG_DIR = Path(__file__).resolve().parent
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

from upstream_bench.aggregate import build_section_summaries, finalize_group_comparisons
from upstream_bench.cli import main as cli_main
from upstream_bench.disclosures import get_case_policy, lookup_disclosure
from upstream_bench.host_probe import ensure_exec_probe, run_once
from upstream_bench.recompute import recompute_report
from upstream_bench.report_html import render_html
from upstream_bench.report_md import render_markdown
from upstream_bench.runner import RunConfig, _preview_bytes, execute_suite
from upstream_bench.sanitize import PathSanitizer
from upstream_bench.schema import load_and_validate, normalize_track
from upstream_bench.stats import (
    assign_geomean_ranks,
    assign_noise_aware_ranks,
    compare_pair,
    geomean,
    summarize_ns,
)


def _make_script(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class RankingAndStatsTests(unittest.TestCase):
    def test_all_rank_ties_non_chaining_and_noise_uncertainty(self) -> None:
        # 1) Non-chaining: 100 -> 102.5 (+2.5%, tie =1) -> 105.0 (+5.0% vs anchor 100 -> rank 3)
        e1 = {"participant": {"participant_id": "a"}, "stats": summarize_ns([1000, 1001, 1000])}
        e2 = {"participant": {"participant_id": "b"}, "stats": summarize_ns([1025, 1025, 1026])}
        e3 = {"participant": {"participant_id": "c"}, "stats": summarize_ns([1050, 1050, 1051])}
        r_nc = assign_noise_aware_ranks([e3, e2, e1])
        self.assertEqual(r_nc["a"]["rank_label"], "=1")
        self.assertEqual(r_nc["b"]["rank_label"], "=1")
        self.assertEqual(r_nc["c"]["rank_label"], "3")

        # 2) Rank 2 & Rank 3 tie (all ranks, not only rank 1)
        p1 = {"participant": {"participant_id": "p1"}, "stats": summarize_ns([1000, 1000, 1000])}
        p2 = {"participant": {"participant_id": "p2"}, "stats": summarize_ns([1200, 1200, 1200])}
        p3 = {"participant": {"participant_id": "p3"}, "stats": summarize_ns([1220, 1220, 1220])}
        p4 = {"participant": {"participant_id": "p4"}, "stats": summarize_ns([1500, 1500, 1500])}
        r_all = assign_noise_aware_ranks([p4, p3, p2, p1])
        self.assertEqual(r_all["p1"]["rank_label"], "1")
        self.assertEqual(r_all["p2"]["rank_label"], "=2")
        self.assertEqual(r_all["p3"]["rank_label"], "=2")
        self.assertEqual(r_all["p4"]["rank_label"], "4")

        # 3) One-sided high-noise slower peer must NOT tie =1 with clean leader
        clean = {"participant": {"participant_id": "clean"}, "stats": summarize_ns([100, 100, 100, 100, 100])}
        noisy = {"participant": {"participant_id": "noisy"}, "stats": summarize_ns([90, 95, 115, 130, 140])}
        cmp_n = compare_pair(noisy["stats"], clean["stats"], tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        self.assertFalse(cmp_n["is_tie"])
        self.assertTrue(cmp_n["inconclusive"])
        self.assertEqual(cmp_n["verdict"], "inconclusive_high_noise")
        r_noisy = assign_noise_aware_ranks([noisy, clean])
        self.assertEqual(r_noisy["clean"]["rank_label"], "1")
        self.assertEqual(r_noisy["noisy"]["rank_label"], "~2 (uncertain)")
        self.assertTrue(r_noisy["noisy"]["uncertain_noise"])

        # 4) Noisy leader overlapping clean followers must NOT get sole #1
        n_lead = {"participant": {"participant_id": "noisy_a"}, "stats": summarize_ns([900, 950, 1000, 1050, 1100])}
        c_b = {"participant": {"participant_id": "clean_b"}, "stats": summarize_ns([1080, 1080, 1080, 1081, 1081])}
        c_c = {"participant": {"participant_id": "clean_c"}, "stats": summarize_ns([1090, 1090, 1090, 1091, 1091])}
        c_d = {"participant": {"participant_id": "clean_d"}, "stats": summarize_ns([1500, 1500, 1500, 1501, 1501])}
        r_nl = assign_noise_aware_ranks([c_d, c_c, c_b, n_lead])
        self.assertEqual(r_nl["noisy_a"]["rank_label"], "~1 (uncertain)")
        self.assertIsNone(r_nl["noisy_a"]["rank"])
        self.assertEqual(r_nl["clean_b"]["rank_label"], "~2 (uncertain)")
        self.assertEqual(r_nl["clean_c"]["rank_label"], "~3 (uncertain)")
        self.assertEqual(r_nl["clean_d"]["rank_label"], "4")

        # 5) Clean leader + noisy middle + adjacent clean follower -> follower uncertain too
        c_mid_f = {"participant": {"participant_id": "clean_c"}, "stats": summarize_ns([116, 116, 116, 116, 116])}
        c_far = {"participant": {"participant_id": "clean_d"}, "stats": summarize_ns([200, 200, 200, 200, 200])}
        r_mid = assign_noise_aware_ranks([c_far, c_mid_f, noisy, clean])
        self.assertEqual(r_mid["clean"]["rank_label"], "1")
        self.assertEqual(r_mid["noisy"]["rank_label"], "~2 (uncertain)")
        self.assertEqual(r_mid["clean_c"]["rank_label"], "~3 (uncertain)")
        self.assertEqual(r_mid["clean_d"]["rank_label"], "4")

        # 6) Solo primary never receives #1
        r_solo = assign_noise_aware_ranks([clean])
        self.assertIsNone(r_solo["clean"]["rank"])
        self.assertEqual(r_solo["clean"]["rank_label"], "— (solo primary)")

        # 7) Geomean ranking ties across rank 2 & 3 (non-chaining)
        rows = [
            {"geomean_ms": 100.0},
            {"geomean_ms": 120.0},
            {"geomean_ms": 122.0},
            {"geomean_ms": 125.0},
        ]
        assign_geomean_ranks(rows, tie_rel_pct=3.0)
        self.assertEqual([r["rank_label"] for r in rows], ["1", "=2", "=2", "4"])
        self.assertAlmostEqual(geomean([2.0, 8.0]), 4.0, places=6)


class DisclosuresAndTrackTests(unittest.TestCase):
    def test_exact_disclosures_and_track_normalization(self) -> None:
        for case in ("collatz", "vec_sum", "sieve_50m", "quicksort_2m", "tail_lcg"):
            d = lookup_disclosure("threeway", case, "grace")
            self.assertIsNotNone(d)
            self.assertIn(d.work_class, ("compiler_rewritten", "representation_optimized"))
        self.assertEqual(lookup_disclosure("threeway", "vec_sum", "grace-0.2.17").work_class, "compiler_rewritten")
        self.assertEqual(lookup_disclosure("threeway", "tail_lcg", "grace-0.2.17").work_class, "compiler_rewritten")
        self.assertEqual(lookup_disclosure("threeway", "collatz", "ichor-v0.1.0-llvm").work_class, "standard")
        self.assertIn("10STEP", lookup_disclosure("threeway", "tail_lcg", "blood").short_tag)
        self.assertIn("10STEP", lookup_disclosure("threeway", "tail_lcg", "blood:overflow_wrap").short_tag)
        self.assertTrue(get_case_policy("threeway", "sort").allow_unified_ranking)
        self.assertTrue(get_case_policy("threeway", "mapint").allow_unified_ranking)
        for obs_case in ("heap", "churn", "json", "json_strict", "crc32c", "sha256", "base64"):
            self.assertFalse(get_case_policy("threeway", obs_case).allow_unified_ranking)
        self.assertEqual(lookup_disclosure("threeway", "crc32c", "blood").hw_tier, "software")
        self.assertEqual(lookup_disclosure("threeway", "sha256", "ichor-v0.1.0-llvm").hw_tier, "software")
        self.assertEqual(lookup_disclosure("threeway", "base64", "ichor-v0.1.0-llvm").hw_tier, "software")
        self.assertEqual(lookup_disclosure("threeway", "sha256", "blood").hw_tier, "hardware")
        self.assertEqual(normalize_track("track1_pure_codegen", "threeway", "collatz"), "track1_codegen")
        self.assertEqual(normalize_track(None, "threeway", "collatz"), "track1_codegen")
        self.assertEqual(normalize_track(None, "threeway", "sort"), "track2_stdlib")


class SanitizerTests(unittest.TestCase):
    def test_sanitizes_private_paths_env_punctuation_and_hostname(self) -> None:
        host = socket.gethostname()
        san = PathSanitizer(
            repo_root=Path("/home/example/project"),
            isolated_home=Path("/home/example/project/out/.home"),
            isolated_tmp=Path("/home/example/project/out/.tmp"),
        )
        payload = {
            "argv": ["/home/example/project/work/bin/nbody"],
            "fixture": "/tmp/grace_std_bench/payload.json",
            "fixture_prose": "shared fixture dir /tmp/grace_std_bench (7.8 MB); reads /tmp/sample.json and exits, see /tmp/other.txt.",
            "host_str": f"ran on {host}",
            "env": {"API_TOKEN": "supersecret", "MY_PATH": "/home/example/foo"},
        }
        cleaned = san.sanitize_obj(payload)
        self.assertEqual(cleaned["argv"][0], "<repo>/work/bin/nbody")
        self.assertEqual(cleaned["fixture"], "<shared-fixtures>/payload.json")
        self.assertIn("<shared-fixtures> (7.8 MB)", cleaned["fixture_prose"])
        self.assertNotIn("/tmp/", cleaned["fixture_prose"])
        self.assertNotIn(host, cleaned["host_str"])
        self.assertEqual(cleaned["env"]["API_TOKEN"], "<redacted>")
        self.assertEqual(san.scan_leaks(json.dumps(cleaned)), [])
        self.assertTrue(len(san.scan_leaks("/home/example/secret /tmp/foo")) >= 2)


class ProbeTimeoutAndRssTests(unittest.TestCase):
    def test_c_probe_1ms_timeout_stress_no_hang_and_low_rss(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sleeper = _make_script(base / "slow", f"#!{sys.executable}\nimport time; time.sleep(10)\n")
            probe_bin, pinfo = ensure_exec_probe(base, use_c_probe=True)
            self.assertIsNotNone(probe_bin, pinfo)
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}

            for _ in range(12):
                res = run_once([str(sleeper)], str(base), env, None, 0.001, base, probe_bin)
                self.assertTrue(res.timed_out)

            true_bin = "/bin/true" if Path("/bin/true").is_file() else "/usr/bin/true"
            tr = run_once([true_bin], str(base), env, None, 5.0, base, probe_bin)
            self.assertEqual(tr.exit_code, 0)
            self.assertIsNotNone(tr.maxrss_kib)
            self.assertLess(tr.maxrss_kib, 12000)

    def test_python_wait4_subms_timeout_stress_no_crash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sleeper = _make_script(base / "slow", f"#!{sys.executable}\nimport time; time.sleep(10)\n")
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
            for _ in range(10):
                res = run_once([str(sleeper)], str(base), env, None, 0.0002, base, None)
                self.assertTrue(res.timed_out)


class AggregateEdgeCaseTests(unittest.TestCase):
    def _mk_entry(
        self,
        pid: str,
        med_ms: float,
        *,
        role: str = "primary",
        is_gordon: bool = False,
        is_gordon_native: bool = False,
        backend: str | None = None,
        flags: list[str] | None = None,
        work_class: str = "standard",
        exclude: bool = False,
    ) -> dict:
        ns = int(med_ms * 1_000_000)
        return {
            "participant": {
                "participant_id": pid,
                "display_name": pid,
                "canonical_language": pid.split("-")[0],
                "raw_language": pid,
                "backend": backend,
                "backend_description": backend,
                "role": role,
                "is_gordon": is_gordon,
                "is_gordon_native": is_gordon_native,
                "version_label": None,
            },
            "version": "0.1.0",
            "source_tag": None,
            "reported_version": None,
            "work_class": work_class,
            "hw_tier": None,
            "work_tag": "TEST",
            "work_note": "",
            "exclude_from_ranking": exclude,
            "unranked_reason": "region reclaim" if exclude else None,
            "stats": summarize_ns([ns, ns, ns, ns, ns]),
            "median_ms": med_ms,
            "peak_rss_kib": 2048,
            "peak_rss_mib": 2.0,
            "median_minflt": 100,
            "equivalence_status": "pass",
            "flags": list(flags or []),
            "disqualified_reasons": [],
            "measured_valid": True,
            "valid_for_ranking": not exclude,
            "hashes": {"external_inputs": []},
            "rank": None,
            "vs_gordon_native": None,
        }

    def test_startup_dominated_primary_unranks_whole_group_and_coverage(self) -> None:
        g = {
            "suite": "threeway", "case": "sort", "track": "track2_stdlib", "kind": "unmodified", "variant_id": "",
            "entries": [
                self._mk_entry("gordon-native", 3.0, is_gordon=True, is_gordon_native=True, backend="native", flags=["VERY_SHORT_TASK_LT_10MS"]),
                self._mk_entry("blood", 25.0),
                self._mk_entry("grace", 30.0),
            ],
        }
        finalize_group_comparisons(g, tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        self.assertTrue(g["startup_dominated_unranked"])
        for e in g["entries"]:
            self.assertIsNone(e["rank"])
        secs = build_section_summaries([g], tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        s = secs["threeway:track2_stdlib"]
        self.assertEqual(s["primary_leaderboard"], [])
        self.assertEqual(s["coverage"]["blood"]["ranked_unmodified"], 0)
        self.assertEqual(s["coverage"]["blood"]["startup_unranked_unmodified"], 1)
        self.assertIn("startup-unranked", s["coverage"]["blood"]["coverage_label"])

    def test_internal_gordon_backend_compare_decoupled_from_external_allocator_unranking(self) -> None:
        g = {
            "suite": "blood-clbg", "case": "binary-trees", "track": None, "kind": "unmodified", "variant_id": "",
            "entries": [
                self._mk_entry("gordon-native", 20.0, is_gordon=True, is_gordon_native=True, backend="native", work_class="allocator_model_mismatch", exclude=True),
                self._mk_entry("gordon-llvm", 25.0, role="auxiliary", is_gordon=True, backend="llvm", work_class="allocator_model_mismatch", exclude=True),
                self._mk_entry("gordon-c", 30.0, role="auxiliary", is_gordon=True, backend="c", work_class="allocator_model_mismatch", exclude=True),
                self._mk_entry("blood", 40.0),
            ],
        }
        finalize_group_comparisons(g, tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        by_pid = {e["participant"]["participant_id"]: e for e in g["entries"]}
        self.assertIsNone(by_pid["gordon-native"]["rank"])
        self.assertEqual(by_pid["blood"]["rank"]["rank_label"], "— (solo primary)")

        secs = build_section_summaries([g], tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        gb = secs["blood-clbg:clbg"]["gordon_backends"][0]["backends"]
        self.assertAlmostEqual(gb["llvm"]["vs_gordon_native"]["ratio"], 1.25, places=3)
        self.assertEqual(gb["llvm"]["vs_gordon_native"]["verdict"], "slower")
        self.assertAlmostEqual(gb["c"]["vs_gordon_native"]["ratio"], 1.50, places=3)


class RunnerAndRecomputeTests(unittest.TestCase):
    def test_formal_guards_c_probe_enforcement_and_portable_equivalence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            exe = _make_script(base / "bin", f"#!{sys.executable}\nprint('131434424')\n")
            entry_ichor_hist = {
                "suite": "threeway", "case": "collatz", "language": "ichor-v0.1.0-llvm",
                "argv": [str(exe)], "cwd": str(base), "env": {}, "stdin": None,
                "source": str(exe), "revision": "2e211e14", "flags": "build --release",
                "expected_stdout": "131434424\n",
                "notes": "v0.1.0 emits scalar LLVM IR (note: newer v0.20.0 uses MOP_CTZ64).",
            }
            entry_blood = {
                "suite": "threeway", "case": "collatz", "language": "blood",
                "argv": [str(exe)], "cwd": str(base), "env": {}, "stdin": None,
                "source": str(exe), "revision": "ea998302", "flags": "blood build --release",
                "expected_stdout": "131434424\n", "track": "track1_pure_codegen",
            }
            entry_gordon = {
                "suite": "threeway", "case": "collatz", "language": "gordon-native",
                "argv": [str(exe)], "cwd": str(base), "env": {}, "stdin": None,
                "source": str(exe), "revision": "rev-gordon", "flags": "native",
                "expected_stdout": "131434424\n",
            }
            f1, f2, f3 = base / "a.json", base / "b.json", base / "c.json"
            f1.write_text(json.dumps([entry_ichor_hist]))
            f2.write_text(json.dumps([entry_blood]))
            f3.write_text(json.dumps([entry_gordon]))
            p_up, p_gd = base / "upstream.json", base / "gordon.json"
            p_up.write_text(json.dumps([entry_blood, entry_ichor_hist]))
            p_gd.write_text(json.dumps([entry_gordon]))

            v_split = load_and_validate([f1, f2, f3], check_files=True, require_oracle=True)
            v_port = load_and_validate([p_gd, p_up], check_files=True, require_oracle=True)
            self.assertTrue(v_split.ok and v_port.ok)
            sig = lambda res: sorted(
                (e.entry_key, e.track, e.participant.role, e.work_class, e.work_tag, e.exclude_from_ranking)
                for e in res.entries
            )
            self.assertEqual(sig(v_split), sig(v_port))
            ih = next(e for e in v_port.entries if e.participant.participant_id == "ichor-v0.1.0-llvm")
            self.assertEqual(ih.work_class, "standard")
            self.assertEqual(ih.participant.role, "historical")

            # CLI validate with single --cases accepting two manifests
            self.assertEqual(cli_main(["validate", "--require-oracle", "--cases", str(p_gd), str(p_up)]), 0)

            no_oracle = dict(entry_gordon, expected_stdout=None)
            fn = base / "no_oracle.json"
            fn.write_text(json.dumps([no_oracle]))
            self.assertFalse(load_and_validate([fn], check_files=True, require_oracle=True).ok)

            san = PathSanitizer(isolated_home=base, isolated_tmp=base, extra_replacements=[(str(base), "<t>")])
            with self.assertRaises(RuntimeError):
                execute_suite(v_port.entries, base / "o1", RunConfig(mode="formal", cpu=0, warmups=2, runs=11, adaptive_runs=True), san)
            with self.assertRaises(RuntimeError):
                execute_suite(v_port.entries, base / "o2", RunConfig(mode="formal", cpu=0, warmups=2, runs=3), san)
            with self.assertRaises(RuntimeError):
                execute_suite(v_port.entries, base / "o3", RunConfig(mode="formal", cpu=0, warmups=2, runs=11, use_c_probe=False), san)
            with mock.patch("upstream_bench.runner.ensure_exec_probe", return_value=(None, {"rss_method": "python_wait4_floor_caveat"})):
                with self.assertRaises(RuntimeError):
                    execute_suite(v_port.entries, base / "o4", RunConfig(mode="formal", cpu=0, warmups=2, runs=11, use_c_probe=True), san)
            rc = cli_main(["run", "--mode", "formal", "--no-c-probe", "--cases", str(p_gd), "--output-dir", str(base / "o5")])
            self.assertEqual(rc, 2)

    def test_failure_abort_nonfirst_stderr_exit0_stderr_and_recompute_verify(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            out_dir, iso_h, iso_t = base / "out", base / "h", base / "t"
            iso_h.mkdir()
            iso_t.mkdir()

            self.assertTrue(_preview_bytes(b"\xff\xfe\xfd" * 20).startswith("[binary "))

            e_ok = _make_script(base / "ok", f"#!{sys.executable}\nimport time; time.sleep(0.020); print('529663518')\n")
            e_warn = _make_script(
                base / "warn",
                f"#!{sys.executable}\nimport sys, time; time.sleep(0.025)\n"
                "sys.stderr.write('PRIVATE_WARN_TOKEN_12345 on /home/example/x\\n'); print('529663518')\n",
            )
            ctr = base / "fail_ctr.txt"
            e_flaky = _make_script(
                base / "flaky",
                f"#!{sys.executable}\nfrom pathlib import Path; import sys, time\n"
                f"p = Path({str(ctr)!r}); n = int(p.read_text()) if p.exists() else 0; p.write_text(str(n + 1))\n"
                "if n >= 2:\n"
                "    sys.stderr.write('PRIVATE_CRASH_MSG_99999 in /tmp/secret_dump\\n'); sys.exit(7)\n"
                "time.sleep(0.022); print('529663518')\n",
            )
            e_to = _make_script(base / "to", f"#!{sys.executable}\nimport time; time.sleep(5)\n")

            cases = [
                {"suite": "threeway", "case": "sort", "language": "gordon-native", "argv": [str(e_ok)], "cwd": str(base), "env": {}, "stdin": None, "source": str(e_ok), "revision": "r1", "flags": "f", "expected_stdout": "529663518\n"},
                {"suite": "threeway", "case": "sort", "language": "blood", "argv": [str(e_warn)], "cwd": str(base), "env": {}, "stdin": None, "source": str(e_warn), "revision": "r1", "flags": "f", "expected_stdout": "529663518\n"},
                {"suite": "threeway", "case": "sort", "language": "grace", "argv": [str(e_flaky)], "cwd": str(base), "env": {}, "stdin": None, "source": str(e_flaky), "revision": "r1", "flags": "f", "expected_stdout": "529663518\n"},
                {"suite": "threeway", "case": "sort", "language": "ichor", "argv": [str(e_to)], "cwd": str(base), "env": {}, "stdin": None, "source": str(e_to), "revision": "r1", "flags": "f", "expected_stdout": "529663518\n", "timeout_sec": 0.08},
            ]
            mp = base / "cases.json"
            mp.write_text(json.dumps(cases))
            val = load_and_validate([mp], check_files=True, require_oracle=True)
            self.assertTrue(val.ok, val.errors)
            san = PathSanitizer(isolated_home=iso_h, isolated_tmp=iso_t, extra_replacements=[(str(base), "<td_root>")])
            rep = execute_suite(val.entries, out_dir, RunConfig(mode="smoke", warmups=1, runs=3, startup_probe_runs=3, isolated_home=iso_h, isolated_tmp=iso_t), san)

            entries = {e["participant"]["participant_id"]: e for e in rep["groups"][0]["entries"]}
            self.assertIn("NONEMPTY_STDERR", entries["blood"]["flags"])
            self.assertIn("EXIT_0_WITH_STDERR", entries["blood"]["flags"])
            self.assertTrue(all(r["stderr_bytes"] > 0 for r in entries["blood"]["runs"]))

            self.assertEqual(len(entries["grace"]["runs"]), 2)
            self.assertIsNone(entries["grace"]["median_ms"])
            self.assertEqual(entries["grace"]["raw_wall_ns"], [])
            self.assertFalse(entries["grace"]["measured_valid"])
            self.assertIn("NONEMPTY_STDERR", entries["grace"]["flags"])
            self.assertTrue((out_dir / entries["grace"]["output_archive"] / "run_1.diff.stderr").is_file())

            self.assertEqual(len(entries["ichor"]["runs"]), 0)
            self.assertIsNone(entries["ichor"]["median_ms"])
            self.assertFalse(entries["ichor"]["measured_valid"])

            jtxt, md, ht = json.dumps(rep, indent=2), render_markdown(rep), render_html(rep)
            for pub in (jtxt, md, ht):
                self.assertNotIn("PRIVATE_WARN_TOKEN_12345", pub)
                self.assertNotIn("PRIVATE_CRASH_MSG_99999", pub)
                self.assertEqual(san.scan_leaks(pub), [])

            # Verify neutral published-style filenames (e.g. linux-x86_64-run1.json)
            res_p, md_p, ht_p = out_dir / "linux-x86_64-run1.json", out_dir / "report.md", out_dir / "report.html"
            res_p.write_text(jtxt + "\n", encoding="utf-8")
            md_p.write_text(md, encoding="utf-8")
            ht_p.write_text(ht, encoding="utf-8")
            _, diffs = recompute_report(rep)
            self.assertEqual(diffs, [])
            self.assertEqual(cli_main(["verify-results", "--input", str(res_p), "--md", str(md_p), "--html", str(ht_p)]), 0)

            tampered = copy.deepcopy(rep)
            tampered["groups"][0]["entries"][0]["median_ms"] = 9999.0
            tamp_p = out_dir / "tampered.json"
            tamp_p.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
            self.assertEqual(cli_main(["verify-results", "--input", str(tamp_p)]), 1)
            self.assertEqual(cli_main(["report", "--input", str(tamp_p), "--md", str(out_dir / "t.md")]), 1)
            fixed_p = out_dir / "fixed.json"
            self.assertEqual(cli_main(["report", "--input", str(tamp_p), "--allow-drift", "--json-out", str(fixed_p), "--md", str(out_dir / "t.md")]), 0)
            fixed_obj = json.loads(fixed_p.read_text(encoding="utf-8"))
            self.assertAlmostEqual(
                fixed_obj["groups"][0]["entries"][0]["median_ms"],
                rep["groups"][0]["entries"][0]["median_ms"],
                places=5,
            )

            tamp_raw = copy.deepcopy(rep)
            for r in tamp_raw["groups"][0]["entries"][0]["runs"]:
                r["wall_ns"] = 3_000_000
            recomp_raw, raw_diffs = recompute_report(tamp_raw)
            self.assertTrue(len(raw_diffs) > 0)
            self.assertTrue(recomp_raw["groups"][0]["startup_dominated_unranked"])
            self.assertIn("VERY_SHORT_TASK_LT_10MS", recomp_raw["groups"][0]["entries"][0]["flags"])
            self.assertIsNone(recomp_raw["groups"][0]["entries"][1]["rank"])

            bad_md = out_dir / "bad.md"
            bad_md.write_text(md + "\nTAMPERED\n", encoding="utf-8")
            self.assertEqual(cli_main(["verify-results", "--input", str(res_p), "--md", str(bad_md)]), 1)


if __name__ == "__main__":
    unittest.main()
