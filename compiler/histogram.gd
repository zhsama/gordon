// Repeated exact byte counts can share a single 256-bin histogram. This
// transformation needs a complete, side-effect-free scan, and a stable input
// throughout the query loop, including through all aliases.
var histogram_call: i64 = 0;
var histogram_key: i64 = 0;
var histogram_inverse: bool = false;
var histograms: i64 = 0;
const HISTOGRAM_BYTES: i64 = 2056;

fn zero_literal(n: i64) -> bool {
    return tag[n] == E_INT && val[n] == 0;
}

fn refers(n: i64, d: i64) -> bool {
    return tag[n] == E_NAME && binding[n] == d;
}

fn increments(n: i64, d: i64) -> bool {
    if tag[n] != S_SET || !refers(left[n], d) {
        return false;
    }
    let add = right[n];
    return tag[add] == E_BINARY && val[add] == '+' && refers(left[add], d) && one_literal(
        right[add]
    );
}

// Match a pure function that returns the number of equal (or unequal) bytes.
// Return the comparison node so either argument order can be used.
fn byte_count_test(f: i64, data: i64, needle: i64) -> i64 {
    let count = right[f];
    if extra[f] != 0 {
        return 0;
    }
    if tag[count] == S_RETURN && link[count] == 0 {
        let q = left[count];
        let end = right[q];
        if tag[q] != E_QUANTIFIER || val[q] != K_COUNT_IF || !zero_literal(left[q]) {
            return 0;
        }
        if tag[end] != E_CALL || val[end] != B_LEN || !refers(left[end], data) {
            return 0;
        }
        return count_comparison(left[extra[q]], data, needle, extra[q]);
    }
    if tag[count] != S_VAR || !zero_literal(left[count]) {
        return 0;
    }
    var init = link[count];
    var loop = link[init];
    var ret = link[loop];
    if tag[init] == S_IF {
        ret = link[init];
        init = right[init];
        loop = link[link[init]];
        if tag[loop] != S_WHILE || val[loop] == 0 || link[loop] != 0 {
            return 0;
        }
    }
    if tag[init] != S_VAR || !zero_literal(left[init]) || tag[loop] != S_WHILE || extra[loop] != 0 {
        return 0;
    }
    if tag[ret] != S_RETURN || !refers(left[ret], count) || link[ret] != 0 {
        return 0;
    }
    let test = left[loop];
    if tag[test] != E_BINARY || val[test] != '<' || !refers(left[test], init) {
        return 0;
    }
    var hi = right[test];
    var index = init;
    var action = right[loop];
    if val[loop] != 0 {
        hi = left[binding[hi]];
        index = val[loop];
        action = link[link[action]];
        if link[action] != 0 {
            return 0;
        }
    } else if !increments(link[action], init) || link[link[action]] != 0 {
        return 0;
    }
    if tag[hi] != E_CALL || val[hi] != B_LEN || !refers(left[hi], data) {
        return 0;
    }
    if tag[action] != S_IF || extra[action] != 0 || link[right[action]] != 0 {
        return 0;
    }
    if !increments(right[action], count) {
        return 0;
    }
    return count_comparison(left[action], data, needle, index);
}

fn count_comparison(pred: i64, data: i64, needle: i64, index: i64) -> i64 {
    if tag[pred] != E_BINARY || (val[pred] != T_EQ && val[pred] != T_NE) {
        return 0;
    }
    var access = left[pred];
    if refers(access, needle) {
        access = right[pred];
    } else if !refers(right[pred], needle) {
        return 0;
    }
    if tag[access] != E_INDEX || !refers(left[access], data) || !refers(right[access], index) {
        return 0;
    }
    return pred;
}

fn read_only(n: i64) -> bool {
    if tag[n] == E_INDEX || tag[n] == E_MATCH || tag[n] == E_QUANTIFIER || (
        tag[n] == E_CALL && val[n] != B_LEN
    ) {
        return false;
    }
    if tag[n] == E_BINARY && (val[n] == '/' || val[n] == '%') {
        return false;
    }
    if tag[n] <= E_NAME {
        return true;
    }
    return read_only(left[n]) && read_only(right[n]);
}

fn analyze_histogram(n: i64) -> i64 {
    if scalar_only || val[n] == 0 {
        return 0;
    }
    let lo = left[binding[left[left[n]]]];
    let hi = left[binding[right[left[n]]]];
    if tag[lo] != E_INT || tag[hi] != E_INT || val[hi] <= val[lo] || val[hi] - val[lo] < 32 {
        return 0;
    }
    let first = link[link[right[n]]];
    var s = first;
    var call = 0;
    while s != 0 {
        var e = left[s];
        if tag[s] == S_SET && tag[e] == E_NAME && ty[e] == I64 {
            e = right[s];
        } else if tag[s] != S_LET && tag[s] != S_VAR {
            return 0;
        }
        if tag[e] == E_CALL && tag[binding[e]] == D_FN && call == 0 {
            call = e;
        } else if !read_only(e) {
            return 0;
        }
        s = link[s];
    }
    if call == 0 {
        return 0;
    }
    let f = binding[call];
    var data = left[f];
    var needle = link[data];
    if needle == 0 || link[needle] != 0 {
        return 0;
    }
    var source_arg = left[call];
    var key = link[source_arg];
    if ty[data] == I64 {
        needle = data;
        data = link[needle];
        key = source_arg;
        source_arg = link[key];
    }
    if !byte_sequence(ty[data]) || ty[needle] != I64 || tag[source_arg] != E_NAME {
        return 0;
    }
    let d = binding[source_arg];
    if (tag[d] != D_PARAM && tag[d] != S_LET) || !read_only(key) {
        return 0;
    }
    s = first;
    while s != 0 {
        if s == d {
            return 0;
        }
        s = link[s];
    }
    let pred = byte_count_test(f, data, needle);
    if pred == 0 {
        return 0;
    }
    histogram_call = call;
    histogram_key = key;
    histogram_inverse = val[pred] == T_NE;
    return d;
}

fn prepare_histogram(n: i64) {
    let d = analyze_histogram(n);
    if d == 0 {
        return;
    }
    histograms = histograms + 1;
    immediate_op(5, SP, HISTOGRAM_BYTES);
    mov(SI, SP);
    read_value(d, DI);
    if n == period_consumer && period_bytes != 0 {
        imm(DX, period_bytes);
        if uniform_period {
            runtime_call(RT_UNIFORM_COUNTS);
        } else {
            runtime_call(RT_PERIOD_COUNTS);
        }
        periodic_histograms = periodic_histograms + 1;
    } else {
        runtime_call(RT_HISTOGRAM);
    }
}

fn histogram_lookup() {
    // Direct statement initializers have no pending expression stack slots.
    generate(histogram_key);
    immediate_op(7, AX, 255);
    let outside = branch(7, 0);
    indexed(0x8b, AX, SP, AX, 8);
    let found = branch(ALWAYS, 0);
    resolve(outside, offset);
    imm(AX, 0);
    resolve(found, offset);
    if histogram_inverse {
        load(CX, SP, 0);
        pair(0x29, CX, AX);
        mov(AX, CX);
    }
}
