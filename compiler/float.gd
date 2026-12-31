// f64 travels through normal argument registers as an unmodified bit pattern.
// Use SSE2 temporaries only while computing an operation, never across a call.
var uses_float: bool = false;
var uses_print: bool = false;
var needs_float_io: bool = false;
var float_text_entry: i64 = 0;
var float_read_entry: i64 = 0;
var float_print_entry: i64 = 0;

fn private_name(name: str) -> i64 {
    return intern(name, 0, len(name), 0);
}

fn load_float_io() {
    // File zero is compiler-owned. Prefix its identifiers with a character
    // outside the source alphabet so they cannot capture user declarations.
    parse_file(0, RT_FLOAT_IO);
    float_text_entry = private_name("$float_text");
    float_read_entry = private_name("$float_read_impl");
    float_print_entry = private_name("$float_print_impl");
}

fn float_intrinsic(id: i64) -> bool {
    return id >= B_TO_F64 && id <= B_SQRT;
}

fn float_operand(xmm: i64, src: i64) {
    byte(0x66);
    rex(xmm, 0, src);
    append("\x0f\x6e");
    byte(0xc0 | (xmm << 3) | (src & 7));
}

fn float_pair(n: i64) {
    let rhs = operands(left[n], right[n]);
    float_operand(0, AX);
    float_operand(1, rhs);
}

fn float_compare(n: i64) -> i64 {
    float_pair(n);
    let op = val[n];
    // UCOMISD sets ZF, PF and CF for unordered pairs. JA and JAE both
    // exclude those pairs. Equality must additionally test the parity flag.
    if op == '<' || op == T_LE {
        append("\x66\x0f\x2e\xc8");
    } else {
        append("\x66\x0f\x2e\xc1");
    }
    if op == T_EQ || op == T_NE {
        append("\x0f\x94\xc0\x0f\x9b\xc1\x84\xc8");
        return CC_NE ^ bit(op == T_NE);
    }
    if op == T_GE || op == T_LE {
        return 3;
    }
    return 7;
}

fn float_result() {
    // Only arithmetic normalizes NaNs. Bit casts and negation preserve
    // signaling state and payload.
    append("\x66\x0f\x2e\xc0\x66\x48\x0f\x7e\xc0");
    let ordered = branch(11, 0);
    imm(AX, 0x7ff8000000000000);
    resolve(ordered, offset);
}

fn float_binary(n: i64) {
    float_pair(n);
    let op = val[n];
    append("\xf2\x0f");
    if op == '+' {
        byte(0x58);
    } else if op == '-' {
        byte(0x5c);
    } else if op == '*' {
        byte(0x59);
    } else {
        byte(0x5e);
    }
    byte(0xc1);
    float_result();
}

fn float_unary(id: i64) {
    if id == B_TO_F64 {
        append("\xf2\x48\x0f\x2a\xc0\x66\x48\x0f\x7e\xc0");
    } else if id == B_SQRT {
        float_operand(0, AX);
        append("\xf2\x0f\x51\xc0");
        float_result();
    } else if id == B_TO_I64 {
        // CVTTSD2SI returns INT64_MIN for both invalid conversions and
        // the valid lower endpoint. Only the latter has this exact input.
        float_operand(0, AX);
        mov(CX, AX);
        append("\xf2\x48\x0f\x2c\xc0");
        immediate_op(7, AX, 1);
        let ordinary = branch(1, 0);
        imm(DX, 0xc3e0000000000000);
        pair(0x39, CX, DX);
        trap_if(CC_NE, RT_FLOAT_RANGE);
        resolve(ordinary, offset);
    }
}

// Evaluate constants with the target's operations. Keep the representation
// in integer slots in the syntax tree, including negative zero.
fn float_value(op: i64, x: i64, y: i64) -> i64 {
    let a = f64_from_bits(x);
    let b = f64_from_bits(y);
    if op == '+' {
        return f64_bits(a + b);
    }
    if op == '-' {
        return f64_bits(a - b);
    }
    if op == '*' {
        return f64_bits(a * b);
    }
    if op == '/' {
        return f64_bits(a / b);
    }
    if op == T_EQ {
        return bit(a == b);
    }
    if op == T_NE {
        return bit(a != b);
    }
    if op == '<' {
        return bit(a < b);
    }
    if op == '>' {
        return bit(a > b);
    }
    if op == T_LE {
        return bit(a <= b);
    }
    return bit(a >= b);
}

fn fold_float_intrinsic(n: i64, id: i64, bits: i64) {
    if id == B_TO_F64 {
        set_literal(n, f64_bits(to_f64(bits)));
    } else if id == B_TO_I64 {
        let x = f64_from_bits(bits);
        // Leave invalid conversions at their original evaluation point.
        if x >= f64_from_bits(0xc3e0000000000000) && x < f64_from_bits(0x43e0000000000000) {
            set_literal(n, to_i64(x));
        }
    } else if id == B_SQRT {
        set_literal(n, f64_bits(sqrt(f64_from_bits(bits))));
    } else {
        set_literal(n, bits);
    }
}
