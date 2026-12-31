var uses_uint: bool = false;
var needs_uint_io: bool = false;
var uint_quotient_entry: i64 = 0;
var uint_remainder_entry: i64 = 0;
var uint_text_entry: i64 = 0;
var uint_read_entry: i64 = 0;
var uint_print_entry: i64 = 0;

fn word_type(t: i64) -> bool {
    return t == I64 || t == U64;
}

fn load_uint_helpers(narrow: bool) {
    if narrow {
        parse_file(0, RT_UINT_MATH);
        uint_quotient_entry = private_name("$uint_quotient");
        uint_remainder_entry = private_name("$uint_remainder");
    }
    if needs_uint_io || uses_print {
        parse_file(0, RT_UINT_IO);
        uint_text_entry = private_name("$uint_text");
        uint_read_entry = private_name("$uint_read_impl");
        uint_print_entry = private_name("$uint_print_impl");
    }
}

fn number_print_entry(t: i64) -> i64 {
    return if t == U64 { uint_print_entry } else { float_print_entry };
}

fn number_io(id: i64) -> bool {
    return id == B_STR_FLOAT || id == B_PARSE_FLOAT || id == B_STR_UINT || id == B_PARSE_UINT;
}

fn number_io_entry(id: i64) -> i64 {
    if id == B_STR_FLOAT {
        return float_text_entry;
    }
    if id == B_PARSE_FLOAT {
        return float_read_entry;
    }
    if id == B_STR_UINT {
        return uint_text_entry;
    }
    return if id == B_PARSE_UINT { uint_read_entry } else { 0 };
}

fn unsigned_operator(op: i64) -> i64 {
    if op == '/' {
        return ASM_UDIV;
    }
    if op == '%' {
        return ASM_UREM;
    }
    if op == T_SHR {
        return ASM_LSR;
    }
    if op == '<' {
        return ASM_ULT;
    }
    if op == T_GE {
        return ASM_UGE;
    }
    if op == '>' {
        return ASM_UGT;
    }
    return if op == T_LE { ASM_ULE } else { op };
}

fn unsigned_value(op: i64, x: i64, y: i64) -> i64 {
    if op == '/' {
        return uint_quotient(x, y);
    }
    if op == '%' {
        return uint_remainder(x, y);
    }
    if op == T_SHR {
        let shift = y & 63;
        if shift == 0 {
            return x;
        }
        return ((x >> 1) & 0x7fffffffffffffff) >> (shift - 1);
    }
    if op == '<' || op == '>' || op == T_LE || op == T_GE {
        return binary_value(op, x ^ 0x8000000000000000, y ^ 0x8000000000000000);
    }
    return binary_value(op, x, y);
}
