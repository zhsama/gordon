fn amd64_condition(op: i64, invert: bool) -> str {
    if op == T_EQ {
        return if invert { "ne" } else { "e" };
    }
    if op == T_NE {
        return if invert { "e" } else { "ne" };
    }
    if op == '<' {
        return if invert { "ge" } else { "l" };
    }
    if op == T_LE {
        return if invert { "g" } else { "le" };
    }
    if op == '>' {
        return if invert { "le" } else { "g" };
    }
    if op == T_GE {
        return if invert { "l" } else { "ge" };
    }
    if op == ASM_ULT {
        return if invert { "ae" } else { "b" };
    }
    if op == ASM_UGE {
        return if invert { "b" } else { "ae" };
    }
    if op == ASM_UGT {
        return if invert { "be" } else { "a" };
    }
    if op == ASM_ULE {
        return if invert { "a" } else { "be" };
    }
    panic("internal error: unknown x86-64 comparison");
}

// A guard jumps over its failure path. For other branches the assembler
// can relax an inverted condition directly to the destination label.
fn amd64_branch(op: i64, a: i64, b: i64, label: i64) {
    if b == ASM_ZERO {
        append("testq ");
        amd64_pair(a, a);
    } else {
        append("cmpq ");
        amd64_pair(b, a);
    }
    amd64_jcc(amd64_condition(op, label != 0), label);
}

fn amd64_branch_imm(op: i64, a: i64, value: i64, label: i64) {
    append("cmpq $");
    json_integer(value);
    append(", ");
    amd64_reg(a);
    byte('\n');
    amd64_jcc(amd64_condition(op, true), label);
}

fn amd64_jcc(cc: str, label: i64) {
    byte('j');
    append(cc);
    if label == 0 {
        append(" 1f\n");
    } else {
        byte(' ');
        asm_branch_name(label);
        byte('\n');
    }
}

fn amd64_bool(cc: str) {
    append("set");
    append(cc);
    append(" %al\nmovzbl %al, %eax\n");
}

fn amd64_unary(op: i64, t: i64) {
    if t == F64 {
        append("btcq $63, %rax\n");
    } else if op == '-' {
        append("negq %rax\n");
    } else if op == '!' {
        append("xorq $1, %rax\n");
    } else {
        append("notq %rax\n");
    }
}

fn amd64_arithmetic(op: i64) {
    if op == '+' {
        append("addq ");
    } else if op == '-' {
        append("subq ");
    } else {
        append("imulq ");
    }
    amd64_pair(1, 0);
}

fn amd64_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    if unsigned && op == '*' {
        append("mulq ");
        amd64_reg(1);
        byte(10);
    } else {
        amd64_arithmetic(op);
    }
    if fit_test(id) {
        amd64_bool(if unsigned { "nc" } else { "no" });
    } else {
        append(if unsigned { "jnc 1f\n" } else { "jno 1f\n" });
        asm_fail(overflow_code(unsigned));
    }
}

fn amd64_divide(op: i64) {
    // CQO overwrites RDX, which holds the divisor on Win64. Negating
    // for every divisor of -1 also handles MIN / -1 without IDIV overflow.
    append("movq ");
    amd64_reg(1);
    append(", %rcx\ntestq %rcx, %rcx\njne 1f\n");
    asm_fail(2);
    if op == ASM_UDIV || op == ASM_UREM {
        append("xorl %edx, %edx\ndivq %rcx\n");
        if op == ASM_UREM {
            append("movq %rdx, %rax\n");
        }
        return;
    }
    append("cmpq $-1, %rcx\njne 2f\n");
    if op == '/' {
        append("negq %rax\n");
    } else {
        append("xorl %eax, %eax\n");
    }
    append("jmp 3f\n2:\ncqto\nidivq %rcx\n");
    if op == '%' {
        append("movq %rdx, %rax\n");
    }
    append("3:\n");
}

// Only arithmetic normalizes NaNs. Moves, bit casts and sign changes
// preserve payloads and signaling state, including across function calls.
fn amd64_float_result() {
    append(
        "ucomisd %xmm0, %xmm0\nmovq %xmm0, %rax\njnp 1f\nmovabsq $0x7ff8000000000000, %rax\n1:\n"
    );
}

fn amd64_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        append("xorps %xmm0, %xmm0\ncvtsi2sdq %rax, %xmm0\nmovq %xmm0, %rax\n");
    } else if id == B_SQRT {
        append("movq %rax, %xmm0\nsqrtsd %xmm0, %xmm0\n");
        amd64_float_result();
    } else if id == B_TO_I64 {
        // CVTTSD2SI returns MIN for every invalid input. Subtracting one
        // overflows only for MIN. Its sole valid preimage is exactly -2^63.
        append("movq %rax, %xmm0\ncvttsd2siq %xmm0, %rax\ncmpq $1, %rax\njno 1f\n");
        append("movq %xmm0, %rdx\nmovabsq $0xc3e0000000000000, %rcx\ncmpq %rcx, %rdx\nje 1f\n");
        asm_fail(4);
    }
}

fn amd64_float_pair(a: i64, b: i64) {
    append("movq ");
    amd64_reg(a);
    append(", %xmm0\nmovq ");
    amd64_reg(b);
    append(", %xmm1\n");
}

fn amd64_float_flags(op: i64) {
    // UCOMISD sets CF, ZF and PF on unordered pairs. Reverse < and <=
    // so both directions use JA/JAE conditions, which exclude unordered.
    if op == '<' || op == T_LE {
        append("ucomisd %xmm0, %xmm1\n");
    } else {
        append("ucomisd %xmm1, %xmm0\n");
    }
}

fn amd64_float_branch(op: i64, a: i64, b: i64, when: bool, label: i64) {
    amd64_float_pair(a, b);
    amd64_float_flags(op);
    if op == T_EQ || op == T_NE {
        if when == (op == T_EQ) {
            append("jp 1f\n");
            amd64_jcc("e", label);
            append("1:\n");
        } else {
            amd64_jcc("p", label);
            amd64_jcc("ne", label);
        }
    } else if op == T_LE || op == T_GE {
        amd64_jcc(if when { "ae" } else { "b" }, label);
    } else {
        amd64_jcc(if when { "a" } else { "be" }, label);
    }
}

fn amd64_float_compare(op: i64) {
    amd64_float_flags(op);
    if op == T_EQ {
        append("sete %al\nsetnp %cl\nandb %cl, %al\nmovzbl %al, %eax\n");
    } else if op == T_NE {
        append("setne %al\nsetp %cl\norb %cl, %al\nmovzbl %al, %eax\n");
    } else if op == T_LE || op == T_GE {
        amd64_bool("ae");
    } else {
        amd64_bool("a");
    }
}

fn amd64_float_binary(op: i64) {
    amd64_float_pair(0, 1);
    if op == '+' {
        append("addsd %xmm1, %xmm0\n");
    } else if op == '-' {
        append("subsd %xmm1, %xmm0\n");
    } else if op == '*' {
        append("mulsd %xmm1, %xmm0\n");
    } else if op == '/' {
        append("divsd %xmm1, %xmm0\n");
    } else {
        amd64_float_compare(op);
        return;
    }
    amd64_float_result();
}

fn amd64_binary(op: i64, t: i64) {
    if t == F64 {
        amd64_float_binary(op);
    } else if op == '+' || op == '-' || op == '*' {
        amd64_arithmetic(op);
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        amd64_divide(op);
    } else if op == T_SHL || op == T_SHR || op == ASM_LSR {
        append("movq ");
        amd64_reg(1);
        append(", %rcx\n");
        append(if op == T_SHL { "shlq" } else if op == ASM_LSR { "shrq" } else { "sarq" });
        append(" %cl, %rax\n");
    } else if op == '&' || op == '|' || op == '^' {
        if op == '&' {
            append("andq ");
        } else if op == '|' {
            append("orq ");
        } else {
            append("xorq ");
        }
        amd64_pair(1, 0);
    } else {
        append("cmpq ");
        amd64_pair(1, 0);
        amd64_bool(amd64_condition(op, false));
    }
}
