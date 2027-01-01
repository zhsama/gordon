#!/usr/bin/env python3
"""Pluggable multi-language London Dijkstra benchmark runner.

Auto-discovers every language under `bench/dijkstra/langs/<id>/lang.json`, builds cleanly,
verifies exact shortest-path parity against ground truth, and runs controlled interleaved
benchmarks across:
  - `spawn`:  whole-process cold CLI (startup + graph load + alloc + Dijkstra + RSS/minflt)
  - `warm`:   in-process warm queries with reusable pre-allocated buffers (pure Dijkstra)
  - `alloc`:  in-process fresh allocation/deallocation churn per query (allocator/arena stress)

Examples:
  python3 bench/dijkstra/run.py --langs gordon rust c blood rattle grace ichor
  python3 bench/dijkstra/run.py --langs gordon rust --modes spawn warm alloc --runs 21
  python3 bench/dijkstra/run.py --list-langs
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import platform
import re
import shutil
import statistics
import struct
import subprocess
import tempfile
import time
from pathlib import Path

from config import BENCH_DIR, DEFAULT_DATA_DIR, REPO_ROOT, RESULTS_DIR, discover_languages, load_graph_meta


def resolve_tool_paths(args) -> dict[str, Path | None]:
    def pick(explicit, candidates):
        if explicit:
            p = Path(explicit)
            return p if p.exists() else None
        for c in candidates:
            if not c:
                continue
            p = Path(c)
            if p.exists():
                return p
            w = shutil.which(str(c))
            if w:
                return Path(w)
        return None

    return {
        "gordon": pick(args.gordon_bin, [REPO_ROOT / "bin/gordon", "gordon"]),
        "rustc": pick(args.rustc_bin, ["/usr/bin/rustc", "rustc"]),
        "clang": pick(args.clang_bin, ["/tmp/gordan-comparators/llvm/usr/lib/llvm-19/bin/clang", "clang-19", "clang", "gcc"]),
        "clang_libdir": pick(args.clang_libdir, ["/tmp/gordan-comparators/llvm/usr/lib/x86_64-linux-gnu"]),
        "blood": pick(args.blood_bin, ["/tmp/gordan-comparators/blood/blood", "blood"]),
        "rattle_wrapper": pick(args.rattle_wrapper, ["/tmp/gordan-comparators/build-rattle", "build-rattle"]),
        "grace": pick(args.grace_bin, [
            REPO_ROOT / "build/upstream-grace/toolchains/v0.5.2/grace",
            REPO_ROOT / "build/upstream-grace/toolchains/v0.5.2/grace",
            "grace",
        ]),
        "ichor": pick(args.ichor_bin, [
            REPO_ROOT / "build/upstream-ichor/bin/ichor",
            REPO_ROOT / "build/upstream-ichor/bin/ichor",
            "ichor",
        ]),
        "ichor_rt": pick(args.ichor_rt, [
            REPO_ROOT / "build/upstream-ichor/src/runtime/runtime.ichor",
            REPO_ROOT / "build/upstream-ichor/src/runtime/runtime.ichor",
        ]),
    }


def needed_libs(binary: Path) -> list[str]:
    out = subprocess.check_output(["readelf", "-Wd", str(binary)], text=True)
    return re.findall(r"\(NEEDED\).*?\[(.*?)\]", out)


def build_language(lang_id: str, meta: dict, tools: dict[str, Path | None], build_dir: Path, build_runs: int) -> tuple[Path, dict]:
    lang_dir = Path(meta["dir"])
    out_bin = build_dir / f"dijkstra_{lang_id}"
    env = os.environ.copy()
    cwd = lang_dir
    version_str = ""

    # Custom build_cmd hook in lang.json allows adding any new language with zero edits to run.py!
    if "build_cmd" in meta:
        cmd_tpl = meta["build_cmd"]
        def make_cmd(out_p, fresh_dir):
            return [tok.format(src=str(lang_dir), out=str(out_p), cache=str(fresh_dir)) for tok in cmd_tpl]
        ver_cmd = meta.get("version_cmd")
        if ver_cmd:
            version_str = subprocess.check_output(ver_cmd, text=True, stderr=subprocess.STDOUT).splitlines()[0].strip()
    elif lang_id == "gordon":
        gbin = tools["gordon"]
        if not gbin:
            raise RuntimeError("missing gordon binary")
        version_str = subprocess.check_output([str(gbin), "--version"], text=True).strip()
        def make_cmd(out_p, _fresh):
            return [str(gbin), "build", str(lang_dir / "main.gd"), "-o", str(out_p)]
    elif lang_id == "rust":
        rbin = tools["rustc"]
        if not rbin:
            raise RuntimeError("missing rustc binary")
        version_str = subprocess.check_output([str(rbin), "--version"], text=True).strip()
        def make_cmd(out_p, _fresh):
            return [
                str(rbin), "--edition", "2024", "-C", "opt-level=3", "-C", "target-cpu=x86-64-v3",
                "-C", "codegen-units=1", "-C", "lto=fat", "-C", "panic=abort", "-C", "strip=symbols",
                str(lang_dir / "main.rs"), "-o", str(out_p),
            ]
    elif lang_id == "c":
        cbin = tools["clang"]
        if not cbin:
            raise RuntimeError("missing clang/gcc binary")
        if tools["clang_libdir"]:
            env["LD_LIBRARY_PATH"] = f"{tools['clang_libdir']}:{env.get('LD_LIBRARY_PATH', '')}".rstrip(":")
        version_str = subprocess.check_output([str(cbin), "--version"], text=True, env=env).splitlines()[0].strip()
        def make_cmd(out_p, _fresh):
            return [str(cbin), "-std=c11", "-O3", "-march=x86-64-v3", "-DNDEBUG", "-s", str(lang_dir / "main.c"), "-o", str(out_p)]
    elif lang_id == "blood":
        bbin = tools["blood"]
        if not bbin:
            raise RuntimeError("missing blood binary")
        llvm_bin = tools["clang"].parent if tools["clang"] else None
        extra_paths = [str(bbin.parent)] + ([str(llvm_bin)] if llvm_bin else [])
        env["PATH"] = ":".join(extra_paths) + ":" + env.get("PATH", "")
        if tools["clang_libdir"]:
            env["LD_LIBRARY_PATH"] = f"{tools['clang_libdir']}:{env.get('LD_LIBRARY_PATH', '')}".rstrip(":")
        env["BLOOD_TOOLCHAIN"] = "local"
        env["BLOOD_CPU"] = "x86-64-v3"
        env["BLOOD_JOBS"] = "1"
        version_str = subprocess.check_output([str(bbin), "--version"], text=True, env=env).strip()
        def make_cmd(out_p, fresh):
            return [str(bbin), "build", "--release", "--opt", "3", "--lto", "thin", "--offline", "-o", str(out_p)]
    elif lang_id == "rattle":
        rw = tools["rattle_wrapper"]
        if not rw:
            raise RuntimeError("missing build-rattle wrapper")
        version_str = "rattle 3237c1496"
        def make_cmd(out_p, _fresh):
            return [str(rw), str(lang_dir / "main.rs"), str(out_p)]
    elif lang_id == "grace":
        gr = tools["grace"]
        if not gr:
            raise RuntimeError("missing grace binary")
        env["PATH"] = "/usr/bin:/bin"
        version_str = subprocess.check_output([str(gr), "--version"], text=True, env=env).strip()
        def make_cmd(out_p, _fresh):
            return [str(gr), "build", str(lang_dir / "main.grace"), "--release", "-o", str(out_p)]
    elif lang_id == "ichor":
        ic = tools["ichor"]
        if not ic:
            raise RuntimeError("missing ichor binary")
        ic_rt = tools.get("ichor_rt") or (ic.parent.parent / "src/runtime/runtime.ichor")
        env["ICHOR_THREADS"] = "1"
        env["PATH"] = "/nonexistent"
        version_str = subprocess.check_output([str(ic), "--version"], text=True, env=env).strip()
        def make_cmd(out_p, _fresh):
            cmd = [str(ic), "build", "--release"]
            if ic_rt.exists():
                cmd.extend(["--rt", str(ic_rt)])
            cmd.extend([str(lang_dir / "main.ichor"), "-o", str(out_p)])
            return cmd
    else:
        raise RuntimeError(f"Language '{lang_id}' has no built-in builder and no 'build_cmd' in lang.json")

    times_ms = []
    last_cmd = []
    for i in range(build_runs):
        fresh = Path(tempfile.mkdtemp(prefix=f"dijk-build-{lang_id}-"))
        try:
            if out_bin.exists():
                out_bin.unlink()
            run_env = dict(env)
            if lang_id == "blood":
                run_env["BLOOD_CACHE_DIR"] = str(fresh / "cache")
                run_env["TMPDIR"] = str(fresh / "tmp")
                Path(run_env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
            cmd = make_cmd(out_bin, fresh)
            last_cmd = cmd
            t0 = time.perf_counter_ns()
            res = subprocess.run(cmd, cwd=cwd, env=run_env, capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"Build failed for {lang_id} (rc={res.returncode}):\nCMD: {cmd}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            dt = (time.perf_counter_ns() - t0) / 1e6
            times_ms.append(round(dt, 3))
        finally:
            shutil.rmtree(fresh, ignore_errors=True)

    # Strip non-sectionless binaries for fair size comparison (without breaking binaries)
    raw_bytes = out_bin.stat().st_size
    stripped_bin = build_dir / f"dijkstra_{lang_id}.stripped"
    shutil.copy2(out_bin, stripped_bin)
    secs = subprocess.check_output(["readelf", "-WS", str(stripped_bin)], text=True)
    if "There are no sections in this file" not in secs:
        subprocess.run(["strip", "--strip-all", str(stripped_bin)], check=False)
    stripped_bytes = stripped_bin.stat().st_size
    stripped_bin.unlink(missing_ok=True)

    info = {
        "display_name": meta["display_name"],
        "version": version_str,
        "clock_mode": meta.get("clock_mode", "absolute"),
        "build_ms_samples": times_ms,
        "median_build_ms": round(statistics.median(times_ms), 3),
        "raw_bytes": raw_bytes,
        "stripped_bytes": stripped_bytes,
        "needed": needed_libs(out_bin),
        "command_example": [Path(c).name if i == 0 else c for i, c in enumerate(last_cmd)],
    }
    print(f"BUILD {lang_id:10s}: med={info['median_build_ms']:8.3f}ms  stripped={stripped_bytes:7d} B  needed={info['needed']}", flush=True)
    return out_bin, info


def check_result(result: dict, route: dict) -> None:
    for field, key in (("dist", "dist_dm"), ("settled", "settled"), ("path_len", "path_len")):
        if int(result[field]) != route[key]:
            raise ValueError(f"{route['src']} -> {route['dst']} {field}: {result[field]} != {route[key]}")


def verify_dump_parity(binaries: dict[str, Path], routes: list[dict], csr_path: Path,
                       data_dir: Path, build_dir: Path, *, require_exact: bool = False) -> None:
    print("\n=== Verifying shortest-path & trace parity across all languages ===")
    for r_idx, r in enumerate(routes, 1):
        canonical_bytes = None
        for lid, exe in binaries.items():
            out_t = build_dir / f"verify_r{r_idx}_{lid}.bin"
            p = subprocess.run([str(exe), "dump", str(csr_path), str(r["src"]), str(r["dst"]), str(out_t)], capture_output=True, text=True, check=True)
            raw = out_t.read_bytes()
            d, s, pl = struct.unpack_from("<3I", raw, 0)
            check_result({"dist": d, "settled": s, "path_len": pl}, r)
            expected_size = (3 + s * 2 + pl) * 4
            if len(raw) != expected_size:
                raise ValueError(f"{lid} r{r_idx} trace size {len(raw)} != {expected_size}")
            path_start = 12 + s * 8
            p_src, p_dst = struct.unpack_from("<I", raw, path_start)[0], struct.unpack_from("<I", raw, len(raw) - 4)[0]
            if p_src != r["src"] or p_dst != r["dst"]:
                raise ValueError(f"{lid} r{r_idx} path endpoints {p_src}..{p_dst}")
            if canonical_bytes is None:
                canonical_bytes = raw
                (data_dir / f"canonical_trace_r{r_idx}.bin").write_bytes(raw)
            same = (raw == canonical_bytes)
            if require_exact and not same:
                raise ValueError(f"{lid} r{r_idx} trace or path differs from reference")
            print(f"  r{r_idx} {lid:8s}: dist={d} dm ({d/10000:.2f} km) settled={s} path={pl} exact_trace_match={same}")


def run_spawn_once(launcher: Path, cpu: str, exe: Path, csr_path: Path, src: int, dst: int, cp_interval: int, clock_mode: str) -> dict:
    p = subprocess.run(
        ["taskset", "-c", cpu, str(launcher), "spawn", str(exe), str(csr_path), str(src), str(dst), str(cp_interval)],
        capture_output=True, text=True, check=True,
    )
    res: dict = {}
    cps: list[tuple[int, int]] = []
    for line in p.stdout.strip().splitlines():
        if line.startswith("RESULT ") or line.startswith("LAUNCH "):
            for tok in line.split()[1:]:
                k, v = tok.split("=")
                res[k] = int(v)
        elif line.startswith("CP "):
            _, c, t = line.split()
            cps.append((int(c), int(t)))

    # Normalize relative/external clock modes onto the exact t_spawn=0 timeline!
    if clock_mode == "relative" or res.get("startup_ns", -1) < 0:
        prog_found = res["found_ns"]
        # Estimate process startup cleanly from wall_ns minus in-program runtime (excluding ~20us exit teardown)
        est_startup = max(0, res["wall_ns"] - prog_found)
        res["startup_ns"] = est_startup
        res["search_start_ns"] = est_startup + res["search_start_ns"]
        res["found_ns"] = est_startup + prog_found
        cps = [(c, est_startup + t) for c, t in cps]
    elif clock_mode == "external":
        res["startup_ns"] = 0
        res["search_start_ns"] = 0
        res["found_ns"] = res["wall_ns"]
        cps = []

    res["cps"] = cps
    return res


def bench_spawn_interleaved(launcher: Path, cpu: str, routes: list[dict], csr_path: Path,
                            binaries: dict[str, Path], lang_metas: dict[str, dict],
                            warmups: int, runs: int, cp_interval: int) -> list[dict]:
    results = []
    names = list(binaries.keys())
    for r in routes:
        per_lang: dict[str, list[dict]] = {n: [] for n in names}
        for it in range(-warmups, runs):
            order = names[it % len(names):] + names[:it % len(names)]
            for lid in order:
                s = run_spawn_once(launcher, cpu, binaries[lid], csr_path, r["src"], r["dst"], cp_interval, lang_metas[lid].get("clock_mode", "absolute"))
                check_result(s, r)
                if s["found_ns"] <= 0:
                    raise ValueError(f"{lid} invalid spawn time")
                if it >= 0:
                    per_lang[lid].append(s)
        row = {"route": r, "tools": {}}
        for lid, samples in per_lang.items():
            ordered = sorted(samples, key=lambda x: x["found_ns"])
            med = ordered[len(ordered) // 2]
            row["tools"][lid] = {
                "clock_mode": lang_metas[lid].get("clock_mode", "absolute"),
                "median_wall_ms": statistics.median(x["wall_ns"] for x in samples) / 1e6,
                "median_found_ms": statistics.median(x["found_ns"] for x in samples) / 1e6,
                "median_startup_ms": statistics.median(x["startup_ns"] for x in samples) / 1e6,
                "median_load_ms": statistics.median(x["load_ns"] for x in samples) / 1e6,
                "median_setup_ms": statistics.median(x["setup_ns"] for x in samples) / 1e6,
                "median_search_start_ms": statistics.median(x["search_start_ns"] for x in samples) / 1e6,
                "median_search_ms": statistics.median(x["search_ns"] for x in samples) / 1e6,
                "median_maxrss_kib": int(statistics.median(x["maxrss_kib"] for x in samples)),
                "median_minflt": int(statistics.median(x["minflt"] for x in samples)),
                "min_found_ms": min(x["found_ns"] for x in samples) / 1e6,
                "max_found_ms": max(x["found_ns"] for x in samples) / 1e6,
                "median_trace": {
                    "startup_ns": med["startup_ns"],
                    "load_ns": med["load_ns"],
                    "setup_ns": med["setup_ns"],
                    "search_start_ns": med["search_start_ns"],
                    "search_ns": med["search_ns"],
                    "found_ns": med["found_ns"],
                    "wall_ns": med["wall_ns"],
                    "maxrss_kib": med["maxrss_kib"],
                    "minflt": med["minflt"],
                    "settled": med["settled"],
                    "cps": med["cps"],
                },
            }
        results.append(row)
    return results


def bench_inproc(launcher: Path, cpu: str, routes: list[dict], csr_path: Path,
                 binaries: dict[str, Path], submode: str, warmups: int, runs: int) -> list[dict]:
    results = []
    for r in routes:
        row = {"route": r, "tools": {}}
        for lid, exe in binaries.items():
            p = subprocess.run(
                ["taskset", "-c", cpu, str(launcher), "bench", str(exe), str(csr_path), str(r["src"]), str(r["dst"]), str(warmups), str(runs), submode],
                capture_output=True, text=True, check=True,
            )
            setups, searches, totals = [], [], []
            maxrss_kib, minflt = 0, 0
            for line in p.stdout.strip().splitlines():
                if line.startswith("RUN "):
                    kv = dict(tok.split("=") for tok in line.split()[2:])
                    check_result(kv, r)
                    if int(kv["total_ns"]) <= 0:
                        raise ValueError(f"{lid} invalid {submode} time")
                    setups.append(int(kv["setup_ns"]) / 1e6)
                    searches.append(int(kv["search_ns"]) / 1e6)
                    totals.append(int(kv["total_ns"]) / 1e6)
                elif line.startswith("LAUNCH "):
                    kv = dict(tok.split("=") for tok in line.split()[1:])
                    maxrss_kib = int(kv["maxrss_kib"])
                    minflt = int(kv["minflt"])
            if len(totals) != runs:
                raise ValueError(f"{lid} expected {runs} {submode} samples, got {len(totals)}")
            row["tools"][lid] = {
                "median_setup_ms": statistics.median(setups),
                "median_search_ms": statistics.median(searches),
                "median_total_ms": statistics.median(totals),
                "min_total_ms": min(totals),
                "max_total_ms": max(totals),
                "maxrss_kib": maxrss_kib,
                "minflt": minflt,
            }
        results.append(row)
    return results


def main() -> None:
    all_langs = discover_languages()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list-langs", action="store_true", help="List discovered language plugins and exit")
    parser.add_argument("--langs", nargs="+", default=list(all_langs.keys()), help="Languages to benchmark")
    parser.add_argument("--modes", nargs="+", choices=("spawn", "warm", "alloc"), default=["spawn", "warm", "alloc"])
    parser.add_argument("--also-full", action="store_true", help="Also run warm/alloc on the 261k full OSM graph")
    parser.add_argument("--runs", type=int, default=21)
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--cp-interval", type=int, default=128)
    parser.add_argument("--cpu", default="2")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output", type=Path, default=RESULTS_DIR / "linux-x86_64.json")
    parser.add_argument("--gordon-bin", default=None)
    parser.add_argument("--rustc-bin", default=None)
    parser.add_argument("--clang-bin", default=None)
    parser.add_argument("--clang-libdir", default=None)
    parser.add_argument("--blood-bin", default=None)
    parser.add_argument("--rattle-wrapper", default=None)
    parser.add_argument("--grace-bin", default=None)
    parser.add_argument("--ichor-bin", default=None)
    parser.add_argument("--ichor-rt", default=None)
    args = parser.parse_args()

    if args.list_langs:
        for lid, meta in all_langs.items():
            print(f"{lid:10s}  {meta['display_name']:12s}  {meta.get('description', '')}")
        return

    for lid in args.langs:
        if lid not in all_langs:
            raise SystemExit(f"Unknown language '{lid}'. Discovered: {sorted(all_langs)}")

    tools = resolve_tool_paths(args)
    build_dir = Path(tempfile.mkdtemp(prefix="gordon-dijkstra-bench-"))
    try:
        # Compile C launcher
        launcher = build_dir / "launch_bench"
        subprocess.run(["gcc", "-O2", str(BENCH_DIR / "launch_bench.c"), "-o", str(launcher)], check=True)

        print("=== Building languages ===")
        binaries: dict[str, Path] = {}
        builds: dict[str, dict] = {}
        for lid in args.langs:
            exe, info = build_language(lid, all_langs[lid], tools, build_dir, args.builds)
            binaries[lid] = exe
            builds[lid] = info

        c_csr, c_meta = load_graph_meta(args.data_dir, full=False)
        verify_dump_parity(binaries, c_meta["routes"], c_csr, args.data_dir, build_dir)

        report: dict = {
            "machine": {
                "utc": datetime.now(timezone.utc).isoformat(),
                "platform": platform.platform(),
                "cpu": re.search(r"^model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text(), re.M).group(1),
                "logical_cpus": os.cpu_count(),
                "pinned_cpu": int(args.cpu),
            },
            "config": {
                "langs": args.langs,
                "modes": args.modes,
                "runs": args.runs,
                "warmups": args.warmups,
                "cp_interval": args.cp_interval,
            },
            "graph_contracted": {"n_nodes": c_meta["n_nodes"], "n_edges": c_meta["n_edges"], "size_bytes": c_csr.stat().st_size},
            "builds": builds,
        }

        if "spawn" in args.modes:
            print(f"\n=== Mode 1: Whole-Process Pure (cp=0, {args.runs} interleaved runs, 44.4k graph) ===")
            report["spawn_pure_contracted"] = bench_spawn_interleaved(
                launcher, args.cpu, c_meta["routes"], c_csr, binaries, all_langs, args.warmups, args.runs, 0
            )
            for row in report["spawn_pure_contracted"]:
                r = row["route"]
                print(f"\nRoute: {r['start_name']} -> {r['end_name']} ({r['dist_km']:.2f} km)")
                for lid, st in row["tools"].items():
                    print(f"  {lid:8s}: found={st['median_found_ms']:.3f}ms (wall={st['median_wall_ms']:.3f}ms) | start={st['median_startup_ms']:.3f} load={st['median_load_ms']:.3f} setup={st['median_setup_ms']:.3f} search={st['median_search_ms']:.3f} | RSS={st['median_maxrss_kib']}KiB minflt={st['median_minflt']}")

            print(f"\n=== Mode 1b: Whole-Process Timed Traces (cp={args.cp_interval}, {args.runs} interleaved runs) ===")
            report["spawn_traced_contracted"] = bench_spawn_interleaved(
                launcher, args.cpu, c_meta["routes"], c_csr, binaries, all_langs, args.warmups, args.runs, args.cp_interval
            )
            for row in report["spawn_traced_contracted"]:
                r = row["route"]
                print(f"\nTraced: {r['start_name']} -> {r['end_name']}")
                for lid, st in row["tools"].items():
                    mt = st["median_trace"]
                    print(f"  {lid:8s}: found={mt['found_ns']/1e6:.3f}ms  search_start={mt['search_start_ns']/1e6:.3f}ms  cps={len(mt['cps'])}")

        if "warm" in args.modes:
            print(f"\n=== Mode 2: In-Process Warm Reusable Buffers ({args.runs} runs, 44.4k graph) ===")
            report["warm_contracted"] = bench_inproc(launcher, args.cpu, c_meta["routes"], c_csr, binaries, "warm", max(3, args.warmups), args.runs)
            for row in report["warm_contracted"]:
                r = row["route"]
                print(f"\nWarm 44.4k: {r['start_name']} -> {r['end_name']}")
                for lid, st in row["tools"].items():
                    print(f"  {lid:8s}: total={st['median_total_ms']:.3f}ms (setup={st['median_setup_ms']:.3f} + search={st['median_search_ms']:.3f}) | RSS={st['maxrss_kib']}KiB minflt={st['minflt']}")

        if "alloc" in args.modes:
            print(f"\n=== Mode 3: In-Process Fresh-Allocation Churn per Query ({args.runs} runs, 44.4k graph) ===")
            report["alloc_contracted"] = bench_inproc(launcher, args.cpu, c_meta["routes"], c_csr, binaries, "alloc", max(3, args.warmups), args.runs)
            for row in report["alloc_contracted"]:
                r = row["route"]
                print(f"\nAlloc 44.4k: {r['start_name']} -> {r['end_name']}")
                for lid, st in row["tools"].items():
                    print(f"  {lid:8s}: total={st['median_total_ms']:.3f}ms (setup={st['median_setup_ms']:.3f} + search={st['median_search_ms']:.3f}) | RSS={st['maxrss_kib']}KiB minflt={st['minflt']}")

        if args.also_full:
            f_csr, f_meta = load_graph_meta(args.data_dir, full=True)
            report["graph_full"] = {"n_nodes": f_meta["n_nodes"], "n_edges": f_meta["n_edges"], "size_bytes": f_csr.stat().st_size}
            if "warm" in args.modes:
                print(f"\n=== Mode 4a: In-Process Warm ({args.runs} runs, 261k Full OSM graph) ===")
                report["warm_full"] = bench_inproc(launcher, args.cpu, f_meta["routes"], f_csr, binaries, "warm", 3, args.runs)
                for row in report["warm_full"]:
                    r = row["route"]
                    print(f"\nWarm 261k: {r['start_name']} -> {r['end_name']}")
                    for lid, st in row["tools"].items():
                        print(f"  {lid:8s}: total={st['median_total_ms']:.3f}ms (setup={st['median_setup_ms']:.3f} + search={st['median_search_ms']:.3f}) | RSS={st['maxrss_kib']}KiB minflt={st['minflt']}")
            if "alloc" in args.modes:
                print(f"\n=== Mode 4b: In-Process Fresh-Allocation Churn ({args.runs} runs, 261k Full OSM graph) ===")
                report["alloc_full"] = bench_inproc(launcher, args.cpu, f_meta["routes"], f_csr, binaries, "alloc", 3, args.runs)
                for row in report["alloc_full"]:
                    r = row["route"]
                    print(f"\nAlloc 261k: {r['start_name']} -> {r['end_name']}")
                    for lid, st in row["tools"].items():
                        print(f"  {lid:8s}: total={st['median_total_ms']:.3f}ms (setup={st['median_setup_ms']:.3f} + search={st['median_search_ms']:.3f}) | RSS={st['maxrss_kib']}KiB minflt={st['minflt']}")

        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"\nSaved complete multi-language report to {args.output}")
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
