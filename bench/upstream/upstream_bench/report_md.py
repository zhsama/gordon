"""Deterministic, public-ready Markdown report generator from sanitized results.json."""

from __future__ import annotations

from typing import Any


def _fmt_ms(ms: float | None) -> str:
    if ms is None:
        return "—"
    if ms < 1.0:
        return f"{ms:.3f}"
    if ms < 100.0:
        return f"{ms:.2f}"
    return f"{ms:.1f}"


def _fmt_pct(val: float | None) -> str:
    return f"{val:.1f}%" if val is not None else "—"


def _fmt_ratio(val: float | None) -> str:
    return f"{val:.2f}x" if val is not None else "—"


def _fmt_rss(mib: float | None) -> str:
    return f"{mib:.2f}" if mib is not None else "—"


def _fmt_int(val: int | None) -> str:
    return f"{val:,}" if val is not None else "—"


def _md_esc(text: Any) -> str:
    if text is None:
        return "—"
    return str(text).replace("|", "\\|").replace("\n", " ")


def _fmt_verdict(vs: dict[str, Any] | None) -> str:
    if not vs:
        return "—"
    v = vs.get("verdict")
    mapping = {
        "baseline": "Baseline (1.00x)",
        "tie_3pct_and_noise": "Tie (≤3% & within noise)",
        "tie_within_3pct": "Tie (≤3%)",
        "tie_within_noise": "Tie (within both noise floors)",
        "inconclusive_high_noise": "Inconclusive (one-sided high noise)",
        "suppressed_work_differs": "— (work differs)",
        "suppressed_hw_sw_mismatch": "— (HW/SW mismatch)",
        "suppressed_non_comparable_work": "— (non-comparable work)",
        "suppressed_startup_dominated": "— (startup-dominated)",
    }
    if v in mapping:
        return mapping[v]
    if v == "faster":
        return f"Faster ({_fmt_ratio(vs.get('speedup_a_over_b'))})"
    if v == "slower":
        return f"Slower ({_fmt_ratio(vs.get('ratio'))})"
    return str(v or "—")


def _fmt_flags(flags: list[str], disq: list[str]) -> str:
    parts: list[str] = []
    if disq:
        parts.append("DISQ: " + "; ".join(disq))
    keep = [
        f for f in flags
        if f != "SMOKE_OR_LOW_SAMPLE"
        and not f.startswith(("WORK:", "HW_TIER:"))
        and not any(f in d for d in disq)
    ]
    if keep:
        parts.append(", ".join(keep))
    return " | ".join(parts) if parts else "—"


def _clean_rank1_counts(groups: list[dict[str, Any]], sid: str) -> dict[str, tuple[int, int]]:
    """Count sole/tied #1 per primary participant strictly on non-noisy rankable cases."""
    counts: dict[str, list[int]] = {}
    for g in groups:
        if g.get("section_id") != sid or g.get("kind") != "unmodified":
            continue
        pol = g.get("ranking_policy", {})
        if not pol.get("allow_unified_ranking") or g.get("startup_dominated_unranked"):
            continue
        primaries = [e for e in g.get("entries", []) if e["participant"]["role"] == "primary"]
        if any((e.get("rank") or {}).get("uncertain_noise") for e in primaries):
            continue
        for e in primaries:
            rk = e.get("rank") or {}
            if rk.get("rank") == 1 and not rk.get("solo_primary"):
                pid = e["participant"]["participant_id"]
                slot = counts.setdefault(pid, [0, 0])
                slot[1 if rk.get("tied_in_band") else 0] += 1
    return {pid: (v[0], v[1]) for pid, v in counts.items()}


def _fmt_host_tel(tel: dict[str, Any] | None) -> str:
    if not tel:
        return "—"
    bits = [
        f"load={tel.get('loadavg_1m_pre')}→{tel.get('loadavg_1m_post')}",
        f"stealΔ={tel.get('pinned_cpu_steal_ticks_delta', 0)}",
        f"otherCPU={tel.get('other_cpus_busy_pct', 0)}%",
    ]
    if tel.get("cgroup_throttled_usec_delta"):
        bits.append(f"thr={tel['cgroup_throttled_usec_delta']}us")
    if tel.get("flags"):
        bits.append("[" + ",".join(tel["flags"]) + "]")
    return ", ".join(bits)


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    mode = report.get("mode", "smoke")
    is_formal = bool(report.get("is_formal"))
    machine = report.get("machine", {})
    proto = report.get("protocol", {})
    startup = report.get("startup_overhead_probe", {})
    gid = report.get("gordon_identity") or {}

    lines.append("# Upstream Benchmark Local Comparison Report")
    lines.append("")
    if not is_formal:
        lines.append(f"> **WARNING ({mode.upper()} MODE):** {report.get('disclaimer', 'Not a formal benchmark run.')}")
        lines.append("")
    errata = report.get("errata_display") or {}
    if errata.get("refreshed_items"):
        note = errata.get("note") or (
            f"{errata['refreshed_items']} descriptive disclosure label(s) refreshed from "
            "the current registry for display; raw timing samples, RSS/minflt, rankings, and original runner_sha256 "
            "are strictly recomputed and unchanged from the input measurement JSON."
        )
        lines.append(f"> **Errata Display Note:** {note}")
        lines.append("")

    # 1. Protocol & Host Summary
    lines.append("## 1. Measurement Protocol & Host Summary")
    lines.append("")
    lines.append("| Parameter | Value |")
    lines.append("|---|---|")
    lines.append(f"| Run Mode | `{mode}` (`is_formal={is_formal}`) |")
    lines.append(f"| Timestamp (UTC) | `{machine.get('utc', '—')}` |")
    lines.append(f"| Platform / Arch | `{machine.get('platform', '—')}` (`{machine.get('arch', '—')}`) |")
    lines.append(f"| CPU Model | {_md_esc(machine.get('cpu_model'))} ({machine.get('logical_cpus', '—')} logical CPUs) |")
    lines.append(f"| Pinned CPU / ASLR | `{machine.get('pinned_cpus', [])}` (single-core={machine.get('single_core_pinned')}) · default OS ASLR=`{machine.get('aslr_default_va_space')}` |")
    lines.append(f"| Clock / RSS / Faults | `{proto.get('clock', '—')}` / `{machine.get('rss_method', '—')}` (captures median of per-run peak `ru_maxrss` & median `ru_minflt`) |")
    if startup.get("available"):
        lines.append(
            f"| Startup Reference (`true`, n={startup.get('runs')}, NEVER subtracted) | "
            f"median **{_fmt_ms(startup.get('median_ms'))} ms** "
            f"(IQR {_fmt_ms((startup.get('stats', {}).get('iqr_ns') or 0) / 1e6)} ms; "
            f"dynamic `true` RSS floor {startup.get('noop_maxrss_kib') or '—'} KiB) |"
        )
    lines.append(
        f"| Rounds | fixed warmups=`{proto.get('warmups')}`, measured=`{proto.get('runs')}`, "
        f"adaptive=`{proto.get('adaptive_runs')}`, order=`{proto.get('order')}` |"
    )
    lines.append(f"| Tie & Noise Rule | `{proto.get('tie_rule', {}).get('formula', '3% or 2*IQR')}` |")
    if gid.get("gordon_sha256") or gid.get("gordonc_sha256") or gid.get("gordon_source_git_sha"):
        g_s = f"{gid['gordon_sha256'][:16]}…" if gid.get("gordon_sha256") else "unset"
        gc_s = f"{gid['gordonc_sha256'][:16]}…" if gid.get("gordonc_sha256") else "unset"
        lines.append(
            f"| Gordon Identity | `gordon` `{g_s}` / "
            f"`gordonc` `{gc_s}` · "
            f"source Git SHA `{_md_esc(gid.get('gordon_source_git_sha') or 'unset')}` |"
        )
    lines.append(f"| Runner Integrity | `intact={report.get('runner_intact')}` |")
    lines.append("")
    lines.append(
        "**Separation Policy:** Track 1 (5 codegen cases), Track 2 (8 stdlib/app-port cases + `json_strict`), "
        "CLBG (4 strict-1:1 + unranked `binary-trees` + `binary-trees-arena`), and diagnostic controls are "
        "**never combined into a cross-track geometric mean**. Primary rankings include `gordon-native` and "
        "pinned latest default releases only; Gordon `llvm`/`c`, historical repro versions, diagnostics, "
        "original reference C (`clang`), and Tier C claims stay isolated."
    )
    lines.append("")

    # Shared read-only fixtures
    fixtures: list[dict[str, Any]] = []
    for sdata in report.get("sections", {}).values():
        for fx in sdata.get("shared_fixtures", []):
            if fx not in fixtures:
                fixtures.append(fx)
    if fixtures:
        lines.append("**Shared Read-Only Fixtures (Verified Pre & Post Run):**")
        for fx in fixtures:
            lines.append(f"- `{_md_esc(fx.get('path'))}` — `{fx.get('bytes')}` B, SHA-256 `{fx.get('sha256')}`")
            if fx.get("bytes") == 7827791:
                lines.append(
                    "  - *Provenance:* Grace original 100,000-record JSON (`7,827,791 B`); Ichor reuses this existing "
                    "file when present (generating from scratch with Ichor produces `7,716,681 B`)."
                )
        lines.append("")

    # 2. Track-Separated Section Leaderboards (NO cross-track geomean!)
    lines.append("## 2. Track-Separated Summaries & Primary Leaderboards")
    lines.append("")
    sections = report.get("sections", {})
    for sid, sdata in sections.items():
        lines.append(f"### {sdata.get('title', sid)} (`{sid}`)")
        lines.append("")
        rankable = sdata.get("rankable_unmodified_cases", [])
        obs_only = sdata.get("observation_only_cases", [])
        common = sdata.get("common_rankable_cases", [])
        sec_unmod = [g for g in report.get("groups", []) if g.get("section_id") == sid and g.get("kind") == "unmodified"]
        active_ranked = [
            g["case"] for g in sec_unmod
            if g.get("ranking_policy", {}).get("allow_unified_ranking")
            and not g.get("startup_dominated_unranked")
            and sum(1 for e in g.get("entries", []) if e.get("valid_for_ranking") and e["participant"]["role"] == "primary") >= 2
        ]
        solo_or_unranked = [c for c in rankable if c not in active_ranked]
        parts = [f"actively ranked: **{len(active_ranked)}**" + (f" [`{', '.join(active_ranked)}`]" if active_ranked else "")]
        if solo_or_unranked:
            parts.append(f"unranked/solo-primary: **{len(solo_or_unranked)}** [`{', '.join(solo_or_unranked)}`]")
        parts.append(f"observation-only / no unified rank: **{len(obs_only)}**" + (f" [`{', '.join(obs_only)}`]" if obs_only else ""))
        lines.append(f"- Unmodified cases: **{sdata.get('total_unmodified_cases', 0)}** ({'; '.join(parts)})")
        if sdata.get("variant_cases"):
            lines.append(f"- Isolated variants: `{', '.join(sdata['variant_cases'])}`")
        lines.append("")

        lb = sdata.get("primary_leaderboard", [])
        if lb:
            has_uncertain_common = any(r.get("case_uncertain", 0) > 0 for r in lb)
            clean_r1 = _clean_rank1_counts(report.get("groups", []), sid) if has_uncertain_common else None
            if has_uncertain_common:
                lines.append(
                    f"**Observed Intersection Geomean (Unranked — Underlying High-Noise Uncertainty)** "
                    f"(`{len(common)}` cases: `{', '.join(common)}`; baseline `{sdata.get('baseline_participant')}` = `1.00x`; "
                    f"headline `#1/#2` ranks suppressed because ≥1 common case exhibits high-noise overlap; "
                    f"`Case #1` counts cover non-noisy cases only):"
                )
            else:
                lines.append(
                    f"**Primary Rankable Intersection Geomean** (`{len(common)}` cases: `{', '.join(common)}`; "
                    f"baseline `{sdata.get('baseline_participant')}` = `1.00x`, anchor-bounded ≤3% ties across all ranks):"
                )
            lines.append("")
            lines.append("| Rank | Participant | Version | Coverage | Geomean (ms) | Ratio vs Base | Case #1 (Sole/Tied) | Uncertain Cases |")
            lines.append("|---|---|---|---:|---:|---:|---:|---:|")
            for row in lb:
                rk_disp = "obs (noisy)" if has_uncertain_common else f"**{row['rank_label']}**"
                if clean_r1 is not None:
                    r1_sole, r1_tied = clean_r1.get(row["participant_id"], (0, 0))
                else:
                    r1_sole, r1_tied = row["case_rank1_sole"], row["case_rank1_tied"]
                lines.append(
                    f"| {rk_disp} | `{_md_esc(row['display_name'])}` | "
                    f"{_md_esc(row.get('version'))} | {_md_esc(row.get('coverage_label'))} | "
                    f"{_fmt_ms(row['geomean_ms'])} | {_fmt_ratio(row['geomean_ratio_vs_baseline'])} | "
                    f"{r1_sole} / {r1_tied} | {row.get('case_uncertain', 0)} |"
                )
            lines.append("")
        else:
            lines.append(
                "_No unified headline geomean for this section (0 strictly comparable common cases across default compilers; "
                "see per-case measurements & same-work diagnostics in Section 4)._"
            )
            lines.append("")

        # Pairwise head-to-head vs gordon-native strictly split by full-denominator vs partial-subset coverage!
        pw = sdata.get("pairwise_vs_gordon_native", {})
        partial_rows: list[tuple[str, dict[str, Any]]] = []
        for role_key, title in (
            ("primary", "Pairwise vs `gordon-native` — Primary Peers (Full Rankable Denominator)"),
            ("historical", "Pairwise vs `gordon-native` — Historical Repro Versions (Full Denominator, Isolated)"),
            ("reference", "Pairwise vs `gordon-native` — Original Reference C (Full Denominator, Isolated)"),
            ("auxiliary", "Pairwise vs `gordon-native` — Gordon Auxiliary Backends (Full Denominator, Isolated)"),
            ("diagnostic", "Pairwise vs `gordon-native` — Diagnostics (Full Denominator, Isolated)"),
        ):
            rows = pw.get(role_key, [])
            if not rows:
                continue
            full_rows = [r for r in rows if r["common_cases"] == r["total_rankable"]]
            for r in rows:
                if r["common_cases"] < r["total_rankable"]:
                    partial_rows.append((role_key, r))
            if not full_rows:
                continue
            lines.append(f"**{title}**")
            lines.append("")
            lines.append("| Participant | Version / Tag | Common | Gordon Faster | Tie | Uncertain | Peer Faster | Geomean Peer/Gordon |")
            lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
            for r in full_rows:
                ver = r.get("version") or "—"
                if r.get("source_tag") and r.get("reported_version") and r["source_tag"].lstrip("v") != r["reported_version"].lstrip("v"):
                    ver = f"{r['source_tag']} (CLI {r['reported_version']})"
                lines.append(
                    f"| `{_md_esc(r['display_name'])}` | {_md_esc(ver)} | "
                    f"{r['common_cases']}/{r['total_rankable']} | {r['gordon_native_faster']} | "
                    f"{r['ties']} | {r.get('uncertain_noise', 0)} | {r['peer_faster']} | "
                    f"{_fmt_ratio(r['geomean_peer_over_gordon'])} |"
                )
            lines.append("")
        if partial_rows:
            lines.append(
                "**Partial-Subset Diagnostics (Excluded from Full-Denominator Geomean Summary — See Section 4 Per-Case Tables)**"
            )
            lines.append("")
            lines.append("| Participant | Role | Covered Cases | Gordon Faster | Tie | Uncertain | Peer Faster | Note |")
            lines.append("|---|---|---|---:|---:|---:|---:|---|")
            for role_key, r in partial_rows:
                cnames = ", ".join(r.get("common_case_names") or []) or "—"
                lines.append(
                    f"| `{_md_esc(r['display_name'])}` | `{role_key}` | "
                    f"{r['common_cases']}/{r['total_rankable']} (`{_md_esc(cnames)}`) | "
                    f"{r['gordon_native_faster']} | {r['ties']} | {r.get('uncertain_noise', 0)} | "
                    f"{r['peer_faster']} | Subset geomean omitted (different denominator) |"
                )
            lines.append("")

    # 3. Gordon Auxiliary Backend Breakdown
    any_gb = any(s.get("gordon_backends") for s in sections.values())
    if any_gb:
        lines.append("## 3. Gordon Backend Breakdown (`gordon-native` vs `gordon-llvm` / `gordon-c`, Auxiliary)")
        lines.append("")
        lines.append("_LLVM and C backends are auxiliary diagnostics only and never replace `gordon-native` in primary rankings._")
        lines.append("")
        for sid, sdata in sections.items():
            brows = sdata.get("gordon_backends", [])
            if not brows:
                continue
            lines.append(f"### `{sid}` Backends")
            lines.append("")
            lines.append("| Case | Kind | `native` (ms) | `llvm` (ms) | LLVM vs native | `c` (ms) | C vs native | Native Med Peak RSS (MiB) | Native Tag |")
            lines.append("|---|---|---:|---:|---|---:|---|---:|---|")
            for row in brows:
                bm = row["backends"]
                nat, llv, cb = bm.get("native", {}), bm.get("llvm", {}), bm.get("c", {})
                klbl = row["kind"] + (f":{row['variant_id']}" if row.get("variant_id") else "")
                n_ms = _fmt_ms(nat.get("median_ms")) if nat.get("measured_valid") else ("INVALID" if nat else "—")
                l_ms = _fmt_ms(llv.get("median_ms")) if llv.get("measured_valid") else ("INVALID" if llv else "—")
                c_ms = _fmt_ms(cb.get("median_ms")) if cb.get("measured_valid") else ("INVALID" if cb else "—")
                lines.append(
                    f"| `{row['case']}` | `{klbl}` | {n_ms} | {l_ms} | {_fmt_verdict(llv.get('vs_gordon_native'))} | "
                    f"{c_ms} | {_fmt_verdict(cb.get('vs_gordon_native'))} | {_fmt_rss(nat.get('peak_rss_mib'))} | "
                    f"`{_md_esc(nat.get('work_tag'))}` |"
                )
            lines.append("")

    # 4. Per-Case Detailed Tables (Grouped Cleanly by Section; HW vs SW Split Where Required)
    lines.append("## 4. Per-Case Measurements, Work Parity & Host Telemetry (All Cases Retained)")
    lines.append("")
    for sid, sdata in sections.items():
        sec_groups = [g for g in report.get("groups", []) if g.get("section_id") == sid]
        if not sec_groups:
            continue
        lines.append(f"### Section: {sdata.get('title', sid)}")
        lines.append("")
        for g in sec_groups:
            pol = g.get("ranking_policy", {})
            eq = g.get("equivalence", {})
            kind_lbl = g["kind"] + (f":{g['variant_id']}" if g.get("variant_id") else "")
            lines.append(
                f"#### `{g['suite']}` / `{g['case']}` (`{kind_lbl}` · w={g['warmups']}/r={g['runs']} · "
                f"oracle=`{(eq.get('oracle_sha256') or '—')[:12]}` · host: {_fmt_host_tel(g.get('host_telemetry'))})"
            )
            if pol.get("policy_note"):
                lines.append(f"_{pol['policy_note']}_")
            if g.get("startup_dominated_unranked"):
                lines.append("_**Group Unranked:** At least one primary entry is <10 ms or startup-overhead-dominated; whole group omitted from ranking._")
            lines.append("")
            _render_case_entries(lines, g, pol)

    # 5. Coverage, Unranked & Disqualified Audit
    lines.append("## 5. Coverage, Unranked-Caveat & Disqualified Audit")
    lines.append("")
    lines.append("| Section | Participant | Role | Coverage Breakdown | Mismatch | Failed |")
    lines.append("|---|---|---|---|---:|---:|")
    for sid, sdata in sections.items():
        for pid, cov in sdata.get("coverage", {}).items():
            lines.append(
                f"| `{sid}` | `{_md_esc(cov['display_name'])}` | `{cov['role']}` | "
                f"{_md_esc(cov['coverage_label'])} | {cov['mismatch_unmodified']} | {cov['failed_unmodified']} |"
            )
    lines.append("")

    disq_rows = [
        (g, e)
        for g in report.get("groups", [])
        for e in g["entries"]
        if g["kind"] == "non_comparable" or e["disqualified_reasons"] or e.get("exclude_from_ranking")
    ]
    if disq_rows:
        lines.append("### Non-Comparable, Unranked-Caveat & Disqualified Entries (Failed/Mismatched Scores Suppressed)")
        lines.append("")
        lines.append("| Suite | Case | Kind | Participant | Equiv | Reason / Caveat | Stdout SHA-256 | Preview |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for g, e in disq_rows:
            reason = "; ".join(e["disqualified_reasons"]) or (e.get("unranked_reason") or e.get("reason") or "—")
            lines.append(
                f"| `{g['suite']}` | `{g['case']}` | `{g['kind']}` | `{_md_esc(e['participant']['display_name'])}` | "
                f"`{e['equivalence_status']}` | {_md_esc(reason)} | `{(e.get('stdout_sha256') or '—')[:16]}` | "
                f"`{_md_esc((e.get('stdout_preview') or '')[:70])}` |"
            )
        lines.append("")

    next_sec = 6
    tier_c = report.get("tier_c_upstream_references", [])
    if tier_c:
        lines.append(f"## {next_sec}. Tier C — Cross-Host Upstream References (Strictly Unranked)")
        next_sec += 1
        lines.append("")
        lines.append("> Do NOT compute speedup ratios or rank remote-host claims against local timings.")
        lines.append("")
        lines.append("| Suite | Case | Participant | Version | Claimed (ms) | Host Note | Reason |")
        lines.append("|---|---|---|---|---:|---|---|")
        for it in tier_c:
            lines.append(
                f"| `{it['suite']}` | `{it['case']}` | `{_md_esc(it['participant']['display_name'])}` | "
                f"{_md_esc(it.get('version') or it.get('revision'))} | {_fmt_ms(it.get('upstream_claimed_ms'))} | "
                f"{_md_esc(it.get('upstream_host_note'))} | {_md_esc(it.get('reason'))} |"
            )
        lines.append("")

    lines.append(f"## {next_sec}. Portable Provenance, Versions & Path-Independent Digests")
    lines.append("")
    lines.append("| Suite | Case | Participant | Tag / CLI Ver | Args | Source SHA-256 | Binary SHA-256 | License |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for g in report.get("groups", []):
        for e in g["entries"]:
            ver_parts = []
            if e.get("source_tag"):
                ver_parts.append(f"tag:{e['source_tag']}")
            if e.get("reported_version"):
                ver_parts.append(f"cli:{e['reported_version']}")
            if not ver_parts and e.get("version"):
                ver_parts.append(str(e["version"]))
            src_sha = (e["hashes"]["sources"][0].get("sha256") or "—")[:16] if e["hashes"].get("sources") else "—"
            bin_sha = (e["hashes"].get("binary_sha256") or "—")[:16]
            args_s = " ".join(e.get("argv_args") or []) or "—"
            lines.append(
                f"| `{g['suite']}` | `{g['case']}` | `{_md_esc(e['participant']['display_name'])}` | "
                f"{_md_esc(' / '.join(ver_parts) or '—')} | `{_md_esc(args_s)}` | "
                f"`{src_sha}` | `{bin_sha}` | {_md_esc(e.get('license'))} |"
            )
    lines.append("")
    return "\n".join(lines) + "\n"


def _render_case_entries(lines: list[str], g: dict[str, Any], pol: dict[str, Any]) -> None:
    if pol.get("group_by_hw_tier"):
        for tier_key, title in (("hardware", "Hardware / SIMD Tier"), ("software", "Software / Scalar Tier"), (None, "Other")):
            subset = [e for e in g["entries"] if e.get("hw_tier") == tier_key]
            if not subset:
                continue
            lines.append(f"**{title}** _(no unified ranking across HW vs SW)_")
            lines.append("")
            _emit_entry_table(lines, subset, show_rank=False, show_vs=False)
    else:
        show_rank = bool(pol.get("allow_unified_ranking")) and not bool(g.get("startup_dominated_unranked"))
        show_vs = not bool(pol.get("absolute_only"))
        has_noisy_primary = show_rank and any(
            (e.get("rank") or {}).get("uncertain_noise")
            for e in g["entries"]
            if e["participant"]["role"] == "primary"
        )
        if has_noisy_primary:
            lines.append(
                "_**High-Noise Uncertainty:** One or more primary entries exhibit high-noise overlap; "
                "automated order is shown only as traceable observation (`obs (auto: ...)`) and is **not** a stable ranking verdict._"
            )
            lines.append("")
        _emit_entry_table(lines, g["entries"], show_rank=show_rank, show_vs=show_vs, noisy_group=has_noisy_primary)


def _emit_entry_table(
    lines: list[str],
    entries: list[dict[str, Any]],
    *,
    show_rank: bool,
    show_vs: bool,
    noisy_group: bool = False,
) -> None:
    hdr = ["Participant", "Role"]
    sep = ["---", "---"]
    if show_rank:
        hdr.append("Rank" if not noisy_group else "Order (Obs)")
        sep.append("---")
    hdr.extend(["Median (ms)", "IQR (ms / %)", "Min–Max (ms)", "Med Peak RSS (MiB)", "Med MinFlt"])
    sep.extend(["---:", "---:", "---:", "---:", "---:"])
    if show_vs:
        hdr.append("vs `gordon-native`")
        sep.append("---")
    hdr.extend(["Work / Parity Tag", "Equiv", "Flags / Disqualification"])
    sep.extend(["---", "---", "---"])
    lines.append("| " + " | ".join(hdr) + " |")
    lines.append("|" + "|".join(sep) + "|")

    for e in entries:
        p = e["participant"]
        st = e["stats"]
        valid = bool(e.get("measured_valid"))
        med_s = _fmt_ms(e["median_ms"]) if valid else ("INVALID" if e["disqualified_reasons"] else "—")
        iqr_s = (
            f"{_fmt_ms((st['iqr_ns'] or 0) / 1e6)} ({_fmt_pct(st['iqr_pct'])})"
            if valid and st.get("iqr_ns") is not None else "—"
        )
        mm_s = (
            f"{_fmt_ms((st['min_ns'] or 0) / 1e6)}–{_fmt_ms((st['max_ns'] or 0) / 1e6)}"
            if valid and st.get("min_ns") is not None else "—"
        )
        row = [f"`{_md_esc(p['display_name'])}`", f"`{p['role']}`"]
        if show_rank:
            if e.get("rank"):
                lbl = e["rank"]["rank_label"]
                rk = f"obs (auto: {lbl})" if noisy_group else f"**{lbl}**"
            elif e.get("exclude_from_ranking"):
                rk = "**UNRANKED**"
            elif not valid:
                rk = "N/A"
            else:
                rk = "—"
            row.append(rk)
        row.extend([med_s, iqr_s, mm_s, _fmt_rss(e.get("peak_rss_mib") if valid else None), _fmt_int(e.get("median_minflt") if valid else None)])
        if show_vs:
            row.append(_fmt_verdict(e.get("vs_gordon_native")) if valid else "—")
        row.extend([
            f"`{_md_esc(e.get('work_tag'))}`",
            f"`{e['equivalence_status']}`",
            _md_esc(_fmt_flags(e["flags"], e["disqualified_reasons"])),
        ])
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")
