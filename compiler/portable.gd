// Emit C11 for a target C toolchain. Reuse the native frontend, contract
// decisions, escape analysis and reachable function order.
var c_referenced: buf = buf(0);

fn c_bit_helpers() {
    if c_referenced[B_COUNT_ONES] != 0 {
        append("static inline G g_count_ones(G x) { return (G)__builtin_popcountll(x); }\n");
    }
    // GCC and Clang leave clz and ctz undefined at zero.
    if c_referenced[B_LEADING_ZEROS] != 0 {
        append("static inline G g_leading_zeros(G x) { return x ? (G)__builtin_clzll(x) : 64; }\n");
    }
    if c_referenced[B_TRAILING_ZEROS] != 0 {
        append("static inline G g_trailing_zeros(G x) { return x ? (G)__builtin_ctzll(x) : 64; }\n");
    }
    if c_referenced[B_SWAP_BYTES] != 0 {
        append("static inline G g_swap_bytes(G x) { return __builtin_bswap64(x); }\n");
    }
    if c_referenced[B_REVERSE_BITS] != 0 {
        // Reverse each byte before swapping the bytes.
        append("static inline G g_reverse_bits(G x) {\n");
        var width = 1;
        while width < 8 {
            append("    x = ((x & ");
            c_bits(bit_mask(width));
            append(") << ");
            json_integer(width);
            append(") | ((x >> ");
            json_integer(width);
            append(") & ");
            c_bits(bit_mask(width));
            append(");\n");
            width = width * 2;
        }
        append("    return __builtin_bswap64(x);\n}\n");
    }
    // Mask both shift counts so even a multiple of 64 never shifts by 64.
    if c_referenced[B_ROTL] != 0 {
        append("static inline G g_rotl(G x, G k) { return (x << (k & 63)) | (x >> (-k & 63)); }\n");
    }
    if c_referenced[B_ROTR] != 0 {
        append("static inline G g_rotr(G x, G k) { return (x >> (k & 63)) | (x << (-k & 63)); }\n");
    }
}

fn c_part(owner: i64, p: i64, part: i64) {
    if p == part {
        c_id('v', owner);
    } else {
        append("g_fields(");
        c_id('v', owner);
        append(")[");
        json_integer(slot[part]);
        byte(']');
    }
}

fn c_distinct(group: vec32, count: i64, limit: i64) {
    append("{ const G refs[] = {\n");
    var i = 0;
    while i < count {
        let p = group[2 * i + 1];
        c_part(p, p, group[2 * i + 2]);
        append(",\n");
        i = i + 1;
    }
    append("};\nfor (G i = 0; i < ");
    json_integer(limit);
    append("; ++i) for (G j = i + 1; j < ");
    json_integer(count);
    append("; ++j) if (refs[i] == refs[j]) g_fail(\"precondition failed\");\n}\n");
}

fn c_effect(effect: i64) {
    let p = binding[left[effect]];
    // The record copy itself lives on the C stack. Only the direct array
    // fields need independent storage across the body and postconditions.
    var part = p;
    if ty[p] >= USER_NAME {
        part = left[items[ty[p]]];
        append("G ");
        c_id('s', effect);
        byte('[');
        json_integer(list_size(part));
        append("];\nG ");
        c_id('v', effect);
        append("=(G)(uintptr_t)");
        c_id('s', effect);
        append(";\n");
    } else {
        append("G ");
    }
    while part != 0 {
        c_part(effect, p, part);
        byte('=');
        if array_type(ty[part]) {
            append("g_snapshot(");
            c_part(p, p, part);
            byte(',');
            json_integer(element_size(ty[part]));
            byte(')');
        } else {
            c_part(p, p, part);
        }
        append(";\n");
        if p == part {
            return;
        }
        part = link[part];
    }
}

fn c_drop(effect: i64) {
    let p = binding[left[effect]];
    var part = first_part(p);
    while part != 0 {
        append("g_drop(");
        c_part(effect, p, part);
        append(");\n");
        part = next_part(p, part);
    }
}

fn c_signature(f: i64) {
    append("static G ");
    c_id('p', f);
    byte('(');
    var p = left[f];
    while p != 0 {
        if p != left[f] {
            byte(',');
        }
        append("G ");
        c_id('v', p);
        p = link[p];
    }
    if measure_rule(f) != 0 {
        if left[f] != 0 {
            byte(',');
        }
        append("G g_limit");
    } else if left[f] == 0 {
        append("void");
    }
    byte(')');
}

fn c_function(f: i64) {
    current_fn = f;
    c_signature(f);
    append(" {\nG ");
    c_id('v', f);
    append("=0;\n");
    let effect = find_rule(f, S_MODIFIES);
    let measure = measure_rule(f);
    let mark = plan_scopes(f);
    c_tail = effect == 0 && find_rule(f, S_ENSURES) == 0;
    c_rewind_tail = mark != 0 && borrows_tail_inputs(f);
    if mark != 0 {
        c_mark(f);
    }
    append("g_again: ;\n");
    c_check(extra[f], S_REQUIRES, "precondition failed");
    if effect != 0 {
        enter_effects(f, effect, BACKEND_C);
    }
    if measure != 0 {
        c_eval(left[measure]);
        append("G g_measure=");
        c_temp(left[measure]);
        append(
            ";\nif (gi(g_measure)<0 || g_measure>=g_limit) g_fail(\"function decreases check failed\");\n"
        );
    }
    append("{\n");
    c_block(right[f], 0);
    append("}\ng_return: ;\n");
    c_check(extra[f], S_ENSURES, "postcondition failed");
    if effect != 0 {
        leave_effects(effect, BACKEND_C);
    }
    if mark != 0 {
        c_reset(f);
    }
    append("return ");
    c_id('v', f);
    append(";\n}\n");
    current_fn = 0;
}

fn c_string_object(id: i64) {
    let size = sizes[id];
    append("static const struct { G n; unsigned char s[");
    json_integer(size + 1);
    append("]; } ");
    c_id('s', id);
    append("={");
    json_integer(size);
    append(",\"");
    let start = start_at[id];
    var i = 0;
    while i < size {
        if i != 0 && (i & 127) == 0 {
            append("\"\n\"");
        }
        let x = bytes[start + i];
        // A fixed three-digit escape cannot consume a following hex digit.
        if x < 32 || x > 126 || x == '"' || x == '\\' || x == '?' {
            byte('\\');
            byte('0' + (x >> 6));
            byte('0' + ((x >> 3) & 7));
            byte('0' + (x & 7));
        } else {
            byte(x);
        }
        i = i + 1;
    }
    append("\"};\n");
}

fn c_entry(f: i64) {
    append("static G g_entry(void) {\n");
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL {
            c_eval(left[d]);
            c_id('v', d);
            byte('=');
            c_temp(left[d]);
            append(";\n");
        }
        d = link[d];
    }
    append("return ");
    c_call_user(f, 0);
    append(";\n}\n");
}

fn emit_portable(f: i64, output: str) {
    addresses = vec(next_name);
    worklist = vec32(next_name);
    c_referenced = buf(next_name);
    offset = 0;
    if export_count != 0 {
        c_public_functions(false);
    } else {
        c_entry(f);
    }
    var i = 0;
    while i < work_end {
        c_function(worklist[i]);
        i = i + 1;
    }
    c_workers(false);
    // The first traversal identifies actual string uses, helpers and call edges.
    // Emit only the declarations needed by those bodies.
    let code = text(image, offset);
    var size = len(code) + len(RT_PORTABLE_CORE) + len(RT_PORTABLE_IO) + 4096 + 48 * work_end;
    if parallel_loops != 0 {
        size = size + len(RT_PARALLEL_C) + 64 * parallel_loops;
    }
    image = buf(size);
    offset = 0;
    if export_count != 0 {
        append(RT_LIBRARY);
        byte('\n');
    } else if parallel_loops != 0 {
        append("/* gordan-parallel-v1 */\n");
    }
    append(RT_PORTABLE_CORE);
    if export_count == 0 {
        byte('\n');
        append(RT_PORTABLE_IO);
        if parallel_loops != 0 {
            append("\n#define GORDAN_PARALLEL_STATIC 1\n");
            append(RT_PARALLEL_C);
        }
    }
    byte('\n');
    c_bit_helpers();
    i = USER_NAME;
    while i < next_name {
        if c_referenced[i] != 0 {
            c_string_object(i);
        }
        i = i + 1;
    }
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_EXTERN && addresses[val[d]] != 0 {
            c_extern_signature(d, false);
        } else if tag[d] == D_GLOBAL {
            append("static G ");
            c_id('v', d);
            append(";\n");
        }
        d = link[d];
    }
    i = 0;
    while i < work_end {
        c_signature(worklist[i]);
        append(";\n");
        i = i + 1;
    }
    c_workers(true);
    append(code);
    write_file(output, text(image, offset));
    if export_count != 0 {
        offset = 0;
        c_public_functions(true);
        write_file(export_header, text(image, offset));
    }
}
