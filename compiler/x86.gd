// The encoder uses hardware register numbers. R15 holds the process state,
// RAX and RCX are expression temporaries, RDX is reserved for division.
const AX: i64 = 0;
const CX: i64 = 1;
const DX: i64 = 2;
const BX: i64 = 3;
const SP: i64 = 4;
const BP: i64 = 5;
const SI: i64 = 6;
const DI: i64 = 7;
const STATE: i64 = 15;
const CC_FITS: i64 = 1;
const CC_NO_CARRY: i64 = 3;
const CC_EQ: i64 = 4;
const CC_NE: i64 = 5;
const CC_LT: i64 = 12;
const CC_GE: i64 = 13;
const CC_LE: i64 = 14;
const CC_GT: i64 = 15;
const ALWAYS: i64 = 16;

fn fits8(n: i64) -> bool {
    return n >= -128 && n <= 127;
}

fn fits32(n: i64) -> bool {
    return n >= -2147483648 && n <= 2147483647;
}

fn rex(r: i64, x: i64, b: i64) {
    byte(0x48 | ((r >> 3) << 2) | ((x >> 3) << 1) | (b >> 3));
}

fn pair(op: i64, dst: i64, src: i64) {
    rex(src, 0, dst);
    byte(op);
    byte(0xc0 | ((src & 7) << 3) | (dst & 7));
}

fn sse_pair(op: i64, dst: i64, src: i64) {
    byte(0x66);
    if dst >= 8 || src >= 8 {
        byte(0x40 | ((dst >> 3) << 2) | (src >> 3));
    }
    byte(0x0f);
    byte(op);
    byte(0xc0 | ((dst & 7) << 3) | (src & 7));
}

fn mov(dst: i64, src: i64) {
    if dst != src {
        pair(0x89, dst, src);
    }
}

fn imm(reg: i64, value: i64) {
    if value == 0 {
        if reg >= 8 {
            byte(0x45);
        }
        byte(0x31);
        byte(0xc0 | ((reg & 7) * 9));
    } else if value >= 0 && value <= 0xffffffff {
        if reg >= 8 {
            byte(0x41);
        }
        byte(0xb8 + (reg & 7));
        emit32(value);
    } else if fits32(value) {
        rex(0, 0, reg);
        byte(0xc7);
        byte(0xc0 | (reg & 7));
        emit32(value);
    } else {
        rex(0, 0, reg);
        byte(0xb8 + (reg & 7));
        emit64(value);
    }
}

fn immediate_op(group: i64, reg: i64, value: i64) {
    rex(0, 0, reg);
    if fits8(value) {
        byte(0x83);
    } else {
        byte(0x81);
    }
    byte(0xc0 | (group << 3) | (reg & 7));
    if fits8(value) {
        byte(value);
    } else {
        emit32(value);
    }
}

fn push(reg: i64) {
    if reg >= 8 {
        byte(0x41);
    }
    byte(0x50 + (reg & 7));
}

fn pop(reg: i64) {
    if reg >= 8 {
        byte(0x41);
    }
    byte(0x58 + (reg & 7));
}

fn memory(op: i64, reg: i64, base: i64, disp: i64) {
    let rm = base & 7;
    var mode = 0;
    if disp != 0 || rm == 5 {
        mode = 0x40;
        if !fits8(disp) {
            mode = 0x80;
        }
    }
    rex(reg, 0, base);
    byte(op);
    byte(mode | ((reg & 7) << 3) | rm);
    if rm == 4 {
        byte(0x24);
    }
    if mode == 0x40 {
        byte(disp);
    }
    if mode == 0x80 {
        emit32(disp);
    }
}

fn load(reg: i64, base: i64, disp: i64) {
    memory(0x8b, reg, base, disp);
}

fn store(reg: i64, base: i64, disp: i64) {
    memory(0x89, reg, base, disp);
}

// All indexed accesses share the same eight-byte length prefix.
fn indexed_disp(op: i64, reg: i64, base: i64, index: i64, width: i64, disp: i64) {
    index_opcode(op, reg, base, index, width);
    index_address(reg, base, index, width, disp);
}

fn indexed(op: i64, reg: i64, base: i64, index: i64, width: i64) {
    indexed_disp(op, reg, base, index, width, 8);
}

fn index_opcode(op: i64, reg: i64, base: i64, index: i64, width: i64) {
    // A 32-bit load zero-extends its destination. LEA always needs the
    // complete pointer, regardless of the width of the stored element.
    if width == 4 && op != 0x8d {
        byte(0x40 | ((reg >> 3) << 2) | ((index >> 3) << 1) | (base >> 3));
    } else {
        rex(reg, index, base);
    }
    if op == 0xb6 {
        byte(0x0f);
    }
    byte(op);
}

fn index_address(reg: i64, base: i64, index: i64, scale: i64, disp: i64) {
    byte(0x44 | ((reg & 7) << 3));
    var sib = ((index & 7) << 3) | (base & 7);
    if scale == 8 {
        sib = sib | 0xc0;
    } else if scale == 2 {
        sib = sib | 0x40;
    } else if scale == 4 {
        sib = sib | 0x80;
    }
    byte(sib);
    byte(disp);
}

fn multiply_into(dest: i64, src: i64) {
    rex(dest, 0, src);
    byte(0x0f);
    byte(0xaf);
    byte(0xc0 | ((dest & 7) << 3) | (src & 7));
}

fn multiply(src: i64) {
    multiply_into(AX, src);
}

fn times_const(dst: i64, src: i64, factor: i64) {
    rex(dst, 0, src);
    if fits8(factor) {
        byte(0x6b);
    } else {
        byte(0x69);
    }
    byte(0xc0 | ((dst & 7) << 3) | (src & 7));
    if fits8(factor) {
        byte(factor);
    } else {
        emit32(factor);
    }
}

fn shift_by(op: i64, amount: i64, constant_count: bool) {
    shift_into(AX, op, amount, constant_count);
}

fn shift_into(dest: i64, op: i64, amount: i64, constant_count: bool) {
    rex(0, 0, dest);
    if constant_count {
        byte(0xc1);
    } else {
        byte(0xd3);
    }
    if rotation(op) {
        byte((if op == B_ROTL { 0xc0 } else { 0xc8 }) | (dest & 7));
    } else if op == T_SHL {
        byte(0xe0 | (dest & 7));
    } else if op == ASM_LSR {
        byte(0xe8 | (dest & 7));
    } else {
        byte(0xf8 | (dest & 7));
    }
    if constant_count {
        byte(amount);
    }
}

fn setcc(code: i64) {
    byte(0x0f);
    byte(0x90 | code);
    byte(0xc0);
    byte(0x0f);
    byte(0xb6);
    byte(0xc0);
}

fn jump_opcode(cc: i64) {
    if cc == ALWAYS {
        byte(0xe9);
    } else {
        byte(0x0f);
        byte(0x80 | cc);
    }
}

// Pending rel32 operands form an intrusive list until their label is bound.
fn branch(cc: i64, previous: i64) -> i64 {
    jump_opcode(cc);
    let at = offset;
    emit32(previous);
    return at;
}

fn resolve(head: i64, dest: i64) {
    var at = head;
    while at != 0 {
        let next = image[at] | (image[at + 1] << 8) | (image[at + 2] << 16) | (image[at + 3] << 24);
        patch32(at, dest - at - 4);
        at = next;
    }
}

fn trap_if(cc: i64, handler: i64) {
    jump_opcode(cc);
    runtime_ref(handler);
}

// The caller has checked zero. Clearing the high half makes the
// quotient representable for every nonzero 64-bit divisor.
fn unsigned_multiply(rhs: i64) {
    rex(0, 0, rhs);
    byte(0xf7);
    byte(0xe0 | (rhs & 7));
}

fn unsigned_division(divisor: i64, remainder: bool) {
    append("\x31\xd2");
    rex(0, 0, divisor);
    byte(0xf7);
    byte(0xf0 | (divisor & 7));
    if remainder {
        mov(AX, DX);
    }
}

fn signed_division(divisor: i64, remainder: bool) {
    pair(0x85, divisor, divisor);
    trap_if(CC_EQ, RT_DIVZERO);
    immediate_op(7, divisor, -1);
    let ordinary = branch(CC_NE, 0);
    // IDIV traps on MIN / -1. NEG wraps for exactly that input.
    byte(0x48);
    byte(0xf7);
    byte(0xd8);
    imm(DX, 0);
    let done = branch(ALWAYS, 0);
    resolve(ordinary, offset);
    byte(0x48);
    byte(0x99);
    rex(0, 0, divisor);
    byte(0xf7);
    byte(0xf8 | (divisor & 7));
    resolve(done, offset);
    if remainder {
        mov(AX, DX);
    }
}

// Encode LEA with optional base register (base < 0 omits base using disp32 SIB)
// and index scale in {1, 2, 4, 8}. Caller guarantees index != SP and fits32(disp).
fn scaled_regs(dst: i64, base: i64, index: i64, scale: i64, disp: i64) {
    var b = base;
    var s = scale;
    if b < 0 && s == 2 {
        b = index;
        s = 1;
    }
    var sbits = 0;
    if s == 2 {
        sbits = 0x40;
    } else if s == 4 {
        sbits = 0x80;
    } else if s == 8 {
        sbits = 0xc0;
    }
    if b < 0 {
        rex(dst, index, 0);
        byte(0x8d);
        byte(0x04 | ((dst & 7) << 3));
        byte(sbits | ((index & 7) << 3) | 5);
        emit32(disp);
        return;
    }
    rex(dst, index, b);
    byte(0x8d);
    var mode = 0x04;
    if disp != 0 || (b & 7) == 5 {
        mode = if fits8(disp) { 0x44 } else { 0x84 };
    }
    byte(mode | ((dst & 7) << 3));
    byte(sbits | ((index & 7) << 3) | (b & 7));
    if mode == 0x44 {
        byte(disp);
    } else if mode == 0x84 {
        emit32(disp);
    }
}

fn add_regs(dst: i64, base: i64, index: i64, disp: i64) {
    scaled_regs(dst, base, index, 1, disp);
}

fn cmov(dst: i64, src: i64, cc: i64) {
    rex(dst, 0, src);
    byte(0x0f);
    byte(0x40 | cc);
    byte(0xc0 | ((dst & 7) << 3) | (src & 7));
}

fn cmov_ax(dst: i64, cc: i64) {
    cmov(dst, AX, cc);
}
