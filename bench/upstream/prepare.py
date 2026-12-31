#!/usr/bin/env python3
"""Prepare pinned upstream Grace, Ichor, Blood, and C benchmark binaries and handoff manifests."""

from __future__ import annotations

import argparse
import gzip
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from common import (  # noqa: E402
    DEFAULT_JSON_FIXTURE,
    JSON_BYTES,
    JSON_SHA256,
    PINS,
    ensure_git_checkout,
    ensure_ichor_010_source,
    ensure_release_binary,
    ensure_shared_json_fixture,
    isolated_env,
    make_entry,
    parse_semver,
    resolve_clang,
    run_cmd,
    safe_extract_tar,
    sha256_bytes,
    sha256_file,
    verify_binary,
    verify_sha256,
    write_outputs,
)

TARGETS = ("grace", "grace-0.2.17", "ichor", "ichor-0.1.0", "blood-clbg", "blood-threeway")

GRACE_V052_DISCLOSURES = {
    "collatz": ("compiler_rewritten", "Default --release opt_parity_shift_loop collapses trailing /2 runs via tzcnt+shrx (no CLI disable flag)."),
    "vec_sum": ("compiler_rewritten", "Default --release opt_hoist_invariant_reduction folds 500 passes into 1 pass * 500 + 8 MB prealloc (no CLI disable flag)."),
    "sieve_50m": ("representation_optimized", "Default --release opt_tile_strided_u8_sieve rewrites 50 MB byte sieve into 256 KiB L2-tiled segmented sieve."),
    "quicksort_2m": ("compiler_rewritten", "Default --release opt_hoare_bce rewrites scalar Hoare partition into branchless BlockQuicksort (B=32)."),
    "tail_lcg": ("compiler_rewritten", "Default --release opt_affine_recurrence folds 50M steps to O(log N) matrix exponentiation (no CLI disable flag)."),
    "heap": (None, "std/rt_core.grace large BinaryHeap uses Sanders Sequence Heap (radix sort + branchless loser-tree merge), not a 4-ary heap."),
    "json": (None, "std/json_pure.grace (LAZY_JSON_THRESHOLD=65536) validates large JSON without building a full DOM/tape."),
}
GRACE_V0217_DISCLOSURES = {
    "vec_sum": ("compiler_rewritten", "Historical v0.2.17 LLVM backend also folds 500 outer passes into 1 pass * 500."),
    "tail_lcg": ("compiler_rewritten", "Historical v0.2.17 LLVM backend also folds 50M steps to O(log N) <grace_opt_affine_pow>."),
}


def prepare_grace(version: str, *, grace_src: Path, grace_bin: Path, clang_info, work_dir: Path, cache_dir: Path, json_fixture: Path) -> list[dict]:
    repo = PINS["repos"]["grace"]
    verify_sha256(grace_src / "LICENSE", repo["license_sha256"], "egoist/grace LICENSE")
    is_v052 = version == "v0.5.2"
    bin_dir, gcache = work_dir / "bin" / f"grace-{version}", cache_dir / f"grace-cache-{version}"
    bin_dir.mkdir(parents=True, exist_ok=True)
    gcache.mkdir(parents=True, exist_ok=True)
    if is_v052:
        benv = isolated_env(cache_dir, path_str="/usr/bin:/bin", extra={"GRACE_CACHE_DIR": str(gcache)})
        note_tail = "Primary v0.5.2 zero-LLVM native static ELF."
    else:
        _, cpath, clib, cver = clang_info
        benv = isolated_env(cache_dir, path_str=cpath, ld_library_path=clib, extra={"GRACE_CACHE_DIR": str(gcache)})
        note_tail = f"Historical v0.2.17 LLVM backend via {cver}."
    cver_str = run_cmd([str(grace_bin), "--version"], env=benv).stdout.decode().strip()
    disc_map = GRACE_V052_DISCLOSURES if is_v052 else GRACE_V0217_DISCLOSURES
    entries = []
    for case, track, exp in PINS["threeway_cases"]:
        rel_src, src_sha = PINS["grace_sources"][case]
        src_path, out_bin = grace_src / rel_src, bin_dir / case
        verify_sha256(src_path, src_sha, f"grace {rel_src}")
        run_cmd([str(grace_bin), "build", str(src_path), "--release", "-o", str(out_bin)], cwd=work_dir, env=benv)
        wc, wnote = disc_map.get(case, (None, None))
        raw = exp.encode("utf-8")
        entries.append(make_entry(
            suite="threeway", case=case, language="grace" if is_v052 else "grace-0.2.17",
            role="primary" if is_v052 else "historical", kind="unmodified", is_primary=is_v052,
            binary=out_bin, argv_extra=[], work_dir=work_dir, source=src_path, source_sha256=src_sha,
            revision=repo["rev_v052"] if is_v052 else repo["rev_v0217"], flags="grace build --release",
            expected_stdout=exp, expected_sha256=sha256_bytes(raw), expected_bytes=len(raw),
            version=version, source_tag=version, compiler_version=cver_str, origin_url=repo["origin_url"],
            license_name="MIT", track=track, work_class=wc, work_note=wnote,
            json_fixture=(json_fixture if case == "json" else None),
            notes=f"Untouched {rel_src} (--release only, never --supercompile). {wnote or note_tail}",
        ))
    return entries


def bootstrap_ichor(version: str, ichor_src: Path, clang_info, work_dir: Path, cache_dir: Path) -> tuple[Path, str, dict[str, str]]:
    repo = PINS["repos"]["ichor"]
    tc_dir = work_dir / "toolchains" / f"ichor-{version}"
    tc_dir.mkdir(parents=True, exist_ok=True)
    if version == "v0.20.0":
        seed_gz = ichor_src / "bootstrap/ichor_stage0.linux-x64.gz"
        verify_sha256(seed_gz, repo["v020_seed_gz_sha256"], "ichor v0.20.0 stage0 seed")
        stage0, stage1, stage2 = tc_dir / "ichor_stage0", tc_dir / "ichor", tc_dir / "ichor_stage2"
        env = isolated_env(cache_dir, path_str="/nonexistent", extra={"ICHOR_THREADS": "1"})
        if not (stage1.is_file() and sha256_file(stage1) == repo["v020_bin_sha256"]):
            with gzip.open(seed_gz, "rb") as sf, stage0.open("wb") as df:
                shutil.copyfileobj(sf, df)
            os.chmod(stage0, 0o755)
            run_cmd([str(stage0), "build", "compiler/ichorc.ichor", "-o", str(stage1)], cwd=ichor_src, env=env)
            run_cmd([str(stage1), "build", "compiler/ichorc.ichor", "-o", str(stage2)], cwd=ichor_src, env=env)
            if sha256_file(stage1) != sha256_file(stage2):
                raise RuntimeError("ichor v0.20.0 bootstrap mismatch (stage1 != stage2)")
            verify_sha256(stage1, repo["v020_bin_sha256"], "ichor v0.20.0 compiler")
            stage0.unlink(missing_ok=True)
            stage2.unlink(missing_ok=True)
        return stage1, run_cmd([str(stage1), "--version"], cwd=ichor_src, env=env).stdout.decode().strip(), env

    clang_bin, cpath, clib, cver = clang_info
    seed_gz = ichor_src / "bootstrap/ichor_stage0.ll.gz"
    verify_sha256(seed_gz, repo["v010_seed_gz_sha256"], "ichor v0.1.0 stage0.ll.gz")
    s0_ll, s1_ll, s2_ll, s0, s1 = tc_dir / "stage0.ll", tc_dir / "stage1.ll", tc_dir / "stage2.ll", tc_dir / "ichor_stage0", tc_dir / "ichor"
    env = isolated_env(cache_dir, path_str=cpath, ld_library_path=clib, extra={"ICHOR_THREADS": "1"})
    if not (s1.is_file() and s1_ll.is_file() and sha256_file(s1_ll) == repo["v010_stage1_ll_sha256"]):
        with gzip.open(seed_gz, "rb") as sf, s0_ll.open("wb") as df:
            shutil.copyfileobj(sf, df)
        run_cmd([str(clang_bin), "-O3", "-march=native", "-Wno-override-module", str(s0_ll), "-o", str(s0), "-lm"], env=env)
        run_cmd([str(s0), "emit-llvm", "compiler/ichorc.ichor", str(s1_ll)], cwd=ichor_src, env=env)
        run_cmd([str(clang_bin), "-O3", "-march=native", "-Wno-override-module", str(s1_ll), "-o", str(s1), "-lm"], env=env)
        run_cmd([str(s1), "emit-llvm", "compiler/ichorc.ichor", str(s2_ll)], cwd=ichor_src, env=env)
        if sha256_file(s1_ll) != sha256_file(s2_ll):
            raise RuntimeError("ichor v0.1.0 bootstrap mismatch (stage1.ll != stage2.ll)")
        verify_sha256(s1_ll, repo["v010_stage1_ll_sha256"], "ichor v0.1.0 stage1.ll")
        for f in (s0, s0_ll, s2_ll):
            f.unlink(missing_ok=True)
    return s1, f"{run_cmd([str(s1), '--version'], cwd=ichor_src, env=env).stdout.decode().strip()} + {cver}", env


def prepare_ichor(version: str, *, ichor_src: Path, clang_info, work_dir: Path, cache_dir: Path, json_fixture: Path) -> list[dict]:
    repo = PINS["repos"]["ichor"]
    verify_sha256(ichor_src / "LICENSE", repo["license_sha256"], "yetone/ichor LICENSE")
    is_v020 = version == "v0.20.0"
    compiler, cver_str, benv = bootstrap_ichor(version, ichor_src, clang_info, work_dir, cache_dir)
    lang, base_role = ("ichor", "primary") if is_v020 else ("ichor-v0.1.0-llvm", "historical")
    rev = repo["rev_v020"] if is_v020 else repo["rev_v010"]
    rep_ver = parse_semver(cver_str) if is_v020 else "0.1.0"
    base_flags = "build --release" if is_v020 else "build --release (LLVM backend -> clang -O3 -march=native)"
    bin_dir, diag_dir, ir_dir = work_dir / "bin" / f"ichor-{version}", work_dir / "bin" / f"ichor-{version}/diag", work_dir / "ir" / f"ichor-{version}"
    diag_dir.mkdir(parents=True, exist_ok=True)
    if not is_v020:
        ir_dir.mkdir(parents=True, exist_ok=True)

    def build_one(rel_src: str, out_bin: Path, extra: list[str] | None = None) -> None:
        run_cmd([str(compiler), "build", "--release", *(extra or []), rel_src, "-o", str(out_bin)], cwd=ichor_src, env=benv)
        ll = Path(f"{out_bin}.ll")
        if ll.exists():
            ll.replace(ir_dir / ll.name)

    def add(case: str, track: str, skey: str, out_bin: Path, exp: str, **kw) -> dict:
        rel_src, src_sha = PINS["ichor_sources"][skey]
        raw = exp.encode("utf-8")
        return make_entry(
            suite="threeway", case=case, language=lang, binary=out_bin, argv_extra=[], work_dir=work_dir,
            source=ichor_src / rel_src, source_sha256=src_sha, revision=rev, expected_stdout=exp,
            expected_sha256=sha256_bytes(raw), expected_bytes=len(raw), version=version, source_tag=version,
            reported_version=rep_ver, compiler_version=cver_str, origin_url=repo["origin_url"], license_name="MIT",
            track=track, **kw,
        )

    case_notes = {
        "collatz": (
            ("compiler_rewritten", "v0.20.0 mir_opt applies guarded MOP_CTZ64 parity-collapse (no CLI disable flag).")
            if is_v020 else ("standard", "Historical v0.1.0 LLVM emits scalar 1-step/iter loop (NOT parity-collapsed).")
        ),
        "vec_sum": ("compiler_rewritten", "Default try_cg_hoisted_while folds 500 passes into 1 * 500; see no_alg_opt."),
        "tail_lcg": ("compiler_rewritten", "Default try_cg_affine_tailrec folds 50M steps to O(log N); see no_alg_opt."),
        "quicksort_2m": (None, "Direct double recursion in source (right branch tail-call-optimized)."),
        "sieve_50m": (None, "v0.20.0 lowers strided fill & scan to MOP_BYTES_STRIDE_FILL/COUNT_SUM_EQ." if is_v020 else "Unblocked 50 MB byte array."),
        "heap": (None, "4-ary branchless Floyd heap (runtime.ichor)." if is_v020 else "8-ary cache-line-aligned Floyd heap (src-v0.1.0/runtime/runtime.ichor)."),
        "sha256": (None, "v0.20.0 runtime HW SHA2 dispatch (opt-out via ICHOR_NO_HW_SHA2=1)." if is_v020 else "v0.1.0 x86-64 runs scalar SHA-256 (runtime HW hook is ARMv8-only)."),
        "base64": (None, "v0.20.0 runtime SIMD dispatch." if is_v020 else "v0.1.0 x86-64 runs scalar Base64 (runtime HW hook is ARMv8-only)."),
        "json": (None, "Structural scan + top-level offset array (roffs); does NOT build a full DOM."),
    }

    entries = []
    for case, track, exp in PINS["threeway_cases"]:
        rel_src, src_sha = PINS["ichor_sources"][case]
        verify_sha256(ichor_src / rel_src, src_sha, f"ichor {rel_src}")
        out_bin = bin_dir / case
        build_one(rel_src, out_bin)
        wc, wnote = case_notes.get(case, (None, None))
        entries.append(add(
            case, track, case, out_bin, exp, role=base_role, kind="unmodified", is_primary=is_v020,
            flags=base_flags, work_class=wc, work_note=wnote, json_fixture=(json_fixture if case == "json" else None),
            notes=wnote or f"Untouched upstream {rel_src} ({version}).",
        ))

    tail_lcg_wc = "same_actual_work" if is_v020 else "representation_optimized"
    tail_lcg_desc = (
        "Disables try_cg_affine_tailrec O(log N) rewrite; executes 50M tail calls."
        if is_v020
        else "Disables try_cg_affine_tailrec O(log N) rewrite, but Clang/LLVM -O3 coalesces 16 affine LCG steps/iter (3.125M iters)."
    )
    for case, exp, wc, desc in (
        ("vec_sum", "248998078500\n", "same_actual_work", "Disables try_cg_hoisted_while so all 500 passes execute."),
        ("tail_lcg", "1042931114\n", tail_lcg_wc, tail_lcg_desc),
    ):
        out_bin = diag_dir / f"{case}__no_alg_opt"
        build_one(PINS["ichor_sources"][case][0], out_bin, ["--no-alg-opt"])
        entries.append(add(
            case, "track1_codegen", case, out_bin, exp, role="diagnostic", kind="unmodified", is_primary=False,
            variant="no_alg_opt", flags="build --release --no-alg-opt", work_class=wc,
            work_note=desc, notes=f"Diagnostic ({version}): --no-alg-opt. {desc}",
        ))

    if is_v020:
        entries.append(add(
            "sha256", "track2_stdlib", "sha256", bin_dir / "sha256",
            "c46af5afefd58e2679edfeb6c3823706b8796e6494d8c9c76d3d8dfdde43fc11\n",
            role="diagnostic", kind="unmodified", is_primary=False, variant="no_hw_sha2",
            flags="build --release (runtime env ICHOR_NO_HW_SHA2=1)", env={"ICHOR_NO_HW_SHA2": "1"},
            work_class="same_actual_work", work_note="Runtime opt-out ICHOR_NO_HW_SHA2=1 forces scalar SHA-256.",
            notes="Diagnostic (v0.20.0): ICHOR_NO_HW_SHA2=1 disables HW SHA2 (--arch portable is a no-op in v0.20.0).",
        ))
    else:
        for case, exp in (("crc32c", "2380675165\n"), ("sha256", "c46af5afefd58e2679edfeb6c3823706b8796e6494d8c9c76d3d8dfdde43fc11\n"), ("base64", "33595392\n")):
            out_bin = diag_dir / f"{case}__portable"
            build_one(PINS["ichor_sources"][case][0], out_bin, ["--arch", "portable"])
            entries.append(add(
                case, "track2_stdlib", case, out_bin, exp, role="diagnostic", kind="unmodified", is_primary=False,
                variant="portable", flags="build --release --arch portable", work_class="same_actual_work",
                work_note="--arch portable disables arch-specific LLVM intrinsics (v0.1.0 x86 sha256/base64 runtime paths are already scalar).",
                notes="Diagnostic (v0.1.0 LLVM): --arch portable.",
            ))

    rel_s, sha_s = PINS["ichor_sources"]["json_strict"]
    verify_sha256(ichor_src / rel_s, sha_s, f"ichor {rel_s}")
    s_bin = diag_dir / "json_strict"
    build_one(rel_s, s_bin)
    entries.append(add(
        "json_strict", "track2_stdlib", "json_strict", s_bin, PINS["json_strict_stdout"],
        role=base_role, kind="variant", variant_id="strict", is_primary=False, flags="build --release",
        json_fixture=json_fixture, notes=f"Separate strict JSON variant ({version}): sums score across 100,000 records = 499950000.",
    ))
    return entries


def blood_env(blood_bin: Path, clang_info, cache_dir: Path) -> tuple[dict[str, str], str]:
    _, cpath, clib, _ = clang_info
    bcache = cache_dir / "blood-cache"
    bcache.mkdir(parents=True, exist_ok=True)
    benv = isolated_env(
        cache_dir, path_str=f"{blood_bin.parent}:{cpath}", ld_library_path=clib,
        extra={"BLOOD_TOOLCHAIN": "local", "BLOOD_CPU": "x86-64-v3", "BLOOD_JOBS": "1", "BLOOD_CACHE_DIR": str(bcache)},
    )
    bver = run_cmd([str(blood_bin), "--version"], env=benv).stdout.decode().strip()
    if "0.0.26" not in bver:
        raise RuntimeError(f"expected blood 0.0.26, got {bver!r}")
    return benv, bver


def prepare_blood_clbg(*, blood_bench_src: Path, blood_bin: Path, clang_info, work_dir: Path, cache_dir: Path) -> list[dict]:
    repo = PINS["repos"]["blood_benchmarks"]
    verify_sha256(blood_bench_src / "LICENSE", repo["license_sha256"], "blood-benchmarks LICENSE")
    clang_bin, cpath, clib, cver = clang_info
    benv, bver = blood_env(blood_bin, clang_info, cache_dir)
    cenv = isolated_env(cache_dir, path_str=cpath, ld_library_path=clib)
    clbg_root, bin_dir = blood_bench_src / "benches/clbg-kernels", work_dir / "bin/blood-clbg"
    bin_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for sp in PINS["clbg_cases"]:
        case, kdir = sp["case"], clbg_root / sp["case"]
        bsrc, csrc = kdir / "main.blood", kdir / sp["c_rel"]
        verify_sha256(kdir / "package.blood", sp["pkg_sha256"], f"blood-clbg {case}/package.blood")
        verify_sha256(bsrc, sp["blood_sha256"], f"blood-clbg {case}/main.blood")
        verify_sha256(csrc, sp["c_sha256"], f"blood-clbg {case}/{sp['c_rel']}")
        db = cache_dir / f"blood-db-clbg-{case}"
        db.mkdir(parents=True, exist_ok=True)
        for sub in ("load", "check", "lint") + (("test",) if sp["is_arena"] else ()):
            run_cmd([str(blood_bin), "--db", str(db), sub, "."], cwd=kdir, env=benv)
        kind, vid = ("variant", "arena") if sp["is_arena"] else ("unmodified", None)
        for suf, eb, var, prim, role, desc in (
            (f"{case}-blood", [], "idiomatic_safe_arena" if sp["is_arena"] else "original", not sp["is_arena"], "primary", "Blood --release."),
            (f"{case}-blood-thin", ["--lto=thin"], "thin_lto", False, "diagnostic", "Blood --release --lto=thin."),
        ):
            out = bin_dir / suf
            run_cmd([str(blood_bin), "--db", str(db), "build", "--release", *eb, sp["entry"], "-o", str(out)], cwd=kdir, env=benv)
            entries.append(make_entry(
                suite="blood-clbg", case=case, language="blood", role=role, kind=kind, is_primary=prim,
                variant=var, variant_id=vid, semantic_tier=sp["semantic_tier"], binary=out, argv_extra=[sp["n"]],
                work_dir=work_dir, source=bsrc, source_sha256=sp["blood_sha256"], revision=repo["rev"],
                flags=f"BLOOD_CPU=x86-64-v3 blood build --release {' '.join(eb)} {sp['entry']}".replace("  ", " "),
                expected_stdout=sp["expected_stdout"], expected_sha256=sp["expected_stdout_sha256"],
                expected_bytes=sp["expected_stdout_bytes"], version="0.0.26", compiler_version=bver,
                origin_url=repo["origin_url"], license_name="MIT (anomalyco/blood-benchmarks) + BSD-3-Clause (CLBG)",
                notes=f"{sp['note']} {desc}",
            ))
        run_cmd([str(bin_dir / f"{case}-blood"), sp["scrub_n"]], cwd=work_dir, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "BLOOD_RT_SCRUB": "1"})
        for suf, var, prim, cextra, desc in sp["c_builds"]:
            out = bin_dir / suf
            run_cmd([str(clang_bin), "-O3", "-march=x86-64-v3", *cextra, str(csrc), "-lm", "-o", str(out)], cwd=work_dir, env=cenv)
            entries.append(make_entry(
                suite="blood-clbg", case=case, language="clang", role="diagnostic" if var == "nofma" else "reference",
                kind=kind, is_primary=prim, is_reference=(var != "nofma"), variant=var, variant_id=vid,
                semantic_tier="matched-flat-arena-c" if sp["is_arena"] else sp["semantic_tier"], binary=out,
                argv_extra=[sp["n"]], work_dir=work_dir, source=csrc, source_sha256=sp["c_sha256"], revision=repo["rev"],
                flags=" ".join(["clang", "-O3", "-march=x86-64-v3", *cextra, "-lm"]),
                expected_stdout=sp["expected_stdout"], expected_sha256=sp["expected_stdout_sha256"],
                expected_bytes=sp["expected_stdout_bytes"], version=parse_semver(cver), compiler_version=cver,
                origin_url=repo["origin_url"], license_name="MIT (anomalyco/blood-benchmarks) + BSD-3-Clause (CLBG)",
                notes=f"{sp['note']} {desc} Upstream receipt used clang-23; local host used {cver}.",
            ))
        if sp["is_arena"]:
            for bn in ("binary-trees-arena-blood", "binary-trees-arena-clang"):
                p = run_cmd([str(bin_dir / bn), "18"], cwd=work_dir, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
                if sha256_bytes(p.stdout) != PINS["bt_arena_n18_sha256"]:
                    raise RuntimeError(f"{bn} N=18 parity mismatch")
    return entries


def prepare_blood_threeway(*, grace_src: Path, blood_bin: Path, clang_info, work_dir: Path, cache_dir: Path, json_fixture: Path) -> list[dict]:
    repo = PINS["repos"]["grace"]
    verify_sha256(grace_src / "LICENSE", repo["license_sha256"], "egoist/grace LICENSE")
    for rel, sha in PINS["grace_blood_files"].items():
        verify_sha256(grace_src / rel, sha, f"egoist/grace {rel}")
    benv, bver = blood_env(blood_bin, clang_info, cache_dir)
    blood_dir, db = grace_src / "bench/blood", cache_dir / "blood-db-threeway"
    db.mkdir(parents=True, exist_ok=True)
    run_cmd([str(blood_bin), "--db", str(db), "load", "."], cwd=blood_dir, env=benv)
    run_cmd([str(blood_bin), "--db", str(db), "check", "."], cwd=blood_dir, env=benv)
    bin_dir = work_dir / "bin/blood-threeway"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrap_set = set(PINS["blood_wrap_cases"])
    extra_notes = {
        "tail_lcg": "Iterative loop (not self-tail recursion); LLVM -O3 coalesces 10 LCG steps/iter with 0 overflow traps in both checked and wrap.",
        "vec_sum": "Checked overflow traps inhibit LLVM AVX2 auto-vectorization (unblocked in overflow_wrap).",
        "sieve_50m": "Checked overflow traps inhibit AVX2 prime-sum scan (unblocked in overflow_wrap).",
        "crc32c": "Software lookup-table Castagnoli CRC32C implementation (std/hash.blood; no HW crc32q).",
        "heap": "4-ary implicit max-heap (std/heap/binary_heap.blood).",
        "json": "DOM parse (std.json.Doc.parse_bytes -> root.len()) over shared payload.json; NOT json_strict.",
    }
    entries = []
    for case, track, exp in PINS["threeway_cases"]:
        t1 = track == "track1_codegen"
        rel_src, ns = ("bench/blood/main.blood", "blood_bench") if t1 else ("bench/blood/std_bench.blood", "blood_std")
        variants = [(f"{case}-blood", f"{ns}.{case}.main", "original", True, "primary", "checked")]
        if case in wrap_set:
            variants.append((f"{case}-blood-wrap", f"{ns}.{case}_wrap.main", "overflow_wrap", False, "diagnostic", "wrap"))
        raw = exp.encode("utf-8")
        for suf, sym, var, prim, role, ov in variants:
            out = bin_dir / suf
            run_cmd([str(blood_bin), "--db", str(db), "build", "--release", sym, "-o", str(out)], cwd=blood_dir, env=benv)
            tail = f" {extra_notes[case]}" if case in extra_notes else ""
            entries.append(make_entry(
                suite="threeway", case=case, language="blood", role=role, kind="unmodified", is_primary=prim,
                variant=var, track=track, binary=out, argv_extra=[], work_dir=work_dir,
                source=grace_src / rel_src, source_sha256=PINS["grace_blood_files"][rel_src], revision=repo["rev_v052"],
                flags=f"BLOOD_CPU=x86-64-v3 blood build --release {sym}", expected_stdout=exp,
                expected_sha256=sha256_bytes(raw), expected_bytes=len(raw), version="0.0.26",
                compiler_version=bver, origin_url=repo["origin_url"], license_name="MIT",
                json_fixture=(json_fixture if case == "json" else None),
                notes=f"Untouched {rel_src} ({track}, overflow={ov}).{tail}",
            ))
    return entries


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--targets", nargs="+", choices=TARGETS, default=list(TARGETS))
    p.add_argument("--work-dir", type=Path, default=Path("build/upstream-work"))
    p.add_argument("--cache-dir", type=Path, help="Isolated cache/tmp dir OUTSIDE any git checkout.")
    p.add_argument("--fetch", action="store_true", help="Fetch pinned official repos & Linux x86-64 release tarballs.")
    p.add_argument("--grace-src", type=Path)
    p.add_argument("--ichor-src", type=Path)
    p.add_argument("--ichor-010-src", type=Path)
    p.add_argument("--blood-benchmarks-src", type=Path)
    p.add_argument("--grace-bin", type=Path)
    p.add_argument("--grace-tar", type=Path)
    p.add_argument("--grace-0217-bin", type=Path)
    p.add_argument("--grace-0217-tar", type=Path)
    p.add_argument("--blood-bin", type=Path)
    p.add_argument("--blood-tar", type=Path)
    p.add_argument("--clang", type=Path)
    p.add_argument("--clang-libdir", type=Path)
    p.add_argument("--json-fixture", type=Path, default=DEFAULT_JSON_FIXTURE)
    args = p.parse_args(argv)
    if len(set(args.targets)) != len(args.targets):
        p.error("duplicate entries in --targets")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    targets = set(args.targets)
    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    temp_ctx = None if args.cache_dir is not None else tempfile.TemporaryDirectory(prefix="gordon-upstream-cache-")
    cache_dir = (args.cache_dir if args.cache_dir is not None else Path(temp_ctx.name)).resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        json_fixture = args.json_fixture.resolve()
        if targets & {"grace", "grace-0.2.17", "ichor", "ichor-0.1.0", "blood-threeway"}:
            ensure_shared_json_fixture(json_fixture)
        clang_info = resolve_clang(args.clang, args.clang_libdir, cache_dir) if (targets & {"grace-0.2.17", "ichor-0.1.0", "blood-clbg", "blood-threeway"}) else None
        repos = PINS["repos"]
        grace_src = ensure_git_checkout("grace", repos["grace"]["url"], repos["grace"]["rev_v052"], explicit_src=args.grace_src, work_dir=work_dir, cache_dir=cache_dir, allow_fetch=args.fetch) if (targets & {"grace", "grace-0.2.17", "blood-threeway"}) else None
        ichor_src = ensure_git_checkout("ichor", repos["ichor"]["url"], repos["ichor"]["rev_v020"], explicit_src=args.ichor_src, work_dir=work_dir, cache_dir=cache_dir, allow_fetch=args.fetch) if (targets & {"ichor", "ichor-0.1.0"}) else None
        blood_bin = ensure_release_binary("blood-0.0.26", explicit_bin=args.blood_bin, explicit_tar=args.blood_tar, work_dir=work_dir, allow_fetch=args.fetch, verify_bin_sha=(args.blood_bin is None)) if (targets & {"blood-clbg", "blood-threeway"}) else None

        entries: list[dict] = []
        if "grace" in targets:
            gbin = ensure_release_binary("grace-v0.5.2", explicit_bin=args.grace_bin, explicit_tar=args.grace_tar, work_dir=work_dir, allow_fetch=args.fetch)
            entries.extend(prepare_grace("v0.5.2", grace_src=grace_src, grace_bin=gbin, clang_info=None, work_dir=work_dir, cache_dir=cache_dir, json_fixture=json_fixture))
        if "grace-0.2.17" in targets:
            gbin = ensure_release_binary("grace-v0.2.17", explicit_bin=args.grace_0217_bin, explicit_tar=args.grace_0217_tar, work_dir=work_dir, allow_fetch=args.fetch)
            entries.extend(prepare_grace("v0.2.17", grace_src=grace_src, grace_bin=gbin, clang_info=clang_info, work_dir=work_dir, cache_dir=cache_dir, json_fixture=json_fixture))
        if "ichor" in targets:
            entries.extend(prepare_ichor("v0.20.0", ichor_src=ichor_src, clang_info=None, work_dir=work_dir, cache_dir=cache_dir, json_fixture=json_fixture))
        if "ichor-0.1.0" in targets:
            isrc010 = ensure_ichor_010_source(explicit_010_src=args.ichor_010_src, ichor_src=ichor_src, work_dir=work_dir, cache_dir=cache_dir, allow_fetch=args.fetch)
            entries.extend(prepare_ichor("v0.1.0", ichor_src=isrc010, clang_info=clang_info, work_dir=work_dir, cache_dir=cache_dir, json_fixture=json_fixture))
        if "blood-clbg" in targets:
            bb_src = ensure_git_checkout("blood-benchmarks", repos["blood_benchmarks"]["url"], repos["blood_benchmarks"]["rev"], explicit_src=args.blood_benchmarks_src, work_dir=work_dir, cache_dir=cache_dir, allow_fetch=args.fetch)
            entries.extend(prepare_blood_clbg(blood_bench_src=bb_src, blood_bin=blood_bin, clang_info=clang_info, work_dir=work_dir, cache_dir=cache_dir))
        if "blood-threeway" in targets:
            entries.extend(prepare_blood_threeway(grace_src=grace_src, blood_bin=blood_bin, clang_info=clang_info, work_dir=work_dir, cache_dir=cache_dir, json_fixture=json_fixture))

        cases_path, sums_path = write_outputs(work_dir, entries)
        print(f"prepared {len(entries)} entries -> {cases_path}")
        print(f"checksums -> {sums_path}")
        return 0
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(f"upstream prepare failed: {err}")
