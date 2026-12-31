// A straight-line plan for independent range iterations. Only the optional
// wrapping sum crosses iterations. Every memory access uses the exact same
// index, so even aliased arrays remain independent between lanes. Preserve
// source order within a lane, including loads after narrowing stores.
const LANE_LIMIT: i64 = 96;
const LANE_LITERAL: i64 = 1;
const LANE_LOCAL: i64 = 2;
const LANE_INDEX: i64 = 3;
const LANE_STEP: i64 = 4;
const LANE_ACC: i64 = 5;
const LANE_READ: i64 = 6;
const LANE_WRITE: i64 = 7;
const LANE_ADD: i64 = 8;
const LANE_LSR: i64 = 9;
const LANE_TERN: i64 = 10;
var lane_op: buf = buf(LANE_LIMIT);
var lane_arg: vec = vec(LANE_LIMIT);
var lane_a: buf = buf(LANE_LIMIT);
var lane_b: buf = buf(LANE_LIMIT);
var lane_c: buf = buf(LANE_LIMIT);
var lane_last: buf = buf(LANE_LIMIT);
var lane_count: i64 = 0;
var lane_type: i64 = 0;
var lane_name: vec32 = vec32(LANE_LIMIT);
var lane_value: buf = buf(LANE_LIMIT);
var lane_names: i64 = 0;
var lane_item: i64 = 0;
var lane_sum: i64 = 0;
var lane_acc: i64 = 0;
var lane_index: i64 = 0;
var lane_step: i64 = 0;

fn lane_node(op: i64, a: i64, b: i64, arg: i64) -> i64 {
    if lane_count + 1 == LANE_LIMIT {
        return 0;
    }
    lane_count = lane_count + 1;
    let n = lane_count;
    lane_op[n] = op;
    lane_a[n] = a;
    lane_b[n] = b;
    lane_c[n] = 0;
    lane_arg[n] = arg;
    lane_last[n] = n;
    lane_last[a] = n;
    lane_last[b] = n;
    return n;
}

fn lane_tern(a: i64, b: i64, c: i64, arg: i64) -> i64 {
    let n = lane_node(LANE_TERN, a, b, arg);
    if n == 0 {
        return 0;
    }
    lane_c[n] = c;
    lane_last[c] = n;
    return n;
}

fn bitwise_op(op: i64) -> bool {
    return op == '&' || op == '|' || op == '^';
}

fn tern_pack(op1: i64, op2: i64, inv: bool) -> i64 {
    return op1 | (op2 << 8) | (bit(inv) << 16);
}

fn tern_op1(arg: i64) -> i64 {
    return arg & 255;
}

fn tern_op2(arg: i64) -> i64 {
    return (arg >> 8) & 255;
}

fn tern_inv(arg: i64) -> bool {
    return (arg >> 16) != 0;
}

fn tern_eval(op: i64, x: i64, y: i64) -> i64 {
    if op == '&' {
        return x & y;
    }
    if op == '|' {
        return x | y;
    }
    assert(op == '^');
    return x ^ y;
}

// Compute the VPTERNLOG truth table for A op1 [~](B op2 C).
fn tern_imm(arg: i64) -> i64 {
    var inner = tern_eval(tern_op2(arg), 0xcc, 0xaa);
    if tern_inv(arg) {
        inner = (~inner) & 0xff;
    }
    return tern_eval(tern_op1(arg), 0xf0, inner);
}

fn const_shr(n: i64) -> bool {
    return tag[n] == E_BINARY && val[n] == T_SHR && tag[right[n]] == E_INT;
}

fn masked_shr_side(n: i64) -> i64 {
    if tag[n] != E_BINARY || val[n] != '&' {
        return 0;
    }
    if tag[right[n]] == E_INT && const_shr(left[n]) {
        return left[n];
    }
    if tag[left[n]] == E_INT && const_shr(right[n]) {
        return right[n];
    }
    return 0;
}

fn lane_lsr_mask_ok(n: i64, shifted: i64) -> bool {
    let sh = val[right[shifted]] & 63;
    if sh == 0 {
        return false;
    }
    let mask = val[if shifted == left[n] { right[n] } else { left[n] }];
    return (mask & ~((1 << (64 - sh)) - 1)) == 0;
}

fn has_negated_fuse(n: i64) -> bool {
    let op = val[n];
    let l = left[n];
    let r = right[n];
    if op == '&' && ((tag[l] == E_UNARY && val[l] == '~') || (tag[r] == E_UNARY && val[r] == '~')) {
        return true;
    }
    if tag[l] == E_UNARY && val[l] == '~' && tern_inner(l) != 0 {
        return true;
    }
    return tag[r] == E_UNARY && val[r] == '~' && tern_inner(r) != 0;
}

fn tern_inner(n: i64) -> i64 {
    var inner = n;
    if tag[inner] == E_UNARY && val[inner] == '~' {
        inner = left[inner];
    }
    if tag[inner] != E_BINARY || !bitwise_op(val[inner]) {
        return 0;
    }
    // Keep logical right shifts intact instead of splitting them back into T_SHR.
    let shifted = masked_shr_side(inner);
    if shifted != 0 && lane_lsr_mask_ok(inner, shifted) {
        return 0;
    }
    // Let an un-negated inner fuse its own negated operand first to avoid a -1 splat.
    if inner == n && has_negated_fuse(inner) {
        return 0;
    }
    return inner;
}

fn lane_splat(op: i64, arg: i64) -> i64 {
    var i = 1;
    while i <= lane_count {
        if lane_op[i] == op && lane_arg[i] == arg {
            return i;
        }
        i = i + 1;
    }
    return lane_node(op, 0, 0, arg);
}

fn lane_ref(d: i64) -> i64 {
    if d == 0 || d == lane_sum {
        return 0;
    }
    if d == lane_item {
        if lane_index == 0 {
            lane_step = lane_node(LANE_STEP, 0, 0, 0);
            lane_index = lane_node(LANE_INDEX, 0, 0, 0);
        }
        return lane_index;
    }
    var i = lane_names;
    while i > 0 {
        i = i - 1;
        if lane_name[i] == d {
            return lane_value[i];
        }
    }
    if immutable_local(d) || tag[d] == S_VAR {
        return lane_splat(LANE_LOCAL, d);
    }
    return 0;
}

fn lane_data(n: i64) -> i64 {
    let d = reduction_source(n, lane_item);
    if d == 0 || packed_flags(d) || !(immutable_local(d) || tag[d] == S_VAR) {
        return 0;
    }
    if lane_type == F64 {
        return if ty[d] == VECF { d } else { 0 };
    }
    if byte_sequence(ty[d]) || ty[d] == VEC || ty[d] == VEC32 {
        return d;
    }
    return 0;
}

fn lane_expr(n: i64) -> i64 {
    if ty[n] != lane_type {
        return 0;
    }
    let op = val[n];
    if tag[n] == E_INT || tag[n] == E_FLOAT {
        return lane_splat(LANE_LITERAL, op);
    }
    if tag[n] == E_NAME {
        return lane_ref(local_binding(n));
    }
    if tag[n] == E_INDEX {
        let data = lane_data(n);
        if data != 0 {
            return lane_node(LANE_READ, 0, 0, data);
        }
        return 0;
    }
    if lane_type == F64 && tag[n] == E_CALL && op == B_SQRT {
        let operand = lane_expr(left[n]);
        if operand != 0 {
            return lane_node(B_SQRT, operand, 0, 0);
        }
        return 0;
    }
    if tag[n] != E_UNARY && tag[n] != E_BINARY {
        return 0;
    }
    if lane_type == I64 && tag[n] == E_UNARY && op == '-' && const_shr(left[n]) && (
        val[right[left[n]]] & 63
    ) == 63 {
        let base = lane_expr(left[left[n]]);
        if base != 0 {
            return lane_node(LANE_LSR, base, 0, 63);
        }
        return 0;
    }
    let shifted = if lane_type == I64 { masked_shr_side(n) } else { 0 };
    if shifted != 0 && lane_lsr_mask_ok(n, shifted) {
        let sh = val[right[shifted]] & 63;
        let mask = val[if shifted == left[n] { right[n] } else { left[n] }];
        let base = lane_expr(left[shifted]);
        if base == 0 {
            return 0;
        }
        let logical = lane_node(LANE_LSR, base, 0, sh);
        if logical == 0 || mask == (1 << (64 - sh)) - 1 {
            return logical;
        }
        let lit = lane_splat(LANE_LITERAL, mask);
        if lit == 0 {
            return 0;
        }
        return lane_node('&', logical, lit, 0);
    }
    if lane_type == I64 && tag[n] == E_BINARY && bitwise_op(op) {
        let l_inner = tern_inner(left[n]);
        let r_inner = tern_inner(right[n]);
        var sub = 0;
        var other = 0;
        var inner = 0;
        if r_inner != 0 && tag[right[n]] == E_UNARY {
            sub = right[n];
            other = left[n];
            inner = r_inner;
        } else if l_inner != 0 && tag[left[n]] == E_UNARY {
            sub = left[n];
            other = right[n];
            inner = l_inner;
        } else if r_inner != 0 {
            sub = right[n];
            other = left[n];
            inner = r_inner;
        } else if l_inner != 0 {
            sub = left[n];
            other = right[n];
            inner = l_inner;
        }
        if inner != 0 {
            let a = lane_expr(other);
            if a == 0 {
                return 0;
            }
            let b = lane_expr(left[inner]);
            if b == 0 {
                return 0;
            }
            let c = lane_expr(right[inner]);
            if c == 0 {
                return 0;
            }
            return lane_tern(a, b, c, tern_pack(op, val[inner], tag[sub] == E_UNARY));
        }
        if op == '&' && (
            (tag[right[n]] == E_UNARY && val[right[n]] == '~') || (
                tag[left[n]] == E_UNARY && val[left[n]] == '~'
            )
        ) {
            let inv_side = if tag[right[n]] == E_UNARY && val[right[n]] == '~' {
                right[n]
            } else {
                left[n]
            };
            let keep_side = if inv_side == right[n] { left[n] } else { right[n] };
            let a = lane_expr(keep_side);
            if a == 0 {
                return 0;
            }
            let b = lane_expr(left[inv_side]);
            if b == 0 {
                return 0;
            }
            return lane_tern(a, b, b, tern_pack('&', '|', true));
        }
    }
    let a = lane_expr(left[n]);
    if a == 0 {
        return 0;
    }
    if tag[n] == E_UNARY {
        if lane_type == F64 && op == '-' {
            return lane_node('^', a, lane_splat(LANE_LITERAL, 0x8000000000000000), 0);
        }
        if op == '-' {
            return lane_node('-', lane_splat(LANE_LITERAL, 0), a, 0);
        }
        if op == '~' {
            return lane_node('^', a, lane_splat(LANE_LITERAL, -1), 0);
        }
        return 0;
    }
    if (op == T_SHL || op == T_SHR) && tag[right[n]] == E_INT {
        return lane_node(op, a, 0, val[right[n]] & 63);
    }
    if op == '+' || op == '-' || op == '*' || op == '&' || op == '|' || op == '^' || (
        op == '/' && lane_type == F64
    ) {
        let b = lane_expr(right[n]);
        if b != 0 {
            return lane_node(op, a, b, 0);
        }
    }
    return 0;
}

fn lane_statement(n: i64) -> bool {
    if tag[n] == S_LET {
        let value = lane_expr(left[n]);
        if value == 0 {
            return false;
        }
        lane_name[lane_names] = n;
        lane_value[lane_names] = value;
        lane_names = lane_names + 1;
        return true;
    }
    if tag[left[n]] == E_NAME {
        let value = lane_expr(addend(n));
        return value != 0 && lane_node(LANE_ADD, value, 0, 0) != 0;
    }
    let data = lane_data(left[n]);
    let value = lane_expr(right[n]);
    return data != 0 && value != 0 && lane_node(LANE_WRITE, value, 0, data) != 0;
}

fn plan_lanes(item: i64) -> bool {
    lane_item = item;
    lane_sum = 0;
    lane_index = 0;
    lane_names = 0;
    lane_count = 0;
    // Discover the unique possible reduction before accepting any references
    // to outer locals. This also rejects a read before the reduction update.
    let first = link[link[item]];
    lane_type = ty[left[first]];
    if lane_type != I64 && lane_type != F64 {
        return false;
    }
    var s = first;
    var size = 0;
    var writes = false;
    while s != 0 {
        size = size + 1;
        if size >= LANE_LIMIT {
            return false;
        }
        if tag[s] == S_SET {
            if ty[left[s]] != lane_type {
                return false;
            }
            if tag[left[s]] == E_NAME {
                if lane_type != I64 || lane_sum != 0 || addend(s) == 0 {
                    return false;
                }
                lane_sum = local_binding(left[s]);
                if tag[lane_sum] != S_VAR {
                    return false;
                }
                lane_acc = lane_node(LANE_ACC, 0, 0, 0);
            }
            writes = true;
        } else if tag[s] != S_LET || ty[s] != lane_type {
            return false;
        }
        s = link[s];
    }
    if !writes {
        return false;
    }
    s = first;
    while s != 0 {
        if !lane_statement(s) {
            return false;
        }
        s = link[s];
    }
    var read = false;
    var arithmetic = false;
    var i = 1;
    while i <= lane_count {
        read = read || lane_op[i] == LANE_READ;
        arithmetic = arithmetic || lane_op[i] > LANE_ADD;
        i = i + 1;
    }
    return read && arithmetic;
}

var lane_loops: i64 = 0;
var dword_loops: i64 = 0;
var lane_dwords: bool = false;
var lane_reg: buf = buf(LANE_LIMIT);

// Keep broadcasts, the induction vector and the accumulator across the
// backedge. Other values die at their last use. Three-operand instructions
// can write either source, so release those registers before allocation.
fn lane_registers() -> i64 {
    var peak = 0;
    var i = 1;
    while i <= lane_count {
        if lane_op[i] <= LANE_ACC {
            lane_reg[i] = peak;
            peak = peak + 1;
        }
        i = i + 1;
    }
    if peak > 30 {
        return peak;
    }
    var live = (1 << peak) - 1;
    i = 1;
    while i <= lane_count {
        let op = lane_op[i];
        if op > LANE_ACC {
            let a = lane_a[i];
            let b = lane_b[i];
            let c = lane_c[i];
            if lane_op[a] > LANE_ACC && lane_last[a] == i {
                live = live & ~(1 << lane_reg[a]);
            }
            if lane_op[b] > LANE_ACC && lane_last[b] == i {
                live = live & ~(1 << lane_reg[b]);
            }
            if lane_op[c] > LANE_ACC && lane_last[c] == i {
                live = live & ~(1 << lane_reg[c]);
            }
            if op != LANE_WRITE && op != LANE_ADD {
                var r = 0;
                while (live & (1 << r)) != 0 {
                    r = r + 1;
                }
                if r >= 30 {
                    return 31;
                }
                if r >= peak {
                    peak = r + 1;
                }
                lane_reg[i] = r;
                if lane_last[i] > i {
                    live = live | (1 << r);
                }
            }
        }
        i = i + 1;
    }
    return peak;
}

fn first_lane_access(i: i64) -> i64 {
    var j = 1;
    while j < i {
        if (lane_op[j] == LANE_READ || lane_op[j] == LANE_WRITE) && lane_arg[j] == lane_arg[i] {
            return j;
        }
        j = j + 1;
    }
    return i;
}

fn prepare_lanes(loop: i64, capacity: i64) -> i64 {
    if scalar_only || val[loop] == 0 || slot[loop] != 0 || extra[loop] != 0 {
        return 0;
    }
    if !plan_lanes(val[loop]) {
        return 0;
    }
    let count = lane_registers();
    if count > capacity {
        return 0;
    }
    lane_dwords = lane_type == I64 && dword_lanes();
    float_loops = float_loops + bit(lane_type == F64);
    dword_loops = dword_loops + bit(lane_dwords);
    lane_loops = lane_loops + 1;
    return count;
}
