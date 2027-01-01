#!/usr/bin/env python3
"""Pluggable 1920x1080 30fps side-by-side London Dijkstra comparison video renderer.

Supports comparing ANY two benchmarked languages via `--left <lang> --right <lang>`.
Example:
  python3 bench/dijkstra/render_video.py --left rust --right gordon
  python3 bench/dijkstra/render_video.py --left blood --right gordon
  python3 bench/dijkstra/render_video.py --left grace --right ichor
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import struct
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from config import BENCH_DIR, DEFAULT_DATA_DIR, RESULTS_DIR, VIEWPORTS, discover_languages

FULL_W, FULL_H = 1920, 1080
HEADER_H = 106
ACCENT_H = 5
MAP_Y0 = HEADER_H + ACCENT_H  # 111
MAP_W, MAP_H = 958, 864
MAP_Y1 = MAP_Y0 + MAP_H       # 975
LEFT_X0 = 0
RIGHT_X0 = 962

FPS = 30
HOLD_AFTER_SEC = 2.95
HOLD_AFTER_FRAMES = int(round(HOLD_AFTER_SEC * FPS))
FRONTIER_WINDOW_MS = 0.13
FADE_DURATION_SEC = 0.85
PATH_DRAW_SEC = 0.60

BG_CHROME = (253, 251, 247)
DIVIDER_COL = (190, 198, 202)
TEXT_DARK = (24, 28, 34)
TEXT_MUTED = (78, 86, 98)
TEXT_SUBTLE = (98, 106, 118)
STATUS_FOUND_COL = (18, 122, 74)
TARGET_YELLOW = (253, 224, 71)
TARGET_GREEN = (98, 228, 162)
BADGE_BORDER = (28, 34, 42)


def find_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont:
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
REG_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

F_TITLE = find_font(BOLD_CANDIDATES, 56)
F_STATUS = find_font(REG_CANDIDATES, 32)
F_STATUS_BOLD = find_font(BOLD_CANDIDATES, 32)
F_TIMER = find_font(BOLD_CANDIDATES, 38)
F_FOOTER_ROUTE = find_font(BOLD_CANDIDATES, 32)
F_FOOTER_RIGHT = find_font(BOLD_CANDIDATES, 28)
F_FOOTER_SMALL = find_font(REG_CANDIDATES, 19)
F_BADGE = find_font(BOLD_CANDIDATES, 26)
F_BADGE_KM = find_font(REG_CANDIDATES, 25)


def lon_to_mx(lon: float) -> float: return (lon + 180.0) / 360.0
def lat_to_my(lat: float) -> float: return (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0


def make_projector(c_lat: float, c_lon: float, z512: float):
    cx, cy = lon_to_mx(c_lon), lat_to_my(c_lat)
    k = 512.0 * (2.0 ** z512)
    def proj(lat: float, lon: float) -> tuple[float, float]:
        return (MAP_W * 0.5 + (lon_to_mx(lon) - cx) * k,
                MAP_H * 0.5 + (lat_to_my(lat) - cy) * k)
    return proj


def load_csr_and_geom(data_dir: Path):
    csr_bytes = (data_dir / "london_contracted_csr.bin").read_bytes()
    magic, n_nodes, n_edges, _ = struct.unpack_from("<4I", csr_bytes, 0)
    assert magic == 0x31465247
    offsets = np.frombuffer(csr_bytes, dtype="<u4", count=n_nodes + 1, offset=16)
    targets = np.frombuffer(csr_bytes, dtype="<u4", count=n_edges, offset=16 + (n_nodes + 1) * 4)

    geom_bytes = (data_dir / "london_contracted_geom.bin").read_bytes()
    g_edges, n_pts = struct.unpack_from("<2I", geom_bytes, 0)
    assert g_edges == n_edges
    g_offsets = np.frombuffer(geom_bytes, dtype="<u4", count=n_edges + 1, offset=8)
    g_coords = np.frombuffer(geom_bytes, dtype="<f4", count=n_pts * 2, offset=8 + (n_edges + 1) * 4).reshape(n_pts, 2)

    node_latlon = np.frombuffer((data_dir / "london_contracted_nodes.bin").read_bytes(), dtype="<f4", count=n_nodes * 2).reshape(n_nodes, 2)

    edge_lookup = {}
    for u in range(n_nodes):
        s, e = int(offsets[u]), int(offsets[u + 1])
        for ei in range(s, e):
            edge_lookup[(u, int(targets[ei]))] = ei
    return edge_lookup, g_offsets, g_coords, node_latlon


def load_trace_bin(path: Path):
    raw = path.read_bytes()
    found_dist, settled, plen = struct.unpack_from("<3I", raw, 0)
    edges = np.frombuffer(raw, dtype="<u4", count=settled * 2, offset=12).reshape(settled, 2)
    path_nodes = np.frombuffer(raw, dtype="<u4", count=plen, offset=12 + settled * 8)
    return found_dist, settled, edges, path_nodes


def build_edge_timestamps(settled_count: int, trace_info: dict):
    t_start = trace_info["search_start_ns"] / 1e6
    t_found = trace_info["found_ns"] / 1e6
    cps = trace_info.get("cps", [])
    xs = [0.0]
    ts = [t_start]
    for c, t_ns in cps:
        tm = t_ns / 1e6
        if tm < ts[-1]:
            tm = ts[-1]
        if tm > t_found:
            tm = t_found
        xs.append(float(c))
        ts.append(tm)
    if xs[-1] < settled_count:
        xs.append(float(settled_count))
        ts.append(t_found)
    else:
        ts[-1] = t_found
    edge_idx = np.arange(settled_count, dtype=np.float64)
    return np.interp(edge_idx, xs, ts), t_start, t_found


def draw_tabular_timer(draw, text_ms: str, right_x: float, y: float, font, fill) -> None:
    num_part, unit_part = text_ms.split(" ")
    unit_str = " " + unit_part
    unit_w = draw.textlength(unit_str, font=font)
    digit_w = max(draw.textlength(str(d), font=font) for d in range(10))
    dot_w = draw.textlength(".", font=font)
    total_w = unit_w + sum(dot_w if ch == "." else digit_w for ch in num_part)
    cur_x = right_x - total_w
    for ch in num_part:
        if ch == ".":
            draw.text((cur_x, y), ".", font=font, fill=fill)
            cur_x += dot_w
        else:
            cw = draw.textlength(ch, font=font)
            draw.text((cur_x + (digit_w - cw) * 0.5, y), ch, font=font, fill=fill)
            cur_x += digit_w
    draw.text((cur_x, y), unit_str, font=font, fill=fill)


def draw_arrow_right(draw, x: float, y_center: float, length: int = 24, color=TEXT_DARK) -> None:
    x0, x1 = x, x + length
    draw.line([(x0, y_center), (x1 - 2, y_center)], fill=color, width=3)
    draw.line([(x1 - 9, y_center - 7), (x1, y_center), (x1 - 9, y_center + 7)], fill=color, width=3, joint="curve")


def render_start_marker_overlay(x: float, y: float, dot_color: tuple, starting_pulse: float = 0.0):
    r, ss = 36, 2
    img = Image.new("RGBA", (r * 2 * ss, r * 2 * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy = r * ss, r * ss
    if starting_pulse > 0.0:
        pr = (13.0 + 14.0 * starting_pulse) * ss
        alpha = int(120 * (1.0 - starting_pulse))
        d.ellipse([cx - pr, cy - pr, cx + pr, cy + pr], outline=(*dot_color, alpha), width=2 * ss)
    r_out = 13 * ss
    d.ellipse([cx - r_out, cy - r_out + 2, cx + r_out, cy + r_out + 2], fill=(0, 0, 0, 38))
    d.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out], fill=(28, 34, 42, 255))
    r_mid = 10 * ss
    d.ellipse([cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid], fill=(255, 255, 255, 255))
    r_in = 5.5 * ss
    d.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=(*dot_color, 255))
    return img.resize((r * 2, r * 2), Image.Resampling.LANCZOS), (int(round(x)) - r, int(round(y)) - r)


def render_target_marker_and_badge(x: float, y: float, name: str, km_text: str, found: bool, pulse_phase: float, label_above: bool):
    overlay = Image.new("RGBA", (MAP_W, MAP_H), (0, 0, 0, 0))
    r, ss = 46, 2
    sp = Image.new("RGBA", (r * 2 * ss, r * 2 * ss), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sp)
    cx, cy = r * ss, r * ss
    if not found:
        pr = (20 + 8 * (0.5 + 0.5 * math.sin(pulse_phase))) * ss
        pa = int(75 + 45 * (0.5 - 0.5 * math.sin(pulse_phase)))
        sd.ellipse([cx - pr, cy - pr, cx + pr, cy + pr], fill=(253, 224, 71, pa))
        r1, r2, r3, r4 = 21 * ss, 19 * ss, 12 * ss, 4.2 * ss
        sd.ellipse([cx - r1, cy - r1 + 3, cx + r1, cy + r1 + 3], fill=(0, 0, 0, 42))
        sd.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], fill=(*BADGE_BORDER, 255))
        sd.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=(*TARGET_YELLOW, 255))
        sd.ellipse([cx - r3, cy - r3, cx + r3, cy + r3], fill=(255, 252, 232, 255), outline=(*BADGE_BORDER, 220), width=ss)
        sd.ellipse([cx - r4, cy - r4, cx + r4, cy + r4], fill=(253, 224, 71, 255), outline=(*BADGE_BORDER, 255), width=2 * ss)
    else:
        r1, r2 = 21 * ss, 19 * ss
        sd.ellipse([cx - r1, cy - r1 + 3, cx + r1, cy + r1 + 3], fill=(0, 0, 0, 45))
        sd.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], fill=(*BADGE_BORDER, 255))
        sd.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=(*TARGET_GREEN, 255))
        p1, p2, p3 = (cx - 7.5 * ss, cy + 0.5 * ss), (cx - 2.0 * ss, cy + 6.2 * ss), (cx + 8.5 * ss, cy - 5.8 * ss)
        sd.line([p1, p2, p3], fill=(*BADGE_BORDER, 255), width=int(3.4 * ss), joint="curve")
    overlay.alpha_composite(sp.resize((r * 2, r * 2), Image.Resampling.LANCZOS), (int(round(x)) - r, int(round(y)) - r))

    d = ImageDraw.Draw(overlay)
    pad_x, gap_km = 18, 16
    w_name = d.textlength(name, font=F_BADGE)
    w_km = d.textlength(km_text, font=F_BADGE_KM) if found else 0
    pill_w = int(math.ceil(w_name + (gap_km + w_km if found else 0) + pad_x * 2))
    pill_h = 44
    px0 = max(14, min(MAP_W - pill_w - 14, int(round(x - pill_w * 0.5))))
    py0 = int(round(y - 24 - 12 - pill_h)) if label_above else int(round(y + 24 + 12))
    py0 = max(12, min(MAP_H - pill_h - 12, py0))

    fill_col = (*TARGET_GREEN, 255) if found else (*TARGET_YELLOW, 255)
    d.rounded_rectangle([px0, py0 + 3, px0 + pill_w, py0 + pill_h + 3], radius=8, fill=(0, 0, 0, 38))
    d.rounded_rectangle([px0, py0, px0 + pill_w, py0 + pill_h], radius=8, fill=fill_col, outline=(*BADGE_BORDER, 255), width=2)
    tx, ty = px0 + pad_x, py0 + 7
    d.text((tx, ty), name, font=F_BADGE, fill=(*TEXT_DARK, 255))
    if found:
        d.text((tx + w_name + gap_km, ty + 1), km_text, font=F_BADGE_KM, fill=(20, 38, 30, 255))
    return overlay


def draw_partial_route(overlay, path_pts, cum_lens, frac: float, route_col, outline_col) -> None:
    if frac <= 0.0 or len(path_pts) < 2:
        return
    target_len = cum_lens[-1] * min(1.0, frac)
    idx = bisect.bisect_right(cum_lens, target_len)
    if idx <= 1:
        pts = [path_pts[0]]
        if len(path_pts) > 1 and cum_lens[1] > 0:
            t = target_len / cum_lens[1]
            pts.append((path_pts[0][0] + (path_pts[1][0] - path_pts[0][0]) * t,
                        path_pts[0][1] + (path_pts[1][1] - path_pts[0][1]) * t))
    elif idx >= len(path_pts):
        pts = path_pts
    else:
        pts = list(path_pts[:idx])
        seg_len = cum_lens[idx] - cum_lens[idx - 1]
        if seg_len > 1e-6:
            t = (target_len - cum_lens[idx - 1]) / seg_len
            p0, p1 = path_pts[idx - 1], path_pts[idx]
            pts.append((p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t))
    if len(pts) < 2:
        return
    d = ImageDraw.Draw(overlay)
    d.line(pts, fill=(255, 255, 255, 210), width=11, joint="curve")
    d.line(pts, fill=(*outline_col, 255), width=8, joint="curve")
    d.line(pts, fill=(*route_col, 255), width=6, joint="curve")
    for ex, ey in (pts[0], pts[-1]):
        d.ellipse([ex - 3, ey - 3, ex + 3, ey + 3], fill=(*route_col, 255))


def draw_chrome(canvas, route_idx: int, route_meta: dict, left_theme: dict, right_theme: dict,
                left_state: tuple[str, float], right_state: tuple[str, float], slow_motion: float, runs_label: str) -> None:
    d = ImageDraw.Draw(canvas)
    d.rectangle([0, 0, FULL_W, HEADER_H], fill=BG_CHROME)
    d.rectangle([0, MAP_Y1, FULL_W, FULL_H], fill=BG_CHROME)
    d.rectangle([LEFT_X0, HEADER_H, LEFT_X0 + MAP_W, MAP_Y0], fill=tuple(left_theme["accent"]))
    d.rectangle([RIGHT_X0, HEADER_H, FULL_W, MAP_Y0], fill=tuple(right_theme["accent"]))
    d.rectangle([958, 12, 962, MAP_Y1], fill=BG_CHROME)
    d.rectangle([959, 14, 961, MAP_Y1], fill=DIVIDER_COL)

    for x0, right_edge, theme, st in [
        (LEFT_X0, LEFT_X0 + MAP_W - 36, left_theme, left_state),
        (RIGHT_X0, FULL_W - 36, right_theme, right_state),
    ]:
        d.text((x0 + 38, 22), theme["display_name"], font=F_TITLE, fill=tuple(theme["title"]))
        status_str, time_ms = st
        draw_tabular_timer(d, f"{time_ms:.3f} ms", right_edge, 34, F_TIMER, TEXT_DARK)
        sfont = F_STATUS_BOLD if status_str == "Found" else F_STATUS
        scol = STATUS_FOUND_COL if status_str == "Found" else TEXT_MUTED
        sw = d.textlength(status_str, font=sfont)
        d.text((right_edge - 210 - sw, 38), status_str, font=sfont, fill=scol)

    dot_y, dot_x0 = MAP_Y1 + 36, 46
    for i in range(3):
        cx = dot_x0 + i * 24
        d.ellipse([cx - 6, dot_y - 6, cx + 6, dot_y + 6], fill=TEXT_DARK if i == route_idx else (206, 210, 216))

    rx, ry = dot_x0 + 84, MAP_Y1 + 17
    s_name = route_meta["start_name"]
    e_name = route_meta["end_name"].replace("'", "\u2019")
    d.text((rx, ry), s_name, font=F_FOOTER_ROUTE, fill=TEXT_DARK)
    rx += d.textlength(s_name, font=F_FOOTER_ROUTE) + 16
    draw_arrow_right(d, rx, dot_y, length=24, color=TEXT_DARK)
    rx += 40
    d.text((rx, ry), e_name, font=F_FOOTER_ROUTE, fill=TEXT_DARK)

    attr = "\u00a9 OpenStreetMap contributors   \u00b7   ODbL 1.0   \u00b7   openstreetmap.org/copyright"
    d.text((40, MAP_Y1 + 66), attr, font=F_FOOTER_SMALL, fill=TEXT_SUBTLE)

    sm_str = f"{int(round(slow_motion)):,}" if abs(slow_motion - round(slow_motion)) < 1e-6 else f"{slow_motion:g}"
    right_top = f"London   /   Dijkstra   /   {sm_str}\u00d7 slow motion"
    d.text((FULL_W - 38 - d.textlength(right_top, font=F_FOOTER_RIGHT), MAP_Y1 + 19), right_top, font=F_FOOTER_RIGHT, fill=TEXT_DARK)
    d.text((FULL_W - 38 - d.textlength(runs_label, font=F_FOOTER_SMALL), MAP_Y1 + 66), runs_label, font=F_FOOTER_SMALL, fill=TEXT_SUBTLE)


def render_pair(left_id: str, right_id: str, results_path: Path, data_dir: Path, out_mp4: Path, slow_motion: float) -> None:
    t0 = time.time()
    langs = discover_languages()
    bench = json.loads(results_path.read_text(encoding="utf-8"))
    traced_routes = bench["spawn_traced_contracted"]
    runs = bench.get("config", {}).get("runs", 21)

    for lid in (left_id, right_id):
        if lid not in langs:
            raise SystemExit(f"Unknown language '{lid}'. Available: {sorted(langs)}")
        if lid not in traced_routes[0]["tools"]:
            raise SystemExit(f"Language '{lid}' not in {results_path}. Present: {sorted(traced_routes[0]['tools'])}")

    left_theme = {**langs[left_id]["theme"], "display_name": langs[left_id]["display_name"]}
    right_theme = {**langs[right_id]["theme"], "display_name": langs[right_id]["display_name"]}

    edge_lookup, g_offsets, g_coords, node_latlon = load_csr_and_geom(data_dir)
    ms_per_frame = 1000.0 / (FPS * slow_motion)
    runs_label = f"Median of {runs} timed traces per language"

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_cmd = [
        "ffmpeg", "-y", "-v", "warning",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{FULL_W}x{FULL_H}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-c:v", "libx264", "-crf", "17", "-preset", "medium",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(out_mp4),
    ]
    ff = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE)
    total_frames = 0

    for r_idx, row in enumerate(traced_routes):
        vp = VIEWPORTS[r_idx]
        rmeta = row["route"]
        base_img = Image.open(data_dir / f"{vp['key']}_base.png").convert("RGBA")
        proj = make_projector(vp["lat"], vp["lon"], vp["zoom"])

        trace_bin = data_dir / f"canonical_trace_r{r_idx + 1}.bin"
        found_dist, settled_n, settled_edges, path_nodes = load_trace_bin(trace_bin)
        assert found_dist == rmeta["dist_dm"]

        edge_polys = [None] * settled_n
        for i in range(1, settled_n):
            p, u = int(settled_edges[i, 0]), int(settled_edges[i, 1])
            ei = edge_lookup.get((p, u))
            if ei is not None:
                gs, ge = int(g_offsets[ei]), int(g_offsets[ei + 1])
                edge_polys[i] = [proj(float(g_coords[k, 0]), float(g_coords[k, 1])) for k in range(gs, ge)]
            else:
                p_ll, u_ll = node_latlon[p], node_latlon[u]
                edge_polys[i] = [proj(float(p_ll[0]), float(p_ll[1])), proj(float(u_ll[0]), float(u_ll[1]))]

        path_pts = []
        for j in range(len(path_nodes) - 1):
            u, v = int(path_nodes[j]), int(path_nodes[j + 1])
            ei = edge_lookup[(u, v)]
            gs, ge = int(g_offsets[ei]), int(g_offsets[ei + 1])
            seg = [proj(float(g_coords[k, 0]), float(g_coords[k, 1])) for k in range(gs, ge)]
            path_pts.extend(seg[1:] if path_pts else seg)
        cum_lens = [0.0]
        for j in range(1, len(path_pts)):
            cum_lens.append(cum_lens[-1] + math.hypot(path_pts[j][0] - path_pts[j - 1][0], path_pts[j][1] - path_pts[j - 1][1]))

        sx, sy = proj(*rmeta["src_latlon"])
        dx, dy = proj(*rmeta["dst_latlon"])

        l_ts, l_start, l_found = build_edge_timestamps(settled_n, row["tools"][left_id]["median_trace"])
        r_ts, r_start, r_found = build_edge_timestamps(settled_n, row["tools"][right_id]["median_trace"])

        route_frames = int(math.ceil(max(l_found, r_found) / ms_per_frame)) + HOLD_AFTER_FRAMES
        print(f"Route {r_idx+1} ({rmeta['start_name']} -> {rmeta['end_name']}): {left_id}={l_found:.3f}ms vs {right_id}={r_found:.3f}ms ({route_frames} frames)", flush=True)

        l_exp = Image.new("RGBA", (MAP_W, MAP_H), (0, 0, 0, 0))
        l_draw = ImageDraw.Draw(l_exp)
        r_exp = Image.new("RGBA", (MAP_W, MAP_H), (0, 0, 0, 0))
        r_draw = ImageDraw.Draw(r_exp)
        l_idx, r_idx_d = 1, 1

        end_label = rmeta["end_name"].replace("'", "\u2019")
        km_str = f"{rmeta['dist_km']:.2f} km"

        def build_panel(t_ms, fi, ts_arr, t_start, t_found, exp_img, exp_draw, drawn_idx, theme):
            if t_ms >= t_start:
                target_idx = settled_n if t_ms >= t_found else int(np.searchsorted(ts_arr, min(t_ms, t_found), side="right"))
                col = (*theme["explored"], 235)
                while drawn_idx < target_idx:
                    pts = edge_polys[drawn_idx]
                    if pts is not None:
                        exp_draw.line(pts, fill=col, width=2, joint="curve")
                    drawn_idx += 1
            else:
                target_idx = 0

            if t_ms < t_start:
                status_str, disp_ms = "Starting", t_ms
            elif t_ms < t_found:
                status_str, disp_ms = "Searching", t_ms
            else:
                status_str, disp_ms = "Found", t_found

            found = (t_ms >= t_found)
            since_found = max(0.0, (t_ms - t_found) * slow_motion / 1000.0) if found else 0.0

            panel = base_img.copy()
            if drawn_idx > 1:
                if not found:
                    alpha_scale = 0.88
                else:
                    fade_u = min(1.0, since_found / FADE_DURATION_SEC)
                    alpha_scale = 0.88 - 0.68 * (1.0 - (1.0 - fade_u) ** 2)
                layer = exp_img.copy()
                layer.putalpha(layer.getchannel("A").point(lambda a: int(a * alpha_scale)))
                panel.alpha_composite(layer)

            if t_ms >= t_start and since_found < 0.25:
                i0 = max(1, int(np.searchsorted(ts_arr, t_ms - FRONTIER_WINDOW_MS, side="left")))
                i1 = min(settled_n, target_idx)
                if i1 > i0:
                    fa = 245 if not found else int(245 * (1.0 - since_found / 0.25))
                    if fa > 5:
                        fl = Image.new("RGBA", (MAP_W, MAP_H), (0, 0, 0, 0))
                        fd = ImageDraw.Draw(fl)
                        fcol = (*theme["frontier"], fa)
                        for k in range(i0, i1):
                            pts = edge_polys[k]
                            if pts is not None:
                                fd.line(pts, fill=fcol, width=3, joint="curve")
                        panel.alpha_composite(fl)

            if found and since_found > 0.0:
                u = min(1.0, since_found / PATH_DRAW_SEC)
                rl = Image.new("RGBA", (MAP_W, MAP_H), (0, 0, 0, 0))
                draw_partial_route(rl, path_pts, cum_lens, 1.0 - (1.0 - u) ** 2.2, theme["route"], theme["route_outline"])
                panel.alpha_composite(rl)

            sp_pulse = ((fi % 24) / 24.0) if status_str == "Starting" else 0.0
            sp_img, sp_pos = render_start_marker_overlay(sx, sy, tuple(theme["dot"]), starting_pulse=sp_pulse)
            panel.alpha_composite(sp_img, sp_pos)
            panel.alpha_composite(render_target_marker_and_badge(dx, dy, end_label, km_str, found, fi * 0.22, vp["label_above"]))
            return panel.convert("RGB"), drawn_idx, (status_str, disp_ms)

        for fi in range(route_frames):
            t_ms = fi * ms_per_frame
            l_rgb, l_idx, l_st = build_panel(t_ms, fi, l_ts, l_start, l_found, l_exp, l_draw, l_idx, left_theme)
            r_rgb, r_idx_d, r_st = build_panel(t_ms, fi, r_ts, r_start, r_found, r_exp, r_draw, r_idx_d, right_theme)
            frame = Image.new("RGB", (FULL_W, FULL_H), BG_CHROME)
            frame.paste(l_rgb, (LEFT_X0, MAP_Y0))
            frame.paste(r_rgb, (RIGHT_X0, MAP_Y0))
            draw_chrome(frame, r_idx, rmeta, left_theme, right_theme, l_st, r_st, slow_motion, runs_label)
            ff.stdin.write(frame.tobytes())
            total_frames += 1

    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError("ffmpeg encoding failed")
    print(f"Wrote {out_mp4} ({total_frames} frames, {total_frames/FPS:.2f}s, {out_mp4.stat().st_size/1e6:.2f} MB) in {time.time()-t0:.1f}s")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--left", default="rust", help="Left-panel language ID")
    parser.add_argument("--right", default="gordon", help="Right-panel language ID")
    parser.add_argument("--results", type=Path, default=RESULTS_DIR / "linux-x86_64.json")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--slow-motion", type=float, default=2000.0)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    out = args.output or (args.data_dir / f"{args.left}_vs_{args.right}_london_dijkstra.mp4")
    render_pair(args.left, args.right, args.results, args.data_dir, out, args.slow_motion)


if __name__ == "__main__":
    main()
