/// A malformed decimal or a valid decimal outside the target integer range.
enum std::ParseIntError { std::InvalidIntFormat, std::IntOutOfRange }

/// Parse an optional sign and one or more ASCII digits, allowing leading zeros.
/// Invalid format takes precedence even when a numeric prefix overflows.
fn std::parse_i64(s: str) -> std::Result[i64, std::ParseIntError]
    ghost ensures std::is_ok(result) == int::fits(s);
    ghost ensures match result {
        std::Ok(n) => { n == if s[0] == '-' { -_int_magnitude(s) } else { _int_magnitude(s) } },
        std::Err(error) => {
            match error {
                std::InvalidIntFormat => { !int::decimal(s) },
                std::IntOutOfRange => { int::decimal(s) }
            }
        }
    };
{
    let parsed = int_parse(s);
    if parsed.ok {
        return std::Ok(parsed.value);
    }
    let error = if int::decimal(s) { std::IntOutOfRange() } else { std::InvalidIntFormat() };
    return std::Err(error);
}

pure fn _uint_decimal(s: str) -> bool {
    return int::decimal(s) && s[0] != '-';
}

// With at most 20 significant digits, the prefix is below 10^19.
// It may cross I64_MAX, but the fold's bits still represent its exact u64 value.
pure fn _uint_prefix(s: str) -> u64 {
    return u64(fold_left(k in _int_start(s)..len(s) - 1, v = 0, v * 10 + (s[k] - '0')));
}

const _UINT_CUTOFF: u64 = 0xffff_ffff_ffff_ffffu64 / 10u64;

pure fn _uint_in_range(s: str, prefix: u64) -> bool {
    return len(s) > 0 && (len(s) <= 20 || _int_width(s, 20)) && (
        prefix < _UINT_CUTOFF || (prefix == _UINT_CUTOFF && s[len(s) - 1] <= '5')
    );
}

/// Parse an optional '+' and one or more ASCII digits, allowing leading zeros.
/// Invalid format takes precedence even when a numeric prefix overflows.
fn std::parse_u64(s: str) -> std::Result[u64, std::ParseIntError]
    ghost ensures std::is_ok(result) == (_uint_decimal(s) && _uint_in_range(s, _uint_prefix(s)));
    ghost ensures match result {
        std::Ok(n) => { n == u64(_int_magnitude(s)) },
        std::Err(error) => {
            match error {
                std::InvalidIntFormat => { !_uint_decimal(s) },
                std::IntOutOfRange => { _uint_decimal(s) }
            }
        }
    };
{
    if !_uint_decimal(s) {
        return std::Err(std::InvalidIntFormat());
    }
    let prefix = _uint_prefix(s);
    return if _uint_in_range(s, prefix) {
        std::Ok(prefix * 10u64 + u64(s[len(s) - 1] - '0'))
    } else {
        std::Err(std::IntOutOfRange())
    };
}
