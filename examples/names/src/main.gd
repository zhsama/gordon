use metric::Point;
use pixels::Point as Pixel;
use metric::x;

fn main() -> i64 {
    let paper = Point(7, 4);
    let screen = Pixel(14, 8);
    assert(pixels::x(screen) == 2 * x(paper));
    return 0;
}
