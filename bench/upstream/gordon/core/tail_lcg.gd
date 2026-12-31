// Ported from Grace (bench/grace/tail_lcg.grace), Ichor (bench/codegen/tailcall.ichor),
// and C (bench/c/tail_lcg.c).
// 50,000,000-step direct self-tail-recursive LCG state machine.

const STEPS: i64 = 50_000_000;
const SEED: i64 = 42;

fn lcg_tail(n: i64, state: i64) -> i64 {
    if n <= 0 {
        return state;
    }
    let next = (state * 1103515245 + 12345) & 2147483647;
    return lcg_tail(n - 1, next);
}

fn main() {
    println(lcg_tail(STEPS, SEED));
}
