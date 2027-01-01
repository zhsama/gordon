// Promote small fixed vectors through a counted loop with an upper-triangle
// sweep followed by a pointwise sweep. Only fresh local allocations qualify:
// two different declarations cannot overlap, and neither sweep can call
// out, trap or observe intermediate NaN payloads.
const PAIR_ARRAYS: i64 = 9;
var pair_array: vec32 = vec32(PAIR_ARRAYS);
var pair_count: i64 = 0;
var pair_size: i64 = 0;
var pair_first: i64 = 0;
var pair_second: i64 = 0;
var pair_inputs: i64 = 0;
var pair_outputs: i64 = 0;
var pair_dirty: i64 = 0;
var pair_terms: buf = buf(PAIR_ARRAYS * 2);
var pair_sign: buf = buf(PAIR_ARRAYS * 2);
var pair_end: i64 = 0;
var point_start: i64 = 0;
var pair_peak: i64 = 0;

fn pair_access(e: i64) -> i64 {
    if tag[e] != E_INDEX || ty[e] != F64 {
        return 0;
    }
    let array = local_binding(left[e]);
    let init = left[array];
    if tag[array] != S_LET || tag[init] != E_CALL || val[init] != VECF || tag[left[init]] != E_INT || val[
        left[init]
    ] != pair_size {
        return 0;
    }
    let second = pair_second != 0 && refers(right[e], pair_second);
    if !second && !refers(right[e], pair_first) {
        return 0;
    }
    var i = 1;
    while i <= pair_count && pair_array[i] != array {
        i = i + 1;
    }
    if i == PAIR_ARRAYS {
        return 0;
    }
    if i > pair_count {
        pair_count = i;
        pair_array[i] = array;
        pair_terms[2 * i] = 0;
        pair_terms[2 * i + 1] = 0;
    }
    return 2 * i + bit(second);
}

fn pair_expr(e: i64) -> i64 {
    if ty[e] != F64 {
        return 0;
    }
    let k = tag[e];
    if k == E_FLOAT {
        return lane_splat(LANE_LITERAL, val[e]);
    }
    if k == E_NAME {
        return lane_ref(local_binding(e));
    }
    if k == E_INDEX {
        let source = pair_access(e);
        if source != 0 {
            pair_inputs = pair_inputs | (1 << (source >> 1));
            return lane_node(LANE_READ, 0, 0, source);
        }
        return 0;
    }
    if k == E_CALL && val[e] == B_SQRT {
        let x = pair_expr(left[e]);
        if x != 0 {
            return lane_node(B_SQRT, x, 0, 0);
        }
    } else if k == E_BINARY {
        let a = pair_expr(left[e]);
        let b = pair_expr(right[e]);
        if a != 0 && b != 0 {
            return lane_node(val[e], a, b, F64);
        }
    }
    return 0;
}

fn pair_range(wrapper: i64, first: i64) -> i64 {
    let loop = plain_range(wrapper);
    let lo = left[right[wrapper]];
    let hi = left[link[right[wrapper]]];
    if loop == 0 || slot[loop] != 0 || tag[hi] != E_INT || val[hi] != pair_size {
        return 0;
    }
    if first == 0 {
        return if zero_literal(lo) { val[loop] } else { 0 };
    }
    if tag[lo] == E_BINARY && val[lo] == '+' && refers(left[lo], first) && one_literal(right[lo]) {
        return val[loop];
    }
    return 0;
}

fn plan_pairs(wrapper: i64) -> bool {
    let hi = left[link[right[wrapper]]];
    if tag[hi] != E_INT || val[hi] < 4 || val[hi] > 6 {
        return false;
    }
    pair_size = val[hi];
    pair_first = pair_range(wrapper, 0);
    if pair_first == 0 {
        return false;
    }
    fp_begin(0, 0);
    pair_second = 0;
    pair_count = 0;
    pair_inputs = 0;
    pair_outputs = 0;
    var s = link[link[pair_first]];
    while tag[s] == S_LET {
        if !fp_bind(s, pair_expr(left[s])) {
            return false;
        }
        s = link[s];
    }
    pair_second = pair_range(s, pair_first);
    if pair_second == 0 || link[s] != 0 {
        return false;
    }
    s = link[link[pair_second]];
    while tag[s] == S_LET {
        if !fp_bind(s, pair_expr(left[s])) {
            return false;
        }
        s = link[s];
    }
    while s != 0 {
        let index = pair_access(left[s]);
        let e = right[s];
        if tag[s] != S_SET || index == 0 || pair_terms[index] != 0 || tag[e] != E_BINARY || (
            val[e] != '+' && val[e] != '-'
        ) || !same_local_value(left[s], left[e]) {
            return false;
        }
        let term = pair_expr(right[e]);
        if term == 0 {
            return false;
        }
        pair_terms[index] = term;
        pair_sign[index] = bit(val[e] == '-');
        pair_outputs = pair_outputs | (1 << (index >> 1));
        s = link[s];
    }
    if pair_outputs == 0 || (pair_inputs & pair_outputs) != 0 {
        return false;
    }
    // Pin both sides of every update until the entire tile is ready.
    pair_end = lane_count + 1;
    var i = 1;
    while i <= pair_count {
        if (pair_outputs & (1 << i)) != 0 {
            let a = pair_terms[i * 2];
            let b = pair_terms[i * 2 + 1];
            if a == 0 || b == 0 || lane_node(LANE_WRITE, a, b, i) == 0 {
                return false;
            }
        }
        i = i + 1;
    }
    pair_dirty = pair_outputs;
    point_start = lane_count + 1;
    pair_first = pair_range(link[wrapper], 0);
    pair_second = 0;
    lane_names = 0;
    if pair_first == 0 {
        return false;
    }
    s = link[link[pair_first]];
    while s != 0 {
        let index = pair_access(left[s]) >> 1;
        let value = pair_expr(right[s]);
        if tag[s] != S_SET || index == 0 || value == 0 || lane_op[value] <= LANE_ADD || lane_node(
            LANE_WRITE,
            value,
            0,
            index
        ) == 0 {
            return false;
        }
        pair_dirty = pair_dirty | (1 << index);
        s = link[s];
    }
    pair_peak = lane_registers();
    return pair_peak <= 13;
}

// For coupled reductions of the form delta * (weight[other] * scale),
// the same scale and component deltas are used for both endpoints. Move
// the permutation before those products so every update is a full vector.
// The operator tree (and thus both rounding points) stays unchanged.
var pair_scale: i64 = 0;
var pair_weight: i64 = 0;
var pair_delta: buf = buf(PAIR_ARRAYS);
var pair_dest: buf = buf(PAIR_ARRAYS);
var pair_components: i64 = 0;
var pair_shuffle: vec = vec(4);
var pair_factors: buf = buf(6);

fn shared_pair_scale() -> bool {
    pair_components = 0;
    var lhs = 0;
    var rhs = 0;
    var i = 1;
    while i <= pair_count {
        if (pair_outputs & (1 << i)) != 0 {
            let a = pair_terms[2 * i];
            let b = pair_terms[2 * i + 1];
            if lane_op[a] != '*' || lane_op[b] != '*' || lane_a[a] != lane_a[b] {
                return false;
            }
            if pair_components == 0 {
                lhs = lane_b[a];
                rhs = lane_b[b];
                pair_scale = lane_b[lhs];
                if lane_op[lhs] != '*' || lane_op[rhs] != '*' || lane_b[rhs] != pair_scale || lane_op[
                    pair_scale
                ] <= LANE_ADD {
                    return false;
                }
                let x = lane_a[lhs];
                let y = lane_a[rhs];
                if lane_op[x] != LANE_READ || lane_op[y] != LANE_READ || (lane_arg[y] & 1) != 0 || lane_arg[
                    x
                ] != lane_arg[y] + 1 {
                    return false;
                }
                pair_weight = lane_arg[y] >> 1;
                if (pair_dirty & (1 << pair_weight)) != 0 {
                    return false;
                }
            } else if lane_b[a] != lhs || lane_b[b] != rhs || pair_sign[2 * i] != pair_sign[
                2 * pair_dest[0]
            ] || pair_sign[2 * i + 1] != pair_sign[2 * pair_dest[0] + 1] {
                return false;
            }
            let delta = lane_a[a];
            if delta >= pair_scale || lane_last[delta] <= pair_scale {
                return false;
            }
            pair_dest[pair_components] = i;
            pair_delta[pair_components] = delta;
            pair_components = pair_components + 1;
        }
        i = i + 1;
    }
    pair_delta[pair_components] = pair_scale;
    // After computing both tiles the arithmetic registers are free except
    // for loop invariants and the second tile's deltas and scale. Schedule
    // all rank products independently if there is room for them.
    let scratch = pair_peak + pair_count + 1 + 2 * pair_size;
    if pair_size <= 4 || scratch + 1 >= 31 - pair_components {
        return false;
    }
    var live = ((1 << scratch) - 1) ^ ((1 << pair_peak) - 1);
    i = 1;
    while i <= lane_count {
        if lane_op[i] <= LANE_ACC {
            live = live | (1 << lane_reg[i]);
        }
        i = i + 1;
    }
    i = 0;
    while i <= pair_components {
        live = live | (1 << lane_reg[pair_delta[i]]);
        i = i + 1;
    }
    var reg = 0;
    i = 0;
    while i < pair_size {
        while (live & (1 << reg)) != 0 {
            reg = reg + 1;
        }
        if reg >= 31 - pair_components {
            return false;
        }
        pair_factors[i] = reg;
        i = i + 1;
        reg = reg + 1;
    }
    return true;
}

fn pair_rank_indices() {
    var i = 0;
    while i < 4 {
        pair_shuffle[i] = 0;
        i = i + 1;
    }
    i = 0;
    while i < pair_size {
        pair_order[i] = 0;
        i = i + 1;
    }
    var edge = 0;
    i = 0;
    while i < pair_size {
        var j = i + 1;
        while j < pair_size {
            // Reserve slot one for the next row. The first rank then
            // needs only a lane-local duplication of pair (0,1).
            var index = edge;
            if edge == pair_size - 1 {
                index = 1;
            } else if edge > 0 && edge < pair_size - 1 {
                index = edge + 1;
            }
            let tile = (index >> 3) * 2;
            let shift = (index & 7) * 8;
            pair_shuffle[tile] = pair_shuffle[tile] | (i << shift);
            pair_shuffle[tile + 1] = pair_shuffle[tile + 1] | (j << shift);
            // Each vertex visits its neighbors in ascending order, skipping itself.
            pair_order[j - 1] = pair_order[j - 1] | (index << (8 * i));
            pair_order[i] = pair_order[i] | (index << (8 * j));
            j = j + 1;
            edge = edge + 1;
        }
        i = i + 1;
    }
}

// Compile a tile of lexicographically ordered (i,j) pairs. For each
// destination, rank r selects its r-th incident pair. The low three bits
// index the pair and bit three selects the corresponding side's update.
var pair_indices: vec = vec(2);
var pair_order: vec = vec(6);
var pair_masks: buf = buf(6);
var pair_degree: buf = buf(8);
var pair_ranks: i64 = 0;
var pair_width: i64 = 0;

fn pair_tile(start: i64, width: i64) {
    pair_indices[0] = 0;
    pair_indices[1] = 0;
    pair_width = 0;
    pair_ranks = 0;
    var i = 0;
    while i < pair_size {
        pair_degree[i] = 0;
        pair_order[i] = 0;
        pair_masks[i] = 0;
        i = i + 1;
    }
    var lane = -start;
    i = 0;
    while i < pair_size {
        var j = i + 1;
        while j < pair_size {
            if lane >= 0 && lane < width {
                var side = 0;
                while side < 2 {
                    let v = if side == 0 { i } else { j };
                    let r = pair_degree[v];
                    pair_indices[side] = pair_indices[side] | (v << (8 * lane));
                    pair_order[r] = pair_order[r] | ((lane + side * 8) << (8 * v));
                    pair_masks[r] = pair_masks[r] | (1 << v);
                    pair_degree[v] = r + 1;
                    if r >= pair_ranks {
                        pair_ranks = r + 1;
                    }
                    side = side + 1;
                }
                pair_width = pair_width + 1;
            }
            lane = lane + 1;
            j = j + 1;
        }
        i = i + 1;
    }
}

fn pair_math(i: i64, wide: bool) {
    let narrow = pair_width <= 2;
    fp_value(i, wide && !narrow);
    if narrow {
        image[offset - 3] = image[offset - 3] & 0xfb;  // VEX.128
    }
}

fn pair_prefix(loop: i64) -> bool {
    let test = left[loop];
    let step = local_binding(left[test]);
    let limit = right[test];
    let wrapper = right[loop];
    let advance = link[link[wrapper]];
    if tag[test] != E_BINARY || val[test] != '<' || tag[step] != S_VAR || (
        tag[limit] != E_INT && local_binding(limit) == 0
    ) || tag[wrapper] != S_IF || !increments(advance, step) || link[advance] != 0 || !plan_pairs(
        wrapper
    ) {
        return false;
    }
    read_value(step, SI);
    atom(limit, DI);
    pair(0x39, SI, DI);
    let stop = if ty[step] == U64 { 3 } else { CC_GE };
    let skip = fp_dispatch(branch(stop, 0));
    var wide = 0;
    if !avx2_limit {
        append("\x41\x80\x7f\x35\x00");
        wide = branch(CC_NE, 0);
    }
    ypair_loop(stop ^ 1);
    if !avx2_limit {
        let done = branch(ALWAYS, 0);
        resolve(wide, offset);
        zpair_loop(stop ^ 1);
        resolve(done, offset);
    }
    append("\xc5\xf8\x77");
    save_value(step, SI);
    resolve(skip, offset);
    return true;
}
