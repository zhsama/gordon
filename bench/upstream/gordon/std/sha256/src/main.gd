// Gordon port of threeway stdlib benchmark: sha256
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/sha256.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/sha256.grace, bench/blood/std_bench.blood (MIT)
// Classification: Pure-Gordon application port of FIPS 180-4 SHA-256 (Gordon `std` does not provide
//   SHA-256), reusing Gordon `std` `binary::write_u64_be`, `binary::write_u32_be`, and `bytes_hex`.
// Default workload: n = 67_108_864 (64 MiB) zeroed bytes with b[i] = (i * 31 + 17) & 255 for i += 4096.
// Optional CLI:
//   `sha256 [n]`         -- benchmark generator with custom buffer size n
//   `sha256 --file PATH` -- SHA-256 hex digest of arbitrary file bytes (for FIPS 180-4 test vectors)

const MASK32: i64 = 0xffff_ffff;

fn sha256_init_k() -> vec32 {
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

fn sha256_compress(state: vec32, k: vec32, w: vec32, block: buf, off: i64) {
    for t in 0..16 {
        let p = off + t * 4;
        w[t] = (block[p] << 24) | (block[p + 1] << 16) | (block[p + 2] << 8) | block[p + 3];
    }
    for t in 16..64 {
        let x = w[t - 15];
        let s0 = (((x >> 7) | (x << 25)) ^ ((x >> 18) | (x << 14)) ^ (x >> 3)) & MASK32;
        let y = w[t - 2];
        let s1 = (((y >> 17) | (y << 15)) ^ ((y >> 19) | (y << 13)) ^ (y >> 10)) & MASK32;
        w[t] = w[t - 16] + s0 + w[t - 7] + s1;
    }

    var a = state[0];
    var b = state[1];
    var c = state[2];
    var d = state[3];
    var e = state[4];
    var f = state[5];
    var g = state[6];
    var h = state[7];

    for t in 0..64 {
        let s1 = (((e >> 6) | (e << 26)) ^ ((e >> 11) | (e << 21)) ^ ((e >> 25) | (e << 7))) & MASK32;
        let ch = g ^ (e & (f ^ g));
        let temp1 = (h + s1 + ch + k[t] + w[t]) & MASK32;
        let s0 = (((a >> 2) | (a << 30)) ^ ((a >> 13) | (a << 19)) ^ ((a >> 22) | (a << 10))) & MASK32;
        let maj = (a & b) | (c & (a | b));
        let temp2 = (s0 + maj) & MASK32;
        h = g;
        g = f;
        f = e;
        e = (d + temp1) & MASK32;
        d = c;
        c = b;
        b = a;
        a = (temp1 + temp2) & MASK32;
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

fn sha256_buf_hex(data: buf) -> str {
    let k = sha256_init_k();
    let w = vec32(64);
    let state = vec32(8);
    state[0] = 0x6a09e667;
    state[1] = 0xbb67ae85;
    state[2] = 0x3c6ef372;
    state[3] = 0xa54ff53a;
    state[4] = 0x510e527f;
    state[5] = 0x9b05688c;
    state[6] = 0x1f83d9ab;
    state[7] = 0x5be0cd19;

    let n = len(data);
    let full = n - (n & 63);
    var off = 0;
    while off < full {
        sha256_compress(state, k, w, data, off);
        off = off + 64;
    }

    let rem = n - full;
    let pad = buf(128);
    for i in 0..rem {
        pad[i] = data[full + i];
    }
    pad[rem] = 0x80;
    let pad_len = if rem < 56 { 64 } else { 128 };
    let written = binary::write_u64_be(pad, pad_len - 8, u64(n) * 8u64);
    assert(written == pad_len);
    sha256_compress(state, k, w, pad, 0);
    if pad_len == 128 {
        sha256_compress(state, k, w, pad, 64);
    }

    let digest = buf(32);
    var out_off = 0;
    for i in 0..8 {
        out_off = binary::write_u32_be(digest, out_off, state[i]);
    }
    assert(out_off == 32);
    return bytes_hex(text(digest, 32));
}

fn main() -> i64 {
    if argc() == 3 && arg(1) == "--file" {
        let raw = read_file(arg(2));
        let b = buf(len(raw));
        for i in 0..len(raw) {
            b[i] = raw[i];
        }
        println(sha256_buf_hex(b));
        return 0;
    }
    if argc() > 2 {
        return 2;
    }
    let n = if argc() == 2 { parse_int(arg(1)) } else { 67_108_864 };
    if n < 0 {
        return 2;
    }
    let b = buf(n);
    var i = 0;
    while i < n {
        b[i] = (i * 31 + 17) & 255;
        i = i + 4096;
    }
    let hex = sha256_buf_hex(b);
    println(hex);
    return 0;
}
