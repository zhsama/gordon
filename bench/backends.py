"""Compare Gordan's native, LLVM and C release builds on Linux x86-64."""

import argparse
import json
import os
from pathlib import Path
import platform
import signal
from statistics import median
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
try:
    import run
    from check_targets import check_format
    from streams import measure as streams
    from gordan.toolchain import ZIG_VERSION
finally:
    del sys.path[:2]

BACKENDS = ("native", "llvm", "c")
WORKLOADS = (*run.CASES, "wc")
TARGET = "x86_64-linux"
TRIPLE = "x86_64-linux-musl"
GORDAN = run.ROOT / "bin/gordan"
RUNNERS = ("backends.py", "run.py", "oracle.py", "streams/measure.py", "../tools/check_targets.py")
DRIVER_FILES = ("tools/cli.py", "tools/gordan/commands.py", "tools/gordan/targets.py",
                "tools/gordan/toolchain.py", "tools/gordan/binary.py", "runtime/llvm.c", "runtime/portable_core.h",
                "runtime/portable_io.h")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--workloads", nargs="+", choices=WORKLOADS, default=list(WORKLOADS))
    parser.add_argument("--zig", help=f"Zig {ZIG_VERSION} executable (default: gordan toolchain path zig)")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if min(args.builds, args.runs) < 1 or args.warmups < 0:
        parser.error("need positive --builds and --runs, and nonnegative --warmups")
    if len(set(args.workloads)) != len(args.workloads):
        parser.error("duplicate workloads")
    return args


def environment(zig, tmp):
    env = os.environ.copy()
    for key in ("GORDANC", "GORDAN_CC", "GORDAN_CLANG", "ZIG_LIB_DIR", "ZIG_LIBC"):
        env.pop(key, None)
    if zig is not None:
        env["GORDAN_ZIG"] = zig
    env["GORDAN_ZIG"] = run.output(GORDAN, "toolchain", "path", "zig", env=env)
    env["ZIG_LOCAL_CACHE_DIR"] = str(tmp / "zig-local")
    env["ZIG_GLOBAL_CACHE_DIR"] = str(Path(env.get("ZIG_GLOBAL_CACHE_DIR", tmp / "zig-global")).resolve())
    env["TMPDIR"] = str(tmp)
    return env


def toolchains(env):
    zig = Path(env["GORDAN_ZIG"])
    version = run.output(zig, "version", env=env)
    if version != ZIG_VERSION:
        raise RuntimeError(f"expected Zig {ZIG_VERSION}, got {version!r} from {zig}")
    tools = {}
    for name in ("gordan", "gordanc", "python3"):
        path = run.executable(name if name == "python3" else run.ROOT / "bin" / name, env)
        tools[name] = {"path": path, "version": run.output(path, "--version", env=env),
                       "sha256": run.digest(Path(path))}
    tools["zig"] = {"path": str(zig), "version": version, "sha256": run.digest(zig),
                    "cc": run.output(zig, "cc", "-target", TRIPLE, "--version", env=env)}
    tools["driver_sha256"] = {name: run.digest(run.ROOT / name) for name in DRIVER_FILES}
    return tools


def build_commands():
    # Measure both the direct default and the validated explicit build path.
    build = [str(GORDAN), "build"]
    files = ["{src}/main.gd", "-o", "{out}"]
    result = {"native": build + files}
    for name in BACKENDS:
        key = "native-explicit" if name == "native" else name
        result[key] = [*build, "--backend", name, "--target", TARGET, *files]
    return result


def inputs(name, tmp):
    if name == "wc":
        options = argparse.Namespace(input=None, bytes=streams.DEFAULT_BYTES, seed=streams.DEFAULT_SEED)
        files = streams.prepare_inputs(options, tmp)
        checks = {str(tmp / key): case["expected_stdout"] for key, case in files.items()}
        return {"inputs": files, "arg": "input"}, checks, [str(tmp / "input"), str(tmp / "empty")]
    arg, checks = run.fixed_inputs(name)
    measured = [arg, "0"] if "0" in checks else [arg]
    return {"arg": arg, "expected_stdout": checks}, checks, measured


def error_case(name):
    if name == "echo":
        argv, stderr = [], "runtime error: index out of bounds\n"
    elif name == "wc":
        argv, stderr = ["missing"], "missing\nruntime error: read failed\n"
    else:
        argv, stderr = ["invalid"], "runtime error: invalid integer\n"
    return {"argv": argv, "exit": 101, "stdout": "", "stderr": stderr}


def measure_build(command, source, fresh, env, checks, error):
    fresh.mkdir()
    binary = fresh / "main"
    argv = [command[0], *(arg.format(src=source, out=binary) for arg in command[1:])]
    elapsed, _ = run.timed(argv, cwd=source, env=env)
    check_format(binary, TARGET)
    headers = run.output("readelf", "-WlSd", binary)
    if "INTERP" in headers or "(NEEDED)" in headers:
        raise RuntimeError(f"expected a static executable: {binary}")
    for arg, expected in checks.items():
        run.checked(binary, arg, expected)
    failed = subprocess.run([binary, *error["argv"]], cwd=fresh, capture_output=True, timeout=120)
    if (failed.returncode, failed.stdout, failed.stderr) != (
            error["exit"], error["stdout"].encode(), error["stderr"].encode()):
        raise RuntimeError(f"expected {error!r}, got {failed!r}")

    # GNU strip can change a Zig -s image even when its length stays the same.
    sectionless = "There are no sections in this file" in headers
    stripped = binary
    if not sectionless:
        stripped = fresh / "stripped"
        subprocess.run(["strip", "--strip-all", "-o", stripped, binary], check=True)
    return binary, {
        "build_ns": elapsed, "raw_bytes": binary.stat().st_size, "raw_sha256": run.digest(binary),
        "sectionless": sectionless, "needed": [], "stripped_bytes": stripped.stat().st_size,
        "stripped_sha256": run.digest(stripped),
    }


def benchmark(name, args, env, tmp, commands):
    tmp.mkdir()
    source = HERE / ("streams" if name == "wc" else name)
    work, checks, measured = inputs(name, tmp)
    work["sha256"] = {"main.gd": run.digest(source / "main.gd")}
    work["error"] = error_case(name)
    rows = {key: {"builds": []} for key in commands}
    binaries = {}
    for i in range(-1, args.builds):
        for key in run.rotate(list(commands), max(0, i)):
            fresh = tmp / f"{key}-{i}"
            binaries[key], build = measure_build(commands[key], source, fresh, env, checks, work["error"])
            if i == -1:
                rows[key]["preflight"] = build
            else:
                rows[key]["builds"].append(build)
        if run.digest(binaries["native"]) != run.digest(binaries["native-explicit"]):
            raise RuntimeError(f"{name}: default and explicit native executables differ")

    explicit = rows.pop("native-explicit")
    rows["native"].update(explicit_preflight=explicit["preflight"], explicit_builds=explicit["builds"],
                          median_explicit_build_ns=median(b["build_ns"] for b in explicit["builds"]))
    for i in range(-args.warmups, args.runs):
        for arg, field in zip(measured, ("run_ns", "zero_ns")):
            for key in run.rotate(BACKENDS, i):
                elapsed = run.checked(binaries[key], arg, checks[arg])
                if i >= 0:
                    rows[key].setdefault(field, []).append(elapsed)

    for key, case in work.get("inputs", {}).items():
        if run.digest(tmp / key) != case["sha256"]:
            raise RuntimeError(f"file changed during the run: {key}")
    if run.digest(source / "main.gd") != work["sha256"]["main.gd"]:
        raise RuntimeError(f"source changed during the run: {name}")
    for key, row in rows.items():
        if run.digest(binaries[key]) != row["builds"][-1]["raw_sha256"]:
            raise RuntimeError(f"executable changed during the run: {name} {key}")
        for field in ("build_ns", "raw_bytes", "stripped_bytes"):
            row["median_" + field] = median(b[field] for b in row["builds"])
        row["median_run_ns"] = median(row["run_ns"])
        if "zero_ns" in row:
            row["median_zero_ns"] = median(row["zero_ns"])
        selected = row.get("median_explicit_build_ns", row["median_build_ns"])
        print(f"{name:10} {key:8} {row['median_build_ns']/1e6:11.3f} {selected/1e6:12.3f}"
              f" {row['median_run_ns']/1e6:11.3f} {row['median_raw_bytes']:12g}", flush=True)
    work["samples"] = rows
    return work


def main():
    args = parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        sys.exit("requires Linux x86-64")
    os.environ["LC_ALL"] = "C"
    signal.signal(signal.SIGALRM, run.timeout)
    with tempfile.TemporaryDirectory(prefix="gordan-backends-") as directory:
        tmp = Path(directory).resolve()
        env = environment(args.zig, tmp)
        commands = build_commands()
        external_cache = "ZIG_GLOBAL_CACHE_DIR" in os.environ
        report = {
            "invocation": {"cwd": str(Path.cwd()), "command": [sys.executable, *sys.argv]},
            "machine": run.machine(), "tools": toolchains(env),
            "runner_sha256": {name: run.digest(HERE / name) for name in RUNNERS},
            "protocol": {
                "target": TARGET, "zig_target": TRIPLE, "commands": commands,
                "builds": args.builds, "runs": args.runs, "warmups": args.warmups,
                "clock": "perf_counter_ns", "workload_order": args.workloads,
                "build_order": list(commands), "tool_order": BACKENDS,
                "order": "rotate left by round, builds from 0, runs from -warmups",
                "build": "fresh process and output directory, one excluded preflight per command and workload",
                "zig_cache": {
                    "local": "{tmp}/zig-local",
                    "global": env["ZIG_GLOBAL_CACHE_DIR"] if external_cache else "{tmp}/zig-global",
                    "initial": "external global cache, fresh local" if external_cache else "fresh global and local",
                    "policy": "shared by LLVM and C, warm after excluded preflight, no eviction between rounds",
                },
                "run": "last unmodified release binary, new process, measured input then zero/empty if present",
            },
            "workloads": {},
        }
        print(f"{'workload':10} {'backend':8} {'build ms':>11} {'explicit ms':>12}"
              f" {'run ms':>11} {'raw B':>12}", flush=True)
        for name in args.workloads:
            report["workloads"][name] = benchmark(name, args, env, tmp / name, commands)
        if report["tools"] != toolchains(env):
            raise RuntimeError("toolchain changed during the run")
        if report["runner_sha256"] != {name: run.digest(HERE / name) for name in RUNNERS}:
            raise RuntimeError("benchmark scripts changed during the run")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"benchmark failed: {error}")
