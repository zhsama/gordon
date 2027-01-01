#!/usr/bin/env python3
"""Fetch real Central London OpenStreetMap data and build CSR graphs + label-free basemaps."""
from __future__ import annotations

import argparse
import collections
import heapq
import json
import math
import os
import struct
import time
from pathlib import Path

from config import DEFAULT_DATA_DIR, VIEWPORTS

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "GordonDijkstraBench/1.0"

ROADS_QUERY = """
[out:json][timeout:90];
(
  way["highway"~"^(motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link|tertiary|tertiary_link|unclassified|residential|living_street|road)$"]
     ["access"!~"^(private|no)$"]
     ["motor_vehicle"!~"^(private|no)$"]
     (51.430,-0.260,51.595,0.020);
);
(._;>;);
out body qt;
"""

LAND_WATER_QUERY = """
[out:json][timeout:60];
(
  way["natural"="water"](51.455,-0.225,51.565,-0.015);
  relation["natural"="water"](51.455,-0.225,51.565,-0.015);
  way["waterway"~"^(riverbank|canal|river)$"](51.455,-0.225,51.565,-0.015);
  relation["waterway"="riverbank"](51.455,-0.225,51.565,-0.015);
  way["leisure"~"^(park|garden|nature_reserve|recreation_ground|pitch|common)$"](51.455,-0.225,51.565,-0.015);
  relation["leisure"~"^(park|garden|nature_reserve|recreation_ground|common)$"](51.455,-0.225,51.565,-0.015);
  way["landuse"~"^(grass|meadow|forest|recreation_ground|village_green|cemetery)$"](51.455,-0.225,51.565,-0.015);
  relation["landuse"~"^(grass|meadow|forest|recreation_ground|cemetery)$"](51.455,-0.225,51.565,-0.015);
  way["natural"~"^(wood|heath|grassland)$"](51.455,-0.225,51.565,-0.015);
);
out geom qt;
"""


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def fetch_overpass(query: str, out_path: Path, force: bool = False) -> dict:
    if out_path.exists() and not force:
        print(f"Using cached {out_path} ({out_path.stat().st_size / 1e6:.2f} MB)")
        return json.loads(out_path.read_text(encoding="utf-8"))
    import urllib.parse
    import urllib.request

    print(f"Fetching {out_path.name} from Overpass API...", flush=True)
    t0 = time.time()
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(OVERPASS_URL, data=body, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw = resp.read()
    out_path.write_bytes(raw)
    print(f"Saved {out_path} ({len(raw) / 1e6:.2f} MB) in {time.time() - t0:.1f}s")
    return json.loads(raw)


def build_graphs(roads_data: dict, out_dir: Path) -> None:
    nodes = {e["id"]: (e["lat"], e["lon"]) for e in roads_data["elements"] if e["type"] == "node"}
    ways = [e for e in roads_data["elements"] if e["type"] == "way"]

    out_raw: dict[int, list[tuple[int, int]]] = collections.defaultdict(list)
    way_nodes_by_name: dict[str, set[int]] = collections.defaultdict(set)

    for w in ways:
        tags = w.get("tags", {})
        nds = w.get("nodes", [])
        if len(nds) < 2:
            continue
        hw, ow, junc = tags.get("highway", ""), tags.get("oneway", ""), tags.get("junction", "")
        if ow in ("yes", "true", "1") or junc == "roundabout" or hw in ("motorway", "motorway_link"):
            fwd, bwd = True, False
        elif ow in ("-1", "reverse"):
            fwd, bwd = False, True
        else:
            fwd, bwd = True, True
        name = tags.get("name", "")
        if name in (
            "Priory Road", "Studholme Street", "Richmond Road",
            "Trafalgar Square", "Westminster Bridge", "St Paul's Churchyard",
        ):
            way_nodes_by_name[name].update(nds)
        for a, b in zip(nds, nds[1:]):
            if a in nodes and b in nodes and a != b:
                d = max(1, int(round(haversine_m(*nodes[a], *nodes[b]) * 10.0)))
                if fwd:
                    out_raw[a].append((b, d))
                if bwd:
                    out_raw[b].append((a, d))

    for u in list(out_raw):
        best: dict[int, int] = {}
        for v, w in out_raw[u]:
            if v not in best or w < best[v]:
                best[v] = w
        out_raw[u] = sorted(best.items())

    in_raw: dict[int, list[tuple[int, int]]] = collections.defaultdict(list)
    for u, lst in out_raw.items():
        for v, w in lst:
            in_raw[v].append((u, w))

    def nearest_in(name: str, lat: float, lon: float) -> int:
        return min(
            (n for n in way_nodes_by_name[name] if n in out_raw),
            key=lambda n: haversine_m(*nodes[n], lat, lon),
        )

    dst1 = nearest_in("Trafalgar Square", 51.5080, -0.1281)
    dst2 = nearest_in("St Paul's Churchyard", 51.5139, -0.1000)
    dst3 = nearest_in("Westminster Bridge", 51.5009, -0.1220)

    # Largest weakly connected component containing Trafalgar Square
    undir: dict[int, list[int]] = collections.defaultdict(list)
    for u, lst in out_raw.items():
        for v, _ in lst:
            undir[u].append(v)
            undir[v].append(u)
    comp = {dst1}
    q = collections.deque([dst1])
    while q:
        u = q.popleft()
        for v in undir[u]:
            if v not in comp:
                comp.add(v)
                q.append(v)

    comp_ids = sorted(comp)
    id2i = {nid: i for i, nid in enumerate(comp_ids)}
    n_nodes = len(comp_ids)
    offsets = [0] * (n_nodes + 1)
    targets: list[int] = []
    weights: list[int] = []
    for i, nid in enumerate(comp_ids):
        offsets[i] = len(targets)
        for v, w in out_raw[nid]:
            if v in id2i:
                targets.append(id2i[v])
                weights.append(w)
    offsets[n_nodes] = len(targets)

    rev: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    for u in range(n_nodes):
        for e in range(offsets[u], offsets[u + 1]):
            rev[targets[e]].append((u, weights[e]))

    def rev_dijk(dst_idx: int, cand_idxs: list[int]) -> dict[int, int]:
        dist = {dst_idx: 0}
        pq = [(0, dst_idx)]
        rem = set(cand_idxs)
        res = {}
        while pq and rem:
            d, u = heapq.heappop(pq)
            if d > dist[u]:
                continue
            if u in rem:
                res[u] = d
                rem.remove(u)
            for v, w in rev[u]:
                nd = d + w
                if nd < dist.get(v, 10**18):
                    dist[v] = nd
                    heapq.heappush(pq, (nd, v))
        return res

    def dijk(offs, tgts, wgts, n, src, dst):
        dist = [10**18] * n
        prev = [-1] * n
        dist[src] = 0
        pq = [(0, src)]
        settled = 0
        while pq:
            d, u = heapq.heappop(pq)
            if d != dist[u]:
                continue
            settled += 1
            if u == dst:
                path = []
                c = dst
                while c != -1:
                    path.append(c)
                    c = prev[c]
                path.reverse()
                return d, settled, path
            for e in range(offs[u], offs[u + 1]):
                v = tgts[e]
                nd = d + wgts[e]
                if nd < dist[v]:
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        return -1, settled, []

    specs = [
        ("Priory Road", "Trafalgar Square", "Priory Road", dst1, 7.04),
        ("Studholme Street", "St Paul's", "Studholme Street", dst2, 5.88),
        ("Richmond Road", "Westminster Bridge", "Richmond Road", dst3, 8.97),
    ]
    full_routes = []
    ep_osm = []
    for s_label, d_label, s_way, dst_osm, ref_km in specs:
        dst_idx = id2i[dst_osm]
        cands = [id2i[n] for n in way_nodes_by_name[s_way] if n in id2i]
        dm = rev_dijk(dst_idx, cands)
        src_idx = min(dm, key=lambda idx: abs(dm[idx] / 10000.0 - ref_km))
        dist_dm, settled, path = dijk(offsets, targets, weights, n_nodes, src_idx, dst_idx)
        ep_osm.append((comp_ids[src_idx], dst_osm))
        full_routes.append({
            "start_name": s_label,
            "end_name": d_label,
            "src": src_idx,
            "dst": dst_idx,
            "src_latlon": list(nodes[comp_ids[src_idx]]),
            "dst_latlon": list(nodes[dst_osm]),
            "dist_dm": dist_dm,
            "dist_km": round(dist_dm / 10000.0, 2),
            "settled": settled,
            "path_len": len(path),
        })

    with (out_dir / "london_csr.bin").open("wb") as f:
        f.write(struct.pack("<4I", 0x31465247, n_nodes, len(targets), 0))
        f.write(struct.pack(f"<{n_nodes + 1}I", *offsets))
        f.write(struct.pack(f"<{len(targets)}I", *targets))
        f.write(struct.pack(f"<{len(targets)}I", *weights))
    (out_dir / "london_meta.json").write_text(
        json.dumps({"n_nodes": n_nodes, "n_edges": len(targets), "routes": full_routes}, indent=2)
    )

    # Contract degree-2 chains while preserving full curved OSM polylines
    pinned = {x for pair in ep_osm for x in pair}
    kept = set()
    for u in set(out_raw) | set(in_raw):
        if u in pinned:
            kept.add(u)
            continue
        outs, ins = out_raw[u], in_raw[u]
        oset, iset = {v for v, _ in outs}, {v for v, _ in ins}
        if not (
            (len(outs) == 1 and len(ins) == 1 and outs[0][0] != ins[0][0])
            or (len(outs) == 2 and len(ins) == 2 and len(oset) == 2 and oset == iset)
        ):
            kept.add(u)

    best_edge: dict[tuple[int, int], tuple[int, list[int]]] = {}
    for u in kept:
        for nxt, w0 in out_raw[u]:
            prev_n, cur, tw = u, nxt, w0
            chain = [u, cur]
            seen = {u, cur}
            ok = True
            while cur not in kept:
                cands = [(v, w) for v, w in out_raw[cur] if v != prev_n]
                if len(cands) != 1:
                    ok = False
                    break
                v, w = cands[0]
                if v in seen and v not in kept:
                    ok = False
                    break
                prev_n, cur, tw = cur, v, tw + w
                chain.append(cur)
                seen.add(cur)
            if ok and cur in kept and cur != u:
                if (u, cur) not in best_edge or tw < best_edge[(u, cur)][0]:
                    best_edge[(u, cur)] = (tw, chain)

    undir_c: dict[int, list[int]] = collections.defaultdict(list)
    for u, v in best_edge:
        undir_c[u].append(v)
        undir_c[v].append(u)
    comp_c = {ep_osm[0][1]}
    qc = collections.deque([ep_osm[0][1]])
    while qc:
        u = qc.popleft()
        for v in undir_c[u]:
            if v not in comp_c:
                comp_c.add(v)
                qc.append(v)

    c_ids = sorted(comp_c)
    c_id2i = {nid: i for i, nid in enumerate(c_ids)}
    cn = len(c_ids)
    adj_c: list[list[tuple[int, int, list[int]]]] = [[] for _ in range(cn)]
    for (u, v), (w, chain) in best_edge.items():
        if u in c_id2i and v in c_id2i:
            adj_c[c_id2i[u]].append((c_id2i[v], w, chain))

    c_off = [0] * (cn + 1)
    c_tgt, c_wgt, g_off, g_coords = [], [], [], []
    for i, lst in enumerate(adj_c):
        c_off[i] = len(c_tgt)
        for v, w, chain in sorted(lst, key=lambda x: x[0]):
            c_tgt.append(v)
            c_wgt.append(w)
            g_off.append(len(g_coords) // 2)
            for nid in chain:
                lat, lon = nodes[nid]
                g_coords.append(lat)
                g_coords.append(lon)
    c_off[cn] = len(c_tgt)
    g_off.append(len(g_coords) // 2)

    c_routes = []
    for r, (s_osm, t_osm) in zip(full_routes, ep_osm):
        si, ti = c_id2i[s_osm], c_id2i[t_osm]
        dm, st, path = dijk(c_off, c_tgt, c_wgt, cn, si, ti)
        assert dm == r["dist_dm"]
        c_routes.append({
            "start_name": r["start_name"],
            "end_name": r["end_name"],
            "src": si,
            "dst": ti,
            "src_latlon": list(nodes[s_osm]),
            "dst_latlon": list(nodes[t_osm]),
            "dist_dm": dm,
            "dist_km": round(dm / 10000.0, 2),
            "settled": st,
            "path_len": len(path),
        })

    with (out_dir / "london_contracted_csr.bin").open("wb") as f:
        f.write(struct.pack("<4I", 0x31465247, cn, len(c_tgt), 0))
        f.write(struct.pack(f"<{cn + 1}I", *c_off))
        f.write(struct.pack(f"<{len(c_tgt)}I", *c_tgt))
        f.write(struct.pack(f"<{len(c_tgt)}I", *c_wgt))
    with (out_dir / "london_contracted_geom.bin").open("wb") as f:
        f.write(struct.pack("<2I", len(c_tgt), len(g_coords) // 2))
        f.write(struct.pack(f"<{len(c_tgt) + 1}I", *g_off))
        f.write(struct.pack(f"<{len(g_coords)}f", *g_coords))
    with (out_dir / "london_contracted_nodes.bin").open("wb") as f:
        flat = [c for nid in c_ids for c in nodes[nid]]
        f.write(struct.pack(f"<{2 * cn}f", *flat))
    (out_dir / "london_contracted_meta.json").write_text(
        json.dumps({"n_nodes": cn, "n_edges": len(c_tgt), "routes": c_routes}, indent=2)
    )
    print(f"Built CSR graphs in {out_dir}: full={n_nodes} nodes, contracted={cn} nodes / {len(c_tgt)} edges")


def render_basemaps(roads_data: dict, lw_data: dict, out_dir: Path) -> None:
    from PIL import Image, ImageDraw

    w_px, h_px, ss = 958, 864, 2

    def lon_to_mx(lon): return (lon + 180.0) / 360.0
    def lat_to_my(lat): return (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0

    def stitch_ways(way_geoms):
        segs = [list(g) for g in way_geoms if len(g) >= 2]
        rings = []
        while segs:
            cur = segs.pop()
            changed = True
            while changed and cur[0] != cur[-1]:
                changed = False
                for i, s in enumerate(segs):
                    if s[0] == cur[-1]:
                        cur.extend(s[1:]); segs.pop(i); changed = True; break
                    elif s[-1] == cur[-1]:
                        cur.extend(reversed(s[:-1])); segs.pop(i); changed = True; break
                    elif s[-1] == cur[0]:
                        cur = s[:-1] + cur; segs.pop(i); changed = True; break
                    elif s[0] == cur[0]:
                        cur = list(reversed(s[1:])) + cur; segs.pop(i); changed = True; break
            if len(cur) >= 3:
                rings.append(cur)
        return rings

    def is_water(tags):
        return tags.get("natural") == "water" or tags.get("waterway") in ("riverbank", "canal", "river")

    park_polys, water_polys, water_lines = [], [], []
    for el in lw_data["elements"]:
        tags = el.get("tags", {})
        wf = is_water(tags)
        if el["type"] == "way":
            geom = el.get("geometry")
            if not geom or len(geom) < 2:
                continue
            pts = [(p["lat"], p["lon"]) for p in geom]
            if wf:
                if tags.get("waterway") in ("canal", "river") and pts[0] != pts[-1]:
                    water_lines.append((pts, tags.get("waterway")))
                elif len(pts) >= 3:
                    water_polys.append(([pts], []))
            elif len(pts) >= 3:
                park_polys.append(([pts], []))
        elif el["type"] == "relation":
            outers, inners = [], []
            for m in el.get("members", []):
                if m.get("type") == "way" and "geometry" in m:
                    pts = [(p["lat"], p["lon"]) for p in m["geometry"]]
                    (inners if m.get("role") == "inner" else outers).append(pts)
            orings, irings = stitch_ways(outers), stitch_ways(inners)
            if orings:
                (water_polys if wf else park_polys).append((orings, irings))

    rd_nodes = {e["id"]: (e["lat"], e["lon"]) for e in roads_data["elements"] if e["type"] == "node"}
    roads_by_tier = collections.defaultdict(list)
    tier_map = {
        "residential": 0, "living_street": 0, "unclassified": 0, "road": 0,
        "tertiary": 1, "tertiary_link": 1, "secondary": 2, "secondary_link": 2,
        "primary": 3, "primary_link": 3, "trunk": 4, "trunk_link": 4, "motorway": 4, "motorway_link": 4,
    }
    for e in roads_data["elements"]:
        if e["type"] == "way":
            pts = [rd_nodes[nid] for nid in e.get("nodes", []) if nid in rd_nodes]
            if len(pts) >= 2:
                roads_by_tier[tier_map.get(e.get("tags", {}).get("highway", ""), 0)].append(pts)

    bg_col = (237, 234, 227)
    park_col, park_out = (195, 226, 182), (182, 214, 170)
    water_col, water_out = (122, 193, 231), (106, 178, 218)
    road_styles = {
        0: (3, 2, (218, 214, 206), (250, 249, 246)),
        1: (5, 3, (212, 207, 198), (255, 255, 253)),
        2: (7, 4, (206, 200, 190), (255, 254, 250)),
        3: (9, 5, (198, 192, 180), (255, 252, 242)),
        4: (10, 6, (192, 185, 173), (255, 248, 232)),
    }

    for vp in VIEWPORTS:
        sw, sh = w_px * ss, h_px * ss
        cx, cy = lon_to_mx(vp["lon"]), lat_to_my(vp["lat"])
        k = 512.0 * (2.0 ** vp["zoom"]) * ss

        def proj(lat, lon):
            return (sw * 0.5 + (lon_to_mx(lon) - cx) * k, sh * 0.5 + (lat_to_my(lat) - cy) * k)

        img = Image.new("RGB", (sw, sh), bg_col)
        draw = ImageDraw.Draw(img)

        def draw_polys(polys, fcol, hcol, ocol):
            for orings, irings in polys:
                for ring in orings:
                    pxs = [proj(lat, lon) for lat, lon in ring]
                    xs, ys = [p[0] for p in pxs], [p[1] for p in pxs]
                    if max(xs) < -20 or min(xs) > sw + 20 or max(ys) < -20 or min(ys) > sh + 20:
                        continue
                    draw.polygon(pxs, fill=fcol, outline=ocol)
                for ring in irings:
                    pxs = [proj(lat, lon) for lat, lon in ring]
                    xs, ys = [p[0] for p in pxs], [p[1] for p in pxs]
                    if max(xs) < -20 or min(xs) > sw + 20 or max(ys) < -20 or min(ys) > sh + 20:
                        continue
                    draw.polygon(pxs, fill=hcol)

        draw_polys(park_polys, park_col, bg_col, park_out)
        for pts, wt in water_lines:
            pxs = [proj(lat, lon) for lat, lon in pts]
            xs, ys = [p[0] for p in pxs], [p[1] for p in pxs]
            if max(xs) < -20 or min(xs) > sw + 20 or max(ys) < -20 or min(ys) > sh + 20:
                continue
            draw.line(pxs, fill=water_col, width=4 if wt == "canal" else 6, joint="curve")
        draw_polys(water_polys, water_col, bg_col, water_out)

        proj_tiers = {}
        for tier in range(5):
            plist = []
            for pts in roads_by_tier[tier]:
                pxs = [proj(lat, lon) for lat, lon in pts]
                xs, ys = [p[0] for p in pxs], [p[1] for p in pxs]
                if max(xs) < -20 or min(xs) > sw + 20 or max(ys) < -20 or min(ys) > sh + 20:
                    continue
                plist.append(pxs)
            proj_tiers[tier] = plist

        for tier in range(5):
            cw, _, ccol, _ = road_styles[tier]
            for pxs in proj_tiers[tier]:
                draw.line(pxs, fill=ccol, width=cw, joint="curve")
        for tier in range(5):
            _, fw, _, fcol = road_styles[tier]
            for pxs in proj_tiers[tier]:
                draw.line(pxs, fill=fcol, width=fw, joint="curve")

        out_p = out_dir / f"{vp['key']}_base.png"
        img.resize((w_px, h_px), Image.Resampling.LANCZOS).save(out_p)
        print(f"Rendered {out_p}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--force-fetch", action="store_true")
    parser.add_argument("--skip-basemaps", action="store_true")
    args = parser.parse_args()

    args.data_dir.mkdir(parents=True, exist_ok=True)
    roads = fetch_overpass(ROADS_QUERY, args.data_dir / "london_roads.json", args.force_fetch)
    build_graphs(roads, args.data_dir)
    if not args.skip_basemaps:
        lw = fetch_overpass(LAND_WATER_QUERY, args.data_dir / "london_land_water.json", args.force_fetch)
        render_basemaps(roads, lw, args.data_dir)


if __name__ == "__main__":
    main()
