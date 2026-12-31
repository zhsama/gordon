"""Interleave clean builds and checked, whole-process timings on Linux x86-64."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from oracle import CASES

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
TOOLS = ("gordan", "gordan-scalar", "gordan-sse2", "gordan-avx2", "blood", "rattle", "rust", "rust-s", "rust-z",
         "rust-debug", "blood-dev", "rattle-dev", "rust-nostd")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", nargs="+", choices=TOOLS, default=["gordan"])
    parser.add_argument("--workloads", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--comparators", type=Path, help="trusted env.sh and build-rattle directory")
    parser.add_argument("--output", type=Path, default=ROOT / "build/benchmarks.json")
    args = parser.parse_args()
    if min(args.builds, args.runs) < 1 or args.warmups < 0:
        parser.error("need positive --builds and --runs, and nonnegative --warmups")
    for selection in (args.tools, args.workloads):
        if len(selection) != len(set(selection)):
            parser.error("duplicate tools or workloads")
    if args.comparators:
        args.comparators = args.comparators.resolve()
    return args


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def output(*cmd, env=None):
    return subprocess.check_output(cmd, text=True, env=env).strip()


def executable(name, env):
    path = shutil.which(name, path=env["PATH"])
    if not path:
        raise RuntimeError(f"missing executable: {name}")
    return str(Path(path).absolute())


def blood_environment(directory):
    if directory:
        shell = 'set -e; source "$1/env.sh" >&2; env -0'
        data = subprocess.check_output(["bash", "-c", shell, "bash", directory])
        env = dict(os.fsdecode(item).split("=", 1) for item in data.split(b"\0") if item)
    else:
        env = os.environ.copy()
    env.update(BLOOD_TOOLCHAIN="local", BLOOD_CPU="x86-64-v3")
    return env


GORDAN_FLAGS = {"gordan": [], "gordan-scalar": ["--scalar"], "gordan-sse2": ["--sse2"],
                "gordan-avx2": ["--avx2"]}


def configure(tool, directory):
    env = os.environ.copy()
    details = {}
    if tool.startswith("gordan"):
        compiler = executable(ROOT / "bin/gordan", env)
        cmd = [compiler, "build", "{src}/main.gd", "-o", "{out}", *GORDAN_FLAGS[tool]]
        details["gordanc_sha256"] = digest(ROOT / "bin/gordanc")
    elif tool.startswith("blood"):
        env = blood_environment(directory)
        compiler = executable("blood", env)
        flags = "--dev" if tool == "blood-dev" else "--release --opt 3 --lto full"
        cmd = [compiler, "build", *flags.split(), "--offline", "-o", "{out}"]
        keys = ("BLOOD_CPU", "BLOOD_TOOLCHAIN", "BLOOD_JOBS", "BLOOD_THREADS")
        details["environment"] = {k: env[k] for k in keys if k in env}
        details["environment"]["BLOOD_CACHE_DIR"] = "{fresh}/cache"
        details["clang"] = output("clang", "--version", env=env).splitlines()[0]
    elif tool.startswith("rattle"):
        compiler = executable(directory / "rattle/rattle" if directory else "rattle", env)
        flags = ["--unproved"]
        if tool == "rattle":
            flags.extend(["-O3", "--whole-program", "--no-fallback"])
        wrapper = "build-" + tool
        runner = executable(directory / wrapper if directory else wrapper, env)
        cmd = [runner, "{src}/main.rs", "{out}"]
        details.update(wrapper_sha256=digest(Path(runner)), expected_flags=flags)
        info = Path(compiler).resolve().with_name("BUILD-INFO.txt")
        details["version"] = info.read_text().splitlines()[0] if info.exists() else "see sha256"
    else:
        compiler = executable("rustc", env)
        flags = {
            "rust": "-C opt-level=3 -C strip=symbols",
            "rust-debug": "-C opt-level=0 -C debuginfo=2",
            "rust-s": "-C opt-level=s",
            "rust-z": "-C opt-level=z",
            "rust-nostd": "-C opt-level=z -C link-arg=-nostartfiles -C relocation-model=static -C link-arg=-static",
        }[tool]
        if tool in ("rust-s", "rust-z", "rust-nostd"):
            flags += " -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols"
        filename = "nostd.rs" if tool == "rust-nostd" else "main.rs"
        cmd = [compiler, "--edition", "2024", "-C", "target-cpu=x86-64-v3",
               *flags.split(), "{src}/" + filename, "-o", "{out}"]
        details["version"] = output(compiler, "-vV")
        rustc = Path(output(compiler, "--print", "sysroot")) / "bin/rustc"
        details["rustc_sha256"] = digest(rustc)
    if "version" not in details:
        details["version"] = output(compiler, "--version", env=env)
    details.update(command=cmd, compiler=compiler, sha256=digest(Path(compiler)))
    return details, env


def check_toolchains(report, directory):
    for name, details in report["tools"].items():
        if configure(name, directory)[0] != details:
            raise RuntimeError(f"{name} toolchain changed during the run")


def machine():
    cpu = Path("/proc/cpuinfo").read_text()
    return {
        "utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "cpu": re.search(r"^model name\s*:\s*(.+)", cpu, re.M).group(1),
        "logical_cpus": os.cpu_count(),
        "affinity": sorted(os.sched_getaffinity(0)),
        "python": sys.version,
        "strip": output("strip", "--version").splitlines()[0],
        "readelf": output("readelf", "--version").splitlines()[0],
    }


def timeout(signum, frame):
    raise TimeoutError("command exceeded 120 seconds")


def timed(command, cwd=None, env=None):
    # A subprocess timeout may add polling delays to sub-millisecond samples.
    signal.alarm(120)
    try:
        start = perf_counter_ns()
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True)
        elapsed = perf_counter_ns() - start
    finally:
        signal.alarm(0)
    if result.returncode:
        raise RuntimeError(f"{command} exited {result.returncode}\n"
                           f"{os.fsdecode(result.stdout)}{os.fsdecode(result.stderr)}")
    return elapsed, result


def checked(binary, arg, expected):
    elapsed, result = timed([str(binary), arg])
    if result.stdout != expected.encode() or result.stderr:
        raise RuntimeError(f"{binary} {arg!r}: expected {expected!r}, "
                           f"got {result.stdout!r}, stderr {result.stderr!r}")
    return elapsed


def measure_build(tool, config, source, fresh, checks):
    details, env = config
    binary = fresh / tool
    if tool.startswith("blood"):
        env = dict(env, BLOOD_CACHE_DIR=str(fresh / "cache"))
    cmd = [part.format(src=source, out=binary) for part in details["command"]]
    elapsed, _ = timed(cmd, cwd=source, env=env)
    raw = binary.stat().st_size
    sections = output("readelf", "-WS", binary)
    sectionless = "There are no sections in this file" in sections
    if not sectionless:
        subprocess.run(["strip", "--strip-all", binary], check=True)
    dynamic = output("readelf", "-Wd", binary)
    for arg, expected in checks.items():
        checked(binary, arg, expected)
    return binary, {
        "build_ns": elapsed,
        "raw_bytes": raw,
        "stripped_bytes": binary.stat().st_size,
        "stripped_sha256": digest(binary),
        "sectionless": sectionless,
        "needed": re.findall(r"\(NEEDED\).*?\[(.*?)\]", dynamic),
    }


def rotate(tools, i):
    offset = i % len(tools)
    return tools[offset:] + tools[:offset]


def fixed_inputs(name):
    reference, inputs = CASES[name]
    return str(inputs[0]), {str(n): reference(n) for n in inputs}


def source_hashes(source, nostd):
    sources = {p.name: digest(p) for p in sorted(source.iterdir()) if p.is_file()}
    if nostd:
        for path in sorted((BENCH / "nostd").glob("*.rs")):
            sources[os.path.relpath(path, source)] = digest(path)
    return sources


def benchmark(name, args, configs, tmp):
    source = BENCH / name
    measured, expected = fixed_inputs(name)
    samples = {tool: {"builds": [], "run_ns": []} for tool in args.tools}
    binaries = {}
    for i in range(args.builds):
        for tool in rotate(args.tools, i):
            fresh = tmp / f"{name}-{tool}-{i}"
            fresh.mkdir()
            binary, sample = measure_build(tool, configs[tool], source, fresh, expected)
            samples[tool]["builds"].append(sample)
            binaries[tool] = binary
    for i in range(-args.warmups, args.runs):
        for tool in rotate(args.tools, i):
            elapsed = checked(binaries[tool], measured, expected[measured])
            if i >= 0:
                samples[tool]["run_ns"].append(elapsed)
        if "0" in expected:
            for tool in rotate(args.tools, i):
                baseline = checked(binaries[tool], "0", expected["0"])
                if i >= 0:
                    samples[tool].setdefault("zero_ns", []).append(baseline)
    for tool, row in samples.items():
        builds = row["builds"]
        if "zero_ns" in row:
            row["median_zero_ns"] = median(row["zero_ns"])
        row["median_build_ns"] = median(s["build_ns"] for s in builds)
        row["median_run_ns"] = median(row["run_ns"])
        row["median_stripped_bytes"] = median(s["stripped_bytes"] for s in builds)
        print(f"{name:10} {tool:12} {row['median_build_ns']/1e6:11.3f}"
              f" {row['median_run_ns']/1e6:11.3f} {row['median_stripped_bytes']:12g}", flush=True)
    sources = source_hashes(source, "rust-nostd" in args.tools)
    return {"arg": measured, "expected_stdout": expected, "samples": samples, "sha256": sources}


def main():
    args = parse_args()
    os.environ["LC_ALL"] = "C"
    os.environ.pop("GORDANC", None)
    signal.signal(signal.SIGALRM, timeout)
    configs = {tool: configure(tool, args.comparators) for tool in args.tools}
    report = {
        "machine": machine(),
        "tools": {k: v[0] for k, v in configs.items()},
        "runner_sha256": {p.name: digest(p) for p in BENCH.glob("*.py")},
        "protocol": {"builds": args.builds, "runs": args.runs, "warmups": args.warmups,
                     "clock": "perf_counter_ns", "order": "rotate left by round, starting at zero",
                     "tool_order": args.tools, "workload_order": args.workloads},
        "workloads": {},
    }
    print(f"{'workload':10} {'tool':12} {'build ms':>11} {'run ms':>11} {'stripped B':>12}", flush=True)
    with tempfile.TemporaryDirectory(prefix="gordan-bench-") as tmp:
        for name in args.workloads:
            report["workloads"][name] = benchmark(name, args, configs, Path(tmp).resolve())
    check_toolchains(report, args.comparators)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"benchmark failed: {error}")
