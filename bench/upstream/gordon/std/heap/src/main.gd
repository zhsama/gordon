// Gordon port of threeway stdlib benchmark: heap
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/heap.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/heap.grace, bench/blood/std_bench.blood (MIT)
// Classification: Direct Gordon standard library calls (IntHeap from std).
// Default workload: n = 1_000_000 pushes + 1_000_000 pops (verifying descending order).
// Optional CLI: `heap [n]` for small-range verification variants.

fn main() -> i64 {
    if argc() > 2 {
        return 2;
    }
    let n = if argc() == 2 { parse_int(arg(1)) } else { 1_000_000 };
    if n < 0 {
        return 2;
    }
    let h = int_heap(n);
    var st = 42;
    for i in 0..n {
        st = (st * 1103515245 + 12345) & 2147483647;
        if !int_heap_push(h, st) {
            return 2;
        }
    }
    var prev = I64_MAX;
    var checksum = 0;
    for i in 0..n {
        let x = int_heap_pop(h);
        if x > prev {
            return 2;
        }
        prev = x;
        checksum = (checksum * 31 + x) & 2147483647;
    }
    println(checksum);
    return 0;
}
