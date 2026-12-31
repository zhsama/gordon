"""Validate benchmark inputs and aggregate raw samples using local, trusted commands."""

import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
sys.path.insert(0, str(BENCH))
try:
    import backends
    import run
    from find import measure as find
finally:
    sys.path.pop(0)


def check_row(row, protocol, *, baseline):
    if "error" in row or len(row["builds"]) != protocol["builds"]:
        raise ValueError("incomplete build samples")
    for build in row["builds"]:
        if not re.fullmatch("[0-9a-f]{64}", build["stripped_sha256"]):
            raise ValueError("invalid executable digest")
        if type(build["raw_bytes"]) is not int or build["raw_bytes"] <= 0:
            raise ValueError("invalid raw size")
    samples = {key: [build[key] for build in row["builds"]]
               for key in ("build_ns", "stripped_bytes")}
    if "runs" in protocol:
        samples["run_ns"] = row["run_ns"]
    if baseline:
        samples["zero_ns"] = row["zero_ns"]
    for metric, values in samples.items():
        count = protocol["runs" if metric in ("run_ns", "zero_ns") else "builds"]
        if not _samples(values, count):
            raise ValueError(f"invalid samples for {metric}")
        if median(values) != row[f"median_{metric}"]:
            raise ValueError(f"incorrect median for {metric}")
    return {metric: row[f"median_{metric}"] for metric in samples}


def rebuild(source, tmp, tool, *, libraries=()):
    # Neither the command nor an executable path from the report is trusted.
    binary = tmp / tool
    env = os.environ.copy()
    env.pop("GORDANC", None)
    subprocess.run([ROOT / "bin/gordan", "build", *libraries, source / "main.gd", "-o", binary,
                    *run.GORDAN_FLAGS[tool]], cwd=source, env=env, check=True, timeout=120)
    return run.digest(binary), binary.stat().st_size


def verify_binary(source, tmp, tool, row, *, libraries=()):
    sha, size = rebuild(source, tmp, tool, libraries=libraries)
    for build in row["builds"]:
        if (build["stripped_sha256"] != sha or build["stripped_bytes"] != size or
                build["raw_bytes"] != size or build["needed"] or build["sectionless"] is not True):
            raise ValueError(f"rebuilt {tool} executable differs from measured output")


def _samples(values, count):
    return (isinstance(values, list) and len(values) == count and count > 0
            and all(type(n) is int and n > 0 for n in values))


def _same_machine(report, fixed):
    if any(report["machine"][k] != v for k, v in fixed["machine"].items() if k != "utc"):
        raise ValueError("mixed benchmark environments")


def verify_find(report, fixed, local):
    _same_machine(report, fixed)
    protocol = report["protocol"]
    tools = {*find.TOOLS, "gordan-scalar"}
    if (set(report["tools"]) != tools or set(report["builds"]) != tools
            or set(protocol["tool_order"]) != tools or len(protocol["tool_order"]) != len(tools)
            or (protocol["builds"], protocol["warmups"], protocol["runs"]) != (1, 1, 11)
            or not protocol["clock"].startswith("perf_counter_ns,")):
        raise ValueError("incomplete find suite")
    sources = {name: run.digest((ROOT if name in find.STD else find.HERE) / name)
               for name in find.SOURCES}
    scripts = {name: run.digest(ROOT / name) for name in find.RUNNERS}
    if report["runner_sha256"] != scripts or report["sha256"] != sources:
        raise ValueError("find sources or scripts changed")

    data = {}
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        expected = find.prepare_inputs(tmp, None, 1 << 20)
        if protocol["workload_order"] != list(expected) or set(report["workloads"]) != set(expected):
            raise ValueError("unexpected find workloads")
        for name, fixture in expected.items():
            case = report["workloads"][name]
            if ({k: v for k, v in case.items() if k != "samples"} != fixture
                    or set(case["samples"]) != tools):
                raise ValueError(f"find inputs or reference output changed for {name}")
            rows = data[f"find-{name}"] = {}
            for tool, row in case["samples"].items():
                times = row["run_ns"]
                if (not _samples(times, protocol["runs"])
                        or (row["min_ns"], row["median_ns"], row["max_ns"]) != (min(times), median(times), max(times))):
                    raise ValueError(f"incorrect find samples for {name}/{tool}")
                rows[tool] = {"find_ns": median(times)}
        for tool, spec in report["tools"].items():
            ref = fixed["tools"][tool]
            if any(spec.get(k) != ref.get(k) for k in ("sha256", "version", "rustc_sha256", "gordanc_sha256")):
                raise ValueError(f"find compiler differs for {tool}")
            build = report["builds"][tool]
            if (not _samples([build[k] for k in ("build_ns", "raw_bytes", "stripped_bytes")], 3)
                    or not re.fullmatch("[0-9a-f]{64}", build["stripped_sha256"])):
                raise ValueError(f"invalid find executable for {tool}")
            if local and tool in run.GORDAN_FLAGS:
                verify_binary(find.HERE, tmp, tool, {"builds": [build]},
                              libraries=[ROOT / p for p in find.STD])
    return data


def _image(build):
    if (not _samples([build[k] for k in ("build_ns", "raw_bytes", "stripped_bytes")], 3)
            or build["needed"] or type(build["sectionless"]) is not bool
            or not all(re.fullmatch("[0-9a-f]{64}", build[k]) for k in ("raw_sha256", "stripped_sha256"))):
        raise ValueError("invalid static backend executable")
    return {k: v for k, v in build.items() if k != "build_ns"}


def backend_row(row, protocol, native, *, baseline):
    metrics = check_row(row, protocol, baseline=baseline)
    expected = _image(row["preflight"])
    sizes = [b["raw_bytes"] for b in row["builds"]]
    if row["median_raw_bytes"] != median(sizes) or any(_image(b) != expected for b in row["builds"]):
        raise ValueError("inconsistent backend build output")
    data = {"backend_run_ns": metrics["run_ns"], "backend_build_ns": metrics["build_ns"],
            "backend_bytes": median(sizes)}
    if native:
        times = [b["build_ns"] for b in row["explicit_builds"]]
        if (not _samples(times, protocol["builds"]) or median(times) != row["median_explicit_build_ns"]
                or not expected["sectionless"] or _image(row["explicit_preflight"]) != expected
                or any(_image(b) != expected for b in row["explicit_builds"])):
            raise ValueError("inconsistent explicit native build")
        data["explicit_ns"] = median(times)
    return data


def verify_backends(report, fixed, local):
    _same_machine(report, fixed)
    protocol = report["protocol"]
    commands = backends.build_commands()
    if (protocol["target"] != backends.TARGET or protocol["zig_target"] != backends.TRIPLE
            or protocol["clock"] != "perf_counter_ns"
            or tuple(protocol["tool_order"]) != backends.BACKENDS
            or tuple(protocol["workload_order"]) != backends.WORKLOADS
            or tuple(report["workloads"]) != backends.WORKLOADS
            or protocol["build_order"] != list(commands)
            or (protocol["builds"], protocol["warmups"], protocol["runs"]) != (3, 1, 11)
            or protocol["zig_cache"]["initial"] != "fresh global and local"
            or {k: a[1:] for k, a in protocol["commands"].items()} != {k: a[1:] for k, a in commands.items()}):
        raise ValueError("inconsistent backend protocol")
    tools = report["tools"]
    if (tools["zig"]["version"] != backends.ZIG_VERSION
            or tools["gordan"]["sha256"] != fixed["tools"]["gordan"]["sha256"]
            or tools["gordanc"]["sha256"] != fixed["tools"]["gordan"]["gordanc_sha256"]
            or tools["driver_sha256"] != {k: run.digest(ROOT / k) for k in backends.DRIVER_FILES}
            or report["runner_sha256"] != {k: run.digest(BENCH / k) for k in backends.RUNNERS}):
        raise ValueError("backend toolchains or scripts changed")

    data = {}
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        if local:
            env = backends.environment(None, tmp)
            if run.digest(Path(env["GORDAN_ZIG"])) != tools["zig"]["sha256"]:
                raise ValueError("local Zig differs from measured toolchain")
        for name, work in report["workloads"].items():
            source = BENCH / ("streams" if name == "wc" else name)
            folder = tmp / name
            folder.mkdir()
            expected, checks, _ = backends.inputs(name, folder)
            expected["error"] = backends.error_case(name)
            expected["sha256"] = {"main.gd": run.digest(source / "main.gd")}
            if ({k: v for k, v in work.items() if k != "samples"} != expected
                    or set(work["samples"]) != set(backends.BACKENDS)):
                raise ValueError(f"backend inputs or samples changed for {name}")
            rows = data[f"backend-{name}"] = {}
            for tool, row in work["samples"].items():
                rows[tool] = backend_row(row, protocol, tool == "native", baseline=name != "echo")
                if local:
                    _, build = backends.measure_build(commands[tool], source, folder / tool,
                                                      env, checks, expected["error"])
                    if _image(build) != _image(row["preflight"]):
                        raise ValueError(f"rebuilt {tool} executable differs for {name}")
    return data
