// Convert disjunctions of integer equalities and closed intervals on one
// local into a 64-bit set. The unsigned range guard is essential because
// the register form of BT masks the bit index modulo 64.
var set_reg: i64 = 0;
var set_low: i64 = 0;
var set_bits: i64 = 0;

fn add_interval(reg: i64, lo: i64, hi: i64) -> bool {
    if reg == 0 || lo > hi || lo < -2147483647 || hi > 2147483647 {
        return false;
    }
    if set_reg == 0 {
        set_reg = reg;
        set_bits = 0;
        set_low = lo;
    }
    if set_reg != reg {
        return false;
    }
    if lo < set_low {
        let distance = set_low - lo;
        if distance >= 64 || (set_bits & (-1 << (64 - distance))) != 0 {
            return false;
        }
        set_bits = set_bits << distance;
        set_low = lo;
    }
    if hi - set_low >= 64 {
        return false;
    }
    // Build the mask without ever shifting by 64.
    let range = (-1 << (lo - set_low)) & ~((~1) << (hi - set_low));
    set_bits = set_bits | range;
    return true;
}

fn collect_set(n: i64) -> bool {
    if tag[n] != E_BINARY {
        return false;
    }
    let a = left[n];
    let b = right[n];
    if val[n] == T_OR {
        return collect_set(a) && collect_set(b);
    }
    if val[n] == T_EQ && tag[b] == E_INT {
        return add_interval(local_register(a), val[b], val[b]);
    }
    if val[n] != T_AND || tag[a] != E_BINARY || tag[b] != E_BINARY {
        return false;
    }
    let reg = local_register(left[a]);
    if reg == 0 || local_register(left[b]) != reg || val[a] != T_GE || val[b] != T_LE {
        return false;
    }
    if tag[right[a]] != E_INT || tag[right[b]] != E_INT {
        return false;
    }
    // Signed endpoints straddling zero describe a reversed unsigned interval.
    if ty[left[a]] == U64 && val[right[a]] < 0 && val[right[b]] >= 0 {
        return false;
    }
    return add_interval(reg, val[right[a]], val[right[b]]);
}

fn set_flags(n: i64) -> i64 {
    set_reg = 0;
    if !collect_set(n) {
        return 0;
    }
    var index = set_reg;
    if set_low > 0 && set_low < 64 && (set_bits & (-1 << (64 - set_low))) == 0 {
        set_bits = set_bits << set_low;
        set_low = 0;
    }
    if set_low != 0 {
        memory(0x8d, DX, index, -set_low);
        index = DX;
    }
    imm(CX, set_bits);
    imm(AX, 0);
    immediate_op(7, index, 64);
    cmov_ax(CX, 3);
    rex(index, 0, CX);
    byte(0x0f);
    byte(0xa3);
    byte(0xc1 | ((index & 7) << 3));
    return 2;
}

// Registers holding bool are always normalized to 0 or 1. Reading the
// right operand without branching is legal only for side-effect-free atoms.
fn logical_flags(n: i64) -> i64 {
    let op = val[n];
    if scalar_only || (op != T_AND && op != T_OR) {
        return 0;
    }
    var a = left[n];
    var b = right[n];
    if op == T_OR && tag[a] == E_BINARY && tag[b] == E_BINARY {
        return set_flags(n);
    }
    let invert_a = tag[a] == E_UNARY && val[a] == '!';
    let invert_b = tag[b] == E_UNARY && val[b] == '!';
    if invert_a {
        a = left[a];
    }
    if invert_b {
        b = left[b];
    }
    let x = local_register(a);
    let y = local_register(b);
    if x == 0 || y == 0 {
        return 0;
    }
    if invert_a != invert_b {
        pair(0x39, x, y);
        if invert_a {
            return CC_LT + bit(op == T_OR) * 2;
        }
        return CC_GT - bit(op == T_OR) * 2;
    }
    if (op == T_AND) != invert_a {
        pair(0x85, x, y);
    } else {
        mov(AX, x);
        pair(0x09, AX, y);
    }
    return CC_NE - bit(invert_a);
}
