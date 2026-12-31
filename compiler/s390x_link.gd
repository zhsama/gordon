// LARL, BRASL and BRCL all count halfwords from their own instruction.
// The image limit already keeps every signed 32-bit displacement in range.
fn s390x_relative(at: i64, dest: i64, op: i64) {
    if ((at | dest) & 1) != 0 {
        panic("internal error: unaligned s390x reference");
    }
    image[at] = 0xc0;
    image[at + 1] = op;
    elf_field(at + 2, 4, (dest - at) >> 1, true);
}

fn s390x_address(at: i64, dest: i64, r: i64) {
    s390x_relative(at, dest, s390x_reg(r) << 4);
    // An address fixup holds two 32-bit words until its symbol is bound.
    image[at + 6] = 7;  // bcr 0,0
    image[at + 7] = 0;
}
