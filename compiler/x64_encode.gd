// RAX holds the first outgoing argument until the call. The remaining
// arguments use their ABI registers, matching amd64_reg in assembly output.
fn x64_reg(r: i64) -> i64 {
    let win = asm_format == ASM_COFF;
    if r == 0 {
        return AX;
    }
    if r == AMD64_ARG0 {
        return if win { CX } else { DI };
    }
    if r == 1 {
        return if win { DX } else { SI };
    }
    if r == 2 {
        return if win { 8 } else { DX };
    }
    if r == 3 {
        return if win { 9 } else { CX };
    }
    if r == 4 {
        return if win { 10 } else { 8 };
    }
    if r == 5 {
        // Win64 only stages four arguments, leaving RCX free as a temporary.
        return if win { CX } else { 9 };
    }
    if r == ASM_LOCAL {
        return BX;
    }
    if r > ASM_LOCAL && r <= ASM_LOCAL + 4 {
        return 11 + r - ASM_LOCAL;
    }
    if win && r == ASM_LOCAL + 5 {
        return DI;
    }
    if win && r == ASM_LOCAL + 6 {
        return SI;
    }
    if r == ASM_ADDR {
        return 11;
    }
    if r == ASM_FP {
        return BP;
    }
    if r == ASM_SP {
        return SP;
    }
    panic("internal error: invalid x86-64 register");
}

fn x64_move(dest: i64, src: i64) {
    mov(x64_reg(dest), x64_reg(src));
}

fn x64_imm(r: i64, value: i64) {
    imm(x64_reg(r), value);
}

fn x64_load(op: str, reg: i64, base: i64, disp: i64) {
    memory(if op == "leaq " { 0x8d } else { 0x8b }, x64_reg(reg), x64_reg(base), disp);
}

fn x64_store(reg: i64, base: i64, disp: i64) {
    store(x64_reg(reg), x64_reg(base), disp);
}

fn x64_patch_address(site: i64, target: i64, r: i64) {
    let rd = x64_reg(r);
    image[site] = 0x48 | ((rd >> 3) << 2);
    image[site + 1] = 0x8d;
    image[site + 2] = 5 | ((rd & 7) << 3);
    // RIP points to the padding NOP immediately after LEA.
    patch32(site + 3, target - site - 7);
    image[site + 7] = 0x90;
}

fn x64_call(f: i64, name: str) {
    x64_move(AMD64_ARG0, 0);
    // The first stacked argument is already at RSP. Only Win64 needs home slots.
    if asm_format == ASM_COFF {
        immediate_op(5, SP, 32);
    }
    if f == 0 {
        machine_call(name);
    } else {
        machine_jump(val[f]);
    }
    if asm_format == ASM_COFF {
        immediate_op(0, SP, 32);
    }
}

fn x64_push(zero: bool) {
    immediate_op(5, SP, 16);
    if zero {
        memory(0xc7, 0, SP, 0);
        emit32(0);
    } else {
        store(AX, SP, 0);
    }
}

var win64_begin: i64 = 0;
var win64_info: buf = buf(0);

// Win64 probes through R11 before committing RSP so every PC in the loop
// has the same unwind state. Darwin moves RSP before touching each page.
fn x64_stack(delta: i64, fixed: bool) {
    if delta == 0 {
        return;
    }
    if delta > 0 {
        immediate_op(0, SP, delta);
        return;
    }
    let size = -delta;
    let win = asm_format == ASM_COFF;
    if size >= 4096 {
        let cursor = if win { 11 } else { SP };
        mov(cursor, SP);
        imm(AX, size >> 12);
        let probe = offset;
        immediate_op(5, cursor, 4096);
        memory(0x85, AX, cursor, 0);
        immediate_op(5, AX, 1);
        byte(0x75);
        byte(probe - offset - 1);
    }
    // Argument evaluation may reserve another block before storing a word.
    let tail = size & 4095;
    if !win {
        if tail != 0 {
            immediate_op(5, SP, tail);
            memory(0x85, AX, SP, 0);
        }
        return;
    }
    if tail != 0 {
        memory(0x85, AX, SP, delta);
    }
    immediate_op(5, SP, size);
    if fixed {
        win64_info[6] = offset - win64_begin;
    }
}

// The allocation follows UWOP_SET_FPREG in reverse prologue order.
// UWOP_ALLOC_LARGE stores either a scaled u16 or an unscaled u32.
fn win64_alloc_slots(size: i64) -> i64 {
    if size == 0 {
        return 0;
    }
    if size <= 128 {
        win64_info[7] = 2 | (((size >> 3) - 1) << 4);
        return 1;
    }
    if size < 0x80000 {
        win64_info[7] = 1;
        win64_info[8] = size >> 3;
        win64_info[9] = size >> 11;
        return 2;
    }
    win64_info[7] = 0x11;
    win64_info[8] = size;
    win64_info[9] = size >> 8;
    win64_info[10] = size >> 16;
    win64_info[11] = size >> 24;
    return 3;
}

fn x64_enter() {
    let size = asm_frame - 16 - 8 * asm_saved;
    if asm_format != ASM_COFF {
        // Darwin chains RBP before saving locals. Argument seven is at RBP+16.
        push(BP);
        mov(BP, SP);
        var i = 0;
        while i < asm_saved {
            push(x64_reg(ASM_LOCAL + i));
            i = i + 1;
        }
        x64_stack(-size, true);
        return;
    }
    win64_begin = offset;
    // Four header bytes, up to eight pushes, three allocation slots and
    // one frame-pointer slot. The code count excludes the final padding.
    win64_info = buf(28);
    let count = 2 + asm_saved + win64_alloc_slots(size);
    win64_info[0] = 1;
    win64_info[2] = count;
    win64_info[3] = BP;
    var i = 0;
    while i <= asm_saved {
        let reg = if i == 0 { BP } else { x64_reg(ASM_LOCAL + i - 1) };
        push(reg);
        let at = 4 + 2 * (count - i - 1);
        win64_info[at] = offset - win64_begin;
        win64_info[at + 1] = reg << 4;
        i = i + 1;
    }
    x64_stack(-size, true);
    mov(BP, SP);
    win64_info[1] = offset - win64_begin;
    win64_info[4] = win64_info[1];
    win64_info[5] = 3;
}

fn x64_leave() {
    // Windows recognizes LEA from the frame register, pops and RET as
    // one epilogue even when expression spills have moved RSP below RBP.
    let win = asm_format == ASM_COFF;
    let base = if win { asm_frame - 16 } else { 0 };
    memory(0x8d, SP, BP, base - 8 * asm_saved);
    var i = asm_saved;
    while i != 0 {
        i = i - 1;
        pop(x64_reg(ASM_LOCAL + i));
    }
    pop(BP);
    byte(0xc3);
    if win {
        pe_unwind(win64_begin, offset, text(win64_info, (4 + 2 * win64_info[2] + 3) & -4));
    }
}

fn x64_index_address(base: i64, index: i64, width: i64) {
    // The shared SIB encoder includes the eight-byte length prefix.
    indexed(0x8d, AX, x64_reg(base), x64_reg(index), width);
}

fn x64_store_element(width: i64) {
    let base = x64_reg(1);
    if width == 1 || width == 4 {
        byte(if width == 1 { 0x88 } else { 0x89 });
        byte(base);
    } else {
        store(AX, base, 0);
    }
}
