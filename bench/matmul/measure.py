"""Compare single-threaded kernels from the public rattle-bench matrix suite."""

import argparse
import json
import math
import os
from pathlib import Path
import re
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
try:
    import run
finally:
    sys.path.pop(0)


TOOLS = ("gordan", "blood", "rattle", "rust")
VARIANTS = ("naive", "reordered", "optimized")
THREAD_ENV = {"THREADS": "1", "BLOOD_THREADS": "1", "BLOOD_JOBS": "1"}
COMMIT = "a90532a1db1208db5f20adeeca50513e45b43c82"
# A Git revision alone cannot detect local edits or identify a source archive.
PUBLIC_SHA256 = {
    "SPEC.md": "d45bccb823725408bf8d4abc0b62bae9f231552f49486550fce91ab76c007a15",
    "blood/main.blood": "1d3da5e9b7bd19dffad874358adacbee8e6159d4da7bf7a88f8d0d18e2f4889f",
    "blood/package.blood": "d9cd65a4a5b5a4575d22e44718daba148a1b703f66bcfcc5936210e818e8634c",
    "rattle/rust-dialect/src/main.rt": "a8db9d2b970d92b605df651341bcd39043c95a31ae9267c27a13afde27bc6d70",
    "rust/matmul.rs": "adf992d758a7fe5eed9e477569b2ce5361efdc2ececa74e12396117c6802851d",
}


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparators", type=Path, help="trusted toolchain directory with env.sh")
    parser.add_argument("--suite", type=Path, help="rattle-bench root (default: COMPARATORS/rattle-bench-src)")
    parser.add_argument("--tools", nargs="+", choices=(*TOOLS, "gordan-scalar"))
    parser.add_argument("--variants", nargs="+", choices=VARIANTS, default=["reordered"])
    parser.add_argument("--n", type=int, default=256)
    parser.add_argument("--reps", type=int, default=7, help="timed multiplications per process")
    parser.add_argument("--procs", type=int, default=3, help="processes per tool and variant")
    parser.add_argument("--output", type=Path, default=run.ROOT / "build/matmul.json")
    args = parser.parse_args()
    if args.comparators:
        args.comparators = args.comparators.resolve()
        if not args.suite:
            args.suite = args.comparators / "rattle-bench-src"
    if not args.tools:
        args.tools = list(TOOLS) if args.suite else ["gordan"]
    if not args.suite and set(args.tools) - run.GORDAN_FLAGS.keys():
        parser.error("public sources require --suite or --comparators")
    if not 1 <= args.n <= 2048 or min(args.reps, args.procs) < 1:
        parser.error("need 1 <= N <= 2048 and positive --reps and --procs")
    for selection in (args.tools, args.variants):
        if len(selection) != len(set(selection)):
            parser.error("duplicate tools or variants")
    return args


def checksum(n):
    def values():
        state = 42
        while True:
            state = (state * 1103515245 + 12345) % (1 << 31)
            yield (state >> 16) % 1000

    # Sum over i and j first. Each column sum of A pairs with one row sum of B.
    stream = values()
    columns = [0] * n
    for _ in range(n):
        for k in range(n):
            columns[k] += next(stream)
    return sum(column * sum(next(stream) for _ in range(n)) for column in columns)


def prepare_sources(args, source):
    sources = {}
    if set(args.tools) & run.GORDAN_FLAGS.keys():
        sources["gordan/main.gd"] = HERE / "main.gd"
    public = set(args.tools) - run.GORDAN_FLAGS.keys()
    if public:
        for name in PUBLIC_SHA256:
            if name == "SPEC.md" or name.split("/")[0] in public:
                sources[name] = args.suite / "matmul" / name
    hashes = {}
    for name, original in sources.items():
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
        hashes[name] = run.digest(target)
        if name in PUBLIC_SHA256 and hashes[name] != PUBLIC_SHA256[name]:
            raise RuntimeError(f"{original} differs from rattle-bench {COMMIT}")
    return hashes


def rattle_config(directory):
    env = os.environ.copy()
    compiler = run.executable(directory / "rattle/rattle" if directory else "rattle", env)
    info = Path(compiler).resolve().with_name("BUILD-INFO.txt")
    version = info.read_text().splitlines()[0] if info.exists() else "see sha256"
    crates = "core,os,access,heap,global,alloc,std"
    if directory:
        library = directory / "rattle-std"
    elif "RATTLE_LIB" in env:
        library = Path(env["RATTLE_LIB"]).resolve()
    else:
        raise RuntimeError("set RATTLE_LIB or use --comparators for the Rattle standard library")
    libraries = []
    for crate in crates.split(","):
        folder = library if directory else library / crate
        libraries.append(f"{crate}={folder}/{crate}.rti")
    # The usual build-rattle wrapper leaves build parallelism to the compiler.
    command = [compiler, "build", "--unproved", "-O3", "--whole-program", "--no-fallback",
               "--threads", "1", "--crate-name", "app", "--output", "{out}",
               "--library-crates", crates, *libraries, "app={src}/rust-dialect/src/main.rt,core,std"]
    return {"command": command, "compiler": compiler, "sha256": run.digest(Path(compiler)),
            "version": version}, env


def configure(tool, directory):
    if tool == "rattle":
        details, env = rattle_config(directory)
    else:
        details, env = run.configure(tool, directory)
    if tool == "rust":
        details["command"] = [details["compiler"], "-O", "-C", "target-cpu=x86-64-v3",
                              "-C", "overflow-checks=yes", "-C", "codegen-units=1",
                              "{src}/matmul.rs", "-o", "{out}"]
        keys = ("RUSTUP_HOME", "CARGO_HOME", "RUSTUP_TOOLCHAIN")
        details["environment"] = {key: env[key] for key in keys if key in env}
    if tool == "blood" and directory:
        details["env_sha256"] = run.digest(directory / "env.sh")
    env.update(THREAD_ENV)
    details.setdefault("environment", {}).update(THREAD_ENV)
    details["cwd"] = "gordan" if tool in run.GORDAN_FLAGS else tool
    return details, env


def build(tool, config, tmp):
    details, env = config
    source = tmp / "src" / details["cwd"]
    binary = tmp / tool
    if tool == "blood":
        env = dict(env, BLOOD_CACHE_DIR=str(tmp / "cache"))
    cmd = [part.format(src=source, out=binary) for part in details["command"]]
    run.timed(cmd, cwd=source, env=env)
    return {"bytes": binary.stat().st_size, "sha256": run.digest(binary)}


def parse_result(stdout, tool, variant, n, reps, expected):
    label = {"rattle": "rattle-rust-dialect", "gordan-scalar": "gordan"}.get(tool, tool)
    ms = r"([0-9]+(?:\.[0-9]+)?)"
    pattern = (f"RESULT lang={label} variant={variant} n={n} reps={reps} threads=1 "
               f"min_ms={ms} median_ms={ms} checksum={expected}\n")
    match = re.fullmatch(pattern.encode(), stdout)
    if not match:
        raise RuntimeError(f"{tool} {variant} {n} {reps}: expected one RESULT line with "
                           f"threads=1 and checksum={expected}, got {stdout!r}")
    low, middle = map(float, match.groups())
    if not (0 < low <= middle and math.isfinite(middle)) or (reps == 1 and low != middle):
        raise RuntimeError(f"invalid or unresolved kernel timings: {stdout!r}")
    return {"stdout": stdout.decode("ascii"), "min_ms": low, "median_ms": middle}


def benchmark(args, variant, tmp, expected):
    samples = {tool: {"processes": []} for tool in args.tools}
    for i in range(args.procs):
        for tool in run.rotate(args.tools, i):
            command = [str(tmp / tool), variant, str(args.n), str(args.reps)]
            elapsed, result = run.timed(command)
            if result.stderr:
                raise RuntimeError(f"{tool} wrote to stderr: {result.stderr!r}")
            if elapsed < 1_000_000_000:
                raise RuntimeError(f"{tool} exited before the one-second warm-up could finish")
            record = parse_result(result.stdout, tool, variant, args.n, args.reps, expected)
            samples[tool]["processes"].append(record)

    for row in samples.values():
        row["median_min_ms"] = median(p["min_ms"] for p in row["processes"])
        row["median_ms"] = median(p["median_ms"] for p in row["processes"])
    for tool, row in samples.items():
        ratio = "-"
        if "gordan" in samples:
            row["ratio_to_gordan"] = row["median_ms"] / samples["gordan"]["median_ms"]
            ratio = f"{row['ratio_to_gordan']:.3f}"
        print(f"{variant:10} {tool:14} {row['median_min_ms']:13.6f} {row['median_ms']:13.6f}"
              f" {ratio:>10}", flush=True)
    return {"samples": samples}


def main():
    args = parse_args()
    os.environ.update(THREAD_ENV, LC_ALL="C")
    os.environ.pop("GORDANC", None)
    os.environ.pop("LANG_LABEL", None)
    signal.signal(signal.SIGALRM, run.timeout)
    expected = checksum(args.n)
    with tempfile.TemporaryDirectory(prefix="gordan-matmul-") as directory:
        tmp = Path(directory).resolve()
        hashes = prepare_sources(args, tmp / "src")
        configs = {tool: configure(tool, args.comparators) for tool in args.tools}
        report = {
            "invocation": {"cwd": str(Path.cwd()), "command": [sys.executable, *sys.argv]},
            "machine": run.machine(),
            "tools": {tool: details for tool, (details, _) in configs.items()},
            "runner_sha256": {name: run.digest(run.BENCH / name)
                              for name in ("matmul/measure.py", "run.py", "oracle.py")},
            "upstream": {"url": "https://github.com/CS21B043/rattle-bench", "commit": COMMIT},
            "sha256": hashes,
            "protocol": {
                "n": args.n, "reps": args.reps, "procs": args.procs, "threads": 1,
                "tool_order": args.tools, "variants": args.variants,
                "order": "rotate left by process round, starting at zero per variant",
                "command": ["{binary}", "{variant}", str(args.n), str(args.reps)],
                "warmup_min_seconds": 1, "clock": "monotonic wall clock, kernel only",
                "ratio": "median of process median_ms / same-variant Gordan median",
                "environment": {**THREAD_ENV, "LC_ALL": "C", "LANG_LABEL": None, "GORDANC": None},
            },
            "input": {"seed": 42, "state": "(1103515245 * state + 12345) mod 2^31",
                      "entry": "(state >> 16) mod 1000", "order": "A then B, row-major",
                      "expected_checksum": expected},
            "binaries": {tool: build(tool, configs[tool], tmp) for tool in args.tools},
            "workloads": {},
        }
        print(f"N={args.n} reps={args.reps} procs={args.procs} threads=1 checksum={expected}")
        print(f"{'variant':10} {'tool':14} {'median min ms':>13} {'median ms':>13} {'/gordan':>10}")
        for variant in args.variants:
            report["workloads"][variant] = benchmark(args, variant, tmp, expected)
        for tool, details in report["tools"].items():
            if configure(tool, args.comparators)[0] != details:
                raise RuntimeError(f"{tool} toolchain changed during the run")
            if run.digest(tmp / tool) != report["binaries"][tool]["sha256"]:
                raise RuntimeError(f"{tool} executable changed during the run")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    print(args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"benchmark failed: {error}")
