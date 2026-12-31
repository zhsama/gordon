// Direct RV32GC and RV64GC encoders use physical register numbers here.
// Each backend maps Gordon values to one register or a register pair.
const RV_ZERO: i64 = 0;
const RV_RA: i64 = 1;
const RV_SP: i64 = 2;
const RV_T0: i64 = 5;
const RV_T1: i64 = 6;
const RV_T2: i64 = 7;
const RV_FP: i64 = 8;
const RV_S1: i64 = 9;
const RV_A0: i64 = 10;
const RV_A1: i64 = 11;
const RV_A2: i64 = 12;
const RV_A3: i64 = 13;
const RV_S2: i64 = 18;
const RV_T3: i64 = 28;
const RV_FT0: i64 = 0;
const RV_FT1: i64 = 1;

const RV_LUI: i64 = 0x37;
const RV_AUIPC: i64 = 0x17;
const RV_JALR: i64 = 0x67;
const RV_BEQ: i64 = 0x63;
const RV_BNE: i64 = 0x1063;
const RV_BLT: i64 = 0x4063;
const RV_BGE: i64 = 0x5063;
const RV_BLTU: i64 = 0x6063;
const RV_LW: i64 = 0x2003;
const RV_LBU: i64 = 0x4003;
const RV_SB: i64 = 0x23;
const RV_SW: i64 = 0x2023;

const RV_ADDI: i64 = 0x13;
const RV_ADD: i64 = 0x33;
const RV_SUB: i64 = 0x40000033;
const RV_MUL: i64 = 0x02000033;
const RV_MULH: i64 = 0x02001033;
const RV_MULHU: i64 = 0x02003033;
const RV_DIV: i64 = 0x02004033;
const RV_REM: i64 = 0x02006033;
const RV_SLL: i64 = 0x1033;
const RV_SLLI: i64 = 0x1013;
const RV_SRL: i64 = 0x5033;
const RV_SRLI: i64 = 0x5013;
const RV_SRA: i64 = 0x40005033;
const RV_SRAI: i64 = 0x40005013;
const RV_SLT: i64 = 0x2033;
const RV_SLTI: i64 = 0x2013;
const RV_SLTU: i64 = 0x3033;
const RV_SLTIU: i64 = 0x3013;
const RV_XOR: i64 = 0x4033;
const RV_XORI: i64 = 0x4013;
const RV_OR: i64 = 0x6033;
const RV_AND: i64 = 0x7033;
const RV_ANDI: i64 = 0x7013;

// The opcode includes all fixed function bits. The last field is either
// rs2 (R format) or the low twelve bits of a signed immediate (I format).
fn rv_word(op: i64, rd: i64, rs1: i64, last: i64) -> i64 {
    return op | (rd << 7) | (rs1 << 15) | ((last & 4095) << 20);
}

fn rv_emit(op: i64, rd: i64, rs1: i64, last: i64) {
    emit32(rv_word(op, rd, rs1, last));
}

fn rv_low(value: i64) -> i64 {
    return (value << 52) >> 52;
}

fn rv_upper(op: i64, rd: i64, high: i64) -> i64 {
    return op | (rd << 7) | (high & 0xfffff000);
}

// S-format stores split the signed displacement across funct7 and rd.
fn rv_store(op: i64, reg: i64, base: i64, disp: i64) {
    rv_emit(op | ((disp & 0xfe0) << 20), disp & 31, base, reg);
}

fn rv_branch(op: i64, rs1: i64, rs2: i64) -> i64 {
    let site = offset;
    rv_emit(op, 0, rs1, rs2);
    return site;
}

fn rv_patch_branch(site: i64, target: i64) {
    let d = target - site;
    if d < -4096 || d >= 4096 || (d & 1) != 0 {
        panic("internal error: RISC-V branch out of range");
    }
    // B-format encodes displacement bits 12, 10:5, 4:1, 11 in that order.
    let upper = ((d & 4096) << 19) | ((d & 0x7e0) << 20);
    let lower = ((d & 30) << 7) | ((d & 2048) >> 4);
    patch32(site, read32(site) | upper | lower);
}

// Both offsets are relative to the AUIPC, including the signed low
// displacement consumed by the following ADDI or JALR.
fn rv_patch_pair(site: i64, target: i64, base: i64, op: i64, rd: i64) {
    let delta = target - site;
    let low = rv_low(delta);
    let high = delta - low;
    if !fits32(high) {
        panic("internal error: RISC-V PC-relative offset out of range");
    }
    patch32(site, rv_upper(RV_AUIPC, base, high));
    patch32(site + 4, rv_word(op, rd, base, low));
}

fn rv_patch_jump(site: i64, target: i64, call: bool) {
    rv_patch_pair(site, target, RV_T1, RV_JALR, if call { RV_RA } else { RV_ZERO });
}

// D arithmetic selects RNE explicitly, independent of the caller's frm.
const RV_FLD: i64 = 0x3007;
const RV_FSD: i64 = 0x3027;
const RV_FSQRT_D: i64 = 0x5a000053;
const RV_FSGNJN_D: i64 = 0x22001053;
const RV_FADD_D: i64 = 0x02000053;
const RV_FSUB_D: i64 = 0x0a000053;
const RV_FMUL_D: i64 = 0x12000053;
const RV_FDIV_D: i64 = 0x1a000053;
const RV_FEQ_D: i64 = 0xa2002053;
const RV_FLT_D: i64 = 0xa2001053;
const RV_FLE_D: i64 = 0xa2000053;

// Both backends stage operands in ft0 and ft1. The result type tells
// the caller whether to read the arithmetic result in ft0 or a bit in a0.
fn rv_emit_float_binary(op: i64) -> i64 {
    if op == '+' {
        rv_emit(RV_FADD_D, RV_FT0, RV_FT0, RV_FT1);
    } else if op == '-' {
        rv_emit(RV_FSUB_D, RV_FT0, RV_FT0, RV_FT1);
    } else if op == '*' {
        rv_emit(RV_FMUL_D, RV_FT0, RV_FT0, RV_FT1);
    } else if op == '/' {
        rv_emit(RV_FDIV_D, RV_FT0, RV_FT0, RV_FT1);
    } else {
        if op == T_EQ || op == T_NE {
            rv_emit(RV_FEQ_D, RV_A0, RV_FT0, RV_FT1);
            if op == T_NE {
                rv_emit(RV_XORI, RV_A0, RV_A0, 1);
            }
        } else {
            // Reverse ordered comparisons so that only != accepts NaNs.
            let cmp = if op == '<' || op == '>' { RV_FLT_D } else { RV_FLE_D };
            if op == '>' || op == T_GE {
                rv_emit(cmp, RV_A0, RV_FT1, RV_FT0);
            } else {
                rv_emit(cmp, RV_A0, RV_FT0, RV_FT1);
            }
        }
        return BOOL;
    }
    return F64;
}
