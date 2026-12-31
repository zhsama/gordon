fn wm_unary(op: i64, t: i64) {
    if t == F64 {
        // f64.neg flips just the sign, even for signaling NaNs.
        append("\xbf\x9a\xbd");
    } else if op == '!' {
        append("\x50\xad");  // i64.eqz, i64.extend_i32_u
    } else {
        wm_const(-1);
        byte(if op == '-' { 0x7e } else { 0x85 });  // i64.mul or i64.xor
    }
}

fn wm_compare(op: i64, t: i64) {
    let floating = t == F64;
    // Each ordered i64 comparison has adjacent signed and unsigned opcodes.
    let unsigned = bit(t == U64);
    if op == T_EQ {
        byte(if floating { 0x61 } else { 0x51 });
    } else if op == T_NE {
        byte(if floating { 0x62 } else { 0x52 });
    } else if op == '<' {
        byte(if floating { 0x63 } else { 0x53 + unsigned });
    } else if op == '>' {
        byte(if floating { 0x64 } else { 0x55 + unsigned });
    } else if op == T_LE {
        byte(if floating { 0x65 } else { 0x57 + unsigned });
    } else if op == T_GE {
        byte(if floating { 0x66 } else { 0x59 + unsigned });
    } else {
        panic("internal error: unknown Wasm comparison");
    }
    byte(0xad);  // i64.extend_i32_u
}

fn wm_division(op: i64, t: i64) {
    let b = wm_scratch(0);
    wm_tee(b);
    append("\x50\x45");  // i64.eqz, i32.eqz
    wm_guard(2);
    if t == U64 {
        wm_get(b);
        byte(if op == '/' { 0x80 } else { 0x82 });  // i64.div_u or i64.rem_u
        return;
    }
    if op == '%' {
        wm_get(b);
        byte(0x81);  // i64.rem_s is defined even for MIN % -1.
        return;
    }
    // i64.div_s traps on MIN / -1. Negation wraps for every dividend.
    let a = wm_scratch(1);
    wm_set(a);
    wm_get(b);
    wm_const(-1);
    append("\x51\x04\x7e");  // i64.eq, if (result i64)
    wm_get(a);
    wm_unary('-', I64);
    byte(0x05);
    wm_get(a);
    wm_get(b);
    byte(0x7f);
    byte(0x0b);
}

fn wm_float_result() {
    // Arithmetic can produce any NaN payload. Select the original bits
    // only when the result compares equal to itself.
    let bits = wm_scratch(0);
    byte(0xbd);
    wm_tee(bits);
    wm_const(0x7ff8000000000000);
    wm_get(bits);
    byte(0xbf);
    wm_get(bits);
    append("\xbf\x61\x1b");  // f64.reinterpret_i64, f64.eq, select
}

fn wm_float_binary(op: i64) {
    let b = wm_scratch(0);
    wm_set(b);
    byte(0xbf);
    wm_get(b);
    byte(0xbf);
    if op == '+' {
        byte(0xa0);
    } else if op == '-' {
        byte(0xa1);
    } else if op == '*' {
        byte(0xa2);
    } else if op == '/' {
        byte(0xa3);
    } else {
        wm_compare(op, F64);
        return;
    }
    wm_float_result();
}

fn wm_binary(op: i64, t: i64) {
    if t == F64 {
        wm_float_binary(op);
    } else if op == '+' {
        byte(0x7c);
    } else if op == '-' {
        byte(0x7d);
    } else if op == '*' {
        byte(0x7e);
    } else if op == '/' || op == '%' {
        wm_division(op, t);
    } else if op == '&' {
        byte(0x83);
    } else if op == '|' {
        byte(0x84);
    } else if op == '^' {
        byte(0x85);
    } else if op == T_SHL || op == T_SHR {
        // Wasm already reduces i64 shift counts modulo 64.
        byte(if op == T_SHL { 0x86 } else { 0x87 + bit(t == U64) });
    } else {
        wm_compare(op, t);
    }
}

fn wm_product_fits(a: i64, b: i64, r: i64, unsigned: bool) {
    // Dividing the wrapped product by b recovers a iff it fits.
    wm_get(b);
    append("\x50\x04\x7f");  // if b == 0 (result i32)
    append("\x41\x01\x05");  // true, else
    if !unsigned {
        // i64.div_s also traps on MIN / -1.
        wm_get(b);
        wm_const(-1);
        append("\x51\x04\x7f");  // if b == -1 (result i32)
        wm_get(a);
        wm_const(0x8000000000000000);
        append("\x52\x05");  // a != MIN, else
    }
    wm_get(r);
    wm_get(b);
    byte(if unsigned { 0x80 } else { 0x7f });
    wm_get(a);
    append("\x51\x0b");  // r / b == a, end
    if !unsigned {
        byte(0x0b);
    }
}

fn wm_checked(id: i64, unsigned: bool) {
    let a = wm_scratch(0);
    let b = wm_scratch(1);
    let r = wm_scratch(2);
    let op = checked_operator(id);
    wm_set(b);
    wm_tee(a);
    wm_get(b);
    wm_binary(op, I64);
    if op == '*' {
        wm_set(r);
        wm_product_fits(a, b, r, unsigned);
    } else {
        wm_tee(r);
        wm_get(a);
        if unsigned {
            byte(if op == '+' { 0x5a } else { 0x58 });  // a+b >= a or a-b <= a
        } else {
            // Without overflow, a+b < a and a-b > a both mean b < 0.
            byte(if op == '+' { 0x53 } else { 0x55 });
            wm_get(b);
            wm_const(0);
            append("\x53\x46");  // i64.lt_s, i32.eq
        }
    }
    if fit_test(id) {
        byte(0xad);
    } else {
        wm_guard(overflow_code(unsigned));
        wm_get(r);
    }
}

fn wm_bit_intrinsic(id: i64) {
    if id == B_COUNT_ONES {
        byte(0x7b);  // i64.popcnt
    } else if id == B_LEADING_ZEROS {
        byte(0x79);  // i64.clz
    } else if id == B_TRAILING_ZEROS {
        byte(0x7a);  // i64.ctz
    } else if rotation(id) {
        byte(if id == B_ROTL { 0x89 } else { 0x8a });  // i64.rotl or i64.rotr
    } else {
        // Swap adjacent groups, starting at byte or bit granularity.
        // Keep the long mask in a local so it is encoded only once per stage.
        let x = wm_scratch(0);
        let mask = wm_scratch(1);
        var width = if id == B_SWAP_BYTES { 8 } else { 1 };
        while width < 32 {
            wm_tee(x);
            wm_const(bit_mask(width));
            wm_tee(mask);
            byte(0x83);  // i64.and
            wm_const(width);
            byte(0x86);  // i64.shl
            wm_get(x);
            wm_const(width);
            byte(0x88);  // i64.shr_u
            wm_get(mask);
            append("\x83\x84");  // i64.and, i64.or
            width = width * 2;
        }
        wm_const(32);
        byte(0x89);  // i64.rotl exchanges the two 32-bit halves.
    }
}

fn wm_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        append("\xb9\xbd");  // f64.convert_i64_s, i64.reinterpret_f64
    } else if id == B_SQRT {
        append("\xbf\x9f");
        wm_float_result();
    } else if id == B_TO_I64 {
        // Ordered bounds reject NaNs and infinities before i64.trunc_f64_s.
        let a = wm_scratch(0);
        wm_tee(a);
        byte(0xbf);
        wm_const(0xc3e0000000000000);
        append("\xbf\x66");  // a >= -2^63
        wm_get(a);
        byte(0xbf);
        wm_const(0x43e0000000000000);
        append("\xbf\x63\x71");  // a < 2^63, i32.and
        wm_guard(4);
        wm_get(a);
        append("\xbf\xb0");
    }
    // f64_bits and f64_from_bits already have the required representation.
}
