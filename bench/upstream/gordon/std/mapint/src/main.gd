// Gordon port of threeway stdlib benchmark: mapint
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/mapint.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/mapint.grace, bench/blood/std_bench.blood (MIT)
// Classification: Direct Gordon standard library call (`HashMap`: `hash_map`, `hash_map_put`,
//   `hash_map_get_or`, `hash_map_remove`, `hash_map_size` from Gordon `std`).
// Note: Gordon `std` `HashMap` is a formally-verified 16-way aligned-group SwissTable
//   (Lemire fastrange, 16-byte aligned AoS [key, val], 0x00=EMPTY zero-init, O(1) tombstone erase,
//   arena-scoped in-place tombstone rehash, exact capacity + explicit `hash_map_grow`), matching
//   pre-sized `with_capacity(n)`.
// Default workload: n = 1_000_000 inserts + 1_000_000 lookups + 500_000 deletes.
// Optional CLI: `mapint [n [del_n]]` for small-range verification variants.

fn main() -> i64 {
    if argc() > 3 {
        return 2;
    }
    let n = if argc() >= 2 { parse_int(arg(1)) } else { 1_000_000 };
    let del_n = if argc() == 3 { parse_int(arg(2)) } else { n / 2 };
    if n < 0 || del_n < 0 || del_n > n {
        return 2;
    }
    let m = hash_map(n);
    for i in 0..n {
        let k = (i * 2654435761) & 2147483647;
        if !hash_map_put(m, k, i * 3 + 7) {
            return 2;
        }
    }
    var acc = 0;
    for i in 0..n {
        let k = (i * 2654435761) & 2147483647;
        acc = acc + hash_map_get_or(m, k, 0);
    }
    for i in 0..del_n {
        let k = (i * 2654435761) & 2147483647;
        if !hash_map_remove(m, k) {
            return 2;
        }
    }
    println(acc + hash_map_size(m));
    return 0;
}
