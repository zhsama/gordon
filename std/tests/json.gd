fn test_json_roots_and_numbers() {
    assert(json_is_valid(json_parse(" null \t\r\n")));
    assert(json_is_valid(json_parse("-0.9e+10")));
    assert(json_len(json_parse("42")) == 0);
    assert(json_len(json_parse(" \t[]\r\n")) == 0);
    let obj = json_parse("{\"a\":1,\"b\":[null, true, false]}");
    assert(obj.ok && json_len(obj) == 2);
    assert(json_at_get_i64(obj, 0, "a", -1) == -1);
    let doc = json_parse(
        "[{\"temperature\": -9223372036854775808}, {\"test\":9223372036854775807}, {\"test\":9223372036854775808}, {\"test\":-9223372036854775809}, {\"test\":0e0}, {\"test\":1.2}, {\"test\":true}, {\"test\":\"1\"}, null]"
    );
    assert(doc.ok && json_len(doc) == 9);
    assert(json_at_get_i64(doc, 0, "temperature", 99) == I64_MIN);
    assert(json_at_get_i64(doc, 1, "test", 99) == I64_MAX);
    for i in 2..10 {
        assert(json_at_get_i64(doc, i, "test", 99) == 99);
    }
    assert(json_at_get_i64(doc, -1, "test", 99) == 99);
}

fn test_json_nested_and_escaped_keys() {
    let doc = json_parse(
        "[{\"nested\":{\"score\":-1},\"ignored\":[1,{\"score\":0}],\"sc\\u006fre\":42}, {\"\\u0000score\":43,\"score\":7}, {\"\\uD83D\\uDE80\":123,\"中文\":-5,\"a\\tb\":8}, {\"\":1,\"\":2}]"
    );
    assert(doc.ok && json_len(doc) == 4);
    assert(json_at_get_i64(doc, 0, "score", 0) == 42);
    assert(json_at_get_i64(doc, 1, "score", 0) == 7);
    assert(json_at_get_i64(doc, 1, "\0score", 0) == 43);
    assert(json_at_get_i64(doc, 2, "🚀", 0) == 123);
    assert(json_at_get_i64(doc, 2, "中文", 0) == -5);
    assert(json_at_get_i64(doc, 2, "a\tb", 0) == 8);
    assert(json_at_get_i64(doc, 3, "", 0) == 1);
}

fn _bad_json(s: str) {
    let doc = json_parse(s);
    assert(!json_is_valid(doc) && json_len(doc) == 0);
    assert(json_at_get_i64(doc, 0, "test", -1) == -1);
}

fn test_json_reject_malformed() {
    _bad_json("");
    _bad_json(" \n\t");
    _bad_json("[1,]");
    _bad_json("{\"k\":0,}");
    _bad_json("[1 2]");
    _bad_json("{1:2}");
    _bad_json("{\"a\" 1}");
    _bad_json("[01]");
    _bad_json("[+1]");
    _bad_json("[-.1]");
    _bad_json("1.");
    _bad_json("1e-");
    _bad_json("nul");
    _bad_json("false true");
    _bad_json("\x0b[]");
    _bad_json("[\x0c]");
    _bad_json("\"a\0b\"");
    _bad_json("\"\\x41\"");
    _bad_json("\"\\u12x0\"");
    _bad_json("\"\\uDC00\"");
    _bad_json("\"\\uD800\\u0041\"");
    _bad_json("\"\\uD800\\uD83D\\uDE80\"");
    _bad_json("{\"\\uDC00\\uD800\":0}");
    _bad_json("\"\xc0\x80\"");
    _bad_json("\"\xed\xa0\x80\"");
    _bad_json("\"\xf4\x90\x80\x80\"");
    _bad_json("\"\xe2\x82\"");
}

fn test_json_index_and_nesting_limit() {
    let brackets = buf(1026);
    for i in 0..513 {
        brackets[i] = '[';
        brackets[1025 - i] = ']';
    }
    let s = text(brackets, 1026);
    assert(json_parse(slice(s, 1, 1025)).ok);
    _bad_json(s);
    let doc = json_parse(
        "[{\"four\":-9223372036854775808,\"field\":-8,\"field\":3},{\"field\":5.0},{\"field\":null},{\"eight888\":2},{\"other\":[{\"field\":42}],\"field\":9}]"
    );
    assert(doc.ok && json_len(doc) == 5);
    assert(json_at_get_i64(doc, 0, "four", 0) == I64_MIN);
    assert(json_at_get_i64(doc, 0, "field", 0) == -8);
    assert(json_at_get_i64(doc, 1, "field", 7) == 7);
    assert(json_at_get_i64(doc, 2, "field", 7) == 7);
    assert(json_at_get_i64(doc, 3, "eight888", 7) == 2);
    assert(json_at_get_i64(doc, 4, "field", 7) == 9);
}

fn test_json_dense_array_and_long_strings() {
    let doc = json_parse("[0,1,2,3,4,5,6,7,8,9,{\"last\":42}]");
    assert(json_len(doc) == 11);
    assert(json_at_get_i64(doc, 10, "last", -1) == 42);
    let spaces = buf(160);
    for i in 0..len(spaces) {
        spaces[i] = ' ';
    }
    let gap = text(spaces, len(spaces));
    let raw = concat(concat(concat("[", gap), "\""), concat(gap, "\"]"));
    assert(json_len(json_parse(raw)) == 1);
    spaces[117] = 11;
    _bad_json(concat(concat("[", text(spaces, len(spaces))), "1]"));
}
