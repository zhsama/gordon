"""Portable CLI for upstream_bench: validate, run, report, check-leaks, demo.

Contains zero hardcoded machine build/ paths: accepts explicit --cases manifests
(supporting both 7-file local layouts and 2-file portable delivery layouts identically).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import stat
import sys
from typing import Any

from .recompute import recompute_report
from .report_html import render_html
from .report_md import render_markdown
from .runner import RunConfig, _runner_hashes, execute_suite
from .sanitize import PathSanitizer
from .schema import load_and_validate


def _resolve_manifests(
    explicit: list[str] | None,
    cases_from_file: str | None,
    discover_dir: str | None,
) -> list[Path]:
    paths: list[Path] = []
    if explicit:
        paths.extend(Path(p).resolve() for p in explicit)
    if cases_from_file:
        lf = Path(cases_from_file).resolve()
        for line in lf.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                cand = Path(s)
                if not cand.is_absolute():
                    cand = (lf.parent / cand).resolve()
                paths.append(cand)
    if discover_dir:
        base = Path(discover_dir).resolve()
        for pattern in ("upstream-*/cases.json", "upstream-*/controls_cases.json"):
            for found in sorted(base.glob(pattern)):
                if found.is_file():
                    paths.append(found.resolve())
    # Deduplicate preserving order
    seen: set[Path] = set()
    uniq: list[Path] = []
    for p in paths:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _make_sanitizer(args: argparse.Namespace, manifests: list[Path] | None = None) -> PathSanitizer:
    extra: list[tuple[str, str]] = []
    for spec in getattr(args, "redact_prefix", None) or []:
        if "=" in spec:
            p, lbl = spec.split("=", 1)
            extra.append((p, lbl))
    return PathSanitizer(
        isolated_home=Path(args.isolated_home).resolve() if getattr(args, "isolated_home", None) else None,
        isolated_tmp=Path(args.isolated_tmp).resolve() if getattr(args, "isolated_tmp", None) else None,
        extra_replacements=extra,
    )


def cmd_validate(args: argparse.Namespace) -> int:
    manifests = _resolve_manifests(args.cases, args.cases_from_file, args.discover_dir)
    if not manifests:
        print("ERROR: pass --cases <file ...>, --cases-from-file <list>, or --discover-dir <dir>", file=sys.stderr)
        return 2

    res = load_and_validate(
        manifests,
        check_files=not args.no_check_files,
        strict=args.strict,
        require_oracle=args.require_oracle,
    )
    by_suite: dict[str, int] = {}
    by_track: dict[str, int] = {}
    by_role: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for e in res.entries:
        by_suite[e.suite] = by_suite.get(e.suite, 0) + 1
        tk = e.track or "none"
        by_track[tk] = by_track.get(tk, 0) + 1
        by_role[e.participant.role] = by_role.get(e.participant.role, 0) + 1
        by_kind[e.kind] = by_kind.get(e.kind, 0) + 1

    summary = {
        "ok": res.ok,
        "manifests": len(manifests),
        "entries": len(res.entries),
        "by_suite": by_suite,
        "by_track": by_track,
        "by_role": by_role,
        "by_kind": by_kind,
        "warnings_count": len(res.warnings),
        "errors_count": len(res.errors),
        "warnings": res.warnings,
        "errors": res.errors,
    }
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        san = _make_sanitizer(args, manifests)
        out.write_text(json.dumps(san.sanitize_obj(summary), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"Validated {len(res.entries)} entries across {len(manifests)} manifest(s): "
        f"suites={by_suite} tracks={by_track} roles={by_role} kinds={by_kind} "
        f"warnings={len(res.warnings)} errors={len(res.errors)}"
    )
    for w in res.warnings[:20]:
        print(f"  WARN: {w}")
    for err in res.errors:
        print(f"  ERROR: {err}", file=sys.stderr)
    return 0 if res.ok else 1


def _write_reports_and_check(
    report: dict[str, Any], output_dir: Path, sanitizer: PathSanitizer, *, fail_on_leak: bool = True
) -> int:
    json_path, md_path, html_path = output_dir / "results.json", output_dir / "report.md", output_dir / "report.html"
    json_text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    json_path.write_text(json_text, encoding="utf-8")
    md_text = render_markdown(report)
    html_text = render_html(report)
    md_path.write_text(md_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")

    all_leaks = {}
    for name, txt in (("results.json", json_text), ("report.md", md_text), ("report.html", html_text)):
        leaks = sanitizer.scan_leaks(txt)
        if leaks:
            all_leaks[name] = leaks
    print(f"Wrote: {json_path}\nWrote: {md_path}\nWrote: {html_path}")
    if all_leaks:
        print("LEAK CHECK FAILED:", json.dumps(all_leaks, indent=2), file=sys.stderr)
        return 1 if fail_on_leak else 0
    print("Leak check: PASS (0 private paths/hostnames/usernames detected)")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    manifests = _resolve_manifests(args.cases, args.cases_from_file, args.discover_dir)
    if not manifests:
        print("ERROR: pass --cases <file ...>, --cases-from-file <list>, or --discover-dir <dir>", file=sys.stderr)
        return 2
    if args.mode == "formal" and args.adaptive_runs:
        print("ERROR: --adaptive-runs is forbidden in --mode formal; use fixed warmups (>=2) and runs (>=11)", file=sys.stderr)
        return 2
    if args.mode == "formal" and args.no_c_probe:
        print("ERROR: --no-c-probe is forbidden in --mode formal; C exec_probe is mandatory for accurate child RSS", file=sys.stderr)
        return 2

    val = load_and_validate(
        manifests,
        check_files=not args.allow_missing_files,
        strict=args.strict,
        require_oracle=(args.mode == "formal"),
    )
    if not val.ok and not args.allow_missing_files:
        for err in val.errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    entries = val.entries
    if args.suites:
        entries = [e for e in entries if e.suite in set(args.suites)]
    if args.cases_filter:
        cf = set(args.cases_filter)
        entries = [e for e in entries if e.case in cf or e.raw_case in cf]
    if not entries:
        print("ERROR: no entries left after filtering", file=sys.stderr)
        return 2

    output_dir = Path(args.output_dir).resolve()
    iso_home = Path(args.isolated_home).resolve() if args.isolated_home else (output_dir / ".isolated_home")
    iso_tmp = Path(args.isolated_tmp).resolve() if args.isolated_tmp else (output_dir / ".isolated_tmp")
    cfg = RunConfig(
        mode=args.mode,
        cpu=args.cpu,
        warmups=args.warmups if args.warmups is not None else (2 if args.mode == "formal" else 1),
        runs=args.runs if args.runs is not None else (11 if args.mode == "formal" else 3),
        adaptive_runs=args.adaptive_runs,
        startup_probe_runs=args.startup_probe_runs,
        tie_rel_pct=args.tie_rel_pct,
        noise_iqr_mult=args.noise_iqr_mult,
        short_task_ms=args.short_ms,
        very_short_task_ms=args.very_short_ms,
        run_non_comparable=args.run_non_comparable,
        use_c_probe=not args.no_c_probe,
        isolated_home=iso_home,
        isolated_tmp=iso_tmp,
        gordon_sdk_dir=Path(args.gordon_sdk).resolve() if args.gordon_sdk else None,
        gordon_source_rev=args.gordon_source_rev,
    )
    san = _make_sanitizer(args, manifests)
    report = execute_suite(entries, output_dir, cfg, san)
    return _write_reports_and_check(report, output_dir, san, fail_on_leak=not args.no_fail_on_leak)


def cmd_report(args: argparse.Namespace) -> int:
    raw = json.loads(Path(args.input).resolve().read_text(encoding="utf-8"))
    san = _make_sanitizer(args)
    refresh = not bool(getattr(args, "preserve_stored_labels", False))
    recomputed, diffs = recompute_report(raw, refresh_disclosures=refresh)
    if diffs and not args.allow_drift:
        print(f"ERROR: stored results.json drifted from raw_wall_ns/RSS recomputation ({len(diffs)} diff(s)):", file=sys.stderr)
        for d in diffs[:20]:
            print(f"  DRIFT: {d}", file=sys.stderr)
        return 1
    report = san.sanitize_obj(recomputed)
    md_text, html_text = render_markdown(report), render_html(report)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote: {args.json_out}")
    if args.md:
        Path(args.md).write_text(md_text, encoding="utf-8")
        print(f"Wrote: {args.md}")
    if args.html:
        Path(args.html).write_text(html_text, encoding="utf-8")
        print(f"Wrote: {args.html}")
    leaks = san.scan_leaks(md_text) + san.scan_leaks(html_text)
    if leaks:
        print("LEAK CHECK FAILED:", json.dumps(leaks, indent=2), file=sys.stderr)
        return 1
    errata_n = (report.get("errata_display") or {}).get("refreshed_items", 0)
    errata_msg = f"; errata labels refreshed={errata_n} (input JSON untouched)" if errata_n else ""
    print(f"Recomputed from raw samples (diffs={len(diffs)}{errata_msg}); leak check: PASS")
    return 0


def cmd_verify_results(args: argparse.Namespace) -> int:
    in_path = Path(args.input).resolve()
    raw_text = in_path.read_text(encoding="utf-8")
    raw = json.loads(raw_text)
    san = _make_sanitizer(args)
    refresh = bool(getattr(args, "refresh_disclosures", False))
    recomputed, diffs = recompute_report(raw, refresh_disclosures=refresh)

    ok = True
    if diffs:
        ok = False
        print(f"VERIFY FAILED: {len(diffs)} recomputation mismatch(es) from raw samples:", file=sys.stderr)
        for d in diffs[:25]:
            print(f"  DIFF: {d}", file=sys.stderr)
    else:
        print("Recomputation from raw_wall_ns / raw_maxrss_kib / raw_minflt: PASS (0 diffs)")

    if refresh:
        errata_n = (recomputed.get("errata_display") or {}).get("refreshed_items", 0)
        print(f"Errata display refresh enabled for report parity check (refreshed_items={errata_n}; input JSON untouched)")

    stored_rh = raw.get("runner_sha256")
    if isinstance(stored_rh, dict) and stored_rh:
        cur_rh = _runner_hashes()
        changed = sorted(k for k in (set(stored_rh) | set(cur_rh)) if stored_rh.get(k) != cur_rh.get(k))
        if not changed:
            print(f"Runner SHA-256 vs current tree: MATCH ({len(cur_rh)}/{len(cur_rh)})")
        else:
            msg = (
                f"Runner SHA-256 vs current tree: HISTORICAL ({len(changed)}/{len(cur_rh)} differ: "
                f"{', '.join(changed)}; trace stored runner_sha256 to the measurement commit)"
            )
            if getattr(args, "require_runner_match", False):
                ok = False
                print(f"VERIFY FAILED: {msg}", file=sys.stderr)
            else:
                print(msg)

    leaks = san.scan_leaks(raw_text)
    if leaks:
        ok = False
        print(f"LEAK in {in_path}: {json.dumps(leaks, ensure_ascii=False)}", file=sys.stderr)
    else:
        print(f"Leak check {in_path.name}: PASS (0 leaks)")

    clean_rec = san.sanitize_obj(recomputed)
    alt_clean: dict[str, Any] | None = None

    def _get_alt_clean() -> dict[str, Any]:
        nonlocal alt_clean
        if alt_clean is None:
            alt_rec, _ = recompute_report(raw, refresh_disclosures=not refresh)
            alt_clean = san.sanitize_obj(alt_rec)
        return alt_clean

    if args.md:
        mp = Path(args.md).resolve()
        md_disk = mp.read_text(encoding="utf-8")
        md_exp = render_markdown(clean_rec)
        if md_disk != md_exp:
            ok = False
            hint = ""
            if md_disk == render_markdown(_get_alt_clean()):
                hint = (
                    " (hint: matches --refresh-disclosures errata render; pass --refresh-disclosures to verify)"
                    if not refresh
                    else " (hint: matches stored-label render; omit --refresh-disclosures to verify)"
                )
            print(f"VERIFY FAILED: {mp} does not match recomputed Markdown render{hint}", file=sys.stderr)
        else:
            print(f"Markdown parity {mp.name}: PASS")
        md_leaks = san.scan_leaks(md_disk)
        if md_leaks:
            ok = False
            print(f"LEAK in {mp}: {json.dumps(md_leaks, ensure_ascii=False)}", file=sys.stderr)

    if args.html:
        hp = Path(args.html).resolve()
        ht_disk = hp.read_text(encoding="utf-8")
        ht_exp = render_html(clean_rec)
        if ht_disk != ht_exp:
            ok = False
            hint = ""
            if ht_disk == render_html(_get_alt_clean()):
                hint = (
                    " (hint: matches --refresh-disclosures errata render; pass --refresh-disclosures to verify)"
                    if not refresh
                    else " (hint: matches stored-label render; omit --refresh-disclosures to verify)"
                )
            print(f"VERIFY FAILED: {hp} does not match recomputed HTML render{hint}", file=sys.stderr)
        else:
            print(f"HTML parity {hp.name}: PASS")
        ht_leaks = san.scan_leaks(ht_disk)
        if ht_leaks:
            ok = False
            print(f"LEAK in {hp}: {json.dumps(ht_leaks, ensure_ascii=False)}", file=sys.stderr)

    return 0 if ok else 1


def cmd_check_leaks(args: argparse.Namespace) -> int:
    san = _make_sanitizer(args)
    bad = False
    for f in args.files:
        p = Path(f)
        if not p.is_file():
            print(f"ERROR: file not found: {p}", file=sys.stderr)
            return 2
        leaks = san.scan_leaks(p.read_text(encoding="utf-8", errors="replace"))
        if leaks:
            bad = True
            print(f"LEAK in {p}: {json.dumps(leaks, ensure_ascii=False)}", file=sys.stderr)
        else:
            print(f"OK: {p} (0 leaks)")
    return 1 if bad else 0


def _write_exec(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def cmd_demo(args: argparse.Namespace) -> int:
    """Fast synthetic smoke demonstration covering Track 1, Track 2, CLBG, ties, noise, and suppression."""
    out_dir = Path(args.output_dir).resolve()
    fix_dir, bin_dir, src_dir = out_dir / "fixtures", out_dir / "fixtures/bin", out_dir / "fixtures/src"
    bin_dir.mkdir(parents=True, exist_ok=True)
    src_dir.mkdir(parents=True, exist_ok=True)
    py = sys.executable

    def sim(name: str, ms: float, out_expr: str) -> tuple[Path, Path]:
        src = src_dir / f"{name}.src"
        src.write_text(f"# synthetic {name} {ms}ms\n", encoding="utf-8")
        exe = bin_dir / name
        _write_exec(exe, f"#!{py}\nimport sys, time\ntime.sleep({ms / 1000.0})\nsys.stdout.buffer.write({out_expr})\n")
        return exe, src

    # Track 1: vec_sum (Grace & Ichor both folded vs Gordon/Blood/ichor:no_alg_opt full 500 passes)
    gn_v, s_gn_v = sim("gn_vec", 24.0, "b'248998078500\\n'")
    gl_v, s_gl_v = sim("gl_vec", 22.0, "b'248998078500\\n'")
    gr_v, s_gr_v = sim("gr_vec", 2.0, "b'248998078500\\n'")
    ic_v, s_ic_v = sim("ic_vec", 2.0, "b'248998078500\\n'")
    icna_v, s_icna_v = sim("icna_vec", 25.0, "b'248998078500\\n'")
    bl_v, s_bl_v = sim("bl_vec", 32.0, "b'248998078500\\n'")

    # Track 2: sort (rankable!) + crc32c (HW vs SW, no unified rank) + json_strict (absolute only)
    gn_s, s_gn_s = sim("gn_sort", 20.0, "b'529663518\\n'")
    gr_s, s_gr_s = sim("gr_sort", 20.2, "b'529663518\\n'")
    ic_s, s_ic_s = sim("ic_sort", 28.0, "b'529663518\\n'")
    bl_s, s_bl_s = sim("bl_sort", 28.3, "b'529663518\\n'")  # rank =3 tie check!

    gn_c, s_gn_c = sim("gn_crc", 30.0, "b'2380675165\\n'")
    gr_c, s_gr_c = sim("gr_crc", 8.0, "b'2380675165\\n'")
    bl_c, s_bl_c = sim("bl_crc", 35.0, "b'2380675165\\n'")

    gn_js, s_gn_js = sim("gn_jstrict", 26.0, "b'499950000\\n'")
    ic_js, s_ic_js = sim("ic_jstrict", 18.0, "b'499950000\\n'")

    # CLBG: mandelbrot (binary PBM) + binary-trees (Gordon UNRANKED, Blood solo) + binary-trees-arena (variant)
    pbm = b"P4\n16 16\n" + bytes(range(32))
    pbm_sha = hashlib.sha256(pbm).hexdigest()
    gn_m, s_gn_m = sim("gn_mb", 30.0, repr(pbm))
    bl_m, s_bl_m = sim("bl_mb", 36.0, repr(pbm))
    cl_m, s_cl_m = sim("cl_mb", 26.0, repr(pbm))
    bad_m, s_bad_m = sim("bad_mb", 12.0, "b'WRONG'")

    gn_bt, s_gn_bt = sim("gn_bt", 18.0, "b'tree ok\\n'")
    bl_bt, s_bl_bt = sim("bl_bt", 40.0, "b'tree ok\\n'")
    gn_ba, s_gn_ba = sim("gn_ba", 20.0, "b'tree ok\\n'")
    bl_ba, s_bl_ba = sim("bl_ba", 24.0, "b'tree ok\\n'")

    def mk(suite: str, case: str, lang: str, exe: Path, src: Path, exp: str | None, **kw: Any) -> dict[str, Any]:
        d: dict[str, Any] = {
            "suite": suite, "case": case, "language": lang, "argv": [str(exe)], "cwd": str(fix_dir),
            "env": {}, "stdin": None, "source": str(src), "revision": "demo-rev", "flags": "demo",
            "expected_stdout": exp, "license": "MIT",
        }
        d.update(kw)
        return d

    cases = [
        mk("threeway", "vec_sum", "gordon-native", gn_v, s_gn_v, "248998078500\n", version="0.1.0"),
        mk("threeway", "vec_sum", "gordon-llvm", gl_v, s_gl_v, "248998078500\n", version="0.1.0"),
        mk("threeway", "vec_sum", "grace", gr_v, s_gr_v, "248998078500\n", version="v0.5.2"),
        mk("threeway", "vec_sum", "ichor", ic_v, s_ic_v, "248998078500\n", upstream_tag="v0.20.0", compiler_version="ichor 0.13.0"),
        mk("threeway", "vec_sum__no_alg_opt", "ichor", icna_v, s_icna_v, "248998078500\n", base_case="vec_sum", kind="diagnostic_variant", flags="--no-alg-opt", upstream_tag="v0.20.0", compiler_version="ichor 0.13.0"),
        mk("threeway", "vec_sum", "blood", bl_v, s_bl_v, "248998078500\n", compiler_version="blood 0.0.26"),

        mk("threeway", "sort", "gordon-native", gn_s, s_gn_s, "529663518\n", version="0.1.0"),
        mk("threeway", "sort", "grace", gr_s, s_gr_s, "529663518\n", version="v0.5.2"),
        mk("threeway", "sort", "ichor", ic_s, s_ic_s, "529663518\n", upstream_tag="v0.20.0", compiler_version="ichor 0.13.0"),
        mk("threeway", "sort", "blood", bl_s, s_bl_s, "529663518\n", compiler_version="blood 0.0.26"),

        mk("threeway", "crc32c", "gordon-native", gn_c, s_gn_c, "2380675165\n", version="0.1.0"),
        mk("threeway", "crc32c", "grace", gr_c, s_gr_c, "2380675165\n", version="v0.5.2"),
        mk("threeway", "crc32c", "blood", bl_c, s_bl_c, "2380675165\n", compiler_version="blood 0.0.26"),

        mk("threeway", "json_strict", "gordon-native", gn_js, s_gn_js, "499950000\n", base_case="json", kind="diagnostic_extra", version="0.1.0"),
        mk("threeway", "json_strict", "ichor", ic_js, s_ic_js, "499950000\n", base_case="json", kind="diagnostic_extra", upstream_tag="v0.20.0", compiler_version="ichor 0.13.0"),

        mk("blood-clbg", "mandelbrot", "gordon-native", gn_m, s_gn_m, None, expected_stdout_sha256=pbm_sha, expected_stdout_bytes=len(pbm), version="0.1.0"),
        mk("blood-clbg", "mandelbrot", "gordon-c", bad_m, s_bad_m, None, expected_stdout_sha256=pbm_sha, expected_stdout_bytes=len(pbm), version="0.1.0"),
        mk("blood-clbg", "mandelbrot", "blood", bl_m, s_bl_m, None, expected_stdout_sha256=pbm_sha, expected_stdout_bytes=len(pbm), compiler_version="blood 0.0.26"),
        mk("blood-clbg", "mandelbrot", "clang", cl_m, s_cl_m, None, expected_stdout_sha256=pbm_sha, expected_stdout_bytes=len(pbm), compiler_version="clang (synthetic demo)"),

        mk("blood-clbg", "binary-trees", "gordon-native", gn_bt, s_gn_bt, "tree ok\n", version="0.1.0"),
        mk("blood-clbg", "binary-trees", "blood", bl_bt, s_bl_bt, "tree ok\n", compiler_version="blood 0.0.26"),
        mk("blood-clbg", "binary-trees-arena", "gordon-native", gn_ba, s_gn_ba, "tree ok\n", version="0.1.0"),
        mk("blood-clbg", "binary-trees-arena", "blood", bl_ba, s_bl_ba, "tree ok\n", variant="idiomatic_safe_arena", is_primary=False, compiler_version="blood 0.0.26"),
    ]
    cp = fix_dir / "cases.json"
    cp.write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")
    val = load_and_validate([cp], check_files=True, require_oracle=True)
    if not val.ok:
        for e in val.errors:
            print(f"DEMO ERROR: {e}", file=sys.stderr)
        return 1
    iso_h, iso_t = out_dir / ".isolated_home", out_dir / ".isolated_tmp"
    cfg = RunConfig(
        mode="smoke", cpu=args.cpu, warmups=1, runs=3, startup_probe_runs=5,
        isolated_home=iso_h, isolated_tmp=iso_t,
        gordon_source_rev=args.gordon_source_rev,
    )
    san = PathSanitizer(isolated_home=iso_h, isolated_tmp=iso_t)
    rep = execute_suite(val.entries, out_dir, cfg, san)
    return _write_reports_and_check(rep, out_dir, san, fail_on_leak=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="upstream_bench", description="Portable reproducible benchmark runner and reporter.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="Validate handoff cases.json manifests")
    p_val.add_argument("--cases", nargs="+", action="extend", help="Explicit cases.json path(s); may be repeated")
    p_val.add_argument("--cases-from-file", help="Text file listing cases.json paths")
    p_val.add_argument("--discover-dir", help="Optional directory to scan for upstream-*/cases.json")
    p_val.add_argument("--no-check-files", action="store_true")
    p_val.add_argument("--strict", action="store_true")
    p_val.add_argument("--require-oracle", action="store_true", help="Require expected_stdout or hash per group (formal check)")
    p_val.add_argument("--json-out")
    p_val.add_argument("--redact-prefix", action="append", default=[])
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="Run validated cases and emit sanitized JSON + Markdown + HTML")
    p_run.add_argument("--cases", nargs="+", action="extend", help="Explicit cases.json path(s); may be repeated")
    p_run.add_argument("--cases-from-file", help="Text file listing cases.json paths")
    p_run.add_argument("--discover-dir", help="Optional directory to scan for upstream-*/cases.json")
    p_run.add_argument("--output-dir", required=True)
    p_run.add_argument("--mode", choices=("smoke", "formal"), default="smoke")
    p_run.add_argument("--cpu", type=int, default=None)
    p_run.add_argument("--warmups", type=int, default=None)
    p_run.add_argument("--runs", type=int, default=None)
    p_run.add_argument("--adaptive-runs", action="store_true", help="Forbidden in --mode formal")
    p_run.add_argument("--startup-probe-runs", type=int, default=9)
    p_run.add_argument("--tie-rel-pct", type=float, default=3.0)
    p_run.add_argument("--noise-iqr-mult", type=float, default=2.0)
    p_run.add_argument("--short-ms", type=float, default=50.0)
    p_run.add_argument("--very-short-ms", type=float, default=10.0)
    p_run.add_argument("--suites", nargs="+")
    p_run.add_argument("--cases-filter", nargs="+")
    p_run.add_argument("--run-non-comparable", action="store_true")
    p_run.add_argument("--allow-missing-files", action="store_true")
    p_run.add_argument("--strict", action="store_true")
    p_run.add_argument("--no-c-probe", action="store_true")
    p_run.add_argument("--isolated-home")
    p_run.add_argument("--isolated-tmp")
    p_run.add_argument("--gordon-sdk", help="Read-only Gordon SDK dir for recording gordon/gordonc SHA-256")
    p_run.add_argument("--gordon-source-rev", help="Post-rename Gordon Git SHA")
    p_run.add_argument("--redact-prefix", action="append", default=[])
    p_run.add_argument("--no-fail-on-leak", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_rep = sub.add_parser("report", help="Recompute stats/ranks from raw samples and render Markdown/HTML")
    p_rep.add_argument("--input", required=True)
    p_rep.add_argument("--json-out", help="Optional path to write freshly recomputed results.json")
    p_rep.add_argument("--md")
    p_rep.add_argument("--html")
    p_rep.add_argument("--allow-drift", action="store_true", help="Recompute & overwrite even if stored stats drifted")
    p_rep.add_argument("--preserve-stored-labels", action="store_true", help="Render stored disclosure labels verbatim instead of refreshing from current errata registry")
    p_rep.add_argument("--redact-prefix", action="append", default=[])
    p_rep.set_defaults(func=cmd_report)

    p_vr = sub.add_parser("verify-results", help="Independently recompute stats/ranks from raw samples and verify parity & zero leaks")
    p_vr.add_argument("--input", required=True)
    p_vr.add_argument("--md")
    p_vr.add_argument("--html")
    p_vr.add_argument("--refresh-disclosures", action="store_true", help="Verify --md/--html rendered with default `report` errata disclosure refresh (raw samples still strictly audited first)")
    p_vr.add_argument("--require-runner-match", action="store_true", help="Fail unless stored runner_sha256 matches the current upstream_bench files on disk")
    p_vr.add_argument("--redact-prefix", action="append", default=[])
    p_vr.set_defaults(func=cmd_verify_results)

    p_leak = sub.add_parser("check-leaks", help="Scan JSON/MD/HTML for private paths or hostnames")
    p_leak.add_argument("files", nargs="+")
    p_leak.add_argument("--redact-prefix", action="append", default=[])
    p_leak.set_defaults(func=cmd_check_leaks)

    p_demo = sub.add_parser("demo", help="Run fast synthetic smoke demo")
    p_demo.add_argument("--output-dir", required=True)
    p_demo.add_argument("--cpu", type=int, default=2)
    p_demo.add_argument("--gordon-source-rev", default="ab93eb575c17ef71e49ec61e574446e1b004803d")
    p_demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
