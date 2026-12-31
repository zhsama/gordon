// Both Windows targets use PE32+. The linked runtime owns the startup
// code, system imports and base relocations. Generated functions refer to
// code and data exclusively through image-relative displacements.
var pe_optional: i64 = 0;
var pe_section_table: i64 = 0;
var pe_sections: i64 = 0;
var pe_first: i64 = 0;
var pe_through: i64 = 0;
var pe_entries: vec32 = vec32(0);
var pe_words: i64 = 0;
var pe_records: buf = buf(0);
var pe_bytes: i64 = 0;

fn pe_lookup(rva: i64, size: i64) -> i64 {
    var header = pe_section_table;
    while header < pe_section_table + 40 * pe_sections {
        let delta = rva - read32(header + 12);
        if delta >= 0 && delta + size <= read32(header + 16) {
            return header;
        }
        header = header + 40;
    }
    panic("internal error: missing Windows runtime section");
}

fn pe_file(rva: i64, size: i64) -> i64 {
    let header = pe_lookup(rva, size);
    return read32(header + 20) + rva - read32(header + 12);
}

fn pe_begin() {
    append(if asm_arch == ASM_X64 { RT_WIN_X64 } else { RT_WIN_ARM64 });
    let signature = read32(60);
    pe_optional = signature + 24;
    pe_section_table = pe_optional + 240;
    pe_sections = read32(signature + 4) >> 16;
    if pe_section_table + 40 * (pe_sections + 4) > read32(pe_optional + 60) || read32(
        pe_optional + 32
    ) != 4096 || read32(pe_optional + 36) != 512 || (offset & 511) != 0 {
        panic("internal error: incompatible Windows runtime layout");
    }
    pe_first = offset;
    pe_through = offset;
    pe_entries = vec32(128);
    pe_records = buf(1024);
    let start = read32(pe_optional + 56);
    machine_bias = start - offset;
    let entry = windows_handler("entry", asm_arch == ASM_X64);
    let delta = start - entry;
    // The runtime makes an ordinary call to gd_entry. Keep its return
    // address live by tail-branching to the program's initialization code.
    if asm_arch == ASM_X64 {
        patch32(pe_file(entry, 5) + 1, delta - 5);
    } else {
        patch32(pe_file(entry, 4), 0x14000000 | (delta >> 2));
    }
}

// A sorted record covers every instruction once. Windows ARM64 can split
// a single large function into contiguous fragments, each with its own
// unwind codes. Defer binding the record RVAs until code size is known.
fn pe_unwind(begin: i64, end: i64, record: str) {
    if begin != pe_through || end <= begin || len(record) == 0 || (len(record) & 3) != 0 {
        panic("internal error: invalid Windows unwind range");
    }
    if pe_words == len(pe_entries) {
        pe_entries = resize_ids(pe_entries, pe_words, pe_words * 2);
    }
    pe_entries[pe_words] = begin;
    pe_entries[pe_words + 1] = pe_bytes;
    pe_words = pe_words + 2;
    pe_through = end;
    while pe_bytes + len(record) > len(pe_records) {
        pe_records = expand(pe_records);
    }
    var i = 0;
    while i < len(record) {
        pe_records[pe_bytes + i] = record[i];
        i = i + 1;
    }
    pe_bytes = pe_bytes + i;
}

fn pe_name(header: i64, name: str) {
    var i = 0;
    while i < len(name) {
        image[header + i] = name[i];
        i = i + 1;
    }
}

fn pe_section(name: str, raw: i64, size: i64, flags: i64) {
    let header = pe_section_table + pe_sections * 40;
    pe_name(header, name);
    let rva = read32(pe_optional + 56);
    let rounded = (size + 511) & -512;
    patch32(header + 8, size);
    patch32(header + 12, rva);
    var total = pe_optional + 12;
    if raw != 0 {
        patch32(header + 16, rounded);
        patch32(header + 20, raw);
        while (offset & 511) != 0 {
            byte(0);
        }
        total = if (flags & 32) != 0 { pe_optional + 4 } else { pe_optional + 8 };
    }
    patch32(header + 36, flags);
    patch32(total, read32(total) + rounded);
    patch32(pe_optional + 56, (rva + size + 4095) & -4096);
    pe_sections = pe_sections + 1;
    image[pe_optional - 18] = pe_sections;
}

fn pe_exceptions(data: i64, bias: i64) {
    while (offset & 3) != 0 {
        byte(0);
    }
    let xdata = offset + bias;
    append(text(pe_records, pe_bytes));
    pe_section(".grdata", data, offset - data, 0x40000040);
    let table = offset;
    let table_rva = read32(pe_optional + 56);
    let directory = pe_optional + 112 + 3 * 8;
    let count = read32(directory + 4);
    // The loader uses the directory. Some tools locate .pdata by name,
    // so keep that name only on the complete, sorted function table.
    let original = pe_file(read32(directory), count);
    pe_name(pe_lookup(read32(directory), count), ".rtfunc");
    var i = 0;
    while i < count {
        byte(image[original + i]);
        i = i + 1;
    }
    i = 0;
    while i < pe_words {
        emit32(pe_entries[i] + machine_bias);
        if asm_arch == ASM_X64 {
            let end = if i + 2 == pe_words { pe_through } else { pe_entries[i + 2] };
            emit32(end + machine_bias);
        }
        emit32(xdata + pe_entries[i + 1]);
        i = i + 2;
    }
    patch32(directory, table_rva);
    patch32(directory + 4, offset - table);
    pe_section(".pdata", table, offset - table, 0x40000040);
}

fn pe_finish() {
    if pe_through != offset {
        panic("internal error: missing Windows unwind information");
    }
    pe_section(".gtext", pe_first, offset - pe_first, 0x60000020);
    let data = offset;
    // RVAs advance by whole pages, while the file uses 512-byte alignment.
    let bias = read32(pe_optional + 56) - data;
    machine_strings(bias - machine_bias);
    pe_exceptions(data, bias);
    machine_globals(read32(pe_optional + 56) - machine_bias);
    if global_count != 0 {
        pe_section(".gbss", 0, global_count * 8, 0xc0000080);
    }
}
