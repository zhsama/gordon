fn asm_stack(delta: i64) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_stack(delta, false);
    } else if asm_arch == ASM_PPC64 {
        ppc64_stack(delta);
    } else if asm_arch == ASM_S390X {
        s390x_stack(delta);
    } else if asm_arch == ASM_X32 {
        x32_stack(delta);
    } else if asm_arch == ASM_A32 {
        a32_stack(delta);
    } else if asm_arch == ASM_RV32 {
        rv32_stack(delta);
    } else if asm_direct && asm_format != ASM_ELF && delta < 0 {
        a64_chain_reserve(-delta);
    } else if asm_arch == ASM_X64 {
        amd64_stack(delta, false);
    } else if delta < 0 && asm_format != ASM_ELF {
        arm_reserve(-delta);
    } else if delta != 0 {
        asm_add_offset(ASM_SP, ASM_SP, delta);
    }
}

fn asm_open_frame(size: i64) {
    asm_frame = size;
    if asm_direct && asm_arch == ASM_X64 {
        x64_enter();
    } else if asm_direct && asm_format != ASM_ELF {
        a64_chain_enter();
    } else if asm_arch == ASM_X64 {
        amd64_enter();
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_enter();
    } else if asm_arch == ASM_LA64 {
        la64_enter();
    } else if asm_arch == ASM_PPC64 {
        ppc64_enter();
    } else if asm_arch == ASM_S390X {
        s390x_enter();
    } else if asm_arch == ASM_X32 {
        x32_enter();
    } else if asm_arch == ASM_A32 {
        a32_enter();
    } else if asm_arch == ASM_RV32 {
        rv32_enter();
    } else if asm_direct {
        a64_enter();
    } else if asm_arch == ASM_RV64 {
        rv_enter();
    } else {
        arm_enter();
    }
}

fn asm_epilogue() {
    if asm_direct && asm_arch == ASM_X64 {
        x64_leave();
    } else if asm_direct && asm_format != ASM_ELF {
        a64_chain_leave();
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_leave();
    } else if asm_arch == ASM_LA64 {
        la64_leave();
    } else if asm_arch == ASM_PPC64 {
        ppc64_leave();
    } else if asm_arch == ASM_S390X {
        s390x_leave();
    } else if asm_arch == ASM_X32 {
        x32_leave();
    } else if asm_arch == ASM_A32 {
        a32_leave();
    } else if asm_arch == ASM_RV32 {
        rv32_leave();
    } else if asm_direct {
        a64_leave();
    } else {
        if asm_arch == ASM_X64 {
            amd64_leave();
        } else if asm_arch == ASM_RV64 {
            rv_leave();
        } else {
            arm_leave();
        }
        append("ret\n");
        if asm_format == ASM_COFF {
            append(".seh_endproc\n");
        } else if asm_arch == ASM_X64 || asm_format == ASM_MACHO {
            append(".cfi_endproc\n");
        }
    }
}

fn asm_push(zero: bool) {
    if asm_direct && asm_arch == ASM_X64 {
        x64_push(zero);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_push(zero);
    } else if asm_arch == ASM_LA64 {
        la64_push(zero);
    } else if asm_arch == ASM_PPC64 {
        ppc64_push(zero);
    } else if asm_arch == ASM_S390X {
        s390x_push(zero);
    } else if asm_arch == ASM_X32 {
        x32_push(zero);
    } else if asm_arch == ASM_A32 {
        a32_push(zero);
    } else if asm_arch == ASM_RV32 {
        rv32_push(zero);
    } else if asm_direct {
        a64_push(zero);
    } else if asm_arch == ASM_X64 {
        append("subq $16, %rsp\nmovq ");
        append(if zero { "$0" } else { "%rax" });
        append(", (%rsp)\n");
    } else if zero {
        asm_select("str xzr, [sp, #-16]!\n", "addi sp, sp, -16\nsd zero, 0(sp)\n");
    } else {
        asm_select("str x0, [sp, #-16]!\n", "addi sp, sp, -16\nsd a0, 0(sp)\n");
    }
}

fn asm_pop(r: i64) {
    if asm_arch == ASM_X64 || (asm_arch == ASM_RV64 && !asm_direct) {
        asm_load(r, ASM_SP, 0);
        asm_stack(16);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_pop(r);
    } else if asm_arch == ASM_LA64 {
        la64_pop(r);
    } else if asm_arch == ASM_PPC64 {
        ppc64_pop(r);
    } else if asm_arch == ASM_S390X {
        s390x_pop(r);
    } else if asm_arch == ASM_X32 {
        x32_pop(r);
    } else if asm_arch == ASM_A32 {
        a32_pop(r);
    } else if asm_arch == ASM_RV32 {
        rv32_pop(r);
    } else if asm_direct {
        a64_pop(r);
    } else {
        append("ldr ");
        asm_reg(r);
        append(", [sp], #16\n");
    }
}

fn asm_invoke(f: i64, prepared: bool) {
    schedule_function(f);
    if asm_arch == ASM_X32 {
        x32_call(f, "", prepared);
        return;
    } else if asm_arch == ASM_A32 {
        a32_call(f, "");
        return;
    }
    if asm_direct && asm_arch == ASM_X64 {
        x64_call(f, "");
        return;
    } else if asm_arch == ASM_X64 {
        amd64_call(f, "");
        return;
    }
    if asm_direct {
        machine_jump(val[f]);
        return;
    }
    asm_select("bl ", "call ");
    asm_function_name(f);
    byte('\n');
}

fn asm_runtime(name: str) {
    if asm_arch == ASM_X32 {
        x32_call(0, name, false);
        return;
    } else if asm_arch == ASM_A32 {
        a32_call(0, name);
        return;
    }
    if asm_direct && asm_arch == ASM_X64 {
        x64_call(0, name);
        return;
    } else if asm_arch == ASM_X64 {
        amd64_call(0, name);
        return;
    }
    if asm_direct {
        machine_call(name);
        return;
    }
    asm_select("bl ", "call ");
    asm_prefix();
    append(name);
    byte('\n');
}
