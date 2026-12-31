/// Two values whose types can be chosen independently.
struct demo::Pair[A, B] { left: A, right: B }

/// A missing value has no payload, so no ordinary value must be reserved.
enum demo::Maybe[T] { demo::Some(T), demo::None }

/// Return the payload when present, otherwise use the supplied fallback.
fn demo::value_or[T](item: demo::Maybe[T], fallback: T) -> T {
    match item {
        demo::Some(value) => {
            return value;
        }
        demo::None => {
            return fallback;
        }
    }
}

/// Exchange two comparable fields. Each instantiation checks its own contract.
fn demo::flip[A, B](pair: demo::Pair[A, B]) -> demo::Pair[B, A]
    ensures result.left == pair.right && result.right == pair.left;
{
    return demo::Pair(pair.right, pair.left);
}
