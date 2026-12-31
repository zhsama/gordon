// Up to eight logical argument registers precede the callee-saved local
// bank. Scratch registers never overlap argument staging.
const ASM_LOCAL: i64 = 8;
const ASM_TMP: i64 = 19;
const ASM_ADDR: i64 = 20;
const ASM_FP: i64 = 21;
const ASM_SP: i64 = 22;
const ASM_ZERO: i64 = 23;
const ASM_ULT: i64 = -1;
const ASM_UDIV: i64 = -2;
const ASM_UREM: i64 = -3;
const ASM_LSR: i64 = -4;
const ASM_UGE: i64 = -5;
const ASM_UGT: i64 = -6;
const ASM_ULE: i64 = -7;

fn element_shift(width: i64) -> i64 {
    if width == 1 {
        return 0;
    }
    return if width == 4 { 2 } else { 3 };
}

fn asm_select(arm: str, rv: str) {
    if asm_arch == ASM_RV64 {
        append(rv);
    } else {
        append(arm);
    }
}

fn asm_reg(r: i64) {
    if r < ASM_LOCAL {
        asm_select("x", "a");
        json_integer(r);
    } else if r < ASM_TMP {
        if asm_arch == ASM_RV64 {
            byte('s');
            json_integer(1 + r - ASM_LOCAL);
        } else {
            byte('x');
            json_integer(19 + r - ASM_LOCAL);
        }
    } else if r == ASM_TMP {
        asm_select("x16", "t0");
    } else if r == ASM_ADDR {
        asm_select("x17", "t1");
    } else if r == ASM_FP {
        asm_select("x29", "s0");
    } else if r == ASM_SP {
        append("sp");
    } else {
        asm_select("#0", "zero");
    }
}

fn asm_pair_regs(a: i64, b: i64) {
    asm_reg(a);
    append(", ");
    asm_reg(b);
}

fn asm_move(dest: i64, src: i64) {
    if dest == src {
        return;
    }
    if asm_direct && asm_arch == ASM_X64 {
        x64_move(dest, src);
    } else if asm_arch == ASM_X64 {
        amd64_move(dest, src);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_move(dest, src);
    } else if asm_arch == ASM_LA64 {
        la64_move(dest, src);
    } else if asm_arch == ASM_PPC64 {
        ppc64_move(dest, src);
    } else if asm_arch == ASM_S390X {
        s390x_move(dest, src);
    } else if asm_arch == ASM_X32 {
        x32_move(dest, src);
    } else if asm_arch == ASM_A32 {
        a32_move(dest, src);
    } else if asm_arch == ASM_RV32 {
        rv32_move(dest, src);
    } else if asm_direct {
        a64_move(dest, src);
    } else {
        asm_select("mov ", "mv ");
        asm_pair_regs(dest, src);
        byte('\n');
    }
}

fn asm_imm(r: i64, value: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_imm(r, value);
    } else if asm_arch == ASM_X64 {
        amd64_imm(r, value);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_imm(r, value);
    } else if asm_arch == ASM_LA64 {
        la64_imm(r, value);
    } else if asm_arch == ASM_PPC64 {
        ppc64_imm(r, value);
    } else if asm_arch == ASM_S390X {
        s390x_imm(r, value);
    } else if asm_arch == ASM_X32 {
        x32_imm(r, value);
    } else if asm_arch == ASM_A32 {
        a32_imm(r, value);
    } else if asm_arch == ASM_RV32 {
        rv32_imm(r, value);
    } else if asm_direct {
        a64_imm(r, value);
    } else if asm_arch == ASM_RV64 {
        append("li ");
        asm_reg(r);
        append(", ");
        json_integer(value);
        byte('\n');
    } else {
        arm_imm(r, value);
    }
}

fn asm_add_offset(dest: i64, base: i64, disp: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_load("leaq ", dest, base, disp);
    } else if asm_arch == ASM_X64 {
        amd64_load("leaq ", dest, base, disp);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_offset(dest, base, disp);
    } else if asm_arch == ASM_LA64 {
        la64_offset(dest, base, disp);
    } else if asm_arch == ASM_PPC64 {
        ppc64_offset(dest, base, disp);
    } else if asm_arch == ASM_S390X {
        s390x_offset(dest, base, disp);
    } else if asm_arch == ASM_X32 {
        x32_offset(dest, base, disp);
    } else if asm_arch == ASM_A32 {
        a32_offset(dest, base, disp);
    } else if asm_arch == ASM_RV32 {
        rv32_offset(dest, base, disp);
    } else if asm_direct {
        a64_offset(dest, base, disp);
    } else if asm_arch == ASM_RV64 {
        rv_offset(dest, base, disp);
    } else if disp < 0 {
        arm_offset("sub ", dest, base, -disp);
    } else {
        arm_offset("add ", dest, base, disp);
    }
}

fn asm_load(reg: i64, base: i64, disp: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_load("movq ", reg, base, disp);
    } else if asm_arch == ASM_X64 {
        amd64_load("movq ", reg, base, disp);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_mem(true, reg, base, disp);
    } else if asm_arch == ASM_LA64 {
        la64_mem(true, reg, base, disp);
    } else if asm_arch == ASM_PPC64 {
        ppc64_mem(true, reg, base, disp);
    } else if asm_arch == ASM_S390X {
        s390x_mem(true, reg, base, disp);
    } else if asm_arch == ASM_X32 {
        x32_mem(true, reg, base, disp);
    } else if asm_arch == ASM_A32 {
        a32_mem(true, reg, base, disp);
    } else if asm_arch == ASM_RV32 {
        rv32_mem(true, reg, base, disp);
    } else if asm_direct {
        a64_mem(true, reg, base, disp);
    } else if asm_arch == ASM_RV64 {
        rv_mem("ld ", reg, base, disp);
    } else {
        arm_mem("ldr ", reg, base, disp);
    }
}

fn asm_store(reg: i64, base: i64, disp: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_store(reg, base, disp);
    } else if asm_arch == ASM_X64 {
        amd64_store(reg, base, disp);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_mem(false, reg, base, disp);
    } else if asm_arch == ASM_LA64 {
        la64_mem(false, reg, base, disp);
    } else if asm_arch == ASM_PPC64 {
        ppc64_mem(false, reg, base, disp);
    } else if asm_arch == ASM_S390X {
        s390x_mem(false, reg, base, disp);
    } else if asm_arch == ASM_X32 {
        x32_mem(false, reg, base, disp);
    } else if asm_arch == ASM_A32 {
        a32_mem(false, reg, base, disp);
    } else if asm_arch == ASM_RV32 {
        rv32_mem(false, reg, base, disp);
    } else if asm_direct {
        a64_mem(false, reg, base, disp);
    } else if asm_arch == ASM_RV64 {
        rv_mem("sd ", reg, base, disp);
    } else {
        arm_mem("str ", reg, base, disp);
    }
}

fn asm_address(r: i64, kind: i64, id: i64) {
    if asm_arch == ASM_X64 && !asm_direct {
        amd64_address(r, kind, id);
        return;
    }
    if asm_direct {
        machine_ref(r, kind, id);
        return;
    }
    asm_select("adrp ", "lla ");
    asm_reg(r);
    append(", ");
    asm_private(kind, id);
    if asm_format == ASM_MACHO {
        append("@PAGE");
    }
    if asm_arch != ASM_RV64 {
        append("\nadd ");
        asm_pair_regs(r, r);
        if asm_format == ASM_MACHO {
            append(", ");
            asm_private(kind, id);
            append("@PAGEOFF");
        } else {
            append(", :lo12:");
            asm_private(kind, id);
        }
    }
    byte('\n');
}

fn asm_index_address(base: i64, index: i64, width: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_index_address(base, index, width);
    } else if asm_arch == ASM_X64 {
        amd64_index_address(base, index, width);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_index_address(base, index, width);
    } else if asm_arch == ASM_LA64 {
        la64_index_address(base, index, width);
    } else if asm_arch == ASM_PPC64 {
        ppc64_index_address(base, index, width);
    } else if asm_arch == ASM_S390X {
        s390x_index_address(base, index, width);
    } else if asm_arch == ASM_X32 {
        // i686 has no register locals, so the pair always occupies 0 and 1.
        x32_index_address(width);
    } else if asm_arch == ASM_A32 {
        a32_index_address(base, index, width);
    } else if asm_arch == ASM_RV32 {
        rv32_index_address(base, index, width);
    } else if asm_direct {
        a64_index_address(base, index, width);
    } else if asm_arch == ASM_RV64 {
        if width != 1 {
            append("slli a1, ");
            asm_reg(index);
            append(if width == 4 { ", 2\n" } else { ", 3\n" });
        }
        append("add a0, ");
        asm_pair_regs(base, if width == 1 { index } else { 1 });
        byte('\n');
    } else {
        append("add x0, ");
        asm_pair_regs(base, index);
        if width == 4 {
            append(", lsl #2");
        } else if width == 8 {
            append(", lsl #3");
        }
        byte('\n');
    }
}

fn asm_element(load: bool, width: i64, reg: i64, base: i64) {
    if asm_arch == ASM_RV64 {
        rv64_element(load, width, reg, base);
    } else if asm_arch == ASM_LA64 {
        la64_transfer(load, element_shift(width), la64_reg(reg), la64_reg(base), 8);
    } else {
        a64_element(load, width, reg, base);
    }
}

fn asm_load_element(base: i64, index: i64, width: i64, dest: i64) {
    if asm_arch != ASM_X64 {
        asm_index_address(base, index, width);
    }
    if asm_arch == ASM_X64 {
        if asm_direct {
            read_element(AX, x64_reg(base), x64_reg(index), width);
        } else {
            amd64_load_element(base, index, width);
        }
    } else if asm_three_address() {
        if !scalar_only {
            asm_element(true, width, dest, 0);
            return;
        }
        asm_element(true, width, 0, 0);
    } else if asm_arch == ASM_PPC64 {
        ppc64_element(true, width);
    } else if asm_arch == ASM_S390X {
        s390x_element(true, width);
    } else if asm_arch == ASM_X32 {
        x32_element(true, width);
    } else if asm_arch == ASM_A32 {
        a32_element(true, width);
    } else if asm_arch == ASM_RV32 {
        rv32_element(true, width);
    } else if width == 1 {
        asm_select("ldrb w0, [x0, #8]\n", "lbu a0, 8(a0)\n");
    } else if width == 4 {
        asm_select("ldr w0, [x0, #8]\n", "lwu a0, 8(a0)\n");
    } else {
        asm_load(0, 0, 8);
    }
    asm_move(dest, 0);
}

fn asm_store_element(width: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_store_element(width);
    } else if asm_arch == ASM_X64 {
        amd64_store_element(width);
    } else if asm_three_address() {
        asm_element(false, width, 0, 1);
    } else if asm_arch == ASM_PPC64 {
        ppc64_element(false, width);
    } else if asm_arch == ASM_S390X {
        s390x_element(false, width);
    } else if asm_arch == ASM_X32 {
        x32_element(false, width);
    } else if asm_arch == ASM_A32 {
        a32_element(false, width);
    } else if asm_arch == ASM_RV32 {
        rv32_element(false, width);
    } else if width == 1 {
        asm_select("strb w0, [x1, #8]\n", "sb a0, 8(a1)\n");
    } else if width == 4 {
        asm_select("str w0, [x1, #8]\n", "sw a0, 8(a1)\n");
    } else {
        asm_store(0, 1, 8);
    }
}

fn asm_unary(op: i64, t: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_unary(op, t);
    } else if asm_arch == ASM_X64 {
        amd64_unary(op, t);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_unary(op, t);
    } else if asm_arch == ASM_LA64 {
        la64_unary(op, t);
    } else if asm_arch == ASM_PPC64 {
        ppc64_unary(op, t);
    } else if asm_arch == ASM_S390X {
        s390x_unary(op, t);
    } else if asm_arch == ASM_X32 {
        x32_unary(op, t);
    } else if asm_arch == ASM_A32 {
        a32_unary(op, t);
    } else if asm_arch == ASM_RV32 {
        rv32_unary(op, t);
    } else if asm_direct {
        a64_unary(op, t);
    } else if asm_arch == ASM_RV64 {
        rv_unary(op, t);
    } else {
        arm_unary(op, t);
    }
}

fn asm_float_intrinsic(id: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_float_intrinsic(id);
    } else if asm_arch == ASM_X64 {
        amd64_float_intrinsic(id);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_float_intrinsic(id);
    } else if asm_arch == ASM_LA64 {
        la64_float_intrinsic(id);
    } else if asm_arch == ASM_PPC64 {
        ppc64_float_intrinsic(id);
    } else if asm_arch == ASM_S390X {
        s390x_float_intrinsic(id);
    } else if asm_arch == ASM_X32 {
        x32_float_intrinsic(id);
    } else if asm_arch == ASM_A32 {
        a32_float_intrinsic(id);
    } else if asm_arch == ASM_RV32 {
        rv32_float_intrinsic(id);
    } else if asm_direct {
        a64_float_intrinsic(id);
    } else if asm_arch == ASM_RV64 {
        rv_float_intrinsic(id);
    } else {
        arm_float_intrinsic(id);
    }
}

fn asm_three_address() -> bool {
    return asm_direct && (asm_arch == ASM_A64 || asm_arch == ASM_RV64 || asm_arch == ASM_LA64);
}

fn asm_shift(op: i64, dest: i64, a: i64, count: i64) {
    let shift = count & 63;
    if asm_arch == ASM_RV64 {
        rv_emit(
            if op == T_SHL { RV_SLLI } else if op == ASM_LSR { RV_SRLI } else { RV_SRAI },
            rv64_reg(dest),
            rv64_reg(a),
            shift
        );
    } else if asm_arch == ASM_LA64 {
        la64_emit(
            if op == T_SHL { LA_SLLI } else if op == ASM_LSR { LA_SRLI } else { LA_SRAI },
            la64_reg(dest),
            la64_reg(a),
            shift
        );
    } else {
        a64_shift(op, dest, a, shift);
    }
}

fn asm_integer_op(op: i64, dest: i64, a: i64, b: i64) {
    if asm_arch == ASM_RV64 {
        rv64_integer(op, dest, a, b);
    } else if asm_arch == ASM_LA64 {
        la64_integer(op, dest, a, b);
    } else {
        a64_integer(op, dest, a, b);
    }
}

fn asm_binary(op: i64, t: i64) {
    if t == STR {
        asm_runtime("equal");
        if op == T_NE {
            asm_unary('!', BOOL);
        }
    } else if asm_direct && asm_arch == ASM_X64 {
        x64_binary(op, t);
    } else if asm_arch == ASM_X64 {
        amd64_binary(op, t);
    } else if asm_three_address() && t != F64 {
        asm_integer_op(op, 0, 0, 1);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_float_binary(op, 0, 1);
    } else if asm_arch == ASM_LA64 {
        la64_float_binary(op, 0, 1);
    } else if asm_arch == ASM_PPC64 {
        ppc64_binary(op, t);
    } else if asm_arch == ASM_S390X {
        s390x_binary(op, t);
    } else if asm_narrow() && (op == ASM_UDIV || op == ASM_UREM) {
        let entry = if op == ASM_UDIV { uint_quotient_entry } else { uint_remainder_entry };
        asm_invoke(items[entry], false);
    } else if asm_arch == ASM_X32 {
        x32_binary(op, t);
    } else if asm_arch == ASM_A32 {
        a32_binary(op, t);
    } else if asm_arch == ASM_RV32 {
        rv32_binary(op, t);
    } else if asm_direct {
        a64_float_binary(op);
    } else if asm_arch == ASM_RV64 {
        rv_binary(op, t);
    } else {
        arm_binary(op, t);
    }
}
