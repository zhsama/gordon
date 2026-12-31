// Select one failing proof with gordan verify --function NAME.
fn overflow(x: i64) -> i64
    ensures result > x;
{
    return x + 1;
}

fn unsafe_division(d: i64) -> i64 {
    return 42 / d;
}

fn overshoot(n: i64) -> i64
    requires n >= 0;
    ensures result == n;
{
    var i = 0;
    while i < n
        invariant i >= 0 && i <= n;
        decreases n - i;
    {
        i = i + 2;
    }
    return i;
}

fn stalled(n: i64) -> i64
    requires n >= 0;
{
    var i = n;
    while i > 0
        invariant i >= 0 && i <= n;
        decreases i;
    {
        if i == 1 {
            continue;
        }
        i = i - 1;
    }
    return i;
}

fn impossible(x: i64) -> i64
    requires x > 0;
    requires x <= 0;
    ensures false;
{
    return x;
}
