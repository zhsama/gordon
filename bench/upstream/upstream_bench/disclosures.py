"""Exact-key workload, representation, HW/SW tier, and case-ranking policy registry.

All compiler/algorithmic/allocator disclosures are keyed strictly by
(suite, case, participant_id) — never by fragile substring matching on notes —
so classifications stay identical across local and portable manifests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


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
        policy_note="Grace v0.5.2/0.2.17 & Ichor v0.20/0.1.0 fold 50M steps to O(log N) (<1 ms startup), Blood coalesces 10 steps/iter, Gordon LLVM/C coalesce 5 steps/iter vs 50M literal steps in Gordon native & ichor:no_alg_opt; no unified ranking or ratio.",
    ),
    # Track 2 (8 stdlib/app-port cases + json_strict): ONLY sort and mapint are directly rankable.
    ("threeway", "sort"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=True,
        policy_note="Directly rankable std.sort (O(N) radix sort in Gordon/Ichor vs O(N log N) comparison sort in Grace/Blood).",
    ),
    ("threeway", "mapint"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=True,
        policy_note="Directly rankable std.Map (note fixed/pre-sized capacity vs dynamic table growth).",
    ),
    ("threeway", "heap"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: Grace 0.5.2 radix-merge+loser-tree vs Gordon app-wrapped binary heap vs Blood & Ichor v0.20 4-ary heap vs Ichor 0.1.0 8-ary heap.",
    ),
    ("threeway", "churn"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False,
        policy_note="No unified ranking: OS page reallocation (~977K minflt in Gordon) vs allocator page reuse (~2.2K minflt) + Ichor auto-vectorization.",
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
        policy_note="Grouped by HW (SSE4.2 crc32) vs SW (Blood SW, Gordon app-port SW, Ichor portable SW); no unified ranking.",
    ),
    ("threeway", "sha256"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW (SHA-NI) vs SW/Scalar (Ichor 0.1.0 scalar, Ichor no_hw_sha2/portable, Gordon app-port SW); no unified ranking.",
    ),
    ("threeway", "base64"): CaseRankingPolicy(
        track="track2_stdlib", allow_unified_ranking=False, group_by_hw_tier=True,
        policy_note="Grouped by HW/SIMD (Grace, Ichor v0.20, Blood) vs SW/Scalar (Ichor 0.1.0 scalar, Ichor portable, Gordon app-port SW); no unified ranking.",
    ),
    # CLBG: 4 strictly comparable + binary-trees (Gordon unranked -> solo Blood) + independent binary-trees-arena.
    ("blood-clbg", "nbody"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 SoA 5-body (note ISA/FMA: Clang 69 FMA vs Clang nofma 0-FMA, Blood AVX2 0-FMA, Gordon native scalar SSE2, Gordon LLVM/C -O2).",
    ),
    ("blood-clbg", "spectral-norm"): CaseRankingPolicy(
        track="clbg", allow_unified_ranking=True,
        policy_note="Strict 1:1 power iteration (note Clang 38 FMA vs Clang nofma 0-FMA, Gordon LLVM/C -O2 baseline SSE2).",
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
        policy_note="Independent matched 8 B/node flat-arena variant (note <256 KiB bump reset vs >256 KiB mmap/munmap in Gordon & N=16 short-task boundary).",
    ),
}


def get_case_policy(suite: str, case: str) -> CaseRankingPolicy:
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
        "same_actual_work", "TAILREC_50M_STEPS",
        "Ichor v0.1.0 --no-alg-opt diagnostic: literal 50,000,000 tail-call LCG steps.",
    ),
    ("threeway", "tail_lcg", "blood"): WorkloadDisclosure(
        "algo_discrepancy", "ITER+10STEP_COALESCE",
        "Upstream Blood uses iterative loop; LLVM -O3 proves 0 overflow traps and coalesces 10 LCG steps/iter (5M iters, identical hot loop to wrap; see control tail_lcg_iter).",
    ),
    ("threeway", "tail_lcg", "blood:overflow_wrap"): WorkloadDisclosure(
        "algo_discrepancy", "ITER+10STEP_COALESCE",
        "Blood @overflow(wrap) iterative loop; LLVM -O3 coalesces 10 LCG steps/iter (5M iters, identical hot loop to checked).",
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
    ("threeway", "sort", "ichor"): WorkloadDisclosure("standard", "STD:radix_sort", "Ichor std.sort O(N) radix sort."),
    ("threeway", "sort", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "STD:radix_sort", "Ichor v0.1.0 std.sort O(N) radix sort."),
    ("threeway", "sort", "grace"): WorkloadDisclosure("standard", "STD:block_pdqsort", "Grace v0.5.2 std.sort O(N log N) Block-pdqsort."),
    ("threeway", "sort", "grace-0.2.17"): WorkloadDisclosure("standard", "STD:pdqsort", "Grace v0.2.17 std.sort O(N log N) comparison sort."),
    ("threeway", "sort", "blood"): WorkloadDisclosure("standard", "STD:sort_unstable", "Blood std.slice.sort_unstable O(N log N) comparison sort."),
    **{
        ("threeway", "mapint", b): WorkloadDisclosure(
            "standard", "STD:IntMap(fixed/presized)",
            "Direct Gordon stdlib IntMap (note fixed/pre-sized capacity vs dynamic growth in peers).",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "mapint", "ichor"): WorkloadDisclosure("standard", "STD:SwissTable(dyn)", "Ichor SwissTable HashMap (dynamic growth)."),
    ("threeway", "mapint", "grace"): WorkloadDisclosure("standard", "STD:HashMap(dyn)", "Grace v0.5.2 HashMap (dynamic growth)."),
    ("threeway", "mapint", "blood"): WorkloadDisclosure("standard", "STD:Map(dyn)", "Blood std.Map<i64,i64> (dynamic growth)."),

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
            "allocator_model_mismatch", "BUILTIN:PAGE_REALLOC(~977K_minflt)",
            "Gordon built-in vec/arena triggers OS page reallocation (~977K minor faults) vs ~2.2K page-reuse faults in peers.",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "churn", "ichor"): WorkloadDisclosure(
        "representation_optimized", "PAGE_REUSE+AUTOVEC(~2.2K_minflt)",
        "Ichor v0.20.0 reuses allocator pages (~2.2K minflt) with compiler auto-vectorization.",
    ),
    ("threeway", "churn", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "PAGE_REUSE(~4.2K_minflt)", "Ichor v0.1.0 allocator page reuse (~4.2K minflt)."),
    ("threeway", "churn", "grace"): WorkloadDisclosure("standard", "PAGE_REUSE(~2.2K_minflt)", "Grace v0.5.2 allocator page reuse (~2.2K minflt)."),
    ("threeway", "churn", "grace-0.2.17"): WorkloadDisclosure("standard", "PAGE_REUSE(~2.2K_minflt)", "Grace v0.2.17 allocator page reuse (~2.2K minflt)."),
    ("threeway", "churn", "blood"): WorkloadDisclosure("standard", "PAGE_REUSE(~2.2K_minflt)", "Blood allocator page reuse (~2.2K minflt)."),
    ("threeway", "churn", "blood:overflow_wrap"): WorkloadDisclosure("same_actual_work", "PAGE_REUSE_WRAP(~2.2K_minflt)", "Blood @overflow(wrap) allocator page reuse (~2.2K minflt)."),

    # ===================== TRACK 2: json & json_strict (No Unified Ranking) =====================
    **{
        ("threeway", "json", b): WorkloadDisclosure(
            "standard", "APP_PORT:FULL_TAPE(NOT_STDLIB)",
            "Self-written Gordon app-port building full tape (~33-41 MiB RSS; NOT built-in stdlib JSON); reads Grace 7,827,791 B payload.json.",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },
    ("threeway", "json", "blood"): WorkloadDisclosure("standard", "STD:FULL_TAPE", "Blood std.json builds full tape (~22 MiB RSS)."),
    ("threeway", "json", "grace-0.2.17"): WorkloadDisclosure("standard", "STD:FULL_TAPE", "Grace v0.2.17 std.json builds full tape (~19.7 MiB RSS)."),
    ("threeway", "json", "grace"): WorkloadDisclosure(
        "representation_optimized", "STD:VALIDATE_COUNT_ONLY",
        "Grace v0.5.2 validates & counts structural elements without materializing a full DOM/tape (~12 MiB RSS).",
    ),
    ("threeway", "json", "ichor"): WorkloadDisclosure(
        "representation_optimized", "STD:LAZY_ON_DEMAND",
        "Ichor v0.20.0 lazy on-demand parser without full DOM materialization (~12 MiB RSS).",
    ),
    ("threeway", "json", "ichor-v0.1.0-llvm"): WorkloadDisclosure(
        "representation_optimized", "STD:LAZY_ON_DEMAND",
        "Ichor v0.1.0 lazy on-demand parser (~12 MiB RSS).",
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
    ("threeway", "crc32c", "grace"): WorkloadDisclosure("standard", "HW:SSE42_CRC32C", "Grace v0.5.2 std hardware SSE4.2 crc32 instruction.", hw_tier="hardware"),
    ("threeway", "crc32c", "grace-0.2.17"): WorkloadDisclosure("standard", "HW:SSE42_CRC32C", "Grace v0.2.17 std hardware SSE4.2 crc32 instruction.", hw_tier="hardware"),
    ("threeway", "crc32c", "ichor"): WorkloadDisclosure("standard", "HW:SSE42_CRC32C", "Ichor v0.20.0 runtime CPUID hardware SSE4.2 crc32 instruction.", hw_tier="hardware"),
    ("threeway", "crc32c", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "HW:SSE42_CRC32C", "Ichor v0.1.0 LLVM hardware SSE4.2 crc32 intrinsic.", hw_tier="hardware"),
    ("threeway", "crc32c", "blood"): WorkloadDisclosure("standard", "SW:STD_CRC32C", "Blood std.hash.crc32c software implementation (0 crc32 HW insns).", hw_tier="software"),
    ("threeway", "crc32c", "ichor-v0.1.0-llvm:portable"): WorkloadDisclosure("same_actual_work", "SW:PORTABLE_CRC32C", "Ichor v0.1.0 --arch portable software CRC32C.", hw_tier="software"),
    **{
        ("threeway", "crc32c", b): WorkloadDisclosure(
            "standard", "SW:APP_PORT(NOT_STDLIB)",
            "Self-written pure Gordon software CRC32C app-port (NOT built-in stdlib).",
            hw_tier="software",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },

    ("threeway", "sha256", "grace"): WorkloadDisclosure("standard", "HW:SHA_NI", "Grace v0.5.2 std hardware SHA-NI (56 sha256 insns).", hw_tier="hardware"),
    ("threeway", "sha256", "grace-0.2.17"): WorkloadDisclosure("standard", "HW:SHA_NI", "Grace v0.2.17 std hardware SHA-NI (56 sha256 insns).", hw_tier="hardware"),
    ("threeway", "sha256", "ichor"): WorkloadDisclosure("standard", "HW:SHA_NI", "Ichor v0.20.0 runtime CPUID hardware SHA-NI (56 sha256 insns; see ichor:no_hw_sha2).", hw_tier="hardware"),
    ("threeway", "sha256", "blood"): WorkloadDisclosure("standard", "HW:SHA_NI", "Blood std.crypto.sha256 hardware SHA-NI (56 sha256 insns).", hw_tier="hardware"),
    ("threeway", "sha256", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "SW:SCALAR_SHA256", "Ichor v0.1.0 scalar FIPS 180-4 SHA-256 (0 SHA-NI insns).", hw_tier="software"),
    ("threeway", "sha256", "ichor:no_hw_sha2"): WorkloadDisclosure("same_actual_work", "SW:SCALAR_NO_HW_SHA2", "Ichor v0.20.0 ICHOR_NO_HW_SHA2=1 scalar FIPS 180-4 SHA-256.", hw_tier="software"),
    ("threeway", "sha256", "ichor-v0.1.0-llvm:portable"): WorkloadDisclosure("same_actual_work", "SW:PORTABLE_SHA256", "Ichor v0.1.0 --arch portable scalar SHA-256.", hw_tier="software"),
    **{
        ("threeway", "sha256", b): WorkloadDisclosure(
            "standard", "SW:APP_PORT(NOT_STDLIB)",
            "Self-written pure Gordon scalar FIPS 180-4 SHA-256 app-port + std(binary,hex) (NOT built-in stdlib SHA-256).",
            hw_tier="software",
        )
        for b in ("gordon-native", "gordon-llvm", "gordon-c")
    },

    ("threeway", "base64", "grace"): WorkloadDisclosure("standard", "HW:SIMD_BASE64", "Grace v0.5.2 std SIMD pshufb Base64.", hw_tier="hardware"),
    ("threeway", "base64", "grace-0.2.17"): WorkloadDisclosure("standard", "HW:SIMD_BASE64", "Grace v0.2.17 std SIMD pshufb Base64.", hw_tier="hardware"),
    ("threeway", "base64", "ichor"): WorkloadDisclosure("standard", "HW:SIMD_BASE64", "Ichor v0.20.0 runtime CPUID SIMD pshufb Base64.", hw_tier="hardware"),
    ("threeway", "base64", "blood"): WorkloadDisclosure("standard", "HW:AVX2_SIMD_BASE64", "Blood std.enc.base64 AVX2/SIMD vpshufb/vperm Base64.", hw_tier="hardware"),
    ("threeway", "base64", "ichor-v0.1.0-llvm"): WorkloadDisclosure("standard", "SW:SCALAR_BASE64", "Ichor v0.1.0 scalar Base64.", hw_tier="software"),
    ("threeway", "base64", "ichor-v0.1.0-llvm:portable"): WorkloadDisclosure("same_actual_work", "SW:PORTABLE_BASE64", "Ichor v0.1.0 --arch portable scalar Base64.", hw_tier="software"),
    **{
        ("threeway", "base64", b): WorkloadDisclosure(
            "standard", "SW:APP_PORT(NOT_STDLIB)",
            "Self-written pure Gordon scalar Base64 app-port (NOT built-in stdlib).",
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
        "standard", "FLAT_ARENA_8B(BUMP<256K/MMAP>=256K)",
        "Matched 8 B/node vec32(2*count) arena (1 alloc/tree); d=4..12 (<=64 KiB) use 0-syscall bump reset while d=16..17 use mmap/munmap. Caution: N=16 sits near short-task boundary.",
    ),
    ("blood-clbg", "nbody", "clang"): WorkloadDisclosure(
        "standard", "CLANG19_O3_V3_69FMA",
        "Host Debian clang 19.1.7 -O3 -march=x86-64-v3 with 69 FMA + 136 ymm (upstream used clang-23; compare clang:nofma for 0-FMA parity).",
    ),
    ("blood-clbg", "nbody", "clang:nofma"): WorkloadDisclosure(
        "same_actual_work", "CLANG19_O3_V3_0FMA",
        "Host Debian clang 19.1.7 -O3 -march=x86-64-v3 -ffp-contract=off (strict 0-FMA IEEE-754 parity with Blood/Gordon).",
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
        "standard", "CLANG19_O3_V3_38FMA",
        "Host Debian clang 19.1.7 -O3 -march=x86-64-v3 with 38 FMA insns (compare clang:nofma for 0-FMA parity).",
    ),
    ("blood-clbg", "spectral-norm", "clang:nofma"): WorkloadDisclosure(
        "same_actual_work", "CLANG19_O3_V3_0FMA",
        "Host Debian clang 19.1.7 -O3 -march=x86-64-v3 -ffp-contract=off (strict 0-FMA parity).",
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
        "standard", "CLANG19_O3_V3_0FMA",
        "Host Debian clang 19.1.7 -O3 -march=x86-64-v3 -ffp-contract=off (exact PBM parity; upstream used clang-23).",
    ),
}


def lookup_disclosure(suite: str, case: str, participant_id: str) -> WorkloadDisclosure | None:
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
