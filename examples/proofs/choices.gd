// Clamp a measurement into a requested range and remember whether it changed.
struct Reading { value: i64, adjusted: bool }

enum Input { Missing, Sample(i64), Previous(Reading) }

fn bounded(x: i64, maximum: i64) -> Reading
    requires maximum >= 0;
    ensures result.value >= 0 && result.value <= maximum;
    ensures result.adjusted == (x < 0 || x > maximum);
    ensures result.adjusted || result.value == x;
{
    if x < 0 {
        return Reading(0, true);
    }
    if x > maximum {
        return Reading(maximum, true);
    }
    return Reading(x, false);
}

fn normalize(input: Input) -> i64
    ensures result >= 0 && result <= 255;
{
    match input {
        Missing => {
            return 0;
        }
        Sample(n) => {
            return bounded(n, 255).value;
        }
        Previous(r) => {
            return bounded(r.value, 255).value;
        }
    }
}

fn check_bytes(data: str) {
    for i in 0..len(data) {
        arena {
            if data[i] == 0 {
                continue;
            }
            let item = bounded(data[i], 255);
            assert(!item.adjusted);
            assert(item.value == data[i]);
            assert(normalize(Previous(item)) <= 255);
        }
    }
}

fn main() {
    assert(normalize(Sample(-7)) >= 0);
    assert(normalize(Missing()) <= 255);
    check_bytes("\0\xa0\xff");
}
