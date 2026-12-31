// Only assembly files can name symbols for an external linker. For these
// 64-bit targets each argument is a word, except a borrowed sequence, which
// expands to a data pointer and a signed count in successive integer slots.
fn asm_stage_extern(first: i64, win64: bool) -> i64 {
    var count = 0;
    var a = first;
    while a != 0 {
        count = count + 1 + bit(ty[a] >= STR);
        a = link[a];
    }
    // Keep the first four slots as the Windows x64 caller's shadow space.
    if win64 && count < 4 {
        count = 4;
    }
    let size = asm_aligned(count * 8);
    asm_stack(-size);
    a = first;
    var disp = 0;
    while a != 0 {
        asm_eval(a);
        if ty[a] >= STR {
            asm_load(1, 0, 0);
            asm_add_offset(0, 0, 8);
            asm_store(1, ASM_SP, disp + 8);
        }
        asm_store(0, ASM_SP, disp);
        disp = disp + 8 + bit(ty[a] >= STR) * 8;
        a = link[a];
    }
    return size;
}

fn asm_extern_float(reg: i64, disp: i64) {
    asm_load(ASM_ADDR, ASM_SP, disp);
    if asm_arch == ASM_X64 {
        append("movq %r11, %xmm");
        json_integer(reg);
    } else {
        asm_select("fmov d", "fmv.d.x fa");
        json_integer(reg);
        asm_select(", x17", ", t1");
    }
    byte('\n');
}

// Complete evaluation before filling any caller-saved register. Stack
// arguments compact towards lower addresses, never over unread words.
fn asm_extern(f: i64, first: i64) {
    let win64 = asm_arch == ASM_X64 && asm_format == ASM_COFF;
    let size = asm_stage_extern(first, win64);
    var gp = 0;
    var fp = 0;
    var stack = 0;
    var word = 0;
    var a = first;
    while a != 0 {
        let end = word + 1 + bit(ty[a] >= STR);
        while word < end {
            let real = ty[a] == F64;
            let disp = word * 8;
            if win64 {
                // Unlike SysV, integer and floating-point arguments share
                // the same four positions. Later words are already in place.
                if word < 4 {
                    if real {
                        asm_extern_float(word, disp);
                    } else {
                        asm_load(if word == 0 { AMD64_ARG0 } else { word }, ASM_SP, disp);
                    }
                }
            } else if real && fp < 8 {
                asm_extern_float(fp, disp);
                fp = fp + 1;
            } else if gp < asm_arg_regs && (!real || asm_arch == ASM_RV64) {
                // LP64D falls back to the integer convention after fa7.
                let reg = if asm_arch == ASM_X64 && gp == 0 { AMD64_ARG0 } else { gp };
                asm_load(reg, ASM_SP, disp);
                gp = gp + 1;
            } else {
                asm_load(ASM_ADDR, ASM_SP, disp);
                asm_store(ASM_ADDR, ASM_SP, stack);
                stack = stack + 8;
            }
            word = word + 1;
        }
        a = link[a];
    }
    if asm_arch == ASM_X64 {
        append("callq ");
    } else {
        asm_select("bl ", "call ");
    }
    // AArch64 accepts register names as C identifiers but parses an
    // unquoted BL operand like d0 as a register. RISC-V needs a bare name.
    if asm_arch == ASM_A64 {
        byte('"');
    }
    if asm_format == ASM_MACHO {
        byte('_');
    }
    append(spelling(val[f]));
    if asm_arch == ASM_A64 {
        byte('"');
    }
    byte('\n');
    asm_stack(size);
    if ty[f] == F64 {
        if asm_arch == ASM_X64 {
            append("movq %xmm0, %rax\n");
        } else {
            asm_select("fmov x0, d0\n", "fmv.x.d a0, fa0\n");
        }
    }
}
