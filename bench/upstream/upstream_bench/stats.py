"""Statistical aggregation, bounded non-chaining tie bands, and high-noise guards."""

from __future__ import annotations

import math
from typing import Any


def quantile_sorted(xs: list[float], q: float) -> float:
    """Linear-interpolation quantile (R-7 / NumPy default) over non-empty sorted data."""
    n = len(xs)
    if n == 0:
        raise ValueError("empty sample list")
    if n == 1:
        return float(xs[0])
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(xs[lo])
    frac = pos - lo
    return float(xs[lo] * (1.0 - frac) + xs[hi] * frac)


def summarize_ns(samples_ns: list[int]) -> dict[str, Any]:
    if not samples_ns:
        return {
            "count": 0,
            "median_ns": None,
            "mean_ns": None,
            "min_ns": None,
            "max_ns": None,
            "q1_ns": None,
            "q3_ns": None,
            "iqr_ns": None,
            "mad_ns": None,
            "p95_ns": None,
            "stdev_ns": None,
            "cv_pct": None,
            "iqr_pct": None,
            "mad_pct": None,
            "rel_range_pct": None,
        }
    xs = sorted(float(v) for v in samples_ns)
    n = len(xs)
    med = quantile_sorted(xs, 0.5)
    mean = sum(xs) / n
    q1 = quantile_sorted(xs, 0.25)
    q3 = quantile_sorted(xs, 0.75)
    iqr = q3 - q1
    p95 = quantile_sorted(xs, 0.95)
    abs_devs = sorted(abs(v - med) for v in xs)
    mad = quantile_sorted(abs_devs, 0.5)
    stdev = math.sqrt(sum((v - mean) ** 2 for v in xs) / (n - 1)) if n >= 2 else 0.0

    def pct(num: float, den: float) -> float:
        return (num / den * 100.0) if den > 0 else 0.0

    return {
        "count": n,
        "median_ns": med,
        "mean_ns": mean,
        "min_ns": xs[0],
        "max_ns": xs[-1],
        "q1_ns": q1,
        "q3_ns": q3,
        "iqr_ns": iqr,
        "mad_ns": mad,
        "p95_ns": p95,
        "stdev_ns": stdev,
        "cv_pct": pct(stdev, mean),
        "iqr_pct": pct(iqr, med),
        "mad_pct": pct(mad, med),
        "rel_range_pct": pct(xs[-1] - xs[0], med),
    }


def compare_pair(
    stat_a: dict[str, Any],
    stat_b: dict[str, Any],
    *,
    tie_rel_pct: float = 3.0,
    noise_iqr_mult: float = 2.0,
    high_noise_iqr_pct: float = 5.0,
) -> dict[str, Any]:
    """Compare timing stat A against baseline stat B with bounded 3% + noise guard.

    Key safety rule against one-sided noisy-peer tie inflation:
    - If |med_A - med_B| <= 3% * min(med_A, med_B): genuine close tie (`tie_within_3pct` / `tie_3pct_and_noise`).
    - If |med_A - med_B| > 3% AND falls inside `noise_iqr_mult * max(IQR_A, IQR_B)`:
      - If BOTH sides have modest variance (IQR% <= high_noise_iqr_pct): `tie_within_noise` (`is_tie=True`).
      - If EITHER side is high-noise (IQR% > high_noise_iqr_pct): `inconclusive_high_noise`
        (`is_tie=False`, `inconclusive=True`) so a noisy slower peer NEVER ties `=1` with a clean leader!
    """
    ma = stat_a.get("median_ns")
    mb = stat_b.get("median_ns")
    if ma is None or mb is None or ma <= 0 or mb <= 0:
        return {
            "ratio": None,
            "speedup_a_over_b": None,
            "rel_diff_pct": None,
            "is_tie": False,
            "inconclusive": False,
            "verdict": "unavailable",
            "threshold_ns": None,
        }

    iqr_a = float(stat_a.get("iqr_ns") or 0.0)
    iqr_b = float(stat_b.get("iqr_ns") or 0.0)
    iqr_pct_a = float(stat_a.get("iqr_pct") or 0.0)
    iqr_pct_b = float(stat_b.get("iqr_pct") or 0.0)

    min_m = min(ma, mb)
    diff = abs(ma - mb)
    rel_diff_pct = (diff / min_m) * 100.0
    rel_floor_ns = (tie_rel_pct / 100.0) * min_m
    noise_floor_ns = noise_iqr_mult * max(iqr_a, iqr_b)
    threshold_ns = max(rel_floor_ns, noise_floor_ns)

    in_rel = diff <= rel_floor_ns
    in_noise = diff <= noise_floor_ns
    either_noisy = (iqr_pct_a > high_noise_iqr_pct) or (iqr_pct_b > high_noise_iqr_pct)

    inconclusive = False
    if in_rel:
        is_tie = True
        verdict = "tie_3pct_and_noise" if in_noise else "tie_within_3pct"
    elif in_noise:
        if either_noisy:
            is_tie = False
            inconclusive = True
            verdict = "inconclusive_high_noise"
        else:
            is_tie = True
            verdict = "tie_within_noise"
    elif ma < mb:
        is_tie = False
        verdict = "faster"
    else:
        is_tie = False
        verdict = "slower"

    return {
        "ratio": ma / mb,
        "speedup_a_over_b": mb / ma,
        "rel_diff_pct": rel_diff_pct,
        "is_tie": is_tie,
        "inconclusive": inconclusive,
        "verdict": verdict,
        "threshold_ns": threshold_ns,
        "rel_floor_ns": rel_floor_ns,
        "noise_floor_ns": noise_floor_ns,
    }


def assign_noise_aware_ranks(
    valid_entries: list[dict[str, Any]],
    *,
    tie_rel_pct: float = 3.0,
    noise_iqr_mult: float = 2.0,
    high_noise_iqr_pct: float = 5.0,
) -> dict[str, dict[str, Any]]:
    """Assign anchor-bounded, non-chaining competition ranks across ALL rank positions.

    Rules:
    - Solo primary (< 2 rankable entries): returns `— (solo primary)` with `rank=None` (never `#1`).
    - Each rank band is strictly anchored to its fastest member (`anchor`), preventing transitive
      chaining (`A~B~C~D`).
    - Applies uniformly to rank 1, rank 2, rank 3, ... (not only rank 1).
    - Entries whose overlap with the band anchor is caused by one-sided high noise (`inconclusive_high_noise`)
      are marked `~pos (uncertain)` rather than granted a `=rank` tie with a clean leader.
    """
    ordered = sorted(
        valid_entries,
        key=lambda e: (e["stats"]["median_ns"], e["participant"]["participant_id"]),
    )
    if not ordered:
        return {}
    if len(ordered) == 1:
        pid = ordered[0]["participant"]["participant_id"]
        return {
            pid: {
                "rank": None,
                "rank_label": "— (solo primary)",
                "tied_in_band": False,
                "uncertain_noise": False,
                "solo_primary": True,
                "band_size": 1,
                "band_leader": pid,
            }
        }

    # Bands hold (rank_num, anchor_entry, members, is_uncertain_singleton)
    bands: list[tuple[int, dict[str, Any], list[dict[str, Any]], bool]] = []
    for pos, item in enumerate(ordered, start=1):
        if not bands:
            bands.append((1, item, [item], False))
            continue

        # Find the most recent clean (non-uncertain) band anchor to compare against.
        anchor_band_idx = None
        for idx in range(len(bands) - 1, -1, -1):
            if not bands[idx][3]:
                anchor_band_idx = idx
                break

        if anchor_band_idx is None:
            bands.append((pos, item, [item], False))
            continue

        _, anchor_entry, members, _ = bands[anchor_band_idx]
        cmp_res = compare_pair(
            item["stats"],
            anchor_entry["stats"],
            tie_rel_pct=tie_rel_pct,
            noise_iqr_mult=noise_iqr_mult,
            high_noise_iqr_pct=high_noise_iqr_pct,
        )
        if cmp_res["is_tie"]:
            members.append(item)
        elif cmp_res["inconclusive"]:
            # Do NOT award =rank tie to a noisy slower peer; mark uncertain singleton.
            bands.append((pos, item, [item], True))
        else:
            bands.append((pos, item, [item], False))

    # Propagate uncertainty symmetrically:
    # 1) If a band's anchor is itself high-noise and overlaps a later uncertain follower, mark that band uncertain.
    # 2) If a later band overlaps an earlier uncertain noisy entry (within tie or noise), mark it uncertain too.
    for idx in range(len(bands)):
        r_num, anchor, members, is_unc = bands[idx]
        if is_unc:
            continue
        anchor_noisy = (anchor["stats"].get("iqr_pct") or 0.0) > high_noise_iqr_pct
        overlaps_later = anchor_noisy and any(
            later[3]
            and compare_pair(
                later[1]["stats"], anchor["stats"],
                tie_rel_pct=tie_rel_pct, noise_iqr_mult=noise_iqr_mult,
                high_noise_iqr_pct=high_noise_iqr_pct,
            )["inconclusive"]
            for later in bands[idx + 1:]
        )
        overlaps_earlier_unc = any(
            earlier[3]
            and (
                compare_pair(
                    anchor["stats"], earlier[1]["stats"],
                    tie_rel_pct=tie_rel_pct, noise_iqr_mult=noise_iqr_mult,
                    high_noise_iqr_pct=high_noise_iqr_pct,
                )["inconclusive"]
                or compare_pair(
                    anchor["stats"], earlier[1]["stats"],
                    tie_rel_pct=tie_rel_pct, noise_iqr_mult=noise_iqr_mult,
                    high_noise_iqr_pct=high_noise_iqr_pct,
                )["is_tie"]
            )
            for earlier in bands[:idx]
        )
        if overlaps_later or overlaps_earlier_unc:
            bands[idx] = (r_num, anchor, members, True)

    rank_map: dict[str, dict[str, Any]] = {}
    for rank_num, anchor_entry, members, is_uncertain in bands:
        tied = (not is_uncertain) and len(members) > 1
        if is_uncertain:
            label = f"~{rank_num} (uncertain)"
        elif tied:
            label = f"={rank_num}"
        else:
            label = f"{rank_num}"
        leader_id = anchor_entry["participant"]["participant_id"]
        for m in members:
            pid = m["participant"]["participant_id"]
            rank_map[pid] = {
                "rank": None if is_uncertain else rank_num,
                "rank_label": label,
                "tied_in_band": tied,
                "uncertain_noise": is_uncertain,
                "solo_primary": False,
                "band_size": len(members),
                "band_leader": leader_id,
            }
    return rank_map


def assign_geomean_ranks(
    rows_sorted: list[dict[str, Any]],
    *,
    tie_rel_pct: float = 3.0,
) -> None:
    """In-place anchor-bounded non-chaining competition ranking on sorted geomean rows (all ranks)."""
    if not rows_sorted:
        return
    if len(rows_sorted) == 1:
        rows_sorted[0]["rank"] = None
        rows_sorted[0]["rank_label"] = "— (solo primary)"
        rows_sorted[0]["tied_in_band"] = False
        return

    bands: list[tuple[int, float, list[dict[str, Any]]]] = []
    for pos, row in enumerate(rows_sorted, start=1):
        val = float(row["geomean_ms"])
        if not bands:
            bands.append((1, val, [row]))
            continue
        _, anchor_val, members = bands[-1]
        rel_pct = ((val - anchor_val) / anchor_val * 100.0) if anchor_val > 0 else 0.0
        if rel_pct <= tie_rel_pct:
            members.append(row)
        else:
            bands.append((pos, val, [row]))

    for rank_num, _, members in bands:
        tied = len(members) > 1
        lbl = f"={rank_num}" if tied else f"{rank_num}"
        for r in members:
            r["rank"] = rank_num
            r["rank_label"] = lbl
            r["tied_in_band"] = tied


def geomean(values: list[float]) -> float | None:
    clean = [v for v in values if v is not None and v > 0]
    if not clean or len(clean) != len(values):
        return None
    return math.exp(sum(math.log(v) for v in clean) / len(clean))
