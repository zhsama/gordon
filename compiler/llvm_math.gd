fn ll_math_decls() {
    append("declare { i64, i1 } @llvm.sadd.with.overflow.i64(i64, i64)\n");
    append("declare { i64, i1 } @llvm.ssub.with.overflow.i64(i64, i64)\n");
    append("declare { i64, i1 } @llvm.smul.with.overflow.i64(i64, i64)\n");
    if uses_uint {
        append("declare { i64, i1 } @llvm.uadd.with.overflow.i64(i64, i64)\n");
        append("declare { i64, i1 } @llvm.usub.with.overflow.i64(i64, i64)\n");
        append("declare { i64, i1 } @llvm.umul.with.overflow.i64(i64, i64)\n");
    }
    if uses_bits {
        append("declare i64 @llvm.ctpop.i64(i64)\n");
        append("declare i64 @llvm.ctlz.i64(i64, i1 immarg)\n");
        append("declare i64 @llvm.cttz.i64(i64, i1 immarg)\n");
        append("declare i64 @llvm.bswap.i64(i64)\n");
        append("declare i64 @llvm.bitreverse.i64(i64)\n");
        append("declare i64 @llvm.fshl.i64(i64, i64, i64)\n");
        append("declare i64 @llvm.fshr.i64(i64, i64, i64)\n");
    }
    append("declare double @llvm.sqrt.f64(double)\n");
}

fn ll_operand(prefix: str, a: i64, suffix: str) -> i64 {
    let r = ll_out(prefix);
    ll_ref(a);
    append(suffix);
    byte('\n');
    return r;
}

fn ll_select_const(cond: i64, value: i64, fallback: i64) -> i64 {
    let r = ll_out("select i1 ");
    ll_ref(cond);
    append(", i64 ");
    json_integer(value);
    append(", i64 ");
    ll_ref(fallback);
    byte('\n');
    return r;
}

fn ll_unary(op: i64, t: i64, a: i64) -> i64 {
    if t == F64 {
        // Negation preserves even signaling NaN payloads.
        return ll_operand("xor i64 ", a, ", -9223372036854775808");
    }
    if op == '-' {
        return ll_operand("sub i64 0, ", a, "");
    }
    if op == '!' {
        return ll_operand("xor i64 ", a, ", 1");
    }
    return ll_operand("xor i64 ", a, ", -1");
}

fn ll_division(op: i64, t: i64, a: i64, b: i64) -> i64 {
    ll_guard(ll_operand("icmp ne i64 ", b, ", 0"), 2);
    if t == U64 {
        return ll_pair(if op == '/' { "udiv i64 " } else { "urem i64 " }, a, b);
    }
    // Both sdiv and srem are undefined for MIN / -1. Dividing MIN by
    // +1 instead gives the required wrapping quotient and zero remainder.
    let minimum = ll_operand("icmp eq i64 ", a, ", -9223372036854775808");
    let negative_one = ll_operand("icmp eq i64 ", b, ", -1");
    let divisor = ll_select_const(ll_pair("and i1 ", minimum, negative_one), 1, b);
    if op == '/' {
        return ll_pair("sdiv i64 ", a, divisor);
    }
    return ll_pair("srem i64 ", a, divisor);
}

fn ll_float_result(x: i64, n: i64) -> i64 {
    if !observable_float(n) {
        return ll_operand("bitcast double ", x, " to i64");
    }
    // Canonicalize only arithmetic results. Raw bit conversions are identities.
    let nan = ll_pair("fcmp uno double ", x, x);
    let bits = ll_operand("bitcast double ", x, " to i64");
    return ll_select_const(nan, 0x7ff8000000000000, bits);
}

fn ll_float_binary(op: i64, a: i64, b: i64, n: i64) -> i64 {
    let x = ll_operand("bitcast i64 ", a, " to double");
    let y = ll_operand("bitcast i64 ", b, " to double");
    if op == '+' {
        return ll_float_result(ll_pair("fadd double ", x, y), n);
    }
    if op == '-' {
        return ll_float_result(ll_pair("fsub double ", x, y), n);
    }
    if op == '*' {
        return ll_float_result(ll_pair("fmul double ", x, y), n);
    }
    if op == '/' {
        return ll_float_result(ll_pair("fdiv double ", x, y), n);
    }
    if op == T_EQ {
        return ll_pair("fcmp oeq double ", x, y);
    }
    if op == T_NE {
        return ll_pair("fcmp une double ", x, y);
    }
    if op == '<' {
        return ll_pair("fcmp olt double ", x, y);
    }
    if op == '>' {
        return ll_pair("fcmp ogt double ", x, y);
    }
    if op == T_LE {
        return ll_pair("fcmp ole double ", x, y);
    }
    return ll_pair("fcmp oge double ", x, y);
}

// Comparisons produce i1. Widen only when a language word is needed.
fn ll_binary(op: i64, t: i64, a: i64, b: i64) -> i64 {
    if t == F64 {
        return ll_float_binary(op, a, b, 0);
    }
    if op == '+' {
        return ll_pair("add i64 ", a, b);
    }
    if op == '-' {
        return ll_pair("sub i64 ", a, b);
    }
    if op == '*' {
        return ll_pair("mul i64 ", a, b);
    }
    if op == '/' || op == '%' {
        return ll_division(op, t, a, b);
    }
    if op == '&' {
        return ll_pair("and i64 ", a, b);
    }
    if op == '|' {
        return ll_pair("or i64 ", a, b);
    }
    if op == '^' {
        return ll_pair("xor i64 ", a, b);
    }
    if op == T_SHL || op == T_SHR {
        let count = ll_operand("and i64 ", b, ", 63");
        if op == T_SHL {
            return ll_pair("shl i64 ", a, count);
        }
        return ll_pair(if t == U64 { "lshr i64 " } else { "ashr i64 " }, a, count);
    }
    if op == T_EQ {
        return ll_pair("icmp eq i64 ", a, b);
    }
    if op == T_NE {
        return ll_pair("icmp ne i64 ", a, b);
    }
    if op == '<' {
        return ll_pair(if t == U64 { "icmp ult i64 " } else { "icmp slt i64 " }, a, b);
    }
    if op == '>' {
        return ll_pair(if t == U64 { "icmp ugt i64 " } else { "icmp sgt i64 " }, a, b);
    }
    if op == T_LE {
        return ll_pair(if t == U64 { "icmp ule i64 " } else { "icmp sle i64 " }, a, b);
    }
    return ll_pair(if t == U64 { "icmp uge i64 " } else { "icmp sge i64 " }, a, b);
}

fn ll_checked(id: i64, unsigned: bool, a: i64, b: i64) -> i64 {
    let op = checked_operator(id);
    let pair = ll_out("call { i64, i1 } @llvm.");
    byte(if unsigned { 'u' } else { 's' });
    if op == '+' {
        append("add");
    } else if op == '-' {
        append("sub");
    } else {
        append("mul");
    }
    append(".with.overflow.i64(i64 ");
    ll_ref(a);
    append(", i64 ");
    ll_ref(b);
    append(")\n");
    let overflow = ll_operand("extractvalue { i64, i1 } ", pair, ", 1");
    let ok = ll_operand("xor i1 ", overflow, ", true");
    if fit_test(id) {
        return ll_widen(ok);
    }
    ll_guard(ok, overflow_code(unsigned));
    return ll_operand("extractvalue { i64, i1 } ", pair, ", 0");
}

fn ll_bit_intrinsic(id: i64, a: i64, b: i64) -> i64 {
    if id == B_COUNT_ONES {
        return ll_operand("call i64 @llvm.ctpop.i64(i64 ", a, ")");
    }
    // With is_zero_poison=false both counts return 64 for zero.
    if id == B_LEADING_ZEROS {
        return ll_operand("call i64 @llvm.ctlz.i64(i64 ", a, ", i1 false)");
    }
    if id == B_TRAILING_ZEROS {
        return ll_operand("call i64 @llvm.cttz.i64(i64 ", a, ", i1 false)");
    }
    if id == B_SWAP_BYTES {
        return ll_operand("call i64 @llvm.bswap.i64(i64 ", a, ")");
    }
    if id == B_REVERSE_BITS {
        return ll_operand("call i64 @llvm.bitreverse.i64(i64 ", a, ")");
    }
    // A funnel shift of two copies of the same word rotates modulo 64.
    let r = ll_out(
        if id == B_ROTL { "call i64 @llvm.fshl.i64(" } else { "call i64 @llvm.fshr.i64(" }
    );
    ll_arg(a);
    append(", ");
    ll_arg(a);
    append(", ");
    ll_arg(b);
    append(")\n");
    return r;
}

fn ll_float_intrinsic(id: i64, a: i64, n: i64) -> i64 {
    if id == B_F64_BITS || id == B_F64_FROM_BITS {
        return a;
    }
    if id == B_TO_F64 {
        let y = ll_operand("sitofp i64 ", a, " to double");
        return ll_operand("bitcast double ", y, " to i64");
    }
    let x = ll_operand("bitcast i64 ", a, " to double");
    if id == B_SQRT {
        return ll_float_result(ll_operand("call double @llvm.sqrt.f64(double ", x, ")"), n);
    }
    // Ordered bounds reject NaNs and infinities before fptosi can produce poison.
    let lo = ll_operand("fcmp oge double ", x, ", 0xC3E0000000000000");
    let hi = ll_operand("fcmp olt double ", x, ", 0x43E0000000000000");
    ll_guard(ll_pair("and i1 ", lo, hi), 4);
    return ll_operand("fptosi double ", x, " to i64");
}
