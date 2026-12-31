// Gordon port of threeway stdlib benchmark: heap
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/heap.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/heap.grace, bench/blood/std_bench.blood (MIT)
// Classification: Application port built on Gordon standard library (`vec_sift_down`, `I64_MAX` from `std`).
// Note: Gordon `std` provides `vec_sift_down` for maintaining a 2-ary max-heap, but does not
//   expose a BinaryHeap container or sift-up helper; `IntHeap` + `heap_push`/`heap_pop` are local
//   application wrappers delegating sift-down directly to `std`'s `vec_sift_down`.
// Default workload: n = 1_000_000 pushes + 1_000_000 pops (verifying descending order).
// Optional CLI: `heap [n]` for small-range verification variants.

struct IntHeap { data: vec, state: vec }

fn heap_new(capacity: i64) -> IntHeap {
    return IntHeap(vec(capacity), vec(1));
}

fn heap_push(h: IntHeap, value: i64) -> bool {
    let size = h.state[0];
    if size >= len(h.data) {
        return false;
    }
    var i = size;
    h.state[0] = size + 1;
    while i > 0 {
        let parent = (i - 1) >> 1;
        if h.data[parent] >= value {
            break;
        }
        h.data[i] = h.data[parent];
        i = parent;
    }
    h.data[i] = value;
    return true;
}

fn heap_pop(h: IntHeap) -> i64 {
    let size = h.state[0] - 1;
    let top = h.data[0];
    h.state[0] = size;
    if size > 0 {
        h.data[0] = h.data[size];
        vec_sift_down(h.data, 0, size);
    }
    return top;
}

fn main() -> i64 {
    if argc() > 2 {
        return 2;
    }
    let n = if argc() == 2 { parse_int(arg(1)) } else { 1_000_000 };
    if n < 0 {
        return 2;
    }
    let h = heap_new(n);
    var st = 42;
    for i in 0..n {
        st = (st * 1103515245 + 12345) & 2147483647;
        if !heap_push(h, st) {
            return 2;
        }
    }
    var prev = I64_MAX;
    var checksum = 0;
    for i in 0..n {
        let x = heap_pop(h);
        if x > prev {
            return 2;
        }
        prev = x;
        checksum = (checksum * 31 + x) & 2147483647;
    }
    println(checksum);
    return 0;
}
