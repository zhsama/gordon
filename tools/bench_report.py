"""Verify checked-in samples and render the release benchmark report."""

import argparse
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    # Running --check inside an installed writable SDK must not write __pycache__
    # files that invalidate .gordon-install.sha256.
    sys.dont_write_bytecode = True

if __package__:
    from .bench_samples import check_row, rebuild, verify_backends, verify_binary, verify_find
else:
    from bench_samples import check_row, rebuild, verify_backends, verify_binary, verify_find

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
REPORT = ROOT / "docs/results.md"
HTML_REPORT = ROOT / "build/benchmarks.html"
TEMPLATE = ROOT / "tools/benchmarks.html"
sys.path.insert(0, str(BENCH))
try:
    import run
    import scale
    from streams import measure
    from matmul import measure as matrix
    from levenshtein import measure as edit
finally:
    sys.path.pop(0)

NAMES = {
    "scan": "Periodic scan", "echo": "CLI echo", "mix": "Integer dependency chain",
    "sieve": "Prime sieve", "heapsort": "Heapsort", "wc": "File count",
    "naive": "Column dot product", "reordered": "Row accumulation", "optimized": "Blocked optimized",
    "edit-naive": "Full table", "edit-tworow": "Rolling two-row", "edit-optimized": "Bit-parallel",
    "find-compiler": "Compiler source", "find-binary": "Binary data", "find-prefix": "Repeated prefix",
    "100": "100 functions", "1000": "1,000 functions", "10000": "10,000 functions",
}
PRIMARY = ("gordon", "blood", "rattle", "rust")
DEV = ("blood-dev", "rattle-dev", "rust-debug")
BASE = {*PRIMARY, "gordon-scalar"}
SUITES = {
    "linux-x86_64": (tuple(run.CASES), BASE | set(DEV) | {"rust-s", "rust-z", "rust-nostd"}),
    "streams": (("wc",), BASE | {"gordon-sse2", "gordon-avx2"}),
    "scaling": (("100", "1000", "10000"), BASE | set(DEV)),
}
SUPPLEMENTAL_SPECS = {
    "scaling-8cpu": ("8-CPU legacy heavy-opt / legacy dev standalone track", "8cpu", "new-output"),
    "fair-scaling-1cpu": ("1-CPU fair supplemental comparison", "1cpu", "new-output"),
    "fair-scaling-8cpu": ("8-CPU fair supplemental comparison", "8cpu", "new-output"),
    "fair-scaling-1cpu-overwrite": ("1-CPU fair supplemental comparison (overwrite)", "1cpu", "overwrite"),
    "fair-scaling-8cpu-overwrite": ("8-CPU fair supplemental comparison (overwrite)", "8cpu", "overwrite"),
}
SUPPLEMENTAL_KEYS = tuple(SUPPLEMENTAL_SPECS)
LAUNCHER_SNAPSHOT_BUDGET_BYTES = 16 << 20  # 16 MiB conservative combined (compiler + sources) cap for staged snapshot fast path
LAUNCHER_STAGED_MAX_FILES = 512
FORMAL_SCALING_SIZES = (100, 1000, 10000)
MIN_FORMAL_SCALING_BUILDS = 3
FAIR_TOOL_SPECS = {
    "gordon": ("gordon", False, ["build", "{src}/main.gd", "-o", "{out}"]),
    "gordon-scalar": ("gordon", False, ["build", "{src}/main.gd", "-o", "{out}", "--scalar"]),
    "gordon-debug": ("gordon", True, ["build", "-g", "{src}/main.gd", "-o", "{out}"]),
    "gordon-debug-scalar": ("gordon", True, ["build", "-g", "--scalar", "{src}/main.gd", "-o", "{out}"]),
    "blood-release-default": ("blood", False, ["build", "--release", "--offline", "-o", "{out}"]),
    "blood-dev": ("blood", False, ["build", "--dev", "--offline", "-o", "{out}"]),
    "blood-dev-symbols": ("blood", True, ["build", "--dev", "--symbols", "--offline", "-o", "{out}"]),
    "blood-release-symbols": ("blood", True, ["build", "--release", "--symbols", "--offline", "-o", "{out}"]),
    "rattle-release-o3": ("rattle", False, None),
    "rattle-dev": ("rattle", False, ["{src}/main.rs", "{out}"]),
    "rust": ("rust", False, ["--edition", "2024", "-C", "target-cpu=x86-64-v3", "-C", "opt-level=3", "-C", "strip=symbols", "{src}/main.rs", "-o", "{out}"]),
    "rust-dev-nodebug": ("rust", False, ["--edition", "2024", "-C", "target-cpu=x86-64-v3", "-C", "opt-level=0", "-C", "debuginfo=0", "{src}/main.rs", "-o", "{out}"]),
    "rust-dev-lines": ("rust", True, ["--edition", "2024", "-C", "target-cpu=x86-64-v3", "-C", "opt-level=0", "-C", "debuginfo=line-tables-only", "{src}/main.rs", "-o", "{out}"]),
    "rust-release-lines": ("rust", True, ["--edition", "2024", "-C", "target-cpu=x86-64-v3", "-C", "opt-level=3", "-C", "debuginfo=line-tables-only", "{src}/main.rs", "-o", "{out}"]),
    "rust-debug": ("rust", True, ["--edition", "2024", "-C", "target-cpu=x86-64-v3", "-C", "opt-level=0", "-C", "debuginfo=2", "{src}/main.rs", "-o", "{out}"]),
}
FAIR_GROUPS = (
    ("group_a", "Group A: Common Default Release (Blood default `--release` without `--lto full` / Rattle `-O3` without `--whole-program`)",
     ("gordon", "gordon-scalar", "blood-release-default", "rattle-release-o3", "rust"),
     "gordon", "gordon-scalar", ("blood-release-default", "rattle-release-o3"), ("rust",), ()),
    ("group_b", "Group B: Non-DWARF Dev Configurations",
     ("gordon", "gordon-scalar", "blood-dev", "rattle-dev", "rust-dev-nodebug"),
     "gordon", "gordon-scalar", ("blood-dev", "rattle-dev"), ("rust-dev-nodebug",), ()),
    ("group_c", "Group C: Real User-Source DWARF Debug (real `gordon build -g`)",
     ("gordon-debug", "gordon-debug-scalar", "blood-dev-symbols", "blood-release-symbols",
      "rust-dev-lines", "rust-release-lines", "rust-debug"),
     "gordon-debug", "gordon-debug-scalar", (),
     ("blood-dev-symbols", "blood-release-symbols", "rust-dev-lines", "rust-release-lines", "rust-debug"),
     ("rattle-debug",)),
)


def verify_sources(name, work, tmp):
    if name in run.CASES:
        folder = BENCH / name
        got = {k.replace("\\", "/"): v for k, v in run.source_hashes(folder, True).items()}
        if got != work["sha256"]:
            raise ValueError(f"benchmark source changed for {name}")
        arg, expected = run.fixed_inputs(name)
        if work["arg"] != arg or work["expected_stdout"] != expected:
            raise ValueError(f"reference outputs changed for {name}")
    elif name == "wc":
        folder = BENCH / "streams"
        if {file: run.digest(folder / file) for file in measure.SOURCES} != work["sha256"]:
            raise ValueError("stream source changed")
        args = argparse.Namespace(input=None, seed=measure.DEFAULT_SEED, bytes=measure.DEFAULT_BYTES)
        if work["inputs"] != measure.prepare_inputs(args, tmp):
            raise ValueError("stream fixtures changed")
    else:
        folder = tmp / "src"
        helpers = scale.generate(folder, int(name))
        for path in folder.iterdir():
            raw = path.read_bytes()
            if b"\r\n" in raw:
                path.write_bytes(raw.replace(b"\r\n", b"\n"))
        files = {p.name: {"sha256": run.digest(p), "bytes": p.stat().st_size}
                 for p in folder.iterdir()}
        if (files != work["files"] or work["helpers"] != helpers or
                work["functions"] != int(name) or
                work["expected_stdout"] != scale.expected_stdout(int(name))):
            raise ValueError(f"scale inputs changed for {name}")
    return folder


def verify_suite(filename, report):
    names, tools = SUITES[filename]
    protocol = report["protocol"]
    order = protocol["tool_order"]
    if (set(order) != tools or len(order) != len(tools) or set(report["tools"]) != tools or
            set(report["workloads"]) != set(names)):
        raise ValueError(f"incomplete release suite for {filename}")
    if filename == "streams":
        scripts = ("streams/measure.py", "run.py", "oracle.py")
        if protocol["run_order"] != ["input", "empty"]:
            raise ValueError("invalid stream inputs")
    else:
        scripts = [p.name for p in BENCH.glob("*.py")]
        if tuple(map(str, protocol["workload_order"])) != names:
            raise ValueError("invalid workload order")
    if filename == "scaling":
        if "runs" in protocol or protocol["fanout"] != scale.FANOUT:
            raise ValueError("invalid scaling protocol")
    elif protocol["runs"] < 1 or protocol["warmups"] < 0:
        raise ValueError("invalid runtime protocol")
    if protocol["clock"] != "perf_counter_ns" or protocol["builds"] < 1:
        raise ValueError("invalid build protocol")
    if {f: run.digest(BENCH / f) for f in scripts} != report["runner_sha256"]:
        raise ValueError(f"benchmark scripts changed for {filename}")


def kernel_row(suite, row, tool, variant, n, reps, procs, expected):
    processes = row["processes"]
    if len(processes) != procs:
        raise ValueError(f"incomplete kernel samples for {variant}/{tool}")
    for item in processes:
        parsed = suite.parse_result(item["stdout"].encode(), tool, variant, n, reps, expected)
        if item != parsed:
            raise ValueError(f"kernel output mismatch for {variant}/{tool}")
    for key, field in (("median_ms", "median_ms"), ("median_min_ms", "min_ms")):
        if row[key] != median(item[field] for item in processes):
            raise ValueError(f"incorrect kernel {key} for {variant}/{tool}")
    return row["median_ms"]


def verify_kernel(suite, report, fixed, local):
    name = suite.HERE.name
    protocol = report["protocol"]
    n, reps, procs = (protocol[key] for key in ("n", "reps", "procs"))
    size = 256 if suite is matrix else 50
    if ((n, reps, procs, protocol["threads"], protocol["warmup_min_seconds"]) != (size, 7, 3, 1, 1)
            or tuple(protocol["variants"]) != suite.VARIANTS
            or tuple(report["workloads"]) != suite.VARIANTS
            or set(protocol["tool_order"]) != BASE or len(protocol["tool_order"]) != len(BASE)
            or set(report["tools"]) != BASE or set(report["binaries"]) != BASE):
        raise ValueError(f"incomplete {name} suite")
    if any(report["machine"][k] != v for k, v in fixed["machine"].items() if k != "utc"):
        raise ValueError(f"mixed {name} benchmark environments")
    for tool, spec in report["tools"].items():
        ref = fixed["tools"][tool]
        for field in ("sha256", "version", "rustc_sha256", "gordonc_sha256"):
            if spec.get(field) != ref.get(field):
                raise ValueError(f"{name} compiler differs for {tool}")
        binary = report["binaries"][tool]
        if (not re.fullmatch("[0-9a-f]{64}", binary["sha256"])
                or type(binary["bytes"]) is not int or binary["bytes"] <= 0):
            raise ValueError(f"invalid {name} executable for {tool}")
        if local and tool in run.GORDON_FLAGS:
            with tempfile.TemporaryDirectory() as directory:
                sha, size = rebuild(suite.HERE, Path(directory), tool)
                if (sha, size) != (binary["sha256"], binary["bytes"]):
                    raise ValueError(f"rebuilt {tool} {name} executable differs from measured output")
    scripts = ("matmul/measure.py", "run.py", "oracle.py") if suite is matrix else suite.RUNNER_FILES
    hashes = {**suite.PUBLIC_SHA256, "gordon/main.gd": run.digest(suite.HERE / "main.gd")}
    if (report["runner_sha256"] != {k: run.digest(BENCH / k) for k in scripts}
            or report["upstream"]["commit"] != suite.COMMIT or report["sha256"] != hashes):
        raise ValueError(f"{name} sources or scripts changed")
    expected = matrix.checksum(n) if suite is matrix else edit.oracle(n)
    recorded = report["input"]["expected_checksum"]
    if suite is edit:
        recorded = report["input"]["expected_work"], recorded
    if recorded != expected:
        raise ValueError(f"{name} workload or checksum mismatch")
    data = {}
    for variant, work in report["workloads"].items():
        rows = work["samples"]
        if set(rows) != BASE:
            raise ValueError(f"incomplete {name} comparison for {variant}")
        key = variant if suite is matrix else f"edit-{variant}"
        metric = "kernel_ns" if suite is matrix else "edit_ns"
        data[key] = {}
        for tool, row in rows.items():
            ms = kernel_row(suite, row, tool, variant, n, reps, procs, expected)
            if row["ratio_to_gordon"] != ms / rows["gordon"]["median_ms"]:
                raise ValueError(f"incorrect {name} ratio for {variant}/{tool}")
            data[key][tool] = {metric: round(ms * 1e6)}
    return data


def _verify_gordon_debug_rebuild(source, tmp, tool, row, *, output_mode="new-output"):
    """Rebuild real `bin/gordon build -g` (never direct `gordonc`) and verify DWARF + stripped hash."""
    flags = ["-g", "--scalar"] if tool == "gordon-debug-scalar" else ["-g"]
    binary = tmp / tool
    if output_mode == "overwrite":
        binary.write_bytes(b"overwrite-placeholder\n")
    elif binary.exists():
        binary.unlink()
    env = dict(run.os.environ)
    env.pop("GORDONC", None)
    env.pop("LANG", None)
    env.pop("LANGUAGE", None)
    env["LC_ALL"] = "C"
    subprocess.run([ROOT / "bin/gordon", "build", *flags, source / "main.gd", "-o", binary],
                   cwd=source, env=env, check=True, timeout=120)
    sec = subprocess.check_output(["readelf", "-WS", str(binary)], env=env, text=True)
    secs = [n for n in re.findall(r"\[\s*\d+\]\s+(\S+)", sec)
            if n.startswith(".debug") or n in (".symtab", ".strtab", ".eh_frame")]
    dl = subprocess.run(["readelf", "--debug-dump=decodedline", str(binary)],
                        env=env, capture_output=True, text=True)
    if ".debug_line" not in secs or dl.returncode != 0 or "main.gd" not in dl.stdout:
        raise ValueError(f"rebuilt {tool} missing real DWARF decodedline for main.gd")
    stripped = tmp / f"{tool}.stripped"
    subprocess.run(["strip", "--strip-all", "-o", str(stripped), str(binary)], env=env, check=True)
    sha, size = run.digest(stripped), stripped.stat().st_size
    for build in row["builds"]:
        if build["stripped_sha256"] != sha or build["stripped_bytes"] != size:
            raise ValueError(f"rebuilt {tool} stripped executable differs from measured output")
        if row.get("origin") == "measured" and build.get("elf_debug_sections") != secs:
            raise ValueError(f"rebuilt {tool} ELF debug sections differ from measured output")


def _verify_supplemental_tools(key, doc, ref_tools):
    """Bind every supplemental tool (including all 15 fair-scaling tools) to official toolchains and canonical flags."""
    tools = doc.get("tools") or {}
    gordon_tools = [t for t in tools if t.startswith("gordon")]
    if not gordon_tools:
        raise ValueError(f"supplemental {key} missing Gordon toolchain record")
    is_fair = key.startswith("fair-")
    for t, spec in tools.items():
        if is_fair:
            if t not in FAIR_TOOL_SPECS:
                raise ValueError(f"supplemental {key} contains unknown fair tool {t!r}")
            family, expect_dwarf, want_args = FAIR_TOOL_SPECS[t]
            if spec.get("expect_user_dwarf") is not expect_dwarf:
                raise ValueError(
                    f"supplemental {key} {t}.expect_user_dwarf={spec.get('expect_user_dwarf')!r} != {expect_dwarf!r}"
                )
            cmd = spec.get("command")
            if not isinstance(cmd, list) or len(cmd) < 2:
                raise ValueError(f"supplemental {key} {t} missing valid command")
            if family == "gordon":
                if Path(cmd[0]).name != "gordon" or Path(str(spec.get("compiler", ""))).name != "gordon":
                    raise ValueError(f"supplemental {key} {t} must invoke real bin/gordon launcher, got {cmd[0]!r}")
            if t == "rattle-release-o3":
                if (cmd[1:9] != ["build", "--unproved", "-O3", "--crate-name", "app", "--output", "{out}", "--library-crates"]
                        or "--whole-program" in cmd or "--no-fallback" in cmd
                        or cmd[-1] != "app={src}/main.rs,core,std"):
                    raise ValueError(f"supplemental {key} {t} command flags mismatch: {cmd[1:]!r}")
            elif cmd[1:] != want_args:
                raise ValueError(f"supplemental {key} {t} command flags mismatch: {cmd[1:]!r} != {want_args!r}")
        else:
            family = ("gordon" if t.startswith("gordon") else "blood" if t.startswith("blood")
                      else "rattle" if t.startswith("rattle") else "rust" if t.startswith("rust") else "")
            if t in ref_tools and (spec.get("command") or [])[1:] != (ref_tools[t].get("command") or [])[1:]:
                raise ValueError(f"supplemental {key} {t} command flags differ from official release")

        if family == "gordon":
            for field in ("sha256", "gordonc_sha256", "version"):
                if spec.get(field) != ref_tools["gordon"].get(field):
                    raise ValueError(f"supplemental {key} {t}.{field} differs from official release (cross-version mismatch)")
        elif family == "blood":
            ref_b = ref_tools.get(t, ref_tools["blood"])
            for field in ("sha256", "version", "clang", "environment"):
                if spec.get(field) != ref_b.get(field):
                    raise ValueError(f"supplemental {key} comparator {t}.{field} differs from official release")
        elif family == "rattle":
            ref_r = ref_tools.get(t, ref_tools["rattle"])
            for field in ("sha256", "version"):
                if spec.get(field) != ref_r.get(field):
                    raise ValueError(f"supplemental {key} comparator {t}.{field} differs from official release")
            if t in ("rattle", "rattle-dev") and spec.get("wrapper_sha256") != ref_tools[t].get("wrapper_sha256"):
                raise ValueError(f"supplemental {key} comparator {t}.wrapper_sha256 differs from official release")
        elif family == "rust":
            ref_u = ref_tools.get(t, ref_tools["rust"])
            for field in ("sha256", "version", "rustc_sha256"):
                if spec.get(field) != ref_u.get(field):
                    raise ValueError(f"supplemental {key} comparator {t}.{field} differs from official release")


def load_supplemental(fixed_meta, local, *, directory=None, allow_smoke=False):
    """Load and validate optional supplemental 1/8-CPU scaling JSONs without cross-version or output-mode mixing."""
    base = Path(directory) if directory else BENCH / "results"
    if not base.is_dir():
        return {}
    found = {}
    ref_machine = fixed_meta["machine"]
    ref_tools = fixed_meta["tools"]
    scripts = {p.name: run.digest(p) for p in BENCH.glob("*.py")}

    for key, (_, cpu_mode, expected_output_mode) in SUPPLEMENTAL_SPECS.items():
        path = base / f"{key}.json"
        if not path.is_file():
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc_sha = run.digest(path)
        meta_path = base / f"{key}-meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else None
        if meta is None and not allow_smoke:
            raise ValueError(
                f"supplemental {key} missing required {key}-meta.json for release-gate verification"
            )
        is_smoke = bool(meta is None or meta.get("smoke_only") or meta.get("valid_for_release_report") is not True)
        if is_smoke and not allow_smoke:
            raise ValueError(
                f"supplemental {key} is marked smoke/non-release; pass --allow-smoke-supplemental only for private preview"
            )
        if meta is not None:
            arts = meta.get("artifacts") or {}
            art_key = "scaling_json_sha256" if key == "scaling-8cpu" else "fair_json_sha256"
            recorded_sha = arts.get(art_key)
            if recorded_sha is not None and recorded_sha != doc_sha:
                raise ValueError(f"supplemental {key} meta.{art_key} does not match {key}.json")
            if not is_smoke and recorded_sha != doc_sha:
                raise ValueError(f"supplemental {key} formal meta missing valid {art_key}")
            if key.startswith("fair-") and meta.get("cpu_mode") not in (None, cpu_mode):
                raise ValueError(f"supplemental {key} meta.cpu_mode={meta.get('cpu_mode')!r} != {cpu_mode!r}")
            if not is_smoke:
                if meta.get("smoke_only") is not False or meta.get("valid_for_release_report") is not True:
                    raise ValueError(f"supplemental {key} meta did not pass release gates")
                if key == "scaling-8cpu" and meta.get("mode") != "formal-8cpu":
                    raise ValueError(f"supplemental {key} meta.mode={meta.get('mode')!r} != 'formal-8cpu'")
                if key.startswith("fair-") and meta.get("cpu_mode") != cpu_mode:
                    raise ValueError(f"supplemental {key} meta.cpu_mode={meta.get('cpu_mode')!r} != {cpu_mode!r}")
                sib_valid = (meta.get("reuse_source") or {}).get("sibling_meta_valid")
                if sib_valid is False:
                    raise ValueError(f"supplemental {key} reused from invalid sibling metadata")
                if (meta.get("report_attribution") or {}).get("mix_new_output_and_overwrite") is True:
                    raise ValueError(f"supplemental {key} illegally mixes new-output and overwrite")
                if meta.get("competing_before") or meta.get("competing_after"):
                    raise ValueError(f"supplemental {key} recorded competing workloads in formal metadata")
                td = meta.get("cgroup_throttling_delta") or {}
                if td.get("throttled_usec", 0) > 0:
                    raise ValueError(f"supplemental {key} recorded cgroup throttling in formal metadata")
                sdk_meta = meta.get("sdk") or {}
                if (sdk_meta.get("gordon_sha256") != ref_tools["gordon"].get("sha256")
                        or sdk_meta.get("gordonc_sha256") != ref_tools["gordon"].get("gordonc_sha256")):
                    raise ValueError(f"supplemental {key} meta.sdk differs from official release")

        machine = doc["machine"]
        for field in ("cpu", "platform", "logical_cpus"):
            if machine.get(field) != ref_machine.get(field):
                raise ValueError(f"supplemental {key} machine.{field} differs from official release")
        aff = machine.get("affinity") or []
        if cpu_mode == "8cpu":
            if aff != list(range(machine["logical_cpus"])):
                raise ValueError(f"supplemental {key} affinity={aff} is not unrestricted full-host [0..{machine['logical_cpus']-1}]")
        elif cpu_mode == "1cpu":
            if len(aff) != 1:
                raise ValueError(f"supplemental {key} affinity={aff} is not single-CPU")
        if meta is not None:
            for cg_label in ("cgroup_before", "cgroup_after"):
                cg = meta.get(cg_label)
                if cg and "sched_affinity" in cg and cg["sched_affinity"] != aff:
                    raise ValueError(f"supplemental {key} {cg_label}.sched_affinity differs from machine.affinity")
                if not is_smoke:
                    if not cg or cg.get("sched_affinity") != aff:
                        raise ValueError(f"supplemental {key} formal meta missing matching {cg_label}.sched_affinity")
                    if cpu_mode == "8cpu" and cg.get("effective_quota_cpus") != "unlimited (max)":
                        raise ValueError(f"supplemental {key} formal 8cpu {cg_label} quota={cg.get('effective_quota_cpus')!r}")

        if doc.get("runner_sha256") != scripts:
            raise ValueError(f"supplemental {key} runner_sha256 differs from local bench/*.py")
        proto = doc["protocol"]
        if proto.get("clock") != "perf_counter_ns" or proto.get("fanout") != scale.FANOUT or proto.get("builds", 0) < 1:
            raise ValueError(f"invalid supplemental protocol in {key}")

        proto_mode = proto.get("output_mode", "new-output")
        if proto_mode != expected_output_mode:
            raise ValueError(
                f"supplemental {key} output_mode mismatch: protocol has {proto_mode!r}, expected {expected_output_mode!r} "
                "(refusing to mix new-output and overwrite)"
            )
        if meta and meta.get("output_mode", "new-output") != expected_output_mode:
            raise ValueError(
                f"supplemental {key} meta.output_mode={meta.get('output_mode')!r} != {expected_output_mode!r}"
            )

        # Cross-version binding and canonical flag checks across ALL supplemental tools.
        _verify_supplemental_tools(key, doc, ref_tools)

        if key == "scaling-8cpu":
            if not is_smoke:
                verify_suite("scaling", doc)
                if proto["builds"] < MIN_FORMAL_SCALING_BUILDS:
                    raise ValueError(f"supplemental {key} formal builds={proto['builds']} < {MIN_FORMAL_SCALING_BUILDS}")
        else:
            if doc.get("unsupported", {}).get("rattle-debug", {}).get("status") != "unsupported":
                raise ValueError(f"supplemental {key} must preserve rattle-debug unsupported marker")
            if not is_smoke:
                order = proto.get("tool_order") or []
                if (proto["builds"] < MIN_FORMAL_SCALING_BUILDS
                        or tuple(proto.get("workload_order") or ()) != FORMAL_SCALING_SIZES
                        or tuple(doc["workloads"]) != tuple(str(s) for s in FORMAL_SCALING_SIZES)
                        or set(order) != set(FAIR_TOOL_SPECS) or len(order) != len(FAIR_TOOL_SPECS)
                        or set(doc["tools"]) != set(FAIR_TOOL_SPECS)):
                    raise ValueError(f"supplemental {key} incomplete formal fair-scaling protocol/tools/sizes")

        probes = doc.get("elf_debug_probes") or {}
        for size_str, work in doc["workloads"].items():
            if set(work["samples"]) != set(doc["tools"]):
                raise ValueError(f"supplemental {key} incomplete samples for size {size_str}")
            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp = Path(tmp_dir)
                source = verify_sources(size_str, work, tmp)
                for tool, row in work["samples"].items():
                    check_row(row, proto, baseline=False)
                    if key.startswith("fair-"):
                        origin = row.get("origin")
                        if origin not in ("measured", "reused"):
                            raise ValueError(f"supplemental {key}/{size_str}/{tool} invalid origin={origin!r}")
                        if FAIR_TOOL_SPECS[tool][1]:
                            if origin == "measured":
                                for b in row["builds"]:
                                    if not (b.get("has_debug_line") and b.get("user_source_in_decodedline")):
                                        raise ValueError(f"supplemental {key}/{size_str}/{tool} missing verified user-source DWARF")
                            else:
                                p = probes.get(tool) or {}
                                if not (p.get("has_debug_line") and p.get("user_source_in_decodedline")):
                                    raise ValueError(f"supplemental {key}/{size_str}/{tool} reused DWARF missing verified elf_debug_probes")
                    if local and tool.startswith("gordon"):
                        if tool in run.GORDON_FLAGS:
                            if expected_output_mode == "overwrite":
                                (tmp / tool).write_bytes(b"overwrite-placeholder\n")
                            verify_binary(source, tmp, tool, row)
                        elif tool in ("gordon-debug", "gordon-debug-scalar"):
                            _verify_gordon_debug_rebuild(source, tmp, tool, row, output_mode=expected_output_mode)
                if key == "scaling-8cpu" and "gordon" in work["samples"]:
                    g_ns = work["samples"]["gordon"]["median_build_ns"]
                    for tool, row in work["samples"].items():
                        if row["build_ratio_to_gordon"] != row["median_build_ns"] / g_ns:
                            raise ValueError(f"supplemental {key} incorrect ratio for {size_str}/{tool}")

        found[key] = {
            "report": doc,
            "meta": meta,
            "smoke": is_smoke,
            "output_mode": expected_output_mode,
            "cpu_mode": cpu_mode,
            "path": str(path),
        }
    return found


def load_reports(local):
    datasets = []
    common = {}
    for filename, (names, _) in SUITES.items():
        path = BENCH / "results" / f"{filename}.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        verify_suite(filename, report)
        machine = {k: v for k, v in report["machine"].items() if k != "utc"}
        if common.setdefault("machine", machine) != machine:
            raise ValueError("mixed benchmark environments")
        for tool, spec in report["tools"].items():
            # Commands may use different installation paths on different runs.
            key = {k: v for k, v in spec.items() if k not in ("command", "compiler")}
            key["args"] = spec["command"][1:]
            if common.setdefault(tool, key) != key:
                raise ValueError(f"mixed compiler versions for {tool}")
            if tool in run.GORDON_FLAGS:
                for field in ("gordonc_sha256", "sha256"):
                    if spec[field] != report["tools"]["gordon"][field]:
                        raise ValueError("mixed Gordon toolchains")
        if local:
            for name, key in (("gordon", "sha256"), ("gordonc", "gordonc_sha256")):
                if run.digest(ROOT / "bin" / name) != common["gordon"][key]:
                    raise ValueError(f"local bin/{name} differs from measured binary")
        data = {}
        for name in names:
            work = report["workloads"][name]
            if set(work["samples"]) != set(report["tools"]):
                raise ValueError(f"incomplete measurements for {name}")
            with tempfile.TemporaryDirectory() as directory:
                tmp = Path(directory)
                source = verify_sources(name, work, tmp)
                baseline = "runs" in report["protocol"] and name != "echo"
                data[name] = {}
                for tool, row in work["samples"].items():
                    try:
                        data[name][tool] = check_row(row, report["protocol"], baseline=baseline)
                        if local and tool in run.GORDON_FLAGS:
                            verify_binary(source, tmp, tool, row)
                    except (ValueError, KeyError) as error:
                        raise ValueError(f"{filename}/{name}/{tool}: {error}") from error
            if filename == "scaling":
                for tool, row in work["samples"].items():
                    ratio = data[name][tool]["build_ns"] / data[name]["gordon"]["build_ns"]
                    if row["build_ratio_to_gordon"] != ratio:
                        raise ValueError(f"incorrect build ratio for {name}/{tool}")
        datasets.append((report, data))
    for suite, filename in ((matrix, "matmul"), (edit, "edit-distance")):
        report = json.loads((BENCH / "results" / f"{filename}.json").read_text(encoding="utf-8"))
        datasets.append((report, verify_kernel(suite, report, datasets[0][0], local)))
    for filename, verify in (("find", verify_find), ("backends", verify_backends)):
        report = json.loads((BENCH / "results" / f"{filename}.json").read_text(encoding="utf-8"))
        datasets.append((report, verify(report, datasets[0][0], local)))
    return datasets


def detect_edit_strip3(edit_report):
    """Return True only when the measured `gordon/main.gd` actually uses 3-strip Myers."""
    recorded = (edit_report.get("sha256") or {}).get("gordon/main.gd")
    main_gd = BENCH / "levenshtein/main.gd"
    if not recorded or not main_gd.is_file() or run.digest(main_gd) != recorded:
        return False
    return "myers_strip3_" in main_gd.read_text(encoding="utf-8")


def detect_find_adaptive(find_report):
    """Return True only when the measured `std/src/strings.gd` uses adaptive reprobe + mismatch-prefix skip."""
    recorded = (find_report.get("sha256") or {}).get("std/src/strings.gd")
    strings_gd = ROOT / "std/src/strings.gd"
    if not recorded or not strings_gd.is_file() or run.digest(strings_gd) != recorded:
        return False
    return "_str_can_skip_mismatch" in strings_gd.read_text(encoding="utf-8")


def ratio(a, b):
    # Keep threshold decisions on raw medians, even for ratios near ten.
    n = a / b
    return f"{n:,.3f}×" if 9.99 <= n < 10 else f"{n:,.2f}×"


def table(data, tools, metric, *, ratios=False):
    def format_cell(row, tool):
        value = row[tool][metric]
        if ratios and tool != "gordon":
            return ratio(value, row["gordon"][metric])
        if metric.endswith("_bytes"):
            return f"{value:,}"
        return f"{value / 1e6:,.3f}"
    lines = ["| Workload | " + " | ".join(f"`{t}`" for t in tools) + " |",
             "| --- |" + " ---: |" * len(tools)]
    for name, row in data.items():
        cells = [format_cell(row, t) for t in tools]
        lines.append(f"| {NAMES[name.removeprefix('backend-')]} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def passed(data, tools, metric):
    return sum(all(row[t][metric] >= 10 * row["gordon"][metric] for t in tools)
               for row in data.values())


def missed_names(data, tools, metric):
    return [NAMES[name.removeprefix("backend-")] for name, row in data.items()
            if not all(row[t][metric] >= 10 * row["gordon"][metric] for t in tools)]


def slower_entries(data, tools, metric):
    items = []
    for name, row in data.items():
        g = row["gordon"][metric]
        if any(row[t][metric] < g for t in tools):
            parts = ", ".join(f"`{t}` {ratio(row[t][metric], g)}" for t in tools)
            items.append(f"{NAMES[name.removeprefix('backend-')]} ({parts})")
    return items


def flag_value(spec, prefix):
    command = spec.get("command") or []
    for i, token in enumerate(command):
        if token.startswith(prefix):
            return token[len(prefix):]
        if token == "-C" and i + 1 < len(command) and command[i + 1].startswith(prefix):
            return command[i + 1][len(prefix):]
    return ""


def has_flag(spec, target):
    command = spec.get("command") or []
    if target in command or target in (spec.get("expected_flags") or ()):
        return True
    return any(command[i] == "-C" and command[i + 1] == target for i in range(len(command) - 1))


def command_flags(spec, *, include_threads=False):
    if "expected_flags" in spec:
        return " ".join(spec["expected_flags"])
    tokens = spec.get("command") or []
    out = []
    skip = False
    for token in tokens[1:]:
        if skip:
            skip = False
            continue
        if token in ("-o", "--output", "--crate-name", "--library-crates"):
            skip = True
            continue
        if token.startswith("{src}") or token.startswith("app=") or ".rti" in token:
            continue
        out.append(token)
    env = spec.get("environment") or {}
    keys = ("BLOOD_CPU", "BLOOD_TOOLCHAIN")
    if include_threads:
        keys += ("THREADS", "BLOOD_THREADS", "BLOOD_JOBS")
    for key in keys:
        if key in env:
            out.append(f"{key}={env[key]}")
    return " ".join(out) or "default"


def _short_version(spec):
    ver = (spec.get("version") or "-").splitlines()[0]
    if ver.startswith("rattle commit:"):
        return "rattle " + ver.split()[-1][:9]
    return ver


def _matching_gordonc_bytes(doc, meta=None):
    # Render strictly from JSON data so `bench_report.py --check` stays hermetic
    # across all 14 platform SDKs and clean checkouts before `./build.py`.
    g_spec = (doc.get("tools") or {}).get("gordon") or {}
    size = g_spec.get("gordonc_bytes")
    if not (type(size) is int and size > 0):
        sdk = (meta or {}).get("sdk") or {}
        doc_sha = g_spec.get("gordonc_sha256")
        meta_sha = sdk.get("gordonc_sha256")
        if not meta_sha or not doc_sha or meta_sha == doc_sha:
            size = sdk.get("gordonc_bytes")
    return size if type(size) is int and size > 0 else None


def _track_debug_evidence(doc):
    evidence = {}
    probes = doc.get("elf_debug_probes") or {}
    workloads = doc.get("workloads") or {}
    first_samples = next(iter(workloads.values()))["samples"] if workloads else {}
    for name in doc.get("tools") or {}:
        row = first_samples.get(name) or {}
        b0 = (row.get("builds") or [{}])[0]
        probe = probes.get(name) or {}
        if "elf_debug_sections" in b0:
            secs = list(b0["elf_debug_sections"])
            user_dl = b0.get("user_source_in_decodedline")
        elif "elf_debug_sections" in probe:
            secs = list(probe["elf_debug_sections"])
            user_dl = probe.get("user_source_in_decodedline")
        else:
            continue
        evidence[name] = {"secs": secs, "user_dwarf": user_dl}
    return evidence


def _collect_fair_debug_evidence(supplemental):
    specs = {}
    evidence = {}
    unsupported = {}
    if not supplemental:
        return specs, evidence, unsupported
    for key in ("fair-scaling-1cpu", "fair-scaling-8cpu", "fair-scaling-1cpu-overwrite", "fair-scaling-8cpu-overwrite"):
        item = supplemental.get(key)
        if not item:
            continue
        doc = item["report"]
        for name, spec in (doc.get("tools") or {}).items():
            specs.setdefault(name, spec)
        for name, info in _track_debug_evidence(doc).items():
            evidence.setdefault(name, info)
        for uk, uinfo in (doc.get("unsupported") or {}).items():
            unsupported.setdefault(uk, uinfo)
    return specs, evidence, unsupported


def _format_debug_evidence_note(info):
    if not info:
        return ""
    secs = info.get("secs")
    if secs is None:
        return ""
    user_dl = info.get("user_dwarf")
    if not secs:
        return "; measured sections: none (sectionless, no user DWARF)"
    sec_list = ", ".join(secs)
    if user_dl is True:
        return f"; user-source DWARF present, measured sections: {sec_list}"
    if user_dl is False and any(s.startswith(".debug") for s in secs):
        return f"; no user-source DWARF (prebuilt stdlib debug sections only), measured sections: {sec_list}"
    if user_dl is False:
        return f"; no user-source DWARF, measured sections: {sec_list}"
    return f"; measured sections: {sec_list}"


def _track_pass_summary(doc, base_tool, target_tools):
    tools = set(doc.get("tools") or ())
    if not target_tools or base_tool not in tools or not all(t in tools for t in target_tools):
        return None
    sizes = [str(s) for s in doc["protocol"]["workload_order"]]
    if not sizes:
        return None
    passed_count = 0
    missed = []
    for s in sizes:
        samples = doc["workloads"][s]["samples"]
        base_ns = samples[base_tool]["median_build_ns"]
        if all(samples[t]["median_build_ns"] >= 10 * base_ns for t in target_tools):
            passed_count += 1
        else:
            missed.append(f"{int(s):,} functions")
    return passed_count, len(sizes), missed


def _basename(path):
    if not path:
        return ""
    return str(path).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _track_reuse_info(doc, meta=None, tools=None):
    sizes = [str(s) for s in (doc.get("protocol") or {}).get("workload_order") or doc.get("workloads") or ()]
    tool_list = list(doc.get("tools") or ()) if tools is None else list(tools)
    reused = measured = 0
    sources = []
    meta_src = _basename(((meta or {}).get("reuse_source") or {}).get("path"))
    counts = {t: [0, 0] for t in tool_list}  # [reused, measured]
    for s in sizes:
        samples = (doc.get("workloads") or {}).get(s, {}).get("samples") or {}
        for t in tool_list:
            row = samples.get(t)
            if row is None:
                continue
            if row.get("origin") == "reused":
                reused += 1
                counts[t][0] += 1
                src = _basename(row.get("reused_from")) or meta_src
                if src and src not in sources:
                    sources.append(src)
            else:
                measured += 1
                counts[t][1] += 1
    return {
        "reused_rows": reused, "measured_rows": measured, "total_rows": reused + measured,
        "reused_tools": [t for t in tool_list if counts[t][0] and not counts[t][1]],
        "mixed_tools": [t for t in tool_list if counts[t][0] and counts[t][1]],
        "measured_tools": [t for t in tool_list if not counts[t][0] and counts[t][1]],
        "sources": sources,
    }


def _launcher_boundary_note(budget_note="", *, concise=False):
    if concise:
        return (
            "Launcher path boundaries are the same as above: regular `-o`-first followed by contiguous `.gd` files and legacy source-first invocations both exec `gordonc` directly (not subject to the 512-file cap or snapshot budget); "
            f"the cap of up to {LAUNCHER_STAGED_MAX_FILES} contiguous `.gd` files and a **combined input** (compiler plus all sources) limit of `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` "
            f"applies only to staged-snapshot fast paths such as `-g`, covering canonical `new-output` and single-hardlink regular-file `overwrite`{budget_note}; project builds and uncovered cases fall back to the Python CLI."
        )
    return (
        "The Linux x86-64 launcher dispatches by path: regular builds support `-o`-first followed by contiguous `.gd` files directly executing `gordonc` (coexisting with the legacy source-first pass-through path that allows interleaved flags), "
        "both bypassing Python without the 512-file cap or staged-snapshot memory budget; "
        f"the cap of up to {LAUNCHER_STAGED_MAX_FILES} contiguous `.gd` files and a combined input (compiler plus all sources) limit of `min(host RAM / 16, RLIMIT_AS / 4, 16 MiB)` "
        "(with sufficient free FDs and successful anonymous mapping) applies only to staged-snapshot fast paths such as `-g`, selected `--target`, explicit native backend, and `--emit-*` (covering canonical `new-output` and single-hardlink regular-file `overwrite`); "
        f"project builds (`gordon.toml`/`gordon build --locked`) and other uncovered cases (staged fast paths exceeding {LAUNCHER_STAGED_MAX_FILES} files or the combined input budget, low FDs, flags interleaved between source files, non-canonical/symlink/multi-hardlink/special paths, external backends, and non-Linux-x86-64 hosts) still fall back to the Python CLI."
    )


def _streams_rotation_stats(streams_meta):
    proto = streams_meta.get("protocol") or {}
    order = list(proto.get("tool_order") or ())
    runs = proto.get("runs") or 0
    samples = ((streams_meta.get("workloads") or {}).get("wc") or {}).get("samples") or {}
    if len(order) < 2 or runs < 1 or "gordon" not in order or "gordon" not in samples:
        return None
    n = len(order)
    out = {"n_tools": n, "runs": runs}
    for key, tool in (("gordon", "gordon"), ("gordon_avx2", "gordon-avx2")):
        vals = (samples.get(tool) or {}).get("run_ns") or []
        if tool not in order or len(vals) != runs:
            if tool == "gordon":
                return None
            continue
        idx = order.index(tool)
        first = [v for i, v in enumerate(vals) if (idx - i) % n == 0]
        after = [v for i, v in enumerate(vals) if (idx - i) % n != 0]
        out[key] = {
            "tool": tool, "pred": order[(idx - 1) % n],
            "first_n": len(first), "first_ms": round(median(first) / 1e6, 3) if first else None,
            "after_pred_n": len(after), "after_pred_ms": round(median(after) / 1e6, 3) if after else None,
            "overall_ms": round(samples[tool]["median_run_ns"] / 1e6, 3),
        }
    return out


def _format_streams_rotation_note(streams_meta):
    st = _streams_rotation_stats(streams_meta)
    if not st:
        return ""
    runs = st["runs"]
    details = []
    for key in ("gordon", "gordon_avx2"):
        item = st.get(key)
        if not item:
            continue
        segs = []
        if item["first_n"]:
            segs.append(f"first in round ({item['first_n']}/{runs} runs): median {item['first_ms']:,.3f} ms")
        if item["after_pred_n"]:
            segs.append(f"immediately after `{item['pred']}` ({item['after_pred_n']}/{runs} runs): median {item['after_pred_ms']:,.3f} ms")
        details.append(f"`{item['tool']}` ({', '.join(segs)}; all-{runs}-run median {item['overall_ms']:,.3f} ms)")
    return (
        f"Rotation-order disclosure: `bench/streams/measure.py` rotates a fixed {st['n_tools']}-tool list left by one each round, "
        "so except when scheduled first in a round, each configuration always runs immediately after the same predecessor; "
        "predecessor workloads may affect adjacent readings (this split is recorded as observed without asserting an underlying causal mechanism). "
        f"Breakdown across the {runs} raw runs: {'; '.join(details)}. "
        f"All {runs} raw runs are retained as measured without dropping outliers or reordering rounds, and all official metrics in this report use the full {runs}-run medians."
    )


def _format_input_budget_note(doc, scale_meta, cc_bytes):
    sizes = [str(s) for s in doc["protocol"]["workload_order"]]
    if not sizes:
        return ""
    max_s = max(sizes, key=int)
    gd_bytes = doc["workloads"][max_s]["files"].get("main.gd", {}).get("bytes")
    if gd_bytes is None:
        return ""
    size_list = ", ".join(f"{int(s):,}" for s in sizes)
    if cc_bytes is not None:
        total = gd_bytes + cc_bytes
        mib = total / (1024 * 1024)
        mb = total / 1_000_000
        status = "all within the 16 MiB limit" if total <= LAUNCHER_SNAPSHOT_BUDGET_BYTES else "exceeds the 16 MiB limit and must fall back to the Python CLI"
        note = (f"for this track's {size_list}-function workloads, largest `main.gd` = {gd_bytes:,} B plus `gordonc` {cc_bytes:,} B = "
                f"{total:,} B ({mib:.2f} MiB / {mb:.2f} MB), {status}")
    else:
        gd_mib = gd_bytes / (1024 * 1024)
        gd_mb = gd_bytes / 1_000_000
        note = (f"for this track's {size_list}-function workloads, largest `main.gd` = {gd_bytes:,} B ({gd_mib:.2f} MiB / {gd_mb:.2f} MB); "
                "combined input with the matching Linux x86-64 `gordonc` must still stay within the 16 MiB limit")
    ref_workloads = (scale_meta or {}).get("workloads") or {}
    if ref_workloads:
        ref_max_s = max(ref_workloads, key=int)
        ref_gd = ref_workloads[ref_max_s].get("files", {}).get("main.gd", {}).get("bytes")
        if int(ref_max_s) > int(max_s) and ref_gd is not None:
            if cc_bytes is not None:
                ref_total = ref_gd + cc_bytes
                note += (f"; official `scale.py` {int(ref_max_s):,} functions `main.gd` = {ref_gd:,} B, "
                         f"combined with `gordonc` = {ref_total:,} B ({ref_total / (1024 * 1024):.2f} MiB / {ref_total / 1_000_000:.2f} MB)")
            else:
                note += f"; official `scale.py` {int(ref_max_s):,} functions `main.gd` = {ref_gd:,} B"
    return f" ({note})"


def _collect_outliers(datasets, supplemental=None):
    ((fixed_meta, _), (streams_meta, _), (scale_meta, _),
     _, _, (find_meta, _), (builds_meta, _)) = datasets
    reused_targets = {}
    for key in ("fair-scaling-1cpu", "fair-scaling-8cpu", "fair-scaling-1cpu-overwrite", "fair-scaling-8cpu-overwrite"):
        item = (supplemental or {}).get(key)
        if not item:
            continue
        meta_src = _basename(((item.get("meta") or {}).get("reuse_source") or {}).get("path"))
        fallback_suite = Path(meta_src).stem if meta_src else ("scaling" if item["cpu_mode"] == "1cpu" else "scaling-8cpu")
        for s, work in item["report"]["workloads"].items():
            for t, row in work["samples"].items():
                if row.get("origin") == "reused":
                    rf = _basename(row.get("reused_from"))
                    src_suite = Path(rf).stem if rf else fallback_suite
                    reused_targets.setdefault((src_suite, s, t), []).append(key)

    outliers = []

    def scan_build_suite(sname, sdoc, *, skip_reused=False):
        for wname, work in sdoc["workloads"].items():
            for tname, row in work["samples"].items():
                if skip_reused and row.get("origin") == "reused":
                    continue
                if "builds" in row:
                    bvals = [b["build_ns"] for b in row["builds"]]
                    if bvals and min(bvals) > 0:
                        spread = max(bvals) / min(bvals)
                        if spread >= 5.0 or (len(bvals) <= 3 and spread >= 2.5):
                            outliers.append({
                                "suite": sname, "workload": wname, "tool": tname, "metric": "build",
                                "max_ms": round(max(bvals) / 1e6, 1),
                                "min_ms": round(min(bvals) / 1e6, 1),
                                "median_ms": round(row["median_build_ns"] / 1e6, 1),
                                "ratio": round(spread, 1),
                                "n": len(bvals),
                                "reused_in": reused_targets.get((sname, wname, tname), []),
                            })
                if "run_ns" in row and row["run_ns"]:
                    rvals = row["run_ns"]
                    if min(rvals) > 0 and max(rvals) / min(rvals) >= 10.0:
                        med = row.get("median_run_ns", row.get("median_ns", median(rvals)))
                        outliers.append({
                            "suite": sname, "workload": wname, "tool": tname, "metric": "run",
                            "max_ms": round(max(rvals) / 1e6, 1),
                            "min_ms": round(min(rvals) / 1e6, 1),
                            "median_ms": round(med / 1e6, 1),
                            "ratio": round(max(rvals) / min(rvals), 1),
                            "n": len(rvals),
                            "reused_in": [],
                        })

    for sname, sdoc in (("linux-x86_64", fixed_meta), ("streams", streams_meta), ("scaling", scale_meta)):
        scan_build_suite(sname, sdoc)
    for wname, work in find_meta["workloads"].items():
        for tname, row in work["samples"].items():
            rvals = row.get("run_ns") or []
            if rvals and min(rvals) > 0 and max(rvals) / min(rvals) >= 10.0:
                outliers.append({
                    "suite": "find", "workload": wname, "tool": tname, "metric": "run",
                    "max_ms": round(max(rvals) / 1e6, 1),
                    "min_ms": round(min(rvals) / 1e6, 1),
                    "median_ms": round(row["median_ns"] / 1e6, 1),
                    "ratio": round(max(rvals) / min(rvals), 1),
                    "n": len(rvals),
                    "reused_in": [],
                })
    scan_build_suite("backends", builds_meta)
    for key in SUPPLEMENTAL_KEYS:
        item = (supplemental or {}).get(key)
        if item:
            scan_build_suite(key, item["report"], skip_reused=key.startswith("fair-"))
    return outliers


def _format_outliers_markdown(outliers):
    if not outliers:
        return ""
    parts = []
    for o in outliers:
        kind = "build" if o["metric"] == "build" else "run"
        reused = f"; reused in {', '.join(f'`{k}`' for k in o['reused_in'])}" if o["reused_in"] else ""
        parts.append(
            f"`{o['suite']}/{o['workload']}/{o['tool']}` {kind} peak {o['max_ms']:,.1f} ms "
            f"({o['n']}-run median {o['median_ms']:,.1f} ms, max/min ratio {o['ratio']:.1f}×{reused})"
        )
    return (
        "The following notable single-run spikes were observed in the raw records (no kernel or host tracing was performed to assign root cause, so no unproven attribution is made; "
        f"all medians retain every raw sample without outlier removal): {'; '.join(parts)}."
    )


def tool_options_table(fixed_tools, matmul_tools, supplemental=None):
    order = ("gordon", "gordon-scalar", "blood", "blood-dev", "rattle", "rattle-dev",
             "rust", "rust-debug", "rust-s", "rust-z", "rust-nostd")
    fair_specs, fair_evidence, fair_unsupported = _collect_fair_debug_evidence(supplemental)
    lines = ["| Configuration | Version | Actual Build Flags & Key Environment |", "| --- | --- | --- |"]
    for name in order:
        spec = fixed_tools[name]
        ev = _format_debug_evidence_note(fair_evidence.get(name))
        lines.append(f"| `{name}` | `{_short_version(spec)}` | `{command_flags(spec)}`{ev} |")
    for name, label in (("rust", "rust (matmul/edit-distance)"), ("rattle", "rattle (matmul/edit-distance)")):
        spec = matmul_tools[name]
        lines.append(f"| `{label}` | `{_short_version(spec)}` | `{command_flags(spec)}` |")
    if fair_specs or fair_unsupported:
        extra_order = (
            "gordon-debug", "gordon-debug-scalar", "blood-release-default",
            "blood-dev-symbols", "blood-release-symbols", "rattle-release-o3",
            "rust-dev-nodebug", "rust-dev-lines", "rust-release-lines",
        )
        seen = set(order)
        ordered_extra = [n for n in extra_order if n in fair_specs]
        ordered_extra.extend(sorted(n for n in fair_specs if n not in seen and n not in extra_order))
        for name in ordered_extra:
            spec = fair_specs[name]
            ev = _format_debug_evidence_note(fair_evidence.get(name))
            lines.append(f"| `{name}` *(supplemental)* | `{_short_version(spec)}` | `{command_flags(spec)}`{ev} |")
        for uk, uinfo in fair_unsupported.items():
            ref_spec = (fair_specs.get("rattle-dev") or fair_specs.get("rattle-release-o3")
                        or fixed_tools.get("rattle") or {})
            ver = _short_version(ref_spec) if ref_spec else "-"
            status = uinfo.get("status", "unsupported")
            reason = uinfo.get("reason", "")
            reason_note = f" ({reason})" if reason else ""
            lines.append(f"| `{uk}` *(supplemental)* | `{ver}` | `{status}`{reason_note} |")
    return "\n".join(lines)


def affinity_note(machine):
    total = machine["logical_cpus"]
    avail = machine["affinity"]
    if len(avail) < total:
        unit = "logical CPU" if len(avail) == 1 else "logical CPUs"
        return (f"The host exposes {total} online logical CPUs, and the 7 core suites ran with process affinity restricted to {len(avail)} {unit} "
                f"(affinity set `{avail}`), which can constrain parallel compilation in multi-threaded compilers and tools; "
                "process affinity, container `cpuset`, and effective cgroup `cpu.max` quota must be verified separately, and schedulable logical CPUs inside a VM/container are not equivalent to dedicated physical hardware cores.")
    return (f"The host exposes {total} online logical CPUs (all cores available, sampling process affinity set `{avail}`; schedulable logical CPUs are not equivalent to dedicated physical hardware cores, and effective quota is governed by cgroup `cpu.max`); "
            "available core count does not imply every compiler uses all threads (for example, Blood caps concurrency by physical/cgroup memory and `--lto full` is single-threaded during linking, while Gordon's compiler is single-threaded).")


def needed_summary(fixed_meta):
    first = next(iter(fixed_meta["workloads"].values()))["samples"]
    groups = {}
    for tool in ("gordon", "rattle", "rust-nostd", "blood", "rust", "rust-s", "rust-z"):
        deps = tuple(first[tool]["builds"][0]["needed"])
        groups.setdefault(deps, []).append(f"`{tool}`")
    parts = []
    for deps, names in groups.items():
        if not deps:
            label = " has no dynamic library dependencies" if len(names) == 1 else " have no dynamic library dependencies"
        else:
            verb = " depends on " if len(names) == 1 else " depend on "
            label = verb + ", ".join(f"`{d}`" for d in deps)
        parts.append(", ".join(names) + label)
    return "; ".join(parts)


def _render_formal_supplemental_overview(supplemental):
    """Build a standalone opening overview paragraph for formal (non-smoke) supplemental tracks."""
    formal = {k: v for k, v in (supplemental or {}).items() if not v["smoke"]}
    if not formal:
        return None
    parts = []
    if "scaling-8cpu" in formal:
        doc8 = formal["scaling-8cpu"]["report"]
        sub = []
        rel8 = _track_pass_summary(doc8, "gordon", ("blood", "rattle"))
        if rel8:
            sub.append(f"legacy heavy-opt **{rel8[0]}/{rel8[1]}**")
        dev8 = _track_pass_summary(doc8, "gordon", ("blood-dev", "rattle-dev"))
        if dev8:
            miss = f" (missed: {', '.join(dev8[2])})" if dev8[2] else ""
            sub.append(f"legacy dev (non-DWARF Gordon) **{dev8[0]}/{dev8[1]}**{miss}")
        if sub:
            parts.append(f"Full-core ({len(doc8['machine']['affinity'])}/{doc8['machine']['logical_cpus']} logical CPUs) pure `new-output` same-flags legacy track: {'; '.join(sub)}")

    fair_labels = (
        ("fair-scaling-1cpu", "1-CPU new-output"),
        ("fair-scaling-1cpu-overwrite", "1-CPU overwrite"),
        ("fair-scaling-8cpu", "8-CPU new-output"),
        ("fair-scaling-8cpu-overwrite", "8-CPU overwrite"),
    )
    loaded_fair = [(k, lbl) for k, lbl in fair_labels if k in formal]
    if loaded_fair:
        ga_pass = ga_total = 0
        ga_abl_pass = ga_abl_total = 0
        ga_tracks = 0
        ga_missed = []
        gb_parts = []
        gc_has_rattle_unsup = False
        gc_present = False
        for k, lbl in loaded_fair:
            doc = formal[k]["report"]
            ga = _track_pass_summary(doc, "gordon", ("blood-release-default", "rattle-release-o3"))
            if ga:
                ga_tracks += 1
                ga_pass += ga[0]
                ga_total += ga[1]
                if ga[2]:
                    ga_missed.append(f"{lbl} ({', '.join(ga[2])})")
            ga_s = _track_pass_summary(doc, "gordon-scalar", ("blood-release-default", "rattle-release-o3"))
            if ga_s:
                ga_abl_pass += ga_s[0]
                ga_abl_total += ga_s[1]
            gb = _track_pass_summary(doc, "gordon", ("blood-dev", "rattle-dev"))
            if gb:
                gb_s = _track_pass_summary(doc, "gordon-scalar", ("blood-dev", "rattle-dev"))
                miss = f"missed: {', '.join(gb[2])}" if gb[2] else ""
                abl = f"`--scalar` whole-group ablation {gb_s[0]}/{gb_s[1]}" if gb_s else ""
                extra = "; ".join(x for x in (miss, abl) if x)
                extra_txt = f" ({extra})" if extra else ""
                gb_parts.append(f"{lbl} **{gb[0]}/{gb[1]}**{extra_txt}")
            if "gordon-debug" in doc.get("tools", {}):
                gc_present = True
                if (doc.get("unsupported") or {}).get("rattle-debug", {}).get("status") == "unsupported":
                    gc_has_rattle_unsup = True
        fair_clauses = []
        if ga_total:
            abl_txt = f", `--scalar` whole-group ablation **{ga_abl_pass}/{ga_abl_total}**" if ga_abl_total else ""
            miss_txt = f" (missed: {'; '.join(ga_missed)})" if ga_missed else ""
            track_word = "track" if ga_tracks == 1 else "tracks"
            fair_clauses.append(f"common default release (Group A, Blood default `--release` and Rattle `-O3`, across {ga_tracks} archived {track_word}; Rust shown separately as reference) at **{ga_pass}/{ga_total}**{miss_txt}{abl_txt}")
        if gb_parts:
            fair_clauses.append(f"non-DWARF dev (Group B, against `blood-dev` and `rattle-dev`; Rust shown separately as reference) at {', '.join(gb_parts)}")
        if gc_present:
            if gc_has_rattle_unsup:
                fair_clauses.append("real DWARF debug (Group C, `gordon build -g`) cannot be scored on the dual-target 10× rate because Rattle lacks DWARF support, and `gordon -g` emits only DWARF 4 line tables and function names rather than full DWARF as in `blood --symbols` / `rust-debug`")
            else:
                fair_clauses.append("real DWARF debug (Group C, `gordon build -g`) emits only DWARF 4 line tables and function names rather than full DWARF")
        if fair_clauses:
            parts.append(
                f"Single-file homogeneous-function `scale.py` fair supplemental comparisons (strictly separated from the 7 core suites, with `new-output` and `overwrite` never mixed): {'; '.join(fair_clauses)}. "
                "This comparison measures only single-file homogeneous functions and excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`, so it must not be extrapolated to multi-file projects; "
                "`--scalar` is a whole-group ablation disabling multiple optional passes (including `reroll`) and its timing or size deltas cannot be attributed solely to `reroll`"
            )
    if not parts:
        return None
    return "Standalone summary of archived same-version supplemental build tracks (not mixed into the 7 core suites' pass rates): " + ". ".join(parts) + "."


def _render_supplemental_markdown(supplemental, scale_single, scale_meta=None):
    if not supplemental:
        return []
    any_smoke = any(item["smoke"] for item in supplemental.values())
    blocks = ["## Supplemental Build Comparisons (Full-Core and Fair Groups, `new-output` and `overwrite` on Separate Tracks, Not Mixed with the 7 Core Suites)"]
    if any_smoke:
        blocks.append(
            "> **[SMOKE PREVIEW ONLY — NOT FOR OFFICIAL CONCLUSIONS]**: The section below includes smoke samples loaded via `--allow-smoke-supplemental` solely to verify report generation and archive structure, not official benchmark measurements."
        )
    blocks.append(
        "All supplemental datasets below pass strict same-version `bin/gordon` / `bin/gordonc` and comparator toolchain digest verification and are reported separately: **they do not replace the official single-CPU `scaling.json`, nor are pass rates mixed across groups**. "
        "Blood's actual default `--release` (without `--lto full`) and the legacy heavy-optimization group (`--lto full`) stay on separate tracks, and **`new-output` (creating a fresh output file at a canonical path) and `overwrite` (overwriting an existing output file) are strictly separated and never mixed**. "
        "Process affinity (`affinity`), container CPU set (`cpuset`), and effective cgroup `cpu.max` quota must also be distinguished separately: schedulable logical CPUs in a VM/container are not equivalent to dedicated physical hardware cores, "
        "and available CPU count does not mean every tool runs at full thread saturation (Blood caps concurrency by physical/cgroup memory by default, and Gordon's compiler is single-threaded)."
    )

    if "scaling-8cpu" in supplemental:
        item = supplemental["scaling-8cpu"]
        doc, meta = item["report"], item["meta"]
        m = doc["machine"]
        sizes = [str(s) for s in doc["protocol"]["workload_order"]]
        tools = list(doc["tools"])
        cg = (meta or {}).get("cgroup_before") or {}
        quota = cg.get("effective_quota_cpus", "no metadata file")
        cpuset = cg.get("cpuset_effective", "no metadata file")
        hv = cg.get("hypervisor", "unknown")
        tag = " (SMOKE)" if item["smoke"] else ""
        s8_reuse = _track_reuse_info(doc, meta)
        s8_origin_note = "all newly measured with zero reuse, " if s8_reuse["reused_rows"] == 0 else ""
        blocks.append(f"### Same-Host Full-Core ({len(m['affinity'])}/{m['logical_cpus']} Logical CPUs) Legacy Heavy-Opt / Legacy Dev Comparison · Pure `new-output`{tag}")
        blocks.append(
            f"Uses the original `bench/scale.py` flags (pure `new-output`, {s8_origin_note}{doc['protocol']['builds']} builds per scale into fresh empty directories, strictly separated from `overwrite`; "
            f"process affinity `{m['affinity']}`, container `cpuset={cpuset}`, effective `cpu.max` quota `{quota}`, virtualization `{hv}`; "
            "schedulable logical CPUs are not equivalent to dedicated physical hardware cores). Shown alongside the official single-CPU `scaling.json` without mixing."
        )
        rows = ["| Scale | Tool | 1 CPU (ms) | Full-Core (ms) | Ratio vs. Track `gordon` |",
                "| --- | --- | ---: | ---: | ---: |"]
        for s in sizes:
            samples = doc["workloads"][s]["samples"]
            g_ns = samples["gordon"]["median_build_ns"] if "gordon" in samples else None
            for t in tools:
                cur_ns = samples[t]["median_build_ns"]
                ref_ns = scale_single.get(s, {}).get(t, {}).get("build_ns")
                ref_cell = f"{ref_ns / 1e6:,.3f}" if ref_ns else "-"
                rat_cell = "-" if (t == "gordon" or not g_ns) else ratio(cur_ns, g_ns)
                rows.append(f"| {int(s):,} functions | `{t}` | {ref_cell} | {cur_ns / 1e6:,.3f} | {rat_cell} |")
        stat_parts = []
        rel8 = _track_pass_summary(doc, "gordon", ("blood", "rattle"))
        if rel8:
            miss = f" (missed: {', '.join(rel8[2])})" if rel8[2] else ""
            stat_parts.append(f"legacy heavy-opt release **{rel8[0]}/{rel8[1]}**{miss}")
        dev8 = _track_pass_summary(doc, "gordon", ("blood-dev", "rattle-dev"))
        if dev8:
            miss = f" (missed: {', '.join(dev8[2])})" if dev8[2] else ""
            stat_parts.append(f"legacy dev (non-DWARF Gordon) **{dev8[0]}/{dev8[1]}**{miss}")
        if stat_parts:
            rows.append("")
            rows.append(f"- Track-standalone pass count (≥ 10× faster than both Blood and Rattle; Rust shown as reference only, not mixed with the 1-CPU 7-suite results): {'; '.join(stat_parts)}.")
        blocks.append("\n".join(rows))

    fair_order = (
        ("fair-scaling-1cpu", "1 CPU Available · `new-output` (Creating a Non-Existent Output File)"),
        ("fair-scaling-8cpu", "8 CPUs Available · `new-output` (Creating a Non-Existent Output File)"),
        ("fair-scaling-1cpu-overwrite", "1 CPU Available · `overwrite` (Overwriting an Existing Output File)"),
        ("fair-scaling-8cpu-overwrite", "8 CPUs Available · `overwrite` (Overwriting an Existing Output File)"),
    )
    for key, track_label in fair_order:
        if key not in supplemental:
            continue
        item = supplemental[key]
        doc, meta = item["report"], item["meta"]
        m = doc["machine"]
        sizes = [str(s) for s in doc["protocol"]["workload_order"]]
        tools = list(doc["tools"])
        cg = (meta or {}).get("cgroup_before") or {}
        quota = cg.get("effective_quota_cpus", "no metadata file")
        cpuset = cg.get("cpuset_effective", "no metadata file")
        hv = cg.get("hypervisor", "unknown")
        out_mode = item["output_mode"]
        cc_bytes = _matching_gordonc_bytes(doc, meta)
        over_budget_gd = (
            [
                f"{int(s):,} functions (`main.gd`={doc['workloads'][s]['files']['main.gd']['bytes']:,} B + `gordonc`={cc_bytes:,} B > 16 MiB)"
                for s in sizes
                if doc["workloads"][s]["files"].get("main.gd", {}).get("bytes", 0) + cc_bytes > LAUNCHER_SNAPSHOT_BUDGET_BYTES
            ]
            if cc_bytes is not None else []
        )
        large_note = f" Scales in this track whose combined compiler-plus-source input exceeds the 16 MiB cap: {', '.join(over_budget_gd)}." if over_budget_gd else ""
        budget_note = _format_input_budget_note(doc, scale_meta, cc_bytes)
        reuse = _track_reuse_info(doc, meta)
        other_mode = "overwrite" if out_mode == "new-output" else "new-output"
        if reuse["reused_rows"] == 0:
            ow_extra = ", without reusing prior timings from the `new-output` track" if out_mode == "overwrite" else ""
            reuse_note = (
                f"This track is a standalone `{out_mode}` track (strictly separated from `{other_mode}`); "
                f"all {len(tools)} configurations ({reuse['total_rows']}/{reuse['total_rows']} rows) are newly measured with zero reuse "
                f"and interleaved by round within this track{ow_extra}; pass rates are not mixed across groups."
            )
        else:
            src_txt = ", ".join(f"`{s}`" for s in reuse["sources"]) if reuse["sources"] else "existing matching-flag records"
            if reuse["measured_rows"] == 0:
                multi_win = " (reused rows from distinct sources come from separate timing windows and were not interleaved in the same rounds)" if len(reuse["sources"]) > 1 else " (not re-collected in this track)"
                reuse_note = (
                    f"This track is a standalone `{out_mode}` track (strictly separated from `{other_mode}`); "
                    f"by raw per-row `origin`, all {reuse['reused_rows']}/{reuse['total_rows']} rows "
                    f"(marked `*(reused)*` in the tables) are reused from {src_txt}{multi_win}; pass rates are not mixed across groups."
                )
            else:
                if not reuse["mixed_tools"]:
                    count_txt = (
                        f"{len(reuse['reused_tools'])} matching-flag configurations ({reuse['reused_rows']}/{reuse['total_rows']} rows, "
                        f"marked `*(reused)*` in the tables) are reused from {src_txt}, while the remaining {len(reuse['measured_tools'])} configurations "
                        f"({reuse['measured_rows']}/{reuse['total_rows']} rows) are newly measured in this track"
                    )
                else:
                    involved = len(reuse["reused_tools"]) + len(reuse["mixed_tools"])
                    cfg_word = "configuration" if involved == 1 else "configurations"
                    count_txt = (
                        f"{reuse['reused_rows']}/{reuse['total_rows']} rows (spanning {involved} {cfg_word}, "
                        f"marked `*(reused)*` in the tables) are reused from {src_txt}, while the remaining {reuse['measured_rows']}/{reuse['total_rows']} rows are newly measured in this track"
                    )
                reuse_note = (
                    f"This track is a standalone `{out_mode}` track (strictly separated from `{other_mode}`); "
                    f"by raw per-row `origin`, {count_txt} (only newly measured configurations are interleaved by round within this track). "
                    "Reused prior timings and newly measured configurations belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians from different windows; pass rates are not mixed across groups."
                )
        tag = " (SMOKE)" if item["smoke"] else ""
        blocks.append(f"### Fair Supplemental Comparison: {track_label}{tag}")
        blocks.append(
            f"Output mode `{out_mode}`; process affinity `{m['affinity']}` / online logical CPUs `{m['logical_cpus']}` / container `cpuset={cpuset}` / effective `cpu.max` quota `{quota}` / virtualization `{hv}`. "
            "All Gordon configurations are built via the real `bin/gordon build` launcher (including real `bin/gordon build -g`), with user-source DWARF verified via `readelf --debug-dump=decodedline` before stripping. "
            f"{reuse_note} "
            f"{_launcher_boundary_note(budget_note, concise=True)} "
            f"`new-output` and `overwrite` must stay on separate tracks; this single-file homogeneous comparison excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`, so single-file release or `-g` pass counts must not be extrapolated to real multi-file projects, other platforms, or over-budget large inputs.{large_note}"
        )
        for g_key, g_title, g_tools, base_t, abl_t, goal_tools, ref_tools, unsup_keys in FAIR_GROUPS:
            present = [t for t in g_tools if t in tools]
            if not present:
                continue
            has_base = base_t in present
            has_abl = abl_t in present
            ref_set = set(ref_tools)
            goal_set = set(goal_tools)

            def col_head(t):
                if g_key == "group_c":
                    if t.startswith("blood-"):
                        return f"`{t}` (ms, full DWARF)"
                    if t.endswith("-lines"):
                        return f"`{t}` (ms, line-tables ref)"
                    if t == "rust-debug":
                        return f"`{t}` (ms, full DWARF ref)"
                elif t in ref_set:
                    return f"`{t}` (ms, ref)"
                return f"`{t}` (ms)"

            header = "| Scale | " + " | ".join(col_head(t) for t in present)
            if has_base:
                header += f" | vs. `{base_t}`"
            if has_abl:
                header += f" | vs. `{abl_t}` (whole-group ablation)"
            header += " |"
            sep = "| --- |" + " ---: |" * len(present) + (" --- |" if has_base else "") + (" --- |" if has_abl else "")
            lines = [f"**{g_title}**", ""]
            if g_key == "group_c":
                lines.extend([
                    "Debug-level disparity: `gordon -g` emits only DWARF 4 line tables + CU/function names + `.symtab` (no local variable types, locations, or `.debug_loc`); "
                    "`blood-dev-symbols`, `blood-release-symbols`, and `rust-debug` (`-C debuginfo=2`) emit full DWARF (including `.debug_loc`, etc.); "
                    "`rust-dev-lines` / `rust-release-lines` (`-C debuginfo=line-tables-only`) are closest in debug-info granularity to `gordon -g`. Measured ELF debug sections for each configuration are listed in the configuration table at the end of this report.",
                    "",
                ])
            lines.extend([header, sep])
            for s in sizes:
                samples = doc["workloads"][s]["samples"]
                b_ns = samples[base_t]["median_build_ns"] if has_base else None
                a_ns = samples[abl_t]["median_build_ns"] if has_abl else None
                cells = [
                    f"{samples[t]['median_build_ns'] / 1e6:,.3f}"
                    + (" *(reused)*" if samples[t].get("origin") == "reused" else "")
                    for t in present
                ]

                def format_ratios(denom_ns, skip_tools):
                    if not denom_ns:
                        return "-"
                    if g_key == "group_c":
                        abl_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                    for t in present if t == abl_t and t not in skip_tools]
                        blood_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                      for t in present if t.startswith("blood-") and t not in skip_tools]
                        rust_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                     for t in present if t.startswith("rust") and t not in skip_tools]
                        segs = []
                        if abl_part:
                            segs.append("; ".join(abl_part))
                        if blood_part:
                            segs.append("Single-comparator Blood (full DWARF): " + "; ".join(blood_part))
                        if rust_part:
                            segs.append("Reference Rust: " + "; ".join(rust_part))
                        return " · ".join(segs) or "-"
                    abl_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                for t in present if t == abl_t and t not in skip_tools]
                    dual_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                 for t in present if t in goal_set and t not in skip_tools]
                    ref_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                for t in present if t in ref_set and t not in skip_tools]
                    segs = []
                    if abl_part:
                        segs.append("; ".join(abl_part))
                    if dual_part:
                        segs.append("Dual target: " + "; ".join(dual_part))
                    if ref_part:
                        segs.append("Reference: " + "; ".join(ref_part))
                    return " · ".join(segs) or "-"

                row = f"| {int(s):,} functions | " + " | ".join(cells)
                if has_base:
                    row += f" | {format_ratios(b_ns, {base_t})}"
                if has_abl:
                    row += f" | {format_ratios(a_ns, {base_t, abl_t})}"
                lines.append(row + " |")
            if goal_tools:
                summary = _track_pass_summary(doc, base_t, goal_tools)
                if summary:
                    p_cnt, p_tot, p_missed = summary
                    miss_txt = f"; missed: {', '.join(p_missed)}" if p_missed else ""
                    abl_summary = _track_pass_summary(doc, abl_t, goal_tools) if has_abl else None
                    if abl_summary:
                        abl_miss = f", missed: {', '.join(abl_summary[2])}" if abl_summary[2] else ""
                        abl_txt = f" (`--scalar` whole-group ablation: **{abl_summary[0]}/{abl_summary[1]}**{abl_miss}; disables multiple optional passes, so deltas cannot be attributed solely to `reroll`)"
                    else:
                        abl_txt = ""
                    ref_note = f"; {', '.join(f'`{t}`' for t in ref_tools if t in present)} shown as reference only and excluded from the dual-target pass rate" if any(t in present for t in ref_tools) else ""
                    if g_key == "group_b" and "rust-dev-nodebug" in present:
                        ref_note += " (`rust-dev-nodebug` includes prebuilt stdlib debug sections only, with no user `main.rs` DWARF)"
                    lines.append("")
                    lines.append(
                        f"- Track {'Group A' if g_key == 'group_a' else 'Group B'} dual-target pass count "
                        f"(≥ 10× faster than both `{'` and `'.join(goal_tools)}`): "
                        f"**{p_cnt}/{p_tot}**{miss_txt}{abl_txt}{ref_note}."
                    )
            for uk in unsup_keys:
                uinfo = (doc.get("unsupported") or {}).get(uk)
                if uinfo:
                    lines.append("")
                    lines.append(
                        f"- Unsupported configuration preserved: `{uk}` = `{uinfo['status']}` ({uinfo['reason']}) "
                        "— therefore this group cannot compute a dual-target 10× pass rate against both Blood and Rattle, and unsupported entries must never be counted as passing."
                    )
            grp_reuse = _track_reuse_info(doc, meta, present)
            if grp_reuse["reused_rows"] > 0:
                g_src_txt = ", ".join(f"`{x}`" for x in grp_reuse["sources"]) if grp_reuse["sources"] else "existing matching-flag records"
                r_items = [f"`{t}`" for t in grp_reuse["reused_tools"]] + [f"`{t}` (subset of scales)" for t in grp_reuse["mixed_tools"]]
                lines.append("")
                if grp_reuse["measured_rows"] > 0:
                    m_items = [f"`{t}`" for t in grp_reuse["measured_tools"]] + [f"`{t}` (remaining scales)" for t in grp_reuse["mixed_tools"]]
                    m_verb = "is" if len(m_items) == 1 else "are"
                    lines.append(
                        f"- Group reuse and timing-window note: entries marked `*(reused)*` ({', '.join(r_items)}) are reused from {g_src_txt}, "
                        f"while {', '.join(m_items)} {m_verb} newly measured in this track; reused prior timings and newly measured runs belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows."
                    )
                else:
                    multi_win = (
                        "; reused records from distinct sources belong to separate timing windows and were not interleaved in the same rounds, so cross-window ratios compare medians across windows"
                        if len(grp_reuse["sources"]) > 1 else " (not re-collected in this track)"
                    )
                    lines.append(
                        f"- Group reuse and timing-window note: all displayed configurations in this group ({', '.join(r_items)}) are reused from {g_src_txt}{multi_win}."
                    )
            blocks.append("\n".join(lines))
    return blocks


def render_markdown(datasets, supplemental=None):
    ((fixed_meta, fixed), (streams_meta, streams), (scale_meta, scale_data),
     (matmul_meta, kernels), (texts, distance), (find_meta, search),
     (builds, backends)) = datasets
    programs = fixed | streams
    all_rows = programs | scale_data
    dev_rows = fixed | scale_data
    machine, tools = fixed_meta["machine"], fixed_meta["tools"]
    p, s, c, kernel, edit_protocol = (doc["protocol"] for doc, _ in datasets[:5])
    targets = ("blood", "rattle")
    runtime = passed(programs, targets, "run_ns")
    runtime_missed = missed_names(programs, targets, "run_ns")
    compile_count = passed(all_rows, targets, "build_ns")
    dev_count = passed(dev_rows, DEV[:2], "build_ns")
    dev_missed = missed_names(dev_rows, DEV[:2], "build_ns")
    sizes = passed(programs, ("rust",), "stripped_bytes")
    small = passed(fixed, ("rust-s", "rust-z"), "stripped_bytes")
    nostd = passed(fixed, ("rust-nostd",), "stripped_bytes")
    mm_pass = passed(kernels, targets, "kernel_ns")
    ed_pass = passed(distance, targets, "edit_ns")
    find_pass = passed(search, targets, "find_ns")
    scalar = ("gordon", "gordon-scalar")

    restricted = len(machine["affinity"]) < machine["logical_cpus"]
    affinity_clause = (
        f"These 7 core suites ran with affinity restricted to {len(machine['affinity'])}/{machine['logical_cpus']} logical CPUs, "
        "which can constrain parallelism in multi-threaded comparator compilers (even with all cores available, not every tool saturates all threads)."
        if restricted else
        f"These 7 core suites ran with full-core availability ({len(machine['affinity'])}/{machine['logical_cpus']} logical CPUs); "
        "available CPUs do not imply every tool uses all threads."
    )
    runtime_missed_clause = (
        f"below the 10× threshold: {', '.join(runtime_missed)}"
        if runtime_missed else "all 6 met the 10× threshold"
    )
    runtime_missed_sentence = (
        f"The {len(runtime_missed)} workloads below the 10× threshold: {', '.join(runtime_missed)}."
        if runtime_missed else "All 6 workloads met the 10× threshold."
    )

    scan_work = fixed_meta["workloads"]["scan"]
    scan_n = int(scan_work["arg"])
    scan_rem = scan_n % 32768
    scan_runs = scan_work["samples"]["gordon"]["run_ns"]
    scan_min_ms, scan_max_ms = min(scan_runs) / 1e6, max(scan_runs) / 1e6
    scan_spread = max(scan_runs) / min(scan_runs)
    scan_zero_ms = scan_work["samples"]["gordon"]["median_zero_ns"] / 1e6
    scan_rattle_ratio = ratio(fixed["scan"]["rattle"]["run_ns"], fixed["scan"]["gordon"]["run_ns"])

    largest_scale = max(scale_data, key=int)
    sc_g = scale_data[largest_scale]["gordon"]
    sc_s = scale_data[largest_scale]["gordon-scalar"]
    sc_r = scale_data[largest_scale]["rust"]
    sc_rdev = scale_data[largest_scale]["rattle-dev"]
    dev_affinity_note = (
        f"Note: these runs were pinned to {len(machine['affinity'])}/{machine['logical_cpus']} logical CPUs "
        f"(`{machine['affinity']}`), constraining build parallelism in multi-threaded compilers (Blood, Rattle, Rust), "
        f"whereas Gordon's compiler is single-threaded; the timings above (including {ratio(sc_rdev['build_ns'], sc_g['build_ns'])} vs. `rattle-dev` on {NAMES[largest_scale]}) "
        "reflect only this affinity restriction and cannot be equated directly with unrestricted multi-core build speed ratios."
        if restricted else
        "Note: full-core availability does not imply every tool uses all threads (Blood caps concurrency by physical/cgroup memory by default, and Gordon's compiler is single-threaded)."
    )
    dev_missed_note = f" Missed: {', '.join(dev_missed)}." if dev_missed else ""

    nostd_items = sorted((fixed[k]["rust-nostd"]["stripped_bytes"], NAMES[k]) for k in fixed)
    nostd_ratios = [fixed[k]["rust-nostd"]["stripped_bytes"] / fixed[k]["gordon"]["stripped_bytes"] for k in fixed]
    nostd_detail = ", ".join(f"{label} {size:,}" for size, label in nostd_items)
    rust_all_ratios = [(programs[k]["rust"]["stripped_bytes"] / programs[k]["gordon"]["stripped_bytes"], NAMES[k]) for k in programs]
    min_all_r, min_all_name = min(rust_all_ratios)
    max_all_r, _ = max(rust_all_ratios)
    rust_fixed_ratios = [(fixed[k]["rust"]["stripped_bytes"] / fixed[k]["gordon"]["stripped_bytes"], NAMES[k]) for k in fixed]
    min_fixed_r, min_fixed_name = min(rust_fixed_ratios)
    small_ratios = [
        min(fixed[k]["rust-s"]["stripped_bytes"], fixed[k]["rust-z"]["stripped_bytes"]) / fixed[k]["gordon"]["stripped_bytes"]
        for k in fixed
    ]

    mm_blood_cpu = matmul_meta["tools"]["blood"].get("environment", {}).get("BLOOD_CPU", "unspecified")
    mm_rust_cpu = flag_value(matmul_meta["tools"]["rust"], "target-cpu=") or "default"
    mm_rust_overflow = has_flag(matmul_meta["tools"]["rust"], "overflow-checks=yes")
    mm_overflow_text = "explicitly enabled `-C overflow-checks=yes`" if mm_rust_overflow else "used default overflow settings"
    mm_opt_g = kernels["optimized"]["gordon"]["kernel_ns"]
    mm_opt_ratios = ", ".join(
        f"`{t}` {ratio(kernels['optimized'][t]['kernel_ns'], mm_opt_g)}"
        for t in ("blood", "rattle", "rust")
    )

    ed_rust_overflow = has_flag(texts["tools"]["rust"], "overflow-checks=yes")
    ed_overflow_text = "explicitly enabled `-C overflow-checks=yes`" if ed_rust_overflow else "used default overflow settings"
    ed_slower = slower_entries(distance, ("blood", "rattle", "rust"), "edit_ns")
    ed_slower_text = f" Variants where Gordon was slower than comparators: {'; '.join(ed_slower)}." if ed_slower else ""
    edit_strip3 = detect_edit_strip3(texts)
    edit_opt_sentence = (
        "Gordon's bit-parallel variant uses a 3-strip (3×64-row) unrolled Myers/Hyyrö implementation per upstream `SPEC.md`, "
        "differing from the single-strip loop in upstream Blood, Rattle, and Rust sources; mask construction is included in the timed kernel."
        if edit_strip3 else
        "All bit-parallel variants use the 64-bit Myers/Hyyrö block algorithm, and mask construction is included in the timed kernel."
    )

    find_blood_cpu = find_meta["tools"]["blood"].get("environment", {}).get("BLOOD_CPU", "unspecified")
    find_rust_cpu = flag_value(find_meta["tools"]["rust"], "target-cpu=") or "default"
    find_missed = missed_names(search, targets, "find_ns")
    find_missed_text = f" Below the 10× threshold: {', '.join(find_missed)}." if find_missed else " All three inputs met the 10× threshold."
    find_adaptive = detect_find_adaptive(find_meta)
    find_strategy_desc = (
        "with adaptive probe re-selection and mismatch-prefix skipping, dispatching to wide AVX-512 filtering at runtime when supported"
        if find_adaptive else
        "selecting a second filter byte from the sample, dispatching to wide AVX-512 filtering at runtime when supported"
    )

    supp_overview = _render_formal_supplemental_overview(supplemental)
    outliers = _collect_outliers(datasets, supplemental)
    outlier_note = _format_outliers_markdown(outliers)

    supp_data_count = len(supplemental or {})
    supp_meta_count = sum(1 for item in (supplemental or {}).values() if item.get("meta") is not None)
    total_files_count = len(datasets) + supp_data_count + supp_meta_count
    supp_note = (
        f" This report also includes {supp_data_count} same-version-verified supplemental build comparison datasets"
        + (f" and {supp_meta_count} metadata files ({total_files_count} records total including the 7 core suites, " if supp_meta_count else " (")
        + "presented in a standalone section below and not mixed with the 7 core suites)."
        if supplemental else
        " This working tree currently contains only the 7 official core suites, with no supplemental full-core, default-release, or DWARF-debug build JSONs attached."
    )

    supp_links = []
    for key in SUPPLEMENTAL_KEYS:
        item = (supplemental or {}).get(key)
        if not item:
            continue
        title = SUPPLEMENTAL_SPECS[key][0]
        p_data = Path(item["path"])
        try:
            rel_data = "../" + p_data.resolve().relative_to(ROOT).as_posix()
        except ValueError:
            rel_data = p_data.name
        p_meta = p_data.with_name(f"{key}-meta.json")
        meta_clause = ""
        if item.get("meta") is not None and p_meta.is_file():
            try:
                rel_meta = "../" + p_meta.resolve().relative_to(ROOT).as_posix()
            except ValueError:
                rel_meta = p_meta.name
            meta_clause = f" and [metadata]({rel_meta})"
        supp_links.append(
            f"- [{title} (`{key}.json`)]({rel_data}){meta_clause}: "
            f"`{item['output_mode']}`, {item['report']['protocol']['builds']} builds per scale, affinity `{item['report']['machine']['affinity']}`."
        )

    size_fixed_note = (
        f"The table below lists only the {len(fixed)} fixed workloads that also measured `rust-s`, `rust-z`, and `rust-nostd` (excluding external file count), "
        f"so the lowest standard Rust ratio shown in this table is {min_fixed_name} at {min_fixed_r:.2f}×, whereas across all {len(programs)} workloads above the lowest is {min_all_name} at {min_all_r:.2f}×."
        if min_all_name != min_fixed_name else
        f"The table below lists the {len(fixed)} fixed workloads that also measured `rust-s`, `rust-z`, and `rust-nostd` (excluding external file count)."
    )

    docs = [
        "# Gordon 0.1 Benchmark Report",
        f"All 7 core suites below were collected **natively on Linux x86-64** and do not substitute for real hardware testing on other target platforms (see the [platform matrix](targets.md) for cross-target native execution vs. emulation boundaries). "
        f"Across the 6 end-to-end runtime workloads, **{runtime}/{len(programs)}** ran at least 10× faster than both Blood and Rattle release builds "
        f"({runtime_missed_clause}); the three standalone extended runtime suites scored **{mm_pass}/{len(kernels)}** on matrix multiplication "
        f"(with overflow-check and ISA differences in the first two variants), **{ed_pass}/{len(distance)}** on edit distance, and **{find_pass}/{len(search)}** on substring search. "
        "Build times must be read by exact flag profile rather than generalized as generic release/dev wins: "
        f"the legacy heavy-optimization release profile (Blood forced `--lto full`, Rattle `--whole-program`, Rust `-O3` without LTO) passed **{compile_count}/{len(all_rows)}**; "
        f"the legacy dev comparison (default non-DWARF Gordon against comparator dev builds, with `--scalar` used only as a whole-group ablation) passed **{dev_count}/{len(dev_rows)}** (file count not measured in dev). "
        f"{affinity_clause} "
        f"Stripped ELF size stayed at or below 1/10 of standard Rust release binaries on **{sizes}/{len(programs)}** workloads (ratios {min_all_r:.2f}×–{max_all_r:.2f}×; lowest: {min_all_name} at {min_all_r:.2f}×); "
        f"on the 5 fixed workloads, Gordon met 1/10 of the smaller of Rust `s`/`z` on **{small}/{len(fixed)}** ({min(small_ratios):.2f}×–{max(small_ratios):.2f}×) and met 1/10 of direct-syscall Rust `no_std` on **{nostd}/{len(fixed)}** ({min(nostd_ratios):.2f}×–{max(nostd_ratios):.2f}×). "
        "These numbers describe only the stated inputs, tool versions, flags, and machine; they do not imply general speedups for arbitrary programs.",
        *([supp_overview] if supp_overview else []),
        "Ratios are comparator median divided by Gordon median. Values above 1 mean Gordon was faster or smaller. "
        "All threshold checks use unrounded medians. Every workload is listed individually rather than averaging over misses.",
        "## Runtime",
        "Full-process wall-clock time in milliseconds, including process startup, I/O, and allocation. "
        "CLI echo primarily reflects startup overhead. File count reads a 16 MiB non-periodic synthetic input with the OS page cache warm.",
        table(programs, PRIMARY, "run_ns"),
        "The first column below shows Gordon's median time in milliseconds; the remaining columns show runtime speedup ratios.",
        table(programs, PRIMARY, "run_ns", ratios=True),
        f"{runtime_missed_sentence} The {p['runs']} runs of Periodic scan spanned "
        f"{scan_min_ms:.3f}–{scan_max_ms:.3f} ms (max/min ratio {scan_spread:.2f}×; zero-argument baseline median {scan_zero_ms:.3f} ms), "
        f"giving {scan_rattle_ratio} over Rattle under both sub-millisecond scheduling variance and the closed-form periodic optimization (see below).",
        "## Source to Executable",
        "Measured in milliseconds. Both the 7 official suites and the legacy 8-CPU track are pure `new-output`: each build writes a **fresh output file** from source in a clean empty directory (not an incremental rebuild and not a warm overwrite of an existing binary). "
        "Timing covers the launcher/wrapper and linking, while excluding preinstalled standard libraries, Rattle proofs (`--unproved`), downloads, stripping, and output verification. "
        f"{_launcher_boundary_note()} "
        "This single-file comparison excludes dependency resolution and the CPython project cold-start cost of `gordon build --locked`. Supplemental comparisons must keep `new-output` and `overwrite` on separate tracks, and single-file timings or pass counts must not be extrapolated to multi-file projects or over-budget large inputs.",
        "### Legacy Heavy-Optimization Release Comparison (Blood full LTO / Rattle whole-program / Rust -O3 without LTO)",
        "This table retains the original 7-suite flags: `blood` forces `--release --opt 3 --lto full` (substantially slower than Blood's actual default `--release`), "
        "`rattle` uses `--unproved -O3 --whole-program --no-fallback`, and `rust` uses `-C opt-level=3 -C strip=symbols` (no LTO); "
        "`gordon` uses its default non-DWARF build, which triggers `reroll` folding on the single-file homogeneous `scale.py` trees. Do not read this table as a comparison of each tool's default release flags.",
        table(all_rows, PRIMARY, "build_ns"),
        "The first column below shows Gordon's build time in milliseconds; the remaining columns show speedup ratios under the legacy heavy-optimization release profile above.",
        table(all_rows, PRIMARY, "build_ns", ratios=True),
        "### Legacy Dev Comparison (Default Non-DWARF Gordon vs. Comparator Dev Builds)",
        f"Gordon has no separate dev profile; `gordon` below is still its default build (no DWARF debug info, with `reroll`), "
        f"compared against `blood-dev` (`.symtab` only, no user DWARF), `rattle-dev` (`.symtab` only, no user DWARF), and `rust-debug` (`-C opt-level=0 -C debuginfo=2`, full DWARF). "
        f"Under this run's affinity cap, this asymmetric legacy comparison was at least 10× faster than both `blood-dev` and `rattle-dev` on **{dev_count}/{len(dev_rows)}** workloads.{dev_missed_note} "
        "File count was not measured in dev mode. All values are in milliseconds. Debug builds via `gordon build -g` are excluded from the 7 core suites and reported in the fair supplemental tracks below.",
        table(dev_rows, ("gordon", *DEV), "build_ns"),
        " ".join(part for part in (
            dev_affinity_note,
            f"`gordon-scalar` serves solely as an ablation reference with optional passes (including `reroll`) disabled (still without DWARF); it is not a dev profile, and because it is a whole-group ablation, total timing or size differences from the default build cannot be attributed solely to `reroll`. "
            f"On {NAMES[largest_scale]} (a single-file tree of identical single-argument integer functions), `gordon-scalar` built in "
            f"{sc_s['build_ns'] / 1e6:,.3f} ms and produced {sc_s['stripped_bytes']:,} bytes "
            f"(compared with {sc_g['stripped_bytes']:,} bytes for default Gordon with `reroll` and {sc_r['stripped_bytes']:,} bytes for Rust release: "
            f"{ratio(sc_r['stripped_bytes'], sc_g['stripped_bytes'])} vs. Rust for default Gordon, "
            f"only {ratio(sc_r['stripped_bytes'], sc_s['stripped_bytes'])} vs. Rust for `gordon-scalar` whole-group ablation, "
            f"and {ratio(sc_rdev['build_ns'], sc_s['build_ns'])} vs. `rattle-dev` build time for `gordon-scalar`).",
        ) if part),
        "## Executable Size",
        "Stripped ELF file size in bytes. Gordon emits standalone sectionless ELFs directly. "
        f"Shared library sizes are excluded; on the fixed workloads, {needed_summary(fixed_meta)}.",
        table(programs, PRIMARY, "stripped_bytes"),
        f"Across all {len(programs)} end-to-end workloads, standard dynamically linked Rust release binaries are at least 10× larger than Gordon on **{sizes}/{len(programs)}** "
        f"(ratios {min_all_r:.2f}×–{max_all_r:.2f}×; lowest: {min_all_name} at {min_all_r:.2f}×). "
        f"{size_fixed_note} "
        f"On the 5 fixed workloads, Gordon is at most 1/10 the size of the smaller of Rust's `s` and `z` size-optimized builds on **{small}/{len(fixed)}** "
        f"({min(small_ratios):.2f}×–{max(small_ratios):.2f}×). "
        f"Against direct-Linux-syscall Rust `no_std` (also with no dynamic dependencies), **{nostd}/{len(fixed)}** met the same 10× target "
        f"(`rust-nostd` stripped sizes: {nostd_detail} bytes; ratios {min(nostd_ratios):.2f}×–{max(nostd_ratios):.2f}×).",
        table(fixed, ("gordon", "rust", "rust-s", "rust-z", "rust-nostd"), "stripped_bytes", ratios=True),
        "## Scope of Optimizations",
        "The table below compares runtime in milliseconds for the same Gordon source and compiler under different optimization settings. "
        "`--scalar` is a whole-group ablation flag (disabling multiple optional transformations at once), not a dev profile, so deltas cannot be attributed solely to SIMD or any single pass.",
        table(programs, scalar, "run_ns"),
        f"- [Periodic scan](benchmarks.md) generates bytes from a known affine-shift formula. The default compiler merges 64 read-only queries into a shared histogram; "
        f"when all 256 byte values occur uniformly within a period (input length {scan_n:,}, period 32,768, remainder {scan_rem} bytes), "
        "the compiler avoids filling even one full period, fills only a 16-byte-aligned remainder prefix, writes the 256 buckets via a closed-form formula, and counts only the trailing remainder bytes "
        "(only non-uniform periods fill up to one period). Logical scanned bytes divided by runtime must not be treated as memory bandwidth.\n"
        "- Prime sieve stores its private flag array as packed bits and merges long-stride marks across cache blocks.\n"
        "- In Heapsort, the default compiler proves all stored values fit in unsigned 32-bit integers and enables compact 4-byte vector storage (`compact_vec`, vs. 8-byte `i64` in comparators); "
        "Integer dependency chain is rewritten into a masked-shift recurrence (`shifted_loops`), but remains bound by per-step data dependencies, while Heapsort remains bound by data-dependent branches and memory accesses.\n"
        "- [Scaling workloads](scaling.md) consist of many identically shaped single-argument functions, allowing the default build to fold them back into loops (`reroll`). "
        "Real projects with heterogeneous function bodies, modules, and call graphs will behave differently in both compile time and binary size.",
        "[File count](streams.md) uses a non-periodic external input unlike Periodic scan. The default configuration streams in chunks and dispatches by CPU capability. "
        "`--sse2` and `--avx2` cap the instruction set, while `--scalar` retains the whole file in memory. Values are in milliseconds.",
        table(streams, (*scalar, "gordon-sse2", "gordon-avx2"), "run_ns"),
        *([note] if (note := _format_streams_rotation_note(streams_meta)) else []),
        "## Single-Threaded Matrix Multiplication",
        f"Uses the [public rattle-bench specification](matmul.md) at matrix size {kernel['n']}. "
        f"Each variant runs {kernel['procs']} processes, warming up for at least 1 second per process before {kernel['reps']} timed repetitions. "
        "Values below are medians of per-process medians in milliseconds, timing only the multiplication kernel (excluding process startup and input generation). "
        "This suite is scored separately from the end-to-end runtime table above.",
        table(kernels, (*PRIMARY, "gordon-scalar"), "kernel_ns"),
        f"Within matching variants, **{mm_pass}/{len(kernels)}** beat both Blood and Rattle by at least 10×. The first two variants have major baseline and ISA asymmetries: "
        f"(1) Blood (`BLOOD_CPU={mm_blood_cpu}`), Rust (`-C target-cpu={mm_rust_cpu}`), and all three comparators' `optimized` sources (`i32x8` / `micro_avx2`) "
        "target 256-bit AVX2 `i32`, whereas default Gordon dispatches 512-bit instructions at runtime on supporting CPUs — using a row-vector kernel (AVX-512 `vpmulld`) for `naive`, "
        "and a batched kernel for `reordered` and `optimized` that checks at runtime whether all inputs fit in signed 16-bit integers (0–999 in this spec) before narrowing and using AVX-512 VNNI (`vpdpwssd`) or AVX2 `vpmaddwd`; "
        f"(2) in the first two variants, Blood and Rattle use default overflow-checked source (not upstream `-wrapping` variants) and this Rust build {mm_overflow_text}, "
        "whereas Gordon integer arithmetic wraps by default — overflow checks inhibit loop reordering and auto-vectorization in the comparator compilers. "
        f"On `optimized`, where all three comparators disable hot-loop overflow checks and use explicit SIMD, ratios are {mm_opt_ratios} (below the 10× threshold). "
        "The first column below shows Gordon's time in milliseconds; the remaining columns show speedup ratios.",
        table(kernels, (*PRIMARY, "gordon-scalar"), "kernel_ns", ratios=True),
        "## Single-Threaded Edit Distance",
        f"Generates {edit_protocol['n']} four-letter strings of length 100 to 500 per the [public specification](edit-distance.md). "
        f"Each repetition computes all pairwise distances across {texts['input']['expected_work']:,} DP cells, "
        f"with a total distance checksum of {texts['input']['expected_checksum']:,}. Each variant runs {edit_protocol['procs']} processes, "
        f"warming up for at least 1 second per process before {edit_protocol['reps']} timed repetitions. Values below are medians of per-process medians in milliseconds.",
        table(distance, (*PRIMARY, "gordon-scalar"), "edit_ns"),
        f"Within matching variants, **{ed_pass}/{len(distance)}** beat both Blood and Rattle by at least 10×.{ed_slower_text} "
        f"The first two variants use the same recurrence, but Gordon uses wrapping 32-bit table entries while the three comparators use overflow-checked 64-bit entries "
        f"(Blood/Rattle do not use `-wrapping` variants, and this Rust build {ed_overflow_text}); "
        "in addition, Blood and Rattle copy arrays element-by-element per row in `tworow`, whereas Gordon and Rust swap row references. "
        f"{edit_opt_sentence} The first column below shows Gordon's time in milliseconds; the remaining columns show speedup ratios.",
        table(distance, (*PRIMARY, "gordon-scalar"), "edit_ns", ratios=True),
        "## Substring Search",
        "Finds all match offsets (including overlapping matches) across the [same raw byte inputs](find.md), reusing the same executables across all three inputs. "
        f"Gordon calls standard-library `str_find` ({find_strategy_desc}); "
        f"comparator sources filter fixed first/last bytes, and Blood (`BLOOD_CPU={find_blood_cpu}`) and Rust (`-C target-cpu={find_rust_cpu}`) cap target ISA differently. "
        "Values are in milliseconds and include process startup, file reading, searching, and printing all offsets. Scored separately from the 6 core runtime workloads; single-round build times and sizes are recorded in the raw JSON.",
        table(search, (*PRIMARY, "gordon-scalar"), "find_ns"),
        f"Across the three inputs, **{find_pass}/{len(search)}** beat both Blood and Rattle by at least 10×.{find_missed_text} "
        "The first column below shows Gordon's time in milliseconds; the remaining columns show speedup ratios.",
        table(search, (*PRIMARY, "gordon-scalar"), "find_ns", ratios=True),
        "## Three Backends from One Gordon Source",
        f"Compares [native direct emission, LLVM, and C](backend-bench.md) on Linux x86-64. "
        f"The latter two optimize and statically link musl via Zig {builds['tools']['zig']['version']}. "
        "Each backend runs one preflight build followed by 3 timed builds with the Zig cache preserved. Cross-language compile-speed and size claims above apply only to the default native backend. "
        "The table below shows median build times in milliseconds; the `native` column uses the default single-file command.",
        table(backends, ("native", "llvm", "c"), "backend_build_ns"),
        "The first LLVM preflight build on the initial workload took "
        f"{builds['workloads'][next(iter(fixed))]['samples']['llvm']['preflight']['build_ns']/1e9:.2f} s "
        "to populate target libraries for the first time and is excluded from the medians. The raw JSON also records explicit native-backend selection and verifies identical binaries against the default command on every round.",
        "Each backend's produced executable runs 1 warmup followed by 11 timed runs; values below are full-process medians in milliseconds.",
        table(backends, ("native", "llvm", "c"), "backend_run_ns"),
        "Raw executable size in bytes directly from each build, without an extra stripping step.",
        table(backends, ("native", "llvm", "c"), "backend_bytes"),
        *_render_supplemental_markdown(supplemental, scale_data, scale_meta),
        "## Verification and Provenance",
        f"Host CPU: {machine['cpu']}; platform: `{machine['platform']}`. {affinity_note(machine)} "
        f"Start timestamps for the 7 core suites: {', '.join(d['machine']['utc'][:19] for d, _ in datasets)} UTC. "
        "Tools are interleaved by round with full wall-clock timings retained and no empty-process subtraction. Scheduling noise in shared environments is especially noticeable on sub-millisecond samples. "
        f"All benchmarks cover native Linux x86-64 code generation and execution only; cross-target verification spans native runs, emulators/compatibility layers (QEMU, Wine, FreeBSD QEMU TCG, Node WASI), and format/link-only checks (macOS Mach-O) — see [platforms and test scope](targets.md).{supp_note}"
        + (f" {outlier_note}" if outlier_note else ""),
        "\n".join([
            f"- [Fixed workloads raw data](../bench/results/linux-x86_64.json): {p['builds']} builds, {p['warmups']} warmups, {p['runs']} runs per configuration.",
            f"- [File count raw data](../bench/results/streams.json): {s['builds']} builds, {s['warmups']} warmups, {s['runs']} runs per configuration.",
            f"- [Scaling raw data](../bench/results/scaling.json): {c['builds']} builds per configuration, verifying 4 inputs per build without recording runtime.",
            "- [Matrix multiplication raw data](../bench/results/matmul.json): per-process stdout, input checksum, and upstream source digests.",
            "- [Edit distance raw data](../bench/results/edit-distance.json): includes verified DP work count and distance checksum.",
            "- [Substring search raw data](../bench/results/find.json): includes every query and expected offset; 1 warmup and 11 runs per input.",
            "- [Three-backend raw data](../bench/results/backends.json): includes cold preflight builds, warm-cache builds, runtimes, and binary sizes.",
            *supp_links,
        ]),
        f"Compiler `bin/gordonc` SHA-256: `{tools['gordon']['gordonc_sha256']}`; "
        f"launcher `bin/gordon` SHA-256: `{tools['gordon']['sha256']}`. "
        "Rattle uses an unofficial prebuilt binary matching the recorded upstream commit and builds with `--unproved` (proofs skipped). "
        "Both matrix multiplication and edit distance pin `THREADS=1`, `BLOOD_THREADS=1`, and `BLOOD_JOBS=1` for building and running. "
        "The table below summarizes the actual tool versions and build flags extracted from the raw JSON (including measured ELF debug-section evidence from archived supplemental tracks); see [comparator setup](comparators.md) for provenance and reproduction steps.",
        tool_options_table(tools, matmul_meta["tools"], supplemental),
        "Run `python3 tools/bench_report.py --check` from the repository root to regenerate inputs and reference outputs and verify all 7 core suites (plus any archived supplemental scaling JSONs in the same directory): raw samples, medians, scripts, source manifests, this Markdown report, and HTML template rendering. "
        "When the default `build/benchmarks.html` exists locally (or when `--html-out` / `--require-html` is passed), `--check` also verifies that the HTML chart matches the freshly rendered output byte-for-byte "
        "(SDK release archives omit the locally derived `build/benchmarks.html`, so freshly unpacked or read-only SDKs do not fail when it is absent; overriding `--markdown-out` without `--html-out`/`--require-html` checks only the specified Markdown file and HTML template renderability). "
        "Add `--require-local` to verify local compiler and launcher digests and rebuild every Gordon configuration (including real DWARF checks for `gordon build -g`), matching every recorded ELF size and SHA-256. "
        "Run `python3 tools/bench_report.py` to regenerate this report and `build/benchmarks.html` from the raw JSON files. "
        "These checks detect drift and inconsistencies; they do not replace re-measuring on your target machine.",
    ]
    return "\n\n".join(docs) + "\n"


def _supplemental_html_payload(supplemental, scale_meta=None):
    payload = {}
    for key, item in (supplemental or {}).items():
        doc = item["report"]
        meta = item["meta"] or {}
        cg = meta.get("cgroup_before") or {}
        sizes = [str(s) for s in doc["protocol"]["workload_order"]]
        cc_bytes = _matching_gordonc_bytes(doc, meta)
        max_input_note = ""
        if sizes:
            max_s = max(sizes, key=int)
            gd_bytes = doc["workloads"][max_s]["files"].get("main.gd", {}).get("bytes")
            if gd_bytes is not None:
                if cc_bytes is not None:
                    total = gd_bytes + cc_bytes
                    max_input_note = (
                        f"largest scale ({int(max_s):,} functions) combined total {total:,} B "
                        f"({total / (1024 * 1024):.2f} MiB / {total / 1_000_000:.2f} MB)"
                    )
                else:
                    max_input_note = (
                        f"largest scale ({int(max_s):,} functions) main.gd {gd_bytes:,} B "
                        f"({gd_bytes / (1024 * 1024):.2f} MiB / {gd_bytes / 1_000_000:.2f} MB)"
                    )
        meta_src = _basename(((meta or {}).get("reuse_source") or {}).get("path"))
        workloads = {}
        for size_str, work in doc["workloads"].items():
            w_out = {}
            for t, row in work["samples"].items():
                origin = row.get("origin", "measured")
                entry = {"build_ns": row["median_build_ns"], "origin": origin}
                if origin == "reused":
                    rf = _basename(row.get("reused_from")) or meta_src
                    if rf:
                        entry["reused_from"] = rf
                w_out[t] = entry
            workloads[size_str] = w_out
        payload[key] = {
            "smoke": item["smoke"],
            "output_mode": item["output_mode"],
            "cpu_mode": item["cpu_mode"],
            "affinity": doc["machine"]["affinity"],
            "logical_cpus": doc["machine"]["logical_cpus"],
            "cpuset": cg.get("cpuset_effective", "no metadata file"),
            "hypervisor": cg.get("hypervisor", "unknown"),
            "quota": cg.get("effective_quota_cpus", "no metadata file"),
            "builds": doc["protocol"]["builds"],
            "sizes": sizes,
            "tools": list(doc["tools"]),
            "unsupported": doc.get("unsupported") or {},
            "max_input_note": max_input_note,
            "debug_sections": _track_debug_evidence(doc) if key.startswith("fair-") else {},
            "workloads": workloads,
        }
    return payload


def render_html(datasets, supplemental=None):
    (fixed_meta, _), (streams_meta, _), (scale_meta, _), (matmul_meta, _), (edit_meta, _), (find_meta, _), (builds_meta, _) = datasets
    values = {}
    for _, data in datasets:
        for name, rows in data.items():
            values[name] = {"label": NAMES[name.removeprefix("backend-")], "rows": rows}
    machine = fixed_meta["machine"]
    scan_runs = fixed_meta["workloads"]["scan"]["samples"]["gordon"]["run_ns"]
    meta = {
        "cpu": machine["cpu"],
        "logical_cpus": machine["logical_cpus"],
        "affinity": machine["affinity"],
        "fixed_builds": fixed_meta["protocol"]["builds"],
        "fixed_runs": fixed_meta["protocol"]["runs"],
        "scale_builds": scale_meta["protocol"]["builds"],
        "matmul_n": matmul_meta["protocol"]["n"],
        "matmul_procs": matmul_meta["protocol"]["procs"],
        "matmul_reps": matmul_meta["protocol"]["reps"],
        "matmul_blood_cpu": matmul_meta["tools"]["blood"].get("environment", {}).get("BLOOD_CPU", ""),
        "matmul_rust_cpu": flag_value(matmul_meta["tools"]["rust"], "target-cpu="),
        "matmul_overflow_checks": has_flag(matmul_meta["tools"]["rust"], "overflow-checks=yes"),
        "edit_n": edit_meta["protocol"]["n"],
        "edit_procs": edit_meta["protocol"]["procs"],
        "edit_reps": edit_meta["protocol"]["reps"],
        "edit_overflow_checks": has_flag(edit_meta["tools"]["rust"], "overflow-checks=yes"),
        "edit_strip3": detect_edit_strip3(edit_meta),
        "find_runs": find_meta["protocol"]["runs"],
        "find_adaptive": detect_find_adaptive(find_meta),
        "find_blood_cpu": find_meta["tools"]["blood"].get("environment", {}).get("BLOOD_CPU", ""),
        "find_rust_cpu": flag_value(find_meta["tools"]["rust"], "target-cpu="),
        "backend_builds": builds_meta["protocol"]["builds"],
        "backend_runs": builds_meta["protocol"]["runs"],
        "scan_min_ms": round(min(scan_runs) / 1e6, 3),
        "scan_max_ms": round(max(scan_runs) / 1e6, 3),
        "streams_rotation": _streams_rotation_stats(streams_meta),
        "outliers": _collect_outliers(datasets, supplemental),
    }
    payload = json.dumps(values, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    meta_json = json.dumps(meta, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    supp_json = json.dumps(_supplemental_html_payload(supplemental, scale_meta), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = TEMPLATE.read_text(encoding="utf-8")
    for marker in ("/* BENCHMARKS */", "/* META */", "/* SUPPLEMENTAL */"):
        if marker not in template:
            raise ValueError(f"missing HTML template placeholder: {marker}")
    return (template
            .replace("/* BENCHMARKS */", payload)
            .replace("/* META */", meta_json)
            .replace("/* SUPPLEMENTAL */", supp_json))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="verify the Markdown report (and HTML chart when present or required) instead of writing files")
    parser.add_argument("--require-local", action="store_true", help="also check toolchain hashes and rebuild the measured Gordon programs")
    parser.add_argument("--require-html", action="store_true",
                        help="require the HTML chart to exist and match during --check")
    parser.add_argument("--supplemental-dir", type=Path, help="optional directory containing supplemental 1/8-CPU scaling JSONs (default: bench/results)")
    parser.add_argument("--allow-smoke-supplemental", action="store_true", help="allow smoke-flagged supplemental JSONs for private preview only")
    parser.add_argument("--markdown-out", type=Path, help="override Markdown output path (default: docs/results.md)")
    parser.add_argument("--html-out", type=Path, help="override HTML output path (default: build/benchmarks.html)")
    args = parser.parse_args()
    data = load_reports(args.require_local)
    supplemental = load_supplemental(
        data[0][0], args.require_local,
        directory=args.supplemental_dir,
        allow_smoke=args.allow_smoke_supplemental,
    )
    result = render_markdown(data, supplemental)
    html_result = render_html(data, supplemental)
    report_path = args.markdown_out or REPORT
    chart = args.html_out or HTML_REPORT
    if args.check:
        if report_path.read_text(encoding="utf-8") != result:
            raise ValueError(f"out of date: {report_path}")
        html_required = args.require_html or args.html_out is not None
        check_html = html_required or args.markdown_out is None
        if check_html:
            if chart.exists() or chart.is_symlink():
                if chart.read_text(encoding="utf-8") != html_result:
                    raise ValueError(f"out of date: {chart}")
                print("Benchmark inputs, samples, Markdown report and HTML chart match.")
                return
            if html_required:
                raise ValueError(f"missing HTML chart: {chart}")
            print("Benchmark inputs, samples and Markdown report match (local build/benchmarks.html not present; skipped).")
            return
        print("Benchmark inputs, samples and Markdown report match.")
        return
    chart.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    chart.write_text(html_result, encoding="utf-8", newline="\n")
    report_path.write_text(result, encoding="utf-8", newline="\n")
    print(report_path, chart, sep="\n")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"bench_report: {error}")
