fn test_int_parse_full_range() {
    assert(int::fits("-0000009223372036854775808"));
    assert(int::fits("+9223372036854775807"));
    assert(!int::fits("9223372036854775808"));
    assert(!int::fits("-9223372036854775809"));
    assert(!int::fits("18446744073709551616"));
    let lo = int_parse("-9223372036854775808");
    let hi = int_parse("+9223372036854775807");
    assert(lo.ok && lo.value == I64_MIN);
    assert(hi.ok && hi.value == I64_MAX);
    let zero = int_parse("-000");
    assert(zero.ok && zero.value == 0);
    let padded = int_parse("00000000000000000000000000000000042");
    assert(padded.ok && padded.value == 42);
    assert(!int_parse("-9223372036854775809").ok);
    assert(!int_parse("9223372036854775808").ok);
    assert(!int_parse("18446744073709551616").ok);
}

fn test_int_parse_rejects_partial_numbers() {
    assert(!int::fits(""));
    assert(!int::fits("-"));
    assert(!int::fits("00+2"));
    assert(!int::fits("0\0"));
    assert(!int_parse("").ok);
    assert(!int_parse("+").ok);
    assert(!int_parse("-").ok);
    assert(!int_parse("--3").ok);
    assert(!int_parse(" 42").ok);
    assert(!int_parse("42\n").ok);
    assert(!int_parse("0x10").ok);
    let invalid = int_parse("12\0");
    assert(!invalid.ok && invalid.value == 0);
}

fn test_int_bounds() {
    assert(int_midpoint(I64_MIN, I64_MAX) == -1);
    assert(int_midpoint(I64_MAX, I64_MAX) == I64_MAX);
    assert(int_midpoint(I64_MIN, I64_MIN + 1) == I64_MIN);
    assert(int_midpoint(4, -7) == -2);
    assert(int_clamp(I64_MIN, -5, 5) == -5);
    assert(int_clamp(I64_MAX, 3, 3) == 3);
    assert(int_clamp(7, I64_MIN, I64_MAX) == 7);
}

fn test_parse_i64_values() {
    assert(std::ok_or(std::parse_i64("42"), 0) == 42);
    assert(std::ok_or(std::parse_i64("-000"), 1) == 0);
    assert(std::ok_or(std::parse_i64("+00000000000000000000042"), 0) == 42);
    assert(std::ok_or(std::parse_i64("-9223372036854775808"), 0) == I64_MIN);
    assert(std::ok_or(std::parse_i64("+9223372036854775807"), 0) == I64_MAX);
}

pure fn _parse_error(outcome: std::Result[i64, std::ParseIntError]) -> str {
    return match outcome {
        std::Ok(_) => { "" },
        std::Err(error) => {
            match error {
                std::InvalidIntFormat => { "format" },
                std::IntOutOfRange => { "range" }
            }
        }
    };
}

fn test_parse_i64_errors() {
    assert(_parse_error(std::parse_i64("")) == "format");
    assert(_parse_error(std::parse_i64("+")) == "format");
    assert(_parse_error(std::parse_i64(" 42")) == "format");
    assert(_parse_error(std::parse_i64("42\n")) == "format");
    assert(_parse_error(std::parse_i64("1\02")) == "format");
    assert(_parse_error(std::parse_i64("\xff")) == "format");
    assert(_parse_error(std::parse_i64("9223372036854775808")) == "range");
    assert(_parse_error(std::parse_i64("-9223372036854775809")) == "range");
    assert(_parse_error(std::parse_i64("9223372036854775808x")) == "format");
}

fn test_parse_u64_values() {
    assert(std::ok_or(std::parse_u64("0"), 1u64) == 0u64);
    assert(std::ok_or(std::parse_u64("+000000000000000000000000042"), 0u64) == 42u64);
    assert(std::ok_or(std::parse_u64("9223372036854775808"), 0u64) == 0x8000_0000_0000_0000u64);
    assert(
        std::ok_or(std::parse_u64("18446744073709551609"), 0u64) == 18_446_744_073_709_551_609u64
    );
    assert(std::ok_or(std::parse_u64("+00018446744073709551615"), 0u64) == 0xffff_ffff_ffff_ffffu64);
}

fn test_parse_u64_errors() {
    let malformed = std::Err[u64, std::ParseIntError](std::InvalidIntFormat());
    let overflow = std::Err[u64, std::ParseIntError](std::IntOutOfRange());
    assert(std::parse_u64("") == malformed);
    assert(std::parse_u64("+") == malformed);
    assert(std::parse_u64("++1") == malformed);
    assert(std::parse_u64("-0") == malformed);
    assert(std::parse_u64(" 42") == malformed);
    assert(std::parse_u64("42\n") == malformed);
    assert(std::parse_u64("1_2") == malformed);
    assert(std::parse_u64("0x10") == malformed);
    assert(std::parse_u64("4\xff") == malformed);
    assert(std::parse_u64("18446744073709551616") == overflow);
    assert(std::parse_u64("99999999999999999999") == overflow);
    // Without a width check, the prefix 2^64 would wrap to zero.
    assert(std::parse_u64("184467440737095516160") == overflow);
    assert(std::parse_u64("-18446744073709551616") == malformed);
    assert(std::parse_u64("18446744073709551616x") == malformed);
    assert(std::parse_u64("+9999999999999999999999\0") == malformed);
}
