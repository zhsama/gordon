/// Fixed-capacity maximum priority queue. Construct with int_heap and leave
/// both fields alone. Copies share the elements and the queue state.
struct IntHeap { data: vec, state: vec }

// state holds the total size and the length of the descending run at the
// right end. A negative run denotes the initial, unordered batch. Its
// maximum stays at index zero so peeking never forces a sort.
pure fn _int_heap_valid(h: IntHeap) -> bool {
    return len(h.state) == 2 && 0 <= h.state[0] && h.state[0] <= len(h.data) && -1 <= h.state[1] && h.state[
        1
    ] <= h.state[0];
}

/// Allocate room for exactly capacity integers, including zero capacity.
fn int_heap(capacity: i64) -> IntHeap
    requires 0 <= capacity && capacity <= INT_COLLECTION_VEC_LIMIT;
    ensures len(result.data) == capacity && len(result.state) == 2;
    ensures result.state[0] == 0 && result.state[1] == -1;
{
    let h = IntHeap(vec(capacity), vec(2));
    h.state[1] = -1;
    return h;
}

/// Return the maximum number of stored elements.
fn int_heap_capacity(h: IntHeap) -> i64
    ensures result == len(h.data);
{
    return len(h.data);
}

/// Return the number of stored elements.
fn int_heap_size(h: IntHeap) -> i64
    requires _int_heap_valid(h);
    ensures result == h.state[0];
{
    return h.state[0];
}

/// Insert one occurrence. A full queue returns false without any writes.
/// Once a run exists, new entries use a binary max-heap in the free prefix.
fn int_heap_push(h: IntHeap, value: i64) -> bool
    requires _int_heap_valid(h);
    modifies h;
    ghost ensures _int_heap_valid(h);
    ghost ensures result == (old(h).state[0] < len(h.data));
    ghost ensures h.state[0] == old(h).state[0] + (if result { 1 } else { 0 });
    ghost ensures h.state[1] == old(h).state[1];
    ghost ensures result || forall(i in 0..len(h.data), h.data[i] == old(h).data[i]);
    ghost ensures !result || exists(i in 0..h.state[0], h.data[i] == value);
{
    let size = h.state[0];
    if size == len(h.data) {
        return false;
    }
    let run = h.state[1];
    if run < 0 {
        if size > 0 && value > h.data[0] {
            h.data[size] = h.data[0];
            h.data[0] = value;
        } else {
            h.data[size] = value;
        }
    } else {
        var i = size - run;
        while i > 0
            ghost invariant 0 <= i && i <= size - run;
            ghost invariant forall(k in size - run + 1..len(h.data), h.data[k] == old(h).data[k]);
            decreases i;
        {
            let parent = (i - 1) / 2;
            if h.data[parent] >= value {
                break;
            }
            h.data[i] = h.data[parent];
            i = parent;
        }
        h.data[i] = value;
    }
    h.state[0] = size + 1;
    return true;
}

// Reverse the ordered batch against the far end. Stop at the midpoint
// when the source and destination overlap. No second array is needed.
fn _int_heap_order(data: vec, size: i64)
    requires 0 < size && size <= len(data);
    modifies data;
    ghost ensures permutation(data, old(data));
{
    if size == len(data) {
        vec_radix_sort(data);
    } else {
        var i = size / 2;
        while i > 0
            ghost invariant 0 <= i && i <= size;
            ghost invariant permutation(data, old(data));
            decreases i;
        {
            i = i - 1;
            vec_sift_down(data, i, size);
        }
        var end = size;
        while end > 1
            ghost invariant 0 < end && end <= size;
            ghost invariant permutation(data, old(data));
            decreases end;
        {
            end = end - 1;
            let x = data[0];
            data[0] = data[end];
            data[end] = x;
            vec_sift_down(data, 0, end);
        }
    }
    for i in 0..size
        ghost invariant permutation(data, old(data));
    {
        let j = len(data) - 1 - i;
        if i >= j {
            break;
        }
        let x = data[i];
        data[i] = data[j];
        data[j] = x;
    }
}

pure fn _int_heap_take_run(h: IntHeap) -> bool {
    return _int_heap_valid(h) && h.state[1] > 0 && (
        h.state[1] == h.state[0] || h.data[len(h.data) - h.state[1]] >= h.data[0]
    );
}

/// Return the largest element of a nonempty queue without removing it.
fn int_heap_peek(h: IntHeap) -> i64
    requires _int_heap_valid(h) && h.state[0] > 0;
    ghost ensures result == (
        if _int_heap_take_run(h) { h.data[len(h.data) - h.state[1]] } else { h.data[0] }
    );
{
    if _int_heap_take_run(h) {
        return h.data[len(h.data) - h.state[1]];
    }
    return h.data[0];
}

/// Remove one occurrence of the maximum. The first removal orders the
/// initial batch once. Later removals compare the two maxima in O(1),
/// then advance the run or repair the binary heap in O(log size).
fn int_heap_pop(h: IntHeap) -> i64
    requires _int_heap_valid(h) && h.state[0] > 0;
    modifies h;
    ghost ensures _int_heap_valid(h);
    ghost ensures h.state[0] == old(h).state[0] - 1;
    ghost ensures result == (
        if _int_heap_take_run(old(h)) {
            old(h).data[len(h.data) - old(h).state[1]]
        } else {
            old(h).data[0]
        }
    );
{
    let size = h.state[0];
    let top = int_heap_peek(h);
    if size == 1 {
        h.state[1] = -1;
    } else if h.state[1] < 0 {
        _int_heap_order(h.data, size);
        h.state[1] = size - 1;
    } else if _int_heap_take_run(h) {
        h.state[1] = h.state[1] - 1;
    } else {
        let last = size - h.state[1] - 1;
        if last > 0 {
            h.data[0] = h.data[last];
            vec_sift_down(h.data, 0, last);
        }
    }
    h.state[0] = size - 1;
    return top;
}
