// measure returns Empty for a zero-length span and Width only for a positive one.
use span::Interval;
use span::Empty;
use span::Width;

enum span::Interval { span::Empty, span::Width(i64) }

pure fn width(s: Interval) -> i64 {
    return match s {
        Empty => { 0 },
        Width(n) => { n }
    };
}

fn measure(start: i64, end: i64) -> Interval
    requires start >= 0;
    requires end >= start;
    ensures match result {
        Empty => { start == end },
        Width(n) => { n > 0 && n == end - start }
    };
{
    return if start == end { Empty() } else { Width(end - start) };
}

fn main() {
    assert(width(measure(7, 7)) == 0);
    assert(width(measure(7, 49)) == 42);
}
