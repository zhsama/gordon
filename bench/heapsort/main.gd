fn sift(a: vec, start: i64, end: i64) {
    let value = a[start];
    var root = start;
    while root * 2 + 1 < end {
        var child = root * 2 + 1;
        if child + 1 < end && a[child + 1] > a[child] {
            child = child + 1;
        }
        if value >= a[child] {
            break;
        }
        a[root] = a[child];
        root = child;
    }
    a[root] = value;
}

fn main() {
    let n = parse_int(arg(1));
    let a = vec(n);
    var state = n;
    var i = 0;
    while i < n {
        state = (state * 1664525 + 1013904223) & 2147483647;
        a[i] = state >> 12;
        i = i + 1;
    }
    i = n / 2;
    while i > 0 {
        i = i - 1;
        sift(a, i, n);
    }
    var end = n;
    while end > 1 {
        end = end - 1;
        let top = a[0];
        a[0] = a[end];
        a[end] = top;
        sift(a, 0, end);
    }
    var hash = 0;
    i = 0;
    while i < n {
        hash = (hash * 65599 + a[i]) & 2147483647;
        i = i + 1;
    }
    println(hash);
}
