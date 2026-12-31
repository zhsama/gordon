/// A point in millimetres.
struct metric::Point { x: i64, y: i64 }

/// Return the horizontal distance from the origin.
fn metric::x(p: metric::Point) -> i64
    ensures result == p.x;
{
    return p.x;
}
