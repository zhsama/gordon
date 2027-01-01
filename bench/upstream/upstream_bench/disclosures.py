"""Exact-key workload, representation, HW/SW tier, and case-ranking policy registry.

All compiler/algorithmic/allocator disclosures are keyed strictly by
(suite, case, participant_id) — never by fragile substring matching on notes —
so classifications stay identical across local and portable manifests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DISCLOSURE_PROFILE_V1_LEGACY = "gordon-v1-ab93eb57"
DISCLOSURE_PROFILE_V2_CURRENT = "gordon-v2-current"
VALID_DISCLOSURE_PROFILES = frozenset({
    DISCLOSURE_PROFILE_V1_LEGACY,
    DISCLOSURE_PROFILE_V2_CURRENT,
})

# Frozen historical Gordon SDK/commit identity from results/linux-x86_64-run{1,2}.json.
FROZEN_V1_GORDONC_SHAS = frozenset({
    "1b8dea4ea67c34939a87d0bd549e81da3c3d7a297f14f2f79cad6af0e9b7e945",
})
FROZEN_V1_REVISIONS = frozenset({
    "ab93eb575c17ef71e49ec61e574446e1b004803d",
})
FROZEN_V1_GORDONC_PREFIX = "gordonc sha256:1b8dea4ea67c"


@dataclass(frozen=True)
class WorkloadDisclosure:
    work_class: str  # "standard" | "compiler_rewritten" | "representation_optimized" | "algo_discrepancy" | "allocator_model_mismatch" | "same_actual_work"
    short_tag: str
    summary: str
    hw_tier: str | None = None  # "hardware" | "software" | None
    exclude_from_ranking: bool = False
    unranked_reason: str | None = None


@dataclass(frozen=True)
class CaseRankingPolicy:
    track: str | None
    allow_unified_ranking: bool
    group_by_hw_tier: bool = False
    absolute_only: bool = False
    policy_note: str = ""


# Canonical threeway case -> track map (eliminates manifest-order dependence).
THREEWAY_TRACK_BY_CASE: dict[str, str] = {
    "collatz": "track1_codegen",
    "vec_sum": "track1_codegen",
    "sieve_50m": "track1_codegen",
    "quicksort_2m": "track1_codegen",
    "tail_lcg": "track1_codegen",
    "crc32c": "track2_stdlib",
    "sha256": "track2_stdlib",
    "base64": "track2_stdlib",
    "churn": "track2_stdlib",
    "mapint": "track2_stdlib",
    "heap": "track2_stdlib",
    "sort": "track2_stdlib",
    "json": "track2_stdlib",
    "json_strict": "track2_stdlib",
}

# Explicit case-level ranking policy (points ② & ③).
CASE_RANKING_POLICIES: dict[tuple[str, str], CaseRankingPolicy] = {
    # Track 1 (5 codegen cases): 0/5 execute strictly identical work/representation across all 4 default primary compilers.
    ("threeway", "collatz"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Default Grace v0.5.2 (tzcnt+shrx) & Ichor v0.20.0 (MOP_CTZ64) collapse even runs vs scalar loop in Gordon/Blood/historical; no unified ranking across differing work.",
    ),
    ("threeway", "vec_sum"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Grace v0.5.2/0.2.17 & Ichor v0.20/0.1.0 fold 500 passes into 1x500 (8 MB) vs full 500 passes (4 GB) in Gordon/Blood/ichor:no_alg_opt; no unified ranking or cross-work multiplier.",
    ),
    ("threeway", "sieve_50m"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Gordon native compacts 50 MB->6.25 MB bitset+L1 batching, Grace v0.5.2 L2-tiles 256 KiB vs unblocked 50 MB arrays; no unified ranking.",
    ),
    ("threeway", "quicksort_2m"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Grace v0.5.2 rewrites to branchless BlockQuicksort (B=32), Gordon native compacts 16->8 MB stride, Ichor uses double recursion; no unified ranking.",
    ),
    ("threeway", "tail_lcg"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Grace v0.5.2/0.2.17 & Ichor v0.20/0.1.0 fold 50M steps to O(log N) (<1 ms startup), ichor-v0.1.0-llvm:no_alg_opt coalesces 16 steps/iter (LLVM -O3), Blood checked/wrap coalesce 10 steps/iter, Gordon LLVM/C coalesce 5 steps/iter vs 50M literal steps in Gordon native & ichor:no_alg_opt; no unified ranking or ratio.",
    ),
    # Track 2 (8 stdlib/app-port cases + json_strict): ONLY sort and mapint are directly rankable.
    ("threeway", "sort"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=True,
        policy_note="Directly rankable std.sort (all four primaries dispatch O(N) radix sort on 2,000,000 i64s: Gordon vec_radix_sort, Ichor LSD/MSD radix, Grace MSB radix for n>=2048, Blood MSD radix for i64 n>=512).",
    ),
    ("threeway", "mapint"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=True,
        policy_note="Directly rankable std.Map; all four benchmarks request initial capacity 1,000,000 (Gordon IntMap is fixed-capacity non-growable; Grace/Ichor SwissTable and Blood Map are growable implementations constructed via with_capacity(1_000_000)).",
    ),
    ("threeway", "heap"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: Grace 0.5.2 radix-merge+loser-tree vs Gordon app-wrapped binary heap vs Blood & Ichor v0.20 4-ary heap vs Ichor 0.1.0 8-ary heap.",
    ),
    ("threeway", "churn"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: per-iteration OS page reallocation in Gordon built-in vec/arena vs allocator page reuse in peers + Ichor auto-vectorization.",
    ),
    ("threeway", "json"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: full tape (Gordon app-port, Blood, Grace 0.2.17) vs validate/count-only (Grace 0.5.2) vs lazy on-demand (Ichor); Gordon is self-written app-port.",
    ),
    ("threeway", "json_strict"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, absolute_only=True,
        policy_note="Absolute timings only (no ranking/ratio): Gordon app-port full tape vs Ichor on-demand score sum.",
    ),
    ("threeway", "crc32c"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW (runtime CPUID dispatch with optional AVX-512 VPCLMULQDQ bulk path + SSE4.2 tail/fallback in Grace v0.5.2 & Ichor v0.20.0; SSE4.2 crc32 in Grace v0.2.17 & Ichor v0.1.0) vs SW (Blood 4-way slicing-by-8/16, Gordon app-port slicing-by-8, Ichor portable); no unified ranking.",
    ),
    ("threeway", "sha256"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW (SHA-NI) vs SW/Scalar (Ichor 0.1.0 scalar, Ichor no_hw_sha2/portable, Gordon app-port SW); no unified ranking.",
    ),
    ("threeway", "base64"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW/SIMD (runtime optional AVX-512 VBMI + AVX2 dispatch in Grace v0.5.2 & Ichor v0.20.0; AVX2 SIMD in Grace v0.2.17 & Blood) vs SW/Scalar (Ichor 0.1.0 scalar, Ichor portable, Gordon app-port SW); no unified ranking.",
    ),
    # CLBG: 4 strictly comparable + binary-trees (Gordon unranked -> solo Blood) + independent binary-trees-arena.
    ("blood-clbg", "nbody"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 SoA 5-body (note ISA/FMA: Clang FMA vs Clang nofma 0-FMA, Blood AVX2 0-FMA, Gordon native scalar SSE2, Gordon LLVM/C -O2).",
    ),
    ("blood-clbg", "spectral-norm"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 power iteration (note Clang FMA vs Clang nofma 0-FMA, Gordon LLVM/C -O2 baseline SSE2).",
    ),
    ("blood-clbg", "fannkuch-redux"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 indexed permutation loop (Blood checked arithmetic vs Gordon/Clang).",
    ),
    ("blood-clbg", "mandelbrot"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 IEEE-754 0-FMA PBM P4 (2,000,013 B SHA-256 verified; Gordon adds one 2 MB text() copy).",
    ),
    ("blood-clbg", "binary-trees"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Gordon per-node alloc uses O(1) region bulk reclaim -> UNRANKED; sole remaining primary Blood is not awarded #1.",
    ),
    ("blood-clbg", "binary-trees-arena"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Independent matched 8 B/node flat-arena variant (isolated from strict per-node binary-trees; Gordon switches <256 KiB bump reset vs >=256 KiB mmap/munmap).",
    ),
}


# Current Gordon (gordon-v2-current) case ranking policy overrides.
# Historical reports (gordon-v1-ab93eb57) continue using CASE_RANKING_POLICIES verbatim.
CURRENT_CASE_RANKING_POLICIES: dict[tuple[str, str], CaseRankingPolicy] = {
    ("threeway", "collatz"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Default Gordon native (tzcnt+shr/shrx + odd-tail table), Grace v0.5.2 (tzcnt+shrx), & Ichor v0.20.0 (MOP_CTZ64) collapse even runs vs scalar loop in Blood/historical/Gordon LLVM+C; no unified ranking across differing work.",
    ),
    ("threeway", "vec_sum"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Gordon native (compact_vec=1 + 1x500 hoist + AVX-512/AVX2), Grace v0.5.2/0.2.17, & Ichor v0.20/0.1.0 fold 500 passes into 1x500 vs full 500 passes (4 GB) in Blood/ichor:no_alg_opt/Gordon LLVM+C; no unified ranking or cross-work multiplier.",
    ),
    ("threeway", "quicksort_2m"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Gordon native combines compact_vec=1 (~8 MB) + AVX-512 partition/insertion dispatch, Grace v0.5.2 rewrites to BlockQuicksort (B=32), Ichor uses double recursion; no unified ranking.",
    ),
    ("threeway", "tail_lcg"): CaseRankingPolicy(
        track="track1_codegen", allow_unified_ranking=False,
        policy_note="Gordon native, Grace v0.5.2/0.2.17, & Ichor v0.20/0.1.0 fold 50M steps to O(log N) (<1 ms startup); ichor-v0.1.0-llvm:no_alg_opt coalesces 16 steps/iter, Blood checked/wrap coalesce 10 steps/iter, Gordon LLVM/C coalesce 5 steps/iter vs 50M literal steps in ichor:no_alg_opt; no unified ranking or ratio.",
    ),
    ("threeway", "sort"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=True,
        policy_note="Directly rankable std.sort (all four primaries dispatch O(N) radix sort on 2,000,000 i64s: Gordon std vec_radix_sort with native AVX2 block-radix/264 KiB O(1) scratch, Ichor LSD/MSD radix, Grace MSB radix for n>=2048, Blood MSD radix for i64 n>=512).",
    ),
    ("threeway", "mapint"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=True,
        policy_note="Directly rankable std.Map; all four benchmarks request initial capacity 1,000,000 (Gordon std HashMap 16-way SwissTable with explicit hash_map_grow, Grace/Ichor SwissTable, and Blood Map).",
    ),
    ("threeway", "heap"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: Gordon std IntHeap (batch-sort initial run + descending-run/binary-heap merge) and Grace 0.5.2 (radix-merge+loser-tree) vs Blood & Ichor v0.20 4-ary heap vs Ichor 0.1.0 8-ary heap.",
    ),
    ("threeway", "churn"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: Gordon built-in vec/arena retains slabs <=16 MiB (reusing the 8 MB slab across rounds) and gordon-native fuses affine mod-fill+sum (4.0 GB logical writes) vs allocator page reuse in peers.",
    ),
    ("threeway", "json"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: full tape (Blood, Grace 0.2.17) vs validate/count-only (Grace 0.5.2) vs validated root-offset index/on-demand (Gordon std json_parse, Ichor).",
    ),
    ("threeway", "json_strict"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, absolute_only=True,
        policy_note="Absolute timings only (no ranking/ratio): Gordon std json_parse + json_at_get_i64 (full validation + root offset index + on-demand lookup) vs Ichor on-demand score sum.",
    ),
    ("threeway", "crc32c"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW (runtime CPUID+XGETBV AVX-512 VPCLMULQDQ / PCLMULQDQ / SSE4.2 dispatch in Gordon native std, Grace v0.5.2, & Ichor v0.20.0; SSE4.2 crc32 in Grace v0.2.17 & Ichor v0.1.0) vs SW (Blood 4-way slicing-by-8/16, Gordon LLVM/C std byte-table, Ichor portable); no unified ranking.",
    ),
    ("threeway", "sha256"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW (SHA-NI in Gordon native std, Grace, Ichor, & Blood) vs SW/Scalar (Ichor 0.1.0 scalar, Ichor no_hw_sha2/portable, Gordon LLVM/C std scalar); no unified ranking.",
    ),
    ("threeway", "base64"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW/SIMD (runtime optional AVX-512 VBMI + AVX2 dispatch in Gordon native std, Grace v0.5.2, & Ichor v0.20.0; AVX2 SIMD in Grace v0.2.17 & Blood) vs SW/Scalar (Ichor 0.1.0 scalar, Ichor portable, Gordon LLVM/C std scalar); no unified ranking.",
    ),
    ("blood-clbg", "nbody"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 SoA 5-body (note ISA/FMA: Clang FMA vs Clang nofma 0-FMA, Blood AVX2 0-FMA, Gordon native AVX-512/AVX2 pair SLP 0-FMA, Gordon LLVM/C -O2).",
    ),
    ("blood-clbg", "spectral-norm"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 power iteration (note Clang FMA vs Clang nofma 0-FMA, Gordon native in-order AVX-512/AVX2 0-FMA, Gordon LLVM/C -O2 baseline SSE2).",
    ),
    ("blood-clbg", "fannkuch-redux"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 indexed permutation loop (Blood checked arithmetic vs Gordon native prefix-reverse/shift & Clang).",
    ),
    ("blood-clbg", "mandelbrot"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 IEEE-754 0-FMA PBM P4 (2,000,013 B SHA-256 verified; Gordon native uses AVX-512/AVX2 active-lane recurrence + one 2 MB text() copy).",
    ),
    ("blood-clbg", "binary-trees"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Gordon per-node alloc uses region bulk reclaim (with TRMA/inline alloc & 16 MiB slab retention) -> UNRANKED; sole remaining primary Blood is not awarded #1.",
    ),
    ("blood-clbg", "binary-trees-arena"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Independent matched 8 B/node flat-arena variant (isolated from strict per-node binary-trees; Gordon retains arena slabs up to 16 MiB to avoid repeated mmap/munmap).",
    ),
}


def get_case_policy(
    suite: str,
    case: str,
    *,
    profile: str = DISCLOSURE_PROFILE_V2_CURRENT,
) -> CaseRankingPolicy:
    if profile == DISCLOSURE_PROFILE_V2_CURRENT and (suite, case) in CURRENT_CASE_RANKING_POLICIES:
        return CURRENT_CASE_RANKING_POLICIES[(suite, case)]
    if (suite, case) in CASE_RANKING_POLICIES:
        return CASE_RANKING_POLICIES[(suite, case)]
    if suite.endswith("-control"):
        return CaseRankingPolicy(track="control", allow_unified_ranking=False, policy_note="Diagnostic control variant.")
    return CaseRankingPolicy(track=THREEWAY_TRACK_BY_CASE.get(case), allow_unified_ranking=True)


# Exact-key registry: (suite, case, participant_id) -> WorkloadDisclosure
KNOWN_DISCLOSURES: dict[tuple[str, str, str], WorkloadDisclosure] = {
    # ===================== TRACK 1: collatz =====================
    ("threeway", "collatz", "grace"): WorkloadDisclosure(
        "compiler_rewritten", "OPT:TZCNT_SHRX_PARITY",
        "Grace v0.5.2 opt_parity_shift_loop collapses trailing /2 runs via tzcnt+shrx (no CLI disable flag).",
    ),
    ("threeway", "collatz", "grace-0.2.17"): WorkloadDisclosure(
        "standard", "SCALAR_1STEP",
        "Grace v0.2.17 LLVM scalar 1-step/iter Collatz loop.",
    ),
    ("threeway", "collatz", "ichor"): WorkloadDisclosure(
        "compiler_rewritten", "OPT:MOP_CTZ64_PARITY",
        "Ichor v0.20.0 mir_opt applies guarded MOP_CTZ64 parity-collapse (tzcnt/bsf; no CLI disable flag).",
    ),
    ("threeway", "collatz", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "standard", "SCALAR_1STEP",
        "Ichor v0.1.0 LLVM emits pure scalar 1-step/iter Collatz loop (0 tzcnt, 0 bsf).",
    ),
    ("threeway", "collatz", "blood"): WorkloadDisclosure(
        "standard", "SCALAR_CHECKED_OVF",
        "Blood default scalar loop with 4 jo/jno overflow checks in hot loop.",
    ),
    ("threeway", "collatz", "blood:overflow_wrap"): WorkloadDisclosure(
        "same_actual_work", "SCALAR_WRAP_CMOVNE",
        "Blood @overflow(wrap) scalar branchless cmovne loop, 0 overflow traps.",
    ),
    **{
        ("threeway", "collatz", b): WorkloadDisclosure(
            "standard", "SCALAR_1STEP",
            f"{b} executes full 1..1,000,000 scalar 1-step/iter loop.",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },

    # ===================== TRACK 1: vec_sum =====================
    ("threeway", "vec_sum", "grace"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:500->1x500",
        "Grace v0.5.2 opt_hoist_invariant_reduction folds 500 passes into 1 pass*500 (8 MB) + single prealloc + AVX2 vpaddq (no CLI disable flag).",
    ),
    ("threeway", "vec_sum", "grace-0.2.17"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:500->1x500",
        "Grace v0.2.17 LLVM folds 500 outer passes into 1 pass*500 + AVX2 vpaddq.",
    ),
    ("threeway", "vec_sum", "ichor"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:500->1x500",
        "Ichor v0.20.0 try_cg_hoisted_while folds 500 passes into 1 pass*500 + AVX2 vpaddq (see ichor:no_alg_opt).",
    ),
    ("threeway", "vec_sum", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:500->1x500",
        "Ichor v0.1.0 LLVM default folds 500 passes into 1 pass*500 (see ichor-v0.1.0-llvm:no_alg_opt).",
    ),
    ("threeway", "vec_sum", "ichor:no_alg_opt"): WorkloadDisclosure(
        "same_actual_work", "FULL_500_PASSES(AVX2)",
        "Ichor v0.20.0 --no-alg-opt diagnostic: executes all 500 passes (4 GB reads) with AVX2 vpaddq.",
    ),
    ("threeway", "vec_sum", "ichor-v0.1.0-llvm:no_alg_opt"): WorkloadDisclosure(
        "same_actual_work", "FULL_500_PASSES(LLVM)",
        "Ichor v0.1.0 --no-alg-opt diagnostic: executes all 500 passes (4 GB reads).",
    ),
    ("threeway", "vec_sum", "blood"): WorkloadDisclosure(
        "standard", "FULL_500_PASSES(SCALAR_OVF)",
        "Blood default executes all 500 passes (4 GB); checked-overflow jo traps block LLVM AVX2 vectorization (forced scalar).",
    ),
    ("threeway", "vec_sum", "blood:overflow_wrap"): WorkloadDisclosure(
        "same_actual_work", "FULL_500_PASSES(AVX2_WRAP)",
        "Blood @overflow(wrap) executes all 500 passes (4 GB); unlocks 4x ymm AVX2 vpaddq.",
    ),
    ("threeway", "vec_sum", "gordon-native"): WorkloadDisclosure(
        "standard", "FULL_500_PASSES(AVX2)",
        "Executes all 500 passes (4 GB read); runtime CPUID AVX2 vpaddq (SSE2 fallback); no hoisting.",
    ),
    ("threeway", "vec_sum", "gordon-llvm"): WorkloadDisclosure(
        "standard", "FULL_500_PASSES(SSE2)",
        "Executes all 500 passes (4 GB read); LLVM -O2 baseline SSE2 paddq; no hoisting.",
    ),
    ("threeway", "vec_sum", "gordon-c"): WorkloadDisclosure(
        "standard", "FULL_500_PASSES(SSE2)",
        "Executes all 500 passes (4 GB read); Clang -O2 baseline SSE2 paddq; no hoisting.",
    ),

    # ===================== TRACK 1: sieve_50m =====================
    ("threeway", "sieve_50m", "gordon-native"): WorkloadDisclosure(
        "representation_optimized", "REPR_OPT:50MB->6.25MB_BITSET",
        "Source allocates 50 MB byte buffer, but default gordon-native lowers to ~6.25 MB 1-bit bitset + 32 KiB L1-batched deferred marking (not bandwidth-equivalent to 50 MB byte arrays).",
    ),
    ("threeway", "sieve_50m", "grace"): WorkloadDisclosure(
        "representation_optimized", "ALGO_OPT:256KB_L2_TILED",
        "Grace v0.5.2 opt_tile_strided_u8_sieve rewrites 50 MB byte sieve to 256 KiB L2-tiled segmented sieve + 8x unroll + AVX2 scan (no CLI disable flag).",
    ),
    ("threeway", "sieve_50m", "grace-0.2.17"): WorkloadDisclosure(
        "standard", "50MB_UNBLOCKED_LLVM",
        "Grace v0.2.17 unblocked 50 MB byte array + LLVM vector scan.",
    ),
    ("threeway", "sieve_50m", "ichor"): WorkloadDisclosure(
        "standard", "50MB_UNBLOCKED_AVX2_SCAN",
        "Ichor v0.20.0 unblocked 50 MB byte array (MOP_BYTES_STRIDE_FILL 4x + AVX2 MOP_BYTES_COUNT_SUM_EQ).",
    ),
    ("threeway", "sieve_50m", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "standard", "50MB_UNBLOCKED_LLVM",
        "Ichor v0.1.0 unblocked 50 MB byte array + LLVM scan.",
    ),
    ("threeway", "sieve_50m", "blood"): WorkloadDisclosure(
        "standard", "50MB_UNBLOCKED_SCALAR_OVF",
        "Blood default unblocked 50 MB byte array; checked-overflow jo traps force scalar count/sum scan.",
    ),
    ("threeway", "sieve_50m", "blood:overflow_wrap"): WorkloadDisclosure(
        "same_actual_work", "50MB_UNBLOCKED_AVX2_WRAP",
        "Blood @overflow(wrap) unblocked 50 MB byte array; unlocks AVX2 vpmovsxbq scan.",
    ),
    **{
        ("threeway", "sieve_50m", b): WorkloadDisclosure(
            "standard", "50MB_UNBLOCKED_SSE2",
            f"{b} allocates full 50 MB byte array + baseline SSE2 scan (-O2).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },

    # ===================== TRACK 1: quicksort_2m =====================
    ("threeway", "quicksort_2m", "gordon-native"): WorkloadDisclosure(
        "representation_optimized", "REPR_OPT:16MB->8MB_COMPACT",
        "Default gordon-native compact_vec=1 narrows proven [0, 2^31-1] i64 elements to 4-byte stride (~8 MB touched vs 16 MB); smaller-partition-first matching Grace/Blood/C.",
    ),
    ("threeway", "quicksort_2m", "grace"): WorkloadDisclosure(
        "compiler_rewritten", "ALGO_OPT:BLOCK_QSORT_B32",
        "Grace v0.5.2 opt_hoare_bce rewrites scalar Hoare partition into branchless BlockQuicksort (B=32, subarrays>=64) + BCE (no CLI disable flag).",
    ),
    ("threeway", "quicksort_2m", "grace-0.2.17"): WorkloadDisclosure(
        "standard", "16MB_HOARE_SMALLFIRST",
        "Grace v0.2.17 16 MB i64 scalar Hoare + smaller-partition-first.",
    ),
    ("threeway", "quicksort_2m", "ichor"): WorkloadDisclosure(
        "algo_discrepancy", "ALGO_DIFF:DOUBLE_REC_RTCO",
        "Upstream Ichor uses direct double recursion (right branch tail-call-optimized to jmp, left recurses unconditionally; see control quicksort_2m_ichor_rec).",
    ),
    ("threeway", "quicksort_2m", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "algo_discrepancy", "ALGO_DIFF:DOUBLE_REC_RTCO",
        "Historical Ichor v0.1.0 uses direct double recursion (LLVM right-branch TCO).",
    ),
    ("threeway", "quicksort_2m", "blood"): WorkloadDisclosure(
        "standard", "16MB_HOARE_CHECKED_OVF",
        "Blood default 16 MB i64 smaller-partition-first Hoare with checked overflow traps.",
    ),
    ("threeway", "quicksort_2m", "blood:overflow_wrap"): WorkloadDisclosure(
        "same_actual_work", "16MB_HOARE_WRAP",
        "Blood @overflow(wrap) 16 MB i64 smaller-partition-first Hoare, 0 loop traps.",
    ),
    **{
        ("threeway", "quicksort_2m", b): WorkloadDisclosure(
            "standard", "16MB_HOARE_SMALLFIRST",
            f"{b} full 16 MB i64 smaller-partition-first Hoare (-O2).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },

    # ===================== TRACK 1: tail_lcg =====================
    ("threeway", "tail_lcg", "grace"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:50M->O(logN)",
        "Grace v0.5.2 opt_affine_recurrence folds 50M steps to ~26-iter O(log N) matrix exponentiation (<1 ms startup; no CLI disable flag).",
    ),
    ("threeway", "tail_lcg", "grace-0.2.17"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:50M->O(logN)",
        "Grace v0.2.17 <grace_opt_affine_pow> folds 50M steps to O(log N) matrix exponentiation.",
    ),
    ("threeway", "tail_lcg", "ichor"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:50M->O(logN)",
        "Ichor v0.20.0 try_cg_affine_tailrec folds 50M steps to ~26-iter O(log N) exponentiation (<1 ms startup; see ichor:no_alg_opt).",
    ),
    ("threeway", "tail_lcg", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:50M->O(logN)",
        "Ichor v0.1.0 default folds 50M steps to O(log N) matrix exponentiation (see ichor-v0.1.0-llvm:no_alg_opt).",
    ),
    ("threeway", "tail_lcg", "ichor:no_alg_opt"): WorkloadDisclosure(
        "same_actual_work", "TAILREC_50M_STEPS",
        "Ichor v0.20.0 --no-alg-opt diagnostic: literal 50,000,000 tail-call LCG steps.",
    ),
    ("threeway", "tail_lcg", "ichor-v0.1.0-llvm:no_alg_opt"): WorkloadDisclosure(
        "representation_optimized", "TAILREC_16STEP_COALESCE",
        "Ichor v0.1.0 --no-alg-opt disables Ichor O(log N) fold, but Clang/LLVM -O3 coalesces 16 affine LCG steps/iter (add $0x10, 3.125M iters).",
    ),
    ("threeway", "tail_lcg", "blood"): WorkloadDisclosure(
        "representation_optimized", "ITER+10STEP_COALESCE",
        "Upstream Blood uses iterative loop/continue (not self-recursion); LLVM -O3 proves 0 overflow traps and coalesces 10 LCG steps/iter (add $0xa, 5M iters, identical hot loop to blood:overflow_wrap; see control tail_lcg_iter).",
    ),
    ("threeway", "tail_lcg", "blood:overflow_wrap"): WorkloadDisclosure(
        "representation_optimized", "ITER+10STEP_COALESCE",
        "Blood @overflow(wrap) uses iterative loop/continue; LLVM -O3 coalesces 10 LCG steps/iter (add $0xa, 5M iters, identical hot loop to checked blood).",
    ),
    ("threeway", "tail_lcg", "gordon-native"): WorkloadDisclosure(
        "standard", "TAILREC_50M_STEPS",
        "Direct self-tail recursion (O(1) stack backedge); executes all 50,000,000 individual LCG steps.",
    ),
    ("threeway", "tail_lcg", "gordon-llvm"): WorkloadDisclosure(
        "representation_optimized", "TAILREC_5STEP_COALESCE",
        "Direct self-tail recursion -> CFG backedge; LLVM -O2 coalesces 5 affine steps/iter (10M iters, linear O(N)).",
    ),
    ("threeway", "tail_lcg", "gordon-c"): WorkloadDisclosure(
        "representation_optimized", "TAILREC_5STEP_COALESCE",
        "Direct self-tail recursion -> goto loop; Clang -O2 coalesces 5 affine steps/iter (10M iters, linear O(N)).",
    ),

    # ===================== TRACK 2: sort & mapint (Directly Rankable) =====================
    **{
        ("threeway", "sort", b): WorkloadDisclosure(
            "standard", "STD:vec_radix_sort",
            "Direct Gordon stdlib vec_radix_sort (O(N) radix sort over 2M i64s).",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "sort", "ichor"): WorkloadDisclosure("standard", "STD:radix_sort", "Ichor std.sort O(N) block-buffered LSD/MSD radix sort."),
    ("threeway", "sort", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "STD:radix_sort", "Ichor v0.1.0 std.sort O(N) radix sort."),
    ("threeway", "sort", "grace"): WorkloadDisclosure("standard", "STD:msb_radix_sort", "Grace v0.5.2 std.sort.asc dispatches in-place 8-bit MSB radix sort for n>=2048 (PDQSort fallback for small buckets; benchmark comment is stale)."),
    ("threeway", "sort", "grace-0.2.17"): WorkloadDisclosure("standard", "STD:msd_lsd_radix", "Grace v0.2.17 std.sort.asc dispatches ips4o MSD / LSD radix sort on 2M i64s."),
    ("threeway", "sort", "blood"): WorkloadDisclosure("standard", "STD:msd_radix_sort", "Blood std.slice.sort_unstable<i64> dispatches sort_u64_msd_inplace (in-place MSD radix sort) for n>=512."),
    **{
        ("threeway", "mapint", b): WorkloadDisclosure(
            "standard", "STD:IntMap(cap=1M,fixed)",
            "Gordon stdlib IntMap initialized with capacity 1,000,000 (fixed-capacity non-growable implementation; all four callers pre-size to 1M).",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "mapint", "ichor"): WorkloadDisclosure("standard", "STD:SwissTable(cap=1M)", "Ichor v0.20.0 SwissTable HashMap constructed via with_capacity(1_000_000) (growable implementation)."),
    ("threeway", "mapint", "grace"): WorkloadDisclosure("standard", "STD:SwissTable(cap=1M)", "Grace v0.5.2 SwissTable HashMap constructed via with_capacity(1_000_000) (growable implementation)."),
    ("threeway", "mapint", "blood"): WorkloadDisclosure("standard", "STD:Map(cap=1M)", "Blood std.Map<i64,i64> constructed via with_capacity(1_000_000) (growable implementation)."),

    # ===================== TRACK 2: heap (No Unified Ranking) =====================
    ("threeway", "heap", "grace"): WorkloadDisclosure(
        "algo_discrepancy", "ALGO:RADIX_MERGE+LOSER_TREE",
        "Grace v0.5.2 uses radix-merge + loser-tree structure rather than a standard binary/k-ary heap.",
    ),
    ("threeway", "heap", "grace-0.2.17"): WorkloadDisclosure("standard", "STD:HEAP", "Grace v0.2.17 std heap."),
    **{
        ("threeway", "heap", b): WorkloadDisclosure(
            "standard", "APP_WRAP+STD:BINARY_HEAP",
            "Gordon application wrapper + stdlib vec_sift_down 2-ary binary heap.",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "heap", "blood"): WorkloadDisclosure("standard", "STD:4ARY_HEAP", "Blood std.BinaryHeap 4-ary d-heap."),
    ("threeway", "heap", "ichor"): WorkloadDisclosure("standard", "STD:4ARY_HEAP", "Ichor v0.20.0 std 4-ary heap."),
    ("threeway", "heap", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "STD:8ARY_HEAP", "Ichor v0.1.0 std 8-ary heap."),

    # ===================== TRACK 2: churn (No Unified Ranking) =====================
    **{
        ("threeway", "churn", b): WorkloadDisclosure(
            "allocator_model_mismatch", "BUILTIN:PAGE_REALLOC",
            "Gordon built-in vec/arena triggers repeated per-iteration OS page reallocation (see measured minflt) vs allocator page reuse in peers.",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "churn", "ichor"): WorkloadDisclosure(
        "representation_optimized", "PAGE_REUSE+AUTOVEC",
        "Ichor v0.20.0 reuses allocator pages with compiler auto-vectorization (see measured minflt).",
    ),
    ("threeway", "churn", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "PAGE_REUSE", "Ichor v0.1.0 allocator page reuse (see measured minflt)."),
    ("threeway", "churn", "grace"): WorkloadDisclosure("standard", "PAGE_REUSE", "Grace v0.5.2 allocator page reuse (see measured minflt)."),
    ("threeway", "churn", "grace-0.2.17"): WorkloadDisclosure("standard", "PAGE_REUSE", "Grace v0.2.17 allocator page reuse (see measured minflt)."),
    ("threeway", "churn", "blood"): WorkloadDisclosure("standard", "PAGE_REUSE", "Blood allocator page reuse (see measured minflt)."),
    ("threeway", "churn", "blood:overflow_wrap"): WorkloadDisclosure("same_actual_work", "PAGE_REUSE_WRAP", "Blood @overflow(wrap) allocator page reuse (see measured minflt)."),

    # ===================== TRACK 2: json & json_strict (No Unified Ranking) =====================
    **{
        ("threeway", "json", b): WorkloadDisclosure(
            "standard", "APP_PORT:FULL_TAPE(NOT_STDLIB)",
            "Self-written Gordon app-port building full tape (NOT built-in stdlib JSON; see measured Med Peak RSS); reads Grace 7,827,791 B payload.json.",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "json", "blood"): WorkloadDisclosure("standard", "STD:FULL_TAPE", "Blood std.json builds full tape (see measured Med Peak RSS)."),
    ("threeway", "json", "grace-0.2.17"): WorkloadDisclosure("standard", "STD:FULL_TAPE", "Grace v0.2.17 std.json builds full tape (see measured Med Peak RSS)."),
    ("threeway", "json", "grace"): WorkloadDisclosure(
        "representation_optimized", "STD:VALIDATE_COUNT_ONLY",
        "Grace v0.5.2 validates & counts structural elements without materializing a full DOM/tape (see measured Med Peak RSS).",
    ),
    ("threeway", "json", "ichor"): WorkloadDisclosure(
        "representation_optimized", "STD:LAZY_ON_DEMAND",
        "Ichor v0.20.0 lazy on-demand parser without full DOM materialization (see measured Med Peak RSS).",
    ),
    ("threeway", "json", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "representation_optimized", "STD:LAZY_ON_DEMAND",
        "Ichor v0.1.0 lazy on-demand parser without full DOM materialization (see measured Med Peak RSS).",
    ),
    **{
        ("threeway", "json_strict", b): WorkloadDisclosure(
            "standard", "APP_PORT:FULL_TAPE(ABS_ONLY)",
            "Self-written Gordon app-port full tape summing score=499950000 (NOT stdlib; absolute time only).",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "json_strict", "ichor"): WorkloadDisclosure(
        "standard", "STD:ON_DEMAND_SUM(ABS_ONLY)",
        "Ichor v0.20.0 on-demand parser summing score=499950000 (absolute time only).",
    ),
    ("threeway", "json_strict", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "standard", "STD:ON_DEMAND_SUM(ABS_ONLY)",
        "Ichor v0.1.0 on-demand parser summing score=499950000 (absolute time only).",
    ),

    # ===================== TRACK 2: crc32c / sha256 / base64 (HW vs SW, No Unified Ranking) =====================
    ("threeway", "crc32c", "grace"): WorkloadDisclosure("standard", "HW:VPCLMUL_OR_SSE42", "Grace v0.5.2 runtime CPUID+XGETBV dispatch with optional AVX-512 VPCLMULQDQ bulk path (binary contains vpclmulqdq/zmm) and SSE4.2 crc32 tail/fallback.", hw_tier="hardware"),
    ("threeway", "crc32c", "grace-0.2.17"): WorkloadDisclosure("standard", "HW:SSE42_CRC32C", "Grace v0.2.17 std.hash.crc32c SSE4.2 hardware CRC-32C path (binary contains crc32 insns).", hw_tier="hardware"),
    ("threeway", "crc32c", "ichor"): WorkloadDisclosure("standard", "HW:VPCLMUL_OR_SSE42", "Ichor v0.20.0 runtime CPUID+XGETBV dispatch with optional AVX-512 VPCLMULQDQ bulk path (binary contains vpclmulqdq/zmm) and SSE4.2 crc32 tail/fallback.", hw_tier="hardware"),
    ("threeway", "crc32c", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "HW:SSE42_CRC32C", "Ichor v0.1.0 std.hash.crc32c LLVM hardware CRC-32C path (binary contains crc32 insns).", hw_tier="hardware"),
    ("threeway", "crc32c", "blood"): WorkloadDisclosure("standard", "SW:STD_CRC32C_4WAY_SB8", "Blood std.hash.crc32c pure-software 4-way parallel slicing-by-8/16 (0 crc32/pclmul insns in binary).", hw_tier="software"),
    ("threeway", "crc32c", "ichor-v0.1.0-llvm:portable"): WorkloadDisclosure("same_actual_work", "SW:PORTABLE_CRC32C", "Ichor v0.1.0 --arch portable software CRC-32C (0 crc32/pclmul insns in binary).", hw_tier="software"),
    **{
        ("threeway", "crc32c", b): WorkloadDisclosure(
            "standard", "SW:APP_PORT(NOT_STDLIB)",
            "Self-written pure Gordon software slicing-by-8 CRC-32C app-port (0 crc32/pclmul insns; NOT built-in stdlib).",
            hw_tier="software",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },

    ("threeway", "sha256", "grace"): WorkloadDisclosure("standard", "HW:SHA_NI", "Grace v0.5.2 std SHA-256 hardware SHA-NI path (binary contains sha256 insns).", hw_tier="hardware"),
    ("threeway", "sha256", "grace-0.2.17"): WorkloadDisclosure("standard", "HW:SHA_NI", "Grace v0.2.17 std SHA-256 hardware SHA-NI path (binary contains sha256 insns).", hw_tier="hardware"),
    ("threeway", "sha256", "ichor"): WorkloadDisclosure("standard", "HW:SHA_NI", "Ichor v0.20.0 runtime CPUID SHA-NI dispatch (binary contains sha256 insns; opt-out via ICHOR_NO_HW_SHA2=1).", hw_tier="hardware"),
    ("threeway", "sha256", "blood"): WorkloadDisclosure("standard", "HW:SHA_NI", "Blood std.crypto.sha256 hardware SHA-NI path (binary contains sha256 insns).", hw_tier="hardware"),
    ("threeway", "sha256", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "SW:SCALAR_SHA256", "Ichor v0.1.0 scalar FIPS 180-4 SHA-256 (0 sha256 insns in binary).", hw_tier="software"),
    ("threeway", "sha256", "ichor:no_hw_sha2"): WorkloadDisclosure("same_actual_work", "SW:SCALAR_NO_HW_SHA2", "Ichor v0.20.0 with ICHOR_NO_HW_SHA2=1 selecting scalar FIPS 180-4 path at runtime (shares binary containing guarded sha256 insns).", hw_tier="software"),
    ("threeway", "sha256", "ichor-v0.1.0-llvm:portable"): WorkloadDisclosure("same_actual_work", "SW:PORTABLE_SHA256", "Ichor v0.1.0 --arch portable scalar SHA-256 (0 sha256 insns in binary).", hw_tier="software"),
    **{
        ("threeway", "sha256", b): WorkloadDisclosure(
            "standard", "SW:APP_PORT(NOT_STDLIB)",
            "Self-written pure Gordon scalar FIPS 180-4 SHA-256 app-port + std(binary,hex) (0 sha256 insns; NOT built-in stdlib SHA-256).",
            hw_tier="software",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },

    ("threeway", "base64", "grace"): WorkloadDisclosure("standard", "HW:SIMD_VBMI_OR_AVX2", "Grace v0.5.2 std.enc Muła-Lemire SIMD Base64 with runtime CPUID+XGETBV dispatch (binary contains optional AVX-512 VBMI vpermb and AVX2 vpshufb paths).", hw_tier="hardware"),
    ("threeway", "base64", "grace-0.2.17"): WorkloadDisclosure("standard", "HW:AVX2_SIMD_BASE64", "Grace v0.2.17 std.enc SIMD Base64 (binary contains AVX2 vpshufb paths).", hw_tier="hardware"),
    ("threeway", "base64", "ichor"): WorkloadDisclosure("standard", "HW:SIMD_VBMI_OR_AVX2", "Ichor v0.20.0 std.enc runtime CPUID+XGETBV SIMD Base64 dispatch (binary contains optional AVX-512 VBMI vpermb and AVX2 vpshufb paths).", hw_tier="hardware"),
    ("threeway", "base64", "blood"): WorkloadDisclosure("standard", "HW:AVX2_SIMD_BASE64", "Blood std.enc.base64 SIMD encode/decode (u8x32/u8x16 source; binary contains AVX2 vpshufb paths).", hw_tier="hardware"),
    ("threeway", "base64", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "SW:SCALAR_BASE64", "Ichor v0.1.0 scalar Base64 source loop (explicit HW hook is ARMv8-only; Clang -O3 -march=native emits auto-vectorized byte-gather insns in binary while remaining scalar-table speed).", hw_tier="software"),
    ("threeway", "base64", "ichor-v0.1.0-llvm:portable"): WorkloadDisclosure("same_actual_work", "SW:PORTABLE_BASE64", "Ichor v0.1.0 --arch portable scalar Base64 source loop (note: v0.1.0 --arch portable did not strip -march=native from Clang).", hw_tier="software"),
    **{
        ("threeway", "base64", b): WorkloadDisclosure(
            "standard", "SW:APP_PORT(NOT_STDLIB)",
            "Self-written pure Gordon scalar Base64 app-port (0 SIMD shuffle insns; NOT built-in stdlib).",
            hw_tier="software",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },

    # ===================== CLBG =====================
    ("blood-clbg", "binary-trees", "gordon-native"): WorkloadDisclosure(
        "allocator_model_mismatch", "UNRANKED:REGION_BULK_RECLAIM",
        "Per-node enum allocation (2^(d+1)-1 allocs/tree, avg 24 B/node), reclaimed via O(1) region reset instead of per-node free. Measured & verified; excluded from strict-1to1 ranking.",
        exclude_from_ranking=True,
        unranked_reason="REGION_BULK_RECLAIM_VS_PER_NODE_FREE",
    ),
    **{
        ("blood-clbg", "binary-trees", b): WorkloadDisclosure(
            "allocator_model_mismatch", "UNRANKED:REGION_BULK_RECLAIM",
            "Per-node enum allocation with O(1) region reset instead of per-node free; measured auxiliary observation only (excluded from strict-1to1 ranking).",
            exclude_from_ranking=True,
            unranked_reason="REGION_BULK_RECLAIM_VS_PER_NODE_FREE",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "binary-trees-arena", "gordon-native"): WorkloadDisclosure(
        "standard", "FLAT_ARENA_8B",
        "Matched 8 B/node vec32(2*count) flat arena (1 alloc/tree); allocations <256 KiB reuse bump reset while >=256 KiB use mmap/munmap.",
    ),
    **{
        ("blood-clbg", "binary-trees-arena", b): WorkloadDisclosure(
            "standard", "FLAT_ARENA_8B",
            f"Matched 8 B/node vec32(2*count) flat arena auxiliary backend ({b}; observe higher OS page-fault rate than gordon-native).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "nbody", "clang"): WorkloadDisclosure(
        "standard", "CLANG_O3_V3_FMA",
        "Host clang -O3 -march=x86-64-v3 with FMA contraction enabled (see compiler_version for exact Clang version; compare clang:nofma for 0-FMA parity).",
    ),
    ("blood-clbg", "nbody", "clang:nofma"): WorkloadDisclosure(
        "same_actual_work", "CLANG_O3_V3_0FMA",
        "Host clang -O3 -march=x86-64-v3 -ffp-contract=off (strict 0-FMA IEEE-754 parity with Blood/Gordon; see compiler_version for exact Clang version).",
    ),
    ("blood-clbg", "nbody", "blood"): WorkloadDisclosure(
        "standard", "BLOOD_V3_AVX2_0FMA",
        "BLOOD_CPU=x86-64-v3 LLVM -O3, 0-FMA, 406 ymm AVX2 instructions.",
    ),
    ("blood-clbg", "nbody", "gordon-native"): WorkloadDisclosure(
        "standard", "GORDON_SCALAR_SSE2_0FMA",
        "Strict 0-FMA scalar SSE2 at N_bodies=5 (emitted AVX-512/AVX2 loop requires n>=8 and never triggers for 5 bodies).",
    ),
    **{
        ("blood-clbg", "nbody", b): WorkloadDisclosure(
            "standard", "GORDON_O2_SSE2_0FMA",
            f"{b} compiled by frozen driver with zig cc -O2 -ffp-contract=off (baseline SSE2, no -march=x86-64-v3).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "spectral-norm", "clang"): WorkloadDisclosure(
        "standard", "CLANG_O3_V3_FMA",
        "Host clang -O3 -march=x86-64-v3 with FMA contraction enabled (see compiler_version for exact Clang version; compare clang:nofma for 0-FMA parity).",
    ),
    ("blood-clbg", "spectral-norm", "clang:nofma"): WorkloadDisclosure(
        "same_actual_work", "CLANG_O3_V3_0FMA",
        "Host clang -O3 -march=x86-64-v3 -ffp-contract=off (strict 0-FMA parity; see compiler_version for exact Clang version).",
    ),
    **{
        ("blood-clbg", "spectral-norm", b): WorkloadDisclosure(
            "standard", "GORDON_O2_SSE2_0FMA",
            f"{b} compiled with zig cc -O2 -ffp-contract=off (baseline SSE2 vs Blood/Clang -O3 -march=x86-64-v3).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "mandelbrot", "gordon-native"): WorkloadDisclosure(
        "standard", "PBM_2000013B+2MB_COPY",
        "Strict IEEE-754 0-FMA PBM P4 (2,000,013 B SHA-256 verified); text(out, n) performs one extra 2 MB memcpy before print.",
    ),
    **{
        ("blood-clbg", "mandelbrot", b): WorkloadDisclosure(
            "standard", "PBM_2000013B+2MB_COPY(-O2)",
            f"{b} strict 0-FMA PBM P4 + 2 MB text() copy; zig cc -O2 (no -march=x86-64-v3).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "mandelbrot", "clang"): WorkloadDisclosure(
        "standard", "CLANG_O3_V3_0FMA",
        "Host clang -O3 -march=x86-64-v3 -ffp-contract=off (exact PBM parity; see compiler_version for exact Clang version).",
    ),
}

# Exact historical disclosure summaries emitted by the frozen measurement commit
# that carried single-host RSS estimates or hardcoded instruction counts while
# retaining the same work_class/work_tag/hw_tier. Matched verbatim during
# `report` errata refresh so valid manifest-authored notes and fresh runs stay untouched.
SUPERSEDED_DISCLOSURE_NOTES: dict[tuple[str, str, str], frozenset[str]] = {
    ("threeway", "json", "gordon-native"): frozenset({
        "Self-written Gordon app-port building full tape (~33-41 MiB RSS; NOT built-in stdlib JSON); reads Grace 7,827,791 B payload.json.",
    }),
    ("threeway", "json", "gordon-llvm"): frozenset({
        "Self-written Gordon app-port building full tape (~33-41 MiB RSS; NOT built-in stdlib JSON); reads Grace 7,827,791 B payload.json.",
    }),
    ("threeway", "json", "gordon-c"): frozenset({
        "Self-written Gordon app-port building full tape (~33-41 MiB RSS; NOT built-in stdlib JSON); reads Grace 7,827,791 B payload.json.",
    }),
    ("threeway", "json", "grace-0.2.17"): frozenset({
        "Grace v0.2.17 std.json builds full tape (~19.7 MiB RSS).",
    }),
    ("threeway", "json", "blood"): frozenset({
        "Blood std.json builds full tape (~22 MiB RSS).",
    }),
    ("threeway", "sha256", "grace"): frozenset({
        "Grace v0.5.2 std hardware SHA-NI (56 sha256 insns).",
    }),
    ("threeway", "sha256", "grace-0.2.17"): frozenset({
        "Grace v0.2.17 std hardware SHA-NI (56 sha256 insns).",
    }),
    ("threeway", "sha256", "blood"): frozenset({
        "Blood std.crypto.sha256 hardware SHA-NI (56 sha256 insns).",
    }),
}


# Current Gordon (gordon-v2-current) overrides layered over KNOWN_DISCLOSURES.
# All historical ab93eb57 / 1b8dea4ea67c records keep KNOWN_DISCLOSURES verbatim.
CURRENT_GORDON_DISCLOSURES: dict[tuple[str, str, str], WorkloadDisclosure] = {
    ("threeway", "collatz", "gordon-native"): WorkloadDisclosure(
        "compiler_rewritten", "OPT:TZCNT_SHRX_TABLE",
        "gordon-native collapses trailing /2 runs via tzcnt+shr/shrx and uses a small odd-tail lookup table (gordon-llvm/gordon-c remain scalar 1-step/iter).",
    ),
    ("threeway", "vec_sum", "gordon-native"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:500->1x500(COMPACT)",
        "gordon-native enables compact_vec=1 (4-byte stride, ~4 MB) and hoists the pure invariant 500-pass sum reduction into 1 pass*500 with AVX-512/AVX2/SSE2 (gordon-llvm/gordon-c run all 500 passes over 8 MB).",
    ),
    ("threeway", "quicksort_2m", "gordon-native"): WorkloadDisclosure(
        "compiler_rewritten", "REPR_OPT:COMPACT+AVX512_PART",
        "gordon-native combines compact_vec=1 (~8 MB 4-byte stride) with runtime AVX-512 partition + insertion-sort small-partition dispatch on matching recursive sorts (smaller-partition-first matching Grace/Blood/C).",
    ),
    ("threeway", "tail_lcg", "gordon-native"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:50M->O(logN)",
        "gordon-native folds 50M affine LCG steps (both self-tail-recursive and iterative control) to ~26-iter O(log N) exponentiation (<1 ms startup; gordon-llvm/gordon-c remain linear 5-step coalesced loops).",
    ),
    ("threeway-control", "quicksort_2m_ichor_rec", "gordon-native"): WorkloadDisclosure(
        "compiler_rewritten", "REPR_OPT:COMPACT+AVX512_PART",
        "Direct double-recursion control matching Ichor; gordon-native combines compact_vec=1 (~8 MB 4-byte stride) with runtime AVX-512 partition + insertion-sort small-partition dispatch (gordon-llvm/gordon-c use 16 MB scalar Hoare).",
    ),
    **{
        ("threeway-control", "quicksort_2m_ichor_rec", b): WorkloadDisclosure(
            "standard", "16MB_HOARE_DOUBLE_REC",
            f"Direct double-recursion control matching Ichor on {b} (full 16 MB i64 scalar Hoare, -O2).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway-control", "tail_lcg_iter", "gordon-native"): WorkloadDisclosure(
        "compiler_rewritten", "ALG_REWRITE:50M->O(logN)",
        "Explicit iterative LCG control matching Blood; gordon-native folds 50M affine steps to ~26-iter O(log N) exponentiation (<1 ms startup; gordon-llvm/gordon-c remain linear 5-step coalesced loops).",
    ),
    **{
        ("threeway-control", "tail_lcg_iter", b): WorkloadDisclosure(
            "representation_optimized", "ITER_5STEP_COALESCE",
            f"Explicit iterative LCG control on {b}; -O2 coalesces 5 affine steps/iter (10M iters, linear O(N)).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "sort", "gordon-native"): WorkloadDisclosure(
        "standard", "STD:vec_radix_sort(AVX2)",
        "Direct Gordon stdlib vec_radix_sort (Z3-verified Gordon implementation; gordon-native dispatches an assembly block-buffered MSD radix + AVX2 narrow-key pack kernel with fixed 264 KiB O(1) scratch; no MADV_HUGEPAGE).",
    ),
    ("threeway", "mapint", "gordon-native"): WorkloadDisclosure(
        "standard", "STD:HashMap(Swiss,cap=1M)",
        "Direct Gordon stdlib HashMap (Z3-verified 16-way aligned-group SwissTable with explicit hash_map_grow, pre-sized to 1,000,000; gordon-native dispatches SSE2 16-way probing when statically sealed; no MADV_HUGEPAGE).",
    ),
    **{
        ("threeway", "mapint", b): WorkloadDisclosure(
            "standard", "STD:HashMap(Swiss,cap=1M)",
            f"Direct Gordon stdlib HashMap (Z3-verified 16-way aligned-group SwissTable with explicit hash_map_grow, pre-sized to 1,000,000; portable scalar codegen on {b}).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "heap", "gordon-native"): WorkloadDisclosure(
        "algo_discrepancy", "STD:IntHeap(BATCH_SORT+HEAP)",
        "Direct Gordon stdlib IntHeap (Z3-verified Gordon implementation; sorts initial batch on first pop then merges descending run with binary max-heap; gordon-native dispatches assembly IntHeap + AVX2 radix sort; benchmark push-all-then-pop-all executes batch sort).",
    ),
    **{
        ("threeway", "heap", b): WorkloadDisclosure(
            "algo_discrepancy", "STD:IntHeap(BATCH_SORT+HEAP)",
            f"Direct Gordon stdlib IntHeap (Z3-verified Gordon implementation; sorts initial batch on first pop then merges descending run with binary max-heap; portable codegen on {b}).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "churn", "gordon-native"): WorkloadDisclosure(
        "representation_optimized", "ARENA_16MB_RETAIN+MOD_FUSE",
        "Gordon built-in vec(1_000_000) + arena with 16 MiB bounded slab retention (reuses 8 MB allocation across 500 rounds; 4.0 GB logical churn written) + dead-zero-init + aligned AVX-512/AVX2/SSE2 mod-fill/sum fusion (rt_mod_fill; no MADV_HUGEPAGE).",
    ),
    **{
        ("threeway", "churn", b): WorkloadDisclosure(
            "standard", "ARENA_16MB_RETAIN",
            f"Gordon built-in vec(1_000_000) + arena with 16 MiB bounded slab retention on {b} (reuses 8 MB slab across 500 rounds; 4.0 GB logical churn).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "crc32c", "gordon-native"): WorkloadDisclosure(
        "standard", "HW:STD_VPCLMUL_OR_SSE42",
        "Direct Gordon stdlib crc32c_buf (gordon-native dispatches runtime CPUID+XGETBV AVX-512 VPCLMULQDQ / PCLMULQDQ / SSE4.2 crc32; no MADV_HUGEPAGE).",
        hw_tier="hardware",
    ),
    **{
        ("threeway", "crc32c", b): WorkloadDisclosure(
            "standard", "SW:STD_CRC32C_TABLE",
            f"Direct Gordon stdlib crc32c_buf portable byte-table software implementation on {b} (0 crc32/pclmul insns).",
            hw_tier="software",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "sha256", "gordon-native"): WorkloadDisclosure(
        "standard", "HW:STD_SHA_NI",
        "Direct Gordon stdlib sha256_buf_hex (gordon-native dispatches runtime CPUID SHA-NI block compression while keeping Gordon padding/serialization; no MADV_HUGEPAGE).",
        hw_tier="hardware",
    ),
    **{
        ("threeway", "sha256", b): WorkloadDisclosure(
            "standard", "SW:STD_SCALAR_SHA256",
            f"Direct Gordon stdlib sha256_buf_hex portable scalar FIPS 180-4 implementation on {b} (0 sha256 insns).",
            hw_tier="software",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "base64", "gordon-native"): WorkloadDisclosure(
        "standard", "HW:STD_VBMI_OR_AVX2",
        "Direct Gordon stdlib base64_encode_buf + base64_decode_into (gordon-native dispatches runtime CPUID+XGETBV AVX-512 VBMI / AVX2 SIMD; benchmark decodes into reused input buffer; no MADV_HUGEPAGE).",
        hw_tier="hardware",
    ),
    **{
        ("threeway", "base64", b): WorkloadDisclosure(
            "standard", "SW:STD_SCALAR_BASE64",
            f"Direct Gordon stdlib base64_encode_buf + base64_decode_into portable scalar implementation on {b} (benchmark decodes into reused input buffer; 0 SIMD shuffle insns).",
            hw_tier="software",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "json", "gordon-native"): WorkloadDisclosure(
        "representation_optimized", "STD:SIMD_VALIDATE_INDEX",
        "Direct Gordon stdlib json_parse (full RFC 8259 UTF-8 + surrogate + 512-depth validation + root-element offset index; runtime AVX2+BMI1 SIMD with scalar fallback on gordon-native; does not materialize a full DOM tape; no MADV_HUGEPAGE).",
    ),
    **{
        ("threeway", "json", b): WorkloadDisclosure(
            "representation_optimized", "STD:SCALAR_VALIDATE_INDEX",
            f"Direct Gordon stdlib json_parse portable scalar full RFC 8259 validation + root-element offset index on {b} (no full DOM tape).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("threeway", "json_strict", "gordon-native"): WorkloadDisclosure(
        "standard", "STD:SIMD_ON_DEMAND_SUM(ABS_ONLY)",
        "Direct Gordon stdlib json_parse + json_at_get_i64 (full RFC 8259 validation + root offset index + sealed AVX2+BMI1 SIMD field lookup summing score=499950000; absolute time only).",
    ),
    **{
        ("threeway", "json_strict", b): WorkloadDisclosure(
            "standard", "STD:SCALAR_ON_DEMAND_SUM(ABS_ONLY)",
            f"Direct Gordon stdlib json_parse + json_at_get_i64 portable scalar validation + on-demand score sum=499950000 on {b} (absolute time only).",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "binary-trees", "gordon-native"): WorkloadDisclosure(
        "allocator_model_mismatch", "UNRANKED:REGION_BULK_RECLAIM",
        "Per-node enum allocation (2^(d+1)-1 allocs/tree, avg 24 B/node) with TRMA/inline arena allocation and 16 MiB bounded slab retention (multi-block resets unmap excess slabs; still bulk region reclaim vs per-node free -> excluded from strict-1to1 ranking).",
        exclude_from_ranking=True,
        unranked_reason="REGION_BULK_RECLAIM_VS_PER_NODE_FREE",
    ),
    **{
        ("blood-clbg", "binary-trees", b): WorkloadDisclosure(
            "allocator_model_mismatch", "UNRANKED:REGION_BULK_RECLAIM",
            f"Per-node enum allocation with bounded 16 MiB region bulk reclaim instead of per-node free ({b}; auxiliary observation excluded from strict-1to1 ranking).",
            exclude_from_ranking=True,
            unranked_reason="REGION_BULK_RECLAIM_VS_PER_NODE_FREE",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "binary-trees-arena", "gordon-native"): WorkloadDisclosure(
        "standard", "FLAT_ARENA_8B_16M_RETAIN",
        "Matched 8 B/node vec32(2*count) flat arena (1 alloc/tree) with 16 MiB bounded slab retention + TRMA/peeled flat-tree codegen on gordon-native.",
    ),
    **{
        ("blood-clbg", "binary-trees-arena", b): WorkloadDisclosure(
            "standard", "FLAT_ARENA_8B_16M_RETAIN",
            f"Matched 8 B/node vec32(2*count) flat arena with 16 MiB bounded slab retention on {b}.",
        )
        for b in ("gordon-llvm", "gordon-c")
    },
    ("blood-clbg", "nbody", "gordon-native"): WorkloadDisclosure(
        "standard", "GORDON_SIMD_PAIRS_0FMA",
        "Strict 0-FMA IEEE-754 SoA 5-body; gordon-native vectorizes the 10-pair inner interaction via AVX-512/AVX2 pair SLP (scalar SSE2 fallback) without FMA contraction.",
    ),
    ("blood-clbg", "spectral-norm", "gordon-native"): WorkloadDisclosure(
        "standard", "GORDON_SIMD_INORDER_0FMA",
        "Strict 0-FMA IEEE-754 power iteration; gordon-native uses in-order AVX-512/AVX2 float reduction + XMM evaluation without FMA contraction.",
    ),
    ("blood-clbg", "fannkuch-redux", "gordon-native"): WorkloadDisclosure(
        "standard", "GORDON_NATIVE_REV_SHIFT",
        "Strict 1:1 indexed permutation loop; gordon-native accelerates prefix reverse/shift loops, leaf inlining, and proven bounds.",
    ),
    ("blood-clbg", "mandelbrot", "gordon-native"): WorkloadDisclosure(
        "standard", "PBM_2000013B+SIMD_0FMA",
        "Strict IEEE-754 0-FMA PBM P4 (2,000,013 B SHA-256 verified); gordon-native uses AVX-512/AVX2 active-lane recurrence + one 2 MB text() copy.",
    ),
}


def _matches_frozen_v1_metadata(revision: Any, compiler_version: Any) -> bool:
    rev = str(revision or "").strip()
    if rev in FROZEN_V1_REVISIONS:
        return True
    cv = str(compiler_version or "")
    return FROZEN_V1_GORDONC_PREFIX in cv


def detect_disclosure_profile_for_item(item: dict[str, Any]) -> str:
    explicit = item.get("disclosure_profile")
    if isinstance(explicit, str) and explicit in VALID_DISCLOSURE_PROFILES:
        return explicit
    if _matches_frozen_v1_metadata(item.get("revision"), item.get("compiler_version") or item.get("compiler_identity")):
        return DISCLOSURE_PROFILE_V1_LEGACY
    return DISCLOSURE_PROFILE_V2_CURRENT


def detect_disclosure_profile_for_group(group: dict[str, Any]) -> str:
    for e in group.get("entries", []):
        p = e.get("participant") or {}
        if p.get("is_gordon") or str(p.get("participant_id", "")).startswith("gordon-"):
            if _matches_frozen_v1_metadata(e.get("revision"), e.get("compiler_version")):
                return DISCLOSURE_PROFILE_V1_LEGACY
    return DISCLOSURE_PROFILE_V2_CURRENT


def detect_disclosure_profile_for_report(report: dict[str, Any]) -> str:
    explicit = report.get("disclosure_profile")
    if isinstance(explicit, str) and explicit in VALID_DISCLOSURE_PROFILES:
        return explicit
    gid = report.get("gordon_identity") or {}
    if (
        str(gid.get("gordonc_sha256") or "") in FROZEN_V1_GORDONC_SHAS
        or str(gid.get("gordon_source_git_sha") or "") in FROZEN_V1_REVISIONS
    ):
        return DISCLOSURE_PROFILE_V1_LEGACY
    for g in report.get("groups", []):
        if detect_disclosure_profile_for_group(g) == DISCLOSURE_PROFILE_V1_LEGACY:
            return DISCLOSURE_PROFILE_V1_LEGACY
    return DISCLOSURE_PROFILE_V2_CURRENT


def lookup_disclosure(
    suite: str,
    case: str,
    participant_id: str,
    *,
    profile: str = DISCLOSURE_PROFILE_V2_CURRENT,
) -> WorkloadDisclosure | None:
    if profile == DISCLOSURE_PROFILE_V2_CURRENT and (suite, case, participant_id) in CURRENT_GORDON_DISCLOSURES:
        return CURRENT_GORDON_DISCLOSURES[(suite, case, participant_id)]
    return KNOWN_DISCLOSURES.get((suite, case, participant_id))


def collect_case_disclosures(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for g in groups:
        for e in g["entries"]:
            wc = e.get("work_class", "standard")
            wtag = e.get("work_tag")
            wnote = e.get("work_note")
            unr = e.get("unranked_reason")
            if wc != "standard" or wtag or wnote or unr:
                rows.append({
                    "suite": g["suite"],
                    "track": g.get("track"),
                    "case": g["case"],
                    "kind": g["kind"],
                    "variant_id": g.get("variant_id", ""),
                    "participant_id": e["participant"]["participant_id"],
                    "display_name": e["participant"]["display_name"],
                    "role": e["participant"]["role"],
                    "work_class": wc,
                    "hw_tier": e.get("hw_tier"),
                    "work_tag": wtag,
                    "work_note": wnote,
                    "unranked_reason": unr,
                    "median_ms": e.get("median_ms"),
                    "peak_rss_mib": e.get("peak_rss_mib"),
                    "median_minflt": e.get("median_minflt"),
                })
    return rows
