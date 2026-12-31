#include <stdint.h>

double calibrate(const char *samples, int64_t count, double *values, int64_t capacity,
                 double gain, double offset) {
    if (count <= 0 || count > capacity) return 0.0;
    double sum = 0.0;
    for (int64_t i = 0; i < count; ++i) {
        values[i] = (unsigned char)samples[i] * gain + offset;
        sum += values[i];
    }
    return sum / (double)count;
}
