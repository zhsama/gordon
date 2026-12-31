// x0 already points to the first element. Narrow loads must stop at the
// last active lane, even when the next byte is on an unmapped page.
fn neon_load(dst: i64, width: i64) {
    if width == 8 || (width == 4 && lane_dwords) {
        emit32(0x3dc00000 | dst);  // ldr qD, [x0]
        return;
    }
    let regs = (dst << 5) | dst;
    if width == 1 {
        let load = if lane_dwords { 0xbd400000 } else { 0x7d400000 };
        emit32(load | dst);  // ldr sD or hD, [x0]
        emit32(0x2f08a400 | regs);  // uxtl .8h, .8b
        emit32(0x2f10a400 | regs);  // uxtl .4s, .4h
    } else {
        emit32(0xfd400000 | dst);  // ldr dD, [x0]
    }
    if !lane_dwords {
        emit32(0x2f20a400 | regs);  // uxtl .2d, .2s
    }
}

fn neon_store(src: i64, width: i64) {
    if width == 8 || (width == 4 && lane_dwords) {
        emit32(0x3d800000 | src);  // str qS, [x0]
        return;
    }
    // XTN discards high bits without saturation. Keep the source live.
    var reg = src;
    if !lane_dwords {
        emit32(0x0ea1281c | (src << 5));  // xtn v28.2s, vS.2d
        reg = 28;
    }
    if width == 1 {
        emit32(0x0e61281c | (reg << 5));  // xtn v28.4h, vN.4s
        emit32(0x0e212b9c);  // xtn v28.8b, v28.8h
        emit32(if lane_dwords { 0xbd00001c } else { 0x7d00001c });  // str s28 or h28, [x0]
    } else {
        emit32(0xfd00001c);  // str d28, [x0]
    }
}

fn neon_splat(dst: i64) {
    let dup = if lane_dwords { 0x4e040c00 } else { 0x4e080c00 };
    emit32(dup | dst);
}

fn neon_indices(dst: i64) {
    emit32(0x91000401);  // add x1, x0, #1
    if lane_dwords {
        // Derive the upper pair from the lower pair with lane-local wraparound.
        emit32(0x1e270000 | dst);  // fmov sD, w0
        emit32(0x4e0c1c20 | dst);  // mov vD.s[1], w1
        emit32(0x0f00045c);  // movi v28.2s, #2
        emit32(0x0ebc841c | (dst << 5));  // add v28.2s, vD.2s, v28.2s
        emit32(0x6e180780 | dst);  // mov vD.d[1], v28.d[0]
    } else {
        emit32(0x9e670000 | dst);  // fmov dD, x0
        emit32(0x4e181c20 | dst);  // mov vD.d[1], x1
    }
}

fn neon_accumulate(acc: i64, src: i64) {
    if lane_dwords {
        // UADALP widens before adding each adjacent pair, retaining the carry.
        emit32(0x6ea06800 | (src << 5) | acc);
    } else {
        emit32(0x4ee08400 | (src << 16) | (acc << 5) | acc);  // add .2d
    }
}

fn neon_sum(acc: i64) {
    emit32(0x5ef1b81c | (acc << 5));  // addp d28, vA.2d
    emit32(0x9e660380);  // fmov x0, d28
}
