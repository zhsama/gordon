fn test_option_present_and_absent() {
    let zero = std::Some(0);
    let absent = std::None[i64]();
    assert(std::is_some(zero) && !std::is_none(zero));
    assert(std::is_none(absent) && !std::is_some(absent));
    assert(std::value_or(zero, -1) == 0);
    assert(std::value_or(absent, -1) == -1);
    assert(!std::value_or(std::Some(false), true));
    assert(std::value_or(std::None[str](), "default") == "default");
}

fn test_result_success_and_error() {
    let success = std::Ok[f64, str](-0.0);
    let failure = std::Err[f64, str]("bad input");
    assert(std::is_ok(success) && !std::is_err(success));
    assert(std::is_err(failure) && !std::is_ok(failure));
    assert(f64_bits(std::ok_or(success, 1.0)) == f64_bits(-0.0));
    assert(std::ok_or(failure, 1.0) == 1.0);
    assert(std::err_or(success, "") == "");
    assert(std::err_or(failure, "") == "bad input");
}

fn _check_optional_result(outcome: std::Result[std::Option[i64], str]) {
    match outcome {
        std::Ok(item) => {
            assert(std::is_ok(outcome) && std::err_or(outcome, "") == "");
            match item {
                std::Some(n) => {
                    assert(std::is_some(item) && std::value_or(item, 3) == n);
                }
                std::None => {
                    assert(std::is_none(item) && std::value_or(item, 3) == 3);
                }
            }
        }
        std::Err(e) => {
            assert(std::is_err(outcome) && std::err_or(outcome, "") == e);
        }
    }
}

fn test_result_optional_value() {
    _check_optional_result(std::Ok(std::None()));
    _check_optional_result(std::Ok(std::Some(0)));
    _check_optional_result(std::Err("invalid"));
}

fn test_nested_fallback_preserves_absence() {
    let missing: std::Result[std::Option[i64], str] = std::Ok(std::None());
    let failed: std::Result[std::Option[i64], str] = std::Err("offline");
    let fallback = std::Some(7);
    assert(std::is_none(std::ok_or(missing, fallback)));
    assert(std::value_or(std::ok_or(failed, fallback), 0) == 7);
}
