"""Deterministic recomputation and audit verification from raw results.json samples."""

from __future__ import annotations

import copy
from typing import Any

from .aggregate import build_section_summaries, finalize_group_comparisons
from .disclosures import (
    SUPERSEDED_DISCLOSURE_NOTES,
    collect_case_disclosures,
    detect_disclosure_profile_for_report,
    get_case_policy,
    lookup_disclosure,
)
from .stats import summarize_ns

TIMING_DERIVED_FLAGS = frozenset({
    "VERY_SHORT_TASK_LT_10MS",
    "SHORT_TASK_LT_50MS",
    "STARTUP_OVERHEAD_HIGH",
    "HIGH_NOISE",
})
DISCLOSURE_DERIVED_FLAGS = frozenset({"UNRANKED_CAVEAT"})


def _is_disclosure_flag(flag: str) -> bool:
    return flag.startswith(("WORK:", "HW_TIER:")) or flag in DISCLOSURE_DERIVED_FLAGS


def _expected_disclosure_flags(entry: dict[str, Any]) -> list[str]:
    out: list[str] = []
    wc = entry.get("work_class") or "standard"
    if wc != "standard":
        out.append(f"WORK:{str(wc).upper()}")
    hw = entry.get("hw_tier")
    if hw:
        out.append(f"HW_TIER:{str(hw).upper()}")
    if entry.get("exclude_from_ranking"):
        out.append("UNRANKED_CAVEAT")
    return out


def _sync_disclosure_flags(entry: dict[str, Any]) -> None:
    """Keep WORK:*, HW_TIER:*, and UNRANKED_CAVEAT in entry['flags'] aligned with fields."""
    old_flags = list(entry.get("flags") or [])
    non_disc = [f for f in old_flags if not _is_disclosure_flag(f)]
    disc_flags = _expected_disclosure_flags(entry)
    insert_at = len(non_disc)
    for idx, f in enumerate(non_disc):
        if f in TIMING_DERIVED_FLAGS:
            insert_at = idx
            break
    entry["flags"] = non_disc[:insert_at] + disc_flags + non_disc[insert_at:]


def _float_differs(a: Any, b: Any, tol: float = 1e-6) -> bool:
    if (a is None) != (b is None):
        return True
    if a is None:
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) > max(tol, tol * max(abs(float(a)), abs(float(b))))
    return a != b


def _compare_dicts(prefix: str, old: Any, new: Any, diffs: list[str], limit: int = 50) -> None:
    if len(diffs) >= limit:
        return
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(set(old) | set(new))
        for k in keys:
            if len(diffs) >= limit:
                return
            if k not in old or k not in new:
                diffs.append(f"{prefix}.{k}: key mismatch ({k in old} vs {k in new})")
            else:
                _compare_dicts(f"{prefix}.{k}", old[k], new[k], diffs, limit)
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            diffs.append(f"{prefix}: list len {len(old)} != {len(new)}")
            return
        for idx, (oi, ni) in enumerate(zip(old, new)):
            if len(diffs) >= limit:
                return
            _compare_dicts(f"{prefix}[{idx}]", oi, ni, diffs, limit)
    elif _float_differs(old, new):
        diffs.append(f"{prefix}: stored={old!r} != recomputed={new!r}")


def _recompute_timing_flags(
    old_flags: list[str],
    st: dict[str, Any],
    *,
    startup_med_ns: float,
    short_ms: float,
    very_short_ms: float,
    startup_warn_pct: float,
    iqr_warn_pct: float,
    mad_warn_pct: float,
) -> list[str]:
    base = [f for f in old_flags if f not in TIMING_DERIVED_FLAGS]
    derived: list[str] = []
    med_ns = st.get("median_ns")
    if med_ns is not None and med_ns > 0:
        med_ms = med_ns / 1e6
        if med_ms < very_short_ms:
            derived.append("VERY_SHORT_TASK_LT_10MS")
        elif med_ms < short_ms:
            derived.append("SHORT_TASK_LT_50MS")
        if startup_med_ns > 0 and (startup_med_ns / med_ns * 100.0) >= startup_warn_pct:
            derived.append("STARTUP_OVERHEAD_HIGH")
    if (st.get("iqr_pct") or 0.0) > iqr_warn_pct or (st.get("mad_pct") or 0.0) > mad_warn_pct:
        derived.append("HIGH_NOISE")
    # Preserve insertion point near SMOKE_OR_LOW_SAMPLE or append cleanly
    out = list(base)
    for f in derived:
        if f not in out:
            out.append(f)
    return out


def _refresh_entry_disclosure(
    suite: str,
    case: str,
    entry: dict[str, Any],
    *,
    profile: str,
) -> tuple[bool, bool]:
    """Refresh structured disclosure metadata from current registry without clobbering
    valid manifest-authored `work_note` or detailed `unranked_reason` on unchanged entries.

    Returns (any_field_changed, logic_field_changed) where logic fields affect flags,
    same-work comparison suppression, or ranking eligibility.
    """
    pid = entry["participant"]["participant_id"]
    disc = lookup_disclosure(suite, case, pid, profile=profile)
    if disc is None:
        return False, False

    logic_changed = False
    for key, val in (
        ("work_class", disc.work_class),
        ("hw_tier", disc.hw_tier),
        ("exclude_from_ranking", disc.exclude_from_ranking),
    ):
        if entry.get(key) != val:
            entry[key] = val
            logic_changed = True

    tag_changed = entry.get("work_tag") != disc.short_tag
    if tag_changed:
        entry["work_tag"] = disc.short_tag

    struct_changed = logic_changed or tag_changed
    changed = struct_changed

    # Refresh work_note only if missing, if a structured classification/tag/tier changed,
    # or if it matches an exact superseded frozen-commit disclosure string;
    # preserves accurate manifest-supplied notes and prevents false errata on newly collected runs.
    cur_wn = entry.get("work_note")
    is_superseded_note = bool(cur_wn) and cur_wn in SUPERSEDED_DISCLOSURE_NOTES.get((suite, case, pid), frozenset())
    if not cur_wn or struct_changed or is_superseded_note:
        if cur_wn != disc.summary:
            entry["work_note"] = disc.summary
            changed = True

    # Preserve detailed manifest unranked_reason that already starts with the canonical code.
    if disc.unranked_reason:
        cur_ur = entry.get("unranked_reason")
        if not cur_ur or (
            cur_ur != disc.unranked_reason
            and not cur_ur.startswith(f"{disc.unranked_reason}:")
        ):
            entry["unranked_reason"] = disc.unranked_reason
            changed = True

    return changed, logic_changed


def recompute_report(
    report: dict[str, Any],
    *,
    refresh_disclosures: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """Recompute ALL stats, timing flags, RSS/minflt medians, ranks, verdicts, and section leaderboards
    purely from raw per-run sample records (`runs` / `raw_wall_ns` / `raw_maxrss_kib` / `raw_minflt`).

    - `refresh_disclosures=False` (default, used by `verify-results`): preserves stored disclosure
      metadata verbatim so historical evidence is audited strictly without mutating labels.
    - `refresh_disclosures=True` (used by `report` errata display): after verifying numerical/rank
      consistency, refreshes descriptive disclosure labels from the current registry while keeping
      raw samples, medians, RSS/minflt, rankings, and original `runner_sha256` intact.
    """
    fresh = copy.deepcopy(report)
    diffs: list[str] = []
    refreshed_entries = 0
    disc_profile = detect_disclosure_profile_for_report(fresh)

    proto = fresh.get("protocol", {})
    tie_rule = proto.get("tie_rule", {})
    tie_rel_pct = float(tie_rule.get("rel_pct", 3.0))
    noise_iqr_mult = float(tie_rule.get("noise_iqr_mult", 2.0))
    high_noise_iqr_pct = float(tie_rule.get("high_noise_iqr_pct", proto.get("noise_iqr_warn_pct", 5.0)))
    noise_mad_warn_pct = float(proto.get("noise_mad_warn_pct", 3.0))
    short_ms = float(proto.get("short_task_ms", 50.0))
    very_short_ms = float(proto.get("very_short_task_ms", 10.0))
    startup_warn_pct = float(proto.get("startup_overhead_warn_pct", 10.0))
    is_formal = bool(fresh.get("is_formal") or fresh.get("mode") == "formal")

    # 1. Recompute startup probe stats from raw_wall_ns if available.
    sp = fresh.get("startup_overhead_probe", {})
    startup_med_ns = 0.0
    if sp.get("available") and isinstance(sp.get("raw_wall_ns"), list):
        old_sp_stats = copy.deepcopy(sp.get("stats"))
        new_sp_stats = summarize_ns(sp["raw_wall_ns"])
        sp["stats"] = new_sp_stats
        sp["median_ms"] = (new_sp_stats["median_ns"] / 1e6) if new_sp_stats["median_ns"] is not None else None
        startup_med_ns = float(new_sp_stats["median_ns"] or 0.0)
        _compare_dicts("startup_overhead_probe.stats", old_sp_stats, new_sp_stats, diffs)

    # 2. Recompute per-entry stats, timing flags, peak RSS, minflt, and per-group ranks/verdicts.
    for g in fresh.get("groups", []):
        g_prefix = f"groups[{g.get('suite')}/{g.get('case')}]"
        old_ranks: dict[str, Any] = {}
        old_vs: dict[str, Any] = {}
        old_startup_unranked = bool(g.get("startup_dominated_unranked", False))

        for e in g.get("entries", []):
            pid = e["participant"]["participant_id"]
            ep = f"{g_prefix}.{pid}"
            old_ranks[pid] = copy.deepcopy(e.get("rank"))
            old_vs[pid] = copy.deepcopy(e.get("vs_gordon_native"))

            runs = e.get("runs") or []
            eq_status = e.get("equivalence_status")
            eq_ok = eq_status in (("pass", "consensus_pass") if is_formal else ("pass", "consensus_pass", "unchecked_single_impl"))
            disq = e.get("disqualified_reasons") or []
            all_runs_ok = bool(runs) and all(r.get("ok") for r in runs)
            should_be_valid = (
                g.get("kind") != "non_comparable"
                and eq_ok
                and not disq
                and (all_runs_ok if runs else bool(e.get("raw_wall_ns")))
            )
            if bool(e.get("measured_valid")) != should_be_valid:
                diffs.append(f"{ep}.measured_valid: stored={e.get('measured_valid')} != recomputed={should_be_valid}")
                e["measured_valid"] = should_be_valid

            if should_be_valid:
                if runs:
                    derived_wall = [int(r["wall_ns"]) for r in runs]
                    derived_rss = [int(r["maxrss_kib"]) for r in runs if r.get("maxrss_kib") is not None]
                    derived_flt = [int(r["minflt"]) for r in runs if r.get("minflt") is not None]
                    if e.get("raw_wall_ns") != derived_wall:
                        diffs.append(f"{ep}.raw_wall_ns: mismatch vs runs[].wall_ns")
                        e["raw_wall_ns"] = derived_wall
                    if e.get("raw_maxrss_kib") != derived_rss:
                        diffs.append(f"{ep}.raw_maxrss_kib: mismatch vs runs[].maxrss_kib")
                        e["raw_maxrss_kib"] = derived_rss
                    if e.get("raw_minflt") != derived_flt:
                        diffs.append(f"{ep}.raw_minflt: mismatch vs runs[].minflt")
                        e["raw_minflt"] = derived_flt

                raw_wall = [int(x) for x in (e.get("raw_wall_ns") or [])]
                raw_rss = [int(x) for x in (e.get("raw_maxrss_kib") or []) if x is not None]
                raw_flt = [int(x) for x in (e.get("raw_minflt") or []) if x is not None]

                new_st = summarize_ns(raw_wall)
                _compare_dicts(f"{ep}.stats", e.get("stats"), new_st, diffs)
                e["stats"] = new_st

                new_med_ms = (new_st["median_ns"] / 1e6) if new_st["median_ns"] is not None else None
                if _float_differs(e.get("median_ms"), new_med_ms):
                    diffs.append(f"{ep}.median_ms: stored={e.get('median_ms')} != recomputed={new_med_ms}")
                e["median_ms"] = new_med_ms

                new_rss_kib = sorted(raw_rss)[len(raw_rss) // 2] if raw_rss else None
                new_rss_mib = round(new_rss_kib / 1024.0, 3) if new_rss_kib is not None else None
                if e.get("peak_rss_kib") != new_rss_kib:
                    diffs.append(f"{ep}.peak_rss_kib: stored={e.get('peak_rss_kib')} != recomputed={new_rss_kib}")
                if _float_differs(e.get("peak_rss_mib"), new_rss_mib):
                    diffs.append(f"{ep}.peak_rss_mib: stored={e.get('peak_rss_mib')} != recomputed={new_rss_mib}")
                e["peak_rss_kib"] = new_rss_kib
                e["peak_rss_mib"] = new_rss_mib

                new_flt = sorted(raw_flt)[len(raw_flt) // 2] if raw_flt else None
                if e.get("median_minflt") != new_flt:
                    diffs.append(f"{ep}.median_minflt: stored={e.get('median_minflt')} != recomputed={new_flt}")
                e["median_minflt"] = new_flt

                old_flags = list(e.get("flags") or [])
                new_flags = _recompute_timing_flags(
                    old_flags,
                    new_st,
                    startup_med_ns=startup_med_ns,
                    short_ms=short_ms,
                    very_short_ms=very_short_ms,
                    startup_warn_pct=startup_warn_pct,
                    iqr_warn_pct=high_noise_iqr_pct,
                    mad_warn_pct=noise_mad_warn_pct,
                )
                if sorted(f for f in old_flags if f in TIMING_DERIVED_FLAGS) != sorted(
                    f for f in new_flags if f in TIMING_DERIVED_FLAGS
                ):
                    diffs.append(f"{ep}.flags: timing flags mismatch ({old_flags} vs {new_flags})")
                    e["flags"] = new_flags

                exp_valid_rank = not bool(e.get("exclude_from_ranking"))
                if bool(e.get("valid_for_ranking")) != exp_valid_rank:
                    diffs.append(f"{ep}.valid_for_ranking: stored={e.get('valid_for_ranking')} != recomputed={exp_valid_rank}")
                    e["valid_for_ranking"] = exp_valid_rank
            else:
                if e.get("median_ms") is not None or e.get("raw_wall_ns") or e.get("valid_for_ranking"):
                    diffs.append(f"{ep}: invalid/disqualified entry must not carry median_ms, raw_wall_ns, or valid_for_ranking")
                e["raw_wall_ns"] = []
                e["raw_maxrss_kib"] = []
                e["raw_minflt"] = []
                e["stats"] = summarize_ns([])
                e["median_ms"] = None
                e["valid_for_ranking"] = False

            stored_disc_flags = [f for f in (e.get("flags") or []) if _is_disclosure_flag(f)]
            exp_disc_flags = _expected_disclosure_flags(e)
            if stored_disc_flags != exp_disc_flags:
                diffs.append(f"{ep}.flags: disclosure flags mismatch ({stored_disc_flags} vs {exp_disc_flags})")
                _sync_disclosure_flags(e)

        old_policy = copy.deepcopy(g.get("ranking_policy"))
        finalize_group_comparisons(
            g,
            tie_rel_pct=tie_rel_pct,
            noise_iqr_mult=noise_iqr_mult,
            high_noise_iqr_pct=high_noise_iqr_pct,
            disclosure_profile=disc_profile,
        )
        if isinstance(old_policy, dict) and "policy_note" in old_policy:
            g["ranking_policy"]["policy_note"] = old_policy["policy_note"]
        if bool(g.get("startup_dominated_unranked", False)) != old_startup_unranked:
            diffs.append(
                f"{g_prefix}.startup_dominated_unranked: stored={old_startup_unranked} != recomputed={g.get('startup_dominated_unranked')}"
            )
        for e in g.get("entries", []):
            pid = e["participant"]["participant_id"]
            _compare_dicts(f"{g_prefix}.{pid}.rank", old_ranks[pid], e.get("rank"), diffs)
            _compare_dicts(f"{g_prefix}.{pid}.vs_gordon_native", old_vs[pid], e.get("vs_gordon_native"), diffs)

    # 3. Strictly audit section leaderboards, coverage, pairwise tables, and backends BEFORE any errata label refresh.
    old_sections = copy.deepcopy(fresh.get("sections", {}))
    new_sections = build_section_summaries(
        fresh.get("groups", []),
        tie_rel_pct=tie_rel_pct,
        noise_iqr_mult=noise_iqr_mult,
        high_noise_iqr_pct=high_noise_iqr_pct,
    )
    _compare_dicts("sections", old_sections, new_sections, diffs)
    fresh["sections"] = new_sections

    # 4. Optional errata disclosure refresh for display (used by `report` and `verify-results --refresh-disclosures`).
    if refresh_disclosures:
        recomputed_comparisons = 0
        for g in fresh.get("groups", []):
            pol = get_case_policy(g["suite"], g["case"], profile=disc_profile)
            if g.get("ranking_policy", {}).get("policy_note") != pol.policy_note:
                g["ranking_policy"]["policy_note"] = pol.policy_note
                refreshed_entries += 1
            group_logic_changed = False
            for e in g.get("entries", []):
                changed, logic_changed = _refresh_entry_disclosure(
                    g["suite"], g["case"], e, profile=disc_profile
                )
                if changed:
                    refreshed_entries += 1
                if logic_changed:
                    group_logic_changed = True
                    _sync_disclosure_flags(e)
                    e["valid_for_ranking"] = bool(e.get("measured_valid")) and not bool(e.get("exclude_from_ranking"))

            if group_logic_changed:
                prev_ranks = {e["participant"]["participant_id"]: copy.deepcopy(e.get("rank")) for e in g.get("entries", [])}
                prev_vs = {e["participant"]["participant_id"]: copy.deepcopy(e.get("vs_gordon_native")) for e in g.get("entries", [])}
                saved_policy_note = g.get("ranking_policy", {}).get("policy_note")
                finalize_group_comparisons(
                    g,
                    tie_rel_pct=tie_rel_pct,
                    noise_iqr_mult=noise_iqr_mult,
                    high_noise_iqr_pct=high_noise_iqr_pct,
                    disclosure_profile=disc_profile,
                )
                if saved_policy_note is not None:
                    g["ranking_policy"]["policy_note"] = saved_policy_note
                for e in g.get("entries", []):
                    pid = e["participant"]["participant_id"]
                    if e.get("rank") != prev_ranks[pid] or e.get("vs_gordon_native") != prev_vs[pid]:
                        recomputed_comparisons += 1

        if refreshed_entries > 0:
            fresh["sections"] = build_section_summaries(
                fresh.get("groups", []),
                tie_rel_pct=tie_rel_pct,
                noise_iqr_mult=noise_iqr_mult,
                high_noise_iqr_pct=high_noise_iqr_pct,
            )
            if recomputed_comparisons > 0:
                errata_note = (
                    f"{refreshed_entries} disclosure label(s) refreshed and {recomputed_comparisons} comparison/rank "
                    "verdict(s) recomputed from unchanged raw timing samples, medians, RSS/minflt, and original runner_sha256."
                )
            else:
                errata_note = (
                    f"{refreshed_entries} descriptive disclosure label(s) refreshed from the current registry for display; "
                    "raw timing samples, medians, RSS/minflt, rankings, and original runner_sha256 are unchanged."
                )
            fresh["errata_display"] = {
                "refreshed_items": refreshed_entries,
                "recomputed_comparisons": recomputed_comparisons,
                "note": errata_note,
            }

    fresh["workload_disclosures"] = collect_case_disclosures(fresh.get("groups", []))
    return fresh, diffs
