// Expressions produce RAX. Only the first argument needs a move at a call.
// The other logical arguments occupy their final SysV or Win64 registers.
const AMD64_ARG0: i64 = 6;

fn amd64_reg(r: i64) {
    let win = asm_format == ASM_COFF;
    if r == 0 {
        append("%rax");
    } else if r == AMD64_ARG0 {
        append(if win { "%rcx" } else { "%rdi" });
    } else if r == 1 {
        append(if win { "%rdx" } else { "%rsi" });
    } else if r == 2 {
        append(if win { "%r8" } else { "%rdx" });
    } else if r == 3 {
        append(if win { "%r9" } else { "%rcx" });
    } else if r == 4 {
        append(if win { "%r10" } else { "%r8" });
    } else if r == 5 {
        // Win64 has four argument slots. RCX is free between calls.
        append(if win { "%rcx" } else { "%r9" });
    } else if r == ASM_LOCAL {
        append("%rbx");
    } else if r > ASM_LOCAL && r <= ASM_LOCAL + 4 {
        append("%r");
        json_integer(11 + r - ASM_LOCAL);
    } else if win && r == ASM_LOCAL + 5 {
        append("%rdi");
    } else if win && r == ASM_LOCAL + 6 {
        append("%rsi");
    } else if r == ASM_ADDR {
        append("%r11");
    } else if r == ASM_FP {
        append("%rbp");
    } else if r == ASM_SP {
        append("%rsp");
    } else {
        panic("internal error: invalid x86-64 assembly register");
    }
}

fn amd64_pair(src: i64, dest: i64) {
    amd64_reg(src);
    append(", ");
    amd64_reg(dest);
    byte('\n');
}

fn amd64_move(dest: i64, src: i64) {
    append("movq ");
    amd64_pair(src, dest);
}

fn amd64_imm(r: i64, value: i64) {
    append("movq $");
    json_integer(value);
    append(", ");
    amd64_reg(r);
    byte('\n');
}

fn amd64_operand(base: i64, disp: i64) {
    if disp != 0 {
        json_integer(disp);
    }
    byte('(');
    amd64_reg(base);
    byte(')');
}

fn amd64_load(op: str, reg: i64, base: i64, disp: i64) {
    append(op);
    amd64_operand(base, disp);
    append(", ");
    amd64_reg(reg);
    byte('\n');
}

fn amd64_store(reg: i64, base: i64, disp: i64) {
    append("movq ");
    amd64_reg(reg);
    append(", ");
    amd64_operand(base, disp);
    byte('\n');
}

fn amd64_address(r: i64, kind: i64, id: i64) {
    append("leaq ");
    asm_private(kind, id);
    append("(%rip), ");
    amd64_reg(r);
    byte('\n');
}

// The staging block for a wide call already exposes the first stack
// argument at RSP. Place the home slots immediately below it on Win64.
fn amd64_call(f: i64, name: str) {
    amd64_move(AMD64_ARG0, 0);
    if asm_format == ASM_COFF {
        append("subq $32, %rsp\n");
    }
    append("callq ");
    if f == 0 {
        asm_prefix();
        append(name);
    } else {
        asm_function_name(f);
    }
    byte('\n');
    if asm_format == ASM_COFF {
        append("addq $32, %rsp\n");
    }
}

// Fixed frames and argument staging may both cross guard pages. RAX is
// dead at both reservation sites. MinGW's probe preserves incoming arguments
// and returns the size without adjusting RSP. Probe partial pages too, as
// the first argument can allocate a second block before writing the first.
fn amd64_stack(delta: i64, fixed: bool) {
    if delta == 0 {
        return;
    }
    if delta > 0 {
        append("addq $");
        json_integer(delta);
        append(", %rsp\n");
        return;
    }
    let size = -delta;
    let win = asm_format == ASM_COFF;
    if win && size >= 4096 {
        amd64_imm(0, size);
        append("callq ___chkstk_ms\nsubq %rax, %rsp\n");
    } else {
        if size >= 4096 {
            amd64_imm(0, size >> 12);
            append("2:\nsubq $4096, %rsp\ntestb $0, (%rsp)\ndecq %rax\njne 2b\n");
        }
        if (size & 4095) != 0 {
            append("subq $");
            json_integer(size & 4095);
            append(", %rsp\n");
        }
    }
    if win && fixed {
        append(".seh_stackalloc ");
        json_integer(size);
        byte('\n');
    }
    if size < 4096 || (!win && (size & 4095) != 0) {
        append("testb $0, (%rsp)\n");
    }
}

// The return address and saved RBP account for 16 bytes. Darwin chains
// RBP before the pushes. Win64 sets it last so SEH can recover the fixed
// frame even inside a nested expression with a variable stack depth.
fn amd64_enter() {
    let win = asm_format == ASM_COFF;
    append("pushq %rbp\n");
    if win {
        append(".seh_pushreg %rbp\n");
    } else {
        append(
            ".cfi_def_cfa_offset 16\n.cfi_offset %rbp, -16\nmovq %rsp, %rbp\n.cfi_def_cfa_register %rbp\n"
        );
    }
    var i = 0;
    while i < asm_saved {
        append("pushq ");
        amd64_reg(ASM_LOCAL + i);
        if win {
            append("\n.seh_pushreg ");
            amd64_reg(ASM_LOCAL + i);
        } else {
            append("\n.cfi_offset ");
            amd64_reg(ASM_LOCAL + i);
            append(", ");
            json_integer(-24 - 8 * i);
        }
        byte('\n');
        i = i + 1;
    }
    amd64_stack(16 + 8 * asm_saved - asm_frame, true);
    if win {
        append("movq %rsp, %rbp\n.seh_setframe %rbp, 0\n.seh_endprologue\n");
    }
}

fn amd64_leave() {
    let win = asm_format == ASM_COFF;
    // Windows recognizes LEA from the frame register followed by pops
    // and RET as an epilogue. Load the return value before this sequence.
    let base = if win { asm_frame - 16 } else { 0 };
    amd64_load("leaq ", ASM_SP, ASM_FP, base - 8 * asm_saved);
    var i = asm_saved;
    while i != 0 {
        i = i - 1;
        append("popq ");
        amd64_reg(ASM_LOCAL + i);
        if !win {
            append("\n.cfi_restore ");
            amd64_reg(ASM_LOCAL + i);
        }
        byte('\n');
    }
    append("popq %rbp\n");
    if !win {
        append(".cfi_def_cfa %rsp, 8\n.cfi_restore %rbp\n");
    }
}

fn amd64_index_operand(base: i64, index: i64, width: i64) {
    append("8(");
    amd64_reg(base);
    append(", ");
    amd64_reg(index);
    append(", ");
    json_integer(width);
    byte(')');
}

fn amd64_index_address(base: i64, index: i64, width: i64) {
    append("leaq ");
    amd64_index_operand(base, index, width);
    append(", %rax\n");
}

fn amd64_load_element(base: i64, index: i64, width: i64) {
    append(if width == 1 { "movzbl " } else if width == 4 { "movl " } else { "movq " });
    amd64_index_operand(base, index, width);
    append(if width == 8 { ", %rax\n" } else { ", %eax\n" });
}

fn amd64_store_element(width: i64) {
    if width == 1 {
        append("movb %al, ");
    } else if width == 4 {
        append("movl %eax, ");
    } else {
        append("movq %rax, ");
    }
    amd64_operand(1, 0);
    byte('\n');
}
