// FIPS 180-4, section 4.2.2. All signature pages share this table.
fn sha256_constants() -> vec32 {
    let k = vec32(64);
    k[0] = 0x428a2f98;
    k[1] = 0x71374491;
    k[2] = 0xb5c0fbcf;
    k[3] = 0xe9b5dba5;
    k[4] = 0x3956c25b;
    k[5] = 0x59f111f1;
    k[6] = 0x923f82a4;
    k[7] = 0xab1c5ed5;
    k[8] = 0xd807aa98;
    k[9] = 0x12835b01;
    k[10] = 0x243185be;
    k[11] = 0x550c7dc3;
    k[12] = 0x72be5d74;
    k[13] = 0x80deb1fe;
    k[14] = 0x9bdc06a7;
    k[15] = 0xc19bf174;
    k[16] = 0xe49b69c1;
    k[17] = 0xefbe4786;
    k[18] = 0x0fc19dc6;
    k[19] = 0x240ca1cc;
    k[20] = 0x2de92c6f;
    k[21] = 0x4a7484aa;
    k[22] = 0x5cb0a9dc;
    k[23] = 0x76f988da;
    k[24] = 0x983e5152;
    k[25] = 0xa831c66d;
    k[26] = 0xb00327c8;
    k[27] = 0xbf597fc7;
    k[28] = 0xc6e00bf3;
    k[29] = 0xd5a79147;
    k[30] = 0x06ca6351;
    k[31] = 0x14292967;
    k[32] = 0x27b70a85;
    k[33] = 0x2e1b2138;
    k[34] = 0x4d2c6dfc;
    k[35] = 0x53380d13;
    k[36] = 0x650a7354;
    k[37] = 0x766a0abb;
    k[38] = 0x81c2c92e;
    k[39] = 0x92722c85;
    k[40] = 0xa2bfe8a1;
    k[41] = 0xa81a664b;
    k[42] = 0xc24b8b70;
    k[43] = 0xc76c51a3;
    k[44] = 0xd192e819;
    k[45] = 0xd6990624;
    k[46] = 0xf40e3585;
    k[47] = 0x106aa070;
    k[48] = 0x19a4c116;
    k[49] = 0x1e376c08;
    k[50] = 0x2748774c;
    k[51] = 0x34b0bcb5;
    k[52] = 0x391c0cb3;
    k[53] = 0x4ed8aa4a;
    k[54] = 0x5b9cca4f;
    k[55] = 0x682e6ff3;
    k[56] = 0x748f82ee;
    k[57] = 0x78a5636f;
    k[58] = 0x84c87814;
    k[59] = 0x8cc70208;
    k[60] = 0x90befffa;
    k[61] = 0xa4506ceb;
    k[62] = 0xbef9a3f7;
    k[63] = 0xc67178f2;
    return k;
}

fn cs_be32(out: buf, at: i64, value: i64) {
    out[at] = value >> 24;
    out[at + 1] = value >> 16;
    out[at + 2] = value >> 8;
    out[at + 3] = value;
}

fn sha256_block(data: buf, at: i64, state: vec32, w: vec32, k: vec32) {
    var i = 0;
    while i < 16 {
        let p = at + i * 4;
        w[i] = (data[p] << 24) | (data[p + 1] << 16) | (data[p + 2] << 8) | data[p + 3];
        i = i + 1;
    }
    // Replicating a word in both halves turns each right shift into a
    // rotation in the low half. The schedule and round sums truncate to 32 bits.
    while i < 64 {
        let x = w[i - 15];
        let y = w[i - 2];
        let xx = x | (x << 32);
        let yy = y | (y << 32);
        let s0 = (xx >> 7) ^ (xx >> 18) ^ (x >> 3);
        let s1 = (yy >> 17) ^ (yy >> 19) ^ (y >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        i = i + 1;
    }
    var a = state[0];
    var b = state[1];
    var c = state[2];
    var d = state[3];
    var e = state[4];
    var f = state[5];
    var g = state[6];
    var h = state[7];
    i = 0;
    while i < 64 {
        let aa = a | (a << 32);
        let ee = e | (e << 32);
        let sum0 = (aa >> 2) ^ (aa >> 13) ^ (aa >> 22);
        let sum1 = (ee >> 6) ^ (ee >> 11) ^ (ee >> 25);
        let choose = g ^ (e & (f ^ g));
        let majority = (a & b) ^ (c & (a ^ b));
        let t1 = h + sum1 + choose + k[i] + w[i];
        let t2 = sum0 + majority;
        h = g;
        g = f;
        f = e;
        e = (d + t1) & 0xffffffff;
        d = c;
        c = b;
        b = a;
        a = (t1 + t2) & 0xffffffff;
        i = i + 1;
    }
    state[0] = state[0] + a;
    state[1] = state[1] + b;
    state[2] = state[2] + c;
    state[3] = state[3] + d;
    state[4] = state[4] + e;
    state[5] = state[5] + f;
    state[6] = state[6] + g;
    state[7] = state[7] + h;
}

fn sha256(start: i64, length: i64, state: vec32, w: vec32, k: vec32, tail: buf) {
    state[0] = 0x6a09e667;
    state[1] = 0xbb67ae85;
    state[2] = 0x3c6ef372;
    state[3] = 0xa54ff53a;
    state[4] = 0x510e527f;
    state[5] = 0x9b05688c;
    state[6] = 0x1f83d9ab;
    state[7] = 0x5be0cd19;
    let end = start + length;
    var pos = start;
    while pos + 64 <= end {
        sha256_block(image, pos, state, w, k);
        pos = pos + 64;
    }

    // Padding and the 64-bit message length may spill into a second block.
    let rest = end - pos;
    let padded = if rest < 56 { 64 } else { 128 };
    var i = 0;
    while i < rest {
        tail[i] = image[pos + i];
        i = i + 1;
    }
    tail[rest] = 0x80;
    i = rest + 1;
    while i < padded - 8 {
        tail[i] = 0;
        i = i + 1;
    }
    cs_be32(tail, padded - 8, length >> 29);
    cs_be32(tail, padded - 4, length << 3);
    sha256_block(tail, 0, state, w, k);
    if padded == 128 {
        sha256_block(tail, 64, state, w, k);
    }
}

fn sha256_write(at: i64, state: vec32, words: i64) {
    var i = 0;
    while i < words {
        cs_be32(image, at + i * 4, state[i]);
        i = i + 1;
    }
}

// LC_UUID is zero during hashing. Use the first 128 bits as a custom UUIDv8.
fn macho_uuid(at: i64) {
    let state = vec32(8);
    sha256(0, offset, state, vec32(64), sha256_constants(), buf(128));
    sha256_write(at, state, 4);
    image[at + 6] = (image[at + 6] & 15) | 0x80;
    image[at + 8] = (image[at + 8] & 63) | 0x80;
}

// Like lld, align the CodeDirectory to 8 bytes and the hashes to 16.
// The v0x20400 directory is followed by "gordan" padded to 16 bytes.
const CS_DIR_OFFSET: i64 = 24;
const CS_IDENT_OFFSET: i64 = 88;
const CS_HEADER_SIZE: i64 = CS_DIR_OFFSET + CS_IDENT_OFFSET + 16;
const CS_HASH_SIZE: i64 = 32;
const CS_PAGE_SHIFT: i64 = 12;
const CS_PAGE_SIZE: i64 = 1 << CS_PAGE_SHIFT;

fn macho_signature_size(length: i64) -> i64 {
    let pages = (length + CS_PAGE_SIZE - 1) >> CS_PAGE_SHIFT;
    return CS_HEADER_SIZE + pages * CS_HASH_SIZE;
}

fn macho_sign(text_size: i64) {
    let limit = offset;
    let size = macho_signature_size(limit);
    let dir = limit + CS_DIR_OFFSET;
    if limit + size > len(image) {
        image = resize_buf(image, limit + size);
    }
    while offset < dir + CS_IDENT_OFFSET {
        byte(0);
    }
    append("gordan");
    while offset < limit + CS_HEADER_SIZE {
        byte(0);
    }

    // One CSSLOT_CODEDIRECTORY entry. Unused fields and alignment stay zero.
    cs_be32(image, limit, 0xfade0cc0);
    cs_be32(image, limit + 4, size);
    cs_be32(image, limit + 8, 1);
    cs_be32(image, limit + 16, CS_DIR_OFFSET);
    cs_be32(image, dir, 0xfade0c02);
    cs_be32(image, dir + 4, size - CS_DIR_OFFSET);
    cs_be32(image, dir + 8, 0x20400);
    cs_be32(image, dir + 12, 0x20002);  // CS_LINKER_SIGNED | CS_ADHOC
    cs_be32(image, dir + 16, CS_HEADER_SIZE - CS_DIR_OFFSET);
    cs_be32(image, dir + 20, CS_IDENT_OFFSET);
    cs_be32(image, dir + 28, (size - CS_HEADER_SIZE) / CS_HASH_SIZE);
    cs_be32(image, dir + 32, limit);
    image[dir + 36] = CS_HASH_SIZE;
    image[dir + 37] = 2;  // CS_HASHTYPE_SHA256
    image[dir + 39] = CS_PAGE_SHIFT;
    // Only the low halves of the 64-bit exec segment fields can be nonzero.
    cs_be32(image, dir + 76, text_size);  // execSegLimit
    cs_be32(image, dir + 84, 1);  // CS_EXECSEG_MAIN_BINARY

    let state = vec32(8);
    let w = vec32(64);
    let k = sha256_constants();
    let tail = buf(128);
    var start = 0;
    while start < limit {
        let left = limit - start;
        let length = if left < CS_PAGE_SIZE { left } else { CS_PAGE_SIZE };
        sha256(start, length, state, w, k, tail);
        sha256_write(offset, state, 8);
        offset = offset + CS_HASH_SIZE;
        start = start + length;
    }
}
