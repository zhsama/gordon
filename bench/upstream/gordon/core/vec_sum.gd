// Ported from Grace (bench/grace/vec_sum.grace), Ichor (bench/codegen/vec_sum.ichor),
// Blood (blood_bench.vec_sum / vec_sum_wrap), and C (bench/c/vec_sum.c).
// 500 passes summing a 1,000,000-element i64 vector.

const LENGTH: i64 = 1_000_000;
const PASSES: i64 = 500;

fn sum_passes(v: vec, passes: i64) -> i64 {
    var acc = 0;
    var p = 0;
    while p < passes {
        for i in 0..len(v) {
            acc = acc + v[i];
        }
        p = p + 1;
    }
    return acc;
}

fn main() {
    let v = vec(LENGTH);
    for i in 0..LENGTH {
        v[i] = (i * 17 + 3) % 997;
    }
    println(sum_passes(v, PASSES));
}
