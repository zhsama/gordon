fn test_binary_field_bounds() {
    assert(binary::fits(0, 0, 0));
    assert(binary::fits(7, 3, 4));
    assert(!binary::fits(6, 3, 4));
    assert(!binary::fits(7, -1, 2));
    assert(!binary::fits(7, 0, -1));
    assert(!binary::fits(7, 8, 0));
    assert(!binary::fits(-1, 0, 0));
    assert(binary::fits(I64_MAX, I64_MAX - 8, 8));
    assert(!binary::fits(I64_MAX, I64_MAX - 7, 8));
    assert(!binary::fits(I64_MAX, I64_MIN, 8));
}

fn _binary_order(s: str, offset: i64)
    requires binary::fits(len(s), offset, 8);
{
    let be = binary::read_u64_be(s, offset);
    let le = binary::read_u64_le(s, offset);
    assert(be == fold_left(i in 0..8, acc = 0u64, (acc << 8u64) | u64(s[offset + i])));
    assert(le == fold_left(i in 0..8, acc = 0u64, (acc << 8u64) | u64(s[offset + 7 - i])));
}

fn test_binary_read_unaligned() {
    let s = "!\x80\x01\x23\x45\x67\x89\xab\xff";
    _binary_order(s, 1);
    assert(binary::read_u16_le(s, 1) == 0x0180);
    assert(binary::read_u16_be(s, 1) == 0x8001);
    assert(binary::read_u32_le(s, 1) == 0x4523_0180);
    assert(binary::read_u32_be(s, 1) == 0x8001_2345);
    assert(binary::read_i64_le(s, 1) == 0xffab_8967_4523_0180);
    assert(binary::read_i64_be(s, 1) == 0x8001_2345_6789_abff);
    assert(binary::read_u64_le(s, 1) == 0xffab_8967_4523_0180u64);
    assert(binary::read_u64_be(s, 1) == 0x8001_2345_6789_abffu64);
}

fn test_binary_write_adjacent_fields() {
    let dst = buf(16);
    dst[0] = '[';
    dst[15] = ']';
    var next = binary::write_u16_be(dst, 1, 0x0080);
    next = binary::write_u32_le(dst, next, 0xff00_0102);
    next = binary::write_i64_be(dst, next, 0x8081_8283_8485_8687);
    assert(next == 15);
    assert(text(dst, 16) == "[\0\x80\x02\x01\0\xff\x80\x81\x82\x83\x84\x85\x86\x87]");
    next = binary::write_u16_le(dst, 1, 0x0080);
    next = binary::write_u32_be(dst, next, 0xff00_0102);
    next = binary::write_i64_le(dst, next, 0x8081_8283_8485_8687);
    assert(next == 15);
    assert(text(dst, 16) == "[\x80\0\xff\0\x01\x02\x87\x86\x85\x84\x83\x82\x81\x80]");
}

fn _binary_roundtrip(dst: buf, offset: i64, value: i64)
    requires binary::fits(len(dst), offset, 8);
    modifies dst;
{
    let small = value & 0xffff;
    let medium = value & 0xffff_ffff;
    var end = binary::write_u16_le(dst, offset, small);
    assert(binary::read_u16_le(text(dst, end), offset) == small);
    end = binary::write_u16_be(dst, offset, small);
    assert(binary::read_u16_be(text(dst, end), offset) == small);
    end = binary::write_u32_le(dst, offset, medium);
    assert(binary::read_u32_le(text(dst, end), offset) == medium);
    end = binary::write_u32_be(dst, offset, medium);
    assert(binary::read_u32_be(text(dst, end), offset) == medium);
    end = binary::write_i64_le(dst, offset, value);
    assert(binary::read_i64_le(text(dst, end), offset) == value);
    end = binary::write_i64_be(dst, offset, value);
    assert(binary::read_i64_be(text(dst, end), offset) == value);
    end = binary::write_u64_le(dst, offset, u64(value));
    assert(binary::read_u64_le(text(dst, end), offset) == u64(value));
    end = binary::write_u64_be(dst, offset, u64(value));
    assert(binary::read_u64_be(text(dst, end), offset) == u64(value));
}

fn test_binary_roundtrip() {
    let dst = buf(16);
    _binary_roundtrip(dst, 0, 0);
    _binary_roundtrip(dst, 8, -1);
    _binary_roundtrip(dst, 1, I64_MIN);
    _binary_roundtrip(dst, 7, I64_MAX);
    for bit in 0..64 {
        _binary_roundtrip(dst, bit % 8, 1 << bit);
    }
}
