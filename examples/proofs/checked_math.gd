/// Return -1 for invalid inputs or a subtotal that cannot fit in cents.
pure fn subtotal(unit_cents: i64, quantity: i64) -> i64 {
    return if unit_cents >= 0 && quantity >= 0 && mul_fits(unit_cents, quantity) {
        checked_mul(unit_cents, quantity)
    } else {
        -1
    };
}

fn with_shipping(goods: i64, shipping: i64) -> i64
    requires goods >= 0 && shipping >= 0;
    requires add_fits(goods, shipping);
    ensures result == goods + shipping && result >= goods;
{
    return checked_add(goods, shipping);
}

/// A negative minimum allows a limited overdraft.
pure fn can_debit(balance: i64, amount: i64, minimum: i64) -> bool {
    return amount >= 0 && sub_fits(balance, amount) && checked_sub(balance, amount) >= minimum;
}

fn main() {
    let goods = subtotal(325, 3);
    let total = with_shipping(goods, 125);
    assert(total == 1100);
    assert(can_debit(1000, total, -100));
    assert(!can_debit(1000, total, 0));

    assert(subtotal(9223372036854775807, 2) == -1);
    assert(!can_debit(-9223372036854775808, 1, 0));
}
