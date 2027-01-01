"""Track-separated aggregation, strict ranking eligibility, and coverage accounting.

Rules enforced:
- NEVER combines Track 1 (5 codegen), Track 2 (8 stdlib/app-ports), and CLBG into one geomean.
- Suppresses misleading ratios & rankings on mixed-work cases, startup-only (<10 ms) runs,
  solo primaries, failed/mismatched runs, and non-rankable stdlib cases.
- Track 2 directly ranks ONLY `sort` and `mapint`; `heap`, `churn`, `json`, `json_strict`,
  `crc32c`, `sha256`, `base64` are reported as observation-only (with HW vs SW grouping
  on crypto/encoding and absolute-only timings on `json_strict`).
- CLBG ranks the 4 strictly comparable kernels (`nbody`, `spectral-norm`, `fannkuch-redux`,
  `mandelbrot`), keeps Gordon `binary-trees` measured-but-UNRANKED (region bulk reclaim),
  never awards `#1` to solo primary Blood on `binary-trees`, and isolates `binary-trees-arena`.
"""

from __future__ import annotations

from typing import Any

from .disclosures import detect_disclosure_profile_for_group, get_case_policy
from .stats import assign_geomean_ranks, assign_noise_aware_ranks, compare_pair, geomean

SECTION_ORDER = (
    ("threeway:track1_codegen", "Three-Way Track 1 — Pure Codegen (5 cases, Default vs Same-Work)"),
    ("threeway:track2_stdlib", "Three-Way Track 2 — Stdlib & App-Ports (2 rankable + 6 observation + json_strict)"),
    ("blood-clbg:clbg", "Blood CLBG — Strict 1:1 Kernels (4 ranked + binary-trees unranked + arena variant)"),
    ("threeway-control:control", "Three-Way Diagnostic Controls (Isolated)"),
)


def section_id_for_group(g: dict[str, Any]) -> str:
    suite = g["suite"]
    track = g.get("track")
    if suite == "threeway":
        return f"threeway:{track or 'other'}"
    if suite == "blood-clbg":
        return "blood-clbg:clbg"
    if suite.endswith("-control"):
        return f"{suite}:control"
    return f"{suite}:{track or 'default'}"


def _is_startup_only(rec: dict[str, Any]) -> bool:
    flags = rec.get("flags", [])
    return "VERY_SHORT_TASK_LT_10MS" in flags or "STARTUP_OVERHEAD_HIGH" in flags


def _same_work_comparable(rec_a: dict[str, Any], rec_b: dict[str, Any]) -> bool:
    """Return True only when two entries execute comparable work (no folded/repr-opt mismatch)."""
    if _is_startup_only(rec_a) or _is_startup_only(rec_b):
        return False
    wc_a = rec_a.get("work_class", "standard")
    wc_b = rec_b.get("work_class", "standard")
    if wc_a == "allocator_model_mismatch" or wc_b == "allocator_model_mismatch":
        return False
    if wc_a in ("compiler_rewritten", "representation_optimized") or wc_b in ("compiler_rewritten", "representation_optimized"):
        return False
    return True


def finalize_group_comparisons(
    group: dict[str, Any],
    *,
    tie_rel_pct: float,
    noise_iqr_mult: float,
    high_noise_iqr_pct: float,
    disclosure_profile: str | None = None,
) -> None:
    """Assign case-level ranks and safe vs_gordon_native comparisons in place."""
    prof = disclosure_profile or detect_disclosure_profile_for_group(group)
    policy = get_case_policy(group["suite"], group["case"], profile=prof)
    group["ranking_policy"] = {
        "allow_unified_ranking": policy.allow_unified_ranking,
        "group_by_hw_tier": policy.group_by_hw_tier,
        "absolute_only": policy.absolute_only,
        "policy_note": policy.policy_note,
    }

    entries = group["entries"]
    for e in entries:
        e["rank"] = None
        e["vs_gordon_native"] = None
    group["startup_dominated_unranked"] = False

    if policy.allow_unified_ranking and group["kind"] != "non_comparable":
        all_valid_primary = [
            e for e in entries
            if e["valid_for_ranking"] and e["participant"]["role"] == "primary"
        ]
        if any(_is_startup_only(e) for e in all_valid_primary):
            # Never drop only the fastest (<10ms / high-startup) primary and give #1 to a slower peer!
            group["startup_dominated_unranked"] = True
        else:
            rank_map = assign_noise_aware_ranks(
                all_valid_primary,
                tie_rel_pct=tie_rel_pct,
                noise_iqr_mult=noise_iqr_mult,
                high_noise_iqr_pct=high_noise_iqr_pct,
            )
            for e in entries:
                pid = e["participant"]["participant_id"]
                if pid in rank_map:
                    e["rank"] = rank_map[pid]

    # Pairwise vs gordon-native: ONLY when policy allows comparison, group isn't startup-unranked, and work matches!
    gn = next(
        (e for e in entries if e["participant"]["is_gordon_native"] and e["valid_for_ranking"]),
        None,
    )
    if gn is None or policy.absolute_only:
        return

    for e in entries:
        if not e["valid_for_ranking"]:
            continue
        if e is gn:
            if policy.allow_unified_ranking and not group["startup_dominated_unranked"] and not _is_startup_only(gn):
                e["vs_gordon_native"] = {
                    "ratio": 1.0, "speedup_a_over_b": 1.0, "rel_diff_pct": 0.0,
                    "is_tie": True, "inconclusive": False, "verdict": "baseline",
                }
            continue

        # On non-unified cases (Track 1 / Track 2 obs), suppress misleading ratios unless
        # both entries have strictly matched actual work (e.g. gordon-native vs ichor:no_alg_opt
        # or same-HW-tier software peers) AND neither is startup-only!
        if not policy.allow_unified_ranking:
            if policy.group_by_hw_tier and e.get("hw_tier") != gn.get("hw_tier"):
                e["vs_gordon_native"] = {
                    "ratio": None, "speedup_a_over_b": None, "rel_diff_pct": None,
                    "is_tie": False, "inconclusive": False, "verdict": "suppressed_hw_sw_mismatch",
                }
                continue
            if not _same_work_comparable(e, gn):
                e["vs_gordon_native"] = {
                    "ratio": None, "speedup_a_over_b": None, "rel_diff_pct": None,
                    "is_tie": False, "inconclusive": False, "verdict": "suppressed_work_differs",
                }
                continue
            if group["suite"] == "threeway" and group.get("track") == "track2_stdlib" and not policy.group_by_hw_tier:
                # heap / churn / json: different data structure / memory model — no cross-impl ratio
                e["vs_gordon_native"] = {
                    "ratio": None, "speedup_a_over_b": None, "rel_diff_pct": None,
                    "is_tie": False, "inconclusive": False, "verdict": "suppressed_non_comparable_work",
                }
                continue

        if _is_startup_only(e) or _is_startup_only(gn):
            e["vs_gordon_native"] = {
                "ratio": None, "speedup_a_over_b": None, "rel_diff_pct": None,
                "is_tie": False, "inconclusive": False, "verdict": "suppressed_startup_dominated",
            }
            continue

        e["vs_gordon_native"] = compare_pair(
            e["stats"], gn["stats"],
            tie_rel_pct=tie_rel_pct,
            noise_iqr_mult=noise_iqr_mult,
            high_noise_iqr_pct=high_noise_iqr_pct,
        )


def build_section_summaries(
    group_results: list[dict[str, Any]],
    *,
    tie_rel_pct: float,
    noise_iqr_mult: float,
    high_noise_iqr_pct: float,
) -> dict[str, Any]:
    """Build strictly track-separated summaries (never pooling Track 1 + Track 2 + CLBG)."""
    by_sec: dict[str, list[dict[str, Any]]] = {}
    for g in group_results:
        sid = section_id_for_group(g)
        g["section_id"] = sid
        by_sec.setdefault(sid, []).append(g)

    ordered_sids: list[str] = [sid for sid, _ in SECTION_ORDER if sid in by_sec]
    for sid in by_sec:
        if sid not in ordered_sids:
            ordered_sids.append(sid)
    title_map = dict(SECTION_ORDER)

    sections: dict[str, Any] = {}
    for sid in ordered_sids:
        groups = by_sec[sid]
        unmod = [g for g in groups if g["kind"] == "unmodified"]
        variants = [g for g in groups if g["kind"] == "variant"]
        non_comp = [g for g in groups if g["kind"] == "non_comparable"]
        rankable_unmod = [g for g in unmod if g["ranking_policy"]["allow_unified_ranking"]]

        part_meta: dict[str, dict[str, Any]] = {}
        for g in groups:
            for e in g["entries"]:
                pid = e["participant"]["participant_id"]
                if pid not in part_meta:
                    part_meta[pid] = {
                        **e["participant"],
                        "version": e.get("version"),
                        "source_tag": e.get("source_tag"),
                        "reported_version": e.get("reported_version"),
                    }

        primary_pids = sorted(
            [pid for pid, m in part_meta.items() if m["role"] == "primary"],
            key=lambda pid: (0 if part_meta[pid]["is_gordon_native"] else 1, pid),
        )

        # Coverage across unmodified cases in this section (explicitly distinguishing ranked,
        # solo-primary, startup-unranked, observation-only, unranked-caveat, mismatch, failed).
        coverage: dict[str, dict[str, Any]] = {}
        for pid, meta in part_meta.items():
            ranked_u = solo_u = startup_u = obs_u = unranked_cav_u = present_u = mismatch_u = failed_u = 0
            for g in unmod:
                hit = next((e for e in g["entries"] if e["participant"]["participant_id"] == pid), None)
                if hit is None:
                    continue
                present_u += 1
                if hit.get("measured_valid"):
                    if hit.get("exclude_from_ranking"):
                        unranked_cav_u += 1
                    elif not g["ranking_policy"]["allow_unified_ranking"]:
                        obs_u += 1
                    elif g.get("startup_dominated_unranked") or _is_startup_only(hit):
                        startup_u += 1
                    elif hit.get("rank") and hit["rank"].get("solo_primary"):
                        solo_u += 1
                    elif hit["valid_for_ranking"]:
                        ranked_u += 1
                    else:
                        obs_u += 1
                elif hit["equivalence_status"] in ("mismatch", "divergent_no_oracle", "conflicting_oracle"):
                    mismatch_u += 1
                else:
                    failed_u += 1
            total_u = len(unmod)
            cov_parts = [f"{ranked_u}/{total_u} ranked"]
            if unranked_cav_u:
                cov_parts.append(f"+{unranked_cav_u} unranked")
            if startup_u:
                cov_parts.append(f"+{startup_u} startup-unranked")
            if solo_u:
                cov_parts.append(f"+{solo_u} solo")
            if obs_u:
                cov_parts.append(f"+{obs_u} obs")
            coverage[pid] = {
                "display_name": meta["display_name"],
                "role": meta["role"],
                "ranked_unmodified": ranked_u,
                "unranked_caveat_unmodified": unranked_cav_u,
                "startup_unranked_unmodified": startup_u,
                "solo_primary_unmodified": solo_u,
                "observation_only_unmodified": obs_u,
                "present_unmodified": present_u,
                "total_unmodified": total_u,
                "mismatch_unmodified": mismatch_u,
                "failed_unmodified": failed_u,
                "coverage_label": " ".join(cov_parts),
            }

        # Rankable common intersection geomean ONLY over rankable_unmod cases without startup-unranked & >= 2 primaries!
        valid_by_case_pid: dict[str, dict[str, dict[str, Any]]] = {}
        common_rankable_cases: list[str] = []
        active_rankable_unmod = [g for g in rankable_unmod if not g.get("startup_dominated_unranked")]
        for g in active_rankable_unmod:
            cmap = {
                e["participant"]["participant_id"]: e
                for e in g["entries"]
                if e["valid_for_ranking"] and not _is_startup_only(e)
            }
            valid_by_case_pid[g["case"]] = cmap
            if len(primary_pids) >= 2 and all(pid in cmap for pid in primary_pids):
                common_rankable_cases.append(g["case"])

        gordon_native_pid = next((pid for pid in primary_pids if part_meta[pid]["is_gordon_native"]), None)
        baseline_pid = gordon_native_pid or (primary_pids[0] if primary_pids else None)

        primary_leaderboard: list[dict[str, Any]] = []
        if common_rankable_cases and baseline_pid and len(primary_pids) >= 2:
            raw_gms: dict[str, float] = {}
            for pid in primary_pids:
                gm = geomean([valid_by_case_pid[c][pid]["stats"]["median_ns"] for c in common_rankable_cases])
                if gm is not None:
                    raw_gms[pid] = gm
            base_gm = raw_gms.get(baseline_pid)
            rows_unsorted = []
            for pid in primary_pids:
                gm = raw_gms.get(pid)
                if gm is None:
                    continue
                wins = ties = unc = 0
                for c in common_rankable_cases:
                    rk = valid_by_case_pid[c][pid].get("rank") or {}
                    if rk.get("uncertain_noise"):
                        unc += 1
                    elif rk.get("rank") == 1:
                        if rk.get("tied_in_band"):
                            ties += 1
                        else:
                            wins += 1
                rows_unsorted.append({
                    "participant_id": pid,
                    "display_name": part_meta[pid]["display_name"],
                    "is_gordon_native": part_meta[pid]["is_gordon_native"],
                    "version": part_meta[pid].get("version"),
                    "common_cases": len(common_rankable_cases),
                    "total_unmodified": len(unmod),
                    "coverage_label": coverage[pid]["coverage_label"],
                    "geomean_ms": gm / 1e6,
                    "geomean_ratio_vs_baseline": (gm / base_gm) if base_gm else None,
                    "case_rank1_sole": wins,
                    "case_rank1_tied": ties,
                    "case_uncertain": unc,
                })
            rows_unsorted.sort(key=lambda r: (r["geomean_ms"], r["participant_id"]))
            assign_geomean_ranks(rows_unsorted, tie_rel_pct=tie_rel_pct)
            primary_leaderboard = rows_unsorted

        # Pairwise head-to-head vs Gordon (native) strictly over active_rankable_unmod cases (partitioned by role).
        pairwise_vs_gordon: dict[str, list[dict[str, Any]]] = {
            "primary": [], "historical": [], "reference": [], "auxiliary": [], "diagnostic": [],
        }
        if gordon_native_pid and active_rankable_unmod:
            gordon_ranked_total = sum(1 for g in active_rankable_unmod if gordon_native_pid in valid_by_case_pid[g["case"]])
            for pid, meta in sorted(part_meta.items()):
                if pid == gordon_native_pid:
                    continue
                pair_cases: list[str] = []
                ratios: list[float] = []
                g_fast = p_fast = ties = unc = 0
                for g in active_rankable_unmod:
                    cmap = valid_by_case_pid[g["case"]]
                    if gordon_native_pid in cmap and pid in cmap:
                        pair_cases.append(g["case"])
                        cmp = compare_pair(
                            cmap[pid]["stats"], cmap[gordon_native_pid]["stats"],
                            tie_rel_pct=tie_rel_pct, noise_iqr_mult=noise_iqr_mult,
                            high_noise_iqr_pct=high_noise_iqr_pct,
                        )
                        ratios.append(cmp["ratio"])
                        if cmp["inconclusive"]:
                            unc += 1
                        elif cmp["is_tie"]:
                            ties += 1
                        elif cmp["verdict"] == "faster":
                            p_fast += 1
                        elif cmp["verdict"] == "slower":
                            g_fast += 1
                if not pair_cases:
                    continue
                gm_ratio = geomean(ratios)
                bucket = meta["role"] if meta["role"] in pairwise_vs_gordon else "reference"
                pairwise_vs_gordon[bucket].append({
                    "participant_id": pid,
                    "display_name": meta["display_name"],
                    "role": meta["role"],
                    "version": meta.get("version"),
                    "source_tag": meta.get("source_tag"),
                    "reported_version": meta.get("reported_version"),
                    "common_cases": len(pair_cases),
                    "common_case_names": pair_cases,
                    "total_rankable": gordon_ranked_total,
                    "gordon_native_faster": g_fast,
                    "ties": ties,
                    "uncertain_noise": unc,
                    "peer_faster": p_fast,
                    "geomean_peer_over_gordon": gm_ratio,
                })

        # Gordon auxiliary backend breakdown (native vs llvm vs c) for all cases in this section.
        # Internal backend comparison is independent of external allocator-model ranking:
        # on binary-trees & churn, all 3 Gordon backends share Gordon's allocator so llvm/c vs native is valid!
        gordon_backends: list[dict[str, Any]] = []
        for g in groups:
            ge = [e for e in g["entries"] if e["participant"]["is_gordon"]]
            if not ge:
                continue
            by_b = {e["participant"]["backend"]: e for e in ge}
            nat = by_b.get("native")
            backends_payload: dict[str, Any] = {}
            for b, e in by_b.items():
                vs_nat = None
                if nat and nat.get("measured_valid") and e.get("measured_valid") and not _is_startup_only(e) and not _is_startup_only(nat):
                    if b == "native":
                        vs_nat = {"ratio": 1.0, "verdict": "baseline", "is_tie": True, "inconclusive": False}
                    elif _same_work_comparable(e, nat) or (
                        e.get("work_class") == "allocator_model_mismatch"
                        and nat.get("work_class") == "allocator_model_mismatch"
                    ):
                        vs_nat = compare_pair(
                            e["stats"], nat["stats"],
                            tie_rel_pct=tie_rel_pct, noise_iqr_mult=noise_iqr_mult,
                            high_noise_iqr_pct=high_noise_iqr_pct,
                        )
                    else:
                        vs_nat = {"ratio": None, "verdict": "suppressed_work_differs", "is_tie": False, "inconclusive": False}
                backends_payload[b] = {
                    "participant_id": e["participant"]["participant_id"],
                    "median_ms": e["median_ms"],
                    "iqr_pct": e["stats"]["iqr_pct"],
                    "peak_rss_mib": e["peak_rss_mib"],
                    "measured_valid": e.get("measured_valid", False),
                    "ranked": e["valid_for_ranking"],
                    "work_tag": e.get("work_tag"),
                    "vs_gordon_native": vs_nat,
                    "flags": e["flags"],
                    "disqualified_reasons": e["disqualified_reasons"],
                }
            gordon_backends.append({
                "case": g["case"], "kind": g["kind"], "variant_id": g["variant_id"],
                "backends": backends_payload,
            })

        # Shared read-only external fixtures verified in this section.
        shared_fixtures: dict[str, dict[str, Any]] = {}
        for g in groups:
            for e in g["entries"]:
                for ext in e["hashes"].get("external_inputs", []):
                    p = ext.get("path")
                    if p and p not in shared_fixtures:
                        shared_fixtures[p] = ext

        sections[sid] = {
            "section_id": sid,
            "title": title_map.get(sid, sid),
            "suite": groups[0]["suite"],
            "track": groups[0].get("track"),
            "total_groups": len(groups),
            "total_unmodified_cases": len(unmod),
            "rankable_unmodified_cases": [g["case"] for g in rankable_unmod],
            "observation_only_cases": [g["case"] for g in unmod if not g["ranking_policy"]["allow_unified_ranking"]],
            "variant_cases": [f"{g['case']}:{g['variant_id']}" for g in variants],
            "non_comparable_cases": [g["case"] for g in non_comp],
            "primary_participants": primary_pids,
            "baseline_participant": baseline_pid,
            "common_rankable_cases": common_rankable_cases,
            "primary_leaderboard": primary_leaderboard,
            "pairwise_vs_gordon_native": pairwise_vs_gordon,
            "coverage": coverage,
            "gordon_backends": gordon_backends,
            "shared_fixtures": list(shared_fixtures.values()),
        }

    return sections
