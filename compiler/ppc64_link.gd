// ELFv2 code shares the runtime's table of contents. Offsets are relative
// to r2, so moving the whole image does not require a dynamic relocation.
fn ppc64_address(at: i64, dest: i64, rd: i64) {
    let delta = dest - RT_PPC64_TOC;
    let high = (delta + 32768) >> 16;
    if high < -32768 || high >= 32768 {
        panic("internal error: PowerPC64 address out of range");
    }
    patch32(at, 0x3c020000 | (rd << 21) | (high & 65535));
    patch32(at + 4, 0x38000000 | (rd << 21) | (rd << 16) | (delta & 65535));
}

fn ppc64_near(delta: i64) -> bool {
    return delta >= -33554432 && delta < 33554432;
}

fn ppc64_direct(delta: i64, call: bool) -> i64 {
    return 0x48000000 | (delta & 0x03fffffc) | bit(call);
}

fn ppc64_far(at: i64, dest: i64, call: bool) {
    ppc64_address(at, dest, 12);
    patch32(at + 8, 0x7d8903a6);  // mtctr r12
    patch32(at + 12, 0x4e800420 | bit(call));
}

// Unknown forward targets reserve space for a full indirect transfer.
// A short forward branch skips the spare words. A call must return past
// the entire reservation, so use the indirect form there as well.
fn ppc64_patch_jump(at: i64, dest: i64, call: bool) {
    if !call && ppc64_near(dest - at) {
        patch32(at, ppc64_direct(dest - at, false));
    } else {
        ppc64_far(at, dest, call);
    }
}

fn ppc64_jump(dest: i64, call: bool) {
    if ppc64_near(dest - offset) {
        emit32(ppc64_direct(dest - offset, call));
    } else {
        let at = offset;
        machine_space();
        ppc64_far(at, dest, call);
    }
}

fn ppc64_runtime(dest: i64) {
    // A global entry computes the TOC from its own address in r12.
    // Every runtime entry is within the first 64 KiB of the image.
    let delta = dest - RT_PPC64_TOC;
    if delta < -32768 || delta >= 32768 {
        panic("internal error: PowerPC64 runtime beyond the TOC window");
    }
    emit32(0x39820000 | (delta & 65535));
    if ppc64_near(dest - offset) {
        emit32(ppc64_direct(dest - offset, true));
    } else {
        emit32(0x7d8903a6);
        emit32(0x4e800421);
    }
}
