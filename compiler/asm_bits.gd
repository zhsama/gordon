fn a64_bit_instruction(id: i64) -> bool {
    if id == B_COUNT_ONES {
        // The sum fits in a byte, even when all 64 bits are set.
        emit32(0x9e670000);  // fmov d0,x0
        emit32(0x0e205800);  // cnt v0.8b,v0.8b
        emit32(0x0e31b800);  // addv b0,v0.8b
        emit32(0x0e013c00);  // umov w0,v0.b[0]
    } else if id == B_LEADING_ZEROS || id == B_TRAILING_ZEROS {
        if id == B_TRAILING_ZEROS {
            emit32(0xdac00000);  // rbit x0,x0
        }
        emit32(0xdac01000);  // clz x0,x0
    } else if id == B_SWAP_BYTES {
        emit32(0xdac00c00);  // rev x0,x0
    } else if id == B_REVERSE_BITS {
        emit32(0xdac00000);  // rbit x0,x0
    } else if rotation(id) {
        if id == B_ROTL {
            a64_integer('-', 1, ASM_ZERO, 1);
        }
        emit32(0x9ac12c00);  // ror x0,x0,x1
    } else {
        return false;
    }
    return true;
}

fn a32_bit_instruction(id: i64) -> bool {
    if id == B_LEADING_ZEROS {
        a32_get(0, 0, 1);
    } else if id == B_SWAP_BYTES || id == B_REVERSE_BITS || id == B_TRAILING_ZEROS {
        // Exchange halves in VMOV, then reverse each word in place.
        a32_get(0, 1, 0);
        let op = if id == B_SWAP_BYTES { 0xe6bf0f30 } else { 0xe6ff0f30 };
        emit32(op);  // rev / rbit r0,r0
        emit32(op | 0x1001);  // rev / rbit r1,r1
    } else {
        return false;
    }
    if bit_counting(id) {
        emit32(0xe3510000);  // cmp r1,#0
        emit32(0x116f0f11);  // clzne r0,r1
        emit32(0x016f0f10);  // clzeq r0,r0
        emit32(0x02800020);  // addeq r0,r0,#32
        emit32(0xe3a01000);  // mov r1,#0
    }
    a32_put(0, 0, 1);
    return true;
}

fn la64_bit_instruction(id: i64) -> bool {
    if id == B_LEADING_ZEROS {
        la64_emit(0x2400, LA_A0, LA_A0, 0);  // clz.d
    } else if id == B_TRAILING_ZEROS {
        la64_emit(0x2c00, LA_A0, LA_A0, 0);  // ctz.d
    } else if id == B_SWAP_BYTES {
        la64_emit(0x3c00, LA_A0, LA_A0, 0);  // revb.d
    } else if id == B_REVERSE_BITS {
        la64_emit(0x5400, LA_A0, LA_A0, 0);  // bitrev.d
    } else if rotation(id) {
        if id == B_ROTL {
            la64_emit(LA_SUB, LA_A1, 0, LA_A1);
        }
        la64_emit(0x001b8000, LA_A0, LA_A0, LA_A1);  // rotr.d
    } else {
        return false;
    }
    return true;
}

fn ppc64_bit_instruction(id: i64) -> bool {
    if id == B_LEADING_ZEROS {
        emit32(0x7c630074);  // cntlzd r3,r3
    } else if id == B_COUNT_ONES || id == B_TRAILING_ZEROS {
        if id == B_TRAILING_ZEROS {
            // POWER8 lacks CNTTZD. (x-1) & ~x marks exactly the trailing zeros.
            ppc64_offset(1, 0, -1);
            emit32(0x7c831878);  // andc r3,r4,r3
        }
        emit32(0x7c6303f4);  // popcntd r3,r3
    } else if rotation(id) {
        if id == B_ROTR {
            emit32(0x7c8400d0);  // neg r4,r4
        }
        emit32(0x78632010);  // rotld r3,r3,r4
    } else {
        return false;
    }
    return true;
}

fn s390x_bit_instruction(id: i64) -> bool {
    if id == B_LEADING_ZEROS {
        s390x_u32(0xb9830022);  // flogr r2,r2 also writes r3
    } else if id == B_SWAP_BYTES {
        s390x_u32(0xb90f0022);  // lrvgr r2,r2
    } else if rotation(id) {
        if id == B_ROTR {
            s390x_u32(0xb9030033);  // lcgr r3,r3
        }
        s390x_u32(0xeb223000);  // rllg r2,r2,0(r3)
        s390x_u16(0x001c);
    } else {
        return false;
    }
    return true;
}

fn asm_bit_instruction(id: i64) -> bool {
    if !asm_direct {
        return false;
    }
    if asm_arch == ASM_A64 {
        return a64_bit_instruction(id);
    }
    if asm_arch == ASM_A32 {
        return a32_bit_instruction(id);
    }
    if asm_arch == ASM_LA64 {
        return la64_bit_instruction(id);
    }
    if asm_arch == ASM_PPC64 {
        return ppc64_bit_instruction(id);
    }
    if asm_arch == ASM_S390X {
        return s390x_bit_instruction(id);
    }
    return false;
}
