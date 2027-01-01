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

// Each expression has one parent. Mark operands whose consumer cannot
// distinguish NaN payloads, then extend this to local variables only when
// every read is such an operand. A single ordinary read (including a
// return, negation, argument or copy) keeps every definition canonical.
var float_internal: buf = buf(0);

fn analyze_float_uses() {
    float_internal = buf(nodes + 1);
    var i = 1;
    while i <= nodes {
        let a = left[i];
        if tag[i] == E_BINARY && ty[a] == F64 {
            float_internal[a] = 1;
            float_internal[right[i]] = 1;
        } else if (tag[i] == E_CALL && (val[i] == B_SQRT || val[i] == B_TO_I64)) || (
            tag[i] == S_SET && tag[a] == E_NAME
        ) {
            float_internal[a] = 1;
        } else if tag[i] == S_VAR && ty[i] == F64 {
            float_internal[i] = 1;
        }
        i = i + 1;
    }
    i = 1;
    while i <= nodes {
        if tag[i] == E_NAME && float_internal[i] == 0 && tag[binding[i]] == S_VAR {
            float_internal[binding[i]] = 0;
        }
        i = i + 1;
    }
    i = 1;
    while i <= nodes {
        if tag[i] == S_VAR && float_internal[i] != 0 {
            float_internal[left[i]] = 1;
        } else if tag[i] == S_SET && tag[left[i]] == E_NAME && float_internal[binding[left[i]]] != 0 {
            float_internal[right[i]] = 1;
        }
        i = i + 1;
    }
}

fn observable_float(n: i64) -> bool {
    if scalar_only || n == 0 {
        return true;
    }
    if len(float_internal) == 0 {
        analyze_float_uses();
    }
    return float_internal[n] == 0;
}

fn float_opcode(op: i64) -> i64 {
    if op == '+' {
        return 0x58;
    }
    if op == '-' {
        return 0x5c;
    }
    if op == '*' {
        return 0x59;
    }
    if op == B_SQRT {
        return 0x51;
    }
    assert(op == '/');
    return 0x5e;
}

// Reserve XMM[dst..7] until the end of this call-free subtree. Index
// checks retain their evaluation order and use only integer scratch.
fn xmm_tree(n: i64, dst: i64) -> bool {
    if dst >= 8 {
        return false;
    }
    let k = tag[n];
    if k == E_BINARY {
        return xmm_tree(left[n], dst) && xmm_tree(right[n], dst + 1);
    }
    if k == E_CALL {
        return (val[n] == B_TO_F64 && tag[left[n]] <= E_NAME) || (
            val[n] == B_SQRT && xmm_tree(left[n], dst)
        );
    }
    return k <= E_NAME || (k == E_INDEX && tag[left[n]] == E_NAME && tag[right[n]] <= E_NAME);
}

fn xmm_op(op: i64, dst: i64, src: i64) {
    append("\xf2\x0f");
    byte(float_opcode(op));
    byte(0xc0 | (dst << 3) | src);
}

fn float_twice(n: i64) -> i64 {
    if val[n] == '*' {
        if tag[left[n]] == E_FLOAT && val[left[n]] == 0x4000000000000000 {
            return right[n];
        }
        if tag[right[n]] == E_FLOAT && val[right[n]] == 0x4000000000000000 {
            return left[n];
        }
    }
    return 0;
}

fn xmm_eval(n: i64, dst: i64) {
    if tag[n] == E_BINARY {
        let twice = float_twice(n);
        if twice != 0 {
            xmm_eval(twice, dst);
            xmm_op('+', dst, dst);
        } else {
            xmm_eval(left[n], dst);
            if tag[left[n]] == E_NAME && refers(right[n], binding[left[n]]) {
                xmm_op(val[n], dst, dst);
            } else {
                xmm_eval(right[n], dst + 1);
                xmm_op(val[n], dst, dst + 1);
            }
        }
    } else if tag[n] == E_CALL {
        if val[n] == B_SQRT {
            xmm_eval(left[n], dst);
            xmm_op(B_SQRT, dst, dst);
        } else {
            atom(left[n], AX);
            append("\x0f\x57");
            byte(0xc0 | (dst * 9));
            append("\xf2\x48\x0f\x2a");
            byte(0xc0 | (dst << 3));
        }
    } else {
        let reg = local_register(n);
        if reg == 0 {
            generate(n);
        }
        float_operand(dst, reg);
    }
}

fn float_pair(n: i64) {
    if !scalar_only && xmm_tree(n, 0) {
        xmm_eval(left[n], 0);
        xmm_eval(right[n], 1);
        return;
    }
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
    if !scalar_only && xmm_tree(n, 0) {
        xmm_eval(n, 0);
    } else {
        float_pair(n);
        xmm_op(val[n], 0, 1);
    }
    if observable_float(n) {
        float_result();
    } else {
        append("\x66\x48\x0f\x7e\xc0");
    }
}

fn float_unary(id: i64) {
    if id == B_TO_F64 {
        append("\x0f\x57\xc0\xf2\x48\x0f\x2a\xc0\x66\x48\x0f\x7e\xc0");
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
