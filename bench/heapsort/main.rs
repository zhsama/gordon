fn sift(a: &mut [i64], start: usize, end: usize) {
    let value = a[start];
    let mut root = start;
    while root.wrapping_mul(2).wrapping_add(1) < end {
        let mut child = root.wrapping_mul(2).wrapping_add(1);
        if child.wrapping_add(1) < end && a[child.wrapping_add(1)] > a[child] {
            child = child.wrapping_add(1);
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
    let n = std::env::args().nth(1).unwrap().parse::<usize>().unwrap();
    let mut a = vec![0i64; n];
    let mut state = n as i64;
    let mut i = 0;
    while i < n {
        state = state.wrapping_mul(1664525).wrapping_add(1013904223) & 2147483647;
        a[i] = state >> 12;
        i = i.wrapping_add(1);
    }
    i = n / 2;
    while i > 0 {
        i = i.wrapping_sub(1);
        sift(&mut a, i, n);
    }
    let mut end = n;
    while end > 1 {
        end = end.wrapping_sub(1);
        let top = a[0];
        a[0] = a[end];
        a[end] = top;
        sift(&mut a, 0, end);
    }
    let mut hash = 0i64;
    i = 0;
    while i < n {
        hash = hash.wrapping_mul(65599).wrapping_add(a[i]) & 2147483647;
        i = i.wrapping_add(1);
    }
    println!("{hash}");
}
