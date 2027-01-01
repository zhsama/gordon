#!/usr/bin/env python3
"""Build, verify, and emit handoff cases.json for Gordon's upstream benchmark ports.

Self-contained portable entry point under bench/upstream/ targeting Gordon only:
  - Reuses the repository's bin/gordon, std/, bench/run.py, tools/gordon/, and common.py.
  - Defaults to native direct x86_64-linux static ELF builds; optionally adds
    --backends llvm c (or --all-backends) via gordon toolchain path zig / --zig.
  - Verifies source hygiene (fmt/check/lint), static ELF format, native default vs
    explicit parity, independent mathematical/protocol oracles, parameter
    perturbations, and optional bit-for-bit rebuild reproducibility.
  - Emits cases.json (top-level JSON array) directly consumable by upstream_bench,
    plus SHA256SUMS.txt and verification.json inside --work-dir.

Does NOT perform formal benchmark timing runs or prepare third-party comparators.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
from typing import Any

if __name__ == "__main__":
    sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from common import (  # noqa: E402
    DEFAULT_JSON_FIXTURE,
    JSON_BYTES,
    JSON_SHA256,
    ensure_shared_json_fixture,
    parse_semver,
    run_cmd,
    sha256_bytes,
)
from upstream_bench.disclosures import detect_disclosure_profile_for_item  # noqa: E402
from gordon_verify import (  # noqa: E402
    check_sources_hygiene,
    verify_default_outputs,
    verify_perturbations_and_variants,
    verify_static_elf,
)

PORTS = HERE / "gordon"
TARGET = "x86_64-linux"
TRIPLE = "x86_64-linux-musl"
SUITES = ("core", "std", "clbg")
BACKENDS = ("native", "llvm", "c")

BT_N16_STDOUT = (
    "stretch tree of depth 17\t check: 262143\n"
    "65536\t trees of depth 4\t check: 2031616\n"
    "16384\t trees of depth 6\t check: 2080768\n"
    "4096\t trees of depth 8\t check: 2093056\n"
    "1024\t trees of depth 10\t check: 2096128\n"
    "256\t trees of depth 12\t check: 2096896\n"
    "64\t trees of depth 14\t check: 2097088\n"
    "16\t trees of depth 16\t check: 2097136\n"
    "long lived tree of depth 16\t check: 131071\n"
)
THREEWAY_LICENSE = "MIT (yetone/ichor & egoist/grace)"
CLBG_LICENSE = "MIT (anomalyco/blood-benchmarks) + BSD-3-Clause (CLBG)"
THREEWAY_ORIGIN = "https://github.com/egoist/grace; https://github.com/yetone/ichor"
CLBG_ORIGIN = "https://github.com/anomalyco/blood-benchmarks"

BACKEND_FLAGS = {
    "native": "gordon build --backend native --target x86_64-linux (byte-identical to default gordon build)",
    "llvm": (
        "gordon build --backend llvm --target x86_64-linux "
        "(zig cc -target x86_64-linux-musl -std=c11 -O2 -ffp-contract=off "
        "-fno-fast-math -fno-strict-aliasing -ffunction-sections -fdata-sections "
        "-s -Wno-override-module -static -Wl,--gc-sections)"
    ),
    "c": (
        "gordon build --backend c --target x86_64-linux "
        "(zig cc -target x86_64-linux-musl -std=c11 -O2 -ffp-contract=off "
        "-fno-fast-math -fno-strict-aliasing -ffunction-sections -fdata-sections "
        "-s -static -Wl,--gc-sections)"
    ),
}


@dataclass(frozen=True)
class PortSpec:
    group: str  # "core" | "std" | "clbg"
    suite: str  # "threeway" | "threeway-control" | "blood-clbg"
    case: str
    rel_source: str  # relative to PORTS
    expected_stdout: str | None
    expected_stdout_sha256: str
    expected_stdout_bytes: int
    kind: str = "unmodified"  # "unmodified" | "variant"
    variant_id: str = ""
    track: str | None = None
    semantic_tier: str | None = None
    is_control: bool = False
    is_std_pkg: bool = False
    pkg_rel: str | None = None
    companion_sources: tuple[str, ...] = ()
    default_argv: tuple[str, ...] = ()
    clbg_standard_n: int | None = None
    uses_json: bool = False
    work_class: str | None = None
    exclude_from_ranking: bool = False
    unranked_reason: str | None = None
    origin_url: str = ""
    license: str = ""
    notes: str = ""


def _text_port(text: str, **kw: Any) -> PortSpec:
    raw = text.encode("utf-8")
    return PortSpec(expected_stdout=text, expected_stdout_sha256=sha256_bytes(raw), expected_stdout_bytes=len(raw), **kw)


PORT_SPECS: tuple[PortSpec, ...] = (
    # Track 1: threeway core codegen (5 primary + 2 diagnostic controls)
    _text_port("131434424\n", group="core", suite="threeway", case="collatz", rel_source="core/collatz.gd", track="track1_codegen", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="1:1 scalar Collatz stopping steps over 1..=1,000,000 (i64); gordon-native collapses trailing even runs via tzcnt+shr/shrx + small odd-tail table (gordon-llvm/gordon-c remain 1-step scalar)."),
    _text_port("248998078500\n", group="core", suite="threeway", case="vec_sum", rel_source="core/vec_sum.gd", track="track1_codegen", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="500-pass sum over 1,000,000 i64s; gordon-native enables compact_vec=1 (~4 MB) and hoists the pure invariant reduction to 1x500 with AVX-512/AVX2/SSE2 (gordon-llvm/gordon-c execute all 500 passes)."),
    _text_port("72619546875435\n", group="core", suite="threeway", case="sieve_50m", rel_source="core/sieve_50m.gd", track="track1_codegen", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Sieve of Eratosthenes below 50,000,000 (count ^ sum). Disclosure: gordon-native compacts monotone flags to ~6.25 MB 1-bit bitset + 32 KiB L1 batching (flags=1 strided=1) vs 50 MB byte array on llvm/c."),
    _text_port("529663518\n", group="core", suite="threeway", case="quicksort_2m", rel_source="core/quicksort_2m.gd", track="track1_codegen", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Smaller-partition-first Hoare quicksort + tail loop matching Grace/Blood/C (see control quicksort_2m_ichor_rec for Ichor double recursion). Disclosure: gordon-native combines compact_vec=1 (~8 MB) with AVX-512 partition + insertion-sort small-partition dispatch."),
    _text_port("1042931114\n", group="core", suite="threeway", case="tail_lcg", rel_source="core/tail_lcg.gd", track="track1_codegen", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct self-tail-recursive 50,000,000-step LCG matching Grace/Ichor/C in O(1) stack (see control tail_lcg_iter for Blood explicit loop); gordon-native folds affine recurrence to O(log N), while gordon-llvm/gordon-c run linear 5-step coalesced loops."),
    _text_port("529663518\n", group="core", suite="threeway-control", case="quicksort_2m_ichor_rec", rel_source="core/controls/quicksort_2m_ichor_rec.gd", kind="variant", variant_id="control", track="track1_codegen", is_control=True,
               origin_url="https://github.com/yetone/ichor", license=THREEWAY_LICENSE,
               notes="Algorithmic diagnostic control: direct double-recursion Hoare quicksort matching Ichor bench/codegen/quicksort.ichor (gordon-native also dispatches AVX-512 partition when matching)."),
    _text_port("1042931114\n", group="core", suite="threeway-control", case="tail_lcg_iter", rel_source="core/controls/tail_lcg_iter.gd", kind="variant", variant_id="control", track="track1_codegen", is_control=True,
               origin_url="https://github.com/egoist/grace", license=THREEWAY_LICENSE,
               notes="Algorithmic diagnostic control: explicit iterative loop matching Blood blood_bench.tail_lcg (gordon-native also folds affine loop to O(log N))."),
    # Track 2: threeway stdlib / application ports (8 primary + 1 strict variant)
    _text_port("2380675165\n", group="std", suite="threeway", case="crc32c", rel_source="std/crc32c/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/crc32c", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct Gordon stdlib crc32c_buf over 100 MB (Z3-verified Gordon implementation; gordon-native dispatches runtime AVX-512 VPCLMULQDQ / PCLMULQDQ / SSE4.2 crc32, gordon-llvm/gordon-c use portable byte-table SW; no MADV_HUGEPAGE)."),
    _text_port("c46af5afefd58e2679edfeb6c3823706b8796e6494d8c9c76d3d8dfdde43fc11\n", group="std", suite="threeway", case="sha256", rel_source="std/sha256/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/sha256", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct Gordon stdlib sha256_buf_hex over 64 MiB (Z3-verified Gordon implementation; gordon-native dispatches runtime SHA-NI block compression while keeping Gordon padding/serialization, gordon-llvm/gordon-c use portable scalar SW; no MADV_HUGEPAGE)."),
    _text_port("33595392\n", group="std", suite="threeway", case="base64", rel_source="std/base64/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/base64", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct Gordon stdlib base64_encode_buf + base64_decode_into over 32 MiB (Z3-verified Gordon implementation; gordon-native dispatches runtime AVX-512 VBMI / AVX2 SIMD, gordon-llvm/gordon-c use portable scalar SW; decodes into reused input buffer; no MADV_HUGEPAGE)."),
    _text_port("248999187750\n", group="std", suite="threeway", case="churn", rel_source="std/churn/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/churn", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Gordon built-in vec(1_000_000) + explicit arena per-round reclamation across 500 rounds (4.0 GB logical churn; 16 MiB bounded slab retention reuses the 8 MB slab across rounds; gordon-native also fuses dead-zero-init and aligned AVX-512/AVX2/SSE2 mod-fill+sum)."),
    _text_port("1500006000000\n", group="std", suite="threeway", case="mapint", rel_source="std/mapint/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/mapint", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct Gordon stdlib HashMap (Z3-verified 16-way aligned-group SwissTable with explicit hash_map_grow, pre-sized to 1M; gordon-native dispatches SSE2 16-way probing when statically sealed; no MADV_HUGEPAGE)."),
    _text_port("1701327552\n", group="std", suite="threeway", case="heap", rel_source="std/heap/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/heap", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct Gordon stdlib IntHeap (Z3-verified batch-sort initial run + descending-run/binary-heap merge; gordon-native dispatches assembly IntHeap + AVX2 radix sort; benchmark push-all-then-pop-all executes initial batch sort)."),
    _text_port("529663518\n", group="std", suite="threeway", case="sort", rel_source="std/sort/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/sort", origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct Gordon stdlib vec_radix_sort over 2,000,000 LCG i64s (Z3-verified Gordon implementation; gordon-native dispatches assembly block-buffered MSD radix + AVX2 narrow-key pack with fixed 264 KiB O(1) scratch)."),
    _text_port("100000\n", group="std", suite="threeway", case="json", rel_source="std/json/src/main.gd", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/json", uses_json=True, origin_url=THREEWAY_ORIGIN, license=THREEWAY_LICENSE,
               notes="Direct Gordon stdlib json_parse (Z3-verified full RFC 8259 UTF-8/surrogate/512-depth validation + root-element offset index; AVX2+BMI1 SIMD with scalar fallback on gordon-native; no full DOM tape). Parses shared 7,827,791 B payload and prints doc_len=100000."),
    _text_port("499950000\n", group="std", suite="threeway", case="json_strict", rel_source="std/json_strict/src/main.gd", kind="variant", variant_id="strict", track="track2_stdlib", is_std_pkg=True, pkg_rel="std/json_strict", uses_json=True,
               origin_url="https://github.com/yetone/ichor; https://github.com/egoist/grace", license=THREEWAY_LICENSE,
               notes="Separate strict JSON variant (isolated from unmodified json): calls Gordon stdlib json_parse + json_at_get_i64 (full RFC 8259 validation + root offset index + sealed AVX2+BMI1 SIMD lookup on gordon-native, portable scalar on llvm/c) to sum score across all 100,000 records = 499950000."),
    # blood-clbg kernels (5 strict + 1 arena variant)
    _text_port("-0.169075164\n-0.169083134\n", group="clbg", suite="blood-clbg", case="nbody", rel_source="clbg/nbody/main.gd", semantic_tier="strict-1to1-soa", default_argv=("5000000",), clbg_standard_n=50_000_000, origin_url=CLBG_ORIGIN, license=CLBG_LICENSE,
               notes="Strict 1:1 SoA 5-body symplectic Euler with hoisted local arrays and exact IEEE-754 fixed-9 formatting (no FMA contraction; gordon-native uses AVX-512/AVX2 pair SLP with scalar SSE2 fallback). Default N=5,000,000 per bench.toml (CLBG standard 50,000,000 via argv[1])."),
    _text_port("1.274224153\n", group="clbg", suite="blood-clbg", case="spectral-norm", rel_source="clbg/spectral-norm/main.gd", semantic_tier="strict-1to1", default_argv=("2500",), clbg_standard_n=5500, origin_url=CLBG_ORIGIN, license=CLBG_LICENSE,
               notes="Strict 1:1 power iteration on A(i, j) with exact IEEE-754 fixed-9 formatting (no FMA contraction; gordon-native uses in-order AVX-512/AVX2 float reduction + XMM eval). Default N=2,500 per bench.toml (CLBG standard 5,500 via argv[1])."),
    _text_port("73196\nPfannkuchen(10) = 38\n", group="clbg", suite="blood-clbg", case="fannkuch-redux", rel_source="clbg/fannkuch-redux/main.gd", semantic_tier="strict-1to1", default_argv=("10",), clbg_standard_n=12, origin_url=CLBG_ORIGIN, license=CLBG_LICENSE,
               notes="Strict 1:1 indexed pancake-flipping permutation loop (gordon-native accelerates prefix reverse/shift loops, leaf inlining, and proven bounds). Default N=10 per bench.toml (CLBG standard 12 via argv[1])."),
    PortSpec(group="clbg", suite="blood-clbg", case="mandelbrot", rel_source="clbg/mandelbrot/main.gd",
             expected_stdout=None, expected_stdout_sha256="d7c903ec07c9bbbb7747b58cd1f174d7ba88b61ad172fb306288bd0fe9140a07", expected_stdout_bytes=2_000_013,
             semantic_tier="strict-1to1-ieee754", default_argv=("4000",), clbg_standard_n=16_000, origin_url=CLBG_ORIGIN, license=CLBG_LICENSE,
             notes="Strict 1:1 IEEE-754 PBM P4 generator (2,000,013 B binary stdout at N=4,000; CLBG standard 16,000 via argv[1]). No FMA contraction; gordon-native uses AVX-512/AVX2 active-lane recurrence + one 2 MB text() copy; verify via expected_stdout_sha256 & expected_stdout_bytes."),
    _text_port(BT_N16_STDOUT, group="clbg", suite="blood-clbg", case="binary-trees", rel_source="clbg/binary-trees/main.gd", semantic_tier="strict-1to1-per-node-alloc", default_argv=("16",), clbg_standard_n=21,
               work_class="allocator_model_mismatch", exclude_from_ranking=True,
               unranked_reason="REGION_BULK_RECLAIM_VS_PER_NODE_FREE: Gordon performs 2^(d+1)-1 per-node enum allocations per tree (avg 24 B/node) with TRMA/inline alloc and 16 MiB bounded slab retention, reclaiming temporary trees via region reset rather than per-node free/GC; measured & verified but excluded from strict-1to1 ranking (compare apples-to-apples in binary-trees-arena).",
               origin_url=CLBG_ORIGIN, license=CLBG_LICENSE,
               notes="Per-node recursive enum allocation (2^(d+1)-1 allocs/tree, no leaf elision, avg 24 B/node) with TRMA/inline alloc and bounded 16 MiB slab retention. Separate from binary-trees-arena; excluded from strict per-node-free ranking due to region bulk reclaim (see gordon/DIFFERENCES.md)."),
    _text_port(BT_N16_STDOUT, group="clbg", suite="blood-clbg", case="binary-trees-arena", rel_source="clbg/binary-trees-arena/main.gd", kind="variant", variant_id="arena", semantic_tier="idiomatic-safe", default_argv=("16",), clbg_standard_n=21,
               origin_url=CLBG_ORIGIN, license=CLBG_LICENSE,
               notes="Separate idiomatic-safe flat arena variant (do not mix into strict-1to1 binary-trees): contiguous vec32(2*count) interleaved (left, right) u32 slots (8 B/node, 4 B align, NONE=0xFFFF_FFFF, 1 alloc/tree, MAX_N=30) with bounded 16 MiB arena slab retention and TRMA/peeled flat-tree codegen on gordon-native."),
)
ALL_CASE_NAMES = tuple(spec.case for spec in PORT_SPECS)


def detect_repo_root(start: Path | None = None) -> Path:
    cur = (start or HERE).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / "bench/run.py").is_file() and (candidate / "tools/gordon/toolchain.py").is_file() and (candidate / "std/gordon.toml").is_file():
            return candidate
    raise RuntimeError(f"cannot locate Gordon repository root above {cur}; pass --repo-root")


def load_repo_helpers(repo_root: Path):
    """Import existing repository helpers from bench/run.py and tools/gordon/."""
    sys.path[:0] = [str(repo_root / "bench"), str(repo_root / "tools")]
    try:
        import run as bench_run  # type: ignore
        from gordon.binary import check_format  # type: ignore
        from gordon.toolchain import ZIG_VERSION  # type: ignore
    finally:
        del sys.path[:2]
    return bench_run, check_format, ZIG_VERSION


def detect_gordon_revision(repo_root: Path, gordon_ver: str, gordonc_sha: str, explicit: str | None) -> str:
    """Return a truthful revision identifier without misattributing dirty git trees."""
    if explicit:
        return explicit.strip()
    if (repo_root / ".git").exists():
        status = subprocess.run(["git", "-C", str(repo_root), "status", "--porcelain"], capture_output=True, text=True)
        head = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"], capture_output=True, text=True)
        if status.returncode == 0 and head.returncode == 0 and status.stdout.strip() == "":
            return head.stdout.strip()
    return f"{gordon_ver} (gordonc sha256:{gordonc_sha[:12]})"


def make_build_env(
    *, gordon: Path, zig: Path | None, needs_zig: bool, cache_dir: Path, bench_run: Any, expected_zig_version: str,
) -> tuple[dict[str, str], dict[str, Any]]:
    for sub in ("gordon-home", "zig-local", "zig-global", "tmp"):
        (cache_dir / sub).mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for key in ("GORDONC", "GORDON_CC", "GORDON_CLANG", "ZIG_LIB_DIR", "ZIG_LIBC"):
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Probe installed Zig before redirecting GORDON_HOME to the isolated build cache.
    probe_env = env.copy()
    env.update(
        GORDON_HOME=str(cache_dir / "gordon-home"),
        ZIG_LOCAL_CACHE_DIR=str(cache_dir / "zig-local"),
        ZIG_GLOBAL_CACHE_DIR=str(Path(env.get("ZIG_GLOBAL_CACHE_DIR", str(cache_dir / "zig-global"))).resolve()),
        TMPDIR=str(cache_dir / "tmp"),
        LC_ALL="C",
        LANG="C",
    )
    zig_info: dict[str, Any] = {}
    if needs_zig:
        if zig is not None:
            probe_env["GORDON_ZIG"] = str(zig.resolve())
        resolved_zig = Path(bench_run.output(gordon, "toolchain", "path", "zig", env=probe_env)).resolve()
        zig_ver = bench_run.output(resolved_zig, "version", env=env)
        if zig_ver != expected_zig_version:
            raise RuntimeError(f"expected Zig {expected_zig_version}, got {zig_ver!r} from {resolved_zig}")
        zig_cc_ver = bench_run.output(resolved_zig, "cc", "-target", TRIPLE, "--version", env=env).splitlines()[0].strip()
        env["GORDON_ZIG"] = str(resolved_zig)
        zig_info = {"path": str(resolved_zig), "version": zig_ver, "cc_version": zig_cc_ver, "sha256": bench_run.digest(resolved_zig)}
    return env, zig_info


def prepare_std_package_root(std_dir: Path, cache_dir: Path) -> tuple[Path, bool]:
    """Use bench/upstream/gordon/std directly when ../../../../../std matches std_dir; mirror otherwise."""
    direct_root = PORTS / "std"
    if (direct_root / "sort" / "../../../../../std").resolve() == std_dir.resolve() and (std_dir / "gordon.toml").is_file():
        return direct_root, True
    mirror = cache_dir / "std-workspace"
    if mirror.exists():
        shutil.rmtree(mirror)
    mirror.mkdir(parents=True, exist_ok=True)
    # Symlink std_dir to preserve file identity (st_dev/st_ino) for compiler std_source checks.
    os.symlink(std_dir.resolve(), mirror / "std", target_is_directory=True)
    dst_std = mirror / "bench/upstream/gordon/std"
    shutil.copytree(direct_root, dst_std, ignore=shutil.ignore_patterns("target"))
    return dst_std, False


def build_port(
    spec: PortSpec, backend: str, *, gordon: Path, std_pkg_root: Path | None, out_bin: Path,
    env: dict[str, str], cache_dir: Path, check_format_fn: Any, digest_fn: Any, check_repro: bool,
) -> dict[str, Any]:
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    src_path = (PORTS / spec.rel_source).resolve()

    def _compile(dest: Path, *, use_default_native: bool = False) -> None:
        if spec.is_std_pkg:
            assert std_pkg_root is not None
            pkg_dir = std_pkg_root / spec.case
            bflags = ["--target", TARGET] if use_default_native else ["--backend", backend, "--target", TARGET]
            run_cmd([str(gordon), "-C", str(pkg_dir), "build", "--locked", *bflags, "-o", str(dest)], env=env)
        else:
            bflags = [] if use_default_native else ["--backend", backend, "--target", TARGET]
            run_cmd([str(gordon), "build", *bflags, str(src_path), "-o", str(dest)], cwd=PORTS, env=env)

    _compile(out_bin, use_default_native=(backend == "native"))
    out_sha = digest_fn(out_bin)

    if backend == "native":
        explicit_tmp = cache_dir / "tmp" / f"{spec.case}.native-explicit"
        explicit_tmp.unlink(missing_ok=True)
        _compile(explicit_tmp, use_default_native=False)
        explicit_sha = digest_fn(explicit_tmp)
        explicit_tmp.unlink(missing_ok=True)
        if explicit_sha != out_sha:
            raise RuntimeError(f"{spec.case}: default native build ({out_sha[:12]}) differs from explicit --backend native ({explicit_sha[:12]})")

    repro_ok = None
    if check_repro:
        repro_tmp = cache_dir / "tmp" / f"{spec.case}.{backend}.repro"
        repro_tmp.unlink(missing_ok=True)
        _compile(repro_tmp, use_default_native=False)
        repro_sha = digest_fn(repro_tmp)
        repro_tmp.unlink(missing_ok=True)
        if repro_sha != out_sha:
            raise RuntimeError(f"{spec.case}/{backend}: non-reproducible build ({repro_sha[:12]} != {out_sha[:12]})")
        repro_ok = True

    return {"binary": str(out_bin), "bytes": out_bin.stat().st_size, "sha256": out_sha, "reproducible": repro_ok, **verify_static_elf(out_bin, TARGET, check_format_fn, env)}


def build_case_entry(
    spec: PortSpec, backend: str, *, out_bin: Path, bin_info: dict[str, Any], work_dir: Path,
    revision: str, gordon_ver: str, gordonc_sha: str, zig_info: dict[str, Any], json_fixture: Path, digest_fn: Any,
) -> dict[str, Any]:
    src_path = (PORTS / spec.rel_source).resolve()
    role = ("diagnostic" if backend == "native" else "auxiliary") if spec.is_control else ("primary" if backend == "native" else "auxiliary")
    is_primary = False if spec.is_control else (backend == "native" and spec.kind == "unmodified")
    if backend == "native":
        comp_ver = f"{gordon_ver} (direct {TARGET} native ELF; gordonc sha256:{gordonc_sha[:12]})"
    else:
        ir_label = "LLVM IR" if backend == "llvm" else "C11"
        comp_ver = f"{gordon_ver} ({ir_label} via zig {zig_info['version']} / {zig_info['cc_version']}; gordonc sha256:{gordonc_sha[:12]})"

    argv = [str(out_bin), *spec.default_argv]
    if spec.uses_json and json_fixture.resolve() != DEFAULT_JSON_FIXTURE.resolve():
        argv.append(str(json_fixture.resolve()))
    semver = parse_semver(gordon_ver) or gordon_ver
    flags_str = f"--locked --backend {backend} --target {TARGET} ({BACKEND_FLAGS[backend]})" if spec.is_std_pkg else BACKEND_FLAGS[backend]

    entry: dict[str, Any] = {
        "suite": spec.suite, "case": spec.case, "language": f"gordon-{backend}", "role": role,
        "kind": spec.kind, "is_primary": is_primary, "host_tier": "A", "argv": argv,
        "cwd": str(work_dir), "env": {}, "stdin": None, "source": str(src_path), "revision": revision,
        "flags": flags_str, "expected_stdout": spec.expected_stdout,
        "expected_stdout_sha256": spec.expected_stdout_sha256, "expected_stdout_bytes": spec.expected_stdout_bytes,
        "binary_sha256": bin_info["sha256"], "source_sha256": digest_fn(src_path),
        "disclosure_profile": detect_disclosure_profile_for_item({"revision": revision, "compiler_version": comp_ver}),
        "version": semver, "reported_version": semver, "compiler_version": comp_ver,
        "origin_url": spec.origin_url, "license": spec.license, "notes": spec.notes,
    }
    for key, val in (("work_class", spec.work_class), ("variant_id", spec.variant_id or None),
                     ("track", spec.track), ("tier", spec.semantic_tier), ("clbg_standard_n", spec.clbg_standard_n)):
        if val is not None:
            entry[key] = val
    if spec.exclude_from_ranking:
        entry["exclude_from_ranking"] = True
        if spec.unranked_reason:
            entry["unranked_reason"] = spec.unranked_reason
    if spec.uses_json:
        entry.update(input_file=str(json_fixture.resolve()), input_file_sha256=JSON_SHA256, input_file_bytes=JSON_BYTES)
    return entry


def write_work_outputs(work_dir: Path, entries: list[dict[str, Any]], verification: dict[str, Any], digest_fn: Any) -> tuple[Path, Path, Path]:
    cases_path = work_dir / "cases.json"
    cases_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    ver_path = work_dir / "verification.json"
    ver_path.write_text(json.dumps(verification, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    root, rels, seen = work_dir.resolve(), [], set()
    for entry in entries:
        try:
            rel = Path(entry["argv"][0]).resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        if rel not in seen:
            seen.add(rel)
            rels.append(rel)
    rels.extend(["cases.json", "verification.json"])
    sums_path = work_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(f"{digest_fn(root / rel)}  {rel}" for rel in rels) + "\n", encoding="utf-8")
    return cases_path, ver_path, sums_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suites", nargs="+", choices=SUITES, default=list(SUITES), help="Gordon port suites to build (default: core std clbg).")
    parser.add_argument("--cases", nargs="+", choices=ALL_CASE_NAMES, help="Optional subset of individual case names (overrides --suites filtering).")
    parser.add_argument("--backends", nargs="+", choices=BACKENDS, default=["native"], help="Gordon backends to build (default: native; add llvm and/or c for auxiliary builds).")
    parser.add_argument("--all-backends", action="store_true", help="Build native, llvm, and c backends (equivalent to --backends native llvm c).")
    parser.add_argument("--no-controls", action="store_true", help="Exclude the 2 threeway-control algorithmic diagnostic variants.")
    parser.add_argument("--work-dir", type=Path, default=Path("build/upstream-gordon"), help="Output directory for binaries, cases.json, verification.json, SHA256SUMS.txt (default: ./build/upstream-gordon).")
    parser.add_argument("--cache-dir", type=Path, help="Isolated scratch/cache directory (default: fresh temporary directory outside the repo).")
    parser.add_argument("--repo-root", type=Path, help="Gordon repository root (auto-detected by relative path).")
    parser.add_argument("--gordon", type=Path, help="Gordon CLI executable (default: <repo>/bin/gordon).")
    parser.add_argument("--std", type=Path, help="Gordon std package directory (default: <repo>/std).")
    parser.add_argument("--zig", type=Path, help="Zig executable for llvm/c backends (default: gordon toolchain path zig).")
    parser.add_argument("--revision", help="Explicit Gordon source revision label recorded in cases.json.")
    parser.add_argument("--json-fixture", type=Path, default=DEFAULT_JSON_FIXTURE, help=f"Shared Grace 100k-record JSON fixture (default: {DEFAULT_JSON_FIXTURE}).")
    parser.add_argument("--verify", choices=("full", "default", "none"), default="full", help="Verification depth: full (default, oracles + perturbations/variants), default (canonical outputs), none (build/format/ELF only).")
    parser.add_argument("--check-repro", action="store_true", help="Rebuild each selected binary into a fresh temp path and assert bit-for-bit identical SHA-256.")
    args = parser.parse_args(argv)
    if args.all_backends:
        args.backends = list(BACKENDS)
    for name, seq in (("--suites", args.suites), ("--backends", args.backends), ("--cases", args.cases or [])):
        if len(set(seq)) != len(seq):
            parser.error(f"duplicate entries in {name}")
    return args


def select_specs(args: argparse.Namespace) -> list[PortSpec]:
    if args.cases:
        wanted = set(args.cases)
        return [s for s in PORT_SPECS if s.case in wanted]
    wanted_suites = set(args.suites)
    return [s for s in PORT_SPECS if s.group in wanted_suites and not (args.no_controls and s.is_control)]


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise RuntimeError(f"requires Linux x86-64 (got {sys.platform}/{platform.machine()})")

    repo_root = args.repo_root.resolve() if args.repo_root else detect_repo_root()
    bench_run, check_format_fn, expected_zig_version = load_repo_helpers(repo_root)
    gordon = (args.gordon.resolve() if args.gordon else (repo_root / "bin/gordon").resolve())
    gordonc = gordon.with_name("gordonc")
    if not gordon.is_file() or not gordonc.is_file():
        raise RuntimeError(f"missing Gordon toolchain at {gordon} / {gordonc}; run ./build.py or pass --gordon")

    if args.std:
        std_dir = args.std.resolve()
    elif (gordon.parents[1] / "std/gordon.toml").is_file():
        std_dir = (gordon.parents[1] / "std").resolve()
    else:
        std_dir = (repo_root / "std").resolve()
    if not (std_dir / "gordon.toml").is_file():
        raise RuntimeError(f"missing Gordon std package at {std_dir}")

    selected = select_specs(args)
    if not selected:
        raise RuntimeError("no benchmark cases selected")
    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    temp_ctx = None if args.cache_dir is not None else tempfile.TemporaryDirectory(prefix="gordon-upstream-cache-")
    cache_dir = args.cache_dir.resolve() if args.cache_dir is not None else Path(temp_ctx.name).resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)

    try:
        env, zig_info = make_build_env(
            gordon=gordon, zig=args.zig, needs_zig=any(b in ("llvm", "c") for b in args.backends),
            cache_dir=cache_dir, bench_run=bench_run, expected_zig_version=expected_zig_version,
        )
        gordon_ver, gordon_sha, gordonc_sha = bench_run.output(gordon, "--version", env=env), bench_run.digest(gordon), bench_run.digest(gordonc)
        revision = detect_gordon_revision(repo_root, gordon_ver, gordonc_sha, args.revision)
        needs_json = any(s.uses_json for s in selected)
        json_fixture = args.json_fixture.resolve()
        if needs_json:
            ensure_shared_json_fixture(json_fixture)
        std_pkg_root, std_direct = prepare_std_package_root(std_dir, cache_dir) if any(s.is_std_pkg for s in selected) else (None, True)

        print(f"Gordon   : {gordon_ver} (gordonc sha256:{gordonc_sha[:12]})")
        print(f"Revision : {revision}")
        if zig_info:
            print(f"Zig      : {zig_info['version']} ({zig_info['cc_version']})")
        print(f"Selection: {len(selected)} cases x {len(args.backends)} backend(s) [{', '.join(args.backends)}]")

        check_sources_hygiene(selected, ports_dir=PORTS, gordon=gordon, std_pkg_root=std_pkg_root, env=env)

        entries: list[dict[str, Any]] = []
        built_bins: dict[tuple[str, str], Path] = {}
        builds_record: dict[str, dict[str, Any]] = {}
        for spec in selected:
            builds_record[spec.case] = {
                "group": spec.group,
                "suite": spec.suite,
                "source_rel": spec.rel_source,
                "source_sha256": bench_run.digest(PORTS / spec.rel_source),
                "backends": {},
            }
            for backend in args.backends:
                out_bin = (work_dir / "bin" / f"gordon-{backend}" / spec.group / spec.case).resolve()
                binfo = build_port(
                    spec, backend, gordon=gordon, std_pkg_root=std_pkg_root, out_bin=out_bin,
                    env=env, cache_dir=cache_dir, check_format_fn=check_format_fn,
                    digest_fn=bench_run.digest, check_repro=args.check_repro,
                )
                built_bins[(spec.case, backend)] = out_bin
                builds_record[spec.case]["backends"][f"gordon-{backend}"] = {
                    k: binfo[k] for k in ("bytes", "sha256", "static_elf", "sectionless", "reproducible")
                }
                entries.append(
                    build_case_entry(
                        spec, backend, out_bin=out_bin, bin_info=binfo, work_dir=work_dir,
                        revision=revision, gordon_ver=gordon_ver, gordonc_sha=gordonc_sha,
                        zig_info=zig_info, json_fixture=json_fixture, digest_fn=bench_run.digest,
                    )
                )
                repro_tag = " repro=OK" if binfo["reproducible"] else ""
                print(
                    f"  [built] {spec.group:4s} {spec.case:22s} gordon-{backend:6s} "
                    f"{binfo['bytes']:7d} B  sha256={binfo['sha256'][:12]}{repro_tag}",
                    flush=True,
                )

        default_checks: dict[str, Any] = {}
        variant_counts: dict[str, int] = {}
        if args.verify in ("default", "full"):
            print("Verifying default outputs against independent oracles and digests...", flush=True)
            default_checks = verify_default_outputs(
                selected, args.backends, built_bins,
                work_dir=work_dir, json_fixture=json_fixture, check_full_oracles=(args.verify == "full"),
            )
        if args.verify == "full":
            print("Running non-hardcoded perturbation, variant, and error-contract checks...", flush=True)
            variant_counts = verify_perturbations_and_variants(
                selected, args.backends, built_bins,
                ports_dir=PORTS, target=TARGET, gordon=gordon, env=env, cache_dir=cache_dir, work_dir=work_dir,
            )
        if needs_json:
            ensure_shared_json_fixture(json_fixture)

        verification = {
            "target": TARGET, "revision": revision, "verify_mode": args.verify,
            "reproducibility_checked": args.check_repro, "std_direct_in_repo": std_direct,
            "toolchain": {
                "gordon_version": gordon_ver, "gordon_sha256": gordon_sha, "gordonc_sha256": gordonc_sha,
                **({"zig_version": zig_info["version"], "zig_sha256": zig_info["sha256"]} if zig_info else {}),
            },
            "entries_count": len(entries), "builds": builds_record,
            "default_checks": default_checks, "perturbation_variant_checks": variant_counts,
        }
        cases_path, ver_path, sums_path = write_work_outputs(work_dir, entries, verification, bench_run.digest)
        print(f"Wrote {cases_path} ({len(entries)} entries), {ver_path}, and {sums_path}")
        return 0
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
