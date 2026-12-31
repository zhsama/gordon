// Reversing the bit order inside each byte exchanges the conventions of
// two wire formats. Applying the same conversion twice restores the input.
pure fn flip_bytes(x: u64) -> u64 {
    return swap_bytes(reverse_bits(x));
}

fn convert(x: u64) -> u64
    ensures flip_bytes(result) == x;
{
    return flip_bytes(x);
}

fn shift_ring(x: u64, distance: u64) -> u64
    ensures rotr(result, distance) == x;
{
    return rotl(x, distance);
}

fn width(x: u64) -> i64
    ensures result >= 0 && result <= 64;
    ensures (result == 0) == (x == 0u64);
    ensures result == 64 - trailing_zeros(reverse_bits(x));
    ensures count_ones(x) <= result;
{
    return 64 - leading_zeros(x);
}

fn main() {
    assert(convert(0x0180u64) == 0x8001u64);
    assert(shift_ring(1u64, 67u64) == 8u64);
    assert(width(0u64) == 0);
    assert(width(0x81u64) == 8);
}
