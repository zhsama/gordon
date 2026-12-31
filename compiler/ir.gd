// The verifier consumes this tree after binding and type checking, before
// backend optimizations. Literal bytes are mapped one-to-one to U+0000..00FF.
fn quoted(s: str, lo: i64, hi: i64, binary: bool) {
    let digits = "0123456789abcdef";
    byte('"');
    var i = lo;
    while i < hi {
        let ch = s[i];
        if ch == '"' || ch == '\\' {
            byte('\\');
            byte(ch);
        } else if ch < 32 || (binary && ch >= 127) {
            append("\\u00");
            byte(digits[ch >> 4]);
            byte(digits[ch & 15]);
        } else {
            byte(ch);
        }
        i = i + 1;
    }
    byte('"');
}

fn json_name(id: i64) {
    // Identifiers and generated names contain no JSON escapes. Paths
    // and arbitrary literal bytes still pass through quoted.
    byte('"');
    append_spelling(id);
    byte('"');
}

// Write digits directly to the image. Keeping x nonpositive includes INT64_MIN.
fn json_digits(x: i64) {
    let q = x / 10;
    if q != 0 {
        json_digits(q);
    }
    byte('0' - (x - 10 * q));
}

fn json_integer(value: i64) {
    if value < 0 {
        byte('-');
        json_digits(value);
    } else {
        json_digits(-value);
    }
}

fn json_position(n: i64, with_file: bool) {
    let p = location(n);
    if with_file {
        append(",\"file\":");
        let path = arg(p >> 48);
        quoted(path, 0, len(path), false);
    }
    append(",\"line\":");
    json_integer(line_of(p));
    append(",\"column\":");
    json_integer(column_of(p));
}

fn json_operator(op: i64) {
    byte('"');
    if op == T_EQ {
        append("==");
    } else if op == T_NE {
        append("!=");
    } else if op == T_GE {
        append(">=");
    } else if op == T_LE {
        append("<=");
    } else if op == T_SHL {
        append("<<");
    } else if op == T_SHR {
        append(">>");
    } else if op == T_AND {
        append("&&");
    } else if op == T_OR {
        append("||");
    } else {
        byte(op);
    }
    byte('"');
}

fn json_bool(ok: bool) {
    if ok {
        append("true");
    } else {
        append("false");
    }
}

fn json_expr(n: i64) {
    json_value(n, false);
}

fn json_value(n: i64, proof_only: bool) {
    if n == 0 {
        append("null");
        return;
    }
    let k = tag[n];
    let v = val[n];
    let a = left[n];
    append("{\"type\":");
    json_name(ty[n]);
    json_position(n, false);
    if proof_only {
        append(",\"ghost\":true");
    }
    append(",\"kind\":");
    if k == E_INT {
        append("\"int\",\"value\":");
        if ty[n] == U64 && v < 0 {
            let q = uint_quotient(v, 10);
            json_integer(q);
            byte('0' + (v - q * 10));
        } else {
            json_integer(v);
        }
    } else if k == E_FLOAT {
        append("\"float\",\"bits\":");
        json_integer(v);
    } else if k == E_BOOL {
        append("\"bool\",\"value\":");
        json_bool(v != 0);
    } else if k == E_STR {
        append("\"str\",\"value\":");
        let lo = start_at[v];
        quoted(name_bytes(), lo, lo + sizes[v], true);
    } else if k == E_NAME {
        append("\"var\",\"name\":");
        if tag[binding[n]] == S_VAR {
            // Range invariants refer to the private cursor, not the body copy.
            json_name(val[binding[n]]);
        } else {
            json_name(v);
        }
    } else if k == E_UNARY {
        append("\"unary\",\"op\":");
        json_operator(v);
        append(",\"arg\":");
        json_expr(a);
    } else if k == E_BINARY {
        append("\"binary\",\"op\":");
        json_operator(v);
        append(",\"left\":");
        json_expr(a);
        append(",\"right\":");
        json_expr(right[n]);
    } else if k == E_CALL {
        append("\"call\",\"name\":");
        json_name(v);
        append(",\"args\":[");
        var item = a;
        while item != 0 {
            json_expr(item);
            item = link[item];
            if item != 0 {
                byte(',');
            }
        }
        byte(']');
    } else if k == E_INDEX {
        append("\"index\",\"base\":");
        json_expr(a);
        append(",\"index\":");
        json_expr(right[n]);
    } else if k == E_MATCH {
        json_match(n);
    } else if k == E_QUANTIFIER {
        append("\"quantifier\",\"op\":");
        json_name(v);
        append(",\"name\":");
        json_name(val[extra[n]]);
        append(",\"low\":");
        json_expr(a);
        append(",\"high\":");
        json_expr(right[n]);
        if v == K_FOLD_LEFT {
            let accumulator = right[extra[n]];
            append(",\"accumulator\":");
            json_name(val[accumulator]);
            append(",\"seed\":");
            json_expr(left[accumulator]);
        }
        append(",\"body\":");
        json_expr(left[extra[n]]);
    } else {
        append("\"field\",\"base\":");
        json_expr(a);
        append(",\"name\":");
        json_name(v);
    }
    byte('}');
}

fn json_rules(first: i64, k: i64) {
    byte('[');
    var rule = first;
    var comma = false;
    while rule != 0 {
        if tag[rule] == k {
            if comma {
                byte(',');
            }
            json_value(left[rule], val[rule] != 0);
            comma = true;
        }
        rule = link[rule];
    }
    byte(']');
}

fn json_block(first: i64) {
    byte('[');
    var n = first;
    while n != 0 {
        let k = tag[n];
        let a = left[n];
        append("{\"kind\":");
        if k == S_VAR || k == S_LET || k == S_GHOST_LET {
            if k == S_VAR {
                append("\"var\"");
            } else {
                append("\"let\"");
            }
            append(",\"name\":");
            json_name(val[n]);
            append(",\"value\":");
            json_expr(a);
        } else if k == S_GHOST_ASSERT {
            append("\"assert\",\"value\":");
            json_expr(a);
        } else if k == S_SET {
            append("\"assign\",\"target\":");
            json_expr(a);
            append(",\"value\":");
            json_expr(right[n]);
        } else if k == S_IF {
            append("\"if\",\"cond\":");
            json_expr(a);
            append(",\"then\":");
            json_block(right[n]);
            append(",\"else\":");
            json_block(extra[n]);
        } else if k == S_MATCH {
            json_match(n);
        } else if k == S_WHILE {
            append("\"while\",\"cond\":");
            json_expr(a);
            if val[n] != 0 {
                append(",\"range\":true");
            }
            append(",\"invariants\":");
            json_rules(extra[n], S_INVARIANT);
            append(",\"decreases\":");
            json_expr(left[measure_rule(n)]);
            append(",\"body\":");
            json_block(right[n]);
        } else if k == S_ARENA {
            append("\"arena\",\"body\":");
            json_block(a);
        } else if k == S_RETURN {
            append("\"return\",\"value\":");
            json_expr(a);
        } else if k == S_BREAK {
            append("\"break\"");
        } else if k == S_CONTINUE {
            append("\"continue\"");
        } else {
            append("\"expr\",\"value\":");
            json_expr(a);
        }
        if k == S_GHOST_LET || k == S_GHOST_ASSERT {
            append(",\"ghost\":true");
        }
        json_position(n, false);
        byte('}');
        n = link[n];
        if n != 0 {
            byte(',');
        }
    }
    byte(']');
}

fn json_params(first: i64) {
    byte('[');
    var p = first;
    while p != 0 {
        append("{\"name\":");
        json_name(val[p]);
        append(",\"type\":");
        json_name(ty[p]);
        byte('}');
        p = link[p];
        if p != 0 {
            byte(',');
        }
    }
    byte(']');
}

fn json_match(n: i64) {
    append("\"match\",\"value\":");
    json_expr(left[n]);
    append(",\"cases\":");
    json_variants(right[n], tag[n]);
}

fn json_variants(first: i64, kind: i64) {
    byte('[');
    var v = first;
    while v != 0 {
        append("{\"name\":");
        json_name(val[v]);
        json_position(v, false);
        if kind != D_ENUM {
            append(",\"bindings\":");
            json_params(left[v]);
            if kind == E_MATCH {
                append(",\"value\":");
                json_expr(right[v]);
            } else {
                append(",\"body\":");
                json_block(right[v]);
            }
        } else {
            append(",\"payload\":[");
            var p = left[v];
            while p != 0 {
                json_name(ty[p]);
                p = link[p];
                if p != 0 {
                    byte(',');
                }
            }
            byte(']');
        }
        byte('}');
        v = link[v];
        if v != 0 {
            byte(',');
        }
    }
    byte(']');
}

fn json_modifiers(first: i64) {
    if first == 0 {
        return;
    }
    append(",\"modifies\":");
    // Preserve the v1 spelling for existing single-parameter programs.
    if next_effect(first) == 0 {
        json_name(val[left[first]]);
        return;
    }
    byte('[');
    var rule = first;
    while rule != 0 {
        if rule != first {
            byte(',');
        }
        json_name(val[left[rule]]);
        rule = next_effect(rule);
    }
    byte(']');
}

fn json_decls(k: i64) {
    byte('[');
    var n = first_decl;
    var comma = false;
    while n != 0 {
        if (
            tag[n] == k || (k == D_FN && tag[n] == D_EXTERN) || (k == D_GLOBAL && tag[n] == D_CONST)
        ) && (location(n) >> 48) != 0 {
            if comma {
                byte(',');
            }
            comma = true;
            append("{\"name\":");
            json_name(val[n]);
            json_position(n, true);
            if k != D_STRUCT && k != D_ENUM {
                append(",\"type\":");
                json_name(ty[n]);
            }
            if k == D_FN {
                if pure_function(n) {
                    append(",\"pure\":true");
                }
                append(",\"params\":");
                json_params(left[n]);
                append(",\"requires\":");
                json_rules(extra[n], S_REQUIRES);
                append(",\"ensures\":");
                json_rules(extra[n], S_ENSURES);
                json_modifiers(find_rule(n, S_MODIFIES));
                append(",\"decreases\":");
                json_expr(left[measure_rule(n)]);
                if tag[n] == D_EXTERN {
                    append(",\"extern\":\"C\",\"body\":null");
                } else {
                    append(",\"body\":");
                    json_block(right[n]);
                }
            } else if k == D_ENUM {
                append(",\"variants\":");
                json_variants(left[n], D_ENUM);
            } else if k == D_STRUCT {
                append(",\"fields\":");
                json_params(left[n]);
            } else {
                append(",\"mutable\":");
                json_bool(tag[n] == D_GLOBAL);
                append(",\"value\":");
                json_expr(left[n]);
            }
            byte('}');
        }
        n = link[n];
    }
    byte(']');
}

fn json_templates() {
    append(",\"templates\":[");
    var t = templates;
    while t != 0 {
        append("{\"name\":");
        json_name(val[t]);
        json_position(t, true);
        append(",\"kind\":");
        if binding[t] == D_FN {
            append("\"fn\"");
        } else if binding[t] == D_ENUM {
            append("\"enum\"");
        } else {
            append("\"struct\"");
        }
        append(",\"instances\":");
        json_integer(slot[t]);
        append(",\"parameters\":[");
        var p = left[t];
        while p != 0 {
            json_name(val[p]);
            p = link[p];
            if p != 0 {
                byte(',');
            }
        }
        append("]}");
        t = link[t];
        if t != 0 {
            byte(',');
        }
    }
    byte(']');
}

var writing_ir: bool = false;
var ir_bytes: i64 = 0;

// JSON is append-only. Reclaim each immutable snapshot as soon as stdout
// has consumed it, including when a single literal spans many chunks.
fn flush_ir() {
    arena {
        print(text(image, offset));
    }
    ir_bytes = ir_bytes + offset;
    offset = 0;
}

fn dump_ir() {
    writing_ir = true;
    image = buf(65536);
    append("{\"version\":1,\"functions\":");
    json_decls(D_FN);
    append(",\"globals\":");
    json_decls(D_GLOBAL);
    append(",\"structs\":");
    json_decls(D_STRUCT);
    append(",\"enums\":");
    json_decls(D_ENUM);
    if templates != 0 {
        json_templates();
    }
    append("}\n");
    flush_ir();
    writing_ir = false;
    offset = ir_bytes;
}
