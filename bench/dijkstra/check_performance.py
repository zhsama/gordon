#!/usr/bin/env python3
"""Compare two built Gordon trees on the same London routes and CPU."""
from __future__ import annotations

import argparse
import lzma
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import time

from config import BENCH_DIR, REPO_ROOT, load_graph_meta
from run import bench_inproc, bench_spawn_interleaved, verify_dump_parity


SPAWN = {"spawn": 0, "spawn-traced": 128}
PAIRS = 5
LIMITS = {
    "build": {"median_build_ms": 1.20},
    "warm": {"median_total_ms": 1.10},
    "alloc": {"median_total_ms": 1.10, "minflt": 1.10},
    **{mode: {"median_found_ms": 1.15} for mode in SPAWN},
}


def build_solver(tree: Path, output: Path) -> dict:
    source = tree / "bench/dijkstra/langs/gordon/main.gd"
    command = [tree / "bin/gordon", "build", source, "-o", output]
    times = []
    for _ in range(6):
        output.unlink(missing_ok=True)
        start = time.perf_counter_ns()
        subprocess.run(command, cwd=source.parent, check=True)
        times.append((time.perf_counter_ns() - start) / 1e6)
    return {"median_build_ms": median(times[1:])}


def measure(launcher, cpu, route, graph, binaries, mode):
    if mode in SPAWN:
        metas = {name: {"clock_mode": "absolute"} for name in binaries}
        rows = bench_spawn_interleaved(launcher, cpu, [route], graph, binaries, metas,
                                       warmups=1, runs=5, cp_interval=SPAWN[mode])
    else:
        rows = bench_inproc(launcher, cpu, [route], graph, binaries, mode, warmups=3, runs=7)
    return rows[0]["tools"]


def compare(label, mode, sample):
    limits = LIMITS[mode]
    pending = set(limits)
    for attempt in range(2):
        # Reverse the first pair on retry to balance order across both passes.
        rows = [sample(("head", "base") if (i + attempt) % 2 else ("base", "head"))
                for i in range(PAIRS)]
        for metric, limit in limits.items():
            base = [row["base"][metric] for row in rows]
            head = [row["head"][metric] for row in rows]
            if min(base + head) <= 0:
                raise ValueError(f"{label}: invalid {metric} sample")
            ratio = median(h / b for h, b in zip(head, base))
            print(f"{label} {metric}: {median(base):.4f} -> {median(head):.4f}  "
                  f"paired {ratio - 1:+.1%} (limit {limit - 1:+.0%})", flush=True)
            if ratio <= limit:
                pending.discard(metric)
        if not pending:
            break
        if not attempt:
            print(f"{label} over limit, repeating", flush=True)
    return [f"{label} {metric}" for metric in sorted(pending)]


def check(baseline: Path, candidate: Path, cpu: str, work: Path) -> list[str]:
    launcher = work / "launch_bench"
    reference = work / "reference"
    subprocess.run(["gcc", "-O2", BENCH_DIR / "launch_bench.c", "-o", launcher], check=True)
    subprocess.run(["gcc", "-O2", BENCH_DIR / "langs/c/main.c", "-o", reference], check=True)
    trees = {"base": baseline, "head": candidate}
    binaries = {name: work / name for name in trees}

    def build(order):
        return {name: build_solver(trees[name], binaries[name]) for name in order}

    failures = compare("Gordon solver", "build", build)
    if binaries["base"].read_bytes() == binaries["head"].read_bytes():
        print("Identical Gordon executables. Checking all modes once without runtime comparisons.")
        del binaries["base"]

    for size in ("contracted", "full"):
        path, meta = load_graph_meta(BENCH_DIR / "data", full=size == "full")
        graph = work / path.name
        graph.write_bytes(lzma.decompress(path.with_suffix(".bin.xz").read_bytes()))
        routes = meta["routes"]
        if len(routes) != 3:
            raise ValueError(f"Incomplete {size} route set")
        verify_dump_parity({"reference": reference, **binaries}, routes, graph, work, work,
                           require_exact=True)
        modes = ("warm", "alloc", *SPAWN) if size == "contracted" else ("warm", "alloc")
        for index, route in enumerate(routes, 1):
            for mode in modes:
                label = f"{size} R{index} {mode}"

                def sample(order):
                    programs = {name: binaries[name] for name in order}
                    return measure(launcher, cpu, route, graph, programs, mode)

                if len(binaries) == 1:
                    sample(binaries)
                    print(f"{label} OK")
                else:
                    failures.extend(compare(label, mode, sample))
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="built base checkout")
    parser.add_argument("--candidate", type=Path, default=REPO_ROOT, help="built candidate checkout")
    parser.add_argument("--cpu", type=int, default=max(os.sched_getaffinity(0)))
    args = parser.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    print(f"Comparing {args.baseline} -> {args.candidate} on CPU {args.cpu}", flush=True)
    with tempfile.TemporaryDirectory(prefix="gordon-dijkstra-") as tmp:
        failures = check(args.baseline.resolve(), args.candidate.resolve(), str(args.cpu), Path(tmp))
    if failures:
        raise SystemExit("Repeated Dijkstra regressions:\n" + "\n".join(failures))


if __name__ == "__main__":
    main()
