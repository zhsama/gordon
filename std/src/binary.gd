/// Test whether count bytes fit at offset in a sequence of the given size.
/// Negative arguments always fail. A zero-length field may start at the end.
pure fn binary::fits(size: i64, offset: i64, count: i64) -> bool {
    return 0 <= offset && offset <= size && 0 <= count && count <= size - offset;
}

// The arguments go from least to most significant, regardless of the file byte order.
pure fn _binary_u32(b0: i64, b1: i64, b2: i64, b3: i64) -> i64 {
    return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
}

/// Read a 16-bit little-endian unsigned integer at the given byte offset.
fn binary::read_u16_le(s: str, offset: i64) -> i64
    requires binary::fits(len(s), offset, 2);
    ghost ensures 0 <= result && result <= 0xffff;
    ghost ensures result == (s[offset] | (s[offset + 1] << 8));
{
    return s[offset] | (s[offset + 1] << 8);
}

/// Read a 16-bit big-endian unsigned integer at the given byte offset.
fn binary::read_u16_be(s: str, offset: i64) -> i64
    requires binary::fits(len(s), offset, 2);
    ghost ensures 0 <= result && result <= 0xffff;
    ghost ensures result == ((s[offset] << 8) | s[offset + 1]);
{
    return (s[offset] << 8) | s[offset + 1];
}

/// Read a 32-bit little-endian unsigned integer at the given byte offset.
fn binary::read_u32_le(s: str, offset: i64) -> i64
    requires binary::fits(len(s), offset, 4);
    ghost ensures 0 <= result && result <= 0xffff_ffff;
    ghost ensures result == _binary_u32(s[offset], s[offset + 1], s[offset + 2], s[offset + 3]);
{
    return s[offset] | (s[offset + 1] << 8) | (s[offset + 2] << 16) | (s[offset + 3] << 24);
}

/// Read a 32-bit big-endian unsigned integer at the given byte offset.
fn binary::read_u32_be(s: str, offset: i64) -> i64
    requires binary::fits(len(s), offset, 4);
    ghost ensures 0 <= result && result <= 0xffff_ffff;
    ghost ensures result == _binary_u32(s[offset + 3], s[offset + 2], s[offset + 1], s[offset]);
{
    return (s[offset] << 24) | (s[offset + 1] << 16) | (s[offset + 2] << 8) | s[offset + 3];
}

pure fn _binary_word_le[T](s: T, offset: i64) -> u64 {
    return if binary::fits(len(s), offset, 8) {
        u64(
            s[offset] | (s[offset + 1] << 8) | (s[offset + 2] << 16) | (s[offset + 3] << 24) | (
                s[offset + 4] << 32
            ) | (s[offset + 5] << 40) | (s[offset + 6] << 48) | (s[offset + 7] << 56)
        )
    } else {
        0u64
    };
}

/// Read a 64-bit little-endian unsigned integer at the given byte offset.
fn binary::read_u64_le(s: str, offset: i64) -> u64
    requires binary::fits(len(s), offset, 8);
    ghost ensures result == _binary_word_le(s, offset);
{
    return _binary_word_le(s, offset);
}

/// Read a 64-bit little-endian signed integer at the given byte offset.
fn binary::read_i64_le(s: str, offset: i64) -> i64
    requires binary::fits(len(s), offset, 8);
    ghost ensures result == i64(_binary_word_le(s, offset));
{
    return i64(_binary_word_le(s, offset));
}

pure fn _binary_word_be[T](s: T, offset: i64) -> u64 {
    return swap_bytes(_binary_word_le(s, offset));
}

/// Read a 64-bit big-endian unsigned integer at the given byte offset.
fn binary::read_u64_be(s: str, offset: i64) -> u64
    requires binary::fits(len(s), offset, 8);
    ghost ensures result == _binary_word_be(s, offset);
{
    return _binary_word_be(s, offset);
}

/// Read a 64-bit big-endian signed integer at the given byte offset.
fn binary::read_i64_be(s: str, offset: i64) -> i64
    requires binary::fits(len(s), offset, 8);
    ghost ensures result == i64(_binary_word_be(s, offset));
{
    return i64(_binary_word_be(s, offset));
}

/// Write a 16-bit little-endian unsigned integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_u16_le(dst: buf, offset: i64, value: i64) -> i64
    requires binary::fits(len(dst), offset, 2);
    requires 0 <= value && value <= 0xffff;
    modifies dst;
    ensures result == offset + 2;
    ghost ensures value == (dst[offset] | (dst[offset + 1] << 8));
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    dst[offset] = value & 0xff;
    dst[offset + 1] = (value >> 8) & 0xff;
    return offset + 2;
}

/// Write a 16-bit big-endian unsigned integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_u16_be(dst: buf, offset: i64, value: i64) -> i64
    requires binary::fits(len(dst), offset, 2);
    requires 0 <= value && value <= 0xffff;
    modifies dst;
    ensures result == offset + 2;
    ghost ensures value == ((dst[offset] << 8) | dst[offset + 1]);
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    dst[offset] = (value >> 8) & 0xff;
    dst[offset + 1] = value & 0xff;
    return offset + 2;
}

/// Write a 32-bit little-endian unsigned integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_u32_le(dst: buf, offset: i64, value: i64) -> i64
    requires binary::fits(len(dst), offset, 4);
    requires 0 <= value && value <= 0xffff_ffff;
    modifies dst;
    ensures result == offset + 4;
    ghost ensures value == _binary_u32(
        dst[offset],
        dst[offset + 1],
        dst[offset + 2],
        dst[offset + 3]
    );
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    dst[offset] = value & 0xff;
    dst[offset + 1] = (value >> 8) & 0xff;
    dst[offset + 2] = (value >> 16) & 0xff;
    dst[offset + 3] = (value >> 24) & 0xff;
    return offset + 4;
}

/// Write a 32-bit big-endian unsigned integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_u32_be(dst: buf, offset: i64, value: i64) -> i64
    requires binary::fits(len(dst), offset, 4);
    requires 0 <= value && value <= 0xffff_ffff;
    modifies dst;
    ensures result == offset + 4;
    ghost ensures value == _binary_u32(
        dst[offset + 3],
        dst[offset + 2],
        dst[offset + 1],
        dst[offset]
    );
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    dst[offset] = (value >> 24) & 0xff;
    dst[offset + 1] = (value >> 16) & 0xff;
    dst[offset + 2] = (value >> 8) & 0xff;
    dst[offset + 3] = value & 0xff;
    return offset + 4;
}

/// Write a 64-bit little-endian unsigned integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_u64_le(dst: buf, offset: i64, value: u64) -> i64
    requires binary::fits(len(dst), offset, 8);
    modifies dst;
    ensures result == offset + 8;
    ghost ensures _binary_word_le(dst, offset) == value;
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    let word = i64(value);
    dst[offset] = word;
    dst[offset + 1] = word >> 8;
    dst[offset + 2] = word >> 16;
    dst[offset + 3] = word >> 24;
    dst[offset + 4] = word >> 32;
    dst[offset + 5] = word >> 40;
    dst[offset + 6] = word >> 48;
    dst[offset + 7] = word >> 56;
    return offset + 8;
}

/// Write a 64-bit little-endian signed integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_i64_le(dst: buf, offset: i64, value: i64) -> i64
    requires binary::fits(len(dst), offset, 8);
    modifies dst;
    ensures result == offset + 8;
    ghost ensures _binary_word_le(dst, offset) == u64(value);
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    return binary::write_u64_le(dst, offset, u64(value));
}

/// Write a 64-bit big-endian unsigned integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_u64_be(dst: buf, offset: i64, value: u64) -> i64
    requires binary::fits(len(dst), offset, 8);
    modifies dst;
    ensures result == offset + 8;
    ghost ensures _binary_word_be(dst, offset) == value;
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    return binary::write_u64_le(dst, offset, swap_bytes(value));
}

/// Write a 64-bit big-endian signed integer at the given byte offset.
/// Return the next offset. Bytes outside the field are unchanged.
fn binary::write_i64_be(dst: buf, offset: i64, value: i64) -> i64
    requires binary::fits(len(dst), offset, 8);
    modifies dst;
    ensures result == offset + 8;
    ghost ensures _binary_word_be(dst, offset) == u64(value);
    ghost ensures forall(k in 0..offset, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    return binary::write_u64_be(dst, offset, u64(value));
}
