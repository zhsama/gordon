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
    # files that invalidate .gordan-install.sha256.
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
    "scan": "周期扫描", "echo": "命令行回显", "mix": "整数依赖链",
    "sieve": "素数筛", "heapsort": "堆排序", "wc": "文件计数",
    "naive": "按列点积", "reordered": "按行累加", "optimized": "分块优化",
    "edit-naive": "完整表", "edit-tworow": "滚动两行", "edit-optimized": "位并行",
    "find-compiler": "编译器源码", "find-binary": "二进制数据", "find-prefix": "重复前缀",
    "100": "100 个函数", "1000": "1,000 个函数", "10000": "10,000 个函数",
}
PRIMARY = ("gordan", "blood", "rattle", "rust")
DEV = ("blood-dev", "rattle-dev", "rust-debug")
BASE = {*PRIMARY, "gordan-scalar"}
SUITES = {
    "linux-x86_64": (tuple(run.CASES), BASE | set(DEV) | {"rust-s", "rust-z", "rust-nostd"}),
    "streams": (("wc",), BASE | {"gordan-sse2", "gordan-avx2"}),
    "scaling": (("100", "1000", "10000"), BASE | set(DEV)),
}
SUPPLEMENTAL_SPECS = {
    "scaling-8cpu": ("8 CPU 旧重优化/旧开发独立轨", "8cpu", "new-output"),
    "fair-scaling-1cpu": ("1 CPU 公平补充对照", "1cpu", "new-output"),
    "fair-scaling-8cpu": ("8 CPU 公平补充对照", "8cpu", "new-output"),
    "fair-scaling-1cpu-overwrite": ("1 CPU 公平补充对照（overwrite 原地覆盖）", "1cpu", "overwrite"),
    "fair-scaling-8cpu-overwrite": ("8 CPU 公平补充对照（overwrite 原地覆盖）", "8cpu", "overwrite"),
}
SUPPLEMENTAL_KEYS = tuple(SUPPLEMENTAL_SPECS)
LAUNCHER_SNAPSHOT_BUDGET_BYTES = 16 << 20  # 16 MiB conservative combined (compiler + sources) cap for staged snapshot fast path
LAUNCHER_STAGED_MAX_FILES = 512
FORMAL_SCALING_SIZES = (100, 1000, 10000)
MIN_FORMAL_SCALING_BUILDS = 3
FAIR_TOOL_SPECS = {
    "gordan": ("gordan", False, ["build", "{src}/main.gd", "-o", "{out}"]),
    "gordan-scalar": ("gordan", False, ["build", "{src}/main.gd", "-o", "{out}", "--scalar"]),
    "gordan-debug": ("gordan", True, ["build", "-g", "{src}/main.gd", "-o", "{out}"]),
    "gordan-debug-scalar": ("gordan", True, ["build", "-g", "--scalar", "{src}/main.gd", "-o", "{out}"]),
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
    ("group_a", "组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）",
     ("gordan", "gordan-scalar", "blood-release-default", "rattle-release-o3", "rust"),
     "gordan", "gordan-scalar", ("blood-release-default", "rattle-release-o3"), ("rust",), ()),
    ("group_b", "组 B：无用户 DWARF 开发配置（Non-DWARF Dev）",
     ("gordan", "gordan-scalar", "blood-dev", "rattle-dev", "rust-dev-nodebug"),
     "gordan", "gordan-scalar", ("blood-dev", "rattle-dev"), ("rust-dev-nodebug",), ()),
    ("group_c", "组 C：真实用户源码 DWARF 调试（真实 `gordan build -g`）",
     ("gordan-debug", "gordan-debug-scalar", "blood-dev-symbols", "blood-release-symbols",
      "rust-dev-lines", "rust-release-lines", "rust-debug"),
     "gordan-debug", "gordan-debug-scalar", (),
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
        for field in ("sha256", "version", "rustc_sha256", "gordanc_sha256"):
            if spec.get(field) != ref.get(field):
                raise ValueError(f"{name} compiler differs for {tool}")
        binary = report["binaries"][tool]
        if (not re.fullmatch("[0-9a-f]{64}", binary["sha256"])
                or type(binary["bytes"]) is not int or binary["bytes"] <= 0):
            raise ValueError(f"invalid {name} executable for {tool}")
        if local and tool in run.GORDAN_FLAGS:
            with tempfile.TemporaryDirectory() as directory:
                sha, size = rebuild(suite.HERE, Path(directory), tool)
                if (sha, size) != (binary["sha256"], binary["bytes"]):
                    raise ValueError(f"rebuilt {tool} {name} executable differs from measured output")
    scripts = ("matmul/measure.py", "run.py", "oracle.py") if suite is matrix else suite.RUNNER_FILES
    hashes = {**suite.PUBLIC_SHA256, "gordan/main.gd": run.digest(suite.HERE / "main.gd")}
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
            if row["ratio_to_gordan"] != ms / rows["gordan"]["median_ms"]:
                raise ValueError(f"incorrect {name} ratio for {variant}/{tool}")
            data[key][tool] = {metric: round(ms * 1e6)}
    return data


def _verify_gordan_debug_rebuild(source, tmp, tool, row, *, output_mode="new-output"):
    """Rebuild real `bin/gordan build -g` (never direct `gordanc`) and verify DWARF + stripped hash."""
    flags = ["-g", "--scalar"] if tool == "gordan-debug-scalar" else ["-g"]
    binary = tmp / tool
    if output_mode == "overwrite":
        binary.write_bytes(b"overwrite-placeholder\n")
    elif binary.exists():
        binary.unlink()
    env = dict(run.os.environ)
    env.pop("GORDANC", None)
    env.pop("LANG", None)
    env.pop("LANGUAGE", None)
    env["LC_ALL"] = "C"
    subprocess.run([ROOT / "bin/gordan", "build", *flags, source / "main.gd", "-o", binary],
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
    gordan_tools = [t for t in tools if t.startswith("gordan")]
    if not gordan_tools:
        raise ValueError(f"supplemental {key} missing Gordan toolchain record")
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
            if family == "gordan":
                if Path(cmd[0]).name != "gordan" or Path(str(spec.get("compiler", ""))).name != "gordan":
                    raise ValueError(f"supplemental {key} {t} must invoke real bin/gordan launcher, got {cmd[0]!r}")
            if t == "rattle-release-o3":
                if (cmd[1:9] != ["build", "--unproved", "-O3", "--crate-name", "app", "--output", "{out}", "--library-crates"]
                        or "--whole-program" in cmd or "--no-fallback" in cmd
                        or cmd[-1] != "app={src}/main.rs,core,std"):
                    raise ValueError(f"supplemental {key} {t} command flags mismatch: {cmd[1:]!r}")
            elif cmd[1:] != want_args:
                raise ValueError(f"supplemental {key} {t} command flags mismatch: {cmd[1:]!r} != {want_args!r}")
        else:
            family = ("gordan" if t.startswith("gordan") else "blood" if t.startswith("blood")
                      else "rattle" if t.startswith("rattle") else "rust" if t.startswith("rust") else "")
            if t in ref_tools and (spec.get("command") or [])[1:] != (ref_tools[t].get("command") or [])[1:]:
                raise ValueError(f"supplemental {key} {t} command flags differ from official release")

        if family == "gordan":
            for field in ("sha256", "gordanc_sha256", "version"):
                if spec.get(field) != ref_tools["gordan"].get(field):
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
                if (sdk_meta.get("gordan_sha256") != ref_tools["gordan"].get("sha256")
                        or sdk_meta.get("gordanc_sha256") != ref_tools["gordan"].get("gordanc_sha256")):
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
                    if local and tool.startswith("gordan"):
                        if tool in run.GORDAN_FLAGS:
                            if expected_output_mode == "overwrite":
                                (tmp / tool).write_bytes(b"overwrite-placeholder\n")
                            verify_binary(source, tmp, tool, row)
                        elif tool in ("gordan-debug", "gordan-debug-scalar"):
                            _verify_gordan_debug_rebuild(source, tmp, tool, row, output_mode=expected_output_mode)
                if key == "scaling-8cpu" and "gordan" in work["samples"]:
                    g_ns = work["samples"]["gordan"]["median_build_ns"]
                    for tool, row in work["samples"].items():
                        if row["build_ratio_to_gordan"] != row["median_build_ns"] / g_ns:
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
            if tool in run.GORDAN_FLAGS:
                for field in ("gordanc_sha256", "sha256"):
                    if spec[field] != report["tools"]["gordan"][field]:
                        raise ValueError("mixed Gordan toolchains")
        if local:
            for name, key in (("gordan", "sha256"), ("gordanc", "gordanc_sha256")):
                if run.digest(ROOT / "bin" / name) != common["gordan"][key]:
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
                        if local and tool in run.GORDAN_FLAGS:
                            verify_binary(source, tmp, tool, row)
                    except (ValueError, KeyError) as error:
                        raise ValueError(f"{filename}/{name}/{tool}: {error}") from error
            if filename == "scaling":
                for tool, row in work["samples"].items():
                    ratio = data[name][tool]["build_ns"] / data[name]["gordan"]["build_ns"]
                    if row["build_ratio_to_gordan"] != ratio:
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
    """Return True only when the measured `gordan/main.gd` actually uses 3-strip Myers."""
    recorded = (edit_report.get("sha256") or {}).get("gordan/main.gd")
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
        if ratios and tool != "gordan":
            return ratio(value, row["gordan"][metric])
        if metric.endswith("_bytes"):
            return f"{value:,}"
        return f"{value / 1e6:,.3f}"
    lines = ["| 任务 | " + " | ".join(f"`{t}`" for t in tools) + " |",
             "| --- |" + " ---: |" * len(tools)]
    for name, row in data.items():
        cells = [format_cell(row, t) for t in tools]
        lines.append(f"| {NAMES[name.removeprefix('backend-')]} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def passed(data, tools, metric):
    return sum(all(row[t][metric] >= 10 * row["gordan"][metric] for t in tools)
               for row in data.values())


def missed_names(data, tools, metric):
    return [NAMES[name.removeprefix("backend-")] for name, row in data.items()
            if not all(row[t][metric] >= 10 * row["gordan"][metric] for t in tools)]


def slower_entries(data, tools, metric):
    items = []
    for name, row in data.items():
        g = row["gordan"][metric]
        if any(row[t][metric] < g for t in tools):
            parts = "、".join(f"`{t}` {ratio(row[t][metric], g)}" for t in tools)
            items.append(f"{NAMES[name.removeprefix('backend-')]}（{parts}）")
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
    return " ".join(out) or "默认"


def _short_version(spec):
    ver = (spec.get("version") or "-").splitlines()[0]
    if ver.startswith("rattle commit:"):
        return "rattle " + ver.split()[-1][:9]
    return ver


def _matching_gordanc_bytes(doc, meta=None):
    # Render strictly from JSON data so `bench_report.py --check` stays hermetic
    # across all 14 platform SDKs and clean checkouts before `./build.py`.
    g_spec = (doc.get("tools") or {}).get("gordan") or {}
    size = g_spec.get("gordanc_bytes")
    if not (type(size) is int and size > 0):
        sdk = (meta or {}).get("sdk") or {}
        doc_sha = g_spec.get("gordanc_sha256")
        meta_sha = sdk.get("gordanc_sha256")
        if not meta_sha or not doc_sha or meta_sha == doc_sha:
            size = sdk.get("gordanc_bytes")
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
        return "；实测节: 无（sectionless，无用户 DWARF）"
    sec_list = ", ".join(secs)
    if user_dl is True:
        return f"；含用户源码 DWARF，实测节: {sec_list}"
    if user_dl is False and any(s.startswith(".debug") for s in secs):
        return f"；无用户源码 DWARF（仅预编译标准库调试节），实测节: {sec_list}"
    if user_dl is False:
        return f"；无用户源码 DWARF，实测节: {sec_list}"
    return f"；实测节: {sec_list}"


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
            missed.append(f"{int(s):,} 函数")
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
            "启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordanc`（不受 512 文件与快照预算约束）；"
            f"至多 {LAUNCHER_STAGED_MAX_FILES} 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`"
            f"仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`{budget_note}；项目与未覆盖情形回退 Python CLI。"
        )
    return (
        "当前 Linux x86-64 启动器按路径区分：常规构建支持先 `-o` 后接连续 `.gd` 文件直通 `gordanc`（与旧源文件前置可交错选项的直通路径并存），"
        "均免 Python 且不受 512 文件上限与暂存快照内存预算约束；"
        f"至多 {LAUNCHER_STAGED_MAX_FILES} 个连续 `.gd` 文件及编译器与全部源文件合并输入不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`"
        "（且空闲 FD 充足、匿名映射成功）仅适用于 `-g`、选定 `--target`、显式原生后端及 `--emit-*` 等暂存快照快路径（覆盖规范路径的 `new-output` 与单硬链接常规已有产物 `overwrite`）；"
        f"项目构建（`gordan.toml`/`gordan build --locked`）及其他未覆盖情形（暂存快路径超 {LAUNCHER_STAGED_MAX_FILES} 文件或合并输入超预算、低 FD、选项夹在源文件间、非规范/符号链接/多硬链接/特殊路径、外部后端及非 Linux x86-64 主机）仍回退 Python CLI。"
    )


def _streams_rotation_stats(streams_meta):
    proto = streams_meta.get("protocol") or {}
    order = list(proto.get("tool_order") or ())
    runs = proto.get("runs") or 0
    samples = ((streams_meta.get("workloads") or {}).get("wc") or {}).get("samples") or {}
    if len(order) < 2 or runs < 1 or "gordan" not in order or "gordan" not in samples:
        return None
    n = len(order)
    out = {"n_tools": n, "runs": runs}
    for key, tool in (("gordan", "gordan"), ("gordan_avx2", "gordan-avx2")):
        vals = (samples.get(tool) or {}).get("run_ns") or []
        if tool not in order or len(vals) != runs:
            if tool == "gordan":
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
    for key in ("gordan", "gordan_avx2"):
        item = st.get(key)
        if not item:
            continue
        segs = []
        if item["first_n"]:
            segs.append(f"排在当轮首位（{item['first_n']}/{runs} 轮）中位数 {item['first_ms']:,.3f} ms")
        if item["after_pred_n"]:
            segs.append(f"紧随 `{item['pred']}`（{item['after_pred_n']}/{runs} 轮）中位数 {item['after_pred_ms']:,.3f} ms")
        details.append(f"`{item['tool']}` {'，'.join(segs)}（全 {runs} 轮中位数 {item['overall_ms']:,.3f} ms）")
    return (
        f"轮转顺序披露：`bench/streams/measure.py` 按固定 {st['n_tools']} 工具列表循环左移轮转，"
        "除排在当轮首位外，每个配置始终紧随同一前序工具运行；"
        "前序负载可能影响相邻读数（仅记录本次轮次拆分现象，不对底层成因作因果定论）。"
        f"按本次 {runs} 轮原始样本拆看：{'；'.join(details)}。"
        f"全部 {runs} 轮样本均原样保留、不剔除或重排轮次，本报告所有正式指标均以全部 {runs} 轮中位数为准。"
    )


def _format_input_budget_note(doc, scale_meta, cc_bytes):
    sizes = [str(s) for s in doc["protocol"]["workload_order"]]
    if not sizes:
        return ""
    max_s = max(sizes, key=int)
    gd_bytes = doc["workloads"][max_s]["files"].get("main.gd", {}).get("bytes")
    if gd_bytes is None:
        return ""
    size_list = "、".join(f"{int(s):,}" for s in sizes)
    if cc_bytes is not None:
        total = gd_bytes + cc_bytes
        mib = total / (1024 * 1024)
        mb = total / 1_000_000
        status = "均在 16 MiB 上限内" if total <= LAUNCHER_SNAPSHOT_BUDGET_BYTES else "超过 16 MiB 上限，须回退 Python CLI"
        note = (f"本轨 {size_list} 函数最大项 `main.gd` = {gd_bytes:,} B，与 `gordanc` {cc_bytes:,} B 合计 "
                f"{total:,} B，即 {mib:.2f} MiB / {mb:.2f} MB，{status}")
    else:
        gd_mib = gd_bytes / (1024 * 1024)
        gd_mb = gd_bytes / 1_000_000
        note = (f"本轨 {size_list} 函数最大项 `main.gd` = {gd_bytes:,} B（{gd_mib:.2f} MiB / {gd_mb:.2f} MB），"
                "连同同版本 Linux x86-64 `gordanc` 的合并输入仍须不超过 16 MiB 上限")
    ref_workloads = (scale_meta or {}).get("workloads") or {}
    if ref_workloads:
        ref_max_s = max(ref_workloads, key=int)
        ref_gd = ref_workloads[ref_max_s].get("files", {}).get("main.gd", {}).get("bytes")
        if int(ref_max_s) > int(max_s) and ref_gd is not None:
            if cc_bytes is not None:
                ref_total = ref_gd + cc_bytes
                note += (f"；官方 `scale.py` {int(ref_max_s):,} 函数 `main.gd` = {ref_gd:,} B，"
                         f"与 `gordanc` 合计 {ref_total:,} B（{ref_total / (1024 * 1024):.2f} MiB / {ref_total / 1_000_000:.2f} MB）")
            else:
                note += f"；官方 `scale.py` {int(ref_max_s):,} 函数 `main.gd` = {ref_gd:,} B"
    return f"（{note}）"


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
        kind = "构建" if o["metric"] == "build" else "运行"
        reused = f"；复用入 {'、'.join(f'`{k}`' for k in o['reused_in'])}" if o["reused_in"] else ""
        parts.append(
            f"`{o['suite']}/{o['workload']}/{o['tool']}` {kind}峰值 {o['max_ms']:,.1f} ms"
            f"（{o['n']} 轮中位数 {o['median_ms']:,.1f} ms，极值比 (max/min) {o['ratio']:.1f}×{reused}）"
        )
    return (
        "原始记录中观测到以下单轮显著尖峰（具体成因未做内核或宿主机追踪定因，不作未证明归因；"
        f"所有中位数均保留全部原始样本、不剔除离群值）：{'；'.join(parts)}。"
    )


def tool_options_table(fixed_tools, matmul_tools, supplemental=None):
    order = ("gordan", "gordan-scalar", "blood", "blood-dev", "rattle", "rattle-dev",
             "rust", "rust-debug", "rust-s", "rust-z", "rust-nostd")
    fair_specs, fair_evidence, fair_unsupported = _collect_fair_debug_evidence(supplemental)
    lines = ["| 配置 | 版本 | 实际构建标志与关键环境 |", "| --- | --- | --- |"]
    for name in order:
        spec = fixed_tools[name]
        ev = _format_debug_evidence_note(fair_evidence.get(name))
        lines.append(f"| `{name}` | `{_short_version(spec)}` | `{command_flags(spec)}`{ev} |")
    for name, label in (("rust", "rust（矩阵/编辑距离）"), ("rattle", "rattle（矩阵/编辑距离）")):
        spec = matmul_tools[name]
        lines.append(f"| `{label}` | `{_short_version(spec)}` | `{command_flags(spec)}` |")
    if fair_specs or fair_unsupported:
        extra_order = (
            "gordan-debug", "gordan-debug-scalar", "blood-release-default",
            "blood-dev-symbols", "blood-release-symbols", "rattle-release-o3",
            "rust-dev-nodebug", "rust-dev-lines", "rust-release-lines",
        )
        seen = set(order)
        ordered_extra = [n for n in extra_order if n in fair_specs]
        ordered_extra.extend(sorted(n for n in fair_specs if n not in seen and n not in extra_order))
        for name in ordered_extra:
            spec = fair_specs[name]
            ev = _format_debug_evidence_note(fair_evidence.get(name))
            lines.append(f"| `{name}` *(补充)* | `{_short_version(spec)}` | `{command_flags(spec)}`{ev} |")
        for uk, uinfo in fair_unsupported.items():
            ref_spec = (fair_specs.get("rattle-dev") or fair_specs.get("rattle-release-o3")
                        or fixed_tools.get("rattle") or {})
            ver = _short_version(ref_spec) if ref_spec else "-"
            status = uinfo.get("status", "unsupported")
            reason = uinfo.get("reason", "")
            reason_note = f"（{reason}）" if reason else ""
            lines.append(f"| `{uk}` *(补充)* | `{ver}` | `{status}`{reason_note} |")
    return "\n".join(lines)


def affinity_note(machine):
    total = machine["logical_cpus"]
    avail = machine["affinity"]
    if len(avail) < total:
        return (f"系统可见 {total} 个在线逻辑 CPU，本次七组采样进程亲和性限定在 {len(avail)} 个逻辑 CPU 上执行"
                f"（亲和集合 `{avail}`），这会限制多线程编译器与工具的并行度；"
                "进程亲和集、容器 `cpuset` 与实际生效的 cgroup `cpu.max` 配额须分别核对，且虚拟机/容器内允许调度的逻辑 CPU 不等于硬件独占物理核心。")
    return (f"系统可见 {total} 个在线逻辑 CPU（全核可用，采样进程亲和集合 `{avail}`；允许调度的逻辑 CPU 不等于硬件独占物理核心，实际配额以 cgroup `cpu.max` 为准）；"
            "可用核数不代表所有编译器均使用满额线程（例如 Blood 默认按内存/cgroup 上限约束并发且 `--lto full` 链接期呈单线程瓶颈，Gordan 编译器为单线程）。")


def needed_summary(fixed_meta):
    first = next(iter(fixed_meta["workloads"].values()))["samples"]
    groups = {}
    for tool in ("gordan", "rattle", "rust-nostd", "blood", "rust", "rust-s", "rust-z"):
        deps = tuple(first[tool]["builds"][0]["needed"])
        groups.setdefault(deps, []).append(f"`{tool}`")
    parts = []
    for deps, names in groups.items():
        label = " 无动态库依赖" if not deps else " 依赖 " + "、".join(f"`{d}`" for d in deps)
        parts.append("、".join(names) + label)
    return "；".join(parts)


def _render_formal_supplemental_overview(supplemental):
    """Build a standalone opening overview paragraph for formal (non-smoke) supplemental tracks."""
    formal = {k: v for k, v in (supplemental or {}).items() if not v["smoke"]}
    if not formal:
        return None
    parts = []
    if "scaling-8cpu" in formal:
        doc8 = formal["scaling-8cpu"]["report"]
        sub = []
        rel8 = _track_pass_summary(doc8, "gordan", ("blood", "rattle"))
        if rel8:
            sub.append(f"旧重优化 **{rel8[0]}/{rel8[1]}**")
        dev8 = _track_pass_summary(doc8, "gordan", ("blood-dev", "rattle-dev"))
        if dev8:
            miss = f"（未达标：{'、'.join(dev8[2])}）" if dev8[2] else ""
            sub.append(f"旧开发（Gordan 无 DWARF）**{dev8[0]}/{dev8[1]}**{miss}")
        if sub:
            parts.append(f"全核可用（{len(doc8['machine']['affinity'])}/{doc8['machine']['logical_cpus']} 逻辑 CPU）纯 `new-output` 同参数旧口径轨：{'、'.join(sub)}")

    fair_labels = (
        ("fair-scaling-1cpu", "1 CPU 新建"),
        ("fair-scaling-1cpu-overwrite", "1 CPU 覆盖"),
        ("fair-scaling-8cpu", "8 CPU 新建"),
        ("fair-scaling-8cpu-overwrite", "8 CPU 覆盖"),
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
            ga = _track_pass_summary(doc, "gordan", ("blood-release-default", "rattle-release-o3"))
            if ga:
                ga_tracks += 1
                ga_pass += ga[0]
                ga_total += ga[1]
                if ga[2]:
                    ga_missed.append(f"{lbl}（{'、'.join(ga[2])}）")
            ga_s = _track_pass_summary(doc, "gordan-scalar", ("blood-release-default", "rattle-release-o3"))
            if ga_s:
                ga_abl_pass += ga_s[0]
                ga_abl_total += ga_s[1]
            gb = _track_pass_summary(doc, "gordan", ("blood-dev", "rattle-dev"))
            if gb:
                gb_s = _track_pass_summary(doc, "gordan-scalar", ("blood-dev", "rattle-dev"))
                miss = f"未达标：{'、'.join(gb[2])}" if gb[2] else ""
                abl = f"`--scalar` 整组消融 {gb_s[0]}/{gb_s[1]}" if gb_s else ""
                extra = "；".join(x for x in (miss, abl) if x)
                extra_txt = f"（{extra}）" if extra else ""
                gb_parts.append(f"{lbl} **{gb[0]}/{gb[1]}**{extra_txt}")
            if "gordan-debug" in doc.get("tools", {}):
                gc_present = True
                if (doc.get("unsupported") or {}).get("rattle-debug", {}).get("status") == "unsupported":
                    gc_has_rattle_unsup = True
        fair_clauses = []
        if ga_total:
            abl_txt = f"，`--scalar` 整组消融 **{ga_abl_pass}/{ga_abl_total}**" if ga_abl_total else ""
            miss_txt = f"（未达标：{'；'.join(ga_missed)}）" if ga_missed else ""
            fair_clauses.append(f"常用默认发布（组 A，Blood 默认 `--release` 与 Rattle `-O3`，跨已收录 {ga_tracks} 轨，Rust 另作参考）为 **{ga_pass}/{ga_total}**{miss_txt}{abl_txt}")
        if gb_parts:
            fair_clauses.append(f"无用户 DWARF 开发档（组 B，对比 `blood-dev` 与 `rattle-dev`，Rust 另作参考）为 {'、'.join(gb_parts)}")
        if gc_present:
            if gc_has_rattle_unsup:
                fair_clauses.append("真实 DWARF 调试档（组 C，`gordan build -g`）因 Rattle 不支持 DWARF 无法计入双目标 10× 达标率，且 `gordan -g` 仅含 DWARF 4 行表与函数名，区别于 `blood --symbols` / `rust-debug` 的全量 DWARF")
            else:
                fair_clauses.append("真实 DWARF 调试档（组 C，`gordan build -g`）仅含 DWARF 4 行表与函数名，区别于全量 DWARF")
        if fair_clauses:
            parts.append(
                f"单文件同构重复函数 `scale.py` 公平补充编译（与上文 7 套严格分轨、`new-output` 与 `overwrite` 互不混算）：{'；'.join(fair_clauses)}。"
                "该对照仅测单文件同构函数，不含依赖解析与 `gordan build --locked` 等多文件工程的 CPython 冷启动成本，不可外推至实际多文件工程；"
                "`--scalar` 为关闭多项可选优化（含 `reroll` 等）的整组消融，不能将其全部耗时或体积变化归因于单项 `reroll`"
            )
    if not parts:
        return None
    return "独立归档的同版本补充编译摘要（不与上文 7 套混算通过率）：" + "。".join(parts) + "。"


def _render_supplemental_markdown(supplemental, scale_single, scale_meta=None):
    if not supplemental:
        return []
    any_smoke = any(item["smoke"] for item in supplemental.values())
    blocks = ["## 补充编译对照（不限核与公平分组，`new-output` 与 `overwrite` 分轨，不与上文 7 套混算）"]
    if any_smoke:
        blocks.append(
            "> **【SMOKE 试通样例，严禁用于正式结论】**：以下含经 `--allow-smoke-supplemental` 加载的试通样本，仅用于验证报告生成与归档结构，不代表正式采集结果。"
        )
    blocks.append(
        "以下补充数据均经严格同版本 `bin/gordan` / `bin/gordanc` 与对照工具链摘要校验，单列统计，**不替换官方单核 `scaling.json`，也不跨组混算同一通过率**；"
        "Blood 实际默认 `--release`（无 `--lto full`）与旧重优化组（`--lto full`）严格分轨，**`new-output`（全新规范路径新建输出）与 `overwrite`（覆盖已有输出文件）严格分轨，绝不混用**。"
        "另须区分采样进程亲和性（`affinity`）、容器可用 CPU 集（`cpuset`）与实际生效的 cgroup `cpu.max`/配额，且虚拟机/容器内允许调度的逻辑 CPU 不等于硬件独占物理核心，"
        "可用 CPU 核数亦不等于所有工具均启用满额线程（Blood 默认按物理/cgroup 内存约束并发，Gordan 编译器单线程）。"
    )

    if "scaling-8cpu" in supplemental:
        item = supplemental["scaling-8cpu"]
        doc, meta = item["report"], item["meta"]
        m = doc["machine"]
        sizes = [str(s) for s in doc["protocol"]["workload_order"]]
        tools = list(doc["tools"])
        cg = (meta or {}).get("cgroup_before") or {}
        quota = cg.get("effective_quota_cpus", "未附元文件")
        cpuset = cg.get("cpuset_effective", "未附元文件")
        hv = cg.get("hypervisor", "unknown")
        tag = "（SMOKE 试通）" if item["smoke"] else ""
        s8_reuse = _track_reuse_info(doc, meta)
        s8_origin_note = "全量新测、零复用，" if s8_reuse["reused_rows"] == 0 else ""
        blocks.append(f"### 同机全核可用（{len(m['affinity'])}/{m['logical_cpus']} 逻辑 CPU）旧重优化 / 旧开发参数对照 · 纯 `new-output`{tag}")
        blocks.append(
            f"沿用原 `bench/scale.py` 参数（纯 `new-output`，{s8_origin_note}每规模 {doc['protocol']['builds']} 轮全新空目录新建输出，与 `overwrite` 独立分轨；"
            f"进程亲和 `{m['affinity']}`、容器 `cpuset={cpuset}`、有效 `cpu.max` 配额 `{quota}`、虚拟化 `{hv}`；"
            "允许调度的逻辑 CPU 不等于硬件独占物理核心）。下表与官方单核 `scaling.json` 并列对照，严禁混算。"
        )
        rows = ["| 规模 | 工具 | 1 CPU (ms) | 全核 (ms) | 相对本组 `gordan` |",
                "| --- | --- | ---: | ---: | ---: |"]
        for s in sizes:
            samples = doc["workloads"][s]["samples"]
            g_ns = samples["gordan"]["median_build_ns"] if "gordan" in samples else None
            for t in tools:
                cur_ns = samples[t]["median_build_ns"]
                ref_ns = scale_single.get(s, {}).get(t, {}).get("build_ns")
                ref_cell = f"{ref_ns / 1e6:,.3f}" if ref_ns else "-"
                rat_cell = "-" if (t == "gordan" or not g_ns) else ratio(cur_ns, g_ns)
                rows.append(f"| {int(s):,} 函数 | `{t}` | {ref_cell} | {cur_ns / 1e6:,.3f} | {rat_cell} |")
        stat_parts = []
        rel8 = _track_pass_summary(doc, "gordan", ("blood", "rattle"))
        if rel8:
            miss = f"（未达标：{'、'.join(rel8[2])}）" if rel8[2] else ""
            stat_parts.append(f"旧重优化发布 **{rel8[0]}/{rel8[1]}**{miss}")
        dev8 = _track_pass_summary(doc, "gordan", ("blood-dev", "rattle-dev"))
        if dev8:
            miss = f"（未达标：{'、'.join(dev8[2])}）" if dev8[2] else ""
            stat_parts.append(f"旧开发对照（Gordan 无 DWARF）**{dev8[0]}/{dev8[1]}**{miss}")
        if stat_parts:
            rows.append("")
            rows.append(f"- 本轨独立达标数（同时相对 Blood 与 Rattle ≥ 10×，Rust 仅作参考，不与单核 7 套混算）：{'；'.join(stat_parts)}。")
        blocks.append("\n".join(rows))

    fair_order = (
        ("fair-scaling-1cpu", "1 CPU 可用 · `new-output`（新建不存在的输出文件）"),
        ("fair-scaling-8cpu", "8 CPU 可用 · `new-output`（新建不存在的输出文件）"),
        ("fair-scaling-1cpu-overwrite", "1 CPU 可用 · `overwrite`（覆盖已有输出文件）"),
        ("fair-scaling-8cpu-overwrite", "8 CPU 可用 · `overwrite`（覆盖已有输出文件）"),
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
        quota = cg.get("effective_quota_cpus", "未附元文件")
        cpuset = cg.get("cpuset_effective", "未附元文件")
        hv = cg.get("hypervisor", "unknown")
        out_mode = item["output_mode"]
        cc_bytes = _matching_gordanc_bytes(doc, meta)
        over_budget_gd = (
            [
                f"{int(s):,} 函数（`main.gd`={doc['workloads'][s]['files']['main.gd']['bytes']:,} B + `gordanc`={cc_bytes:,} B > 16 MiB）"
                for s in sizes
                if doc["workloads"][s]["files"].get("main.gd", {}).get("bytes", 0) + cc_bytes > LAUNCHER_SNAPSHOT_BUDGET_BYTES
            ]
            if cc_bytes is not None else []
        )
        large_note = f"本轨中编译器与源文件合并输入超过 16 MiB 上限的规模：{'、'.join(over_budget_gd)}。" if over_budget_gd else ""
        budget_note = _format_input_budget_note(doc, scale_meta, cc_bytes)
        reuse = _track_reuse_info(doc, meta)
        other_mode = "overwrite" if out_mode == "new-output" else "new-output"
        if reuse["reused_rows"] == 0:
            ow_extra = "，不沿用 `new-output` 轨旧计时" if out_mode == "overwrite" else ""
            reuse_note = (
                f"本轨为 `{out_mode}` 独立轨道（与 `{other_mode}` 严格分轨），"
                f"全部 {len(tools)} 项配置（{reuse['total_rows']}/{reuse['total_rows']} 行）均为本轨全量新测、零复用，"
                f"各配置在本轨内按轮次交错计时{ow_extra}；各组不混算通过率。"
            )
        else:
            src_txt = "、".join(f"`{s}`" for s in reuse["sources"]) if reuse["sources"] else "既有同参数记录"
            if reuse["measured_rows"] == 0:
                multi_win = "（来自不同来源的复用记录分属不同计时窗口、未同轮交错）" if len(reuse["sources"]) > 1 else "（未在本轨重复采集）"
                reuse_note = (
                    f"本轨为 `{out_mode}` 独立轨道（与 `{other_mode}` 严格分轨）；"
                    f"按各样本行真实 `origin` 统计，全部 {reuse['reused_rows']}/{reuse['total_rows']} 行"
                    f"（表中均标有 `*(复用)*`）均复用自 {src_txt}{multi_win}；各组不混算通过率。"
                )
            else:
                if not reuse["mixed_tools"]:
                    count_txt = (
                        f"共 {len(reuse['reused_tools'])} 项同参数配置（{reuse['reused_rows']}/{reuse['total_rows']} 行，"
                        f"表中标有 `*(复用)*`）复用自 {src_txt}，其余 {len(reuse['measured_tools'])} 项配置"
                        f"（{reuse['measured_rows']}/{reuse['total_rows']} 行）为本轨新测"
                    )
                else:
                    involved = len(reuse["reused_tools"]) + len(reuse["mixed_tools"])
                    count_txt = (
                        f"共 {reuse['reused_rows']}/{reuse['total_rows']} 行（涉及 {involved} 项配置，"
                        f"表中标有 `*(复用)*`）复用自 {src_txt}，其余 {reuse['measured_rows']}/{reuse['total_rows']} 行为本轨新测"
                    )
                reuse_note = (
                    f"本轨为 `{out_mode}` 独立轨道（与 `{other_mode}` 严格分轨）；"
                    f"按各样本行真实 `origin` 统计，{count_txt}（仅新测配置在本轨内按轮次交错）。"
                    "复用旧计时与本轨新测配置分属不同计时窗口、未同轮交错，因此跨窗口比值为不同窗口中位数之比；各组不混算通过率。"
                )
        tag = "（SMOKE 试通）" if item["smoke"] else ""
        blocks.append(f"### 公平补充比较：{track_label}{tag}")
        blocks.append(
            f"输出模式 `{out_mode}`；进程亲和 `{m['affinity']}` / 在线逻辑 CPU `{m['logical_cpus']}` / 容器 `cpuset={cpuset}` / 有效 `cpu.max` 配额 `{quota}` / 虚拟化 `{hv}`。"
            "全部 Gordan 配置均经真实 `bin/gordan build`（含真实 `bin/gordan build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；"
            f"{reuse_note}"
            f"{_launcher_boundary_note(budget_note, concise=True)}"
            f"`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordan build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。{large_note}"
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
                        return f"`{t}` (ms, 全量 DWARF)"
                    if t.endswith("-lines"):
                        return f"`{t}` (ms, 行表参考)"
                    if t == "rust-debug":
                        return f"`{t}` (ms, 全量参考)"
                elif t in ref_set:
                    return f"`{t}` (ms, 参考)"
                return f"`{t}` (ms)"

            header = "| 规模 | " + " | ".join(col_head(t) for t in present)
            if has_base:
                header += f" | 相对 `{base_t}`"
            if has_abl:
                header += f" | 相对 `{abl_t}` (整组消融)"
            header += " |"
            sep = "| --- |" + " ---: |" * len(present) + (" --- |" if has_base else "") + (" --- |" if has_abl else "")
            lines = [f"**{g_title}**", ""]
            if g_key == "group_c":
                lines.extend([
                    "调试级别口径差异：`gordan -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；"
                    "`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；"
                    "`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordan -g`。各配置实测 ELF 调试节见文末配置表。",
                    "",
                ])
            lines.extend([header, sep])
            for s in sizes:
                samples = doc["workloads"][s]["samples"]
                b_ns = samples[base_t]["median_build_ns"] if has_base else None
                a_ns = samples[abl_t]["median_build_ns"] if has_abl else None
                cells = [
                    f"{samples[t]['median_build_ns'] / 1e6:,.3f}"
                    + (" *(复用)*" if samples[t].get("origin") == "reused" else "")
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
                            segs.append("；".join(abl_part))
                        if blood_part:
                            segs.append("单方 Blood（全量）：" + "；".join(blood_part))
                        if rust_part:
                            segs.append("参考 Rust：" + "；".join(rust_part))
                        return " ｜ ".join(segs) or "-"
                    abl_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                for t in present if t == abl_t and t not in skip_tools]
                    dual_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                 for t in present if t in goal_set and t not in skip_tools]
                    ref_part = [f"`{t}` {ratio(samples[t]['median_build_ns'], denom_ns)}"
                                for t in present if t in ref_set and t not in skip_tools]
                    segs = []
                    if abl_part:
                        segs.append("；".join(abl_part))
                    if dual_part:
                        segs.append("双对照：" + "；".join(dual_part))
                    if ref_part:
                        segs.append("参考：" + "；".join(ref_part))
                    return " ｜ ".join(segs) or "-"

                row = f"| {int(s):,} 函数 | " + " | ".join(cells)
                if has_base:
                    row += f" | {format_ratios(b_ns, {base_t})}"
                if has_abl:
                    row += f" | {format_ratios(a_ns, {base_t, abl_t})}"
                lines.append(row + " |")
            if goal_tools:
                summary = _track_pass_summary(doc, base_t, goal_tools)
                if summary:
                    p_cnt, p_tot, p_missed = summary
                    miss_txt = f"；未达标：{'、'.join(p_missed)}" if p_missed else ""
                    abl_summary = _track_pass_summary(doc, abl_t, goal_tools) if has_abl else None
                    if abl_summary:
                        abl_miss = f"，未达标：{'、'.join(abl_summary[2])}" if abl_summary[2] else ""
                        abl_txt = f"（`--scalar` 整组消融：**{abl_summary[0]}/{abl_summary[1]}**{abl_miss}；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）"
                    else:
                        abl_txt = ""
                    ref_note = f"；{'、'.join(f'`{t}`' for t in ref_tools if t in present)} 仅作参考，不计入双目标达标率" if any(t in present for t in ref_tools) else ""
                    if g_key == "group_b" and "rust-dev-nodebug" in present:
                        ref_note += "（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）"
                    lines.append("")
                    lines.append(
                        f"- 本轨{'组 A' if g_key == 'group_a' else '组 B'} 双目标达标数"
                        f"（同时相对 `{'` 与 `'.join(goal_tools)}` ≥ 10×）："
                        f"**{p_cnt}/{p_tot}**{miss_txt}{abl_txt}{ref_note}。"
                    )
            for uk in unsup_keys:
                uinfo = (doc.get("unsupported") or {}).get(uk)
                if uinfo:
                    lines.append("")
                    lines.append(
                        f"- 不支持项保留：`{uk}` = `{uinfo['status']}`（{uinfo['reason']}）"
                        "——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。"
                    )
            grp_reuse = _track_reuse_info(doc, meta, present)
            if grp_reuse["reused_rows"] > 0:
                g_src_txt = "、".join(f"`{x}`" for x in grp_reuse["sources"]) if grp_reuse["sources"] else "既有同参数记录"
                r_items = [f"`{t}`" for t in grp_reuse["reused_tools"]] + [f"`{t}`（部分规模）" for t in grp_reuse["mixed_tools"]]
                lines.append("")
                if grp_reuse["measured_rows"] > 0:
                    m_items = [f"`{t}`" for t in grp_reuse["measured_tools"]] + [f"`{t}`（其余规模）" for t in grp_reuse["mixed_tools"]]
                    lines.append(
                        f"- 本组复用与窗口说明：标有 `*(复用)*` 的项（{'、'.join(r_items)}）复用自 {g_src_txt}，"
                        f"本轨新测为 {'、'.join(m_items)}；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。"
                    )
                else:
                    multi_win = (
                        "；来自不同来源的复用记录分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比"
                        if len(grp_reuse["sources"]) > 1 else "（未在本轨重复采集）"
                    )
                    lines.append(
                        f"- 本组复用与窗口说明：本组全部展示配置（{'、'.join(r_items)}）均复用自 {g_src_txt}{multi_win}。"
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
    scalar = ("gordan", "gordan-scalar")

    restricted = len(machine["affinity"]) < machine["logical_cpus"]
    affinity_clause = (
        f"本次 7 套采样运行在 {len(machine['affinity'])}/{machine['logical_cpus']} 个逻辑 CPU 的亲和性限制下，"
        "可能约束多线程对照编译器的并行度（即使全核可用，也并非所有工具均使用满额线程）。"
        if restricted else
        f"本次 7 套采样在全核可用（{len(machine['affinity'])}/{machine['logical_cpus']} 逻辑 CPU）下运行；"
        "可用 CPU 不代表所有工具均使用满额线程。"
    )
    runtime_missed_clause = (
        f"未达 10 倍门槛：{'、'.join(runtime_missed)}"
        if runtime_missed else "六项均达 10 倍门槛"
    )
    runtime_missed_sentence = (
        f"未达 10 倍门槛的 {len(runtime_missed)} 项为{'、'.join(runtime_missed)}。"
        if runtime_missed else "六项均达到 10 倍门槛。"
    )

    scan_work = fixed_meta["workloads"]["scan"]
    scan_n = int(scan_work["arg"])
    scan_rem = scan_n % 32768
    scan_runs = scan_work["samples"]["gordan"]["run_ns"]
    scan_min_ms, scan_max_ms = min(scan_runs) / 1e6, max(scan_runs) / 1e6
    scan_spread = max(scan_runs) / min(scan_runs)
    scan_zero_ms = scan_work["samples"]["gordan"]["median_zero_ns"] / 1e6
    scan_rattle_ratio = ratio(fixed["scan"]["rattle"]["run_ns"], fixed["scan"]["gordan"]["run_ns"])

    largest_scale = max(scale_data, key=int)
    sc_g = scale_data[largest_scale]["gordan"]
    sc_s = scale_data[largest_scale]["gordan-scalar"]
    sc_r = scale_data[largest_scale]["rust"]
    sc_rdev = scale_data[largest_scale]["rattle-dev"]
    dev_affinity_note = (
        f"注意：本次采样亲和性限定为 {len(machine['affinity'])}/{machine['logical_cpus']} 个逻辑 CPU"
        f"（`{machine['affinity']}`），会约束多线程编译器（Blood、Rattle、Rust）的构建并行度，"
        f"而 Gordan 编译器为单线程；上表结果（含 {NAMES[largest_scale]}相对 `rattle-dev` 的 "
        f"{ratio(sc_rdev['build_ns'], sc_g['build_ns'])}）仅反映该亲和限制下的构建时间，"
        "不能直接等同于不限核环境下的编译速度比。"
        if restricted else
        "注意：全核可用并不意味着所有工具均使用满额线程（Blood 默认按物理/cgroup 内存约束并发，Gordan 编译器为单线程）。"
    )
    dev_missed_note = f"未达标项：{'、'.join(dev_missed)}。" if dev_missed else ""

    nostd_items = sorted((fixed[k]["rust-nostd"]["stripped_bytes"], NAMES[k]) for k in fixed)
    nostd_ratios = [fixed[k]["rust-nostd"]["stripped_bytes"] / fixed[k]["gordan"]["stripped_bytes"] for k in fixed]
    nostd_detail = "、".join(f"{label} {size:,}" for size, label in nostd_items)
    rust_all_ratios = [(programs[k]["rust"]["stripped_bytes"] / programs[k]["gordan"]["stripped_bytes"], NAMES[k]) for k in programs]
    min_all_r, min_all_name = min(rust_all_ratios)
    max_all_r, _ = max(rust_all_ratios)
    rust_fixed_ratios = [(fixed[k]["rust"]["stripped_bytes"] / fixed[k]["gordan"]["stripped_bytes"], NAMES[k]) for k in fixed]
    min_fixed_r, min_fixed_name = min(rust_fixed_ratios)
    small_ratios = [
        min(fixed[k]["rust-s"]["stripped_bytes"], fixed[k]["rust-z"]["stripped_bytes"]) / fixed[k]["gordan"]["stripped_bytes"]
        for k in fixed
    ]

    mm_blood_cpu = matmul_meta["tools"]["blood"].get("environment", {}).get("BLOOD_CPU", "未指定")
    mm_rust_cpu = flag_value(matmul_meta["tools"]["rust"], "target-cpu=") or "默认"
    mm_rust_overflow = has_flag(matmul_meta["tools"]["rust"], "overflow-checks=yes")
    mm_overflow_text = "显式启用了 `-C overflow-checks=yes`" if mm_rust_overflow else "沿用默认溢出设置"
    mm_opt_g = kernels["optimized"]["gordan"]["kernel_ns"]
    mm_opt_ratios = "、".join(
        f"`{t}` {ratio(kernels['optimized'][t]['kernel_ns'], mm_opt_g)}"
        for t in ("blood", "rattle", "rust")
    )

    ed_rust_overflow = has_flag(texts["tools"]["rust"], "overflow-checks=yes")
    ed_overflow_text = "显式启用 `-C overflow-checks=yes`" if ed_rust_overflow else "沿用默认溢出设置"
    ed_slower = slower_entries(distance, ("blood", "rattle", "rust"), "edit_ns")
    ed_slower_text = f"其中 Gordan 慢于对照的档位：{'；'.join(ed_slower)}。" if ed_slower else ""
    edit_strip3 = detect_edit_strip3(texts)
    edit_opt_sentence = (
        "Gordan 位并行档按上游 `SPEC.md` 采用 3 块（3×64 行）条带展开的 Myers/Hyyrö 实现，"
        "与 Blood、Rattle、Rust 上游单块循环源码不同，构建掩码也计入耗时。"
        if edit_strip3 else
        "位并行档均采用 Myers/Hyyrö 64 位分块算法，构建掩码也计入耗时。"
    )

    find_blood_cpu = find_meta["tools"]["blood"].get("environment", {}).get("BLOOD_CPU", "未指定")
    find_rust_cpu = flag_value(find_meta["tools"]["rust"], "target-cpu=") or "默认"
    find_missed = missed_names(search, targets, "find_ns")
    find_missed_text = f"未达 10 倍门槛项：{'、'.join(find_missed)}。" if find_missed else "三种输入均达 10 倍门槛。"
    find_adaptive = detect_find_adaptive(find_meta)
    find_strategy_desc = (
        "含自适应探针重选与失配前缀跳过，并可按 CPU 能力运行时派发至 AVX-512 宽向量筛选"
        if find_adaptive else
        "按样本选择第二个筛选字节，并可按 CPU 能力运行时派发至 AVX-512 宽向量筛选"
    )

    supp_overview = _render_formal_supplemental_overview(supplemental)
    outliers = _collect_outliers(datasets, supplemental)
    outlier_note = _format_outliers_markdown(outliers)

    supp_data_count = len(supplemental or {})
    supp_meta_count = sum(1 for item in (supplemental or {}).values() if item.get("meta") is not None)
    total_files_count = len(datasets) + supp_data_count + supp_meta_count
    supp_note = (
        f"本报告另附同版本校验通过的 {supp_data_count} 套补充编译对照数据"
        + (f"及 {supp_meta_count} 份元文件（连同 7 套主数据共 {total_files_count} 份记录，" if supp_meta_count else "（")
        + "见文末独立章节，不与 7 套混算）。"
        if supplemental else
        "当前工作树仅包含上述 7 套官方样本，尚未附带不限核或默认发布/带 DWARF 调试的补充编译对照 JSON。"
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
            meta_clause = f"与[元文件]({rel_meta})"
        supp_links.append(
            f"- [{title}（`{key}.json`）]({rel_data}){meta_clause}："
            f"`{item['output_mode']}`，每规模构建 {item['report']['protocol']['builds']} 次，亲和 `{item['report']['machine']['affinity']}`。"
        )

    size_fixed_note = (
        f"下表仅列出同时测了 `rust-s`、`rust-z` 与 `rust-nostd` 的 {len(fixed)} 项固定任务（未测外部文件计数），"
        f"因此下表常规 Rust 最低项显示为{min_fixed_name} {min_fixed_r:.2f}×，而计入上表全部 {len(programs)} 项时最低为{min_all_name} {min_all_r:.2f}×。"
        if min_all_name != min_fixed_name else
        f"下表列出同时测了 `rust-s`、`rust-z` 与 `rust-nostd` 的 {len(fixed)} 项固定任务（未测外部文件计数）。"
    )

    docs = [
        "# Gordan 0.1 实测报告",
        f"以下全部 7 套基准均在 **Linux x86-64 本机**采集，不替代其他目标平台的真实硬件测试（跨目标真实执行与模拟边界见[平台表](targets.md)）。"
        f"在六个端到端运行任务中，**{runtime}/{len(programs)}** 项同时比 Blood 和 Rattle 的发布配置快至少 10 倍"
        f"（{runtime_missed_clause}）；独立统计的三组扩展运行任务为矩阵乘法 **{mm_pass}/{len(kernels)}**"
        f"（前两档存在溢出检查与指令集差异）、编辑距离 **{ed_pass}/{len(distance)}**、子串查找 **{find_pass}/{len(search)}**。"
        f"编译耗时须按具体标志口径区分，不可笼统归为一般意义上的 release/dev 达标："
        f"旧重优化发布配置（Blood 强制 `--lto full`、Rattle `--whole-program`、Rust `-O3` 不开 LTO）下为 **{compile_count}/{len(all_rows)}** 项达标；"
        f"旧开发配置对照（Gordan 默认无 DWARF 构建对比对方开发构建，`--scalar` 仅作整组消融）下为 **{dev_count}/{len(dev_rows)}** 项（未测文件计数）。"
        f"{affinity_clause}"
        f"去符号 ELF 体积相对普通 Rust 发布版为 **{sizes}/{len(programs)}** 项不超过 1/10（比值 {min_all_r:.2f}×–{max_all_r:.2f}×，最低为{min_all_name} {min_all_r:.2f}×）；"
        f"五项固定任务中，相对 Rust `s`/`z` 较小者为 **{small}/{len(fixed)}** 项（{min(small_ratios):.2f}×–{max(small_ratios):.2f}×），相对直接系统调用的 Rust `no_std` 为 **{nostd}/{len(fixed)}** 项（{min(nostd_ratios):.2f}×–{max(nostd_ratios):.2f}×）。"
        "这些结果仅描述给定输入、工具版本、编译选项与机器，不能推出任意程序的加速比。",
        *([supp_overview] if supp_overview else []),
        "倍数为对照中位数除以 Gordan 中位数。大于 1 表示 Gordan 更快或文件更小。"
        "所有门槛都用未四舍五入的中位数判断。各程序逐项列出，未用平均值掩盖未达标的结果。",
        "## 运行时间",
        "完整进程墙钟时间，单位为毫秒。包括进程启动、输入输出和分配。"
        "回显主要反映启动开销。文件计数读取 16 MiB 非周期合成输入，保留系统页缓存。",
        table(programs, PRIMARY, "run_ns"),
        "下表首列为 Gordan 的毫秒数，其余列为运行速度倍数。",
        table(programs, PRIMARY, "run_ns", ratios=True),
        f"{runtime_missed_sentence}周期扫描的 {p['runs']} 次运行样本分布于 "
        f"{scan_min_ms:.3f}–{scan_max_ms:.3f} 毫秒（极值比 (max/min) {scan_spread:.2f}×，参数 0 基准中位数 {scan_zero_ms:.3f} 毫秒），"
        f"相对 Rattle 为 {scan_rattle_ratio}，受亚毫秒调度波动与闭式周期优化共同影响（详见下文）。",
        "## 从源码到可执行文件",
        "单位为毫秒。官方 7 套及旧口径 8 CPU 轨均为纯 `new-output`：每轮在全新空目录从源码生成**全新输出文件**（不是增量重建，也不是覆盖已有输出文件的热重建），"
        "计时涵盖命令包装/启动器与链接，排除预安装标准库、Rattle 证明（`--unproved`）、下载、去符号和结果核对。"
        f"{_launcher_boundary_note()}"
        "该单文件对照不含多文件工程的依赖解析与 `gordan build --locked` 的 CPython 工程冷启动成本，补充对照仍须将 `new-output` 与 `overwrite` 分轨记录，不得将单文件耗时或达标数外推到实际多文件工程或超预算大文件。",
        "### 旧重优化发布配置对照（Blood full LTO / Rattle whole-program / Rust -O3 不开 LTO）",
        "下表保留既有 7 套参数口径：`blood` 强制使用 `--release --opt 3 --lto full`（显著慢于 Blood 实际默认 `--release`），"
        "`rattle` 使用 `--unproved -O3 --whole-program --no-fallback`，`rust` 使用 `-C opt-level=3 -C strip=symbols`（不开 LTO）；"
        "`gordan` 为默认无 DWARF 构建，在单文件同构 `scale.py` 上触发 `reroll` 折叠。不可将本表直接视作各工具默认 release 标志的对比。",
        table(all_rows, PRIMARY, "build_ns"),
        "下表首列为 Gordan 的毫秒数，其余列为上述旧重优化发布配置的编译速度倍数。",
        table(all_rows, PRIMARY, "build_ns", ratios=True),
        "### 旧开发配置对照（Gordan 默认无 DWARF 对比对方开发构建）",
        f"Gordan 无独立 dev 档；下表中 `gordan` 仍为默认构建（不含 DWARF 调试信息、含 `reroll`），"
        f"对照方为 `blood-dev`（仅 `.symtab` 无用户 DWARF）、`rattle-dev`（仅 `.symtab` 无用户 DWARF）与 `rust-debug`（`-C opt-level=0 -C debuginfo=2` 全量 DWARF）。"
        f"在本次采样亲和限制下，该非对等旧口径中同时快于 `blood-dev` 和 `rattle-dev` 至少 10 倍的有 **{dev_count}/{len(dev_rows)}** 项。"
        f"{dev_missed_note}未测文件计数的开发配置。全表均为毫秒。带调试信息的 `gordan build -g` 未计入旧 7 套，另见补充公平对照流程。",
        table(dev_rows, ("gordan", *DEV), "build_ns"),
        "".join(part for part in (
            dev_affinity_note,
            f"`gordan-scalar` 仅作为关闭可选优化（含 `reroll`）的消融参照（同样无 DWARF），不是 dev 档，且属于整组消融，不能将与默认构建的全部耗时或体积变化归因于单项 `reroll`。"
            f"在 {NAMES[largest_scale]}（单文件同构单参纯整数函数树）上，`gordan-scalar` 构建耗时 "
            f"{sc_s['build_ns'] / 1e6:,.3f} 毫秒、产物 {sc_s['stripped_bytes']:,} 字节"
            f"（默认构建启用 `reroll` 后为 {sc_g['stripped_bytes']:,} 字节，Rust 发布版为 {sc_r['stripped_bytes']:,} 字节，"
            f"默认构建相对 Rust 体积比值 {ratio(sc_r['stripped_bytes'], sc_g['stripped_bytes'])}、"
            f"`gordan-scalar` 整组消融相对 Rust 体积比值仅 {ratio(sc_r['stripped_bytes'], sc_s['stripped_bytes'])}、"
            f"相对 `gordan-scalar` 对 `rattle-dev` 构建比值 {ratio(sc_rdev['build_ns'], sc_s['build_ns'])}）。",
        ) if part),
        "## 可执行文件体积",
        "去符号后的 ELF 文件字节数。Gordan 直接生成没有节表的独立 ELF。"
        f"共享库体积不计入文件大小；固定任务中，{needed_summary(fixed_meta)}。",
        table(programs, PRIMARY, "stripped_bytes"),
        f"全部 {len(programs)} 项端到端任务中，常规动态链接 Rust 发布版相对 Gordan 为 **{sizes}/{len(programs)}** 项不超过 1/10"
        f"（比值 {min_all_r:.2f}×–{max_all_r:.2f}×，最低项为{min_all_name} {min_all_r:.2f}×）。"
        f"{size_fixed_note}"
        f"五个固定任务中，Gordan 文件至多为 Rust 的 `s`、`z` 两种体积优化中较小者的十分之一的有 **{small}/{len(fixed)}** 项"
        f"（{min(small_ratios):.2f}×–{max(small_ratios):.2f}×）。"
        f"与直接调用 Linux 接口、同样无动态库依赖的 Rust `no_std` 对照时，有 **{nostd}/{len(fixed)}** 项达到同一目标"
        f"（`rust-nostd` 去符号字节数为{nostd_detail} 字节，比值 {min(nostd_ratios):.2f}×–{max(nostd_ratios):.2f}×）。",
        table(fixed, ("gordan", "rust", "rust-s", "rust-z", "rust-nostd"), "stripped_bytes", ratios=True),
        "## 优化的适用范围",
        "下表是同一 Gordan 源码、同一编译器在不同优化设置下的运行毫秒数。"
        "`--scalar` 仅作整组消融开关（同时禁用多项可选转换），不代表开发构建档，差值也不能单独归因于 SIMD 或单项优化。",
        table(programs, scalar, "run_ns"),
        f"- [周期扫描](benchmarks.md)的字节来自已知仿射移位公式。默认编译器会合并 64 次只读查询为共享直方图；"
        f"当周期内 256 个字节值均匀分布时（本输入长度 {scan_n:,}、周期 32,768、余数 {scan_rem} 字节），"
        "编译器甚至不填充完整周期，仅按 16 字节对齐填充余数前缀，并用闭式公式写入 256 桶后再统计余数字节"
        "（仅非均匀周期才填充至多一个周期）。不能把逻辑扫描字节数除以耗时当作内存带宽。\n"
        "- 素数筛的私有标记数组可按位存储，长距离置位操作能按缓存块合并执行。\n"
        "- 堆排序中，默认编译器在证明全部写入值可放入无符号 32 位后启用紧凑向量存储（`compact_vec`，每元素 4 字节而非对照的 8 字节 `i64`）；"
        "整数依赖链会改写为掩码移位递推（`shifted_loops`），但每一步仍受数据依赖限制，堆排序还受数据相关分支与访存制约。\n"
        "- [规模程序](scaling.md)由大量重复形状的单参数函数组成，默认构建能恢复循环（`reroll`）。"
        "实际项目的异构函数体、模块和调用关系会改变编译耗时与体积表现。",
        "[文件计数](streams.md)使用与周期扫描不同的非周期外部输入。默认配置可流式分块处理并按 CPU 能力选择指令集。"
        "`--sse2` 和 `--avx2` 分别设置指令集上限，标量配置会保留整份文件。单位为毫秒。",
        table(streams, (*scalar, "gordan-sse2", "gordan-avx2"), "run_ns"),
        *([note] if (note := _format_streams_rotation_note(streams_meta)) else []),
        "## 单线程矩阵乘法",
        f"采用 [rattle-bench 的公开规格](matmul.md)，矩阵边长 {kernel['n']}。"
        f"每项启动 {kernel['procs']} 个进程，每个进程预热至少一秒，测 {kernel['reps']} 次。"
        "下表为各进程中位数的中位数，单位为毫秒。仅计乘法内核，不计启动和生成输入。"
        "该组与上面的端到端运行分开统计。",
        table(kernels, (*PRIMARY, "gordan-scalar"), "kernel_ns"),
        f"按同一档比较，**{mm_pass}/{len(kernels)}** 项同时领先 Blood 和 Rattle 至少 10 倍。前两档存在显著的基线与指令集不对称："
        f"（1）Blood（`BLOOD_CPU={mm_blood_cpu}`）、Rust（`-C target-cpu={mm_rust_cpu}`）及三方 `optimized` 源码（`i32x8` / `micro_avx2`）"
        "均面向 256 位 AVX2 `i32`；Gordan 默认构建在支持的 CPU 上运行时派发 512 位指令，对 `naive` 调用行向量内核（AVX-512 `vpmulld`），"
        "对 `reordered` 与 `optimized` 调用批处理内核，并在运行时确认输入元素全部落入有符号 16 位范围（本规格为 0–999）后缩窄打包并启用 AVX-512 VNNI（`vpdpwssd`）或 AVX2 `vpmaddwd`；"
        f"（2）前两档中 Blood、Rattle 使用默认带溢出检查的源码（未选用上游 `-wrapping` 变体），本次 Rust 构建{mm_overflow_text}，"
        "而 Gordan 整数运算默认回绕，溢出检查会阻碍对照编译器的循环重排与自动向量化。"
        f"在三方均关闭热循环溢出检查并采用显式 SIMD 的 `optimized` 档，比值为 {mm_opt_ratios}（未达 10 倍门槛）。"
        "下表首列为 Gordan 毫秒数，其余列为速度倍数。",
        table(kernels, (*PRIMARY, "gordan-scalar"), "kernel_ns", ratios=True),
        "## 单线程文本编辑距离",
        f"按[公开规格](edit-distance.md)生成 {edit_protocol['n']} 段四字符表文本，长度为 100 至 500。"
        f"每轮计算所有两两组合，共涉及 {texts['input']['expected_work']:,} 个动态规划单元，"
        f"距离总和为 {texts['input']['expected_checksum']:,}。每档启动 {edit_protocol['procs']} 个进程，"
        f"每个进程预热至少一秒后测 {edit_protocol['reps']} 次。下表为各进程中位数的中位数，单位为毫秒。",
        table(distance, (*PRIMARY, "gordan-scalar"), "edit_ns"),
        f"按同一档比较，**{ed_pass}/{len(distance)}** 项同时领先 Blood 和 Rattle 至少 10 倍。{ed_slower_text}"
        f"前两档使用相同递推，但 Gordan 表项为 32 位且算术回绕，三方对照为 64 位表项并检查溢出"
        f"（Blood/Rattle 未用 `-wrapping` 变体，本次 Rust {ed_overflow_text}）；"
        "另外在 `tworow` 档中 Blood 与 Rattle 每行逐元素复制数组，Gordan 与 Rust 交换行引用。"
        f"{edit_opt_sentence}下表首列为 Gordan 毫秒数，其余列为速度倍数。",
        table(distance, (*PRIMARY, "gordan-scalar"), "edit_ns", ratios=True),
        "## 子串查找",
        "对[同一批原始字节](find.md)查出全部匹配位置，包含重叠匹配。三种输入复用同一组可执行文件。"
        f"Gordan 调用标准库 `str_find`（{find_strategy_desc}）；"
        f"对照源码固定筛选首尾字节，且 Blood（`BLOOD_CPU={find_blood_cpu}`）与 Rust（`-C target-cpu={find_rust_cpu}`）目标指令集上限不同。"
        "单位为毫秒，包含启动、读取数据及查询、打印全部偏移量。该组与前六项端到端任务分开统计；单轮构建耗时与体积另记于原始 JSON。",
        table(search, (*PRIMARY, "gordan-scalar"), "find_ns"),
        f"三种输入中，**{find_pass}/{len(search)}** 种同时领先 Blood 和 Rattle 至少 10 倍。{find_missed_text}"
        "下表首列为 Gordan 毫秒数，其余列为速度倍数。",
        table(search, (*PRIMARY, "gordan-scalar"), "find_ns", ratios=True),
        "## 同一份 Gordan 源码的三种后端",
        f"在 Linux x86-64 上比较[原生直出、LLVM 和 C](backend-bench.md)。"
        f"后两种通过 Zig {builds['tools']['zig']['version']} 优化并静态链接 musl。"
        "为每种方式先预构建一次，再测 3 次，保留 Zig 缓存。上文跨语言编译速度与体积特征仅针对默认原生直出后端。"
        "下表为构建耗时中位数，单位为毫秒。原生列使用默认的单文件命令。",
        table(backends, ("native", "llvm", "c"), "backend_build_ns"),
        "第一项任务的首次 LLVM 预构建用时 "
        f"{builds['workloads'][next(iter(fixed))]['samples']['llvm']['preflight']['build_ns']/1e9:.2f} 秒，"
        "包含首次准备目标库，未计入中位数。原始记录也包含显式选择原生后端的耗时，每轮确认两种原生命令的二进制相同。",
        "运行每个后端的实际产物，每项预热一次，再测 11 次，取完整进程耗时的中位数，单位为毫秒。",
        table(backends, ("native", "llvm", "c"), "backend_run_ns"),
        "直接构建得到的可执行文件大小，单位为字节，不再额外去符号。",
        table(backends, ("native", "llvm", "c"), "backend_bytes"),
        *_render_supplemental_markdown(supplemental, scale_data, scale_meta),
        "## 复核数据",
        f"本机为 {machine['cpu']}，系统为 `{machine['platform']}`。{affinity_note(machine)}"
        f"七组采集开始时间分别为 {', '.join(d['machine']['utc'][:19] for d, _ in datasets)} UTC。"
        "工具按轮次交错运行，保留全部计时，不减去空进程耗时。共享环境的调度噪声对亚毫秒样本尤其明显。"
        f"全部基准仅覆盖 Linux x86-64 本机直出与执行；跨目标验证分别处于本机、模拟器/兼容层（QEMU、Wine、FreeBSD QEMU TCG、Node WASI）与仅格式/链接检查（macOS Mach-O），详见[平台与测试范围](targets.md)。{supp_note}{outlier_note}",
        "\n".join([
            f"- [固定任务原始数据](../bench/results/linux-x86_64.json)每个配置构建 {p['builds']} 次，预热 {p['warmups']} 次，运行 {p['runs']} 次。",
            f"- [文件计数原始数据](../bench/results/streams.json)每个配置构建 {s['builds']} 次，预热 {s['warmups']} 次，运行 {s['runs']} 次。",
            f"- [规模原始数据](../bench/results/scaling.json)每个配置构建 {c['builds']} 次，每次运行 4 组输入核对输出，不记录该组运行耗时。",
            "- [矩阵原始数据](../bench/results/matmul.json)含每次进程输出、输入校验值与上游源码摘要。",
            "- [编辑距离原始数据](../bench/results/edit-distance.json)另含每次核对的工作量与距离总和。",
            "- [子串查找原始数据](../bench/results/find.json)包含每条查询及预期偏移，每项预热一次、运行 11 次。",
            "- [三个后端原始数据](../bench/results/backends.json)包含首次构建、热缓存构建、运行和体积数据。",
            *supp_links,
        ]),
        f"编译器 `bin/gordanc` 的 SHA-256 为 `{tools['gordan']['gordanc_sha256']}`，"
        f"启动器 `bin/gordan` 的 SHA-256 为 `{tools['gordan']['sha256']}`。"
        "Rattle 使用与上游对应提交匹配的非官方预编译包，并以 `--unproved` 构建（跳过证明）。"
        "矩阵与编辑距离套件运行及构建均固定 `THREADS=1`、`BLOOD_THREADS=1`、`BLOOD_JOBS=1`。"
        "下表从原始 JSON 汇总各配置实际使用的版本与构建参数（含已收录补充轨的实测 ELF 调试节证据），来源和复现步骤见[对照环境](comparators.md)。",
        tool_options_table(tools, matmul_meta["tools"], supplemental),
        "从仓库根目录运行 `python3 tools/bench_report.py --check` 可重建输入及参考输出，并核对七组（以及同目录中已收录的任何补充编译对照 JSON）的样本、中位数、脚本、源码清单、本报告及 HTML 模板渲染；"
        "当默认 `build/benchmarks.html` 存在于本地（或显式传入 `--html-out` / `--require-html`）时，也会同步校验 HTML 与当前渲染输出完全一致"
        "（SDK 发行包默认不含本地派生的 `build/benchmarks.html`，全新解包或只读 SDK 中缺省时不会因缺失该本地派生文件而报错；若改写了 `--markdown-out` 而未指定 `--html-out`/`--require-html`，则仅校验指定的 Markdown 与模板可渲染性）。"
        "加 `--require-local` 还会核对本地编译器与启动器，并重新编译各档 Gordan 程序（含 `gordan build -g` 时的真实 DWARF 核验），核对每轮记录的 ELF 大小与 SHA-256。"
        "运行 `python3 tools/bench_report.py` 可从原始 JSON 重新生成本报告及 `build/benchmarks.html`。"
        "这些检查只能发现不一致，不能替代在目标机器上复测。",
    ]
    return "\n\n".join(docs) + "\n"


def _supplemental_html_payload(supplemental, scale_meta=None):
    payload = {}
    for key, item in (supplemental or {}).items():
        doc = item["report"]
        meta = item["meta"] or {}
        cg = meta.get("cgroup_before") or {}
        sizes = [str(s) for s in doc["protocol"]["workload_order"]]
        cc_bytes = _matching_gordanc_bytes(doc, meta)
        max_input_note = ""
        if sizes:
            max_s = max(sizes, key=int)
            gd_bytes = doc["workloads"][max_s]["files"].get("main.gd", {}).get("bytes")
            if gd_bytes is not None:
                if cc_bytes is not None:
                    total = gd_bytes + cc_bytes
                    max_input_note = (
                        f"最大规模 {int(max_s):,} 函数合计 {total:,} B"
                        f"（{total / (1024 * 1024):.2f} MiB / {total / 1_000_000:.2f} MB）"
                    )
                else:
                    max_input_note = (
                        f"最大规模 {int(max_s):,} 函数 main.gd {gd_bytes:,} B"
                        f"（{gd_bytes / (1024 * 1024):.2f} MiB / {gd_bytes / 1_000_000:.2f} MB）"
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
            "cpuset": cg.get("cpuset_effective", "未附元文件"),
            "hypervisor": cg.get("hypervisor", "unknown"),
            "quota": cg.get("effective_quota_cpus", "未附元文件"),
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
    scan_runs = fixed_meta["workloads"]["scan"]["samples"]["gordan"]["run_ns"]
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
    parser.add_argument("--require-local", action="store_true", help="also check toolchain hashes and rebuild the measured Gordan programs")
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
