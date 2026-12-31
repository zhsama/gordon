"""Compare checked, clean builds as the number of reachable functions grows."""

import argparse
import json
import os
from pathlib import Path
import signal
from statistics import median
import subprocess
import sys
import tempfile

import run


FANOUT = 64
SEEDS = (0, 1, 123456789, 2147483647)


def expected_stdout(size):
    checks = {}
    for seed in SEEDS:
        value = seed
        for i in range(1, size + 1):
            value = ((value ^ (value // 2048)) * 1103515245 + i) % (1 << 31)
        checks[str(seed)] = f"{value}\n"
    return checks


def generate(source, size):
    gd, blood, rs = [], ["namespace scale\n\n"], []
    names = []
    for i in range(1, size + 1):
        name = f"step_{i}"
        names.append(name)
        signature = f"fn {name}(x: i64) -> i64"
        expr = f"((x ^ (x >> 11)) * 1103515245 + {i}) & 2147483647"
        gd.append(f"{signature} {{ return {expr}; }}\n")
        blood.append(f"@overflow(wrap)\npriv {signature} {{ {expr} }}\n")
        rs.append(f"{signature} {{ (x ^ (x >> 11)).wrapping_mul(1103515245)"
                  f".wrapping_add({i}) & 2147483647 }}\n")

    # Bound both the number of statements per body and the call depth.
    helpers = 0
    while len(names) > 1:
        parents = []
        for offset in range(0, len(names), FANOUT):
            name = f"group_{helpers}"
            helpers += 1
            parents.append(name)
            signature = f"fn {name}(seed: i64) -> i64"
            calls = [f"    x = {child}(x)" for child in names[offset:offset + FANOUT]]
            statements = ";\n".join(calls) + ";\n"
            gd.append(f"{signature} {{\n    var x = seed;\n{statements}    return x;\n}}\n")
            blood.append(f"priv {signature} {{\n    let x = seed\n" + "\n".join(calls) + "\n    x\n}\n")
            rs.append(f"{signature} {{\n    let mut x = seed;\n{statements}    x\n}}\n")
        names = parents

    root = names[0]
    gd.append(f"fn main() {{\n    println({root}(parse_int(arg(1))));\n}}\n")
    blood.append('pub fn main() needs { std.sys.Env, std.sys.Stdio } fails { std.sys.IoError } {\n'
                 '    let seed = std.num.parse_i64(std.sys.Env.arg(0) ?? "0") ?? 0\n'
                 f'    let x = {root}(seed)\n'
                 '    std.sys.Stdio.write_out("$x\\n")?\n}\n')
    rs.append('fn main() {\n    let seed = std::env::args().nth(1).unwrap().parse::<i64>().unwrap();\n'
              f'    let x = {root}(seed);\n'
              '    println!("{x}");\n}\n')

    source.mkdir()
    (source / "main.gd").write_text("".join(gd))
    (source / "main.blood").write_text("".join(blood))
    (source / "main.rs").write_text("".join(rs))
    (source / "package.blood").write_text(
        'Package {\n    name: "scale"\n    version: "0.1.0"\n    entry: "scale.main"\n}\n')
    return helpers


def benchmark(size, args, configs, tmp):
    source = tmp / "src"
    helpers = generate(source, size)
    files = {p.name: {"bytes": p.stat().st_size, "sha256": run.digest(p)}
             for p in sorted(source.iterdir())}
    checks = expected_stdout(size)
    samples = {tool: {"builds": []} for tool in args.tools}
    for i in range(args.builds):
        for tool in run.rotate(args.tools, i):
            row = samples[tool]
            if "error" in row:
                continue
            with tempfile.TemporaryDirectory(dir=tmp) as fresh:
                try:
                    _, sample = run.measure_build(tool, configs[tool], source, Path(fresh), checks)
                except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
                    row.update(error=str(error), failed_round=i + 1)
                    print(f"{size} {tool} failed in round {i + 1}: {error}", file=sys.stderr)
                else:
                    row["builds"].append(sample)

    for row in samples.values():
        if "error" not in row:
            row["median_build_ns"] = median(b["build_ns"] for b in row["builds"])
            row["median_stripped_bytes"] = median(b["stripped_bytes"] for b in row["builds"])
    baseline = samples.get("gordon", {}).get("median_build_ns")
    for tool, row in samples.items():
        if "error" in row:
            print(f"{size:9} {tool:12} {'FAILED':>11}", flush=True)
            continue
        ratio = "-"
        if baseline:
            row["build_ratio_to_gordon"] = row["median_build_ns"] / baseline
            ratio = f"{row['build_ratio_to_gordon']:.3f}"
        print(f"{size:9} {tool:12} {row['median_build_ns']/1e6:11.3f} {ratio:>11}"
              f" {row['median_stripped_bytes']:12g}", flush=True)
    return {"functions": size, "helpers": helpers, "files": files,
            "expected_stdout": checks, "samples": samples}


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", nargs="+", choices=[t for t in run.TOOLS if t != "rust-nostd"])
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 10000])
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--comparators", type=Path, help="trusted env.sh and build-rattle directory")
    parser.add_argument("--output", type=Path, default=run.ROOT / "build/scaling.json")
    args = parser.parse_args()
    if args.comparators:
        args.comparators = args.comparators.resolve()
    if not args.tools:
        args.tools = ["gordon", "blood", "rattle", "rust"] if args.comparators else ["gordon"]
    if args.builds < 1 or min(args.sizes) < 1:
        parser.error("--builds and all --sizes must be positive")
    if len(set(args.tools)) != len(args.tools) or len(set(args.sizes)) != len(args.sizes):
        parser.error("duplicate tools or sizes")
    return args


def main():
    args = parse_args()
    os.environ["LC_ALL"] = "C"
    os.environ.pop("GORDONC", None)
    signal.signal(signal.SIGALRM, run.timeout)
    configs = {tool: run.configure(tool, args.comparators) for tool in args.tools}
    report = {
        "machine": run.machine(),
        "tools": {k: v[0] for k, v in configs.items()},
        "runner_sha256": {p.name: run.digest(p) for p in run.BENCH.glob("*.py")},
        "protocol": {"builds": args.builds, "clock": "perf_counter_ns", "fanout": FANOUT,
                     "order": "rotate left by round, starting at zero",
                     "tool_order": args.tools, "workload_order": args.sizes},
        "workloads": {},
    }
    print(f"{'functions':>9} {'tool':12} {'build ms':>11} {'/gordon':>11} {'stripped B':>12}", flush=True)
    failed = False
    for size in args.sizes:
        with tempfile.TemporaryDirectory(prefix="gordon-scale-") as tmp:
            workload = benchmark(size, args, configs, Path(tmp).resolve())
        report["workloads"][str(size)] = workload
        if any("error" in row for row in workload["samples"].values()):
            failed = True
    run.check_toolchains(report, args.comparators)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(args.output)
    if failed:
        sys.exit("one or more builds or output checks failed; see the report")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"benchmark failed: {error}")
