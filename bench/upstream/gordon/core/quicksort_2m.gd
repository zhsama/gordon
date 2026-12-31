// Ported from Grace (bench/grace/quicksort_2m.grace), Blood (blood_bench.quicksort_2m /
// quicksort_2m_wrap), and C (bench/c/quicksort_2m.c).
// In-place Hoare Quicksort (smaller-partition-first recursion + tail loop) over 2,000,000 i64s.

const LENGTH: i64 = 2_000_000;
const SEED: i64 = 42;

fn qsort(a: vec, lo0: i64, hi0: i64) {
    var lo = lo0;
    var hi = hi0;
    while lo < hi {
        let mid = lo + ((hi - lo) >> 1);
        let pivot = a[mid];
        var i = lo;
        var j = hi;
        while i <= j {
            while a[i] < pivot {
                i = i + 1;
            }
            while a[j] > pivot {
                j = j - 1;
            }
            if i <= j {
                let tmp = a[i];
                a[i] = a[j];
                a[j] = tmp;
                i = i + 1;
                j = j - 1;
            }
        }
        if j - lo < hi - i {
            if lo < j {
                qsort(a, lo, j);
            }
            lo = i;
        } else {
            if i < hi {
                qsort(a, i, hi);
            }
            hi = j;
        }
    }
}

fn main() -> i64 {
    let a = vec(LENGTH);
    var state = SEED;
    for i in 0..LENGTH {
        state = (state * 1103515245 + 12345) & 2147483647;
        a[i] = state;
    }
    qsort(a, 0, LENGTH - 1);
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
