/// Parse a decimal byte value, returning -1 on invalid input.
fn parse_separator(s: str) -> i64
    ensures result >= -1 && result <= 255;
    ghost ensures (result != -1) == (
        int::fits(s) && 0 <= _decimal_magnitude(s) && _decimal_magnitude(s) <= 255 && (
            s[0] != '-' || _decimal_magnitude(s) == 0
        )
    );
    ghost ensures result == -1 || result == _decimal_magnitude(s);
{
    let parsed = int_parse(s);
    if !parsed.ok || parsed.value < 0 || parsed.value > 255 {
        return -1;
    }
    return parsed.value;
}

fn main() -> i64 {
    if argc() != 2 {
        eprintln("usage: verified_search BYTE < FILE");
        return 2;
    }
    let separator = parse_separator(arg(1));
    if separator == -1 {
        eprintln("verified_search: expected a decimal byte from 0 to 255");
        return 2;
    }

    let data = read_stdin();
    let cut = split_once(data, separator, 0, len(data));
    print(cut.left_end);
    print(" ");
    println(cut.right_start);
    return 0;
}

pure fn _decimal_magnitude(s: str) -> i64 {
    return fold_left(
        k in (if len(s) > 0 && int::is_sign(s[0]) { 1 } else { 0 })..len(s),
        v = 0,
        v * 10 + (s[k] - '0')
    );
}
