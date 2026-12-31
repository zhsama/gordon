/// A point on a display.
struct pixels::Point { x: i64, y: i64 }

fn pixels::x(p: pixels::Point) -> i64
    ensures result == p.x;
{
    return p.x;
}
