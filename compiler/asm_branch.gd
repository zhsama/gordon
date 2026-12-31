// Keep the conditional target adjacent. A RISC-V JAL cannot span a
// large function either, so use a relaxable AUIPC/JALR pair there.
fn asm_jump(label: i64) {
    if asm_direct {
        machine_jump(machine_label_base + label);
        return;
    }
    if asm_arch == ASM_X64 {
        append("jmp ");
    } else {
        asm_select("b ", "tail ");
    }
    asm_branch_name(label);
    byte('\n');
}

// Architectures with only LT and GE can reverse operands after evaluation.
fn swapped_order(op: i64) -> i64 {
    if op == '>' {
        return '<';
    }
    if op == T_LE {
        return T_GE;
    }
    if op == ASM_UGT {
        return ASM_ULT;
    }
    return if op == ASM_ULE { ASM_UGE } else { 0 };
}

fn asm_branch(op: i64, a: i64, b: i64) -> i64 {
    if asm_arch == ASM_X64 && !asm_direct {
        amd64_branch(op, a, b, 0);
        return 0;
    }
    if asm_arch != ASM_A64 && asm_arch != ASM_X64 {
        let swapped = swapped_order(op);
        if swapped != 0 {
            return asm_branch(swapped, b, a);
        }
    }
    if asm_direct {
        return machine_branch(op, a, b);
    }
    if asm_arch != ASM_RV64 {
        arm_branch(op, a, b);
        return 0;
    }
    if op == T_EQ {
        append("beq ");
    } else if op == T_NE {
        append("bne ");
    } else if op == '<' {
        append("blt ");
    } else if op == T_GE {
        append("bge ");
    } else if op == ASM_ULT {
        append("bltu ");
    } else if op == ASM_UGE {
        append("bgeu ");
    } else {
        panic("internal error: unknown assembly branch");
    }
    asm_pair_regs(a, b);
    append(", 1f\n");
    return 0;
}

fn asm_unless(op: i64, a: i64, b: i64, label: i64) {
    if asm_arch == ASM_X64 && !asm_direct {
        amd64_branch(op, a, b, label);
        return;
    }
    asm_long_branch(asm_branch(op, a, b), label);
}

// Register one is scratch. Wide constants need a full-width materialization.
fn asm_unless_constant(op: i64, a: i64, value: i64, label: i64) {
    if value == 0 {
        asm_unless(op, a, ASM_ZERO, label);
    } else if asm_arch == ASM_X64 && fits32(value) {
        if asm_direct {
            asm_long_branch(x64_branch_imm(op, a, value), label);
        } else {
            amd64_branch_imm(op, a, value, label);
        }
    } else if asm_arch == ASM_A64 && value > 0 && value < 4096 {
        if asm_direct {
            asm_long_branch(a64_branch_imm(op, a, value), label);
        } else {
            arm_branch_imm(op, a, value);
            asm_long_branch(0, label);
        }
    } else {
        asm_imm(1, value);
        asm_unless(op, a, 1, label);
    }
}

fn asm_float_branch(op: i64, a: i64, b: i64, when: bool, label: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        asm_long_branch(x64_float_branch(op, a, b, when), label);
    } else if asm_arch == ASM_X64 {
        amd64_float_branch(op, a, b, when, label);
    } else if asm_arch != ASM_A64 {
        // A comparison produces a bit. Invert the branch for != instead
        // of negating equality, which also handles unordered inputs.
        let test = if op == T_NE { T_EQ } else { op };
        if asm_arch == ASM_X32 {
            x32_float_binary(test, a, b);
        } else if asm_arch == ASM_A32 {
            a32_float_binary(test, a, b);
        } else if asm_arch == ASM_RV32 {
            rv32_float_binary(test, a, b);
        } else if asm_arch == ASM_S390X {
            s390x_float_binary(test, a, b);
        } else if asm_arch == ASM_PPC64 {
            ppc64_float_binary(test, a, b);
        } else if asm_arch == ASM_LA64 {
            la64_float_binary(test, a, b);
        } else if asm_direct {
            rv64_float_binary(test, a, b);
        } else {
            rv_float_binary(test, a, b);
        }
        asm_unless(if when == (op == T_NE) { T_NE } else { T_EQ }, 0, ASM_ZERO, label);
    } else if asm_direct {
        asm_long_branch(a64_float_branch(op, a, b, when), label);
    } else {
        arm_float_branch(op, a, b, when);
        asm_long_branch(0, label);
    }
}

fn asm_long_branch(site: i64, label: i64) {
    asm_jump(label);
    if asm_direct {
        machine_resume(site);
    } else {
        append("1:\n");
    }
}

fn asm_fail(code: i64) {
    asm_imm(0, code);
    asm_runtime("fail");
    if !asm_direct {
        append("1:\n");
    }
}

fn asm_guard(op: i64, a: i64, b: i64, code: i64) {
    let site = asm_branch(op, a, b);
    asm_fail(code);
    if asm_direct {
        machine_resume(site);
    }
}
