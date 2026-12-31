// The host ABI never exposes a recursive function's hidden decreases argument
// or asks callers to allocate the internal, callee-owned argument buffer.
fn wm_wrappers() {
    // Reuse the command template's entry slot without exporting it.
    wm_open(0);
    wm_const(0);
    byte(0x0b);
    wm_finish_body(0);

    var i = 0;
    while i < export_count {
        let f = items[export_names[i]];
        let count = list_size(left[f]);
        let packed = count > WM_MAX_PARAMS;
        wm_open(if packed { 1 } else { count });
        var j = 0;
        while j < count {
            if packed {
                wm_get(0);
                byte(0xa7);
                wm_load(8, 8 + 8 * j);
            } else {
                wm_get(j);
            }
            j = j + 1;
        }
        wm_user(f);
        byte(0x0b);
        i = i + 1;
        wm_finish_body(i);
    }
}

fn wm_export_symbol(symbol: str, index: i64) {
    emit_uleb(len(symbol));
    append(symbol);
    wm_op(0, index);
}

fn wm_library_exports() {
    emit_uleb(4 + export_count);
    append("\x06memory\x02\x00");
    wm_export_symbol("gd_array", wm_handler("array"));
    wm_export_symbol("gd_reset", wm_handler("reset"));
    wm_export_symbol("gd_error", wm_handler("error"));
    var i = 0;
    while i < export_count {
        wm_export_symbol(concat("gordan_", spelling(export_symbols[i])), WL_USER_BASE + i);
        i = i + 1;
    }
}

fn wm_manifest() -> str {
    offset = 0;
    append("{\"version\":1,\"functions\":[");
    var i = 0;
    while i < export_count {
        if i != 0 {
            byte(',');
        }
        let f = items[export_names[i]];
        append("{\"name\":");
        json_name(val[f]);
        append(",\"symbol\":\"gordan_");
        append(spelling(export_symbols[i]));
        append("\",\"parameters\":[");
        var p = left[f];
        while p != 0 {
            append("{\"name\":");
            json_name(val[p]);
            append(",\"type\":");
            json_name(ty[p]);
            append(",\"mutable\":");
            json_bool(modified_parameter(p));
            byte('}');
            p = link[p];
            if p != 0 {
                byte(',');
            }
        }
        append("],\"result\":");
        json_name(ty[f]);
        append(",\"staticRequires\":");
        json_bool(export_static_requires[i] != 0);
        append(",\"packed\":");
        json_bool(list_size(left[f]) > WM_MAX_PARAMS);
        byte('}');
        i = i + 1;
    }
    append("]}\n");
    return text(image, offset);
}
