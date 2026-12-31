// Gordon port of threeway stdlib benchmark: churn
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/churn.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/churn.grace, bench/blood/std_bench.blood (MIT)
// Classification: Direct Gordon language built-in (`vec(n)` + explicit `arena` reclamation).
// Note: Each round genuinely allocates an 8 MB zeroed `vec(n)` (for n = 1_000_000), fills all
//   elements, sums all elements, and reclaims the allocation at the end of the `arena` block,
//   preserving 4.0 GB total heap churn with ~8-12 MiB peak RSS across native, LLVM, and C backends.
// Default workload: rounds = 500, n = 1_000_000 (500 x 8 MB = 4.0 GB).
// Optional CLI: `churn [n [rounds]]` for small-range verification variants.

fn main() -> i64 {
    if argc() > 3 {
        return 2;
    }
    let n = if argc() >= 2 { parse_int(arg(1)) } else { 1_000_000 };
    let rounds = if argc() == 3 { parse_int(arg(2)) } else { 500 };
    if n < 0 || rounds < 0 {
        return 2;
    }
    var total = 0;
    for r in 0..rounds {
        arena {
            let v = vec(n);
            for i in 0..n {
                v[i] = (i * 17 + r) % 997;
            }
            var s = 0;
            for i in 0..len(v) {
                s = s + v[i];
            }
            total = total + s;
        }
    }
    println(total);
    return 0;
}
