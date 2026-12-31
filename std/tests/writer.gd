fn check_decimal_roundtrip(n: i64) {
    let parsed = int_parse(int_format(n));
    assert(parsed.ok && parsed.value == n);
}

fn check_decimal_strings() {
    assert(int_format(0) == "0");
    assert(int_format(10) == "10");
    assert(int_format(-9) == "-9");
    assert(int_format(1000000000000000000) == "1000000000000000000");
    assert(int_format(I64_MIN) == "-9223372036854775808");
    assert(int_format(I64_MAX) == "9223372036854775807");
}

fn test_int_format_decimal_boundaries() {
    check_decimal_strings();
    var power = 1;
    for i in 0..19 {
        for n in (power - 1)..(power + 2) {
            check_decimal_roundtrip(n);
            check_decimal_roundtrip(-n);
        }
        if i < 18 {
            power = power * 10;
        }
    }
}

fn test_writer_reuse_and_snapshots() {
    let w = writer(8);
    assert(writer_valid(w) && _writer_valid(w));
    assert(writer_capacity(w) == 8 && writer_size(w) == 0 && writer_remaining(w) == 8);
    assert(writer_append(w, "猫\0"));
    assert(writer_remaining(w) == 4);
    assert(writer_append_byte(w, 255));
    assert(writer_append_int(w, -10));
    let before = writer_text(w);
    assert(writer_size(w) == 8 && writer_remaining(w) == 0 && writer_append(w, ""));
    assert(!writer_append_byte(w, 0));
    assert(!writer_append_int(w, 0));
    assert(!writer_append_line(w, ""));
    assert(!writer_append_int_line(w, 0));
    assert(writer_text(w) == before);
    arena {
        let alias = w;
        writer_clear(alias);
        assert(writer_size(w) == 0 && writer_remaining(w) == 8 && writer_text(w) == "");
        assert(writer_append_int(alias, 0));
        assert(writer_append_byte(alias, 0));
    }
    assert(writer_text(w) == "0\0");
    assert(before == "猫\0\xff-10");
}

fn test_writer_failure_then_exact_fit() {
    let w = writer(21);
    assert(writer_append(w, "id"));
    assert(!writer_append_int(w, I64_MIN));
    assert(!writer_append(w, "12345678901234567890"));
    assert(!writer_append_byte(w, -1));
    assert(!writer_append_byte(w, 256));
    assert(writer_size(w) == 2 && writer_text(w) == "id");
    assert(writer_append_int(w, I64_MAX));
    assert(writer_text(w) == "id9223372036854775807");
    writer_clear(w);
    assert(writer_append_byte(w, '='));
    assert(writer_append_int(w, I64_MIN));
    assert(writer_text(w) == "=-9223372036854775808");
}

fn test_writer_zero_capacity() {
    let w = writer(0);
    assert(writer_valid(w) && _writer_valid(w) && writer_remaining(w) == 0);
    assert(writer_append(w, ""));
    assert(!writer_append(w, "\0"));
    assert(!writer_append_byte(w, 0));
    assert(!writer_append_int(w, 0));
    assert(!writer_append_line(w, ""));
    assert(!writer_append_int_line(w, 0));
    writer_clear(w);
    assert(writer_capacity(w) == 0 && writer_size(w) == 0 && writer_text(w) == "");
}

fn test_writer_line_boundaries() {
    let one = writer(1);
    assert(!writer_append_line(one, "a"));
    assert(writer_size(one) == 0);
    assert(writer_append_line(one, ""));
    assert(writer_text(one) == "\n" && writer_remaining(one) == 0);
    assert(!writer_append_line(one, ""));

    let w = writer(7);
    assert(writer_append_line(w, "a\0b"));
    assert(writer_size(w) == 4 && writer_remaining(w) == 3);
    // Exact string length fits without LF, so append_line must fail without modifying w.
    assert(!writer_append_line(w, "xyz"));
    assert(writer_size(w) == 4 && writer_text(w) == "a\0b\n");
    assert(writer_append_line(w, "xy"));
    assert(writer_size(w) == 7 && writer_remaining(w) == 0);
    assert(writer_text(w) == "a\0b\nxy\n");
    writer_clear(w);
    // Oversized line leaves an empty writer unchanged.
    assert(!writer_append_line(w, "01234567"));
    assert(writer_size(w) == 0 && writer_text(w) == "");
}

fn _check_writer_int_line_small() {
    let tiny = writer(1);
    assert(!writer_append_int_line(tiny, 0));
    assert(writer_size(tiny) == 0);

    let two = writer(2);
    assert(!writer_append_int_line(two, -1));
    assert(!writer_append_int_line(two, 10));
    assert(writer_append_int_line(two, 0));
    assert(writer_text(two) == "0\n");
}

fn _check_writer_int_line_w20() {
    // I64_MIN needs 20 bytes alone and 21 bytes with trailing LF.
    let w20 = writer(20);
    assert(!writer_append_int_line(w20, I64_MIN));
    assert(writer_size(w20) == 0 && writer_text(w20) == "");
    assert(writer_append_int_line(w20, I64_MAX));
    assert(writer_size(w20) == 20 && writer_text(w20) == "9223372036854775807\n");
}

fn _check_writer_int_line_w21_fail() {
    let w21 = writer(21);
    assert(writer_append(w21, "xy"));
    // 19 bytes remain: I64_MAX fits without LF, so int_line must fail atomically.
    assert(!writer_append_int_line(w21, I64_MAX));
    assert(writer_size(w21) == 2 && writer_text(w21) == "xy");
}

fn _check_writer_int_line_w21_exact() {
    let w21 = writer(21);
    assert(writer_append(w21, "x"));
    assert(writer_append_int_line(w21, I64_MAX));
    assert(writer_text(w21) == "x9223372036854775807\n");
    writer_clear(w21);
    assert(writer_append_int_line(w21, I64_MIN));
    assert(writer_text(w21) == "-9223372036854775808\n");
}

fn test_writer_int_line_boundaries() {
    _check_writer_int_line_small();
    _check_writer_int_line_w20();
    _check_writer_int_line_w21_fail();
    _check_writer_int_line_w21_exact();
}
