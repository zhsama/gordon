// Keep the same file offsets as the linked runtime under any load bias.
// The 52-byte ELF header and three 32-byte program headers precede both stubs.
const ELF32_ENTRY: i64 = 160;
const ELF32_STATE: i64 = 192;

fn elf32_load(at: i64, flags: i64, addr: i64, file_size: i64, memory_size: i64) {
    patch32(at, 1);
    patch32(at + 8, addr);
    patch32(at + 12, addr);
    patch32(at + 16, file_size);
    patch32(at + 20, memory_size);
    patch32(at + 24, flags);
    patch32(at + 28, 65536);
}

fn elf32_header(state_base: i64) {
    patch32(0, 0x464c457f);
    patch32(4, 0x010101);
    patch32(16, ((asm_arch & 65535) << 16) | 3);
    patch32(20, 1);
    if asm_arch == ASM_A32 {
        patch32(24, RT_A32_ENTRY);
        patch32(36, 0x05000400);  // EABI 5, hard-float
        a32_pc(ELF32_STATE, state_base, 0);
        patch32(ELF32_STATE + 12, 0xe12fff1e);  // bx lr
    } else if asm_arch == ASM_RV32 {
        patch32(24, RT_RV32_ENTRY);
        patch32(36, 5);  // RV32GC, ILP32D
        rv_patch_pair(ELF32_STATE, state_base, RV_A0, RV_ADDI, RV_A0);
        patch32(ELF32_STATE + 8, 0x00008067);
    } else {
        patch32(24, RT_X32_ENTRY);
        x32_pc(ELF32_STATE, state_base);
        image[ELF32_STATE + 11] = 0xc3;
    }
    patch32(28, 52);
    patch32(40, (32 << 16) | 52);
    patch32(44, 3);
    elf32_load(52, 5, 0, offset, offset);
    elf32_load(84, 6, state_base, 0, GLOBAL_BASE + global_count * 8);
    patch32(116, 0x6474e551);  // PT_GNU_STACK
    patch32(140, 6);
    patch32(144, 4096);
}

// An i386 call to the next instruction pushes its address. The delta is
// computed in image coordinates and wraps at 32 bits after relocation.
fn x32_pc(at: i64, dest: i64) {
    image[at] = 0xe8;
    patch32(at + 1, 0);
    image[at + 5] = 0x58;  // pop eax
    image[at + 6] = 5;  // add eax,imm32
    patch32(at + 7, dest - at - 5);
}

fn x32_address(at: i64, dest: i64, r: i64) {
    x32_pc(at, dest);
    patch32(at + 11, 0xc06e0f66 | (x32_reg(r) << 27));  // movd xmmN,eax
}

// MOVW and MOVT split a 16-bit immediate between bits 19:16 and 11:0.
// ADD reads the PC two instructions ahead, hence the 16-byte PC bias.
fn a32_pc(at: i64, dest: i64, rd: i64) {
    let delta = dest - at - 16;
    let reg = rd << 12;
    patch32(at, 0xe3000000 | reg | ((delta & 0xf000) << 4) | (delta & 0xfff));
    patch32(at + 4, 0xe3400000 | reg | ((delta >> 12) & 0xf0000) | ((delta >> 16) & 0xfff));
    patch32(at + 8, 0xe08f0000 | reg | rd);
}

fn a32_address(at: i64, dest: i64, r: i64) {
    a32_pc(at, dest, 12);
    patch32(at + 12, 0xe3a0e000);  // mov lr,#0
    patch32(at + 16, 0xec4ecb10 | a32_reg(r));  // vmov dN,r12,lr
}

fn a32_reachable(at: i64, dest: i64) -> bool {
    let delta = dest - at - 8;
    return delta >= -33554432 && delta < 33554432;
}

fn a32_jump_word(at: i64, dest: i64, call: bool) -> i64 {
    let op = if call { 0xeb000000 } else { 0xea000000 };
    return op | (((dest - at - 8) >> 2) & 0xffffff);
}

fn a32_patch_jump(at: i64, dest: i64, call: bool) {
    if !call && a32_reachable(at, dest) {
        patch32(at, a32_jump_word(at, dest, false));
        return;
    }
    // Keep LR at the end of the reservation for both near and far calls.
    if a32_reachable(at + 12, dest) {
        patch32(at, 0xe320f000);
        patch32(at + 4, 0xe320f000);
        patch32(at + 8, 0xe320f000);
        patch32(at + 12, a32_jump_word(at + 12, dest, call));
    } else {
        a32_pc(at, dest, 12);
        patch32(at + 12, if call { 0xe12fff3c } else { 0xe12fff1c });  // blx / bx r12
    }
}
