pure fn is_digit(b: i64) -> bool {
    return b >= '0' && b <= '9';
}

pure fn is_decimal(s: str) -> bool {
    return len(s) != 0 && forall(i in 0..len(s), is_digit(s[i]));
}

fn first_digit(s: str) -> i64
    requires is_decimal(s);
    ensures result >= 0 && result <= 9;
    ensures result + '0' == s[0];
{
    return s[0] - '0';
}

fn main() {
    assert(!is_decimal(""));
    assert(!is_decimal("1x"));
    assert(first_digit("314") == 3);
}
