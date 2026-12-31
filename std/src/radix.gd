struct _RadixRange { low: i64, high: i64, }

fn _radix_range(values: vec, lo: i64, hi: i64) -> _RadixRange
    requires 0 <= lo && lo < hi && hi <= len(values);
    ghost ensures forall(k in lo..hi, result.low <= values[k] && values[k] <= result.high);
{
    var low = values[lo];
    var high = low;
    for i in lo + 1..hi
        ghost invariant forall(k in lo..i, low <= values[k] && values[k] <= high);
    {
        let x = values[i];
        low = if x < low { x } else { low };
        high = if x > high { x } else { high };
    }
    return _RadixRange(low, high);
}

// A wrapped negative span needs all 64 bits. Start at the highest
// varying bit so a partially filled byte does not waste a pass.
fn _radix_bits(span: i64) -> i64
    ensures result >= 0 && result <= 64;
    ghost ensures result == 64 || (span >= 0 && (span >> result) == 0);
{
    return 64 - leading_zeros(span);
}

pure fn _radix_bounded(x: i64, n: i64) -> bool {
    return 0 <= x && x <= n;
}

// Keep the source offset outside the count range. A zero-based prefix
// exposes the same induction step for every subrange and every bucket.
fn _radix_histogram(v: vec, counts: vec, lo: i64, hi: i64, low: i64, shift: i64)
    requires 0 <= lo && lo <= hi && hi <= len(v);
    requires 1 <= len(counts) && len(counts) <= 256;
    requires 0 <= shift && shift < 64;
    ghost requires forall(b in 0..len(counts), counts[b] == 0);
    modifies counts;
    ghost ensures forall(b in 0..len(counts), _radix_bounded(counts[b], hi - lo));
    ghost ensures forall(
        b in 0..len(counts),
        counts[b] == count_if(
            k in 0..hi - lo,
            (((v[lo + k] - low) >> shift) & (len(counts) - 1)) == b
        )
    );
{
    let mask = len(counts) - 1;
    for i in 0..hi - lo
        ghost invariant forall(b in 0..len(counts), _radix_bounded(counts[b], i));
        ghost invariant forall(
            b in 0..len(counts),
            counts[b] == count_if(
                k in 0..i,
                (((v[lo + k] - low) >> shift) & (len(counts) - 1)) == b
            )
        );
    {
        let digit = ((v[lo + i] - low) >> shift) & mask;
        counts[digit] = counts[digit] + 1;
    }
}

// Turn counts into half-open buckets. The cursor of each bucket starts at its
// left edge. Keeping the right edges immutable also gives the child intervals.
fn _radix_layout(v: vec, head: vec, end: vec, lo: i64, hi: i64, low: i64, shift: i64) -> bool
    requires len(head) == len(end);
    requires 0 <= lo && lo <= hi && hi <= len(v);
    requires 1 <= len(end) && len(end) <= 256;
    requires 0 <= shift && shift < 64;
    ghost requires forall(b in 0..len(end), end[b] == 0);
    modifies head, end;
{
    _radix_histogram(v, end, lo, hi, low, shift);
    var base = lo;
    for b in 0..len(end)
        ghost invariant lo <= base && base <= hi;
        ghost invariant forall(k in b..len(end), _radix_bounded(end[k], hi - lo));
    {
        let size = end[b];
        if size > hi - base {
            return false;
        }
        head[b] = base;
        base = base + size;
        end[b] = base;
    }
    return base == hi;
}

// One step commits one element to its bucket. Only swaps touch the input,
// so even an interrupted partition preserves every occurrence.
fn _radix_scatter(v: vec, head: vec, end: vec, lo: i64, hi: i64, low: i64, shift: i64)
    requires 1 <= len(end) && len(end) == len(head);
    requires 0 <= lo && lo <= hi && hi <= len(v);
    requires 0 <= shift && shift < 64;
    modifies v, head;
    ghost ensures permutation(v, old(v));
    ghost ensures forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
{
    let mask = len(end) - 1;
    var b = 0;
    // Keep the displaced key until its cycle closes. The sentinel hi
    // starts a new cycle at the next unfinished bucket.
    var from = hi;
    var x = 0;
    for i in lo..hi
        ghost invariant permutation(v, old(v));
        ghost invariant forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
        ghost invariant b >= 0 && b <= len(head);
        ghost invariant from == hi || (lo <= from && from < hi && x == v[from]);
    {
        if from == hi {
            while b < len(head) && head[b] >= end[b]
                ghost invariant b >= 0 && b <= len(head);
                decreases len(head) - b;
            {
                b = b + 1;
            }
            if b == len(head) {
                return;
            }
            from = head[b];
            if from < lo || from >= hi {
                return;
            }
            x = v[from];
        }
        let digit = ((x - low) >> shift) & mask;
        let to = head[digit];
        if to < lo || to >= hi {
            return;
        }
        head[digit] = to + 1;
        if from == to {
            from = hi;
        } else {
            let next = v[to];
            v[to] = x;
            v[from] = next;
            x = next;
        }
    }
}

// Large ranges amortize 256 counters. Smaller ones spend less time
// initializing short tables. Each child loses at least four key bits.
fn _radix_partition(v: vec, lo: i64, hi: i64, remaining: i64, cutoff: i64)
    requires 0 <= lo && lo <= hi && hi <= len(v);
    requires 0 <= remaining && remaining <= 64;
    requires cutoff >= 0;
    modifies v;
    ghost ensures permutation(v, old(v));
    ghost ensures forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
    decreases remaining;
{
    if hi - lo <= cutoff || remaining == 0 {
        return;
    }
    arena {
        // Rebasing each bucket skips shared high bits and finishes equal keys.
        let bounds = _radix_range(v, lo, hi);
        let low = bounds.low;
        let bits = _radix_bits(bounds.high - low);
        // A child must fit its parent's suffix. Leave an incomplete
        // partition to the bounded insertion pass and heapsort fallback.
        if bits == 0 || bits > remaining {
            return;
        }
        let width = if hi - lo >= 128 { 8 } else { 4 };
        let shift = if bits > width { bits - width } else { 0 };
        let radix = 1 << (bits - shift);
        let end = vec(radix);
        let head = vec(radix);
        if !_radix_layout(v, head, end, lo, hi, low, shift) {
            return;
        }
        _radix_scatter(v, head, end, lo, hi, low, shift);
        if shift > 0 {
            var first = lo;
            for b in 0..len(end)
                ghost invariant permutation(v, old(v));
                ghost invariant forall(
                    a in 0..len(v),
                    exists(origin in 0..len(v), v[a] == old(v)[origin])
                );
                ghost invariant first >= lo && first <= hi;
            {
                let last = end[b];
                if last < first || last > hi {
                    return;
                }
                if last - first > cutoff {
                    _radix_partition(v, first, last, shift, cutoff);
                }
                first = last;
            }
        }
    }
}

// Only pairs ending at j can be out of order. Every swap moves that
// exception one position left while preserving the whole multiset.
fn _radix_insert(v: vec, i: i64, limit: i64) -> bool
    requires i > 0 && i < len(v);
    ghost requires _vec_ordered(v, i);
    modifies v;
    ghost ensures permutation(v, old(v));
    ghost ensures forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
    ghost ensures !result || _vec_ordered(v, i + 1);
{
    var j = i;
    while j > 0 && v[j - 1] > v[j]
        ghost invariant 0 <= j && j <= i;
        ghost invariant permutation(v, old(v));
        ghost invariant forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
        ghost invariant forall(a in 0..i + 1, forall(b in a..i + 1, b == j || v[a] <= v[b]));
        decreases j;
    {
        if i - j >= limit {
            return false;
        }
        let x = v[j];
        v[j] = v[j - 1];
        v[j - 1] = x;
        j = j - 1;
    }
    return true;
}

// Bound the cost even if a partition stops early. On failure the input
// is still a permutation, so the caller can finish with heapsort.
fn _radix_finish(v: vec, limit: i64) -> bool
    modifies v;
    ghost ensures permutation(v, old(v));
    ghost ensures forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
    ghost ensures !result || _vec_ordered(v, len(v));
{
    if len(v) == 0 {
        return true;
    }
    for i in 1..len(v)
        ghost invariant permutation(v, old(v));
        ghost invariant forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
        ghost invariant _vec_ordered(v, i);
    {
        if !_radix_insert(v, i, limit) {
            return false;
        }
    }
    return true;
}

fn _radix_try_sort(v: vec, cutoff: i64) -> bool
    requires cutoff >= 0;
    modifies v;
    ghost ensures permutation(v, old(v));
    ghost ensures forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
    ghost ensures !result || _vec_ordered(v, len(v));
{
    if vec_is_sorted(v) {
        return true;
    }
    if len(v) > cutoff {
        // Repair short displacements before paying for any bucket tables.
        if _radix_finish(v, 4) {
            return true;
        }
        _radix_partition(v, 0, len(v), 64, cutoff);
        ghost assert(forall(a in 0..len(v), exists(k in 0..len(v), v[a] == old(v)[k])));
        if vec_is_sorted(v) {
            return true;
        }
    }
    return _radix_finish(v, cutoff);
}

/// Sort signed words in place by most-significant digits, then finish small
/// runs by insertion. The result is nondecreasing and preserves repetitions.
/// At most 16 bucket levels are live. The heapsort fallback bounds worst-case
/// time by O(n log n). Auxiliary space is bounded independently of n.
fn vec_radix_sort(v: vec)
    modifies v;
    ghost ensures permutation(v, old(v));
    ghost ensures _vec_ordered(v, len(v));
    ghost ensures forall(a in 0..len(v), exists(origin in 0..len(v), v[a] == old(v)[origin]));
{
    if !_radix_try_sort(v, 24) {
        vec_sort(v);
    }
}
