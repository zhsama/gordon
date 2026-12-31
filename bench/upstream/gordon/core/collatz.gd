// Ported from Grace (bench/grace/collatz.grace), Ichor (bench/codegen/collatz.ichor),
// Blood (blood_bench.collatz / collatz_wrap), and C (bench/c/collatz.c).
// Total Collatz stopping steps for 1..=1_000_000 using 64-bit signed integers.

const LIMIT: i64 = 1_000_000;

fn collatz_steps(start: i64) -> i64 {
    var n = start;
    var steps = 0;
    while n != 1 {
        if n % 2 == 0 {
            n = n / 2;
        } else {
            n = n * 3 + 1;
        }
        steps = steps + 1;
    }
    return steps;
}

fn main() {
    var total = 0;
    var i = 1;
    while i <= LIMIT {
        total = total + collatz_steps(i);
        i = i + 1;
    }
    println(total);
}
