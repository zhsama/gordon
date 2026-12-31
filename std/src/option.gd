/// A value of type T or its absence.
enum std::Option[T] { std::Some(T), std::None }

/// Test whether the option contains a value.
pure fn std::is_some[T](option: std::Option[T]) -> bool {
    return match option {
        std::Some(_) => { true },
        std::None => { false }
    };
}

/// Test whether the option is empty.
pure fn std::is_none[T](option: std::Option[T]) -> bool {
    return !std::is_some(option);
}

/// Return the value or the supplied fallback. T must be immutable.
pure fn std::value_or[T](option: std::Option[T], fallback: T) -> T {
    return match option {
        std::Some(value) => { value },
        std::None => { fallback }
    };
}

/// A successful value of type T or an error of type E.
enum std::Result[T, E] { std::Ok(T), std::Err(E) }

/// Test whether the operation succeeded.
pure fn std::is_ok[T, E](outcome: std::Result[T, E]) -> bool {
    return match outcome {
        std::Ok(_) => { true },
        std::Err(_) => { false }
    };
}

/// Test whether the operation failed.
pure fn std::is_err[T, E](outcome: std::Result[T, E]) -> bool {
    return !std::is_ok(outcome);
}

/// Return the success value or the supplied fallback. T must be immutable.
pure fn std::ok_or[T, E](outcome: std::Result[T, E], fallback: T) -> T {
    return match outcome {
        std::Ok(value) => { value },
        std::Err(_) => { fallback }
    };
}

/// Return the error or the supplied fallback. E must be immutable.
pure fn std::err_or[T, E](outcome: std::Result[T, E], fallback: E) -> E {
    return match outcome {
        std::Ok(_) => { fallback },
        std::Err(error) => { error }
    };
}
