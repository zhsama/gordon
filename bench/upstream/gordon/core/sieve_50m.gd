// Ported from Grace (bench/grace/sieve_50m.grace), Ichor (bench/codegen/sieve_50m.ichor),
// Blood (blood_bench.sieve_50m / sieve_50m_wrap), and C (bench/c/sieve_50m.c).
// Sieve of Eratosthenes below 50,000,000 on a 1-byte buffer.

const LIMIT: i64 = 50_000_000;

fn main() {
    let is_comp = buf(LIMIT);

    var p = 2;
    while p * p < LIMIT {
        if is_comp[p] == 0 {
            var j = p * p;
            while j < LIMIT {
                is_comp[j] = 1;
                j = j + p;
            }
        }
        p = p + 1;
    }

    var count = 0;
    var sum = 0;
    for i in 2..LIMIT {
        if is_comp[i] == 0 {
            count = count + 1;
            sum = sum + i;
        }
    }
    println(count ^ sum);
}
