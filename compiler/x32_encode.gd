// Only the low quadword of each XMM register holds a Gordan value.
// Addresses use its low dword, including pointers above 0x7fffffff.
fn x32_reg(r: i64) -> i64 {
    if r >= 0 && r < 6 {
        return r;
    }
    if r == ASM_TMP {
        return 6;
    }
    if r == ASM_ADDR {
        return 7;
    }
    panic("internal error: invalid i686 XMM register");
}

fn x32_get(r: i64, lo: i64, hi: i64) {
    if r == ASM_ZERO {
        imm(lo, 0);
        imm(hi, 0);
        return;
    }
    let src = x32_reg(r);
    sse_pair(0x7e, src, lo);  // movd
    sse_pair(0x70, 6, src);  // pshufd
    byte(0x55);
    sse_pair(0x7e, 6, hi);
}

fn x32_put(r: i64, lo: i64, hi: i64) {
    if r == ASM_TMP {
        // No second scratch XMM is available. LEA preserves arithmetic flags.
        push(hi);
        push(lo);
        x32_mem(true, r, ASM_SP, 0);
        append("\x8d\x64\x24\x08");
        return;
    }
    let dest = x32_reg(r);
    sse_pair(0x6e, dest, lo);  // movd
    sse_pair(0x6e, 6, hi);
    sse_pair(0x62, dest, 6);  // punpckldq
}

fn x32_imm(r: i64, value: i64) {
    let rd = x32_reg(r);
    if value == 0 {
        sse_pair(0xef, rd, rd);  // pxor
    } else if value == -1 {
        sse_pair(0x76, rd, rd);  // pcmpeqd
    } else {
        // Keep both immediates unsigned so imm never emits a REX prefix.
        imm(AX, value & 0xffffffff);
        if (value >> 32) == 0 {
            sse_pair(0x6e, rd, AX);
        } else {
            imm(DX, (value >> 32) & 0xffffffff);
            x32_put(r, AX, DX);
        }
    }
}

fn x32_move(dest: i64, src: i64) {
    if dest == src {
        return;
    }
    if src == ASM_ZERO {
        x32_imm(dest, 0);
    } else if src == ASM_SP || src == ASM_FP {
        sse_pair(0x6e, x32_reg(dest), if src == ASM_SP { SP } else { BP });
    } else {
        sse_pair(0x6f, x32_reg(dest), x32_reg(src));  // movdqa
    }
}

fn x32_enc_address(reg: i64, base: i64, disp: i64) {
    var mode = 0;
    if disp != 0 || base == BP {
        mode = if fits8(disp) { 0x40 } else { 0x80 };
    }
    byte(mode | (reg << 3) | base);
    if base == SP {
        byte(0x24);
    }
    if mode == 0x40 {
        byte(disp);
    } else if mode == 0x80 {
        emit32(disp);
    }
}

fn x32_offset(dest: i64, base: i64, disp: i64) {
    if disp == 0 {
        x32_move(dest, base);
    } else if base == ASM_ZERO {
        x32_imm(dest, disp);
    } else if base == ASM_FP || base == ASM_SP {
        byte(0x8d);  // lea
        x32_enc_address(AX, if base == ASM_SP { SP } else { BP }, disp);
        sse_pair(0x6e, x32_reg(dest), AX);
    } else {
        // Quantifier cursors must carry across the dword boundary.
        x32_move(if dest == ASM_TMP { ASM_ADDR } else { dest }, base);
        x32_imm(ASM_TMP, disp);
        sse_pair(0xd4, x32_reg(dest), if dest == ASM_TMP { 7 } else { 6 });  // paddq
    }
}

fn x32_mem(load: bool, reg: i64, base: i64, disp: i64) {
    var rb = AX;
    if base == ASM_SP {
        rb = SP;
    } else if base == ASM_FP {
        rb = BP;
    } else if base == ASM_ZERO {
        imm(AX, 0);
    } else {
        sse_pair(0x7e, x32_reg(base), AX);
    }
    var r = reg;
    if !load && reg == ASM_ZERO {
        r = ASM_TMP;
        x32_imm(r, 0);
    }
    append(if load { "\xf3\x0f\x7e" } else { "\x66\x0f\xd6" });  // movq
    x32_enc_address(x32_reg(r), rb, disp);
}

fn x32_stack(delta: i64) {
    if delta == 0 {
        return;
    }
    let size = if delta < 0 { -delta } else { delta };
    byte(if fits8(size) { 0x83 } else { 0x81 });
    byte(if delta < 0 { 0xec } else { 0xc4 });
    if fits8(size) {
        byte(size);
    } else {
        emit32(size);
    }
}

fn x32_enter() {
    // The return address and three saves leave ESP aligned to 16 bytes.
    push(BP);
    append("\x89\xe5");  // mov ebp,esp
    push(SI);
    push(DI);
    x32_stack(-asm_frame);
}

fn x32_leave() {
    x32_get(0, AX, DX);
    append("\x8d\x65\xf8");  // lea esp,[ebp-8]
    pop(DI);
    pop(SI);
    pop(BP);
    byte(0xc3);
}

fn x32_push(zero: bool) {
    x32_stack(-16);
    x32_mem(false, if zero { ASM_ZERO } else { 0 }, ASM_SP, 0);
}

fn x32_pop(r: i64) {
    x32_mem(true, r, ASM_SP, 0);
    x32_stack(16);
}

fn x32_index_address(width: i64) {
    let scale = element_shift(width);
    sse_pair(0x7e, 0, AX);
    sse_pair(0x7e, 1, CX);
    append("\x8d\x04");  // lea eax,[eax+ecx*width]
    byte((scale << 6) | (CX << 3) | AX);
    sse_pair(0x6e, 0, AX);
}

fn x32_element(load: bool, width: i64) {
    let base = if load { 0 } else { 1 };
    if width == 8 {
        x32_mem(load, 0, base, 8);
        return;
    }
    sse_pair(0x7e, base, AX);
    if width == 4 {
        append(if load { "\x66\x0f\x6e\x40\x08" } else { "\x66\x0f\x7e\x40\x08" });  // movd
    } else if load {
        append("\x0f\xb6\x40\x08");  // movzx eax,byte [eax+8]
        sse_pair(0x6e, 0, AX);
    } else {
        sse_pair(0x7e, 0, DX);
        append("\x88\x50\x08");  // mov [eax+8],dl
    }
}

fn x32_compare(op: i64, a: i64, b: i64) -> i64 {
    let equality = op == T_EQ || op == T_NE;
    if !equality && op != '<' && op != T_GE && op != ASM_ULT && op != ASM_UGE {
        panic("internal error: unknown i686 comparison");
    }
    if a == b {
        imm(AX, 0);  // XOR sets the flags for equal operands.
    } else if b == ASM_ZERO {
        x32_get(a, AX, DX);
        append(if equality { "\x09\xd0" } else { "\x85\xd2" });  // or eax,edx / test edx,edx
    } else {
        // Read a right-hand scratch operand before PSHUFD can overwrite it.
        if b == ASM_TMP {
            x32_get(b, CX, SI);
            x32_get(a, AX, DX);
        } else {
            x32_get(a, AX, DX);
            x32_get(b, CX, SI);
        }
        if equality {
            append("\x31\xc8\x31\xf2\x09\xd0");  // xor eax,ecx / xor edx,esi / or eax,edx
        } else {
            // SBB incorporates the low borrow into CF and SF xor OF.
            append("\x39\xc8\x19\xf2");  // cmp eax,ecx / sbb edx,esi
        }
    }
    return x64_condition(op);
}

fn x32_branch(op: i64, a: i64, b: i64) -> i64 {
    return branch(x32_compare(op, a, b), 0);
}

fn x32_patch_branch(site: i64, target: i64) {
    patch32(site, target - site - 4);
}
