// Control variant matching Ichor (bench/codegen/quicksort.ichor):
// direct double-recursive Hoare Quicksort without smaller-partition-first tail loop.

const LENGTH: i64 = 2_000_000;
const SEED: i64 = 42;

fn qsort_rec(a: vec, lo: i64, hi: i64) {
    if lo >= hi {
        return;
    }
    let pivot = a[lo + ((hi - lo) >> 1)];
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
    if lo < j {
        qsort_rec(a, lo, j);
    }
    if i < hi {
        qsort_rec(a, i, hi);
    }
}

fn main() -> i64 {
    let a = vec(LENGTH);
    var state = SEED;
    for i in 0..LENGTH {
        state = (state * 1103515245 + 12345) & 2147483647;
        a[i] = state;
    }
    qsort_rec(a, 0, LENGTH - 1);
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
