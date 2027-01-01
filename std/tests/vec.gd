fn test_vec_sort_and_search() {
    let input = vec(7);
    input[0] = 8;
    input[1] = I64_MIN;
    input[2] = -1;
    input[3] = 8;
    input[4] = 0;
    input[5] = I64_MAX;
    input[6] = 8;
    let sorted = vec_clone(input);
    vec_sort(sorted);
    assert(input[0] == 8 && !vec_is_sorted(input));
    assert(vec_is_sorted(sorted));
    assert(sorted[0] == I64_MIN && sorted[1] == -1 && sorted[2] == 0);
    assert(sorted[3] == 8 && sorted[4] == 8 && sorted[5] == 8 && sorted[6] == I64_MAX);
    assert(vec_binary_search(sorted, 8) == 3);
    assert(vec_binary_search(sorted, I64_MIN) == 0);
    assert(vec_binary_search(sorted, I64_MAX) == 6);
    assert(vec_binary_search(sorted, 3) == -1);
    assert(vec_lower_bound(sorted, 3) == 3);
}

fn test_vec_empty_and_singleton() {
    let empty = vec(0);
    vec_sort(empty);
    assert(vec_is_sorted(empty));
    assert(vec_lower_bound(empty, 0) == 0);
    assert(vec_binary_search(empty, 0) == -1);
    let one = vec(1);
    one[0] = 10;
    vec_sort(one);
    assert(vec_lower_bound(one, 9) == 0);
    assert(vec_lower_bound(one, 11) == 1);
    assert(vec_binary_search(one, 10) == 0);
}

// Exercise every length-six vector over {-1, 0, 1}, including an unpaired child.
fn test_vec_sort_small_permutations() {
    let values = vec(6);
    var code = 0;
    while code < 729
        ghost invariant 0 <= code && code <= 729;
        decreases 729 - code;
    {
        var digits = code;
        var negative = 0;
        var positive = 0;
        var i = 0;
        while i < len(values)
            ghost invariant 0 <= i && i <= len(values);
            ghost invariant digits >= 0;
            ghost invariant forall(j in 0..i, -1 <= values[j] && values[j] <= 1);
            ghost invariant negative == count_if(j in 0..i, values[j] < 0);
            ghost invariant i - positive == count_if(j in 0..i, values[j] < 1);
            decreases len(values) - i;
        {
            let v = digits % 3 - 1;
            values[i] = v;
            if v < 0 {
                negative = negative + 1;
            }
            if v > 0 {
                positive = positive + 1;
            }
            digits = digits / 3;
            i = i + 1;
        }
        vec_sort(values);
        assert(vec_is_sorted(values));
        assert(values[0] >= -1 && values[5] <= 1);
        assert(vec_lower_bound(values, 0) == negative);
        assert(vec_lower_bound(values, 1) == len(values) - positive);
        code = code + 1;
    }
}

fn _check_vec_radix_sort(values: vec)
    modifies values;
{
    let n = len(values);
    let reference = vec_clone(values);
    vec_sort(reference);
    vec_radix_sort(values);
    for i in 0..n {
        assert(values[i] == reference[i]);
    }
    vec_radix_sort(values);
    assert(vec_is_sorted(values));
}

fn test_vec_radix_sort_signed_and_repeated_keys() {
    let empty = vec(0);
    vec_radix_sort(empty);
    // Include both sides of each leaf and bucket threshold.
    for size in 0..6 {
        let n = if size < 3 { 23 + size } else { 124 + size };
        let values = vec(n);
        for i in 0..n {
            values[i] = if i % 7 == 0 { I64_MAX } else { (i * 97 % 71) - 35 };
        }
        values[n - 1] = I64_MIN;
        _check_vec_radix_sort(values);
    }
}

fn test_vec_radix_sort_local_inversions_and_sparse_ranges() {
    let values = vec(1024);
    for i in 0..len(values) {
        values[i] = i ^ 1;
    }
    _check_vec_radix_sort(values);

    // The full signed span splits into two nine-bit ranges. The first
    // bounded insertion attempt stops after it has already moved keys.
    for i in 0..len(values) {
        let offset = (i / 2 * 73) & 511;
        values[i] = if (i & 1) == 0 { I64_MIN + offset } else { I64_MAX - offset };
    }
    _check_vec_radix_sort(values);
}

fn test_vec_radix_sort_wide_and_skewed() {
    let v = vec(65539);
    var x = 19;
    for i in 0..len(v) {
        x = x * 6364136223846793005 + 1442695040888963407;
        v[i] = x;
    }
    v[0] = I64_MAX;
    v[1] = I64_MIN;
    _check_vec_radix_sort(v);
    for i in 0..len(v) {
        v[i] = v[i] & 0xffffff;
    }
    _check_vec_radix_sort(v);
    // A single outlier leaves almost the entire input in one bucket.
    v[0] = I64_MAX;
    v[len(v) - 1] = 0;
    _check_vec_radix_sort(v);
}

fn test_vec_radix_sort_shared_high_bits_and_late_outlier() {
    let v = vec(65543);
    for i in 0..len(v) {
        v[i] = -1;
    }
    vec_radix_sort(v);
    assert(v[0] == -1 && v[len(v) - 1] == -1);
    for i in 0..len(v) {
        v[i] = ((i * 1103515245 + 12345) & 0x7fffffff) - 2147483648;
    }
    _check_vec_radix_sort(v);
    // The outlier invalidates the shared prefix in the final partial block.
    v[0] = -1;
    v[len(v) - 1] = I64_MIN;
    _check_vec_radix_sort(v);
}
