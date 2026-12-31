// Gordon port of threeway stdlib benchmark: sort
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/sort.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/sort.grace, bench/blood/std_bench.blood (MIT)
// Classification: Direct Gordon standard library call (`vec_radix_sort` from Gordon `std`).
// Default workload: n = 2_000_000 LCG i64 values sorted ascending in place, checksum mod 2^31.
// Optional CLI: `sort [n]` for small-range verification variants.

fn main() -> i64 {
    if argc() > 2 {
        return 2;
    }
    let n = if argc() == 2 { parse_int(arg(1)) } else { 2_000_000 };
    if n < 0 {
        return 2;
    }
    let a = vec(n);
    var st = 42;
    for i in 0..n {
        st = (st * 1103515245 + 12345) & 2147483647;
        a[i] = st;
    }
    vec_radix_sort(a);
    var checksum = 0;
    for i in 0..len(a) {
        if i > 0 && a[i - 1] > a[i] {
            return 2;
        }
        checksum = (checksum * 31 + a[i]) & 2147483647;
    }
    println(checksum);
    return 0;
}
