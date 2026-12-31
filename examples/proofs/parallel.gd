/// Limit signed audio samples in place. Prove both the bounds and the
/// exact value, so replacing the whole buffer with silence would fail.
pure fn limited(x: i64, peak: i64) -> i64 {
    return if x > peak { peak } else if x < -peak { -peak } else { x };
}

fn limit_peaks(samples: vec, peak: i64)
    requires peak >= 0;
    modifies samples;
    ghost ensures forall(k in 0..len(samples), samples[k] == limited(old(samples)[k], peak));
    ghost ensures forall(k in 0..len(samples), -peak <= samples[k] && samples[k] <= peak);
{
    for i in 0..len(samples)
        ghost invariant forall(k in 0..i, samples[k] == limited(old(samples)[k], peak));
        ghost invariant forall(k in 0..i, -peak <= samples[k] && samples[k] <= peak);
        ghost invariant forall(k in i..len(samples), samples[k] == old(samples)[k]);
    {
        let x = samples[i];
        if x > peak {
            samples[i] = peak;
        } else if x < -peak {
            samples[i] = -peak;
        }
    }
}

fn sum_samples(samples: vec, seed: i64) -> i64
    ghost ensures result == fold_left(k in 0..len(samples), total = seed, total + samples[k]);
{
    var sum = seed;
    for i in 0..len(samples)
        ghost invariant sum == fold_left(k in 0..i, total = seed, total + samples[k]);
    {
        sum = sum + samples[i];
    }
    return sum;
}

fn main() {
    let samples = vec(131077);
    samples[0] = -9223372036854775808;
    samples[32768] = -128;
    samples[65536] = 812;
    samples[131076] = 9223372036854775807;
    limit_peaks(samples, 1000);
    assert(samples[0] == -1000 && samples[32768] == -128);
    assert(samples[65536] == 812 && samples[131076] == 1000);
    let sum = sum_samples(samples, 17);
    assert(sum == fold_left(k in 0..len(samples), total = 17, total + samples[k]));
}
