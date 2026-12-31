/// Return an independent copy of the vector.
fn vec_clone(values: vec) -> vec
    ensures len(result) == len(values);
    ghost ensures forall(k in 0..len(values), result[k] == values[k]);
{
    let copy = vec(len(values));
    for i in 0..len(values)
        ghost invariant forall(k in 0..i, copy[k] == values[k]);
    {
        copy[i] = values[i];
    }
    return copy;
}

// Use pairwise order only in specifications. A runtime scan needs one comparison per edge.
pure fn _vec_ordered(values: vec, end: i64) -> bool {
    return 0 <= end && end <= len(values) && forall(
        i in 0..end,
        forall(j in i..end, values[i] <= values[j])
    );
}

/// Test whether values are in nondecreasing signed order.
fn vec_is_sorted(values: vec) -> bool
    ensures len(values) > 1 || result;
    ghost ensures result == forall(k in 1..len(values), values[k - 1] <= values[k]);
    ghost ensures result == _vec_ordered(values, len(values));
{
    if len(values) == 0 {
        return true;
    }
    for i in 1..len(values)
        ghost invariant forall(k in 1..i, values[k - 1] <= values[k]);
        ghost invariant _vec_ordered(values, i);
        ghost invariant forall(k in 0..i, values[k] <= values[i - 1]);
    {
        if values[i - 1] > values[i] {
            return false;
        }
    }
    return true;
}

pure fn _vec_dominates(values: vec, parent: i64, node: i64, size: i64) -> bool {
    return node >= 0 && node < size && size <= len(values) && parent >= 0 && parent < size && (
        node * 2 + 1 >= size || (
            values[parent] >= values[node * 2 + 1] && (
                node * 2 + 2 >= size || values[parent] >= values[node * 2 + 2]
            )
        )
    );
}

pure fn _vec_heap(values: vec, first: i64, size: i64) -> bool {
    return forall(k in first..size, _vec_dominates(values, k, k, size));
}

/// Restore max-heap order below root in the first size entries.
/// Both child subtrees must already be max-heaps.
fn vec_sift_down(values: vec, root: i64, size: i64)
    requires root >= 0 && root < size && size <= len(values);
    modifies values;
    ghost ensures permutation(values, old(values));
    ghost ensures forall(k in size..len(values), values[k] == old(values)[k]);
    ghost ensures forall(
        k in 0..size,
        k == root || k >= root * 2 + 1 || values[k] == old(values)[k]
    );
    ghost ensures forall(k in root..size, exists(j in root..size, values[k] == old(values)[j]));
    ghost ensures values[root] >= old(values)[root];
    ghost ensures exists(j in root..size, values[j] == old(values)[root]);
    ghost ensures !_vec_heap(old(values), root + 1, size) || _vec_heap(values, root, size);
{
    var i = root;
    // Only internal nodes have children. Check before doubling the index.
    while i < size / 2
        invariant root <= i && i < size;
        ghost invariant forall(k in size..len(values), values[k] == old(values)[k]);
        ghost invariant i == root || i >= root * 2 + 1;
        ghost invariant forall(
            k in 0..size,
            k == root || k >= root * 2 + 1 || values[k] == old(values)[k]
        );
        ghost invariant forall(
            k in root..size,
            exists(j in root..size, values[k] == old(values)[j])
        );
        ghost invariant values[root] >= old(values)[root];
        ghost invariant values[i] == old(values)[root];
        ghost invariant permutation(values, old(values));
        ghost invariant !_vec_heap(old(values), root + 1, size) || forall(
            k in root..size,
            (k == i || _vec_dominates(values, k, k, size)) && (
                (i != k * 2 + 1 && i != k * 2 + 2) || _vec_dominates(values, k, i, size)
            )
        );
        decreases size - i;
    {
        var child = i * 2 + 1;
        if child + 1 < size && values[child + 1] > values[child] {
            child = child + 1;
        }
        if values[i] >= values[child] {
            break;
        }
        let tmp = values[i];
        values[i] = values[child];
        values[child] = tmp;
        i = child;
    }
}

/// Sort in place in nondecreasing order using O(n log n) time and O(1) extra space.
fn vec_sort(values: vec)
    modifies values;
    ghost ensures permutation(values, old(values));
    ghost ensures _vec_ordered(values, len(values));
    ghost ensures forall(
        k in 0..len(values),
        exists(j in 0..len(values), values[k] == old(values)[j])
    );
{
    var i = len(values) / 2;
    while i > 0
        invariant i >= 0 && i <= len(values);
        ghost invariant forall(
            k in 0..len(values),
            exists(j in 0..len(values), values[k] == old(values)[j])
        );
        ghost invariant permutation(values, old(values));
        ghost invariant _vec_heap(values, i, len(values));
        decreases i;
    {
        i = i - 1;
        vec_sift_down(values, i, len(values));
    }

    var size = len(values);
    while size > 1
        invariant size >= 0 && size <= len(values);
        ghost invariant forall(
            k in 0..len(values),
            exists(j in 0..len(values), values[k] == old(values)[j])
        );
        ghost invariant permutation(values, old(values));
        ghost invariant _vec_heap(values, 0, size);
        ghost invariant forall(k in 0..size, values[k] <= values[0]);
        ghost invariant forall(
            k in 0..len(values),
            forall(j in size..len(values), k > j || values[k] <= values[j])
        );
        decreases size;
    {
        size = size - 1;
        let largest = values[0];
        values[0] = values[size];
        values[size] = largest;
        vec_sift_down(values, 0, size);
    }
}

/// On a sorted vector, return the first index with value >= key, or len(values).
fn vec_lower_bound(values: vec, key: i64) -> i64
    ghost requires _vec_ordered(values, len(values));
    ensures result >= 0 && result <= len(values);
    ghost ensures forall(k in 0..result, values[k] < key);
    ghost ensures forall(k in result..len(values), values[k] >= key);
{
    var lo = 0;
    var hi = len(values);
    while lo < hi
        invariant lo >= 0 && lo <= hi && hi <= len(values);
        ghost invariant forall(k in 0..lo, values[k] < key);
        ghost invariant forall(k in hi..len(values), values[k] >= key);
        decreases hi - lo;
    {
        let mid = lo + (hi - lo) / 2;
        if values[mid] < key {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return lo;
}

/// On a sorted vector, return the first index of key, or -1 when absent.
fn vec_binary_search(values: vec, key: i64) -> i64
    ghost requires _vec_ordered(values, len(values));
    ensures result == -1 || (result >= 0 && result < len(values) && values[result] == key);
    ghost ensures forall(k in 0..result, values[k] < key);
    ghost ensures (result == -1) == forall(k in 0..len(values), values[k] != key);
{
    let i = vec_lower_bound(values, key);
    if i < len(values) && values[i] == key {
        return i;
    }
    return -1;
}
