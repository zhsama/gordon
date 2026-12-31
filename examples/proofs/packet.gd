// A wire header has an 8-bit kind, a 24-bit sequence and a 32-bit byte count.
struct Header { kind: u64, sequence: u64, bytes: u64 }

pure fn valid(h: Header) -> bool {
    return h.kind <= 0xffu64 && h.sequence <= 0xff_ffffu64 && h.bytes <= 0xffff_ffffu64;
}

pure fn pack(h: Header) -> u64 {
    return (h.kind << 56u64) | (h.sequence << 32u64) | h.bytes;
}

fn unpack(word: u64) -> Header
    ensures valid(result);
    ensures pack(result) == word;
{
    return Header(word >> 56u64, (word >> 32u64) & 0xff_ffffu64, word & 0xffff_ffffu64);
}

fn roundtrip(h: Header)
    requires valid(h);
{
    assert(unpack(pack(h)) == h);
}

// Neither the payload width nor the starting position may wrap the next offset.
fn frame_end(start: u64, h: Header) -> u64
    requires valid(h);
    requires add_fits(start, 8u64 + h.bytes);
    ensures result == start + 8u64 + h.bytes && result > start;
{
    let width = checked_add(8u64, h.bytes);
    return checked_add(start, width);
}

fn main() {
    let h = Header(0x80u64, 0x12_3456u64, 0xffff_ffffu64);
    roundtrip(h);
    assert(frame_end(1u64, h) == 0x1_0000_0008u64);
    assert(pack(h) == 0x8012_3456_ffff_ffffu64);
    assert(unpack(~0u64) == Header(0xffu64, 0xff_ffffu64, 0xffff_ffffu64));
}
