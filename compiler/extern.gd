// C code borrows sequence storage until the call returns. A pair always
// carries a pointer and a signed 64-bit element count, even on ILP32.
fn reserved_c_symbol(name: str) -> bool {
    let size = len(name);
    let first = name[0];
    if first == '_' || name == "main" || (size >= 2 && first == 'g' && name[1] == '_') || (
        size >= 3 && first == 'g' && name[1] == 'd' && name[2] == '_'
    ) {
        return true;
    }
    // LLVM's module namespace includes the generated functions, globals and strings.
    if size > 1 && (first == 'p' || first == 's' || first == 'v') {
        var end = 1;
        while end < size && char_kind[name[end]] == DIGIT {
            end = end + 1;
        }
        if end == size {
            return true;
        }
    }
    let reserved = "auto break case char const continue default do double else enum extern float for goto if inline int long register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while int64_t uint64_t uint32_t uint8_t ";
    var i = 0;
    var start = 0;
    while i < len(reserved) {
        if reserved[i] == ' ' {
            if i - start == size && slice(reserved, start, i) == name {
                return true;
            }
            start = i + 1;
        }
        i = i + 1;
    }
    return false;
}

fn check_extern(f: i64) {
    if reserved_c_symbol(spelling(val[f])) {
        named_error(f, "reserved C symbol: ", val[f]);
    }
    if !word_type(ty[f]) && ty[f] != F64 && ty[f] != VOID {
        bad(f, "extern fn must return i64, u64, f64 or void");
    }
    var p = left[f];
    while p != 0 {
        let t = ty[p];
        if !word_type(t) && t != F64 && t != STR && !array_type(t) {
            bad(p, "extern fn parameters must be i64, u64, f64, str, buf, vec, vec32 or vecf");
        }
        p = link[p];
    }
}

fn c_extern_type(t: i64) {
    if t == STR {
        append("const ");
    }
    c_public_type(t);
    if t >= STR {
        append(" *");
    }
}

fn c_extern_signature(f: i64, header: bool) {
    append("extern ");
    if ty[f] == VOID {
        append("void");
    } else {
        c_public_type(ty[f]);
    }
    byte(' ');
    let name = spelling(val[f]);
    if header {
        append(name);
    } else {
        append("g_callee_");
        json_integer(f);
    }
    byte('(');
    var p = left[f];
    if p == 0 {
        append("void");
    }
    while p != 0 {
        if p != left[f] {
            append(", ");
        }
        c_extern_type(ty[p]);
        if header {
            append(" x_");
            append(spelling(val[p]));
        }
        if ty[p] >= STR {
            append(", int64_t");
            if header {
                append(" n_");
                append(spelling(val[p]));
            }
        }
        p = link[p];
    }
    byte(')');
    if !header {
        // Keep names from system headers and generated local variables out of
        // the call expression. Mach-O adds one leading underscore to C names.
        append(" __asm__(\n#ifdef __APPLE__\n\"_\"\n#endif\n\"");
        append(name);
        append("\");\n");
        // Optimizers can otherwise replace a user-supplied symbol such as
        // fabs with the libc operation, even under a different C identifier.
        append("static __typeof__(g_callee_");
        json_integer(f);
        append(") * const volatile g_import_");
        json_integer(f);
        append(" = g_callee_");
        json_integer(f);
    }
    append(";\n");
}

fn emit_extern_header(output: str) {
    offset = 0;
    append("#include <stdint.h>\n#ifdef __cplusplus\nextern \"C\" {\n#endif\n");
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_EXTERN {
            c_extern_signature(d, true);
        }
        d = link[d];
    }
    append("#ifdef __cplusplus\n}\n#endif\n");
    write_file(output, text(image, offset));
}

fn c_extern_call(n: i64) {
    if export_count != 0 {
        named_error(n, "C library cannot call extern fn: ", val[n]);
    }
    // c_eval has already materialized each argument once, in source order.
    addresses[val[n]] = 1;
    if ty[n] == F64 {
        append("gbits(");
    } else if ty[n] == I64 {
        append("(G)");
    }
    append("g_import_");
    json_integer(binding[n]);
    byte('(');
    var a = left[n];
    while a != 0 {
        if a != left[n] {
            byte(',');
        }
        let t = ty[a];
        if t == I64 {
            c_operand(a, "gi");
        } else if t == U64 {
            c_temp(a);
        } else if t == F64 {
            c_operand(a, "gf");
        } else {
            byte('(');
            c_extern_type(t);
            append(")g_data(");
            c_temp(a);
            append("),(int64_t)g_len(");
            c_temp(a);
            byte(')');
        }
        a = link[a];
    }
    byte(')');
    if ty[n] == F64 {
        byte(')');
    }
}
