"""Offline inline SVG charts for upstream_bench HTML reports."""

from __future__ import annotations

import html
from typing import Any

PALETTE = {
    "gordon-native": "#2563eb",
    "gordon-llvm": "#0ea5e9",
    "gordon-c": "#06b6d4",
    "grace": "#16a34a",
    "grace-0.2.17": "#86efac",
    "ichor": "#9333ea",
    "ichor-v0.1.0-llvm": "#d8b4fe",
    "blood": "#dc2626",
    "clang": "#64748b",
}
FALLBACK_COLORS = ["#ea580c", "#0d9488", "#ca8a04", "#db2777", "#4f46e5", "#475569"]


def _color_for(pid: str, idx: int = 0) -> str:
    low = pid.lower()
    if low in PALETTE:
        return PALETTE[low]
    for prefix, col in PALETTE.items():
        if low.startswith(prefix):
            return col
    return FALLBACK_COLORS[idx % len(FALLBACK_COLORS)]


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


def svg_geomean_chart(section_id: str, sdata: dict[str, Any]) -> str:
    """Only plotted when a section has a valid rankable intersection leaderboard."""
    lb = sdata.get("primary_leaderboard", [])
    if not lb:
        return ""
    ratios = [r["geomean_ratio_vs_baseline"] or 1.0 for r in lb]
    max_r = max(1.25, max(ratios) * 1.18)
    row_h, pad_l, pad_r, pad_t, pad_b, w = 34, 190, 140, 32, 34, 780
    h = pad_t + pad_b + row_h * len(lb)
    plot_w = w - pad_l - pad_r

    def x_of(val: float) -> float:
        return pad_l + (val / max_r) * plot_w

    has_uncertain = any(r.get("case_uncertain", 0) > 0 for r in lb)
    title_text = (
        f"{section_id} — Observed Intersection Geomean Ratio (Unranked: High-Noise Uncertainty)"
        if has_uncertain
        else f"{section_id} — Rankable Intersection Geomean Ratio (Baseline = 1.00x, lower is faster)"
    )
    parts = [
        f'<svg class="chart-svg" viewBox="0 0 {w} {h}" role="img" aria-label="Geomean for {_esc(section_id)}">',
        f'<text x="{pad_l}" y="18" class="svg-title">{_esc(title_text)}</text>',
        f'<rect x="{x_of(0.97):.1f}" y="{pad_t - 4}" width="{max(2.0, x_of(1.03) - x_of(0.97)):.1f}" height="{row_h * len(lb) + 6}" fill="#fef3c7" opacity="0.85"/>',
    ]
    for tk in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0):
        if tk <= max_r:
            tx = x_of(tk)
            cls = "grid-base" if tk == 1.0 else "grid-line"
            parts.append(f'<line x1="{tx:.1f}" y1="{pad_t - 4}" x2="{tx:.1f}" y2="{pad_t + row_h * len(lb) + 2}" class="{cls}"/>')
            parts.append(f'<text x="{tx:.1f}" y="{h - 10}" text-anchor="middle" class="svg-axis">{tk:.1f}x</text>')

    for i, row in enumerate(lb):
        y = pad_t + i * row_h
        ratio = row["geomean_ratio_vs_baseline"] or 1.0
        bw = max(2.0, x_of(ratio) - pad_l)
        col = _color_for(row["participant_id"], i)
        bar_lbl = _esc(row["display_name"]) if has_uncertain else f'#{_esc(row["rank_label"])} {_esc(row["display_name"])}'
        parts.append(f'<text x="{pad_l - 10}" y="{y + 20}" text-anchor="end" class="svg-label">{bar_lbl}</text>')
        parts.append(f'<rect x="{pad_l}" y="{y + 6}" width="{bw:.1f}" height="20" rx="4" fill="{col}" opacity="0.9"/>')
        parts.append(f'<text x="{pad_l + bw + 8:.1f}" y="{y + 20}" class="svg-val">{ratio:.2f}x ({_fmt_ms(row["geomean_ms"])} ms)</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def svg_case_bars_chart(section_id: str, groups: list[dict[str, Any]]) -> str:
    """Per-case absolute median + IQR whiskers for measured valid entries in a section."""
    rows_to_draw: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = []
    for g in groups:
        if g.get("section_id") != section_id or g["kind"] == "non_comparable":
            continue
        vis = [
            e for e in g["entries"]
            if e.get("measured_valid")
            and e["participant"]["role"] in ("primary", "reference", "historical", "diagnostic")
        ]
        if vis:
            lbl = g["case"] + (f" ({g['variant_id']})" if g.get("variant_id") else "")
            rows_to_draw.append((lbl, g, vis))
    if not rows_to_draw:
        return ""

    bar_h, bar_gap, case_gap = 15, 4, 18
    pad_l, pad_r, pad_t, pad_b, w = 210, 210, 34, 20, 860
    total_bars = sum(len(v) for _, _, v in rows_to_draw)
    h = pad_t + pad_b + total_bars * (bar_h + bar_gap) + len(rows_to_draw) * case_gap
    plot_w = w - pad_l - pad_r

    parts = [
        f'<svg class="chart-svg" viewBox="0 0 {w} {h}" role="img" aria-label="Case medians for {_esc(section_id)}">',
        f'<text x="{pad_l}" y="20" class="svg-title">{_esc(section_id)} — Per-Case Median Wall Time &amp; IQR Whiskers (Scaled per Case)</text>',
    ]
    y = pad_t
    for case_lbl, g, entries in rows_to_draw:
        pol = g.get("ranking_policy", {})
        allow_rank = bool(pol.get("allow_unified_ranking")) and not bool(g.get("startup_dominated_unranked"))
        has_noisy_primary = allow_rank and any(
            (x.get("rank") or {}).get("uncertain_noise")
            for x in g.get("entries", [])
            if x["participant"]["role"] == "primary"
        )
        case_max = max((e["stats"]["q3_ns"] or e["stats"]["median_ns"] or 1.0) for e in entries) * 1.08
        parts.append(f'<text x="10" y="{y + 12}" class="svg-case">{_esc(case_lbl)}</text>')
        parts.append(f'<line x1="10" y1="{y - 5}" x2="{w - 10}" y2="{y - 5}" class="case-sep"/>')
        for idx, e in enumerate(entries):
            st = e["stats"]
            med = st["median_ns"] or 0.0
            q1 = st["q1_ns"] if st["q1_ns"] is not None else med
            q3 = st["q3_ns"] if st["q3_ns"] is not None else med
            bw = max(2.0, (med / case_max) * plot_w)
            x1, x3 = pad_l + (q1 / case_max) * plot_w, pad_l + (q3 / case_max) * plot_w
            pid = e["participant"]["participant_id"]
            col = _color_for(pid, idx)
            op = "0.95" if e["participant"]["role"] == "primary" else "0.52"
            parts.append(f'<text x="{pad_l - 8}" y="{y + 11}" text-anchor="end" class="svg-sublabel">{_esc(e["participant"]["display_name"])}</text>')
            parts.append(f'<rect x="{pad_l}" y="{y + 1}" width="{bw:.1f}" height="{bar_h - 2}" rx="3" fill="{col}" opacity="{op}"/>')
            if x3 > x1 + 0.5:
                cy = y + bar_h / 2.0
                parts.append(f'<line x1="{x1:.1f}" y1="{cy:.1f}" x2="{x3:.1f}" y2="{cy:.1f}" stroke="#0f172a" stroke-width="1.5"/>')
                parts.append(f'<line x1="{x1:.1f}" y1="{cy - 3:.1f}" x2="{x1:.1f}" y2="{cy + 3:.1f}" stroke="#0f172a" stroke-width="1.3"/>')
                parts.append(f'<line x1="{x3:.1f}" y1="{cy - 3:.1f}" x2="{x3:.1f}" y2="{cy + 3:.1f}" stroke="#0f172a" stroke-width="1.3"/>')
            tags = [f"{_fmt_ms(e['median_ms'])} ms"]
            if e.get("rank") and not e["rank"].get("solo_primary"):
                if allow_rank:
                    if has_noisy_primary or e["rank"].get("uncertain_noise"):
                        tags.append("obs (noisy)")
                    else:
                        tags.append(f"#{e['rank']['rank_label']}")
            elif e.get("exclude_from_ranking"):
                tags.append("UNRANKED")
            if e.get("hw_tier"):
                tags.append("HW" if e["hw_tier"] == "hardware" else "SW")
            if e.get("work_class") == "compiler_rewritten":
                tags.append("REWRITTEN")
            if any("SHORT_TASK" in f for f in e["flags"]):
                tags.append("SHORT")
            parts.append(f'<text x="{max(pad_l + bw, x3) + 6:.1f}" y="{y + 11}" class="svg-val">{_esc(" · ".join(tags))}</text>')
            y += bar_h + bar_gap
        y += case_gap
    parts.append("</svg>")
    return "\n".join(parts)


def svg_gordon_backends_chart(report: dict[str, Any]) -> str:
    rows: list[tuple[str, dict[str, Any]]] = []
    for sid, sdata in report.get("sections", {}).items():
        for br in sdata.get("gordon_backends", []):
            bm = br["backends"]
            if "native" in bm and bm["native"].get("measured_valid"):
                comparable_aux = any(
                    b in bm and bm[b].get("measured_valid")
                    and (bm[b].get("vs_gordon_native") or {}).get("ratio") is not None
                    for b in ("llvm", "c")
                )
                if comparable_aux:
                    lbl = f"{br['case']}" + (f":{br['variant_id']}" if br.get("variant_id") else "")
                    rows.append((lbl, bm))
    if not rows:
        return ""
    row_h, pad_l, pad_r, pad_t, pad_b, w = 44, 190, 140, 34, 24, 780
    h = pad_t + pad_b + len(rows) * row_h
    plot_w = w - pad_l - pad_r
    max_r = max(
        [1.35]
        + [
            ((bm[b].get("vs_gordon_native") or {}).get("ratio") or 1.0) * 1.15
            for _, bm in rows for b in ("llvm", "c") if b in bm
        ]
    )

    def x_of(val: float) -> float:
        return pad_l + (val / max_r) * plot_w

    parts = [
        f'<svg class="chart-svg" viewBox="0 0 {w} {h}" role="img" aria-label="Gordon backends">',
        f'<text x="{pad_l}" y="20" class="svg-title">Gordon Backends vs gordon-native = 1.00x (Matched-Work Cases Only)</text>',
        f'<rect x="{x_of(0.97):.1f}" y="{pad_t - 4}" width="{max(2.0, x_of(1.03) - x_of(0.97)):.1f}" height="{len(rows) * row_h}" fill="#fef3c7" opacity="0.8"/>',
        f'<line x1="{x_of(1.0):.1f}" y1="{pad_t - 4}" x2="{x_of(1.0):.1f}" y2="{pad_t + len(rows) * row_h}" class="grid-base"/>',
    ]
    for i, (lbl, bm) in enumerate(rows):
        y = pad_t + i * row_h
        parts.append(f'<text x="{pad_l - 8}" y="{y + 22}" text-anchor="end" class="svg-label">{_esc(lbl)}</text>')
        for j, (bkey, col) in enumerate((("native", "#2563eb"), ("llvm", "#0ea5e9"), ("c", "#06b6d4"))):
            bd = bm.get(bkey)
            if not bd or not bd.get("measured_valid"):
                continue
            ratio = 1.0 if bkey == "native" else (bd.get("vs_gordon_native") or {}).get("ratio")
            if ratio is None:
                continue
            bw = max(2.0, x_of(ratio) - pad_l)
            by = y + 4 + j * 12
            parts.append(f'<rect x="{pad_l}" y="{by}" width="{bw:.1f}" height="9" rx="2" fill="{col}"/>')
            parts.append(f'<text x="{pad_l + bw + 6:.1f}" y="{by + 8}" class="svg-tiny">{bkey}: {ratio:.2f}x ({_fmt_ms(bd.get("median_ms"))} ms)</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def svg_dispersion_plot(report: dict[str, Any]) -> str:
    items: list[tuple[str, dict[str, Any]]] = []
    for g in report.get("groups", []):
        if g["kind"] != "unmodified":
            continue
        for e in g["entries"]:
            if e.get("measured_valid") and e["raw_wall_ns"] and e["stats"]["median_ns"] and e["participant"]["role"] == "primary":
                items.append((f"{g['case']} · {e['participant']['display_name']}", e))
    if not items:
        return ""
    shown = items[:56]
    row_h, pad_l, pad_r, pad_t, pad_b, w = 17, 230, 80, 34, 28, 780
    h = pad_t + pad_b + len(shown) * row_h
    plot_w = w - pad_l - pad_r
    lo, hi = 0.85, 1.15

    def x_of(r: float) -> float:
        return pad_l + ((min(hi, max(lo, r)) - lo) / (hi - lo)) * plot_w

    parts = [
        f'<svg class="chart-svg" viewBox="0 0 {w} {h}" role="img" aria-label="Sample dispersion">',
        f'<text x="{pad_l}" y="20" class="svg-title">Raw Primary Sample Dispersion vs Median (±3% Tie Band Shaded; {len(shown)}/{len(items)})</text>',
        f'<rect x="{x_of(0.97):.1f}" y="{pad_t - 4}" width="{x_of(1.03) - x_of(0.97):.1f}" height="{len(shown) * row_h + 4}" fill="#fef3c7" opacity="0.8"/>',
    ]
    for tk in (0.85, 0.90, 0.95, 1.00, 1.05, 1.10, 1.15):
        tx = x_of(tk)
        parts.append(f'<line x1="{tx:.1f}" y1="{pad_t - 4}" x2="{tx:.1f}" y2="{pad_t + len(shown) * row_h}" class="{"grid-base" if tk == 1.0 else "grid-line"}"/>')
        if tk in (0.85, 0.95, 1.00, 1.05, 1.15):
            parts.append(f'<text x="{tx:.1f}" y="{h - 8}" text-anchor="middle" class="svg-axis">{int(round((tk - 1.0) * 100)):+d}%</text>')
    for i, (lbl, e) in enumerate(shown):
        cy = pad_t + i * row_h + row_h / 2.0
        med = e["stats"]["median_ns"]
        col = _color_for(e["participant"]["participant_id"], i)
        parts.append(f'<text x="{pad_l - 8}" y="{cy + 3.5:.1f}" text-anchor="end" class="svg-tiny">{_esc(lbl[:34])}</text>')
        for s in e["raw_wall_ns"]:
            parts.append(f'<circle cx="{x_of(s / med):.1f}" cy="{cy:.1f}" r="3.0" fill="{col}" opacity="0.72"/>')
        parts.append(f'<text x="{w - pad_r + 8}" y="{cy + 3.5:.1f}" class="svg-tiny">IQR {(e["stats"].get("iqr_pct") or 0.0):.1f}%</text>')
    parts.append("</svg>")
    return "\n".join(parts)
