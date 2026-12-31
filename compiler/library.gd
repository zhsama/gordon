// Both foreign interfaces take array arguments by value and commit the
// modified copies only on success. No result can outlive its owning arena.
var export_count: i64 = 0;
var export_names: vec32 = vec32(0);
var export_symbols: vec32 = vec32(0);
var export_static_requires: buf = buf(0);
var export_header: str = "";

fn add_export(name: str) {
    if export_count == 0 {
        export_names = vec32(argc());
        export_symbols = vec32(argc());
    }
    let symbol = buf(len(name));
    var i = 0;
    var used = 0;
    var first = true;
    while i < len(name) {
        let x = name[i];
        if !first && x == ':' && i + 1 < len(name) && name[i + 1] == ':' {
            symbol[used] = '_';
            first = true;
            i = i + 1;
        } else {
            if char_kind[x] < LETTER || (first && char_kind[x] != LETTER) {
                fail(0, concat("invalid export name: ", name));
            }
            symbol[used] = x;
            first = false;
        }
        used = used + 1;
        i = i + 1;
    }
    if first {
        fail(0, "expected a function name to export");
    }
    export_names[export_count] = intern(name, 0, len(name), 0);
    export_symbols[export_count] = intern(text(symbol, used), 0, used, 0);
    export_count = export_count + 1;
}

fn check_exports() {
    if global_count != 0 {
        fail(0, "library exports exclude mutable globals");
    }
    let seen = buf(next_name);
    export_static_requires = buf(export_count);
    var i = 0;
    while i < export_count {
        let id = export_names[i];
        let f = items[id];
        if tag[f] != D_FN || (location(f) >> 48) == 0 {
            named_error(0, "missing export function: ", id);
        }
        let name = export_symbols[i];
        if seen[name] != 0 {
            named_error(f, "duplicate export symbol: gordan_", name);
        }
        seen[name] = 1;
        // Proof-only assumptions are unlinked before code generation.
        var clause = extra[f];
        while clause != 0 {
            if tag[clause] == S_REQUIRES && val[clause] != 0 {
                export_static_requires[i] = 1;
            }
            clause = link[clause];
        }
        if ty[f] != VOID && !word_type(ty[f]) && ty[f] != BOOL && ty[f] != F64 {
            bad(f, "library functions must return i64, u64, bool, f64 or void");
        }
        var p = left[f];
        while p != 0 {
            if ty[p] >= USER_NAME {
                bad(p, "library parameters must be scalars, strings or arrays");
            }
            p = link[p];
        }
        i = i + 1;
    }
}

fn host_operation(id: i64) -> bool {
    return (id >= B_PRINT && id <= B_EXIT) || (id >= B_ARGC && id <= B_EXE) || id == B_SAME_FILE || id == B_MONOTONIC;
}

fn c_public_type(t: i64) {
    if t == I64 || t == VEC {
        append("int64_t");
    } else if t == U64 {
        append("uint64_t");
    } else if t == F64 || t == VECF {
        append("double");
    } else if t == VEC32 {
        append("uint32_t");
    } else if t == STR {
        append("char");
    } else {
        append("uint8_t");
    }
}

fn c_public_signature(f: i64, symbol: i64) {
    append("const char *gordan_");
    append(spelling(symbol));
    byte('(');
    var p = left[f];
    while p != 0 {
        let name = spelling(val[p]);
        let span = array_type(ty[p]) || ty[p] == STR;
        if span && !modified_parameter(p) {
            append("const ");
        }
        c_public_type(ty[p]);
        byte(' ');
        if span {
            byte('*');
        }
        append("x_");
        append(name);
        if span {
            append(", size_t n_");
            append(name);
        }
        p = link[p];
        if p != 0 || ty[f] != VOID {
            append(", ");
        }
    }
    if ty[f] != VOID {
        c_public_type(ty[f]);
        append(" *out");
    } else if left[f] == 0 {
        append("void");
    }
    byte(')');
}

fn c_copy_span(p: i64, back: bool) {
    let name = spelling(val[p]);
    let width = element_size(ty[p]);
    if !back {
        append("if (n_");
        append(name);
        append(" && !x_");
        append(name);
        append(") g_fail(\"missing input pointer\");\nG ");
        c_temp(p);
        append(" = g_array(n_");
        append(name);
        append(", ");
        json_integer(width);
        append(");\n");
    }
    append("if (n_");
    append(name);
    append(") memcpy(");
    if back {
        append("x_");
        append(name);
        append(", ");
    }
    append("g_data(");
    c_temp(p);
    byte(')');
    if !back {
        append(", x_");
        append(name);
    }
    append(", n_");
    append(name);
    append(" * ");
    json_integer(width);
    append(");\n");
}

fn c_wrapper(f: i64) {
    append(" {\nif (setjmp(g_escape)) {\ng_reset((GMark){0});\nreturn g_caught();\n}\n");
    if ty[f] != VOID {
        append("if (!out) return \"missing result pointer\";\n");
    }
    var p = left[f];
    while p != 0 {
        let t = ty[p];
        if array_type(t) || t == STR {
            c_copy_span(p, false);
        } else {
            append("G ");
            c_temp(p);
            if t == F64 {
                append(" = gbits(x_");
            } else {
                append(" = (G)(x_");
            }
            append(spelling(val[p]));
            if t == BOOL {
                append(" != 0");
            }
            append(");\n");
        }
        p = link[p];
    }
    if ty[f] != VOID {
        append("G value = ");
    }
    c_call_user(f, left[f]);
    append(";\n");
    // Commit in parameter order after success so later overlapping spans win.
    p = left[f];
    while p != 0 {
        if modified_parameter(p) {
            c_copy_span(p, true);
        }
        p = link[p];
    }
    if ty[f] == I64 {
        append("*out = gi(value);\n");
    } else if ty[f] == U64 {
        append("*out = value;\n");
    } else if ty[f] == F64 {
        append("*out = gf(value);\n");
    } else if ty[f] == BOOL {
        append("*out = (uint8_t)value;\n");
    }
    append("g_reset((GMark){0});\nreturn NULL;\n}\n");
}

fn c_public_functions(header: bool) {
    if header {
        append("#pragma once\n#include <stdint.h>\n#include <stddef.h>\n");
        append("#ifdef __cplusplus\nextern \"C\" {\n#endif\n");
        append(
            "/* NULL on success. On error, outputs remain unchanged. Do not free the message. */\n"
        );
    }
    var i = 0;
    while i < export_count {
        let f = items[export_names[i]];
        if !header {
            append("G_EXPORT ");
        } else if export_static_requires[i] != 0 {
            append("/* Caller must establish the ghost preconditions of ");
            append(spelling(val[f]));
            append(". They are unchecked at runtime. */\n");
        }
        c_public_signature(f, export_symbols[i]);
        if header {
            append(";\n");
        } else {
            c_wrapper(f);
        }
        i = i + 1;
    }
    if header {
        append("#ifdef __cplusplus\n}\n#endif\n");
    }
}
