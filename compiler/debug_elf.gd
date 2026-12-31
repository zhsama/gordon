// Section indices referenced by st_shndx, sh_link and e_shstrndx.
const DSECT_TEXT: i64 = 1;
const DSECT_STRTAB: i64 = 7;
const DSECT_SHSTRTAB: i64 = 8;

fn dbg_elf_read(at: i64, width: i64) -> i64 {
    var value = 0;
    var i = 0;
    while i < width {
        let index = if image[5] == 2 { i } else { width - 1 - i };
        value = (value << 8) | image[at + index];
        i = i + 1;
    }
    return value;
}

fn dbg_elf_name(base: i64, name: str) -> i64 {
    let index = offset - base;
    dbg_string(name);
    return index;
}

fn dbg_elf_symbols(word: i64) -> i64 {
    // Reserve the null symbol and all function entries before .strtab.
    // This keeps st_name relative to the actual bytes written for each name.
    let stride = 8 + 2 * word;
    let symbols = offset;
    let strings = symbols + (work_end + 1) * stride;
    while offset < strings {
        byte(0);
    }
    byte(0);
    var i = 0;
    while i < work_end {
        let entry = symbols + (i + 1) * stride;
        let name = dbg_elf_name(strings, spelling(val[worklist[i]]));
        dbg_patch(entry, 4, name);
        // ELF32 puts the binding and section index after st_value and st_size.
        let attr = entry + if word == 4 { 12 } else { 4 };
        image[attr] = 0x12;  // ELF_ST_INFO(STB_GLOBAL, STT_FUNC)
        dbg_patch(attr + 2, 2, DSECT_TEXT);
        dbg_patch(entry + word, word, dbg_start[i]);
        dbg_patch(entry + 2 * word, word, dbg_stop[i] - dbg_start[i]);
        i = i + 1;
    }
    return strings;
}

fn dbg_elf_section(name: i64, kind: i64, flags: i64, start: i64, size: i64, align: i64) {
    let word = if image[4] == 1 { 4 } else { 8 };
    let symbols = kind == 2;
    dbg_field(4, name);
    dbg_field(4, kind);
    dbg_field(word, flags);
    // The RX load starts at address and offset zero. The RW load is pure
    // SHT_NOBITS at a distinct address with file offset zero.
    dbg_field(word, if (flags & 2) != 0 { start } else { 0 });
    dbg_field(word, if kind == 8 { 0 } else { start });
    dbg_field(word, size);
    dbg_field(4, if symbols { DSECT_STRTAB } else { 0 });
    dbg_field(4, bit(symbols));  // Only the null symbol precedes the globals.
    dbg_field(word, align);
    dbg_field(word, if symbols { 8 + 2 * word } else { 0 });
}

fn dbg_elf(line: i64, abbrev: i64, info: i64) {
    let small = image[4] == 1;
    let word = if small { 4 } else { 8 };
    let end = offset;
    while offset % word != 0 {
        byte(0);
    }
    let symbols = offset;
    let strings = dbg_elf_symbols(word);
    let names = offset;
    byte(0);
    let code_name = dbg_elf_name(names, ".text");
    let bss_name = dbg_elf_name(names, ".bss");
    let line_name = dbg_elf_name(names, ".debug_line");
    let abbrev_name = dbg_elf_name(names, ".debug_abbrev");
    let info_name = dbg_elf_name(names, ".debug_info");
    let symtab_name = dbg_elf_name(names, ".symtab");
    let strtab_name = dbg_elf_name(names, ".strtab");
    let shstrtab_name = dbg_elf_name(names, ".shstrtab");
    let name_size = offset - names;
    while offset % word != 0 {
        byte(0);
    }

    // Preserve every loaded byte after the program headers, including the
    // entry stubs, linked runtime and literals, when objcopy rebuilds the ELF.
    let phoff = if small { 52 } else { 64 };
    let phsize = if small { 32 } else { 56 };
    let code = phoff + 3 * phsize;
    let state = dbg_elf_read(phoff + phsize + 2 * word, word);
    let state_size = dbg_elf_read(phoff + phsize + 5 * word, word);
    let sections = offset;
    dbg_elf_section(0, 0, 0, 0, 0, 0);
    dbg_elf_section(code_name, 1, 6, code, line - code, word);
    dbg_elf_section(bss_name, 8, 3, state, state_size, 8);
    dbg_elf_section(line_name, 1, 0, line, abbrev - line, 1);
    dbg_elf_section(abbrev_name, 1, 0, abbrev, info - abbrev, 1);
    dbg_elf_section(info_name, 1, 0, info, end - info, 1);
    dbg_elf_section(symtab_name, 2, 0, symbols, strings - symbols, word);
    dbg_elf_section(strtab_name, 3, 0, strings, names - strings, 1);
    dbg_elf_section(shstrtab_name, 3, 0, names, name_size, 1);

    let fields = if small { 46 } else { 58 };
    dbg_patch(if small { 32 } else { 40 }, word, sections);
    dbg_patch(fields, 2, if small { 40 } else { 64 });
    dbg_patch(fields + 2, 2, DSECT_SHSTRTAB + 1);
    dbg_patch(fields + 4, 2, DSECT_SHSTRTAB);
}
