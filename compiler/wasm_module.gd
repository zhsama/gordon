// Splice user bodies into the freestanding runtime without reindexing it.
// The template's own gd_entry body is replaced. All other user functions
// are appended in discovery order, even if their call graph has cycles.
var wm_bodies: buf = buf(0);
var wm_starts: vec32 = vec32(0);
var wm_locals: vec32 = vec32(0);
var wm_types: vec32 = vec32(0);
var wm_type_count: i64 = 0;
var wm_signatures: buf = buf(0);

fn wm_chunk(command: str, library: str) -> str {
    return if export_count == 0 { command } else { library };
}

fn wm_finish_body(index: i64) {
    if wm_depth != 0 || arena_top != 0 {
        panic("internal error: unbalanced Wasm control stack");
    }
    wm_starts[index + 1] = offset;
    wm_locals[index] = wm_next - wm_params;
    let params = wm_params;
    wm_signatures[index] = params;
    if index != 0 && wm_types[params] == 0 {
        wm_types[params] = 1;
        wm_type_count = wm_type_count + 1;
    }
}

fn wm_generate(f: i64) {
    addresses = vec(next_name);
    worklist = vec32(next_name);
    wm_strings = vec32(next_name);
    wm_order = vec32(next_name);
    wm_cells = vec32(nodes + 1);
    wm_marks = vec32(nodes + 1);
    let capacity = next_name + export_count + 1;
    wm_starts = vec32(capacity + 1);
    wm_locals = vec32(capacity);
    wm_signatures = buf(capacity);
    wm_types = vec32(WM_MAX_PARAMS + 1);
    wm_static = if export_count == 0 { WM_STATIC } else { WL_STATIC };
    wm_end_data = wm_static + 8 * global_count;
    offset = 0;
    if export_count == 0 {
        wm_user_base = WM_USER_BASE;
        wm_entry(f);
        wm_finish_body(0);
    } else {
        wm_user_base = WL_USER_BASE + export_count;
        wm_wrappers();
    }
    var i = 0;
    while i < work_end {
        wm_function(worklist[i]);
        i = i + 1;
        wm_finish_body(export_count + i);
    }
    wm_bodies = image;
    image = buf(offset + 16384);
    offset = 0;
}

// Wasm permits zero-padded LEB128 up to the integer's full encoding width.
// Reserving the five bytes of a u32 avoids moving an entire code section.
fn wm_section(id: i64) -> i64 {
    byte(id);
    let start = offset;
    emit32(0);
    byte(0);
    return start;
}

fn wm_close(start: i64) {
    var size = offset - start - 5;
    var i = 0;
    while i < 4 {
        image[start + i] = size | 128;
        size = size >> 7;
        i = i + 1;
    }
    image[start + 4] = size;
}

fn wm_copy_section(id: i64, data: str) {
    if len(data) != 0 {
        wm_op(id, len(data));
        append(data);
    }
}

fn wm_declarations() {
    let types = wm_section(1);
    var index = if export_count == 0 { WM_TYPE_COUNT } else { WL_TYPE_COUNT };
    emit_uleb(index + wm_type_count);
    append(wm_chunk(WM_TYPES, WL_TYPES));
    var params = 0;
    while params < len(wm_types) {
        if wm_types[params] != 0 {
            wm_types[params] = index;
            index = index + 1;
            wm_op(0x60, params);
            var k = 0;
            while k < params {
                byte(0x7e);
                k = k + 1;
            }
            append("\x01\x7e");
        }
        params = params + 1;
    }
    wm_close(types);
    wm_copy_section(2, wm_chunk(WM_IMPORTS, WL_IMPORTS));
    let functions = wm_section(3);
    emit_uleb(wm_function_count());
    append(wm_chunk(WM_FUNCTIONS, WL_FUNCTIONS));
    var i = 1;
    while i <= export_count + work_end {
        emit_uleb(wm_types[wm_signatures[i]]);
        i = i + 1;
    }
    wm_close(functions);
}

fn wm_function_count() -> i64 {
    let runtime = if export_count == 0 { WM_FUNCTION_COUNT } else { WL_FUNCTION_COUNT };
    return runtime + export_count + work_end;
}

fn wm_layout() {
    wm_copy_section(4, wm_chunk(WM_TABLE, WL_TABLE));
    let memory = wm_section(5);
    append("\x01\x00");
    emit_uleb((wm_end_data + 65535) >> 16);
    wm_close(memory);
    wm_copy_section(6, wm_chunk(WM_GLOBALS, WL_GLOBALS));
    let exports = wm_section(7);
    if export_count == 0 {
        append("\x02\x06memory\x02\x00\x06_start\x00");
        emit_uleb(WM_START);
    } else {
        wm_library_exports();
    }
    wm_close(exports);
    wm_copy_section(9, wm_chunk(WM_ELEMENTS, WL_ELEMENTS));
}

fn wm_body(index: i64) {
    let count = wm_locals[index];
    var size = 3;
    var c = count;
    while c >= 128 {
        size = size + 1;
        c = c >> 7;
    }
    let begin = wm_starts[index];
    let end = wm_starts[index + 1];
    emit_uleb(size + end - begin);
    wm_op(1, count);
    byte(0x7e);
    while offset + end - begin > len(image) {
        image = expand(image);
    }
    let out = image;
    let start = offset;
    var i = 0;
    while i < end - begin {
        out[start + i] = wm_bodies[begin + i];
        i = i + 1;
    }
    offset = start + i;
}

fn wm_code() {
    let code = wm_section(10);
    emit_uleb(wm_function_count());
    append(wm_chunk(WM_CODE_BEFORE, WL_CODE_BEFORE));
    wm_body(0);
    append(wm_chunk(WM_CODE_AFTER, WL_CODE_AFTER));
    var i = 1;
    while i <= export_count + work_end {
        wm_body(i);
        i = i + 1;
    }
    wm_close(code);
}

fn wm_data() {
    let data = wm_section(11);
    let segments = if export_count == 0 { WM_DATA_COUNT } else { WL_DATA_COUNT };
    emit_uleb(segments + bit(wm_literals != 0));
    append(wm_chunk(WM_SEGMENTS, WL_SEGMENTS));
    if wm_literals != 0 {
        let base = wm_static + 8 * global_count;
        byte(0);
        wm_pointer(base);
        byte(0x0b);
        emit_uleb(wm_end_data - base);
        var i = 0;
        while i < wm_literals {
            let id = wm_order[i];
            emit_string(id, false);
            var j = sizes[id];
            while (j & 7) != 0 {
                byte(0);
                j = j + 1;
            }
            i = i + 1;
        }
    }
    wm_close(data);
}

fn emit_wasm(f: i64, output: str) {
    wm_generate(f);
    let manifest = if export_count == 0 { "" } else { wm_manifest() };
    offset = 0;
    append("\x00asm\x01\x00\x00\x00");
    wm_declarations();
    wm_layout();
    wm_code();
    wm_data();
    if export_count != 0 {
        // Keep the ABI description attached to the exact executable module.
        let section = wm_section(0);
        let name = "gordon.interface";
        emit_uleb(len(name));
        append(name);
        append(manifest);
        wm_close(section);
    }
    write_file(output, text(image, offset));
    if export_count != 0 {
        write_file(export_header, manifest);
    }
}
