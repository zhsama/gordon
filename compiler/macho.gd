// Insert the application before the runtime's position-independent text.
// All runtime pages move together. The zero-fill globals can independently
// push __LINKEDIT forward. Raw offsets and virtual offsets stay identical.
var mac_calls: vec32 = vec32(0);
var mac_call_count: i64 = 0;

fn mac_pad(end: i64) {
    if offset > end {
        panic("internal error: overlapping Mach-O sections");
    }
    while offset < end {
        byte(0);
    }
}

fn mac_begin() {
    mac_calls = vec32(128);
    append(if asm_arch == ASM_X64 { RT_MAC_X64_HEAD } else { RT_MAC_ARM64_HEAD });
    mac_pad(MAC_APP);
}

fn mac_call(site: i64, name: str) {
    // A forward call has at least five bytes, enough to hold its target
    // while the caller's final code and literal sizes are still unknown.
    if mac_call_count == len(mac_calls) {
        mac_calls = resize_ids(mac_calls, mac_call_count, mac_call_count * 2);
    }
    mac_calls[mac_call_count] = site;
    mac_call_count = mac_call_count + 1;
    patch32(site, macos_handler(name, asm_arch == ASM_X64));
}

fn mac_relocate(fields: str, delta: i64) {
    var i = 0;
    while i < len(fields) {
        let pos = read16(fields, i);
        patch32(pos, read32(pos) + delta);
        i = i + 2;
    }
}

fn mac_runtime(slide: i64) {
    mac_pad(read32(MAC_RUNTIME + 48));
    append(if asm_arch == ASM_X64 { RT_MAC_X64_CODE } else { RT_MAC_ARM64_CODE });
    mac_pad(read32(MAC_GOT + 40));
    append(if asm_arch == ASM_X64 { RT_MAC_X64_GOT } else { RT_MAC_ARM64_GOT });
    mac_pad(read32(MAC_DATA + 40));
    append(if asm_arch == ASM_X64 { RT_MAC_X64_DATA } else { RT_MAC_ARM64_DATA });
    mac_pad(read32(MAC_LINKEDIT + 40));
    append(if asm_arch == ASM_X64 { RT_MAC_X64_LINK } else { RT_MAC_ARM64_LINK });
    mac_pad((offset + 15) & -16);

    // The call from main enters a leaf trampoline. A tail branch leaves
    // the Darwin runtime's return address and stack alignment intact.
    machine_transfer(macos_handler("entry", asm_arch == ASM_X64) + slide, MAC_APP, false);
    var i = 0;
    while i < mac_call_count {
        let site = mac_calls[i];
        machine_transfer(site, read32(site) + slide, true);
        i = i + 1;
    }
}

fn mac_symbols(slide: i64) {
    // The runtime generator checks the dyld rebases are precisely this
    // pointer table. Each initial target is a stub helper in __TEXT.
    var at = read32(MAC_LAZY + 48);
    let end = at + read32(MAC_LAZY + 40);
    while at < end {
        patch32(at, read32(at) + slide);
        at = at + 8;
    }
    at = read32(MAC_SYMTAB + 8);
    let limit = at + 16 * read32(MAC_SYMTAB + 12);
    while at < limit {
        // Undefined symbols and __mh_execute_header have a zero low word.
        if read32(at + 8) != 0 {
            patch32(at + 8, read32(at + 8) + slide);
        }
        at = at + 16;
    }

    // The last terminal in the export trie names ___dso_handle. Its
    // variable-length address can grow with the program.
    let saved = offset;
    let terminal = read32(MAC_DYLD + 40) + MAC_EXPORT_SIZE;
    offset = terminal + 2;
    emit_uleb(read32(MAC_DSO + 32));
    image[terminal] = offset - terminal - 1;
    byte(0);
    offset = saved;
}

fn mac_finish() {
    let page = if asm_arch == ASM_X64 { 4096 } else { 16384 };
    patch32(MAC_APP_SECTION + 40, offset - MAC_APP);
    mac_pad((offset + 7) & -8);
    let literals = offset;
    machine_strings(0);
    patch32(MAC_LITERALS + 32, literals);
    patch32(MAC_LITERALS + 40, offset - literals);
    patch32(MAC_LITERALS + 48, literals);

    let room = read32(MAC_RUNTIME + 48);
    let slide = if offset <= room { 0 } else { (offset - room + page - 1) & -page };
    mac_relocate(MAC_SLIDES, slide);
    let globals = read32(MAC_BSS + 32) + read32(MAC_BSS + 40);
    machine_globals(globals);
    patch32(MAC_BSS + 40, read32(MAC_BSS + 40) + 8 * global_count);
    patch32(MAC_DATA + 32, read32(MAC_DATA + 32) + 8 * global_count);
    let link = (globals + 8 * global_count + page - 1) & -page;
    mac_relocate(MAC_LINKS, link - read32(MAC_LINKEDIT + 40));
    mac_runtime(slide);
    mac_symbols(slide);

    let size = macho_signature_size(offset);
    let bytes = offset + size - link;
    patch32(MAC_SIGN + 8, offset);
    patch32(MAC_SIGN + 12, size);
    patch32(MAC_LINKEDIT + 32, (bytes + page - 1) & -page);
    patch32(MAC_LINKEDIT + 48, bytes);
    macho_uuid(MAC_UUID);
    macho_sign(read32(MAC_TEXT + 48));
}
