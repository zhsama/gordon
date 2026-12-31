"""Time a checked, single-pass binary word count on Linux x86-64."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
from statistics import median
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(HERE.parent))
import run

DEFAULT_BYTES = 16 * 1024 * 1024
DEFAULT_SEED = "gordan-streams-v1"
TOOLS = ("gordon", "blood", "rattle", "rust")
SOURCES = ("main.gd", "main.blood", "package.blood", "main.rs")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", nargs="+", choices=(*TOOLS, "gordon-scalar", "gordon-sse2", "gordon-avx2"))
    parser.add_argument("--comparators", type=Path, help="trusted env.sh and build-rattle directory")
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--input", type=Path, help="snapshot a regular file instead of generating one")
    parser.add_argument("--bytes", type=int, help="generated file length (default 16 MiB)")
    parser.add_argument("--seed", help="UTF-8 seed for SHAKE256 (default gordan-streams-v1)")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.comparators:
        args.comparators = args.comparators.resolve()
    if not args.tools:
        args.tools = list(TOOLS) if args.comparators else ["gordon"]
    if len(args.tools) != len(set(args.tools)):
        parser.error("duplicate tools")
    if min(args.builds, args.runs) < 1 or args.warmups < 0:
        parser.error("need positive --builds and --runs, and nonnegative --warmups")
    if args.input:
        if args.bytes is not None or args.seed is not None:
            parser.error("--input cannot be combined with --bytes or --seed")
        if not args.input.is_file() or (args.output.exists() and args.output.samefile(args.input)):
            parser.error("--input must be a regular file distinct from --output")
    else:
        if args.bytes is None:
            args.bytes = DEFAULT_BYTES
        if args.bytes < 1:
            parser.error("--bytes must be positive")
        if args.seed is None:
            args.seed = DEFAULT_SEED
    return args


def prepare_inputs(args, tmp):
    if args.input:
        data = args.input.read_bytes()
        origin = {"kind": "file"}
    else:
        # Raise the density of word boundaries without imposing a fixed word or line length.
        table = bytes.maketrans(bytes(range(128, 160)), b" " * 27 + b"\n" * 4 + b"\t")
        data = hashlib.shake_256(args.seed.encode()).digest(args.bytes).translate(table)
        origin = {"kind": "shake256-translate-v1", "seed": args.seed}
    cases = {
        "empty": b"",
        "whitespace": b" \t\n\v\f\r\n",
        "all-bytes": b"x".join(bytes([b]) for b in range(256)),
        "binary": b"\x00\xff \xc2\xa0\t\x80\r\nlast",
        "separate": b"x x\n",
        "together": b"xx \n",
        "boundary": b"a" * 4095 + b"\r\n" + b"b" * 65536 + b"\tc",
        "input": data,
    }
    inputs = {}
    for name, raw in cases.items():
        path = tmp / name
        path.write_bytes(raw)
        path.chmod(0o400)
        lines = raw.count(b"\n")
        inputs[name] = {
            "bytes": len(raw),
            "sha256": run.digest(path),
            "expected_stdout": f"{lines} {len(raw.split())} {len(raw)}\n",
        }
    inputs["input"].update(origin)
    return inputs


def benchmark(args, configs, tmp):
    source = tmp / "src"
    source.mkdir()
    for filename in SOURCES:
        shutil.copyfile(HERE / filename, source / filename)
    sources = {name: run.digest(source / name) for name in SOURCES}
    inputs = prepare_inputs(args, tmp)
    checks = {str(tmp / name): case["expected_stdout"] for name, case in inputs.items()}
    samples = {t: {"builds": [], "run_ns": [], "zero_ns": []} for t in args.tools}
    binaries = {}
    for i in range(args.builds):
        for tool in run.rotate(args.tools, i):
            fresh = tmp / f"{tool}-{i}"
            fresh.mkdir()
            binary, sample = run.measure_build(tool, configs[tool], source, fresh, checks)
            samples[tool]["builds"].append(sample)
            binaries[tool] = binary

    for i in range(-args.warmups, args.runs):
        for name, key in (("input", "run_ns"), ("empty", "zero_ns")):
            path = str(tmp / name)
            for tool in run.rotate(args.tools, i):
                elapsed = run.checked(binaries[tool], path, checks[path])
                if i >= 0:
                    samples[tool][key].append(elapsed)

    for name, case in inputs.items():
        if run.digest(tmp / name) != case["sha256"]:
            raise RuntimeError(f"input changed during the run: {name}")
    for tool, row in samples.items():
        row["median_build_ns"] = median(b["build_ns"] for b in row["builds"])
        row["median_stripped_bytes"] = median(b["stripped_bytes"] for b in row["builds"])
        row["median_run_ns"] = median(row["run_ns"])
        row["median_zero_ns"] = median(row["zero_ns"])
        print(f"{tool:8} {row['median_build_ns']/1e6:11.3f} {row['median_run_ns']/1e6:11.3f}"
              f" {row['median_zero_ns']/1e6:11.3f} {row['median_stripped_bytes']:12g}")
    return {"sha256": sources, "inputs": inputs, "samples": samples}


def main():
    args = parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        sys.exit("requires Linux x86-64")
    os.environ["LC_ALL"] = "C"
    os.environ.pop("GORDONC", None)
    signal.signal(signal.SIGALRM, run.timeout)
    configs = {t: run.configure(t, args.comparators) for t in args.tools}
    report = {
        "machine": run.machine(),
        "tools": {t: config[0] for t, config in configs.items()},
        "runner_sha256": {name: run.digest(run.BENCH / name)
                          for name in ("streams/measure.py", "run.py", "oracle.py")},
        "protocol": {
            "builds": args.builds, "warmups": args.warmups, "runs": args.runs,
            "clock": "perf_counter_ns", "tool_order": args.tools,
            "order": "rotate left by round, starting at -warmups for runs and 0 for builds",
            "command": ["{binary}", "{file}"], "run_order": ["input", "empty"],
        },
    }
    print(f"{'tool':8} {'build ms':>11} {'run ms':>11} {'empty ms':>11} {'stripped B':>12}", flush=True)
    with tempfile.TemporaryDirectory(prefix="gordon-streams-") as directory:
        tmp = Path(directory).resolve()
        if "blood" in configs:
            home = tmp / "home"
            home.mkdir()
            configs["blood"][1].update(HOME=str(home), TMPDIR=str(tmp),
                                       XDG_CACHE_HOME=str(home / ".cache"),
                                       XDG_CONFIG_HOME=str(home / ".config"))
        report["workloads"] = {"wc": benchmark(args, configs, tmp)}
    run.check_toolchains(report, args.comparators)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"benchmark failed: {error}")
