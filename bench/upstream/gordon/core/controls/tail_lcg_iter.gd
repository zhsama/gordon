// Control variant matching Blood (blood_bench.tail_lcg / tail_lcg_wrap):
// explicit iterative loop for the 50,000,000-step LCG state machine.

const STEPS: i64 = 50_000_000;
const SEED: i64 = 42;

fn lcg_loop(n0: i64, s0: i64) -> i64 {
    var n = n0;
    var state = s0;
    while n > 0 {
        state = (state * 1103515245 + 12345) & 2147483647;
        n = n - 1;
    }
    return state;
}

fn main() {
    println(lcg_loop(STEPS, SEED));
}
