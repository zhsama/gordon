"""Single-CPU pinned, fixed warmup + fully interleaved benchmark executor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from . import SCHEMA_VERSION, __version__
from .aggregate import build_section_summaries, finalize_group_comparisons
from .disclosures import collect_case_disclosures, detect_disclosure_profile_for_report
from .host_probe import (
    SingleRunResult,
    build_child_env,
    diff_host_telemetry,
    ensure_exec_probe,
    machine_info,
    probe_startup_reference,
    read_host_telemetry,
    run_once,
)
from .sanitize import PathSanitizer
from .schema import CaseEntry, OutputCheckSpec, sha256_file, sha256_path
from .stats import summarize_ns

HERE = Path(__file__).resolve().parent
SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
FLOAT_TOKEN_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


@dataclass
class RunConfig:
    mode: str = "smoke"  # "smoke" | "formal"
    cpu: int | None = None
    warmups: int = 1
    runs: int = 3
    adaptive_runs: bool = False  # Strictly forbidden in formal mode!
    startup_probe_runs: int = 9
    tie_rel_pct: float = 3.0
    noise_iqr_mult: float = 2.0
    short_task_ms: float = 50.0
    very_short_task_ms: float = 10.0
    startup_overhead_warn_pct: float = 10.0
    noise_iqr_warn_pct: float = 5.0
    noise_mad_warn_pct: float = 3.0
    run_non_comparable: bool = False
    use_c_probe: bool = True
    isolated_home: Path | None = None
    isolated_tmp: Path | None = None
    gordon_sdk_dir: Path | None = None
    gordon_source_rev: str | None = None


def _safe_slug(text: str) -> str:
    return SAFE_NAME_RE.sub("_", text.strip()).strip("_") or "unnamed"


def _rotate(items: list[Any], offset: int) -> list[Any]:
    if not items:
        return []
    k = offset % len(items)
    return items[k:] + items[:k]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _preview_bytes(data: bytes, limit: int = 200) -> str:
    if not data:
        return ""
    sample = data[:4096]
    non_text = sum(1 for b in sample if b == 0 or (b < 9) or (13 < b < 32) or b == 127)
    is_bad_utf8 = False
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError:
        is_bad_utf8 = True
    if b"\x00" in sample or is_bad_utf8 or (sample and non_text / len(sample) > 0.10):
        hdr_end = nl_count = 0
        for idx, b in enumerate(data[:64]):
            if b == 10:
                nl_count += 1
                hdr_end = idx + 1
                if nl_count == 2:
                    break
            elif not (32 <= b < 127 or b in (9, 13)):
                break
        hdr = data[:hdr_end].decode("ascii", errors="ignore").replace("\n", "\\n") if hdr_end else ""
        hdr_note = f", header='{hdr}'" if hdr else ""
        return f"[binary {len(data)} B{hdr_note}, sha256={_sha256_bytes(data)[:16]}...]"
    text = data[:limit].decode("utf-8", errors="replace")
    return text + (f"... <+{len(data) - limit} bytes>" if len(data) > limit else "")


def check_output_match(actual: bytes, expected: bytes, spec: OutputCheckSpec) -> tuple[bool, str]:
    mode = spec.mode
    if mode == "exact":
        return (actual == expected), (
            "exact_match" if actual == expected else f"exact_mismatch (got {len(actual)} B vs expected {len(expected)} B)"
        )
    if mode == "stdout_sha256":
        a_h, e_h = _sha256_bytes(actual), _sha256_bytes(expected)
        return (a_h == e_h), ("sha256_match" if a_h == e_h else f"sha256_mismatch ({a_h[:12]} != {e_h[:12]})")
    a_txt = actual.decode("utf-8", errors="replace").replace("\r\n", "\n")
    e_txt = expected.decode("utf-8", errors="replace").replace("\r\n", "\n")
    if mode == "normalized_ws":
        an = "\n".join(line.rstrip() for line in a_txt.splitlines()).strip()
        en = "\n".join(line.rstrip() for line in e_txt.splitlines()).strip()
        return (an == en), ("normalized_ws_match" if an == en else "normalized_ws_mismatch")
    if mode == "unordered_lines":
        ok = sorted(a_txt.splitlines()) == sorted(e_txt.splitlines())
        return ok, ("unordered_lines_match" if ok else "unordered_lines_mismatch")
    if mode == "float_tol":
        at, et = a_txt.split(), e_txt.split()
        if len(at) != len(et):
            return False, f"float_tol_token_count_mismatch ({len(at)} != {len(et)})"
        for i, (x, y) in enumerate(zip(at, et)):
            if x == y:
                continue
            if FLOAT_TOKEN_RE.match(x) and FLOAT_TOKEN_RE.match(y):
                xv, yv = float(x), float(y)
                if math.isnan(xv) or math.isnan(yv):
                    return False, f"float_tol_nan at token {i}"
                tol = max(spec.abs_tol, spec.rel_tol * max(abs(xv), abs(yv)))
                if abs(xv - yv) > tol:
                    return False, f"float_tol_exceeded at token {i}: {xv} vs {yv}"
            else:
                return False, f"float_tol_text_mismatch at token {i}: {x!r} vs {y!r}"
        return True, f"float_tol_match (rel={spec.rel_tol}, abs={spec.abs_tol})"
    if mode == "regex":
        ok = re.search(spec.pattern or e_txt, a_txt) is not None
        return ok, ("regex_match" if ok else "regex_mismatch")
    return False, f"unsupported output_check mode {mode!r}"


def _hash_entry_inputs(entry: CaseEntry) -> dict[str, Any]:
    info: dict[str, Any] = {
        "binary_sha256": None,
        "binary_bytes": None,
        "binary_kind": None,
        "argv_args": list(entry.argv[1:]) if entry.argv else [],
        "stdin_sha256": None,
        "stdin_bytes": None,
        "external_inputs": [],
        "sources": [],
    }
    if entry.argv:
        exe = Path(entry.argv[0])
        if exe.is_file():
            info["binary_sha256"] = sha256_file(exe)
            info["binary_bytes"] = exe.stat().st_size
            try:
                head = exe.read_bytes()[:4]
                info["binary_kind"] = "ELF" if head == b"\x7fELF" else ("script" if head.startswith(b"#!") else "other")
            except OSError:
                info["binary_kind"] = "unknown"
    if entry.stdin:
        sp = Path(entry.stdin)
        if sp.is_file():
            info["stdin_sha256"] = sha256_file(sp)
            info["stdin_bytes"] = sp.stat().st_size
    for ext in entry.external_inputs:
        ep = Path(ext.path)
        info["external_inputs"].append({
            "name": ep.name,
            "path": ext.path,
            "sha256": sha256_file(ep) if ep.is_file() else None,
            "bytes": ep.stat().st_size if ep.is_file() else None,
        })
    srcs = entry.source if isinstance(entry.source, list) else ([entry.source] if isinstance(entry.source, str) and entry.source else [])
    for src in srcs:
        p = Path(src)
        rec = sha256_path(p)
        rec["name"] = p.name
        rec["path"] = src
        info["sources"].append(rec)
    return info


def _load_expected(entry: CaseEntry) -> tuple[bytes | None, str | None]:
    if entry.expected_stdout is not None:
        raw = entry.expected_stdout.encode("utf-8")
        return raw, _sha256_bytes(raw)
    if entry.expected_stdout_file and Path(entry.expected_stdout_file).is_file():
        raw = Path(entry.expected_stdout_file).read_bytes()
        return raw, _sha256_bytes(raw)
    if entry.expected_stdout_sha256:
        return None, entry.expected_stdout_sha256.lower()
    return None, None


def _runner_hashes() -> dict[str, str]:
    return {p.name: sha256_file(p) for p in sorted(HERE.iterdir()) if p.is_file() and p.suffix in (".py", ".c")}


def _detect_gordon_identity(sdk_dir: Path | None, source_rev: str | None) -> dict[str, Any]:
    """Identify tested Gordon SDK compiler binaries by SHA-256 without hardcoding machine paths."""
    g_bin = (sdk_dir / "bin/gordon") if sdk_dir else None
    gc_bin = (sdk_dir / "bin/gordonc") if sdk_dir else None
    return {
        "gordon_sha256": sha256_file(g_bin) if g_bin and g_bin.is_file() else None,
        "gordonc_sha256": sha256_file(gc_bin) if gc_bin and gc_bin.is_file() else None,
        "gordon_source_git_sha": source_rev,
        "identity_note": (
            "Canonical Gordon identity is the tested SDK binary SHA-256 pair (gordon / gordonc) "
            "plus the post-rename source Git SHA. Pre-rename workspace SHA 118a15c2... in early manifests "
            "is superseded by these digests."
        ),
    }


def _participant_dict(entry: CaseEntry) -> dict[str, Any]:
    p = entry.participant
    return {
        "participant_id": p.participant_id, "display_name": p.display_name,
        "canonical_language": p.canonical_language, "raw_language": entry.language,
        "backend": p.backend, "backend_description": p.backend_description,
        "role": p.role, "is_gordon": p.is_gordon, "is_gordon_native": p.is_gordon_native,
        "version_label": p.version_label,
    }


def execute_suite(
    entries: list[CaseEntry],
    output_dir: Path,
    config: RunConfig,
    sanitizer: PathSanitizer,
) -> dict[str, Any]:
    """Execute validated entries with strict formal invariants, verification, and sanitization."""
    if config.cpu is not None:
        os.sched_setaffinity(0, {config.cpu})
    affinity = sorted(os.sched_getaffinity(0))

    if config.mode == "formal":
        if len(affinity) != 1:
            raise RuntimeError(f"formal mode requires pinning to 1 CPU (current affinity={affinity}); pass --cpu <N>")
        if not config.use_c_probe:
            raise RuntimeError("formal mode requires C exec_probe (--no-c-probe is forbidden; Python wait4 inflates RSS floor to ~27 MiB)")
        if config.adaptive_runs:
            raise RuntimeError("formal mode forbids --adaptive-runs; use fixed warmups (>=2) and runs (>=11)")
        if config.warmups < 2 or config.runs < 11:
            raise RuntimeError(
                f"formal mode requires fixed warmups >= 2 and runs >= 11 (got warmups={config.warmups}, runs={config.runs})"
            )

    output_dir.mkdir(parents=True, exist_ok=True)
    outputs_root = output_dir / "outputs"
    outputs_root.mkdir(parents=True, exist_ok=True)
    isolated_home = config.isolated_home or (output_dir / ".isolated_home")
    isolated_tmp = config.isolated_tmp or (output_dir / ".isolated_tmp")
    isolated_home.mkdir(parents=True, exist_ok=True)
    isolated_tmp.mkdir(parents=True, exist_ok=True)

    runner_hashes_before = _runner_hashes()
    utc_iso = datetime.now(timezone.utc).isoformat()

    with tempfile.TemporaryDirectory(prefix="ubench-", dir=str(isolated_tmp)) as scratch_str:
        scratch = Path(scratch_str)
        probe_bin, probe_info = ensure_exec_probe(isolated_tmp, config.use_c_probe)
        if config.mode == "formal" and probe_bin is None:
            raise RuntimeError(
                f"formal mode requires compiled C exec_probe (Python wait4 inflates child RSS to ~27 MiB): {probe_info}"
            )
        startup_probe = probe_startup_reference(
            config.startup_probe_runs, isolated_home, isolated_tmp, scratch, probe_bin
        )
        startup_med_ns = startup_probe.get("stats", {}).get("median_ns") or 0.0

        tier_c: list[dict[str, Any]] = []
        local_entries: list[CaseEntry] = []
        for e in entries:
            if e.tier == "C":
                tier_c.append({
                    "suite": e.suite, "case": e.case, "participant": _participant_dict(e),
                    "kind": e.kind, "variant_id": e.variant_id, "version": e.version,
                    "revision": e.revision, "origin_url": e.origin_url,
                    "upstream_claimed_ms": e.upstream_claimed_ms,
                    "upstream_host_note": e.upstream_host_note,
                    "reason": e.reason or "Tier C cross-host reference; never ranked locally",
                })
            else:
                local_entries.append(e)

        grouped: dict[tuple[str, str, str, str], list[CaseEntry]] = {}
        group_order: list[tuple[str, str, str, str]] = []
        for e in local_entries:
            if e.group_key not in grouped:
                grouped[e.group_key] = []
                group_order.append(e.group_key)
            grouped[e.group_key].append(e)

        group_results: list[dict[str, Any]] = []
        for gkey in group_order:
            suite, case, kind, variant_id = gkey
            g_slug = _safe_slug(f"{suite}__{case}__{kind}" + (f"__{variant_id}" if variant_id else ""))
            g_res = _execute_group(
                suite=suite, case=case, kind=kind, variant_id=variant_id, group_slug=g_slug,
                entries=grouped[gkey], config=config, affinity=affinity,
                outputs_root=outputs_root, isolated_home=isolated_home, isolated_tmp=isolated_tmp,
                scratch=scratch, probe_bin=probe_bin, startup_med_ns=startup_med_ns, output_dir=output_dir,
            )
            group_results.append(g_res)

    runner_intact = runner_hashes_before == _runner_hashes()
    sections = build_section_summaries(
        group_results,
        tie_rel_pct=config.tie_rel_pct,
        noise_iqr_mult=config.noise_iqr_mult,
        high_noise_iqr_pct=config.noise_iqr_warn_pct,
    )

    gordon_id = _detect_gordon_identity(config.gordon_sdk_dir, config.gordon_source_rev)
    disc_profile = detect_disclosure_profile_for_report({"gordon_identity": gordon_id, "groups": group_results})
    raw_report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": __version__,
        "disclosure_profile": disc_profile,
        "mode": config.mode,
        "is_formal": config.mode == "formal",
        "disclaimer": (
            "SMOKE / TOOL VERIFICATION RUN — NOT FOR FORMAL BENCHMARK RANKING"
            if config.mode != "formal"
            else "Formal pinned single-core local measurement (default OS ASLR & privileges)"
        ),
        "machine": machine_info(affinity, probe_info, utc_iso),
        "gordon_identity": gordon_id,
        "probe": probe_info,
        "startup_overhead_probe": startup_probe,
        "protocol": {
            "mode": config.mode,
            "pinned_cpus": affinity,
            "warmups": config.warmups,
            "runs": config.runs,
            "adaptive_runs": False if config.mode == "formal" else config.adaptive_runs,
            "order": "deterministic left-rotation by round index across all participants in each group",
            "clock": "CLOCK_MONOTONIC_RAW" if probe_info.get("rss_method") == "c_exec_probe_wait4" else "perf_counter_ns",
            "startup_subtraction": False,
            "aslr_policy": "default OS ASLR & privileges preserved",
            "tie_rule": {
                "rel_pct": config.tie_rel_pct,
                "noise_iqr_mult": config.noise_iqr_mult,
                "high_noise_iqr_pct": config.noise_iqr_warn_pct,
                "formula": (
                    f"anchor-bounded non-chaining across all ranks: tie if |med_A - med_B| <= {config.tie_rel_pct}% * min, "
                    f"or within {config.noise_iqr_mult}*max(IQR) when both sides IQR% <= {config.noise_iqr_warn_pct}%; "
                    f"one-sided high-noise overlap > {config.tie_rel_pct}% is marked uncertain (never auto-tied =1)"
                ),
            },
            "short_task_ms": config.short_task_ms,
            "very_short_task_ms": config.very_short_task_ms,
            "startup_overhead_warn_pct": config.startup_overhead_warn_pct,
            "noise_iqr_warn_pct": config.noise_iqr_warn_pct,
            "noise_mad_warn_pct": config.noise_mad_warn_pct,
        },
        "runner_sha256": runner_hashes_before,
        "runner_intact": runner_intact,
        "sections": sections,
        "workload_disclosures": collect_case_disclosures(group_results),
        "groups": group_results,
        "tier_c_upstream_references": tier_c,
    }
    return sanitizer.sanitize_obj(raw_report)


def _execute_group(
    *,
    suite: str, case: str, kind: str, variant_id: str, group_slug: str,
    entries: list[CaseEntry], config: RunConfig, affinity: list[int],
    outputs_root: Path, isolated_home: Path, isolated_tmp: Path,
    scratch: Path, probe_bin: Path | None, startup_med_ns: float, output_dir: Path,
) -> dict[str, Any]:
    records: dict[str, dict[str, Any]] = {}
    runnable: list[CaseEntry] = []
    pre_hashes: dict[str, dict[str, Any]] = {}
    expected_map: dict[str, tuple[bytes | None, str | None]] = {}
    raw_first_stdout: dict[str, bytes] = {}

    for entry in entries:
        pid = entry.participant.participant_id
        hashes = _hash_entry_inputs(entry)
        pre_hashes[pid] = hashes
        exp_bytes, exp_sha = _load_expected(entry)
        expected_map[pid] = (exp_bytes, exp_sha)

        flags: list[str] = []
        disq: list[str] = []
        if kind == "variant":
            flags.append("VARIANT_ENTRY")
        if entry.participant.is_gordon and not entry.participant.is_gordon_native:
            flags.append("AUXILIARY_BACKEND")
        if entry.participant.role == "historical":
            flags.append("HISTORICAL_REPRO_VERSION")
        if entry.participant.role == "diagnostic":
            flags.append("DIAGNOSTIC_RUN")
        if entry.participant.role == "reference":
            flags.append("REFERENCE_BASELINE")
        if entry.work_class != "standard":
            flags.append(f"WORK:{entry.work_class.upper()}")
        if entry.hw_tier:
            flags.append(f"HW_TIER:{entry.hw_tier.upper()}")
        if entry.exclude_from_ranking:
            flags.append("UNRANKED_CAVEAT")
        if entry.source_tag and entry.reported_version and entry.source_tag.lstrip("v") != entry.reported_version.lstrip("v"):
            flags.append("VERSION_SELF_REPORT_MISMATCH")
        if entry.declared_binary_sha256 and hashes["binary_sha256"] and hashes["binary_sha256"] != entry.declared_binary_sha256:
            flags.append("DECLARED_BINARY_SHA256_MISMATCH")
            disq.append("DECLARED_BINARY_SHA256_MISMATCH")
        if entry.declared_source_sha256 and hashes["sources"]:
            s0 = hashes["sources"][0].get("sha256")
            if s0 and s0 != entry.declared_source_sha256:
                flags.append("DECLARED_SOURCE_SHA256_MISMATCH")
                disq.append("DECLARED_SOURCE_SHA256_MISMATCH")

        can_run = True
        if kind == "non_comparable":
            disq.append(f"NON_COMPARABLE: {entry.reason or 'marked non_comparable'}")
            flags.append("NON_COMPARABLE")
            can_run = config.run_non_comparable and bool(entry.argv) and Path(entry.argv[0]).is_file()
        elif not entry.argv or not Path(entry.argv[0]).is_file() or not os.access(entry.argv[0], os.X_OK):
            disq.append("MISSING_BINARY")
            flags.append("MISSING_BINARY")
            can_run = False
        elif not entry.cwd or not Path(entry.cwd).is_dir():
            disq.append("MISSING_CWD")
            flags.append("MISSING_CWD")
            can_run = False
        elif entry.stdin and not Path(entry.stdin).is_file():
            disq.append("MISSING_STDIN")
            flags.append("MISSING_STDIN")
            can_run = False

        records[pid] = {
            "participant": _participant_dict(entry),
            "raw_case": entry.raw_case,
            "tier": entry.tier, "semantic_tier": entry.semantic_tier, "track": entry.track,
            "kind": entry.kind, "variant_id": entry.variant_id, "raw_variant": entry.raw_variant,
            "work_class": entry.work_class, "hw_tier": entry.hw_tier,
            "work_tag": entry.work_tag, "work_note": entry.work_note,
            "exclude_from_ranking": entry.exclude_from_ranking,
            "unranked_reason": entry.unranked_reason,
            "version": entry.version, "source_tag": entry.source_tag,
            "reported_version": entry.reported_version, "compiler_version": entry.compiler_version,
            "revision": entry.revision, "flags_str": entry.flags,
            "license": entry.license, "origin_url": entry.origin_url,
            "notes": entry.notes, "reason": entry.reason, "threads": entry.threads,
            "argv": entry.argv, "argv_args": hashes["argv_args"],
            "cwd": entry.cwd, "env": entry.env, "stdin": entry.stdin, "source": entry.source,
            "output_check": entry.output_check.to_dict(),
            "hashes": hashes,
            "expected_stdout_sha256": exp_sha, "expected_stdout_bytes": entry.expected_stdout_bytes,
            "warmup_runs": [], "runs": [],
            "raw_wall_ns": [], "raw_maxrss_kib": [], "raw_minflt": [],
            "stats": summarize_ns([]), "median_ms": None,
            "peak_rss_kib": None, "peak_rss_mib": None, "median_minflt": None,
            "output_archive": None, "stdout_sha256": None, "stdout_bytes": None,
            "stdout_preview": None, "stderr_bytes": None, "stderr_preview": None,
            "self_check_ok": None, "self_check_detail": None, "deterministic_stdout": True,
            "equivalence_status": "not_run", "equivalence_detail": None,
            "flags": flags, "disqualified_reasons": disq,
            "measured_valid": False, "valid_for_ranking": False,
            "rank": None, "vs_gordon_native": None,
        }
        if can_run:
            runnable.append(entry)

    group_warmups = 0 if kind == "non_comparable" else config.warmups
    group_runs = 1 if kind == "non_comparable" else config.runs

    pre_tel = read_host_telemetry(affinity)
    if runnable:
        aborted_pids: set[str] = set()
        for r_idx in range(-group_warmups, group_runs):
            is_warmup = r_idx < 0
            active = [e for e in runnable if e.participant.participant_id not in aborted_pids]
            if not active:
                break
            for pos, entry in enumerate(_rotate(active, r_idx)):
                pid = entry.participant.participant_id
                res, ok = _run_and_record(
                    entry=entry, rec=records[pid],
                    round_index=r_idx, order_position=pos, is_warmup=is_warmup,
                    expected=expected_map[pid],
                    raw_first_stdout=raw_first_stdout, outputs_root=outputs_root,
                    group_slug=group_slug, isolated_home=isolated_home,
                    isolated_tmp=isolated_tmp, scratch=scratch, probe_bin=probe_bin, output_dir=output_dir,
                )
                # Skip remaining rounds for timed-out or failed/mismatched entries (recorded & disqualified).
                if res.timed_out or res.exit_code != 0 or not ok:
                    aborted_pids.add(pid)
    post_tel = read_host_telemetry(affinity)
    host_tel = diff_host_telemetry(pre_tel, post_tel)

    # Post-run integrity verification (binary, source, stdin, shared read-only fixtures).
    for entry in runnable:
        pid = entry.participant.participant_id
        rec = records[pid]
        post_h = _hash_entry_inputs(entry)
        if post_h["binary_sha256"] != pre_hashes[pid]["binary_sha256"]:
            rec["flags"].append("BINARY_CHANGED_DURING_RUN")
            rec["disqualified_reasons"].append("BINARY_CHANGED_DURING_RUN")
        if post_h["stdin_sha256"] != pre_hashes[pid]["stdin_sha256"]:
            rec["flags"].append("STDIN_CHANGED_DURING_RUN")
            rec["disqualified_reasons"].append("STDIN_CHANGED_DURING_RUN")
        if post_h["external_inputs"] != pre_hashes[pid]["external_inputs"]:
            rec["flags"].append("EXTERNAL_INPUT_CHANGED_DURING_RUN")
            rec["disqualified_reasons"].append("EXTERNAL_INPUT_CHANGED_DURING_RUN")
        if post_h["sources"] != pre_hashes[pid]["sources"]:
            rec["flags"].append("SOURCE_CHANGED_DURING_RUN")
            rec["disqualified_reasons"].append("SOURCE_CHANGED_DURING_RUN")

    equiv_summary = _resolve_equivalence(entries, records, expected_map, raw_first_stdout)

    # Finalize stats: STRICTLY suppress scores on failed/mismatched entries (point ⑤!).
    for entry in entries:
        pid = entry.participant.participant_id
        rec = records[pid]
        eq_ok = rec["equivalence_status"] in (
            ("pass", "consensus_pass") if config.mode == "formal" else ("pass", "consensus_pass", "unchecked_single_impl")
        )
        if config.mode == "formal" and rec["equivalence_status"] == "unchecked_single_impl":
            rec["disqualified_reasons"].append("MISSING_ORACLE_IN_FORMAL_MODE")
            rec["flags"].append("MISSING_ORACLE_IN_FORMAL_MODE")

        all_runs_ok = bool(rec["runs"]) and all(r["ok"] for r in rec["runs"])
        if kind != "non_comparable" and all_runs_ok and eq_ok and not rec["disqualified_reasons"]:
            wall_list = [r["wall_ns"] for r in rec["runs"]]
            rss_list = [r["maxrss_kib"] for r in rec["runs"] if r["maxrss_kib"] is not None]
            flt_list = [r["minflt"] for r in rec["runs"] if r["minflt"] is not None]
            rec["raw_wall_ns"] = wall_list
            rec["raw_maxrss_kib"] = rss_list
            rec["raw_minflt"] = flt_list
            st = summarize_ns(wall_list)
            rec["stats"] = st
            med_ns = st["median_ns"]
            rec["median_ms"] = (med_ns / 1e6) if med_ns is not None else None
            if rss_list:
                med_rss = sorted(rss_list)[len(rss_list) // 2]
                rec["peak_rss_kib"] = med_rss
                rec["peak_rss_mib"] = round(med_rss / 1024.0, 3)
            if flt_list:
                rec["median_minflt"] = sorted(flt_list)[len(flt_list) // 2]

            if len(wall_list) < 5 or config.mode != "formal":
                rec["flags"].append("SMOKE_OR_LOW_SAMPLE")
            if med_ns is not None:
                med_ms = med_ns / 1e6
                if med_ms < config.very_short_task_ms:
                    rec["flags"].append("VERY_SHORT_TASK_LT_10MS")
                elif med_ms < config.short_task_ms:
                    rec["flags"].append("SHORT_TASK_LT_50MS")
                if startup_med_ns > 0 and (startup_med_ns / med_ns * 100.0) >= config.startup_overhead_warn_pct:
                    rec["flags"].append("STARTUP_OVERHEAD_HIGH")
            if (st["iqr_pct"] or 0.0) > config.noise_iqr_warn_pct or (st["mad_pct"] or 0.0) > config.noise_mad_warn_pct:
                rec["flags"].append("HIGH_NOISE")
            for hflag in host_tel["flags"]:
                rec["flags"].append(hflag)

            rec["measured_valid"] = True
            rec["valid_for_ranking"] = not entry.exclude_from_ranking
        else:
            # Failed / output-mismatched / non-comparable entries NEVER emit timing scores!
            rec["raw_wall_ns"] = []
            rec["raw_maxrss_kib"] = []
            rec["raw_minflt"] = []
            rec["stats"] = summarize_ns([])
            rec["median_ms"] = None
            rec["measured_valid"] = False
            rec["valid_for_ranking"] = False

    group_obj: dict[str, Any] = {
        "suite": suite,
        "case": case,
        "track": next((e.track for e in entries if e.track), None),
        "kind": kind,
        "variant_id": variant_id,
        "group_slug": group_slug,
        "warmups": group_warmups,
        "runs": group_runs,
        "host_telemetry": host_tel,
        "equivalence": equiv_summary,
        "entries": [records[e.participant.participant_id] for e in entries],
    }
    finalize_group_comparisons(
        group_obj,
        tie_rel_pct=config.tie_rel_pct,
        noise_iqr_mult=config.noise_iqr_mult,
        high_noise_iqr_pct=config.noise_iqr_warn_pct,
    )
    return group_obj


def _run_and_record(
    *,
    entry: CaseEntry, rec: dict[str, Any], round_index: int, order_position: int, is_warmup: bool,
    expected: tuple[bytes | None, str | None], raw_first_stdout: dict[str, bytes],
    outputs_root: Path, group_slug: str, isolated_home: Path, isolated_tmp: Path,
    scratch: Path, probe_bin: Path | None, output_dir: Path,
) -> tuple[SingleRunResult, bool]:
    pid = entry.participant.participant_id
    res = run_once(
        argv=entry.argv, cwd=entry.cwd or str(isolated_tmp),
        env=build_child_env(entry.env, isolated_home, isolated_tmp),
        stdin_path=entry.stdin, timeout_sec=entry.timeout_sec,
        scratch_dir=scratch, probe_bin=probe_bin,
    )
    out_sha, err_sha = _sha256_bytes(res.stdout), _sha256_bytes(res.stderr)

    run_ok = (res.exit_code == 0) and (not res.timed_out)
    run_note = "ok"
    if res.timed_out:
        run_note = f"TIMEOUT ({entry.timeout_sec}s)"
        if not any(r.startswith("TIMEOUT") for r in rec["disqualified_reasons"]):
            rec["disqualified_reasons"].append(run_note)
            rec["flags"].append("TIMEOUT")
    elif res.exit_code != 0:
        run_note = f"NONZERO_EXIT ({res.exit_code})"
        if not any(r.startswith("NONZERO_EXIT") for r in rec["disqualified_reasons"]):
            rec["disqualified_reasons"].append(run_note)
            rec["flags"].append("NONZERO_EXIT")

    out_dir = outputs_root / group_slug / _safe_slug(pid)
    tag = f"{'warmup' if is_warmup else 'run'}_{round_index}"
    if res.stderr:
        if "NONEMPTY_STDERR" not in rec["flags"]:
            rec["flags"].append("NONEMPTY_STDERR")
        if res.exit_code == 0 and not res.timed_out and "EXIT_0_WITH_STDERR" not in rec["flags"]:
            rec["flags"].append("EXIT_0_WITH_STDERR")

    if pid not in raw_first_stdout:
        raw_first_stdout[pid] = res.stdout
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "first.stdout").write_bytes(res.stdout)
        (out_dir / "first.stderr").write_bytes(res.stderr)
        rec["output_archive"] = str(out_dir.relative_to(output_dir))
        rec["stdout_sha256"] = out_sha
        rec["stdout_bytes"] = len(res.stdout)
        rec["stdout_preview"] = (
            f"[omitted on process failure; archived locally ({len(res.stdout)} B, sha256={out_sha[:16]}...)]"
            if (res.exit_code != 0 or res.timed_out)
            else _preview_bytes(res.stdout)
        )
        rec["stderr_sha256"] = err_sha
        rec["stderr_bytes"] = len(res.stderr)
        rec["stderr_preview"] = (
            f"[archived locally: {len(res.stderr)} B, sha256={err_sha[:16]}...; raw stderr kept local]"
            if res.stderr
            else ""
        )
    else:
        # Archive non-first-round stderr on any failure OR whenever stderr differs from first round!
        # Raw stderr stays strictly in the local output archive (never exposed in public reports).
        if res.stderr and (
            res.exit_code != 0
            or res.timed_out
            or err_sha != rec.get("stderr_sha256")
            or (rec.get("stderr_bytes") or 0) == 0
        ):
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{tag}.diff.stderr").write_bytes(res.stderr)
            if (rec.get("stderr_bytes") or 0) == 0 or res.exit_code != 0 or res.timed_out:
                rec["stderr_sha256"] = err_sha
                rec["stderr_bytes"] = len(res.stderr)
                rec["stderr_preview"] = (
                    f"[archived locally ({tag}): {len(res.stderr)} B, sha256={err_sha[:16]}...; raw stderr kept local]"
                )
        if out_sha != rec["stdout_sha256"]:
            same, _ = check_output_match(res.stdout, raw_first_stdout[pid], entry.output_check)
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{tag}.diff.stdout").write_bytes(res.stdout)
            if not same:
                rec["deterministic_stdout"] = False
                run_ok = False
                run_note = f"NONDETERMINISTIC_OUTPUT ({out_sha[:12]} != {rec['stdout_sha256'][:12]})"
                if "NONDETERMINISTIC_OUTPUT" not in rec["disqualified_reasons"]:
                    rec["disqualified_reasons"].append("NONDETERMINISTIC_OUTPUT")
                    rec["flags"].append("NONDETERMINISTIC_OUTPUT")

    exp_bytes, exp_sha = expected
    if exp_bytes is not None:
        matched, detail = check_output_match(res.stdout, exp_bytes, entry.output_check)
        rec["self_check_ok"] = matched if rec["self_check_ok"] is None else (rec["self_check_ok"] and matched)
        rec["self_check_detail"] = detail
        if not matched:
            run_ok = False
            run_note = f"OUTPUT_MISMATCH: {detail}"
            if not any(r.startswith("OUTPUT_MISMATCH") for r in rec["disqualified_reasons"]):
                rec["disqualified_reasons"].append(run_note)
                rec["flags"].append("OUTPUT_MISMATCH")
    elif exp_sha is not None:
        matched = (out_sha == exp_sha) and (
            entry.expected_stdout_bytes is None or len(res.stdout) == entry.expected_stdout_bytes
        )
        detail = (
            f"sha256_match ({len(res.stdout)} B)"
            if matched
            else f"sha256_or_bytes_mismatch ({out_sha[:12]} != {exp_sha[:12]}, {len(res.stdout)} B)"
        )
        rec["self_check_ok"] = matched if rec["self_check_ok"] is None else (rec["self_check_ok"] and matched)
        rec["self_check_detail"] = detail
        if not matched:
            run_ok = False
            run_note = f"OUTPUT_MISMATCH: {detail}"
            if not any(r.startswith("OUTPUT_MISMATCH") for r in rec["disqualified_reasons"]):
                rec["disqualified_reasons"].append(run_note)
                rec["flags"].append("OUTPUT_MISMATCH")

    sample = {
        "round": round_index, "order_pos": order_position,
        "wall_ns": res.wall_ns, "maxrss_kib": res.maxrss_kib,
        "minflt": res.minflt, "majflt": res.majflt,
        "utime_s": res.utime_s, "stime_s": res.stime_s,
        "exit_code": res.exit_code, "signal": res.signal_num, "timed_out": res.timed_out,
        "stdout_sha256": out_sha, "stderr_sha256": err_sha, "stderr_bytes": len(res.stderr),
        "ok": run_ok, "note": run_note,
    }
    (rec["warmup_runs"] if is_warmup else rec["runs"]).append(sample)
    return res, run_ok


def _resolve_equivalence(
    entries: list[CaseEntry],
    records: dict[str, dict[str, Any]],
    expected_map: dict[str, tuple[bytes | None, str | None]],
    raw_first_stdout: dict[str, bytes],
) -> dict[str, Any]:
    declared = {
        e.participant.participant_id: expected_map[e.participant.participant_id]
        for e in entries
        if expected_map[e.participant.participant_id][1] is not None
    }
    distinct_declared = {sha for _, sha in declared.values()}
    conflict = len(distinct_declared) > 1
    oracle_source = "none"
    oracle_bytes: bytes | None = None
    oracle_sha: str | None = None

    if len(distinct_declared) == 1:
        oracle_source = "declared_expected_stdout"
        oracle_bytes, oracle_sha = next(((b, s) for b, s in declared.values() if b is not None), next(iter(declared.values())))
    elif not conflict:
        for e in entries:
            pid = e.participant.participant_id
            if e.is_reference and pid in raw_first_stdout and not records[pid]["disqualified_reasons"]:
                oracle_source, oracle_bytes, oracle_sha = f"reference:{pid}", raw_first_stdout[pid], records[pid]["stdout_sha256"]
                break

    executed_clean = [
        e for e in entries
        if e.participant.participant_id in raw_first_stdout
        and not any(
            r.startswith(("TIMEOUT", "NONZERO_EXIT", "NONDETERMINISTIC_OUTPUT", "NON_COMPARABLE"))
            for r in records[e.participant.participant_id]["disqualified_reasons"]
        )
    ]
    distinct_actual: dict[str, list[str]] = {}
    for e in executed_clean:
        pid = e.participant.participant_id
        distinct_actual.setdefault(records[pid]["stdout_sha256"], []).append(pid)

    if conflict:
        for e in entries:
            rec = records[e.participant.participant_id]
            rec["flags"].append("CONFLICTING_EXPECTED_STDOUT")
            rec["equivalence_status"] = "conflicting_oracle"
            if "CONFLICTING_EXPECTED_STDOUT" not in rec["disqualified_reasons"]:
                rec["disqualified_reasons"].append("CONFLICTING_EXPECTED_STDOUT")
    elif oracle_sha is not None:
        for e in entries:
            pid = e.participant.participant_id
            rec = records[pid]
            if pid not in raw_first_stdout:
                continue
            if any(r.startswith(("TIMEOUT", "NONZERO_EXIT", "NONDETERMINISTIC_OUTPUT")) for r in rec["disqualified_reasons"]):
                rec["equivalence_status"] = "failed"
                continue
            if oracle_bytes is not None:
                ok, detail = check_output_match(raw_first_stdout[pid], oracle_bytes, e.output_check)
            else:
                ok = rec["stdout_sha256"] == oracle_sha
                detail = "sha256_match" if ok else f"sha256_mismatch ({rec['stdout_sha256'][:12]} != {oracle_sha[:12]})"
            rec["equivalence_status"] = "pass" if ok else "mismatch"
            rec["equivalence_detail"] = detail
            if not ok and not any(r.startswith("OUTPUT_MISMATCH") for r in rec["disqualified_reasons"]):
                rec["disqualified_reasons"].append(f"OUTPUT_MISMATCH: {detail}")
                rec["flags"].append("OUTPUT_MISMATCH")
    elif len(executed_clean) == 1:
        oracle_source = "single_participant_only"
        records[executed_clean[0].participant.participant_id]["equivalence_status"] = "unchecked_single_impl"
    elif len(distinct_actual) == 1 and executed_clean:
        oracle_source = "cross_participant_consensus"
        oracle_sha = next(iter(distinct_actual))
        for e in executed_clean:
            records[e.participant.participant_id]["equivalence_status"] = "consensus_pass"
    elif executed_clean:
        oracle_source = "divergent_no_oracle"
        for e in executed_clean:
            rec = records[e.participant.participant_id]
            rec["equivalence_status"] = "divergent_no_oracle"
            if "CROSS_IMPL_OUTPUT_DIVERGENCE" not in rec["disqualified_reasons"]:
                rec["disqualified_reasons"].append("CROSS_IMPL_OUTPUT_DIVERGENCE")
                rec["flags"].append("CROSS_IMPL_OUTPUT_DIVERGENCE")

    for e in entries:
        pid = e.participant.participant_id
        if records[pid]["equivalence_status"] == "not_run" and pid in raw_first_stdout:
            records[pid]["equivalence_status"] = "failed"

    return {
        "oracle_source": oracle_source,
        "oracle_sha256": oracle_sha,
        "conflicting_expected_stdout": conflict,
        "distinct_actual_outputs": distinct_actual,
    }
