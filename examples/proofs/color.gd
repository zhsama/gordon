/// Treat a missing reading (NaN) as zero and clip each channel to [0, 1].
fn clamp_channel(x: f64) -> f64
    ensures result >= 0.0 && result <= 1.0;
    ensures x == x || result == 0.0;
    ensures x < 0.0 || x > 1.0 || x != x || result == x;
{
    if x != x || x <= 0.0 {
        return 0.0;
    }
    if x >= 1.0 {
        return 1.0;
    }
    return x;
}

/// Convert to a byte by rounding nonnegative half steps upwards.
fn channel_byte(x: f64) -> i64
    ensures result >= 0 && result <= 255;
{
    let unit = clamp_channel(x);
    return to_i64(unit * 255.0 + 0.5);
}

fn main() {
    let rgb = vecf(3);
    rgb[0] = -0.25;
    rgb[1] = 0.5;
    rgb[2] = 1.75;
    for i in 0..len(rgb) {
        println(channel_byte(rgb[i]));
    }
}
