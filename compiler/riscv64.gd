// RV64GC LP64D. All the runtime interfaces are word or pointer typed.
// Neither the assembler's long jumps (t1) nor calls preserve scratch values.

// Establish the psABI frame chain before reserving the variable part.
// s0 names the incoming sp, so even a large frame has a short epilogue.
fn rv_enter() {
    append("addi sp, sp, -16\nsd s0, 0(sp)\nsd ra, 8(sp)\naddi s0, sp, 16\n");
    asm_stack(16 - asm_frame);
    rv_preserve(true);
}

fn rv_leave() {
    rv_preserve(false);
    append("addi sp, s0, -16\nld s0, 0(sp)\nld ra, 8(sp)\naddi sp, sp, 16\n");
}

fn rv_preserve(saving: bool) {
    var i = 0;
    while i < asm_saved {
        if saving {
            asm_store(ASM_LOCAL + i, ASM_SP, i * 8);
        } else {
            asm_load(ASM_LOCAL + i, ASM_SP, i * 8);
        }
        i = i + 1;
    }
}

fn rv_offset(dest: i64, base: i64, disp: i64) {
    if disp >= -2048 && disp < 2048 {
        append("addi ");
        asm_pair_regs(dest, base);
        append(", ");
        json_integer(disp);
        byte('\n');
    } else {
        asm_imm(ASM_TMP, disp);
        append("add ");
        asm_pair_regs(dest, base);
        append(", t0\n");
    }
}

fn rv_mem(op: str, reg: i64, base: i64, disp: i64) {
    let large = disp < -2048 || disp >= 2048;
    if large {
        rv_offset(ASM_TMP, base, disp);
    }
    append(op);
    asm_reg(reg);
    if large {
        append(", 0(t0)\n");
    } else {
        append(", ");
        json_integer(disp);
        byte('(');
        asm_reg(base);
        append(")\n");
    }
}
