"""Compare single-threaded text edit distances from the public rattle-bench suite."""

import argparse
import json
import os
from pathlib import Path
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
    from matmul import measure as matrix
finally:
    sys.path.pop(0)


VARIANTS = ("naive", "tworow", "optimized")
COMMIT = matrix.COMMIT
RUNNER_FILES = ("levenshtein/measure.py", "matmul/measure.py", "run.py", "oracle.py")
PUBLIC_SHA256 = {
    "SPEC.md": "fc6a6ea85f4238d6c3806758cdd842d1c6887408fd5e035976d15d6228ab690a",
    "blood/main.blood": "8c64fd4919d339128f3d76b1e6f624d231209aaa2a21c3730e321658def4be7c",
    "blood/package.blood": "d2cb22f689c6a10829df9621087c1c6f00459bf5e1d48e9271a9f5b2a5d1ff5e",
    "rattle/rust-dialect/src/main.rt": "ada80c68199009a0bebdfc36c3cb69de2673ebf6dd551a57ea381cb316593e77",
    "rust/lev.rs": "1c1a04e666db51d14f26b677930cb292437f03431886450f9ccfa9b98f9acc00",
}


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparators", type=Path, help="trusted toolchain directory with env.sh")
    parser.add_argument("--suite", type=Path, help="rattle-bench root (default: COMPARATORS/rattle-bench-src)")
    parser.add_argument("--tools", nargs="+", choices=(*matrix.TOOLS, "gordon-scalar"))
    parser.add_argument("--variants", nargs="+", choices=VARIANTS, default=["tworow"])
    parser.add_argument("--n", type=int, default=50, help="number of generated texts")
    parser.add_argument("--reps", type=int, default=7, help="timed all-pairs runs per process")
    parser.add_argument("--procs", type=int, default=3, help="processes per tool and variant")
    parser.add_argument("--output", type=Path, default=run.ROOT / "build/edit-distance.json")
    args = parser.parse_args()
    if args.comparators:
        args.comparators = args.comparators.resolve()
        if not args.suite:
            args.suite = args.comparators / "rattle-bench-src"
    if not args.tools:
        args.tools = list(matrix.TOOLS) if args.suite else ["gordon"]
    if not args.suite and set(args.tools) - run.GORDON_FLAGS.keys():
        parser.error("public sources require --suite or --comparators")
    if not 2 <= args.n <= 8_589_935 or min(args.reps, args.procs) < 1:
        parser.error("need 2 <= N <= 8589935 and positive --reps and --procs")
    for selection in (args.tools, args.variants):
        if len(selection) != len(set(selection)):
            parser.error("duplicate tools or variants")
    return args


def oracle(n):
    state = 42

    def draw(k):
        nonlocal state
        state = (state * 1103515245 + 12345) % (1 << 31)
        return (state >> 16) % k

    texts = [bytes(b"ACGT"[draw(4)] for _ in range(100 + draw(401))) for _ in range(n)]
    work = checksum = 0
    for i, pattern in enumerate(texts):
        masks = dict.fromkeys(b"ACGT", 0)
        for bit, symbol in enumerate(pattern):
            masks[symbol] |= 1 << bit
        valid = (1 << len(pattern)) - 1
        for text in texts[i + 1:]:
            work += len(pattern) * len(text)
            # Use one arbitrary-precision integer per vertical difference set. Count
            # the last column directly, independent of block carries and tail bits.
            up, down = -1, 0
            for symbol in text:
                match = masks[symbol]
                vertical = match | down
                horizontal = (((match & up) + up) ^ up) | match
                right = ((down | ~(horizontal | up)) << 1) | 1
                left = (up & horizontal) << 1
                up = left | ~(vertical | right)
                down = right & vertical
            checksum += len(text) + (up & valid).bit_count() - (down & valid).bit_count()
    return work, checksum


def prepare_sources(args, source):
    sources = {}
    if set(args.tools) & run.GORDON_FLAGS.keys():
        sources["gordon/main.gd"] = HERE / "main.gd"
    public = set(args.tools) - run.GORDON_FLAGS.keys()
    if public:
        for name in PUBLIC_SHA256:
            if name == "SPEC.md" or name.split("/")[0] in public:
                sources[name] = args.suite / "levenshtein" / name
    hashes = {}
    for name, original in sources.items():
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
        hashes[name] = run.digest(target)
        if name in PUBLIC_SHA256 and hashes[name] != PUBLIC_SHA256[name]:
            raise RuntimeError(f"{original} differs from rattle-bench {COMMIT}")
    return hashes


def configure(tool, directory):
    details, env = matrix.configure(tool, directory)
    if tool == "rust":
        command = details["command"]
        command[command.index("{src}/matmul.rs")] = "{src}/lev.rs"
    return details, env


def parse_result(stdout, tool, variant, n, reps, expected):
    work, checksum = expected
    # The public protocols differ only in this extra field. Keep the exact original line.
    field = f"threads=1 work={work} ".encode()
    if field not in stdout:
        raise RuntimeError(f"{tool} {variant} {n} {reps}: expected {field!r}, got {stdout!r}")
    result = matrix.parse_result(stdout.replace(field, b"threads=1 ", 1), tool, variant, n, reps, checksum)
    result["stdout"] = stdout.decode("ascii")
    return result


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
        if "gordon" in samples:
            row["ratio_to_gordon"] = row["median_ms"] / samples["gordon"]["median_ms"]
            ratio = f"{row['ratio_to_gordon']:.3f}"
        rate = expected[0] / row["median_ms"] / 1e6
        print(f"{variant:10} {tool:14} {row['median_min_ms']:13.6f} {row['median_ms']:13.6f}"
              f" {rate:10.3f} {ratio:>10}", flush=True)
    return {"samples": samples}


def main():
    args = parse_args()
    os.environ.update(matrix.THREAD_ENV, LC_ALL="C")
    os.environ.pop("GORDONC", None)
    os.environ.pop("LANG_LABEL", None)
    signal.signal(signal.SIGALRM, run.timeout)
    with tempfile.TemporaryDirectory(prefix="gordon-edit-distance-") as directory:
        tmp = Path(directory).resolve()
        hashes = prepare_sources(args, tmp / "src")
        expected = oracle(args.n)
        configs = {tool: configure(tool, args.comparators) for tool in args.tools}
        report = {
            "invocation": {"cwd": str(Path.cwd()), "command": [sys.executable, *sys.argv]},
            "machine": run.machine(),
            "tools": {tool: details for tool, (details, _) in configs.items()},
            "runner_sha256": {name: run.digest(run.BENCH / name) for name in RUNNER_FILES},
            "upstream": {"url": "https://github.com/CS21B043/rattle-bench", "commit": COMMIT},
            "sha256": hashes,
            "protocol": {
                "n": args.n, "reps": args.reps, "procs": args.procs, "threads": 1,
                "tool_order": args.tools, "variants": args.variants,
                "order": "rotate left by process round, starting at zero per variant",
                "command": ["{binary}", "{variant}", str(args.n), str(args.reps)],
                "warmup_min_seconds": 1, "clock": "monotonic wall clock, kernel only",
                "ratio": "median of process median_ms / same-variant Gordon median",
                "environment": {**matrix.THREAD_ENV, "LC_ALL": "C", "LANG_LABEL": None, "GORDONC": None},
            },
            "input": {"seed": 42, "state": "(1103515245 * state + 12345) mod 2^31",
                      "draw": "(state >> 16) mod k", "length": "100 + draw(401)",
                      "symbol": "ACGT[draw(4)]", "order": "length then symbols per text, pairs i < j",
                      "expected_work": expected[0], "expected_checksum": expected[1]},
            "binaries": {tool: matrix.build(tool, configs[tool], tmp) for tool in args.tools},
            "workloads": {},
        }
        print(f"N={args.n} reps={args.reps} procs={args.procs} threads=1 "
              f"work={expected[0]} checksum={expected[1]}")
        print(f"{'variant':10} {'tool':14} {'median min ms':>13} {'median ms':>13} {'Gcells/s':>10} {'/gordon':>10}")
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
