// Only this file uses Point for a metric point and Pixel for a screen point.
use metric::Point;
use screen::Point as Pixel;
use screen::project;
use message::Sample;
use message::Value;
use message::Empty;

struct metric::Point { x: i64, y: i64 }

struct screen::Point { column: i64, row: i64 }

enum message::Sample[T] { message::Value(T), message::Empty }

fn screen::project(p: Point) -> Pixel
    ensures result.column == p.x && result.row == p.y;
{
    return Pixel(p.x, p.y);
}

fn main() {
    let sample: Sample[Pixel] = Value(project(Point(10, 32)));
    match sample {
        Value(p) => {
            assert(p.column + p.row == 42);
        }
        Empty => {
            assert(false);
        }
    }
}
