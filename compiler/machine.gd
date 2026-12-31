// The direct encoders share the register allocator and control-flow traversal
// with assembly output. A symbol's address is always relative to the code
// section, so the same chains work for ELF, PE and Mach-O layouts.
var asm_direct: bool = false;
var machine_label_base: i64 = 0;
var machine_pending: i64 = 0;

// Add this to a code file offset to obtain its image-relative address.
var machine_bias: i64 = 0;

fn read32(at: i64) -> i64 {
    return image[at] | (image[at + 1] << 8) | (image[at + 2] << 16) | (image[at + 3] << 24);
}

fn machine_space() {
    emit32(0);
    if asm_arch == ASM_S390X {
        byte(0);
        byte(0);
        return;
    }
    if asm_arch == ASM_X64 || asm_arch == ASM_X32 {
        byte(0);
        return;
    }
    emit32(0);
    if asm_arch == ASM_A64 {
        // Far AArch64 branches can need ADRP, ADD and BR.
        emit32(0);
    } else if asm_arch == ASM_PPC64 || asm_arch == ASM_A32 {
        emit64(0);
    }
}

fn machine_transfer(at: i64, dest: i64, call: bool) {
    if asm_arch == ASM_X64 || asm_arch == ASM_X32 {
        image[at] = if call { 0xe8 } else { 0xe9 };
        patch32(at + 1, dest - at - 5);
    } else if asm_arch == ASM_RV64 || asm_arch == ASM_RV32 {
        rv_patch_jump(at, dest, call);
    } else if asm_arch == ASM_A32 {
        a32_patch_jump(at, dest, call);
    } else if asm_arch == ASM_LA64 {
        la64_patch_jump(at, dest, call);
    } else if asm_arch == ASM_PPC64 {
        ppc64_patch_jump(at, dest, call);
    } else if asm_arch == ASM_S390X {
        s390x_relative(at, dest, if call { 0xe5 } else { 0xf4 });
    } else {
        a64_patch_jump(at, dest, call);
    }
}

fn machine_address(at: i64, dest: i64, r: i64) {
    if asm_arch == ASM_X64 {
        x64_patch_address(at, dest, r);
    } else if asm_arch == ASM_X32 {
        x32_address(at, dest, r);
    } else if asm_arch == ASM_A32 {
        a32_address(at, dest, r);
    } else if asm_arch == ASM_RV32 {
        rv32_address(at, dest, r);
    } else if asm_arch == ASM_RV64 {
        rv64_patch_address(at, dest, r);
    } else if asm_arch == ASM_LA64 {
        la64_patch_address(at, dest, r);
    } else if asm_arch == ASM_PPC64 {
        ppc64_address(at, dest, ppc64_reg(r));
    } else if asm_arch == ASM_S390X {
        s390x_address(at, dest, r);
    } else {
        a64_patch_address(at, dest, r);
    }
}

// A positive value heads a chain of pending references in the output buffer.
// A negative value records a bound code address. Symbols occupy disjoint
// ranges for functions, strings, global slots, and local branch targets.
fn machine_bind(id: i64, dest: i64) {
    var at = fixups[id];
    if at < 0 {
        panic("internal error: duplicate machine symbol");
    }
    fixups[id] = -dest;
    while at != 0 {
        let prev = read32(at);
        if id < next_name || id >= machine_label_base {
            machine_transfer(at, dest, id < next_name);
        } else {
            machine_address(at, dest, read32(at + 4));
        }
        machine_pending = machine_pending - 1;
        at = prev;
    }
}

fn machine_jump(id: i64) {
    if asm_arch == ASM_A32 && fixups[id] < 0 && a32_reachable(offset, -fixups[id]) {
        emit32(a32_jump_word(offset, -fixups[id], id < next_name));
        return;
    }
    if asm_arch == ASM_PPC64 && fixups[id] < 0 {
        ppc64_jump(-fixups[id], id < next_name);
        return;
    }
    let at = offset;
    machine_space();
    if fixups[id] < 0 {
        machine_transfer(at, -fixups[id], id < next_name);
    } else {
        patch32(at, fixups[id]);
        fixups[id] = at;
        machine_pending = machine_pending + 1;
    }
}

fn machine_worker(n: i64) -> i64 {
    return 2 * next_name + global_count + n;
}

fn machine_ref(r: i64, kind: i64, value: i64) {
    var id = next_name + value;
    if kind == 'g' {
        id = 2 * next_name + slot[value];
    } else if kind == 'f' {
        id = machine_worker(value);
    }
    relative(id);
    emit32(r);
    if asm_arch == ASM_RV32 && r != ASM_ADDR {
        // Clear the high half of a pointer materialized as a language value.
        emit32(0);
    } else if asm_arch == ASM_X32 {
        emit32(0);
        byte(0);
        byte(0);
        byte(0);
    } else if asm_arch == ASM_A32 {
        emit64(0);
        emit32(0);
    }
    machine_pending = machine_pending + 1;
}

fn machine_call(name: str) {
    if asm_arch == ASM_A32 {
        let handler = direct_handler(name, asm_arch);
        if a32_reachable(offset, handler) {
            emit32(a32_jump_word(offset, handler, true));
        } else {
            let site = offset;
            machine_space();
            a32_patch_jump(site, handler, true);
        }
        return;
    }
    if asm_arch == ASM_PPC64 {
        ppc64_runtime(direct_handler(name, asm_arch));
        return;
    }
    let at = offset;
    machine_space();
    if asm_format == ASM_MACHO {
        mac_call(at, name);
    } else if asm_format == ASM_COFF {
        machine_transfer(at, windows_handler(name, asm_arch == ASM_X64) - machine_bias, true);
    } else {
        machine_transfer(at, direct_handler(name, asm_arch), true);
    }
}

fn machine_branch(op: i64, a: i64, b: i64) -> i64 {
    if asm_arch == ASM_X64 {
        return x64_branch(op, a, b);
    }
    if asm_arch == ASM_X32 {
        return x32_branch(op, a, b);
    }
    if asm_arch == ASM_A32 {
        return a32_branch(op, a, b);
    }
    if asm_arch == ASM_RV32 {
        return rv32_branch(op, a, b);
    }
    if asm_arch == ASM_RV64 {
        return rv64_branch(op, a, b);
    }
    if asm_arch == ASM_LA64 {
        return la64_branch(op, a, b);
    }
    if asm_arch == ASM_PPC64 {
        return ppc64_branch(op, a, b);
    }
    if asm_arch == ASM_S390X {
        return s390x_branch(op, a, b);
    }
    return a64_branch(op, a, b);
}

fn machine_resume(site: i64) {
    if asm_arch == ASM_X64 {
        resolve(site, offset);
    } else if asm_arch == ASM_X32 {
        x32_patch_branch(site, offset);
    } else if asm_arch == ASM_A32 {
        a32_patch_branch(site, offset);
    } else if asm_arch == ASM_RV64 || asm_arch == ASM_RV32 {
        rv_patch_branch(site, offset);
    } else if asm_arch == ASM_LA64 {
        la64_patch_branch(site, offset);
    } else if asm_arch == ASM_PPC64 {
        ppc64_patch_branch(site, offset);
    } else if asm_arch == ASM_S390X {
        s390x_patch_branch(site, offset);
    } else {
        a64_patch_branch(site, offset);
    }
}

fn machine_begin() {
    machine_label_base = 2 * next_name + global_count;
    if parallel_workers > 1 {
        // Workers are addressed as data, then called through the platform ABI.
        machine_label_base = machine_label_base + nodes + 1;
    }
    fixups = vec(machine_label_base + 256);
    if asm_format == ASM_MACHO {
        mac_begin();
        return;
    }
    if asm_format == ASM_COFF {
        pe_begin();
        return;
    }
    // The startup code calls two small stubs between the ELF headers and
    // the runtime. Their addresses are part of the runtime's link contract.
    offset = 256;
    if asm_arch == ASM_RV32 {
        append(RT_RV32);
    } else if asm_arch == ASM_RV64 {
        append(RT_RV64);
    } else if asm_arch == ASM_LA64 {
        append(RT_LA64);
    } else if asm_arch == ASM_PPC64 {
        append(RT_PPC64);
    } else if asm_arch == ASM_S390X {
        append(RT_S390X);
    } else if asm_arch == ASM_X32 {
        append(RT_X32);
    } else if asm_arch == ASM_A32 {
        append(RT_A32);
    } else {
        append(RT_A64);
    }
    if parallel_workers <= 1 {
        offset = direct_serial_end(asm_arch);
    }
    while (offset & 3) != 0 {
        byte(0);
    }
    let entry = if asm_narrow() { ELF32_ENTRY } else { ELF_ENTRY };
    machine_transfer(entry, offset, false);
}

fn machine_strings(adjustment: i64) {
    var id = USER_NAME;
    while id < next_name {
        if asm_strings[id] != 0 {
            while (offset & 7) != 0 {
                byte(0);
            }
            machine_bind(next_name + id, offset + adjustment);
            emit_string(id, asm_arch == ASM_S390X);
        }
        id = id + 1;
    }
}

fn machine_globals(base: i64) {
    if base + machine_bias + 8 * global_count >= 0x40000000 {
        panic("native image exceeds the 1 GiB address range");
    }
    var index = 0;
    while index < global_count {
        machine_bind(2 * next_name + index, base + 8 * index);
        index = index + 1;
    }
    if machine_pending != 0 {
        panic("internal error: unresolved machine symbol");
    }
}

fn machine_finish(f: i64, output: str) {
    if asm_format == ASM_MACHO {
        mac_finish();
    } else if asm_format == ASM_COFF {
        pe_finish();
    } else {
        machine_elf();
        dbg_finish(f);
    }
    write_exe(output, text(image, offset));
}

fn machine_elf() {
    machine_strings(0);
    // One layout works on 4 KiB, 16 KiB and 64 KiB page kernels. The
    // zero-fill segment starts on its own page without padding the file.
    let state_base = (offset + 65535) & -65536;
    machine_globals(state_base + GLOBAL_BASE);
    if asm_narrow() {
        elf32_header(state_base);
        return;
    }
    machine_address(244, state_base, 0);
    if asm_arch == ASM_RV64 {
        patch32(252, 0x00008067);
        elf_header(state_base, asm_arch, RT_RV64_ENTRY, 5);
    } else if asm_arch == ASM_LA64 {
        patch32(252, 0x4c000020);  // jirl $zero, $ra, 0
        elf_header(state_base, asm_arch, RT_LA64_ENTRY, 0x43);  // object ABI v1, LP64D
    } else if asm_arch == ASM_PPC64 {
        patch32(252, 0x4e800020);  // blr
        elf_header(state_base, asm_arch, RT_PPC64_ENTRY, 2);  // ELFv2
    } else if asm_arch == ASM_S390X {
        image[252] = 7;
        image[253] = 0xfe;  // br r14
        elf_header(state_base, asm_arch, RT_S390X_ENTRY, 0);
    } else {
        patch32(252, 0xd65f03c0);
        elf_header(state_base, asm_arch, RT_A64_ENTRY, 0);
    }
}
