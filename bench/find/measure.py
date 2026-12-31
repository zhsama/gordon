"""Compare checked, overlapping byte searches in complete Linux x86-64 processes."""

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
saved_path = sys.path[:]
try:
    sys.path[:0] = [str(HERE.parent), str(HERE.parents[1])]
    import run
    from build import RELEASE_INPUTS
finally:
    sys.path[:] = saved_path

TOOLS = ("gordan", "blood", "rattle", "rust")
COMPILER = sorted(RELEASE_INPUTS["compiler"].split())
STD = sorted("std/" + name for name in RELEASE_INPUTS["std"].split() if name.startswith("src/"))
SOURCES = ("main.gd", "main.blood", "package.blood", "main.rs", *STD)
SEED = b"gordan-find-v1"
RUNNERS = ("bench/find/measure.py", "bench/run.py", "bench/oracle.py", "build.py")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparators", type=Path, help="trusted env.sh and build-rattle directory")
    parser.add_argument("--tools", nargs="+", choices=(*TOOLS, "gordan-scalar"))
    parser.add_argument("--file", choices=COMPILER, help="one unmodified compiler module instead of all joined once")
    parser.add_argument("--bytes", type=int, default=1 << 20, help="binary input length (default 1 MiB)")
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.comparators:
        args.comparators = args.comparators.resolve()
    if not args.tools:
        args.tools = list(TOOLS) if args.comparators else ["gordan"]
    if len(args.tools) != len(set(args.tools)):
        parser.error("duplicate tools")
    if args.bytes < 256 or args.warmups < 0 or args.runs < 1:
        parser.error("need --bytes >= 256, --warmups >= 0 and --runs >= 1")
    return args


def windows(data):
    # Equal spacing fixes both endpoints without searching for convenient matches.
    if len(data) < 32:
        raise RuntimeError("need at least 32 bytes for the fixed search windows")
    starts = (i * (len(data) - 32) // 16 for i in range(17))
    return [data[p:p + 32] for p in starts]


def expected_stdout(data, needles):
    lines = []
    for needle in needles:
        start = 0
        while (hit := data.find(needle, start)) >= 0:
            lines.append(f"{hit}\n")
            start = hit + 1
        lines.append("-1\n")
    return "".join(lines)


def write_case(path, data, needles):
    packet = b"".join(bytes([len(n)]) + n for n in needles)
    for target, raw in ((path, data), (Path(f"{path}.queries"), packet)):
        target.write_bytes(raw)
        target.chmod(0o400)
    return {
        "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "queries_sha256": hashlib.sha256(packet).hexdigest(),
        "needles_hex": [n.hex() for n in needles],
        "candidate_starts": sum(max(0, len(data) - len(n) + 1) for n in needles),
        "expected_stdout": expected_stdout(data, needles),
    }


def prepare_inputs(tmp, file, size):
    files = [file] if file else COMPILER
    modules = {name: (run.ROOT / "compiler" / name).read_bytes() for name in files}
    code = b"".join(modules.values())
    source = write_case(tmp / "compiler", code, windows(code) + [
        b"fn scan_bytes(", b"byte_bias(", b"vector_loops", b"search_range(", b"fn cmov_ax(",
        b"str_find(", b" " * 16 + b"x    ", b"\x00\xff\x01",
    ])
    source["modules_sha256"] = {name: hashlib.sha256(raw).hexdigest() for name, raw in modules.items()}

    pair = b"\x00\xff"
    data = bytearray(hashlib.shake_256(SEED).digest(size))
    data[size // 2:size // 2 + 32] = pair * 16
    data = bytes(data)
    binary = write_case(tmp / "binary", data, windows(data) + [
        pair * 8, b"\xff\x00" * 8, pair * 7 + b"\x01\xff", b"\xff" * 16,
    ])
    binary["seed"] = SEED.decode()

    # Every even start passes both filters, including the near misses.
    dense = pair * 32767 + b"\x01\xff"
    needles = [pair * n + end for n in (1, 7, 15, 31) for end in (b"\x01\xff", b"\x02\xff")]
    prefix = write_case(tmp / "prefix", dense, needles)
    return {"compiler": source, "binary": binary, "prefix": prefix}


def configure(tool, directory):
    details, env = run.configure(tool, directory)
    if tool in run.GORDAN_FLAGS:
        command = details["command"]
        main = command.index("{src}/main.gd")
        command[main:main] = ["{src}/" + name for name in STD]
    return details, env


def build_all(tmp, configs, inputs):
    src = tmp / "src"
    hashes = {}
    for name in SOURCES:
        original = (run.ROOT if name in STD else HERE) / name
        target = src / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
        hashes[name] = run.digest(target)

    checks = {str(tmp / key): case["expected_stdout"] for key, case in inputs.items()}
    for name, data, needles in (
        ("empty", b"", [b"", b"x"]),
        ("edges", b"ababa\x00\xffababa", [b"aba", b"aaa", b"", b"\xff", b"\x00\xff", b"x" * 13]),
        ("tail", b"x" * 63 + b"y" + b"x" * 16, [b"x" * 17, b"x" * 15 + b"y", b"xyx", b"z"]),
    ):
        path = tmp / name
        checks[str(path)] = write_case(path, data, needles)["expected_stdout"]

    binaries = {}
    builds = {}
    for tool, config in configs.items():
        fresh = tmp / tool
        fresh.mkdir()
        if tool == "blood":
            home = fresh / "home"
            home.mkdir()
            config[1].update(HOME=str(home), TMPDIR=str(fresh), XDG_CACHE_HOME=str(home / ".cache"),
                             XDG_CONFIG_HOME=str(home / ".config"))
        binaries[tool], builds[tool] = run.measure_build(tool, config, src, fresh, checks)
    return hashes, binaries, builds


def benchmark(args, tmp, inputs, binaries):
    for case in inputs.values():
        case["samples"] = {tool: {"run_ns": []} for tool in args.tools}
    for i in range(-args.warmups, args.runs):
        for name, case in inputs.items():
            for tool in run.rotate(args.tools, i):
                elapsed = run.checked(binaries[tool], str(tmp / name), case["expected_stdout"])
                if i >= 0:
                    case["samples"][tool]["run_ns"].append(elapsed)
    for name, case in inputs.items():
        if (run.digest(tmp / name) != case["sha256"]
                or run.digest(tmp / (name + ".queries")) != case["queries_sha256"]):
            raise RuntimeError(f"input changed during the run: {name}")
        for tool, row in case["samples"].items():
            times = row["run_ns"]
            row.update(min_ns=min(times), median_ns=median(times), max_ns=max(times))
            print(f"{name:10} {tool:14} {row['min_ns']/1e6:10.3f}"
                  f" {row['median_ns']/1e6:10.3f} {row['max_ns']/1e6:10.3f}")


def main():
    args = parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        sys.exit("requires Linux x86-64")
    os.environ["LC_ALL"] = "C"
    os.environ.pop("GORDANC", None)
    signal.signal(signal.SIGALRM, run.timeout)
    configs = {t: configure(t, args.comparators) for t in args.tools}
    with tempfile.TemporaryDirectory(prefix="gordan-find-") as directory:
        tmp = Path(directory).resolve()
        inputs = prepare_inputs(tmp, args.file, args.bytes)
        report = {
            "invocation": {"cwd": str(Path.cwd()), "command": [sys.executable, *sys.argv]},
            "machine": run.machine(),
            "tools": {tool: config[0] for tool, config in configs.items()},
            "runner_sha256": {name: run.digest(run.ROOT / name) for name in RUNNERS},
            "protocol": {
                "clock": "perf_counter_ns, whole process including file I/O and stdout",
                "warmups": args.warmups, "runs": args.runs, "builds": 1,
                "tool_order": args.tools, "workload_order": list(inputs),
                "order": "round, workload, tools rotated left by round starting at -warmups",
                "command": ["{binary}", "{file}"], "queries": "{file}.queries",
            },
            "workloads": inputs,
        }
        report["sha256"], binaries, report["builds"] = build_all(tmp, configs, inputs)
        print(f"{'workload':10} {'tool':14} {'min ms':>10} {'median ms':>10} {'max ms':>10}")
        benchmark(args, tmp, inputs, binaries)
        for tool, binary in binaries.items():
            if configure(tool, args.comparators)[0] != report["tools"][tool]:
                raise RuntimeError(f"{tool} toolchain changed during the run")
            if run.digest(binary) != report["builds"][tool]["stripped_sha256"]:
                raise RuntimeError(f"{tool} binary changed during the run")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"benchmark failed: {error}")
