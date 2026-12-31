fn asm_packing() -> bool {
    return !scalar_only && asm_direct && (asm_arch == ASM_A64 || asm_arch == ASM_X64);
}

fn asm_packed_access() {
    let data = left[packed_low];
    let start = right[packed_low];
    let width = packed_width;
    let big = packed_big;
    let value = packed_value;
    let low = in_bounds(data, start);
    let high = in_bounds(data, right[packed_high]);
    proven_indices = proven_indices + bit(low) + bit(high);

    // Evaluate a computed index before reserving the base. Keep zero free
    // for the last index and the transferred word, and preserve ASM_HOLD.
    var index = local_register(start);
    if index == 0 {
        asm_value(start, 1);
        index = 1;
    }
    let base = asm_source(binding[data], 2);
    if !low || !high {
        asm_load(3, base, 0);
        if !high {
            asm_add_offset(0, index, width - 1);
        }
        // A negative start can wrap to a valid last index.
        if low || high {
            asm_guard(ASM_ULT, if low { 0 } else { index }, 3, 1);
        } else if asm_arch == ASM_A64 {
            emit32(0xeb03001f | (a64_reg(index) << 5));  // cmp index, x3
            emit32(0xfa433002);  // ccmp x0, x3, #2, lo
            a64_guard(A64_LO, 1);
        } else {
            let fail = asm_branch(ASM_UGE, index, 3);
            let ok = asm_branch(ASM_ULT, 0, 3);
            machine_resume(fail);
            asm_fail(1);
            machine_resume(ok);
        }
    }

    if asm_arch == ASM_X64 {
        if value != 0 {
            asm_atom(value, 0);
            if big {
                x86_packed_swap(width);
            }
        }
        x86_packed_memory(x64_reg(base), x64_reg(index), width, value != 0);
        if big && value == 0 {
            x86_packed_swap(width);
        }
        return;
    }

    a64_integer('+', 1, base, index);
    var reg = 0;
    if value != 0 {
        reg = asm_source(binding[value], 0);
    } else if width == 2 {
        emit32(0x79401020);  // ldrh w0, [x1, #8]
    } else {
        a64_element(true, width, 0, 1);
    }
    if big {
        // REV16 swaps both halfwords. LDRH zeroed the upper one on a read,
        // and STRH ignores it on a write.
        let rev = if width == 2 {
            0x5ac00400
        } else if width == 4 {
            0x5ac00800
        } else {
            0xdac00c00
        };
        emit32(rev | (a64_reg(reg) << 5));
        reg = 0;
    }
    if value != 0 {
        if width == 2 {
            emit32(0x79001020 | a64_reg(reg));  // strh wt, [x1, #8]
        } else {
            a64_element(false, width, reg, 1);
        }
    }
}
