"""Self-contained offline HTML benchmark report generator."""

from __future__ import annotations

import html
from typing import Any

from .svg_charts import (
    svg_case_bars_chart,
    svg_dispersion_plot,
    svg_geomean_chart,
    svg_gordon_backends_chart,
)


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else "—"), quote=True)


def _fmt_ms(ms: float | None) -> str:
    if ms is None:
        return "—"
    if ms < 1.0:
        return f"{ms:.3f}"
    if ms < 100.0:
        return f"{ms:.2f}"
    return f"{ms:.1f}"


def _fmt_rss(mib: float | None) -> str:
    return f"{mib:.2f}" if mib is not None else "N/A"


def _fmt_ratio(val: float | None) -> str:
    return f"{val:.2f}x" if val is not None else "—"


def _badge(text: str, cls: str) -> str:
    return f'<span class="badge badge-{cls}">{_esc(text)}</span>'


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


def _verdict_badge(vs: dict[str, Any] | None) -> str:
    if not vs:
        return "—"
    v = vs.get("verdict")
    if v == "baseline":
        return _badge("Baseline 1.00x", "blue")
    if v in ("tie_3pct_and_noise", "tie_within_3pct", "tie_within_noise"):
        lbl = "Tie ≤3%" if v == "tie_within_3pct" else ("Tie Noise" if v == "tie_within_noise" else "Tie ≤3% & Noise")
        return _badge(lbl, "amber")
    if v == "inconclusive_high_noise":
        return _badge("Uncertain (Noise)", "amber")
    if v and v.startswith("suppressed_"):
        return _badge(v.replace("suppressed_", "No Ratio: "), "gray")
    if v == "faster":
        return _badge(f"Faster {_fmt_ratio(vs.get('speedup_a_over_b'))}", "green")
    if v == "slower":
        return _badge(f"Slower {_fmt_ratio(vs.get('ratio'))}", "red")
    return _esc(v)


def render_html(report: dict[str, Any]) -> str:
    mode = report.get("mode", "smoke")
    is_formal = bool(report.get("is_formal"))
    machine = report.get("machine", {})
    proto = report.get("protocol", {})
    startup = report.get("startup_overhead_probe", {})
    sections = report.get("sections", {})
    groups = report.get("groups", [])
    gid = report.get("gordon_identity") or {}

    banner_html = ""
    if not is_formal:
        banner_html = f'<div class="banner banner-warn"><strong>{_esc(mode.upper())} RUN:</strong> {_esc(report.get("disclaimer"))}</div>'
    errata = report.get("errata_display") or {}
    if errata.get("refreshed_items"):
        note = errata.get("note") or (
            f"{errata['refreshed_items']} descriptive disclosure label(s) refreshed from the current registry; "
            "raw timing samples, RSS/minflt, rankings, and original runner_sha256 are unchanged from input JSON."
        )
        banner_html += f'<div class="note"><strong>Errata Display Note:</strong> {_esc(note)}</div>'

    gid_html = ""
    if gid.get("gordon_sha256") or gid.get("gordonc_sha256") or gid.get("gordon_source_git_sha"):
        g_s = f"{gid['gordon_sha256'][:16]}…" if gid.get("gordon_sha256") else "unset"
        gc_s = f"{gid['gordonc_sha256'][:16]}…" if gid.get("gordonc_sha256") else "unset"
        gid_html = (
            f"<div class='note'><strong>Gordon Identity:</strong> "
            f"<code>gordon</code> <code>{_esc(g_s)}</code> · "
            f"<code>gordonc</code> <code>{_esc(gc_s)}</code> · "
            f"Source Git SHA: <code>{_esc(gid.get('gordon_source_git_sha') or 'unset')}</code></div>"
        )

    sec_blocks: list[str] = []
    for sid, sdata in sections.items():
        lb = sdata.get("primary_leaderboard", [])
        lb_html = ""
        if lb:
            has_uncertain_common = any(r.get("case_uncertain", 0) > 0 for r in lb)
            clean_r1 = _clean_rank1_counts(groups, sid) if has_uncertain_common else None
            lb_note = (
                "<p class='muted'><strong>Observed Intersection Geomean (Unranked):</strong> "
                "≥1 underlying common case has high-noise uncertainty; headline ranks are suppressed "
                "and <code>Case #1</code> counts cover non-noisy cases only.</p>"
                if has_uncertain_common
                else ""
            )
            row_strs: list[str] = []
            for r in lb:
                if clean_r1 is not None:
                    r1_sole, r1_tied = clean_r1.get(r["participant_id"], (0, 0))
                else:
                    r1_sole, r1_tied = r["case_rank1_sole"], r["case_rank1_tied"]
                row_strs.append(
                    f"<tr><td>{'obs (noisy)' if has_uncertain_common else '<strong>' + _esc(r['rank_label']) + '</strong>'}</td>"
                    f"<td><code>{_esc(r['display_name'])}</code></td>"
                    f"<td>{_esc(r.get('version') or '—')}</td>"
                    f"<td>{_esc(r.get('coverage_label'))}</td>"
                    f"<td class='num'>{_fmt_ms(r['geomean_ms'])}</td>"
                    f"<td class='num'><strong>{_fmt_ratio(r['geomean_ratio_vs_baseline'])}</strong></td>"
                    f"<td class='num'>{r1_sole} / {r1_tied}</td>"
                    f"<td class='num'>{r.get('case_uncertain', 0)}</td></tr>"
                )
            trs = "".join(row_strs)
            lb_html = (
                lb_note
                + "<table><thead><tr><th>Rank</th><th>Participant</th><th>Version</th><th>Coverage</th>"
                "<th class='num'>Geomean (ms)</th><th class='num'>Ratio vs Base</th>"
                "<th class='num'>Case #1 (Sole/Tied)</th><th class='num'>Uncertain Cases</th></tr></thead>"
                f"<tbody>{trs}</tbody></table>"
            )
        else:
            lb_html = "<p class='muted'>No unified headline geomean for this section (mixed work or observation-only cases).</p>"

        gm_svg = svg_geomean_chart(sid, sdata)
        bar_svg = svg_case_bars_chart(sid, groups)
        rankable = sdata.get("rankable_unmodified_cases", [])
        sec_unmod = [g for g in groups if g.get("section_id") == sid and g.get("kind") == "unmodified"]
        active_ranked = [
            g["case"] for g in sec_unmod
            if g.get("ranking_policy", {}).get("allow_unified_ranking")
            and not g.get("startup_dominated_unranked")
            and sum(1 for e in g.get("entries", []) if e.get("valid_for_ranking") and e["participant"]["role"] == "primary") >= 2
        ]
        solo_or_unranked = [c for c in rankable if c not in active_ranked]
        solo_s = f", unranked/solo: {len(solo_or_unranked)}" if solo_or_unranked else ""
        sec_blocks.append(
            f"<section class='card sec-block' data-section='{_esc(sid)}'>"
            f"<h3>{_esc(sdata.get('title', sid))} <code>{_esc(sid)}</code></h3>"
            f"<p class='muted'>Unmodified: {sdata.get('total_unmodified_cases', 0)} "
            f"(actively ranked: {len(active_ranked)}{solo_s}, "
            f"observation-only: {len(sdata.get('observation_only_cases', []))}) · "
            f"Variants: {len(sdata.get('variant_cases', []))}</p>"
            f"{f'<div class=\"chart-wrap\">{gm_svg}</div>' if gm_svg else ''}"
            f"{lb_html}"
            f"{f'<div class=\"chart-wrap\">{bar_svg}</div>' if bar_svg else ''}"
            "</section>"
        )

    # Gordon auxiliary backends section
    gb_rows = []
    for sid, sdata in sections.items():
        for br in sdata.get("gordon_backends", []):
            bm = br["backends"]
            nat, llv, cb = bm.get("native", {}), bm.get("llvm", {}), bm.get("c", {})
            klbl = br["kind"] + (f":{br['variant_id']}" if br.get("variant_id") else "")
            gb_rows.append(
                f"<tr><td><code>{_esc(sid)}</code></td><td><code>{_esc(br['case'])}</code></td><td><code>{_esc(klbl)}</code></td>"
                f"<td class='num'>{_fmt_ms(nat.get('median_ms')) if nat.get('measured_valid') else ('N/A (DISQ)' if nat else 'N/A')}</td>"
                f"<td class='num'>{_fmt_ms(llv.get('median_ms')) if llv.get('measured_valid') else ('N/A (DISQ)' if llv else 'N/A')}</td>"
                f"<td>{_verdict_badge(llv.get('vs_gordon_native'))}</td>"
                f"<td class='num'>{_fmt_ms(cb.get('median_ms')) if cb.get('measured_valid') else ('N/A (DISQ)' if cb else 'N/A')}</td>"
                f"<td>{_verdict_badge(cb.get('vs_gordon_native'))}</td>"
                f"<td class='num'>{_fmt_rss(nat.get('peak_rss_mib') if nat.get('measured_valid') else None)}</td></tr>"
            )
    gb_html = ""
    if gb_rows:
        gb_svg = svg_gordon_backends_chart(report)
        gb_html = (
            "<section class='card'><h2>Gordon Auxiliary Backend Breakdown (native vs llvm / c)</h2>"
            f"{f'<div class=\"chart-wrap\">{gb_svg}</div>' if gb_svg else ''}"
            "<table><thead><tr><th>Section</th><th>Case</th><th>Kind</th><th class='num'>native (ms)</th>"
            "<th class='num'>llvm (ms)</th><th>LLVM vs native</th><th class='num'>c (ms)</th>"
            "<th>C vs native</th><th class='num'>native Med Peak RSS (MiB)</th></tr></thead>"
            f"<tbody>{''.join(gb_rows)}</tbody></table></section>"
        )

    # Full inventory table
    inv_rows = []
    for g in groups:
        sid = g.get("section_id", "")
        pol = g.get("ranking_policy", {})
        kt = g["kind"] + (f":{g['variant_id']}" if g.get("variant_id") else "")
        has_noisy_primary = bool(pol.get("allow_unified_ranking")) and any(
            (e.get("rank") or {}).get("uncertain_noise")
            for e in g["entries"]
            if e["participant"]["role"] == "primary"
        )
        for e in g["entries"]:
            p = e["participant"]
            st = e["stats"]
            valid = bool(e.get("measured_valid"))
            if e.get("rank"):
                lbl = e["rank"]["rank_label"]
                rk_s = f"obs (auto: {lbl})" if has_noisy_primary else lbl
            elif e.get("exclude_from_ranking"):
                rk_s = "UNRANKED"
            elif g.get("startup_dominated_unranked"):
                rk_s = "N/A (startup)"
            elif not pol.get("allow_unified_ranking"):
                rk_s = "N/A (obs)"
            else:
                rk_s = "N/A"
            iqr_s = f"{st['iqr_pct']:.1f}%" if valid and st.get("iqr_pct") is not None else "N/A"
            rss_s = _fmt_rss(e.get("peak_rss_mib") if valid else None)
            flt_s = f"{e['median_minflt']:,}" if valid and e.get("median_minflt") is not None else "N/A"
            badges = []
            if e["disqualified_reasons"]:
                badges.append(_badge("DISQ: " + "; ".join(e["disqualified_reasons"]), "red"))
            if e.get("hw_tier"):
                badges.append(_badge("HW" if e["hw_tier"] == "hardware" else "SW", "blue"))
            if e.get("work_tag"):
                badges.append(_badge(e["work_tag"], "purple" if e.get("work_class") != "standard" else "gray"))
            eq_cls = "green" if e["equivalence_status"] in ("pass", "consensus_pass") else "red"
            rk_cell = _esc(rk_s) if has_noisy_primary else f"<strong>{_esc(rk_s)}</strong>"
            inv_rows.append(
                f"<tr data-section='{_esc(sid)}'>"
                f"<td><code>{_esc(sid)}</code></td><td><code>{_esc(g['case'])}</code></td><td><code>{_esc(kt)}</code></td>"
                f"<td><code>{_esc(p['display_name'])}</code></td><td><code>{_esc(p['role'])}</code></td>"
                f"<td>{rk_cell}</td>"
                f"<td class='num'>{_fmt_ms(e['median_ms']) if valid else ('INVALID' if e['disqualified_reasons'] else '—')}</td>"
                f"<td class='num'>{iqr_s}</td><td class='num'>{rss_s}</td><td class='num'>{flt_s}</td>"
                f"<td>{_verdict_badge(e.get('vs_gordon_native')) if valid else '—'}</td>"
                f"<td>{_badge(e['equivalence_status'], eq_cls)}</td>"
                f"<td>{' '.join(badges) if badges else '—'}</td></tr>"
            )

    # Workload Disclosures table
    discs = report.get("workload_disclosures", [])
    disc_rows = "".join(
        f"<tr><td><code>{_esc(d['suite'])}</code></td><td><code>{_esc(d['case'])}</code></td>"
        f"<td><code>{_esc(d['display_name'])}</code></td><td><code>{_esc(d['role'])}</code></td>"
        f"<td>{_badge(d['work_class'], 'purple' if d['work_class'] != 'standard' else 'gray')}</td>"
        f"<td><code>{_esc(d.get('work_tag'))}</code></td><td>{_esc(d.get('work_note'))}</td></tr>"
        for d in discs
    )
    disc_html = (
        "<section class='card'><h2>Workload Representation, HW/SW &amp; Algorithmic Parity Disclosures</h2>"
        "<table><thead><tr><th>Suite</th><th>Case</th><th>Participant</th><th>Role</th><th>Work Class</th>"
        "<th>Tag</th><th>Disclosure</th></tr></thead>"
        f"<tbody>{disc_rows}</tbody></table></section>"
    ) if discs else ""

    pills = "".join(f'<button class="pill" data-filter="{_esc(sid)}">{_esc(sid)}</button>' for sid in sections)
    total_unmod = sum(s.get("total_unmodified_cases", 0) for s in sections.values())
    total_entries = sum(len(g.get("entries", [])) for g in groups)
    startup_s = f"{_fmt_ms(startup.get('median_ms'))} ms" if startup.get("available") else "—"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Upstream Benchmark Local Comparison Report ({_esc(mode)})</title>
<style>
  :root {{ --bg:#f8fafc; --card:#fff; --text:#0f172a; --muted:#64748b; --border:#e2e8f0; --accent:#2563eb; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:24px; background:var(--bg); color:var(--text); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; line-height:1.5; font-size:14px; }}
  .container {{ max-width:1240px; margin:0 auto; }}
  h1 {{ margin:0 0 8px; font-size:24px; }} h2 {{ margin:0 0 12px; font-size:18px; border-bottom:1px solid var(--border); padding-bottom:6px; }} h3 {{ margin:0 0 8px; font-size:16px; }}
  code {{ background:#f1f5f9; padding:1px 5px; border-radius:4px; font-size:12.5px; }}
  .muted {{ color:var(--muted); }}
  .banner {{ padding:12px 16px; border-radius:8px; margin-bottom:16px; }} .banner-warn {{ background:#fef3c7; border:1px solid #f59e0b; color:#78350f; }}
  .note {{ background:#eff6ff; border-left:4px solid #3b82f6; padding:10px 12px; border-radius:4px; margin:10px 0 14px; font-size:13px; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:16px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:12px 14px; }}
  .kpi .k-label {{ font-size:11px; text-transform:uppercase; letter-spacing:0.04em; color:var(--muted); }} .kpi .k-val {{ font-size:18px; font-weight:700; margin-top:2px; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:18px 20px; margin-bottom:18px; overflow-x:auto; }}
  .filter-bar {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:14px; align-items:center; }}
  .pill {{ border:1px solid var(--border); background:#fff; padding:5px 12px; border-radius:999px; cursor:pointer; font-size:12.5px; }}
  .pill.active {{ background:var(--accent); color:#fff; border-color:var(--accent); }}
  table {{ width:100%; border-collapse:collapse; margin:10px 0 14px; font-size:12.5px; }}
  th, td {{ padding:6px 8px; border-bottom:1px solid var(--border); text-align:left; vertical-align:middle; }}
  th {{ background:#f8fafc; font-weight:600; color:#334155; white-space:nowrap; }}
  td.num, th.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  .badge {{ display:inline-block; padding:2px 6px; border-radius:999px; font-size:11px; font-weight:600; white-space:nowrap; margin:1px; }}
  .badge-blue {{ background:#dbeafe; color:#1d4ed8; }} .badge-green {{ background:#dcfce7; color:#15803d; }}
  .badge-amber {{ background:#fef3c7; color:#92400e; }} .badge-red {{ background:#fee2e2; color:#b91c1c; }}
  .badge-purple {{ background:#f3e8ff; color:#7e22ce; }} .badge-gray {{ background:#f1f5f9; color:#475569; }}
  .chart-wrap {{ margin:12px 0; overflow-x:auto; }} .chart-svg {{ width:100%; max-width:880px; height:auto; display:block; }}
  .svg-title {{ font-size:13px; font-weight:700; fill:#0f172a; }} .svg-case {{ font-size:12px; font-weight:700; fill:#1e293b; }}
  .svg-label {{ font-size:11.5px; fill:#1e293b; }} .svg-sublabel {{ font-size:11px; fill:#334155; }}
  .svg-val {{ font-size:10.5px; fill:#0f172a; font-variant-numeric:tabular-nums; }} .svg-tiny {{ font-size:10px; fill:#334155; }}
  .svg-axis {{ font-size:10.5px; fill:#64748b; }} .grid-line {{ stroke:#e2e8f0; stroke-width:1; }}
  .grid-base {{ stroke:#f59e0b; stroke-width:1.4; stroke-dasharray:4 3; }} .case-sep {{ stroke:#f1f5f9; stroke-width:1; }}
  .hidden {{ display:none !important; }}
</style>
</head>
<body>
<div class="container">
  <h1>Upstream Benchmark Local Comparison Report</h1>
  <p class="muted">
    UTC: <code>{_esc(machine.get('utc'))}</code> · Platform: <code>{_esc(machine.get('platform'))}</code> ·
    CPU: {_esc(machine.get('cpu_model'))} · Pinned: <code>{_esc(machine.get('pinned_cpus'))}</code> ·
    Default ASLR: <code>{_esc(machine.get('aslr_default_va_space'))}</code>
  </p>
  {banner_html}
  {gid_html}
  <div class="kpi-grid">
    <div class="kpi"><div class="k-label">Mode</div><div class="k-val">{_esc(mode.upper())}</div></div>
    <div class="kpi"><div class="k-label">Unmodified Cases</div><div class="k-val">{total_unmod}</div></div>
    <div class="kpi"><div class="k-label">Total Entries</div><div class="k-val">{total_entries}</div></div>
    <div class="kpi"><div class="k-label">Warmup / Runs</div><div class="k-val">{_esc(proto.get('warmups'))} / {_esc(proto.get('runs'))}</div></div>
    <div class="kpi"><div class="k-label">Startup Ref (true)</div><div class="k-val">{_esc(startup_s)}</div></div>
    <div class="kpi"><div class="k-label">RSS Method</div><div class="k-val" style="font-size:13px">{_esc(machine.get('rss_method'))}</div></div>
  </div>
  <div class="filter-bar"><strong class="muted">Section:</strong><button class="pill active" data-filter="ALL">All</button>{pills}</div>
  {''.join(sec_blocks)}
  {gb_html}
  {disc_html}
  <section class="card"><h2>Raw Primary Sample Dispersion</h2><div class="chart-wrap">{svg_dispersion_plot(report)}</div></section>
  <section class="card">
    <h2>Complete Case Inventory (All Cases Retained)</h2>
    <table><thead><tr>
      <th>Section</th><th>Case</th><th>Kind</th><th>Participant</th><th>Role</th><th>Rank</th>
      <th class="num">Median (ms)</th><th class="num">IQR%</th><th class="num">Med Peak RSS (MiB)</th><th class="num">Med MinFlt</th>
      <th>vs gordon-native</th><th>Equiv</th><th>Tags / Status</th>
    </tr></thead><tbody id="inv-body">{''.join(inv_rows)}</tbody></table>
  </section>
</div>
<script>
(function(){{
  var pills=document.querySelectorAll('.pill');
  pills.forEach(function(b){{b.addEventListener('click',function(){{
    pills.forEach(function(x){{x.classList.remove('active');}});b.classList.add('active');
    var f=b.getAttribute('data-filter');
    document.querySelectorAll('.sec-block').forEach(function(s){{s.classList.toggle('hidden',f!=='ALL'&&s.getAttribute('data-section')!==f);}});
    document.querySelectorAll('#inv-body tr').forEach(function(r){{r.classList.toggle('hidden',f!=='ALL'&&r.getAttribute('data-section')!==f);}});
  }});}});
}})();
</script>
</body>
</html>
"""
