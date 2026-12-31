// A freshly allocated buffer with exactly two uses (its initialization store
// and a read-only histogram) never exposes its representation. A third use
// is permitted for the immutable length in the initialization range.
var periodic_histograms: i64 = 0;
var period_producer: i64 = 0;
var period_consumer: i64 = 0;
var period_bytes: i64 = 0;
var uniform_period: bool = false;

fn range_body(wrapper: i64) -> i64 {
    if tag[wrapper] != S_IF {
        return 0;
    }
    let loop = link[link[right[wrapper]]];
    if tag[loop] == S_WHILE && val[loop] != 0 && extra[loop] == 0 {
        return loop;
    }
    return 0;
}

fn find_period_pair(d: i64) {
    if scalar_only || tag[left[d]] != E_CALL || val[left[d]] != BUF {
        return;
    }
    let init = link[d];
    let producer = range_body(init);
    if producer == 0 {
        return;
    }
    let store_node = link[link[right[producer]]];
    if tag[store_node] != S_SET || !refers(left[left[store_node]], d) {
        return;
    }
    let hi = left[binding[right[left[producer]]]];
    let size = left[left[d]];
    if tag[hi] == E_CALL && val[hi] == B_LEN && refers(left[hi], d) {
        if payload_uses[d] != 3 {
            return;
        }
    } else if payload_uses[d] != 2 || !covered_by_size(hi, size) || !covered_by_size(size, hi) {
        return;
    }
    // These statements are emitted consecutively. No nested control flow or
    // other buffer declaration can change the pending pair before it is used.
    var next = link[init];
    while (tag[next] == S_LET || tag[next] == S_VAR) && ty[next] <= BOOL && read_only(left[next]) {
        next = link[next];
    }
    let consumer = range_body(next);
    if consumer == 0 {
        return;
    }
    let source = analyze_histogram(consumer);
    histogram_call = 0;
    if source == d {
        period_producer = producer;
        period_consumer = consumer;
        period_bytes = 0;
    }
}

fn fill_period(n: i64) -> i64 {
    if n != period_producer {
        return 0;
    }
    // For nonnegative i, adding 256 * 2^s changes i and i >> s by
    // multiples of 256. Limit the period to a positive signed immediate.
    var shift = fill_shift;
    if (fill_delta & 255) == 0 {
        shift = 0;
    }
    uniform_period = false;
    if shift <= 22 {
        period_bytes = 256 << shift;
        // For i=t*block+r, the byte is c+a*r+step*t. Over 256/g
        // blocks each r visits its entire residue class modulo g.
        // Classes have equal populations if g=1 or a permutes them
        // and the block contains an integral number of permutations.
        let block = 1 << shift;
        let step = fill_slope * block + fill_delta;
        var g = 1;
        while g < 256 && (step & g) == 0 {
            g = g * 2;
        }
        if g == 1 || (g <= block && (fill_slope & 1) != 0) {
            uniform_period = true;
            period_bytes = period_bytes / g;
        }
    }
    return period_bytes;
}
