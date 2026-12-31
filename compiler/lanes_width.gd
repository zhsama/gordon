// Outside the unsigned dword range we remember no bound. The unknown
// sentinel is never used as a numeric bound for the underlying i64.
const LANE_UNKNOWN: i64 = 0x100000000;
var lane_upper: vec = vec(LANE_LIMIT);

fn lane_bound(i: i64) -> i64 {
    let op = lane_op[i];
    let arg = lane_arg[i];
    if op == LANE_LITERAL && arg >= 0 && arg < LANE_UNKNOWN {
        return arg;
    }
    if op == LANE_READ {
        let width = storage_width(ty[arg]);
        if width == 1 {
            return 255;
        }
        if width == 4 {
            return 0xffffffff;
        }
    }
    let a = lane_upper[lane_a[i]];
    let b = lane_upper[lane_b[i]];
    if op == LANE_TERN {
        let op1 = tern_op1(arg);
        let op2 = tern_op2(arg);
        let c = lane_upper[lane_c[i]];
        var inner = LANE_UNKNOWN;
        if !tern_inv(arg) {
            if op2 == '&' {
                inner = if b < c { b } else { c };
            } else if b != LANE_UNKNOWN && c != LANE_UNKNOWN {
                inner = if b + c < LANE_UNKNOWN { b + c } else { 0xffffffff };
            }
        }
        if op1 == '&' {
            return if a < inner { a } else { inner };
        }
        if a == LANE_UNKNOWN || inner == LANE_UNKNOWN {
            return LANE_UNKNOWN;
        }
        return if a + inner < LANE_UNKNOWN { a + inner } else { 0xffffffff };
    }
    if op == '&' {
        return if a < b { a } else { b };
    }
    if a == LANE_UNKNOWN {
        return LANE_UNKNOWN;
    }
    if op == T_SHR || op == LANE_LSR {
        return a >> arg;
    }
    if op == T_SHL && arg < 32 && (a << arg) < LANE_UNKNOWN {
        return a << arg;
    }
    if b == LANE_UNKNOWN {
        return LANE_UNKNOWN;
    }
    if op == '-' && lane_op[lane_a[i]] == LANE_LITERAL && a >= b {
        return a;
    }
    if op == '+' && a + b < LANE_UNKNOWN {
        return a + b;
    }
    if op == '|' || op == '^' {
        // x | y <= x + y and both input high halves are zero.
        return if a + b < LANE_UNKNOWN { a + b } else { 0xffffffff };
    }
    if op == '*' && (b == 0 || a <= 0xffffffff / b) {
        return a * b;
    }
    return LANE_UNKNOWN;
}

// Addition, subtraction, multiplication, bitwise operations and left shifts
// commute with truncation. Only an arithmetic right shift or a widening use
// needs a proof that the missing upper bits are zero. Sum into qword lanes.
fn dword_lanes() -> bool {
    var i = 1;
    while i <= lane_count {
        let op = lane_op[i];
        if (op == LANE_READ || op == LANE_WRITE) && storage_width(ty[lane_arg[i]]) == 8 {
            return false;
        }
        if (op == T_SHR || op == LANE_LSR || op == LANE_ADD) && lane_upper[lane_a[i]] == LANE_UNKNOWN {
            return false;
        }
        lane_upper[i] = lane_bound(i);
        i = i + 1;
    }
    return true;
}
