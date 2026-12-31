// AAPCS64 uses x0-x7 for arguments, x19-x28 for local bindings, x16
// for displacements and x17 for symbol addresses. No scratch value spans BL.

fn arm_guard(cond: str, code: i64) {
    append("b.");
    append(cond);
    append(" 1f\n");
    asm_fail(code);
}

// MOV accepts any single zero- or sign-filled low halfword. Build wider
// constants with MOVZ/MOVK so no reference depends on literal pool reach.
fn arm_imm(r: i64, value: i64) {
    if value >= -65536 && value <= 65535 {
        append("mov ");
        asm_reg(r);
        append(", #");
        json_integer(value);
        byte('\n');
        return;
    }
    var first = true;
    var shift = 0;
    while shift < 64 {
        let half = (value >> shift) & 65535;
        if half != 0 {
            if first {
                append("movz ");
                first = false;
            } else {
                append("movk ");
            }
            asm_reg(r);
            append(", #");
            json_integer(half);
            append(", lsl #");
            json_integer(shift);
            byte('\n');
        }
        shift = shift + 16;
    }
}

fn arm_offset(op: str, dest: i64, base: i64, disp: i64) {
    if disp >= 4096 {
        arm_imm(ASM_TMP, disp);
    }
    append(op);
    asm_pair_regs(dest, base);
    if disp >= 4096 {
        append(", x16\n");
    } else {
        append(", #");
        json_integer(disp);
        byte('\n');
    }
}

fn arm_mem(op: str, reg: i64, base: i64, disp: i64) {
    let large = disp < -256 || disp >= 32768;
    if large {
        arm_imm(ASM_TMP, disp);
    }
    append(op);
    asm_reg(reg);
    append(", [");
    asm_reg(base);
    if large {
        append(", x16");
    } else if disp != 0 {
        append(", #");
        json_integer(disp);
    }
    append("]\n");
}

fn arm_preserve(pair_op: str, single_op: str) {
    var i = 0;
    while i + 1 < asm_saved {
        append(pair_op);
        asm_pair_regs(ASM_LOCAL + i, ASM_LOCAL + i + 1);
        append(", [sp, #");
        json_integer(16 + i * 8);
        append("]\n");
        i = i + 2;
    }
    if i < asm_saved {
        arm_mem(single_op, ASM_LOCAL + i, ASM_SP, 16 + i * 8);
    }
}

fn arm_enter() {
    if asm_format != ASM_ELF {
        arm_chain();
    } else if asm_frame == 16 {
        append("stp x29, x30, [sp, #-16]!\nmov x29, sp\n");
    } else {
        asm_stack(-asm_frame);
        append("stp x29, x30, [sp]\nmov x29, sp\n");
        arm_preserve("stp ", "str ");
    }
}

fn arm_leave() {
    if asm_format != ASM_ELF {
        arm_unchain();
    } else if asm_frame == 16 {
        append("ldp x29, x30, [sp], #16\n");
    } else {
        arm_preserve("ldp ", "ldr ");
        append("ldp x29, x30, [sp]\n");
        asm_stack(asm_frame);
    }
}

// The fixed frame and outgoing argument blocks can both span guard pages.
// Touch the last partial page too: a nested evaluation can reserve another
// block before writing the first argument of the enclosing call.
fn arm_reserve(size: i64) {
    if size >= 4096 {
        arm_imm(ASM_TMP, size >> 12);
        append("2:\nsub sp, sp, #4096\nstr xzr, [sp]\nsubs x16, x16, #1\nb.ne 2b\n");
    }
    if (size & 4095) != 0 {
        arm_offset("sub ", ASM_SP, ASM_SP, size & 4095);
        append("str xzr, [sp]\n");
    }
}

fn arm_chain_pair(i: i64, saving: bool) {
    if saving {
        append("stp ");
    } else {
        append("ldp ");
    }
    asm_pair_regs(ASM_LOCAL + i, ASM_LOCAL + i + 1);
    if saving {
        append(", [sp, #-16]!\n");
    } else {
        append(", [sp], #16\n");
    }
    if asm_format == ASM_COFF {
        append(".seh_save_regp_x ");
        asm_reg(ASM_LOCAL + i);
        append(", 16\n");
    } else {
        var j = i;
        while j < i + 2 {
            if saving {
                append(".cfi_offset ");
                asm_reg(ASM_LOCAL + j);
                append(", ");
                json_integer(-32 - i * 8 + (j - i) * 8);
            } else {
                append(".cfi_restore ");
                asm_reg(ASM_LOCAL + j);
            }
            byte('\n');
            j = j + 1;
        }
    }
}

fn arm_frame_pointer(saving: bool) {
    let disp = 8 * asm_saved;
    if saving {
        asm_add_offset(ASM_FP, ASM_SP, disp);
    } else {
        asm_add_offset(ASM_SP, ASM_FP, -disp);
    }
    if asm_format == ASM_COFF {
        if disp == 0 {
            append(".seh_set_fp\n");
            if saving {
                // Packed .pdata omits the epilogue's sp restore. Keep the
                // unwind record explicit even when no local pair is saved.
                append("nop\n.seh_nop\n");
            }
        } else {
            append(".seh_add_fp ");
            json_integer(disp);
            byte('\n');
        }
    }
}

// Save LR before probing. Windows unwind codes reconstruct sp from x29
// first, so the variable-depth part must follow the end of the prologue.
fn arm_chain() {
    append("stp x29, x30, [sp, #-16]!\n");
    if asm_format == ASM_COFF {
        append(".seh_save_fplr_x 16\n");
    } else {
        append(".cfi_def_cfa_offset 16\n.cfi_offset x29, -16\n.cfi_offset x30, -8\n");
        append("mov x29, sp\n.cfi_def_cfa x29, 16\n");
    }
    var i = 0;
    while i < asm_saved {
        arm_chain_pair(i, true);
        i = i + 2;
    }
    if asm_format == ASM_COFF {
        arm_frame_pointer(true);
        append(".seh_endprologue\n");
    }
    asm_stack(16 + 8 * asm_saved - asm_frame);
}

fn arm_unchain() {
    if asm_format == ASM_COFF {
        append(".seh_startepilogue\n");
    }
    arm_frame_pointer(false);
    var i = asm_saved;
    while i > 0 {
        i = i - 2;
        arm_chain_pair(i, false);
    }
    append("ldp x29, x30, [sp], #16\n");
    if asm_format == ASM_COFF {
        append(".seh_save_fplr_x 16\n.seh_endepilogue\n");
    } else {
        append(".cfi_def_cfa sp, 0\n.cfi_restore x29\n.cfi_restore x30\n");
    }
}
