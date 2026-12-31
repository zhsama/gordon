// DWARF 4, DWARF32 section offsets, and target-width addresses. Debug
// tables are appended after all machine code, fixes and program headers.
var debug_info: bool = false;
var dbg_start: vec32 = vec32(0);
var dbg_stop: vec32 = vec32(0);
var dbg_first: vec32 = vec32(0);
var dbg_file: vec32 = vec32(0);
var dbg_pc: vec32 = vec32(0);
var dbg_node: vec32 = vec32(0);
var dbg_count: i64 = 0;
var dbg_addr: i64 = 0;

fn debug_backend(backend: i64) -> bool {
    return backend == BACKEND_ELF || backend == BACKEND_ARM64_ELF || backend == BACKEND_RISCV64_ELF || backend == BACKEND_LA64_ELF || backend == BACKEND_PPC64_ELF || backend == BACKEND_S390X_ELF || backend == BACKEND_X32_ELF || backend == BACKEND_A32_ELF || backend == BACKEND_RV32_ELF;
}

fn dbg_init(files: vec, count: i64) {
    dbg_start = vec32(next_name);
    dbg_stop = vec32(next_name);
    dbg_first = vec32(next_name + 1);
    dbg_file = vec32(argc());
    dbg_pc = vec32(512);
    dbg_node = vec32(512);
    var i = 0;
    while i < count {
        dbg_file[files[i]] = i + 1;
        i = i + 1;
    }
}

fn dbg_note(n: i64) {
    if !debug_info || (location(n) >> 48) == 0 {
        return;
    }
    // When several statements share a PC, only the final one starts
    // actual instructions. A removed statement has no separate stop.
    if dbg_count != 0 && dbg_pc[dbg_count - 1] == offset {
        dbg_node[dbg_count - 1] = n;
        return;
    }
    if dbg_count == len(dbg_pc) {
        dbg_pc = resize_ids(dbg_pc, dbg_count, dbg_count * 2);
        dbg_node = resize_ids(dbg_node, dbg_count, dbg_count * 2);
    }
    dbg_pc[dbg_count] = offset;
    dbg_node[dbg_count] = n;
    dbg_count = dbg_count + 1;
}

fn dbg_begin(i: i64) {
    if debug_info {
        dbg_start[i] = offset;
        dbg_first[i] = dbg_count;
        dbg_note(worklist[i]);
    }
}

fn dbg_end(i: i64) {
    if debug_info {
        dbg_stop[i] = offset;
        // A completely optimized-away trailing statement has no PC.
        if dbg_count > dbg_first[i] && dbg_pc[dbg_count - 1] == offset {
            dbg_count = dbg_count - 1;
        }
        dbg_first[i + 1] = dbg_count;
    }
}

fn dbg_patch(at: i64, width: i64, value: i64) {
    elf_field(at, width, value, image[5] == 2);
}

fn dbg_field(width: i64, value: i64) {
    if offset + width > len(image) {
        image = grow_to(image, offset + width);
    }
    dbg_patch(offset, width, value);
    offset = offset + width;
}

fn dbg_string(s: str) {
    append(s);
    byte(0);
}

// Record a single contiguous range per function. Each end_sequence
// resets the line machine, so runtime code has no implicit source row.
fn dbg_sequence(i: i64) {
    var row = dbg_first[i];
    let end = dbg_first[i + 1];
    if row == end {
        return;
    }
    var pc = dbg_start[i];
    var file = 1;
    var line = 1;
    var column = 0;
    var prologue = true;
    byte(0);
    byte(dbg_addr + 1);
    byte(2);  // DW_LNE_set_address
    dbg_field(dbg_addr, pc);
    while row < end {
        let n = dbg_node[row];
        let p = location(n);
        let index = dbg_file[p >> 48];
        if file != index {
            file = index;
            byte(4);  // DW_LNS_set_file
            emit_uleb(file);
        }
        if column != column_of(p) {
            column = column_of(p);
            byte(5);  // DW_LNS_set_column
            emit_uleb(column);
        }
        let delta = line_of(p) - line;
        line = line_of(p);
        let advance = dbg_pc[row] - pc;
        pc = dbg_pc[row];
        if prologue && n != worklist[i] {
            byte(10);  // DW_LNS_set_prologue_end
            prologue = false;
        }
        // A special opcode advances both registers and emits a row.
        let opcode = 13 + 14 * advance + delta + 5;
        if delta >= -5 && delta <= 8 && opcode <= 255 {
            byte(opcode);
        } else {
            if advance != 0 {
                byte(2);  // DW_LNS_advance_pc
                emit_uleb(advance);
            }
            if delta != 0 {
                byte(3);  // DW_LNS_advance_line
                emit_sleb(delta);
            }
            byte(1);  // DW_LNS_copy
        }
        row = row + 1;
    }
    byte(2);
    emit_uleb(dbg_stop[i] - pc);
    append("\x00\x01\x01");  // DW_LNE_end_sequence
}

fn dbg_lines() {
    let at = offset;
    dbg_field(4, 0);
    dbg_field(2, 4);
    dbg_field(4, 0);
    byte(1);  // minimum instruction length
    byte(1);  // maximum operations per instruction
    byte(1);  // default_is_stmt
    byte(-5);
    byte(14);
    byte(13);
    append("\x00\x01\x01\x01\x01\x00\x00\x00\x01\x00\x00\x01");
    byte(0);  // paths are stored intact, without a directory index
    var a = 1;
    while a < len(dbg_file) {
        if dbg_file[a] != 0 {
            dbg_string(arg(a));
            append("\x00\x00\x00");
        }
        a = a + 1;
    }
    byte(0);
    dbg_patch(at + 6, 4, offset - at - 10);
    var i = 0;
    while i < work_end {
        dbg_sequence(i);
        i = i + 1;
    }
    dbg_patch(at, 4, offset - at - 4);
}

fn dbg_abbreviations() {
    append("\x01\x11\x01");  // compile_unit, with children
    append("\x25\x08\x13\x05\x03\x08");  // producer, language, name
    append("\x10\x17\x11\x01\x12\x01");  // stmt_list, low_pc, high_pc
    append("\x00\x00");
    append("\x02\x2e\x00");  // subprogram, no children
    append("\x03\x08\x3a\x0f\x3b\x0f\x39\x0f");  // name, file, line, column
    append("\x11\x01\x12\x01\x3f\x19");  // low_pc, high_pc, external
    append("\x00\x00\x00");
}

fn dbg_unit(f: i64) {
    let at = offset;
    dbg_field(4, 0);
    dbg_field(2, 4);
    dbg_field(4, 0);  // abbreviation table offset
    byte(dbg_addr);
    byte(1);
    dbg_string("Gordon 0.1.0");
    dbg_field(2, 0x8f47);  // vendor range, no standard DW_LANG for Gordon
    dbg_string(arg(location(f) >> 48));
    dbg_field(4, 0);  // line program offset
    dbg_field(dbg_addr, dbg_start[0]);
    dbg_field(dbg_addr, dbg_stop[work_end - 1]);
    var i = 0;
    while i < work_end {
        let d = worklist[i];
        let p = location(d);
        if (p >> 48) != 0 {
            byte(2);
            dbg_string(spelling(val[d]));
            emit_uleb(dbg_file[p >> 48]);
            emit_uleb(line_of(p));
            emit_uleb(column_of(p));
            dbg_field(dbg_addr, dbg_start[i]);
            dbg_field(dbg_addr, dbg_stop[i]);
        }
        i = i + 1;
    }
    byte(0);
    dbg_patch(at, 4, offset - at - 4);
}

fn dbg_finish(f: i64) {
    if !debug_info {
        return;
    }
    dbg_addr = if image[4] == 1 { 4 } else { 8 };
    let line = offset;
    dbg_lines();
    let abbrev = offset;
    dbg_abbreviations();
    let info = offset;
    dbg_unit(f);
    dbg_elf(line, abbrev, info);
}
