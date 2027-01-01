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

from upstream_bench.aggregate import _same_work_comparable, build_section_summaries, finalize_group_comparisons
from upstream_bench.cli import main as cli_main
from upstream_bench.disclosures import (
    DISCLOSURE_PROFILE_V1_LEGACY,
    DISCLOSURE_PROFILE_V2_CURRENT,
    detect_disclosure_profile_for_report,
    get_case_policy,
    lookup_disclosure,
)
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
        self.assertEqual(lookup_disclosure("threeway", "tail_lcg", "ichor-v0.1.0-llvm:no_alg_opt").work_class, "representation_optimized")
        self.assertEqual(lookup_disclosure("threeway", "tail_lcg", "ichor-v0.1.0-llvm:no_alg_opt").short_tag, "TAILREC_16STEP_COALESCE")
        self.assertEqual(lookup_disclosure("threeway", "sort", "grace").short_tag, "STD:msb_radix_sort")
        self.assertEqual(lookup_disclosure("threeway", "sort", "grace-0.2.17").short_tag, "STD:msd_lsd_radix")
        self.assertEqual(lookup_disclosure("threeway", "sort", "blood").short_tag, "STD:msd_radix_sort")
        self.assertEqual(lookup_disclosure("threeway", "crc32c", "blood").short_tag, "SW:STD_CRC32C_4WAY_SB8")
        self.assertEqual(lookup_disclosure("threeway", "crc32c", "grace").short_tag, "HW:VPCLMUL_OR_SSE42")
        self.assertEqual(lookup_disclosure("threeway", "crc32c", "ichor").short_tag, "HW:VPCLMUL_OR_SSE42")
        self.assertIn("optional AVX-512 VPCLMULQDQ", lookup_disclosure("threeway", "crc32c", "grace").summary)
        self.assertEqual(lookup_disclosure("threeway", "base64", "grace").short_tag, "HW:SIMD_VBMI_OR_AVX2")
        self.assertEqual(lookup_disclosure("threeway", "base64", "ichor").short_tag, "HW:SIMD_VBMI_OR_AVX2")
        self.assertEqual(lookup_disclosure("threeway", "base64", "grace-0.2.17").short_tag, "HW:AVX2_SIMD_BASE64")
        # Version-neutral Clang disclosures (no hardcoded host Debian clang 19.1.7)
        for c_case, c_pid, exp_tag in (
            ("nbody", "clang", "CLANG_O3_V3_FMA"),
            ("nbody", "clang:nofma", "CLANG_O3_V3_0FMA"),
            ("spectral-norm", "clang", "CLANG_O3_V3_FMA"),
            ("spectral-norm", "clang:nofma", "CLANG_O3_V3_0FMA"),
            ("mandelbrot", "clang", "CLANG_O3_V3_0FMA"),
        ):
            cd = lookup_disclosure("blood-clbg", c_case, c_pid)
            self.assertEqual(cd.short_tag, exp_tag)
            self.assertNotIn("19.1.7", cd.summary)
            self.assertNotIn("Debian clang", cd.summary)
            self.assertIn("compiler_version", cd.summary)
        # Current v2 Gordon disclosures vs historical v1 ab93eb57 disclosures
        self.assertEqual(lookup_disclosure("threeway", "mapint", "gordon-native", profile=DISCLOSURE_PROFILE_V1_LEGACY).short_tag, "STD:IntMap(cap=1M,fixed)")
        self.assertEqual(lookup_disclosure("threeway", "mapint", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).short_tag, "STD:HashMap(Swiss,cap=1M)")
        self.assertEqual(lookup_disclosure("threeway", "crc32c", "gordon-native", profile=DISCLOSURE_PROFILE_V1_LEGACY).hw_tier, "software")
        self.assertEqual(lookup_disclosure("threeway", "crc32c", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).hw_tier, "hardware")
        self.assertEqual(lookup_disclosure("threeway", "crc32c", "gordon-llvm", profile=DISCLOSURE_PROFILE_V2_CURRENT).hw_tier, "software")
        self.assertEqual(lookup_disclosure("threeway", "sha256", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).hw_tier, "hardware")
        self.assertEqual(lookup_disclosure("threeway", "base64", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).hw_tier, "hardware")
        self.assertEqual(lookup_disclosure("threeway", "collatz", "gordon-native", profile=DISCLOSURE_PROFILE_V1_LEGACY).work_class, "standard")
        self.assertEqual(lookup_disclosure("threeway", "collatz", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).work_class, "compiler_rewritten")
        self.assertEqual(lookup_disclosure("threeway", "vec_sum", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).work_class, "compiler_rewritten")
        self.assertEqual(lookup_disclosure("threeway", "tail_lcg", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).work_class, "compiler_rewritten")
        self.assertEqual(lookup_disclosure("threeway-control", "quicksort_2m_ichor_rec", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).work_class, "compiler_rewritten")
        self.assertEqual(lookup_disclosure("threeway-control", "tail_lcg_iter", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).work_class, "compiler_rewritten")
        self.assertEqual(lookup_disclosure("threeway", "heap", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).work_class, "algo_discrepancy")
        self.assertEqual(lookup_disclosure("threeway", "mapint", "grace").short_tag, "STD:SwissTable(cap=1M)")
        self.assertEqual(lookup_disclosure("threeway", "mapint", "blood").short_tag, "STD:Map(cap=1M)")
        self.assertIn("1,000,000", get_case_policy("threeway", "mapint").policy_note)
        self.assertNotIn("N=16", get_case_policy("blood-clbg", "binary-trees-arena").policy_note)
        self.assertEqual(lookup_disclosure("blood-clbg", "binary-trees-arena", "gordon-native", profile=DISCLOSURE_PROFILE_V1_LEGACY).short_tag, "FLAT_ARENA_8B")
        self.assertEqual(lookup_disclosure("blood-clbg", "binary-trees-arena", "gordon-native", profile=DISCLOSURE_PROFILE_V2_CURRENT).short_tag, "FLAT_ARENA_8B_16M_RETAIN")
        self.assertEqual(lookup_disclosure("blood-clbg", "binary-trees-arena", "gordon-llvm", profile=DISCLOSURE_PROFILE_V1_LEGACY).short_tag, "FLAT_ARENA_8B")
        # Historical run1/run2 archives auto-detect v1 legacy profile and stay 0-diff / 0-changed-comparisons on refresh
        for archive in ("linux-x86_64-run1.json", "linux-x86_64-run2.json"):
            apath = Path(__file__).resolve().parent / "results" / archive
            if apath.is_file():
                rep = json.loads(apath.read_text(encoding="utf-8"))
                self.assertEqual(detect_disclosure_profile_for_report(rep), DISCLOSURE_PROFILE_V1_LEGACY)
                fresh, diffs = recompute_report(rep, refresh_disclosures=False)
                self.assertEqual(diffs, [])
                fresh_ref, diffs_ref = recompute_report(rep, refresh_disclosures=True)
                self.assertEqual(diffs_ref, [])
                errata = fresh_ref.get("errata_display") or {}
                self.assertEqual(errata.get("recomputed_comparisons", 0), 0)
        self.assertEqual(lookup_disclosure("threeway", "tail_lcg", "blood").work_class, "representation_optimized")
        self.assertEqual(lookup_disclosure("threeway", "tail_lcg", "blood:overflow_wrap").work_class, "representation_optimized")
        # Coalesced blood/blood:overflow_wrap tail_lcg must never compare as same-work even >10ms!
        self.assertFalse(_same_work_comparable({"work_class": "representation_optimized", "flags": []}, {"work_class": "standard", "flags": []}))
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
            "raw_wall_ns": [ns, ns, ns, ns, ns],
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

        # Report summary clearly distinguishes actively ranked vs solo/unranked binary-trees!
        g_mb = {
            "suite": "blood-clbg", "case": "mandelbrot", "track": "clbg", "kind": "unmodified", "variant_id": "",
            "warmups": 2, "runs": 11, "equivalence": {"oracle_sha256": "abc"},
            "entries": [
                self._mk_entry("gordon-native", 100.0, is_gordon=True, is_gordon_native=True, backend="native"),
                self._mk_entry("blood", 50.0),
            ],
        }
        g["warmups"] = 2
        g["runs"] = 11
        g["equivalence"] = {"oracle_sha256": "def"}
        finalize_group_comparisons(g_mb, tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        secs2 = build_section_summaries([g_mb, g], tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        mini_rep = {
            "mode": "formal", "is_formal": True, "machine": {}, "protocol": {},
            "startup_overhead_probe": {}, "sections": secs2, "groups": [g_mb, g],
        }
        md_s = render_markdown(mini_rep)
        ht_s = render_html(mini_rep)
        self.assertIn("actively ranked: **1** [`mandelbrot`]; unranked/solo-primary: **1** [`binary-trees`]", md_s)
        self.assertIn("actively ranked: 1, unranked/solo: 1", ht_s)
        self.assertIn("Med Peak RSS (MiB)", md_s)
        self.assertIn("Med Peak RSS (MiB)", ht_s)

    def test_noisy_leaderboard_uncertain_third_not_rank1_and_partial_subset_split(self) -> None:
        # 1) Track 2: clean sort + noisy mapint (grace 39ms clean, ichor 46ms IQR 25% -> ~2, blood 57ms -> ~3, gordon 133ms -> 4)
        g_sort = {
            "suite": "threeway", "case": "sort", "track": "track2_stdlib", "kind": "unmodified", "variant_id": "",
            "warmups": 2, "runs": 11, "equivalence": {"oracle_sha256": "aaa"},
            "entries": [
                self._mk_entry("gordon-native", 88.0, is_gordon=True, is_gordon_native=True, backend="native"),
                self._mk_entry("ichor", 24.0),
                self._mk_entry("grace", 27.0),
                self._mk_entry("blood", 38.0),
            ],
        }
        ichor_noisy = self._mk_entry("ichor", 46.0)
        ichor_noisy["raw_wall_ns"] = [35_000_000, 36_000_000, 40_000_000, 46_000_000, 50_000_000, 52_000_000, 55_000_000]
        ichor_noisy["stats"] = summarize_ns(ichor_noisy["raw_wall_ns"])
        g_map = {
            "suite": "threeway", "case": "mapint", "track": "track2_stdlib", "kind": "unmodified", "variant_id": "",
            "warmups": 2, "runs": 11, "equivalence": {"oracle_sha256": "bbb"},
            "entries": [
                self._mk_entry("gordon-native", 133.0, is_gordon=True, is_gordon_native=True, backend="native"),
                self._mk_entry("grace", 39.0),
                ichor_noisy,
                self._mk_entry("blood", 57.0),
            ],
        }
        for g in (g_sort, g_map):
            finalize_group_comparisons(g, tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        secs_t2 = build_section_summaries([g_sort, g_map], tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        rep_t2 = {
            "mode": "formal", "is_formal": True, "machine": {}, "protocol": {},
            "startup_overhead_probe": {}, "sections": secs_t2, "groups": [g_sort, g_map],
        }
        md_t2 = render_markdown(rep_t2)
        ht_t2 = render_html(rep_t2)
        # Uncertain #3 (blood) MUST NOT appear under a '#1 (Sole/Tied/Uncertain)' column!
        self.assertNotIn("#1 (Sole/Tied/Uncertain)", md_t2)
        self.assertIn("| Case #1 (Sole/Tied) | Uncertain Cases |", md_t2)
        self.assertIn("Observed Intersection Geomean (Unranked — Underlying High-Noise Uncertainty)", md_t2)
        self.assertIn("| obs (noisy) | `blood` |", md_t2)
        self.assertIn("| 0 / 0 | 1 |", md_t2)
        self.assertIn("High-Noise Uncertainty:", md_t2)
        self.assertIn("obs (auto: 1)", md_t2)
        # Noisy mapint must NOT grant grace a sole #1 in the leaderboard or a #1 badge in per-case SVG!
        self.assertIn("| obs (noisy) | `grace` | 0.1.0 | 2/2 ranked | 32.45 | 0.30x | 0 / 0 | 0 |", md_t2)
        self.assertIn("| obs (noisy) | `ichor` | 0.1.0 | 2/2 ranked | 33.23 | 0.31x | 1 / 0 | 1 |", md_t2)
        self.assertIn("Observed Intersection Geomean Ratio (Unranked: High-Noise Uncertainty)", ht_t2)
        self.assertIn("<th class='num'>Case #1 (Sole/Tied)</th><th class='num'>Uncertain Cases</th>", ht_t2)
        self.assertIn("obs (auto: ~3 (uncertain))", ht_t2)
        self.assertNotIn("<strong>obs (auto: 1)</strong>", ht_t2)
        self.assertIn("<td>obs (auto: 1)</td>", ht_t2)
        # Per-case SVG bars: noisy mapint must show obs (noisy) (NEVER #1 or #~2/#~3/#4), while clean sort keeps #1!
        self.assertNotIn("39.00 ms · #1", ht_t2)
        self.assertNotIn("46.00 ms · #~2", ht_t2)
        self.assertNotIn("57.00 ms · #~3", ht_t2)
        self.assertNotIn("133.0 ms · #4", ht_t2)
        self.assertIn("39.00 ms · obs (noisy)", ht_t2)
        self.assertIn("46.00 ms · obs (noisy)", ht_t2)
        self.assertIn("57.00 ms · obs (noisy)", ht_t2)
        self.assertIn("133.0 ms · obs (noisy)", ht_t2)
        self.assertIn("24.00 ms · #1", ht_t2)

        # 2) CLBG: 4-case full denominator vs 2/4 partial-subset diagnostic (clang:nofma MUST NOT share geomean table with 4/4 clang!)
        clbg_groups = []
        for cname, g_ms, cl_ms, nf_ms in (
            ("nbody", 1340.0, 230.0, 355.0),
            ("spectral-norm", 3016.0, 316.0, 317.0),
            ("fannkuch-redux", 290.0, 243.0, None),
            ("mandelbrot", 3856.0, 1029.0, None),
        ):
            es = [
                self._mk_entry("gordon-native", g_ms, is_gordon=True, is_gordon_native=True, backend="native"),
                self._mk_entry("blood", cl_ms + 2.0),
                self._mk_entry("clang", cl_ms, role="reference"),
            ]
            if nf_ms is not None:
                es.append(self._mk_entry("clang:nofma", nf_ms, role="diagnostic"))
            cg = {
                "suite": "blood-clbg", "case": cname, "track": "clbg", "kind": "unmodified", "variant_id": "",
                "warmups": 2, "runs": 11, "equivalence": {"oracle_sha256": "ccc"}, "entries": es,
            }
            finalize_group_comparisons(cg, tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
            clbg_groups.append(cg)
        secs_clbg = build_section_summaries(clbg_groups, tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
        rep_clbg = {
            "mode": "formal", "is_formal": True, "machine": {}, "protocol": {},
            "startup_overhead_probe": {}, "sections": secs_clbg, "groups": clbg_groups,
        }
        md_clbg = render_markdown(rep_clbg)
        # Full 4/4 clang appears in full-denominator table; 2/4 clang:nofma split out without cross-denominator geomean ratio!
        self.assertIn("4/4 | 0 | 0 | 0 | 4 | 0.25x", md_clbg)
        self.assertIn("Partial-Subset Diagnostics (Excluded from Full-Denominator Geomean Summary", md_clbg)
        self.assertIn("2/4 (`nbody, spectral-norm`)", md_clbg)
        self.assertNotIn("0.17x", md_clbg)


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

            # Curated disclosures.py work_class must take precedence over generic flag inference (blood:overflow_wrap on tail_lcg)
            # AND duplicate entries in manifests must be cleanly rejected!
            tl_wrap = {
                "suite": "threeway", "case": "tail_lcg", "language": "blood", "variant": "overflow_wrap",
                "argv": [str(exe)], "cwd": str(base), "env": {}, "stdin": None,
                "source": str(exe), "revision": "ea998302", "flags": "blood build --release --overflow=wrap",
                "expected_stdout": "131434424\n",
            }
            p_tl = base / "tl.json"
            p_tl.write_text(json.dumps([tl_wrap]))
            v_tl = load_and_validate([p_tl], check_files=True, require_oracle=True)
            self.assertTrue(v_tl.ok, v_tl.errors)
            self.assertEqual(v_tl.entries[0].work_class, "representation_optimized")
            self.assertEqual(v_tl.entries[0].work_tag, "ITER+10STEP_COALESCE")

            p_dup = base / "dup.json"
            p_dup.write_text(json.dumps([entry_gordon, entry_gordon]))
            v_dup = load_and_validate([p_dup], check_files=True, require_oracle=True)
            self.assertFalse(v_dup.ok)
            self.assertTrue(any("duplicate" in err.lower() for err in v_dup.errors))

            # CLI validate & run with BOTH single --cases A B AND repeated --cases A --cases B!
            v_single = base / "v_single.json"
            v_repeat = base / "v_repeat.json"
            self.assertEqual(cli_main(["validate", "--require-oracle", "--cases", str(p_gd), str(p_up), "--json-out", str(v_single)]), 0)
            self.assertEqual(cli_main(["validate", "--require-oracle", "--cases", str(p_gd), "--cases", str(p_up), "--json-out", str(v_repeat)]), 0)
            self.assertEqual(json.loads(v_single.read_text())["entries"], 3)
            self.assertEqual(json.loads(v_repeat.read_text())["entries"], 3)

            # Real smoke run with repeated --cases A --cases B must execute ALL 3 participants (never drop p_gd!)
            rep_out = base / "repeat_run"
            self.assertEqual(
                cli_main([
                    "run", "--mode", "smoke", "--warmups", "1", "--runs", "2", "--startup-probe-runs", "2",
                    "--cases", str(p_gd), "--cases", str(p_up), "--output-dir", str(rep_out),
                ]),
                0,
            )
            rep_data = json.loads((rep_out / "results.json").read_text(encoding="utf-8"))
            ran_pids = {e["participant"]["participant_id"] for g in rep_data["groups"] for e in g["entries"]}
            self.assertEqual(ran_pids, {"gordon-native", "blood", "ichor-v0.1.0-llvm"})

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

            # Strict historical verify-results vs errata display report separation!
            hist = copy.deepcopy(rep)
            hist["runner_sha256"]["disclosures.py"] = "0" * 64
            hist["groups"][0]["entries"][2]["work_tag"] = "STD:block_pdqsort"
            hist["groups"][0]["entries"][2]["work_note"] = "Stale old label."
            hist_p = out_dir / "historical_run1.json"
            hist_bytes = (json.dumps(hist, indent=2) + "\n").encode("utf-8")
            hist_p.write_bytes(hist_bytes)
            # Raw-sample verify passes (0 numeric/rank diffs), while --require-runner-match catches hash mismatch!
            self.assertEqual(cli_main(["verify-results", "--input", str(hist_p)]), 0)
            self.assertEqual(cli_main(["verify-results", "--input", str(hist_p), "--require-runner-match"]), 1)
            # Default report refreshes errata labels for display without touching historical_run1.json on disk!
            err_md = out_dir / "errata.md"
            err_ht = out_dir / "errata.html"
            self.assertEqual(cli_main(["report", "--input", str(hist_p), "--md", str(err_md), "--html", str(err_ht)]), 0)
            self.assertEqual(hist_p.read_bytes(), hist_bytes)
            self.assertIn("STD:msb_radix_sort", err_md.read_text(encoding="utf-8"))
            self.assertIn("Errata Display Note", err_md.read_text(encoding="utf-8"))
            self.assertIn("Errata Display Note", err_ht.read_text(encoding="utf-8"))
            # Symmetric verify-results contract: errata render verified ONLY with --refresh-disclosures!
            self.assertEqual(cli_main(["verify-results", "--input", str(hist_p), "--md", str(err_md), "--html", str(err_ht)]), 1)
            self.assertEqual(
                cli_main(["verify-results", "--input", str(hist_p), "--refresh-disclosures", "--md", str(err_md), "--html", str(err_ht)]),
                0,
            )
            # --preserve-stored-labels preserves historical labels without errata banner and verifies cleanly without --refresh-disclosures
            pres_md = out_dir / "preserved.md"
            pres_ht = out_dir / "preserved.html"
            self.assertEqual(
                cli_main(["report", "--input", str(hist_p), "--preserve-stored-labels", "--md", str(pres_md), "--html", str(pres_ht)]),
                0,
            )
            self.assertIn("STD:block_pdqsort", pres_md.read_text(encoding="utf-8"))
            self.assertNotIn("Errata Display Note", pres_md.read_text(encoding="utf-8"))
            self.assertEqual(cli_main(["verify-results", "--input", str(hist_p), "--md", str(pres_md), "--html", str(pres_ht)]), 0)
            self.assertEqual(
                cli_main(["verify-results", "--input", str(hist_p), "--refresh-disclosures", "--md", str(pres_md), "--html", str(pres_ht)]),
                1,
            )

    def test_fresh_tail_lcg_no_false_errata_and_historical_json_out_self_consistent(self) -> None:
        """End-to-end regression for Blocker-1, Blocker-2, and manifest detail preservation."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            out_dir, iso_h, iso_t = base / "out", base / "h", base / "t"
            iso_h.mkdir()
            iso_t.mkdir()

            s_30 = _make_script(base / "s30", f"#!{sys.executable}\nimport time; time.sleep(0.030); print('1042931114')\n")
            s_15 = _make_script(base / "s15", f"#!{sys.executable}\nimport time; time.sleep(0.015); print('1042931114')\n")
            s_20 = _make_script(base / "s20", f"#!{sys.executable}\nimport time; time.sleep(0.020); print('ok')\n")

            detailed_ur = (
                "REGION_BULK_RECLAIM_VS_PER_NODE_FREE: Gordon performs 2^(d+1)-1 per-node enum allocations "
                "per tree but reclaims temporary trees via O(1) region reset."
            )
            custom_collatz_note = "Default --release opt_parity_shift_loop collapses trailing /2 runs via tzcnt+shrx."
            accurate_v010_note = "Disables try_cg_affine_tailrec O(log N) rewrite, but Clang/LLVM -O3 coalesces 16 affine LCG steps/iter (3.125M iters)."

            # 1) Fresh manifest with BOTH prepare.py-fixed entries AND a stale manifest entry override check.
            cases = [
                {
                    "suite": "threeway", "case": "tail_lcg", "language": "gordon-native",
                    "argv": [str(s_30)], "cwd": str(base), "env": {}, "stdin": None,
                    "source": str(s_30), "revision": "r1", "flags": "f", "expected_stdout": "1042931114\n",
                },
                {
                    "suite": "threeway", "case": "tail_lcg", "language": "blood",
                    "argv": [str(s_15)], "cwd": str(base), "env": {}, "stdin": None,
                    "source": str(s_15), "revision": "r1", "flags": "blood --release", "expected_stdout": "1042931114\n",
                },
                {
                    "suite": "threeway", "case": "tail_lcg", "language": "blood",
                    "role": "diagnostic", "variant": "overflow_wrap", "is_primary": False,
                    "argv": [str(s_15)], "cwd": str(base), "env": {}, "stdin": None,
                    "source": str(s_15), "revision": "r1", "flags": "blood --release wrap", "expected_stdout": "1042931114\n",
                },
                {
                    "suite": "threeway", "case": "tail_lcg", "language": "ichor-v0.1.0-llvm",
                    "role": "diagnostic", "variant": "no_alg_opt", "is_primary": False,
                    "work_class": "representation_optimized", "work_note": accurate_v010_note,
                    "argv": [str(s_15)], "cwd": str(base), "env": {}, "stdin": None,
                    "source": str(s_15), "revision": "r1", "flags": "build --release --no-alg-opt", "expected_stdout": "1042931114\n",
                },
                {
                    "suite": "threeway", "case": "collatz", "language": "grace",
                    "work_class": "compiler_rewritten", "work_note": custom_collatz_note,
                    "argv": [str(s_20)], "cwd": str(base), "env": {}, "stdin": None,
                    "source": str(s_20), "revision": "r1", "flags": "grace build --release", "expected_stdout": "ok\n",
                },
                {
                    "suite": "blood-clbg", "case": "binary-trees", "language": "gordon-native",
                    "work_class": "allocator_model_mismatch", "exclude_from_ranking": True,
                    "unranked_reason": detailed_ur,
                    "argv": [str(s_20)], "cwd": str(base), "env": {}, "stdin": None,
                    "source": str(s_20), "revision": "r1", "flags": "gordon", "expected_stdout": "ok\n",
                },
            ]
            mp = base / "cases.json"
            mp.write_text(json.dumps(cases), encoding="utf-8")

            # Also verify schema.py overrides stale explicit work_class + stale work_note from older manifests!
            stale_cases = copy.deepcopy(cases)
            stale_cases[3]["work_class"] = "same_actual_work"
            stale_cases[3]["work_note"] = "Disables try_cg_affine_tailrec O(log N) rewrite; executes 50M tail calls."
            stale_mp = base / "stale_cases.json"
            stale_mp.write_text(json.dumps(stale_cases), encoding="utf-8")
            stale_val = load_and_validate([stale_mp], check_files=True, require_oracle=True)
            self.assertTrue(stale_val.ok, stale_val.errors)
            stale_v010 = next(e for e in stale_val.entries if e.participant.participant_id == "ichor-v0.1.0-llvm:no_alg_opt")
            self.assertEqual(stale_v010.work_class, "representation_optimized")
            self.assertNotIn("executes 50M tail calls", stale_v010.work_note or "")
            self.assertIn("16 affine LCG steps", stale_v010.work_note or "")

            val = load_and_validate([mp], check_files=True, require_oracle=True)
            self.assertTrue(val.ok, val.errors)
            san = PathSanitizer(isolated_home=iso_h, isolated_tmp=iso_t, extra_replacements=[(str(base), "<td_root>")])
            rep = execute_suite(
                val.entries, out_dir,
                RunConfig(mode="smoke", warmups=1, runs=3, startup_probe_runs=3, isolated_home=iso_h, isolated_tmp=iso_t),
                san,
            )

            tl_group = next(g for g in rep["groups"] if g["case"] == "tail_lcg")
            tl_entries = {e["participant"]["participant_id"]: e for e in tl_group["entries"]}
            for pid in ("blood", "blood:overflow_wrap", "ichor-v0.1.0-llvm:no_alg_opt"):
                self.assertEqual(tl_entries[pid]["work_class"], "representation_optimized")
                self.assertIn("WORK:REPRESENTATION_OPTIMIZED", tl_entries[pid]["flags"])
                self.assertNotIn("WORK:SAME_ACTUAL_WORK", tl_entries[pid]["flags"])
                self.assertEqual(tl_entries[pid]["vs_gordon_native"]["verdict"], "suppressed_work_differs")

            # Immediate `report` on freshly collected JSON must trigger ZERO errata refreshes and preserve manifest notes!
            fresh_json = out_dir / "fresh_results.json"
            fresh_json.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
            fresh_md = out_dir / "fresh.md"
            fresh_ht = out_dir / "fresh.html"
            fresh_out_json = out_dir / "fresh_out.json"
            self.assertEqual(
                cli_main([
                    "report", "--input", str(fresh_json),
                    "--json-out", str(fresh_out_json), "--md", str(fresh_md), "--html", str(fresh_ht),
                ]),
                0,
            )
            fresh_recomp = json.loads(fresh_out_json.read_text(encoding="utf-8"))
            self.assertNotIn("errata_display", fresh_recomp)
            self.assertNotIn("Errata Display Note", fresh_md.read_text(encoding="utf-8"))
            self.assertNotIn("Errata Display Note", fresh_ht.read_text(encoding="utf-8"))
            bt_g = next(g for g in fresh_recomp["groups"] if g["case"] == "binary-trees")
            self.assertEqual(bt_g["entries"][0]["unranked_reason"], detailed_ur)
            col_g = next(g for g in fresh_recomp["groups"] if g["case"] == "collatz")
            self.assertEqual(col_g["entries"][0]["work_note"], custom_collatz_note)
            self.assertEqual(
                cli_main(["verify-results", "--input", str(fresh_json), "--md", str(fresh_md), "--html", str(fresh_ht), "--require-runner-match"]),
                0,
            )
            self.assertEqual(
                cli_main(["verify-results", "--input", str(fresh_json), "--refresh-disclosures", "--md", str(fresh_md), "--html", str(fresh_ht), "--require-runner-match"]),
                0,
            )

            # 2) Simulated historical >10 ms JSON (v1 legacy Gordon) with stale same_actual_work + stale faster verdict!
            hist = copy.deepcopy(rep)
            hist["disclosure_profile"] = DISCLOSURE_PROFILE_V1_LEGACY
            hist["runner_sha256"]["disclosures.py"] = "0" * 64
            h_tl = next(g for g in hist["groups"] if g["case"] == "tail_lcg")
            for e in h_tl["entries"]:
                pid = e["participant"]["participant_id"]
                if pid == "gordon-native":
                    e["work_class"] = "standard"
                    e["work_tag"] = "TAILREC_50M_STEPS"
                    e["work_note"] = "Direct self-tail recursion (O(1) stack backedge); executes all 50,000,000 individual LCG steps."
                    e["flags"] = [f for f in e["flags"] if not f.startswith("WORK:")]
                elif pid in ("blood:overflow_wrap", "ichor-v0.1.0-llvm:no_alg_opt"):
                    e["work_class"] = "same_actual_work"
                    e["flags"] = [("WORK:SAME_ACTUAL_WORK" if f.startswith("WORK:") else f) for f in e["flags"]]
                    if pid == "ichor-v0.1.0-llvm:no_alg_opt":
                        e["work_tag"] = "TAILREC_50M_STEPS"
                        e["work_note"] = "Ichor v0.1.0 --no-alg-opt diagnostic: literal 50,000,000 tail-call LCG steps."
                elif pid == "blood":
                    e["work_class"] = "algo_discrepancy"
                    e["flags"] = [("WORK:ALGO_DISCREPANCY" if f.startswith("WORK:") else f) for f in e["flags"]]
            for g in hist["groups"]:
                if g["case"] == "collatz":
                    for e in g["entries"]:
                        if e["participant"]["participant_id"] == "gordon-native":
                            e["work_class"] = "standard"
                            e["work_tag"] = "SCALAR_1STEP"
                            e["flags"] = [f for f in e["flags"] if not f.startswith("WORK:")]
                finalize_group_comparisons(
                    g, tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0,
                    disclosure_profile=DISCLOSURE_PROFILE_V1_LEGACY,
                )
            hist["sections"] = build_section_summaries(hist["groups"], tie_rel_pct=3.0, noise_iqr_mult=2.0, high_noise_iqr_pct=5.0)
            h_tl_map = {e["participant"]["participant_id"]: e for e in h_tl["entries"]}
            for pid in ("blood", "blood:overflow_wrap", "ichor-v0.1.0-llvm:no_alg_opt"):
                self.assertEqual(h_tl_map[pid]["vs_gordon_native"]["verdict"], "faster")

            hist_p = out_dir / "hist_gt10ms.json"
            hist_bytes = (json.dumps(hist, indent=2) + "\n").encode("utf-8")
            hist_p.write_bytes(hist_bytes)
            # Raw historical audit passes strictly before refresh
            self.assertEqual(cli_main(["verify-results", "--input", str(hist_p)]), 0)

            # Contradictory work_class vs WORK:* flag must fail verify-results
            bad_flag = copy.deepcopy(hist)
            bad_flag["groups"][0]["entries"][2]["work_class"] = "representation_optimized"
            bad_flag_p = out_dir / "bad_flag.json"
            bad_flag_p.write_text(json.dumps(bad_flag, indent=2) + "\n", encoding="utf-8")
            self.assertEqual(cli_main(["verify-results", "--input", str(bad_flag_p)]), 1)

            # Refresh via default `report --json-out`: must sync flags, recompute verdicts, preserve detailed notes, and pass verify-results!
            ref_json = out_dir / "refreshed.json"
            ref_md = out_dir / "refreshed.md"
            ref_ht = out_dir / "refreshed.html"
            self.assertEqual(
                cli_main(["report", "--input", str(hist_p), "--json-out", str(ref_json), "--md", str(ref_md), "--html", str(ref_ht)]),
                0,
            )
            self.assertEqual(hist_p.read_bytes(), hist_bytes)
            ref_obj = json.loads(ref_json.read_text(encoding="utf-8"))
            self.assertEqual(ref_obj["errata_display"]["recomputed_comparisons"], 3)
            r_tl = {e["participant"]["participant_id"]: e for e in next(g for g in ref_obj["groups"] if g["case"] == "tail_lcg")["entries"]}
            for pid in ("blood", "blood:overflow_wrap", "ichor-v0.1.0-llvm:no_alg_opt"):
                self.assertEqual(r_tl[pid]["work_class"], "representation_optimized")
                self.assertIn("WORK:REPRESENTATION_OPTIMIZED", r_tl[pid]["flags"])
                self.assertNotIn("WORK:SAME_ACTUAL_WORK", r_tl[pid]["flags"])
                self.assertNotIn("WORK:ALGO_DISCREPANCY", r_tl[pid]["flags"])
                self.assertEqual(r_tl[pid]["vs_gordon_native"]["verdict"], "suppressed_work_differs")
            # Detailed manifest unranked_reason and accurate custom collatz work_note MUST survive refresh!
            self.assertEqual(next(g for g in ref_obj["groups"] if g["case"] == "binary-trees")["entries"][0]["unranked_reason"], detailed_ur)
            self.assertEqual(next(g for g in ref_obj["groups"] if g["case"] == "collatz")["entries"][0]["work_note"], custom_collatz_note)
            # Self-consistency: refreshed.json verifies directly with plain verify-results AND hist_p verifies with --refresh-disclosures!
            self.assertEqual(cli_main(["verify-results", "--input", str(ref_json), "--md", str(ref_md), "--html", str(ref_ht)]), 0)
            self.assertEqual(
                cli_main(["verify-results", "--input", str(hist_p), "--refresh-disclosures", "--md", str(ref_md), "--html", str(ref_ht)]),
                0,
            )
            # Idempotence: re-running report on refreshed.json yields byte-identical MD/HTML
            ref_md2 = out_dir / "refreshed2.md"
            ref_ht2 = out_dir / "refreshed2.html"
            self.assertEqual(cli_main(["report", "--input", str(ref_json), "--md", str(ref_md2), "--html", str(ref_ht2)]), 0)
            self.assertEqual(ref_md2.read_text(encoding="utf-8"), ref_md.read_text(encoding="utf-8"))
            self.assertEqual(ref_ht2.read_text(encoding="utf-8"), ref_ht.read_text(encoding="utf-8"))

    def test_targeted_superseded_json_rss_and_sha256_insns_errata_only(self) -> None:
        """Targeted refresh of frozen JSON RSS estimates & '56 sha256 insns' preserves fresh runs, custom notes, preserve mode, and idempotence."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            out_dir, iso_h, iso_t = base / "out", base / "h", base / "t"
            iso_h.mkdir()
            iso_t.mkdir()

            s_json = _make_script(base / "sjson", f"#!{sys.executable}\nimport time; time.sleep(0.015); print('100000')\n")
            s_sha = _make_script(base / "ssha", f"#!{sys.executable}\nimport time; time.sleep(0.015); print('abc')\n")
            custom_grace_json_note = "std/json_pure.grace (LAZY_JSON_THRESHOLD=65536) validates large JSON without building a full DOM/tape."

            cases = [
                {"suite": "threeway", "case": "json", "language": "gordon-native", "argv": [str(s_json)], "cwd": str(base), "env": {}, "stdin": None, "source": str(s_json), "revision": "r1", "flags": "f", "expected_stdout": "100000\n"},
                {"suite": "threeway", "case": "json", "language": "grace", "work_note": custom_grace_json_note, "argv": [str(s_json)], "cwd": str(base), "env": {}, "stdin": None, "source": str(s_json), "revision": "r1", "flags": "f", "expected_stdout": "100000\n"},
                {"suite": "threeway", "case": "json", "language": "grace-0.2.17", "role": "historical", "is_primary": False, "argv": [str(s_json)], "cwd": str(base), "env": {}, "stdin": None, "source": str(s_json), "revision": "r1", "flags": "f", "expected_stdout": "100000\n"},
                {"suite": "threeway", "case": "json", "language": "blood", "argv": [str(s_json)], "cwd": str(base), "env": {}, "stdin": None, "source": str(s_json), "revision": "r1", "flags": "f", "expected_stdout": "100000\n"},
                {"suite": "threeway", "case": "sha256", "language": "grace", "argv": [str(s_sha)], "cwd": str(base), "env": {}, "stdin": None, "source": str(s_sha), "revision": "r1", "flags": "f", "expected_stdout": "abc\n"},
                {"suite": "threeway", "case": "sha256", "language": "blood", "argv": [str(s_sha)], "cwd": str(base), "env": {}, "stdin": None, "source": str(s_sha), "revision": "r1", "flags": "f", "expected_stdout": "abc\n"},
            ]
            mp = base / "cases.json"
            mp.write_text(json.dumps(cases), encoding="utf-8")
            val = load_and_validate([mp], check_files=True, require_oracle=True)
            self.assertTrue(val.ok, val.errors)
            san = PathSanitizer(isolated_home=iso_h, isolated_tmp=iso_t, extra_replacements=[(str(base), "<td_root>")])
            rep = execute_suite(
                val.entries, out_dir,
                RunConfig(mode="smoke", warmups=1, runs=3, startup_probe_runs=3, isolated_home=iso_h, isolated_tmp=iso_t),
                san,
            )

            # 1) Fresh run -> immediate report triggers 0 errata and preserves custom grace json work_note!
            fresh_p = out_dir / "fresh.json"
            fresh_p.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
            fresh_out = out_dir / "fresh_out.json"
            fresh_ht = out_dir / "fresh.html"
            self.assertEqual(cli_main(["report", "--input", str(fresh_p), "--json-out", str(fresh_out), "--html", str(fresh_ht)]), 0)
            fresh_obj = json.loads(fresh_out.read_text(encoding="utf-8"))
            self.assertNotIn("errata_display", fresh_obj)
            self.assertNotIn("Errata Display Note", fresh_ht.read_text(encoding="utf-8"))
            self.assertIn(custom_grace_json_note, fresh_ht.read_text(encoding="utf-8"))

            # 2) Historical JSON with frozen stale RSS & '56 sha256 insns' notes -> refreshed cleanly!
            hist = copy.deepcopy(rep)
            hist["runner_sha256"]["disclosures.py"] = "0" * 64
            stale_notes = {
                ("json", "gordon-native"): "Self-written Gordon app-port building full tape (~33-41 MiB RSS; NOT built-in stdlib JSON); reads Grace 7,827,791 B payload.json.",
                ("json", "grace-0.2.17"): "Grace v0.2.17 std.json builds full tape (~19.7 MiB RSS).",
                ("json", "blood"): "Blood std.json builds full tape (~22 MiB RSS).",
                ("sha256", "grace"): "Grace v0.5.2 std hardware SHA-NI (56 sha256 insns).",
                ("sha256", "blood"): "Blood std.crypto.sha256 hardware SHA-NI (56 sha256 insns).",
            }
            for g in hist["groups"]:
                for e in g["entries"]:
                    key = (g["case"], e["participant"]["participant_id"])
                    if key in stale_notes:
                        e["work_note"] = stale_notes[key]
            hist_p = out_dir / "hist.json"
            hist_bytes = (json.dumps(hist, indent=2) + "\n").encode("utf-8")
            hist_p.write_bytes(hist_bytes)

            ref_j, ref_m, ref_h = out_dir / "ref.json", out_dir / "ref.md", out_dir / "ref.html"
            self.assertEqual(cli_main(["report", "--input", str(hist_p), "--json-out", str(ref_j), "--md", str(ref_m), "--html", str(ref_h)]), 0)
            self.assertEqual(hist_p.read_bytes(), hist_bytes)
            ref_obj = json.loads(ref_j.read_text(encoding="utf-8"))
            self.assertEqual(ref_obj["errata_display"]["refreshed_items"], 5)
            self.assertEqual(ref_obj["errata_display"]["recomputed_comparisons"], 0)
            html_ref = ref_h.read_text(encoding="utf-8")
            for bad_tok in ("~33-41 MiB RSS", "~19.7 MiB RSS", "~22 MiB RSS", "56 sha256 insns"):
                self.assertNotIn(bad_tok, html_ref)
            self.assertIn("see measured Med Peak RSS", html_ref)
            self.assertIn("binary contains sha256 insns", html_ref)
            self.assertIn(custom_grace_json_note, html_ref)

            # Symmetric verify-results, --json-out self-consistency, preserve mode, and idempotence
            self.assertEqual(cli_main(["verify-results", "--input", str(hist_p), "--refresh-disclosures", "--md", str(ref_m), "--html", str(ref_h)]), 0)
            self.assertEqual(cli_main(["verify-results", "--input", str(ref_j), "--md", str(ref_m), "--html", str(ref_h)]), 0)
            pres_m, pres_h = out_dir / "pres.md", out_dir / "pres.html"
            self.assertEqual(cli_main(["report", "--input", str(hist_p), "--preserve-stored-labels", "--md", str(pres_m), "--html", str(pres_h)]), 0)
            self.assertIn("56 sha256 insns", pres_h.read_text(encoding="utf-8"))
            self.assertIn("~22 MiB RSS", pres_h.read_text(encoding="utf-8"))
            self.assertEqual(cli_main(["verify-results", "--input", str(hist_p), "--md", str(pres_m), "--html", str(pres_h)]), 0)
            idem_m, idem_h = out_dir / "idem.md", out_dir / "idem.html"
            self.assertEqual(cli_main(["report", "--input", str(ref_j), "--md", str(idem_m), "--html", str(idem_h)]), 0)
            self.assertEqual(idem_m.read_text(encoding="utf-8"), ref_m.read_text(encoding="utf-8"))
            self.assertEqual(idem_h.read_text(encoding="utf-8"), ref_h.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
